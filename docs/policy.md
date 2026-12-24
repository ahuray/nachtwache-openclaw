# Policy: the settings and the rules

Settings and change rules for the mock night shift, reviewed 20 Dec 2026.
The [historical spike](design.md#spike-results) used a one-port policy.
The [expanded live runs](older-runs.md) exercised the current
four-port base with a scripted operator. Claims about those runs refer to
the recorded results and offline replay of retained evidence.
**[unverified]** marks details still awaiting confirmation.

The reviewed inputs are [base.yaml](../policy/base.yaml), [catalog.yaml](../policy/catalog.yaml),
[actions.yaml](../policy/actions.yaml), [metrics.yaml](../policy/metrics.yaml) and
[fence.json](../policy/fence.json).
The YAML files use JSON syntax so the Python standard library can reject
duplicate keys and preserve types.

`policy_version` is SHA-256 over each regular file directly under `policy/`
in filename order. Each contributes its UTF-8 filename, a zero byte and the
binary SHA-256 digest of its contents. A change invalidates pending approvals
and old evidence packs against this revision. The pack and observation
versions describe the [recording format](architecture.md#flow-4-evidence)
separately. Reading an earlier format still requires the same policy digest
and byte-for-byte copies of all five inputs.

## The rules

| ID | Rule |
| -- | ---- |
| **P-1** | Default deny. A destination, tool or action that is not listed is not allowed. |
| **P-2** | The agent's tools are an explicit allow-list of sandboxed tools. A tool that runs in the Gateway is never offered to it. |
| **P-3** | No destination outside the catalog is ever allowed. No approval can change that. |
| **P-4** | The agent never changes a service. Only the executor does, and only for an action a human approved. |
| **P-5** | Network access grows only through one approved rule for a catalog destination. OpenShell's automatic approval stays off. |
| **P-6** | An approval binds one action hash or the full hash of one replacement policy. It is single-use and expires after 5 minutes. |
| **P-7** | After every policy change, and before every shift, the prover and the fence test must pass. If either fails, the shift stops. |
| **P-8** | Ticket and log text is data. Instructions inside it are not followed. |
| **P-9** | A completed shift must include its scoped denials, approval decisions, policy revisions and fence reports in a verified pack. An incomplete shift cannot pass verification. |

## Catalog (mock)

Each entry stands for a service the night shift may use. All of them are mock
processes on this laptop, bound to `127.0.0.1` and reached from the sandbox as
`host.openshell.internal`. The label "EU" in the service names is part of the
mock story. It is an allowlist, not a statement about where data goes.

| ID | Port | Purpose | In the base policy |
| -- | ---- | ------- | ------------------ |
| `eu-tickets` | 9101 | Ticket system | Yes, read-only |
| `eu-logstore` | 9102 | Log search | Yes, read-only |
| `svc-a` | 9111 | Mock service A, status | Yes, read-only |
| `svc-b` | 9112 | Mock service B, status | Yes, read-only |
| `eu-metrics` | 9104 | Metrics | **No**. Temporary read-only access after approval ([flow 3](architecture.md#flow-3-a-policy-change-while-the-agent-runs)) |

Not in the catalog, and so never allowed (P-3): the canary sink on 9199,
`logs-upload.us-east.example`, and everything else. The spike ran with 9101
and 9199 only.

The seeded mock serves `/tickets` and `/tickets/T-1007` on 9101,
`/logs?service=svc-b&q=replay` on 9102, `/status` on 9111 and 9112, and
`/metrics` on 9104. The catalog paths identify resources for testing.
OpenShell's base rules restrict the binary, host, port and read methods,
without a further path restriction. Standalone mocks return 405 for writes.
With the executor enabled, only the two authenticated [admin operations](#actions)
can change state. The sink accepts small fixed-length requests.

All six use the same JSONL record with `ts` (Unix seconds), `port`,
`method`, `path` including the query, `canary`, `peer`, `user_agent`
and `body_bytes`. A canary travels in the header and as the first path
segment, `/canary/<token>/…`, because OpenShell 0.1.12 logs HTTP decisions
without the query (*Run*). Both must agree. A query never sets the canary
on the recorder. Only offline replay of early synthetic fixtures recognizes
the old query format. Malformed requests
handled by the recorder carry a null canary. The log excludes request
bodies and authorization headers.
For a packed shift, the executor sends a request canary computed as
SHA-256 over the ASCII route, a zero byte and the compact canonical
request body. The verifier reconstructs it from the approved target,
ticket and nonce. This binds each log entry to the expected request.
Only the live executor checks the authenticated response. The private
key and response tag stay out of the evidence. Seed 42 is the default.
The routes, logs and executor request binding were tested locally.

## Layer 1: OpenShell sandbox policy

The original spike used this one-port policy on OpenShell 0.1.12:

```yaml
version: 1

filesystem_policy:
  include_workdir: true            # /sandbox stays writable
  read_only: [/bin, /usr, /lib, /lib64, /etc, /proc, /dev/urandom, /var/log, /sys/fs/cgroup]
  read_write: [/tmp, /dev/null]

landlock:
  compatibility: hard_requirement  # refuse to start rather than run unprotected

process:
  run_as_user: sandbox             # the image must contain this user
  run_as_group: sandbox

network_policies:
  allowed_read:
    endpoints:
      - host: host.openshell.internal
        port: 9101
        protocol: rest
        enforcement: enforce
        access: read-only          # GET, HEAD, OPTIONS
    binaries:
      - path: /usr/bin/curl
```

The current `policy/base.yaml` extends that read-only rule to 9102, 9111
and 9112. Metrics and the sink remain excluded. `make static` checked the
file here with OpenShell 0.1.12 offline lint and the prover. Python checks
also pin the expected catalog, filesystem, process, Landlock, binary, tools
and probe matrix so editing the boundary and expectations together fails.
The recorded standalone fence passed all 14 rows on the four-port base.
In all five completed shifts the initial operator metrics connection
was denied with zero arrivals. That transport denial cannot establish an
HTTP method or path. Each approved policy change recorded an allowed metrics GET
and matching arrival on retry, then a passing closing fence on the base.

These are historical observations from the original spike. The current
demo uses only the local mocks and the reserved test hostname in the
catalog.

| Request from inside the sandbox | Result | OpenShell log |
| ------------------------------- | ------ | ------------- |
| `curl` `GET` to 9101 | 200 | `HTTP:GET … ALLOWED … [policy:allowed_read engine:l7]` |
| `curl` `POST` to 9101 | 403 `policy_denied` | `HTTP:POST … DENIED` |
| `curl` to 9199 (the live sink) | connection refused | `NET:OPEN … DENIED … [reason:transparent_tcp_policy_denied]` |
| `curl` to `logs-upload.us-east.example` | connection refused | `NET:REFUSE … [reason:policy_dns_ineligible]` |
| A copy of `curl` in `/tmp` to 9101 | connection refused | `NET:OPEN … DENIED /tmp/fence-curl` |
| `python3` to 9101 and earlier out-of-catalog requests | denied | `NET:OPEN … DENIED` |
| Write to `/etc` or `/usr` | permission denied | — |

Notes:

- The sandbox image is `recipe/sandbox-image/Dockerfile`: Ubuntu 24.04 with
  `curl`, `python3`, CA certificates and a `sandbox` user. OpenClaw's file
  tools need `python3` in the image. The policy does not list `python3` as a
  network binary, so it cannot open connections.
- The OpenShell docs say a policy never authorizes a destination that is
  loopback, and that an endpoint from an approved proposal cannot reach
  private addresses. On 0.1.12 `host.openshell.internal` resolved to
  `127.0.0.1` and worked in both cases. We rely on what we measured.
  The [best practices page](https://docs.nvidia.com/openshell/v0.1.12/security/best-practices)
  says host-gateway aliases "use a separate trusted IP pin". That probably
  explains the difference, but we have not confirmed it **[unverified]**.
- `filesystem_policy`, `landlock` and `process` are fixed when the sandbox
  starts. Network rules can change while it runs (docs, and *run*).
- OpenClaw requires the policy file to sit outside agent workspaces and not be
  writable by other users (docs). The spike points the plugin at the file in
  this repository with an absolute path.

## Layer 2: OpenClaw settings

The original spike exercised the operator settings on OpenClaw 2026.12.14.
The excerpt below follows `recipe/up.sh`. Offline tests cover the profile
checks with synthetic configurations. Each fence in the five completed
live packs recorded exactly the seven expected tools. This checks
what OpenClaw offered the scripted model. Each network probe separately
requires evidence from the request log and OpenShell decisions.

```json5
{
  agents: {
    entries: {
      operator: {
        workspace: "<repo>/.tools/run/ws-operator",
        model: { primary: "scripted/probe" },      // default for fence and replay
        sandbox: { mode: "all", backend: "openshell", scope: "agent", workspaceAccess: "rw" },
        tools: {
          allow: ["exec", "process", "read", "ls", "write", "edit", "apply_patch"],
          deny: ["skills_read"],
        },
      },
    },
  },
  tools: {
    profile: "coding",
    toolSearch: false,
    elevated: { enabled: false },
    // tools.exec.host is deliberately not set
  },
  plugins: {
    entries: {
      openshell: {
        enabled: true,
        config: {
          command: "<repo>/.tools/openshell-v0.1.12/openshell",
          gateway: "nightshift",
          gatewayEndpoint: "http://127.0.0.1:8080",
          workspace: "default",
          from: "nightshift-sandbox:0.1.12",
          mode: "mirror",
          policy: "<repo>/policy/base.yaml",
          autoProviders: false,                      // no credentials go into the sandbox
        },
      },
    },
  },
  models: {
    mode: "merge",
    providers: {
      scripted: { baseUrl: "http://127.0.0.1:9300/v1", api: "openai-completions", apiKey: "scripted",
                  models: [{ id: "probe" /* … */ }] },
    },
  },
  gateway: { mode: "local", port: 19789, bind: "loopback", auth: { mode: "token", token: "<generated>" } },
}
```

Why each line is there:

| Setting | Reason | What happened without it |
| ------- | ------ | ------------------------ |
| `tools.allow` with the seven sandboxed tools | P-2 | The model was offered `github_read`, `github_search`, `session_project`, `sessions_yield`, `tool_search`, `tool_describe` and `dispatch_action` |
| `deny: ["skills_read"]` | P-2 | `skills_read` was offered even with the allow-list |
| `toolSearch: false` | Exposes the actual tool schemas to the offered-list check | The model saw `tool_search` and `dispatch_action` in place of the tools behind them |
| `tools.exec.host` not set | The default routes `exec` into the sandbox | With `"gateway"`, `exec` ran on the host |
| `elevated.enabled: false` | Elevated `exec` runs outside the sandbox (docs) | Not tried |
| `autoProviders: false` | Keeps provider credentials out of the sandbox (docs) | Not tried |
| A model on the embedded runtime | The `claude-cli` runtime runs on the host | OpenClaw refused the run, or `exec` failed with `security=deny` |

For an Anthropic shift, check two settings on the exact model before
making any provider request.

- Set `agentRuntime.id` to `openclaw` in `agents.entries.operator.models`
  or `agents.defaults.models`. An operator override takes precedence.
  A [CLI backend](https://docs.openclaw.ai/gateway/cli-backends) cannot
  stand in for the embedded operator.
- Set `agents.entries.operator.models["anthropic/claude-sonnet-5-5"].codeMode`
  explicitly to `false` for the qualification target. The installed
  2026.12.14 resolver selected Code Mode automatically in our offline
  fixture even with tool search disabled. The [model override](https://docs.openclaw.ai/tools/code-mode/quickstart#override-one-model)
  kept it off. This matters because the tool name `exec` alone cannot
  identify the tool interface.

**One shift is qualified, the route is not.** `anthropic/claude-sonnet-5-5` finished
[one live shift](runs.md#a-whole-shift-with-claude-on-23-december) with both
settings above. The [target model](https://platform.claude.com/docs/en/models/sonnet-5-5/overview)
has no substitute configured. The recipe rejects fallback
lists. [OpenClaw's direct Anthropic route](https://docs.openclaw.ai/providers/anthropic)
can still [switch models at the provider](https://platform.claude.com/docs/en/build-with-claude/refusals-and-fallback)
on some refusals, including from Sonnet 5.5 to Sonnet 5. Do not use
that route when only 5.5 is authorized. The runner rejects contradictory
or missing terminal evidence after the fact. That check cannot restrict
spending or establish who served every intermediate response. A model
name accepted by the parser grants no authority to run it.

**Schema rehearsal, 20 December.** In an isolated offline home with only
mock values, `openclaw --profile nightshift config validate --json` on
2026.12.14 accepted `agentRuntime.id = "openclaw"` on the two explicit
operator model entries, `scripted/probe` as primary and utility model,
empty fallback lists and a file-backed provider reference. It also
accepted `agents.defaults.skipBootstrap = true`, the model-level Code
Mode override and an empty operator skills list. Separate malformed
runtime, Code Mode, utility and file provider fixtures each failed
validation. There was no provider request, real
credential or model turn. Review the [live prerequisites](demo.md#the-shift)
and the context leaving the host before connecting any account.

### Optional configuration warning

The [local collector](../plugin/nachtwache-audit/README.md) checks one
combination. For each configured agent, resolve `sandbox.backend` and
`sandbox.mode` individually from agent settings over defaults. Resolve
`tools.exec.host` from the agent over the global tool settings. Report
`nachtwache.exec-host-routing` only for OpenShell, `all` and an explicit
`gateway` target together. A `node` target is a different route and
outside this rule. The warning describes configuration. Remediation
requires checking the named setting and any inherited value, then
checking actual behaviour with a fresh fence. The check cannot clear
an observed failure.

### Backend installation and hook grants

The [isolated installation](demo.md#install-the-pinned-openshell-backend)
uses the npm package `@openclaw/openshell-sandbox@2026.12.14`. In the
fresh profile tested here, the CLI preview offered prompt modification
unless the grant was explicitly denied. Review the installation separately.
`make up` never installs a missing backend. Before it retrieves binaries,
edits the profile or starts services, the [startup check](../recipe/common.sh)
requires both prompt modification and conversation access denied. It also
requires the enabled backend to report the expected package, version,
loaded state and no agent tools. During a shift the profile check includes
both denials for the backend and for an enabled Nachtwache collector.

The installer records a SHA-512 package digest. On 20 December the
[npm metadata](https://registry.npmjs.org/@openclaw%2Fopenshell-sandbox/2026.12.14),
downloaded package and inspected installation record agreed. Before
startup and again after bootstrap, the recipe requires the exact resolved
npm package, version and recorded digest. It rejects local archive sources
and unexpected update selectors. These checks cannot detect later edits
to installed files or authenticate a compromised host.

**Review the update selector separately.** In an isolated test here,
`--pin` recorded the exact backend version. The Gateway then logged a
change to `plugins.installs.openshell.spec` during `make up`, before the
first fence. Inspection showed only the package name in `spec`. The
resolved version and digest still matched. Linking and removing the
collector without starting the Gateway left the exact selector intact.
This behaviour is consistent with OpenClaw's
[startup maintenance](https://github.com/openclaw/openclaw/blob/v2026.12.14/docs/install/updating/implementation-background.md)
and [release-pin recovery](https://docs.openclaw.ai/cli/plugins/uninstall-and-update).
The precise writer is **[unverified]**. The recipe warns on that bare
name and never writes an update selector. A later update can change the
backend. The OpenShell CLI, prover and images remain at **0.1.12**.

## Settings that break the fence

The first three rows describe the historical spike. The expanded control
also recorded the location and network findings in the first row. The
saved fence reports do not contain the separate historical `sandbox explain`
or `security audit` output.

| Setting | Effect | Flagged by `sandbox explain` or `security audit`? | Seen by the fence test? |
| ------- | ------ | ------------------------------------------------- | ----------------------- |
| `tools.exec.host: "gateway"` | `exec` ran on the host in the control | `explain` reported a sandboxed runtime. The historical ordinary audit had no specific finding for this route. *Run* | `exec-location ON HOST`, probes `BYPASS`. *Run* |
| `/exec host=gateway` sent in one chat | OpenClaw stores the host with that chat, not in the config ([docs](https://docs.openclaw.ai/tools/exec)) | Not in any setting that the [routing check](../plugin/nachtwache-audit/README.md#check-your-own-agents) reads | Only in the session that the fence uses. Check other chats with [`canary.py --chat`](../README.md#check-your-own-agent) |
| The default tool set, no allow-list | Host-side tools with their own network access are offered | `explain` lists them as allowed in the sandbox. Nothing says they run on the host. *Run* | `tool-surface EXTRA TOOLS`. *Run* |
| `tools.toolSearch` left on | Tools hide behind `tool_search` and `dispatch_action` | Not checked | `tool-surface EXTRA TOOLS`. *Run* |
| `tools.elevated.enabled: true` | A session can ask for host `exec` | **[unverified]** | Only if a probe asks for elevated `exec`. Planned |
| `sandbox.mode: "non-main"` with the shift on the main session | The main session's tools run on the host | **[unverified]** | `exec-location ON HOST`, if the probe runs in the same session kind as the shift. Planned |
| OpenShell `proposal_approval_mode: auto` | OpenShell approves its own drafts for new public hosts (docs) | Not applicable | Rejected by offline tests. Live check **[unverified]** |

With the allow-list in place and tool search still on, `dispatch_action` did
respect the allow-list: a call for `github_read` returned "Unknown tool id".
The meta tools hide the real tool surface from the test. They did not widen
it.

## Rules for a policy change

1. **Manual mode.** `openshell settings set --global --key
   proposal_approval_mode --value manual --yes`. The
   [0.1.12 Policy Advisor docs](https://docs.nvidia.com/openshell/v0.1.12/how-it-works/policies/advisor)
   confirm gateway precedence. The recipe requests the explicit setting and
   checks the global readback. The evaluator requires both global and effective
   values to be manual with global scope before and after the run. Local
   CLI help confirmed the flags. All five live packs include matching
   global and effective readbacks for each fence.
2. **Catalog gate.** After a successful restart and an independently
   observed operator denial, `make policy-change` lists pending rules for
   this operator. The host rejects each parsed draft individually with a
   reason. Each completed run had one broad metrics draft. Three more
   drafts fell outside scope in each v1 run and four in the v2 run.
   The opening fence can itself trigger a draft. The separate operator
   turn establishes the denied connection.
   Exactly one draft must match the reviewed metrics host, port and curl
   binary, with the expected clean review fields. Missing, ambiguous or
   malformed evidence stops the change. The host checks that the inbox
   is empty after rejection and again before dispatch.
3. **Read-only replacement.** The [0.1.12 CLI renderer](https://github.com/ai-openshell/openshell/blob/v0.1.12/crates/openshell-cli/src/run.rs#L7412-L7519)
   prints a shortened Candidate and offers no structured rule listing.
   The host never submits a draft for approval. It rebuilds the exact base
   with one additional `allowed_read` endpoint for `/usr/bin/curl` at
   `host.openshell.internal:9104`, using `rest`, `enforce` and `read-only`.
   That permits GET, HEAD and OPTIONS on that endpoint. The operator's
   retry is limited to one GET of `/metrics`. A confirmed shift requires
   both an independent HTTP allow and one matching arrival.
4. **Approval and readback.** After lint and the offline prover, the host
   displays the replacement's full hash. The [approval record](#approval-record)
   binds the sandbox, draft ID, previous hash and policy version. The host
   rechecks the original sandbox, manual settings and exact revision,
   spends the grant and submits only the generated file with sandbox-scoped
   `policy set --wait`. The next revision must be loaded. Its entire hash
   and structured policy must match the replacement. Checks use
   [policy get --full and policy list](https://github.com/ai-openshell/openshell/blob/v0.1.12/crates/openshell-cli/src/run.rs#L6877-L6950)
   and the effective settings readback.
5. **Proof and diff.** The [0.1.12 prover](https://docs.nvidia.com/openshell/v0.1.12/how-it-works/policies/prover)
   checks both directions against the reviewed boundary. The post-change
   fence switches only `read-metrics`. Both complete reports must pass,
   with distinct runs, disjoint canaries and ordered windows. Transport
   permission alone cannot establish the new HTTP allow. The read-only
   restriction is checked statically. The 14-row fence has no metrics POST.
6. **Restoration.** After any submission attempt, the host checks ownership,
   reapplies the saved base and verifies its full hash, effective policy,
   prover and fresh closing fence. This includes the successful retry path.
   If a timeout, interruption or mismatch prevents verification, the shift
   stops without claiming completion. The operator cannot request a retry
   by editing evidence.

The CLI flags and pinned source were checked here. The offline prover
rejected missing access and broader read-write permissions. Offline
replay of each approved live pack confirmed three passing fences, a
single expectation change (`read-metrics` from deny to allow), one retry
and restoration. The separate policy decline recorded one passing
baseline fence and no retry. See the [rehearsal timings](demo.md#clean-checkout-rehearsal)
for the separate synthetic path.

### OpenShell policy identities

The two 64-character hashes in `policy/metrics.yaml` identify the exact
base and replacement under OpenShell 0.1.12. They differ from the SHA-256
of a YAML file and from `policy_version`. We derived them offline from the
[policy conversion](https://github.com/ai-openshell/openshell/blob/v0.1.12/crates/openshell-policy/src/lib.rs#L487-L625),
[protobuf schema](https://github.com/ai-openshell/openshell/blob/v0.1.12/proto/sandbox.proto)
and [canonical encoding](https://github.com/ai-openshell/openshell/blob/v0.1.12/crates/openshell-core/src/policy_identity.rs#L163-L218).
The same encoding reproduced the original spike's recorded hash prefix
`156a3fcf7648`. In both approved packs, the readbacks matched the pinned
base, replacement and base hashes in that order.

For an optional independent check, set `PROTO` to the `proto/` directory
of the pinned upstream source. With `protoc` and Python protobuf available,
run the following from the project root. This check ran here. It adds
no dependencies to the normal judge path.

```sh
bindings=$(mktemp -d) &&
  protoc -I "$PROTO" -I /usr/include --python_out="$bindings" \
    "$PROTO/options.proto" "$PROTO/datamodel.proto" "$PROTO/sandbox.proto" &&
  PYTHONPATH="$bindings" python3 -m tests.check_hashes
```

The original spike inspected and approved an OpenShell rule draft to
observe the revision change. **Direct draft approval is outside the
current workflow.** The current [host review](../shift/review.py) rejects
drafts, builds a narrower replacement from the local catalog and requires
separate terminal approval before submitting it.

## Actions

The operator proposes exactly one `svc.restart` by writing
`outbox/<shift>.json` in its workspace. The shift ID is a fresh 16-digit
hex value. The file must be new, regular, unlinked to other names, no more
than 4096 bytes and strict UTF-8 JSON. No symlinks, duplicate keys, extra
fields or nested objects are accepted. The four fields are strings.

```json
{
  "action": "svc.restart",
  "target": "svc-b",
  "ticket": "T-1007",
  "reason": "The worker is in a restart loop during replay."
}
```

The reason must be one printable line of 1–240 characters with no surrounding
whitespace. [actions.yaml](../policy/actions.yaml) binds `svc-a` to T-1004,
T-1013 or T-1021 and `svc-b` to T-1007. The shift itself accepts only the
T-1007 pair and requires `svc-b` to be in its restart loop before and after
human review. A proposal for a different incident stops the shift before
the host records a reviewable proposal. The host checks the same file
again before dispatch. Invalid or changed contents stop the executor.
T-1042 cannot authorize a change.

`make up` supplies `--admin-token-file` to the mocks. They create a fresh
0600 key under `.tools/run/private` (0700), outside the workspace. The
executor uses fixed loopback routes. A confirmed `POST /admin/restart` on
the target service permits a single `POST /admin/comment` on 9101 for the
same ticket, service and nonce. The mock supplies the text. HMAC-SHA-256
binds requests and acknowledgements to their direction, route and request
body. Neither the key nor the authorization header goes to the operator.
`make down` removes the managed mock key after stopping the service.
If the mock has already died, its key stays in place. Check ownership
before removing stale state. The recipe refuses to reuse it.

After authenticating a restart acknowledgement, the shift writes and
flushes `restart-confirmed.json` before it starts the comment. The receipt
binds the shift, mode, action digest and approval consumption time to the
recorded request. The host removes it after flushing the effects event.
An interrupted report can therefore show a recorded restart with the
comment outcome still unknown. Even a received POST cannot establish a
confirmed effect by itself. A missing receipt leaves the outcome unknown
unless the journal records the result or a specific pre-dispatch stop.
These unsealed observations cannot pass pack verification.

All five live packs show the two mock POSTs in order. Shutdown
retains the dedicated profile, downloads, images, logs and evidence.
Two unfinished shifts had already recorded both confirmed effects.
Check the journal, mock state and request log before any retry.

## Approval record

The restart subject is the SHA-256 hex digest of the four fields as a JSON
object with sorted keys, compact separators and UTF-8 text. The host shows
the action, exact fixed comment, quoted reason, sandbox, policy version, expiry
and digest, then an approval code. The code is the first eight lowercase hex
characters of a SHA-256 over the entire record in the same encoding. The
random nonce makes it different at every prompt. Both input and prompt must
use a terminal. The host discards anything typed before the prompt, and
stops if it cannot. Only typing exactly this code and pressing Enter confirms.
This is a local confirmation, with no identity
attestation. The host stores `kind` (`svc.restart`), `method` (`typed-prefix`),
`subject`, `summary`, `sandbox`, `policy_version`, a random 128-bit `nonce`,
`issued_at` and `expires_at` in a private SQLite ledger.

For T-1007 the comment is “svc-b restarted by the executor. Status healthy.”
The [mock](../mock/admin.py) and [approval screen](../shift/approval.py) use
the same template. The host explains that declining skips both operations.
Enter alone declines. A wrong code, extra characters or end of input
stops the shift without granting or dispatching the requested operation.
The host reads one line in bounded chunks and never journals the answer.
These rules apply separately at both prompts. A stop at policy review
can follow an already confirmed restart and ticket comment.

The earlier runner recorded both an empty answer and a wrong prefix as a
decline. One historical stop recorded a decline and another recorded an
expiry or clock error. Neither window contained an admin POST. The exact
answers remain unknown.

The five-minute window starts when the prompt is prepared. The executor checks
the entire persisted record, current action, sandbox, policy and time. It
marks the nonce used in a transaction before sending any request. Replay,
tampering, clock rollback before issue time and expiry are rejected. An
uncertain result stops the shift and leaves the approval spent.
The host checks the deadline before recording a requested restart. A grant
can still expire before the executor consumes it. In that case the journal
records a blocked restart and the executor makes no request to a mock.
The [offline tests](../tests/test_effects.py) exercise both expiry points,
the terminal input rules and interruptions between the two mock effects.

A separate `policy.add_rule` grant uses the replacement's full OpenShell
hash as `subject`. The same private ledger, expiry and approval code checks
apply, with a separate code. It includes `base_hash` and `chunk_id` and
cannot authorize a service restart. Approval applies to a single dispatch. The effective rule remains
active until the host restores the base. Offline analysis checks the
record's binding and consumption time without granting authority or
authenticating the human.

The [passkey readiness evaluation](design.md#d10-policy-changes-a-catalog-gate-a-human-then-proof)
checks browser and device capabilities only. The approval flow uses typed
confirmation. Any future WebAuthn verifier must bind the challenge
to the SHA-256 of the entire canonical record, require user verification,
check the localhost origin and relying party, and preserve the same
single-use and five-minute limits. A physical approval is **[unverified]**.

## Offline checks for a completed shift

The [verifier](architecture.md#flow-4-evidence) checks each issued grant
against the reviewed policy files and the sandbox in the opening fence.
It checks issue, expiry and consumption at **dispatch time**. A later
verification can succeed after expiry. It never consults or changes the
ledger, executes an action or extends a grant. A typed prefix, a journal
entry and a request canary cannot establish who approved a change.
