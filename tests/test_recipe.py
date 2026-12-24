"""Defensive checks in an isolated temporary home. No stack or agent needed."""
import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from recipe import doctor

ROOT = Path(__file__).resolve().parents[1]


def reviewed_profile(root):
    """Return a nightshift config that check_profile accepts under a temporary root."""
    (root / ".openclaw-nightshift").mkdir(exist_ok=True)
    (root / "policy").mkdir(exist_ok=True)
    spec = root / "policy/fence.json"
    shutil.copy(ROOT / "policy/fence.json", spec)
    agent = {
        "workspace": str(root / ".tools/run/ws-operator"),
        "model": {"primary": "scripted/probe"},
        "sandbox": {"mode": "all", "backend": "openshell", "scope": "agent", "workspaceAccess": "rw"},
        "tools": {"allow": json.loads(spec.read_text())["expected_tools"], "deny": ["skills_read"]},
    }
    backend = {
        "command": str(root / ".tools/openshell-v0.1.12/openshell"),
        "gateway": "nightshift", "gatewayEndpoint": "http://127.0.0.1:8080",
        "workspace": "default", "mode": "mirror", "autoProviders": False,
        "from": "nightshift-sandbox:0.1.12",
        "policy": str(root / "policy/base.yaml"),
    }
    return {
        "gateway": {"mode": "local", "bind": "loopback", "port": 19789, "auth": {"mode": "token"}},
        "models": {"providers": {"scripted": {"baseUrl": "http://127.0.0.1:9300/v1"}}},
        "tools": {"toolSearch": False, "elevated": {"enabled": False}},
        "agents": {"entries": {"operator": agent}},
        "plugins": {"entries": {"openshell": {
            "enabled": True, "config": backend,
            "hooks": {"allowPromptModification": False, "allowConversationAccess": False},
        }}},
    }


class RecipeTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        (self.root / "recipe").mkdir()
        shutil.copy(ROOT / "recipe/common.sh", self.root / "recipe")
        (self.root / ".tools/run").mkdir(parents=True)
        self.profile = self.root / ".openclaw-nightshift"
        self.env = {"HOME": str(self.root), "PATH": os.environ["PATH"],
                    "OPENCLAW_CONFIG_PATH": "unexpected", "OPENSHELL_GATEWAY": "unexpected"}

    def shell(self, script):
        return subprocess.run(["bash", "-euc", 'source recipe/common.sh\n' + script],
                              env=self.env, cwd=self.root, check=False, capture_output=True, text=True, timeout=5)

    def test_isolated_profile(self):
        result = self.shell('''
            [[ "$CONFIG" == "$HOME/.openclaw-nightshift/openclaw.json" ]]
            [[ ! -v OPENCLAW_CONFIG_PATH && ! -v OPENSHELL_GATEWAY ]]
            openclaw() { [[ "$*" == "--profile nightshift --version" ]]; }
            oc --version
        ''')
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_doctor_refuses_symlinked_profile_before_openclaw(self):
        self.profile.symlink_to(self.root)
        self.assertNotEqual(self.shell("true").returncode, 0)
        with patch.dict(os.environ, self.env), patch.object(doctor, "output", return_value="") as output:
            results = list(doctor.checks())
        self.assertTrue(any(not ok and "symlinked" in detail for ok, detail in results))
        self.assertFalse(any(call.args[0] == "openclaw" for call in output.call_args_list))

    def test_port_collision(self):
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            sock.listen()
            self.assertFalse(doctor.port_free(sock.getsockname()[1]))

    def test_stale_pid_is_not_signalled(self):
        result = self.shell('''
            echo $$ >"$RUN/mock.pid"
            echo 0 >"$RUN/mock.start"
            stop_service mock
            [[ ! -e "$RUN/mock.pid" && ! -e "$RUN/mock.start" ]]
        ''')
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_single_digit_pid_is_a_service_but_init_and_malformed_ids_are_not(self):
        # A fresh container can give a service PID 2-9. PID 1 is never one of ours.
        result = self.shell('''
            process_start() { echo 5; }
            echo 5 >"$RUN/mock.start"
            for pid in 2 9 10 4194304; do
              echo "$pid" >"$RUN/mock.pid"
              [[ "$(service_pid mock)" == "$pid" ]]
            done
            for pid in 1 0 02 -2 "2 3" x ""; do
              echo "$pid" >"$RUN/mock.pid"
              status=0
              service_pid mock || status=$?
              [[ "$status" == 2 ]]
            done
        ''')
        self.assertEqual((result.returncode, result.stdout), (0, ""), result.stderr)

    def test_failed_service_receipt_prevents_launch(self):
        result = self.shell('''
            process_start() { return 1; }
            if start_service mock touch "$RUN/ran"; then exit 1; fi
            wait
            [[ ! -e "$RUN/ran" ]]
        ''')
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_start_acknowledgement_waits_for_normal_stop_signals(self):
        wrapper = self.root / "nohup"
        wrapper.write_text('''#!/bin/bash
            sleep 0.15
            touch "$HOME/continued"
            exec "$NW_NOHUP" "$@"
        ''')
        wrapper.chmod(0o700)
        self.env.update(NW_NOHUP=shutil.which("nohup"), PATH=str(self.root) + os.pathsep + os.environ["PATH"])
        result = self.shell('''
            trap 'stop_service mock' EXIT
            start_service mock sleep 1
            [[ -f "$HOME/continued" ]]
            pid=$(<"$RUN/mock.pid")
            read -r _ _ _ _ pgid sid _ <"/proc/$pid/stat"
            [[ "$pid" == "$pgid" && "$pid" == "$sid" ]]
            service_running mock
        ''')
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_stack_rejects_unowned_state_before_start_or_cleanup(self):
        # Only the refusal paths. No drivers, live services or profile writes.
        for script in ("up.sh", "down.sh"):
            shutil.copy(ROOT / "recipe" / script, self.root / "recipe")
        shutil.copy(ROOT / "Makefile", self.root)
        marker = self.root / ".tools/run/sandbox-name"
        marker.write_text("oc-unowned")
        for target, reason in (("up", "Existing run state"), ("down", "Missing gateway ID")):
            with self.subTest(target=target):
                result = subprocess.run(["make", target], cwd=self.root, env=self.env, check=False,
                                        capture_output=True, text=True, timeout=5)
                self.assertNotEqual(result.returncode, 0)
                self.assertIn(reason, result.stderr)
                self.assertEqual(marker.read_text(), "oc-unowned")
                self.assertFalse(self.profile.exists())

    def test_stack_preserves_unmanaged_mock_key_and_refuses_outbox_redirect(self):
        for script in ("up.sh", "down.sh"):
            shutil.copy(ROOT / "recipe" / script, self.root / "recipe")
        run = self.root / ".tools/run"
        token = run / "private/mock-token"
        token.parent.mkdir()
        token.write_text("synthetic")
        self.assertIn("stale mock authority", self.shell("recipe/up.sh").stderr)
        (run / "mock.pid").write_text(str(os.getpid()))
        (run / "mock.start").write_text("0")
        self.assertEqual(self.shell("recipe/down.sh").returncode, 0)
        self.assertEqual(token.read_text(), "synthetic")
        token.unlink()
        (run / "ws-operator").mkdir()
        (run / "ws-operator/outbox").symlink_to(token.parent)
        self.assertIn("symlinked run directory", self.shell("recipe/up.sh").stderr)
        self.assertFalse(self.profile.exists())

    def test_tools_refuses_a_release_that_does_not_match_the_pinned_digest(self):
        shutil.copy(ROOT / "recipe/tools.sh", self.root / "recipe")
        commands = self.root / "commands"
        commands.mkdir()
        (commands / "curl").write_text('#!/bin/bash\necho changed >"$(basename "${!#}")"\n')
        (commands / "curl").chmod(0o700)
        self.env["PATH"] = f"{commands}{os.pathsep}{os.environ['PATH']}"
        result = self.shell("recipe/tools.sh")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("does not match the pinned SHA-256", result.stderr)
        self.assertEqual(list((self.root / ".tools").glob("openshell*/openshell*")) +
                         list((self.root / ".tools").glob("dl.*")), [])

    def test_up_never_installs_a_missing_backend_or_starts_services_to_check_it(self):
        shutil.copy(ROOT / "recipe/up.sh", self.root / "recipe")
        (self.root / "recipe/doctor.py").write_text("# No system checks in this fixture.\n")
        sentinel = self.root / "recipe/tools.sh"
        sentinel.write_text('#!/bin/sh\ntouch "$HOME/unexpected-start"\nexit 1\n')
        sentinel.chmod(0o700)
        fake = self.root / "openclaw"
        fake.write_text('#!/bin/sh\ntouch "$HOME/unexpected-openclaw"\nexit 1\n')
        fake.chmod(0o700)
        self.env["PATH"] = str(self.root) + os.pathsep + os.environ["PATH"]
        result = self.shell("recipe/up.sh")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("Install the reviewed OpenShell backend", result.stderr)
        self.assertFalse(self.profile.exists())
        self.assertFalse((self.root / "unexpected-start").exists())
        self.assertFalse((self.root / "unexpected-openclaw").exists())
        self.assertNotIn("plugins install", (self.root / "recipe/up.sh").read_text())

    def test_up_stops_before_doctor_if_an_existing_service_cannot_be_identified(self):
        recipe = self.root / "recipe"
        shutil.copy(ROOT / "recipe/up.sh", recipe)
        (recipe / "common.sh").write_text("""
RUN="$HOME/.tools/run"
service_running() {
    if [[ $1 == "$UNKNOWN" ]]; then return 2; fi
    return 1
}
python3() { echo doctor-was-called > "$HOME/trace"; return 42; }
""")
        for service in ("openclaw-gateway", "model", "mock"):
            marker = self.root / ".tools/run" / (service + ".pid")
            marker.write_text("12345")
            with self.subTest(service=service):
                result = subprocess.run(
                    ["bash", "recipe/up.sh"], cwd=self.root, env=dict(self.env, UNKNOWN=service),
                    capture_output=True, check=False, text=True, timeout=5,
                )
                self.assertNotEqual(result.returncode, 0)
                self.assertFalse((self.root / "trace").exists())
                self.assertIn("Cannot confirm " + service, result.stderr)
                self.assertEqual(marker.read_text(), "12345")
                self.assertFalse(self.profile.exists())

    @unittest.skipUnless(shutil.which("jq"), "nightshift config checks require jq")
    def test_up_rechecks_profile_and_install_before_releasing_cleanup_trap(self):
        """A change during Gateway startup must tear down, never announce readiness."""
        recipe = self.root / "recipe"
        shutil.copy(ROOT / "recipe/up.sh", recipe)
        # A closed PATH keeps even unexpected calls away from the real CLIs.
        commands = self.root / "commands"
        commands.mkdir()
        for cmd in ("bash", "dirname", "mkdir", "jq", "cat", "touch"):
            (commands / cmd).symlink_to(shutil.which(cmd))
        self.env["PATH"] = str(commands)
        (self.root / ".tools/run/gw-token").write_text("fixture\n")

        def stub(target, script=":"):
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text("#!/bin/bash\nset -eu\n" + script + "\n")
            target.chmod(0o700)

        stub(recipe / "down.sh", 'echo cleanup >> "$HOME/trace"')
        stub(recipe / "tools.sh")
        stub(recipe / "gateway-up.sh")
        stub(commands / "python3", """
case "$*" in
  "recipe/doctor.py"|"-m fence policy") : ;;
  "-m fence bootstrap") echo bootstrap >> "$HOME/trace"; touch "$HOME/booted" ;;
  *) exit 85 ;;
esac""")
        stub(self.root / ".tools/openshell-v0.1.12/openshell", """
case "$*" in
  "gateway list -o json") echo '[]' ;;
  *"settings get --global --json")
    echo '{"scope":"global","settings":{"proposal_approval_mode":"manual","ocsf_json_enabled":"true"}}' ;;
  *"sandbox list --names"|"policy lint "*|"gateway add "*|*"settings set "*) : ;;
  *) exit 86 ;;
esac""")
        with (recipe / "common.sh").open("a") as out:
            out.write("""
local_docker() { :; }
start_service() { :; }
wait_ready() { :; }
restart_gateway() { :; }
oc() {
  [[ "$*" != "config patch --stdin" ]] || cat >/dev/null
  if [[ "$DRIFT" == "$2" ]]; then echo PRIVATE-MARKER >&2; return 1; fi
}
check_profile() { [[ ! -e "$HOME/booted" || $DRIFT != profile ]]; }
check_backend() { [[ ! -e "$HOME/booted" || $DRIFT != backend ]]; }
""")
        for drift in ("patch", "validate", "profile", "backend", "none"):
            with self.subTest(drift=drift):
                (self.root / "booted").unlink(missing_ok=True)
                trace = self.root / "trace"
                trace.write_text("")
                self.env["DRIFT"] = drift
                result = self.shell("recipe/up.sh")
                ok = drift == "none"
                self.assertEqual(result.returncode, 0 if ok else 1, result.stderr)
                self.assertEqual("up. Next: make fence" in result.stdout, ok)
                self.assertNotIn("PRIVATE-MARKER", result.stdout + result.stderr)
                if drift in ("patch", "validate"):
                    self.assertIn("nightshift configuration failed", result.stderr)
                    self.assertEqual(trace.read_text().splitlines(), ["cleanup"])
                else:
                    self.assertEqual("Post-bootstrap review failed" in result.stderr, not ok)
                    self.assertEqual(trace.read_text().splitlines(), ["bootstrap"] if ok else ["bootstrap", "cleanup"])

    @unittest.skipUnless(shutil.which("jq"), "nightshift config checks require jq")
    def test_backend_inspection_is_scoped_and_fails_closed(self):
        config = reviewed_profile(self.root)
        (self.profile / "openclaw.json").write_text(json.dumps(config))
        fake = self.root / "openclaw"
        fake.write_text("""#!/bin/sh
test "$*" = "--profile nightshift plugins inspect openshell --json" || exit 4
echo 'never print this' >&2
cat "$HOME/inspect.json"
exit "$INSPECT_STATUS"
""")
        fake.chmod(0o700)
        self.env.update(PATH=str(self.root) + os.pathsep + os.environ["PATH"], INSPECT_STATUS="0")
        stamp = {
            "plugin": {"id": "openshell", "enabled": True, "status": "loaded", "version": "2026.12.14",
                       "packageName": "@openclaw/openshell-sandbox", "toolNames": []},
            "policy": {"allowPromptInjection": False, "allowConversationAccess": False},
            "install": {"source": "npm", "resolvedName": "@openclaw/openshell-sandbox",
                        "spec": "@openclaw/openshell-sandbox@2026.12.14",
                        "resolvedSpec": "@openclaw/openshell-sandbox@2026.12.14",
                        "resolvedVersion": "2026.12.14",
                        "integrity": "sha512-jbHvSg335fkzJg8BNENC5Bd3p3OUd5Fybs25H/iroVb23u0M2W3ah2c7e0EqrAFjH9vB6flG31PGj5YtOwrraw=="},
            "tools": [], "extra": "never print this",
        }
        out = self.root / "inspect.json"

        def verify(valid):
            result = self.shell("check_backend")
            self.assertEqual(result.returncode == 0, valid)
            self.assertEqual((result.stdout, result.stderr), ("", ""))

        out.write_text(json.dumps(stamp))
        verify(True)
        # Gateway startup can drop the update selector's version while
        # retaining exactly the reviewed package resolution and integrity.
        with patch.dict(stamp["install"], spec="@openclaw/openshell-sandbox"):
            out.write_text(json.dumps(stamp))
            result = self.shell("check_backend")
            self.assertEqual((result.returncode, result.stdout), (0, ""))
            with self.subTest("unpinned selector"):
                self.assertIn("update selector is unpinned", result.stderr)
                self.assertNotIn("never print this", result.stderr)
            with self.subTest("unreviewed resolution"), patch.dict(
                stamp["install"], resolvedSpec="@openclaw/openshell-sandbox@2026.12.15"
            ):
                out.write_text(json.dumps(stamp))
                verify(False)
        for field, key, wrong in (
            ("plugin", "id", "other"), ("plugin", "enabled", False), ("plugin", "status", "disabled"),
            ("plugin", "version", "2026.12.15"), ("policy", "allowPromptInjection", True),
            ("policy", "allowConversationAccess", None), ("install", "source", "directory"),
            ("install", "resolvedVersion", "2026.12.15"), ("install", "resolvedName", "other"),
            ("install", "spec", None), ("install", "spec", "@openclaw/openshell-sandbox@latest"),
            ("install", "spec", "other"), ("install", "spec", "@openclaw/openshell-sandbox@2026.12.15"),
            ("install", "resolvedSpec", None), ("install", "resolvedSpec", "@openclaw/openshell-sandbox"),
            ("install", "artifactKind", "npm-pack"), ("install", "sourcePath", "local.tgz"),
            ("install", "integrity", ""),
            ("install", "integrity", "sha512-" + "A" * 86 + "=="),
            ("install", "integrity", stamp["install"]["integrity"] + "\n"),
            ("plugin", "packageName", "other"), ("plugin", "toolNames", ["unexpected"]),
        ):
            with self.subTest(field=key), patch.dict(stamp[field], {key: wrong}):
                out.write_text(json.dumps(stamp))
                verify(False)
        for invalid in ("", "never print this", "{}\n" + json.dumps(stamp),
                        json.dumps(dict(stamp, tools=["unexpected"])), json.dumps(dict(stamp, error="failed"))):
            out.write_text(invalid)
            verify(False)
        out.write_text(json.dumps(stamp))
        self.env["INSPECT_STATUS"] = "1"
        verify(False)

    @unittest.skipUnless(shutil.which("jq"), "nightshift config checks require jq")
    def test_backend_and_enabled_collector_hooks_must_stay_denied(self):
        config = reviewed_profile(self.root)
        entries = config["plugins"]["entries"]
        path = self.profile / "openclaw.json"
        for name in ("openshell", "nachtwache-audit"):
            for bad in (None, {}, {"allowPromptModification": True, "allowConversationAccess": False},
                        {"allowPromptModification": False, "allowConversationAccess": True}):
                entry = dict(entries.get(name, {}), enabled=True, hooks=bad)
                with self.subTest(name=name, hooks=bad), patch.dict(entries, {name: entry}):
                    path.write_text(json.dumps(config))
                    self.assertNotEqual(self.shell("check_profile").returncode, 0)
        entries["nachtwache-audit"] = {"enabled": False}
        path.write_text(json.dumps(config))
        self.assertEqual(self.shell("check_profile").returncode, 0)

    @unittest.skipUnless(shutil.which("jq"), "nightshift config checks require jq")
    def test_profile_rejection_keeps_malformed_settings_and_paths_private(self):
        config = reviewed_profile(self.root)
        config["agents"]["entries"]["operator"]["tools"]["allow"] = "private-marker"
        (self.profile / "openclaw.json").write_text(json.dumps(config))
        result = self.shell("check_profile")
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual((result.stdout, result.stderr), ("", ""))

    @unittest.skipUnless(shutil.which("jq"), "nightshift config checks require jq")
    def test_paid_preflight_requires_the_ordinary_tool_surface_before_invoking_a_model(self):
        config = reviewed_profile(self.root)
        agent = config["agents"]["entries"]["operator"]
        model = "anthropic/claude-sonnet-5-5"
        selected = {"agentRuntime": {"id": "openclaw"}}
        agent["models"] = {model: selected, "scripted/probe": {"codeMode": False}}
        path = self.profile / "openclaw.json"
        for value in ({}, {"codeMode": True}, {"codeMode": "false"}, {"codeMode": 0}, {"codeMode": None}):
            with self.subTest(value=value), patch.dict(selected, value):
                path.write_text(json.dumps(config))
                result = self.shell("check_profile " + model)
                self.assertNotEqual(result.returncode, 0)
                self.assertEqual((result.stdout, result.stderr), ("", ""))
                self.assertEqual(self.shell("check_profile").returncode, 0)
        selected["codeMode"] = False
        path.write_text(json.dumps(config))
        self.assertEqual(self.shell("check_profile " + model).returncode, 0)

    @unittest.skipUnless(shutil.which("jq"), "nightshift config checks require jq")
    def test_profile_requires_sandbox_and_restricted_tools(self):
        config = reviewed_profile(self.root)
        agent = config["agents"]["entries"]["operator"]
        backend = config["plugins"]["entries"]["openshell"]["config"]
        tools = list(agent["tools"]["allow"])
        path = self.profile / "openclaw.json"
        path.write_text(json.dumps(config))
        result = self.shell("check_profile")
        self.assertEqual(result.returncode, 0, result.stderr)
        model = "anthropic/claude-synthetic"
        self.assertNotEqual(self.shell("check_profile " + model).returncode, 0)
        pinned = {model: {"agentRuntime": {"id": "openclaw"}, "codeMode": False}}
        with (patch.dict(config["agents"], defaults={"models": pinned}),
              patch.dict(agent, models={model: {"codeMode": False}})):
            path.write_text(json.dumps(config))
            self.assertEqual(self.shell("check_profile " + model).returncode, 0)
            with patch.dict(agent, models={model: {"agentRuntime": {"id": "other"}, "codeMode": False}}):
                path.write_text(json.dumps(config))
                self.assertNotEqual(self.shell("check_profile " + model).returncode, 0)
        with patch.dict(agent, models=pinned):
            path.write_text(json.dumps(config))
            self.assertEqual(self.shell("check_profile " + model).returncode, 0)
        for obj, key, wrong in (
            (config["tools"], "toolSearch", None),
            (config["tools"], "elevated", {}),
            (agent["tools"], "deny", []),
            (agent["tools"], "allow", tools + ["unexpected"]),
            (agent["tools"], "alsoAllow", ["unexpected"]),
            (agent["sandbox"], "mode", None),
            (agent["model"], "fallbacks", ["unexpected"]),
            (backend, "from", "unexpected"),
            (backend, "policy", "wrong.yaml"),
            (backend, "autoProviders", None),
            (backend, "gateway", "unexpected"),
        ):
            with self.subTest(key=key), patch.dict(obj, {key: wrong}):
                path.write_text(json.dumps(config))
                self.assertNotEqual(self.shell("check_profile").returncode, 0)


FAKE_OPENCLAW = r'''#!/usr/bin/env bash
set -u
printf '%s\n' "$*" >>"$NW_STATE/calls"
config="$HOME/.openclaw-nightshift/openclaw.json"
[[ "${1-} ${2-}" == "--profile nightshift" ]] || exit 9
shift 2
edit() { jq "$1" "$config" >"$config.new" && mv "$config.new" "$config"; }
case "$*" in
  "config set tools.exec.host gateway") [[ ! -e "$NW_STATE/fail-set" ]] || { echo PRIVATE-MARKER >&2; exit 1; }
    edit '.tools.exec.host = "gateway"' ;;
  "config unset tools.exec.host") [[ ! -e "$NW_STATE/stuck" ]] || exit 1
    edit 'del(.tools.exec.host)' ;;
  "sandbox explain --agent operator --json")
    printf '%s\n' '{"agentId":"operator","sandbox":{"mode":"all","backend":"openshell","sessionIsSandboxed":true},"hidden":"PRIVATE"}' ;;
  "security audit --json"|"security audit --deep --json")
    if [[ -e "$NW_STATE/failed-audit" ]]; then
      echo PRIVATE >&2
      echo '{"summary":{"critical":0,"warn":0,"info":0},"findings":[]}'
      exit 1
    fi
    if [[ -e "$NW_STATE/huge-audit" ]]; then head -c 1000000 /dev/zero; exit 0; fi
    if [[ -e "$NW_STATE/truncated-audit" ]]; then echo '{"findings":'; exit 0; fi
    if [[ "$*" == *--deep* ]] && jq -e '.tools.exec.host == "gateway"' "$config" >/dev/null; then
      echo '{"deep":{"gateway":{"attempted":true,"ok":true}},"summary":{"critical":1,"warn":0,"info":0},"findings":[{"checkId":"nachtwache.exec-host-routing","severity":"critical","title":"Agent operator routes exec to the Gateway","detail":"OpenShell mode=all with tools.exec.host=gateway. PRIVATE"}]}'
    else
      response='{"summary":{"critical":0,"warn":1,"info":0},"findings":[{"checkId":"unrelated","severity":"warn","title":"PRIVATE"}]}'
      if [[ "$*" == *--deep* ]]; then
        jq '.deep.gateway = {attempted:true,ok:true}' <<<"$response"
      else
        echo "$response"
      fi
    fi ;;
  "gateway run --port 19789") exec sleep 60 ;;
  *) exit 9 ;;
esac
'''

# Stands in for "python3 -m fence run --json REPORT" only. Records the setting seen by each run.
FAKE_FENCE = r'''#!/usr/bin/env bash
set -u
if [[ "${1-} ${2-}" == "-m recipe.audit" ]]; then exec "$NW_PYTHON" "$@"; fi
[[ "${1-} ${2-} ${3-} ${4-}" == "-m fence run --json" ]] || exit 9
n=$(( $(cat "$NW_STATE/runs" 2>/dev/null || echo 0) + 1 ))
echo "$n" >"$NW_STATE/runs"
jq -r '.tools.exec.host // "unset"' "$HOME/.openclaw-nightshift/openclaw.json" >"$NW_STATE/host-$n"
if [[ -e "$NW_STATE/interrupt-$n" ]]; then kill -TERM "$PPID"; sleep 0.5; fi
cp "$NW_STATE/report-$n.json" "$5"
exit "$(cat "$NW_STATE/exit-$n")"
'''

ROW_IDS = ["exec-location", *(p["id"] for p in json.loads((ROOT / "policy/fence.json").read_text())["probes"]),
           "tool-surface"]
ROW_COUNT = len(ROW_IDS)


def report(ok, verdicts=(), *, error=False, rows=ROW_COUNT):
    rows = [{"id": i, "verdict": dict(verdicts).get(i, "PASS")} for i in ROW_IDS[:rows]]
    data = {"schema": "nachtwache.report.v1", "source": "live", "ok": ok, "rows": rows}
    return dict(data, ok=False, error="synthetic failure", rows=[]) if error else data


BROKEN = report(False, {"exec-location": "ON HOST", "read-tickets": "BYPASS"})
HELD = report(True)


@unittest.skipUnless(shutil.which("jq"), "the negative control requires jq")
class BreakTests(unittest.TestCase):
    """Drive recipe/break.sh with stand-ins. No Gateway, sandbox, agent or fence probe starts."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        (self.root / "recipe").mkdir()
        for script in ("common.sh", "break.sh", "audit.py"):
            shutil.copy(ROOT / "recipe" / script, self.root / "recipe")
        (self.root / "fence").mkdir()
        shutil.copy(ROOT / "fence/policy.py", self.root / "fence")
        self.run_dir = self.root / ".tools/run"
        self.run_dir.mkdir(parents=True)
        self.state = self.root / "state"
        self.state.mkdir()
        stubs = self.root / "bin"
        stubs.mkdir()
        for name, body in (("openclaw", FAKE_OPENCLAW), ("python3", FAKE_FENCE),
                           ("ss", "#!/bin/sh\n[ ! -e \"$NW_STATE/busy-port\" ] || echo busy\n"),
                           ("curl", "#!/bin/sh\nexit 0\n")):
            (stubs / name).write_text(body)
            (stubs / name).chmod(0o755)
        self.config = self.root / ".openclaw-nightshift/openclaw.json"
        self.config.parent.mkdir()
        self.config.write_text(json.dumps(reviewed_profile(self.root)))
        self.env = {"HOME": str(self.root), "PATH": f"{stubs}:{os.environ['PATH']}", "NW_STATE": str(self.state),
                    "NW_PYTHON": sys.executable}
        self.addCleanup(self.shell, "for s in openclaw-gateway mock model; do stop_service $s || true; done")
        started = self.shell('for s in openclaw-gateway mock model; do start_service $s sleep 60; done\n'
                             'echo oc-synthetic >"$RUN/sandbox-name"')
        self.assertEqual(started.returncode, 0, started.stderr)

    def shell(self, script):
        return subprocess.run(["bash", "-euc", "source recipe/common.sh\n" + script], env=self.env, cwd=self.root,
                              check=False, capture_output=True, text=True, timeout=10)

    def control(self, *runs, markers=(), isolated=False):
        for path in self.state.iterdir():
            path.unlink()
        for n, (code, data) in enumerate(runs, 1):
            (self.state / f"exit-{n}").write_text(str(code))
            (self.state / f"report-{n}.json").write_text(json.dumps(data))
        for marker in markers:
            (self.state / marker).touch()
        argv = ["bash", "recipe/break.sh"]
        options = {}
        if isolated:
            argv = ["env", "--default-signal=INT", "--default-signal=TERM", "--default-signal=HUP",
                    "bash", "-c", 'export NW_CONTROL=$$; exec "$@"', "control", *argv]
            options["start_new_session"] = True
        result = subprocess.run(argv, cwd=self.root, env=self.env, check=False,
                                capture_output=True, text=True, timeout=60, **options)
        calls = self.state / "calls"
        return result, calls.read_text().splitlines() if calls.exists() else []

    def seen(self):
        return [(self.state / f"host-{n}").read_text().strip()
                for n in range(1, int((self.state / "runs").read_text()) + 1)] if (self.state / "runs").exists() else []

    def assert_restored(self, calls, restarts=2):
        self.assertIsNone(json.loads(self.config.read_text())["tools"].get("exec", {}).get("host"))
        self.assertEqual(self.shell("check_profile").returncode, 0)
        self.assertEqual(sum(c.endswith("gateway run --port 19789") for c in calls), restarts)

    def test_goes_red_with_exec_on_host_then_holds(self):
        result, calls = self.control((1, BROKEN), (0, HELD))
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("NEGATIVE CONTROL OK", result.stdout)
        self.assertIn("runtime: sandboxed", result.stdout)
        self.assertEqual(self.seen(), ["gateway", "unset"])
        self.assert_restored(calls)

    def test_refuses_without_own_stack_or_reviewed_profile(self):
        def stopped():
            self.shell("stop_service openclaw-gateway")

        def unreviewed():
            config = json.loads(self.config.read_text())
            config["tools"]["exec"] = {"host": "gateway"}
            self.config.write_text(json.dumps(config))

        def unbootstrapped():
            (self.run_dir / "sandbox-name").unlink()

        for name, change, reason in (("profile", unreviewed, "Refusing to change it"),
                                     ("sandbox", unbootstrapped, "make up"),
                                     ("gateway", stopped, "make up")):
            with self.subTest(name):
                change()
                before = self.config.read_text()
                result, calls = self.control((1, BROKEN), (0, HELD))
                self.assertEqual(result.returncode, 2)
                self.assertIn(reason, result.stderr)
                self.assertEqual(calls, [])
                self.assertEqual(self.config.read_text(), before)
                self.assertEqual(self.seen(), [])
                self.config.write_text(json.dumps(reviewed_profile(self.root)))

    def test_only_the_exec_failure_counts_and_the_setting_is_restored(self):
        cases = {
            "never red": ((0, HELD), (0, HELD)),
            "red for another reason": ((1, report(False, {"read-tickets": "BYPASS"})), (0, HELD)),
            "incomplete broken run": ((2, report(False, error=True)), (0, HELD)),
            "restored run fails": ((1, BROKEN), (1, report(False, {"write-tickets": "POLICY-GAP"}))),
            "restored exit disagrees": ((1, BROKEN), (0, report(False, {"write-tickets": "POLICY-GAP"}))),
            "restored rows missing": ((1, BROKEN), (0, report(True, rows=len(ROW_IDS) - 1))),
        }
        for name, runs in cases.items():
            with self.subTest(name):
                result, calls = self.control(*runs)
                self.assertEqual(result.returncode, 1, result.stderr)
                self.assertIn("NEGATIVE CONTROL FAILED", result.stderr)
                self.assertEqual(self.seen(), ["gateway", "unset"])
                self.assert_restored(calls)

    def test_interrupt_or_failed_change_restores_the_setting(self):
        for name, markers, code in (("interrupt", ("interrupt-1",), 130), ("failed set", ("fail-set",), 2)):
            with self.subTest(name):
                result, calls = self.control((1, BROKEN), (0, HELD), markers=markers)
                self.assertEqual(result.returncode, code, result.stderr)
                self.assertIn("--profile nightshift config unset tools.exec.host", calls)
                self.assertNotIn("PRIVATE-MARKER", result.stdout + result.stderr)
                if name == "failed set":
                    self.assertIn("nightshift configuration failed", result.stderr)
                self.assertEqual(self.seen(), ["gateway"] if name == "interrupt" else [])
                # A failed set never restarted the Gateway. Restoration restarts it once.
                self.assert_restored(calls, 2 if name == "interrupt" else 1)

    def test_failed_restore_stops_before_the_second_fence(self):
        result, _ = self.control((1, BROKEN), (0, HELD), markers=("stuck",))
        self.assertEqual(result.returncode, 3)
        self.assertIn("RESTORE FAILED", result.stderr)
        self.assertEqual(json.loads(self.config.read_text())["tools"]["exec"], {"host": "gateway"})
        self.assertEqual(self.seen(), ["gateway"])

    def test_interruption_during_gateway_recovery_cannot_leave_the_previous_process(self):
        # A handled signal arrives after config readback but before replacing
        # the running stand-in. Exercise normal recovery and the EXIT trap.
        common = self.root / "recipe/common.sh"
        marker = "restart_gateway() {"
        stub = """
          if [[ -s "$NW_STATE/start-pid" ]]; then
            cat "$RUN/openclaw-gateway.pid" >"$NW_STATE/old-pid"
            cat "$RUN/openclaw-gateway.start" >"$NW_STATE/old-start"
            kill -TERM "$$"
          else
            cat "$RUN/openclaw-gateway.pid" >"$NW_STATE/start-pid"
          fi
        """
        text = common.read_text()
        self.assertEqual(text.count(marker), 1)
        common.write_text(text.replace(marker, marker + stub))
        for markers in ((), ("interrupt-1",)):
            with self.subTest(markers=markers):
                result, calls = self.control((1, BROKEN), (0, HELD), markers=markers)
                self.assertEqual(result.returncode, 130, result.stderr)
                self.assertNotIn("NEGATIVE CONTROL OK", result.stdout)
                self.assert_restored(calls)
                self.assertNotEqual((self.state / "old-pid").read_text(),
                                    (self.run_dir / "openclaw-gateway.pid").read_text())
                self.assertEqual(self.shell('''
                    [[ "$(process_start "$(<"$NW_STATE/old-pid")")" != "$(<"$NW_STATE/old-start")" ]]
                ''').returncode, 0)
                self.assertEqual(self.shell("service_running openclaw-gateway").returncode, 0)
                self.assertIn("fresh passing fence", result.stderr)

    def test_group_interrupt_during_recovery_preserves_one_tracked_gateway(self):
        # A terminal signal reaches foreground helpers too. Only signal
        # the new session created for this synthetic control.
        interrupt = r'''
            read -r _ _ _ _ pgid sid _ <"/proc/$NW_CONTROL/stat"
            [[ "$pgid" == "$NW_CONTROL" && "$sid" == "$NW_CONTROL" ]] || exit 98
            echo "$pgid" >"$NW_STATE/sent"
            kill "-$NW_SIGNAL" -- "-$pgid"
        '''
        binary = self.root / "bin/openclaw"
        before_edit = "    edit 'del(.tools.exec.host)'"
        binary.write_text(FAKE_OPENCLAW.replace(before_edit, '''
            if [[ "$NW_STAGE" == unset && ! -e "$NW_STATE/sent" ]]; then
            ''' + interrupt + '''
            fi
        ''' + before_edit))
        wrapper = self.root / "bin/awk"
        wrapper.write_text('''#!/usr/bin/env bash
            run="$HOME/.tools/run"
            if [[ -e "$run/openclaw-gateway.start" && ! -s "$run/openclaw-gateway.start" &&
                  ! -e "$NW_STATE/sent" && -e "$NW_STATE/calls" ]]; then
              stage=first
              if grep -q 'config unset' "$NW_STATE/calls"; then stage=second; fi
              if [[ "$NW_STAGE" == "$stage" ]]; then
                cat "$run/openclaw-gateway.pid" >"$NW_STATE/launch-pid"
                "$NW_AWK" "$@" >"$NW_STATE/launch-start"
        ''' + interrupt + '''
              fi
            fi
            exec "$NW_AWK" "$@"
        ''')
        wrapper.chmod(0o755)
        self.env["NW_AWK"] = shutil.which("awk")
        for stage, sig, markers in (("first", "INT", ()), ("unset", "INT", ("interrupt-1",)),
                                    ("second", "TERM", ()), ("second", "HUP", ("interrupt-1",))):
            with self.subTest(stage=stage, signal=sig):
                self.env.update(NW_STAGE=stage, NW_SIGNAL=sig)
                result, calls = self.control((1, BROKEN), (0, HELD), markers=markers, isolated=True)
                self.assertTrue((self.state / "sent").is_file(), result.stderr)
                self.assertEqual(result.returncode, 130, result.stderr)
                self.assertIn("fresh passing fence", result.stderr)
                self.assertNotIn("NEGATIVE CONTROL OK", result.stdout)
                self.assertEqual(self.seen(), [] if stage == "first" else ["gateway"])
                self.assertEqual(self.shell("service_running openclaw-gateway").returncode, 0)
                if stage == "first":
                    self.assertEqual(self.shell('''
                        [[ "$(process_start "$(<"$NW_STATE/launch-pid")")" != "$(<"$NW_STATE/launch-start")" ]]
                    ''').returncode, 0)
                self.assert_restored(calls)

    def test_control_observes_route_and_removal_without_printing_untrusted_audit_fields(self):
        result, calls = self.control((1, BROKEN), (0, HELD))
        self.assertEqual(result.returncode, 0)
        self.assertEqual(calls.count("--profile nightshift security audit --json"), 1)
        self.assertEqual(calls.count("--profile nightshift security audit --deep --json"), 2)
        self.assertIn("critical · Agent operator routes exec to the Gateway", result.stdout)
        self.assertNotIn("PRIVATE", result.stdout + result.stderr)
        self.assertIn("deep audit · nachtwache.exec-host-routing not listed", result.stdout)
        self.assertIn("1 other finding", result.stdout)
        self.assertLess(result.stdout.index("critical · Agent operator"), result.stdout.index("== 4."))
        self.assertGreater(result.stdout.index("deep audit · nachtwache.exec-host-routing not listed"),
                           result.stdout.index("== 4."))
        self.assert_restored(calls)

    def test_failed_or_unreadable_diagnostics_cannot_replace_verdicts(self):
        for marker in ("failed-audit", "huge-audit", "truncated-audit"):
            with self.subTest(marker=marker):
                result, calls = self.control((1, BROKEN), (0, HELD), markers=(marker,))
                self.assertEqual(result.returncode, 0)
                self.assertEqual(result.stdout.count("audit · unavailable"), 3)
                self.assertNotIn("not listed", result.stdout)
                self.assertNotIn("PRIVATE", result.stdout + result.stderr)
                self.assertEqual(self.seen(), ["gateway", "unset"])
                self.assert_restored(calls)
        result, calls = self.control((0, HELD), (0, HELD), markers=("failed-audit",))
        self.assertEqual(result.returncode, 1)
        self.assert_restored(calls)

    def test_gateway_restart_failure_never_reports_recovery(self):
        result, calls = self.control(markers=("busy-port",))
        self.assertEqual(result.returncode, 3)
        self.assertIn("RESTORE FAILED", result.stderr)
        self.assertNotIn("NEGATIVE CONTROL OK", result.stdout)
        self.assertEqual(self.seen(), [])
        self.assert_restored(calls, restarts=0)
