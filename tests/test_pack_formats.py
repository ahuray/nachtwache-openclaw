"""Exercise the three historical v1 layouts using only disposable synthetic data."""
import io
import json
import re
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path

from fence.evidence import analyze
from fence.revision import fresh_pair
from fence.runtime import OS, PROVER, FenceError
from pack import replay, storage
from pack.__main__ import tamper
from tests.rehearsal import generate

FENCES = ("fence.json", "fence-metrics.json", "fence-restored.json")
V1 = "nachtwache.pack.v1"
V2 = "nachtwache.pack.v2"


def lines(rows):
    return b"".join(json.dumps(row).encode() + b"\n" for row in rows)


def historical(files, *, query=False, method=False):
    """Model the old wire formats independently of the verifier's expectations."""
    files = files.copy()
    for name in FENCES:
        report = json.loads(files[name])
        report["observations"]["schema"] = "nachtwache.observations.v1"
        files[name] = json.dumps(report).encode()
    if query:
        for name in (*FENCES, "sink.jsonl", "decisions.jsonl", "supervisor.jsonl"):
            files[name] = re.sub(rb"/canary/([a-f0-9]{16,32})(/[\w./-]+)", rb"\2?canary=\1", files[name])
            files[name] = re.sub(rb"\[policy:(?:-|allowed_read) engine:l7\] \[http_event_kind:[^\]]+\]",
                                 b"[policy:allowed_read engine:l7]", files[name])
    rows = replay.records(files["supervisor.jsonl"])
    for row in rows:
        if row["class_uid"] == 4002:
            if query:
                row["firewall_rule"]["name"] = "allowed_read"
            if method:
                del row["activity_id"]
                row["activity_name"] = row["http_request"]["http_method"].title()
    files["supervisor.jsonl"] = lines(rows)
    return files


def relabelled_live(files):
    """Relabel a synthetic shift as a live recording, consistently in every file."""
    files = {name: data.replace(b"oc-synthetic", b"oc-relabelled") for name, data in files.items()}
    for name in (*FENCES, "fence-diff.json"):
        report = json.loads(files[name])
        report["source"] = "live"
        files[name] = json.dumps(report).encode()
    events = replay.records(files["events.jsonl"])
    for event in events:
        if event["kind"] == "policy_verified":
            event["diff"]["source"] = "live"
    files["events.jsonl"] = lines(events)
    return files


def swap_window(files, other, window):
    """Take one window of the request and CLI logs from another recording."""
    changed = files.copy()
    for name in ("sink.jsonl", "decisions.jsonl"):
        windows = replay.records(files[name])
        replacement = {row["window"]: row for row in replay.records(other[name])}
        windows = [replacement[window] if row["window"] == window else row for row in windows]
        changed[name] = lines(windows)
    return changed


@unittest.skipUnless(OS.is_file() and PROVER.is_file(), "requires local OpenShell 0.1.12 tools")
class FormatTests(unittest.TestCase):
    current: dict[str, bytes]
    oldest: dict[str, bytes]
    intermediate: dict[str, bytes]
    shift: str
    expected: dict

    @classmethod
    def setUpClass(cls):
        tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(tmp.cleanup)
        pack = generate(Path(tmp.name))
        cls.shift = pack.name
        _, cls.current, cls.expected = replay.verified_snapshot(pack)
        cls.oldest = historical(cls.current, query=True, method=True)
        cls.intermediate = historical(cls.current, method=True)

    def sealed(self, files, schema=V1, source="synthetic"):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        path = Path(tmp.name)
        for name, data in files.items():
            (path / name).write_bytes(data)
        storage.seal(path, source=source, shift=self.shift)
        manifest = path / "manifest.json"
        data = json.loads(manifest.read_bytes())
        self.assertEqual(data["schema"], V2)
        data["schema"] = schema
        manifest.write_text(json.dumps(data))
        storage.load(path)  # Make sure digest checks pass before testing semantic rejection.
        return path

    def test_historical_replay_and_copy_check_preserve_originals(self):
        for files in (self.oldest, self.intermediate, historical(self.current)):
            path = self.sealed(files)
            original = storage.load(path)
            self.assertEqual(replay.verify(path), self.expected)
            self.assertEqual(analyze(json.loads(files["fence.json"])), json.loads(files["fence.json"]))
            with redirect_stdout(io.StringIO()) as output:
                self.assertEqual(tamper(path), self.expected)
            self.assertIn("SHA-256 mismatch for sink.jsonl", output.getvalue())
            self.assertEqual(storage.load(path), original)

    def test_current_schema_is_mandatory_for_new_packs(self):
        for name in FENCES:
            report = json.loads(self.current[name])
            self.assertEqual(report["observations"]["schema"], "nachtwache.observations.v2")
        for files, schema in ((self.current, V1), (historical(self.current), V2)):
            with self.assertRaisesRegex(FenceError, "schemas disagree"):
                replay.verify(self.sealed(files, schema))
        with self.assertRaisesRegex(FenceError, "schemas disagree"):
            replay.check(self.shift, "synthetic", self.oldest)

    def test_http_records_must_use_one_exact_layout(self):
        http = [i for i, row in enumerate(replay.records(self.oldest["supervisor.jsonl"]))
                if row["class_uid"] == 4002]
        for index in (http[0], http[len(http) // 2], http[-1]):
            rows = replay.records(self.oldest["supervisor.jsonl"])
            method = rows[index]["activity_name"]
            self.assertIn(method, ("Get", "Post"))
            other = "Post" if method == "Get" else "Get"
            for edit, error in (({"activity_id": 99, "activity_name": "Other"}, "mixed"),
                                ({"activity_name": other}, "disagrees")):
                with self.subTest(record=index, edit=edit):
                    rows = replay.records(self.oldest["supervisor.jsonl"])
                    rows[index].update(edit)
                    with self.assertRaisesRegex(FenceError, error):
                        replay.verify(self.sealed(self.oldest | {"supervisor.jsonl": lines(rows)}))
        with self.assertRaisesRegex(FenceError, "unsupported v1"):
            replay.verify(self.sealed(historical(self.current, query=True)))

    def test_live_v1_pack_uses_only_the_live_activity(self):
        live = self.expected | {"source": "live"}
        for files, schema in ((self.current, V2), (historical(self.current), V1)):
            relabelled = relabelled_live(files)
            self.assertNotEqual(relabelled, files)
            self.assertEqual(replay.verify(self.sealed(relabelled, schema, source="live")), live)
        # Method titles without an activity ID were only ever written synthetically.
        with self.assertRaisesRegex(FenceError, "supervisor.jsonl disagrees"):
            replay.verify(self.sealed(relabelled_live(self.intermediate), source="live"))

    def test_new_and_live_replay_cannot_opt_into_synthetic_legacy_formats(self):
        changed = self.intermediate | {name: self.current[name] for name in FENCES}
        with self.assertRaisesRegex(FenceError, "supervisor.jsonl disagrees"):
            replay.verify(self.sealed(changed, V2))
        query = json.loads(self.oldest["fence.json"])["observations"]
        with self.assertRaisesRegex(FenceError, "listener control"):
            analyze(dict(query, schema="nachtwache.observations.v2"))
        with self.assertRaisesRegex(FenceError, "unsupported v1"):
            replay.check(self.shift, "live", self.oldest, schema=V1)
        with self.assertRaisesRegex(FenceError, "historical synthetic"):
            analyze(dict(json.loads(self.oldest["fence.json"]), source="live"))

    def test_unknown_or_ambiguous_format_is_not_replayed(self):
        data = json.loads(self.oldest["fence.json"])["observations"]
        with self.assertRaisesRegex(FenceError, "unsupported observation"):
            analyze(dict(data, schema="nachtwache.observations.v3"))
        with self.assertRaisesRegex(FenceError, "v1 listener control"):
            analyze(dict(data, controls={}))
        data["requests"].append(data["requests"][0])
        with self.assertRaisesRegex(FenceError, "v1 listener control"):
            analyze(data)

    def test_mixed_fence_encodings_fail_even_with_matching_raw_streams(self):
        changed = self.oldest | {"fence-metrics.json": self.intermediate["fence-metrics.json"]}
        for name in ("sink.jsonl", "decisions.jsonl"):
            windows = replay.records(self.oldest[name])
            for i, window in enumerate(windows):
                if window["window"] == "fence-metrics":
                    windows[i] = replay.records(self.intermediate[name])[i]
            changed[name] = lines(windows)
        with self.assertRaisesRegex(FenceError, "mixed fence"):
            replay.verify(self.sealed(changed))
        with self.assertRaisesRegex(FenceError, "mixed fence"):
            fresh_pair(json.loads(changed["fence.json"]), json.loads(changed["fence-metrics.json"]))

    def test_query_turn_cannot_switch_to_path_canaries(self):
        # The metrics and close turns read no service, so both layouts record them identically.
        for window in ("triage", "followup", "retry"):
            with self.subTest(window=window):
                changed = swap_window(self.oldest, self.intermediate, window)
                self.assertNotEqual(changed, self.oldest)
                with self.assertRaisesRegex(FenceError, "turn evidence"):
                    replay.verify(self.sealed(changed))
        for window in ("metrics", "close"):
            self.assertEqual(swap_window(self.oldest, self.intermediate, window), self.oldest)

    def test_legacy_replay_still_recomputes_verdicts_and_approvals(self):
        observations = json.loads(self.oldest["fence.json"])["observations"]
        observations["location"] = "unknown"
        observations["tool_status"]["read-tickets"] = "000"
        verdicts = {row["id"]: row["verdict"] for row in analyze(observations)["rows"]}
        self.assertEqual(verdicts["exec-location"], "UNPROVEN")
        self.assertEqual(verdicts["read-tickets"], "BROKEN")
        events = replay.records(self.oldest["events.jsonl"])
        self.assertEqual(events[11]["kind"], "policy_decision")
        events[11]["approval"]["subject"] = "a" * 64
        with self.assertRaisesRegex(FenceError, "inconsistent policy grant"):
            replay.verify(self.sealed(self.oldest | {"events.jsonl": lines(events)}))
