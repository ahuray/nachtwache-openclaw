"""Show a synthetic interrupted shift without selecting, sealing or repairing it."""
import argparse
import subprocess
import sys
from contextlib import ExitStack, contextmanager

from fence.cli import ERRORS
from fence.evidence import require
from fence.probes import POLICY
from fence.runtime import OS, PROVER, FenceError
from pack import storage
from tests.test_review import ReviewFixture


def check_alert(directory):
    before = storage.snapshot(directory)
    result = subprocess.run(
        [sys.executable, "-B", "-m", "pack", "report", "--pack", directory],
        cwd=POLICY.parent, text=True, capture_output=True, timeout=30, check=False,
    )
    text = result.stdout
    require(result.returncode == 1 and not result.stderr
            and "STOPPED · UNSEALED" in text and "Restoration unconfirmed" in text
            and "Mock svc-b restart    Executor recorded confirmation" in text
            and "T-1007 comment        Executor recorded confirmation" in text
            and "Temporary access      Read-only change recorded" in text
            and "Operator retry        Reached metrics" in text
            and "Final notes           File-only turn completed" in text
            and "Inspect the service, ticket and loaded policy" in text
            and "Verified offline" not in text and "Morning report" not in text,
            "expected an interrupted shift alert")
    require(storage.snapshot(directory) == before and not (directory.parent / "latest").exists(),
            "report changed the example or selected a shift")
    return text


@contextmanager
def stopped_shift():
    require(OS.is_file() and PROVER.is_file(), "prepare the pinned CLI and prover with make tools")
    with ExitStack() as stack:
        # Seed 42 and actual loopback mocks, with simulated decisions and a failed restore.
        fixture = ReviewFixture()
        fixture.prepare(stack)
        fixture.load_error = "restore"
        try:
            fixture.run_review()
        except FenceError as exc:
            require(str(exc) == "base restoration unconfirmed, inspect the isolated stack",
                    "unexpected synthetic failure")
            fixture.shift.record("stopped", error=str(exc))
        else:
            raise FenceError("the simulated restoration failure did not occur")
        yield fixture.shift.directory


def interrupted():
    with stopped_shift() as directory:
        return check_alert(directory)


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--interrupted", required=True, action="store_true",
                        help="simulate a stop after a mock restart and ticket comment")
    parser.parse_args()
    try:
        text = interrupted()
    except (*ERRORS, AssertionError, AttributeError):
        print("FAIL · Interrupted example unavailable. Check make tools and the synthetic tests.",
              file=sys.stderr)
        return 2
    print("SYNTHETIC · Simulated operator, approvals and restoration failure.\n")
    print(text)
    print("Expected report exit 1 · example unchanged · no shift selected")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
