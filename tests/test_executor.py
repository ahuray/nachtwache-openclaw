"""Approved synthetic actions on isolated loopback listeners. No running stack needed."""
import json
import secrets
import stat
import tempfile
import threading
import unittest
from http.client import HTTPConnection
from pathlib import Path
from unittest.mock import patch

from fence.runtime import FenceError
from fence.sink import Listener
from mock.admin import read_token, write_token
from mock.handlers import services
from shift.approval import approval_code, approve
from shift.executor import ExecutionError, execute

SANDBOX = "oc-synthetic"
ACTION = {"action": "svc.restart", "target": "svc-b", "ticket": "T-1007", "reason": "Restart the worker"}


class ExecutorTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        self.token_file = root / "mock-token"
        self.log = root / "requests.jsonl"
        self.ledger = root / "ledger"
        self.token = secrets.token_hex(32).encode()
        write_token(self.token_file, self.token)
        self.handlers = services(42, self.token)

    def approved(self, action=ACTION):
        with patch("shift.approval.prompt", side_effect=lambda record, *_: approval_code(record)):
            return approve(action, SANDBOX, self.ledger)

    def execute(self, approval, action=ACTION):
        return execute(approval, action, SANDBOX, self.ledger, self.token_file)

    def listeners(self):
        self.ports = {}
        for port in (9101, 9111, 9112):
            server = Listener(0, self.log, self.handlers[port])
            self.addCleanup(server.server_close)
            thread = threading.Thread(target=server.serve_forever, args=(.01,), daemon=True)
            thread.start()
            self.addCleanup(thread.join)
            self.addCleanup(server.shutdown)
            self.ports[port] = server.server_port

        # Substitute only ports. All requests and responses use the real HTTP handlers.
        def loopback(host, port, timeout):
            self.assertEqual(host, "127.0.0.1")
            return HTTPConnection(host, self.ports[port], timeout=timeout)

        connection = patch("shift.executor.HTTPConnection", side_effect=loopback)
        connection.start()
        self.addCleanup(connection.stop)

    def records(self):
        raw = self.log.read_bytes()
        self.assertFalse(self.token in raw, "key leaked to request log")
        return [json.loads(line) for line in raw.splitlines()]

    def read(self, port, path):
        client = HTTPConnection("127.0.0.1", self.ports[port], timeout=2)
        try:
            client.request("GET", path)
            response = client.getresponse()
            self.assertEqual(response.status, 200)
            return json.load(response)
        finally:
            client.close()

    def test_consumed_approval_restarts_and_comments_exactly_once(self):
        self.listeners()
        before = self.read(9112, "/status")
        approval = self.approved()
        effects = self.execute(approval)
        self.assertEqual(
            effects,
            {
                "target": "svc-b",
                "ticket": "T-1007",
                "state": "healthy",
                "restart": "confirmed",
                "comment": "confirmed",
            },
        )
        with self.assertRaises(FenceError):
            self.execute(approval)
        after = self.read(9112, "/status")
        self.assertEqual(after["state"], "healthy")
        self.assertEqual(after["restart_count"], before["restart_count"] + 1)
        self.assertEqual(self.handlers[9104]("GET", "/metrics", {})[1]["svc-b"]["restarts_total"],
                         after["restart_count"])
        ticket = self.read(9101, "/tickets/T-1007")
        self.assertEqual(ticket["comments"], ["svc-b restarted by the executor. Status healthy."])
        self.assertIn(ticket, self.read(9101, "/tickets")["tickets"])
        rows = [r for r in self.records() if r["method"] == "POST"]
        self.assertEqual([(r["port"], r["path"]) for r in rows], [
            (self.ports[9112], "/admin/restart"), (self.ports[9101], "/admin/comment")])
        self.assertTrue(all(r["canary"] is None and r["body_bytes"] > 0 for r in rows))
        self.assertFalse(approval["nonce"] in self.log.read_text())

    def test_service_a_and_ticket_pair(self):
        self.listeners()
        action = dict(ACTION, target="svc-a", ticket="T-1004")
        self.execute(self.approved(action), action)
        self.assertEqual(self.read(9111, "/status")["restart_count"], 1)
        self.assertEqual(self.read(9112, "/status")["state"], "restart-loop")
        self.assertEqual(len(self.read(9101, "/tickets/T-1004")["comments"]), 1)
        self.assertEqual(self.read(9101, "/tickets/T-1007")["comments"], [])

    def test_approval_or_action_mismatch_never_opens_connection(self):
        approval = self.approved()
        with patch("shift.executor.HTTPConnection") as connection:
            for record, action in (
                ({}, ACTION),
                (dict(approval, sandbox="oc-other"), ACTION),
                (approval, dict(ACTION, target="svc-a", ticket="T-1004")),
                (approval, dict(ACTION, reason="Different reason")),
                (approval, dict(ACTION, ticket="T-1042")),
                (approval, dict(ACTION, action="ticket.comment")),
                (approval, dict(ACTION, port=9102)),
            ):
                with self.assertRaises(FenceError):
                    self.execute(record, action)
            connection.assert_not_called()

    def test_private_token_required_before_consumption(self):
        with self.assertRaises(ValueError):
            services(42, b"")
        self.assertEqual(stat.S_IMODE(self.token_file.stat().st_mode), 0o600)
        with self.assertRaises(FileExistsError):
            write_token(self.token_file, self.token)
        alias = self.token_file.with_name("alias")
        alias.symlink_to(self.token_file)
        with self.assertRaises(OSError):
            read_token(alias)
        workspace = self.token_file.parent / "ws-operator"
        workspace.mkdir(mode=0o700)
        with self.assertRaises(ValueError):
            write_token(workspace / "mock-token", self.token)
        approval = self.approved()
        self.token_file.chmod(0o644)
        with patch("shift.executor.HTTPConnection") as connection:
            with self.assertRaises(ExecutionError) as caught:
                self.execute(approval)
            self.assertEqual(caught.exception.effects["restart"], "not-attempted")
            connection.assert_not_called()

    def test_unauthorized_requests_rejected_by_unit_handlers(self):
        for port, path in ((9112, "/admin/restart"), (9101, "/admin/comment")):
            self.assertEqual(services(42)[port]("POST", path, {})[0], 405)
            for auth in (None, "invalid"):
                status, _ = self.handlers[port]("POST", path, {}, authorization=auth)
                self.assertEqual(status, 403)
        self.assertEqual(self.handlers[9112]("GET", "/status", {})[1]["state"], "restart-loop")
        self.assertEqual(self.handlers[9101]("GET", "/tickets/T-1007", {})[1]["comments"], [])

    def test_untrusted_ack_halts_after_restart(self):
        original = self.handlers[9112]

        def corrupted(*args, **kwargs):
            status, result = original(*args, **kwargs)
            return status, dict(result, ack="invalid")

        self.handlers[9112] = corrupted
        self.listeners()
        approval = self.approved()
        with self.assertRaises(ExecutionError) as caught:
            self.execute(approval)
        self.assertEqual(caught.exception.effects["restart"], "unknown")
        self.assertEqual(caught.exception.effects["comment"], "not-attempted")
        with self.assertRaises(FenceError):
            self.execute(approval)
        self.assertEqual([r["path"] for r in self.records()], ["/admin/restart"])

    def test_comment_error_preserves_confirmed_restart_without_retry(self):
        self.handlers[9101] = lambda *a, **kw: (503, {"error": "unavailable"})
        self.listeners()
        approval = self.approved()
        with self.assertRaises(ExecutionError) as caught:
            self.execute(approval)
        self.assertEqual(caught.exception.effects["restart"], "confirmed")
        self.assertEqual(caught.exception.effects["comment"], "unknown")
        with self.assertRaises(FenceError):
            self.execute(approval)
        self.assertEqual([r["path"] for r in self.records()], ["/admin/restart", "/admin/comment"])
