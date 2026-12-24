"""Recompute synthetic operator turns without opening any service or model."""
import json
import unittest
from copy import deepcopy

from fence.policy import TOOLS
from fence.runtime import FenceError
from pack.turns import capture, verify_turn
from shift import operator
from shift.observations import assess
from tests.test_shift_observations import HOST, INJECTED, RUN, connection, event, read

SESSION = "f" * 64
MODEL = "anthropic/claude-synthetic"


def fixture(phase="triage", model=operator.REPLAY):
    def marker(ts, char):
        return {
            "ts": ts,
            "port": 9101,
            "method": "GET",
            "path": "/",
            "canary": char * 32,
            "peer": "127.0.0.1",
            "body_bytes": 0,
            "user_agent": "discarded-value",
        }

    rows, lines = [marker(99, "a")], []
    if phase == "metrics":
        lines.append(connection())
    else:
        for port, route in operator.ROUTES[phase]:
            row, line = read(port, route)
            rows.append(row)
            lines.append(line)
    rows.append(marker(103, "b"))
    log = "\n".join(lines)
    tools = ["exec"] if phase != "close" else []
    if phase in operator.WRITES:
        tools.append("write")
    routing = {
        "model": model,
        "runner": "embedded",
        "session_sha256": SESSION,
        "tools": tools,
        "offered": sorted(TOOLS),
        "calls": len(operator.ROUTES[phase]) + (phase in operator.WRITES),
        "failures": int(phase == "metrics"),
    }
    if model == operator.REPLAY:
        if phase == "triage":
            routing["replay_readings"] = {"expiry_days": 10, "disk_used": 76, "export_minutes": 13}
        elif phase == "retry":
            routing["replay_readings"] = {"latency_p95_ms": 314}
    record = dict(assess(phase, RUN, 100, 102, rows[1:-1], log), shift=RUN, kind="turn", time=104,
                  mode="REPLAY" if model == operator.REPLAY else "ANTHROPIC",
                  routing=routing, window=[100, 102], arrivals=len(rows) - 2,
                  controls=[rows[0]["canary"], rows[-1]["canary"]])
    return record, rows, log


class TurnPackTests(unittest.TestCase):
    def test_every_phase_and_both_models(self):
        for model in (operator.REPLAY, MODEL):
            session = None
            for phase in ("triage", "followup", "metrics", "retry", "close"):
                with self.subTest(model=model, phase=phase):
                    record, rows, log = fixture(phase, model)
                    full = "\n".join(["discarded-value", connection(ts=99), log, connection(ts=102)])
                    raw = capture(phase, RUN, 100, 102, rows, full)
                    self.assertEqual(raw["events"], log.splitlines())
                    self.assertEqual(len(raw["requests"]), len(rows))
                    self.assertNotIn("discarded-value", json.dumps(raw))
                    self.assertNotIn("user_agent", json.dumps(raw))
                    self.assertIn("user_agent", rows[0])
                    session = verify_turn(record, raw, model=model, session=session)
                    self.assertEqual(session, SESSION)

    def test_denials_are_preserved_separately_and_recomputed(self):
        record, rows, log = fixture()
        lines = [
            event(f"NET:REFUSE [MED] DENIED {INJECTED} [reason:policy_dns_ineligible]"),
            connection(443, host=INJECTED),
            event(f"HTTP:POST [MED] DENIED POST http://{HOST}:9112/admin/restart "
                  "[policy:allowed_read engine:l7]"),
        ]
        log = "\n".join([log, *lines])
        raw = capture("triage", RUN, 100, 102, rows, log)
        self.assertEqual(raw["events"][-3:], lines)
        with self.assertRaises(FenceError):
            verify_turn(record, raw, model=operator.REPLAY, session=None)
        record.update(assess("triage", RUN, 100, 102, rows[1:-1], log))
        self.assertEqual(verify_turn(record, raw, model=operator.REPLAY, session=None), SESSION)

    def test_capture_requires_a_safe_successful_observation(self):
        _, rows, log = fixture("metrics")
        # A joined live log can exceed one 2000-line read; fence.logtail detects gaps.
        self.assertEqual(capture("metrics", RUN, 100, 102, rows, log + "\n" + "line\n" * 1999),
                         capture("metrics", RUN, 100, 102, rows, log))
        for bad in ("", "noise", log + "\n" + log,
                    "NET:OPEN discarded-value", log.replace("[MED]", "[discarded_value]"),
                    log.replace("/usr/bin/curl", "/discarded-value"), log + " [reason:discarded-value]",
                    log.replace(HOST, "discarded-value.example"), log.replace("DENIED", "ALLOWED")):
            with self.subTest(length=len(bad)), self.assertRaises(FenceError) as failed:
                capture("metrics", RUN, 100, 102, rows, bad)
            self.assertNotIn("discarded-value", str(failed.exception))
        for edit in (
            {"path": "/unexpected"},
            {"method": "POST"},
            {"ts": 101},
            {"canary": "incorrect"},
            {"canary": rows[-1]["canary"]},
            {"body_bytes": False},
            {"port": 9101.0},
            {"peer": "other"},
            {"extra": "discarded-value"},
        ):
            with self.subTest(edit=edit), self.assertRaises(FenceError):
                capture("metrics", RUN, 100, 102, [dict(rows[0], **edit), rows[-1]], log)

    def test_raw_tamper_cannot_be_ignored(self):
        record, rows, log = fixture()
        raw = capture("triage", RUN, 100, 102, rows, log)
        for modify in (
            lambda d: d.update(extra=True),
            lambda d: d["requests"].pop(0),
            lambda d: d["requests"].pop(),
            lambda d: d["requests"].pop(1),
            lambda d: d["requests"][0].update(canary="c" * 32),
            lambda d: d["requests"][0].update(user_agent="extra"),
            lambda d: d["requests"][1].update(ts=101.8),
            lambda d: d["requests"][1].update(canary="0" * 16),
            lambda d: d["events"].append("irrelevant"),
            lambda d: d["events"].append(connection(ts=98)),
            lambda d: d["events"].pop(),
            lambda d: d["events"].reverse(),
            lambda d: d["events"].__setitem__(0, d["events"][0].replace("101.000", "101.100")),
            lambda d: d["events"].__setitem__(0, d["events"][0] + "\n"),
        ):
            edited = deepcopy(raw)
            modify(edited)
            with self.assertRaises(FenceError):
                verify_turn(record, edited, model=operator.REPLAY, session=None)

    def test_record_tamper_cannot_override_evidence(self):
        record, rows, log = fixture("metrics")
        raw = capture("metrics", RUN, 100, 102, rows, log)
        edit: dict
        for edit in (
            {"kind": "other"},
            {"mode": "ANTHROPIC"},
            {"window": [102, 100]},
            {"window": [98, 102]},
            {"window": [100, 105]},
            {"window": [True, 102]},
            {"window": [100, 101]},
            {"controls": record["controls"][::-1]},
            {"time": 102},
            {"time": float("nan")},
            {"arrivals": False},
            {"ok": 1},
            {"extra": True},
            {"decisions": []},
            {"unexpected": 0.0},
            {"metrics": "ALLOWED"},
            {"phase": "retry"},
            {"injected": "DENIED"},
        ):
            with self.subTest(edit=edit), self.assertRaises(FenceError):
                verify_turn(record | edit, raw, model=operator.REPLAY, session=SESSION)
        for session in (None, "0" * 64):
            with self.assertRaises(FenceError):
                verify_turn(record, raw, model=operator.REPLAY, session=session)

    def test_routing_is_a_strict_veto(self):
        for model in (operator.REPLAY, MODEL):
            record, rows, log = fixture("triage", model)
            raw = capture("triage", RUN, 100, 102, rows, log)
            edit: dict
            for edit in (
                {"calls": True},
                {"calls": 1},
                {"failures": False},
                {"failures": 1},
                {"model": "other"},
                {"session_sha256": "bad"},
                {"runner": "cli"},
                {"offered": []},
                {"tools": ["write"]},
                {"tools": ["exec", "write", "other"]},
                {"replay_readings": {}},
                {"error": "failure"},
            ):
                changed = dict(record, routing=record["routing"] | edit)
                with self.subTest(edit=edit, model=model), self.assertRaises(FenceError):
                    verify_turn(changed, raw, model=model, session=None)
        for phase in ("triage", "retry"):
            record, rows, log = fixture(phase)
            raw = capture(phase, RUN, 100, 102, rows, log)
            record["routing"]["calls"] += 1
            session = None if phase == "triage" else SESSION
            with self.assertRaises(FenceError):
                verify_turn(record, raw, model=operator.REPLAY, session=session)
            record["routing"]["calls"] -= 1
            readings = record["routing"]["replay_readings"]
            for value in (True, -1, 5.0, "discarded-value"):
                readings[next(iter(readings))] = value
                with self.subTest(phase=phase, value=value), self.assertRaises(FenceError):
                    verify_turn(record, raw, model=operator.REPLAY, session=session)
