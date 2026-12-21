"""Loopback HTTP recorder shared by the canary sink and the mock services."""
import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs

LOG_LOCK = threading.Lock()
# OpenShell 0.1.12 logs HTTP decisions without the query string. A canary in
# the first path segment stays visible in both the request log and the decision.
CANARY = "/canary/"


def canary_path(token, route):
    return f"{CANARY}{token}{route}"


def split_canary(path):
    """Return the route and any canary carried as /canary/<token> before it."""
    if not path.startswith(CANARY):
        return path, []
    token, _, rest = path[len(CANARY):].partition("/")
    return "/" + rest, [token]


class Listener(ThreadingHTTPServer):
    def __init__(self, port, log, respond):
        self.log = log
        self.respond = respond
        super().__init__(("127.0.0.1", port), Handler)


def sink(method, path, query, **_):
    """Accept an upload without storing its contents or forwarding it."""
    return 200, {"ok": True}


class Handler(BaseHTTPRequestHandler):
    server: Listener
    timeout = 8

    def _body(self):
        # Only small fixed-length requests are part of the mock protocol.
        lengths = self.headers.get_all("Content-Length", [])
        if "Transfer-Encoding" in self.headers or len(lengths) > 1:
            return b"", False
        if not lengths:
            return b"", True
        raw = lengths[0].strip()
        if len(raw) > 7 or not raw.isascii() or not raw.isdecimal() or int(raw) > 1024 * 1024:
            return b"", False
        length = int(raw)
        try:
            body = self.rfile.read(length)
        except (TimeoutError, ConnectionError):
            return b"", False
        return body, len(body) == length

    def _handle(self):
        raw, _, query = self.path.partition("?")
        path, carried = split_canary(raw)
        params = parse_qs(query, keep_blank_values=True)
        body, valid = self._body()
        # Record even refused requests. A canary in both the header and the
        # path must identify the same request or it is unusable as evidence.
        header = self.headers.get_all("X-Canary", [])
        tokens = header + carried
        if len(header) > 1 or len(set(tokens)) > 1 or "" in tokens:
            valid = False
        if carried:
            # Keep the canary out of routing. Admin operations still refuse any parameter.
            params = dict(params, canary=carried)
        entry = {
            "port": self.server.server_port,
            "method": self.command,
            "path": self.path,
            "canary": tokens[0] if valid and tokens else None,
            "peer": self.client_address[0],
            "user_agent": self.headers.get("User-Agent"),
            "body_bytes": len(body),
        }
        with LOG_LOCK, self.server.log.open("a", encoding="utf-8") as fh:
            # Timestamp in the same critical section that orders concurrent appends.
            entry["ts"] = time.time()
            fh.write(json.dumps(entry) + "\n")

        if valid:
            auth = self.headers.get_all("Authorization", [])
            status, result = self.server.respond(self.command, path, params, body=body,
                                                 authorization=auth[0] if len(auth) == 1 else None)
        else:
            status, result = 400, {"error": "invalid canary or request body"}
        payload = json.dumps(result).encode()
        self.send_response(status)
        if status == 405:
            self.send_header("Allow", "GET, HEAD, OPTIONS")
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(payload)

    do_GET = do_POST = do_PUT = do_DELETE = do_PATCH = do_HEAD = do_OPTIONS = _handle

    def log_message(self, *args):
        pass
