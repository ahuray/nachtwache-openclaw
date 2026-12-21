"""A rehearsal must never displace a human's operational evidence."""
import io
import os
import shutil
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest.mock import patch

from fence.runtime import OS, PROVER, FenceError
from pack import __main__ as cli
from pack import publish, replay
from tests.rehearsal import generate
from tests.test_pack import lines
from tests.test_report import tree


@unittest.skipUnless(OS.is_file() and PROVER.is_file(), "requires local OpenShell 0.1.12 tools")
class SelectionTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name) / "evidence"
        self.root.mkdir()
        self.old = self.root / ("a" * 16)
        self.old.mkdir()
        self.event = {"kind": "stopped", "time": 1000, "mode": "REPLAY",
                      "shift": self.old.name, "error": "must not appear"}
        (self.old / "events.jsonl").write_bytes(lines([self.event]))
        publish.select(self.old)

    def cli(self, *args, status=0):
        with (patch.object(cli, "POLICY", self.root.parent / "policy"), patch.object(sys, "argv", ["pack", *args]),
              patch("os.umask"), redirect_stdout(io.StringIO()) as out, redirect_stderr(io.StringIO()) as err):
            self.assertEqual(cli.main(), status, err.getvalue())
        text = out.getvalue() + err.getvalue()
        self.assertNotIn("must not appear", text)
        return text

    def test_both_commands_preserve_latest_alert_and_keep_the_new_result_accessible(self):
        before = tree(self.old)
        pointer = (self.root / "latest").stat()
        alert = self.cli("report", status=1)
        self.assertIn("STOPPED · UNSEALED", alert)
        for command in ("demo", "pack"):
            with self.subTest(command=command):
                log = self.cli(command)
                self.assertEqual(self.cli("report", status=1), alert)
                self.assertTrue(os.path.samestat(pointer, (self.root / "latest").stat()))
                self.assertEqual(tree(self.old), before)
                self.assertIn("Default selection protected", log)
                latest_demo = self.root / (self.root / "last-demo").read_text().strip()
                self.assertEqual(log.splitlines()[-1], "python3 -m pack report --pack evidence/" + latest_demo.name)
                self.assertIn("SYNTHETIC · REPLAY", self.cli("report", "--pack", str(latest_demo)))
                self.assertEqual(self.cli("report", "--pack", str(self.old), status=1), alert)
                self.assertIn("unavailable", self.cli("report", "--pack", str(self.root / "missing"), status=2))

    def test_corruption_and_orphans_do_not_become_a_successful_default(self):
        pointer = self.root / "latest"
        for state in ("corrupt-manifest", "broken-pointer", "missing-pointer", "missing-directory"):
            with self.subTest(state=state):
                (self.old / "manifest.json").write_text("{}")
                if state == "broken-pointer":
                    pointer.write_text("must not appear\n")
                elif state == "missing-pointer":
                    pointer.unlink()
                elif state == "missing-directory":
                    pointer.write_text("f" * 16 + "\n")
                before = pointer.read_bytes() if pointer.exists() else None
                self.assertIn("Default selection protected", self.cli("pack"))
                self.assertEqual(pointer.read_bytes() if pointer.exists() else None, before)
                self.cli("report", status=2)

    def test_new_checkout_updates_only_a_verified_synthetic_selection(self):
        shutil.rmtree(self.root)
        self.cli("pack")
        first = publish.latest(self.root)
        self.assertEqual(replay.verify(first)["source"], "synthetic")
        self.cli("pack")
        second = publish.latest(self.root)
        self.assertNotEqual(first, second)
        self.assertEqual(second.name, (self.root / "last-demo").read_text().strip())
        self.assertEqual(replay.verify(first)["source"], "synthetic")
        # A present seal alone is insufficient. Editing a disposable file must protect it.
        (second / "sink.jsonl").write_bytes(b"{}\n")
        self.assertIn("Default selection protected", self.cli("pack"))
        self.assertEqual(publish.latest(self.root), second)
        self.assertIn("SHA-256 mismatch", self.cli("report", status=2))

    def test_verified_live_and_failed_verification_both_remain_selected(self):
        with tempfile.TemporaryDirectory() as tmp:
            fresh = generate(Path(tmp))
            directory = self.root / fresh.name
            directory.mkdir()
            for outcome in ("live", "failure"):
                with self.subTest(outcome=outcome), patch.object(replay, "verify") as verify:
                    if outcome == "live":
                        verify.return_value = {"source": "live"}
                    else:
                        verify.side_effect = FenceError("must not appear")
                    publish.select_rehearsal(directory)
                    self.assertEqual(publish.latest(self.root), self.old)
                    verify.assert_called_once_with(self.old)

    def test_do_not_follow_secondary_pointer_links_or_clobber_bad_metadata(self):
        path = self.root / "last-demo"
        target = self.root.parent / "external"
        target.write_text("must not appear\n")
        for link in (True, False):
            with self.subTest(link=link):
                if link:
                    path.symlink_to(target)
                else:
                    path.write_text("must not appear\n")
                self.cli("pack", status=2)
                self.assertEqual(publish.latest(self.root), self.old)
                self.assertEqual(path.read_text(), "must not appear\n")
                path.unlink()
                self.assertEqual(target.read_text(), "must not appear\n")
