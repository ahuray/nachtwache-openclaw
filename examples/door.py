"""Follow one shift's temporary metrics access through OpenShell's own log lines.

    python3 -m examples.door PACK

The whole pack is verified first. Nothing is contacted. Times are UTC. Only the
request ID in the path and the text after the destination are left out.
"""
import re
import sys
import time
from pathlib import Path

from fence.cli import ERRORS, reason
from fence.evidence import require
from fence.policy import strict_json
from pack import replay

PORT = 9104
MOMENTS = (("metrics", "The agent asks for metrics"),
           ("fence-metrics", "The fence tests the new rule"),
           ("retry", "The agent retries once"),
           ("fence-restored", "The old policy is back, and the fence tries it"))
ANSWER = re.compile(r"^    (?:- )?T-1013:? (.+?[.;])(?: |$)", re.MULTILINE)


def clock(value):
    return time.strftime("%H:%M:%S", time.gmtime(value))


def door(directory):
    """Return printable lines, only for a shift that opened the access and closed it again."""
    _, files, result = replay.verified_snapshot(Path(directory))
    require(result["policy"] == "restored", "this shift did not open and restore metrics access")
    logs, arrivals = ({row["window"]: row["records"] for row in replay.records(files[name])}
                      for name in ("decisions.jsonl", "sink.jsonl"))
    approval, = [row for row in replay.records(files["events.jsonl"]) if row["kind"] == "policy_decision"]
    tokens = {name: row["token"] for name in ("fence-metrics", "fence-restored")
              for row in strict_json(files[f"{name}.json"])["rows"] if row["id"] == "read-metrics"}
    answer = ANSWER.search(files["handover.md"].decode())
    require(answer, "the handover has no answer for T-1013")
    lines = []
    for window, label in MOMENTS:
        seen = [line for line in logs[window] if f":{PORT} " in line or f":{PORT}/" in line]
        require(seen, "no OpenShell decision for this moment")
        # The fence's own listener checks carry other tokens.
        token = tokens.get(window, result["shift"])
        count = sum(row["port"] == PORT and row["canary"] == token for row in arrivals[window])
        arrived = {0: "nothing arrived", 1: "one request arrived"}.get(count, f"{count} requests arrived")
        lines.append(f"{clock(float(seen[0][1:seen[0].index(']')]))}  {label}")
        for line in seen:
            text = line.split("[ocsf] ", 1)[1].split(" [policy:")[0]
            lines.append("          OpenShell  " + re.sub(r"/canary/[0-9a-f]+/", "/…/", text))
        lines.append(f"          server     {arrived}")
        if window == "metrics":
            lines.append(f"{clock(approval['time'])}  A person {approval['decision']} one read-only rule")
        if window == "retry":
            lines.append(f"          agent      {answer[1].rstrip(';')}")
    return lines


def main(argv):
    if len(argv) != 1:
        print("Usage: python3 -m examples.door PACK", file=sys.stderr)
        return 2
    try:
        lines = door(argv[0])
    except ERRORS as exc:
        text = reason(exc)
        print(f"FAIL · {text}" + (", run make tools first" if ".tools/" in text else ""), file=sys.stderr)
        return 2
    print("\n".join(lines))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
