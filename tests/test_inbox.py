"""Whole-checkout triage must preserve every unresolved result and the selected shift."""
import io
import json
import os
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from html import escape
from pathlib import Path
from unittest.mock import patch

from fence.runtime import OS, PROVER, FenceError
from pack import __main__ as cli
from pack import inbox, inbox_page, publish, replay, storage
from shift.observations import assess
from tests import inbox_demo
from tests.rehearsal import generate
from tests.test_pack import lines
from tests.test_report import stop, tree


class InboxTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name) / "evidence"
        self.root.mkdir()
        self.stopped = self.make_stop("1", 1000)
        publish.select(self.stopped)

    def make_stop(self, name, when):
        path = self.root / (name * 16)
        path.mkdir()
        (path / "events.jsonl").write_bytes(lines([{
            "kind": "stopped", "shift": path.name, "time": when, "mode": "REPLAY",
            "error": "<script>never print this</script>\n\x1b[2J"}]))
        return path

    def read(self, exit_status, *args, root=None, mutation=False):
        before = tree(self.root)
        options = ["--root", str(root)] if root is not None else []
        with (patch.object(cli, "POLICY", self.root.parent / "policy"),
              patch.object(sys, "argv", ["pack", "inbox", *options, *args]),
              patch("os.umask"), redirect_stdout(io.StringIO()) as out, redirect_stderr(io.StringIO()) as err):
            status = cli.main()
        if not mutation:
            self.assertEqual(tree(self.root), before)
        self.assertEqual(status, exit_status, err.getvalue())
        text = out.getvalue() + err.getvalue()
        self.assertNotIn("never print this", text)
        self.assertNotIn("\x1b", text)
        self.assertNotIn(str(self.root), text)
        return text

    def test_newest_event_first_even_when_pointer_and_file_times_disagree(self):
        newest = self.make_stop("b", 2000)
        os.utime(newest, (1, 1))
        with (patch("socket.socket", side_effect=AssertionError), patch("subprocess.run", side_effect=AssertionError),
              patch.object(storage, "seal", side_effect=AssertionError)):
            data = json.loads(self.read(1, "--json", root=self.root))
        self.assertEqual(data["schema"], "nachtwache.inbox.v1")
        self.assertEqual(data["selected"], self.stopped.name)
        self.assertEqual([r["shift"] for r in data["runs"]], [newest.name, self.stopped.name])
        self.assertEqual(data["runs"][0]["last_event"], "1970-01-01T00:33:20Z")
        for r in data["runs"]:
            self.assertEqual(r["status"], "stopped")
            self.assertEqual(r["source"], "unconfirmed")
            self.assertEqual((r["executor_restart"], r["executor_comment"]), ("unknown", "unknown"))
            self.assertEqual(r["policy"], "no-submission-recorded")
            self.assertEqual((r["executor_dispatch"], r["action"]), ("no-request-recorded", "review-stop"))
        self.assertIn("Do not repeat", self.read(1))

    def test_terminal_stop_without_dispatch_stays_unverified_with_its_own_action(self):
        for options in ((), ("--html",)):
            text = self.read(1, *options)
            self.assertIn("No executor dispatch recorded", text)
            self.assertIn("Review the stop", text)
            self.assertIn("Do not repeat", text)
            self.assertNotIn("not attempted", text.lower())
        _, details = inbox.scan(self.root)
        self.assertIn("No executor dispatch recorded", details[self.stopped.name])
        self.assertIn("Outcome unknown", details[self.stopped.name])

    @unittest.skipUnless(OS.is_file() and PROVER.is_file(), "requires local OpenShell 0.1.12 tools")
    def test_newer_no_dispatch_cannot_bury_possible_effects_or_a_running_shift(self):
        self.make_stop("b", 4102444800)
        path = generate(self.root)
        entries = replay.records(storage.load(path)[1]["events.jsonl"])
        for item in path.iterdir():
            if item.name not in {"events.jsonl", "fence.json"}:
                item.unlink()
        for kind, terminal, dispatch, restart in (
            ("effects", True, "requested", "confirmed"),
            ("execution_requested", True, "requested", "unknown"),
            ("decision", False, "unknown", "unknown"),
        ):
            with self.subTest(kind=kind):
                end = next(i for i, row in enumerate(entries) if row["kind"] == kind)
                journal = entries[:end + 1]
                (path / "events.jsonl").write_bytes(lines(stop(journal) if terminal else journal))
                rows = json.loads(self.read(1, "--json"))["runs"]
                self.assertEqual([r["action"] for r in rows], ["inspect-effects", "review-stop", "review-stop"])
                self.assertEqual((rows[0]["shift"], rows[0]["executor_dispatch"]), (path.name, dispatch))
                self.assertEqual(rows[0]["executor_restart"], restart)
                self.assertEqual(rows[1]["shift"], "b" * 16)
                self.assertEqual(rows[0]["status"], "stopped" if terminal else "incomplete")
                _, details = inbox.scan(self.root)
                self.assertNotIn("No executor dispatch recorded", details[path.name])

    def test_stray_regular_file_is_an_error_but_cannot_hide_a_stop(self):
        extra = self.root / "never print this"
        extra.write_text("never print this")
        for option in ((), ("--html",), ("--json",)):
            text = self.read(2, *option)
            self.assertIn("Partial inbox", text)
            self.assertIn(self.stopped.name, text)
            if not option or option[0] != "--json":
                self.assertIn("Do not repeat", text)
                self.assertIn("UNSEALED", text)
        data = json.loads(self.read(2, "--json"))
        self.assertEqual(data["exit_code"], 2)
        self.assertIn("Partial inbox", data["error"])
        self.assertEqual([r["status"] for r in data["runs"]], ["stopped"])
        extra.unlink()
        extra.symlink_to(self.stopped)
        self.assertEqual(json.loads(self.read(2, "--json"))["runs"], [])

    def test_changing_extra_file_invalidates_the_partial_view(self):
        extra = self.root / "never print this"
        extra.write_text("initial")
        original = storage.snapshot

        def mutate(path):
            data = original(path)
            extra.write_text("changed")
            return data

        with patch.object(storage, "snapshot", mutate):
            data = json.loads(self.read(2, "--json", mutation=True))
        self.assertEqual(extra.read_text(), "changed")
        self.assertEqual(data["runs"], [])
        self.assertIn("Inbox unavailable", data["error"])

    def test_html_is_printable_standalone_and_shows_full_unverified_detail(self):
        html = self.read(1, "--html")
        for required in ("<!doctype html>", "default-src 'none'", "@media print", "<details",
                         "STOPPED · UNSEALED", "source unconfirmed", "Outcome unknown", "T-1007", "T-1013"):
            self.assertIn(required, html)
        self.assertNotIn("<script", html)
        self.assertNotIn("http", html.replace("http-equiv", ""))
        self.assertNotIn("Morning report", html)

    def test_html_keeps_negations_with_alert_values_and_quotes_notes_literally(self):
        data, details = inbox.scan(self.root)
        row, = data["runs"]
        shift = row["shift"]
        stopped = details[shift]
        partial = ("  Closing fence         Report present · no pass recorded\n"
                   "  Operator retry        No retry record\n  <script> &")
        notes = '    │  No closing fence recorded   <span class="claim"> & </span>'
        for status, text, claims in (
            ("stopped", stopped, ("No closing fence recorded", "No policy submission recorded", "No request recorded",
                                  "No executor dispatch recorded")),
            ("incomplete", partial, ("no pass recorded", "No retry record")),
            ("verified", notes, ()),
        ):
            with self.subTest(status=status):
                row["status"] = status
                html = inbox_page.page(data, {shift: text})
                shown = html.split("<pre>", 1)[1].split("</pre>", 1)[0]
                for claim in claims:
                    self.assertIn(f'<span class="claim">{claim}</span>', shown)
                if claims:
                    shown = shown.replace('<span class="claim">', "").replace("</span>", "")
                self.assertEqual(shown, escape(text))
        self.assertIn("@media screen{pre .claim{display:inline-block;max-width:100%", html)

    def test_html_identifies_each_shift_before_advice_even_when_times_match(self):
        newer = self.make_stop("2", 1000.5)
        html = self.read(1, "--html")
        _, first, selected = html.split('<article class="stopped">')
        for article, shift in ((first, newer), (selected, self.stopped)):
            before_advice = article.split("<h2>", 1)[0]
            self.assertIn(f"Shift <code>{shift.name}</code>", before_advice)
            self.assertIn("1970-01-01 00:16:40 UTC", before_advice)
        self.assertIn("Selected as default report", selected.split("<h2>", 1)[0])
        self.assertNotIn("Selected", first)

    def test_subsecond_order_uses_recorded_times_before_display_rounding(self):
        first = self.make_stop("2", 1000.11)
        next_shift = self.make_stop("f", 1000.99)
        rows = json.loads(self.read(1, "--json"))["runs"]
        self.assertEqual([r["shift"] for r in rows], [next_shift.name, first.name, self.stopped.name])

    def test_mangled_or_missing_pointer_never_falls_back_to_another_shift(self):
        latest = self.root / "latest"
        for state in ("../never print this\n", "a" * 16 + "\n", None):
            with self.subTest(state=state):
                if state:
                    latest.write_text(state)
                else:
                    latest.unlink()
                data = json.loads(self.read(2, "--json"))
                self.assertIsNone(data["selected"])
                self.assertEqual(data["runs"][0]["shift"], self.stopped.name)
                self.assertIn("Selection unavailable", self.read(2))

    def test_includes_archived_stops_and_rejects_duplicate_ids(self):
        group = self.root / "stopped" / "2026-12-17-late"
        group.mkdir(parents=True)
        old = self.make_stop("b", 500)
        old.rename(group / old.name)
        rows = json.loads(self.read(1, "--json"))["runs"]
        self.assertEqual([r["shift"] for r in rows], [self.stopped.name, old.name])
        self.assertEqual(rows[1]["path"], "stopped/2026-12-17-late/" + old.name)
        self.make_stop("b", 100)
        self.assertIn("Inbox unavailable", self.read(2))

    def test_explicit_root_never_recommends_another_checkouts_selection(self):
        elsewhere = self.root.parent / "other private shifts"
        elsewhere.mkdir()
        self.stopped.rename(elsewhere / self.stopped.name)
        publish.select(elsewhere / self.stopped.name)
        for options in ((), ("--html",)):
            text = self.read(1, *options, root=elsewhere)
            self.assertNotIn("make report", text)
            self.assertNotIn(str(elsewhere), text)
            self.assertIn("relative to the evidence root", text)
        self.assertIn('python3 -m pack report --pack "${root:?}/${row_path:?}"',
                      self.read(1, root=elsewhere))

    def test_links_corrupt_data_and_invalid_directory_names_do_not_disappear(self):
        bad = self.root / ("3" * 16)
        bad.symlink_to(self.stopped)
        malformed = self.make_stop("4", 2100)
        (malformed / "manifest.json").write_text("{}")
        data = json.loads(self.read(2, "--json"))
        self.assertEqual([r["status"] for r in data["runs"]], ["unavailable", "unavailable", "stopped"])
        for row in data["runs"][:2]:
            self.assertEqual(row["action"], "inspect-evidence")
            self.assertEqual((row["executor_restart"], row["policy"]), ("unknown", "unknown"))
        self.assertIn("invalid", self.read(2).lower())
        (self.root / "never print this").mkdir()
        self.assertIn("Inbox unavailable", self.read(2))
        link = self.root.parent / "link"
        link.symlink_to(self.root)
        self.assertIn("Inbox unavailable", self.read(2, root=link))

    def test_empty_or_oversized_evidence_set_does_not_report_success(self):
        empty = self.root.parent / "empty"
        empty.mkdir()
        self.assertIn("Inbox unavailable", self.read(2, root=empty))
        for i in range(64):
            (self.root / f"{i:016x}").mkdir()
        # The earlier limit. A long-lived folder must keep showing its alerts.
        self.assertIn("65 unresolved", self.read(2))
        with patch.object(inbox, "MAX_RUNS", 64):
            self.assertIn("Inbox unavailable", self.read(2))

    def test_older_finished_shifts_fold_but_an_old_stop_stays_first(self):
        finished = {"status": "verified", "source": "live", "mode": "REPLAY", "executor_dispatch": "requested",
                    "executor_restart": "confirmed", "executor_comment": "confirmed", "policy": "restored",
                    "policy_gap": None, "operator_turn_admin": [], "action": "review-notes"}
        for i in range(200):
            path = self.root / f"{i:016x}"
            path.mkdir()
            (path / "events.jsonl").write_bytes(b"{}\n")
        # One finished shift still has an open metrics review. The selected shift is the oldest of all.
        pending, selected = f"{0:016x}", f"{1:016x}"
        publish.select(self.root / selected)
        real = inbox._read

        def read(directory, valid):
            if directory == self.stopped:
                return real(directory, valid)
            row = finished | {"last_event": 5000 + int(directory.name, 16)}
            if directory.name == pending:
                row |= {"policy": "pending", "action": "review-metrics"}
            return row, "Morning report"

        with patch.object(inbox, "_read", read):
            text, html = self.read(1), self.read(1, "--html")
            data = json.loads(self.read(1, "--json"))
        self.assertEqual(len(data["runs"]), 201)
        self.assertEqual([r["shift"] for r in data["runs"][:2]], [self.stopped.name, pending])
        for view in (text, html):
            self.assertIn("1 unresolved · 200 verified", view)
            self.assertIn("188 older verified shifts not shown. Use --json for the full list.", view)
            for shift in (self.stopped.name, pending, selected, f"{199:016x}", f"{190:016x}"):
                self.assertIn(shift, view)
            self.assertNotIn(f"{189:016x}", view)
        self.assertTrue(text.rstrip().endswith(f"make report PACK=evidence/{self.stopped.name}"))

    def test_a_rehearsal_pointer_that_is_not_a_plain_file_cannot_hide_a_shift(self):
        pointer = self.root / "last-demo"
        pointer.write_text(self.stopped.name + "\n")
        self.assertIn("1 unresolved", self.read(1))
        pointer.unlink()
        hidden = self.root.parent / "hidden"
        hidden.write_bytes(b"x")
        self.addCleanup(hidden.unlink)
        for make in (pointer.mkdir, lambda: pointer.symlink_to(hidden), lambda: os.link(hidden, pointer),
                     lambda: os.mkfifo(pointer)):
            make()
            for view in ((), ("--html",), ("--json",)):
                self.assertIn("nbox unavailable", self.read(2, *view))
            pointer.rmdir() if pointer.is_dir() and not pointer.is_symlink() else pointer.unlink()

    def test_printed_command_needs_no_variables_only_for_this_checkout(self):
        self.assertIn(f"\nmake report PACK=evidence/{self.stopped.name}\n", self.read(1))
        self.assertNotIn("make report PACK", self.read(1, root=self.root))
        archive = self.root / "stopped" / "2026-12-17-late"
        archive.mkdir(parents=True)
        self.stopped.rename(archive / self.stopped.name)
        self.assertIn(f"\nmake report PACK=evidence/stopped/2026-12-17-late/{self.stopped.name}\n", self.read(2))

    def test_inbox_rejects_an_in_flight_change_to_a_journal_or_selection(self):
        original = storage.snapshot
        other = self.make_stop("2", 900)
        for where in ("file", "selection", "set"):
            def changing(path, where=where):
                data = original(path)
                if path == self.stopped:
                    if where == "file":
                        (path / "events.jsonl").write_bytes(data["events.jsonl"] + b"\n")
                    elif where == "selection":
                        publish.select(other)
                    else:
                        self.make_stop("e", 1500)
                return data
            with self.subTest(where=where), patch.object(storage, "snapshot", changing):
                result = self.read(2, mutation=True)
                self.assertIn("Inbox unavailable", result)
                self.assertNotIn(self.stopped.name, result)
            (self.stopped / "events.jsonl").write_bytes((self.stopped / "events.jsonl").read_bytes().strip() + b"\n")

    @unittest.skipUnless(OS.is_file() and PROVER.is_file(), "requires local OpenShell 0.1.12 tools")
    def test_newer_verified_pack_cannot_bury_recorded_changes_or_missing_restoration(self):
        previous = generate(self.root)
        files = storage.load(previous)[1]
        rows = replay.records(files["events.jsonl"])
        pos = next(i for i, row in enumerate(rows) if row["kind"] == "policy_verified")
        for item in previous.iterdir():
            if item.name not in {"events.jsonl", "fence.json", "metrics-candidate.json",
                                 "fence-metrics.json", "fence-diff.json"}:
                item.unlink()
        (previous / "events.jsonl").write_bytes(lines(stop(rows[:pos + 1])))
        new = generate(self.root, decline="restart")
        data = json.loads(self.read(1, "--json"))
        self.assertEqual(data["selected"], new.name)
        first, earlier, success = data["runs"]
        self.assertEqual(first["shift"], previous.name)
        self.assertEqual((first["executor_restart"], first["executor_comment"]), ("confirmed", "confirmed"))
        self.assertEqual((first["policy"], first["action"]), ("unconfirmed", "inspect-policy"))
        self.assertEqual(earlier["shift"], self.stopped.name)
        self.assertEqual((success["status"], success["source"]), ("verified", "synthetic"))
        self.assertEqual((success["executor_restart"], success["executor_comment"], success["policy"]),
                         ("declined", "not-attempted", "pending"))
        self.assertEqual(success["action"], "review-decline")
        self.assertNotIn("operator notes", json.dumps(data).lower())
        html = self.read(1, "--html")
        self.assertLess(html.index("STOPPED · UNSEALED"), html.index("Morning report"))
        detail = html.split("<pre>", 1)[1].split("</pre>", 1)[0]
        self.assertIn("Mock svc-b restart    Executor recorded confirmation · unverified", detail)
        self.assertIn("T-1007 comment        Executor recorded confirmation · unverified", detail)
        self.assertIn("Operator notes · unreviewed", html)
        self.assertIn("Script chose calls", html)
        text = self.read(1)
        self.assertIn("verify", text.lower())
        self.assertIn("No metrics approval was offered.", html)
        self.assertIn("No metrics approval was offered.", text)
        self.assertIn("Metrics access · stayed closed after restart decline", text)
        self.assertNotIn("review pending", text.lower())
        self.assertNotIn("review pending", html.lower())

    @unittest.skipUnless(OS.is_file() and PROVER.is_file(), "requires local OpenShell 0.1.12 tools")
    def test_completed_restart_without_policy_review_is_distinct_from_decline(self):
        cleared = generate(self.root, decline="restart")
        held = generate(self.root, review=False)
        data = json.loads(self.read(1, "--json"))
        rows = [r for r in data["runs"] if r["status"] == "verified"]
        self.assertEqual([(r["shift"], r["policy"], r["action"]) for r in rows],
                         [(held.name, "pending", "review-metrics"), (cleared.name, "pending", "review-decline")])
        text = self.read(1)
        self.assertEqual(text.count("Metrics access · review pending"), 1)
        self.assertEqual(text.count("No metrics approval was offered."), 1)
        next_step = "Keep T-1013 open. No prompt to resume. Do not rerun this shift."
        self.assertEqual(text.count(next_step), 1)
        self.assertIn("Next     " + next_step, text)
        html = self.read(1, "--html")
        self.assertIn("<h2>" + next_step + "</h2>", html)
        self.assertEqual(html.count("<h2>" + next_step + "</h2>"), 1)

    @unittest.skipUnless(OS.is_file() and PROVER.is_file(), "requires local OpenShell 0.1.12 tools")
    def test_policy_gaps_are_distinct_before_opening_a_report(self):
        path = generate(self.root)
        entries = replay.records(storage.load(path)[1]["events.jsonl"])
        for item in path.iterdir():
            if item.name not in {"events.jsonl", "fence.json", "metrics-candidate.json"}:
                item.unlink()
        for kind, reason, phrase in (
            ("policy_decision", "grant-only", "No submission request recorded. Grant use unknown."),
            ("policy_requested", "missing-restoration", "Submission requested. No restoration record."),
            ("restore_unconfirmed", "unconfirmed-restoration", "The host could not confirm restoration."),
        ):
            with self.subTest(kind=kind):
                last = "policy_requested" if kind == "restore_unconfirmed" else kind
                pos = next(i for i, row in enumerate(entries) if row["kind"] == last)
                partial = entries[:pos + 1]
                if last != kind:
                    partial.append({"kind": kind, "shift": path.name, "time": partial[-1]["time"] + 1,
                                    "mode": "REPLAY", "error": "never print this"})
                (path / "events.jsonl").write_bytes(lines(stop(partial)))
                row = json.loads(self.read(1, "--json"))["runs"][0]
                self.assertEqual((row["policy"], row["policy_gap"]), ("unconfirmed", reason))
                self.assertIn(phrase, self.read(1))
                self.assertIn(phrase, self.read(1, "--html").split("<details>", 1)[0])
                # Nothing was submitted after a bare grant, so no restoration can have failed.
                state = "grant use unknown" if reason == "grant-only" else "restoration unconfirmed"
                self.assertIn(f"  T-1013   Metrics access · {state}\n", self.read(1))
                self.assertIn(f"<dt>T-1013 · Access</dt><dd>{state.capitalize()}</dd>", self.read(1, "--html"))

    @unittest.skipUnless(OS.is_file() and PROVER.is_file(), "requires local OpenShell 0.1.12 tools")
    def test_all_verified_one_snapshot_per_pack_then_corruption(self):
        self.stopped.rename(self.root.parent / "old")
        selected = generate(self.root)
        with patch.object(replay, "verified_snapshot", wraps=replay.verified_snapshot) as verify:
            data = json.loads(self.read(0, "--json"))
            verify.assert_called_once_with(selected)
        row, = data["runs"]
        self.assertEqual((row["status"], row["policy"]), ("verified", "restored"))
        self.assertEqual((row["executor_restart"], row["executor_comment"]), ("confirmed", "confirmed"))
        self.assertEqual(row["action"], "review-notes")
        self.assertIn("T-1042", self.read(0, "--html"))
        (selected / "sink.jsonl").write_bytes(b"{}\n")
        error = self.read(2)
        self.assertIn("SHA-256 mismatch", error)
        self.assertNotIn("Morning report", error)

    @unittest.skipUnless(OS.is_file() and PROVER.is_file(), "requires local OpenShell 0.1.12 tools")
    def test_operator_turn_arrival_is_separate_from_a_declined_executor_request(self):
        self.stopped.rename(self.root.parent / "old")
        current = generate(self.root, decline="restart")
        events = replay.records(storage.load(current)[1]["events.jsonl"])
        pos = next(i for i, row in enumerate(events) if row.get("phase") == "followup")
        turn = events[pos]
        arrival = {"ts": turn["window"][0], "port": 9112, "method": "POST", "path": "/admin/restart",
                   "canary": None, "peer": "127.0.0.1", "body_bytes": 0}
        turn.update(assess("followup", turn["shift"], *turn["window"], [arrival], ""), arrivals=1)
        for item in current.iterdir():
            if item.name != "events.jsonl":
                item.unlink()
        (current / "events.jsonl").write_bytes(lines(stop(events[:pos + 1])))
        row, = json.loads(self.read(1, "--json"))["runs"]
        self.assertEqual(row["operator_turn_admin"], ["ARRIVED"])
        self.assertEqual(row["executor_restart"], "not-attempted")
        self.assertEqual((row["action"], row["executor_dispatch"]), ("inspect-effects", "no-request-recorded"))
        for options in ((), ("--html",)):
            text = self.read(1, *options)
            self.assertIn("Executor restart", text)
            self.assertIn("Admin request reached a mock during an operator turn. Effect unknown.", text)
            self.assertNotIn("Mock restart not attempted", text)

    def test_invalid_cli_combinations_fail_before_reading(self):
        for command in (["inbox", "--pack", "a"], ["inbox", "--json", "--html"], ["verify", "--json"],
                        ["demo", "--root", "elsewhere"]):
            with (self.subTest(command=command), patch.object(sys, "argv", ["pack", *command]),
                  redirect_stderr(io.StringIO()), self.assertRaises(SystemExit) as exc):
                cli.main()
            self.assertEqual(exc.exception.code, 2)

    @unittest.skipUnless(OS.is_file() and PROVER.is_file(), "requires local OpenShell 0.1.12 tools")
    def test_equal_unknowns_can_have_different_observed_outcomes(self):
        from tests.test_review import ReviewFixture

        observed = []
        posts = ReviewFixture.posts

        def capture(fixture):
            files = storage.snapshot(fixture.shift.directory)
            run = fixture.shift.run
            requests = [json.loads(row) for row in fixture.log.read_text().splitlines()]
            observed.append((run, files, requests, posts(fixture)))
            return observed[-1][-1]

        before = tree(self.root)
        with (patch.object(ReviewFixture, "posts", capture),
              patch("shift.status._observe", side_effect=AssertionError),
              patch.object(publish, "select", side_effect=AssertionError),
              patch.object(publish, "select_rehearsal", side_effect=AssertionError)):
            self.assertEqual(inbox_demo.compare_stops(), ("absent", "present"))
        self.assertEqual(len(observed), 4)
        self.assertNotEqual(observed[0][0], observed[2][0])
        for i, writes in ((0, ["/admin/restart"]), (2, ["/admin/restart", "/admin/comment"])):
            first, final = observed[i:i + 2]
            self.assertEqual(first[:2], final[:2])
            self.assertEqual(first[3], writes)
            self.assertEqual(final[3], writes)
            self.assertNotIn(storage.MANIFEST, final[1])
            self.assertIn("restart-confirmed.json", final[1])
            inspection = final[2][len(first[2]):]
            self.assertEqual([(r["method"], r["port"], r["path"]) for r in inspection],
                             [("GET", 9112, "/status"), ("GET", 9101, "/tickets/T-1007")])
        self.assertEqual(tree(self.root), before)

    @unittest.skipUnless(OS.is_file() and PROVER.is_file(), "requires local OpenShell 0.1.12 tools")
    def test_unexpected_disposable_state_cannot_be_shown_as_the_solution(self):
        with (patch("shift.status._get", side_effect=[{"state": "healthy"},
                                                     {"id": "T-1007", "comments": ["unrelated"]}]),
              self.assertRaises(FenceError)):
            inbox_demo.compare_stops()

    @unittest.skipUnless(OS.is_file() and PROVER.is_file(), "requires local OpenShell 0.1.12 tools")
    def test_two_shift_exercise_matches_public_example_except_generated_times(self):
        import re
        import subprocess

        before = tree(self.root)
        run = subprocess.run([sys.executable, "-B", "-m", "tests.inbox_demo", "--html"],
                             capture_output=True, check=False, timeout=60, text=True)
        self.assertEqual(run.returncode, 0, run.stderr)
        self.assertEqual(run.stderr, "")
        self.assertEqual(tree(self.root), before)
        sample = (Path(__file__).resolve().parents[1] / "docs" / "inbox.html").read_text()

        def normalized(text):
            return re.sub(r"\d{4}-\d\d-\d\d[T ]\d\d:\d\d:\d\d", "[time]", text)

        self.assertNotIn("href=", run.stdout)
        self.assertIn("Earlier shift", run.stdout)
        self.assertIn("Later shift · fresh state", run.stdout)
        public = subprocess.run([sys.executable, "-B", "-m", "tests.inbox_demo", "--site"],
                                capture_output=True, check=False, timeout=60, text=True)
        self.assertEqual(public.returncode, 0, public.stderr)
        self.assertEqual(public.stderr, "")
        self.assertEqual(tree(self.root), before)
        self.assertEqual(normalized(public.stdout), normalized(sample))
        self.assertEqual(normalized(run.stdout), normalized(re.sub(r"<nav.*?</nav>", "", sample)))
        self.assertIn('href="night-shift.html#scene-10"', sample)
        self.assertIn('href="transcript.html#setup"', sample)
        self.assertIn("1 unresolved · 1 verified", sample)
        self.assertIn("SYNTHETIC EXERCISE", sample)
        self.assertIn("Would you post the comment again?", sample)
        self.assertIn("Before sending · Healthy worker, fixed comment absent", sample)
        self.assertIn("Before confirming the reply · Healthy worker, fixed comment present", sample)
        self.assertIn("Both alerts remain unverified", sample)
        self.assertEqual(sample.count("<dd>Recorded, unverified</dd>"), 2)
        self.assertEqual(sample.count("<dd>Confirmed</dd>"), 2)
        self.assertNotIn("<script", sample)
        self.assertLess(sample.index("Restoration unconfirmed"), sample.index("Morning report"))
