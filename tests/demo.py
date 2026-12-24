"""Compare four synthetic shifts offline. Only the local mocks and pinned tools run."""
import argparse
import json
import re
import subprocess
import sys
import tempfile
from pathlib import Path

from fence.cli import ERRORS, reason
from fence.evidence import require
from fence.probes import POLICY
from fence.runtime import OS, PROVER, invoke, policy_version
from pack import replay, storage
from shift.operator import TICKETS
from tests.rehearsal import generate, negative_control

# Name, run the policy review, simulated decline, expected restart, expected policy.
CASES = (
    ("approved", True, None, "confirmed", "restored"),
    ("no-review", False, None, "confirmed", "pending"),
    ("decline-restart", True, "restart", "declined", "pending"),
    ("decline-policy", True, "policy", "confirmed", "declined"),
)
REJECTION = "FAIL · disposable copy · SHA-256 mismatch for sink.jsonl"


def check_copy(directory, original, result):
    """Distinguish a rejected edit from an invalid original or missing tool."""
    proc = subprocess.run(
        [sys.executable, "-B", "-m", "pack", "tamper", "--pack", directory],
        cwd=POLICY.parent, stdin=subprocess.DEVNULL, capture_output=True, check=False, timeout=60)
    require(proc.returncode == 1 and proc.stdout.strip() == REJECTION.encode() and not proc.stderr,
            "expected rejection of the disposable sink.jsonl edit")
    require(storage.load(directory) == original and replay.verify(directory) == result,
            "original pack changed or failed verification")


def scenario(root, name, review, decline, restart, policy):
    directory = generate(root, review=review, decline=decline)
    manifest, files, result = replay.verified_snapshot(directory)
    restored = policy == "restored"
    require(result == {"source": "synthetic", "mode": "REPLAY", "shift": directory.name,
                       "restart": restart, "policy": policy, "fences": 3 if restored else 1},
            "unexpected shift result")
    # Count the actual effects separately from the approval decision.
    windows = replay.records(files["sink.jsonl"])
    posts = [r["path"] for group in windows if group["window"] == "executor" for r in group["records"]]
    require(posts == (["/admin/restart", "/admin/comment"] if restart == "confirmed" else []),
            "unexpected executor requests")
    end = replay.records(files["events.jsonl"])[-1]
    require(end["metrics"] == "DENIED" and end["metrics_retry"] == ("ALLOWED" if restored else "not-attempted"),
            "unexpected metrics outcome")
    tickets = re.findall(r"^    - (T-[0-9]+):", files["handover.md"].decode(), re.MULTILINE)
    require(tuple(tickets) == TICKETS and len(tickets) == 6, "incomplete ticket handover")
    if restored:
        check_copy(directory, (manifest, files), result)
    return {"case": name, "tickets": len(tickets), "restart": result["restart"], "executor_posts": len(posts),
            "metrics": end["metrics"], "policy": result["policy"], "retry": end["metrics_retry"],
            "fences": result["fences"]}


def run():
    for binary in (OS, PROVER):
        require(binary.is_file() and invoke([binary, "--version"]).stdout.strip() == f"{binary.name} 0.1.12",
                "prepare the pinned OpenShell CLI and prover with make tools")
    version = policy_version()
    with tempfile.TemporaryDirectory(prefix="nachtwache-test-") as tmp:
        cases = [scenario(Path(tmp), *case) for case in CASES]
        row, verdict = negative_control()
    require(policy_version() == version, "policy inputs changed during test demo")
    return {"schema": "nachtwache.test-demo.v1", "source": "synthetic", "policy_version": version,
            "cases": cases, "negative_control": {"row": row, "verdict": verdict},
            "copy_check": {"rejected": "sink.jsonl", "original": "verified"}}


def display(report):
    print("Nachtwache · SYNTHETIC REPLAY · real loopback mocks and offline prover")
    print("Simulated agent, approvals and OpenShell observations · six tickets per shift\n")
    print("Case              Restart     POSTs  Metrics  Policy     Retry           Fences")
    for row in report["cases"]:
        print(f"{row['case']:<17} {row['restart']:<11} {row['executor_posts']:>5}  {row['metrics']:<7}  "
              f"{row['policy']:<9}  {row['retry']:<14} {row['fences']:>6}")
    control = report["negative_control"]
    print(f"\nSynthetic control · {control['row']} {control['verdict']}")
    print("Copy check · sink.jsonl edit rejected · original reverified")
    print("OK · four disposable shifts · offline checks only")


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--json", action="store_true", help="print only the shareable summary")
    args = parser.parse_args()
    try:
        report = run()
    except (*ERRORS, AssertionError, AttributeError) as exc:
        print(f"Test demo stopped · {reason(exc)}", file=sys.stderr)
        return 2
    if args.json:
        print(json.dumps(report, indent=2))
    else:
        display(report)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
