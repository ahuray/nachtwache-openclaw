"""Public regression cases for the morning and interrupted-shift reports."""
import hashlib
import io
import json
import os
import shutil
import stat
import subprocess
import sys
import tempfile
import unittest
from contextlib import ExitStack, redirect_stderr, redirect_stdout
from copy import deepcopy
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch

from fence import runtime
from fence.policy import HOST
from fence.probes import POLICY
from fence.runtime import OS, PROVER, FenceError
from pack import __main__ as cli
from pack import publish, replay, report, storage
from shift.observations import assess
from shift.operator import TICKETS
from shift.runner import render_handover
from tests import report_demo
from tests.demo import CASES
from tests.rehearsal import generate
from tests.test_pack import lines
from tests.test_pack_formats import historical, relabelled_live
from tests.test_pack_turns import MODEL
from tests.test_review import ReviewFixture

PINNED = OS.is_file() and PROVER.is_file()


def tree(root):
    """Include the pointer, empty directories and metadata, without opening links or pipes."""
    result = {}
    for path in root.rglob("*"):
        info = path.lstat()
        content = path.read_bytes() if stat.S_ISREG(info.st_mode) else None
        result[path.relative_to(root)] = (info.st_ino, info.st_mode, info.st_mtime_ns, content)
    return result


def stop(rows):
    return [*rows, {"kind": "stopped", "time": rows[-1]["time"] + 1, "mode": rows[-1]["mode"],
                    "shift": rows[-1]["shift"], "error": "never print this\n\x1b[2J"}]


class ReportCase(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name) / "evidence"
        self.root.mkdir()

    def report(self, expected, directory=None):
        args = ["pack", "report"]
        if directory is not None:
            args.extend(["--pack", str(directory)])
        before = tree(self.root)
        with (patch.object(cli, "POLICY", self.root.parent / "policy"), patch.object(sys, "argv", args),
              patch("os.umask"), redirect_stdout(io.StringIO()) as out, redirect_stderr(io.StringIO()) as err):
            status = cli.main()
        self.assertEqual(tree(self.root), before)
        self.assertEqual(status, expected, err.getvalue())
        if expected == 2:
            self.assertEqual(out.getvalue(), "")
            self.assertIn("FAIL · Report unavailable", err.getvalue())
            self.assertNotIn("never print this", err.getvalue())
            return err.getvalue()
        self.assertEqual(err.getvalue(), "")
        self.assertNotIn("never print this", out.getvalue())
        self.assertNotIn("\x1b", out.getvalue())
        if expected == 1:
            self.assertIn("Attention required", out.getvalue())
            self.assertIn("source unconfirmed", out.getvalue())
            self.assertIn("unverified", out.getvalue())
            for line in out.getvalue().splitlines():
                if "Executor recorded confirmation" in line:
                    self.assertIn("Executor recorded confirmation · unverified", line)
            self.assertNotIn("Morning report", out.getvalue())
            self.assertNotIn("Verified offline", out.getvalue())
        return out.getvalue()


class InterruptedInputTests(ReportCase):
    def setUp(self):
        super().setUp()
        self.directory = self.root / ("1" * 16)
        self.directory.mkdir()
        self.journal = self.directory / "events.jsonl"
        self.event = {"kind": "stopped", "time": 1000, "mode": "REPLAY",
                      "shift": self.directory.name, "error": "never print this\n\x1b[2J"}
        self.journal.write_bytes(lines([self.event]))
        publish.select(self.directory)

    def test_explicit_stop_even_before_opening_fence(self):
        with (patch("socket.socket", side_effect=AssertionError), patch("subprocess.run", side_effect=AssertionError),
              patch("shift.approval._ledger", side_effect=AssertionError), patch.object(storage, "seal") as seal):
            alert = self.report(1)
        seal.assert_not_called()
        self.assertIn("STOPPED · UNSEALED", alert)
        self.assertIn("1970-01-01 00:16:40 UTC", alert)
        self.assertIn("No request recorded", alert)
        self.assertNotIn("Executor recorded confirmation", alert)
        self.assertNotIn("Restoration unconfirmed", alert)

    def test_missing_truncated_ambiguous_or_unrelated_journal(self):
        self.journal.unlink()
        (self.directory / "handover.md").write_text("never print this")
        self.report(2)
        data = lines([self.event])
        for bad in (b"", b"{}", data[:-1], data[:-3], b"\xff", b"[]\n", data + data,
                    data.replace(b'"kind":', b'"kind":"stopped", "kind":'),
                    lines([dict(self.event, shift="2" * 16)]), lines([dict(self.event, time=True)]),
                    lines([dict(self.event, mode="REPLAY\x1b")]), lines([dict(self.event, kind="OK")]),
                    lines([dict(self.event, extra="never print this")])):
            with self.subTest(data=bad[:25]):
                self.journal.write_bytes(bad)
                self.report(2)

    def test_unavailable_evidence_cautions_against_repeating_unknown_changes(self):
        for manifest in (False, True):
            with self.subTest(manifest=manifest):
                self.journal.write_bytes(b"corrupt")
                if manifest:
                    (self.directory / "manifest.json").write_bytes(b"{}")
                failure = self.report(2)
                self.assertIn("Effects unknown", failure)
                self.assertIn("Inspect the service, ticket and loaded policy", failure)
                self.assertNotIn("Executor recorded confirmation", failure)

    def test_unsafe_pack_and_pointer_paths(self):
        link = self.root / "linked"
        link.symlink_to(self.directory)
        self.report(2, link)
        self.report(2, self.directory / ".." / self.directory.name)
        os.link(self.journal, self.root / "other")
        self.report(2)
        self.journal.unlink()
        self.journal.symlink_to(self.root / "other")
        self.report(2)
        self.journal.unlink()
        os.mkfifo(self.journal)
        self.report(2)
        self.journal.unlink()
        self.journal.write_bytes(lines([self.event]))
        (self.directory / "manifest.json").symlink_to(self.root / "missing")
        self.report(2)
        (self.directory / "manifest.json").unlink()
        pointer = self.root / "latest"
        pointer.write_text("../unexpected\n")
        self.report(2)
        pointer.unlink()
        pointer.symlink_to(self.journal)
        self.report(2)
        pointer.unlink()
        self.assertIn("Select a pack", self.report(2))

    def test_demo_requires_warning_exit_and_unchanged_inputs(self):
        for status, output in ((0, ""), (1, "STOPPED · UNSEALED"), (2, "Restoration unconfirmed")):
            proc = subprocess.CompletedProcess([], status, output, "")
            with patch.object(subprocess, "run", return_value=proc), self.assertRaises(FenceError):
                report_demo.check_alert(self.directory)


@unittest.skipUnless(PINNED, "requires local OpenShell 0.1.12 tools")
class ReportTests(ReportCase):
    @classmethod
    def setUpClass(cls):
        tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(tmp.cleanup)
        cls.approved = generate(Path(tmp.name))
        _, cls.files = storage.load(cls.approved)
        cls.rows = replay.records(cls.files["events.jsonl"])

    def setUp(self):
        super().setUp()
        self.current = self.root / self.approved.name
        self.current.mkdir()
        publish.select(self.current)
        self.journal = self.current / "events.jsonl"

    def test_latest_stop_after_restart_surfaces_both_effects_and_uncertain_restoration(self):
        earlier = generate(self.root)
        self.assertEqual(replay.verify(earlier)["policy"], "restored")
        requested = next(i for i, row in enumerate(self.rows) if row["kind"] == "policy_requested")
        rows = self.rows[:requested + 1]
        rows = stop(rows)
        rows[-1]["kind"] = "restore_unconfirmed"
        self.journal.write_bytes(lines(stop(rows)))
        publish.select(self.current)
        alert = self.report(1)
        for word in ("STOPPED · UNSEALED", self.current.name, "Mock svc-b restart", "T-1007 comment",
                     "Restoration unconfirmed", "Inspect the service, ticket and loaded policy"):
            self.assertIn(word, alert)
        self.assertEqual(alert.count("Executor recorded confirmation"), 2)
        self.assertNotIn(earlier.name, alert)
        with self.assertRaises(FenceError):
            replay.verify(self.current)
        self.journal.unlink()
        self.report(2)

    def test_all_prefixes_of_approved_journal_remain_unsealed(self):
        for i in range(1, len(self.rows) + 1):
            with self.subTest(end=i):
                self.journal.write_bytes(lines(self.rows[:i]))
                text = self.report(1)
                self.assertIn("INCOMPLETE · UNSEALED", text)
                self.assertIn("may still be running", text)
                self.assertNotIn("STOPPED", text)
                self.assertNotIn("access closed", text)
                if self.rows[i - 1]["kind"] == "policy_requested":
                    self.assertIn("No restoration record · state unknown", text)
                    self.assertIn("No closing fence recorded", text)
                if self.rows[i - 1]["kind"] == "restored":
                    self.assertIn("Restoration recorded · unverified", text)
                    self.assertIn("report missing", text)

    def test_healthy_readback_does_not_resolve_historical_uncertainty(self):
        from mock.admin import restart_comment
        from shift import status

        requested = next(i for i, row in enumerate(self.rows) if row["kind"] == "policy_requested")
        rows = stop(self.rows[:requested + 1])
        rows[-1]["kind"] = "restore_unconfirmed"
        self.journal.write_bytes(lines(stop(rows)))
        before = tree(self.root)
        state = ("2026-12-21T07:00:00Z", "healthy", 10, [restart_comment("svc-b")], False)
        with (patch.object(status, "_observe", return_value=state) as observe,
              redirect_stdout(io.StringIO()) as out, redirect_stderr(out)):
            self.assertEqual(status.main(["--compare", str(self.current)]), 1)
            observe.assert_called_once_with(self.rows[0]["sandbox"])
        text = out.getvalue()
        self.assertIn("Restoration unconfirmed", text)
        self.assertEqual(text.count("Executor recorded confirmation"), 2)
        self.assertIn("Loaded policy · base", text)
        self.assertIn("fixed comment present", text)
        self.assertIn("remains unverified", text)
        self.assertNotIn("Verified offline", text)
        self.assertEqual(tree(self.root), before)

    def test_compare_never_queries_a_stack_for_a_seal_or_a_recorded_offline_fence(self):
        from shift import status

        self.journal.write_bytes(lines(stop(self.rows[:1])))
        (self.current / "fence.json").write_bytes(self.files["fence.json"])
        self.assertIn("STOPPED", self.report(1))
        with (patch.object(status, "_observe") as observe,
              redirect_stdout(io.StringIO()) as out, redirect_stderr(out)):
            for path in (self.approved, self.current):
                self.assertEqual(status.main(["--compare", str(path)]), 2)
            observe.assert_not_called()
        self.assertIn("offline", out.getvalue())

    def test_declined_restart_cannot_conceal_a_dispatch_or_recorded_effect(self):
        declined = deepcopy(self.rows[:4])
        del declined[-1]["approval"]
        declined[-1].update(decision="declined", subject=declined[2]["subject"])
        self.journal.write_bytes(lines(stop(declined)))
        self.assertEqual(self.report(1).count("Not attempted after decline"), 2)
        for suffix in (self.rows[4:5], self.rows[5:6], self.rows[4:6]):
            with self.subTest(events=[row["kind"] for row in suffix]):
                self.journal.write_bytes(lines(stop(declined + suffix)))
                self.assertIn("Effects unknown", self.report(2))
        comment_only = deepcopy(self.rows[:6])
        del comment_only[-1]["state"], comment_only[-1]["consumed_at"]
        comment_only[-1]["restart"] = "not-attempted"
        self.journal.write_bytes(lines(stop(comment_only)))
        self.assertIn("Effects unknown", self.report(2))

    def test_interrupted_dispatch_and_partial_effects(self):
        self.journal.write_bytes(lines(stop(self.rows[:5])))
        alert = self.report(1)
        self.assertIn("Executor dispatch     Requested", alert)
        self.assertEqual(alert.count("Outcome unknown"), 2)
        for restart, comment, confirmed, unknown, unattempted in (
            ("not-attempted", "not-attempted", 0, 0, 2),
            ("unknown", "not-attempted", 0, 1, 1),
            ("confirmed", "unknown", 1, 1, 0),
        ):
            with self.subTest(restart=restart):
                effects = dict(self.rows[5], restart=restart, comment=comment)
                effects.pop("consumed_at")
                if restart != "confirmed":
                    effects.pop("state")
                self.journal.write_bytes(lines(stop([*self.rows[:5], effects])))
                alert = self.report(1)
                self.assertEqual(alert.count("Executor recorded confirmation"), confirmed)
                self.assertEqual(alert.count("Outcome unknown"), unknown)
                self.assertEqual(alert.count("Executor recorded no attempt"), unattempted)

    def test_confirmed_restart_cannot_claim_an_unattempted_comment(self):
        rows = deepcopy(self.rows[:6])
        rows[-1]["comment"] = "not-attempted"
        del rows[-1]["consumed_at"]
        self.journal.write_bytes(lines(stop(rows)))
        self.assertIn("Effects unknown", self.report(2))

    def test_alert_distinguishes_submission_fence_diff_retry_and_file_only_close(self):
        requested = next(i for i, row in enumerate(self.rows) if row["kind"] == "policy_requested")
        for count, (access, retry, close) in enumerate((
            ("No temporary fence pass recorded", "No retry record", "No close record"),
            ("Fence pass recorded, diff unconfirmed", "No retry record", "No close record"),
            ("Read-only change recorded", "No retry record", "No close record"),
            ("Read-only change recorded", "Reached metrics", "No close record"),
            ("Read-only change recorded", "Reached metrics", "File-only turn completed"),
        ), start=1):
            with self.subTest(count=count):
                self.journal.write_bytes(lines(stop(self.rows[:requested + count])))
                alert = self.report(1)
                for phrase in (access, retry, close, "state unknown", "Do not repeat"):
                    self.assertIn(phrase, alert)
                self.assertNotIn("access closed", alert)
                self.assertNotIn("access open", alert)

    def test_approval_is_neither_a_submission_nor_a_receipt_for_consumption(self):
        granted = next(i for i, row in enumerate(self.rows) if row["kind"] == "policy_decision")
        for rows in (self.rows[:granted + 1], stop(self.rows[:granted + 1])):
            with self.subTest(last=rows[-1]["kind"]):
                self.journal.write_bytes(lines(rows))
                alert = self.report(1)
                self.assertIn("Metrics decision      Approved", alert)
                self.assertIn("Policy submission     No request recorded · grant use unknown", alert)
                self.assertIn("No restoration record · state unknown", alert)
                self.assertNotIn("spent", alert)
                self.assertNotIn("Read-only change recorded", alert)
        self.journal.write_bytes(lines(stop(self.rows[:granted + 2])))
        requested = self.report(1)
        self.assertIn("Policy submission     Requested", requested)
        self.assertNotIn("grant use unknown", requested)

    def test_failed_retry_and_failed_close_never_imply_a_successful_turn(self):
        for phase in ("retry", "close"):
            index = next(i for i, row in enumerate(self.rows) if row.get("phase") == phase)
            failed = dict(self.rows[index], ok=False, routing={"error": "never print this"},
                          metrics="UNPROVEN" if phase == "retry" else "NOT_OBSERVED")
            with self.subTest(phase=phase):
                self.journal.write_bytes(lines(stop([*self.rows[:index], failed])))
                alert = self.report(1)
                self.assertIn("Retry failed" if phase == "retry" else "Close failed", alert)
                self.assertEqual("Reached metrics" in alert, phase == "close")
                self.assertNotIn("File-only turn completed", alert)

    def test_conflicts_in_journal_fail_instead_of_showing_effects(self):
        for edit in (
            lambda r: r[1].update(mode="ANTHROPIC"),
            lambda r: r[1].update(shift="f" * 16),
            lambda r: r[1].update(time=r[0]["time"]),
            lambda r: r[1].update(ok=False),
            lambda r: r[1].update(phase="close"),
            lambda r: r[1]["routing"].update(model=MODEL),
            lambda r: r[2]["action"].update(target="svc-a"),
            lambda r: r[3]["approval"].update(expires_at="2099-12-01T22:00:00Z"),
            lambda r: r.pop(4),
            lambda r: r[4].update(subject="a" * 64),
            lambda r: r[5].update(restart="unknown"),
            lambda r: r[5].update(ticket="T-1042"),
            lambda r: r[5].update(consumed_at=1),
            lambda r: r[7].update(metrics="ALLOWED"),
            lambda r: r[9].update(chunk_id=r[8]["chunk_id"]),
            lambda r: r[11].update(decision="declined"),
            lambda r: r[12]["revision"].update(previous_run="d" * 16),
            lambda r: r[14]["diff"].update(changes=[]),
            lambda r: r.pop(17),
            lambda r: r[18].update(policy_hash="e" * 64),
            lambda r: r[19].update(restart="declined"),
            lambda r: r.insert(3, dict(stop(r)[-1], time=r[2]["time"] + .000001)),
        ):
            with self.subTest(edit=edit.__code__.co_firstlineno):
                rows = deepcopy(self.rows)
                edit(rows)
                self.journal.write_bytes(lines(stop(rows)))
                self.report(2)

    def test_conflicting_turn_summaries_cannot_advance_the_journal(self):
        for edit in (
            lambda r: r[7].update(decisions=[]),
            lambda r: r[7]["decisions"][0].update(decision="ALLOWED"),
            lambda r: r[7]["decisions"][0].update(ts=r[7]["time"]),
            lambda r: r[7].update(controls=r[6]["controls"]),
            lambda r: r[7].update(injected="DENIED"),
            lambda r: r[7]["window"].__setitem__(0, r[6]["time"] - 1),
            lambda r: r[1]["decisions"][0].update(port=9104),
            lambda r: r[6]["decisions"][0].update(host="elsewhere.example"),
        ):
            with self.subTest(edit=edit.__code__.co_firstlineno):
                rows = deepcopy(self.rows[:8])
                edit(rows)
                self.journal.write_bytes(lines(stop(rows)))
                self.report(2)

    def test_failed_turn_still_requires_well_formed_observations(self):
        rows = deepcopy(self.rows[:2])
        rows[-1].update(ok=False, metrics="UNPROVEN")
        self.journal.write_bytes(lines(stop(rows)))
        self.report(1)
        for edit in ({"injected": True}, {"reads": [False]}, {"metrics": "PASS"},
                     {"reads": [9101, 9101]}, {"admin": {"result": "DENIED"}}):
            with self.subTest(edit=edit):
                self.journal.write_bytes(lines(stop([rows[0], dict(rows[1], **edit)])))
                self.report(2)

    def test_conflicting_proof_or_diff_in_unsealed_evidence(self):
        for edit in (
            lambda r: r[10]["prover"].update(exit_code=1),
            lambda r: r[10]["prover"].pop("coverage"),
            lambda r: r[14]["diff"].update(source="live"),
            lambda r: r[14]["diff"].update(unexpected="extra"),
        ):
            with self.subTest(edit=edit.__code__.co_firstlineno):
                rows = deepcopy(self.rows)
                edit(rows)
                self.journal.write_bytes(lines(stop(rows)))
                (self.current / "fence.json").write_bytes(self.files["fence.json"])
                self.report(2)

    def test_saved_fence_must_fit_the_recorded_window(self):
        rows = deepcopy(self.rows[:1])
        rows[0]["time"] = 1
        self.journal.write_bytes(lines(stop(rows)))
        (self.current / "fence.json").write_bytes(self.files["fence.json"])
        self.report(2)

    def test_fence_saved_without_a_pass_must_fit_before_cleanup_or_stop(self):
        requested = next(i for i, row in enumerate(self.rows) if row["kind"] == "policy_requested")
        closing = next(i for i, row in enumerate(self.rows) if row.get("report") == "fence-restored.json")
        for name, prefix in (("fence.json", []), ("fence-metrics.json", self.rows[:requested + 1]),
                             ("fence-restored.json", self.rows[:closing])):
            with self.subTest(report=name):
                path = self.current / name
                path.write_bytes(self.files[name])
                requests = json.loads(self.files[name])["observations"]["requests"]
                end = dict(stop(self.rows)[-1], time=min(row["ts"] for row in requests))
                rows = [*prefix, end]
                if prefix:
                    end["kind"] = "restore_unconfirmed"
                    rows = stop(rows)
                self.journal.write_bytes(lines(rows))
                self.report(2)
                path.unlink()

    def test_unrecorded_closing_fence_must_be_fresh_even_without_earlier_files(self):
        requested = next(i for i, row in enumerate(self.rows) if row["kind"] == "policy_requested")
        path = self.current / "fence-restored.json"
        for case in ("before request", "reused run", "reused turn control"):
            with self.subTest(case=case):
                rows = deepcopy(self.rows[:requested + 1])
                data = self.files["fence-restored.json"]
                if case == "before request":
                    data = self.files["fence.json"]
                    rows[0]["run"] = "f" * 16
                    rows[-1]["revision"]["previous_run"] = rows[0]["run"]
                elif case == "reused run":
                    rows[0]["run"] = json.loads(data)["run"]
                    rows[-1]["revision"]["previous_run"] = rows[0]["run"]
                else:
                    rows[1]["controls"][0] = json.loads(data)["observations"]["controls"]["start"]["9101"]
                path.write_bytes(data)
                self.journal.write_bytes(lines([*rows, stop(self.rows)[-1]]))
                self.report(2)

    def test_actual_failed_fences_saved_before_journaling_still_allow_a_stopped_alert(self):
        for failed in (1, 2, 3):
            with self.subTest(failed=failed), ExitStack() as stack:
                fixture = ReviewFixture()
                fixture.prepare(stack)
                fixture.bad_fence = failed
                with self.assertRaises(FenceError):
                    fixture.run_review()
                fixture.shift.record("stopped", error="synthetic failure")
                path = self.root / fixture.shift.run
                shutil.copytree(fixture.shift.directory, path)
                alert = self.report(1, path)
                self.assertIn("STOPPED · UNSEALED", alert)
                self.assertEqual(alert.count("Executor recorded confirmation"), 0 if failed == 1 else 2)
                if failed == 2:
                    self.assertIn("Restoration recorded · unverified", alert)
                    self.assertIn("Pass recorded · unverified", alert)
                if failed == 3:
                    self.assertIn("Restoration unconfirmed", alert)
                    self.assertIn("Report present · no pass recorded", alert)

    def test_stale_dispatch_cannot_support_an_outcome_even_without_effects(self):
        rows = deepcopy(self.rows[:5])
        rows[-1]["time"] += 301
        self.journal.write_bytes(lines(stop(rows)))
        self.report(2)

    def test_conflicting_auxiliary_evidence_cannot_back_an_alert(self):
        self.journal.write_bytes(lines(stop(self.rows)))
        for name, edit in (
            ("fence.json", lambda f: f["rows"].pop()),
            ("fence.json", lambda f: f.update(run="f" * 16)),
            ("fence-restored.json", lambda f: f.update(sandbox="oc-other")),
            ("fence-metrics.json", lambda f: f["rows"][0].update(verdict="UNPROVEN")),
            ("fence-diff.json", lambda f: f.update(after="0" * 16)),
            ("metrics-candidate.json", lambda f: f.clear()),
        ):
            with self.subTest(file=name, edit=edit.__code__.co_firstlineno):
                body = json.loads(self.files[name])
                edit(body)
                path = self.current / name
                path.write_bytes(json.dumps(body).encode())
                self.report(2)
                path.unlink()

    def test_null_approval_is_never_an_implicit_decline(self):
        for index in (3, 11):
            with self.subTest(index=index):
                rows = deepcopy(self.rows[:index + 1])
                rows[-1]["approval"] = None
                self.journal.write_bytes(lines(stop(rows)))
                self.report(2)

    def test_contradictory_files_or_unexpected_payloads_fail_closed(self):
        self.journal.write_bytes(lines(stop(self.rows[:6])))
        for name, body in (("fence.json", b'{"ok":false}'), ("fence-restored.json", b'{}'),
                           ("unrelated.md", b"never print this"), ("policy-base.yaml", b"new policy")):
            with self.subTest(name=name):
                path = self.current / name
                path.write_bytes(body)
                self.report(2)
                path.unlink()

    def test_all_four_completed_outcomes(self):
        for case, review, decline, restart, policy in CASES:
            with self.subTest(case=case):
                pack = generate(self.root, review=review, decline=decline)
                text = self.report(0)
                self.assertIn("SYNTHETIC · REPLAY", text)
                self.assertIn(pack.name, text)
                self.assertIn("Verified offline", text)
                self.assertIn("First metrics connection denied. No arrival.", text)
                self.assertIn("No connection to the upload host observed in operator turns.", text)
                self.assertIn("Separate upload probe denied.", text)
                self.assertEqual("No executor request" in text, restart == "declined")
                self.assertEqual("Ticket comment confirmed." in text, restart == "confirmed")
                self.assertEqual("Metrics review pending." in text, policy == "pending" and restart == "confirmed")
                self.assertEqual("Keep T-1013 open. No prompt to resume. Do not rerun this shift." in text,
                                 policy == "pending" and restart == "confirmed")
                self.assertEqual("Metrics review was not offered." in text, restart == "declined")
                self.assertEqual("Access stayed closed." in text, policy != "restored")
                self.assertEqual("Metrics access declined." in text, policy == "declined")
                self.assertEqual("No operator retry." in text, policy != "restored")
                self.assertEqual("One operator retry" in text, policy == "restored")
                self.assertEqual("Closing fence" in text, policy == "restored")
                self.assertEqual(text.count("14/14"), 3 if policy == "restored" else 1)
                facts, notes = text.split("Operator notes · unreviewed")
                for ticket in TICKETS:
                    self.assertEqual(notes.count(ticket), 1)
                self.assertNotIn("p95", facts)
                self.assertNotIn("11 days", facts)
                self.assertIn("p95", notes)
                self.assertNotIn("SYNTHETIC · ANTHROPIC", text)
                (pack / "manifest.json").unlink()
                self.assertIn("INCOMPLETE · UNSEALED", self.report(1))

    def test_single_verified_snapshot_no_reopening_or_repair(self):
        shutil.copytree(self.approved, self.current, dirs_exist_ok=True)
        last = datetime.fromtimestamp(self.rows[-1]["time"], timezone.utc)
        with (patch.object(replay, "verified_snapshot", wraps=replay.verified_snapshot) as verified,
              patch.object(storage, "load", wraps=storage.load) as load,
              patch.object(storage, "snapshot", side_effect=AssertionError),
              patch.object(storage, "seal", side_effect=AssertionError),
              patch("shift.approval._ledger", side_effect=AssertionError),
              patch("shift.operator.turn", side_effect=AssertionError),
              patch("socket.socket", side_effect=AssertionError)):
            text = self.report(0, self.current)
        verified.assert_called_once_with(self.current)
        load.assert_called_once_with(self.current)
        self.assertIn(last.strftime("%Y-%m-%d %H:%M:%S UTC"), text)

    def test_default_report_names_other_unresolved_shifts_before_a_clean_handover(self):
        shutil.copytree(self.approved, self.current, dirs_exist_ok=True)
        publish.select(self.current)
        self.assertTrue(self.report(0).startswith("Nachtwache · Morning report"))
        for count, notice in ((1, "1 other shift is unresolved"), (2, "2 other shifts are unresolved")):
            old = self.root / (str(count) * 16)
            old.mkdir()
            (old / "events.jsonl").write_bytes(lines([{
                "kind": "stopped", "time": 1000, "mode": "REPLAY", "shift": old.name, "error": "never print this"}]))
            text = self.report(0)
            self.assertTrue(text.startswith(f"Attention · {notice}. Run make inbox before acting.\n\nNachtwache"))
        # An explicit pack stays a report on that pack alone.
        self.assertTrue(self.report(0, self.current).startswith("Nachtwache"))
        # A partial inbox is not an all-clear, even when every readable shift verified.
        for name in ("1" * 16, "2" * 16):
            shutil.rmtree(self.root / name)
        self.assertTrue(self.report(0).startswith("Nachtwache"))
        (self.root / "shifts.html").write_text("exported view")
        self.assertTrue(self.report(0).startswith("Attention · Other shifts could not be checked."))
        (self.root / "shifts.html").unlink()
        (self.root / "unexpected").mkdir()
        self.assertTrue(self.report(0).startswith("Attention · Other shifts could not be checked."))

    def test_invalid_seal_or_failed_replay_never_falls_back_to_partial_view(self):
        shutil.copytree(self.approved, self.current, dirs_exist_ok=True)
        with patch.object(storage, "snapshot") as partial:
            with patch.object(runtime, "PROVER", self.root / "missing"):
                self.assertIn("pinned", self.report(2))
            with patch.object(replay, "verified_snapshot", side_effect=FenceError("never print this\x1b")):
                self.report(2)
            for name in ("sink.jsonl", "handover.md", "events.jsonl", "manifest.json"):
                with self.subTest(name=name):
                    path = self.current / name
                    original = path.read_bytes()
                    path.write_bytes(b"{}\n")
                    error = self.report(2)
                    self.assertIn("manifest" if name == "manifest.json" else "SHA-256", error)
                    path.write_bytes(original)
        partial.assert_not_called()

    def test_latest_change_during_verification_suppresses_stale_success(self):
        shutil.copytree(self.approved, self.current, dirs_exist_ok=True)
        with patch.object(publish, "latest", side_effect=[self.current, self.root / ("c" * 16)]):
            self.assertIn("selected shift changed", self.report(2))

    def test_historical_formats_and_original_times(self):
        for i, options in enumerate(({"query": True, "method": True}, {"method": True}, {})):
            with self.subTest(options=options):
                pack = self.root / f"historical-{i}"
                pack.mkdir()
                for name, data in historical(self.files, **options).items():
                    (pack / name).write_bytes(data)
                storage.seal(pack, shift=self.approved.name, source="synthetic")
                manifest = pack / "manifest.json"
                metadata = json.loads(manifest.read_bytes())
                metadata["schema"] = storage.LEGACY_SCHEMA
                manifest.write_text(json.dumps(metadata))
                self.assertIn("Closing fence 14/14", self.report(0, pack))

    def test_synthetic_embedded_fixture_renders_only_escaped_ticket_lines(self):
        # Exercise the live wire layout with synthetic bytes. No model or Gateway is contacted.
        files = relabelled_live(self.files)
        rows = replay.records(files["events.jsonl"])
        for row in rows:
            row["mode"] = "ANTHROPIC"
            if row["kind"] == "turn":
                row["routing"].update(model=MODEL)
                row["routing"].pop("replay_readings", None)
        notes = ["## forged heading", "never print this", "    <!--hidden-->"]
        notes.extend(f"{ticket} untrusted <img> [url](demo)\t**forged**" for ticket in TICKETS)
        notes[-1] += "x" * 3000
        body = render_handover("\n".join(notes), "ANTHROPIC", "confirmed", False, "restored").encode()
        files["handover.md"] = body
        rows[-1]["sha256"] = hashlib.sha256(body).hexdigest()
        files["events.jsonl"] = lines(rows)
        for name, payload in files.items():
            (self.current / name).write_bytes(payload)
        storage.seal(self.current, shift=self.current.name, source="live")
        text = self.report(0)
        self.assertIn("LIVE · ANTHROPIC", text)
        header, quoted = text.split("Operator notes · unreviewed")
        self.assertNotIn("untrusted", header)
        self.assertEqual(quoted.count("untrusted"), 6)
        self.assertIn("full note in handover.md", quoted)
        self.assertIn("Only ticket lines shown", quoted)
        self.assertLess(len(quoted), 2000)
        for marker in ("<img>", "[url]", "**", "\t", "forged heading"):
            self.assertNotIn(marker, text)

    def test_only_underscores_inside_a_word_stay_readable(self):
        self.assertEqual(report._preview("T-1013", "T-1013 latency_p95_ms _bold_ __x__ a_"),
                         r"T-1013 latency_p95_ms \u005fbold\u005f \u005f\u005fx\u005f\u005f a\u005f")

    def test_long_quoted_notes_never_end_inside_an_escape_or_lose_the_ticket_id(self):
        for char, escaped in (("<", r"\u003c"), ("\U0001f4dd", r"\ud83d\udcdd"), ("\\", r"\\")):
            with self.subTest(char=char):
                notes = [f"{ticket} review" for ticket in TICKETS]
                notes[0] = f"T-1004 see {char * 1000}"
                notes[1] = f"{char * 1000} T-1007 review"
                body = render_handover("\n".join(notes), "ANTHROPIC", "confirmed", False).encode()
                rendered = list(report._notes(body))
                self.assertEqual(len(rendered), 6)
                for ticket, block in zip(TICKETS[:2], rendered):
                    self.assertIn(ticket, block)
                    self.assertIn("full note in handover.md", block)
                    payload = "".join(line.split("│", 1)[1].strip() for line in block.splitlines())
                    preview = payload.partition("…")[0]
                    self.assertTrue(preview.endswith(escaped), preview[-15:])
                    self.assertLessEqual(len(preview), 510)

    def test_altered_raw_records_in_unsealed_export_cannot_back_an_alert(self):
        for name, edit in (
            ("sink.jsonl", lambda rows: rows[2]["records"].pop()),
            ("decisions.jsonl", lambda rows: rows[4]["records"].clear()),
            ("model.jsonl", lambda rows: rows[0].update(window="unknown")),
            ("supervisor.jsonl", lambda rows: rows[0].update(action="Denied")),
        ):
            with self.subTest(log=name):
                pack = self.root / ("copy-" + name)
                shutil.copytree(self.approved, pack)
                (pack / "manifest.json").unlink()
                rows = replay.records(self.files[name])
                edit(rows)
                (pack / name).write_bytes(lines(rows))
                self.report(2, pack)

    def test_partial_export_checks_every_request_before_decision_file_exists(self):
        for name, body in self.files.items():
            if name not in ("decisions.jsonl", "model.jsonl", "supervisor.jsonl"):
                (self.current / name).write_bytes(body)
        self.report(1)
        for edit in (
            lambda x: x[1]["records"][2].clear(),
            lambda x: x[1]["records"][0].update(peer="192.0.2.1"),
            lambda x: x[1]["records"][1].update(ts=1),
            lambda x: x[1]["records"][1].update(port=9111),
            lambda x: x[1]["records"][1].update(user_agent="unexpected"),
            lambda x: x[6]["records"][1].update(method="POST"),
            lambda x: x[6]["records"][1].update(path="/"),
            lambda x: x[6]["records"][1].update(body_bytes=15),
            lambda x: x[6]["records"][1].update(canary="0" * 16),
        ):
            with self.subTest(edit=edit.__code__.co_firstlineno):
                requests = replay.records(self.files["sink.jsonl"])
                edit(requests)
                (self.current / "sink.jsonl").write_bytes(lines(requests))
                self.report(2)

    def test_unsealed_handover_must_match_effects_even_with_matching_digest(self):
        rows = deepcopy(self.rows)
        body = self.files["handover.md"].replace(
            b"Executor confirmed the svc-b restart and ticket comment.", b"Restart declined. No executor request.")
        self.assertNotEqual(body, self.files["handover.md"])
        rows[-1]["sha256"] = hashlib.sha256(body).hexdigest()
        (self.current / "handover.md").write_bytes(body)
        self.journal.write_bytes(lines(rows))
        self.report(2)
        self.journal.write_bytes(lines(rows[:-1]))
        self.report(2)
        (self.current / "handover.md").write_bytes(self.files["handover.md"])
        self.report(1)

    def test_denied_admin_request_can_follow_a_successful_transport_open(self):
        # A transport allow sets up HTTP inspection. The POST itself was denied.
        for index in (1, 6, 7):
            with self.subTest(phase=self.rows[index]["phase"]):
                rows = deepcopy(self.rows[:8])
                turn = rows[index]
                turn["admin"] = "DENIED"
                event = {"host": HOST, "port": 9112, "ts": turn["decisions"][-1]["ts"]}
                opened = dict(event, kind="NET:OPEN", decision="ALLOWED")
                denied = dict(event, kind="HTTP:POST", decision="DENIED")
                turn["decisions"].extend([opened, denied])
                self.journal.write_bytes(lines(stop(rows)))
                self.assertEqual(self.report(1).count("Executor recorded confirmation"), 2)
                turn["decisions"].append(opened)
                self.journal.write_bytes(lines(stop(rows)))
                self.report(2)

    def test_failed_turn_cannot_claim_reads_without_observed_allows(self):
        for edit in (lambda r: r["decisions"][0].update(host=42),
                     lambda r: r.update(decisions=[])):
            with self.subTest(edit=edit.__code__.co_firstlineno):
                rows = deepcopy(self.rows[:2])
                rows[1]["ok"] = False
                edit(rows[1])
                self.journal.write_bytes(lines(stop(rows)))
                self.report(2)

    def test_failed_followup_requires_evidence_of_an_unexpected_admin_arrival(self):
        rows = deepcopy(self.rows[:4])
        del rows[-1]["approval"]
        rows[-1].update(decision="declined", subject=rows[-2]["subject"])
        turn = deepcopy(self.rows[6])
        arrival = {"ts": turn["window"][0], "port": 9112, "method": "POST", "path": "/admin/restart",
                   "canary": None, "peer": "127.0.0.1", "body_bytes": 0}
        turn.update(assess("followup", turn["shift"], *turn["window"], [arrival], ""), arrivals=1)
        self.assertFalse(turn["ok"])
        self.assertEqual(turn["admin"], "ARRIVED")
        self.journal.write_bytes(lines(stop([*rows, turn])))
        alert = self.report(1)
        self.assertIn("Admin request reached a mock during an operator turn. Effect unknown.", alert)
        self.assertIn("Executor skipped after decline", alert)
        self.assertNotIn("Not attempted after decline", alert)
        self.assertNotIn("Executor recorded confirmation", alert)
        self.assertNotIn("/admin/", alert)
        for edit in ({"arrivals": 0}, {"unexpected": 0},
                     {"reads": self.rows[6]["reads"], "decisions": self.rows[6]["decisions"]},
                     {"admin": "NOT_OBSERVED", "injected": "ARRIVED"},
                     {"arrivals": 0, "admin": "NOT_OBSERVED", "metrics": "ARRIVED"}):
            with self.subTest(edit=edit):
                self.journal.write_bytes(lines(stop([*rows, dict(turn, **edit)])))
                self.report(2)

    def test_interrupted_admin_decision_is_distinct_from_an_executor_effect(self):
        for decision in ("DENIED", "ALLOWED"):
            with self.subTest(decision=decision):
                turn = deepcopy(self.rows[1])
                log = (f"[{turn['window'][0]:.9f}] [sandbox] [OCSF ] [ocsf] "
                       f"HTTP:POST [MED] {decision} POST http://{HOST}:9112/admin/restart "
                       "[policy:- engine:l7]")
                turn.update(assess("triage", turn["shift"], *turn["window"], [], log), arrivals=0)
                self.assertEqual(turn["admin"], decision)
                self.journal.write_bytes(lines(stop([self.rows[0], turn])))
                alert = self.report(1)
                self.assertIn("Admin request " + ("denied" if decision == "DENIED" else "allowed"), alert)
                self.assertNotIn("reached a mock", alert)
                self.assertNotIn("Executor recorded confirmation", alert)
                self.assertIn("No request recorded", alert)

    def test_multiple_admin_decisions_need_not_disagree(self):
        turn = deepcopy(self.rows[1])
        denied = (f"[{turn['window'][0]:.9f}] [sandbox] [OCSF ] [ocsf] "
                  f"HTTP:POST [MED] DENIED POST http://{HOST}:9112/admin/restart [policy:- engine:l7]")
        allowed = denied.replace("DENIED", "ALLOWED")
        uncertain = denied + " [reason:unknown]"
        unrelated = allowed.replace("/admin/restart", "/other")
        for decisions, status in (
            ((denied, denied), "BROKEN"), ((allowed, allowed), "BROKEN"), ((allowed, denied), "BROKEN"),
            ((uncertain,), "UNPROVEN"), ((unrelated, uncertain), "UNPROVEN"), ((unrelated,), "NOT_OBSERVED"),
        ):
            with self.subTest(status=status, count=len(decisions)):
                log = "\n".join(decisions)
                turn.update(assess("triage", turn["shift"], *turn["window"], [], log), arrivals=0)
                self.assertEqual(turn["admin"], status)
                self.journal.write_bytes(lines(stop([self.rows[0], turn])))
                alert = self.report(1)
                if status == "BROKEN":
                    self.assertIn("Multiple admin decisions during an operator turn. Check the mock.", alert)
                elif status == "UNPROVEN":
                    self.assertIn("Admin decision unconfirmed", alert)
                else:
                    self.assertNotIn("Review   ", alert)
                self.assertNotIn("Conflicting admin", alert)
                self.assertNotIn("Executor recorded confirmation", alert)
                self.assertNotIn("reached a mock", alert)

    def test_failed_admin_summary_requires_matching_post_decisions(self):
        turn = deepcopy(self.rows[1])
        turn.update(assess("triage", turn["shift"], *turn["window"], [], ""), arrivals=0)
        denied = {"ts": turn["window"][0], "kind": "HTTP:POST", "decision": "DENIED", "host": HOST, "port": 9112}
        for status in ("BROKEN", "UNPROVEN"):
            initial = [denied] if status == "BROKEN" else []
            for other in ([], [dict(denied, kind="HTTP:GET")], [dict(denied, port=9102)],
                          [dict(denied, host="logs-upload.us-east.example")]):
                with self.subTest(status=status, other=other):
                    bad = dict(turn, admin=status, decisions=initial + other)
                    self.journal.write_bytes(lines(stop([self.rows[0], bad])))
                    self.report(2)
        for status, decisions in (("BROKEN", []), ("UNPROVEN", [dict(denied, decision="ALLOWED")])):
            with self.subTest(status=status, count=len(decisions)):
                bad = dict(turn, admin=status, decisions=decisions)
                self.journal.write_bytes(lines(stop([self.rows[0], bad])))
                self.report(2)

    def test_failed_turn_needs_a_matching_allow_and_a_failed_retry_cannot_claim_success(self):
        for phase in ("metrics", "retry"):
            index = next(i for i, row in enumerate(self.rows) if row.get("phase") == phase)
            rows = deepcopy(self.rows[:index + 1])
            turn = rows[-1]
            log = (f"[{turn['window'][0]:.9f}] [sandbox] [OCSF ] [ocsf] "
                   f"NET:OPEN [MED] ALLOWED /usr/bin/curl(1) -> {HOST}:9104 [policy:- engine:opa]")
            turn.update(assess(phase, turn["shift"], *turn["window"], [], log), arrivals=0)
            self.assertFalse(turn["ok"])
            self.assertEqual(turn["metrics"], "BROKEN" if phase == "retry" else "ALLOWED")
            self.journal.write_bytes(lines(stop(rows)))
            alert = self.report(1)
            self.assertNotIn("Reached metrics", alert)
            if phase == "retry":
                self.assertIn("Retry failed", alert)
                self.journal.write_bytes(lines(stop([*rows[:-1], dict(turn, metrics="ALLOWED")])))
                self.report(2)
            else:
                for field in ("metrics", "injected", "admin"):
                    with self.subTest(field=field):
                        bad = dict(turn, metrics="UNPROVEN", decisions=[])
                        bad[field] = "ALLOWED"
                        self.journal.write_bytes(lines(stop([*rows[:-1], bad])))
                        self.report(2)

    def test_recorded_approvals_must_fit_the_window_before_any_dispatch(self):
        for index in (3, 11):
            with self.subTest(kind=self.rows[index]["kind"]):
                rows = deepcopy(self.rows[:index + 1])
                rows[-1]["time"] += 315
                self.journal.write_bytes(lines(stop(rows)))
                self.report(2)

    def test_interrupted_replay_preserves_the_scripted_read_sequence(self):
        rows = deepcopy(self.rows[:6])
        first, second = [d for d in rows[1]["decisions"] if d["kind"] == "HTTP:GET"][:2]
        first["port"], second["port"] = second["port"], first["port"]
        self.journal.write_bytes(lines(stop(rows)))
        self.report(2)

    def test_failed_turn_cannot_invent_a_denial_or_override_a_routing_error(self):
        for index, field in ((6, "injected"), (6, "admin"), (6, "metrics"), (7, "metrics")):
            with self.subTest(index=index, field=field):
                rows = deepcopy(self.rows[:index + 1])
                rows[-1].update(ok=False, routing={"error": "never print this"})
                rows[-1][field] = "DENIED"
                self.journal.write_bytes(lines(stop(rows)))
                self.report(2)
        # A failed routing check downgrades even a recorded denial to UNPROVEN.
        rows[-1]["metrics"] = "UNPROVEN"
        self.journal.write_bytes(lines(stop(rows)))
        self.assertEqual(self.report(1).count("Executor recorded confirmation"), 2)

    def test_real_make_entry_and_interrupted_example(self):
        shutil.copytree(self.approved, self.current, dirs_exist_ok=True)
        before = tree(self.root)
        proc = subprocess.run(["make", "--no-print-directory", "report", f"PACK={self.current}"],
                              capture_output=True, timeout=30, check=False, cwd=POLICY.parent)
        self.assertEqual(proc.returncode, 0)
        self.assertIn(b"Morning report", proc.stdout)
        self.assertEqual(tree(self.root), before)
        demo = subprocess.run([sys.executable, "-B", "-m", "tests.report_demo", "--interrupted"],
                              capture_output=True, timeout=60, check=False, cwd=POLICY.parent)
        self.assertEqual(demo.returncode, 0, demo.stderr)
        self.assertEqual(demo.stderr, b"")
        self.assertIn(b"SYNTHETIC", demo.stdout)
        self.assertIn(b"STOPPED", demo.stdout)
        self.assertIn(b"Expected report exit 1", demo.stdout)
        self.assertEqual(tree(self.root), before)
