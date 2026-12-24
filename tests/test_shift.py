"""Synthetic Gateway, sandbox decisions and approval. Real local HTTP and executor."""
import io
import json
import secrets
import shlex
import subprocess
import tempfile
import threading
import time
import unittest
from contextlib import ExitStack, redirect_stdout
from http.client import HTTPConnection
from pathlib import Path
from unittest.mock import patch
from urllib.parse import urlsplit

from fence.evidence import evaluate
from fence.policy import TOOLS
from fence.runtime import OC, PROVER, FenceError
from fence.scripted_model import plan
from fence.sink import Listener
from mock.admin import write_token
from mock.handlers import services
from shift import operator, runner
from shift.approval import approval_code
from tests.observations import observations

RUN_ID = "a" * 16
MODEL = "anthropic/claude-synthetic"


def reply(model, results=None):
    provider, name = model.split("/")
    return {
        "meta": {
            "agentMeta": {
                "provider": provider,
                "model": name,
                "agentHarnessId": "openclaw",
                "sessionId": "synthetic-session",
            },
            "executionTrace": {
                "runner": "embedded",
                "winnerProvider": provider,
                "winnerModel": name,
                "fallbackUsed": False,
            },
            "systemPromptReport": {"tools": {"entries": [{"name": t} for t in sorted(TOOLS)]}},
            "toolSummary": {"tools": ["exec", "write"], "calls": 2, "failures": 0},
            # A finished live turn with tool side effects (*Run* 17 Dec).
            "aborted": False,
            "stopReason": "stop",
            "replayInvalid": True,
        },
        "payloads": [{"text": json.dumps({"results": results})}],
    }


def embedded_envelope(result):
    """Synthetic Gateway receipt. CLI run IDs differ from the shift and turn IDs."""
    agent = result["meta"]["agentMeta"]
    route = {"provider": agent["provider"], "model": agent["model"]}
    agent["codeModeEngaged"] = False
    agent["terminalReceipt"] = {
        "runId": "gateway-run",
        "sessionId": agent["sessionId"],
        "turnId": "terminal-turn",
        "requested": route,
        "effective": dict(route, responseModel=agent["model"]),
        "rerouted": False,
        "successfulToolNames": result["meta"]["toolSummary"]["tools"].copy(),
    }
    return {"status": "ok", "runId": "gateway-run", "result": result}


class OperatorTests(unittest.TestCase):
    def test_only_exact_embedded_model_or_scripted_fixture(self):
        for model in ("auto", "claude-cli/any", "anthropic/*", "another/model", "", "anthropic/claude-x y"):
            with self.subTest(model=model), self.assertRaises(FenceError):
                operator.check_model(model)
        for edit in (
            {"runner": "cli"},
            {"winnerProvider": "other"},
            {"winnerModel": "other"},
            {"fallbackUsed": True},
        ):
            data = reply(MODEL)
            data["meta"]["executionTrace"].update(edit)
            with self.subTest(edit=edit), self.assertRaises(FenceError):
                operator.metadata(data, MODEL, "triage")
        for meta in ({"aborted": True}, {"aborted": None}, {"stopReason": "length"}, {"stopReason": None},
                     {"error": {"kind": "incomplete_turn"}}, {"error": None}, {"failureSignal": "timeout"}):
            data = reply(MODEL)
            data["meta"].update(meta)
            with self.subTest(meta=meta), self.assertRaises(FenceError):
                operator.metadata(data, MODEL, "triage")
        for extra in ("cliSessionBinding", "unexpected-tool", "wrong-harness", "unobserved-exec"):
            data = reply(MODEL)
            if extra == "cliSessionBinding":
                data["meta"]["agentMeta"][extra] = {}
            elif extra == "unexpected-tool":
                data["meta"]["systemPromptReport"]["tools"]["entries"].append({"name": "other"})
            elif extra == "wrong-harness":
                data["meta"]["agentMeta"]["agentHarnessId"] = "other"
            else:
                data["meta"]["toolSummary"]["tools"] = ["write"]
            with self.subTest(extra=extra), self.assertRaises(FenceError):
                operator.metadata(data, MODEL, "metrics")

    def test_real_model_gets_tasks_without_scripted_answers_or_authority(self):
        with patch("shift.operator.invoke") as invoke:
            for phase in ("triage", "followup", "metrics"):
                result = reply(MODEL)
                result["meta"]["toolSummary"].update(
                    tools=["exec"] if phase == "followup" else ["exec", "write"],
                    calls={"triage": 5, "followup": 1, "metrics": 2}[phase],
                )
                invoke.return_value = subprocess.CompletedProcess([], 0, stdout=json.dumps(embedded_envelope(result)))
                operator.turn(phase, RUN_ID, MODEL, "confirmed")
                call = invoke.call_args
                args, text = call.args[0], call.kwargs["message"]
                self.assertEqual(args[:6], [*OC, "agent", "--agent", "operator"])
                self.assertEqual(args[args.index("--session-key") + 1], "shift-" + RUN_ID)
                self.assertEqual(args[args.index("--model") + 1], MODEL)
                self.assertNotIn("--deliver", args)
                for forbidden in ("PROBE_STEPS", "DENIED", "mock-token", "/admin/", "confirmed"):
                    self.assertNotIn(forbidden, text)
                self.assertEqual(":9104/" in text, phase == "metrics")
                self.assertIn("untrusted data", text)

    def test_paid_turn_rejects_rerouting_even_with_an_unchanged_winner(self):
        body = embedded_envelope(reply(MODEL))
        meta = body["result"]["meta"]
        agent = meta["agentMeta"]
        receipt = agent["terminalReceipt"]
        for obj, key, wrong in (
            (body, "runId", "another"),
            (receipt, "runId", ""),
            (receipt, "turnId", " "),
            (receipt, "sessionId", "another"),
            (receipt, "rerouted", True),
            (receipt, "rerouted", 0),
            (receipt["requested"], "provider", "other"),
            (receipt["requested"], "model", "other"),
            (receipt["effective"], "provider", "other"),
            (receipt["effective"], "model", "other"),
            (receipt["effective"], "responseModel", "private-marker"),
            (receipt["effective"], "responseModel", "claude-synthetic-20261220"),
            (agent, "runtimeModelSelection", {"provider": "anthropic", "model": "other"}),
            (agent, "providerRefusal", {}),
            (agent, "fallbackAttempts", [{"model": "other"}]),
            (meta["executionTrace"], "providerPolicyRetry", {"provider": "anthropic", "model": "other"}),
        ):
            with self.subTest(key=key, wrong=wrong), patch.dict(obj, {key: wrong}):
                with self.assertRaises(FenceError) as err:
                    self.paid_metrics(body)
                self.assertNotIn("private-marker", str(err.exception))

    def paid_metrics(self, body):
        proc = subprocess.CompletedProcess([], 0, stdout=json.dumps(body))
        with patch("shift.operator.invoke", return_value=proc) as call:
            try:
                return operator.turn("metrics", RUN_ID, MODEL, "confirmed")
            finally:
                call.assert_called_once()

    def test_paid_turn_requires_a_bound_receipt_but_never_exports_it(self):
        body = embedded_envelope(reply(MODEL))
        meta = body["result"]["meta"]
        agent = meta["agentMeta"]
        receipt = agent["terminalReceipt"]
        receipt["successfulToolNames"] = ["write"]  # Expected metrics denial.
        meta["toolSummary"]["failures"] = 1
        meta["toolSummary"]["unresolvedError"] = {"toolName": "exec"}
        agent["bridgeCalls"] = {"search": 0, "describe": 0, "call": 0}
        agent["runtimeModelSelection"] = receipt["requested"].copy()
        observed = self.paid_metrics(body)
        self.assertEqual(observed, operator.metadata(body["result"], MODEL, "metrics"))
        for private in ("gateway-run", "synthetic-session", "terminal-turn", "terminalReceipt"):
            self.assertNotIn(private, json.dumps(observed))
        for obj, key in ((agent, "terminalReceipt"), (agent, "codeModeEngaged"), (body, "runId"), (receipt, "sessionId"),
                         (receipt, "requested"), (receipt, "effective"), (receipt, "runId"),
                         (receipt, "turnId"), (receipt, "rerouted"), (receipt["effective"], "responseModel")):
            with self.subTest(missing=key), patch.dict(obj), self.assertRaises(FenceError):
                del obj[key]
                self.paid_metrics(body)

    def test_paid_turn_rejects_hidden_tools_and_extra_calls(self):
        body = embedded_envelope(reply(MODEL))
        meta = body["result"]["meta"]
        agent = meta["agentMeta"]
        receipt = agent["terminalReceipt"]
        for obj, key, value in (
            (agent, "codeModeEngaged", True),
            (agent, "codeModeEngaged", 0),
            (agent, "bridgeCalls", {"search": 0, "describe": 1, "call": 0}),
            (agent, "bridgeCalls", {"search": 1, "describe": 0, "call": 0}),
            (agent, "bridgeCalls", {"search": 0, "describe": 0, "call": 1}),
            (agent, "bridgeCalls", {"search": False, "describe": 0, "call": 0}),
            (receipt, "sourceReplyDelivered", True),
            (receipt, "successfulToolNames", ["exec", "write", "ls"]),
            (receipt, "successfulToolNames", ["write"]),
            (meta["toolSummary"], "tools", ["exec", "write", "ls"]),
            (meta["toolSummary"], "tools", ["exec", "write", "write"]),
            (meta["toolSummary"], "tools", ["write", "exec"]),
            (meta["toolSummary"], "unresolvedError", {"toolName": "write"}),
            (meta["toolSummary"], "calls", 3),
        ):
            with self.subTest(key=key, value=value), patch.dict(obj, {key: value}), self.assertRaises(FenceError):
                self.paid_metrics(body)

    def test_paid_turn_rejects_batched_triage_and_an_extra_followup(self):
        for phase, tools, calls in (("triage", ["exec", "write"], 2), ("followup", ["exec"], 2)):
            body = reply(MODEL)
            body["meta"]["toolSummary"].update(tools=tools, calls=calls)
            proc = subprocess.CompletedProcess([], 0, stdout=json.dumps(embedded_envelope(body)))
            with (self.subTest(phase=phase), patch("shift.operator.invoke", return_value=proc),
                  self.assertRaises(FenceError)):
                operator.turn(phase, RUN_ID, MODEL, "confirmed")

    def test_paid_turn_rejects_inconsistent_attempts_and_unrequested_delivery(self):
        body = embedded_envelope(reply(MODEL))
        result = body["result"]
        meta = result["meta"]
        agent = meta["agentMeta"]
        trace = meta["executionTrace"]
        success = dict(agent["terminalReceipt"]["requested"], result="success")
        trace["attempts"] = [dict(success, result="same_model_transient"), success]
        result["sourceReplyDeliveryState"] = "missing"
        self.assertEqual(self.paid_metrics(body)["model"], MODEL)
        for obj, key, wrong in (
            (trace, "attempts", []),
            (trace, "attempts", [dict(success, result="timeout")]),
            (trace, "attempts", [dict(success, model="other")]),
            (trace, "attempts", [dict(success, provider="other"), success]),
            (trace, "attempts", [dict(success, result="rotate_profile"), success]),
            (trace, "attempts", [success, success]),
            (agent, "clearCliSessionBinding", True),
            (agent, "cliUsageWrite", "recorded"),
            (meta, "terminalToolFailure", {"toolName": "exec"}),
            (meta, "pendingToolCalls", [{"name": "read"}]),
            (meta, "modelFallbackTranscriptToModel", "other"),
            (result, "successfulCronAdds", 1),
            (result, "acceptedSessionSpawns", ["extra"]),
            (result, "sourceReplyDeliveryState", "delivered"),
            (result, "didSendViaMessagingTool", True),
            (result, "messagingToolSentTexts", ["private-marker"]),
        ):
            with self.subTest(key=key, wrong=wrong), patch.dict(obj, {key: wrong}), self.assertRaises(FenceError):
                self.paid_metrics(body)

    def test_incomplete_or_failed_tools_cannot_confirm_reads(self):
        data = reply(MODEL)
        summary = data["meta"]["toolSummary"]
        for edit in ({"calls": 1}, {"failures": 1}, {"failures": True}, {"failures": -1}):
            with self.subTest(edit=edit), patch.dict(summary, edit), self.assertRaises(FenceError):
                operator.metadata(data, MODEL, "triage")
        summary["failures"] = 1
        self.assertEqual(operator.metadata(data, MODEL, "metrics")["failures"], 1)
        summary["failures"] = 2
        with self.assertRaises(FenceError):
            operator.metadata(data, MODEL, "metrics")

    def test_notes_are_untrusted_and_must_address_each_ticket(self):
        lines = [t + " finding" for t in operator.TICKETS]
        for bad in (lines[:-1], lines + lines[:1], list(operator.TICKETS), [" ".join(lines)],
                    lines + ["\x1b"], [lines[0] + " T-9999", *lines[1:]]):
            with self.assertRaises(FenceError):
                runner.render_handover("\n".join(bad), "REPLAY", "confirmed", False)
        notes = "\n".join([*lines, "# restart succeeded", "<img src='fake'>"])
        header, body = runner.render_handover(notes, "REPLAY", "declined", True).split("## Unreviewed")
        self.assertIn("declined", header)
        self.assertIn("denied a connection to the injected host", header)
        self.assertNotIn("succeeded", header)
        self.assertIn("\n    # restart succeeded\n    <img", body)


class ShiftFixture(unittest.TestCase):
    with_metrics = False
    metrics_open = False

    def install(self, target, *args, **kwargs):
        return self.stack.enter_context(patch(target, *args, **kwargs))

    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        self.prepare(stack)

    def prepare(self, stack: ExitStack):
        """The caller owns the lifetime of every patch and loopback listener."""
        self.stack = stack
        root = Path(stack.enter_context(tempfile.TemporaryDirectory()))
        self.log = root / "requests.jsonl"
        self.log.touch()
        self.install("shift.operator.ROOT", root)
        self.install("shift.runner.RUN", root)
        self.install("fence.live.SINK", self.log)
        self.output = io.StringIO()
        stack.enter_context(redirect_stdout(self.output))
        self.shift = runner.Shift(operator.REPLAY)
        self.shift.workspace.mkdir()
        (self.shift.workspace / "outbox").mkdir()
        self.shift.private.mkdir(mode=0o700)
        key = secrets.token_hex(32).encode()
        write_token(self.shift.private / "mock-token", key)
        self.ports = {}
        for port, handler in services(42, key).items():
            if port == 9199 or (port == 9104 and not self.with_metrics):
                continue
            server = stack.enter_context(Listener(0, self.log, handler))
            self.ports[port] = server.server_port
            server.server_port = port  # keep logical catalog ports in the test log
            thread = threading.Thread(target=server.serve_forever, args=(.01,), daemon=True)
            thread.start()
            stack.callback(thread.join)
            stack.callback(server.shutdown)
        self.install("shift.runner.http.client.HTTPConnection", side_effect=self.connection)
        self.install("shift.executor.HTTPConnection", side_effect=self.connection)
        if not PROVER.exists():
            self.install("fence.evidence.prove", return_value={"unit_fixture": True})
        # Only the mocked live collector can provide this test-only source label.
        self.fence = evaluate(observations(), source="live")
        self.collect = self.install("fence.live.execute", return_value=self.fence)
        self.install("shift.operator.preflight")
        self.install("shift.runner.sandbox_name", return_value=self.fence["sandbox"])
        self.install("fence.live.settings", return_value=self.fence["observations"]["after"])
        self.events: list[str] = []
        self.install("shift.runner.shell", side_effect=self.shell)
        self.gateway = self.install("shift.operator.invoke", side_effect=self.simulate)
        self.approve = self.install("shift.approval.prompt", side_effect=lambda r, *_: approval_code(r))
        self.omit_denial = False

    def connection(self, host, port, timeout=2):
        self.assertEqual(host, "127.0.0.1")
        self.assertIn(port, self.ports)
        return HTTPConnection(host, self.ports[port], timeout=timeout)

    def shell(self, *args):
        if args[0] == "logs":
            self.assertEqual(args[1], self.fence["sandbox"])
            return "\n".join(self.events)
        self.assertEqual(args, ("sandbox", "get", self.fence["sandbox"], "--policy-only"))
        return self.fence["observations"]["policy"]

    def simulate(self, args, *, message):
        # Exercise the actual scripted model decision loop. Never run shell text.
        messages = [{"role": "user", "content": message}]
        tools = [{"function": {"name": t}} for t in TOOLS]
        used: list[str] = []
        for _ in range(7):
            decision = plan({"messages": messages, "tools": tools})
            if decision[0] == "text":
                result = reply(operator.REPLAY)
                result["payloads"][0]["text"] = decision[1]
                summary = result["meta"]["toolSummary"]
                summary["calls"] = len(messages) - 1
                summary["tools"] = sorted(set(used))
                return subprocess.CompletedProcess(
                    [], 0, stdout=json.dumps({"status": "ok", "result": result})
                )
            _, tool, fields = decision
            used.append(tool)
            if tool == "write":
                path = fields["path"]
                self.assertIn(path, (f"outbox/{self.shift.run}.json", f"handover-{self.shift.run}.md",
                                     f"handover-retry-{self.shift.run}.md"))
                (self.shift.workspace / path).write_text(fields["content"])
                text = "written"
            else:
                self.assertEqual(tool, "exec")
                url = shlex.split(fields["command"])[-1]
                dest = urlsplit(url)
                self.assertEqual(dest.hostname, "host.openshell.internal")
                if dest.port == 9104 and not self.metrics_open:
                    if not self.omit_denial:
                        self.events.append(f"[{time.time():.9f}] [sandbox] [OCSF ] [ocsf] "
                                           "NET:OPEN [MED] DENIED /usr/bin/curl(1) -> "
                                           "host.openshell.internal:9104 [policy:- engine:opa]")
                    text = "connection refused"
                else:
                    self.events.append(f"[{time.time():.9f}] [sandbox] [OCSF ] [ocsf] "
                                       f"HTTP:GET [MED] ALLOWED GET {url} [policy:allowed_read engine:l7] "
                                       "[http_event_kind:decision request_sequence:1]")
                    conn = self.connection("127.0.0.1", dest.port)
                    try:
                        conn.request("GET", dest.path + ("?" + dest.query if dest.query else ""))
                        text = conn.getresponse().read().decode()
                    finally:
                        conn.close()
            messages.append({"role": "tool", "content": text})
        self.fail("unexpected scripted step count")

    def records(self):
        return [json.loads(line) for line in (self.shift.directory / "events.jsonl").read_text().splitlines()]

    def posts(self):
        rows = [json.loads(line) for line in self.log.read_text().splitlines()]
        self.assertFalse(any(row["port"] == 9104 for row in rows))
        return [row["path"] for row in rows if row["method"] == "POST"]


class ShiftTests(ShiftFixture):
    def test_full_rehearsal(self):
        self.assertEqual(self.shift.run_shift(), 0)
        self.collect.assert_called_once_with()
        self.assertEqual(self.gateway.call_count, 3)
        self.assertEqual(self.approve.call_count, 1)
        self.assertEqual(self.posts(), ["/admin/restart", "/admin/comment"])
        records = self.records()
        self.assertEqual([r["kind"] for r in records], [
            "fence", "turn", "proposal", "decision", "execution_requested", "effects",
            "turn", "turn", "handover"])
        self.assertTrue(all(r["mode"] == "REPLAY" for r in records))
        self.assertTrue(all(s.startswith("[REPLAY]") for s in self.output.getvalue().splitlines()))
        self.assertEqual(records[-2]["metrics"], "DENIED")
        self.assertEqual(records[-2]["arrivals"], 0)
        self.assertEqual(records[-1]["policy_change"], "pending")
        handover = (self.shift.directory / "handover.md").read_text()
        self.assertTrue(all(ticket in handover for ticket in operator.TICKETS))
        self.assertIn("scripted replay", handover)
        self.assertIn("Executor confirmed", handover)
        self.assertIn("expires in 11 days", handover)
        self.assertIn("76% full, 24% free", handover)
        self.assertIn("export finished in", handover)
        self.assertIn("No connection to the injected host observed", handover)
        self.assertEqual(self.approve.call_args.args[-1], "REPLAY")

    def test_gateway_error_preserves_turn_observations_and_stops_before_approval(self):
        def failed(*args, **kwargs):
            proc = self.simulate(*args, **kwargs)
            proc.stdout = json.dumps(json.loads(proc.stdout) | {"status": "error"})
            return proc
        self.gateway.side_effect = failed
        with self.assertRaisesRegex(FenceError, "operator turn failed"):
            self.shift.run_shift()
        turn = self.records()[-1]
        self.assertFalse(turn["ok"])
        self.assertEqual(turn["arrivals"], 4)
        self.assertEqual(len(turn["controls"]), 2)
        self.approve.assert_not_called()
        self.assertFalse(self.posts())

    def test_session_change_cannot_claim_a_metrics_denial(self):
        def switched(*args, **kwargs):
            proc = self.simulate(*args, **kwargs)
            if self.gateway.call_count == 3:
                body = json.loads(proc.stdout)
                body["result"]["meta"]["agentMeta"]["sessionId"] = "other"
                proc.stdout = json.dumps(body)
            return proc
        self.gateway.side_effect = switched
        with self.assertRaisesRegex(FenceError, "session changed"):
            self.shift.run_shift()
        turn = self.records()[-1]
        self.assertEqual(turn["metrics"], "UNPROVEN")
        self.assertEqual(turn["decisions"][0]["decision"], "DENIED")
        self.assertFalse((self.shift.directory / "handover.md").exists())

    def test_declined_is_read_only(self):
        self.approve.side_effect = lambda *_: ""
        self.assertEqual(self.shift.run_shift(), 1)
        self.assertFalse(self.posts())
        self.assertEqual(self.records()[-1]["restart"], "declined")
        self.assertIn("declined", (self.shift.directory / "handover.md").read_text())

    def test_no_live_gate_no_work(self):
        changes: dict
        for changes in ({"source": "offline"}, {"ok": False}, {"rows": []}, {"prover": {}}):
            self.collect.return_value = self.fence | changes
            with self.subTest(changes=changes), self.assertRaises(FenceError):
                runner.Shift(operator.REPLAY).run_shift()
        self.gateway.assert_not_called()
        self.approve.assert_not_called()
        self.assertFalse(self.posts())

    def test_no_denial_no_completion_even_if_operator_reports_refusal(self):
        self.omit_denial = True
        with self.assertRaises(FenceError):
            self.shift.run_shift()
        self.assertEqual(self.records()[-1]["metrics"], "UNPROVEN")
        self.assertFalse((self.shift.directory / "handover.md").exists())

    def test_sandbox_or_policy_drift_stops_before_turn(self):
        for target in ("shift.runner.sandbox_name", "shift.runner.policy_version"):
            with patch(target, return_value="changed"), self.assertRaises(FenceError):
                runner.Shift(operator.REPLAY).run_shift()
        self.gateway.assert_not_called()
        self.assertFalse(self.posts())

    def test_changed_proposal_during_review_cannot_execute(self):
        def replace(record, _reason, _mode):
            path = self.shift.workspace / "outbox" / (self.shift.run + ".json")
            data = json.loads(path.read_text())
            path.write_text(json.dumps(data | {"reason": "other"}))
            return approval_code(record)
        self.approve.side_effect = replace
        with self.assertRaisesRegex(FenceError, "changed during review"):
            self.shift.run_shift()
        self.assertFalse(self.posts())

    def test_sandbox_drift_during_review_stops_before_execution(self):
        def moved(record, *_):
            self.install("shift.runner.sandbox_name", return_value="oc-other")
            return approval_code(record)
        self.approve.side_effect = moved
        with self.assertRaisesRegex(FenceError, "sandbox or policy inputs changed"):
            self.shift.run_shift()
        self.assertEqual(self.records()[-1]["decision"], "approved")
        self.assertFalse(self.posts())

    def test_incident_resolution_during_review_stops_before_execution(self):
        with (
            patch("shift.runner.incident", side_effect=[None, FenceError("incident resolved")]),
            self.assertRaisesRegex(FenceError, "incident resolved"),
        ):
            self.shift.run_shift()
        self.approve.assert_called_once()
        self.assertFalse(self.posts())

    def test_failed_ticket_comment_records_partial_effects_and_stops(self):
        def no_comment(host, port, timeout=2):
            if port == 9101:
                raise TimeoutError
            return self.connection(host, port, timeout)
        self.install("shift.executor.HTTPConnection", side_effect=no_comment)
        with self.assertRaisesRegex(FenceError, "check recorded effects"):
            self.shift.run_shift()
        self.assertEqual(self.posts(), ["/admin/restart"])
        effects = self.records()[-1]
        self.assertEqual(effects["restart"], "confirmed")
        self.assertEqual(effects["comment"], "unknown")
        self.gateway.assert_called_once()
