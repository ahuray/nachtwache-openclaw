"""One bounded, redacted diagnostic for break.sh. No input here decides a fence row."""
import sys

from fence.policy import strict_json

LIMIT = 512 * 1024
KEY = "nachtwache.exec-host-routing"
TITLE = "Agent operator routes exec to the Gateway"


def observation(kind, stream):
    raw = stream.read(LIMIT + 1)
    if len(raw) > LIMIT:
        raise ValueError
    data = strict_json(raw.decode("utf-8"))
    if not isinstance(data, dict) or "error" in data:
        raise ValueError
    if kind == "explain":
        sandbox = data.get("sandbox")
        if (data.get("agentId") != "operator" or not isinstance(sandbox, dict)
                or sandbox.get("mode") != "all" or sandbox.get("backend") != "openshell"
                or type(sandbox.get("sessionIsSandboxed")) is not bool):
            raise ValueError
        runtime = "sandboxed" if sandbox["sessionIsSandboxed"] else "direct"
        return f"runtime: {runtime}\n   mode: all\n   backend: openshell"

    if kind == "deep":
        deep = data.get("deep")
        gateway = deep.get("gateway") if isinstance(deep, dict) else None
        if (not isinstance(gateway, dict) or gateway.get("attempted") is not True
                or gateway.get("ok") is not True or gateway.get("error")):
            raise ValueError
    elif kind != "ordinary" or "deep" in data:
        raise ValueError
    rows = data.get("findings")
    if not isinstance(rows, list) or data.get("suppressedFindings"):
        raise ValueError
    counts = {"critical": 0, "warn": 0, "info": 0}
    found = False
    for row in rows:
        if not isinstance(row, dict) or "checkId" not in row:
            raise ValueError
        key, severity = row.get("checkId"), row.get("severity")
        if (not isinstance(key, str) or not key or not isinstance(severity, str) or severity not in counts
                or key.startswith("gateway.probe_") or key.endswith(".security_audit_failed")):
            raise ValueError
        counts[severity] += 1
        if key == KEY:
            detail = row.get("detail")
            if (found or severity != "critical" or row.get("title") != TITLE
                    or not isinstance(detail, str)
                    or not detail.startswith("OpenShell mode=all with tools.exec.host=gateway.")):
                raise ValueError
            found = True
    if data.get("summary") != counts or not all(type(n) is int for n in data["summary"].values()):
        raise ValueError
    status = f"critical · {TITLE}" if found else "not listed"
    others = len(rows) - int(found)
    return f"{kind} audit · {KEY} {status} · {others} other finding{'s' if others != 1 else ''}"


if __name__ == "__main__":
    try:
        print(observation(sys.argv[1], sys.stdin.buffer))
    except (OSError, ValueError, IndexError):
        raise SystemExit(1) from None
