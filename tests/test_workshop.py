"""Synthetic-only tests for the terminal workshop. No operator profile or saved evidence."""
import io
import re
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest.mock import patch

from fence.runtime import OS, PROVER, FenceError
from pack import publish
from tests import workshop


class Console(io.StringIO):
    def isatty(self):
        return True


class WorkshopTests(unittest.TestCase):
    def test_operator_entry_requires_no_live_setup_or_download(self):
        root = Path(__file__).resolve().parents[1]
        result = subprocess.run(
            ["make", "--no-print-directory", "-n", "workshop"], cwd=root,
            capture_output=True, text=True, timeout=5, check=False,
        )
        self.assertEqual(result.returncode, 0)
        self.assertEqual(result.stdout.strip(), "python3 -B -m tests.workshop")

    def test_pipe_rejected_before_starting_any_fixture_or_accepting_input(self):
        for source, err in ((io.StringIO("ignored\n"), Console()), (Console("ignored\n"), io.StringIO())):
            with (self.subTest(tty=source.isatty()), patch.object(sys, "stdin", source),
                  redirect_stderr(err), redirect_stdout(io.StringIO()), patch.object(workshop, "ReviewFixture") as setup):
                self.assertEqual(workshop.main([]), 2)
                self.assertIn("interactive terminal", err.getvalue())
                self.assertEqual(source.tell(), 0)
                setup.assert_not_called()

    def test_no_model_selection_or_approval_argument(self):
        for args in (["--model", "any"], ["--approve"], ["--pack", "any"], ["yes"]):
            with (self.subTest(args=args), self.assertRaises(SystemExit) as exc, redirect_stderr(io.StringIO()),
                  patch.object(workshop, "ReviewFixture") as setup):
                workshop.main(args)
            self.assertEqual(exc.exception.code, 2)
            setup.assert_not_called()

    def test_absent_tools_stop_before_exercise(self):
        with (tempfile.TemporaryDirectory() as tmp, patch.object(workshop, "PROVER", Path(tmp) / "missing"),
              patch.object(sys, "stdin", Console()), redirect_stderr(Console()) as err,
              redirect_stdout(io.StringIO()), patch.object(workshop, "ReviewFixture") as setup):
            self.assertEqual(workshop.main([]), 2)
            self.assertIn("make tools", err.getvalue())
            setup.assert_not_called()


@unittest.skipUnless(OS.is_file() and PROVER.is_file(), "requires local OpenShell 0.1.12 tools")
class SyntheticChoices(unittest.TestCase):
    def exercise(self, *answers, status=0):
        # A simulated console tests the actual prompt and ledger only inside ReviewFixture.
        err, out = Console(), Console()
        decisions = iter(answers)
        prompts = []

        class FakeStdin(Console):
            def readline(stream, size=-1):
                prompt = err.getvalue()
                prompts.append(prompt)
                answer = next(decisions)
                if answer == "match":
                    return re.findall(r"Approval code  ([0-9a-f]{8}) ", prompt)[-1] + "\n"
                if answer == "interrupt":
                    raise KeyboardInterrupt
                return answer

        with (tempfile.TemporaryDirectory() as tmp, patch.object(tempfile, "tempdir", tmp),
              patch("shift.approval._discard_pending_input"),
              patch.object(sys, "stdin", FakeStdin()), redirect_stderr(err), redirect_stdout(out),
              patch.object(publish, "select", side_effect=AssertionError),
              patch.object(publish, "select_rehearsal", side_effect=AssertionError),
              patch.object(publish, "close_live", side_effect=AssertionError)):
            code = workshop.main([])
            self.assertEqual(list(Path(tmp).iterdir()), [])
        self.assertEqual(code, status, "unexpected workshop exit")
        self.assertEqual(len(prompts), len(answers))
        self.prompts = prompts
        text = out.getvalue() + err.getvalue()
        self.assertTrue("SYNTHETIC WORKSHOP" in text, "SYNTHETIC WORKSHOP")
        self.assertFalse("LIVE ·" in text, "LIVE ·")
        self.assertTrue("[PRACTICE] Mock action approval" in prompts[0], "practice label missing")
        self.assertTrue("Declining skips the separate metrics review." in prompts[0], "missing decline consequence")
        self.assertEqual("[PRACTICE] T-1013 · temporary" in prompts[-1], len(answers) == 2)
        self.assertFalse("do-not-log-me" in text, "do-not-log-me")
        if status == 0:
            self.assertTrue("SYNTHETIC · REPLAY" in text, "SYNTHETIC · REPLAY")
            self.assertTrue("Verified offline" in text, "Verified offline")
        else:
            self.assertFalse("Morning report" in text, "Morning report")
            self.assertFalse("Verified offline" in text, "Verified offline")
        return text

    def test_enter_leaves_the_worker_alone_and_skips_policy_review(self):
        text = self.exercise("\n")
        self.assertFalse("[PRACTICE] T-1013" in text or "svc-a p95 latency" in text,
                         "metrics decision shown after a declined restart")
        self.assertTrue("Restart declined. No executor request or ticket comment." in text, "Restart declined. No executor request or ticket comment.")
        self.assertTrue("Metrics review was not offered. Access stayed closed." in text, "missing metrics outcome")
        self.assertFalse("Metrics review pending." in text, "spurious invitation after decline")
        self.assertTrue("No policy change. No operator retry." in text, "No policy change. No operator retry.")

    def test_second_prompt_explains_metrics_decision_before_input(self):
        text = self.exercise("match", "\n")
        first, both = self.prompts
        # Inspect only the text added between answers. The report comes too late to guide a decision.
        second = both[len(first):]
        self.assertFalse("T-1013" in first or "svc-a p95 latency" in first, "premature metrics review")
        self.assertFalse("narrower replacement" in text.lower(), "the rule adds access to the base policy")
        for phrase in (
            "[PRACTICE] T-1013 ·", "svc-a p95 latency", "250 ms budget",
            "first metrics connection was denied",
            "Approval adds temporary read access",
            "Declining leaves the latency question open",
            "The runner permits one operator retry.",
            "The rule stays active until the base policy is restored.",
        ):
            self.assertTrue(phrase in second, f"missing before second answer: {phrase}")

    def test_enter_at_second_prompt_does_not_undo_the_first_choice(self):
        text = self.exercise("match", "\n")
        self.assertTrue("Mock svc-b restart confirmed. Ticket comment confirmed." in text, "Mock svc-b restart confirmed. Ticket comment confirmed.")
        self.assertTrue("Metrics access declined. Access stayed closed." in text, "Metrics access declined. Access stayed closed.")
        self.assertTrue("No policy change. No operator retry." in text, "No policy change. No operator retry.")

    def test_both_choices_confirmed_replays_the_three_fences(self):
        text = self.exercise("match", "match")
        self.assertTrue("Separate approval. One operator retry reached metrics." in text, "Separate approval. One operator retry reached metrics.")
        self.assertTrue("Temporary metrics access closed." in text, "Temporary metrics access closed.")
        self.assertTrue("Closing fence 14/14" in text, "Closing fence 14/14")

    def test_invalid_input_never_becomes_a_deliberate_decline(self):
        text = self.exercise("do-not-log-me\n", status=2)
        self.assertTrue("STOPPED · UNSEALED" in text, "STOPPED · UNSEALED")
        self.assertTrue("Not attempted by executor" in text, "Not attempted by executor")
        self.assertFalse("Restart declined." in text, "Restart declined.")

    def test_second_prompt_eof_and_interrupt_retain_the_earlier_effects(self):
        for last, status in (("", 2), ("interrupt", 130)):
            with self.subTest(last=last):
                text = self.exercise("match", last, status=status)
                self.assertTrue("STOPPED · UNSEALED" in text, "STOPPED · UNSEALED")
                self.assertTrue("Mock svc-b restart    Executor recorded confirmation" in text, "Mock svc-b restart    Executor recorded confirmation")
                self.assertTrue("T-1007 comment        Executor recorded confirmation" in text, "T-1007 comment        Executor recorded confirmation")
                self.assertTrue("Do not repeat" in text, "Do not repeat")

    def test_replay_failure_cannot_present_a_success(self):
        with (patch.object(workshop, "export", side_effect=FenceError("do-not-log-me")) as close):
            text = self.exercise("\n", status=2)
            self.assertTrue("unavailable" in text, "unavailable")
            close.assert_called_once()
