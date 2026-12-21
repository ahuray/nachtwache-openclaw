import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test from "node:test";

import plugin from "./index.mjs";

const readJSON = (name) => JSON.parse(readFileSync(new URL(name, import.meta.url), "utf8"));
const sandbox = { mode: "all", backend: "openshell" };
const gateway = { exec: { host: "gateway" } };
const collect = (config) => plugin.securityAuditCollectors[0]({ config });
const roster = (entries) => ({
  agents: { ownership: "explicit", defaults: { sandbox }, entries },
  tools: gateway,
});

function check(findings, expected) {
  assert.deepEqual(findings.map(({ title }) => title),
    expected.map(([id]) => `Agent ${id} routes exec to the Gateway`));
  findings.forEach((finding, i) => {
    const [, key] = expected[i];
    assert.equal(finding.checkId, "nachtwache.exec-host-routing");
    assert.equal(finding.severity, "critical");
    assert.ok(finding.detail.includes(`${key}=gateway`));
    assert.match(finding.detail, /OpenShell/);
    assert.match(finding.detail, /mode=all/);
    assert.match(finding.detail, /configuration/i);
    assert.match(finding.remediation, /review/i);
    assert.match(finding.remediation, /fence/i);
  });
}

test("package and manifest expose only one declarative collector, with no tool registration", () => {
  const pkg = readJSON("package.json");
  const manifest = readJSON("openclaw.plugin.json");
  assert.equal(pkg.type, "module");
  assert.deepEqual(pkg.openclaw.extensions, ["./index.mjs"]);
  assert.equal(plugin.id, "nachtwache-audit");
  assert.equal(manifest.id, plugin.id);
  assert.deepEqual(manifest.configSchema, { type: "object", properties: {}, additionalProperties: false });
  assert.equal(plugin.securityAuditCollectors.length, 1);
  assert.equal(typeof plugin.securityAuditCollectors[0], "function");
  assert.equal(plugin.register(new Proxy({}, {
    get() { assert.fail("registration must not use the plugin API"); },
    set() { assert.fail("registration must not write to the plugin API"); },
  })), undefined);
});

test("operator inherits the global route and clears when the route is removed", () => {
  const agents = { entries: { operator: { sandbox } } };
  check(collect({ agents, tools: gateway }), [["operator", "tools.exec.host"]]);
  assert.deepEqual(collect({ agents }), []);
});

test("agent route wins over global sandbox, automatic and node settings", () => {
  for (const host of ["sandbox", "auto", "node", undefined]) {
    const config = roster({ operator: { tools: gateway } });
    config.tools = { exec: { host } };
    check(collect(config), [["operator", "agents.entries.operator.tools.exec.host"]]);
  }
});

test("agent sandbox fields override independently, including shared scope", () => {
  check(collect({
    agents: {
      ownership: "explicit",
      defaults: { sandbox: { mode: "off", backend: " openshell " } },
      entries: {
        first: { sandbox: { mode: "all" } },
        second: { sandbox: { mode: "all", scope: "shared", backend: "openshell" } },
        third: { sandbox: { backend: "openshell" } },
      },
    },
    tools: gateway,
  }), [["first", "tools.exec.host"], ["second", "tools.exec.host"]]);
  check(collect({
    agents: {
      defaults: { sandbox: { mode: "all", backend: "docker" } },
      entries: { operator: { sandbox: { backend: " OpenShell " } } },
    },
    tools: gateway,
  }), [["operator", "tools.exec.host"]]);
});

test("exactly the affected agents appear, naming the effective host keys", () => {
  const config = roster({
    inherited: { tools: { exec: { mode: "ask" } } },
    operator: { tools: gateway },
    remote: { tools: { exec: { host: "node" } } },
    local: { tools: { exec: { host: "sandbox" } } },
    automatic: { tools: { exec: { host: "auto" } } },
    partial: { sandbox: { mode: "non-main" } },
    disabled: { sandbox: { mode: "off" } },
    different: { sandbox: { backend: "docker" } },
  });
  const result = collect(config);
  check(result, [["inherited", "tools.exec.host"], ["operator", "agents.entries.operator.tools.exec.host"]]);
  assert.doesNotMatch(result[0].detail, /agents\.entries/);
});

test("unrelated and incomplete configurations never produce this finding", () => {
  for (const config of [
    undefined, {}, { tools: gateway }, { agents: { defaults: { sandbox } } },
    { tools: gateway, agents: { entries: { operator: { sandbox: { backend: "openshell" } } } } },
    { tools: gateway, agents: { entries: { operator: { sandbox: { mode: "all" } } } } },
    { agents: { defaults: { sandbox, tools: gateway }, entries: { operator: {} } } },
    ...["node", "sandbox", "auto", "unknown", "Gateway"].map((host) => ({
      ...roster({ operator: {} }), tools: { exec: { host } },
    })),
  ]) {
    assert.deepEqual(collect(config), []);
  }
});

test("defaults apply to implicit main only when the roster is absent", () => {
  check(collect({ agents: { defaults: { sandbox } }, tools: gateway }), [["main", "tools.exec.host"]]);
  assert.deepEqual(collect(roster({})), []);
  assert.deepEqual(collect({ agents: { defaults: { sandbox }, list: [] }, tools: gateway }), []);
});

test("legacy list uses original indices, first normalized ID wins, entries take precedence", () => {
  const config = {
    agents: {
      defaults: { sandbox },
      list: [
        { id: "local", tools: { exec: { host: "sandbox" } } },
        { id: "Operator", tools: gateway },
        { id: "operator", tools: gateway },
        { id: "LOCAL", tools: gateway },
      ],
    },
    tools: gateway,
  };
  check(collect(config), [["operator", "agents.list[1].tools.exec.host"]]);
  config.agents.entries = { Primary: { tools: gateway } };
  check(collect(config), [["primary", "agents.entries.Primary.tools.exec.host"]]);
  config.agents.entries = { "_Watch-": { tools: gateway } };
  check(collect(config), [["_watch", "agents.entries._Watch-.tools.exec.host"]]);
  config.agents.entries = {};
  assert.deepEqual(collect(config), []);
});

test("malformed agent entries and unsafe names cannot become diagnostic text", () => {
  const config = roster({
    "bad name": {},
    "operator\ncritical": {},
    "test\x1b[2J": {},
    ["a".repeat(65)]: {},
    invalid: null,
    array: [],
    ambiguous: { sandbox: { backend: 42 } },
    operator: {},
  });
  check(collect(config), [["operator", "tools.exec.host"]]);
  assert.deepEqual(collect(roster(null)), []);
  assert.deepEqual(collect(roster([])), []);
});

test("reads only config, never mutates it, never copies unrelated data and is repeatable", () => {
  const sentinel = "PRIVATE_MOCK_VALUE";
  const config = roster({ operator: { name: sentinel, workspace: sentinel } });
  config.models = { providers: { mock: { apiKey: sentinel } } };
  config.gateway = { auth: { token: sentinel } };
  const ctx = new Proxy({ config }, {
    get(target, key) {
      assert.equal(key, "config");
      return target.config;
    },
  });
  const original = structuredClone(config);
  const run = () => plugin.securityAuditCollectors[0](ctx);
  const result = run();
  check(result, [["operator", "tools.exec.host"]]);
  assert.ok(!JSON.stringify(result).includes(sentinel));
  assert.deepEqual(run(), result);
  assert.deepEqual(config, original);
  result[0].title = "modified by caller";
  check(run(), [["operator", "tools.exec.host"]]);
});
