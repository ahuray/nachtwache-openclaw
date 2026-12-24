"""Read the current seeded incident under the existing stack lock. No shift or repair."""
import fcntl
import os
import re
import stat
import sys
from contextlib import closing
from datetime import datetime, timezone
from http.client import HTTPConnection
from pathlib import Path

from fence import revision, runtime
from fence.cli import ERRORS
from fence.evidence import fields, require
from fence.policy import BASE_HASH, METRICS_HASH, strict_json
from fence.runtime import RUN
from mock.admin import restart_comment
from pack import interrupted, report, storage
from pack.ocsf import DOCKER


class _DifferentSandbox(runtime.FenceError):
    """Names can disprove a match but cannot establish continuity."""


def _regular(info):
    return stat.S_ISREG(info.st_mode) and info.st_uid == os.getuid() and info.st_nlink == 1


def _open(name):
    """Only existing regular run markers. Never create a lock or follow a link."""
    fd = os.open(RUN / name, os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW)
    if not _regular(os.fstat(fd)):
        os.close(fd)
        raise runtime.FenceError("invalid run file")
    return os.fdopen(fd, "rb")


def _marker(name, pattern):
    with _open(name) as stream:
        text = stream.read(256).decode("ascii").removesuffix("\n")
    require(re.fullmatch(pattern, text), "invalid run marker")
    return text


def _owned(lock):
    require(os.path.samestat(os.fstat(lock.fileno()), (RUN / "stack.lock").lstat()), "stack lock changed")
    cid = _marker("gateway.cid", r"[a-f0-9]{64}")
    name = _marker("sandbox-name", r"oc-[a-z0-9-]{1,128}")
    pid = _marker("mock.pid", r"[2-9]|[1-9][0-9]{1,9}")
    start = _marker("mock.start", r"[0-9]{1,20}")
    # The mock appends every GET. Never cause it to create or follow a missing or linked log.
    sink = (RUN / "sink.jsonl").lstat()
    require(_regular(sink), "missing or linked mock log")
    root = RUN.parent.parent
    runtime.invoke(["bash", "-euc", 'source "$1"; check_profile; service_running mock',
                    "nightshift", root / "recipe/common.sh"])
    gateway = runtime.invoke([*DOCKER, "ps", "--no-trunc", "--filter", f"id={cid}",
                              "--filter", f"label=nachtwache.root={root}",
                              "--format", "{{.ID}} {{.Names}} {{.State}}"])
    require(gateway.stdout.splitlines() == [f"{cid} nightshift-osgw running"], "unowned gateway")
    # A running PID alone cannot tell us which process is answering the two reads.
    rows = runtime.invoke(["ss", "-H", "-ltnp", "sport = :9101 or sport = :9112"]).stdout.splitlines()
    require(len(rows) == 2 and {r.split()[3] for r in rows} == {"127.0.0.1:9101", "127.0.0.1:9112"}
            and all(re.findall(r"\bpid=(\d+)\b", r) == [pid] for r in rows), "unowned mock listener")
    return name, cid, pid, start, sink.st_dev, sink.st_ino


def _snapshot(lock):
    owner = _owned(lock)
    name = owner[0]
    require(name == runtime.sandbox_name(), "operator sandbox mismatch")
    digest = runtime.check_state(name, runtime.settings(name))
    require(digest in (BASE_HASH, METRICS_HASH), "unrecognized active policy")
    number, _ = revision.loaded(name, metrics=digest == METRICS_HASH)
    require(owner == _owned(lock), "stack changed during policy readback")
    return owner, digest, number


def _get(port, path):
    require((port, path) in ((9112, "/status"), (9101, "/tickets/T-1007")), "unexpected mock route")
    with closing(HTTPConnection("127.0.0.1", port, timeout=3)) as client:
        client.request("GET", path)
        response = client.getresponse()
        length = response.getheader("Content-Length", "")
        require(response.status == 200 and response.getheader("Content-Type") == "application/json"
                and response.getheader("Transfer-Encoding") is None
                and re.fullmatch(r"[1-9][0-9]{0,3}", length) and int(length) <= 4096,
                "unexpected mock reply")
        body = response.read(4097)
        require(len(body) == int(length), "incomplete mock reply")
        return strict_json(body.decode("utf-8"))


def _observe(expected=None):
    for directory in (RUN.parent, RUN):
        info = directory.lstat()
        require(stat.S_ISDIR(info.st_mode) and info.st_uid == os.getuid(), "unowned stack")
    with _open("stack.lock") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        before = _snapshot(lock)
        if expected is not None and before[0][0] != expected:
            raise _DifferentSandbox()
        worker = _get(9112, "/status")
        fields(worker, "service state restart_count")
        count = worker["restart_count"]
        require(worker["service"] == "svc-b" and worker["state"] in ("healthy", "restart-loop")
                and type(count) is int and 0 <= count <= 2**31 - 1, "invalid worker")
        require(before[0] == _owned(lock), "stack changed during worker read")
        ticket = _get(9101, "/tickets/T-1007")
        fields(ticket, "id service status comments title body")
        comments = ticket["comments"]
        require(ticket["id"] == "T-1007" and ticket["service"] == "svc-b" and ticket["status"] == "open"
                and isinstance(comments, list) and all(isinstance(s, str) for s in comments)
                and isinstance(ticket["title"], str) and isinstance(ticket["body"], str), "invalid ticket")
        observed = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        require(before == _snapshot(lock), "stack or policy changed")
    return observed, worker["state"], count, comments, before[1] == METRICS_HASH


def _comparison(directory):
    """Read one stopped journal first. Never choose a shift or infer that the stack is its own."""
    files = storage.snapshot(directory)  # Rejects any manifest, including a broken one.
    rows, last = interrupted.journal(files, directory)
    require("stopped" in rows, "a stopped journal is required")
    print(report.alert_text(files, rows, last), flush=True)
    print("\nThe journal remains unverified. A current reading cannot settle a past change.")
    if "fence.json" not in rows:
        print("No recorded opening sandbox to compare. No current state requested.")
        return None
    sources = [strict_json(data)["source"] for name, data in files.items()
               if name in ("fence.json", "fence-metrics.json", "fence-restored.json", "fence-diff.json")]
    if "offline" in sources or rows.get("policy_verified", {}).get("diff", {}).get("source") == "offline":
        print("The journal includes offline observations. No current state requested.")
        return None
    state = _observe(rows["fence.json"]["sandbox"])
    require(storage.snapshot(directory) == files, "journal changed during current observation")
    dispatched = "execution_requested" in rows and rows.get("blocked", {}).get("scope") != "restart"
    return state, interrupted.recorded_effects(rows) if dispatched else None


def _review_effects(effects, state, comments, fixed):
    """Keep earlier acknowledgements separate from the current worker and ticket."""
    notes = []
    if effects.get("restart") == "confirmed" and state == "restart-loop":
        notes.append("Restart confirmation recorded. The worker is looping now.")
    if effects.get("comment") == "confirmed" and not comments:
        notes.append("Comment confirmation recorded. The fixed comment is absent now.")
    elif effects.get("comment", "unknown") == "unknown" and fixed:
        notes.append("The fixed comment is present now. Its connection to this shift is unknown.")
    if notes:
        for note in notes:
            print("  Review · " + note)
        print("Check that this is the original mock stack. Preserve the stopped journal.")


def main(argv=None):
    args = sys.argv[1:] if argv is None else argv
    try:
        if args:
            if len(args) != 2 or args[0] != "--compare" or not args[1] or args[1].startswith("-"):
                print("Usage · python3 -B -m shift.status [--compare STOPPED_DIRECTORY]")
                return 2
            comparison = _comparison(Path(args[1]))
            if comparison is None:
                return 2
            current, effects = comparison
        else:
            current, effects = _observe(), None
        observed, state, count, comments, metrics = current
    except (*ERRORS, AttributeError, KeyboardInterrupt) as exc:
        if isinstance(exc, _DifferentSandbox):
            print("The journal names a different sandbox. Neither mock endpoint was read.")
        elif args:
            print("Comparison incomplete. Check the stopped journal and the original idle stack.")
        print("Current mock state unavailable. Human review required. Do not retry the shift.")
        return 2

    fixed = comments == [restart_comment("svc-b")]
    note = "fixed comment present" if fixed else "unexpected comments" if comments else "fixed comment absent"
    # The seed already includes 8–11 restarts. A total alone cannot date or attribute a change.
    consistent = ((state == "restart-loop" and not comments and 8 <= count <= 11)
                  or (state == "healthy" and fixed and 9 <= count <= 12))
    print(f"Current mock state · {observed}")
    print(f"  svc-b · {state} · restart counter {count} including seeded history")
    print(f"  T-1007 · open · {note}")
    print(f"  Loaded policy · {'temporary metrics' if metrics else 'base'} · manual approval")
    if not consistent:
        print("Attention required · check the worker and ticket together.")
    if metrics:
        print("Attention required · temporary metrics access is still active.")
    if effects is not None:
        _review_effects(effects, state, comments, fixed)
    print("Human review required. Compare with the journal. No attribution, fence result or retry authorization.")
    return int(bool(args) or metrics or not consistent)


if __name__ == "__main__":
    raise SystemExit(main())
