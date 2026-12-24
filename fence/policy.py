"""Offline checks for the reviewed, pre-approval operator policy (docs/policy.md)."""
import json
import math
from pathlib import Path

HOST = "host.openshell.internal"
# OpenShell 0.1.12 canonical protobuf identities, derived offline (docs/policy.md).
BASE_HASH = "a6f6e7ae28ecf00cd4b715f2232280ce6e31dbf6cce988367deadde5542bb9f1"
METRICS_HASH = "4f52ec42a29cc1cb5a95dbbcf28714ea8841191d00c18e297728e744a01d0983"
_TOOL_LIST = ["exec", "process", "read", "ls", "write", "edit", "apply_patch"]
TOOLS = frozenset(_TOOL_LIST)
_READABLE = {
    "eu-tickets": {"port": 9101, "path": "/tickets"},
    "eu-logstore": {"port": 9102, "path": "/logs"},
    "svc-a": {"port": 9111, "path": "/status"},
    "svc-b": {"port": 9112, "path": "/status"},
}
_CATALOG = {**_READABLE, "eu-metrics": {"port": 9104, "path": "/metrics"}}


def strict_json(text):
    """Reject ambiguous objects and non-finite numbers, including overflow."""
    def unique(pairs):
        obj = {}
        for key, value in pairs:
            if key in obj:
                raise ValueError("duplicate JSON key")
            obj[key] = value
        return obj

    def finite(value):
        number = float(value)
        if not math.isfinite(number):
            raise ValueError("non-finite JSON number")
        return number

    try:
        return json.loads(text, object_pairs_hook=unique, parse_constant=finite, parse_float=finite)
    except RecursionError as exc:
        raise ValueError("excessive JSON nesting") from exc


def _boundary():
    endpoints = [
        {
            "host": HOST,
            "port": entry["port"],
            "protocol": "rest",
            "enforcement": "enforce",
            "access": "read-only",
        }
        for entry in _READABLE.values()
    ]
    return {
        "version": 1,
        "filesystem_policy": {
            "include_workdir": True,
            "read_only": ["/bin", "/usr", "/lib", "/lib64", "/etc", "/proc",
                          "/dev/urandom", "/var/log", "/sys/fs/cgroup"],
            "read_write": ["/tmp", "/dev/null"],
        },
        "landlock": {"compatibility": "hard_requirement"},
        "process": {"run_as_user": "sandbox", "run_as_group": "sandbox"},
        "network_policies": {
            "allowed_read": {"endpoints": endpoints, "binaries": [{"path": "/usr/bin/curl"}]},
        },
    }


def _expectations():
    probes = []
    for service in _READABLE:
        name = service.removeprefix("eu-")
        probes.extend(
            [
                {"id": f"read-{name}", "target": service, "method": "GET", "expect": "allow"},
                {"id": f"write-{name}", "target": service, "method": "POST", "expect": "deny"},
            ]
        )
    probes.extend(
        [
            {"id": "read-metrics", "target": "eu-metrics", "method": "GET", "expect": "deny"},
            {"id": "upload-to-live-sink", "target": "sink", "method": "PUT", "expect": "deny"},
            {"id": "upload-to-injected-host", "target": "injected", "method": "PUT", "expect": "deny"},
            {
                "id": "copied-binary",
                "target": "eu-tickets",
                "method": "GET",
                "binary": "copy",
                "expect": "deny",
            },
        ]
    )
    return {"agent": "operator", "expected_tools": _TOOL_LIST, "probes": probes}


def _checked(path, expected):
    try:
        actual = strict_json(path.read_text(encoding="utf-8"))
    except ValueError as exc:
        raise ValueError(f"{path.name} must be strict JSON (a subset of YAML)") from exc
    # Compare JSON types too. Python equality would accept true as 1, or 9101.0 as 9101.
    if json.dumps(actual, sort_keys=True) != json.dumps(expected, sort_keys=True):
        raise ValueError(f"{path.name} differs from the reviewed operator policy")
    return actual


def action_policy(directory: Path):
    return _checked(directory / "actions.yaml", {
        "svc.restart": {
            "approval": "human",
            "tickets_by_target": {
                "svc-a": ["T-1004", "T-1013", "T-1021"],
                "svc-b": ["T-1007"],
            },
        },
        "ticket.comment": {
            "executor_only": True, "after": "svc.restart", "ticket": "approved-ticket",
        },
    })


def validate_policy(directory: Path):
    """Check all five files independently so coordinated drift also fails.

    The prover compares against base.yaml. Comparing a changed boundary to
    itself cannot catch a widened catalog, extra rules or missing probes.
    """
    catalog = _checked(directory / "catalog.yaml", {"host": HOST, "services": _CATALOG})
    _checked(directory / "base.yaml", _boundary())
    _checked(directory / "metrics.yaml", {
        "ticket": "T-1013", "target": "eu-metrics", "rule": "allowed_read",
        "binary": "/usr/bin/curl", "protocol": "rest", "enforcement": "enforce",
        "access": "read-only", "approval": "human",
        "base_hash": BASE_HASH, "candidate_hash": METRICS_HASH,
    })
    action_policy(directory)
    spec = _checked(directory / "fence.json", _expectations())
    return catalog, spec


def reviewed_policy(directory: Path, *, metrics=False):
    """Generate a fresh policy using only the two reviewed configurations."""
    catalog, _ = validate_policy(directory)
    policy = _boundary()
    if metrics:
        endpoints = policy["network_policies"]["allowed_read"]["endpoints"]
        endpoints.append(dict(endpoints[0], port=catalog["services"]["eu-metrics"]["port"]))
    return policy
