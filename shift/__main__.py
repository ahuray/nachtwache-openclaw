"""Run a fenced mock night shift. Default to the labelled scripted replay."""
import argparse
import fcntl
import os
import signal
import sys

from fence.cli import ERRORS, reason
from fence.runtime import RUN, FenceError
from pack.publish import close_live, select
from pack.report import has_manifest

from .approval import require_terminal
from .operator import REPLAY
from .runner import Shift


def interrupted(signum, frame):
    raise KeyboardInterrupt


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--model", default=REPLAY, help="exact embedded anthropic/claude-… model (paid)")
    parser.add_argument("--review-metrics", action="store_true",
                        help="review a temporary read-only metrics rule after the operator denial")
    args = parser.parse_args()
    os.umask(0o077)
    shift = None
    try:
        require_terminal()
        RUN.mkdir(parents=True, exist_ok=True)
        with (RUN / "stack.lock").open("a") as lock:
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError as exc:
                raise FenceError("stack in use") from exc
            shift = Shift(args.model)
            select(shift.directory)
            if args.review_metrics:
                for sig in (signal.SIGHUP, signal.SIGTERM):
                    signal.signal(sig, interrupted)
            shift.say(f"Evidence directory {shift.directory}")
            try:
                status = shift.run_shift(review_metrics=args.review_metrics)
                close_live(shift)
            except (*ERRORS, KeyboardInterrupt) as exc:
                # The final directory sync can fail after the manifest link.
                # A stop record would then change bytes covered by the manifest.
                try:
                    published = has_manifest(shift.directory)
                except ERRORS:
                    published = None
                if published is False:
                    shift.record("stopped", error=reason(exc))
                    raise
                state = "manifest present" if published else "manifest status unknown"
                print(f"[{shift.mode}] stopped · {state} · close unconfirmed. "
                      "Preserve the pack and verify it before acting. Do not retry the shift.", file=sys.stderr)
                return 130 if isinstance(exc, KeyboardInterrupt) else 2
            shift.say("Evidence pack closed")
            return status
    except (*ERRORS, KeyboardInterrupt) as exc:
        print(f"[{shift.mode if shift else 'SHIFT'}] stopped · {reason(exc)}", file=sys.stderr)
        return 130 if isinstance(exc, KeyboardInterrupt) else 2


if __name__ == "__main__":
    raise SystemExit(main())
