// Match the roster read by OpenClaw 2026.12.14. A keyed roster takes
// precedence over the legacy array. Only an absent roster implies main.
function* agents({ entries, list }) {
  if (entries !== undefined) {
    if (isRecord(entries)) {
      for (const [id, agent] of Object.entries(entries)) {
        yield [id, agent, `agents.entries.${id}`];
      }
    }
  } else if (list !== undefined) {
    if (Array.isArray(list)) {
      for (const [index, agent] of list.entries()) {
        yield [agent?.id, agent, `agents.list[${index}]`];
      }
    }
  } else {
    yield ["main", {}, ""];
  }
}

function isRecord(value) {
  return value !== null && typeof value === "object" && !Array.isArray(value);
}

function collectRouting({ config }) {
  const findings = [];
  const seen = new Set();
  const defaults = config?.agents?.defaults?.sandbox;
  const globalHost = config?.tools?.exec?.host;

  for (const [key, agent, path] of agents(config?.agents ?? {})) {
    // Only a bounded agent key can become diagnostic text. Names, workspace
    // paths, free-form settings and the rest of the audit context stay private.
    if (!isRecord(agent) || typeof key !== "string" || !/^[a-z0-9_][a-z0-9_-]{0,63}$/i.test(key)) continue;
    // The pinned normalizer strips trailing dashes on underscore-led IDs.
    const id = (key.startsWith("_") ? key.replace(/-+$/, "") : key).toLowerCase();
    if (seen.has(id)) continue;
    seen.add(id);

    const sandbox = agent.sandbox;
    if ((sandbox?.mode ?? defaults?.mode) !== "all") continue;
    if (sandbox?.backend != null && typeof sandbox.backend !== "string") continue;
    const backend = sandbox?.backend?.trim() || defaults?.backend;
    if (typeof backend !== "string" || backend.trim().toLowerCase() !== "openshell") continue;

    const localHost = agent.tools?.exec?.host;
    if ((localHost ?? globalHost) !== "gateway") continue;
    const target = localHost == null ? "tools.exec.host" : `${path}.tools.exec.host`;
    findings.push({
      checkId: "nachtwache.exec-host-routing",
      severity: "critical",
      title: `Agent ${id} routes exec to the Gateway`,
      detail: `OpenShell mode=all with ${target}=gateway. This configuration check cannot establish where a command ran.`,
      remediation: "Review the execution target before delegating. Remove any unintended Gateway override, check inherited settings and run the controlled fence.",
    });
  }
  return findings;
}

export default {
  id: "nachtwache-audit",
  name: "Nachtwache audit",
  description: "Check for an explicit Gateway exec route on agents configured for OpenShell.",
  securityAuditCollectors: [collectRouting],
  // Metadata discovery reads the array above. No second registration or tools.
  register() {},
};
