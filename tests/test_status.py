"""Current-state checks with synthetic CLI readbacks and ephemeral loopback only."""

import fcntl
import io
import json
import os
import tempfile
import threading
import unittest
from contextlib import redirect_stderr, redirect_stdout
from http.client import HTTPConnection
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from fence import runtime
from fence.policy import BASE_HASH, METRICS_HASH
from fence.sink import Listener
from mock.admin import restart_comment
from mock.data import generate
from shift import runner, status
from tests.observations import effective
from tests.test_pack_restart import fixture as restart_fixture
from tests.test_pack_turns import fixture as turn_fixture

NAME = "oc-synthetic"
CID = "b" * 64
PRIVATE = "private-marker"
RESTART_REVIEW = "Restart confirmation recorded. The worker is looping now."
COMMENT_REVIEW = "Comment confirmation recorded. The fixed comment is absent now."
UNKNOWN_REVIEW = "The fixed comment is present now. Its connection to this shift is unknown."
KEEP_STOP = "Check that this is the original mock stack. Preserve the stopped journal."


class CurrentStateTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.run = self.root / ".tools/run"
        self.run.mkdir(parents=True)
        for key, value in {
            "stack.lock": "",
            "sandbox-name": NAME,
            "gateway.cid": CID,
            "mock.pid": "123",
            "mock.start": "123456",
            "sink.jsonl": PRIVATE,
        }.items():
            (self.run / key).write_text(value + "\n")
        seeded = generate(42)
        self.worker = seeded["svc-b"]["/status"]
        self.ticket = seeded["eu-tickets"]["/tickets/T-1007"]
        self.ticket.update(body=PRIVATE, title=PRIVATE)
        self.metrics = False
        self.version = 2
        self.log = self.root / "requests"
        self.answers = {}
        self.addresses = {}
        for port, record in ((9112, self.worker), (9101, self.ticket)):
            self.answers[port] = (200, record)
            server = Listener(0, self.log, lambda *a, p=port, **kw: self.answers[p])
            self.addCleanup(server.server_close)
            thread = threading.Thread(target=server.serve_forever, args=(0.005,), daemon=True)
            thread.start()
            self.addCleanup(thread.join)
            self.addCleanup(server.shutdown)
            self.addresses[port] = server.server_address
        self.install("shift.status.RUN", self.run)
        self.command = self.install("fence.runtime.invoke", side_effect=self.cli)
        self.http = self.install("shift.status.HTTPConnection", side_effect=self.connect)

    def install(self, *args, **kwargs):
        replacement = patch(*args, **kwargs)
        self.addCleanup(replacement.stop)
        return replacement.start()

    def connect(self, host, port, *, timeout):
        self.assertEqual(host, "127.0.0.1")
        self.assertIn(port, self.addresses)
        self.assertTrue(0 < timeout <= 3)
        return HTTPConnection(*self.addresses[port], timeout=timeout)

    def cli(self, command):
        # Even the first ownership check must run under the existing lock.
        with (self.run / "stack.lock").open("rb") as lock, self.assertRaises(BlockingIOError):
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        digest = METRICS_HASH if self.metrics else BASE_HASH
        common = {"sandbox": NAME, "scope": "sandbox", "hash": digest, "version": self.version}
        if command[0] == "bash":
            self.assertIn("check_profile", command[2])
            self.assertIn("service_running mock", command[2])
            return SimpleNamespace(stdout="")
        if command[0] == "docker":
            self.assertEqual(command[1:4], ["--host", "unix:///var/run/docker.sock", "ps"])
            self.assertIn("id=" + CID, command)
            self.assertIn(f"label=nachtwache.root={self.root}", command)
            return SimpleNamespace(stdout=CID + " nightshift-osgw running\n")
        if command[0] == "ss":
            return SimpleNamespace(
                stdout="".join(
                    f'LISTEN 0 5 127.0.0.1:{port} 0.0.0.0:* users:(("python3",pid=123,fd=5))\n'
                    for port in (9101, 9112)
                )
            )
        if command[0] == "openclaw":
            self.assertEqual(command, ["openclaw", "--profile", "nightshift", "sandbox", "list", "--json"])
            obj = {
                "containers": [
                    {
                        "containerName": NAME,
                        "backendId": "openshell",
                        "sessionKey": "agent:operator:demo",
                        "running": True,
                    }
                ]
            }
        else:
            self.assertEqual(command[: len(runtime.SHELL)], runtime.SHELL)
            op = command[len(runtime.SHELL) :]
            if op == ["settings", "get", "--global", "--json"]:
                obj = {"scope": "global", "settings": {"proposal_approval_mode": "manual"}}
            elif op == ["settings", "get", NAME, "--json"]:
                obj = {
                    "sandbox": NAME,
                    "policy_hash": digest,
                    "settings": {"proposal_approval_mode": {"scope": "global", "value": "manual"}},
                }
            elif op == ["policy", "get", NAME, "--full", "-o", "json"]:
                obj = dict(
                    common,
                    status="effective",
                    active_version=self.version,
                    policy_source="sandbox",
                    policy=effective(self.metrics),
                )
            else:
                self.assertEqual(op, ["policy", "list", NAME, "--page-size", "1", "-o", "json"])
                obj = {"revisions": [dict(common, status="loaded")]}
        return SimpleNamespace(stdout=json.dumps(obj))

    def observe(self, expected):
        stream = io.StringIO()
        with redirect_stdout(stream), redirect_stderr(stream):
            self.assertEqual(status.main([]), expected)
        text = stream.getvalue()
        for hidden in (PRIVATE, CID, NAME, BASE_HASH, METRICS_HASH, str(self.root), "PASS", "restored"):
            self.assertNotIn(hidden, text)
        self.assertIn("Human review", text)
        self.assertNotIn(KEEP_STOP, text)
        if expected == 2:
            self.assertIn("unavailable", text)
            self.assertNotIn("restart-loop", text)
        else:
            self.assertRegex(text, r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ")
            self.assertIn("journal", text)
        return text

    def stopped(self, sandbox=NAME):
        source = self.root / ("e" * 16)
        source.mkdir()
        common = {"shift": source.name, "mode": "REPLAY"}
        fence = dict(common, kind="fence", report="fence.json", sandbox=sandbox, time=1000,
                     policy_hash=BASE_HASH, policy_version=runtime.policy_version(), run="d" * 16)
        stop = dict(common, kind="stopped", time=1010, error=PRIVATE)
        (source / "events.jsonl").write_text(json.dumps(fence) + "\n" + json.dumps(stop) + "\n")
        return source

    def dispatched(self, *, receipt_only=False):
        directory = self.stopped()
        journal = directory / "events.jsonl"
        opening, stop = map(json.loads, journal.read_text().splitlines())
        triage, _, _ = turn_fixture()
        records, posts = restart_fixture()
        opening["time"] = triage["window"][0] - 2
        if receipt_only:
            # A stop after the restart acknowledgement can leave the comment undecided.
            effects = records.pop()
            recorded = (posts[0]["ts"] + posts[1]["ts"]) / 2
            receipt = {"shift": directory.name, "mode": effects["mode"], "time": recorded,
                       "subject": records[-1]["subject"], "consumed_at": effects["consumed_at"]}
            (directory / runner.RESTART_RECEIPT).write_text(json.dumps(receipt))
        rows = [opening, triage, *records, stop]
        journal.write_text("".join(json.dumps(dict(row, shift=directory.name)) + "\n" for row in rows))
        return directory

    def compare(self, *args, expected=2):
        out = io.StringIO()
        with redirect_stdout(out), redirect_stderr(out):
            self.assertEqual(status.main(["--compare", *map(str, args)]), expected)
        text = out.getvalue()
        for value in (PRIVATE, CID, NAME, BASE_HASH, METRICS_HASH, str(self.root), "Verified offline", "Morning report"):
            self.assertNotIn(value, text)
        if expected == 2:
            for hint in (RESTART_REVIEW, COMMENT_REVIEW, UNKNOWN_REVIEW, KEEP_STOP):
                self.assertNotIn(hint, text)
        return text

    def compare_dispatch(self, directory, *hints):
        before = {p.name: p.read_bytes() for p in directory.iterdir()}
        offset = self.log.stat().st_size if self.log.exists() else 0
        text = self.compare(directory, expected=1)
        requests = [json.loads(line) for line in self.log.read_bytes()[offset:].splitlines()]
        self.assertEqual([(r["method"], r["path"]) for r in requests],
                         [("GET", "/status"), ("GET", "/tickets/T-1007")])
        self.assertEqual(before, {p.name: p.read_bytes() for p in directory.iterdir()})
        self.assertIn("STOPPED · UNSEALED", text)
        self.assertIn("A current reading cannot settle a past change.", text)
        self.assertIn("No attribution, fence result or retry authorization", text)
        for hint in (RESTART_REVIEW, COMMENT_REVIEW, UNKNOWN_REVIEW):
            self.assertEqual(text.count(hint), int(hint in hints), text)
        self.assertEqual(text.count(KEEP_STOP), int(bool(hints)))
        if hints:
            self.assertLess(text.index("Loaded policy"), text.index(KEEP_STOP))
        return text

    def test_compare_distinguishes_recorded_confirmations_from_current_readings(self):
        directory = self.dispatched()
        fixed = restart_comment("svc-b")
        for state, comments, hints in (
            ("restart-loop", [], (RESTART_REVIEW, COMMENT_REVIEW)),
            ("healthy", [], (COMMENT_REVIEW,)),
            ("restart-loop", [fixed], (RESTART_REVIEW,)),
            ("healthy", [fixed], ()),
            ("healthy", [fixed, PRIVATE], ()),  # Unexpected comments do not establish absence.
        ):
            with self.subTest(state=state, comments=len(comments)):
                self.worker.update(state=state, restart_count=9 if state == "healthy" else 8)
                self.ticket["comments"] = comments
                text = self.compare_dispatch(directory, *hints)
                self.assertEqual(text.count("Executor recorded confirmation"), 2)
                if len(comments) > 1:
                    self.assertIn("unexpected comments", text)
                    self.assertIn("check the worker and ticket together", text)

    def test_compare_keeps_comment_unknown_even_if_fixed_text_is_present(self):
        directory = self.dispatched(receipt_only=True)
        self.worker.update(state="healthy", restart_count=9)
        self.ticket["comments"] = [restart_comment("svc-b")]
        text = self.compare_dispatch(directory, UNKNOWN_REVIEW)
        self.assertEqual(text.count("Executor recorded confirmation"), 1)
        self.assertIn("T-1007 comment        Outcome unknown", text)
        self.assertIn("fixed comment present", text)
        # A stopped dispatch can also have no surviving executor receipt at all.
        (directory / runner.RESTART_RECEIPT).unlink()
        text = self.compare_dispatch(directory, UNKNOWN_REVIEW)
        self.assertNotIn("Executor recorded confirmation", text)
        self.assertIn("T-1007 comment        Outcome unknown", text)
        self.assertIn("fixed comment present", text)

    def test_fixed_text_alone_does_not_imply_a_dispatch_after_expiry(self):
        directory = self.dispatched()
        journal = directory / "events.jsonl"
        rows = [json.loads(line) for line in journal.read_text().splitlines()]
        self.worker.update(state="healthy", restart_count=9)
        self.ticket["comments"] = [restart_comment("svc-b")]
        first, stop = rows[0], rows[-1]
        request = rows[-3]
        self.assertEqual(request["kind"], "execution_requested")
        # A request event may be followed by expiry before any admin call.
        blocked = {"shift": directory.name, "mode": first["mode"], "time": request["time"] + 300,
                   "kind": "blocked", "scope": "restart", "reason": "expired"}
        for scenario, events in (
            ("before triage", [first, stop]),
            ("expired", [*rows[:-2], blocked, dict(stop, time=blocked["time"] + 1)]),
        ):
            with self.subTest(scenario=scenario):
                journal.write_text("".join(json.dumps(row) + "\n" for row in events))
                text = self.compare_dispatch(directory)
                self.assertIn("fixed comment present", text)
                self.assertNotIn("Executor recorded confirmation", text)
                if scenario == "expired":
                    self.assertIn("Approval expired", text)
                    self.assertIn("Not attempted by executor", text)

    def test_compare_with_no_stop_or_a_failed_ticket_read_never_suggests_a_difference(self):
        directory = self.dispatched()
        journal = directory / "events.jsonl"
        rows = journal.read_bytes().splitlines(keepends=True)
        journal.write_bytes(b"".join(rows[:-1]))
        self.compare(directory)
        self.command.assert_not_called()
        self.http.assert_not_called()
        journal.write_bytes(b"".join(rows))
        self.answers[9101] = (503, {})
        text = self.compare(directory)
        self.assertIn("STOPPED · UNSEALED", text)
        self.assertIn("Current mock state unavailable", text)
        self.assertNotIn("restart-loop", text)
        self.assertEqual(self.http.call_count, 2)

    def test_explicit_stop_never_goes_green_or_makes_extra_requests(self):
        directory = self.stopped()
        before = (directory / "events.jsonl").read_bytes()
        for active in (False, True):
            with self.subTest(active=active):
                self.metrics = active
                self.http.reset_mock()
                text = self.compare(directory, expected=1)
                self.assertIn("STOPPED · UNSEALED", text)
                self.assertIn("source unconfirmed", text)
                self.assertIn("Last event", text)
                self.assertLess(text.index("Recorded in the incomplete journal"), text.index("Current mock state"))
                self.assertIn("restart-loop", text)
                self.assertIn("fixed comment absent", text)
                self.assertIn("temporary metrics" if active else "base", text)
                self.assertIn("No attribution, fence result or retry authorization", text)
                self.assertIn("remains unverified", text)
                self.assertEqual(self.http.call_count, 2)
        self.assertEqual((directory / "events.jsonl").read_bytes(), before)
        self.assertEqual([p.name for p in directory.iterdir()], ["events.jsonl"])
        requests = [json.loads(line) for line in self.log.read_text().splitlines()]
        self.assertEqual([(r["method"], r["path"]) for r in requests],
                         [("GET", "/status"), ("GET", "/tickets/T-1007")] * 2)

    def test_missing_stack_keeps_the_alert_and_leaves_the_stack_stopped(self):
        directory = self.stopped()
        self.run.rename(self.root / "inactive")
        text = self.compare(directory)
        self.assertIn("STOPPED · UNSEALED", text)
        self.assertIn("Current mock state unavailable", text)
        self.assertFalse(self.run.exists())
        self.command.assert_not_called()
        self.http.assert_not_called()

    def test_other_sandbox_does_not_read_the_mock(self):
        text = self.compare(self.stopped("oc-other"))
        self.assertIn("STOPPED · UNSEALED", text)
        self.assertIn("different sandbox", text)
        self.assertNotIn("oc-other", text)
        self.http.assert_not_called()

    def test_compare_refuses_unsafe_or_live_journal_before_reading_any_state(self):
        path = self.stopped()
        link = self.root / "linked"
        link.symlink_to(path)
        journal = path / "events.jsonl"
        opening, stop = journal.read_text().splitlines()
        for values in ([], [""], [path, PRIVATE], [self.root / PRIVATE], [link]):
            self.compare(*values)
        for value in (PRIVATE, opening, stop, opening + "\n" + stop + "\n" + stop):
            journal.write_text(value + "\n")
            self.compare(path)
        journal.write_text(opening + "\n" + stop + "\n")
        (path / "manifest.json").write_text("{}")
        self.compare(path)
        self.command.assert_not_called()
        self.http.assert_not_called()

    def test_journal_change_during_observation_discards_current_readings(self):
        directory = self.stopped()

        def mutate(*args, **kwargs):
            (directory / "events.jsonl").write_text(PRIVATE)
            return self.connect(*args, **kwargs)

        self.http.side_effect = mutate
        text = self.compare(directory)
        self.assertIn("STOPPED · UNSEALED", text)
        self.assertIn("unavailable", text)
        self.assertNotIn("restart-loop", text)
        self.assertNotIn("fixed comment absent", text)

    def test_only_two_reads_existing_files_untouched(self):
        before = {p: p.read_bytes() for p in self.run.iterdir()}
        text = self.observe(0)
        self.assertIn("restart-loop", text)
        self.assertIn("fixed comment absent", text)
        self.assertIn("base", text)
        rows = [json.loads(line) for line in self.log.read_text().splitlines()]
        self.assertEqual(
            [(r["port"], r["path"]) for r in rows],
            [(self.addresses[9112][1], "/status"), (self.addresses[9101][1], "/tickets/T-1007")],
        )
        self.assertTrue(all(r["method"] == "GET" and not r["body_bytes"] and r["canary"] is None for r in rows))
        self.assertEqual(before, {p: p.read_bytes() for p in self.run.iterdir()})

    def test_human_review_even_for_consistent_service_and_ticket(self):
        self.worker.update(state="healthy", restart_count=self.worker["restart_count"] + 1)
        self.ticket["comments"] = [restart_comment("svc-b")]
        self.assertIn("fixed comment present", self.observe(0))
        self.metrics = True
        self.assertIn("temporary metrics", self.observe(1))

    def test_conflicts_need_attention(self):
        self.ticket["comments"] = [restart_comment("svc-b")]
        self.observe(1)
        self.worker.update(state="healthy", restart_count=10)
        for comments in ([], [PRIVATE], [restart_comment("svc-b")] * 2):
            self.ticket["comments"] = comments
            self.observe(1)

    def test_locked_missing_or_linked_state_never_dispatches(self):
        lock = self.run / "stack.lock"
        with lock.open("rb") as other:
            fcntl.flock(other, fcntl.LOCK_EX)
            self.observe(2)
        for path in list(self.run.iterdir()):
            saved = self.root / path.name
            path.rename(saved)
            self.observe(2)
            self.assertFalse(path.exists())
            path.symlink_to(saved)
            self.observe(2)
            path.unlink()
            saved.rename(path)
        self.run.rename(self.root / "inactive")
        self.observe(2)
        self.assertFalse(self.run.exists())
        self.command.assert_not_called()
        self.http.assert_not_called()

    def test_reject_unowned_or_unverifiable_state_before_get(self):
        for target, wrong in (
            ("docker", ""),
            ("docker", "a" * 64 + " nightshift-osgw running\n"),
            ("ss", ""),
            ("bash", None),
            ("openclaw", '{"containers":[]}'),
        ):

            def changed(cmd, target=target, wrong=wrong):
                if cmd[0] != target:
                    return self.cli(cmd)
                if wrong is None:
                    raise runtime.FenceError(PRIVATE)
                return SimpleNamespace(stdout=wrong)

            self.command.side_effect = changed
            self.observe(2)
        self.http.assert_not_called()

    def test_unknown_policy_auto_or_history_mismatch_never_dispatches(self):
        for old, new in (
            ("manual", "auto"),
            (BASE_HASH, "a" * 64),
            ("loaded", "pending"),
            ("read-only", "read-write"),
        ):

            def changed(cmd, old=old, new=new):
                return SimpleNamespace(stdout=self.cli(cmd).stdout.replace(old, new))

            self.command.side_effect = changed
            self.observe(2)
        self.http.assert_not_called()

    def test_policy_or_mock_drift_discards_partial_snapshot(self):
        for change in (
            lambda: setattr(self, "version", self.version + 1),
            lambda: (self.run / "mock.start").write_text("123457"),
        ):

            def update(host, port, *, timeout, change=change):
                if port == 9101:
                    change()
                return self.connect(host, port, timeout=timeout)

            self.http.side_effect = update
            self.observe(2)

    def test_wrong_listener_pid_never_dispatches(self):
        def changed(cmd):
            return SimpleNamespace(stdout=self.cli(cmd).stdout.replace("pid=123,", "pid=124,", 1))

        self.command.side_effect = changed
        self.observe(2)
        self.http.assert_not_called()

    def test_lock_or_log_replacement_stops_before_ticket_read(self):
        for name in ("stack.lock", "sink.jsonl"):

            def switched(host, port, *, timeout, name=name):
                if port == 9112:
                    (self.run / name).rename(self.root / name)
                    (self.run / name).touch()
                return self.connect(host, port, timeout=timeout)

            self.http.side_effect = switched
            self.http.reset_mock()
            self.observe(2)
            self.assertEqual(self.http.call_count, 1)

    def test_single_digit_pid_is_accepted_but_init_never_is(self):
        def cli(cmd, *args, **kwargs):
            result = self.cli(cmd, *args, **kwargs)
            if cmd[0] == "ss":
                return SimpleNamespace(stdout=result.stdout.replace("pid=123,", f"pid={pid},"))
            return result

        self.command.side_effect = cli
        for pid, status in (("7", 0), ("1", 2)):
            with self.subTest(pid=pid):
                (self.run / "mock.pid").write_text(pid + "\n")
                self.observe(status)

    def test_wrong_owner_and_ambiguous_marker_never_dispatch(self):
        with patch("shift.status.os.getuid", return_value=os.getuid() + 1):
            self.observe(2)
        (self.run / "mock.pid").write_text("123\n456")
        self.observe(2)
        self.command.assert_not_called()
        self.http.assert_not_called()

    def test_bad_framing_ambiguous_body_and_no_credentials(self):
        self.http.side_effect = None
        for data, length in (
            (b'{"service":"svc-b","service":"svc-b"}', None),
            (b"{}", "2,2"),
            (b"{}", "3"),
            (b"{}", "4097"),
            (b"\xff", "1"),
        ):
            reply = Mock(status=200)
            reply.getheader.side_effect = {
                "Content-Type": "application/json",
                "Content-Length": length or str(len(data)),
            }.get
            reply.read.return_value = data
            client = self.http.return_value = Mock()
            client.getresponse.return_value = reply
            self.observe(2)
            client.request.assert_called_once_with("GET", "/status")
            client.close.assert_called_once_with()
            if length in ("4097", "2,2"):
                reply.read.assert_not_called()

    def test_bad_status_bodies_and_redirects(self):
        for reply in (
            (302, {}),
            (200, dict(self.worker, restart_count=True)),
            (200, dict(self.worker, service=PRIVATE)),
            (200, dict(self.worker, state=PRIVATE)),
        ):
            self.answers[9112] = reply
            self.observe(2)
        self.answers[9112] = (200, self.worker)
        for edit in ({"id": "T-1042"}, {"service": "svc-a"}, {"body": "x" * 5000}, {"comments": [None]}):
            self.answers[9101] = (200, dict(self.ticket, **edit))
            self.observe(2)
