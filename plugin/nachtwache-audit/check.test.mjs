import assert from "node:assert/strict";
import { spawnSync } from "node:child_process";
import { mkdtempSync, readFileSync, rmSync, symlinkSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import test from "node:test";

const script = join(import.meta.dirname, "check.mjs");
const defaults = { sandbox: { mode: "all", backend: "openshell" }, maxConcurrent: 80 };
const gateway = { exec: { host: "gateway" } };
// The exact answer from OpenClaw 2026.12.14 for a section that was never set.
const unset = name => ({ ok: false, error: { type: "cli_error",
  message: `Config path is valid but unset: ${name}. The runtime default applies until you set an authored ` +
    `value with openclaw config set ${name} <value>.` } });

function check(agents, tools) {
  const directory = mkdtempSync(join(tmpdir(), "nachtwache-check-"));
  try {
    const paths = [agents, tools].map((value, i) => {
      const path = join(directory, `${i}.json`);
      writeFileSync(path, typeof value === "string" ? value : JSON.stringify(value));
      return path;
    });
    const before = paths.map(path => readFileSync(path, "utf8"));
    const run = spawnSync(process.execPath, [script, ...paths], { encoding: "utf8", env: {} });
    assert.deepEqual(paths.map(path => readFileSync(path, "utf8")), before);
    assert.doesNotMatch(run.stdout + run.stderr, /PRIVATE/);
    return run;
  } finally {
    rmSync(directory, { recursive: true });
  }
}

test("names each affected agent and keeps every unsupported setup explicit", () => {
  const entries = {
    "support-bot": { workspace: "/PRIVATE" }, helper: { tools: { exec: { host: "sandbox" } } },
    own: { tools: gateway }, notes: { sandbox: { mode: "non-main" } },
    box: { sandbox: { backend: "docker" } }, cage: { sandbox: { backend: "docker" }, tools: { exec: { host: "auto" } } },
    pod: { sandbox: { backend: "podman" } }, away: { tools: { exec: { host: "node" } } },
    odd: { sandbox: { backend: "PRIVATE" } }, "PRIVATE name": {},
  };
  const run = check({ ownership: "explicit", defaults, entries }, gateway);
  assert.equal(run.status, 1);
  for (const line of [
    /^support-bot +WARNING +exec leaves the OpenShell sandbox · tools\.exec\.host=gateway$/m,
    /^own +WARNING +.* · agents\.entries own tools\.exec\.host=gateway$/m,
    /^helper +no warning +OpenShell for all sessions · exec host sandbox$/m,
    /^notes +NOT CHECKED +sandbox mode non-main · backend openshell · exec host gateway$/m,
    /^box +WARNING +exec leaves the Docker sandbox · tools\.exec\.host=gateway$/m,
    /^cage +NOT CHECKED +sandbox mode all · backend docker · exec host auto$/m,
    /^pod +NOT CHECKED +sandbox mode all · backend podman · exec host gateway$/m,
    /^away +NOT CHECKED +.* exec host node$/m,
    /^odd +NOT CHECKED +.* backend unrecognized · exec host gateway$/m,
    /^\(unreadable agent\) +NOT CHECKED/m,
    /^10 agents read · 3 with a warning · 6 not checked$/m,
    /Settings cannot show where a command ran/,
  ]) assert.match(run.stdout, line);
});

test("always reports, also through a link, and never relies on a newer Node feature", () => {
  const directory = mkdtempSync(join(tmpdir(), "nachtwache-check-"));
  try {
    const link = join(directory, "check.mjs");
    symlinkSync(script, link);
    for (const path of [script, link]) {
      const run = spawnSync(process.execPath, [path], { encoding: "utf8", env: {} });
      assert.equal(run.status, 2);
      assert.match(run.stderr, /^Check unavailable\. Usage/);
    }
  } finally {
    rmSync(directory, { recursive: true });
  }
  const code = readFileSync(script, "utf8").replace(/^\/\/.*$/gm, "");
  assert.doesNotMatch(code, /import\.meta\.(main|dirname|filename)/);
});

test("never clears a repeated agent or a setting it cannot read", () => {
  const cases = [
    [{ ops: {}, OPS: { tools: gateway } }, {}, /^OPS +NOT CHECKED +repeats an earlier agent ID$/m],
    [{ ops: {} }, { exec: "PRIVATE" }, /^ops +NOT CHECKED +settings not recognized$/m],
    [{ ops: { sandbox: "PRIVATE" } }, {}, /^ops +NOT CHECKED +settings not recognized$/m],
    [{ ops: { tools: "PRIVATE" } }, {}, /^ops +NOT CHECKED +settings not recognized$/m],
    [{ ops: { tools: { exec: ["PRIVATE"] } } }, {}, /^ops +NOT CHECKED +settings not recognized$/m],
  ];
  for (const [entries, tools, line] of cases) {
    const run = check({ defaults, entries }, tools);
    assert.equal(run.status, 2);
    assert.match(run.stdout, line);
  }
});

test("clears only when every agent is in scope", () => {
  for (const tools of [unset("tools"), {}, { exec: { host: "auto" } }]) {
    const run = check({ defaults, entries: { operator: {} } }, tools);
    assert.equal(run.status, 0);
    assert.match(run.stdout, /0 with a warning · 0 not checked/);
  }
  // A stock profile has no OpenShell sandbox. Silence there must not look like a pass.
  const stock = check({ entries: { main: {} }, defaults: { maxConcurrent: 80 } }, unset("tools"));
  assert.equal(stock.status, 2);
  assert.match(stock.stdout, /^main +NOT CHECKED +sandbox mode unset · backend unset · exec host unset$/m);
});

test("unusable answers never look like a result", () => {
  const agents = { defaults, entries: { operator: {} } };
  const invalid = { ok: false, error: { type: "cli_error", message: "OpenClaw config is invalid: PRIVATE" } };
  for (const [left, right] of [[agents, invalid], [invalid, {}], [unset("agents"), {}], [agents, unset("plugins")],
    ["PRIVATE", {}], [agents, ""], [[], {}], [{ entries: {} }, {}], [{ entries: "PRIVATE" }, {}]]) {
    const run = check(left, right);
    assert.equal(run.status, 2);
    assert.equal(run.stdout, "");
    assert.match(run.stderr, /^Check unavailable\. /);
  }
  assert.equal(spawnSync(process.execPath, [script], { env: {} }).status, 2);
});

test("legacy rosters and an absent roster follow the collector", () => {
  assert.match(check({ defaults, list: [{ id: "old" }] }, gateway).stdout, /^old +WARNING/m);
  assert.match(check({ defaults, list: [{ id: "old", tools: gateway }] }, {}).stdout, /agents\.list old tools\.exec\.host=gateway/);
  assert.match(check({ defaults }, gateway).stdout, /^main +WARNING/m);
});
