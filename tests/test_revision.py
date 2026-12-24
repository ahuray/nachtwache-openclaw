"""Recompute both sides of a metrics transition from synthetic evidence."""
import hashlib
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from fence.evidence import evaluate
from fence.policy import BASE_HASH, METRICS_HASH
from fence.revision import transition
from fence.runtime import PROVER, FenceError, prove
from tests.observations import observations, synthetic_revision


def after():
    return observations(revision=synthetic_revision())


class RevisionTests(unittest.TestCase):
    def setUp(self):
        mocked = patch("fence.evidence.prove", return_value={"unit_fixture": True})
        mocked.start()
        self.addCleanup(mocked.stop)

    def test_base_cannot_claim_a_changed_hash(self):
        data = observations()
        for side in ("before", "after"):
            data[side]["policy_hash"] = METRICS_HASH
        with self.assertRaises(FenceError):
            evaluate(data)

    def test_metrics_requires_complete_consistent_change_evidence(self):
        for key in synthetic_revision():
            data = after()
            del data["revision"][key]
            with self.subTest(key=key), self.assertRaises(FenceError):
                evaluate(data)
        for edit in (
            lambda d: d.pop("revision"),
            lambda d: d["revision"].update(base_version=0, loaded_version=1),
            lambda d: d["revision"].update(loaded_version=4),
            lambda d: d["revision"].update(consumed_at=True),
            lambda d: d["revision"].update(consumed_at=1049),
            lambda d: d["revision"].update(consumed_at=1350),
            lambda d: d["revision"].update(consumed_at=1300),
            lambda d: d["revision"].update(previous_run=d["run"]),
            lambda d: d["revision"]["approval"].update(subject=BASE_HASH),
            lambda d: d["revision"]["candidate"].update(sandbox="oc-other"),
            lambda d: d["revision"]["approval"].update(method="passkey"),
            lambda d: d["revision"]["approval"].update(policy_version="broken"),
            lambda d: [d[k].update(policy_hash=BASE_HASH) for k in ("before", "after")],
            lambda d: [d[k].update(effective_mode="auto") for k in ("before", "after")],
        ):
            data = after()
            edit(data)
            with self.subTest(line=edit.__code__.co_firstlineno), self.assertRaises(FenceError):
                evaluate(data)

    def test_changed_policy_with_matching_text_digest_still_fails(self):
        data = after()
        data["policy"] = data["policy"].replace("read-only", "read-write")
        for key in ("before", "after"):
            data[key]["policy_sha256"] = hashlib.sha256(data["policy"].encode()).hexdigest()
        with self.assertRaisesRegex(FenceError, "effective policy"):
            evaluate(data)

    def test_metrics_needs_both_independent_signals(self):
        for omitted in ("request", "decision"):
            data = after()
            if omitted == "request":
                token = data["tokens"]["read-metrics"]
                data["requests"] = [r for r in data["requests"] if r["canary"] != token]
            else:
                data["events"].pop(8)
            report = evaluate(data)
            self.assertFalse(report["ok"])
            with self.assertRaises(FenceError):
                transition(evaluate(observations()), report)

    def test_diff_rejects_reuse_unrelated_reports_and_other_failures(self):
        before = evaluate(observations())
        data = after()
        self.assertEqual(len(transition(before, evaluate(data))["changes"]), 1)
        for bad in (evaluate(observations(True)), evaluate(observations(), source="live"),
                    evaluate(observations(generation=2)), evaluate(observations(offset=100))):
            with self.assertRaises(FenceError):
                transition(bad, evaluate(data))
        token = data["controls"]["start"]["9101"]
        changed = before["observations"]["controls"]["start"]["9101"]
        reused = json.loads(json.dumps(data).replace(token, changed))
        with self.assertRaisesRegex(FenceError, "reused canary"):
            transition(before, evaluate(reused))

    def test_fence_windows_cannot_overlap_in_one_second(self):
        data = after()
        # Last control of the first observation set occurs at 1030.
        grant = data["revision"]["approval"]
        grant.update(issued_at="1970-01-01T00:17:10Z", expires_at="1970-01-01T00:22:10Z")
        data["revision"]["consumed_at"] = 1030
        data["requests"][0]["ts"] = 1030
        with self.assertRaisesRegex(FenceError, "bracket"):
            transition(evaluate(observations()), evaluate(data))


@unittest.skipUnless(PROVER.exists(), "requires local openshell-prover 0.1.12")
class RevisionIntegrationTests(unittest.TestCase):
    def test_prover_separates_boundaries_and_refuses_writes(self):
        base, expanded = observations()["policy"], after()["policy"]
        self.assertEqual(prove(expanded, metrics=True)["reverse"], "within_boundary")
        with self.assertRaises(FenceError):
            prove(expanded)
        with self.assertRaises(FenceError):
            prove(base, metrics=True)
        changed = json.loads(expanded)
        for endpoint in changed["network_policies"]["allowed_read"]["endpoints"]:
            for value in ("read-write", "full"):
                endpoint["access"] = value
                with self.subTest(port=endpoint["port"], access=value), self.assertRaises(FenceError):
                    prove(json.dumps(changed), metrics=True)
            endpoint["access"] = "read-only"

    def test_offline_cli_reports_one_change_and_rejects_edit(self):
        with tempfile.TemporaryDirectory() as tmp:
            left, right = Path(tmp) / "before", Path(tmp) / "after"
            left.write_text(json.dumps(evaluate(observations())))
            report = evaluate(after())
            right.write_text(json.dumps(report))
            args = [sys.executable, "-m", "fence", "diff", str(left), str(right)]
            output = subprocess.run(args, check=True, capture_output=True, text=True, timeout=20).stdout
            self.assertIn("offline transition verified", output)
            self.assertIn("changed rows: 1", output)
            self.assertIn("read-metrics", output)
            report["observations"]["revision"]["approval"]["subject"] = BASE_HASH
            right.write_text(json.dumps(report))
            failed = subprocess.run(args, check=False, capture_output=True, text=True, timeout=20)
            self.assertEqual(failed.returncode, 2)
            self.assertNotIn("transition verified", failed.stdout)
