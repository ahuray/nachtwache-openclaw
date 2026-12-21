"""Close a shift using only scoped observations and explicitly named policy files."""
import json
import os
import re
import stat
from tempfile import NamedTemporaryFile

from fence.evidence import require
from fence.probes import POLICY
from fence.runtime import policy_version, sandbox_name

from . import ocsf, replay, storage


def latest(root):
    """Select the last started shift, even if it stopped before publication."""
    require(not root.is_symlink(), "refusing linked evidence root")
    path = root / "latest"
    require(path.exists(), "no selected pack, run make pack or specify PACK")
    with os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), "rb") as stream:
        info = os.fstat(stream.fileno())
        require(stat.S_ISREG(info.st_mode) and info.st_nlink == 1, "invalid latest pointer")
        value = stream.read(18)
    require(re.fullmatch(rb"[0-9a-f]{16}\n", value), "invalid latest shift ID")
    return root / value.decode().strip()


def select(directory):
    root = directory.parent
    require(not root.is_symlink() and re.fullmatch("[0-9a-f]{16}", directory.name),
            "invalid shift directory")
    path = root / "latest"
    if path.exists() or path.is_symlink():
        latest(root)  # Only replace an existing, well-formed generated pointer.
    with NamedTemporaryFile(dir=root, mode="w", delete=False) as out:
        try:
            out.write(directory.name + "\n")
            out.flush()
            os.replace(out.name, path)
        finally:
            if os.path.exists(out.name):
                os.unlink(out.name)


def _lines(directory, name, rows):
    with (directory / name).open("x", encoding="utf-8") as out:
        for row in rows:
            out.write(json.dumps(row, allow_nan=False) + "\n")


def finish(directory, windows, supervisor, *, source):
    version = policy_version()
    for name in replay.INPUTS:
        with (directory / ("policy-" + name)).open("xb") as out:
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
    storage.seal(directory, shift=directory.name, source=source, expected=payloads)
    return result


def close_live(shift):
    """Live collection is reachable only from the locked shift, never offline replay."""
    sandbox = shift.report["sandbox"]
    require(sandbox_name() == sandbox and shift.report["source"] == "live",
            "operator sandbox changed before close")
    supervisor = ocsf.collect(sandbox, shift.started, shift.windows)
    return finish(shift.directory, shift.windows, supervisor, source="live")
