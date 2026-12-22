"""Exercise the pinned offline policy checker and synthetic settings readbacks."""
import json
import subprocess
import unittest
from unittest.mock import patch

from fence.probes import POLICY
from fence.runtime import (
    DOMAINS,
    PROVER,
    FenceError,
    boundary,
    check_state,
    invoke,
    prove,
    reuse_proofs,
    settings,
)


class RuntimeTests(unittest.TestCase):
    @unittest.skipUnless(PROVER.exists(), "requires local openshell-prover 0.1.12")
    def test_actual_prover_requires_both_directions(self):
        base = (POLICY / "base.yaml").read_text()
        self.assertEqual(prove(base)["result"], "within_boundary")
        for extra in (False, True):
            with self.subTest(extra=extra):
                synthetic = json.loads(base)
                endpoints = synthetic["network_policies"]["allowed_read"]["endpoints"]
                if extra:
                    endpoints.append(dict(endpoints[0], port=9104))
                else:
                    endpoints.pop()
                with self.assertRaisesRegex(FenceError, "boundary" if extra else "cover"):
                    prove(json.dumps(synthetic))

    def test_incomplete_or_contradictory_prover_output(self):
        record = {
            "prover_version": "0.1.12",
            "check": "boundary",
            "schema_version": 1,
            "inputs": {"candidate": "a", "boundary": "b"},
            "result": "within_boundary",
            "exit_code": 0,
            "coverage": {"domains": sorted(DOMAINS)},
            "counterexample": None,
            "reason_code": None,
            "reason": None,
        }
        change: dict
        for change in (
            {"coverage": {"domains": ["network_l4"]}},
            {"prover_version": "0.1.13"},
            {"inputs": {"candidate": "b", "boundary": "a"}},
            {"result": "inconclusive"},
            {"result": "unsupported"},
            {"result": "exceeds_boundary"},
            {"exit_code": False},
            {"counterexample": {}},
            {"reason_code": "unexpected"},
            {"check": "unknown"},
            {"schema_version": 2},
            {"exit_code": 1},
            {},
        ):
            with self.subTest(change=change):
                proc = subprocess.CompletedProcess([], 0 if change else 1, json.dumps(record | change))
                with patch("fence.runtime.invoke", return_value=proc), self.assertRaises(FenceError):
                    boundary("a", "b")

    def test_proofs_are_reused_only_inside_a_scan_and_only_after_success(self):
        text = (POLICY / "base.yaml").read_text()
        with patch("fence.runtime.invoke", wraps=invoke) as calls:
            with reuse_proofs():
                first = prove(text)
                first["result"] = "edited by a caller"
                self.assertEqual(prove(text)["result"], "within_boundary")
                self.assertEqual(calls.call_count, 2)
                for _ in range(2):
                    with self.assertRaises(FenceError):
                        prove(text.replace("9111", "9113"))
                self.assertGreaterEqual(calls.call_count, 4)
                with self.assertRaises(FenceError):
                    prove(text, metrics=True)
            count = calls.call_count
            prove(text)
            prove(text)
            self.assertEqual(calls.call_count, count + 4)

    def test_missing_binary(self):
        with patch("fence.runtime.PROVER", POLICY / "absent"), self.assertRaises(FenceError):
            prove((POLICY / "base.yaml").read_text())

    def test_command_error_keeps_only_operation_and_status(self):
        command = [str(PROVER), "check", "private-argument"]
        response = subprocess.CompletedProcess(command, 1, "private-output", "private-error")
        with patch("fence.runtime.subprocess.run", return_value=response), self.assertRaises(FenceError) as err:
            invoke(command)
        self.assertEqual(str(err.exception), "openshell-prover check failed (exit 1)")

    def test_explicit_global_and_effective_manual_readbacks(self):
        name = "oc-synthetic"
        gateway = {"scope": "global", "settings": {"proposal_approval_mode": "manual"}}
        effective = {
            "sandbox": name,
            "policy_hash": "b" * 64,
            "settings": {"proposal_approval_mode": {"scope": "global", "value": "manual"}},
        }
        with patch("fence.runtime.shell", side_effect=[json.dumps(gateway), json.dumps(effective)]) as call:
            state = settings(name)
        self.assertEqual(call.call_args_list[0].args, ("settings", "get", "--global", "--json"))
        self.assertEqual(call.call_args_list[1].args, ("settings", "get", name, "--json"))
        self.assertEqual(check_state(name, state), effective["policy_hash"])
        for field in ("global_scope", "effective_scope", "sandbox", "policy_hash",
                      "effective_mode", "proposal_approval_mode"):
            with self.subTest(field=field), self.assertRaises(FenceError):
                check_state(name, state | {field: "unknown"})
