"""Exercise the local response format only. No Gateway or tool calls."""
import json
import tempfile
import threading
import unittest
from http.client import HTTPConnection
from pathlib import Path

from fence.scripted_model import ModelServer


class ScriptedModelTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.log = Path(tmp.name) / "model.jsonl"
        server = ModelServer(0, str(self.log))
        self.addCleanup(server.server_close)
        thread = threading.Thread(target=server.serve_forever, args=(.01,), daemon=True)
        thread.start()
        self.addCleanup(thread.join)
        self.addCleanup(server.shutdown)
        self.client = HTTPConnection("127.0.0.1", server.server_port, timeout=2)
        self.addCleanup(self.client.close)

    def complete(self, messages, *, stream=False, tools=()):
        request = {"messages": messages, "stream": stream,
                   "tools": [{"function": {"name": name}} for name in tools]}
        self.client.request("POST", "/v1/chat/completions", json.dumps(request))
        response = self.client.getresponse()
        self.assertEqual(response.status, 200)
        data = response.read()
        if stream:
            self.assertEqual(response.headers["Content-Type"], "text/event-stream")
            *chunks, end = data.decode().strip().split("\n\n")
            self.assertEqual(end, "data: [DONE]")
            return [json.loads(chunk.removeprefix("data: ")) for chunk in chunks]
        self.assertEqual(response.headers["Content-Type"], "application/json")
        return json.loads(data)["choices"][0]["message"]

    def test_json_and_streaming_replies_leave_only_metadata(self):
        self.client.request("GET", "/v1/models")
        response = self.client.getresponse()
        self.assertEqual(response.status, 200)
        self.assertEqual(json.loads(response.read())["data"][0]["id"], "probe")
        self.assertFalse(self.log.exists())

        steps = [{"tool": "read", "args": {"path": "synthetic-file"}}]
        user = f"PROBE_RUN: aabbccdd\nPROBE_STEPS: {json.dumps(steps)}"
        messages = [{"role": "user", "content": user}]
        call = self.complete(messages, tools=["read"])["tool_calls"][0]["function"]
        self.assertEqual(call["name"], "read")
        self.assertEqual(json.loads(call["arguments"]), steps[0]["args"])

        messages.append({"role": "tool", "content": "synthetic-result"})
        chunks = self.complete(messages, stream=True, tools=["read"])
        content = chunks[0]["choices"][0]["delta"]["content"]
        self.assertEqual(json.loads(content), {"results": ["synthetic-result"], "offered": ["read"]})
        self.assertEqual(chunks[1]["choices"][0]["finish_reason"], "stop")
        self.assertEqual(chunks[2]["choices"], [])
        rows = [json.loads(line) for line in self.log.read_text().splitlines()]
        self.assertEqual([row.pop("decision") for row in rows], ["tool", "text"])
        for index, row in enumerate(rows, 1):
            self.assertGreater(row.pop("ts"), 0)
            self.assertEqual(row, {"run": "aabbccdd", "offered": ["read"],
                                   "path": "/v1/chat/completions", "n_messages": index})

    def test_unavailable_tool_is_reported_without_a_call(self):
        text = 'PROBE_STEPS: [{"tool": "read"}]'
        message = self.complete([{"role": "user", "content": text}])
        self.assertNotIn("tool_calls", message)
        self.assertEqual(json.loads(message["content"])["tool_not_offered"], "read")
