"""Exercise the documented shell steps and Make gate without a live installation."""
import json
import os
import re
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from recipe import doctor

ROOT = Path(__file__).resolve().parents[1]
GUIDE = ROOT / "plugin/nachtwache-audit/README.md"


class OnboardingTests(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.root = Path(work.name)
        self.env = {"HOME": work.name, "TMPDIR": work.name, "PATH": os.environ["PATH"]}

    def test_collector_install_stops_at_first_failed_step(self):
        blocks = re.findall(r"```sh\n(.*?)\n```", GUIDE.read_text(), re.DOTALL)
        block, = [b for b in blocks if "plugins install --link" in b]
        # Only the reviewed commands can run, with an inert function and an empty PATH.
        patch_line, payload, end, link, inspect = block.splitlines()
        prefix = "openclaw --profile nightshift "
        self.assertEqual(patch_line.removesuffix(" &&"), prefix + "config patch --stdin <<'JSON'")
        self.assertEqual(json.loads(payload), {"plugins": {"entries": {"nachtwache-audit": {"hooks": {
            "allowPromptModification": False, "allowConversationAccess": False,
        }}}}})
        self.assertEqual(end, "JSON")
        self.assertEqual(link.removesuffix(" &&"), prefix + 'plugins install --link "$PWD/plugin/nachtwache-audit"')
        self.assertEqual(inspect, prefix + "plugins inspect nachtwache-audit")
        stub = 'openclaw() { echo "$4"; if [[ "$4" == "$FAIL_AT" ]]; then return 42; fi; }\n'
        steps = ["patch", "install", "inspect"]
        for fail in [*steps, "none"]:
            with self.subTest(fail=fail):
                result = subprocess.run(
                    [shutil.which("bash"), "--noprofile", "--norc"], input=stub + block + "\n",
                    cwd=self.root, env=dict(self.env, FAIL_AT=fail, PATH=str(self.root)),
                    text=True, capture_output=True, check=False, timeout=5,
                )
                self.assertEqual(result.stdout.splitlines(), steps[:steps.index(fail) + 1] if fail in steps else steps)
                self.assertEqual(result.returncode, 42 if fail in steps else 0, result.stderr)

    def test_collector_uninstall_preview_is_a_separate_command(self):
        blocks = re.findall(r"```sh\n(.*?)\n```", GUIDE.read_text(), re.DOTALL)
        command = "openclaw --profile nightshift plugins uninstall nachtwache-audit"
        self.assertEqual([b for b in blocks if command in b], [command + " --dry-run", command])

    def test_teardown_distinguishes_absence_from_failed_lookup(self):
        shutil.copy(ROOT / "recipe/down.sh", self.root)
        # No driver, profile, process or socket. Record each simulated removal.
        (self.root / "common.sh").write_text("""
ROOT=$PWD
RUN=$PWD
service_running() { return 1; }
stop_service() { return 0; }
local_docker() {
    case "$1" in
        ps) echo running ;;
        rm) echo 'gateway removed' >> removals ;;
        *) return 99 ;;
    esac
}
os_cli() {
    case "$2" in
        list)
            echo oc-test-longer
            if [[ "$CASE" != absent ]]; then echo oc-test; fi
            if [[ "$CASE" == list-error ]]; then return 2; fi ;;
        delete) echo "deleted $3" >> removals ;;
        *) return 99 ;;
    esac
}
grep() {
    if [[ "$CASE" == lookup-error ]]; then return 2; fi
    command grep "$@"
}
""")
        markers = {"gateway.cid": "a" * 64, "sandbox-name": "oc-test"}
        for case in ("present", "absent", "list-error", "lookup-error"):
            with self.subTest(case=case):
                trace = self.root / "removals"
                trace.write_text("")
                for name, value in markers.items():
                    (self.root / name).write_text(value)
                result = subprocess.run(
                    ["bash", "down.sh"], cwd=self.root, env=dict(self.env, CASE=case),
                    capture_output=True, check=False, text=True, timeout=5,
                )
                if case.endswith("-error"):
                    self.assertNotEqual(result.returncode, 0)
                    self.assertEqual(result.stdout, "")
                    self.assertEqual(trace.read_text(), "")
                    for name, value in markers.items():
                        self.assertEqual((self.root / name).read_text(), value)
                else:
                    self.assertEqual(result.returncode, 0, result.stderr)
                    removed = ["deleted oc-test"] if case == "present" else []
                    self.assertEqual(trace.read_text().splitlines(), [*removed, "gateway removed"])
                    self.assertEqual(result.stdout, "down.\n")
                    self.assertFalse(any((self.root / name).exists() for name in markers))

    def test_teardown_requires_a_conclusive_process_lookup(self):
        # Redirect all process reads to fixtures. Every signal and driver call is a stub.
        common = (ROOT / "recipe/common.sh").read_text().replace("/proc/", "$ROOT/proc/")
        stubs = """
RUN=$ROOT
awk() {
    case "$CASE" in
        failed) return 42 ;;
        empty) return 0 ;;
        partial) echo 43545; return 2 ;;
        poll) if [[ -s trace ]]; then return 42; fi ;;
    esac
    command awk "$@"
}
kill() {
    echo "signal $1" >> trace
    if [[ "$CASE" == stopped ]]; then mv "$ROOT/proc/$1" "$ROOT/exited"; fi
}
sleep() { :; }
local_docker() { if [[ $1 == ps ]]; then echo running; else echo gateway >> trace; fi; }
os_cli() { if [[ $2 == list ]]; then echo oc-test; else echo sandbox >> trace; fi; }
"""
        for case in ("failed", "empty", "partial", "poll", "missing-start", "invalid-pid",
                     "bad-stat", "absent", "zombie", "replaced", "stopped"):
            with self.subTest(case=case):
                root = self.root / case
                (root / "recipe").mkdir(parents=True)
                shutil.copy(ROOT / "recipe/down.sh", root / "recipe")
                (root / "recipe/common.sh").write_text(common + stubs)
                (root / "proc/self").mkdir(parents=True)
                (root / "proc/self/stat").touch()
                if case != "absent":
                    stat = root / "proc/9999999/stat"
                    stat.parent.mkdir()
                    state = "Z" if case == "zombie" else "S"
                    start = "55555" if case == "replaced" else "43545"
                    row = f"9999999 (worker 1) {state} " + "0 " * 18 + start
                    stat.write_text("invalid\n" if case == "bad-stat" else row + "\n")
                markers = {"gateway.cid": "a" * 64, "sandbox-name": "oc-test",
                           "mock.pid": "invalid" if case == "invalid-pid" else "9999999"}
                if case != "missing-start":
                    markers["mock.start"] = "43545"
                else:
                    # Check all markers before stopping an earlier live service.
                    markers.update({"model.pid": "9999999", "model.start": "43545"})
                for name, value in markers.items():
                    (root / name).write_text(value)
                trace = root / "trace"
                trace.touch()
                result = subprocess.run(
                    ["bash", "recipe/down.sh"], cwd=root, env=dict(self.env, CASE=case),
                    capture_output=True, check=False, text=True, timeout=5,
                )
                if case in ("absent", "zombie", "replaced", "stopped"):
                    self.assertEqual(result.returncode, 0, result.stderr)
                    signals = ["signal 9999999"] if case == "stopped" else []
                    self.assertEqual(trace.read_text().splitlines(), [*signals, "sandbox", "gateway"])
                    self.assertFalse(any((root / name).exists() for name in markers))
                else:
                    self.assertNotEqual(result.returncode, 0)
                    self.assertEqual(trace.read_text().splitlines(), ["signal 9999999"] if case == "poll" else [])
                    for name, value in markers.items():
                        self.assertEqual((root / name).read_text(), value)

    def test_gateway_restart_requires_a_successful_empty_port_lookup(self):
        (self.root / "recipe").mkdir()
        shutil.copy(ROOT / "recipe/common.sh", self.root / "recipe")
        script = """
source recipe/common.sh
stop_service() { :; }
ss() {
    case "$CASE" in
        failed) return 2 ;;
        partial) echo listening; return 2 ;;
        busy) echo listening ;;
        free) return 0 ;;
    esac
}
start_service() { echo started; }
wait_ready() { :; }
restart_gateway
"""
        for case in ("failed", "partial", "busy", "free"):
            with self.subTest(case=case):
                result = subprocess.run(
                    ["bash", "-euc", script], cwd=self.root, env=dict(self.env, CASE=case),
                    capture_output=True, check=False, text=True, timeout=5,
                )
                self.assertEqual(result.returncode == 0, case == "free", result.stderr)
                self.assertEqual(result.stdout, "started\n" if case == "free" else "")
                if case != "free":
                    self.assertIn("already in use" if case == "busy" else "lookup failed", result.stderr)

    def test_doctor_requires_the_sandbox_lookup_command(self):
        with patch.object(doctor.platform, "machine", return_value="fixture"), \
                patch.object(doctor.shutil, "which", side_effect=lambda name: name != "grep"):
            # Stop before the external version, Docker and port checks.
            checks = doctor.checks()
            next(checks)
            next(checks)
            self.assertEqual(next(checks), (False, "missing commands: grep"))

    def test_make_test_rejects_skips_failures_and_empty_discovery(self):
        shutil.copy(ROOT / "Makefile", self.root)
        shutil.copytree(ROOT / "tests", self.root / "tests",
                        ignore=shutil.ignore_patterns("test_*.py", "__pycache__"))
        for name in ("fence", "recipe", "mock", "pack", "shift"):
            (self.root / name).mkdir()
        (self.root / "recipe/fixture.sh").write_text(":\n")
        for body, expected in (("", 2), ("pass", 0), ("self.skipTest('fixture')", 2), ("self.fail()", 2)):
            with self.subTest(body=body):
                case = "import unittest\nclass Case(unittest.TestCase):\n    def test_case(self):\n        "
                (self.root / "tests/test_case.py").write_text(case + body + "\n" if body else "")
                result = subprocess.run(
                    ["make", "test"], cwd=self.root, env=self.env, text=True, capture_output=True, check=False, timeout=15,
                )
                self.assertEqual(result.returncode, expected, result.stderr)
                if body.startswith("self.skipTest"):
                    self.assertIn("skipped=1", result.stderr)
                    self.assertNotIn("OK", result.stderr)
