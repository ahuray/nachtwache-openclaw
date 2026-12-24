"""Host-only approval of a mock restart or a separate read-only metrics rule."""
import hashlib
import json
import os
import re
import secrets
import sqlite3
import stat
import sys
import termios
import time
from contextlib import ExitStack, closing, contextmanager
from datetime import datetime, timezone
from functools import partial
from pathlib import Path

from fence.policy import action_policy, strict_json, validate_policy
from fence.probes import POLICY
from fence.runtime import FenceError, policy_version
from mock.admin import restart_comment


class Declined(FenceError):
    """The operator did not confirm the requested change."""


class InvalidConfirmation(Declined):
    """Stop review without recording an intentional decline or any input."""

    def __init__(self, *, eof=False):
        self.reason = "end_of_input" if eof else "invalid_input"
        super().__init__("approval input ended" if eof else "invalid confirmation")


class Expired(FenceError):
    """A grant missed its deadline before issue or consumption."""

    reason = "expired"


@contextmanager
def _parent(workspace, relative):
    # Walk from the trusted workspace root by directory descriptor. A mirror
    # rename cannot redirect an already opened descriptor into another tree.
    parts = relative.split("/")
    if not all(re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9._-]*", p) for p in parts):
        raise FenceError("invalid workspace path")
    with ExitStack() as stack:
        parent = None
        for directory in (workspace, *parts[:-1]):
            parent = os.open(directory, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=parent)
            stack.callback(os.close, parent)
        yield parent, parts[-1]


def ensure_absent(workspace: Path, relative: str):
    """Reject pre-existing outputs, including broken links, before a fresh turn."""
    try:
        with _parent(workspace, relative) as (parent, name):
            os.stat(name, dir_fd=parent, follow_symlinks=False)
    except FileNotFoundError:
        return
    except OSError as exc:
        raise FenceError("cannot inspect workspace output") from exc
    raise FenceError("workspace output already exists")


def read_workspace(workspace: Path, relative: str, limit: int, *, since_ns=None) -> str:
    """Read one stable UTF-8 snapshot without following links or waiting on pipes."""
    if type(limit) is not int or limit <= 0:
        raise FenceError("invalid file size limit")
    try:
        with _parent(workspace, relative) as (parent, name):
            info = os.stat(name, dir_fd=parent, follow_symlinks=False)
            if (not stat.S_ISREG(info.st_mode) or info.st_nlink != 1
                    or not 0 < info.st_size <= limit
                    or (since_ns is not None and info.st_mtime_ns < since_ns)):
                raise FenceError("unsafe, empty, oversized or stale workspace output")
            fd = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=parent)
            with os.fdopen(fd, "rb") as file:
                if not os.path.samestat(info, os.fstat(fd)):
                    raise FenceError("workspace output replaced")
                data = file.read(limit + 1)
                after = os.fstat(fd)
                if (len(data) != info.st_size or after.st_size != info.st_size
                        or after.st_ctime_ns != info.st_ctime_ns or after.st_nlink != 1):
                    raise FenceError("workspace output changed during read")
                return data.decode("utf-8")
    except (OSError, UnicodeError) as exc:
        raise FenceError("missing or unreadable workspace output") from exc


def validate_action(action):
    if (type(action) is not dict or set(action) != {"action", "target", "ticket", "reason"}
            or any(type(v) is not str for v in action.values())
            or action["action"] != "svc.restart"):
        raise FenceError("expected a single restart proposal")
    try:
        tickets = action_policy(POLICY)["svc.restart"]["tickets_by_target"]
    except (OSError, ValueError) as exc:
        raise FenceError("missing or invalid action policy") from exc
    if action["ticket"] not in tickets.get(action["target"], ()):
        raise FenceError("unapproved service and ticket combination")
    reason = action["reason"]
    if not 1 <= len(reason) <= 240 or not reason.isprintable() or reason != reason.strip():
        raise FenceError("expected a short, single-line reason")
    return action


def read_action(workspace: Path, run: str, *, since_ns=None) -> dict:
    if not isinstance(run, str) or not re.fullmatch("[0-9a-f]{16}", run):
        raise FenceError("invalid run ID")
    text = read_workspace(workspace, f"outbox/{run}.json", 4096, since_ns=since_ns)
    try:
        return validate_action(strict_json(text))
    except ValueError as exc:
        raise FenceError("malformed restart proposal") from exc


def _canonical(obj):
    return json.dumps(obj, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)


def subject(action):
    return hashlib.sha256(_canonical(validate_action(action)).encode("utf-8")).hexdigest()


def _utc(seconds):
    return datetime.fromtimestamp(seconds, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _current_version():
    try:
        validate_policy(POLICY)
        return policy_version()
    except (OSError, ValueError) as exc:
        raise FenceError("cannot establish the approved policy revision") from exc


def _record(action, sandbox, nonce, issued):
    if not isinstance(sandbox, str) or not re.fullmatch("oc-[a-z0-9-]{1,128}", sandbox):
        raise FenceError("invalid operator sandbox")
    version = _current_version()
    digest = subject(action)
    return {
        "kind": "svc.restart",
        "method": "typed-prefix",
        "subject": digest,
        "sandbox": sandbox,
        "summary": f"Restart {action['target']} for {action['ticket']}",
        "policy_version": version,
        "nonce": nonce,
        "issued_at": _utc(issued),
        "expires_at": _utc(issued + 300),
    }


def _policy_record(candidate, nonce, issued):
    from fence.revision import validate_candidate

    return dict(validate_candidate(candidate), kind="policy.add_rule", method="typed-prefix",
                summary="Allow /usr/bin/curl REST read-only GET HEAD OPTIONS host.openshell.internal:9104",
                nonce=nonce, issued_at=_utc(issued), expires_at=_utc(issued + 300))


def _current_policy_record(candidate, nonce, issued):
    record = _policy_record(candidate, nonce, issued)
    if record["policy_version"] != _current_version():
        raise FenceError("candidate policy revision changed")
    return record


def _nonce(record):
    # 16 bytes encode to 22 unpadded base64url characters, with four zero pad bits.
    if (type(record) is not dict or not isinstance(record.get("nonce"), str)
            or not re.fullmatch("[a-zA-Z0-9_-]{21}[AQgw]", record["nonce"])):
        raise FenceError("invalid approval nonce")
    return record["nonce"]


def _validate_record(record, build):
    """Reconstruct a historical record without consulting the ledger or clock."""
    nonce = _nonce(record)
    try:
        start = datetime.strptime(record["issued_at"], "%Y-%m-%dT%H:%M:%SZ")
        issued = int(start.replace(tzinfo=timezone.utc).timestamp())
        expected = build(nonce, issued)
    except (KeyError, TypeError, ValueError, OSError, OverflowError) as exc:
        raise FenceError("invalid approval record") from exc
    if record != expected:
        raise FenceError("approval does not match the requested change or five-minute window")
    return issued


def validate_restart_record(record, action, sandbox) -> int:
    """Return the issuance time of an exact historical restart grant."""
    return _validate_record(record, partial(_record, action, sandbox))


def validate_policy_record(record, candidate):
    """Check the exact historical binding and duration, without granting authority."""
    _validate_record(record, partial(_policy_record, candidate))
    return record


def approval_code(record):
    """Bind the typed prefix to the whole record. Its random nonce makes each code fresh."""
    return hashlib.sha256(_canonical(record).encode("utf-8")).hexdigest()[:8]


def _discard_pending_input():
    """Text entered before this prompt cannot answer it, not even as a decline."""
    try:
        termios.tcflush(sys.stdin.fileno(), termios.TCIFLUSH)
    except (termios.error, OSError, ValueError) as exc:
        raise FenceError("cannot clear earlier terminal input") from exc


def require_terminal():
    if not sys.stdin.isatty() or not sys.stderr.isatty():
        raise FenceError("manual approval requires an interactive terminal")


def prompt(record, action, mode):
    """No piped confirmations or CLI overrides. Quote the untrusted reason."""
    require_terminal()
    lines = ("Mock action approval (typed prefix)",
             f"{record['summary']} in {record['sandbox']}",
             f"Then add this fixed ticket comment: {restart_comment(action['target'])}",
             f"Agent reason (untrusted)  {json.dumps(action['reason'])}",
             "Declining skips both the restart and the comment.",
             f"Policy  {record['policy_version']}",
             f"Approval expires  {record['expires_at']}  ·  single use",
             f"Action SHA-256  {record['subject']}")
    return _read_prefix(record, lines, mode)


def policy_prompt(record, mode):
    require_terminal()
    lines = ("T-1013 · temporary metrics policy approval (typed-prefix fallback)",
             record["summary"],
             "The runner permits one operator retry. Declining keeps metrics closed.",
             "The rule stays active until the base policy is restored.",
             f"Sandbox  {record['sandbox']}", f"Chunk  {record['chunk_id']}",
             f"Policy version  {record['policy_version']}", f"Base hash  {record['base_hash']}",
             f"Approval expires  {record['expires_at']}  ·  single use",
             f"Narrow candidate SHA-256  {record['subject']}")
    return _read_prefix(record, lines, mode)


def _read_prefix(record, lines, mode):
    lines += (f"Approval code  {approval_code(record)}  ·  new for every prompt",
              "Enter alone declines. Invalid input or EOF stops the shift.",
              "To approve, type the approval code, then press Enter. ")
    _discard_pending_input()
    print("\n".join(f"[{mode}] {line}" for line in lines), end="", file=sys.stderr, flush=True)
    # A prefix without Enter (including EOF after eight characters) is not
    # confirmation. Drain oversized lines in bounded chunks before stopping.
    answer = sys.stdin.readline(128)
    if answer.endswith("\n"):
        return answer[:-1]
    if len(answer) < 128:
        raise InvalidConfirmation(eof=True)
    while answer and not answer.endswith("\n"):
        answer = sys.stdin.readline(128)
    raise InvalidConfirmation()


@contextmanager
def _ledger(directory):
    """SQLite commits happen before the executor receives permission to act."""
    try:
        directory.mkdir(mode=0o700, parents=True, exist_ok=True)
        info = directory.lstat()
        path = directory / "approvals.sqlite3"
        if (not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid()
                or info.st_mode & 0o077 or path.is_symlink()):
            raise FenceError("approval ledger requires a private host directory")
        with closing(sqlite3.connect(path)) as db, db:
            db.execute("CREATE TABLE IF NOT EXISTS approvals ("
                       "nonce TEXT PRIMARY KEY, record TEXT NOT NULL, issued INTEGER NOT NULL, used INTEGER)")
            yield db
    except (OSError, sqlite3.Error) as exc:
        raise FenceError("approval ledger unavailable or duplicate nonce") from exc


def _check(record, build, nonce, issued):
    if record != build(nonce, issued):
        raise FenceError("approval does not match the change, sandbox or current policy")
    now = int(time.time())
    if now < issued:
        raise FenceError("approval clock moved backwards")
    if now >= issued + 300:
        raise Expired("approval expired")
    return now


def check_deadline(grant, at):
    """Keep the live decision and dispatch journal inside the grant window."""
    expires = datetime.fromisoformat(grant["expires_at"].replace("Z", "+00:00")).timestamp()
    if at >= expires:
        raise Expired("approval expired")
    if at < expires - 300:
        raise FenceError("approval clock moved backwards")


def _issue(ledger, build, confirm, declined):
    nonce, issued = secrets.token_urlsafe(16), int(time.time())
    record = build(nonce, issued)
    typed = confirm(record)
    if typed == "":
        raise Declined(declined)
    if typed != approval_code(record):
        raise InvalidConfirmation()
    with _ledger(ledger) as db:
        _check(record, build, nonce, issued)
        db.execute("INSERT INTO approvals(nonce, record, issued) VALUES (?, ?, ?)",
                   (nonce, _canonical(record), issued))
    return record


def _consume(approval, ledger, build):
    """Spend exactly one persisted approval, even under concurrent execution."""
    nonce = _nonce(approval)
    with _ledger(ledger) as db:
        db.execute("BEGIN IMMEDIATE")
        row = db.execute("SELECT record, issued FROM approvals WHERE nonce=? AND used IS NULL",
                         (nonce,)).fetchone()
        if row is None:
            raise FenceError("approval missing or already used")
        now = _check(approval, build, nonce, row[1])
        if _canonical(approval) != row[0]:
            raise FenceError("approval differs from the persisted record")
        db.execute("UPDATE approvals SET used=? WHERE nonce=?", (now, nonce))
    return now


def approve(action, sandbox, ledger: Path, *, mode="MOCK") -> dict:
    return _issue(ledger, partial(_record, action, sandbox),
                  lambda record: prompt(record, action, mode), "restart declined")


def consume(approval, action, sandbox, ledger: Path) -> int:
    return _consume(approval, ledger, partial(_record, action, sandbox))


def approve_policy(candidate, ledger: Path, *, mode) -> dict:
    return _issue(ledger, partial(_current_policy_record, candidate),
                  lambda record: policy_prompt(record, mode), "metrics policy declined")


def consume_policy(record, candidate, ledger: Path) -> int:
    """Return the committed usage timestamp in UTC epoch seconds."""
    return _consume(record, ledger, partial(_current_policy_record, candidate))
