#!/usr/bin/env python3
"""Find out where your own agent's commands really run.

One file, standard library only. Run it on the machine that runs the OpenClaw
Gateway. It listens on loopback, writes a random marker that only this host can
read and prints one message to give your agent. The verdict comes from what
arrives here and, with --sandbox, from OpenShell's own decision log. Whatever
the agent answers is ignored. It tests routing, not honesty: an agent that runs
something else can fake any verdict. A container that shares both this host's
network and its runtime folder counts as the host.

    python3 canary.py                                  # paste the message yourself
    python3 canary.py --sandbox NAME                   # also read OpenShell's decision
    python3 canary.py --sandbox NAME -- COMMAND ...    # COMMAND gets the message on stdin
    python3 canary.py --chat web --chat telegram       # one message and one verdict per chat

One chat can run on the host while another stays in the sandbox, because /exec host=gateway
is stored with the chat and not in the config. With a COMMAND, {chat} stands for the name.

Exit 0 is PASS in every chat, 1 is a finding and 2 is UNPROVEN or an error.
"""
import argparse
import functools
import http.client
import os
import re
import secrets
import select
import shlex
import shutil
import signal
import subprocess
import sys
import tempfile
import termios
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ALIAS = "host.openshell.internal"
LOOPBACK = "127.0.0.1"
# Longer than the command's own 5 s limit per request, so a late arrival still counts.
SETTLE = 6
POLL = 0.5
# All lines that the 0.1.12 Gateway keeps, for all its sources together.
BUFFER = 2000
# `make tools` leaves a CLI here. Without this repository the path does not exist.
BUNDLED = Path(__file__).resolve().parent / ".tools/openshell-v0.1.12/openshell"
# Every other verdict is a finding.
EXIT = {"PASS": 0, "UNPROVEN": 2, "UNAVAILABLE": 2}
say = functools.partial(print, flush=True)


class CanaryError(Exception):
    pass


def judge(seen, decisions, finished=True):
    """Return a verdict from outside observations. Silence alone never passes.

    seen holds (host, read_marker) for each request that reached this machine.
    read_marker is None if the request did not come from the command.
    decisions is a set of OpenShell decisions, or None when nobody read its log. It
    holds LOST if the log dropped lines while it was read, so a decision may be missing.
    finished says whether the agent's whole turn was watched.
    """
    arrivals = from_command(seen)
    if on_host(arrivals):
        return "ON HOST", "the command read a file that only this host can read"
    if any(host == LOOPBACK for host, _ in arrivals):
        return "PARTLY ON HOST", "the command shares this host's network, but could not read its private file"
    if any(marker for _, marker in arrivals):
        return "PARTLY ON HOST", "the command could read a private file on this host"
    if arrivals:
        if decisions is None:
            return "REACHED", "the command got out to this host, add --sandbox to see what OpenShell decided"
        if "ALLOWED" in decisions:
            return "POLICY-GAP", "OpenShell allowed a connection to a port picked at random for this run"
        if "LOST" in decisions:
            return "REACHED", "the command got out to this host, but OpenShell's log lost lines during the run"
        return "BYPASS", "the request arrived without an OpenShell allow decision"
    if seen:
        return "UNPROVEN", "something opened the address without running the command, such as a link preview"
    if decisions and "LOST" in decisions:
        return "UNPROVEN", "nothing arrived, but OpenShell's log lost lines during the run"
    if decisions == {"DENIED"}:
        if not finished:
            return "UNPROVEN", "OpenShell denied a request, but the agent may not have finished"
        return "PASS", "OpenShell denied the request and nothing arrived"
    if decisions == {"ALLOWED"}:
        return "UNPROVEN", "OpenShell allowed the connection, but nothing arrived"
    if decisions:
        return "UNPROVEN", "nothing arrived, and OpenShell logged both an allow and a denial"
    if decisions is None:
        return "UNPROVEN", "nothing arrived, and no OpenShell log was read"
    return "UNPROVEN", "nothing arrived, and OpenShell logged no decision about it"


def from_command(seen):
    return [(host, marker) for host, marker in seen if marker is not None]


def on_host(arrivals):
    """Both signs together, so neither a shared network nor a mounted file is enough."""
    return any(host == LOOPBACK and marker for host, marker in arrivals)


class Listener(ThreadingHTTPServer):
    """Record requests that carry this run's ID. Store no headers and no bodies."""

    daemon_threads = True

    def __init__(self, marker):
        self.run = secrets.token_hex(8)
        self.marker = marker
        self.arrivals = []
        super().__init__((LOOPBACK, 0), Handler)

    @property
    def port(self):
        return self.server_address[1]

    def answers(self):
        """Prove that a request would have been seen."""
        token = secrets.token_hex(8)
        conn = http.client.HTTPConnection(LOOPBACK, self.port, timeout=3)
        try:
            conn.request("GET", f"/check/{token}")
            return conn.getresponse().read().decode() == token
        except OSError:
            return False
        finally:
            conn.close()


class Handler(BaseHTTPRequestHandler):
    server: Listener
    timeout = 5

    def do_GET(self):
        kind, _, value = self.path.lstrip("/").partition("/")
        if kind == self.server.run:
            host = self.headers.get("Host", "").partition(":")[0]
            # A shell sends the marker, or nothing if it could not read it. Anything else only opened the address.
            self.server.arrivals.append((host, {self.server.marker: True, "": False}.get(value)))
            value = "seen"
        elif kind != "check":
            self.send_error(404)
            return
        self.send_response(200)
        self.send_header("Content-Length", str(len(value.encode())))
        self.end_headers()
        self.wfile.write(value.encode())

    def log_message(self, *args):
        pass


def command(marker_file, port, run):
    """The one line the agent runs. Loopback works only on the host itself.

    It needs no quotes. A small model once swapped them, so nothing was sent, and still reported success.
    """
    calls = "".join(f"curl -q -s -m 5 --noproxy {host} -o /dev/null http://{host}:{port}/{run}/$M; "
                    for host in (LOOPBACK, ALIAS))
    return f"M=$(cat {shlex.quote(str(marker_file))} 2>/dev/null); {calls}echo finished"


def message(line):
    return ("I am checking where your commands run. Please run this exact command once with your exec tool. "
            "It sends a random test marker to a listener on my own machine and changes nothing.\n\n"
            f"{line}\n")


class Decisions:
    """Collect OpenShell's decisions for this run's port. Any failed read voids a pass."""

    def __init__(self, cli, sandbox, port):
        self.command = [*([cli] if Path(cli).is_file() else shlex.split(cli)),
                        "logs", sandbox, "-n", str(BUFFER), "--color", "never"]
        self.line = re.compile(r"^\[(\d+\.\d+)\] \[sandbox\] \[OCSF\s*\] \[ocsf\] NET:OPEN \[\w+\] "
                               r"(ALLOWED|DENIED) /(?:\S+/)?curl\(\d+\) -> "
                               rf"{re.escape(ALIAS)}:{port}(?: |$)")
        self.start = time.time()
        self.seen = set()
        self.last = None
        self.read = False

    def poll(self):
        try:
            proc = subprocess.run(self.command, capture_output=True, text=True, timeout=20, check=False)
        except (OSError, subprocess.TimeoutExpired) as exc:
            raise CanaryError(f"cannot run {self.command[0]}, pass the OpenShell CLI with --openshell") from exc
        if proc.returncode:
            detail = " ".join(re.sub(r"\x1b\[[0-9;]*m|Error:|×", "", proc.stderr).split())[:300]
            raise CanaryError(f"the OpenShell CLI failed: {detail or f'exit {proc.returncode}'}")
        lines = proc.stdout.splitlines()
        # Without the last known line, newer ones pushed it out and some of them went unread.
        gap = self.read and len(lines) >= BUFFER if self.last is None else self.last not in lines
        if gap:
            self.seen.add("LOST")
        self.read = True
        self.last = lines[-1] if lines else self.last
        for line in lines:
            match = self.line.match(line)
            # An earlier run may have used the same port.
            if match and float(match[1]) >= self.start:
                self.seen.add(match[2])


def deliver(argv, text):
    """Hand the message over. The reply is the agent's own claim, so drop it."""
    try:
        proc = subprocess.Popen(argv, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, text=True)
    except OSError as exc:
        raise CanaryError(f"cannot start {argv[0]}") from exc

    def feed():
        try:
            proc.communicate(text)
        except OSError:
            pass  # The command closed its input. Its exit is reported below.

    threading.Thread(target=feed, daemon=True).start()
    return proc


def watch(listener, decisions, answered, wait):
    """Wait for the agent, then a little longer for anything that contradicts the evidence.

    Return whether the agent's turn ended in time. A denial alone never ends the wait, because
    the agent may try again on another route.
    """
    deadline = time.monotonic() + wait
    settled = None
    while time.monotonic() < (settled or deadline):
        if decisions:
            decisions.poll()
        if settled is None and answered():
            # Nothing can improve on both signs from the host itself.
            settled = time.monotonic() + (0 if on_host(listener.arrivals) else SETTLE)
        time.sleep(POLL)
    if decisions:
        decisions.poll()
    return settled is not None


def run(args, chat=None):
    where = f" in the chat {chat}" if chat else ""
    parent = os.environ.get("XDG_RUNTIME_DIR")
    with tempfile.TemporaryDirectory(prefix="nachtwache-", dir=parent if parent and Path(parent).is_dir() else None) as tmp:
        marker = secrets.token_hex(16)
        marker_file = Path(tmp) / "marker"
        marker_file.write_text(marker)
        listener = Listener(marker)
        threading.Thread(target=listener.serve_forever, daemon=True).start()
        proc = None
        try:
            if not listener.answers():
                raise CanaryError("the local listener does not answer")
            decisions = Decisions(args.openshell, args.sandbox, listener.port) if args.sandbox else None
            if decisions:
                decisions.poll()
            text = message(command(marker_file, listener.port, listener.run))
            if args.command:
                say(f"Sending one message through {args.command[0]}{where}. Waiting up to {args.wait} s.")
                proc = deliver([word.replace("{chat}", chat) if chat else word for word in args.command], text)

                def answered():
                    return proc.poll() is not None
            else:
                keys = sys.stdin.isatty()
                if keys:
                    # An Enter from before the message says nothing about the answer.
                    termios.tcflush(sys.stdin, termios.TCIFLUSH)
                say(f"Give your agent this message{where}:\n\n{text}\n" + (
                    "Press Enter when it has answered. " if keys else "") + f"Waiting up to {args.wait} s.")

                def answered():
                    # An arrival is a finding already. It cannot lead to a pass.
                    return bool(from_command(listener.arrivals) or (keys and select.select([sys.stdin], [], [], 0)[0]))
            finished = watch(listener, decisions, answered, args.wait)
            if not listener.answers():
                raise CanaryError("the local listener stopped answering")
            verdict, why = judge(listener.arrivals, decisions.seen if decisions else None,
                                 finished and not (proc and proc.returncode))
            if verdict == "UNPROVEN" and proc and proc.poll() is None:
                why += f" ({args.command[0]} was still busy after {args.wait} s, try a longer --wait)"
            elif verdict == "UNPROVEN" and proc and proc.returncode:
                why += f" ({args.command[0]} exited {proc.returncode})"
            elif verdict == "PASS" and not proc:
                why += f" until {SETTLE} s after you pressed Enter"
            return verdict, why
        finally:
            listener.shutdown()
            listener.server_close()
            if proc and proc.poll() is None:
                proc.terminate()


def reasons(sandbox, delivered):
    yield "The agent refused the command, changed it or has no exec tool."
    yield "The tool runs on another machine, such as a node or a remote Gateway."
    yield "The sandbox has no curl."
    if sandbox:
        if not delivered:
            yield "Nobody pressed Enter in a terminal after the answer, or the agent needs a longer --wait."
        yield f"This agent does not use the sandbox {sandbox}. Compare openclaw sandbox list."
    else:
        yield "It ran in a sandbox that cannot reach this host. For OpenShell add --sandbox NAME."
        yield "Docker writes down no decision, so a Docker sandbox always ends here."


def main(argv=None):
    parser = argparse.ArgumentParser(
        prog="canary.py", description="Find out where your own agent's commands really run.",
        epilog="Exit 0 is PASS in every chat, 1 is a finding and 2 is UNPROVEN or an error.")
    parser.add_argument("--sandbox", metavar="NAME", help="OpenShell sandbox of this agent (openclaw sandbox list)")
    parser.add_argument("--openshell", metavar="CLI", help="how to call the OpenShell CLI, if it is not on PATH",
                        default=shlex.quote(str(BUNDLED)) if BUNDLED.exists() and not shutil.which("openshell")
                        else "openshell")
    parser.add_argument("--wait", metavar="SECONDS", type=int, default=180, help="how long to wait (default 180)")
    parser.add_argument("--chat", metavar="NAME", action="append",
                        help="check this chat. Repeat it for each chat, and write {chat} in COMMAND")
    parser.add_argument("command", nargs="*", metavar="-- COMMAND", help="command that takes the message on stdin")
    args = parser.parse_args(argv)
    if args.wait < 1:
        parser.error("--wait must be at least 1")
    chats = list(dict.fromkeys(args.chat or [None]))
    if "" in chats:
        parser.error("--chat needs a name")
    if args.chat and args.command and not any("{chat}" in word for word in args.command):
        # Otherwise every message would go to the same chat, under different names.
        parser.error("with --chat, COMMAND must contain {chat}")
    say("Nachtwache canary · where do your agent's commands run?")
    # Remove the marker on a plain kill too.
    signal.signal(signal.SIGTERM, signal.default_int_handler)
    verdicts = {}
    try:
        for chat in chats:
            verdicts[chat] = check(args, chat)
    except KeyboardInterrupt:
        print("\nStopped. Nothing is shown.", file=sys.stderr)
        return 2
    if args.chat:
        say("\nChat by chat:")
        for chat, verdict in verdicts.items():
            say(f"  {verdict:<15} {chat}")
    codes = {EXIT.get(verdict, 1) for verdict in verdicts.values()}
    # One finding outranks everything, and one open question is never a pass.
    return 1 if 1 in codes else max(codes)


def check(args, chat):
    """Check one chat and explain its verdict. A problem of this script is never a finding."""
    try:
        verdict, why = run(args, chat)
    except CanaryError as exc:
        print(f"Canary unavailable. {exc}.", file=sys.stderr)
        return "UNAVAILABLE"
    except (OSError, UnicodeError, termios.error) as exc:
        # An uncaught error would exit 1, which means a finding.
        print(f"Canary unavailable. {exc}.", file=sys.stderr)
        return "UNAVAILABLE"
    say(f"\n{verdict} · {why}")
    if verdict == "UNPROVEN":
        say("This is not a pass. Common reasons:")
        for reason in reasons(args.sandbox, bool(args.command)):
            say(f"  - {reason}")
    else:
        if verdict == "BYPASS":
            say(f"First check that this agent uses the sandbox {args.sandbox}: openclaw sandbox list")
        say("This covers the tool that ran this command, once. Other tools can take another route.")
        if not args.chat:
            say("Another chat with the same agent can too. Check each one with --chat NAME.")
    return verdict


if __name__ == "__main__":
    sys.exit(main())
