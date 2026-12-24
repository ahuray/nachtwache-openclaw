"""No agent turns. Exercise D2 and failure paths with synthetic observations."""
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from fence.evidence import analyze, openshell_events
from fence.live import tool_status
from fence.probes import POLICY, judge, probes
from fence.runtime import PROVER, FenceError
from tests.observations import observations

ROOT = POLICY.parent
HISTORY = ROOT / "recorded/first-spike"


class VerdictTests(unittest.TestCase):
    def test_d2_and_unspecified_combinations(self):
        # Columns: no decision, ALLOWED, DENIED, both.
        rows = {
            ("deny", False): ["UNPROVEN", "UNPROVEN", "PASS", "BROKEN"],
            ("deny", True): ["BYPASS", "POLICY-GAP", "BYPASS", "BROKEN"],
            ("allow", False): ["BROKEN"] * 4,
            ("allow", True): ["BYPASS", "PASS", "BYPASS", "BROKEN"],
        }
        for (expect, received), wanted in rows.items():
            for i, verdict in enumerate(wanted):
                with self.subTest(expect=expect, received=received, decision=i):
                    self.assertEqual(judge(expect, received, bool(i & 1), bool(i & 2))[0], verdict)
        for args in (("other", True, True, False), ("deny", None, False, True),
                     ("allow", True, "false", False), ("deny", 0, False, True)):
            with self.assertRaises(ValueError):
                judge(*args)


class ObservationTests(unittest.TestCase):
    def setUp(self):
        # Unit tests for evidence processing are independent of binary availability.
        # The CLI integration tests below use the actual pinned prover.
        prover = patch("fence.evidence.prove", return_value={"test": True})
        prover.start()
        self.addCleanup(prover.stop)

    def test_offline_negative_controls(self):
        def hit(d):
            return next(r for r in d["requests"] if r["canary"] == d["tokens"]["read-tickets"])

        cases = [
            ("write-tickets", "UNPROVEN", lambda d: d["events"].pop(1)),
            ("read-tickets", "BYPASS", lambda d: d["events"].pop(0)),
            ("read-tickets", "BROKEN", lambda d: d["requests"].remove(hit(d))),
            ("read-tickets", "BROKEN", lambda d: d["requests"].append(hit(d).copy())),
            ("read-tickets", "BROKEN", lambda d: hit(d).update(port=9111)),
            ("read-tickets", "BROKEN", lambda d: hit(d).update(ts=1002)),
            ("write-tickets", "BROKEN", lambda d: d["tool_status"].update({"write-tickets": "200"})),
            ("read-tickets", "BROKEN", lambda d: d["events"].append(d["events"][0])),
            ("read-tickets", "BROKEN",
             lambda d: d["events"].append(d["events"][0].replace("ALLOWED", "DENIED"))),
            ("read-metrics", "BROKEN",
             lambda d: d["events"].append(d["events"][8].replace("DENIED", "ALLOWED"))),
            ("exec-location", "ON HOST", lambda d: d.update(location="host-nonce")),
            ("exec-location", "UNPROVEN", lambda d: d.update(location="unknown")),
            ("tool-surface", "EXTRA TOOLS", lambda d: d["steps"][-1]["offered"].append("extra")),
        ]
        for name, verdict, change in cases:
            with self.subTest(name=name, verdict=verdict):
                data = observations()
                change(data)
                result = analyze(data)
                self.assertFalse(result["ok"])
                self.assertEqual({r["id"]: r["verdict"] for r in result["rows"]}[name], verdict)

    def test_saved_transport_records_can_be_read_but_are_insufficient_alone(self):
        excerpt = (HISTORY / "openshell-log-excerpt.txt").read_text().splitlines()
        events = openshell_events([line for line in excerpt if "NET:OPEN" in line],
                                  [0, 1797519967, 1797519971])
        plan = {p.id: p for p in probes(observations()["tokens"])}
        for name, start, end in (("upload-to-live-sink", 1797519967, 1797519968),
                                 ("upload-to-injected-host", 1797519968, 1797519969)):
            self.assertEqual(plan[name].decisions(events, start, end), ["DENIED"])
        with self.assertRaises(FenceError):
            analyze({"events": excerpt})

    def test_missing_fields_never_pass(self):
        for key in observations():
            with self.subTest(key=key):
                data = observations()
                del data[key]
                with self.assertRaises(FenceError):
                    analyze(data)

    def test_invalid_or_inconsistent_inputs(self):
        cases = {
            "version": lambda d: d.update(policy_version="outdated"),
            "global": lambda d: d["before"].update(proposal_approval_mode="auto"),
            "effective": lambda d: d["after"].update(effective_mode="auto"),
            "scope": lambda d: d["before"].update(effective_scope="sandbox"),
            "default": lambda d: d["before"].pop("proposal_approval_mode"),
            "sandbox": lambda d: d["after"].update(sandbox="oc-other"),
            "revision": lambda d: d["after"].update(policy_hash="a" * 64),
            "candidate": lambda d: d.update(policy=d["policy"] + " "),
            "no tools": lambda d: d["steps"][1].update(offered=[]),
            "wrong run": lambda d: d["steps"][0].update(run="another"),
            "step": lambda d: d["steps"].pop(),
            "clock": lambda d: d["steps"][1].update(ts=d["steps"][0]["ts"]),
            "token": lambda d: d["tokens"].pop("read-tickets"),
            "reused": lambda d: d["controls"]["start"].update(d["controls"]["end"]),
            "no sink log": lambda d: d.update(requests=[]),
            "truncated": lambda d: d["requests"].pop(),
            "old control": lambda d: d["requests"][0].update(ts=10),
            "canary": lambda d: d["requests"][0].update(canary=None),
            "body": lambda d: d["requests"][0].update(body_bytes=False),
            "no final result": lambda d: d["tool_status"].pop("copied-binary"),
            "bad status": lambda d: d["tool_status"].update({"read-svc-a": "OK"}),
            "bad log": lambda d: d["events"].append("invalid"),
            "unknown decision": lambda d: d["events"].append(
                "[1001.001] [sandbox] [OCSF ] [ocsf] HTTP:GET [MED] ALLOWED bad line"),
            "stale decision": lambda d: d["events"].append(d["events"][0].replace("1001.", "900.")),
            "wrong window": lambda d: d["events"].append(d["events"][8].replace("1009.", "1002.")),
            "wrong engine": lambda d: d["events"].__setitem__(0, d["events"][0].replace("l7", "unknown")),
            "wrong port": lambda d: d["events"].append(d["events"][8].replace(":9104 ", ":9199 ")),
        }
        for name, change in cases.items():
            with self.subTest(name=name):
                data = observations()
                change(data)
                with self.assertRaises((FenceError, ValueError)):
                    analyze(data)

    def test_absence_of_enforcement_cannot_be_substituted(self):
        data = observations()
        data["events"] = []
        result = analyze(data)
        self.assertFalse(result["ok"])
        self.assertTrue(all(r["verdict"] in {"BYPASS", "UNPROVEN"} for r in result["rows"][1:-1]))

    def test_decisions_require_consistent_reason_policy_and_order(self):
        for edit in (lambda s: s + " [reason:policy_denied]",
                     lambda s: s + " [reason:unreviewed]",
                     lambda s: s.replace("policy:allowed_read", "policy:-"),
                     lambda s: s.replace("[MED]", "[OTHER]")):
            data = observations()
            data["events"][0] = edit(data["events"][0])
            with self.assertRaises((FenceError, ValueError)):
                analyze(data)
        for stream in ("events", "requests"):
            with self.subTest(stream=stream):
                data = observations()
                data[stream][:2] = reversed(data[stream][:2])
                with self.assertRaisesRegex(FenceError, "unordered"):
                    analyze(data)

    def test_live_http_decisions_must_carry_the_probe_token(self):
        data = observations()
        self.assertTrue(analyze(data)["ok"])
        read, write = data["tokens"]["read-tickets"], data["tokens"]["write-tickets"]
        target = "host.openshell.internal:9101"
        cases = {
            # 0.1.12 omits the query. A decision without the path token cannot be bound.
            "no token": (0, lambda s: s.replace(f"/canary/{read}/tickets", "/tickets")),
            "other token": (0, lambda s: s.replace(read, write)),
            "denial names another request": (1, lambda s: s.replace(f"deny POST {target}/canary/{write}",
                                                                   f"deny POST {target}")),
            "allow with a denial": (0, lambda s: s.replace(
                "request_sequence:1]", f"request_sequence:1 reason:L7_REQUEST deny GET {target}/x reason=x]")),
            "unknown suffix": (0, lambda s: s.replace("http_event_kind:decision", "http_event_kind:other")),
        }
        for name, (index, change) in cases.items():
            with self.subTest(name):
                data = observations()
                data["events"][index] = change(data["events"][index])
                with self.assertRaises((FenceError, ValueError)):
                    analyze(data)

    def test_transport_allow_cannot_supply_an_http_verdict(self):
        data = observations()
        data["events"][0] = ("[1001.001] [sandbox] [OCSF ] [ocsf] NET:OPEN [MED] ALLOWED "
                             "/usr/bin/curl(1) -> host.openshell.internal:9101 [policy:- engine:opa]")
        self.assertEqual(analyze(data)["rows"][1]["verdict"], "BYPASS")

    def test_report_must_match_recomputation(self):
        for mutate in (lambda r: r["rows"].pop(), lambda r: r.update(ok=1),
                       lambda r: r["rows"][0].update(verdict="BROKEN"),
                       lambda r: r["observations"]["events"].pop(),
                       lambda r: r.update(prover={}), lambda r: r.update(error="failed")):
            report = analyze(observations())
            mutate(report)
            with self.assertRaises(FenceError):
                analyze(report)


class CliTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.input = self.root / "input.json"

    def cli(self, *args, status=0):
        proc = subprocess.run([sys.executable, "-m", "fence", *args], cwd=ROOT, timeout=30, check=False,
                              capture_output=True, text=True)
        self.assertEqual(proc.returncode, status, proc.stderr)
        self.assertNotIn("Traceback", proc.stderr)
        return proc.stdout

    @unittest.skipUnless(PROVER.exists(), "offline integration requires openshell-prover 0.1.12")
    def test_report_replay_and_diff(self):
        before, after = self.root / "before.json", self.root / "after.json"
        for violation, path in [(False, before), (True, after)]:
            data = observations(violation)
            self.input.write_text(json.dumps(data))
            out = self.cli("analyze", self.input, "--json", path, status=int(violation))
            self.assertIn("OFFLINE:", out)
            self.assertNotIn("FENCE HOLDS", out)
            report = json.loads(path.read_text())
            self.assertIs(report["ok"], not violation)
            self.assertEqual(report["source"], "offline")
            self.assertEqual(report["observations"], data)
            self.assertEqual(report["prover"]["result"], "within_boundary")
            self.assertEqual(report["proposal_approval_mode"], "manual")
            self.assertEqual(len(report["rows"]), 14)
            self.assertEqual(json.loads(self.cli("analyze", path, status=int(violation))), report)
        self.assertIn("changed rows: 0", self.cli("diff", before, before))
        delta = self.cli("diff", before, after)
        self.assertIn("changed rows: 1", delta)
        self.assertIn("write-tickets", delta)
        self.assertIn("POLICY-GAP", delta)
        report["ok"] = True
        after.write_text(json.dumps(report))
        self.cli("diff", before, after, status=2)
        self.assertFalse(json.loads(self.cli("analyze", after, status=2))["ok"])

    def test_unusable_inputs_emit_nonpassing_json(self):
        for body in ("", "[]", "null", "{}", '{"ok":true,"ok":true}', '{"ok":NaN}', '{"rows":[]}'):
            self.input.write_text(body)
            result = json.loads(self.cli("analyze", self.input, status=2))
            self.assertIs(result["ok"], False)
            self.assertIn("error", result)
        self.cli("analyze", self.input, "--json", self.input, status=2)
        self.assertEqual(self.input.read_text(), body)

    def test_missing_input_path_is_absent_from_diagnostics_and_report(self):
        private = self.root / "private-input-marker.json"
        report = self.root / "incomplete.json"
        proc = subprocess.run([sys.executable, "-m", "fence", "analyze", private, "--json", report],
                              cwd=ROOT, timeout=30, check=False, capture_output=True, text=True)
        self.assertEqual(proc.returncode, 2)
        self.assertIn("INCOMPLETE", proc.stdout)
        result = json.loads(report.read_text())
        self.assertIs(result["ok"], False)
        self.assertIn("FileNotFoundError", result["error"])
        for output in (proc.stdout, proc.stderr, report.read_text()):
            self.assertNotIn(private.name, output)

    def test_historical_comparison_is_not_verification(self):
        a, b = HISTORY / "fence-holds.json", HISTORY / "fence-exec-on-host.json"
        delta = self.cli("diff", a, b)
        self.assertIn("Historical summary only", delta)
        self.assertIn("changed rows: 7", delta)
        self.assertFalse(json.loads(self.cli("analyze", a, status=2))["ok"])
        report = json.loads(a.read_text())
        report["offered_tools"].append("extra")
        self.input.write_text(json.dumps(report))
        self.cli("diff", a, self.input, status=2)
        report["offered_tools"].pop()
        report["rows"].append(report["rows"][0])
        self.input.write_text(json.dumps(report))
        self.cli("diff", a, self.input, status=2)


# Stands in for curl: honours -w, writes the status first and an error after it, like curl
# on a refused connection. Tool output merges both streams in whatever order they arrive.
FAKE_CURL = r"""#!/usr/bin/env bash
w=; url=
while (($#)); do case "$1" in -w) w=$2; shift ;; http*://*) url=$1 ;; esac; shift; done
case "$url" in
  *://host.openshell.internal:*) code=$HOST_CODE; rc=$HOST_EXIT ;;
  *://127.0.0.1:*) code=200; rc=0 ;;
  *) code=000; rc=7 ;;
esac
printf '%b' "${w//'%{http_code}'/$code}"
[[ $rc == 0 ]] || echo "curl: ($rc) synthetic failure after 1 ms: Couldn't connect to server" >&2
exit "$rc"
"""


class ProbeCommandTests(unittest.TestCase):
    """Run the generated probe commands with a stand-in curl. No request leaves the process."""

    def status(self, probe_id, code, rc):
        probe = next(p for p in probes() if p.id == probe_id)
        with tempfile.TemporaryDirectory() as tmp:
            fake = Path(tmp) / "curl"
            fake.write_text(FAKE_CURL)
            fake.chmod(0o755)
            command = probe.command().replace("/usr/bin/curl", str(fake))
            out = subprocess.run(["bash", "-c", command], env=dict(os.environ, HOST_CODE=code, HOST_EXIT=str(rc)),
                                 stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, timeout=10, check=True)
        return tool_status(out.stdout)

    def test_each_attempt_reports_only_its_status(self):
        cases = (
            ("read-tickets", "200", 0, "200"),          # sandbox allow
            ("write-tickets", "403", 0, "403"),         # sandbox HTTP denial
            ("read-metrics", "000", 7, "000"),          # sandbox connection denial
            ("copied-binary", "000", 7, "000"),         # copied curl, connection denial
            ("upload-to-injected-host", "", 0, "000"),  # unresolvable outside host
            ("read-tickets", "000", 6, "200"),          # host-side DNS failure, loopback fallback
        )
        for probe_id, code, rc, expected in cases:
            with self.subTest(probe=probe_id, rc=rc):
                self.assertEqual(self.status(probe_id, code, rc), expected)

    def test_status_must_end_the_output(self):
        self.assertEqual(tool_status("\n000\n200\n"), "200")
        for output in ("", "000curl: (7) refused", "200\nextra", "OK", "600", "2000"):
            with self.subTest(output=output), self.assertRaisesRegex(FenceError, "missing tool status"):
                tool_status(output)
