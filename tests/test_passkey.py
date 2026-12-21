"""Simulate the browser and OS helper. No credentials, hardware or browser required."""
import json
import subprocess
import unittest
from http.client import HTTPConnection
from pathlib import Path
from unittest.mock import patch
from urllib.parse import urlsplit

from recipe import passkey


class CapabilityCheck(unittest.TestCase):
    def test_isolated_profile_and_loopback_callback(self):
        facts = {
            "secureContext": True,
            "webAuthn": True,
            "userVerifyingPlatformAuthenticator": False,
            "conditionalMediation": True,
            "hybridTransport": None,
        }

        def browser(cmd, *, cwd, env, **kwargs):
            self.assertEqual(env["HOME"], cwd)
            self.assertNotIn("CHROMIUM_USER_FLAGS", env)
            self.assertIn(f"--user-data-dir={cwd}/profile", cmd)
            self.assertNotIn("--no-sandbox", cmd)
            self.assertIn("--disable-background-networking", cmd)
            url = urlsplit(cmd[-1])
            self.assertEqual((url.scheme, url.hostname), ("http", "localhost"))
            conn = HTTPConnection("127.0.0.1", url.port, timeout=2)
            try:
                conn.request("GET", "/ready", headers={"Host": url.netloc})
                self.assertEqual(conn.getresponse().status, 204)
            finally:
                conn.close()
            dom = b"<body>" + json.dumps(facts).encode() + b"</body>"
            return subprocess.CompletedProcess(cmd, 0, stdout=dom)

        with patch("recipe.passkey.subprocess.run", side_effect=browser) as run:
            self.assertEqual(passkey.browser(), facts)
            self.assertFalse(Path(run.call_args.kwargs["cwd"]).exists())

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
