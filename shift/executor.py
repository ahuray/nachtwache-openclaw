"""Host-only executor for exactly one approved mock restart and its ticket comment."""
import hashlib
import hmac
import json
from http.client import HTTPConnection, HTTPException

from fence.policy import strict_json
from mock.admin import read_token, tag

from .approval import consume, validate_action
from .interrupts import defer_interrupts


class ExecutionError(ValueError):
    """Report each side effect separately. Unknown outcomes require reconciliation."""

    def __init__(self, message, effects):
        self.effects = effects
        super().__init__(message)


def request_body(request):
    return json.dumps(request, sort_keys=True, separators=(",", ":")).encode()


def request_canary(path, body):
    """Correlate a log entry with a nonce-bearing request without logging the body."""
    return hashlib.sha256(path.encode("ascii") + b"\0" + body).hexdigest()


def _post(port, path, request, token, *, record_canary):
    # No proxy, redirects, automatic retries or destination supplied by the proposal.
    body = request_body(request)
    headers = {"Content-Type": "application/json", "Authorization": tag(token, "request", path, body)}
    if record_canary:
        headers["X-Canary"] = request_canary(path, body)
    client = HTTPConnection("127.0.0.1", port, timeout=3)
    try:
        client.request("POST", path, body=body, headers=headers)
        with client.getresponse() as response:
            if (response.status != 200 or response.getheader("Content-Type") != "application/json"
                    or response.getheader("Transfer-Encoding") is not None):
                raise ValueError("unexpected admin response")
            raw = response.read(1025)
            if len(raw) > 1024 or response.getheader("Content-Length") != str(len(raw)):
                raise ValueError("invalid admin response length")
        return raw, body
    finally:
        client.close()


def _authenticate(raw, request, token, path, body):
    result = strict_json(raw)
    ack = result.pop("ack", None) if isinstance(result, dict) else None
    if (result != {**request, "state": "healthy"} or not isinstance(ack, str)
            or not ack.isascii() or not hmac.compare_digest(ack, tag(token, "ack", path, body))):
        raise ValueError("invalid admin acknowledgement")


def execute(approval, action, sandbox, ledger, token_file, *, with_consumption=False,
            on_restart=None, on_complete=None):
    action = validate_action(action).copy()
    approval = approval.copy() if type(approval) is dict else approval
    target, ticket = action["target"], action["ticket"]
    effects = {"target": target, "ticket": ticket, "restart": "not-attempted", "comment": "not-attempted"}
    try:
        token = read_token(token_file)
    except (OSError, ValueError):
        raise ExecutionError("private mock executor key unavailable", effects) from None

    consumed_at = consume(approval, action, sandbox, ledger)
    request = {"target": target, "ticket": ticket, "nonce": approval["nonce"]}
    port = {"svc-a": 9111, "svc-b": 9112}[target]
    for operation, destination in (("restart", port), ("comment", 9101)):
        effects[operation] = "unknown"
        path = "/admin/" + operation
        failure = f"mock {operation} outcome unknown, do not retry"
        try:
            raw, body = _post(destination, path, request, token, record_canary=with_consumption)
        except (OSError, HTTPException, ValueError):
            raise ExecutionError(failure, effects) from None
        # Leave HTTP interruptible. Once a reply authenticates, its record
        # must survive the pending signal, before any further dispatch.
        with defer_interrupts():
            try:
                _authenticate(raw, request, token, path, body)
            except ValueError:
                raise ExecutionError(failure, effects) from None
            effects[operation] = "confirmed"
            effects["state"] = "healthy"
            if operation == "restart":
                if on_restart is not None:
                    on_restart(consumed_at)
            else:
                if with_consumption:
                    effects["consumed_at"] = consumed_at
                if on_complete is not None:
                    on_complete(effects.copy())
    return effects
