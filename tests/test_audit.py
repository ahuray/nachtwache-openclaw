"""Only the expected operator finding is suitable for the isolated control."""
import io
import json
import unittest

from recipe.audit import KEY, LIMIT, observation


class AuditTests(unittest.TestCase):
    def setUp(self):
        self.row = {"checkId": KEY, "title": "Agent operator routes exec to the Gateway",
                    "severity": "critical", "detail": "OpenShell mode=all with tools.exec.host=gateway. PRIVATE"}
        self.report = {"findings": [self.row], "deep": {"gateway": {"attempted": True, "ok": True}},
                       "summary": {"critical": 1, "warn": 0, "info": 0}}

    def read(self, kind="deep"):
        return observation(kind, io.BytesIO(json.dumps(self.report).encode()))

    def test_partial_gateway_failure_and_suppression_leave_result_unavailable(self):
        with self.assertRaises(ValueError):
            self.read("ordinary")
        for changed in (
            {"gateway": {"attempted": False, "ok": True}},
            {"gateway": {"attempted": True, "ok": False}}, None,
        ):
            self.report["deep"] = changed
            with self.subTest(deep=changed), self.assertRaises(ValueError):
                self.read()
        del self.report["deep"]
        self.report["suppressedFindings"] = [self.row]
        with self.assertRaises(ValueError):
            self.read("ordinary")

    def test_wrong_agent_key_or_severity_and_error_finding_are_never_clearance(self):
        for changed in (
            {"severity": "info"}, {"title": "Agent other routes exec to the Gateway"},
            {"detail": "PRIVATE"}, {"checkId": "plugins.nachtwache-audit.security_audit_failed"},
            {"checkId": "gateway.probe_failed"},
        ):
            self.report["findings"] = [self.row | changed]
            with self.subTest(changed=changed), self.assertRaises(ValueError):
                self.read()

    def test_rejects_mismatched_counts_and_duplicate_diagnostics(self):
        self.report["findings"] *= 2
        with self.assertRaises(ValueError):
            self.read()
        self.report["summary"]["critical"] = 2
        with self.assertRaises(ValueError):
            self.read()

    def test_rejects_oversize_and_duplicate_fields_without_reading_the_entire_stream(self):
        for raw in (b'{"findings": [], "findings": []}', b'x'*(LIMIT+100)):
            stream = io.BytesIO(raw)
            with self.assertRaises(ValueError):
                observation("ordinary", stream)
            self.assertLessEqual(stream.tell(), LIMIT + 1)

    def test_explanation_requires_the_operator_and_redacts_free_text(self):
        self.report = {"agentId": "operator", "sandbox": {"mode": "all", "backend": "openshell",
                       "workspaceRoot": "PRIVATE", "sessionIsSandboxed": False}}
        self.assertIn("runtime: direct", self.read("explain"))
        self.assertNotIn("PRIVATE", self.read("explain"))
        self.report["agentId"] = "other"
        with self.assertRaises(ValueError):
            self.read("explain")
