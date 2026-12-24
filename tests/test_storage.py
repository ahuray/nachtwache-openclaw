"""Synthetic, disposable pack directories only."""
import hashlib
import json
import os
import tempfile
import unittest
from functools import partial
from pathlib import Path
from typing import Any
from unittest.mock import patch

from fence.runtime import FenceError, policy_version
from pack import storage

SHIFT = "0123456789abcdef"


class StorageTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name)
        self.root = self.base / "evidence" / SHIFT
        self.root.mkdir(parents=True)
        self.manifest = self.root / "manifest.json"
        self.sink = self.root / "sink.jsonl"
        self.sink.write_bytes(b'{"row": 1}\r\n{"row": 2}\n')

    def seal(self, **kwargs):
        storage.seal(self.root, shift=SHIFT, source="synthetic", **kwargs)

    def test_exact_snapshot_hashes_and_relative_paths(self):
        payloads = {"sink.jsonl": self.sink.read_bytes(), "handover.md": "Ü\n".encode(),
                    "fence-1.json": b'{ "ok": true }\n', "base.policy.yaml": b'{}\n'}
        for name, data in payloads.items():
            (self.root / name).write_bytes(data)
        self.assertEqual(storage.snapshot(self.root), payloads)
        self.seal(expected=payloads)
        manifest, actual = storage.load(self.root)
        self.assertEqual(actual, payloads)
        self.assertEqual(
            manifest,
            {
                "schema": "nachtwache.pack.v2",
                "shift": SHIFT,
                "source": "synthetic",
                "policy_version": policy_version(),
                "files": {k: hashlib.sha256(v).hexdigest() for k, v in payloads.items()},
            },
        )
        with tempfile.TemporaryDirectory(dir=".") as name:
            relative = Path(name).relative_to(Path.cwd()) if Path(name).is_absolute() else Path(name)
            (relative / "payload.json").write_text("{}")
            storage.seal(relative, shift=SHIFT, source="live")
            self.assertEqual(storage.load(relative)[0]["source"], "live")

    def test_preflight_inputs_must_match_and_manifest_is_exclusive(self):
        seen = storage.snapshot(self.root)
        self.sink.write_bytes(b'{}\n')
        with self.assertRaises(FenceError):
            self.seal(expected=seen)
        self.assertFalse(self.manifest.exists())
        self.seal()
        original = self.manifest.read_bytes()
        with self.assertRaises(FenceError):
            self.seal()
        with self.assertRaises(FenceError):
            storage.snapshot(self.root)
        self.assertEqual(self.manifest.read_bytes(), original)

    def test_hash_failure_precedes_payload_parse_and_names_file(self):
        self.seal()
        self.sink.write_bytes(b"malformed raw output")
        with self.assertRaisesRegex(FenceError, r"SHA-256 mismatch for sink\.jsonl$"):
            storage.load(self.root)

    def test_reject_missing_extra_and_empty(self):
        with self.assertRaises(FenceError):
            storage.load(self.root)
        extra = self.root / "other.json"
        extra.write_text("{}")
        self.seal()
        (self.root / "extra.json").write_text("{}")
        with self.assertRaises(FenceError):
            storage.load(self.root)
        (self.root / "extra.json").unlink()
        self.sink.unlink()
        with self.assertRaises(FenceError):
            storage.load(self.root)
        extra.unlink()
        self.manifest.unlink()
        with self.assertRaises(FenceError):
            self.seal()

    def test_manifest_strict_schema_digest_and_policy(self):
        # Exercise runtime rejection of inputs outside the typed API.
        invalid: tuple[tuple[Any, Any], ...] = (
            (SHIFT[:-1], "synthetic"), (SHIFT.upper(), "live"),
            (17, "live"), (SHIFT, "offline"), (SHIFT, None),
        )
        for shift, source in invalid:
            with self.assertRaises(FenceError):
                storage.seal(self.root, shift=shift, source=source)
            self.assertFalse(self.manifest.exists())
        self.seal()
        original = json.loads(self.manifest.read_bytes())
        change: dict
        for change in (
            {"extra": True},
            {"shift": True},
            {"source": "offline"},
            {"schema": 1},
            {"schema": "nachtwache.pack.v3"},
            {"policy_version": "sha256:" + "0" * 64},
            {"files": []},
            {"files": {"sink.jsonl": "F" * 64}},
            {"files": {"sink.jsonl": 1}},
            {"files": {"manifest.json": "0" * 64}},
            {"files": {"../sink.jsonl": "0" * 64}},
        ):
            self.manifest.write_text(json.dumps({**original, **change}))
            with self.subTest(change=change), self.assertRaises(FenceError):
                storage.load(self.root)
        text = json.dumps(original)
        for data in (b"{", b"\xff", ('{"schema":null,' + text[1:]).encode(),
                     text.replace('"sink.jsonl":', '"sink.jsonl":1,"sink.jsonl":').encode()):
            self.manifest.write_bytes(data)
            with self.assertRaises(FenceError):
                storage.load(self.root)

    def test_strict_json_before_seal_and_after_rehash(self):
        for name, data in (("bad.json", b'{"a":{"key":1,"key":2}}'), ("bad.json", b"\xff"),
                           ("bad.jsonl", b'{}\n\n'), ("bad.jsonl", b"{}\n1e1000"),
                           ("bad.jsonl", b'{}\n{"n":NaN}'), ("bad.jsonl", b'{}\n{"a":1,"a":2}')):
            path = self.root / name
            path.write_bytes(data)
            with self.subTest(data=data), self.assertRaises(FenceError):
                self.seal()
            self.assertFalse(self.manifest.exists())
            path.unlink()
        self.seal()
        self.sink.write_bytes(b'{"a":1,"a":2}\n')
        manifest = json.loads(self.manifest.read_bytes())
        manifest["files"][self.sink.name] = hashlib.sha256(self.sink.read_bytes()).hexdigest()
        self.manifest.write_text(json.dumps(manifest))
        with self.assertRaisesRegex(FenceError, "JSON"):
            storage.load(self.root)

    def test_unsafe_names_and_directories(self):
        for name in (".hidden.json", "a..b.json", "A.json", "a\n.json", "a.bin", "a" * 129 + ".md"):
            path = self.root / name
            path.write_text("{}")
            with self.subTest(name=name), self.assertRaises(FenceError):
                self.seal()
            path.unlink()
        self.seal()
        alias = self.base / "alias"
        alias.symlink_to(self.root.parent)
        (self.base / "redirect").symlink_to(self.root)
        for path in (alias / SHIFT, self.base / "redirect", self.root / ".." / SHIFT):
            with self.assertRaises(FenceError):
                storage.load(path)

    def test_symlinks_hardlinks_fifos_and_directories(self):
        self.seal()
        for path in (self.sink, self.manifest):
            original = self.base / path.name
            path.rename(original)
            for make in (partial(path.symlink_to, original), partial(path.hardlink_to, original),
                         partial(os.mkfifo, path)):
                make()
                with self.assertRaises(FenceError):
                    storage.load(self.root)
                path.unlink()
            path.mkdir()
            with self.assertRaises(FenceError):
                storage.load(self.root)
            path.rmdir()
            original.rename(path)

    def test_replacement_during_snapshot_invalidates_even_identical_bytes(self):
        self.seal()
        original_read = storage._read

        def replace(*args):
            data = original_read(*args)
            if args[1] == self.sink.name:
                replacement = self.base / "copy.jsonl"
                replacement.write_bytes(data)
                replacement.replace(self.sink)
            return data

        with patch.object(storage, "_read", side_effect=replace), self.assertRaises(FenceError):
            storage.load(self.root)

    def test_limits_apply_to_sealing_and_loading(self):
        (self.root / "handover.md").write_bytes(b"summary")
        for key, limit in (("MAX_FILES", 1), ("MAX_FILE", 1), ("MAX_TOTAL", self.sink.stat().st_size),
                           ("MAX_MANIFEST", 1)):
            with patch.object(storage, key, limit), self.assertRaises(FenceError):
                self.seal()
            self.assertFalse(self.manifest.exists())
        self.seal()
        with patch.object(storage, "MAX_MANIFEST", 1), self.assertRaises(FenceError):
            storage.load(self.root)

    def test_interrupted_publication_no_partial_output_or_overwrite(self):
        with patch("os.fsync", side_effect=OSError), self.assertRaises(FenceError):
            self.seal()
        self.assertEqual(list(self.root.iterdir()), [self.sink])

        def mutate(_):
            self.sink.write_bytes(b'{}\n')

        with patch("os.fsync", side_effect=mutate), self.assertRaises(FenceError):
            self.seal()
        self.assertEqual(list(self.root.iterdir()), [self.sink])
        link = os.link

        def publish_elsewhere(*args, **kwargs):
            self.manifest.write_bytes(b"concurrent writer")
            link(*args, **kwargs)

        with patch("os.link", side_effect=publish_elsewhere), self.assertRaises(FenceError):
            self.seal()
        self.assertEqual(self.manifest.read_bytes(), b"concurrent writer")
        self.assertEqual(set(self.root.iterdir()), {self.sink, self.manifest})
