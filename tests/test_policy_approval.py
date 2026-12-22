"""Synthetic terminal and private approval ledger. No gateway or service calls."""
import io
import tempfile
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import patch

from fence.revision import BASE_HASH, candidate
from fence.runtime import FenceError
from shift import approval

SANDBOX = "oc-synthetic"
NONCE = "A" * 22
START = 1_800_000_000
CHUNK = "11111111-1111-4111-8111-111111111111"
ACTION = {"action": "svc.restart", "target": "svc-b", "ticket": "T-1007", "reason": "Restart loop"}


class PolicyApprovalTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.ledger = Path(tmp.name) / "approvals"
        self.candidate = candidate(SANDBOX, CHUNK, BASE_HASH)
        # The same code a prompt shows for this nonce and time.
        self.code = approval.approval_code(approval._policy_record(self.candidate, NONCE, START))

    def grant(self):
        with patch("shift.approval.policy_prompt", side_effect=lambda record, mode: approval.approval_code(record)):
            return approval.approve_policy(self.candidate, self.ledger, mode="REPLAY")

    def test_terminal_shows_exact_candidate(self):
        terminal = io.StringIO(self.code + "\n")
        display = io.StringIO()
        with (patch.object(terminal, "isatty", return_value=True),
              patch.object(display, "isatty", return_value=True),
              patch("shift.approval._discard_pending_input") as discard,
              patch("shift.approval.secrets.token_urlsafe", return_value=NONCE),
              patch("shift.approval.time.time", return_value=START),
              patch("shift.approval.sys.stdin", terminal), patch("shift.approval.sys.stderr", display)):
            record = approval.approve_policy(self.candidate, self.ledger, mode="REPLAY")
        discard.assert_called_once_with()
        self.assertEqual(record["kind"], "policy.add_rule")
        self.assertEqual(record["method"], "typed-prefix")
        self.assertTrue(all(line.startswith("[REPLAY]") for line in display.getvalue().splitlines()))
        for value in (*self.candidate.values(), record["expires_at"], "T-1013", "typed-prefix fallback", self.code,
                      "/usr/bin/curl", "REST", "read-only", "GET HEAD OPTIONS", "host.openshell.internal:9104"):
            self.assertIn(value, display.getvalue())
        self.assertEqual(approval.validate_policy_record(record, self.candidate), record)

    def test_terminal_required_and_decline(self):
        with patch("shift.approval.sys.stdin", io.StringIO(self.code + "\n")), self.assertRaises(FenceError):
            approval.approve_policy(self.candidate, self.ledger, mode="REPLAY")
        # The reviewed replacement always has the same hash. It must never confirm.
        for text in ("", "yes", self.code + "1", self.code[:-1], " " + self.code, self.candidate["subject"][:8]):
            with (self.subTest(answer=text), patch("shift.approval.secrets.token_urlsafe", return_value=NONCE),
                  patch("shift.approval.time.time", return_value=START), patch("shift.approval.policy_prompt", return_value=text),
                  self.assertRaises(approval.Declined)):
                approval.approve_policy(self.candidate, self.ledger, mode="REPLAY")
        self.assertFalse(self.ledger.exists())

    def test_bad_candidate_never_reaches_human_review(self):
        for key, value in (("subject", "0" * 64), ("base_hash", "a" * 64),
                           ("chunk_id", "invalid\nchunk"), ("policy_version", "old"), ("extra", True)):
            with self.subTest(field=key), patch("shift.approval.policy_prompt") as prompt:
                with self.assertRaises(FenceError):
                    approval.approve_policy(dict(self.candidate, **{key: value}), self.ledger, mode="REPLAY")
                prompt.assert_not_called()
        self.assertFalse(self.ledger.exists())

    def test_scope_and_record_integrity(self):
        record = self.grant()
        for key in record:
            incomplete = record.copy()
            del incomplete[key]
            with self.subTest(missing=key), self.assertRaises(FenceError):
                approval.validate_policy_record(incomplete, self.candidate)
        for key, value in (("subject", "0" * 64), ("base_hash", "a" * 64), ("sandbox", "oc-other"),
                           ("chunk_id", CHUNK.replace("1", "2")), ("policy_version", "sha256:" + "d" * 64),
                           ("kind", "svc.restart"), ("method", "passkey"), ("summary", "other"),
                           ("nonce", "x" * 22), ("issued_at", False), ("expires_at", record["issued_at"]),
                           ("expires_at", "2099-01-01T00:00:00Z"), ("extra", True)):
            changed = dict(record, **{key: value})
            with self.subTest(field=key), self.assertRaises(FenceError):
                approval.validate_policy_record(changed, self.candidate)
            with self.subTest(spend=key), self.assertRaises(FenceError):
                approval.consume_policy(changed, self.candidate, self.ledger)
        for other in (candidate("oc-other", CHUNK, BASE_HASH), dict(self.candidate, base_hash="a" * 64),
                      candidate(SANDBOX, CHUNK.replace("1", "2"), BASE_HASH)):
            with self.subTest(candidate=other), self.assertRaises(FenceError):
                approval.consume_policy(record, other, self.ledger)
        with patch("shift.approval.policy_version", return_value="changed"), self.assertRaises(FenceError):
            approval.consume_policy(record, self.candidate, self.ledger)
        approval.consume_policy(record, self.candidate, self.ledger)

    def test_review_must_still_match_when_confirmed(self):
        def changed(record, mode):
            self.candidate["base_hash"] = "c" * 64
            return approval.approval_code(record)

        with patch("shift.approval.policy_prompt", side_effect=changed), self.assertRaises(FenceError):
            approval.approve_policy(self.candidate, self.ledger, mode="REPLAY")

    def test_policy_and_restart_are_not_interchangeable(self):
        policy = self.grant()
        with patch("shift.approval.prompt", side_effect=lambda record, *_: approval.approval_code(record)):
            restart = approval.approve(ACTION, SANDBOX, self.ledger)
        with self.assertRaises(FenceError):
            approval.consume_policy(restart, self.candidate, self.ledger)
        with self.assertRaises(FenceError):
            approval.consume(policy, ACTION, SANDBOX, self.ledger)
        approval.consume_policy(policy, self.candidate, self.ledger)
        approval.consume(restart, ACTION, SANDBOX, self.ledger)

    def test_utc_duration_rollback_and_historical_validation(self):
        start = 1_800_000_000  # 2027-01-15 08:00:00 UTC
        for offset in (-1, 300):
            with patch("shift.approval.time.time", side_effect=[start, start + offset]), self.assertRaises(FenceError):
                self.grant()
        with patch("shift.approval.time.time", return_value=start):
            record = self.grant()
        self.assertEqual(record["issued_at"], "2027-01-15T08:00:00Z")
        self.assertEqual(record["expires_at"], "2027-01-15T08:05:00Z")
        for value in ("2027-01-15T08:04:59Z", "2027-01-15T08:05:01Z", "2027-01-15T08:05:00+00:00"):
            with self.subTest(expires_at=value), self.assertRaises(FenceError):
                approval.validate_policy_record(dict(record, expires_at=value), self.candidate)
        for offset in (-1, 300):
            with patch("shift.approval.time.time", return_value=start + offset), self.assertRaises(FenceError):
                approval.consume_policy(record, self.candidate, self.ledger)
        with patch("shift.approval.time.time", return_value=start + 299):
            used = approval.consume_policy(record, self.candidate, self.ledger)
        self.assertIs(type(used), int)
        self.assertEqual(used, start + 299)
        with (patch("shift.approval.time.time", side_effect=AssertionError),
              patch("shift.approval._ledger", side_effect=AssertionError)):
            approval.validate_policy_record(record, self.candidate)

    def test_only_one_consumer_can_spend_persisted_approval(self):
        record = self.grant()
        with self.assertRaises(FenceError):
            approval.consume_policy(record, self.candidate, self.ledger.parent / "other")
        barrier = threading.Barrier(2)

        def spend():
            barrier.wait(timeout=3)
            try:
                approval.consume_policy(record, self.candidate, self.ledger)
            except FenceError:
                return False
            return True

        with ThreadPoolExecutor(2) as pool:
            spent = [pool.submit(spend) for _ in range(2)]
            self.assertCountEqual([future.result() for future in spent], [False, True])
        with self.assertRaises(FenceError):
            approval.consume_policy(record, self.candidate, self.ledger)
