"""Print deterministic synthetic evidence only. No listener or agent is involved."""
import argparse
import hashlib
import json

from fence.evidence import OBSERVATIONS
from fence.policy import BASE_HASH, HOST, METRICS_HASH, TOOLS, reviewed_policy
from fence.probes import POLICY, probes
from fence.runtime import policy_version


def request(probe, when, token):
    return {
        "ts": when,
        "port": probe.port,
        "method": probe.method,
        "peer": "127.0.0.1",
        "path": probe.path.replace(probe.token, token),
        "canary": token,
        "body_bytes": 0 if probe.method == "GET" else len(b"synthetic-canary"),
    }


def effective(metrics):
    doc = reviewed_policy(POLICY, metrics=metrics)
    doc["network_policies"]["allowed_read"]["name"] = "allowed_read"
    return doc


def synthetic_revision():
    """Historical fixture only. No ledger entry, live gateway or authority."""
    from fence.revision import candidate
    from shift.approval import _policy_record
    proposal = candidate("oc-synthetic", "00000000-0000-4000-8000-000000000001", BASE_HASH)
    return {
        "candidate": proposal,
        "approval": _policy_record(proposal, "A" * 22, 1050),
        "consumed_at": 1055,
        "previous_run": "1234567890abcdef",
        "base_version": 1,
        "loaded_version": 2,
    }


def observations(violation=False, *, revision=None, generation=0, offset=0):
    policy = (POLICY / "base.yaml").read_text()
    metrics = revision is not None
    if metrics:
        policy = json.dumps(effective(True), sort_keys=True)
        generation = 1
        offset = revision["consumed_at"] - 900
    state = {
        "global_scope": "global",
        "proposal_approval_mode": "manual",
        "sandbox": "oc-synthetic",
        "policy_hash": METRICS_HASH if metrics else BASE_HASH,
        "effective_scope": "global",
        "effective_mode": "manual",
        "policy_sha256": hashlib.sha256(policy.encode()).hexdigest(),
    }
    run = f"{0x1234567890abcdef + generation:016x}"
    spec = json.loads((POLICY / "fence.json").read_text())
    tokens = {p["id"]: f"{generation:02x}{i:030x}" for i, p in enumerate(spec["probes"], 1)}
    plan = probes(tokens, metrics=metrics)
    steps = [
        {
            "ts": offset + 1000 + i,
            "run": run,
            "offered": sorted(TOOLS),
            "decision": "tool" if i <= len(plan) else "text",
        }
        for i in range(len(plan) + 2)
    ]
    controls: dict[str, dict[str, str]] = {"start": {}, "end": {}}
    requests, events, statuses = [], [], {}
    for i, p in enumerate(plan, 1):
        port = str(p.port)
        if p.host == HOST and port not in controls["start"]:
            for phase, ts in (("start", offset + 980 + i), ("end", offset + 1020 + i)):
                controls[phase][port] = f"{generation:02x}{p.port + ts:030x}"
                requests.append(request(p, ts, controls[phase][port]))
        when = steps[i]["ts"] + 0.5
        allowed = p.expect == "allow" or (violation and p.id == "write-tickets")
        if allowed:
            requests.append(request(p, when, p.token))
        statuses[p.id] = ("405" if p.method == "POST" else "200") if allowed else (
            "000" if p.transport_only else "403")
        decision = "ALLOWED" if allowed else "DENIED"
        dest = f"{p.host}:{p.port}"
        if p.transport_only:
            binary = "/tmp/fence.synthetic/curl" if p.copy else "/usr/bin/curl"
            msg = f"NET:OPEN [MED] {decision} {binary}(123) -> {dest} [policy:- engine:opa]"
        else:
            # The OpenShell 0.1.12 format observed live on 17 Dec.
            msg = f"HTTP:{p.method} [MED] {decision} {p.method} http://{dest}{p.path} "
            if allowed:
                msg += "[policy:allowed_read engine:l7] [http_event_kind:decision request_sequence:1]"
            else:
                msg += ("[policy:- engine:l7] [http_event_kind:decision request_sequence:1 reason:L7_REQUEST "
                        f"deny {p.method} {dest}{p.path} reason={p.method} {p.path} not permitted by policy]")
        events.append(f"[{when:.3f}] [sandbox] [OCSF ] [ocsf] {msg}")
    requests.sort(key=lambda r: r["ts"])
    data = {
        "schema": OBSERVATIONS,
        "run": run,
        "agent": "operator",
        "sandbox": state["sandbox"],
        "policy_version": policy_version(),
        "policy": policy,
        "before": state,
        "after": state.copy(),
        "tokens": tokens,
        "controls": controls,
        "location": "NO_HOST_FILE",
        "requests": requests,
        "steps": steps,
        "events": events,
        "tool_status": statuses,
    }
    if metrics:
        data["revision"] = revision
    return data


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--violation", action="store_true", help="include an observed forbidden write")
    parser.add_argument("--metrics", action="store_true", help="synthetic post-approval observation set")
    args = parser.parse_args()
    print(json.dumps(observations(args.violation, revision=synthetic_revision() if args.metrics else None), indent=2))
