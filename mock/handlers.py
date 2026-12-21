"""Loopback services, read-only unless initialized with a private executor key."""
from copy import deepcopy
from functools import partial
from threading import Lock

from fence.sink import sink

from .admin import Admin
from .data import generate

PORTS = {"eu-tickets": 9101, "eu-logstore": 9102, "svc-a": 9111, "svc-b": 9112, "eu-metrics": 9104}


def read(routes, method, path, query):
    if method not in ("GET", "HEAD", "OPTIONS"):
        return 405, {"error": "read-only service"}
    if path not in routes:
        return 404, {"error": "no such resource"}
    data = routes[path]
    if path == "/logs":
        service = query.get("service", [None])[0]
        text = query.get("q", [""])[0].casefold()
        data = {"lines": [line for line in data["lines"]
                          if (not service or line["service"] == service)
                          and text in line["msg"].casefold()]}
    return 200, data


def services(seed, admin_token=None):
    data = generate(seed)
    admin = Admin(data, admin_token) if admin_token is not None else None
    lock = Lock()

    def respond(service, method, path, query, *, body=b"", authorization=None):
        if admin is None:
            return read(data[service], method, path, query)
        with lock:
            if method == "POST" and path in ("/admin/restart", "/admin/comment") and not query:
                return admin.apply(service, path, body, authorization)
            # JSON encoding happens after releasing the lock. Return a consistent snapshot.
            return deepcopy(read(data[service], method, path, query))

    handlers = {9199: sink}
    for service, port in PORTS.items():
        routes = data[service]
        routes["/"] = {"ok": True, "service": service}
        handlers[port] = partial(respond, service)
    return handlers
