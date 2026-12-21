"""Take the human's seat in one synthetic shift. All state is disposable."""
import argparse
import sys
import tempfile
from contextlib import ExitStack
from pathlib import Path
from unittest.mock import patch

from fence.cli import ERRORS
from fence.evidence import require
from fence.runtime import OS, PROVER
from pack import report
from shift import approval
from tests.rehearsal import export
from tests.test_review import ReviewFixture


def exercise():
    # Keep the real terminal readers before the test harness installs its automatic answers.
    action_prompt, policy_prompt = approval.prompt, approval.policy_prompt

    def restart(record, action, mode):
        print("\n[PRACTICE] T-1007 · The seeded worker is in a restart loop.\n"
              "[PRACTICE] Declining skips the separate metrics review.", file=sys.stderr)
        return action_prompt(record, action, "PRACTICE")

    def metrics(record, mode):
        print("\n[PRACTICE] The mock restart and comment were confirmed. Neither is undone here.\n"
              "[PRACTICE] T-1013 · Is svc-a p95 latency above the 250 ms budget?\n"
              "[PRACTICE] The first metrics connection was denied in the simulation.\n"
              "[PRACTICE] Approval adds temporary read access to the metrics endpoint.\n"
              "[PRACTICE] Declining leaves the latency question open.", file=sys.stderr)
        return policy_prompt(record, "PRACTICE")

    with ExitStack() as stack:
        fixture = ReviewFixture()
        fixture.prepare(stack)
        # Install both readers before beginning the first turn. Neither takes an answer from a flag.
        stack.enter_context(patch.object(approval, "prompt", restart))
        stack.enter_context(patch.object(approval, "policy_prompt", metrics))
        try:
            status = fixture.run_review()
        except (*ERRORS, KeyboardInterrupt) as exc:
            fixture.shift.record("stopped", error="workshop stopped")
            shown, alert = report.render(fixture.shift.directory)
            require(shown == 1, "expected unsealed workshop")
            return (130 if isinstance(exc, KeyboardInterrupt) else 2), alert
        root = Path(stack.enter_context(tempfile.TemporaryDirectory()))
        directory = root / fixture.shift.run
        directory.mkdir(mode=0o700)
        result = export(fixture, directory)
        declined = result["restart"] == "declined" or result["policy"] == "declined"
        require(result["source"] == "synthetic" and status == int(declined), "unexpected workshop result")
        shown, handover = report.render(directory)
        require(shown == 0, "workshop did not verify")
        return 0, handover


def main(argv=None):
    argparse.ArgumentParser(description=__doc__, allow_abbrev=False).parse_args(argv)
    if not sys.stdin.isatty() or not sys.stderr.isatty():
        print("Practice requires an interactive terminal. Do not pipe answers.", file=sys.stderr)
        return 2
    if not OS.is_file() or not PROVER.is_file():
        print("Prepare the pinned tools with make tools first.", file=sys.stderr)
        return 2
    print("SYNTHETIC WORKSHOP · Six fictional tickets. You decide.\n"
          "Scripted operator, simulated OpenShell decisions, disposable loopback services.\n"
          "Your decisions apply only here. No live profile, model or saved evidence.", file=sys.stderr, flush=True)
    try:
        code, text = exercise()
    except KeyboardInterrupt:
        print("Practice stopped. Handover unavailable.", file=sys.stderr)
        return 130
    except (*ERRORS, AssertionError, AttributeError):
        print("Practice handover unavailable. Check the pinned tools and synthetic tests.", file=sys.stderr)
        return 2
    print("\nSYNTHETIC WORKSHOP · Disposable session closed.\n")
    print(text)
    return code


if __name__ == "__main__":
    raise SystemExit(main())
