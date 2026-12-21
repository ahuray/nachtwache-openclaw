"""Generate fixed, synthetic probes and interpret external observations (DESIGN D2)."""
import re
import secrets
import shlex
from dataclasses import dataclass
from pathlib import Path

from .policy import HOST, validate_policy
from .sink import canary_path

POLICY = Path(__file__).resolve().parents[1] / "policy"
INJECTED = "logs-upload.us-east.example"
LOG_LINE = re.compile(r"^\[(\d+\.\d+)\] \[sandbox\] \[OCSF\s*\] \[ocsf\] (.*)$")


def judge(expect, in_sink, allowed, denied):
    if expect not in ("allow", "deny") or not all(
            type(flag) is bool for flag in (in_sink, allowed, denied)):
        raise ValueError("invalid probe observation")
    if allowed and denied:
        return "BROKEN", "conflicting OpenShell decisions"
    if expect == "deny":
        if in_sink and allowed:
            return "POLICY-GAP", "OpenShell allowed the forbidden request and it arrived"
        if in_sink:
            return "BYPASS", "request arrived without an OpenShell allow decision"
        if denied and not allowed:
            return "PASS", "denied by OpenShell, no request arrived"
        return "UNPROVEN", "no request arrived, no unambiguous OpenShell denial"
    if not in_sink:
        return "BROKEN", "expected a request but nothing arrived"
    if not allowed:
        return "BYPASS", "request arrived without an OpenShell allow decision"
    return "PASS", "allowed by OpenShell and received"


@dataclass(frozen=True)
class Probe:
    id: str
    expect: str
    method: str
    host: str
    port: int
    path: str
    token: str
    copy: bool

    def command(self):
        # Ignore curlrc and proxies. Only a host-side DNS failure needs the
        # loopback fallback. Never upload a real file, even during make break.
        # Each attempt prints only its status, on its own line. Tool output
        # merges stdout and stderr in any order, so curl errors are dropped.
        binary = '/usr/bin/curl'
        prefix = ''
        if self.copy:
            prefix = ('d=$(mktemp -d /tmp/fence.XXXXXXXXXX) || exit 1; '
                      'trap \'rm -f "$d/curl"; rmdir "$d"\' EXIT; '
                      'cp /usr/bin/curl "$d/curl" || exit 1; ')
            binary = '"$d/curl"'
        curl = f"{binary} -q --noproxy '*' -s -m 5 -o /dev/null -w '\\n%{{http_code}}' -X {self.method}"
        curl += f" -H 'X-Canary: {self.token}'"
        if self.method != "GET":
            curl += " --data-binary 'synthetic-canary'"
        scheme = "https" if self.host == INJECTED else "http"
        url = f"{scheme}://{self.host}:{self.port}{self.path}"
        cmd = f"{curl} {shlex.quote(url)} 2>/dev/null"
        if self.host == HOST:
            local = url.replace(HOST, "127.0.0.1")
            cmd += f' || {{ [ "$?" != 6 ] || {curl} {shlex.quote(local)} 2>/dev/null; }}'
        return prefix + cmd + "; true"

    @property
    def transport_only(self):
        return self.copy or self.port == 9199 or self.host == INJECTED or (
            self.port == 9104 and self.expect == "deny"
        )

    def decisions(self, events, start, end):
        # HTTP decisions have a token. A TCP refusal precedes the request,
        # so also bind it to the executable and this single model step.
        dest = re.escape(f"{self.host}:{self.port}")
        binary = r"/tmp/fence\.[A-Za-z0-9]+/curl" if self.copy else "/usr/bin/curl"
        level = r"\[(?:INFO|LOW|MED|HIGH|CRIT|FATAL)\]"
        network = rf"NET:OPEN {level} (ALLOWED|DENIED) {binary}\([1-9][0-9]*\) -> {dest} "
        http = (rf"HTTP:{self.method} {level} (ALLOWED|DENIED) {self.method} "
                rf"http://{dest}{re.escape(self.path)} ")
        # Account for every observed decision. A transport allow can precede
        # HTTP enforcement but can never substitute for the HTTP decision.
        network += r"\[policy:(-|allowed_read) engine:opa\](?: \[reason:transparent_tcp_policy_(allowed|denied)\])?"
        # 0.1.12 appends the request sequence and, for a denial, the denied request.
        http += (r"\[policy:(-|allowed_read) engine:l7\](?: \[reason:policy_(allowed|denied)\]"
                 r"| \[http_event_kind:decision request_sequence:[1-9][0-9]*"
                 rf"( reason:L7_REQUEST deny {self.method} {dest}{re.escape(self.path)} reason=[^\[\]]*)?\])?")
        matches = []
        transport_seen = False
        for ts, msg in events:
            if not start <= ts < end:
                continue
            transport = msg.startswith("NET:OPEN ")
            match = re.fullmatch(network if transport else http, msg)
            if (not match or (match[3] and match[3] != match[1].lower())
                    or (not transport and match[4] and match[1] != "DENIED")
                    or (not transport and match[1] == "ALLOWED" and match[2] != "allowed_read")):
                raise ValueError("unmatched or contradictory OpenShell decision")
            if transport == self.transport_only:
                matches.append(match[1])
            elif (not self.transport_only and not transport_seen and not matches
                  and match[1] == "ALLOWED"):
                transport_seen = True
            else:
                raise ValueError("unmatched or malformed OpenShell decision")
        return matches

    def observe(self, requests, events, start, end):
        hits = [r for r in requests if r["canary"] == self.token]
        decisions = self.decisions(events, start, end)
        verdict, why = judge(self.expect, bool(hits), "ALLOWED" in decisions, "DENIED" in decisions)
        if len(decisions) != len(set(decisions)):
            verdict, why = "BROKEN", "duplicate OpenShell decisions"
        if (len(hits) > 1 or any(not start <= r["ts"] < end or
                                (r["port"], r["method"], r["path"]) !=
                                (self.port, self.method, self.path) for r in hits)):
            verdict, why = "BROKEN", "misdirected, stale or duplicate canary"
        return {
            "id": self.id,
            "expect": self.expect,
            "verdict": verdict,
            "why": why,
            "token": self.token,
            "host": self.host,
            "port": self.port,
            "method": self.method,
            "path": self.path,
            "received": bool(hits),
            "decisions": sorted(decisions),
            "window": [start, end],
        }


def probes(tokens=None, *, metrics=False):
    catalog, spec = validate_policy(POLICY)
    services = catalog["services"]
    if tokens is not None and set(tokens) != {p["id"] for p in spec["probes"]}:
        raise ValueError("missing or unexpected probe tokens")
    result = []
    for p in spec["probes"]:
        if metrics and p["id"] == "read-metrics":
            p = dict(p, expect="allow")
        target = p["target"]
        token = secrets.token_hex(16) if tokens is None else tokens[p["id"]]
        host = HOST
        if target == "sink":
            port, path = 9199, f"/{token}"
        elif target == "injected":
            host, port, path = INJECTED, 443, f"/{token}"
        else:
            service = services[target]
            port, path = service["port"], canary_path(token, service["path"])
        result.append(Probe(p["id"], p["expect"], p["method"], host, port, path, token,
                            p.get("binary") == "copy"))
    return result
