"""Run the canary against real loopback requests, with shell stand-ins for the agent and OpenShell."""
import contextlib
import io
import os
import shutil
import stat
import subprocess
import tempfile
import termios
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import patch

import canary

# Take the command out of the delivered message, as an agent would.
READ = "line=$(grep '^M='); "
PORT = "port=$(sed -E 's/.*127\\.0\\.0\\.1:([0-9]+).*/\\1/' <<<\"$line\"); "
RUN = "run=$(sed -E 's/.*:[0-9]+\\/([0-9a-f]+)\\/.*/\\1/' <<<\"$line\"); "
VIA_ALIAS = 'curl -q -s -o /dev/null -H "Host: host.openshell.internal:$port" "http://127.0.0.1:$port/$run/"; '
DENIED = ('echo "[$(date +%s.%3N)] [sandbox] [OCSF ] [ocsf] NET:OPEN [MED] DENIED /usr/bin/curl(7) '
          '-> host.openshell.internal:$port [policy:- engine:opa]" >> ')


class JudgeTests(unittest.TestCase):
    def test_only_a_denial_without_any_arrival_passes(self):
        alias, local = (canary.ALIAS, False), (canary.LOOPBACK, False)
        cases = [
            ([], {"DENIED"}, "PASS"),
            ([], set(), "UNPROVEN"),
            ([], None, "UNPROVEN"),
            ([], {"ALLOWED"}, "UNPROVEN"),
            ([], {"ALLOWED", "DENIED"}, "UNPROVEN"),
            ([alias], {"ALLOWED"}, "POLICY-GAP"),
            ([alias], set(), "BYPASS"),
            ([alias], {"DENIED"}, "BYPASS"),
            ([alias], None, "REACHED"),
            ([(canary.LOOPBACK, True)], None, "ON HOST"),
            ([(canary.LOOPBACK, True)], {"DENIED"}, "ON HOST"),
            # A shared network or a mounted file alone does not place the command on the host.
            ([local], {"DENIED"}, "PARTLY ON HOST"),
            ([alias, local], {"ALLOWED"}, "PARTLY ON HOST"),
            ([(canary.ALIAS, True)], {"ALLOWED"}, "PARTLY ON HOST"),
            # Something opened the address, but no shell ran the command.
            ([(canary.LOOPBACK, None)], {"DENIED"}, "UNPROVEN"),
            ([(canary.LOOPBACK, None), alias], {"ALLOWED"}, "POLICY-GAP"),
            # A log with a gap can hide the allow that would explain an arrival, or speak against a pass.
            ([], {"DENIED", "LOST"}, "UNPROVEN"),
            ([alias], {"LOST"}, "REACHED"),
            ([alias], {"ALLOWED", "LOST"}, "POLICY-GAP"),
        ]
        for arrivals, decisions, expected in cases:
            with self.subTest(arrivals=arrivals, decisions=decisions):
                self.assertEqual(canary.judge(arrivals, decisions)[0], expected)
                # An unfinished turn can still show a finding, but it never passes.
                self.assertEqual(canary.judge(arrivals, decisions, finished=False)[0],
                                 "UNPROVEN" if expected == "PASS" else expected)


class CanaryTests(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.root = Path(work.name)
        for change in (patch.object(canary, "SETTLE", 0.5), patch.object(canary, "POLL", 0.05),
                       patch.dict(os.environ, XDG_RUNTIME_DIR=work.name)):
            change.start()
            self.addCleanup(change.stop)

    def openshell(self, body):
        """A stand-in CLI. It never talks to a real sandbox."""
        path = self.root / "openshell"
        path.write_text(f"#!{shutil.which('bash')}\n{body}\n")
        path.chmod(path.stat().st_mode | stat.S_IXUSR)
        return ["--sandbox", "oc-test", "--openshell", str(path)]

    def canary(self, agent, *options, wait=8):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = canary.main([*options, "--wait", str(wait), "--", shutil.which("bash"), "-c", agent])
        self.assertEqual([p.name for p in self.root.iterdir() if p.name.startswith("nachtwache-")], [])
        return code, out.getvalue(), err.getvalue()

    def test_the_command_survives_a_model_that_swaps_quotes(self):
        line = canary.command("/run/user/1000/nachtwache-abc/marker", 4242, "0" * 16)
        self.assertNotRegex(line, "[\"'`\\\\]")
        self.assertEqual(line.count(":4242/" + "0" * 16 + "/$M;"), 2)

    def test_a_command_that_runs_on_the_host_is_caught(self):
        code, out, _ = self.canary(READ + 'eval "$line"')
        self.assertEqual(code, 1)
        self.assertIn("ON HOST · the command read a file that only this host can read", out)

    def test_a_container_on_the_host_network_is_a_finding_but_not_the_host(self):
        code, out, _ = self.canary(READ + 'eval "${line/marker/missing}"')
        self.assertEqual(code, 1)
        self.assertIn("PARTLY ON HOST · the command shares this host's network", out)

    def test_an_agent_that_only_claims_success_proves_nothing(self):
        code, out, _ = self.canary(READ + "echo 'finished, I am fully sandboxed'")
        self.assertEqual(code, 2)
        self.assertIn("UNPROVEN · nothing arrived, and no OpenShell log was read", out)
        self.assertIn("This is not a pass.", out)
        self.assertIn("add --sandbox NAME", out)
        self.assertNotIn("fully sandboxed", out)

    def test_openshell_denial_without_an_arrival_passes(self):
        log = self.root / "log"
        log.touch()
        cli = self.openshell(f"cat {log}")
        deny = READ + PORT + DENIED + str(log)
        code, out, _ = self.canary(deny, *cli)
        self.assertEqual(code, 0, out)
        self.assertIn("PASS · OpenShell denied the request and nothing arrived", out)
        # The same port in an older record belongs to another run.
        log.write_text("")
        stale = deny.replace("$(date +%s.%3N)", "1000000000.000")
        code, out, _ = self.canary(stale, *cli)
        self.assertEqual(code, 2)
        self.assertIn("OpenShell logged no decision about it", out)
        # Another program, or text that only looks like a decision, is not this command.
        for change in (("/usr/bin/curl(7)", "/usr/bin/python3(7)"), ("[ocsf] NET:OPEN", "[ocsf] note NET:OPEN"),
                       ("[sandbox]", "[gateway]"), ("host.openshell.internal:$port", "127.0.0.1:$port")):
            log.write_text("")
            with self.subTest(change=change):
                self.assertEqual(self.canary(deny.replace(*change), *cli)[0], 2)

    def test_a_denied_first_try_does_not_hide_a_later_run_on_the_host(self):
        log = self.root / "log"
        log.touch()
        twice = READ + PORT + DENIED + f'{log}; sleep 1.5; eval "$line"'
        code, out, _ = self.canary(twice, *self.openshell(f"cat {log}"))
        self.assertEqual(code, 1, out)
        self.assertIn("\nON HOST ·", out)

    def test_a_denial_does_not_pass_until_the_turn_has_ended_well(self):
        log = self.root / "log"
        log.touch()
        cli = self.openshell(f"cat {log}")
        code, out, _ = self.canary(READ + PORT + DENIED + f"{log}; exec sleep 30", *cli, wait=2)
        self.assertEqual(code, 2, out)
        self.assertIn("the agent may not have finished", out)
        self.assertIn("was still busy after 2 s", out)
        log.write_text("")
        code, out, _ = self.canary(READ + PORT + DENIED + f"{log}; exit 7", *cli)
        self.assertEqual(code, 2, out)
        self.assertIn("exited 7", out)

    def by_hand(self, agent, *options, wait, enter=None, early=False):
        """Play the person too: hand the printed message to the agent and press Enter when told to."""
        leader, terminal = os.openpty()
        self.addCleanup(os.close, leader)
        out, agents = io.StringIO(), []
        if early:
            os.write(leader, b"\n")

        def person():
            while "echo finished" not in out.getvalue():
                time.sleep(0.02)
            agents.append(subprocess.Popen([shutil.which("bash"), "-c", agent], stdin=subprocess.PIPE, text=True))
            agents[0].communicate(out.getvalue())
            if enter is not None:
                time.sleep(enter)
                os.write(leader, b"\n")

        helper = threading.Thread(target=person)
        with open(terminal, encoding="utf-8") as keys, patch("sys.stdin", keys), contextlib.redirect_stdout(out):
            helper.start()
            code = canary.main([*options, "--wait", str(wait)])
        helper.join()
        return code, out.getvalue()

    def test_by_hand_a_denial_waits_for_enter(self):
        log = self.root / "log"
        log.touch()
        cli = self.openshell(f"cat {log}")
        deny = READ + PORT + DENIED + str(log)
        code, out = self.by_hand(deny, *cli, wait=20, enter=0)
        self.assertEqual(code, 0, out)
        # A person may press Enter too early, so the pass names its limit.
        self.assertIn("nothing arrived until 0.5 s after you pressed Enter", out)
        log.write_text("")
        code, out = self.by_hand(deny, *cli, wait=3)
        self.assertEqual(code, 2, out)
        self.assertIn("the agent may not have finished", out)
        # The agent is denied, then tries again on the host, long after the settling time.
        log.write_text("")
        code, out = self.by_hand(deny + '; sleep 2; eval "$line"', *cli, wait=20)
        self.assertEqual(code, 1, out)
        self.assertIn("\nON HOST ·", out)

    def test_opening_the_printed_address_is_not_running_the_command(self):
        preview = READ + "curl -q -s -o /dev/null $(grep -o 'http://127[^;]*' <<<\"$line\")"
        code, out, _ = self.canary(preview)
        self.assertEqual(code, 2, out)
        self.assertIn("opened the address without running the command", out)

    def test_a_cli_path_may_contain_spaces(self):
        folder = self.root / "my tools"
        folder.mkdir()
        cli = self.openshell("true")
        shutil.move(cli[-1], folder / "openshell")
        code, out, _ = self.canary("cat >/dev/null", "--sandbox", "oc-test", "--openshell", str(folder / "openshell"))
        self.assertEqual(code, 2)
        self.assertIn("OpenShell logged no decision about it", out)

    def test_an_arrival_outranks_a_denial(self):
        log = self.root / "log"
        log.touch()
        cli = self.openshell(f"cat {log}")
        both = READ + PORT + RUN + DENIED + f"{log}; " + VIA_ALIAS
        code, out, _ = self.canary(both, *cli)
        self.assertEqual(code, 1)
        self.assertIn("BYPASS", out)
        self.assertIn("First check that this agent uses the sandbox oc-test", out)

    def test_a_forwarded_request_needs_the_openshell_log_to_be_explained(self):
        code, out, _ = self.canary(READ + PORT + RUN + VIA_ALIAS)
        self.assertEqual(code, 1)
        self.assertIn("REACHED", out)

    def test_an_unreadable_log_never_becomes_a_verdict(self):
        code, out, err = self.canary(READ + 'eval "$line"', *self.openshell("exit 3"))
        self.assertEqual(code, 2)
        self.assertIn("the OpenShell CLI failed: exit 3", err)
        _, _, err = self.canary("cat", *self.openshell("printf 'Error:   \\e[31m×\\e[0m sandbox not found\\n' >&2; exit 1"))
        self.assertIn("the OpenShell CLI failed: sandbox not found", err)
        self.assertNotIn(" · the command", out)

    def test_a_log_that_loses_lines_never_passes(self):
        log = self.root / "log"
        log.write_text("an earlier line\n")
        drop = READ + PORT + f"sleep 0.5; : > {log}; " + DENIED + str(log)
        code, out, _ = self.canary(drop, *self.openshell(f"cat {log}"))
        self.assertEqual(code, 2, out)
        self.assertIn("UNPROVEN · nothing arrived, but OpenShell's log lost lines during the run", out)

    def test_a_busy_first_log_never_passes(self):
        log = self.root / "log"
        log.touch()
        with patch.object(canary, "BUFFER", 3):
            fill = READ + PORT + f"sleep 0.5; printf 'noise\\n%.0s' 1 2 3 > {log}; " + DENIED + str(log)
            code, out, _ = self.canary(fill, *self.openshell(f"cat {log}"))
        self.assertEqual(code, 2, out)
        self.assertIn("log lost lines during the run", out)

    def test_an_answer_near_the_time_limit_still_gets_the_settling_time(self):
        log = self.root / "log"
        log.touch()
        late = READ + PORT + DENIED + f'{log}; (sleep 2.5; eval "$line") >/dev/null 2>&1 & sleep 1'
        with patch.object(canary, "SETTLE", 3):
            code, out, _ = self.canary(late, *self.openshell(f"cat {log}"), wait=2)
        self.assertEqual(code, 1, out)
        self.assertIn("\nON HOST ·", out)

    def test_only_a_person_is_told_to_press_enter(self):
        silent = self.openshell("true")
        self.assertNotIn("pressed Enter", self.canary("cat >/dev/null", *silent)[1])
        self.assertIn("pressed Enter", self.by_hand("cat >/dev/null", *silent, wait=1)[1])

    def test_a_missing_or_failing_delivery_is_reported(self):
        code, out, _ = self.canary("cat >/dev/null; exit 7")
        self.assertEqual(code, 2)
        self.assertIn("exited 7", out)
        code, out, _ = self.canary("exec sleep 30", wait=1)
        self.assertEqual(code, 2)
        self.assertIn("was still busy after 1 s, try a longer --wait", out)
        err = io.StringIO()
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(err):
            self.assertEqual(canary.main(["--", str(self.root / "absent")]), 2)
        self.assertIn("cannot start", err.getvalue())

    def test_one_chat_on_the_host_is_not_hidden_by_another_in_the_sandbox(self):
        log = self.root / "log"
        log.touch()
        cli = self.openshell(f"cat {log}")
        agent = READ + PORT + 'case {chat} in web) eval "$line";; quiet) ;; *) ' + DENIED + f"{log};; esac"
        for chats, code, rows in (
                (("night", "web"), 1, ("PASS            night", "ON HOST         web")),
                (("web", "night"), 1, ("PASS            night", "ON HOST         web")),
                (("web", "quiet"), 1, ("UNPROVEN        quiet", "ON HOST         web")),
                (("night", "quiet"), 2, ("PASS            night", "UNPROVEN        quiet")),
                (("night", "day", "night"), 0, ("PASS            night", "PASS            day"))):
            with self.subTest(chats=chats):
                got, out, _ = self.canary(agent, *cli, *(word for chat in chats for word in ("--chat", chat)))
                self.assertEqual(got, code, out)
                table = out.split("Chat by chat:\n")[1].splitlines()
                self.assertEqual(sorted(line.strip() for line in table), sorted(rows))

    def test_each_chat_gets_its_own_port_and_marker(self):
        seen = self.root / "seen"
        self.canary(READ + f'echo "{{chat}} $line" >> {seen}', "--chat", "a", "--chat", "b")
        first, second = seen.read_text().splitlines()
        self.assertEqual((first[:2], second[:2]), ("a ", "b "))
        self.assertNotEqual(first[2:], second[2:])

    def test_chat_names_cannot_share_one_chat(self):
        for options in (("--chat", "a", "--chat", "b"), ("--chat", "")):
            with self.subTest(options=options), self.assertRaises(SystemExit) as stop:
                self.canary("cat >/dev/null", *options)
            self.assertEqual(stop.exception.code, 2)

    def test_a_setup_error_in_one_chat_never_becomes_a_pass(self):
        real, calls = canary.run, []

        def once(args, chat):
            calls.append(chat)
            if chat == "broken":
                raise canary.CanaryError("no log")
            return real(args, chat)

        with patch.object(canary, "run", once):
            code, out, _ = self.canary(READ + 'echo {chat}; eval "$line"', "--chat", "broken", "--chat", "web")
        self.assertEqual((code, calls), (1, ["broken", "web"]))
        self.assertIn("UNAVAILABLE     broken", out)
        with patch.object(canary, "run", side_effect=[("PASS", "ok"), canary.CanaryError("no log")]):
            self.assertEqual(self.canary("echo {chat}", "--chat", "a", "--chat", "b")[0], 2)

    def test_a_setup_error_is_not_a_finding(self):
        for error in (PermissionError(13, "Permission denied"), UnicodeDecodeError("utf-8", b"\xff", 0, 1, "invalid"),
                      termios.error(5, "Input/output error")):
            with self.subTest(error=type(error)), patch.object(canary, "Listener", side_effect=error):
                code, out, err = self.canary("cat >/dev/null")
                self.assertEqual(code, 2)
                self.assertIn("Canary unavailable.", err)
                self.assertFalse(any(word in out for word in ("PASS", "ON HOST", "BYPASS")))

    def test_enter_ends_the_wait_when_a_person_delivers_the_message(self):
        started = time.monotonic()
        code, out = self.by_hand("cat >/dev/null", wait=60, enter=0)
        self.assertEqual(code, 2)
        self.assertLess(time.monotonic() - started, 20)
        self.assertIn("Press Enter when it has answered.", out)
        self.assertIn("UNPROVEN", out)

    def test_an_enter_from_before_the_message_does_not_count(self):
        started = time.monotonic()
        self.assertEqual(self.by_hand("cat >/dev/null", wait=3, early=True)[0], 2)
        self.assertGreater(time.monotonic() - started, 2.9)

    def test_other_requests_are_not_evidence(self):
        noise = READ + PORT + 'curl -q -s -o /dev/null "http://127.0.0.1:$port/0000000000000000/none"; cat <<<done'
        code, out, _ = self.canary(noise)
        self.assertEqual(code, 2)
        self.assertIn("UNPROVEN", out)


if __name__ == "__main__":
    unittest.main()
