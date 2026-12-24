"""Read the plain-text OpenShell 0.1.12 pending inbox for rejection only.

The CLI's nonempty listing carries no sandbox identity, omits some rule
details and shortens Candidate to twelve characters. The caller must bind
the CLI invocation to the checked sandbox. No draft can authorize a rule.
Format: ai-openshell/openshell v0.1.12, crates/openshell-cli/src/run.rs,
sandbox_draft_get and format_endpoint.
"""
import re
from dataclasses import dataclass
from datetime import datetime

from fence.evidence import require, require_match
from fence.policy import validate_policy
from fence.probes import POLICY
from fence.runtime import FenceError

_HEADER = re.compile(r"Network Rules:  \(version [1-9][0-9]{0,18}, ([1-9][0-9]{0,8}) chunk(s?)\)")
_UUID = re.compile(r"[a-f0-9]{8}-[a-f0-9]{4}-4[a-f0-9]{3}-[89ab][a-f0-9]{3}-[a-f0-9]{12}")
_FIELDS = ("Chunk", "Status", "Rule", "Binary", "Confidence", "Rationale", "Security", "Prover",
           "Application", "Candidate", "Endpoints", "Binaries", "Hits")
_REQUIRED = {"Chunk", "Status", "Rule", "Confidence", "Rationale", "Endpoints"}
_DATE = r"([0-9]{4}-[0-9]{2}-[0-9]{2} [0-9]{2}:[0-9]{2}:[0-9]{2})"
_HITS = re.compile(r"([1-9][0-9]{0,9}) \(first seen " + _DATE + ", last seen " + _DATE + r"\)")
_INVALID = "malformed or ambiguous pending OpenShell rules"


@dataclass(frozen=True)
class Draft:
    chunk_id: str
    metrics: bool


def _check_hits(value):
    match = require_match(_HITS.fullmatch(value), _INVALID)
    require(int(match[1]) > 1, _INVALID)
    try:
        first, last = (datetime.strptime(t, "%Y-%m-%d %H:%M:%S") for t in match.groups()[1:])
    except ValueError:
        raise FenceError(_INVALID) from None
    require(first <= last, _INVALID)


def _draft(block, target):
    fields = {}
    for line in block.split("\n"):
        label, separator, value = line.partition(": ")
        key = label.removeprefix("  ")
        require(label == "  " + key and key in _FIELDS and key not in fields and separator
                and value and value.isprintable() and value == value.strip(), _INVALID)
        fields[key] = value
    require(_REQUIRED <= fields.keys() and list(fields) == [k for k in _FIELDS if k in fields],
            _INVALID)
    require(_UUID.fullmatch(fields["Chunk"]) and fields["Status"] == "pending"
            and re.fullmatch(r"[a-zA-Z0-9_.-]+", fields["Rule"])
            and re.fullmatch(r"(?:100|[1-9]?[0-9])%", fields["Confidence"]), _INVALID)
    if "Candidate" in fields:
        require(re.fullmatch(r"[0-9a-f]{12}", fields["Candidate"]), _INVALID)
    if "Hits" in fields:
        _check_hits(fields["Hits"])

    # Binary is the first path recorded by the gateway. Binaries is the
    # actual list rendered from the proposed rule. An omitted pair is broad.
    require(("Binary" in fields) == ("Binaries" in fields), _INVALID)
    if "Binary" in fields:
        paths = fields["Binaries"].split(", ")
        require(paths[0] == fields["Binary"] and all(p.startswith("/") for p in paths), _INVALID)
    endpoints = fields["Endpoints"]
    require(endpoints.endswith("]"), _INVALID)
    for endpoint in endpoints[:-1].split("], "):
        match = re.fullmatch(r"[^\s,\[\]]+:([1-9][0-9]{0,4}) \[[^\[\]]+", endpoint)
        require(match and int(match[1]) <= 65535, _INVALID)

    # Never infer the destination or executable from the rationale or name.
    metrics = (endpoints == f"{target} [L4, no HTTP method/path filter]"
               and fields.get("Binaries") == "/usr/bin/curl"
               and fields.get("Prover") == "prover: no new findings"
               and "Candidate" in fields and "Security" not in fields and "Application" not in fields)
    return Draft(fields["Chunk"], metrics)


def pending(text: str | None, sandbox: str) -> list[Draft]:
    """Accept only a complete, uncolored listing from rule get NAME --status pending."""
    require(isinstance(sandbox, str) and re.fullmatch(r"oc-[a-z0-9][a-z0-9-]{0,127}", sandbox),
            "invalid sandbox for pending rules")
    if not isinstance(text, str) or len(text) > 1024 * 1024:
        raise FenceError(_INVALID)
    try:
        catalog, _ = validate_policy(POLICY)
    except (OSError, ValueError):
        raise FenceError("cannot validate the reviewed catalog") from None
    target = f"{catalog['host']}:{catalog['services']['eu-metrics']['port']}"
    if text.removesuffix("\n") == f"No network rules for sandbox '{sandbox}'":
        return []

    # The pinned renderer ends every chunk with a blank line. Do not
    # accept a capture cut off midway through the last field.
    require(text.endswith("\n\n"), _INVALID)
    header, *blocks = text[:-2].split("\n\n")
    match = _HEADER.fullmatch(header)
    require(match and int(match[1]) == len(blocks)
            and match[2] == ("" if len(blocks) == 1 else "s"), _INVALID)
    drafts = [_draft(block, target) for block in blocks]
    require(len({d.chunk_id for d in drafts}) == len(drafts)
            and sum(d.metrics for d in drafts) <= 1, _INVALID)
    return drafts
