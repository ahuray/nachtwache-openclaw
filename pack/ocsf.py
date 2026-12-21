"""Match OpenShell 0.1.12 supervisor JSON to the CLI records used by both evaluators.

Only the original decision fields are exported. In particular, device hostname,
process command lines, environment, request headers and free text stay out.
"""
import json
import re
import subprocess

from fence.evidence import require, require_match
from fence.policy import strict_json
from fence.probes import INJECTED, LOG_LINE

_ACTION = {"Allowed": 1, "Denied": 2}
_JSON = re.compile(rb"^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(?:\.\d+)?Z OCSF-JSON (.+)$")
_PREFIX = re.compile(r"(NET:OPEN|NET:REFUSE|HTTP:[A-Z]+) \[[A-Z]+\] (ALLOWED|DENIED) (.*)")
_CONTEXT = re.compile(r"(.+) \[policy:([a-z_-]+) engine:([a-z0-9]+)\]"
                      r"(?: \[reason:[^\[\]]+\]| \[http_event_kind:decision request_sequence:[1-9][0-9]*"
                      r"(?: reason:[^\[\]]+)?\])?")
_NETWORK = re.compile(r"(/\S+)\(([1-9][0-9]*)\) -> ([^: ]+):([0-9]+)")
_HTTP = re.compile(r"([A-Z]+) http://([^: ]+):([0-9]+)(/\S*)")


def expected(line, sandbox):
    """The subset of JSON fields the CLI line and sandbox must corroborate."""
    match = require_match(LOG_LINE.fullmatch(line), "invalid OpenShell decision")
    require(line.isascii() and line.isprintable(), "invalid OpenShell decision")
    prefix = require_match(_PREFIX.fullmatch(match[2]), "unknown OpenShell activity")
    kind, decision, payload = prefix.groups()
    event = {
        "time": int(float(match[1]) * 1000),
        "device": {"container": {"name": sandbox}},
        "action": decision.title(),
        "action_id": _ACTION[decision.title()],
    }
    if kind == "NET:REFUSE":
        require(decision == "DENIED" and payload == f"{INJECTED} [reason:policy_dns_ineligible]",
                "unexpected DNS event")
        return dict(event, class_uid=4001, activity_name="Refuse", dst_endpoint={"domain": INJECTED})
    rule = require_match(_CONTEXT.fullmatch(payload), "missing OpenShell policy context")
    event["firewall_rule"] = {"name": rule[2], "type": rule[3]}
    if kind == "NET:OPEN":
        net = require_match(_NETWORK.fullmatch(rule[1]), "invalid OpenShell transport record")
        return dict(event, class_uid=4001, activity_name="Open",
                    actor={"process": {"name": net[1], "pid": int(net[2])}},
                    dst_endpoint={"domain": net[3], "port": int(net[4])})
    http = require_match(_HTTP.fullmatch(rule[1]), "invalid OpenShell HTTP record")
    require(kind == "HTTP:" + http[1], "invalid OpenShell HTTP record")
    url = {"scheme": "http", "hostname": http[2], "port": int(http[3]), "path": http[4]}
    # 0.1.12 files every HTTP decision as activity 99 "Other" (*Run* 17 Dec). The
    # method is corroborated by http_request.http_method instead.
    return dict(event, class_uid=4002, activity_id=99, activity_name="Other",
                http_request={"http_method": http[1], "url": url})


def _project(record, template):
    """Pick only fields that have an independent counterpart in the CLI."""
    if isinstance(template, dict):
        require(isinstance(record, dict), "malformed supervisor record")
        return {key: _project(record[key], value) for key, value in template.items()}
    return record


def correlate(windows, sandbox, records, *, project=False, legacy_http=False):
    """No missing, duplicate or unaccounted network decisions across the shift."""
    require(not (project and legacy_http), "legacy supervisor records cannot be collected live")
    matched: list[dict] = []
    seen = set()
    containers = set()

    def consume(template, requests):
        require(len(matched) < len(records), "missing supervisor.jsonl decision")
        raw = records[len(matched)]
        uid = raw["metadata"]["uid"]
        container = raw["device"]["container"]["uid"]
        for value in (uid, container):
            require(isinstance(value, str) and re.fullmatch(r"[a-zA-Z0-9._:-]{1,128}", value),
                    "invalid supervisor identifier")
        containers.add(container)
        require(uid not in seen and len(containers) == 1, "duplicate event or changed supervisor sandbox")
        seen.add(uid)
        template["metadata"] = {"uid": uid}
        template["device"]["container"]["uid"] = container
        # OCSF records use integer milliseconds. CLI time includes log delivery.
        t = raw["time"]
        require(type(t) is int and abs(t - template["time"]) <= 1000
                and int(requests[0]["ts"] * 1000) <= t <= int(requests[-1]["ts"] * 1000)
                and (not matched or matched[-1]["time"] <= t), "wrong supervisor time or order")
        template["time"] = t
        actual = _project(raw, template) if project else raw
        require(json.dumps(template, sort_keys=True) == json.dumps(actual, sort_keys=True),
                "supervisor.jsonl disagrees with OpenShell decisions")
        matched.append(actual)

    for name, window in windows.items():
        dns = False
        for line in window.get("events", []):
            want = expected(line, sandbox)
            if legacy_http and want["class_uid"] == 4002:
                # Early synthetic exports used the method title without an ID.
                # Change the expectation only, then compare the entire record.
                del want["activity_id"]
                want["activity_name"] = want["http_request"]["http_method"].title()
            pos = len(matched)
            require(pos < len(records), "missing supervisor.jsonl decision")
            # A DNS refusal can precede the injected-host connection denial.
            # The existing fence uses only the actual NET:OPEN decision.
            if (name.startswith("fence") and records[pos].get("activity_name") == "Refuse"
                    and want["activity_name"] == "Open" and want["action"] == "Denied"
                    and want["dst_endpoint"]["domain"] == INJECTED):
                require(not dns, "duplicate supervisor DNS refusal")
                template = {
                    "class_uid": 4001,
                    "activity_name": "Refuse",
                    "time": want["time"],
                    "device": {"container": {"name": sandbox}},
                    "action": "Denied",
                    "action_id": 2,
                    "dst_endpoint": {"domain": INJECTED},
                }
                consume(template, window["requests"])
                dns = True
            consume(want, window["requests"])
    require(len(matched) == len(records) and matched, "unexpected supervisor.jsonl decision count")
    return matched


DOCKER = ("docker", "--host", "unix:///var/run/docker.sock")
# One live fence writes about 3,000 supervisor lines (*Run* 17 Dec), and an
# approved shift runs two after it starts. Reaching the cap means truncation.
TAIL = 65536


def supervisor(sandbox):
    """Return the one running supervisor container OpenShell labelled for this sandbox.

    The 0.1.12 Docker driver names it openshell-<workspace>--<sandbox>-<id>-supervisor
    (*Run* 17 Dec), so select it by its labels rather than by a guessed name.
    """
    labels = {"managed-by": "openshell", "isolation-role": "supervisor",
              "sandbox-namespace": "nightshift", "sandbox-name": sandbox}
    filters = [arg for key, value in labels.items() for arg in ("--filter", f"label=openshell.ai/{key}={value}")]
    proc = subprocess.run([*DOCKER, "ps", "-q", "--no-trunc", *filters], stdin=subprocess.DEVNULL,
                          capture_output=True, timeout=20, check=False)
    ids = proc.stdout.split()
    require(proc.returncode == 0 and len(ids) == 1 and re.fullmatch(rb"[0-9a-f]{64}", ids[0]),
            "supervisor container missing or ambiguous")
    return ids[0].decode()


def collect(sandbox, start, windows):
    """Read only the managed local sandbox supervisor at live shift close."""
    require(re.fullmatch("oc-[a-z0-9-]{1,128}", sandbox), "invalid supervisor name")
    proc = subprocess.run(
        [*DOCKER, "logs", "--since", f"{start:.9f}", "--tail", str(TAIL), supervisor(sandbox)],
        stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=20, check=False)
    lines = proc.stdout.splitlines()
    require(proc.returncode == 0 and len(lines) < TAIL, "supervisor logs missing or truncated")
    records = []
    for line in lines:
        if b"OCSF-JSON" in line:
            match = require_match(_JSON.fullmatch(line), "unexpected supervisor JSON envelope")
            data = strict_json(match[1].decode("utf-8"))
            require(isinstance(data, dict) and type(data.get("class_uid")) is int,
                    "invalid supervisor JSON")
            if data["class_uid"] in (4001, 4002):
                records.append(data)
    return correlate(windows, sandbox, records, project=True)
