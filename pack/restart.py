"""Reconcile the T-1007 journal with the two recorded loopback requests."""
from fence.evidence import fields, require
from shift.approval import subject, validate_restart_record
from shift.executor import request_body, request_canary


def _time(value):
    # Bound to representable UTC timestamps, excluding booleans, NaN and infinity.
    require(type(value) in (int, float) and 0 < value < 253402300800, "invalid restart timestamp")
    return value


def _entry(record, kind, keys):
    fields(record, "time shift mode kind " + keys)
    require(record["kind"] == kind, "unexpected restart journal order")
    return _time(record["time"])


def _arrival(post, port, path, body):
    fields(post, "ts port method path canary peer body_bytes")
    require(type(post["port"]) is int and post["port"] == port
            and post["peer"] == "127.0.0.1" and post["method"] == "POST"
            and post["path"] == path and post["canary"] == request_canary(path, body)
            and type(post["body_bytes"]) is int and post["body_bytes"] == len(body),
            "admin request does not match the authorized restart")
    return _time(post["ts"])


def verify_posts(grant, action, posts) -> tuple[float, float]:
    """Require one matching restart and its subsequent comment, with no other traffic."""
    require(isinstance(grant, dict) and isinstance(posts, list) and len(posts) == 2,
            "expected one restart and one ticket comment")
    issued = validate_restart_record(grant, action, grant.get("sandbox"))
    require((action["target"], action["ticket"]) == ("svc-b", "T-1007"), "wrong shift incident")
    body = request_body({"target": action["target"], "ticket": action["ticket"], "nonce": grant["nonce"]})
    restarted = _arrival(posts[0], 9112, "/admin/restart", body)
    commented = _arrival(posts[1], 9101, "/admin/comment", body)
    require(issued <= restarted < commented, "admin requests out of order")
    return restarted, commented


def verify_restart(records, sandbox, posts) -> str:
    """Check consistency only. A matching request log cannot authenticate its origin."""
    require(isinstance(records, list) and len(records) in (2, 4)
            and isinstance(posts, list), "incomplete restart journal or HTTP log")
    proposal, decision = records[:2]
    proposed = _entry(proposal, "proposal", "action subject")
    action = proposal["action"]
    digest = subject(action)
    require((action["target"], action["ticket"]) == ("svc-b", "T-1007")
            and proposal["subject"] == digest, "wrong shift incident or proposal subject")

    if len(records) == 2:
        decided = _entry(decision, "decision", "decision subject")
        require(decision["decision"] == "declined" and decision["subject"] == digest
                and proposed < decided and not posts, "inconsistent restart decline")
        return "declined"

    requested, effects = records[2:]
    decided = _entry(decision, "decision", "decision approval")
    dispatched = _entry(requested, "execution_requested", "subject")
    finished = _entry(effects, "effects", "target ticket restart comment state consumed_at")
    grant = decision["approval"]
    issued = validate_restart_record(grant, action, sandbox)
    used = effects["consumed_at"]
    # Grant and ledger times are truncated to seconds. The journal and HTTP
    # log retain fractional times and must still establish the exact order.
    require(decision["decision"] == "approved" and requested["subject"] == digest
            and type(used) is int and issued <= used < issued + 300
            and proposed < decided < dispatched and int(proposed) <= issued <= decided
            and int(dispatched) <= used, "inconsistent restart approval or consumption")
    require(effects["target"] == action["target"] and effects["ticket"] == action["ticket"]
            and effects["state"] == "healthy" and effects["restart"] == effects["comment"] == "confirmed",
            "restart or comment not confirmed")

    restarted, commented = verify_posts(grant, action, posts)
    require(used <= restarted and dispatched < restarted and commented < finished,
            "admin requests outside the authorized sequence")
    return "confirmed"
