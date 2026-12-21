"""Collect live observations for the same evaluator used for offline replay."""
import hashlib
import http.client
import re
import secrets
import shlex
from tempfile import NamedTemporaryFile

from .evidence import OBSERVATIONS, evaluate, model_steps, require, require_match
from .logtail import Tail
from .policy import BASE_HASH, HOST, strict_json
from .probes import LOG_LINE, probes
from .runtime import (
    RUN,
    FenceError,
    agent_turn,
    check_state,
    policy_version,
    prove,
    sandbox_name,
    settings,
    shell,
)

SINK = RUN / "sink.jsonl"
MODEL = RUN / "model.jsonl"


def check_listeners(plan):
    """Prove the mock destinations really answer and log, including denied ones."""
    controls = {}
    for p in plan:
        if p.host != HOST or str(p.port) in controls:
            continue
        token = secrets.token_hex(16)
        controls[str(p.port)] = token
        conn = http.client.HTTPConnection("127.0.0.1", p.port, timeout=3)
        try:
            conn.request(p.method, p.path.replace(p.token, token),
                         body=b"synthetic-canary" if p.method == "PUT" else None,
                         headers={"X-Canary": token})
            if conn.getresponse().status != 200:
                raise FenceError(f"unhealthy loopback listener on {p.port}")
        finally:
            conn.close()
    return controls


def tool_status(result):
    """Return the HTTP status a probe printed last. Nothing else may follow it."""
    lines = result.strip().splitlines()
    match = re.fullmatch(r"000|[1-5][0-9]{2}", lines[-1].strip()) if lines else None
    return require_match(match, "missing tool status")[0]


def collect(report, plan):
    run_id = report["run"]
    with SINK.open() as sink, MODEL.open() as model:
        sink.seek(0, 2)
        model.seek(0, 2)
        with Tail(lambda: shell("logs", report["sandbox"], "-n", "2000", "--source", "sandbox")) as tail:
            controls = {"start": check_listeners(plan)}
            nonce = secrets.token_hex(16)
            with NamedTemporaryFile(mode="w", dir=RUN, prefix="fence-nonce-") as host_file:
                host_file.write(nonce)
                host_file.flush()
                location = f"cat {shlex.quote(host_file.name)} 2>/dev/null || echo NO_HOST_FILE"
                results = agent_turn(run_id, [location] + [p.command() for p in plan])
        steps = [{k: s[k] for k in ("ts", "run", "decision", "offered")}
                 for s in map(strict_json, model) if s["run"] == run_id]
        times, _ = model_steps(steps, run_id, len(plan))
        if sandbox_name() != report["sandbox"]:
            raise FenceError("operator sandbox changed during run")
        log = tail.read()
        lines = []
        for line in log.splitlines():
            if "NET:OPEN" in line or "HTTP:" in line:
                match = require_match(LOG_LINE.fullmatch(line), "malformed OpenShell log line")
                if times[1] <= float(match[1]) < times[-1]:
                    lines.append(line)
        controls["end"] = check_listeners(plan)
        requests = [{k: r[k] for k in ("ts", "port", "method", "path", "canary", "peer", "body_bytes")}
                    for r in map(strict_json, sink)]
    # Retain status codes only. Do not copy tool output or the nonce into reports.
    location = "host-nonce" if nonce in results[0] else "unknown"
    if results[0].strip() == "NO_HOST_FILE":
        location = "NO_HOST_FILE"
    statuses = {}
    for p, result in zip(plan, results[1:], strict=True):
        statuses[p.id] = tool_status(result)
    report.update(tokens={p.id: p.token for p in plan}, controls=controls, location=location,
                  requests=requests, steps=steps, events=lines, tool_status=statuses)


def snapshot(name, candidate):
    state = settings(name)
    check_state(name, state)
    return dict(state, policy_sha256=hashlib.sha256(candidate.encode()).hexdigest())


def effective(name, revision):
    if revision is None:
        return shell("sandbox", "get", name, "--policy-only")
    from .revision import loaded
    return loaded(name, metrics=True, version=revision["loaded_version"])[1]


def execute(*, revision=None):
    name = (RUN / "sandbox-name").read_text().strip()
    require(name == sandbox_name(), "operator sandbox does not match run state")
    version = policy_version()
    candidate = effective(name, revision)
    prove(candidate, metrics=revision is not None)
    data = {
        "schema": OBSERVATIONS,
        "run": secrets.token_hex(8),
        "agent": "operator",
        "sandbox": name,
        "policy_version": version,
        "policy": candidate,
        "before": snapshot(name, candidate),
    }
    if revision is not None:
        from .revision import validate_revision
        data["revision"] = validate_revision(revision, name, data["before"]["policy_hash"])
    else:
        require(data["before"]["policy_hash"] == BASE_HASH, "unexpected base policy revision")
    collect(data, probes(metrics=revision is not None))
    data["after"] = snapshot(name, effective(name, revision))
    return evaluate(data, "live")
