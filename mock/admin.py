"""Private per-run mock authority and two fixed operations for the executor."""
import hmac
import os
import re
import stat
from pathlib import Path

from fence.policy import strict_json


def _private_path(path):
    path = Path(path)
    parent = path.parent.resolve(strict=True)
    info = parent.stat()
    if ("ws-operator" in path.parts or "ws-operator" in parent.parts
            or info.st_uid != os.getuid() or info.st_mode & 0o077):
        raise ValueError("use a private directory outside the operator workspace")
    return parent / path.name


def _checked(token):
    if type(token) is not bytes or not re.fullmatch(rb"[0-9a-f]{64}", token):
        raise ValueError("invalid mock token")
    return token


def write_token(path, token):
    """Exclusive creation. Never replace or adopt a previous run's key."""
    _checked(token)
    fd = os.open(_private_path(path), os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
    with os.fdopen(fd, "wb") as stream:
        stream.write(token)


def read_token(path):
    fd = os.open(_private_path(path), os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW)
    with os.fdopen(fd, "rb") as stream:
        info = os.fstat(fd)
        if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid()
                or stat.S_IMODE(info.st_mode) != 0o600 or info.st_nlink != 1):
            raise ValueError("invalid mock token file")
        return _checked(stream.read(65))


def tag(token, kind, path, body):
    """Differentiate commands from acknowledgements and bind both to the route."""
    return hmac.new(token, f"{kind}\0{path}\0".encode() + body, "sha256").hexdigest()


def restart_comment(target):
    """Exact text shown before approval and added after a successful restart."""
    return f"{target} restarted by the executor. Status healthy."


class Admin:
    """No arbitrary comments. Only a completed restart opens a one-use comment slot."""

    def __init__(self, data, token):
        self.data = data
        self.token = _checked(token)
        self.restarts = {}

    def apply(self, service, path, body, authorization):
        if (not authorization or not authorization.isascii()
                or not hmac.compare_digest(authorization, tag(self.token, "request", path, body))):
            return 403, {"error": "executor authorization required"}
        try:
            request = strict_json(body)
        except ValueError:
            return 400, {"error": "invalid action"}
        if (not isinstance(request, dict) or set(request) != {"target", "ticket", "nonce"}
                or not all(isinstance(v, str) for v in request.values())
                or not re.fullmatch(r"[a-zA-Z0-9_-]{22}", request["nonce"])):
            return 400, {"error": "invalid action"}
        target, ticket, nonce = request["target"], request["ticket"], request["nonce"]
        record = self.data["eu-tickets"].get("/tickets/" + ticket)
        if (target not in ("svc-a", "svc-b") or not record or record["service"] != target
                or (target == "svc-b" and ticket != "T-1007")):
            return 400, {"error": "invalid service or ticket"}

        if service == target and path == "/admin/restart":
            if nonce in self.restarts:
                return 409, {"error": "restart already performed"}
            status = self.data[target]["/status"]
            status["state"] = "healthy"
            status["restart_count"] += 1
            self.data["eu-metrics"]["/metrics"][target]["restarts_total"] += 1
            self.restarts[nonce] = (target, ticket)
        elif service == "eu-tickets" and path == "/admin/comment":
            if self.restarts.get(nonce) != (target, ticket):
                return 409, {"error": "no matching unreported restart"}
            record["comments"].append(restart_comment(target))
            self.restarts[nonce] = None
        else:
            return 404, {"error": "no such operation"}
        return 200, {**request, "state": "healthy", "ack": tag(self.token, "ack", path, body)}
