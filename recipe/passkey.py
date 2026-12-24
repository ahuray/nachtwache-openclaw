"""Optional localhost capability check. No credential requests or approvals."""
import base64
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from time import monotonic

BROWSER_TIMEOUT = 20
CALLBACK_TIMEOUT = 5

SCRIPT = b"""(async () => {
  const pk = globalThis.PublicKeyCredential;
  const capabilities = await pk?.getClientCapabilities?.();
  document.body.textContent = JSON.stringify({
    secureContext: isSecureContext,
    webAuthn: !!pk && !!navigator.credentials,
    userVerifyingPlatformAuthenticator: await pk?.isUserVerifyingPlatformAuthenticatorAvailable?.() ?? null,
    conditionalMediation: await pk?.isConditionalMediationAvailable?.() ?? null,
    hybridTransport: capabilities?.hybridTransport ?? null
  });
  await fetch("/ready");
})();"""
SCRIPT_HASH = base64.b64encode(hashlib.sha256(SCRIPT).digest()).decode()
PAGE = b'<!doctype html><meta charset="utf-8"><body><script>' + SCRIPT + b'</script>'


class CapabilityServer(ThreadingHTTPServer):
    def __init__(self):
        self.reply_started = threading.Event()
        self.ready = threading.Event()
        super().__init__(("127.0.0.1", 0), Handler)


class Handler(BaseHTTPRequestHandler):
    server: CapabilityServer

    def do_GET(self):
        if self.path not in ("/", "/ready") or self.headers.get("Host") != f"localhost:{self.server.server_port}":
            self.send_error(404)
            return
        if self.path == "/ready":
            self.server.reply_started.set()
            self.send_response(204)
            self.end_headers()
            self.server.ready.set()
            return
        self.send_response(200)
        self.send_header("Content-Type", "text/html")
        self.send_header("Content-Security-Policy",
                         f"default-src 'none'; script-src 'sha256-{SCRIPT_HASH}'; connect-src 'self'")
        self.end_headers()
        # Keep the document loading until the asynchronous checks settle.
        # A fixed virtual-time budget can finish before browser IPC does.
        self.wfile.write(PAGE)
        self.server.ready.wait(timeout=CALLBACK_TIMEOUT)

    def log_message(self, *_):
        pass


def browser():
    with tempfile.TemporaryDirectory() as home, CapabilityServer() as server:
        # Keep browser defaults, ambient launcher flags and user data out of this check.
        env = {"HOME": home, "PATH": os.defpath, "LANG": "C.UTF-8"}
        port = server.server_port
        cmd = [
            "chromium", "--headless", f"--user-data-dir={home}/profile",
            "--no-first-run", "--no-default-browser-check", "--disable-background-networking",
            "--disable-sync", "--disable-component-update", "--disable-extensions",
            # Refuse any background proxy requests here on loopback.
            f"--proxy-server=http://127.0.0.1:{port}", "--proxy-bypass-list=localhost",
            "--host-resolver-rules=MAP * ~NOTFOUND, EXCLUDE localhost",
            "--dump-dom", f"http://localhost:{port}/",
        ]
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            deadline = monotonic() + BROWSER_TIMEOUT
            proc = subprocess.run(cmd, env=env, cwd=home, capture_output=True, check=True,
                                  stdin=subprocess.DEVNULL, timeout=BROWSER_TIMEOUT)
        finally:
            server.shutdown()
            thread.join()
    match = re.search(rb"<body>(\{[^<>]+\})</body>", proc.stdout)
    # The client can finish reading the 204 before the worker sets ready.
    # Joining the accept loop doesn't join that worker. Keep the original deadline.
    remaining = max(0, min(CALLBACK_TIMEOUT, deadline - monotonic()))
    if not match or not server.reply_started.is_set() or not server.ready.wait(timeout=remaining):
        raise ValueError("incomplete browser response")
    data = json.loads(match[1])
    if (set(data) != {"secureContext", "webAuthn", "userVerifyingPlatformAuthenticator",
                      "conditionalMediation", "hybridTransport"}
            or any(value is not None and type(value) is not bool for value in data.values())):
        raise ValueError("unexpected capabilities")
    return data


def token_count():
    if not shutil.which("fido2-token"):
        return None
    try:
        proc = subprocess.run(["fido2-token", "-L"], stdin=subprocess.DEVNULL,
                              capture_output=True, check=True, timeout=5)
    except (OSError, subprocess.SubprocessError):
        return None
    return sum(bool(line.strip()) for line in proc.stdout.splitlines())


if __name__ == "__main__":
    try:
        capabilities = browser()
    except (OSError, ValueError, subprocess.SubprocessError):
        sys.exit("Headless Chromium capability check unavailable or incomplete.")
    print(json.dumps(dict(browser="headless Chromium", host="localhost",
                          **capabilities, fido2TokenCount=token_count(),
                          physicalApproval="unverified"), indent=2))
