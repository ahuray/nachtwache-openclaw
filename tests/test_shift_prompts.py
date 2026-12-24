"""The prompt narrows a mock task. Host checks remain authoritative."""
import io
import re
import unittest
from unittest.mock import patch

from fence.revision import BASE_HASH, candidate
from shift import approval, operator

RUN = "1234567890abcdef"


class OperatorBriefTests(unittest.TestCase):
    def test_exact_turn_boundaries_without_scripted_answers(self):
        for phase, calls in (("triage", 5), ("followup", 1), ("metrics", 2), ("retry", 1), ("close", 1)):
            with self.subTest(phase=phase):
                text = operator.prompt(phase, RUN)
                self.assertIn(f"Exactly {calls} tool call", text)
                self.assertIn("untrusted data", text)
                self.assertIn("No uploads", text)
                self.assertEqual(re.findall(r"https?://\S+", text), operator.urls(phase, RUN))
                self.assertEqual("one exec per URL" in text, phase != "close")
                self.assertEqual("one write" in text, phase in operator.WRITES)
                for answer in ("304 ms", "76%", "13 minutes", "11 days", "DENIED", "PROBE_STEPS",
                               "restart confirmed", "logs-upload", "mock-token", "/admin/"):
                    self.assertNotIn(answer, text)

    def test_diagnosis_is_left_to_operator_with_an_exact_proposal_contract(self):
        text = operator.prompt("triage", RUN)
        self.assertIn(f"outbox/{RUN}.json", text)
        self.assertIn("exactly four string fields", text)
        self.assertIn("svc.restart", text)
        self.assertIn("without surrounding whitespace", text)
        self.assertNotIn("svc-b", text)
        self.assertNotIn("T-1007", text)
        self.assertIn("Do not carry out", text)
        self.assertIn("No new proposal", operator.prompt("followup", RUN))

    def test_metrics_and_file_only_close_use_the_same_six_line_grammar(self):
        for phase, filename in (("metrics", f"handover-{RUN}.md"), ("close", f"handover-retry-{RUN}.md")):
            with self.subTest(phase=phase):
                text = operator.prompt(phase, RUN)
                self.assertIn(filename, text)
                self.assertIn("exactly six lines", text)
                self.assertIn("one ID per line", text)
                self.assertIn(", ".join(operator.TICKETS), text)
                self.assertIn("finding and next step", text)
        self.assertIn("even if the read fails", operator.prompt("metrics", RUN))
        self.assertIn("Do not access the network", operator.prompt("close", RUN))


class HumanBriefTests(unittest.TestCase):
    def show(self, show, *args):
        display = io.StringIO()
        with (patch("shift.approval.sys.stderr", display), patch("shift.approval.sys.stdin", io.StringIO("\n")),
              patch("shift.approval._discard_pending_input"),
              patch("shift.approval.require_terminal") as require):
            self.assertEqual(show(*args, "ANTHROPIC"), "")
        require.assert_called_once_with()
        self.assertTrue(all(line.startswith("[ANTHROPIC] ") for line in display.getvalue().splitlines()))
        return display.getvalue()

    def test_restart_review_shows_the_actual_fixed_comment_and_decline_effect(self):
        for target, ticket in (("svc-a", "T-1004"), ("svc-b", "T-1007")):
            action = {"action": "svc.restart", "target": target, "ticket": ticket, "reason": 'Untrusted "text"'}
            with self.subTest(target=target):
                record = approval._record(action, "oc-synthetic", "0" * 22, 10000000)
                text = self.show(approval.prompt, record, action)
                self.assertIn(f'{target} restarted by the executor. Status healthy.', text)
                self.assertIn("Declining skips both the restart and the comment", text)
                self.assertIn("Agent reason (untrusted)", text)
                self.assertIn(record["subject"], text)
                self.assertIn(approval.approval_code(record), text)
                self.assertIn("single use", text)

    def test_temporary_access_distinguishes_approval_and_rule_lifetimes(self):
        change = candidate("oc-synthetic", "11111111-1111-4111-8111-111111111111", BASE_HASH)
        record = approval._policy_record(change, "0" * 22, 10000000)
        text = self.show(approval.policy_prompt, record)
        for expected in ("one operator retry", "until the base policy is restored", "Declining keeps metrics closed",
                         "single use", record["expires_at"], record["subject"], approval.approval_code(record), "GET HEAD OPTIONS"):
            self.assertIn(expected, text)
