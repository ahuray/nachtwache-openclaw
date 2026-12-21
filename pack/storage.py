"""Bounded, offline snapshots of flat Nachtwache packs. No evidence replay here."""
import hashlib
import io
import json
import os
import re
import secrets
import stat
from contextlib import ExitStack, contextmanager
from pathlib import Path

from fence.evidence import require
from fence.policy import strict_json
from fence.runtime import FenceError, policy_version

LEGACY_SCHEMA = "nachtwache.pack.v1"
SCHEMA = "nachtwache.pack.v2"
MANIFEST = "manifest.json"
MAX_MANIFEST = 64 * 1024
MAX_FILES = 64
MAX_FILE = 8 * 1024 * 1024
MAX_TOTAL = 32 * 1024 * 1024
_NAME = re.compile(r"[a-z0-9][a-z0-9-]*(?:\.[a-z0-9][a-z0-9-]*)*\.(?:json|jsonl|md|yaml)")


@contextmanager
def _directory(directory):
    # O_NOFOLLOW only checks the final component of each open. Walk every
    # component and keep all file operations relative to the pinned directory.
    try:
        parts = Path(directory).parts
        require(parts and ".." not in parts, "invalid pack path")
        with ExitStack() as stack:
            root = None
            for part in parts:
                root = os.open(part, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=root)
                stack.callback(os.close, root)
            yield root
    except (OSError, TypeError, ValueError):
        raise FenceError("cannot access evidence pack safely") from None


def _stamp(info):
    require(stat.S_ISREG(info.st_mode) and info.st_nlink == 1,
            "expected regular pack files without links")
    return info.st_dev, info.st_ino, info.st_size, info.st_ctime_ns, info.st_mtime_ns


def _inventory(root, *, skip=None):
    files = {}
    total = 0
    with os.scandir(root) as entries:
        for entry in entries:
            name = entry.name
            if name == skip:
                continue
            require(len(name) <= 128 and _NAME.fullmatch(name), "invalid pack filename")
            info = entry.stat(follow_symlinks=False)
            files[name] = _stamp(info)
            if name == MANIFEST:
                require(info.st_size <= MAX_MANIFEST, "oversized manifest.json")
            else:
                total += info.st_size
                require(info.st_size <= MAX_FILE and total <= MAX_TOTAL, "oversized pack payload")
                require(len(files) - (MANIFEST in files) <= MAX_FILES, "too many pack files")
    require(files.keys() - {MANIFEST}, "empty evidence pack")
    return files


def _read(root, name, stamp):
    flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_NOCTTY
    with os.fdopen(os.open(name, flags, dir_fd=root), "rb") as stream:
        info = os.fstat(stream.fileno())
        require(_stamp(info) == stamp, "pack file replaced")
        data = stream.read(info.st_size + 1)
        require(len(data) == info.st_size and _stamp(os.fstat(stream.fileno())) == stamp,
                "pack file changed during read")
        return data


def _metadata(shift, source):
    require(isinstance(shift, str) and re.fullmatch("[0-9a-f]{16}", shift), "invalid shift ID")
    require(source in ("live", "synthetic"), "invalid pack source")
    return {"schema": SCHEMA, "shift": shift, "source": source, "policy_version": policy_version()}


def _manifest(data, names):
    try:
        manifest = strict_json(data.decode("utf-8"))
    except ValueError:
        raise FenceError("invalid JSON in manifest.json") from None
    require(isinstance(manifest, dict)
            and set(manifest) == {"schema", "shift", "source", "policy_version", "files"},
            "unexpected manifest fields")
    metadata = _metadata(manifest["shift"], manifest["source"])
    require(manifest["schema"] in (LEGACY_SCHEMA, SCHEMA), "unsupported pack schema")
    require(manifest["policy_version"] == metadata["policy_version"], "policy_version mismatch")
    hashes = manifest["files"]
    require(isinstance(hashes, dict) and hashes.keys() == names, "missing or unexpected pack files")
    require(all(isinstance(h, str) and re.fullmatch("[0-9a-f]{64}", h) for h in hashes.values()),
            "invalid SHA-256 digest in manifest.json")
    return manifest


def _syntax(name, data):
    try:
        if name.endswith(".jsonl"):
            for line in io.BytesIO(data):
                strict_json(line.decode("utf-8"))
        elif name.endswith(".json"):
            strict_json(data.decode("utf-8"))
        else:
            data.decode("utf-8")
    except ValueError:
        raise FenceError(f"invalid UTF-8 or JSON in {name}") from None


def _snapshot(root, *, sealed):
    files = _inventory(root)
    names = files.keys() - {MANIFEST}
    if sealed:
        require(MANIFEST in files, "missing manifest.json")
        manifest = _manifest(_read(root, MANIFEST, files[MANIFEST]), names)
    else:
        require(MANIFEST not in files, "manifest.json already exists")
        manifest = None

    payloads = {name: _read(root, name, files[name]) for name in sorted(names)}
    if sealed:
        for name, data in payloads.items():
            require(hashlib.sha256(data).hexdigest() == manifest["files"][name],
                    f"SHA-256 mismatch for {name}")
    for name, data in payloads.items():
        _syntax(name, data)
    require(_inventory(root) == files, "pack changed during snapshot")
    return manifest, payloads, files


def snapshot(directory: Path) -> dict[str, bytes]:
    """Capture unsealed inputs for the caller's semantic checks."""
    with _directory(directory) as root:
        return _snapshot(root, sealed=False)[1]


def seal(directory: Path, *, shift: str, source: str, expected: dict[str, bytes] | None = None) -> None:
    """Publish a complete manifest last, without replacing an earlier one."""
    with _directory(directory) as root:
        manifest = _metadata(shift, source)
        _, payloads, files = _snapshot(root, sealed=False)
        require(expected is None or expected == payloads, "pack changed since validation")
        manifest["files"] = {name: hashlib.sha256(data).hexdigest() for name, data in payloads.items()}
        encoded = (json.dumps(manifest, indent=2, sort_keys=True) + "\n").encode()
        require(len(encoded) <= MAX_MANIFEST, "oversized manifest.json")

        # link() atomically fails if another writer already published. A
        # partial write can never appear at the final manifest path.
        temp = ".manifest-" + secrets.token_hex(16)
        fd = os.open(temp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600, dir_fd=root)
        try:
            with os.fdopen(fd, "wb") as stream:
                stream.write(encoded)
                stream.flush()
                os.fsync(stream.fileno())
                stamp = _stamp(os.fstat(stream.fileno()))
            require(_inventory(root, skip=temp) == files, "pack changed before publication")
            require(_stamp(os.stat(temp, dir_fd=root, follow_symlinks=False)) == stamp,
                    "manifest replaced before publication")
            os.link(temp, MANIFEST, src_dir_fd=root, dst_dir_fd=root, follow_symlinks=False)
        finally:
            os.unlink(temp, dir_fd=root)
        os.fsync(root)


def load(directory: Path) -> tuple[dict, dict[str, bytes]]:
    """Verify every hash before parsing payloads. Replay only the returned bytes."""
    with _directory(directory) as root:
        manifest, payloads, _ = _snapshot(root, sealed=True)
        return manifest, payloads
