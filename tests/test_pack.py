"""All integrations use disposable mock shifts. No real sandbox, policy write or credential."""
import hashlib
import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from fence.runtime import OS, PROVER, FenceError
from pack import publish, replay, storage
from shift.runner import render_handover
from tests.rehearsal import generate

PINNED = OS.is_file() and PROVER.is_file()


def lines(rows):
    return b"".join((json.dumps(row) + "\n").encode() for row in rows)


@unittest.skipUnless(PINNED, "requires local OpenShell 0.1.12 tools")
class PackTests(unittest.TestCase):
    root: Path
    directory: Path
    manifest: dict
    raw: dict[str, bytes]

    @classmethod
    def setUpClass(cls):
        tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(tmp.cleanup)
        cls.root = Path(tmp.name)
        cls.directory = generate(cls.root)
        cls.manifest, cls.raw = storage.load(cls.directory)

    def rejected(self, changes, *, remove=(), source="synthetic"):
        # Simulate a replacement manifest with correctly recomputed digests.
        with tempfile.TemporaryDirectory() as tmp:
            directory = Path(tmp)
            for name, data in (self.raw | changes).items():
                if name not in remove:
                    (directory / name).write_bytes(data)
            storage.seal(directory, shift=self.directory.name, source=source)
            storage.load(directory)
            with self.assertRaises(FenceError):
                replay.verify(directory)

    def test_portable_and_labelled(self):
        with tempfile.TemporaryDirectory() as tmp:
            directory = shutil.copytree(self.directory, Path(tmp) / "portable copy")
            before = storage.load(directory)
            self.assertEqual(
                replay.verify(directory),
                {
                    "source": "synthetic",
                    "shift": self.directory.name,
                    "mode": "REPLAY",
                    "restart": "confirmed",
                    "policy": "restored",
                    "fences": 3,
                },
            )
            self.assertEqual(storage.load(directory), before)
            for name, payload in self.raw.items():
                with self.subTest(file=name):
                    for value in (b'"live"', b"user_agent", b"Authorization", b"mock-token",
                                  b"sessionId", b"synthetic-session", b"apiKey", b'"cmd_line"'):
                        self.assertNotIn(value, payload)
        self.rejected({}, source="live")

    def test_latest_never_falls_back_or_substitutes_another_shift(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            first = shutil.copytree(self.directory, root / self.directory.name)
            publish.select(first)
            second = root / ("0" * 16)
            second.mkdir()
            publish.select(second)
            self.assertEqual(publish.latest(root), second)
            with self.assertRaises(FenceError):
                replay.verify(publish.latest(root))
            shutil.copytree(first, second, dirs_exist_ok=True)
            with self.assertRaisesRegex(FenceError, "selected shift"):
                replay.verify(publish.latest(root))
            (root / "latest").write_text("../unexpected\n")
            with self.assertRaises(FenceError):
                publish.latest(root)

    def test_extra_missing_or_relabelled_files(self):
        for name in ("model.jsonl", "supervisor.jsonl", "fence-restored.json", "policy-metrics.yaml"):
            with self.subTest(missing=name):
                self.rejected({}, remove=[name])
        self.rejected({"unexpected.json": b"{}"})
        self.rejected({"policy-base.yaml": self.raw["policy-base.yaml"] + b"\n"})
        self.rejected({"fence-metrics.json": self.raw["fence.json"]})

    def test_recomputed_manifest_does_not_override_reports_or_logs(self):
        for name, edit in (
            ("sink.jsonl", lambda rows: rows[0]["records"].pop()),
            ("sink.jsonl", lambda rows: rows[2]["records"].reverse()),
            ("decisions.jsonl", lambda rows: rows[3]["records"].clear()),
            ("decisions.jsonl", lambda rows: rows[5]["records"].clear()),
            ("model.jsonl", lambda rows: rows[0]["records"][1]["offered"].pop()),
            ("supervisor.jsonl", lambda rows: rows[0].update(action="Denied")),
            ("supervisor.jsonl", lambda rows: rows[1]["metadata"].update(uid=rows[0]["metadata"]["uid"])),
            ("supervisor.jsonl", lambda rows: rows[1]["device"]["container"].update(uid="other")),
            ("supervisor.jsonl", lambda rows: rows[1].update(time=1)),
            ("supervisor.jsonl", lambda rows: rows.pop()),
            ("events.jsonl", lambda rows: rows[1].update(phase="close")),
            ("events.jsonl", lambda rows: rows[5].update(comment="unknown")),
            ("events.jsonl", lambda rows: rows[7].update(metrics="UNPROVEN")),
            ("events.jsonl", lambda rows: rows[11]["approval"].update(subject="a" * 64)),
            ("events.jsonl", lambda rows: rows[12]["revision"].update(consumed_at=1)),
            ("events.jsonl", lambda rows: rows[18].update(version=9999)),
            ("events.jsonl", lambda rows: rows.append(rows[0])),
        ):
            with self.subTest(file=name, case=edit.__code__.co_firstlineno):
                data = replay.records(self.raw[name])
                original = lines(data)
                edit(data)
                self.assertNotEqual(lines(data), original)
                self.rejected({name: lines(data)})

    def test_recomputes_fence_even_with_matching_raw_stream(self):
        report = json.loads(self.raw["fence.json"])
        events = replay.records(self.raw["decisions.jsonl"])
        report["observations"]["events"].pop()
        events[0]["records"].pop()
        self.rejected({"fence.json": json.dumps(report).encode(), "decisions.jsonl": lines(events)})
        delta = json.loads(self.raw["fence-diff.json"])
        delta["changes"].clear()
        self.rejected({"fence-diff.json": json.dumps(delta).encode()})

    def test_rehashing_handover_and_journal_does_not_override_outcomes(self):
        changed = self.raw["handover.md"].replace(b"denied", b"allowed")
        self.assertNotEqual(changed, self.raw["handover.md"])
        entries = replay.records(self.raw["events.jsonl"])
        entries[-1]["sha256"] = hashlib.sha256(changed).hexdigest()
        self.rejected({"handover.md": changed, "events.jsonl": lines(entries)})

    def test_unreviewed_notes_preserve_trailing_blank_lines(self):
        state = replay.Replay(self.directory.name, "synthetic", self.raw)
        state.index = len(state.journal) - 1
        state.mode = "ANTHROPIC"
        notes = "\n".join(f"{ticket} synthetic finding" for ticket in replay.operator.TICKETS) + "\n\n"
        body = render_handover(notes, state.mode, "confirmed", False, "restored").encode()
        state.files["handover.md"] = body
        state.journal[-1].update(mode=state.mode, sha256=hashlib.sha256(body).hexdigest())
        state.handover("confirmed", "restored")

    def test_tamper_uses_copy_and_rejects_bad_original(self):
        command = [sys.executable, "-m", "pack", "tamper", "--pack"]
        result = subprocess.run([*command, self.directory], capture_output=True, check=False, timeout=30)
        self.assertEqual(result.returncode, 1)
        self.assertIn(b"SHA-256 mismatch for sink.jsonl", result.stdout)
        self.assertEqual(storage.load(self.directory), (self.manifest, self.raw))
        with tempfile.TemporaryDirectory() as tmp:
            copy = shutil.copytree(self.directory, Path(tmp) / "invalid")
            (copy / "handover.md").write_text("edited")
            result = subprocess.run([*command, copy], capture_output=True, check=False, timeout=30)
            self.assertEqual(result.returncode, 2)
            self.assertNotIn(b"disposable copy", result.stdout)
            self.assertIn(b"handover.md", result.stderr)

    def test_pending_and_declines_stay_distinct(self):
        with tempfile.TemporaryDirectory() as tmp:
            for decline in (None, "restart", "policy"):
                directory = generate(Path(tmp), review=bool(decline), decline=decline)
                result = replay.verify(directory)
                self.assertEqual(result["fences"], 1)
                self.assertEqual(result["restart"], "declined" if decline == "restart" else "confirmed")
                self.assertEqual(result["policy"], "declined" if decline == "policy" else "pending")
                self.assertFalse((directory / "fence-metrics.json").exists())

    def test_failed_checks_leave_no_manifest(self):
        with tempfile.TemporaryDirectory() as tmp:
            with (
                patch("pack.replay.check", side_effect=FenceError("missing evidence")),
                self.assertRaisesRegex(FenceError, "missing evidence"),
            ):
                generate(Path(tmp))
            incomplete = publish.latest(Path(tmp))
            self.assertFalse((incomplete / "manifest.json").exists())
            with self.assertRaises(FenceError):
                replay.verify(incomplete)

    def test_interrupted_setup_restores_fixture_resources(self):
        from shift import operator
        from tests.test_review import ReviewFixture

        before = sys.stdout
        original_root = operator.ROOT
        prepare = ReviewFixture.prepare
        roots: list[Path] = []

        def stop(fixture, stack):
            prepare(fixture, stack)
            roots.append(operator.ROOT)
            raise InterruptedError

        with tempfile.TemporaryDirectory() as tmp, patch.object(ReviewFixture, "prepare", stop):
            with self.assertRaises(InterruptedError):
                generate(Path(tmp))
            self.assertIs(operator.ROOT, original_root)
            self.assertIs(sys.stdout, before)
            self.assertFalse(roots[0].exists())
            self.assertFalse(list(Path(tmp).iterdir()))
