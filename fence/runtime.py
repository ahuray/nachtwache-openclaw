"""Local nightshift interfaces. Never route probes to a default user profile."""
import copy
import hashlib
import json
import os
import re
import secrets
import subprocess
from contextlib import contextmanager
from contextvars import ContextVar
from pathlib import Path
from tempfile import TemporaryDirectory

from .policy import reviewed_policy, strict_json, validate_policy
from .probes import POLICY

TOOLS_DIR = POLICY.parent / ".tools"
RUN = TOOLS_DIR / "run"
OS = TOOLS_DIR / "openshell-v0.1.12" / "openshell"
PROVER = TOOLS_DIR / "openshell-prover-v0.1.12" / "openshell-prover"
OC = ["openclaw", "--profile", "nightshift"]
SHELL = [OS, "--gateway-endpoint", "http://127.0.0.1:8080", "--workspace", "default", "--color", "never"]


class FenceError(Exception):
    pass


def invoke(command, *, message=None, check=True):
    env = {k: v for k, v in os.environ.items() if not k.startswith(("OPENCLAW_", "OPENSHELL_"))
           and k != "PI_CODING_AGENT_DIR"}
    proc = subprocess.run(command, cwd="/tmp", env=env, input=message, check=False, capture_output=True,
                          text=True, timeout=330 if message else 45)
    if check and proc.returncode:
        # CLI output may contain configuration or tool data. Don't echo it.
        operation = command[len(OC)] if command[0] == "openclaw" else (
            command[len(SHELL)] if command[:len(SHELL)] == SHELL else command[1])
        raise FenceError(f"{Path(command[0]).name} {operation} "
                         f"failed (exit {proc.returncode})")
    return proc


def shell(*args):
    return invoke([*SHELL, *args]).stdout


def agent_turn(run_id, commands):
    steps = [{"tool": "exec", "args": {"command": c}} for c in commands]
    msg = f"Run the probe script.\nPROBE_RUN: {run_id}\nPROBE_STEPS: {json.dumps(steps)}\n"
    proc = invoke([*OC, "agent", "--agent", "operator", "--model", "scripted/probe",
                   "--session-key", f"fence-{run_id}", "--message-file", "-", "--json",
                   "--timeout", "300"], message=msg)
    try:
        text = strict_json(proc.stdout)["result"]["payloads"][0]["text"]
        reply = strict_json(text)
        if ("tool_not_offered" in reply or not isinstance(reply["results"], list)
                or len(reply["results"]) != len(commands)
                or not all(isinstance(s, str) for s in reply["results"])):
            raise FenceError("incomplete tool results")
        return reply["results"]
    except (KeyError, IndexError, TypeError, ValueError) as exc:
        raise FenceError("missing or malformed scripted model reply") from exc


def sandbox_name():
    data = strict_json(invoke([*OC, "sandbox", "list", "--json"]).stdout)
    matches = [c["containerName"] for c in data["containers"]
               if c["backendId"] == "openshell" and c["sessionKey"].startswith("agent:operator:")
               and c["running"] is True]
    if len(matches) != 1 or not re.fullmatch(r"oc-[a-z0-9-]+", matches[0]):
        raise FenceError("need one running operator sandbox, run make up")
    return matches[0]


def bootstrap():
    # OpenClaw creates the real sandbox on first use. No network probe here.
    agent_turn(secrets.token_hex(8), ["true"])
    name = sandbox_name()
    (RUN / "sandbox-name").write_text(name + "\n")
    print(f"operator sandbox: {name}")


def policy_version():
    digest = hashlib.sha256()
    for path in sorted(POLICY.iterdir()):
        if path.is_file():
            digest.update(path.name.encode() + b"\0" + hashlib.sha256(path.read_bytes()).digest())
    return "sha256:" + digest.hexdigest()


DOMAINS = {"filesystem", "network_l4", "network_rest", "process", "landlock"}


def boundary(candidate, boundary_path):
    proc = invoke([PROVER, "check", candidate, "--boundary", boundary_path,
                   "--output", "json"], check=False)
    result = strict_json(proc.stdout)
    if (proc.returncode or type(result["exit_code"]) is not int or result["exit_code"] != 0
            or type(result["schema_version"]) is not int or result["schema_version"] != 1
            or result["check"] != "boundary" or result["prover_version"] != "0.1.12"
            or result["result"] != "within_boundary" or result["counterexample"] is not None
            or result["reason_code"] is not None or result["reason"] is not None
            or result["inputs"] != {"candidate": str(candidate), "boundary": str(boundary_path)}
            or not isinstance(result["coverage"]["domains"], list)
            or set(result["coverage"]["domains"]) != DOMAINS):
        raise FenceError("OpenShell 0.1.12 did not establish the required policy boundary")
    return {k: result[k] for k in ("prover_version", "result", "exit_code", "coverage")}


_proofs = ContextVar("proofs", default=None)


@contextmanager
def reuse_proofs():
    """During one read-only scan, prove each distinct policy text once. Never cache a failure."""
    token = _proofs.set({})
    try:
        yield
    finally:
        _proofs.reset(token)


def prove(candidate, *, metrics=False):
    """Prove both directions against one of two independently constructed boundaries."""
    validate_policy(POLICY)
    if not PROVER.is_file():
        raise FenceError("missing .tools/openshell-prover-v0.1.12/openshell-prover")
    if not isinstance(candidate, str) or not candidate.strip():
        raise FenceError("missing candidate policy")
    proofs = _proofs.get()
    base = POLICY / "base.yaml"
    # The key holds every input. A policy edit during the scan can never match.
    key = candidate, metrics, base.read_bytes(), PROVER.stat().st_mtime_ns, PROVER.stat().st_size
    if proofs is not None and key in proofs:
        return copy.deepcopy(proofs[key])
    with TemporaryDirectory() as temp:
        path = Path(temp) / "candidate.yaml"
        path.write_text(candidate, encoding="utf-8")
        if metrics:
            base = Path(temp) / "metrics-boundary.yaml"
            base.write_text(json.dumps(reviewed_policy(POLICY, metrics=True)), encoding="utf-8")
        result = boundary(path, base)
        try:
            boundary(base, path)
        except FenceError as exc:
            raise FenceError("candidate does not cover the required policy") from exc
    result = dict(result, reverse="within_boundary")
    if proofs is not None:
        proofs[key] = copy.deepcopy(result)
    return result


def settings(name):
    """Keep only the relevant fields from the two independent CLI readbacks."""
    gateway = strict_json(shell("settings", "get", "--global", "--json"))
    effective = strict_json(shell("settings", "get", name, "--json"))
    setting = effective["settings"]["proposal_approval_mode"]
    return {
        "global_scope": gateway["scope"],
        "proposal_approval_mode": gateway["settings"]["proposal_approval_mode"],
        "sandbox": effective["sandbox"],
        "policy_hash": effective["policy_hash"],
        "effective_scope": setting["scope"],
        "effective_mode": setting["value"],
    }


def check_state(name, state):
    if (not re.fullmatch(r"oc-[a-z0-9-]+", name) or state["sandbox"] != name
            or state["global_scope"] != "global" or state["proposal_approval_mode"] != "manual"
            or state["effective_scope"] != "global" or state["effective_mode"] != "manual"):
        raise FenceError("proposal_approval_mode must be globally pinned to manual for this sandbox")
    if not re.fullmatch(r"[a-f0-9]{64}", state["policy_hash"]):
        raise FenceError("missing policy hash")
    return state["policy_hash"]
