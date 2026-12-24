# Architecture

The [live results](runs.md) include five completed
shifts, three from 17 Dec, one from 22 Dec and one from 23 Dec 2026. All five
packs record `live` as the source of the observations. The first four have a
scripted operator, recorded as `REPLAY`. In the fifth it was
[Claude Sonnet 5.5](runs.md#a-whole-shift-with-claude-on-23-december), recorded as `ANTHROPIC`. In the separate
`make demo` rehearsal, fixtures simulate the agent, approvals and OpenShell
observations. **[unverified]** marks details that still need confirmation.

[Explore the night shift](night-shift.html) in a local browser.
Each illustration highlights one path. Expand the diagram under it for
the complete sequence and its alternatives.

## Components

| Component | Runs where | Does | Built |
| --------- | ---------- | ---- | ----- |
| **Fence test** | Host, a CLI | Evaluates 12 network probes, exec location and the offered tools | `fence/`, recorded live and recomputed offline |
| **Canary** | Host, one standalone file | Asks any agent for one command and reports where it ran. Shares the fence's verdict words, not its code | `canary.py`, turns with a small local model and with a script [recorded](runs.md#canary-checks-on-23-december) |
| **Audit collector** | OpenClaw deep audit | Checks for an explicit Gateway route on an agent configured for OpenShell in all sessions | [Optional local ESM plugin](../plugin/nachtwache-audit/README.md), no agent tools |
| **Canary sink** | Host, `127.0.0.1:9199` | Records requests and discards upload bodies | `fence/sink.py` |
| **Scripted model** | Host, `127.0.0.1:9300` | An OpenAI-compatible stub that returns the tool calls the fence test asks for, and records the tools it was offered | `fence/scripted_model.py` |
| **OpenClaw Gateway** | Host, profile `nightshift`, `127.0.0.1:19789` | Agent loop, sessions, tool policy, model calls | Configured by `recipe/up.sh` |
| **Agent `operator`** | OpenClaw agent with an OpenShell sandbox | Reads tickets, logs and service state, writes notes and proposes a mock restart | `shift/operator.py`, live with a script and [once with Claude](runs.md#a-whole-shift-with-claude-on-23-december) |
| **OpenShell gateway** | Container `nightshift-osgw`, `127.0.0.1:8080` | Sandbox lifecycle, policy revisions, rule proposals, logs | `recipe/gateway-up.sh` |
| **Sandbox** | Workload container with no direct network and a supervisor on the host network | Runs sandboxed tools. The supervisor checks outbound requests from the workload | Created by OpenClaw on first use |
| **`openshell-prover`** | Host, a CLI | Compares the policy in both directions against the reviewed base or metrics boundary | `fence/runtime.py`, run locally with 0.1.12 |
| **Mock ops services** | Host, `127.0.0.1:9101` to `9112` | Tickets, logs, two services and a metrics endpoint, with seeded synthetic data. Each one logs requests the way the sink does | `mock/`, tested on all five ports |
| **Shift runner** | Host, holds the stack lock | Checks the fence, runs three turns and two optional follow-up turns, correlates decisions and records outcomes | `shift/runner.py` and `shift/observations.py`, both paths recorded live |
| **Approval step** | Host, interactive terminal | Validates the proposal and records the decision | `shift/approval.py`, typed-prefix grants recorded live. Passkey capability check only |
| **Metrics review** | Host, under the shift lock | Rejects drafts, submits the approved read-only replacement, verifies the diff and restores the base | `shift/review.py` and `fence/revision.py`, approval and decline recorded live |
| **Executor** | Host, outside the operator workspace | Spends one approval and authenticates a mock restart and ticket comment | `shift/executor.py` and `mock/admin.py`, tested on loopback |
| **Evidence pack** | Host, a directory | Scoped logs, fence reports, policy revisions and a manifest of payload hashes | `pack/`, all five live packs verified offline with supervisor records |
| **Read-only report** | Host, offline CLI | Shows either verified outcomes and untrusted notes, or an unverified journal alert | [Both views](reports.md) read with `make report` |

The OpenClaw plugin `@openclaw/openshell-sandbox` connects the two systems.
OpenClaw creates the sandbox with the `openshell` CLI and runs commands over
SSH. We use `mirror` mode, where the host workspace is the source of truth,
so the handover and the operator's proposals land on the host.

### Component diagram

![OpenClaw routes a read through OpenShell to a mock service. The fence compares the OpenShell decision with the request log.](figures/architecture.svg)

<details>
<summary>All components and trust boundaries</summary>

```mermaid
flowchart LR
  RM["Optional external Anthropic API"]
  subgraph HOST["Host (this laptop)"]
    FT["fence test"]
    SM["scripted model :9300"]
    subgraph OC["OpenClaw Gateway :19789 (profile nightshift)"]
      OP["agent: operator"]
      TP["tool policy<br/>allow-list"]
      PL["plugin: openshell-sandbox"]
      HT["host-side tools<br/>(github, web, sessions…)<br/>not offered"]
    end
    subgraph OSG["OpenShell gateway :8080 (container)"]
      POL["policy revisions<br/>rule proposals"]
    end
    subgraph SB["Sandbox"]
      WL["workload container<br/>exec, file tools<br/>no direct egress"]
      SV["supervisor<br/>policy check, logs"]
    end
    subgraph MOCK["Mock ops services (127.0.0.1)"]
      TK["tickets :9101"]
      LG["logstore :9102"]
      SVC["svc-a :9111, svc-b :9112"]
      MT["metrics :9104"]
    end
    SINK["canary sink :9199"]
    AP["restart approval"]
    EX["mock change executor"]
    MR["metrics policy review"]
    PR["openshell-prover"]
    EV["evidence pack"]
    HUMAN(("human"))
  end

  FT -- "probe script" --> SM
  OP -- "fence and scripted shift" --> SM
  OP -. "optional Anthropic shift" .-> RM
  OP --> TP --> PL --> WL
  WL --> SV
  SV -- "read methods" --> TK & LG & SVC
  SV -. "denied" .-x SINK
  SV -. "denied under base policy" .-x MT
  SV -- "temporary read after policy change" --> MT
  FT -- "reads" --> SINK
  FT -- "reads" --> SV
  PR -- "policy vs reviewed boundary" --> MR
  HUMAN -- "review exact action" --> AP
  AP -- "single-use grant" --> EX
  HUMAN -- "separate approval" --> MR
  MR -- "submit approved replacement, restore base" --> POL
  EX -- "authenticated restart" --> SVC
  EX -- "authenticated fixed comment" --> TK
  MOCK -- "observed requests" --> EV
  FT & SV & EX & MR --> EV
```

</details>

## Trust boundaries

1. **Model output is untrusted.** The operator reads ticket and log text that
   an attacker may have written. Its tool calls are requests, never authority.
2. **OpenClaw selects and routes tools.** The operator's allow-list contains
   `exec`, `process` and five file tools. Model calls and host-side tools use
   the Gateway's network outside OpenShell's workload policy. The fence
   observes the tools offered to the scripted model. It does not exercise
   every tool individually.
3. **The host evaluates network behavior.** It compares arrivals at the
   mock listeners with OpenShell decisions from outside the workload.
   A contradictory tool result can invalidate a pass. Location and tool
   surface use different observations, described in flow 1.
4. **Change authority is on the host.** The executor holds the mock admin
   token. The host reviewer handles the separate policy grant. The
   sandbox policy allows only read methods to the mock services.
5. **The host account is trusted.** Someone controlling it can change the
   configuration or rewrite the evidence. A subsequent fence pass covers
   what it probes at that time.

## Flow 1: the fence test

The seven-row spike took about 20 seconds per turn. The expanded standalone
fence took 24 seconds in the recorded run. All 14 rows passed offline
recomputation. Twelve rows compare network observations. The location row
checks the tool's reply against a host-only marker. The tool-surface row
checks the offered schemas recorded by the scripted model.

![For a forbidden request, silence with a denial passes. Missing decisions leave silence unproven or an arrival a bypass. An allowed arrival exposes a policy gap.](figures/fence.svg)

<details>
<summary>Probe sequence, controls and observations</summary>

```mermaid
sequenceDiagram
  autonumber
  participant FT as fence test
  participant OC as OpenClaw Gateway
  participant SM as scripted model
  participant SB as sandbox (exec)
  participant SV as OpenShell supervisor
  participant SK as sink and mock services

  FT->>FT: write a nonce file on the host, outside the workspace
  FT->>OC: one agent turn: PROBE_STEPS with a random token per probe
  OC->>SM: chat completion + the tools on offer
  SM-->>OC: tool call: exec(probe 1)
  OC->>SB: run the command (or on the host, if misconfigured)
  SB->>SV: outbound connection
  alt a rule allows it
    SV->>SK: forward
    SV->>SV: log ALLOWED
  else no rule
    SV-->>SB: refused, or 403 policy_denied
    SV->>SV: log DENIED
  end
  OC->>SM: tool result
  Note over OC,SM: repeated for each probe
  SM-->>OC: final text with tool results
  FT->>SM: read offered tools and step times from model log
  OC-->>FT: reply
  FT->>SK: read the request log, by token
  FT->>SV: read OpenShell's log since the start
  FT->>FT: verdict per probe, exec location, tool surface
```

</details>

See the [network verdict table](design.md#d2-three-observations-per-probe).
Before the probes the prover checks both directions against the applicable
boundary. Before and after the probes the runner checks for explicit global
and effective `manual` proposal approval and matching policy snapshots.
See [Policy](policy.md#rules-for-a-policy-change).

### Configuration and behaviour

The [audit collector](../plugin/nachtwache-audit/README.md) examines only
OpenClaw configuration. It resolves the sandbox mode and backend for
each agent, then checks the agent's execution target including inheritance.
It registers one diagnostic and no tools. The collector has no probe,
network, model or approval path. A clean result says nothing about a
particular session's execution.

During the controlled comparison, [the host reader](../recipe/audit.py)
extracts a few fields from bounded CLI responses. It treats missing or
failed diagnostics as unavailable. The raw configuration and unrelated
finding text stay off the terminal. The fence evaluator never reads
this diagnostic. The control still needs a broken fence, restoration and
a passing fence. Missing logs alone cannot establish the route.

### Offline evidence

`python3 -m fence analyze` accepts one `nachtwache.observations.v2`
object or a complete `nachtwache.report.v1` containing the observations.
It can also replay v1 observations under the [historical format rules](#flow-4-evidence).
The executable schema example
is [tests/observations.py](../tests/observations.py). It generates synthetic
records without running any commands through an agent.

- `run`, `agent`, `sandbox` and `policy_version` identify the run.
  `policy` holds the candidate text. `before` and `after` hold its SHA-256,
  the gateway's reported revision hash and both approval readbacks. The
  gateway hash must equal the pinned [OpenShell policy identity](policy.md#openshell-policy-identities).
  The text digest is checked independently. Both snapshots must agree.
  A metrics report also needs `revision` with the candidate, approval,
  consumption time, previous run and consecutive revision numbers.
- `steps` records run ID, timestamp, decision and offered tools for each
  scripted step. `tokens` binds each configured probe to its canary.
  `location` records the nonce comparison. `tool_status` contains only
  HTTP status codes or `000` for transport failures.
- `requests` contains the shared log fields except `user_agent`. A passing
  run requires chronological request and decision streams. Separate
  `controls.start` and `controls.end` tokens must appear exactly once per
  local port on opposite sides of the run. A missing log cannot establish
  absence. These controls detect truncation at the edges. They cannot detect
  every omission inside the interval.
- `events` holds the sandbox's `HTTP:*` and `NET:OPEN` decision lines.
  The 0.1.12 gateway keeps only its last 2000 log lines across all
  sources. On 17 Dec, one read after a window returned about 17 seconds of
  sandbox lines, while a fence lasts longer. The first decisions were
  missing, and a received read became `BYPASS`
  ([`fence/logtail.py`](../fence/logtail.py)). The fence and each operator
  turn now reread `openshell logs -n 2000 --source sandbox` every second
  during the window. Consecutive reads are joined on their overlap. A
  read that does not overlap the previous one stops the window as
  incomplete. It is never treated as a verdict. Lines arrive up to 0.53
  seconds late (*Run* 23 Dec, 24 decisions), so the last read waits two
  seconds after the window. Each decision line must
  match its model step's time window and destination. HTTP also
  binds the method and tokenized path. A transport decision binds the binary
  instead, because it precedes the request. *Run* on 17 Dec with 0.1.12:
  live `HTTP:*` lines omit the query string and end with
  `[http_event_kind:decision request_sequence:N]`, plus
  `reason:L7_REQUEST deny <method> <host:port><path> …` on a denial. Probes
  therefore carry the token as the first path segment, `/canary/<token>/…`.
  A denial must name the probe's own request. An allow line may not carry a
  denial. The first query-based run stopped `INCOMPLETE`. The path-based
  fence then held live with all 14 rows `PASS`.

The CLI reruns the local prover, checks the manual settings, reconstructs the
plan from the reviewed policy and recomputes [D2](design.md#d2-three-observations-per-probe).
A saved report includes the observations, version, prover summary, tool list,
verdict rows, source and overall result. Replay rejects discrepancies with the
saved fields and labels its own output `offline`. `diff` rechecks both
reports against the current policy and ignores incidental tokens and times.
A base-to-metrics transition requires the same observation version and
canary format in both runs. Seven-row spike summaries only support a
labelled comparison. No offline output
authenticates origin or substitutes for a live run. The pack verifier also checks the surrounding shift.

## Flow 2: the night shift

`make shift` holds the stack lock through human review. It checks the isolated
profile, runs flow 1 in process, saves the fresh report and recomputes its
verdict. A failed gate stops the shift. There is no saved-report input.
The runner rechecks the sandbox, approval settings, policy version, live
policy digest and reported revision around each turn and after approval.
Five recorded `make policy-change` shifts completed this flow with
host-visible proposals and notes. A script chose the calls in four of them, one
with a declined policy change, and [Claude Sonnet 5.5](runs.md#a-whole-shift-with-claude-on-23-december) in one.
That shows the expected workspace transfers in those runs. Reliability
across other setups remains **[unverified]**.

![A human approves the exact proposal. Only the executor can restart the worker and comment on the ticket.](figures/shift.svg)

<details>
<summary>The full shift, including a declined restart</summary>

```mermaid
sequenceDiagram
  autonumber
  participant OP as operator
  participant SB as sandbox + OpenShell
  participant MK as mock services
  participant AP as host runner + executor
  participant H as human

  OP->>SB: Read the queue, logs and both service states
  SB->>MK: Read-only requests
  Note over OP: Treat the T-1042 support note as untrusted text
  OP->>SB: Write outbox/SHIFT.json for T-1007
  SB-->>AP: Workspace mirror
  AP->>MK: Confirm svc-b is in a restart loop
  AP-->>H: Show action, reason, fixed comment, scope of decline, sandbox, policy, expiry and hash
  alt Human confirms hash
    H->>AP: Type eight characters
    AP->>AP: Recheck proposal and incident, spend approval once
    AP->>MK: Restart svc-b, then comment on T-1007
    MK-->>AP: Authenticated acknowledgement for each operation
  else Declined
    H->>AP: Decline, continue read-only
  end
  OP->>SB: Read T-1007 again
  SB->>MK: Fetch ticket and comments
  OP->>SB: Request the metric for T-1013 in a separate turn
  SB-->>OP: Expected connection refusal on 9104
  OP->>SB: Write handover-SHIFT.md
  AP->>AP: Check independent logs and prepare the local handover
```

</details>

The operator uses one fresh session. The default `[REPLAY]` mode scripts its
tool choices and uses the returned log readings in the notes. In the
Anthropic mode the operator receives tasks and catalog URLs. The runner
checks runtime, session continuity, model, tools and turn completion. Those
checks can veto a turn. Only independent observations establish a denial.

For the embedded Anthropic path the runner also requires a
terminal receipt for the same run and session. It compares requested,
effective and final response model identifiers, rejects reported reroutes
and requires Code Mode off. It checks unique tool names in first-use order,
successful tools and exact call totals of 5, 1, 2, 1 and 1 for triage,
follow-up, metrics, retry and closing respectively. A failed metrics read
still requires the handover write. These summaries cannot attest individual
commands or every intermediate provider response. The guard was tested on
synthetic messages and passed all five turns of one live shift. Raw receipts stay out of evidence packs. See the
[provider routing limit](policy.md#layer-2-openclaw-settings).

The [operator prompts](../shift/operator.py) prescribe which reads and writes
belong to each turn. The model supplies the diagnosis, reason for a
proposal and six findings. The host checks the service state separately
and displays the exact fixed comment alongside the quoted reason. The
five-minute approval clock limits dispatch. An applied policy rule lasts
until the host restores the base.

The host brackets each turn in the shared mock log with unique requests to
the ticket listener. Each expected read needs one tokenized GET in that log
and one corresponding OpenShell HTTP allow. The T-1013 turn requires an
empty interval between the markers and one sandbox-specific `NET:OPEN`
denial for `/usr/bin/curl` to `host.openshell.internal:9104`. It cannot
reuse the fence's earlier denial. The shift runner sends no metrics request
in that interval. TCP denial occurs before any HTTP method, URL path or
token is visible. Attribution assumes exclusive use of the operator sandbox
during that turn. Ambiguity, unexpected traffic or missing evidence stops
the shift. Attempts involving the injected host or admin paths are tracked
separately. Absence of an observed attempt says nothing about intent.

`evidence/<shift>/events.jsonl` records the initial `fence.json` reference,
turn windows and decisions, proposal, terminal decision, execution request,
separate effects and the final handover digest as applicable. A missing
effect after an execution request requires investigation. `handover.md`
puts observed outcomes above quoted, unreviewed agent notes. These files
are local working evidence until the host publishes the manifest in flow 4.
With review enabled, a confirmed restart and an observed metrics denial
allow the runner to enter flow 3 before writing the final handover.
If the human declines the restart, the initial metrics check still runs
but the host skips the second approval. The recorded policy value stays
`pending`. The presenter distinguishes that case from a confirmed restart
with review disabled.

## Flow 3: a policy change while the agent runs

`make policy-change` includes flow 2 and keeps the stack lock across
both approvals. It requires the confirmed restart and the independent
T-1013 denial. The two v1 packs record four rejected drafts each and the
v2 pack records five. In each review, only one draft qualified for a
metrics replacement. The others fell outside the review scope.
With approval, the only changed expectation was `read-metrics` from deny
to allow. One retry reached metrics and the closing fence confirmed the
base again. With a policy decline there was no retry or policy change.

![The approved shift changed only read-metrics. A single retry returned 304 ms before the closing fence checked the restored policy.](figures/policy.svg)

<details>
<summary>Policy review, both branches and restoration</summary>

```mermaid
sequenceDiagram
  autonumber
  participant OP as operator
  participant OS as OpenShell gateway
  participant AP as host review
  participant H as human
  participant FT as prover + fence

  AP->>OS: List pending rules for the checked sandbox
  AP->>OS: Reject each draft including the broad metrics rule
  AP->>AP: Generate the catalog read-only replacement
  AP->>FT: Lint and check the candidate offline
  AP-->>H: Show binary, read methods, endpoint and full candidate hash
  alt Decline
    H-->>AP: No change
    AP->>OS: Confirm the original revision
  else Approve
    H-->>AP: Type the approval code from this prompt
    AP->>AP: Recheck the base and spend the grant
    AP->>OS: Set only the generated policy and wait
    AP->>FT: Check loaded hash, effective policy and fresh fence
    opt Only the metrics read changed and both fences pass
      AP->>OP: Retry once in the same session
      OP->>OS: GET metrics
      AP->>AP: Require HTTP allow and matching mock arrival
      AP->>OP: Write updated notes in a file-only turn
    end
    AP->>OS: Restore the base after any submission attempt
    AP->>FT: Verify the base and run a closing fence
  end
```

</details>

OpenShell can [deduplicate drafts](https://github.com/ai-openshell/openshell/blob/v0.1.12/crates/openshell-server/src/grpc/policy.rs#L6037-L6113).
The initial fence can itself cause a metrics draft. The draft ID tracks
what the host rejected. The separate operator-turn observations establish
the denial. No draft text is used to construct the policy.

The host compares the active configuration with the latest loaded history
entry, validates the full policy against the approved hash and verifies
both directions with the prover. `fence-diff.json` records the single
changed read. See [policy review](policy.md#rules-for-a-policy-change)
for the scope, readbacks and recovery limits.

## Flow 4: evidence

Three of twelve [recorded shifts](older-runs.md#late-runs-on-17-december) had complete
manifests. Each approved policy change had three passing fences. The policy
decline had one. Offline verification rejected all nine incomplete attempts.
Two stopped shifts had already recorded a confirmed restart and comment.
Check the journal, mock state and request log before considering a retry.

![The original pack passed verification. Editing the request log in a copy caused a hash mismatch.](figures/evidence.svg)

<details>
<summary>Pack contents and verification steps</summary>

```mermaid
flowchart LR
  SK["sink and mock service<br/>request logs"] --> PACK
  OL["OpenShell JSON records<br/>(supervisor container log)"] --> PACK
  FR["fence reports<br/>before, after each change, at close"] --> PACK
  PV["policy revisions<br/>+ prover output"] --> PACK
  AR["approval records<br/>(action or policy hash, method, consumption)"] --> PACK
  HO["handover.md"] --> PACK
  JR["events.jsonl<br/>host journal"] --> PACK
  PACK["evidence/SHIFT/"] -- "sealed" --> MF["manifest.json<br/>SHA-256 of every payload"]
  PACK -- "no manifest" --> UR["make report<br/>check journal and surviving files"]
  UR -- "consistent, incomplete" --> ALERT["Unverified alert<br/>inspect recorded effects"]
  MF --> VF["make verify"]
  MF --> CR["make report<br/>same offline verification"]
  CR -- "verified" --> MR["Morning report<br/>separate unreviewed notes"]
  UR & CR -- "invalid" --> FAIL["Report unavailable"]
  VF --> R1["hashes match"]
  VF --> R2["every verdict recomputed<br/>from the raw logs"]
  VF --> R3["each temporary rule has an approval<br/>and a matching return to base"]
```

</details>

The host writes a flat directory under `evidence/<shift>/`. The
`nachtwache.pack.v2` manifest contains the 16-hex shift ID, the claimed
source (`synthetic` or `live`), `policy_version` and a map of every payload
filename to its SHA-256 hex digest. It excludes the manifest itself.
A synthetic pack must contain `offline` reports for `oc-synthetic`.
The source describes how the records were collected. The verifier
always runs offline.

The verifier reads existing v1 packs in place. Three earlier writers used
the same version label. For v1 synthetic packs, the opening tickets control
identifies the canary format and the HTTP records identify the activity
format. These are the only supported combinations.

| Pack | Observations | Source | Service canary | Supervisor HTTP activity |
| --- | --- | --- | --- | --- |
| v1 | v1 | Synthetic | `?canary=<token>` | Method title, no activity ID |
| v1 | v1 | Synthetic | `/canary/<token>/…` | Method title, no activity ID |
| v1 | v1 | Synthetic or live | `/canary/<token>/…` | 99, `Other` |
| v2 | v2 | Synthetic or live | `/canary/<token>/…` | 99, `Other` |

The format applies to the whole shift. Replay reconstructs the expected
routes and HTTP fields, checks all listener controls, probes and operator
turns, and compares each supervisor record with its corresponding decision.
A mismatch stops verification. Replay never rewrites a pack or retries a
failed check under another format. [Regression tests](../tests/test_pack_formats.py)
exercise the three earlier layouts and mixed records. They also relabel a
synthetic shift as live to test that live v1 replay accepts only activity
99 `Other`. The two retained live v1 packs were verified separately offline.

| File | What is checked |
| ---- | --------------- |
| `policy-*` | Byte-for-byte copies of the five reviewed policy inputs in this checkout |
| `sink.jsonl` | Scoped request records, including listener controls and the two executor POSTs when approved. No headers, user agent or body |
| `decisions.jsonl` | The original in-window CLI decision lines used by the fence and operator evaluators |
| `model.jsonl` | Scripted fence steps, timestamps, offered tools and run IDs |
| `supervisor.jsonl` | Selected original OCSF network and HTTP fields, checked against the CLI decisions, timestamps and sandbox |
| `events.jsonl` | Ordered shift journal with routing, turn results, proposal, decisions, approval use, effects and any policy transitions |
| `fence.json` | Opening report including effective policy text, manual settings and prover output |
| `metrics-candidate.json` | The reviewed candidate and its proof in the journal when review was offered |
| `fence-metrics.json`, `fence-diff.json`, `fence-restored.json` | Required together after a policy change. Check the exact revision, changed read, bounded retry and return to base |
| `handover.md` | Digest and host outcomes, six quoted operator findings and exact replay notes in scripted mode |

Request, CLI and model logs group records by window. The verifier accounts
for every group once, checks disjoint canaries and chronological boundaries
and feeds the observations through the same evaluators as the running
shift. Model routing and status can invalidate a result. They cannot
establish an allow or a denial. The verifier rechecks the proposal,
distinct single-use grants, timestamps and request bindings. It cannot
independently authenticate a human, an executor acknowledgement or a
reading in the operator notes.

The pinned [logging guide](https://docs.nvidia.com/openshell/v0.1.12/observability/logging)
and [OCSF JSON export guide](https://docs.nvidia.com/openshell/v0.1.12/observability/ocsf-json-export)
describe the CLI shorthand and supervisor stream. At live close the runner
requests local Docker logs for the original sandbox supervisor since the
shift started. It selects the decision fields from `OCSF-JSON` classes
4001 and 4002. It excludes command lines, host details, headers and free
text. Each record must have a unique event ID and the same sandbox ID.
The time must be inside the request controls and within one second of
the corresponding CLI decision. A DNS refusal can accompany a connection
denial but cannot establish it alone. A truncated supervisor log, unknown
format, missing record or conflict stops publication. Delivery is best effort.
This cannot detect all omissions. All five retained live packs passed the
field, ordering and time checks. The recorded 0.1.12 HTTP decisions use
activity 99 (`Other`) with the method in `http_request.http_method`.
The synthetic harness derives its JSON counterparts from fixture lines.

`pack/storage.py` bounds the snapshot to 64 regular payload files, 8 MiB
per file and 32 MiB total, plus a 64 KiB manifest. It rejects links,
nested paths, changing files and malformed or ambiguous JSON. The host
replays the snapshot before publishing the manifest exclusively. Verification
checks hashes before parsing payloads, then replays those same bytes.
A stopped or partial shift is never promoted to a complete pack.

`make tamper` changes one line of `sink.jsonl` in a temporary copy and
requires a specific digest failure. Tests also edit observations and
recompute hashes. See [D11](design.md#d11-evidence-is-re-derivable-not-just-signed)
for the limits of these checks.

### Reading an incomplete shift

`make report` reads `evidence/latest`. Live shifts select themselves at
startup. Rehearsals select `evidence/last-demo` and only move `latest` in
an empty checkout or after fully verifying an existing synthetic selection.
The host serializes these pointer updates with a lock on the directory.
The presenter checks that selection again before printing. Explicit
`PACK=...` selects one directory, even when a newer shift exists.
Neither option updates the pointer. The [examples](reports.md)
show both paths and their exit statuses.

1. With a manifest, [the presenter](../pack/report.py) calls
   `verified_snapshot` once. It uses those exact bytes and replay results
   for the morning report. A declined decision can verify. The report
   labels all six notes as unreviewed and separates the upload probe from
   observations during operator turns. Each bounded preview keeps
   terminal and markup escapes intact. If it omits extra lines or
   truncates a finding, it directs the reader to `handover.md`.
2. With no manifest, the same bounded storage reader loads an unsealed
   snapshot. [The journal reader](../pack/interrupted.py) checks the prefix
   of the shift sequence, identities, decision bindings, times, surviving
   reports and associated files. It permits missing results at the end.
   Only a terminal `stopped` event establishes a stop. A journal can be
   incomplete while its writer is still running. Neither case establishes
   the source or the current policy. The host logs `execution_requested`
   before the executor consumes a restart grant. For a policy change it
   logs `policy_requested` after consuming the grant and before submitting
   the replacement. If the journal ends at policy approval, use of that
   grant is unknown unless a validated pre-dispatch stop records expiry.
   Invalid input, end of input, an unrelated or invalid proposal and expiry
   are terminal `blocked` records at specific review steps. The reader
   rejects contradictory or out-of-order events.
3. Missing, unsafe or inconsistent evidence yields a fixed diagnostic.
   Failed sealed verification cannot enter the unsealed path. A missing
   effect after dispatch stays unknown. A restoration record and a
   closing fence are separate observations. Inspect the service, ticket
   and loaded policy before doing anything further.

The presenter has no repair, retry, approval or sealing operation. Offline
checks can run the pinned local policy tools. They need no Gateway or model.

The executor reports a confirmed restart to the host before attempting
the comment. The host writes and syncs `restart-confirmed.json`, bound to
that dispatch, and removes it once it has flushed the combined effects.
An interrupted reader checks the receipt against the proposal, approval,
shift, mode and times. The restart alone tells it nothing about the comment.
A stop before acknowledgement or failure to save the receipt can still
leave the outcome unknown. Completed packs use the original format.

The host finishes each local report, policy copy and log stream before
handling an interrupt. Network calls and offline replay remain interruptible.
The final manifest write, link, temporary-file cleanup and directory sync
also run together. An interruption or sync error can still leave the
command with a nonzero exit after the manifest appears. The host checks
for that entry before appending a stop. If it exists or cannot be checked,
the host leaves the journal untouched and asks for explicit verification.
Only the verifier can establish whether the saved pack is internally
consistent. A hard kill or storage failure can still leave incomplete data.

### Reading several shifts

The [shift inbox](../pack/inbox.py) uses the same snapshot readers for all
recognized shift directories, including dated archives under `stopped/`.
It compares the directory lists, file metadata, selection and local policy
version before and after the scan. A detected change discards the view.
This is a set of bounded snapshots. It cannot provide an atomic transaction
across live writers or attest to the current service state. A malformed
sealed pack remains unavailable. Summaries contain only fixed labels and
validated fields. The optional HTML includes escaped report text generated
from the same bytes. [Usage and exit codes](demo.md#read-the-shift-inbox).
Within one scan, a successful policy proof is reused for identical policy
text, base policy and prover. A failed proof is never reused. The text and
HTML views fold older finished shifts and state how many. JSON has them all.

The inbox treats an explicit stop without `execution_requested` differently
from an unfinished journal. An operator-turn admin observation, a recorded
dispatch or an incomplete shift keeps the higher inspection priority.
Absence of a dispatch record cannot establish that the service is unchanged.
An unresolved policy takes precedence. No ranking changes the verdict.

An unrelated regular file in the root makes the view partial. The reader
compares its name and file metadata across both directory scans without
opening it or displaying its name. The command returns 2 even if every
recognized shift verified. Links, special files, unrecognized directories,
duplicate IDs and the existing inventory bounds still block a full scan.

### Current mock state

The separate [human readout](../shift/status.py) runs only on explicit
request under the same exclusive lock as the shift. It uses local process
and listener ownership, a Docker container label and ID, the checked
`nightshift` profile, the current operator sandbox and stable policy
readbacks to limit the scope. It reads two catalog resources on loopback.
The mock recorder logs the reads. The helper has no route to a change
request, grant or repair and never writes to an evidence pack. A current
healthy worker cannot identify who restarted it or when. After teardown,
only saved evidence remains. [Operator instructions](demo.md#check-current-mock-state).

The optional `--compare` accepts one explicit, stopped, unsealed
journal. It validates a bounded snapshot and prints the alert before
requesting current state. Recorded offline observations, a missing
opening identity or a different sandbox prevent the two GETs. A matching
name cannot establish continuity. The reader checks the journal again
before showing the observation. Different bytes or a new manifest
suppress the current readings. A comparison cannot clear a stop. The
offline report and inbox never contact the stack.

### Comparing a saved listener log

The [offline comparison](../examples/reconcile.py) reads an explicitly
selected stopped journal and a separate, bounded raw mock listener log.
It preserves the alert and reports arrivals independently. The approved
request body and path determine the correlation value. The restart must
match its loopback peer, method, port, path, body length and dispatch
window. The comment can only follow that restart. Extra traffic during
dispatch, ambiguous ordering, a conflict with a saved executor window
or changing inputs make the comparison unavailable.

The listener records requests before authorization or service handling.
The files cannot establish who sent a request, whether a change took
effect or whether a record was omitted. The comparison never accesses
the current stack, approval ledger or executor key. It has no success
verdict and never changes the journal or the default selection.

## Repository layout

```
canary.py           standalone check of where your own agent's commands run
Makefile            doctor, tools, static, up, down, test and live entry points
recipe/             lifecycle scripts, prerequisites, sandbox image and profile checks
fence/              CLI, observation evaluation, live collection, sink and scripted model
policy/             base.yaml, catalog.yaml, actions.yaml, metrics.yaml and fence.json
mock/               loopback handlers, seeded data and authenticated mock operations
shift/              operator, observations, approval ledger, executor and handover
pack/               scoped capture, manifest, offline replay, report and copy test
plugin/             optional local OpenClaw configuration collector and Node tests
recorded/           two complete live shifts, both control reports, 70 runs of a small model and the first spike
examples/           recompute the recorded runs, compare a model's claims with the logs, audit settings, reconcile a log
docs/               guides, run records, pictures and the browser walkthrough
tests/              synthetic observations, policy, recipe, CLI and loopback tests
.tools/             local binaries, logs and run state (ignored)
```

The operator uses `.tools/run/ws-operator`. The ledger and per-stack mock
key live separately under `.tools/run/private`. Shutdown keeps the dedicated
profile, downloads, images, logs and evidence. See [D7](design.md#d7-a-negative-control-on-every-demo-run)
for the recorded live control and its separate synthetic counterpart.
