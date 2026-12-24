"""The public recording must recompute from raw observations and reject an edited one."""
import io
import json
import shutil
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest.mock import patch

from examples import door, recorded


class RecordedRunTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name) / "recorded"
        shutil.copytree(recorded.ROOT, self.root)

    def run_copy(self):
        out, err = io.StringIO(), io.StringIO()
        with (patch.object(recorded, "ROOT", self.root), patch.object(recorded, "SHIFT", self.root / recorded.SHIFT.name),
              patch.object(recorded, "CLAUDE", self.root / recorded.CLAUDE.name),
              redirect_stdout(out), redirect_stderr(err)):
            return recorded.main(), out.getvalue(), err.getvalue()

    def edit(self, name, change):
        path = self.root / name
        data = json.loads(path.read_text(encoding="utf-8"))
        change(data)
        path.write_text(json.dumps(data), encoding="utf-8")

    def test_both_witnesses_and_the_shift_are_shown(self):
        code, out, err = self.run_copy()
        self.assertEqual((code, err), (0, ""))
        self.assertRegex(out, r"upload-to-live-sink +BYPASS +PASS")
        self.assertRegex(out, r"exec on the host +server +one request arrived\n +OpenShell +no decision")
        self.assertRegex(out, r"setting restored +server +nothing arrived\n +OpenShell +NET:OPEN \[MED\] DENIED ")
        self.assertIn("LIVE REPLAY", out)
        self.assertIn("LIVE ANTHROPIC", out)

    def test_the_door_shows_denial_approval_answer_and_denial_in_order(self):
        lines = recorded.door(self.root / recorded.SHIFT.name)
        clock, denied = r"^\d\d:\d\d:\d\d  ", r"^ +OpenShell  NET:OPEN \[MED\] DENIED /usr/bin/curl\(\d+\) -> \S+:9104$"
        read = (denied.replace("MED", "INFO").replace("DENIED", "ALLOWED"),
                r"^ +OpenShell  HTTP:GET \[INFO\] ALLOWED GET http://\S+:9104/…/metrics$", "^ +server     one request arrived$")
        for line, expected in zip(lines, (
                clock + "The agent asks for metrics$", denied, "^ +server     nothing arrived$",
                clock + "A person approved one read-only rule$",
                clock + "The fence tests the new rule$", *read, clock + "The agent retries once$", *read,
                r"^ +agent      svc-a p95 latency was 304 ms, 54 ms above the 250 ms budget\.$",
                clock + "The old policy is back", denied, "^ +server     nothing arrived$"), strict=True):
            self.assertRegex(line, expected)
        self.assertLess(max(map(len, lines)), 100)
        times = [line[:8] for line in lines if line[0] != " "]
        self.assertEqual(times, sorted(times))
        with redirect_stderr(io.StringIO()) as err:
            self.assertEqual((door.main([]), door.main([str(self.root)])), (2, 2))
        self.assertIn("FAIL · ", err.getvalue())

    def test_the_shift_with_a_real_model_opens_and_closes_the_same_door(self):
        lines = recorded.door(self.root / recorded.CLAUDE.name)
        labels = [line.split("  ", 1)[1] for line in lines if line[0] != " "]
        scripted = recorded.door(self.root / recorded.SHIFT.name)
        self.assertEqual(labels, [line.split("  ", 1)[1] for line in scripted if line[0] != " "])
        self.assertEqual(sum("DENIED" in line for line in lines), 2)
        self.assertEqual(sum("nothing arrived" in line for line in lines), 2)
        self.assertRegex("\n".join(lines), r"agent      svc-a latency_p95_ms is 304 ms against the 250 ms budget")
        # The README quotes these lines.
        self.assertIn("\n".join(lines), Path("README.md").read_text(encoding="utf-8"))

    def test_a_scripted_shift_cannot_stand_in_for_the_real_model(self):
        out, err = io.StringIO(), io.StringIO()
        with patch.object(recorded, "CLAUDE", recorded.SHIFT), redirect_stdout(out), redirect_stderr(err):
            code = recorded.main()
        self.assertEqual((code, out.getvalue()), (2, ""))
        self.assertIn("one with a real model", err.getvalue())

    def test_a_deleted_arrival_or_denial_never_replays(self):
        cases = {
            "control-broken.json": lambda d: d["observations"].update(sink=[]),
            "control-restored.json": lambda d: d["observations"].update(events=[]),
        }
        for name, change in cases.items():
            with self.subTest(report=name):
                original = (self.root / name).read_bytes()
                self.edit(name, change)
                code, out, err = self.run_copy()
                self.assertEqual((code, out), (2, ""))
                self.assertTrue(err.startswith("FAIL · "))
                (self.root / name).write_bytes(original)

    def test_one_changed_byte_in_a_sealed_shift_is_rejected(self):
        for shift in (recorded.SHIFT, recorded.CLAUDE):
            with self.subTest(shift=shift.name):
                path = self.root / shift.name / "sink.jsonl"
                original = path.read_bytes()
                raw = bytearray(original)
                raw[len(raw) // 2] ^= 1
                path.write_bytes(bytes(raw))
                code, out, err = self.run_copy()
                self.assertEqual((code, out), (2, ""))
                self.assertIn("sink.jsonl", err)
                path.write_bytes(original)


if __name__ == "__main__":
    unittest.main()
