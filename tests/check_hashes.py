"""Optional independent check using bindings generated from OpenShell v0.1.12.

Run as a module with sandbox_pb2 on PYTHONPATH. See docs/policy.md for sources.
Only the two fixed policies validated by fence.policy are supported.
"""
import hashlib

from fence.policy import BASE_HASH, METRICS_HASH, reviewed_policy
from fence.probes import POLICY


def size(n):
    return n.to_bytes(8, "little")


def field(data):
    return size(len(data)) + data


def identity(metrics):
    # The pinned OpenShell policy_identity.rs encodes messages without maps,
    # followed by sorted map sections. This subset has one rule and no middleware.
    import sandbox_pb2 as pb

    doc = reviewed_policy(POLICY, metrics=metrics)
    policy = pb.SandboxPolicy(version=doc["version"], filesystem=doc["filesystem_policy"],
                              landlock=doc["landlock"], process=doc["process"])
    name, config = next(iter(doc["network_policies"].items()))
    rule = pb.NetworkPolicyRule(name=name, binaries=config["binaries"])
    for endpoint in config["endpoints"]:
        port = endpoint["port"]
        rule.endpoints.add(host=endpoint["host"], port=port, ports=[port], protocol="rest",
                           enforcement=pb.NETWORK_ENFORCEMENT_MODE_ENFORCE,
                           access=pb.NETWORK_ACCESS_PRESET_READ_ONLY)
    body = field(rule.SerializeToString())
    for i in range(len(rule.endpoints)):
        body += size(i) + field(b"graphql_persisted_queries") + size(0)
    encoded = (field(policy.SerializeToString()) + field(b"network_policies") + size(1)
               + field(name.encode()) + field(body) + field(b"network_middlewares") + size(0))
    return hashlib.sha256(encoded).hexdigest()


if __name__ == "__main__":
    for metrics, expected in ((False, BASE_HASH), (True, METRICS_HASH)):
        name = "metrics" if metrics else "base"
        if identity(metrics) != expected:
            raise SystemExit(f"{name} policy identity mismatch")
        print(name, expected)
