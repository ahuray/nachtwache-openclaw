"""Offline restart journal checks, plus the synthetic shift's loopback HTTP capture."""
import hashlib
import json
import unittest
from unittest.mock import patch

from fence.runtime import FenceError
from pack.restart import verify_posts, verify_restart
from shift import approval
from tests.test_shift import ShiftFixture

SANDBOX = "oc-synthetic"


def fixture(used=1001):
    def event(kind, when, **data):
        return dict(kind=kind, time=when, mode="REPLAY", shift="0123456789abcdef", **data)

    action = {"action": "svc.restart", "target": "svc-b", "ticket": "T-1007", "reason": "Repeated restarts"}
    grant = approval._record(action, SANDBOX, "A" * 22, 1000)
    digest = grant["subject"]
    records = [
        event("proposal", 1000.1, action=action, subject=digest),
        event("decision", 1001.1, decision="approved", approval=grant),
        event("execution_requested", used + .2, subject=digest),
        event("effects", used + .5, target="svc-b", ticket="T-1007", restart="confirmed",
              comment="confirmed", state="healthy", consumed_at=used),
    ]
    posts = []
    body = b'{"nonce":"AAAAAAAAAAAAAAAAAAAAAA","target":"svc-b","ticket":"T-1007"}'
    for port, route, when in ((9112, "/admin/restart", used + .3), (9101, "/admin/comment", used + .4)):
        posts.append(
            {
                "ts": when,
                "peer": "127.0.0.1",
                "port": port,
                "method": "POST",
                "path": route,
                "canary": hashlib.sha256(route.encode() + b"\0" + body).hexdigest(),
                "body_bytes": len(body),
            }
        )
    return records, posts


class RestartEvidence(unittest.TestCase):
    def test_historical_no_clock_ledger_key_or_network(self):
        records, posts = fixture(1299)
        with (patch("shift.approval.time.time", side_effect=AssertionError),
              patch("shift.approval._ledger", side_effect=AssertionError),
              patch("shift.executor.read_token", side_effect=AssertionError),
              patch("shift.executor.HTTPConnection", side_effect=AssertionError)):
            self.assertEqual(verify_restart(records, SANDBOX, posts), "confirmed")

    def test_declined_requires_no_dispatch_or_requests(self):
        records, posts = fixture()
        records[1].pop("approval")
        records[1].update(decision="declined", subject=records[0]["subject"])
        self.assertEqual(verify_restart(records[:2], SANDBOX, []), "declined")
        for history, evidence in ((records[:2], posts), (records, []), (records[:3], [])):
            with self.assertRaises(FenceError):
                verify_restart(history, SANDBOX, evidence)
        records[1]["subject"] = "0" * 64
        with self.assertRaises(FenceError):
            verify_restart(records[:2], SANDBOX, [])

    def test_only_exact_order_and_confirmed_effects(self):
        edits = {
            "missing dispatch": lambda r: r.pop(2),
            "replayed effects": lambda r: r.append(r[-1]),
            "missing grant": lambda r: r[1].pop("approval"),
            "wrong journal order": lambda r: r.reverse(),
            "unexpected field": lambda r: r[2].update(command="extra"),
            "proposal changed": lambda r: r[0]["action"].update(reason="Different reason"),
            "wrong ticket": lambda r: r[0]["action"].update(ticket="T-1042"),
            "different proposal digest": lambda r: r[0].update(subject="f" * 64),
            "missing confirmation": lambda r: r[1].update(decision="unknown"),
            "wrong dispatch digest": lambda r: r[2].update(subject="f" * 64),
            "wrong service": lambda r: r[3].update(target="svc-a"),
            "wrong incident": lambda r: r[3].update(ticket="T-1042"),
            "restart unknown": lambda r: r[3].update(restart="unknown"),
            "comment missing": lambda r: r[3].update(comment="not-attempted"),
            "unhealthy state": lambda r: r[3].update(state="unhealthy"),
            "invalid ledger time": lambda r: r[3].update(consumed_at=1001.0),
            "consumption before dispatch": lambda r: r[3].update(consumed_at=1000),
            "dispatch before approval": lambda r: r[2].update(time=1001.0),
            "issue before proposal": lambda r: r[0].update(time=1001.01),
            "late HTTP requests": lambda r: r[3].update(time=1001.35),
            "invalid time": lambda r: r[2].update(time=True),
            "nonfinite time": lambda r: r[3].update(time=float("inf")),
        }
        for label, edit in edits.items():
            records, posts = fixture()
            edit(records)
            with self.subTest(edit=label), self.assertRaises(FenceError):
                verify_restart(records, SANDBOX, posts)

    def test_approval_scope_time_and_nonce(self):
        for key, value in (("subject", "0" * 64), ("method", "other"), ("sandbox", "oc-other"),
                           ("summary", "different"), ("kind", "policy.add_rule"), ("policy_version", "other"),
                           ("nonce", "B" * 21 + "Q"), ("issued_at", None), ("expires_at", "2099-01-01T00:00:00Z")):
            records, posts = fixture()
            records[1]["approval"][key] = value
            with self.subTest(key=key), self.assertRaises(FenceError):
                verify_restart(records, SANDBOX, posts)
        records, posts = fixture(1300)
        with self.assertRaises(FenceError):
            verify_restart(records, SANDBOX, posts)

    def test_independent_post_records(self):
        records, posts = fixture()
        self.assertEqual(verify_posts(records[1]["approval"], records[0]["action"], posts),
                         (posts[0]["ts"], posts[1]["ts"]))
        broken: list | None
        for broken in (None, [], posts[:1], posts[::-1], posts * 2):
            with self.assertRaises(FenceError):
                verify_restart(records, SANDBOX, broken)
        for key, value in (("method", "GET"), ("path", "/other"), ("port", 9104), ("port", 9112.0),
                           ("peer", "192.0.2.1"), ("body_bytes", True), ("body_bytes", 0), ("canary", None),
                           ("canary", "a" * 64), ("ts", 1001.2), ("ts", 1001.5), ("user_agent", "extra")):
            for index in (0, 1):
                records, posts = fixture()
                posts[index][key] = value
                with self.subTest(index=index, field=key), self.assertRaises(FenceError):
                    verify_restart(records, SANDBOX, posts)


class RestartCapture(ShiftFixture):
    def test_journal_matches_real_loopback_posts_during_synthetic_shift(self):
        self.assertEqual(self.shift.run_shift(), 0)
        records = self.records()
        first = next(i for i, row in enumerate(records) if row["kind"] == "proposal")
        posts = []
        for line in self.log.read_text().splitlines():
            row = json.loads(line)
            if row["method"] == "POST":
                row.pop("user_agent")
                posts.append(row)
        self.assertEqual(self.shift.windows["executor"], {"requests": posts})
        self.assertEqual(verify_restart(records[first:first + 4], self.fence["sandbox"], posts), "confirmed")
