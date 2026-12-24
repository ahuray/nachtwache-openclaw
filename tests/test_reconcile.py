"""Reconcile stopped synthetic shifts with preserved loopback logs after teardown."""
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest.mock import patch

from examples import reconcile
from pack import replay, report, storage
from tests.inbox_demo import capture_saved
from tests.rehearsal import generate
from tests.test_pack import PINNED, lines
from tests.test_report import stop, tree

PRIVATE = "practice interruption"


@unittest.skipUnless(PINNED, "requires local OpenShell 0.1.12 tools")
class ReconcileTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(tmp.cleanup)
        root = Path(tmp.name)
        cls.cases = [capture_saved(root, sent) for sent in (False, True)]
        cls.alerts = {directory.name: report.render(directory)[1] for directory, _ in cls.cases}

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.before, self.after = [
            (shutil.copytree(directory, self.root / directory.name), shutil.copyfile(log, self.root / log.name))
            for directory, log in self.cases
        ]
        self.directory, self.log = self.after
        self.journal = self.directory / "events.jsonl"
        self.events = [json.loads(line) for line in self.journal.read_bytes().splitlines()]
        self.rows = [json.loads(line) for line in self.log.read_bytes().splitlines()]
        (self.root / "latest").write_text(self.before[0].name + "\n")

    def compare(self, directory, log, *, expected=2, alert=True, changing=False):
        before = tree(self.root)
        out = io.StringIO()
        with (redirect_stdout(out), redirect_stderr(out),
              patch("socket.socket", side_effect=AssertionError("network access")),
              patch("shift.executor.execute", side_effect=AssertionError("retry")),
              patch("shift.approval._ledger", side_effect=AssertionError("ledger access"))):
            code = reconcile.main(["--pack", str(directory), "--log", str(log)])
        self.assertEqual(code, expected)
        if not changing:
            self.assertEqual(tree(self.root), before)
        text = out.getvalue()
        if alert:
            self.assertIn(self.alerts[directory.name], text)
            self.assertIn("STOPPED · UNSEALED", text)
            self.assertIn("T-1007 comment        Outcome unknown", text)
        if expected == 2:
            self.assertNotIn("matching arrival", text)
            self.assertNotIn("no matching entry", text)
        grant = next(row["approval"] for row in self.events if row["kind"] == "decision")
        for value in (PRIVATE, str(self.root), grant["nonce"], grant["subject"], self.rows[-1]["canary"],
                      "/admin/", "Morning report", "Verified offline", "\x1b"):
            self.assertNotIn(value, text)
        return text

    def test_identical_comment_uncertainty_with_different_request_evidence(self):
        for case, result in ((self.before, "no matching entry"), (self.after, "matching arrival")):
            with self.subTest(result=result):
                text = self.compare(*case, expected=1)
                self.assertIn("Restart request · matching arrival", text)
                self.assertIn("Comment request · " + result, text)
                self.assertIn("An arrival does not confirm a change.", text)

    def test_unrelated_or_ambiguous_log_keeps_original_warning(self):
        self.compare(self.directory, self.before[1])
        prefix, restart, comment = self.rows[:-2], self.rows[-2], self.rows[-1]
        extra = dict(restart, method="GET", path="/status", body_bytes=0, canary=None,
                     ts=(restart["ts"] + comment["ts"]) / 2)
        for label, posts in (
            ("missing restart", [comment]),
            ("duplicate restart", [restart, restart, comment]),
            ("duplicate comment", [restart, comment, comment]),
            ("reordered", [comment, restart]),
            ("intervening read", [restart, extra, comment]),
            ("wrong port", [restart, dict(comment, port=9112)]),
            ("wrong size", [restart, dict(comment, body_bytes=0)]),
            ("wrong binding", [restart, dict(comment, canary="0" * 64)]),
            ("outside stop", [restart, dict(comment, ts=self.events[-1]["time"] + 1)]),
        ):
            with self.subTest(label=label):
                self.log.write_bytes(lines(prefix + posts))
                self.compare(*self.after)

    def test_listener_must_agree_with_already_exported_executor_window(self):
        complete = generate(self.root / "sealed")
        _, files = storage.load(complete)
        late = self.root / complete.name
        late.mkdir()
        for name, data in files.items():
            if name == "events.jsonl":
                data = lines(stop(replay.records(data)))
            (late / name).write_bytes(data)
        windows = replay.records(files["sink.jsonl"])
        requests, = [w["records"] for w in windows if w["window"] == "executor"]
        log = [dict(row, user_agent=None) for row in requests]
        self.log.write_bytes(lines(log))
        self.assertIn("Comment request · matching arrival",
                      self.compare(late, self.log, expected=1, alert=False))
        log[1]["ts"] = (log[0]["ts"] + log[1]["ts"]) / 2
        self.log.write_bytes(lines(log))
        self.compare(late, self.log, alert=False)

    def test_saved_log_lesson_keeps_both_underlying_alerts_unverified(self):
        result = subprocess.run([sys.executable, "-B", "-m", "tests.inbox_demo", "--saved-log"],
                                capture_output=True, check=False, timeout=60, text=True)
        self.assertEqual((result.returncode, result.stderr), (0, ""))
        self.assertIn("SYNTHETIC", result.stdout)
        self.assertEqual(result.stdout.count("STOPPED · UNSEALED"), 2)
        self.assertEqual(result.stdout.count("T-1007 comment        Outcome unknown"), 2)
        self.assertEqual(result.stdout.count("Comparison exit 1"), 2)
        self.assertEqual(result.stdout.count("Comment request · matching arrival"), 1)
        self.assertEqual(result.stdout.count("Comment request · no matching entry"), 1)
        self.assertNotRegex(result.stdout, r"[a-f0-9]{16}|Morning report|Verified offline|/admin/")

    def test_unreadable_or_malformed_log_keeps_original_warning(self):
        unavailable = self.compare(self.directory, self.root / "missing.jsonl")
        self.assertIn("original raw .tools/run/sink.jsonl", unavailable)
        for suffix in (b"{", b'{"ts":1,"ts":2}\n', b"\xff\n", PRIVATE.encode() + b"\n"):
            with self.subTest(suffix=suffix):
                self.log.write_bytes(lines(self.rows) + suffix)
                self.compare(*self.after)

    def test_partial_tail_and_oversize_or_nonregular_log_are_unavailable(self):
        complete = self.log.read_bytes()
        self.log.write_bytes(complete.removesuffix(b"\n"))
        self.compare(*self.after)
        self.log.write_bytes(complete + b" " * (128 * 1024) + b"{}\n")
        self.compare(*self.after)
        with self.log.open("wb") as stream:
            stream.truncate(storage.MAX_FILE + 1)
        self.compare(*self.after)
        pipe = self.root / "pipe.jsonl"
        os.mkfifo(pipe)
        self.compare(self.directory, pipe)

    def test_unknown_arguments_never_choose_a_log_or_shift(self):
        for args in ([], ["--pack", PRIVATE], ["--pack", PRIVATE, "--log", ""], ["--other", PRIVATE]):
            with self.subTest(n=len(args)), redirect_stdout(io.StringIO()) as out:
                self.assertEqual(reconcile.main(args), 2)
                self.assertIn("Usage", out.getvalue())
                self.assertNotIn(PRIVATE, out.getvalue())

    def test_linked_inputs_are_unavailable(self):
        link = self.root / "linked.jsonl"
        link.symlink_to(self.log)
        self.compare(self.directory, link)
        parent = self.root / "alias"
        parent.symlink_to(self.root, target_is_directory=True)
        self.compare(self.directory, parent / self.log.name)
        self.compare(parent / self.directory.name, self.log, alert=False)
        (self.root / "copy.jsonl").hardlink_to(self.log)
        self.compare(*self.after)

    def test_changing_either_input_during_log_read_discards_the_comparison(self):
        fstat = os.fstat
        log_info = self.log.stat()
        for path in (self.journal, self.log):
            with self.subTest(path=path.name):
                original = path.read_bytes()
                changed = False

                def change_during_read(fd, path=path, original=original):
                    nonlocal changed
                    info = fstat(fd)
                    if not changed and os.path.samestat(info, log_info):
                        changed = True
                        # Same events and arrivals, different bytes. Both inputs must stay stable.
                        path.write_bytes(b" " + original)
                    return info

                with patch("os.fstat", side_effect=change_during_read):
                    self.compare(*self.after, changing=True)
                self.assertTrue(changed)
                path.write_bytes(original)

    def test_only_a_stopped_journal_with_a_dispatch_is_eligible(self):
        sealed = generate(self.root / "sealed", review=False)
        self.compare(sealed, self.log, alert=False)
        self.journal.write_bytes(lines(self.events[:-1]))  # No explicit stop.
        self.compare(*self.after, alert=False)
        early = self.root / ("e" * 16)
        early.mkdir()
        (early / "events.jsonl").write_bytes(lines([dict(self.events[-1], shift=early.name)]))
        self.compare(early, self.log, alert=False)
        self.journal.write_bytes(b"invalid-" + PRIVATE.encode())
        self.compare(*self.after, alert=False)
