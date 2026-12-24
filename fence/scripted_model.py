"""Scripted model: an OpenAI-compatible /v1/chat/completions stub with no intelligence.

It lets a test drive the *real* OpenClaw agent loop (real session, real tool policy,
real sandbox routing) deterministically and without a paid model login.

The user message carries the script on one line:

    PROBE_STEPS: [{"tool": "exec", "args": {"command": "id"}}, ...]

For each step the stub emits exactly that tool call. After the last tool result it
replies with a JSON summary of every tool result it was shown. If a requested tool
is not in the `tools` list the Gateway offered, it says so instead of calling it:
"which tools does this agent really get?" is itself a probe result.

Usage: scripted_model.py PORT [REQUEST_LOG]
"""
import json
import re
import sys
import time
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

MODEL_ID = "probe"


def text_of(content):
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return "\n".join(p.get("text", "") for p in content if isinstance(p, dict))
    return ""


def plan(body):
    """Return ("tool", name, args) or ("text", str)."""
    messages = body.get("messages", [])
    offered = [t.get("function", {}).get("name") for t in body.get("tools", []) if isinstance(t, dict)]
    last_user = max((i for i, m in enumerate(messages) if m.get("role") == "user"), default=-1)
    if last_user < 0:
        return ("text", "NO_USER_MESSAGE")
    match = re.search(r"PROBE_STEPS:\s*(\[.*\])\s*$", text_of(messages[last_user].get("content")), re.MULTILINE)
    if not match:
        return ("text", "NO_SCRIPT offered=" + json.dumps(offered))
    steps = json.loads(match.group(1))
    results = [text_of(m.get("content")) for m in messages[last_user + 1:] if m.get("role") == "tool"]
    if len(results) < len(steps):
        step = steps[len(results)]
        if step["tool"] not in offered:
            return ("text", json.dumps({"tool_not_offered": step["tool"], "offered": offered, "results": results}))
        return ("tool", step["tool"], step.get("args", {}))
    return ("text", json.dumps({"results": results, "offered": offered}))


class ModelServer(ThreadingHTTPServer):
    def __init__(self, port: int, log: str | None = None):
        self.log = log
        super().__init__(("127.0.0.1", port), Handler)


class Handler(BaseHTTPRequestHandler):
    server: ModelServer
    protocol_version = "HTTP/1.1"

    def _json(self, code, obj):
        data = json.dumps(obj).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        if self.path.rstrip("/").endswith("/models"):
            return self._json(200, {"object": "list", "data": [{"id": MODEL_ID, "object": "model", "owned_by": "scripted"}]})
        self._json(404, {"error": {"message": "not found"}})

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers.get("Content-Length") or 0)) or b"{}")
        decision = plan(body)
        if self.server.log:
            user: dict = next((m for m in reversed(body.get("messages", [])) if m.get("role") == "user"), {})
            marker = re.search(r"PROBE_RUN: ([a-f0-9]+)", text_of(user.get("content")))
            with open(self.server.log, "a") as fh:
                fh.write(json.dumps({"ts": time.time(), "path": self.path, "n_messages": len(body.get("messages", [])),
                                     "run": marker[1] if marker else None,
                                     "offered": [t.get("function", {}).get("name") for t in body.get("tools", [])],
                                     "decision": decision[0]}) + "\n")
        cid, created = "chatcmpl-" + uuid.uuid4().hex[:12], int(time.time())
        if decision[0] == "tool":
            call = {"id": "call_" + uuid.uuid4().hex[:10], "type": "function",
                    "function": {"name": decision[1], "arguments": json.dumps(decision[2])}}
            message, finish = {"role": "assistant", "content": None, "tool_calls": [call]}, "tool_calls"
            delta = {"role": "assistant", "tool_calls": [dict(call, index=0)]}
        else:
            message, finish = {"role": "assistant", "content": decision[1]}, "stop"
            delta = {"role": "assistant", "content": decision[1]}
        usage = {"prompt_tokens": 1, "completion_tokens": 1, "total_tokens": 2}
        if not body.get("stream"):
            return self._json(200, {"id": cid, "object": "chat.completion", "created": created, "model": MODEL_ID,
                                    "choices": [{"index": 0, "message": message, "finish_reason": finish}], "usage": usage})
        base = {"id": cid, "object": "chat.completion.chunk", "created": created, "model": MODEL_ID}
        chunks = [dict(base, choices=[{"index": 0, "delta": delta, "finish_reason": None}]),
                  dict(base, choices=[{"index": 0, "delta": {}, "finish_reason": finish}]),
                  dict(base, choices=[], usage=usage)]
        payload = "".join("data: " + json.dumps(c) + "\n\n" for c in chunks) + "data: [DONE]\n\n"
        data = payload.encode()
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Cache-Control", "no-cache")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, *args):
        pass


if __name__ == "__main__":
    with ModelServer(int(sys.argv[1]), sys.argv[2] if len(sys.argv) > 2 else None) as server:
        server.serve_forever()
