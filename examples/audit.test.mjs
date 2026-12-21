import assert from "node:assert/strict";
import { spawnSync } from "node:child_process";
import { copyFileSync, mkdirSync, mkdtempSync, rmSync } from "node:fs";
import { tmpdir } from "node:os";
import { join, resolve } from "node:path";
import test from "node:test";

import { compareNative } from "./audit.mjs";
import plugin from "../plugin/nachtwache-audit/index.mjs";

const run = (...args) => spawnSync(process.execPath, [join(import.meta.dirname, "audit.mjs"), ...args], {
  env: { OPENCLAW_PROFILE: "unrelated", UNRELATED: "PRIVATE_MOCK_VALUE" }, encoding: "utf8", timeout: 5000,
});

test("direct comparison works without OpenClaw and labels the simulated settings", () => {
  const result = run();
  assert.equal(result.status, 0, result.stderr);
  assert.equal(result.stderr, "");
  assert.match(result.stdout, /^SYNTHETIC · direct collector/);
  assert.match(result.stdout, /nachtwache\.exec-host-routing/);
  assert.match(result.stdout, /critical · Agent operator routes exec to the Gateway/);
  assert.match(result.stdout, /tools\.exec\.host/);
  assert.match(result.stdout, /Restored[^\n]*absent/);
  assert.doesNotMatch(result.stdout, /PRIVATE|unrelated|FENCE HOLDS|[Ss]tock|native API/);
});

test("no profile or arbitrary configuration input is accepted", () => {
  for (const args of [["--profile", "other"], ["--native", "PRIVATE_MOCK_VALUE"]]) {
    const result = run(...args);
    assert.equal(result.status, 2);
    assert.equal(result.stdout, "");
    assert.match(result.stderr, /Usage/);
    assert.doesNotMatch(result.stderr, /PRIVATE/);
  }
});

test("a missing collector is unavailable without printing a path or a partial result", t => {
  const root = mkdtempSync(join(tmpdir(), "audit-test-"));
  t.after(() => rmSync(root, { force: true, recursive: true }));
  mkdirSync(join(root, "examples"));
  const file = join(root, "examples", "audit.mjs");
  copyFileSync(join(import.meta.dirname, "audit.mjs"), file);
  for (const args of [[], ["--native"]]) {
    const result = spawnSync(process.execPath, [file, ...args], { env: {}, encoding: "utf8", timeout: 5000 });
    assert.equal(result.status, 1);
    assert.equal(result.stdout, "");
    assert.match(result.stderr, /^Comparison unavailable/);
    assert(!result.stderr.includes(root));
  }
});

const pkg = { name: "openclaw", version: "2026.12.14" };
const env = { OPENCLAW_PROFILE: "nightshift", OPENCLAW_STATE_DIR: "/tmp/home/.openclaw-nightshift" };
const pluginDir = resolve(import.meta.dirname, "../plugin/nachtwache-audit");
const source = join(pluginDir, "index.mjs");
const [collector] = plugin.securityAuditCollectors;
const entry = { pluginId: plugin.id, enabled: true, source };
const registration = { pluginId: plugin.id, collector };
const unrelated = { checkId: "unrelated", severity: "warn", title: "PRIVATE_MOCK_VALUE" };

// Exercise the comparison logic with stand-ins, including when OpenClaw is absent.
const api = {
  loadPluginMetadataSnapshot: ({ config }) => ({ index: { plugins: config.plugins ? [entry] : [] } }),
  resolvePluginRuntimeLoadContext: ({ config }) => ({ config }),
  loadPluginMetadataRegistrySnapshot: () => ({ securityAuditCollectors: [registration] }),
  runSecurityAudit({ config, deep, includeFilesystem, loadPluginSecurityCollectors, stateDir }) {
    assert.equal(deep, false);
    assert.equal(includeFilesystem, false);
    assert.equal(loadPluginSecurityCollectors, true);
    assert.equal(stateDir, env.OPENCLAW_STATE_DIR);
    if (!config.plugins) return { findings: [unrelated], summary: { critical: 0, warn: 1, info: 0 } };
    assert.deepEqual(config.plugins.load.paths, [pluginDir]);
    assert.deepEqual(config.plugins.entries[plugin.id], {
      enabled: true, hooks: { allowPromptModification: false, allowConversationAccess: false },
    });
    const own = collector({ config });
    return { findings: [unrelated, ...own], summary: { critical: own.length, warn: 1, info: 0 } };
  },
};
const compare = overrides => compareNative(pkg, () => ({ ...api, ...overrides }), env);

test("only selected counts leave the simulated stock, linked and restored comparison", async () => {
  assert.deepEqual(await compare({}), [0, 1, 0]);
});

test("inconsistent results during restoration cannot establish clearance", async () => {
  for (const edit of [
    result => { delete result.summary; },
    result => { result.summary.critical = 1; },
    result => { result.summary.warn = "1"; },
    result => { result.findings[0] = { ...unrelated, severity: "other" }; },
    result => { result.findings[0] = { ...unrelated, checkId: "" }; },
    result => { result.findings[0] = { ...unrelated, checkId: " " }; },
  ]) {
    let runs = 0;
    await assert.rejects(compare({ runSecurityAudit(args) {
      const report = api.runSecurityAudit(args);
      if (++runs === 3) edit(report);
      return report;
    } }));
    assert.equal(runs, 3);
  }
});

test("reject the wrong host package or profile before loading any code", async () => {
  let loads = 0;
  const load = () => { loads++; return api; };
  await assert.rejects(compareNative({ ...pkg, version: "2026.12.13" }, load, env));
  await assert.rejects(compareNative({ ...pkg, name: "another" }, load, env));
  await assert.rejects(compareNative(pkg, load, { ...env, OPENCLAW_PROFILE: "other" }));
  assert.equal(loads, 0);
});

test("an absent, duplicate or wrong collector cannot explain clearance", async () => {
  for (const rows of [[], [registration, registration], [{ ...registration, collector: null }]]) {
    await assert.rejects(compare({
      loadPluginMetadataRegistrySnapshot: ({ runtimeContext: { config } }) => ({
        securityAuditCollectors: config.tools.exec ? [registration] : rows,
      }),
    }));
  }
  await assert.rejects(compare({
    loadPluginMetadataSnapshot: ({ config }) => ({
      index: { plugins: config.plugins ? [{ ...entry, source: "elsewhere" }] : [] },
    }),
  }));
});

test("audit failure or an unexpected diagnostic never yields a successful comparison", async () => {
  for (const change of [
    () => ({ findings: [] }),
    findings => ({ findings: [...findings, ...findings] }),
    findings => ({ findings: [...findings, { checkId: "plugins.other.security_audit_failed" }] }),
    findings => ({ findings, suppressedFindings: [unrelated] }),
    findings => ({ findings, error: "PRIVATE_MOCK_VALUE" }),
    findings => ({ findings, deep: { gateway: { ok: true } } }),
    findings => ({ findings: findings.map(row => ({ ...row, severity: "info" })) }),
    findings => ({ findings: findings.map(row => ({ ...row, title: "Agent other routes exec to the Gateway" })) }),
    findings => ({ findings: findings.map(row => ({ ...row, detail: "PRIVATE_MOCK_VALUE" })) }),
  ]) {
    await assert.rejects(compare({ runSecurityAudit(args) {
      const report = api.runSecurityAudit(args);
      return { summary: report.summary, ...change(report.findings) };
    } }));
  }
});
