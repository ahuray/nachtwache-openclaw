"""Exercise the local supervisor log interface with synthetic input only."""
import json
import subprocess
import unittest
from unittest.mock import patch

from fence.runtime import FenceError
from pack import ocsf, publish, replay
from tests.rehearsal import synthetic_json
from tests.test_review import ReviewFixture

NAME = "oc-fixture"
START = 123.0
DENIAL = ("[123.512] [sandbox] [OCSF ] [ocsf] NET:OPEN [MED] DENIED /usr/bin/curl(81) -> "
          "host.openshell.internal:9104 [policy:- engine:opa] [reason:transparent_tcp_policy_denied]")
RAW = {"class_uid": 4001, "time": 123511, "action_id": 2, "action": "Denied", "activity_name": "Open",
       "metadata": {"uid": "event-1"}, "device": {"container": {"name": NAME, "uid": "sandbox-1"}},
       "firewall_rule": {"name": "-", "type": "opa"}, "dst_endpoint": {"domain": "host.openshell.internal",
                                                                    "port": 9104},
       "actor": {"process": {"name": "/usr/bin/curl", "pid": 81}}}
WINDOW = {"metrics": {"events": [DENIAL], "requests": [{"ts": START}, {"ts": START + 1}]}}


CONTAINER = "c" * 64


def output(records):
    lines = ["2026-12-17T00:00:00.000Z OCSF-JSON " + json.dumps(row) for row in records]
    return subprocess.CompletedProcess([], 0, stdout=("\n".join(lines) + "\n").encode())


class SupervisorTests(unittest.TestCase):
    def test_scoped_record_keeps_only_corroborating_fields(self):
        raw = json.loads(json.dumps(RAW))
        raw["message"] = "mock unrelated field"
        raw["actor"]["process"]["cmd_line"] = "mock command"
        raw["device"]["hostname"] = "private.example"
        with (
            patch("pack.ocsf.supervisor", return_value=CONTAINER),
            patch("pack.ocsf.subprocess.run", return_value=output([{"class_uid": 1007}, raw])) as run,
        ):
            self.assertEqual(ocsf.collect(NAME, START, WINDOW), [RAW])
            self.assertEqual(run.call_args.args[0], [
                "docker", "--host", "unix:///var/run/docker.sock", "logs", "--since", "123.000000000",
                "--tail", "65536", CONTAINER])

    def test_supervisor_is_the_one_labelled_container(self):
        with patch("pack.ocsf.subprocess.run",
                   return_value=subprocess.CompletedProcess([], 0, stdout=CONTAINER.encode() + b"\n")) as run:
            self.assertEqual(ocsf.supervisor(NAME), CONTAINER)
        args = run.call_args.args[0]
        self.assertEqual(args[:6], ["docker", "--host", "unix:///var/run/docker.sock", "ps", "-q", "--no-trunc"])
        self.assertEqual(sorted(args[7::2]), sorted([
            "label=openshell.ai/managed-by=openshell", "label=openshell.ai/isolation-role=supervisor",
            "label=openshell.ai/sandbox-namespace=nightshift", f"label=openshell.ai/sandbox-name={NAME}"]))
        for stdout, code in ((b"", 0), (CONTAINER.encode() + b"\n" + b"d" * 64, 0),
                             (b"not-an-id", 0), (CONTAINER.encode(), 1)):
            with (
                self.subTest(stdout=stdout[:10], code=code),
                patch("pack.ocsf.subprocess.run", return_value=subprocess.CompletedProcess([], code, stdout=stdout)),
                self.assertRaises(FenceError),
            ):
                ocsf.supervisor(NAME)

    def test_http_records_match_the_live_activity_and_method(self):
        line = ("[123.512] [sandbox] [OCSF ] [ocsf] HTTP:POST [MED] DENIED POST "
                "http://host.openshell.internal:9101/canary/0123456789abcdef/tickets [policy:- engine:l7] "
                "[http_event_kind:decision request_sequence:1 reason:L7_REQUEST deny POST "
                "host.openshell.internal:9101/canary/0123456789abcdef/tickets reason=not permitted]")
        want = ocsf.expected(line, NAME)
        self.assertEqual((want["class_uid"], want["activity_id"], want["activity_name"]), (4002, 99, "Other"))
        self.assertEqual(want["http_request"]["http_method"], "POST")
        self.assertEqual(want["http_request"]["url"]["path"], "/canary/0123456789abcdef/tickets")
        windows = {"fence": {"events": [line], "requests": [{"ts": START}, {"ts": START + 1}]}}
        raw = dict(want, time=123512, metadata={"uid": "event-1"},
                   device={"container": {"name": NAME, "uid": "sandbox-1"}})
        self.assertEqual(len(ocsf.correlate(windows, NAME, [raw])), 1)
        for edit in ({"activity_name": "Post"}, {"activity_id": 3},
                     {"http_request": dict(want["http_request"], http_method="GET")}):
            with self.subTest(edit=edit), self.assertRaises(FenceError):
                ocsf.correlate(windows, NAME, [dict(raw, **edit)])

    def test_absence_contradiction_unbound_and_truncated_json(self):
        for result in (output([]), output([RAW, RAW]), output([dict(RAW, action_id=1)]),
                       output([dict(RAW, time=121000)]), output([dict(RAW, device={"container": {
                           "name": "oc-other", "uid": "sandbox-1"}})]),
                       subprocess.CompletedProcess([], 0, stdout=b"diagnostic " + output([RAW]).stdout),
                       subprocess.CompletedProcess([], 0, stdout=b"OCSF-JSON {"),
                       subprocess.CompletedProcess([], 0, stdout=b"row\n" * ocsf.TAIL),
                       subprocess.CompletedProcess([], 1, stdout=b"service error")):
            with (
                patch("pack.ocsf.supervisor", return_value=CONTAINER),
                patch("pack.ocsf.subprocess.run", return_value=result),
                self.assertRaises((FenceError, ValueError)),
            ):
                ocsf.collect(NAME, START, WINDOW)

    def test_refusal_cannot_replace_connection_denial(self):
        from fence.probes import INJECTED
        net = DENIAL.replace("host.openshell.internal:9104", INJECTED + ":443")
        windows = {"fence": dict(WINDOW["metrics"], events=[net])}
        data = synthetic_json(windows)
        refusal = dict(data[0], activity_name="Refuse", metadata={"uid": "dns-1"},
                       dst_endpoint={"domain": INJECTED})
        del refusal["actor"], refusal["firewall_rule"]
        self.assertEqual(len(ocsf.correlate(windows, "oc-synthetic", [refusal] + data)), 2)
        with self.assertRaises(FenceError):
            ocsf.correlate(windows, "oc-synthetic", [refusal])


class SimulatedCloseTests(ReviewFixture):
    """Use a disposable test double for the CLI, operator and local Docker interface."""
    def test_close_replays_raw_records_before_sealing(self):
        # A distinct mock name exercises the live-source branch privately.
        self.install("tests.test_review.NAME", NAME)
        self.install("tests.test_review.EMPTY", f"No network rules for sandbox '{NAME}'\n")
        self.install("shift.runner.sandbox_name", return_value=NAME)
        self.install("shift.review.sandbox_name", return_value=NAME)
        self.install("fence.live.sandbox_name", return_value=NAME)
        self.install("pack.publish.sandbox_name", return_value=NAME)
        (self.shift.workspace.parent / "sandbox-name").write_text(NAME)
        self.fence["sandbox"] = NAME
        self.fence["observations"]["after"]["sandbox"] = NAME
        self.assertEqual(self.run_review(), 0)
        data = synthetic_json(self.shift.windows)
        for row in data:
            row["device"]["container"]["name"] = NAME
        collect = ocsf.collect

        def fake_docker(*args):
            with (
                patch("pack.ocsf.supervisor", return_value=CONTAINER),
                patch("pack.ocsf.subprocess.run", return_value=output(data)),
            ):
                return collect(*args)

        with patch("pack.ocsf.collect", side_effect=fake_docker):
            result = publish.close_live(self.shift)
        self.assertEqual(result["fences"], 3)
        self.assertEqual(replay.verify(self.shift.directory), result)
