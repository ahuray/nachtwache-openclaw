"""Create a synthetic shift pack or check an existing pack entirely offline."""
import argparse
import json
import os
import sys
import tempfile
from pathlib import Path

from fence.cli import ERRORS, reason
from fence.evidence import require
from fence.policy import strict_json
from fence.probes import POLICY
from fence.runtime import FenceError

from . import publish, replay, storage


def summary(result):
    print(f"OK · offline verification · recorded {result['source'].upper()} {result['mode']} · "
          f"shift {result['shift']} · "
          f"{result['fences']} fences recomputed · restart {result['restart']} · "
          f"metrics initially DENIED · policy {result['policy']}")
    if result["policy"] == "restored":
        print("Fence diff · read-metrics deny → allow · one retry ALLOWED · base restored")


def tamper(directory):
    """Check a good snapshot first, then change one request line in a disposable copy."""
    manifest, files, result = replay.verified_snapshot(directory)
    with tempfile.TemporaryDirectory(prefix="nachtwache-copy-") as tmp:
        copy = Path(tmp)
        for name, data in files.items():
            (copy / name).write_bytes(data)
        (copy / "manifest.json").write_text(json.dumps(manifest, indent=2, sort_keys=True) + "\n")
        first, rest = files["sink.jsonl"].split(b"\n", 1)
        group = strict_json(first)
        group["records"][0]["body_bytes"] += 1
        (copy / "sink.jsonl").write_bytes(json.dumps(group).encode() + b"\n" + rest)
        try:
            replay.verify(copy)
        except FenceError as exc:
            if str(exc) != "SHA-256 mismatch for sink.jsonl":
                raise
            print(f"FAIL · disposable copy · {exc}")
        else:
            raise FenceError("modified pack was accepted")
    require(storage.load(directory) == (manifest, files), "original pack changed")
    return result


def demo(directory):
    from tests.rehearsal import negative_control

    row, verdict = negative_control()
    print(f"SYNTHETIC negative control · {row} {verdict}")
    _, files, result = replay.verified_snapshot(directory)
    require(result["source"] == "synthetic" and result["policy"] == "restored",
            "incomplete synthetic rehearsal")
    print("SYNTHETIC REPLAY · ticket handover (scripted notes)")
    for line in files["handover.md"].decode("utf-8").splitlines():
        if line.startswith("    - T-"):
            print(line)
    print("Review · pending drafts rejected · separate typed approvals simulated for the "
          "restart and read-only metrics rule")
    summary(result)
    require(tamper(directory) == result, "unexpected shift in tamper test")
    print("OK · expected copy rejection · original unchanged · offline rehearsal only")


def main():
    parser = argparse.ArgumentParser(
        description=__doc__, allow_abbrev=False,
        epilog="report reads the last started shift unless --pack is given. "
               "It returns 0 for a verified handover, 1 for an unsealed alert and 2 for unavailable evidence.",
    )
    parser.add_argument("command", choices=("pack", "verify", "tamper", "demo", "report"))
    parser.add_argument("--pack", help="existing evidence directory for verify, tamper or report")
    args = parser.parse_args()
    os.umask(0o077)
    root = POLICY.parent / "evidence"
    try:
        if args.command in ("pack", "demo"):
            require(args.pack is None, "pack and demo always create a new synthetic shift")
            from tests.rehearsal import generate
            print("SYNTHETIC REPLAY · simulated agent, approvals and OpenShell records · real loopback mocks "
                  "and offline prover", flush=True)
            directory = generate(root)
            print(f"Pack · evidence/{directory.name}", flush=True)
            if args.command == "demo":
                demo(directory)
            return 0
        directory = Path(args.pack) if args.pack is not None else publish.latest(root)
        if args.command == "report":
            from .report import render
            status, text = render(directory)
            if args.pack is None:
                require(publish.latest(root) == directory, "selected shift changed during report")
            print(text)
            return status
        if args.command == "tamper":
            tamper(directory)
            return 1  # the verifier rejected the edited copy, as required
        summary(replay.verify(directory))
        return 0
    except (*ERRORS, AttributeError, AssertionError) as exc:
        # Never echo free-form fields, service output or contents of a malformed pack.
        if args.command == "report":
            from .report import diagnostic
            print(f"FAIL · Report unavailable. {diagnostic(exc)}", file=sys.stderr)
            print("Effects unknown. Inspect the service, ticket and loaded policy before repeating any action.",
                  file=sys.stderr)
        else:
            print(f"FAIL · {reason(exc)}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
