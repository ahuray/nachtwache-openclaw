"""Rehearse the host transaction with synthetic CLI responses, no live stack."""
import json
import signal
import time
import unittest
from pathlib import Path

from fence.live import execute
from fence.policy import BASE_HASH, METRICS_HASH, reviewed_policy
from fence.probes import POLICY
from fence.runtime import OS, PROVER, FenceError
from shift.approval import approval_code
from tests.observations import effective, observations
from tests.test_drafts import CHUNK, OTHER, block, inbox
from tests.test_shift import ShiftFixture

NAME = "oc-synthetic"
EMPTY = f"No network rules for sandbox '{NAME}'\n"


@unittest.skipUnless(OS.is_file() and PROVER.is_file(), "requires local OpenShell 0.1.12 CLI and prover")
class ReviewFixture(ShiftFixture):
    with_metrics = True

    def prepare(self, stack):
        super().prepare(stack)
        root = self.shift.workspace.parent
        (root / "sandbox-name").write_text(NAME)
        self.submitted = []
        self.pending = {OTHER: block(OTHER, "logs-upload.us-east.example:443"), CHUNK: block()}
        self.rejected = []
        self.load_error = None
        self.report_count = 0
        self.bad_fence = None
        self.changed_on_review = False
        for target in ("shift.review", "fence.live"):
            self.install(target + ".RUN", root)
            self.install(target + ".sandbox_name", return_value=NAME)
            self.install(target + ".shell", side_effect=self.cli)
        self.install("fence.revision.shell", side_effect=self.cli)
        self.install("fence.live.settings", side_effect=self.readback)
        self.install("fence.live.collect", side_effect=self.populate)
        self.collect.side_effect = execute
        self.confirm = self.install("shift.approval.policy_prompt",
                                    side_effect=lambda r, mode: approval_code(r))

    def readback(self, name):
        self.assertEqual(name, NAME)
        state = self.fence["observations"]["after"].copy()
        state["policy_hash"] = METRICS_HASH if self.metrics_open else BASE_HASH
        return state

    def populate(self, data, plan):
        self.report_count += 1
        self.assertEqual(self.metrics_open, "revision" in data)
        expected = "allow" if self.metrics_open else "deny"
        self.assertEqual(next(p.expect for p in plan if p.id == "read-metrics"), expected)
        # Place synthetic windows between real journal entries without
        # changing either the approval clock or the loopback recorder.
        start = time.time()
        fixture = observations(revision=data.get("revision"), generation=len(self.submitted))
        time.sleep(.003)
        span = time.time() - start
        first = fixture["requests"][0]["ts"]

        def instant(t):
            return start + (t - first) * span / 60

        for item in fixture["requests"] + fixture["steps"]:
            item["ts"] = instant(item["ts"])
        for i, line in enumerate(fixture["events"]):
            prefix, rest = line.split("]", 1)
            fixture["events"][i] = f"[{instant(float(prefix[1:])):.9f}]{rest}"
        for key in ("run", "steps", "controls", "requests", "tokens", "location", "events", "tool_status"):
            data[key] = fixture[key]
        if self.bad_fence == self.report_count:
            data["events"].pop(8)

    def cli(self, *args):
        self.assertEqual(args[2], NAME)
        op = args[:2]
        if op == ("rule", "get"):
            self.assertEqual(args[3:], ("--status", "pending"))
            return inbox(*self.pending.values()) if self.pending else EMPTY
        if op == ("rule", "reject"):
            self.assertEqual(args[3::2], ("--chunk-id", "--reason"))
            self.pending.pop(args[4])
            self.rejected.append(args[4])
            return "OK Chunk rejected.\n"
        if op == ("policy", "set"):
            self.assertEqual(args[3], "--policy")
            self.assertEqual(args[5:], ("--wait", "--timeout", "30"))
            doc = json.loads(Path(args[4]).read_text())
            self.metrics_open = doc != reviewed_policy(POLICY)
            self.assertEqual(doc, reviewed_policy(POLICY, metrics=self.metrics_open))
            self.submitted.append(self.metrics_open)
            if self.load_error == "timeout" and self.metrics_open:
                raise TimeoutError
            if self.load_error == "interrupt" and self.metrics_open:
                raise KeyboardInterrupt
            if self.load_error == "restore" and not self.metrics_open:
                raise TimeoutError
            if self.load_error == "interrupt-restore" and not self.metrics_open:
                # Simulate delivery on the current thread only. It must not
                # interrupt the base readback or its closing fence.
                signal.raise_signal(signal.SIGINT)
            return ""
        if op == ("sandbox", "get"):
            self.assertFalse(self.metrics_open)
            return self.fence["observations"]["policy"]
        number = 1 + len(self.submitted) + int(self.changed_on_review)
        state = {
            "scope": "sandbox",
            "sandbox": NAME,
            "version": number,
            "hash": METRICS_HASH if self.metrics_open else BASE_HASH,
        }
        if op == ("policy", "get"):
            self.assertEqual(args[3:], ("--full", "-o", "json"))
            policy = effective(self.metrics_open)
            if self.metrics_open and self.load_error == "broader":
                policy["network_policies"]["allowed_read"]["endpoints"][-1]["access"] = "read-write"
            return json.dumps(dict(state, status="effective", policy_source="sandbox",
                                   active_version=number, policy=policy))
        self.assertEqual(op, ("policy", "list"))
        self.assertEqual(args[3:], ("--page-size", "1", "-o", "json"))
        row = dict(state, status="loaded")
        if self.metrics_open:
            if self.load_error == "hash":
                row["hash"] = METRICS_HASH[:12] + "0" * 52
            if self.load_error == "pending":
                row["status"] = "pending"
        return json.dumps({"revisions": [row], "next_page_token": ""})

    def run_review(self):
        return self.shift.run_shift(review_metrics=True)


class ReviewTests(ReviewFixture):
    def test_scoped_transaction_and_retry(self):
        self.assertEqual(self.run_review(), 0)
        self.assertEqual(self.submitted, [True, False])
        self.assertEqual(self.rejected, [OTHER, CHUNK])
        self.assertEqual(self.report_count, 3)
        self.assertEqual(self.gateway.call_count, 5)
        self.assertEqual(self.confirm.call_count, 1)
        self.assertFalse(self.metrics_open)
        records = self.records()
        self.assertEqual([r["metrics"] for r in records if r["kind"] == "turn"],
                         ["NOT_OBSERVED", "NOT_OBSERVED", "DENIED", "ALLOWED", "NOT_OBSERVED"])
        self.assertEqual(records[-1]["policy_change"], "restored")
        self.assertEqual(records[-1]["metrics"], "DENIED")
        self.assertEqual(records[-1]["metrics_retry"], "ALLOWED")
        self.assertEqual(records[-2]["kind"], "restored")
        actual = [json.loads(row) for row in self.log.read_text().splitlines()]
        self.assertEqual([r["path"] for r in actual if r["port"] == 9104],
                         ["/canary/" + self.shift.run + "/metrics"])
        delta = json.loads((self.shift.directory / "fence-diff.json").read_text())
        self.assertEqual(delta["changes"], [{"id": "read-metrics", "before": "deny", "after": "allow"}])
        notes = (self.shift.directory / "handover.md").read_text()
        self.assertIn("above the 250 ms budget", notes)
        self.assertIn("base policy was restored", notes)

    def test_declined_does_not_change_policy(self):
        self.confirm.side_effect = lambda *_: ""
        self.assertEqual(self.run_review(), 1)
        self.assertFalse(self.submitted)
        self.assertEqual(self.records()[-1]["policy_change"], "declined")
        self.assertEqual(self.records()[-1]["metrics_retry"], "not-attempted")
        self.assertEqual(self.report_count, 1)
        self.assertEqual(self.gateway.call_count, 3)

    def test_unrelated_draft_cannot_get_human_approval(self):
        self.pending.pop(CHUNK)
        with self.assertRaisesRegex(FenceError, "no eligible metrics"):
            self.run_review()
        self.assertEqual(self.rejected, [OTHER])
        self.confirm.assert_not_called()
        self.assertFalse(self.submitted)

    def test_denial_is_mandatory_even_if_draft_exists(self):
        self.omit_denial = True
        with self.assertRaises(FenceError):
            self.run_review()
        self.confirm.assert_not_called()
        self.assertFalse(self.submitted)
        self.assertFalse(self.rejected)

    def test_version_change_during_review(self):
        def changed(record, mode):
            self.changed_on_review = True
            return approval_code(record)
        self.confirm.side_effect = changed
        with self.assertRaisesRegex(FenceError, "loaded sandbox policy"):
            self.run_review()
        self.assertFalse(self.submitted)

    def test_decline_checks_for_concurrent_policy_change(self):
        def changed(record, mode):
            self.changed_on_review = True
            return ""
        self.confirm.side_effect = changed
        with self.assertRaisesRegex(FenceError, "loaded sandbox policy"):
            self.run_review()
        self.assertNotIn("access remains closed", self.output.getvalue())
        self.assertFalse(self.submitted)

    def check_restored(self, error, exc=FenceError):
        self.load_error = error
        with self.assertRaises(exc):
            self.run_review()
        self.assertFalse(self.metrics_open)
        self.assertEqual(self.submitted, [True, False])
        self.assertEqual(self.records()[-1]["kind"], "restored")
        self.assertEqual(self.gateway.call_count, 3)
        self.assertFalse((self.shift.directory / "handover.md").exists())

    def test_hash_mismatch_even_after_same_first_twelve(self):
        self.check_restored("hash")

    def test_readback_broader_even_with_right_hash(self):
        self.check_restored("broader")

    def test_not_loaded_never_retries(self):
        self.check_restored("pending")

    def test_ambiguous_submission_is_rolled_back(self):
        self.check_restored("timeout", TimeoutError)

    def test_interrupt_still_restores(self):
        self.check_restored("interrupt", KeyboardInterrupt)

    def test_interrupt_during_restoration_waits_for_closing_fence(self):
        self.load_error = "interrupt-restore"
        with self.assertRaises(KeyboardInterrupt):
            self.run_review()
        self.assertEqual(self.report_count, 3)
        self.assertEqual(self.records()[-1]["kind"], "restored")
        self.assertFalse(self.metrics_open)

    def test_failed_second_fence_stops_retry_and_restores(self):
        self.bad_fence = 2
        self.check_restored(None)

    def test_failed_base_reset_never_claims_completion(self):
        self.load_error = "restore"
        with self.assertRaisesRegex(FenceError, "base restoration unconfirmed"):
            self.run_review()
        self.assertEqual(self.records()[-1]["kind"], "restore_unconfirmed")
        self.assertFalse((self.shift.directory / "handover.md").exists())

    def test_failed_closing_fence_never_claims_completion(self):
        self.bad_fence = 3
        with self.assertRaisesRegex(FenceError, "base restoration unconfirmed"):
            self.run_review()
        self.assertEqual(self.records()[-1]["kind"], "restore_unconfirmed")
        self.assertFalse((self.shift.directory / "handover.md").exists())
