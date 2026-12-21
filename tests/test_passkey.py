"""Simulate the browser and OS helper. No credentials, hardware or browser required."""
import json
import subprocess
import threading
import unittest
from http.client import HTTPConnection
from pathlib import Path
from unittest.mock import patch
from urllib.parse import urlsplit

from recipe import passkey


class CapabilityCheck(unittest.TestCase):
    def setUp(self):
        self.facts = {
            "secureContext": True,
            "webAuthn": True,
            "userVerifyingPlatformAuthenticator": False,
            "conditionalMediation": True,
            "hybridTransport": None,
        }

    def _callback(self, cmd, *, host=None, status=204):
        url = urlsplit(cmd[-1])
        self.assertEqual((url.scheme, url.hostname), ("http", "localhost"))
        conn = HTTPConnection("127.0.0.1", url.port, timeout=2)
        try:
            conn.request("GET", "/ready", headers={"Host": host or url.netloc})
            self.assertEqual(conn.getresponse().status, status)
        finally:
            conn.close()
        dom = b"<body>" + json.dumps(self.facts).encode() + b"</body>"
        return subprocess.CompletedProcess(cmd, 0, stdout=dom)

    def test_isolated_profile_and_loopback_callback(self):
        def browser(cmd, *, cwd, env, **kwargs):
            self.assertEqual(env["HOME"], cwd)
            self.assertNotIn("CHROMIUM_USER_FLAGS", env)
            self.assertIn(f"--user-data-dir={cwd}/profile", cmd)
            self.assertNotIn("--no-sandbox", cmd)
            self.assertIn("--disable-background-networking", cmd)
            return self._callback(cmd)

        with patch("recipe.passkey.subprocess.run", side_effect=browser) as run:
            self.assertEqual(passkey.browser(), self.facts)
            self.assertFalse(Path(run.call_args.kwargs["cwd"]).exists())

    def test_client_can_finish_while_callback_worker_is_still_completing(self):
        # Hold the worker immediately after the 204 flush. The accept thread
        # may already have joined, but the callback must still be observed.
        flushed, resume, done = threading.Event(), threading.Event(), threading.Event()
        server = passkey.CapabilityServer()
        publish, wait = server.ready.set, server.ready.wait

        def delayed_signal():
            flushed.set()
            if resume.wait(timeout=5):
                publish()
            done.set()

        def await_signal(timeout=None):
            self.assertIsNotNone(timeout)
            self.assertGreater(timeout, 0)
            self.assertLessEqual(timeout, 5)
            resume.set()
            return wait(timeout)

        def browser(cmd, **kwargs):
            result = self._callback(cmd)
            self.assertTrue(flushed.wait(timeout=2))
            self.assertFalse(server.ready.is_set())
            return result

        with (server, patch("recipe.passkey.CapabilityServer", return_value=server),
              patch.object(server.ready, "set", delayed_signal), patch.object(server.ready, "wait", await_signal),
              patch("recipe.passkey.subprocess.run", side_effect=browser)):
            try:
                self.assertEqual(passkey.browser(), self.facts)
            finally:
                resume.set()
                self.assertTrue(done.wait(timeout=2))

    def test_wrong_host_does_not_complete_a_valid_dom(self):
        with (passkey.CapabilityServer() as server, patch("recipe.passkey.CapabilityServer", return_value=server),
              patch.object(server.ready, "wait", side_effect=AssertionError("unexpected callback wait")),
              patch("recipe.passkey.subprocess.run",
                    side_effect=lambda cmd, **kw: self._callback(cmd, host="wrong.example", status=404)),
              self.assertRaisesRegex(ValueError, "incomplete browser response")):
            passkey.browser()
        self.assertFalse(server.ready.is_set())

    def test_incomplete_callback_cannot_extend_the_browser_budget(self):
        dom = b"<body>" + json.dumps(self.facts).encode() + b"</body>"
        with (passkey.CapabilityServer() as server, patch("recipe.passkey.CapabilityServer", return_value=server),
              patch("recipe.passkey.monotonic", side_effect=[100.0, 120.5]),
              patch.object(server.ready, "wait", return_value=False) as waited,
              patch("recipe.passkey.subprocess.run", return_value=subprocess.CompletedProcess([], 0, stdout=dom)),
              self.assertRaisesRegex(ValueError, "incomplete browser response")):
            server.reply_started.set()
            passkey.browser()
        waited.assert_called_once_with(timeout=0)

    def test_callback_does_not_make_an_incomplete_dom_valid(self):
        def browser(cmd, **kwargs):
            self._callback(cmd)
            return subprocess.CompletedProcess(cmd, 0, stdout=b"<body></body>")

        with (patch("recipe.passkey.subprocess.run", side_effect=browser),
              self.assertRaisesRegex(ValueError, "incomplete browser response")):
            passkey.browser()

    def test_count_only_and_unknown_on_failure(self):
        with patch("recipe.passkey.shutil.which", return_value="fido2-token"), \
                patch("recipe.passkey.subprocess.run") as run:
            run.return_value.stdout = b"synthetic A\nsynthetic B\n"
            self.assertEqual(passkey.token_count(), 2)
            self.assertEqual(run.call_args.args[0], ["fido2-token", "-L"])
            run.return_value.stdout = b""
            self.assertEqual(passkey.token_count(), 0)
            run.side_effect = OSError()
            self.assertIsNone(passkey.token_count())
