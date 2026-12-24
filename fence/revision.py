"""The only reviewed exception to the base fence, for T-1013.

An offline record can establish consistency. Only the interactive host runner
can spend a grant and submit a replacement policy.
"""
import json
import re
from datetime import datetime
from pathlib import Path
from tempfile import TemporaryDirectory

from .evidence import analyze, fields, query_canaries, require
from .policy import (
    BASE_HASH,
    METRICS_HASH,
    reviewed_policy,
    strict_json,
    validate_policy,
)
from .probes import POLICY
from .runtime import OS, invoke, policy_version, prove, shell


def check_candidate():
    """Local lint and two-way proof. This function never contacts a gateway.

    The candidate and its boundary come from the same reviewed source, so this only shows
    that the tools accept it. The proof that counts runs in live.execute() on the policy
    that the gateway reports after loading.
    """
    text = json.dumps(reviewed_policy(POLICY, metrics=True), indent=2) + "\n"
    with TemporaryDirectory() as root:
        path = Path(root) / "metrics.yaml"
        path.write_text(text, encoding="utf-8")
        invoke([OS, "policy", "lint", path])
    return text, prove(text, metrics=True)


def check_effective(text, *, metrics):
    """The pinned CLI emits the rule name even if omitted in authored YAML."""
    expected = reviewed_policy(POLICY, metrics=metrics)
    expected["network_policies"]["allowed_read"]["name"] = "allowed_read"
    require(json.dumps(strict_json(text), sort_keys=True) == json.dumps(expected, sort_keys=True),
            "effective policy differs from the exact reviewed configuration")


def loaded(name, *, metrics, version=None):
    """Require agreement of active config, latest loaded history and reviewed policy."""
    effective = strict_json(shell("policy", "get", name, "--full", "-o", "json"))
    history = strict_json(shell("policy", "list", name, "--page-size", "1", "-o", "json"))
    rows = history["revisions"]
    require(isinstance(rows, list) and len(rows) == 1 and isinstance(rows[0], dict)
            and isinstance(effective, dict), "missing active policy revision")
    latest = rows[0]
    number = effective["version"]
    for row in (effective, latest):
        require(row["sandbox"] == name and row["scope"] == "sandbox"
                and type(row["version"]) is int and row["version"] == number and number >= 1
                and row["hash"] == (METRICS_HASH if metrics else BASE_HASH)
                and not row.get("load_error"), "policy revision or hash mismatch")
    require(type(effective["active_version"]) is int and effective["active_version"] == number
            and (version is None or number == version)
            and effective["policy_source"] == "sandbox" and effective["status"] == "effective"
            and latest["status"] == "loaded", "expected a loaded sandbox policy revision")
    text = json.dumps(effective["policy"], sort_keys=True, allow_nan=False)
    check_effective(text, metrics=metrics)
    return number, text


def candidate(sandbox, chunk_id, base_hash):
    validate_policy(POLICY)
    require(isinstance(sandbox, str) and re.fullmatch(r"oc-[a-z0-9-]{1,128}", sandbox)
            and isinstance(chunk_id, str)
            and re.fullmatch(r"[a-f0-9]{8}-[a-f0-9]{4}-4[a-f0-9]{3}-[89ab][a-f0-9]{3}-[a-f0-9]{12}", chunk_id)
            and base_hash == BASE_HASH, "unexpected policy base, sandbox or draft identity")
    return {
        "sandbox": sandbox,
        "chunk_id": chunk_id,
        "base_hash": BASE_HASH,
        "subject": METRICS_HASH,
        "policy_version": policy_version(),
    }


def validate_candidate(data):
    fields(data, "sandbox chunk_id base_hash subject policy_version")
    expected = candidate(data["sandbox"], data["chunk_id"], data["base_hash"])
    require(data == expected, "unreviewed or stale metrics candidate")
    return expected


def validate_revision(data, sandbox, loaded_hash):
    from shift.approval import validate_policy_record

    fields(data, "candidate approval consumed_at previous_run base_version loaded_version")
    proposal = validate_candidate(data["candidate"])
    grant = validate_policy_record(data["approval"], proposal)
    start = datetime.fromisoformat(grant["issued_at"].replace("Z", "+00:00")).timestamp()
    require(proposal["sandbox"] == sandbox and loaded_hash == grant["subject"]
            and type(data["consumed_at"]) is int and start <= data["consumed_at"] < start + 300
            and type(data["base_version"]) is int and data["base_version"] >= 1
            and type(data["loaded_version"]) is int and data["loaded_version"] == data["base_version"] + 1
            and isinstance(data["previous_run"], str) and re.fullmatch("[0-9a-f]{16}", data["previous_run"]),
            "policy revision does not match approval, timeline or sandbox")
    return data


def fresh_pair(before, after):
    """Reject reused or overlapping observations even when both verdicts passed."""
    require(all(before[k] == after[k] for k in ("sandbox", "policy_version", "agent", "source", "offered_tools"))
            and before["run"] != after["run"], "unrelated or reused fence reports")
    left, right = before["observations"], after["observations"]
    require(left["schema"] == right["schema"] and query_canaries(left) == query_canaries(right),
            "mixed fence recording formats")
    end = max(row["ts"] for row in left["requests"])
    start = min(row["ts"] for row in right["requests"])
    require(end < start, "fence timestamps do not bracket the change")

    def tokens(obs):
        return set(obs["tokens"].values()).union(*(c.values() for c in obs["controls"].values()))

    require(tokens(left).isdisjoint(tokens(right)), "reused canary across fence runs")
    return end, start


def transition(before, after):
    """Recompute both complete fences before accepting a single changed expectation."""
    for report in (before, after):
        require(analyze(report)["ok"] is True, "both fences must pass")
    revision = after["observations"].get("revision")
    require("revision" not in before["observations"] and revision is not None,
            "expected base then metrics fence")
    require(before["policy_hash"] == revision["candidate"]["base_hash"]
            and before["run"] == revision["previous_run"], "unrelated fence reports")
    end, start = fresh_pair(before, after)
    issued = datetime.fromisoformat(revision["approval"]["issued_at"].replace("Z", "+00:00")).timestamp()
    require(end < issued + 1 and start >= revision["consumed_at"],
            "fence timestamps do not bracket approval")
    changes = []
    for old, new in zip(before["rows"], after["rows"], strict=True):
        require(old["id"] == new["id"], "fence probe set changed")
        if old["expect"] != new["expect"]:
            changes.append({"id": old["id"], "before": old["expect"], "after": new["expect"]})
    require(
        changes == [{"id": "read-metrics", "before": "deny", "after": "allow"}],
        "expected only the metrics read to change",
    )
    return {
        "source": before["source"],
        "sandbox": before["sandbox"],
        "before": before["run"],
        "after": after["run"],
        "base_hash": before["policy_hash"],
        "loaded_hash": after["policy_hash"],
        "changes": changes,
    }
