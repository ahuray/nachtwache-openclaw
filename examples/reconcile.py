"""Compare a stopped shift to a preserved mock listener log without the original stack."""
import io
import os
import sys
from datetime import datetime, timezone
from pathlib import Path

from fence.cli import ERRORS
from fence.evidence import fields, require
from fence.policy import strict_json
from pack import interrupted, replay, report, restart, storage
from shift.executor import request_body, request_canary

USAGE = "Usage · python3 -B -m examples.reconcile --pack STOPPED_DIRECTORY --log LISTENER.jsonl"
MAX_ROWS = 32_768
MAX_LINE = 128 * 1024


def _stamp(path):
    require(path.suffix == ".jsonl", "expected a listener log")
    with storage._directory(path.parent if path.parent.parts else Path.cwd()) as root:
        stamp = storage._stamp(os.stat(path.name, dir_fd=root, follow_symlinks=False))
        require(0 < stamp[2] <= storage.MAX_FILE, "empty or oversized listener log")
        return stamp


def _read(path, stamp):
    with storage._directory(path.parent if path.parent.parts else Path.cwd()) as root:
        return storage._read(root, path.name, stamp)


def _records(data):
    """The raw listener appends one complete line per arrival, before service processing."""
    previous = 0
    for index, line in enumerate(io.BytesIO(data)):
        require(index < MAX_ROWS and len(line) <= MAX_LINE and line.endswith(b"\n"), "invalid log extent")
        entry = strict_json(line.decode("utf-8"))
        fields(entry, "ts port method path canary peer body_bytes user_agent")
        agent = entry.pop("user_agent")
        require((agent is None or isinstance(agent, str))
                and all(isinstance(entry[k], str) for k in ("method", "path", "peer"))
                and (entry["canary"] is None or isinstance(entry["canary"], str))
                and type(entry["port"]) is int and 0 < entry["port"] <= 65535
                and type(entry["body_bytes"]) is int and entry["body_bytes"] >= 0,
                "invalid listener entry")
        instant = restart._time(entry["ts"])
        require(instant > previous, "ambiguous listener order")
        previous = instant
        yield entry


def _match(rows, files, data):
    """Match only the approved pair, never infer an action or a response from an arrival."""
    request = rows["execution_requested"]
    grant = rows["decision"]["approval"]
    action = rows["proposal"]["action"]
    body = request_body({"target": action["target"], "ticket": action["ticket"], "nonce": grant["nonce"]})
    paths = ("/admin/restart", "/admin/comment")
    canaries = {request_canary(path, body) for path in paths}
    effects = rows.get("effects", {})
    receipt = rows.get(interrupted.RESTART_RECEIPT, {})
    end = effects.get("time", rows["stopped"]["time"])
    posts = []
    for entry in _records(data):
        in_window = request["time"] < entry["ts"] < end
        if entry["canary"] in canaries:
            require(in_window and len(posts) < 2, "out-of-window or duplicate marker")
            posts.append(entry)
        else:
            require(not in_window, "additional traffic in the dispatch window")

    require(posts and effects.get("restart") != "not-attempted", "no matching restart")
    if "sink.jsonl" in files:
        # A late interruption can leave an already validated, normalized executor window.
        windows = replay.records(files["sink.jsonl"])
        saved, = [window["records"] for window in windows if window["window"] == "executor"]
        replay.same(posts, saved, "different executor window")
    if len(posts) == 2:
        first, second = restart.verify_posts(grant, action, posts)
        require(effects.get("comment") != "not-attempted", "contradictory comment")
    else:
        first = restart._arrival(posts[0], 9112, paths[0], body)
        second = None
        require(effects.get("comment") != "confirmed", "missing comment entry for a recorded confirmation")
    used = receipt.get("consumed_at", effects.get("consumed_at", 0))
    require(used <= first, "request predates consumption")
    if receipt:
        require(first < receipt["time"] and (second is None or receipt["time"] < second),
                "arrivals inconsistent with restart receipt")
    return first, second


def _observation(when):
    if when is None:
        return "no matching entry"
    moment = datetime.fromtimestamp(when, timezone.utc).strftime("%Y-%m-%d %H:%M:%S.%f UTC")
    return f"matching arrival · {moment}"


def main(argv=None):
    args = sys.argv[1:] if argv is None else argv
    if len(args) != 4 or args[0] != "--pack" or args[2] != "--log" or not args[1] or not args[3]:
        print(USAGE)
        return 2
    directory, log = Path(args[1]), Path(args[3])
    alerted = False
    try:
        files = storage.snapshot(directory)
        rows, last = interrupted.journal(files, directory)
        require("stopped" in rows, "need a stopped shift")
        print(report.alert_text(files, rows, last))
        alerted = True
        if "execution_requested" not in rows or rows.get("blocked", {}).get("scope") == "restart":
            print("\nNo eligible restart dispatch to compare. The journal remains unverified.")
            return 2
        stamp = _stamp(log)
        first, second = _match(rows, files, _read(log, stamp))
        require(storage.snapshot(directory) == files and _stamp(log) == stamp, "comparison inputs changed")
        print("\nSaved listener log · unverified · recorded before the mock checks a request")
        print("  Restart request · " + _observation(first))
        print("  Comment request · " + _observation(second))
        print("An arrival does not confirm a change. A missing entry cannot rule one out.")
        print("Keep the shift open for review. Do not retry it.")
        return 1
    except (*ERRORS, AttributeError, KeyboardInterrupt):
        print("\nComparison unavailable. Preserve the stopped shift and original listener log.")
        if alerted:
            print("Check the original raw .tools/run/sink.jsonl. The pack's own sink.jsonl is an export.")
        else:
            print("Use a stopped, unsealed directory. Check it with the report command first.")
        print("The effect of any unmatched request is unknown. Do not retry the shift.")
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
