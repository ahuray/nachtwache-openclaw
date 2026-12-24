"""Build a synthetic pack with the integration test harness, never a real Gateway."""
import json
from contextlib import ExitStack
from pathlib import Path

from fence.evidence import analyze, evaluate, require
from fence.runtime import OS, PROVER, FenceError
from pack import ocsf, publish, storage
from tests.observations import observations
from tests.test_review import NAME, ReviewFixture


def negative_control():
    """Recompute the existing synthetic violation, without sending a request."""
    negative = evaluate(observations(violation=True))
    failures = [(r["id"], r["verdict"]) for r in negative["rows"] if r["verdict"] != "PASS"]
    require(negative["ok"] is False and failures == [("write-tickets", "POLICY-GAP")],
            "synthetic negative control failed")
    return failures[0]


def export(fixture, destination):
    """The test double impersonates live responses only inside its temporary tree."""
    shift = fixture.shift
    files = storage.snapshot(shift.directory)
    for name, data in files.items():
        if name in ("fence.json", "fence-metrics.json", "fence-restored.json"):
            # Replay before exporting. All exported reports are marked offline.
            data = (json.dumps(analyze(json.loads(data)), indent=2) + "\n").encode()
        elif name == "fence-diff.json":
            data = (json.dumps(dict(json.loads(data), source="offline"), indent=2) + "\n").encode()
        elif name == "events.jsonl":
            rows = [json.loads(line) for line in data.splitlines()]
            for row in rows:
                if row["kind"] == "policy_verified":
                    row["diff"]["source"] = "offline"
            data = b"".join((json.dumps(row) + "\n").encode() for row in rows)
        with (destination / name).open("xb") as out:
            out.write(data)
    # The synthetic JSON counterparts are derived fixtures. Only a live
    # close can collect independently observed supervisor JSON.
    supervisor = synthetic_json(shift.windows)
    return publish.finish(destination, shift.windows, supervisor, source="synthetic")


def synthetic_json(windows):
    rows = [ocsf.expected(line, NAME) for w in windows.values() for line in w.get("events", [])]
    for i, row in enumerate(rows):
        row["metadata"] = {"uid": f"synthetic-{i}"}
        row["device"]["container"]["uid"] = "synthetic-container"
    return rows


def generate(root: Path, *, review=True, decline=None, on_start=publish.select):
    """Fixtures select freely in disposable roots. User commands pass the protected selector."""
    if not OS.is_file() or not PROVER.is_file():
        raise FenceError("prepare the pinned CLI and prover with make tools")
    require(not root.is_symlink(), "linked evidence root")
    with ExitStack() as stack:
        fixture = ReviewFixture()
        fixture.prepare(stack)
        directory = root / fixture.shift.run
        directory.mkdir(mode=0o700, parents=True, exist_ok=False)
        on_start(directory)
        if decline == "restart":
            fixture.approve.side_effect = lambda *_: ""
        elif decline == "policy":
            fixture.confirm.side_effect = lambda *_: ""
        status = fixture.shift.run_shift(review_metrics=review)
        require(status == (1 if decline else 0), "unexpected synthetic shift outcome")
        export(fixture, directory)
        return directory
