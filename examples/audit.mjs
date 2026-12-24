// Fixed toy records only. This file is separate from the plugin entry point.
import assert from "node:assert/strict";
import { spawnSync } from "node:child_process";
import { existsSync, readFileSync, realpathSync, writeFileSync } from "node:fs";
import { dirname, join, resolve } from "node:path";

const pluginId = "nachtwache-audit";
const pluginDir = resolve(import.meta.dirname, "../plugin", pluginId);
const version = "2026.12.14";
const key = "nachtwache.exec-host-routing";
const title = "Agent operator routes exec to the Gateway";

function fixture(gateway, linked) {
  const config = {
    agents: {
      defaults: { sandbox: { mode: "all", backend: "openshell" } },
      entries: { operator: {}, reviewer: { tools: { exec: { host: "sandbox" } } } },
    },
    tools: gateway ? { exec: { host: "gateway" } } : {},
  };
  if (linked) {
    const hooks = { allowPromptModification: false, allowConversationAccess: false };
    config.plugins = {
      entries: { [pluginId]: { enabled: true, hooks } },
      load: { paths: [pluginDir] },
    };
  }
  return config;
}

function check(findings, expected) {
  assert(!findings.some(row => row.checkId.endsWith(".security_audit_failed") ||
    row.checkId.includes("suppress") || row.checkId.startsWith("gateway.probe_")));
  const matches = findings.filter(row => row.checkId === key);
  assert.equal(matches.length, expected);
  for (const row of matches) {
    assert.equal(row.severity, "critical");
    assert.equal(row.title, title);
    assert.equal(row.detail, "OpenShell mode=all with tools.exec.host=gateway. " +
      "This configuration check cannot establish where a command ran.");
  }
  return matches.length;
}

// These internal module names belong to the OpenClaw 2026.12.14 npm build.
// Check its version before importing anything. Never execute the CLI.
export async function compareNative(pkg, load, env) {
  const stateDir = env.OPENCLAW_STATE_DIR;
  assert.equal(env.OPENCLAW_PROFILE, "nightshift");
  assert.equal(pkg.name, "openclaw");
  assert.equal(pkg.version, version);
  const { runSecurityAudit } = await load("audit.runtime-CIbu5YB8");
  const { loadPluginMetadataSnapshot } = await load("plugin-metadata-snapshot-RcN3CL-i");
  const { resolvePluginRuntimeLoadContext } = await load("load-context.resolve-v0rrczLM");
  const { loadPluginMetadataRegistrySnapshot } = await load("metadata-registry-loader-jxl6gA0l");

  const counts = [];
  for (const [gateway, linked] of [[true, false], [true, true], [false, true]]) {
    const config = fixture(gateway, linked);
    const metadataSnapshot = loadPluginMetadataSnapshot({ config, env, stateDir });
    const entries = metadataSnapshot.index.plugins.filter(p => p.pluginId === pluginId && p.enabled);
    assert.equal(entries.length, Number(linked));
    if (linked) {
      assert.equal(entries[0].source, join(pluginDir, "index.mjs"));
      // An absent finding after restoration is meaningful only if still registered.
      const runtimeContext = resolvePluginRuntimeLoadContext({
        config, activationSourceConfig: config, env, metadataSnapshot,
      });
      const registry = loadPluginMetadataRegistrySnapshot({ runtimeContext, onlyPluginIds: [pluginId] });
      const own = registry.securityAuditCollectors.filter(row => row.pluginId === pluginId);
      assert.equal(own.length, 1);
      assert.equal(typeof own[0].collector, "function");
    }
    const report = await runSecurityAudit({
      config, env, stateDir, loadPluginSecurityCollectors: true, includeFilesystem: false, deep: false,
    });
    assert.equal(report.error, undefined);
    assert.equal(report.deep, undefined);
    assert.equal(report.suppressedFindings, undefined);
    // A missing check is meaningful only in a consistent native report.
    const summary = { critical: 0, warn: 0, info: 0 };
    assert(Array.isArray(report.findings));
    for (const row of report.findings) {
      assert(typeof row.checkId === "string" && /^\S+$/.test(row.checkId));
      assert(typeof row.severity === "string" && Object.hasOwn(summary, row.severity));
      summary[row.severity]++;
    }
    assert.deepEqual(report.summary, summary);
    counts.push(check(report.findings, Number(linked && gateway)));
  }
  return counts;
}

// Keep OpenClaw output private. Only the three checked counts reach the parent.
export async function worker() {
  const pkg = JSON.parse(readFileSync("/openclaw/package.json", "utf8"));
  const counts = await compareNative(pkg, name => import(`/openclaw/dist/${name}.mjs`), process.env);
  writeFileSync(3, counts.join(","));
}

function isolatedComparison() {
  assert(existsSync(join(pluginDir, "index.mjs")));
  const local = resolve(import.meta.dirname, "../node_modules/openclaw");
  const global = resolve(dirname(process.execPath), "../lib/node_modules/openclaw");
  const root = realpathSync(existsSync(local) ? local : global);
  const home = "/tmp/home";
  const stateDir = join(home, ".openclaw-nightshift");
  const child = spawnSync("bwrap", [
    "--unshare-all", "--die-with-parent", "--new-session",
    "--ro-bind", "/usr", "/usr", "--ro-bind-try", "/lib", "/lib", "--ro-bind-try", "/lib64", "/lib64",
    "--ro-bind", process.execPath, "/node", "--ro-bind", root, "/openclaw",
    "--ro-bind", pluginDir, "/plugin/nachtwache-audit", "--ro-bind", import.meta.filename, "/examples/audit.mjs",
    "--proc", "/proc", "--dev", "/dev",
    "--tmpfs", "/tmp", "--dir", home, "--chdir", home,
    "--", "/node", "--input-type=module", "--eval",
    "import { worker } from '/examples/audit.mjs'; await worker();",
  ], {
    env: {
      PATH: "/usr/bin:/bin", HOME: home, TMPDIR: "/tmp", OPENCLAW_PROFILE: "nightshift",
      OPENCLAW_STATE_DIR: stateDir, OPENCLAW_CONFIG_PATH: join(stateDir, "openclaw.json"),
    },
    stdio: ["ignore", "ignore", "ignore", "pipe"], encoding: "utf8", timeout: 30000, killSignal: "SIGKILL",
  });
  assert.equal(child.status, 0);
  assert.equal(child.output[3], "0,1,0");
}

async function run(args) {
  const useNative = args.length === 1 && args[0] === "--native";
  if (args.length && !useNative) {
    console.error("Usage: node examples/audit.mjs [--native]");
    return 2;
  }
  try {
    if (useNative) {
      isolatedComparison();
    } else {
      const { default: plugin } = await import("../plugin/nachtwache-audit/index.mjs");
      assert.equal(plugin.id, pluginId);
      assert.equal(plugin.securityAuditCollectors.length, 1);
      const [collect] = plugin.securityAuditCollectors;
      for (const gateway of [true, false]) check(collect({ config: fixture(gateway, false) }), Number(gateway));
    }
    const method = useNative ? `OpenClaw ${version} internal audit API` : "direct collector";
    console.log(`SYNTHETIC · ${method} · ${key}`);
    if (useNative) console.log("Stock    · Gateway route · finding absent");
    console.log(`${useNative ? "Linked  " : "Override"} · critical · ${title}`);
    console.log("Review the inherited tools.exec.host setting. Agent reviewer selects sandbox.");
    console.log("Restored · Gateway override removed · finding absent");
    console.log("Configuration only. Use a separate fence to check execution.");
    return 0;
  } catch {
    console.error(useNative ? `Comparison unavailable. Check Bubblewrap, the trusted OpenClaw ${version} package and collector.`
                            : "Comparison unavailable. Check the local collector.");
    return 1;
  }
}

if (process.argv[1] && realpathSync(process.argv[1]) === realpathSync(new URL(import.meta.url))) process.exitCode = await run(process.argv.slice(2));
