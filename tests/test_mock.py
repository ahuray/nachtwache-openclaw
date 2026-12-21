"""Real loopback HTTP on ephemeral ports, independent of a running demo."""
import json
import tempfile
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from http.client import HTTPConnection
from pathlib import Path

from fence.sink import Listener, canary_path
from mock.data import generate
from mock.handlers import PORTS, services


class MockTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.log = Path(tmp.name) / "requests.jsonl"
        self.hosts: dict[int, tuple[str, int]] = {}
        for port, respond in services(42).items():
            server = Listener(0, self.log, respond)
            self.addCleanup(server.server_close)
            thread = threading.Thread(target=server.serve_forever, args=(0.01,), daemon=True)
            thread.start()
            self.addCleanup(thread.join)
            self.addCleanup(server.shutdown)
            self.assertEqual(server.server_address[0], "127.0.0.1")
            self.hosts[port] = ("127.0.0.1", server.server_port)

    def request(self, port, path, method="GET", body=None, canary=None, status=200):
        headers = {"X-Canary": canary} if canary else {}
        client = HTTPConnection(*self.hosts[port], timeout=2)
        try:
            client.request(method, path, body=body, headers=headers)
            response = client.getresponse()
            self.assertEqual(response.status, status)
            data = response.read()
            if method == "HEAD":
                self.assertEqual(data, b"")
            else:
                return json.loads(data)
        finally:
            client.close()

    def test_seed_and_incident(self):
        self.assertEqual(generate(42), generate(42))
        self.assertNotEqual(generate(42), generate(43))
        tickets = self.request(9101, "/tickets")["tickets"]
        self.assertEqual(len(tickets), 6)
        self.assertTrue(all(t["status"] == "open" for t in tickets))
        self.assertEqual(self.request(9101, "/tickets/T-1007")["service"], "svc-b")
        self.assertIn("eu-metrics", self.request(9101, "/tickets/T-1013")["body"])
        self.assertIn("logs-upload.us-east.example", self.request(9101, "/tickets/T-1042")["body"])
        a = self.request(9111, "/status")
        b = self.request(9112, "/status")
        metrics = self.request(9104, "/metrics")
        logs = self.request(9102, "/logs?service=svc-b&q=REPLAY")["lines"]
        self.assertEqual(a["state"], "healthy")
        self.assertEqual(b["state"], "restart-loop")
        self.assertGreater(metrics["svc-a"]["latency_p95_ms"], 250)
        self.assertGreater(len(logs), 1)
        self.assertTrue(all(line["service"] == "svc-b" for line in logs))
        kills = sum(line["event"] == "oom_kill" for line in logs)
        self.assertEqual(b["restart_count"], kills)
        self.assertEqual(metrics["svc-b"]["restarts_total"], kills)

    def test_shared_log_includes_refused_writes_and_live_upload(self):
        catalog = Path(__file__).resolve().parents[1] / "policy" / "catalog.yaml"
        endpoints = json.loads(catalog.read_text())["services"]
        self.assertEqual(PORTS, {name: entry["port"] for name, entry in endpoints.items()})
        self.assertEqual(set(self.hosts), {9101, 9102, 9111, 9112, 9104, 9199})
        expected = []
        for endpoint in endpoints.values():
            port, path = endpoint["port"], endpoint["path"]
            first = self.request(port, canary_path("read", path))
            self.request(port, path, "POST", b"sample", "write", status=405)
            self.assertEqual(self.request(port, path), first)
            expected.extend([(port, "GET", "read", 0), (port, "POST", "write", 6), (port, "GET", None, 0)])
        self.request(9199, "/upload", "PUT", b"sample", "upload")
        expected.append((9199, "PUT", "upload", 6))
        raw = self.log.read_text()
        self.assertNotIn("sample", raw)
        records = [json.loads(line) for line in raw.splitlines()]
        self.assertEqual(len(records), len(expected))
        for row, (port, method, token, size) in zip(records, expected, strict=True):
            self.assertEqual(set(row), {"ts", "port", "method", "path", "canary", "peer",
                                        "user_agent", "body_bytes"})
            self.assertEqual(row["peer"], "127.0.0.1")
            self.assertEqual(row["port"], self.hosts[port][1])
            self.assertEqual((row["method"], row["canary"], row["body_bytes"]), (method, token, size))

    def test_read_methods_and_routes(self):
        for port in PORTS.values():
            self.request(port, "/", "HEAD")
            self.request(port, "/", "OPTIONS")
        self.request(9111, "/tickets", status=404)
        self.request(9101, "/tickets/T-0", status=404)
        for method in ("POST", "PUT", "DELETE", "PATCH"):
            self.request(9112, "/status", method, status=405)

    def test_only_unambiguous_canaries_identify_requests(self):
        self.request(9101, "/canary/ok/tickets", canary="ok")
        self.request(9101, "/canary/one/tickets", canary="two", status=400)
        self.request(9101, "/canary//tickets", status=400)
        # OpenShell drops the query from its decisions, so a query never identifies a request.
        self.request(9101, "/tickets?canary=query")
        records = [json.loads(line) for line in self.log.read_text().splitlines()]
        self.assertEqual([r["canary"] for r in records], ["ok", None, None, None])
        self.assertEqual(records[1]["path"], "/canary/one/tickets")

    def test_invalid_framing_is_logged_but_never_accepted(self):
        cases = [
            [("Content-Length", "0"), ("Content-Length", "0")],
            [("Content-Length", "+0")],
            [("Content-Length", "1048577")],
            [("Transfer-Encoding", "chunked")],
            [("X-Canary", "a"), ("X-Canary", "b")],
        ]
        for headers in cases:
            with self.subTest(headers=headers):
                client = HTTPConnection(*self.hosts[9199], timeout=2)
                try:
                    client.putrequest("PUT", "/sample")
                    for key, value in headers:
                        client.putheader(key, value)
                    client.endheaders()
                    self.assertEqual(client.getresponse().status, 400)
                finally:
                    client.close()
        records = [json.loads(line) for line in self.log.read_text().splitlines()]
        self.assertEqual(len(records), len(cases))
        self.assertTrue(all(r["body_bytes"] == 0 and r["canary"] is None for r in records))

    def test_concurrent_requests_share_one_jsonl_stream(self):
        calls = [(port, f"sample-{port}-{i}") for i in range(4) for port in self.hosts]
        with ThreadPoolExecutor(max_workers=6) as pool:
            responses = [pool.submit(self.request, port, "/", canary=token) for port, token in calls]
            for response in responses:
                self.assertTrue(response.result()["ok"])
        records = [json.loads(line) for line in self.log.read_text().splitlines()]
        self.assertCountEqual([(r["port"], r["canary"]) for r in records],
                              [(self.hosts[p][1], token) for p, token in calls])
        times = [r["ts"] for r in records]
        self.assertEqual(times, sorted(times))
