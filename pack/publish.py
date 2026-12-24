"""Close a shift using only scoped observations and explicitly named policy files."""
import fcntl
import json
import os
import re
import stat
from tempfile import NamedTemporaryFile

from fence.cli import ERRORS
from fence.evidence import require
from fence.probes import POLICY
from fence.runtime import policy_version, sandbox_name
from shift.interrupts import defer_interrupts

from . import ocsf, replay, storage


def latest(root):
    """Read the selected shift. Never fall back to a passing or synthetic run."""
    return _pointer(root, "latest")


def _pointer(root, name):
    require(not root.is_symlink(), "refusing linked evidence root")
    path = root / name
    require(path.exists(), "no selected pack, run make pack or specify PACK")
    with os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), "rb") as stream:
        info = os.fstat(stream.fileno())
        require(stat.S_ISREG(info.st_mode) and info.st_nlink == 1, "invalid latest pointer")
        value = stream.read(18)
    require(re.fullmatch(rb"[0-9a-f]{16}\n", value), "invalid latest shift ID")
    return root / value.decode().strip()


def _write_pointer(directory, name):
    root = directory.parent
    path = root / name
    if path.exists() or path.is_symlink():
        _pointer(root, name)  # Only replace an existing, well-formed generated pointer.
    with NamedTemporaryFile(dir=root, mode="w", delete=False) as out:
        try:
            out.write(directory.name + "\n")
            out.flush()
            os.fsync(out.fileno())
            os.replace(out.name, path)
        finally:
            if os.path.exists(out.name):
                os.unlink(out.name)


def _can_select_demo(directory, fd):
    """Only take over an empty checkout or a fully verified synthetic selection."""
    root = directory.parent
    if not os.path.lexists(root / "latest"):
        # A missing pointer alongside existing runs is a recovery issue.
        with os.scandir(fd) as entries:
            return all(entry.name == directory.name for entry in entries)
    try:
        previous = latest(root)
        return replay.verify(previous)["source"] == "synthetic" and latest(root) == previous
    except (*ERRORS, AttributeError, AssertionError):
        # A bad pointer, incomplete shift or failed verification stays visible.
        return False


def select(directory, *, rehearsal=False):
    """Serialize live and rehearsal selection, including the check of the old run."""
    require(re.fullmatch("[0-9a-f]{16}", directory.name), "invalid shift directory")
    with storage._directory(directory.parent) as fd:
        fcntl.flock(fd, fcntl.LOCK_EX)
        if rehearsal:
            replace = _can_select_demo(directory, fd)
            _write_pointer(directory, "last-demo")
            if not replace:
                os.fsync(fd)
                return
        _write_pointer(directory, "latest")
        os.fsync(fd)


def select_rehearsal(directory):
    select(directory, rehearsal=True)


def _lines(directory, name, rows):
    # Missing exports can be explained in an alert. A truncated file is
    # contradictory evidence. Finish this one local stream before stopping.
    with defer_interrupts(), (directory / name).open("x", encoding="utf-8") as out:
        for row in rows:
            out.write(json.dumps(row, allow_nan=False) + "\n")


def finish(directory, windows, supervisor, *, source):
    version = policy_version()
    for name in replay.INPUTS:
        with defer_interrupts(), (directory / ("policy-" + name)).open("xb") as out:
            out.write((POLICY / name).read_bytes())
    for key, name in replay.STREAMS.items():
        _lines(
            directory,
            name,
            ({"window": w, "records": data[key]} for w, data in windows.items() if key in data),
        )
    _lines(directory, "supervisor.jsonl", supervisor)
    payloads = storage.snapshot(directory)
    result = replay.check(directory.name, source, payloads)
    require(policy_version() == version, "policy changed during pack creation")
    # Only the bounded local publication is protected. The checks and
    # supervisor collection above remain interruptible.
    with defer_interrupts():
        storage.seal(directory, shift=directory.name, source=source, expected=payloads)
    return result


def close_live(shift):
    """Live collection is reachable only from the locked shift, never offline replay."""
    sandbox = shift.report["sandbox"]
    require(sandbox_name() == sandbox and shift.report["source"] == "live",
            "operator sandbox changed before close")
    supervisor = ocsf.collect(sandbox, shift.started, shift.windows)
    return finish(shift.directory, shift.windows, supervisor, source="live")
