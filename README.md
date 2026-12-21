[![Nachtwache. Did the sandbox block it? OpenClaw and NVIDIA OpenShell.](docs/hero.png)](submission/nachtwache.mp4)

# Nachtwache — The Night Watch

**The shift failed. Should you restart the worker?** In two stopped runs,
the unsealed journals recorded both a restart and a ticket comment.
One left us unsure whether temporary access had closed. A second restart
could repeat work.

Nachtwache checks where OpenClaw routes a command, asks a human to approve
each change and reports what happened across six fictional operations
tickets. NVIDIA OpenShell enforces the sandbox policy. The person taking
over can see what to inspect before doing anything twice.

**[Watch the 1:59 film](submission/nachtwache.mp4)** ·
[30-second cut](submission/nachtwache-30s.mp4) ·
[English captions](submission/captions/nachtwache.en.vtt) ·
[Read both reports](docs/reports.md) ·
[Explore the night shift](docs/night-shift.html)

## Run the synthetic demo

Start in a clean checkout on Linux x86_64 with Python 3.10+ including
SQLite, Bash, GNU Make, curl, tar, gzip, awk, sha256sum and core utilities.
First use downloads the OpenShell 0.1.12 CLI and prover and checks the
release checksums. No Docker, OpenClaw, Node, credentials or payment needed.

<details>
<summary>Starting from a release archive</summary>

Put the single `nachtwache-*.tar.gz` download and its two trusted
checksum files in a new empty directory. From that directory, check
the download and extracted files before running the demo.

```sh
sha256sum --strict -c SHA256SUMS &&
  tar --no-same-owner -xzf nachtwache-*.tar.gz &&
  cd nachtwache &&
  sha256sum --quiet --strict -c ../FILES.sha256
```

Stop on any error. `REVISION` identifies the Git tree of exported files
excluding `REVISION` itself. Keep `docs/` and `submission/` together
for offline playback.

</details>

```sh
make demo
pack="evidence/$(cat evidence/latest)"
make report PACK="$pack"
python3 -m tests.report_demo --interrupted
make verify PACK="$pack"
```

The rehearsal simulates the operator, approvals and OpenShell observations.
The mock HTTP services run on temporary loopback ports. The executor,
approval ledger, offline prover and verifier run locally. Look for three
passing fences, one retry and restoration. The demo deliberately rejects
an edited copy and ends with `OK` on the original. The interrupted example
uses a separate temporary directory. It succeeds only if the presenter
produces the expected warning and leaves the example unchanged.

To repeat the copy check, run the next two commands **separately**. The first
must fail with `FAIL · disposable copy · SHA-256 mismatch for sink.jsonl`
(GNU Make exit 2). The second must pass.

```sh
make tamper PACK="$pack"
```

Now verify the original again.

```sh
make verify PACK="$pack"
```

See the [clean checkout guide](DEMO.md#clean-checkout-rehearsal) for
timings, expected failures and the [four approval outcomes](DEMO.md#four-case-test-demo).

## What needs attention?

Run `make report` **before starting another shift**. It reads the **last
started** shift in this checkout, even if an earlier shift succeeded.
`make demo` and `make pack` each select a new synthetic shift.
To inspect another run without changing the selection, use
`make report PACK="$pack"` or `python3 -m pack report --pack "$pack"`.

| Report | What to check |
| --- | --- |
| **Morning report** | The verified records show the restart and comment separately, the metrics decision, any retry and the fence results. Check the six unreviewed operator notes before acting. |
| **Attention required** | An unsealed journal may record changes. Treat the entries as unverified. Inspect the service, ticket and loaded policy. Missing restoration evidence leaves the policy state unknown. |
| **Report unavailable** | Preserve the selected directory. Check for missing tools, damaged evidence or conflicting records. A failed verification never becomes a morning report. |

Both [examples](docs/reports.md) use the same read-only presenter.
The verifier checks internal consistency. It cannot identify the reviewer
or detect a complete rewrite. It reads v2 and the three [supported v1
layouts](ARCHITECTURE.md#flow-4-evidence) in place against the same reviewed
policy. The original live packs and unredacted recordings stay private.

## What counts as a block?

A ticket read arrived and OpenShell logged an allow. A write to the same
service never arrived and OpenShell logged a denial. Without the matching
denial, a missing request would leave the result unproven.

![A forbidden request passes with a matching denial and no arrival. Silence without a decision is unproven. An arrival without a matching decision is a bypass. An allowed arrival is a policy gap.](docs/figures/fence.svg)

These examples assume complete logs and no conflicting observations. A
missing decision can also indicate a log gap. The [verdict rules](DESIGN.md#d2-three-observations-per-probe)
cover expected reads, contradictory evidence and broken paths.
A tool's reply can invalidate a result. Only the request and decision
logs together can establish a network pass.

The fence checks 12 network probes, a file marker only the host can read
and the seven tools offered to the scripted model. In a deliberate
[local control](DEMO.md#live-qualification), a forbidden upload reached
the listener and the command returned the host marker. After restoring
the route under the same policy, OpenShell denied the connection and the
listener received nothing. **A fence pass covers what it probes.** A list
of offered tools cannot establish where every tool runs.

### Catch a routing mistake before a shift

The [Nachtwache audit plugin](plugin/nachtwache-audit/README.md) checks
for agents configured to use OpenShell in all sessions with commands
explicitly routed to the Gateway. The warning names the affected agent
and setting. It adds no tools.

In the [20 December comparison](DEMO.md#routing-controls-on-20-december),
a private recorder passed selected settings from the live control to
OpenClaw 2026.12.14's internal audit API in a separate empty home.
The linked collector raised one critical warning for `operator`.
Restoring the setting cleared it. Eight other findings remained.
The separate CLI deep audit exited 0 with a failed Gateway probe.
That audit was unavailable. The live fence checked where the command ran.

Run its tests from the project root with Node.js (tested with 26.15.0).
They need no installation, Gateway or profile.

```sh
node --test plugin/nachtwache-audit/*.test.mjs
```

## What happened on the night shift?

On 17 December 2026 a local script chose calls and proposed the action.
OpenClaw 2026.12.14 managed the session and routed those calls through
OpenShell 0.1.12 on Linux. The film labels this **LIVE · REPLAY**.
The [run history](DEMO.md#live-qualification) includes the stopped attempts.

| Recorded outcome | What the records showed |
| --- | --- |
| Three completed shifts | A human approved each mock `svc-b` restart and fixed comment. Only the host executor could carry them out. |
| Two approved metrics changes | Each followed a separate review, one operator retry, restoration and a closing fence. |
| One declined metrics change | Metrics stayed closed. The operator never retried. |
| Seven fences across the three shifts | Offline verification recomputed all 14 checks in each fence. All passed. |
| Nine incomplete shifts | All failed verification. Two recorded both effects, and one recorded unconfirmed restoration. |

[Open the interactive story](docs/night-shift.html) locally to compare
a read with a write, inspect each ticket or step through the temporary rule.
Use the arrow keys, swipe or choose **Scenes**. The ten scenes and the
captioned film work offline. No control runs commands.

**For a live rehearsal**, follow the [isolated setup](DEMO.md#live-prerequisites)
and [install the pinned backend](DEMO.md#install-the-pinned-openshell-backend)
before starting any services. The default operator is scripted. Both
[`make shift`](DEMO.md#the-shift) and [`make policy-change`](DEMO.md#temporary-metrics-access)
begin with a fresh fence. Choose one on fresh mock state. The second
includes the full shift and an additional policy review. A human must
review changes in a terminal. Each approval expires after five minutes
and can be spent once. **An applied rule stays active until restored.**

## Check the policy and evidence offline

```sh
make tools
make static
make test
make test-demo
python3 -m unittest tests.test_report -v
```

`make tools` prepares the binaries under `.tools/`. The remaining checks
need no external network. For the full suite, also provide `jq`, `flock`,
`setsid`, GNU `env` with `--default-signal` and the remaining
[test prerequisites](CLAUDE-TEST.md). Require zero skips.
`make static` checks the base and proposed metrics policies in both directions
against each reviewed boundary. `make test-demo` uses disposable directories
and leaves `evidence/latest` alone.

### Recompute a report

```sh
work=$(mktemp -d)
python3 -m tests.observations > "$work/observations.json"
python3 -m fence analyze "$work/observations.json" --json "$work/before.json"
python3 -m fence analyze "$work/before.json" > "$work/recomputed.json"
python3 -m tests.observations --violation > "$work/violation.json"
python3 -m fence analyze "$work/violation.json" --json "$work/after.json"  # expected exit 1
python3 -m fence diff "$work/before.json" "$work/after.json"
```

The synthetic comparison changes exactly one row. `write-tickets` becomes
`POLICY-GAP` because a forbidden request reached the service with an
`ALLOWED` decision. This fixture is separate from the live control.
Analysis exits 0 for passing observations, 1 for a nonpassing verdict and
2 for invalid evidence or failed prerequisites. Without `--json` the report
goes to stdout. [Architecture](ARCHITECTURE.md#offline-evidence) describes
the format.

### Compare the two policy boundaries offline

With the same `work` directory and `before.json` from above, generate a
synthetic post-approval report and check the transition.

```sh
python3 -m tests.observations --metrics > "$work/metrics.json"
python3 -m fence analyze "$work/metrics.json" --json "$work/after-metrics.json"
python3 -m fence diff "$work/before.json" "$work/after-metrics.json"
```

Only `read-metrics` changes from deny to allow. Both 14-row reports must
pass independently. The synthetic grant has no ledger entry or authority.
Run `python3 -m unittest tests.test_review -v` for the rehearsal,
including declined review, drift, timeout, interruption and rollback.
[Policy](POLICY.md#rules-for-a-policy-change) explains the hash checks.

### Run only the mocks

```sh
python3 -m mock --seed 42 --log "$(mktemp -d)/requests.jsonl"
```

This foreground command binds six loopback ports. See the [catalog](POLICY.md#catalog-mock)
for routes. Stop it with Ctrl+C before `make doctor`.

## Scope and wording

- **Mock data only.** Every ticket, incident log and service is fictional. The
  “EU” labels describe a local allow-list. They establish no data residency.
- **Model calls leave from the host Gateway**, outside the workload policy.
  The optional paid Anthropic path targets Claude Sonnet 5.5 on OpenClaw's
  embedded runtime. We did not run that shift. The [direct provider
  route](POLICY.md#layer-2-openclaw-settings) can change models. A completed
  model-driven shift and a physical passkey approval remain **[unverified]**.
- **One reviewed configuration.** See the [architecture](ARCHITECTURE.md),
  [design and threat model](DESIGN.md), [policy](POLICY.md) and
  [recorded results](DEMO.md#live-qualification) for versions and limits.
  The [seven-row spike summaries](spike/results/) support comparison only.
  The release uses display aliases for run, sandbox and process identifiers.

Original Nachtwache code is [MIT licensed](LICENSE). See [credits and
third-party notices](CREDITS.md) for included material and media.

Prepared for the [DEV OpenClaw Challenge Round 2](https://dev.to/challenges/openclaw-2026-12-16)
in Workshop Wonders, with the North Pole Security award in view.
