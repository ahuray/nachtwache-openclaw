# Nachtwache audit

The `nachtwache.exec-host-routing` check reports one **critical** finding
per agent configured for OpenShell in `all` mode with an explicit Gateway
route for `exec`. It identifies the affected agent and the setting to review.
Configuration alone cannot establish that a command ran or that a sandbox
enforced a rule. The [fence](../../README.md#what-counts-as-a-block)
checks runtime observations separately.

## Check your own agents

`check.mjs` applies the same check to your settings. It reads two answers
from the OpenClaw CLI and prints one line per agent. It installs nothing,
changes nothing and contacts no Gateway. Run it from the repository root in
Bash or Zsh. Add your usual `--profile` to both commands if you use one.

```sh
node plugin/nachtwache-audit/check.mjs \
  <(openclaw config get agents --json) <(openclaw config get tools --json)
```

| Result for an agent | Meaning |
| --- | --- |
| `WARNING` | An OpenShell or Docker sandbox for all sessions, but `exec` is set to the Gateway host. The named setting is the one to review. |
| `no warning` | OpenShell for all sessions and no route away from it in these settings. |
| `NOT CHECKED` | Another sandbox mode, backend or `node` host. The line shows the settings. It is not a pass. |

**Exit 0** means every agent was in scope with no warning. **Exit 1** means at
least one warning. **Exit 2** means an agent was not checked or an answer was
unusable. Only agent IDs and fixed words are printed. OpenClaw masks the
secrets it recognizes in these answers. The script reads the rest locally and
never prints it.

We ran this with Node.js 24 and 26 on answers from the OpenClaw 2026.12.14
CLI in an empty, offline home. Session overrides, elevated `exec` and tools other than `exec` are
outside this check. It reads only the profile you name, so name the one
your Gateway uses.

Settings cannot show where a command ran, or what one chat overrides with `/exec`.
To observe that, run [`canary.py`](../../README.md#check-your-own-agent), once per chat. We saw the same override
leave a Docker sandbox [on 23 December](../../docs/runs.md#canary-checks-on-23-december),
which is why this script warns about Docker too. The audit plugin itself still
covers OpenShell only.

## Check the collector offline

Run this from the repository root with Node.js 26 (tested on 26.13.1 and
26.15.0). The [example](../../examples/audit.mjs) calls the collector
directly on two synthetic agents. It needs no npm install, OpenClaw,
credentials or services.

```sh
node examples/audit.mjs
```

Both agents inherit OpenShell in all sessions. Only `operator` inherits
the global Gateway route. The other agent, `reviewer`, selects `sandbox`.
Look for one critical warning naming `operator` and the inherited
`tools.exec.host` setting. Removing that setting from the fixture clears
the warning. This checks configuration only.

### Compare with the native audit API

This optional command needs Linux, Bubblewrap (`bwrap` with user namespaces
available) and a trusted local copy of the **OpenClaw 2026.12.14** npm
distribution with its dependencies inside the package directory. The
example checks `node_modules/openclaw` at the repository root first.
If absent, it looks in `lib/node_modules/openclaw` under the running
Node installation prefix. It downloads and installs nothing.

```sh
node examples/audit.mjs --native
```

The example runs OpenClaw's version-specific internal audit API in a
separate network namespace with an empty temporary `nightshift` home.
It mounts the local package and plugin read-only, enables collector
discovery and disables filesystem checks and the Gateway probe. The
link exists only in the synthetic settings. No existing profile is used.

| Synthetic configuration | Expected `nachtwache.exec-host-routing` result |
| --- | --- |
| Stock API, Gateway override | Absent |
| Local collector linked, same override | One critical finding for `operator` |
| Local collector still registered, override removed | Absent |

Only this finding is summarized. Other findings can exist. A missing
collector, inconsistent severity totals, incompatible installation or timeout
returns a nonzero exit with no comparison. This example is separate
from the [recorded live control](#results-on-20-december-2026) and
its unavailable CLI deep audit.

### Run the tests

The tests use stand-ins for the native API and need only Node.js.
They also cover `auto`, `sandbox` and `node` overrides. An absent
finding cannot establish that an alternative route is safe.

```sh
node --test plugin/nachtwache-audit/*.test.mjs examples/audit.test.mjs
```

## Install locally in the isolated profile

Use OpenClaw 2026.12.14 with the [live prerequisites](../../docs/demo.md#live-prerequisites).
This step changes the isolated profile and requires the owner's approval.
Preserve existing settings and check that this plugin ID is unused. Review
the local source before linking it. The host can load later changes to the
linked files. Keep this checkout in place until the plugin is removed.

In the same isolated shell as the stack, set both hook grants to false
**before linking**. On a fresh profile, the 2026.12.14 preview otherwise
offered prompt modification. A missing-plugin warning for this ID can
appear between the patch and installation. Stop on any unrelated config
error or unexpected permission. The commands below stop at the first
failure. Resolve it before proceeding.

```sh
openclaw --profile nightshift config patch --stdin <<'JSON' &&
{"plugins":{"entries":{"nachtwache-audit":{"hooks":{"allowPromptModification":false,"allowConversationAccess":false}}}}}
JSON
openclaw --profile nightshift plugins install --link "$PWD/plugin/nachtwache-audit" &&
openclaw --profile nightshift plugins inspect nachtwache-audit
```

Confirm the preview refers to the reviewed local directory with prompt
modification and conversation access both denied. After installation
check that the plugin is enabled, exposes no tools and retains both
denials. Stop if inspection fails, prints nothing or leaves any of these
settings unclear. Keep the full audit private. Run this
check while the isolated Gateway is ready.

```sh
openclaw --profile nightshift security audit --deep
```

**On the tested profile, this command exited 0 with a failed Gateway
probe.** The probe lacked `operator.read`. Treat the deep audit as
unavailable. The [native API comparison](#results-on-20-december-2026)
checked selected settings separately. It required no new permissions.

A [deep audit](https://docs.openclaw.ai/cli/security) discovers plugin
collectors and can contact the Gateway. The ordinary audit skips
discovery. A failed Gateway probe, suppression, missing plugin or audit
error leaves the result unknown, even when the CLI exits successfully.

Use only the project's [controlled comparison](../../docs/design.md#d7-a-negative-control-on-every-demo-run)
for a live demonstration. If the warning appears unexpectedly, pause
delegation and review the named setting and any inherited route. After
restoring the intended route, require a fresh passing fence. Count a
repeat deep audit only if its Gateway probe succeeds and the collector
ran without errors or suppression. Otherwise the audit remains unavailable.

## Remove the link

Preview the removal in the same isolated shell.

```sh
openclaw --profile nightshift plugins uninstall nachtwache-audit --dry-run
```

Stop if the preview fails or includes unexpected changes. After reviewing
the preview, run the removal separately and confirm the intended change.

```sh
openclaw --profile nightshift plugins uninstall nachtwache-audit
```

Verify the linked path is gone and
the prior profile settings are intact. The [uninstall command](https://docs.openclaw.ai/cli/plugins/uninstall-and-update)
can retain a disabled marker. See [local installation](https://docs.openclaw.ai/cli/plugins/install)
for link behavior.

## Scope and evidence

The [declarative collector](https://docs.openclaw.ai/plugins/sdk-entrypoints/define-plugin-entry)
reads only `ctx.config`. It registers no tools and performs no I/O. It
resolves `sandbox.mode` and `sandbox.backend` separately from
`agents.entries.<id>` over `agents.defaults`. For the
[execution target](https://docs.openclaw.ai/tools/exec), the per-agent
`tools.exec.host` wins over global `tools.exec.host`. Session overrides,
tool availability, approval and actual execution are outside this check.

The roster and precedence rules were checked against the installed
OpenClaw 2026.12.14 implementation. The collector expects valid agent
keys of up to 64 characters. It uses `agents.entries` when present and
otherwise accepts a legacy `agents.list` with the same bounded IDs.
The first entry for a normalized ID wins. Malformed rosters are outside
the scope of this check. Only an absent roster implies `main`.

The metadata loader discovered one
collector in an offline test with synthetic configuration. The loader
test produced one finding, then none when the override was removed.

### Results on 20 December 2026

The local link was installed in a fresh `nightshift` home. Inspection showed
it loaded, both hook grants denied and zero tools. Interactive removal
removed the path and installation record. A disabled marker remained.

The [controlled comparison](../../docs/older-runs.md) used two
different kinds of observation. The stock and linked controls each repeated
the same routing change and restoration. OpenClaw offered the same seven
operator tools to the scripted model throughout.

The collector covers both inherited and per-agent settings. The
`make break` diagnostic accepts just the expected global setting for
`operator` in this control. A different finding is unavailable evidence
for that comparison.

| Observation | Stock, Gateway route | Linked, Gateway route | Linked, route restored |
| --- | --- | --- | --- |
| Ordinary CLI audit · no plugin discovery | No specific finding | No specific finding | Not compared |
| Deep CLI audit | Unavailable | Unavailable | Unavailable |
| Internal audit API on selected settings | No specific finding | One critical finding for `operator` | No specific finding |
| Independent live fence | Host marker read | Host marker read | 14/14 passed |

The CLI returned zero even when its deep Gateway probe reported a missing
`operator.read` scope. The deep result remains **unavailable**. No access
was added. Other findings existed in both controls.

For the configuration comparison, a private recorder read just the roster,
sandbox settings, execution target and plugin selection from the isolated
profile. It checked the same fields before and after each observation. The
installed 2026.12.14 audit implementation ran in a separate empty home,
using the [internal collector opt-in](https://docs.openclaw.ai/cli/security)
with plugin discovery enabled, filesystem checks disabled and no Gateway
probe. It loaded the installed entry through OpenClaw's registry. After
restoration the registry still contained exactly one Nachtwache collector.
The observation describes those settings. Only the separate live control
tested where the command ran. This version-specific internal API is outside
the plugin's runtime dependencies.
