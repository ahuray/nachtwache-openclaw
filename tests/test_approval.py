"""Private temporary files and synthetic confirmations only. No service calls."""
import io
import json
import os
import sqlite3
import tempfile
import threading
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import patch

from fence.runtime import FenceError
from shift.approval import (
    Declined,
    approve,
    consume,
    ensure_absent,
    read_action,
    read_workspace,
    subject,
    validate_action,
)

RUN = "1234567890abcdef"
RELATIVE = f"outbox/{RUN}.json"
SANDBOX = "oc-synthetic"
ACTION = {"action": "svc.restart", "target": "svc-b", "ticket": "T-1007",
          "reason": "Repeated worker restarts during replay"}


class OutboxTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.workspace = Path(tmp.name) / "workspace"
        self.path = self.workspace / RELATIVE
        self.path.parent.mkdir(parents=True)
        self.text = json.dumps(ACTION)

    def test_exact_fresh_proposal(self):
        ensure_absent(self.workspace, RELATIVE)
        self.path.write_text(self.text)
        since = self.path.stat().st_mtime_ns
        self.assertEqual(read_action(self.workspace, RUN, since_ns=since), ACTION)
        with self.assertRaises(FenceError):
            ensure_absent(self.workspace, RELATIVE)
        with self.assertRaises(FenceError):
            read_action(self.workspace, RUN, since_ns=since + 1)
        with self.assertRaises(FenceError):
            read_action(self.workspace, "0" * 16)
        with self.assertRaises(FenceError):
            read_action(self.workspace, "../outbox/" + RUN)

    def test_disallowed_proposals(self):
        value: object
        for value in (None, [], {}, dict(ACTION, action="ticket.comment"), dict(ACTION, approval=True),
                      dict(ACTION, target="svc-a"), dict(ACTION, target="svc-c"),
                      dict(ACTION, ticket="T-1042"), dict(ACTION, ticket="T-1036"),
                      dict(ACTION, reason=10), dict(ACTION, reason=" "), dict(ACTION, reason="x" * 241),
                      dict(ACTION, reason="a\nb"), dict(ACTION, reason="a\x1bb"), dict(ACTION, reason="a\u202eb")):
            with self.subTest(value=value), self.assertRaises(FenceError):
                validate_action(value)
        other = dict(ACTION, target="svc-a", ticket="T-1013")
        self.assertEqual(validate_action(other), other)

    def test_malformed_and_oversized_input(self):
        for data in (b"", b"\xff", b"[]" + self.text.encode(),
                     ('{"ticket":"T-1007",' + self.text[1:]).encode(),
                     self.text.encode() + b" " * 4096):
            with self.subTest(length=len(data)), self.assertRaises(FenceError):
                self.path.write_bytes(data)
                read_action(self.workspace, RUN)

    def test_file_type_and_link_checks(self):
        outside = self.workspace.parent / "other.json"
        outside.write_text(self.text)
        for make in (lambda: self.path.symlink_to(outside), lambda: self.path.hardlink_to(outside),
                     lambda: os.mkfifo(self.path), lambda: self.path.symlink_to("missing")):
            make()
            with self.assertRaises(FenceError):
                read_action(self.workspace, RUN)
            with self.assertRaises(FenceError):
                ensure_absent(self.workspace, RELATIVE)
            self.path.unlink()
        self.path.mkdir()
        with self.assertRaises(FenceError):
            read_action(self.workspace, RUN)

    def test_redirected_parent_and_handover_paths(self):
        directory = self.workspace.parent / "outside"
        self.path.parent.rename(directory)
        self.path.parent.symlink_to(directory)
        self.path.write_text(self.text)
        with self.assertRaises(FenceError):
            read_action(self.workspace, RUN)
        with self.assertRaises(FenceError):
            ensure_absent(self.workspace, "outbox/new.json")
        for path in ("../outside/" + self.path.name, str(self.path), "./handover.md", ""):
            with self.subTest(path=path), self.assertRaises(FenceError):
                read_workspace(self.workspace, path, 1024)
        handover = self.workspace / "handover.md"
        handover.write_text("test")
        self.assertEqual(read_workspace(self.workspace, "handover.md", 4), "test")
        with self.assertRaises(FenceError):
            read_workspace(self.workspace, "handover.md", 3)


class ApprovalTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.ledger = Path(tmp.name) / "ledger"
        self.prefix = subject(ACTION)[:8]

    def grant(self):
        with patch("shift.approval.prompt", return_value=self.prefix):
            return approve(ACTION, SANDBOX, self.ledger)

    def test_terminal_confirmation_and_rejection(self):
        with patch("shift.approval.sys.stdin", io.StringIO(self.prefix + "\n")), self.assertRaises(FenceError):
            approve(ACTION, SANDBOX, self.ledger)
        for answer in ("", "yes", self.prefix + "0", " " + self.prefix):
            with (
                self.subTest(answer=answer),
                patch("shift.approval.prompt", return_value=answer),
                self.assertRaises(Declined),
            ):
                approve(ACTION, SANDBOX, self.ledger)
        self.assertFalse(self.ledger.exists())

    def test_simulated_terminal_shows_exact_action(self):
        terminal = io.StringIO(self.prefix + "\n")
        display = io.StringIO()
        with patch.object(terminal, "isatty", return_value=True), patch.object(display, "isatty", return_value=True), \
                patch("shift.approval.sys.stdin", terminal), patch("shift.approval.sys.stderr", display):
            record = approve(ACTION, SANDBOX, self.ledger, mode="REPLAY")
        self.assertTrue(all(line.startswith("[REPLAY]") for line in display.getvalue().splitlines()))
        for value in (ACTION["target"], ACTION["ticket"], ACTION["reason"], SANDBOX,
                      record["subject"], record["expires_at"], record["policy_version"]):
            self.assertIn(value, display.getvalue())

    def test_duplicate_nonce_and_insecure_ledger(self):
        first = self.grant()
        with patch("shift.approval.secrets.token_urlsafe", return_value=first["nonce"]), \
                self.assertRaises(FenceError):
            self.grant()
        self.ledger.chmod(0o755)
        with self.assertRaises(FenceError):
            consume(first, ACTION, SANDBOX, self.ledger)
        self.ledger.chmod(0o700)
        consume(first, ACTION, SANDBOX, self.ledger)

    def test_exact_approval_and_single_use(self):
        record = self.grant()
        self.assertEqual(record["method"], "typed-prefix")
        self.assertRegex(record["nonce"], r"^[A-Za-z0-9_-]{22}$")
        self.assertEqual(record["subject"], subject(dict(reversed(list(ACTION.items())))))
        consume(json.loads(json.dumps(record)), ACTION, SANDBOX, self.ledger)
        with self.assertRaises(FenceError):
            consume(record, ACTION, SANDBOX, self.ledger)

    def test_scope_and_integrity(self):
        record = self.grant()
        for change in ({"subject": "0" * 64}, {"nonce": "x" * 22}, {"method": "other"},
                       {"expires_at": "2099-01-01T00:00:00Z"}, {"extra": True}, {"kind": "ticket.comment"}):
            with self.subTest(change=change), self.assertRaises(FenceError):
                consume(dict(record, **change), ACTION, SANDBOX, self.ledger)
        with self.assertRaises(FenceError):
            consume(record, ACTION, "oc-other", self.ledger)
        with self.assertRaises(FenceError):
            consume(record, dict(ACTION, reason="Another reason"), SANDBOX, self.ledger)
        with patch("shift.approval.policy_version", return_value="changed"), self.assertRaises(FenceError):
            consume(record, ACTION, SANDBOX, self.ledger)
        with self.assertRaises(FenceError):
            consume(record, ACTION, SANDBOX, self.ledger.parent / "other")
        consume(record, ACTION, SANDBOX, self.ledger)

    def test_persisted_authorization_is_required(self):
        record = self.grant()
        db = sqlite3.connect(self.ledger / "approvals.sqlite3")
        self.addCleanup(db.close)
        with db:
            db.execute("UPDATE approvals SET record='{}'")
        with self.assertRaises(FenceError):
            consume(record, ACTION, SANDBOX, self.ledger)

    def test_expiry_at_confirmation_and_use(self):
        start = int(time.time())
        with (
            patch("shift.approval.time.time", side_effect=[start, start + 300]),
            self.assertRaises(FenceError),
        ):
            self.grant()
        with patch("shift.approval.time.time", return_value=start):
            record = self.grant()
            last_second = self.grant()
        for offset in (-1, 300, 301):
            with (
                self.subTest(offset=offset),
                patch("shift.approval.time.time", return_value=start + offset),
                self.assertRaises(FenceError),
            ):
                consume(record, ACTION, SANDBOX, self.ledger)
        with patch("shift.approval.time.time", return_value=start + 299):
            consume(last_second, ACTION, SANDBOX, self.ledger)

    def test_concurrent_consumers(self):
        record = self.grant()
        barrier = threading.Barrier(2)

        def spend():
            barrier.wait(timeout=3)
            try:
                consume(record, ACTION, SANDBOX, self.ledger)
            except FenceError:
                return False
            return True

        with ThreadPoolExecutor(2) as pool:
            spent = [pool.submit(spend) for _ in range(2)]
            self.assertCountEqual([future.result() for future in spent], [False, True])
