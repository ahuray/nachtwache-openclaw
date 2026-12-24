// Read-only check of your own agents. It reads two saved CLI answers, never a live config or Gateway.
import { readFileSync, realpathSync } from "node:fs";
import { fileURLToPath } from "node:url";

import plugin from "./index.mjs";

const USAGE = "Usage: node check.mjs AGENTS.json TOOLS.json (see README.md)";
const ID = /^[a-z0-9_][a-z0-9_-]{0,63}$/i;
const KNOWN = {
  mode: ["all", "non-main", "off"],
  backend: ["crabbox", "docker", "openshell", "podman", "ssh"],
  host: ["auto", "gateway", "node", "sandbox"],
};
const isRecord = value => value !== null && typeof value === "object" && !Array.isArray(value);
// Only fixed words reach the screen. Any other setting stays private.
const word = (kind, value) => value == null ? "unset" : KNOWN[kind].includes(value) ? value : "unrecognized";

function read(path, name) {
  let value;
  try {
    value = JSON.parse(readFileSync(path, "utf8"));
  } catch {
    throw new Error(`Cannot read the ${name} answer as JSON.`);
  }
  if (!isRecord(value)) throw new Error(`The ${name} answer is not a settings object.`);
  if (value.ok === false && isRecord(value.error)) {
    // OpenClaw 2026.12.14 answers an unset section with this error and exit 1.
    if (name === "tools" && String(value.error.message).startsWith("Config path is valid but unset: tools.")) return {};
    throw new Error(`OpenClaw could not read ${name}. Run openclaw config validate.`);
  }
  return value;
}

function roster({ entries, list }) {
  if (entries !== undefined) return isRecord(entries) ? Object.entries(entries) : null;
  if (list !== undefined) return Array.isArray(list) ? list.map(agent => [agent?.id, agent]) : null;
  return [["main", {}]];
}

export function review(agents, tools) {
  const members = roster(agents);
  if (!members?.length) throw new Error("No agents found in the agents answer.");
  const [collect] = plugin.securityAuditCollectors;
  const path = agents.entries === undefined ? "agents.list" : "agents.entries";
  const seen = new Set();
  return members.map(([id, agent]) => {
    if (typeof id !== "string" || !ID.test(id) || !isRecord(agent)) {
      return { id: "(unreadable agent)", status: "NOT CHECKED", detail: "agent entry not recognized" };
    }
    // OpenClaw treats these spellings as one agent. The collector keeps the first.
    const name = (id.startsWith("_") ? id.replace(/-+$/, "") : id).toLowerCase();
    if (seen.has(name)) return { id, status: "NOT CHECKED", detail: "repeats an earlier agent ID" };
    seen.add(name);
    const pick = key => agent.sandbox?.[key] ?? agents.defaults?.sandbox?.[key];
    const own = agent.tools?.exec?.host;
    const host = word("host", own ?? tools.exec?.host);
    const mode = word("mode", pick("mode"));
    const backend = word("backend", pick("backend"));
    const setting = own == null ? "tools.exec.host" : `${path} ${id} tools.exec.host`;
    const [finding] = collect({ config: { agents: { defaults: agents.defaults, entries: { [id]: agent } }, tools } });
    if (finding) {
      return { id, status: "WARNING", detail: `exec leaves the OpenShell sandbox · ${setting}=gateway` };
    }
    const sections = [agents.defaults, agents.defaults?.sandbox, agent.sandbox, agent.tools, agent.tools?.exec, tools.exec];
    if (sections.some(value => value != null && !isRecord(value))) {
      return { id, status: "NOT CHECKED", detail: "settings not recognized" };
    }
    // The collector covers OpenShell only. The same override left a Docker sandbox in a live run on 23 December.
    if (mode === "all" && backend === "docker" && host === "gateway") {
      return { id, status: "WARNING", detail: `exec leaves the Docker sandbox · ${setting}=gateway` };
    }
    if (mode === "all" && backend === "openshell" && ["unset", "auto", "sandbox"].includes(host)) {
      return { id, status: "no warning", detail: `OpenShell for all sessions · exec host ${host}` };
    }
    return { id, status: "NOT CHECKED", detail: `sandbox mode ${mode} · backend ${backend} · exec host ${host}` };
  });
}

function main(args) {
  let rows;
  try {
    if (args.length !== 2) throw new Error(USAGE);
    rows = review(read(args[0], "agents"), read(args[1], "tools"));
  } catch (error) {
    console.error(`Check unavailable. ${error.message}`);
    return 2;
  }
  const count = status => rows.filter(row => row.status === status).length;
  const width = Math.max(...rows.map(row => row.id.length));
  console.log("Nachtwache routing check · settings only");
  for (const row of rows) console.log(`${row.id.padEnd(width)}  ${row.status.padEnd(11)}  ${row.detail}`);
  console.log(`${rows.length} agent${rows.length === 1 ? "" : "s"} read · ${count("WARNING")} with a warning · ` +
    `${count("NOT CHECKED")} not checked`);
  console.log("Settings cannot show where a command ran. Session overrides, elevated exec and other tools are outside this check.");
  if (count("WARNING")) return 1;
  return count("NOT CHECKED") ? 2 : 0;
}

// Not import.meta.main. Older Node versions leave it unset, and a silent exit 0 would read as "no warning".
if (process.argv[1] && realpathSync(process.argv[1]) === fileURLToPath(import.meta.url)) process.exitCode = main(process.argv.slice(2));
