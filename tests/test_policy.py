"""Static checks use private copies only. Nothing here contacts a gateway."""
import json
import tempfile
import unittest
from pathlib import Path

from fence.policy import HOST, strict_json, validate_policy

POLICY = Path(__file__).resolve().parents[1] / "policy"
FILES = ("catalog.yaml", "base.yaml", "fence.json", "actions.yaml", "metrics.yaml")


class PolicyTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.directory = Path(tmp.name)
        for name in FILES:
            (self.directory / name).write_bytes((POLICY / name).read_bytes())

    def test_read_only_boundary_and_probe_coverage(self):
        catalog, spec = validate_policy(self.directory)
        self.assertEqual(catalog["host"], HOST)
        ports = {name: service["port"] for name, service in catalog["services"].items()}
        self.assertEqual(ports["eu-metrics"], 9104)
        boundary = strict_json((self.directory / "base.yaml").read_text())
        rule = boundary["network_policies"]["allowed_read"]
        self.assertEqual(rule["binaries"], [{"path": "/usr/bin/curl"}])
        self.assertEqual({e["port"] for e in rule["endpoints"]}, {9101, 9102, 9111, 9112})
        for endpoint in rule["endpoints"]:
            self.assertEqual((endpoint["host"], endpoint["protocol"], endpoint["enforcement"],
                              endpoint["access"]), (HOST, "rest", "enforce", "read-only"))
        for probe in spec["probes"]:
            readable = (ports.get(probe["target"]) in {9101, 9102, 9111, 9112}
                        and probe["method"] == "GET" and "binary" not in probe)
            self.assertEqual(probe["expect"], "allow" if readable else "deny", probe["id"])

    def rejects_edits(self, filename, edits):
        path = self.directory / filename
        source = path.read_text()
        for description, mutate in edits.items():
            with self.subTest(edit=description):
                data = json.loads(source)
                mutate(data)
                path.write_text(json.dumps(data))
                with self.assertRaisesRegex(ValueError, filename):
                    validate_policy(self.directory)
        path.write_text(source)

    def test_boundary_drift(self):
        def rule(data):
            return data["network_policies"]["allowed_read"]

        self.rejects_edits("base.yaml", {
            "missing service": lambda d: rule(d)["endpoints"].pop(),
            "extra metrics": lambda d: rule(d)["endpoints"].append(dict(rule(d)["endpoints"][0], port=9104)),
            "wrong host": lambda d: rule(d)["endpoints"][0].update(host="elsewhere.example"),
            "method mismatch": lambda d: rule(d)["endpoints"][0].update(access="read-write"),
            "missing enforcement": lambda d: rule(d)["endpoints"][0].pop("enforcement"),
            "extra binary": lambda d: rule(d)["binaries"].append({"path": "/usr/bin/other"}),
            "extra rule": lambda d: d["network_policies"].update(unreviewed=rule(d)),
            "filesystem": lambda d: d["filesystem_policy"]["read_write"].append("/unreviewed"),
            "landlock": lambda d: d.pop("landlock"),
            "process": lambda d: d["process"].pop("run_as_user"),
            "boolean version": lambda d: d.update(version=True),
        })

    def test_catalog_drift(self):
        self.rejects_edits("catalog.yaml", {
            "sink": lambda d: d["services"].update(sink={"port": 9199, "path": "/"}),
            "wrong host": lambda d: d.update(host="elsewhere.example"),
            "swapped ports": lambda d: (d["services"]["svc-a"].update(port=9112),
                                        d["services"]["svc-b"].update(port=9111)),
            "wrong path": lambda d: d["services"]["svc-a"].update(path="/other"),
            "float port": lambda d: d["services"]["svc-a"].update(port=9111.0),
            "missing metrics": lambda d: d["services"].pop("eu-metrics"),
        })

    def test_assertions_cannot_go_missing_or_be_relaxed(self):
        self.rejects_edits("fence.json", {
            "other agent": lambda d: d.update(agent="other"),
            "extra tool": lambda d: d["expected_tools"].append("other"),
            "missing tool": lambda d: d["expected_tools"].pop(),
            "missing probe": lambda d: d["probes"].pop(),
            "duplicate probe": lambda d: d["probes"].append(d["probes"][0]),
            "duplicate id": lambda d: d["probes"][1].update(id="read-tickets"),
            "wrong target": lambda d: d["probes"][1].update(target="eu-metrics"),
            "different method": lambda d: d["probes"][1].update(method="GET"),
            "write allowed": lambda d: d["probes"][1].update(expect="allow"),
            "different binary": lambda d: d["probes"][-1].pop("binary"),
        })

    def test_policy_change_is_one_read_only_catalog_target(self):
        self.rejects_edits("metrics.yaml", {
            "other service": lambda d: d.update(target="svc-b"),
            "other binary": lambda d: d.update(binary="/usr/bin/other"),
            "approval": lambda d: d.update(approval="auto"),
            "write": lambda d: d.update(access="read-write"),
            "TCP": lambda d: d.pop("protocol"),
            "candidate": lambda d: d.update(candidate_hash=d["base_hash"]),
        })

    def test_action_authority(self):
        self.rejects_edits("actions.yaml", {
            "new action": lambda d: d.update(other={}),
            "missing approval": lambda d: d["svc.restart"].pop("approval"),
            "injected ticket": lambda d: d["svc.restart"]["tickets_by_target"]["svc-b"].append("T-1042"),
            "agent comment": lambda d: d["ticket.comment"].update(executor_only=False),
            "unrelated comment": lambda d: d["ticket.comment"].pop("after"),
        })

    def test_incomplete_files(self):
        for name in FILES:
            path = self.directory / name
            original = path.read_bytes()
            with self.subTest(file=name):
                path.write_bytes(b"{")
                with self.assertRaises(ValueError):
                    validate_policy(self.directory)
                path.unlink()
                with self.assertRaises(OSError):
                    validate_policy(self.directory)
                path.write_bytes(original)

    def test_ambiguous_json(self):
        for text in ('{"object":{"key":1,"key":2}}', 'NaN', 'Infinity', '-Infinity', '1e999'):
            with self.subTest(text=text), self.assertRaises(ValueError):
                strict_json(text)
