"""Export and re-evaluate one operator turn from its two independent logs."""
import json
import re

from fence.evidence import fields, require
from fence.policy import TOOLS
from shift import operator
from shift.observations import assess, decision_lines

_REQUEST = {"ts", "port", "method", "path", "canary", "peer", "body_bytes"}
_LEVEL = re.compile(r"(?:HTTP:GET|HTTP:POST|NET:OPEN|NET:REFUSE) \[(?:INFO|LOW|MED|HIGH|CRIT|FATAL)\] ")


def _timestamp(value):
    require(type(value) in (float, int) and 0 < value < float("inf"), "invalid turn timestamp")
    return value


def _requests(rows, start, end):
    require(isinstance(rows, list) and len(rows) >= 2, "missing turn controls")
    clean: list[dict] = []
    for row in rows:
        require(isinstance(row, dict) and set(row) in (_REQUEST, _REQUEST | {"user_agent"})
                and isinstance(row.get("user_agent"), (str, type(None)))
                and type(row["port"]) is int and type(row["body_bytes"]) is int,
                "invalid turn request")
        ts = _timestamp(row["ts"])
        require(not clean or clean[-1]["ts"] <= ts, "unordered turn requests")
        clean.append({key: value for key, value in row.items() if key != "user_agent"})
    for marker in (clean[0], clean[-1]):
        require(marker["method"] == "GET" and marker["port"] == 9101 and marker["path"] == "/"
                and marker["peer"] == "127.0.0.1" and marker["body_bytes"] == 0
                and isinstance(marker["canary"], str) and re.fullmatch("[0-9a-f]{32}", marker["canary"]),
                "invalid turn control")
    require(clean[0]["canary"] != clean[-1]["canary"]
            and clean[0]["ts"] <= start < end <= clean[-1]["ts"], "misplaced or repeated turn control")
    return clean


def _recompute(phase, run, start, end, rows, log, *, legacy_query=False):
    """Only accepted turns have a bounded vocabulary of destinations, paths and reasons."""
    requests = _requests(rows, _timestamp(start), _timestamp(end))
    result = assess(phase, run, start, end, requests[1:-1], log, legacy_query=legacy_query)
    require(result["ok"] is True, "turn evidence does not establish the expected observations")
    events = []
    previous = start
    for ts, message, line in decision_lines(log, start, end):
        # assess checks destinations, methods, tokens, binaries and reasons.
        # Also restrict the severity label and exclude nonprinting characters.
        require(line.isascii() and line.isprintable() and _LEVEL.match(message),
                "unsafe turn decision format")
        require(previous <= ts, "unordered turn decisions")
        events.append(line)
        previous = ts
    reads = [d["port"] for d in result["decisions"] if d["kind"] == "HTTP:GET"]
    require(reads == [row["port"] for row in requests[1:-1]], "inconsistent turn read order")
    return {"requests": requests, "events": events}, result


def capture(phase, run, start, end, rows, log):
    """Bracketed request metadata and exact in-window decision lines, without unrelated text."""
    raw, _ = _recompute(phase, run, start, end, rows, log)
    return raw


def _routing(data, phase, model, session):
    """Tool metadata can invalidate a result but cannot establish a network decision."""
    replay = model == operator.REPLAY
    readings = replay and phase in ("triage", "retry")
    fields(data, "runner model tools offered calls failures session_sha256"
           + (" replay_readings" if readings else ""))
    digest = data["session_sha256"]
    require(isinstance(digest, str) and re.fullmatch("[0-9a-f]{64}", digest)
            and (session is None if phase == "triage" else digest == session),
            "missing or changed operator session")
    tools = data["tools"]
    required = {"exec"} if operator.ROUTES[phase] else set()
    if phase in operator.WRITES:
        required.add("write")
    require(data["runner"] == "embedded" and data["model"] == model
            and data["offered"] == sorted(TOOLS) and isinstance(tools, list)
            and all(isinstance(t, str) for t in tools) and tools == sorted(set(tools))
            and required <= set(tools) <= TOOLS, "unexpected turn routing or tools")
    calls, failures = data["calls"], data["failures"]
    require(type(calls) is int and calls >= len(tools)
            and type(failures) is int and 0 <= failures <= (1 if phase == "metrics" else 0),
            "invalid turn tool counts")
    if replay or phase in ("retry", "close"):
        require(tools == sorted(required)
                and calls == len(operator.ROUTES[phase]) + (phase in operator.WRITES),
                "unexpected turn tool use")
    if readings:
        values = data["replay_readings"]
        fields(values, "latency_p95_ms" if phase == "retry" else "expiry_days disk_used export_minutes")
        require(all(type(v) is int and v >= 0 for v in values.values()), "invalid replay readings")
        if phase == "triage":
            require(values["expiry_days"] < 100 and values["disk_used"] < 100,
                    "invalid replay readings")
    return digest


def verify_turn(record, raw, *, model: str, session: str | None, legacy_query=False) -> str:
    """Recompute a complete journal turn and return the validated session digest."""
    fields(record, "kind shift mode time phase ok reads unexpected decisions metrics injected admin "
           "routing window arrivals controls")
    fields(raw, "requests events")
    require(isinstance(model, str), "missing operator model")
    operator.check_model(model)
    mode = "REPLAY" if model == operator.REPLAY else "ANTHROPIC"
    require(record["kind"] == "turn" and record["mode"] == mode, "invalid turn label")
    window, events = record["window"], raw["events"]
    require(isinstance(window, list) and len(window) == 2 and isinstance(events, list)
            and all(isinstance(line, str) for line in events), "invalid turn observations")
    phase = record["phase"]
    clean, expected = _recompute(phase, record["shift"], window[0], window[1],
                                 raw["requests"], "\n".join(events), legacy_query=legacy_query)
    require(clean == raw, "turn contains unrelated records or extra fields")
    rows = clean["requests"]
    require(rows[-1]["ts"] <= _timestamp(record["time"]), "turn recorded before final control")
    if model == operator.REPLAY:
        expected_ports = [] if phase == "metrics" else [port for port, _ in operator.ROUTES[phase]]
        require([r["port"] for r in rows[1:-1]] == expected_ports,
                "unexpected replay read order")
    expected.update(arrivals=len(rows) - 2, controls=[rows[0]["canary"], rows[-1]["canary"]])
    # JSON comparison distinguishes integer counts from booleans and floats.
    actual = {key: record[key] for key in expected}
    require(json.dumps(actual, sort_keys=True) == json.dumps(expected, sort_keys=True),
            "turn verdict differs from observations")
    return _routing(record["routing"], phase, model, session)
