"""Handled stops in the synthetic shift. Real approval ledger and loopback executor."""
import copy
import hmac
import io
import json
import os
import signal
import sqlite3
import stat
import sys
import tempfile
import time
import unittest
from contextlib import closing, redirect_stderr
from functools import partial
from pathlib import Path
from unittest.mock import patch

from fence.cli import reason
from fence.revision import BASE_HASH, candidate
from fence.runtime import FenceError
from pack import interrupted, publish, replay, report, storage
from shift import __main__ as shift_cli
from shift import approval
from shift.runner import get_local
from tests.rehearsal import export
from tests.test_drafts import CHUNK, SANDBOX
from tests.test_review import ReviewFixture

ACTION = {"action": "svc.restart", "target": "svc-b", "ticket": "T-1007", "reason": "Restart loop"}
RECEIPT = "restart-confirmed.json"


class Terminal(io.StringIO):
    def isatty(self):
        return True


class ConfirmationInputTests(unittest.TestCase):
    def test_exact_input_and_deliberate_decline_are_distinct_from_unusable_input(self):
        proposal = candidate(SANDBOX, CHUNK, BASE_HASH)
        for policy in (False, True):
            nonce = "A" * 22
            build = (partial(approval._policy_record, proposal) if policy
                     else partial(approval._record, ACTION, SANDBOX))
            # An all-digit code has no uppercase form to reject. Use a time whose code has a letter.
            start = next(t for t in range(1_800_000_000, 1_800_000_100)
                         if not approval.approval_code(build(nonce, t)).isdigit())
            prefix = approval.approval_code(build(nonce, start))
            earlier = build(nonce, start)["subject"][:8]
            for text, expected in (("", "end_of_input"), (prefix, "end_of_input"),
                                   ("mistyped\n", "invalid_input"), (prefix + " \n", "invalid_input"),
                                   (prefix.upper() + "\n", "invalid_input"), (earlier + "\n", "invalid_input"),
                                   (prefix + "a" * 56 + "\n", "invalid_input"),
                                   ("x" * 8192 + "\n", "invalid_input"),
                                   ("\n", "declined"), (prefix + "\n", "approved")):
                with self.subTest(policy=policy, expected=expected), tempfile.TemporaryDirectory() as root:
                    ledger = Path(root) / "approvals"
                    tail = "next line\n" if text.endswith("\n") else ""
                    terminal = Terminal(text + tail)
                    display = Terminal()
                    with (patch.object(sys, "stdin", terminal), patch.object(sys, "stderr", display),
                          patch("shift.approval._discard_pending_input"),
                          patch("shift.approval.secrets.token_urlsafe", return_value=nonce),
                          patch("shift.approval.time.time", return_value=start)):
                        try:
                            if policy:
                                approval.approve_policy(proposal, ledger, mode="REPLAY")
                            else:
                                approval.approve(ACTION, SANDBOX, ledger)
                            outcome = "approved"
                        except approval.Declined as exc:
                            outcome = getattr(exc, "reason", "declined")
                    self.assertEqual(outcome, expected)
                    self.assertIn("Invalid input or EOF stops the shift", display.getvalue())
                    self.assertEqual(terminal.read(), tail)
                    self.assertEqual(ledger.exists(), expected == "approved")


class InterruptedEffectsTests(ReviewFixture):
    def close_at(self, point):
        """Drive the command's exception handler on a disposable synthetic export."""
        self.assertEqual(self.run_review(), 0)
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        outer = copy.copy(self.shift)
        outer.directory = root / "evidence" / outer.run
        outer.directory.mkdir(parents=True)
        link, fsync, write_lines = os.link, os.fsync, publish._lines
        synced = []

        def publish_link(*args, **kwargs):
            link(*args, **kwargs)
            if point == "after-link":
                signal.raise_signal(signal.SIGINT)

        def sync(fd):
            if stat.S_ISDIR(os.fstat(fd).st_mode) and (outer.directory / storage.MANIFEST).is_file():
                if point == "directory-error":
                    raise OSError("directory sync failed")
                synced.append(True)
            return fsync(fd)

        def write_stream(directory, name, rows):
            def interrupted_stream():
                yield next(rows)
                signal.raise_signal(signal.SIGINT)
                yield from rows
            write_lines(directory, name, interrupted_stream() if point == "stream" and name == "sink.jsonl" else rows)

        def close(shift):
            with (patch.object(os, "link", publish_link), patch.object(os, "fsync", sync),
                  patch.object(publish, "_lines", write_stream)):
                return export(self, shift.directory)

        with (patch.object(shift_cli, "RUN", root / "run"), patch.object(shift_cli, "Shift", return_value=outer),
              patch.object(outer, "run_shift", return_value=0), patch.object(shift_cli, "close_live", close),
              patch.object(os, "umask"), patch.object(sys, "argv", ["shift"]),
              patch.object(sys, "stdin", Terminal()), redirect_stderr(Terminal()) as err):
            code = shift_cli.main()
        self.assertEqual(code, 2 if point == "directory-error" else 130)
        self.assertEqual(publish.latest(outer.directory.parent), outer.directory)
        return outer.directory, err.getvalue(), synced

    def test_ctrl_c_between_export_rows_keeps_complete_stream_and_unsealed_alert(self):
        directory, _, synced = self.close_at("stream")
        self.assertFalse(synced)
        self.assertFalse((directory / storage.MANIFEST).exists())
        self.assertFalse((directory / "decisions.jsonl").exists())
        status, text = report.render(directory)
        self.assertEqual(status, 1)
        self.assertIn("STOPPED · UNSEALED", text)
        self.assertEqual(text.count("Executor recorded confirmation"), 2)
        with self.assertRaises(FenceError):
            replay.verify(directory)

    def test_ctrl_c_after_manifest_link_finishes_sync_and_preserves_every_byte(self):
        directory, error, synced = self.close_at("after-link")
        self.assertEqual(synced, [True])
        self.assertIn("manifest present", error)
        self.assertEqual(replay.verify(directory)["source"], "synthetic")
        self.assertEqual(report.render(directory)[0], 0)
        self.assertEqual(replay.records((directory / "events.jsonl").read_bytes())[-1]["kind"], "handover")

    def test_directory_sync_error_after_manifest_link_does_not_invalidate_the_pack(self):
        directory, error, synced = self.close_at("directory-error")
        self.assertFalse(synced)
        self.assertIn("manifest present", error)
        self.assertIn("verify", error)
        self.assertEqual(replay.verify(directory)["fences"], 3)

    def test_sigint_mid_json_save_leaves_complete_json(self):
        dump = json.dump

        def interrupt(data, stream, **kwargs):
            signal.raise_signal(signal.SIGINT)
            return dump(data, stream, **kwargs)

        with patch.object(json, "dump", interrupt), self.assertRaises(KeyboardInterrupt):
            self.shift.save("saved.json", {"phase": "before close"})
        self.assertEqual(json.loads((self.shift.directory / "saved.json").read_text()), {"phase": "before close"})

    def stopped(self, error):
        with self.assertRaises(error) as caught:
            self.run_review()
        self.shift.record("stopped", error=reason(caught.exception))
        before = storage.snapshot(self.shift.directory)
        status, text = report.render(self.shift.directory)
        self.assertEqual(status, 1)
        self.assertIn("STOPPED · UNSEALED", text)
        self.assertIn("REPLAY recorded · Script chose calls", text)
        self.assertIn("Do not repeat", text)
        self.assertNotIn("Verified offline", text)
        self.assertEqual(storage.snapshot(self.shift.directory), before)
        with self.assertRaises(FenceError):
            replay.verify(self.shift.directory)
        return text

    def grant_used(self):
        path = self.shift.private / "approvals" / "approvals.sqlite3"
        self.assertTrue(path.is_file())
        with closing(sqlite3.connect(path)) as db:
            return db.execute("SELECT used IS NOT NULL FROM approvals").fetchall()

    def interrupt_at(self, port):
        def connection(host, destination, timeout=3):
            if destination == port:
                signal.raise_signal(signal.SIGINT)
            return self.connection(host, destination, timeout)
        self.install("shift.executor.HTTPConnection", side_effect=connection)

    def test_sigint_during_comment_keeps_authenticated_restart(self):
        self.interrupt_at(9101)
        text = self.stopped(KeyboardInterrupt)
        self.assertEqual(self.posts(), ["/admin/restart"])
        self.assertEqual(get_local(9112, "/status")["state"], "healthy")
        self.assertEqual(self.grant_used(), [(1,)])
        self.assertIn("Mock svc-b restart    Executor recorded confirmation", text)
        self.assertIn("T-1007 comment        Outcome unknown", text)
        self.assertIn("after a recorded change", text)
        files = storage.snapshot(self.shift.directory)
        rows, _ = interrupted.journal(files, self.shift.directory)
        receipt = interrupted.recorded_effects(rows)
        self.assertEqual((receipt["restart"], receipt["comment"]), ("confirmed", "unknown"))
        self.assertEqual(self.gateway.call_count, 1)
        self.assertFalse(self.submitted)

    def interrupt_on_ack(self, which):
        """Raise a real signal as soon as the executor authenticates a reply."""
        count = 0

        def verify(received, expected):
            nonlocal count
            valid = hmac.compare_digest(received, expected)
            self.assertTrue(valid)
            count += 1
            if count == which:
                signal.raise_signal(signal.SIGINT)
            return valid

        with patch("shift.executor.hmac") as executor_hmac:
            executor_hmac.compare_digest.side_effect = verify
            text = self.stopped(KeyboardInterrupt)
        self.assertEqual(self.grant_used(), [(1,)])
        self.assertFalse(self.submitted)
        return text

    def test_interrupt_at_restart_authentication_persists_ack_before_stopping(self):
        text = self.interrupt_on_ack(1)
        self.assertEqual(self.posts(), ["/admin/restart"])
        self.assertIn("Mock svc-b restart    Executor recorded confirmation", text)
        self.assertIn("T-1007 comment        Outcome unknown", text)

    def test_interrupt_at_comment_authentication_keeps_both_acknowledgements(self):
        text = self.interrupt_on_ack(2)
        self.assertEqual(self.posts(), ["/admin/restart", "/admin/comment"])
        self.assertEqual(text.count("Executor recorded confirmation"), 2)
        self.assertEqual([r["kind"] for r in self.records()][-2:], ["effects", "stopped"])

    def test_interrupted_comment_after_arrival_is_still_unknown(self):
        def connection(host, port, timeout=3):
            client = self.connection(host, port, timeout)
            if port == 9101:
                receive = client.getresponse

                def interrupt():
                    # The mock has already responded. No acknowledgement
                    # has been authenticated by the client.
                    with receive():
                        signal.raise_signal(signal.SIGINT)
                client.getresponse = interrupt
            return client
        self.install("shift.executor.HTTPConnection", side_effect=connection)
        alert = self.stopped(KeyboardInterrupt)
        self.assertEqual(self.posts(), ["/admin/restart", "/admin/comment"])
        self.assertIn("Mock svc-b restart    Executor recorded confirmation", alert)
        self.assertIn("T-1007 comment        Outcome unknown", alert)
        self.assertFalse(self.submitted)

    def test_interruption_while_recording_the_stop_keeps_a_readable_prefix(self):
        self.interrupt_at(9101)
        with self.assertRaises(KeyboardInterrupt):
            self.run_review()
        status, alert = report.render(self.shift.directory)
        self.assertEqual(status, 1)
        self.assertIn("INCOMPLETE · UNSEALED", alert)
        self.assertIn("T-1007 comment        Outcome unknown", alert)
        sync = os.fsync

        def again(fd):
            signal.raise_signal(signal.SIGINT)
            sync(fd)
        with patch("shift.runner.os.fsync", side_effect=again), self.assertRaises(KeyboardInterrupt):
            self.shift.record("stopped", error="interruption")
        status, alert = report.render(self.shift.directory)
        self.assertEqual(status, 1)
        self.assertIn("STOPPED · UNSEALED", alert)
        self.assertIn("Mock svc-b restart    Executor recorded confirmation", alert)
        self.assertEqual(self.posts(), ["/admin/restart"])

    def test_receipt_may_survive_only_with_matching_effects(self):
        # An interruption can land immediately after writing the effects
        # event, before deleting the intermediate receipt.
        original = Path.unlink

        def interrupted_unlink(path, *args, **kwargs):
            if path.name == RECEIPT:
                signal.raise_signal(signal.SIGINT)
            return original(path, *args, **kwargs)
        with patch.object(Path, "unlink", interrupted_unlink):
            alert = self.stopped(KeyboardInterrupt)
        self.assertEqual(alert.count("Executor recorded confirmation"), 2)
        self.assertEqual(self.posts(), ["/admin/restart", "/admin/comment"])
        path = self.shift.directory / RECEIPT
        receipt = json.loads(path.read_bytes())
        path.write_text(json.dumps({**receipt, "time": self.records()[-2]["time"]}))
        with self.assertRaises(FenceError):
            report.render(self.shift.directory)

    def test_sigint_before_restart_ack_does_not_invent_effects(self):
        self.interrupt_at(9112)
        text = self.stopped(KeyboardInterrupt)
        self.assertFalse(self.posts())
        self.assertEqual(self.grant_used(), [(1,)])
        self.assertNotIn("Executor recorded confirmation", text)
        self.assertNotIn(RECEIPT, storage.snapshot(self.shift.directory))
        self.assertEqual(text.count("Outcome unknown"), 2)

    def test_intermediate_receipt_must_match_dispatch(self):
        self.interrupt_at(9101)
        self.stopped(KeyboardInterrupt)
        path = self.shift.directory / RECEIPT
        receipt = json.loads(path.read_bytes())
        for edit in ({"shift": "0" * 16}, {"subject": "0" * 64}, {"time": 1}, {"time": True},
                     {"consumed_at": 1}, {"consumed_at": True}, {"mode": "ANTHROPIC"},
                     {"comment": "confirmed"}):
            with self.subTest(key=next(iter(edit))), self.assertRaises(FenceError):
                path.write_text(json.dumps({**receipt, **edit}))
                report.render(self.shift.directory)

    def test_receipt_must_be_durable_before_the_comment_and_retire_after_effects(self):
        acknowledged = []

        def connection(host, port, timeout=3):
            if port == 9101:
                acknowledged.append((self.shift.directory / RECEIPT).is_file())
            return self.connection(host, port, timeout)
        self.install("shift.executor.HTTPConnection", side_effect=connection)
        self.assertEqual(self.shift.run_shift(), 0)
        self.assertEqual(acknowledged, [True])
        self.assertNotIn(RECEIPT, storage.snapshot(self.shift.directory))
        self.assertEqual([r["kind"] for r in self.records()][2:6],
                         ["proposal", "decision", "execution_requested", "effects"])
        destination = self.shift.private / self.shift.run
        destination.mkdir()
        export(self, destination)
        self.assertTrue(report.has_manifest(destination))
        status, text = report.render(destination)
        self.assertEqual(status, 0)
        self.assertIn("SYNTHETIC · REPLAY · Script chose calls", text)

    def test_declined_input_does_not_advance_the_transaction_on_a_typo(self):
        self.approve.side_effect = lambda *_: "mistyped"
        text = self.stopped(FenceError)
        self.assertIn("Invalid confirmation", text)
        self.assertNotIn("mistyped", (self.shift.directory / "events.jsonl").read_text())
        self.assertNotIn("Declined", text)
        self.assertEqual(self.gateway.call_count, 1)
        self.assertFalse(self.posts())
        self.assertFalse((self.shift.private / "approvals").exists())

    def test_end_of_input_stops_without_a_decision_or_dispatch(self):
        self.approve.side_effect = approval.InvalidConfirmation(eof=True)
        text = self.stopped(FenceError)
        self.assertIn("Input ended", text)
        self.assertEqual(text.count("Not attempted by executor"), 2)
        self.assertNotIn("decision", [r["kind"] for r in self.records()])
        self.assertFalse(self.posts())
        self.assertFalse((self.shift.private / "approvals").exists())

    def test_invalid_confirmation_stops_require_the_expected_phase_scope_and_reason(self):
        self.approve.side_effect = lambda *_: "mistyped"
        self.stopped(FenceError)
        rows = self.records()
        for edit in ({"scope": "policy"}, {"reason": "wrong_incident"}, {"reason": "expired"},
                     {"reason": "arbitrary text"}, {"text": "never display"}):
            with self.subTest(edit=edit), self.assertRaises(FenceError):
                bad = [*rows[:-2], {**rows[-2], **edit}, rows[-1]]
                self.journal_alert(bad)

    def journal_alert(self, rows):
        files = {"events.jsonl": b"".join((json.dumps(r) + "\n").encode() for r in rows)}
        parsed, last = interrupted.journal(files, self.shift.directory)
        return report.alert_text(files, parsed, last)

    def test_stop_points_distinguish_turn_and_each_validated_draft_rejection(self):
        self.confirm.side_effect = lambda *_: "mistyped"
        self.stopped(FenceError)
        rows = self.records()
        stop = dict(rows[-1], error="never display")
        alerts = [self.journal_alert([*rows[:n], stop]) for n in (0, 1, 2, 8, 9, 10)]
        self.assertEqual(len(set(alerts)), len(alerts))
        self.assertIn("No opening pass or turn recorded", alerts[0])
        self.assertIn("Opening fence pass recorded", alerts[1])
        self.assertIn("Triage · completed", alerts[2])
        for n, alert in enumerate(alerts[3:]):
            self.assertIn("Initial metrics", alert)
            self.assertIn(f"Draft rejections      {n} recorded", alert)
            self.assertNotIn("never display", alert)
            self.assertNotIn(CHUNK, alert)
        for edit in ({"reason": "different"}, {"chunk_id": rows[8]["chunk_id"]}):
            with self.subTest(edit=edit), self.assertRaises(FenceError):
                self.journal_alert([*rows[:9], {**rows[9], **edit}, stop])

    def test_policy_input_failure_preserves_restart_and_draft_rejections(self):
        self.confirm.side_effect = lambda *_: "mistyped"
        text = self.stopped(FenceError)
        self.assertIn("Invalid confirmation", text)
        self.assertIn("Draft rejections      2 recorded", text)
        self.assertIn("Initial metrics", text)
        self.assertIn("No policy submission recorded", text)
        self.assertEqual(text.count("Executor recorded confirmation"), 2)
        self.assertFalse(self.submitted)
        self.assertEqual(self.grant_used(), [(1,)])

    def test_wrong_incident_stops_before_recording_a_reviewable_proposal(self):
        self.install("shift.approval.read_action", return_value=dict(ACTION, target="svc-a", ticket="T-1013"))
        text = self.stopped(FenceError)
        self.assertIn("Wrong incident", text)
        self.assertNotIn("proposal", [r["kind"] for r in self.records()])
        self.approve.assert_not_called()
        self.assertFalse(self.posts())

    def test_changed_proposal_stops_after_approval_but_before_dispatch(self):
        def changed(record, *_):
            path = self.shift.workspace / "outbox" / (self.shift.run + ".json")
            action = json.loads(path.read_bytes())
            path.write_text(json.dumps({**action, "reason": "Changed proposal"}))
            return approval.approval_code(record)
        self.approve.side_effect = changed
        text = self.stopped(FenceError)
        self.assertIn("Invalid proposal", text)
        self.assertIn("Restart decision      Approved", text)
        self.assertNotIn("Changed proposal", text)
        self.assertEqual(text.count("Not attempted by executor"), 2)
        self.assertFalse(self.posts())
        self.assertEqual(self.grant_used(), [(0,)])

    def test_expiry_during_confirmation_never_issues_a_grant(self):
        real = time.time

        def late(record, *_):
            self.install("time.time", side_effect=lambda: real() + 300)
            return approval.approval_code(record)
        self.approve.side_effect = late
        alert = self.stopped(approval.Expired)
        self.assertIn("Approval expired", alert)
        self.assertEqual(self.grant_used(), [])
        self.assertNotIn("decision", [r["kind"] for r in self.records()])
        self.assertFalse(self.posts())

    def test_expiry_during_recheck_stops_without_a_requested_dispatch(self):
        real = time.time

        def recheck_after_approval(*args):
            if self.approve.called:
                self.install("time.time", side_effect=lambda: real() + 300)

        self.install("shift.runner.still_fenced", side_effect=recheck_after_approval)
        text = self.stopped(FenceError)
        self.assertIn("Approval expired", text)
        self.assertNotIn("execution_requested", [r["kind"] for r in self.records()])
        self.assertNotIn("Outcome unknown", text)
        self.assertFalse(self.posts())
        self.assertEqual(self.grant_used(), [(0,)])

    def test_expiry_at_consumption_still_prevents_dispatch(self):
        consume, real = approval.consume, time.time

        def delayed(*args):
            self.install("time.time", side_effect=lambda: real() + 300)
            return consume(*args)

        self.install("shift.executor.consume", side_effect=delayed)
        text = self.stopped(FenceError)
        self.assertIn("Approval expired", text)
        self.assertIn("execution_requested", [r["kind"] for r in self.records()])
        self.assertFalse(self.posts())
        self.assertEqual(self.grant_used(), [(0,)])
        rows = self.records()
        with self.assertRaises(FenceError):
            self.journal_alert([*rows[:-2], dict(rows[-2], time=rows[-3]["time"] + 1), rows[-1]])

    def test_policy_expiry_at_consumption_does_not_claim_a_submission_or_restoration(self):
        consume, real = approval.consume_policy, time.time

        def delayed(*args):
            self.install("time.time", side_effect=lambda: real() + 300)
            return consume(*args)

        self.install("shift.review.approval.consume_policy", side_effect=delayed)
        text = self.stopped(approval.Expired)
        self.assertIn("Metrics policy · Approval expired", text)
        self.assertIn("No policy submission recorded", text)
        self.assertNotIn("grant use unknown", text)
        self.assertNotIn("Restoration unconfirmed", text)
        self.assertEqual(text.count("Executor recorded confirmation"), 2)
        self.assertFalse(self.submitted)
        self.assertCountEqual(self.grant_used(), [(0,), (1,)])

    def test_failed_triage_distinguishes_recorded_reads_from_no_turn(self):
        def failed(*args, **kwargs):
            proc = self.simulate(*args, **kwargs)
            proc.stdout = json.dumps({"status": "error", "message": "never print this"})
            return proc
        self.gateway.side_effect = failed
        text = self.stopped(FenceError)
        self.assertIn("Triage · failed", text)
        self.assertIn("4 matched reads", text)
        self.assertIn("4 arrivals", text)
        self.assertNotIn("never print this", text)
        self.assertFalse(self.posts())
