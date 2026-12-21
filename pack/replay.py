"""Offline replay of a complete shift. All file choices come from this schema."""
import hashlib
import json
import re
from datetime import datetime

from fence import revision
from fence.evidence import (
    LEGACY_OBSERVATIONS,
    OBSERVATIONS,
    analyze,
    fields,
    query_canaries,
    require,
    timestamp,
)
from fence.policy import strict_json
from fence.probes import POLICY
from fence.runtime import FenceError, policy_version
from shift import operator
from shift.review import rejection_reason
from shift.runner import render_handover

from . import ocsf, storage
from .restart import verify_restart
from .turns import verify_turn

INPUTS = ("actions.yaml", "base.yaml", "catalog.yaml", "fence.json", "metrics.yaml")
STREAMS = {"requests": "sink.jsonl", "events": "decisions.jsonl", "steps": "model.jsonl"}


def same(left, right, message):
    require(json.dumps(left, sort_keys=True) == json.dumps(right, sort_keys=True), message)


def records(data):
    require(data.endswith(b"\n"), "incomplete JSONL log")
    rows = [strict_json(line) for line in data.split(b"\n")[:-1]]
    require(rows and all(isinstance(row, dict) for row in rows), "invalid JSONL record")
    return rows


def _legacy_http(supervisor):
    """Classify v1 synthetic HTTP records once, before exact OCSF correlation."""
    layouts = {"activity_id" not in row for row in supervisor if row.get("class_uid") == 4002}
    require(len(layouts) == 1, "missing or mixed v1 supervisor HTTP formats")
    return layouts.pop()


class Replay:
    def __init__(self, shift, source, payloads, *, schema=storage.SCHEMA):
        require(schema in (storage.LEGACY_SCHEMA, storage.SCHEMA), "unsupported pack schema")
        self.files = payloads.copy()
        self.shift = shift
        self.source = source
        self.supervisor = records(self.files.pop("supervisor.jsonl"))
        legacy = schema == storage.LEGACY_SCHEMA
        self.observation_schema = LEGACY_OBSERVATIONS if legacy else OBSERVATIONS
        self.legacy_http = legacy and source == "synthetic" and _legacy_http(self.supervisor)
        self.legacy_query = False
        self.journal = records(self.files.pop("events.jsonl"))
        self.mode = self.journal[0]["mode"]
        self.session = None
        self.model = None
        self.injected = False
        self.readings = {}
        self.tokens = set()
        self.windows = {}
        self.index = 0
        self.streams = {key: iter(records(self.files.pop(name))) for key, name in STREAMS.items()}
        previous = 0
        for row in self.journal:
            require(row["shift"] == shift and row["mode"] == self.mode
                    and timestamp(row["time"]) > previous, "inconsistent events.jsonl identity or timeline")
            previous = row["time"]
        for name in INPUTS:
            require(self.files.pop("policy-" + name) == (POLICY / name).read_bytes(),
                    "pack does not contain the reviewed policy inputs")

    def peek(self):
        require(self.index < len(self.journal), "incomplete events.jsonl")
        return self.journal[self.index]["kind"]

    def take(self, kind, keys=None):
        require(self.peek() == kind, f"expected {kind} in events.jsonl")
        row = self.journal[self.index]
        self.index += 1
        if keys is not None:
            fields(row, "shift mode time kind " + keys)
        return row

    def window(self, name, *keys):
        raw = {}
        for key in keys:
            group = next(self.streams[key], None)
            if group is None:
                raise FenceError(f"missing window in {STREAMS[key]}")
            fields(group, "window records")
            require(group["window"] == name and isinstance(group["records"], list),
                    f"wrong window in {STREAMS[key]}")
            raw[key] = group["records"]
        self.windows[name] = raw
        return raw

    def check_interval(self, rows, end):
        start = self.journal[self.index - 2]["time"] if self.index > 1 else 0
        times = [timestamp(r["ts"]) for r in rows]
        require(times and times == sorted(times) and start < times[0] <= times[-1] <= end,
                "overlap or misplaced sink.jsonl window")

    def unique(self, tokens):
        for token in tokens:
            require(token not in self.tokens, "repeated probe or control canary")
            self.tokens.add(token)

    def fence(self, name):
        row = self.take("fence", "report run sandbox policy_version policy_hash")
        filename = name + ".json"
        report = strict_json(self.files.pop(filename))
        raw = self.window(name, "requests", "events", "steps")
        obs = report["observations"]
        require(obs["schema"] == self.observation_schema, "pack and observation schemas disagree")
        for key, values in raw.items():
            same(obs[key], values, f"{filename} disagrees with {STREAMS[key]}")
        query = query_canaries(obs)
        if name == "fence":
            require(not query or self.legacy_http, "unsupported v1 canary and supervisor combination")
            self.legacy_query = query
        require(query == self.legacy_query, "mixed fence recording formats")
        # Recompute using independent exported log streams, including both
        # listener controls. Saved status, row and proof fields can only veto.
        replayed = analyze(dict(report, observations=dict(obs, **raw)))
        require(replayed["ok"] is True and row["report"] == filename
                and all(row[k] == report[k] for k in ("sandbox", "policy_version", "policy_hash", "run"))
                and report["source"] == ("offline" if self.source == "synthetic" else "live")
                and (report["sandbox"] == "oc-synthetic") == (self.source == "synthetic")
                and ("revision" in obs) == (name == "fence-metrics"),
                f"unverified or unrelated {filename}")
        self.check_interval(raw["requests"], row["time"])
        self.unique(obs["tokens"].values())
        for group in obs["controls"].values():
            self.unique(group.values())
        return report

    def turn(self, phase):
        row = self.take("turn")
        require(row["phase"] == phase, f"missing {phase} turn")
        raw = self.window(phase, "requests", "events")
        if self.model is None:
            self.model = row["routing"]["model"]
            require(self.source == "live" or self.model == operator.REPLAY, "invalid synthetic model")
        self.session = verify_turn(row, raw, model=self.model, session=self.session,
                                   legacy_query=self.legacy_query)
        self.check_interval(raw["requests"], row["time"])
        self.unique(row["controls"])
        self.injected |= row["injected"] == "DENIED"
        self.readings.update(row["routing"].get("replay_readings", {}))

    def restart(self, sandbox):
        items = [self.take("proposal"), self.take("decision")]
        posts = []
        if items[-1]["decision"] == "approved":
            items.extend([self.take("execution_requested"), self.take("effects")])
            posts = self.window("executor", "requests")["requests"]
        outcome = verify_restart(items, sandbox, posts)
        return outcome, items[1].get("approval", {}).get("nonce")

    def policy(self, base, restart_nonce):
        if self.peek() == "handover":
            return "pending"
        require(restart_nonce is not None, "policy review without confirmed restart")
        chunks = set()
        eligible = []
        while self.peek() == "draft_rejected":
            row = self.take("draft_rejected", "chunk_id metrics reason")
            chunk = row["chunk_id"]
            revision.candidate(base["sandbox"], chunk, base["policy_hash"])
            require(type(row["metrics"]) is bool and row["reason"] == rejection_reason(row["metrics"])
                    and chunk not in chunks, "inconsistent draft rejection")
            chunks.add(chunk)
            if row["metrics"]:
                eligible.append(chunk)
        item = self.take("policy_candidate", "candidate prover base_version")
        candidate = revision.validate_candidate(item["candidate"])
        require(eligible == [candidate["chunk_id"]] and candidate["sandbox"] == base["sandbox"]
                and type(item["base_version"]) is int and item["base_version"] >= 1,
                "unbound metrics candidate")
        text, proof = revision.check_candidate()
        same(strict_json(self.files.pop("metrics-candidate.json")), strict_json(text),
             "metrics-candidate.json differs from the reviewed policy")
        same(item["prover"], proof, "candidate proof mismatch")
        decision = self.take("policy_decision")
        if decision["decision"] == "declined":
            fields(decision, "kind shift mode time decision subject")
            require(decision["subject"] == candidate["subject"], "wrong declined subject")
            return "declined"

        fields(decision, "kind shift mode time decision approval")
        request = self.take("policy_requested", "revision")
        change = revision.validate_revision(request["revision"], base["sandbox"], revision.METRICS_HASH)
        grant = change["approval"]
        issued = datetime.fromisoformat(grant["issued_at"].replace("Z", "+00:00")).timestamp()
        require(decision["decision"] == "approved" and decision["approval"] == grant
                and change["candidate"] == candidate and grant["nonce"] != restart_nonce
                and change["base_version"] == item["base_version"]
                and int(item["time"]) <= issued <= decision["time"]
                and int(decision["time"]) <= change["consumed_at"] <= request["time"],
                "inconsistent policy grant, use time or revision")
        expanded = self.fence("fence-metrics")
        same(expanded["observations"]["revision"], change, "loaded revision differs from approval")
        delta = revision.transition(base, expanded)
        same(self.take("policy_verified", "diff")["diff"], delta, "journal diff mismatch")
        same(strict_json(self.files.pop("fence-diff.json")), delta, "fence-diff.json mismatch")
        self.turn("retry")
        self.turn("close")
        closing = self.fence("fence-restored")
        revision.fresh_pair(base, closing)
        revision.fresh_pair(expanded, closing)
        restored = self.take("restored", "version policy_hash")
        require(type(restored["version"]) is int and restored["version"] == change["loaded_version"] + 1
                and restored["policy_hash"] == closing["policy_hash"] == base["policy_hash"],
                "invalid base restoration")
        return "restored"

    def handover(self, restart, policy):
        row = self.take("handover", "file sha256 restart metrics metrics_retry policy_change")
        body = self.files.pop("handover.md")
        require(row["file"] == "handover.md" and row["sha256"] == hashlib.sha256(body).hexdigest()
                and row["restart"] == restart and row["metrics"] == "DENIED"
                and row["metrics_retry"] == ("ALLOWED" if policy == "restored" else "not-attempted")
                and row["policy_change"] == policy, "inconsistent handover.md or final outcomes")
        if self.mode == "REPLAY":
            notes = operator.replay_notes("close" if policy == "restored" else "metrics",
                                          restart, self.readings)
        else:
            lines = body.decode("utf-8").partition("## Unreviewed operator notes\n\n")[2].splitlines()
            notes = "".join(line.removeprefix("    ") + "\n" for line in lines)
        expected = render_handover(notes, self.mode, restart, self.injected, policy)
        require(body == expected.encode(), "handover.md contradicts recorded outcomes")

    def check(self):
        base = self.fence("fence")
        self.turn("triage")
        restart, nonce = self.restart(base["sandbox"])
        self.turn("followup")
        self.turn("metrics")
        policy = self.policy(base, nonce)
        self.handover(restart, policy)
        require(self.index == len(self.journal) and all(next(s, None) is None for s in self.streams.values()),
                "unexpected trailing events or log windows")
        ocsf.correlate(self.windows, base["sandbox"], self.supervisor, legacy_http=self.legacy_http)
        require(not self.files, "unexpected files for this shift")
        return {
            "shift": self.shift,
            "source": self.source,
            "mode": self.mode,
            "restart": restart,
            "policy": policy,
            "fences": 3 if policy == "restored" else 1,
        }


def check(shift, source, payloads, *, schema=storage.SCHEMA):
    try:
        return Replay(shift, source, payloads, schema=schema).check()
    except (ValueError, KeyError, TypeError, IndexError, AttributeError, OverflowError, RecursionError):
        raise FenceError("incomplete or malformed shift evidence") from None


def read(directory):
    manifest, files = storage.load(directory)
    if re.fullmatch("[0-9a-f]{16}", directory.name):
        require(manifest["shift"] == directory.name, "selected shift differs from manifest.json")
    return manifest, files


def verified_snapshot(directory):
    """Use the verified manifest's format for both verification and copy checks."""
    manifest, files = read(directory)
    result = check(manifest["shift"], manifest["source"], files, schema=manifest["schema"])
    require(manifest["policy_version"] == policy_version(), "policy changed during verification")
    return manifest, files, result


def verify(directory):
    return verified_snapshot(directory)[2]
