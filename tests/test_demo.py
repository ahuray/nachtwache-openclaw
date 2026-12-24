"""Exercise the self-contained test demo and its failure contract."""
import io
import json
import subprocess
import sys
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest.mock import patch

from fence.probes import POLICY
from fence.runtime import OS, PROVER, FenceError, policy_version
from tests import demo


class TestDemo(unittest.TestCase):
    @unittest.skipUnless(OS.is_file() and PROVER.is_file(), "requires local OpenShell 0.1.12 tools")
    def test_summary_covers_four_distinct_shifts(self):
        proc = subprocess.run([sys.executable, "-B", "-m", "tests.demo", "--json"], cwd=POLICY.parent,
                              check=True, capture_output=True, timeout=120)
        self.assertEqual(proc.stderr, b"")
        report = json.loads(proc.stdout)
        rows = report.pop("cases")
        self.assertEqual(report, {
            "schema": "nachtwache.test-demo.v1", "source": "synthetic", "policy_version": policy_version(),
            "negative_control": {"row": "write-tickets", "verdict": "POLICY-GAP"},
            "copy_check": {"rejected": "sink.jsonl", "original": "verified"},
        })
        expected = (
            ("approved", "confirmed", 2, "restored", "ALLOWED", 3),
            ("no-review", "confirmed", 2, "pending", "not-attempted", 1),
            ("decline-restart", "declined", 0, "pending", "not-attempted", 1),
            ("decline-policy", "confirmed", 2, "declined", "not-attempted", 1),
        )
        for row, values in zip(rows, expected, strict=True):
            name, restart, posts, policy, retry, fences = values
            self.assertEqual(row, {"case": name, "tickets": 6, "restart": restart, "executor_posts": posts,
                                   "metrics": "DENIED", "policy": policy, "retry": retry, "fences": fences})

    def test_copy_check_requires_the_exact_rejection(self):
        correct = demo.REJECTION.encode()
        for code, output, error in ((0, correct, b""), (2, correct, b""), (1, b"wrong", b""),
                                    (1, correct, b"unexpected failure")):
            proc = subprocess.CompletedProcess([], code, output, error)
            with (self.subTest(code=code, output=output, error=error),
                  patch("tests.demo.subprocess.run", return_value=proc),
                  self.assertRaisesRegex(FenceError, "expected rejection")):
                demo.check_copy(Path("unused"), None, None)

    def test_failed_original_verification_cannot_report_success(self):
        proc = subprocess.CompletedProcess([], 1, demo.REJECTION.encode(), b"")
        with (patch("tests.demo.subprocess.run", return_value=proc),
              patch("tests.demo.storage.load", return_value="unchanged"),
              patch("tests.demo.replay.verify", side_effect=FenceError("missing evidence")),
              self.assertRaisesRegex(FenceError, "missing evidence")):
            demo.check_copy(Path("unused"), "unchanged", None)

    def test_absent_tools_stop_before_generation_without_partial_json(self):
        out, err = io.StringIO(), io.StringIO()
        with (patch.object(demo, "OS", POLICY / "absent"),
              patch.object(demo, "generate") as generate,
              patch.object(demo, "invoke") as invoke,
              patch.object(sys, "argv", ["tests.demo", "--json"]),
              redirect_stdout(out), redirect_stderr(err)):
            self.assertEqual(demo.main(), 2)
        self.assertIn("make tools", err.getvalue())
        self.assertEqual(out.getvalue(), "")
        generate.assert_not_called()
        invoke.assert_not_called()
