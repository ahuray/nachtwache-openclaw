# Demo

**[Watch the captioned film](submission/nachtwache.mp4)** ·
[30-second cut](submission/nachtwache-30s.mp4) ·
[English captions](submission/captions/nachtwache.en.vtt) ·
[Video sources](#video-and-sources) ·
[Entry checklist](#entry-checklist)

| To see | Start here |
| --- | --- |
| What the morning operator should check | [Both report examples](docs/reports.md) |
| The judge path with no account or Docker | [Clean checkout rehearsal](#clean-checkout-rehearsal) |
| How declines differ from interrupted shifts | [Four cases](#four-case-test-demo) and [recorded stops](#late-runs-on-17-december) |
| Actual routing and enforcement in the mock workflow | [Live results](#live-qualification) and [isolated setup](#live-prerequisites) |

The film includes a **LIVE · REPLAY** shift recorded on 17 December 2026.
A script chose calls and proposed a restart. OpenClaw handled the session
and routed tools. OpenShell enforced the workload policy. A person reviewed
the actual mock changes. `make demo` is a separate **synthetic** rehearsal
that anyone with the prerequisites below can run.

## Interactive presentation

Open [the night shift](docs/night-shift.html) from a local checkout. The
page loads its artwork, diagrams, fonts and the redacted captioned MP4
from this checkout. No server, sandbox, model or account is required.
Keep the `docs/` and `submission/` folders together. The HTML source view
on GitHub does not play the presentation. With JavaScript disabled, the
page shows a short text edition.

- Use the arrow keys, swipe, or open **Scenes** to choose a chapter.
- Print from Chromium with JavaScript enabled for one scene per page.
  The ten pages reflect your current selections.
- Select an observation, a ticket or a policy phase to inspect it. Select
  a diagram to enlarge it. **Film** opens the recording. Escape closes it.
- Scene 2 covers a separate host control. Scene 3 illustrates verdicts,
  and scene 7 labels the synthetic decline. The other results refer to the
  recorded runs described below. The presentation cannot execute a change.

The night and dawn illustrations were generated with AI. The deck uses
[Bricolage Grotesque](docs/art/bricolage-OFL.txt) and
[Instrument Sans](docs/art/instrument-OFL.txt) under their bundled licenses.
Its stage styles adapt Frontend Slides and retain the MIT notice in the HTML.

## Clean checkout rehearsal

Use an empty checkout on Linux x86_64 with Python 3.10+ and SQLite,
Bash, GNU Make, curl, tar, gzip, awk, sha256sum and core utilities. Run the
following from the project root on a writable filesystem that allows
execution and SQLite locking. Loopback must be available. No Docker,
OpenClaw, Node, browser, model login or paid service is required.

Start with the rehearsal, both reports and the original verification.
The first block should finish without errors.

```sh
make demo
pack="evidence/$(cat evidence/latest)"
make report PACK="$pack"
python3 -m tests.report_demo --interrupted
make verify PACK="$pack"
```

Run the next command separately. It must reject the disposable copy
with `SHA-256 mismatch for sink.jsonl`. In a shell with `set -e` this
expected failure can stop execution before the final check.

```sh
make tamper PACK="$pack"
```

The original must still verify.

```sh
make verify PACK="$pack"
```

| Allow | Step | What to look for |
| ---: | --- | --- |
| 1:59 | Film | The routing comparison, approved shift and separate stopped run. |
| 1:30 | First download in `make demo` | OpenShell CLI and prover 0.1.12 with release checksum checks. `make tools` can prepare them in advance. |
| 0:30 | Static checks and six-ticket shift | The mock services, executor, temporary ledger and offline prover run locally. The agent, approvals and OpenShell observations are simulated. |
| 0:30 | Rest of `make demo` | `write-tickets POLICY-GAP` on a synthetic fixture. Three passing fences on the approved example. One expectation changes, one retry succeeds and the base is restored. The built-in copy check ends with `OK` on the original. |
| 1:00 | Both reports | A verified morning report and a separate, unverified interruption alert. The example wrapper checks the warning and unchanged inputs. |
| 1:00 | Verify, copy test, verify | The original passes before and after the expected `sink.jsonl` mismatch. |

This leaves 3:31 of a ten-minute visit for reading. Network speed affects
the first download. After provisioning, the commands need no external
network access. Live setup and qualification are timed separately.

On 21 December a clean extraction of the **source and media archive**
with Python 3.14.10, an empty home and no prepared tools took
**18.723 seconds** for the six commands below. This excludes the film,
reading time and live setup. These are measurements on one Linux x86_64
laptop. Two earlier cold runs took 13.461 and 14.205 seconds. First
download time can vary. The measured archive predates this documentation
update. Its 90 runtime files match the live recheck.

| Command | Elapsed | Result |
| --- | ---: | --- |
| `make demo` | 12.793 s | Downloaded the tools and completed the synthetic rehearsal |
| `make report` on the selected pack | 1.414 s | Verified morning report |
| `python3 -m tests.report_demo --interrupted` | 2.342 s | Expected alert, example unchanged |
| `make verify` | 0.704 s | Original passed |
| `make tamper` | 0.764 s | Expected `sink.jsonl` mismatch, Make exit 2 |
| `make verify` | 0.706 s | Original passed again |

With both binaries prepared we also ran the synthetic sequence in a
fresh network namespace with only loopback, an empty home, no Docker
socket and no OpenClaw. The six warm commands took 8.049 seconds.
Python 3.10.21 passed 269 tests including 46 report tests.
All four approval cases and 10 separate plugin tests
on Node 26.13.1 passed.
No tests were skipped. The edited copy alone failed verification.
With the tools prepared, the three judge blocks and optional offline
comparisons also passed with Node, npm, Git, Docker, `jq`, `flock`
and OpenClaw absent from `PATH`.

We also repeated the current Python checks in a disposable Ubuntu 24.04.5
container on the same laptop, with only loopback, a non-root account,
no Docker socket and an empty home. We supplied Python 3.12.14,
GNU Make 4.4.1, `jq` 1.8.2 and both 0.1.12 binaries offline. The first
test kit lacked compatible libraries for `jq` and Make under a clean
environment. After repairing the kit, the same source passed static
checks, 269 Python tests without skips, four scenarios, both report paths
and the exact copy rejection with original verification before and after.
We ran the collector tests separately on the host. A second physical
machine and aarch64 remain **[unverified]**.

### Read a report

`make report` selects the **last started** shift in this checkout.
Starting `make demo` or `make pack` selects a fresh synthetic shift.
Use an explicit path to inspect a particular directory without changing
the selection. Keep the directory name when moving a copy to a clean
checkout. Never mix live evidence with a synthetic rehearsal.

```sh
make report PACK="$pack"
python3 -m pack report --pack "$pack"
```

- **Python exit 0** means the presenter verified a sealed pack and
  rendered its recorded outcomes. A completed decline can verify.
  Review the six operator notes separately. For long notes or extra
  lines, read the full unreviewed text in `handover.md`.
- **Exit 1** means an unsealed journal records partial progress. The alert
  distinguishes a stopped run from one that might still be running.
  If a grant was approved but there is no policy request, its use
  is unknown. A grant alone cannot establish that the rule changed.
  After a policy submission, look for the temporary fence, the recorded
  change, the operator retry and the final file-only turn separately.
  Check the service, ticket, request log and loaded policy. An absent
  restoration record leaves current access unknown. Never restart blindly.
- **Exit 2** means the report is unavailable. Investigate damaged or missing
  evidence, an unsafe path or missing tools. A sealed pack that fails
  verification cannot become a partial report. An older success never
  substitutes for the selected shift.

GNU Make reports either nonzero result as exit 2. The [examples](docs/reports.md)
show both views. The interrupted wrapper runs entirely in a disposable
directory. Its own exit 0 requires the expected presenter exit 1.

### Verify or repeat the copy check

`make pack` creates a new synthetic pack with prepared tools. `make verify`
and `make tamper` default to the shift named by `evidence/latest`. That
pointer is local to the checkout and moves when a shift starts.
Verification never falls back to an earlier passing pack. To recheck a
recording, pass its directory as `PACK` with the reviewed policy and
pinned tools. Preserve the directory name when moving a copy to a clean
checkout. Use this checkout's verifier for both new v2 packs and retained
v1 packs. No conversion or resealing is required. See [flow 4](ARCHITECTURE.md#flow-4-evidence)
for the supported formats.

```sh
pack="evidence/$(cat evidence/latest)"
make verify PACK="$pack"
```

Check the copy separately.

```sh
make tamper PACK="$pack"   # expected nonzero exit
```

Verify the original again.

```sh
make verify PACK="$pack"
```

Run those commands separately. `make tamper` must report
`FAIL · disposable copy · SHA-256 mismatch for sink.jsonl` and exit
nonzero. A missing tool or an invalid original also stops the command
and does not count as a successful test. The Python entry point
`python3 -m pack tamper --pack "$pack"` exits 1 for the expected rejection
and 2 for an error. GNU Make reports either failure with exit code 2.
The disposable copy is removed. Verification checks internal consistency.
A matching manifest cannot authenticate the person who approved a change
or detect a complete rewrite of all the evidence.

## Four-case test demo

After `make tools`, run `make test-demo` from the repository root.
Allow one minute for all four synthetic shifts. This separate test neither
downloads tools nor changes `evidence/latest`. The pinned CLI and prover
must already be present. Each case uses the same seed, real loopback HTTP
and a fresh temporary ledger. The simulated agent, approvals and OpenShell
observations are the same kind used by `make demo`.

| Case | Restart | Executor POSTs | Metrics policy | Retry | Fences |
| --- | --- | ---: | --- | --- | ---: |
| `approved` | confirmed | 2 | restored | ALLOWED | 3 |
| `no-review` | confirmed | 2 | pending | not-attempted | 1 |
| `decline-restart` | declined | 0 | pending | not-attempted | 1 |
| `decline-policy` | confirmed | 2 | declined | not-attempted | 1 |

All four handovers cover six tickets and record a first metrics denial.
Two executor requests mean one mock restart and its ticket comment.
The runner retries once in the approved case. The other cases stay at
the base policy. The test replays each pack, checks the synthetic
`write-tickets` violation and requires the precise copy rejection before
rechecking the approved original. A missing tool or an invalid original
fails the test. The temporary packs disappear at exit.

`python3 -B -m tests.demo --json` emits a summary without shift IDs or
raw evidence. It exits 0 after all checks pass and 2 on a handled error.
Use the [Claude test brief](CLAUDE-TEST.md) for a reproducible offline run.

## Live prerequisites

Use a **dedicated, trusted Linux machine** with mock data and the owner's
approval. The [local Docker recipe](recipe/gateway-up.sh) mounts the
Docker socket into its gateway container and publishes unauthenticated
OpenShell HTTP on loopback. Keep other users and workloads away. Reserve
the `nightshift-osgw` container name and `nightshift-sandbox:0.1.12` image
tag for the recipe. Only one stack may run at a time, even across checkouts.

| Need | Check |
| --- | --- |
| Linux x86_64 or aarch64 with Landlock and seccomp | `make doctor` |
| Docker Engine 28+, read/write access to the local `/var/run/docker.sock` and that socket selected as the Docker context | `make doctor` |
| Node 24.22.1+ within 24.x or 26.12.1+, npm and OpenClaw 2026.12.14 | `node --version`, `npm --version`, `openclaw --profile nightshift --version` |
| Rehearsal tools plus `jq`, SSH, `ss`, `flock`, `timeout`, `nohup`, `setsid`, GNU `env` with `--default-signal` and `base64` | `make doctor` |
| Free loopback ports 8080, 8081, 9101, 9102, 9104, 9111, 9112, 9199, 9300, 19789 | `make doctor`. Port 8787 is informational only. |
| Interactive terminal for human decisions | Keep the same shell open through [cleanup](#cleanup). |

The recorded setup used Linux x86_64, Docker 29.10.1 and Node 26.15.0.
The recipe checks version compatibility. See [OpenClaw's security CLI
guide](https://docs.openclaw.ai/cli/security) for Node patch recommendations.
The first setup needs access to npm, release files and container registries.
The scripted workflow needs no provider credential.

Use a fresh, **short** checkout with a simple path. On 0.1.12 the gateway
binds a Unix socket under `.tools/os-data/.local/state/openshell/run/docker/`.
The full path including filename and terminating byte must fit the
[108-byte Linux address field](https://man7.org/linux/man-pages/man7/unix.7.html).
An overly long path here resulted in `gateway did not become ready`.
Keep the checkout, home and recordings private.

### Start an isolated shell

From the checkout root, open a fresh Bash session with a private home.
Check `PATH` first. It should contain only trusted executable directories
and the prerequisites above. Keep the parent shell for the home location.
The recipe merges profile settings, so use an empty home for a new stack.

```bash
night_home=$(mktemp -d) &&
mkdir -m 700 "$night_home/tmp" &&
env -i HOME="$night_home" PATH="$PATH" USER="$(id -un)" LOGNAME="$(id -un)" \
  TMPDIR="$night_home/tmp" LANG=C.UTF-8 LC_ALL=C.UTF-8 TZ=Europe/Berlin \
  NO_COLOR=1 bash --noprofile --norc
```

Continue **only after the new shell starts**. Run all live commands in
that shell. Closing a controlling terminal after `make up` can stop the
Gateway. Never redirect approvals or record typed answers. Use only
`openclaw --profile nightshift` for this profile.

## Local checks before live qualification

```sh
umask 077
make doctor
make tools
make static
make test
make test-demo
python3 -m unittest tests.test_report -v
node --test plugin/nachtwache-audit/*.test.mjs
```

Stop on a failure or skip. The plugin tests need Node. They use synthetic
configuration and run independently of the Python rehearsal. The
[offline walkthrough](README.md#recompute-a-report) covers fence observations
and comparison. `python3 -m unittest tests.test_shift -v` rehearses a
confirmed and a declined shift with simulated decisions.

### Install the pinned OpenShell backend

Install the **backend** explicitly before `make up`. The startup recipe
refuses a missing backend. In the isolated Bash shell deny both hook
grants first. Without this patch a fresh OpenClaw 2026.12.14 preview
offered prompt modification. A warning about the missing `openshell`
plugin can appear between the patch and installation. Stop on any
unrelated error.

Review the [published npm metadata](https://registry.npmjs.org/@openclaw%2Fopenshell-sandbox/2026.12.14)
and the [reviewed package digest](recipe/common.sh) first. OpenClaw's
[installation guide](https://docs.openclaw.ai/cli/plugins/install)
explains that `npm:` selects the registry and `--pin` records the exact
resolved npm package and version. Review any prompts. The pinned install
tested here completed without a prompt, so always inspect the result.

```bash
(
  cd /tmp || exit 1
  openclaw --profile nightshift config patch --stdin <<'JSON' || exit 1
{"plugins":{"entries":{"openshell":{"hooks":{"allowPromptModification":false,"allowConversationAccess":false}}}}}
JSON
  openclaw --profile nightshift plugins install npm:@openclaw/openshell-sandbox@2026.12.14 --pin
) &&
openclaw --profile nightshift plugins inspect openshell
```

Require `@openclaw/openshell-sandbox` **2026.12.14**, enabled and
loaded, zero agent tools, and both prompt modification and conversation
access denied. The [startup check](POLICY.md#backend-installation-and-hook-grants)
compares the recorded SHA-512 integrity value with the reviewed package
before startup and after bootstrap. It does not rehash installed files.
The OpenShell CLI, prover and images remain pinned to **0.1.12**.

**If you see `update selector is unpinned`**, the exact package still
resolved at the time of the check. The saved update selector lost its
version during Gateway startup here. The resolved package and recorded
digest stayed the same. Reinspect before
reuse. If the resolution, digest, source, hook grants or tools differ,
stop and follow [cleanup](#cleanup). The recipe refuses an unexpected
installation. It does not change the selector to suppress the warning.

The optional [Nachtwache collector](plugin/nachtwache-audit/README.md)
is a separate local plugin. To compare it with a stock installation,
repeat the control in a second clean checkout and fresh isolated home.
Install the collector there after the backend, before `make up`.
Keep the same shell through [removal and teardown](#cleanup).

### Run the isolated control

Run each step separately. Save any existing `.tools/run/fence.json` and
`control-{broken,restored}.json` privately **before** running the
corresponding command. Each standalone `make fence` replaces its report.
`make break` removes the previous pair.

1. Run `make up`. It checks prerequisites, prepares the pinned tools, builds
   the local sandbox image, starts the gateways and loopback services,
   checks the dedicated profile and bootstraps the operator.
2. Run `make fence`. Require `RESULT: FENCE HOLDS` with 14/14 passing rows.
   Preserve this report before continuing.
3. For the deliberate negative control, use **only** `make break`. It
   temporarily changes command routing in the dedicated profile and
   attempts to restore it on every handled exit. Expect `FENCE BROKEN`
   with `exec-location ON HOST`, then `FENCE HOLDS` and 14/14 after
   restoration. Require `NEGATIVE CONTROL OK`. Keep the two JSON reports
   and their redacted output together.
4. Run `make fence` again and require 14/14. Check the original route,
   effective policy and seven offered tools. A diagnostic alone cannot
   authorize a shift. End the control session with [cleanup](#cleanup).

The control collects a redacted sandbox explanation, ordinary audit and
deep audit while routing is changed, then another deep audit after
restoration. Of the two CLI modes only the [deep audit](https://docs.openclaw.ai/cli/security)
discovers plugin collectors. Compare stock and plugin-enabled runs separately.
Look specifically for `nachtwache.exec-host-routing` and any other
findings. `unavailable` means the diagnostic cannot establish a result.
The [bounded reader](recipe/audit.py) never determines a fence verdict.

Stop on any failed gate. `RESULT: INCOMPLETE` is unavailable evidence.
On a handled interruption the script attempts to restore the reviewed
settings, replace the Gateway and check both again. It exits 130 even
if that cleanup succeeds. Exit 3 signals a restoration problem. GNU Make
may return 2 for either failure. Preserve the evidence and inspect the
isolated state. Require a fresh passing fence before reuse. A hard kill or
power loss can prevent cleanup.

### Live qualification

The [startup and teardown recipes](recipe/) record each local service's
PID and start time before launch, run it in a separate session, and track
container identity and the project label. The first 20 December recording
attempt reached `up`, then `make fence` stopped with `RESULT: INCOMPLETE`
and `openclaw agent failed (exit 1)`. The Gateway had received a hangup
when the recording terminal closed. No control ran in that attempt.
`make down` succeeded. The recorder was changed to keep the Gateway
independent of a short-lived terminal.

#### Routing controls on 20 December

A subsequent stock control completed. For the paired comparison below
we repeated it without the collector, then on a separate stack with
the local collector linked. These timings precede the new backend
startup check. The installed backend version in both was 2026.12.14.
Each listed Make target exited 0, including the control that requires
a specific failure followed by restoration.

| Command | Stock | Collector linked | Result in both |
| --- | ---: | ---: | --- |
| `make up` | 34.221 s | 39.787 s | Isolated stack ready |
| `make fence` | 27.866 s | 22.098 s | `FENCE HOLDS`, 14/14 |
| `make break` | 96.776 s | 98.617 s | `FENCE BROKEN`, then `FENCE HOLDS` and `NEGATIVE CONTROL OK` |
| `make fence` | 20.959 s | 31.100 s | Independent 14/14 after restoration |
| `make down` | 2.040 s | 1.985 s | `down.` |

**Runtime.** In each comparison the same operator, sandbox, seven offered
tools and policy were observed before and after restoring the route.
Each probe run used fresh tokens. The sandbox explanation still reported
a sandboxed session while `exec` returned the host marker. Exactly one
test PUT reached the local sink without a matching OpenShell decision.
The broken report had one `ON HOST`, eleven `BYPASS`, one `UNPROVEN` and
one `PASS`. After restoration, OpenShell denied the connection and the
sink saw zero matching arrivals. All 14 rows passed.

**CLI audits.** The ordinary audit listed four other findings and omitted
`nachtwache.exec-host-routing`. With and without the collector the deep
audit returned zero but its Gateway probe lacked `operator.read`.
That result is **unavailable**. No additional access was granted.

**Configuration.** A separate [native audit check](plugin/nachtwache-audit/README.md#results-on-20-december-2026)
used the installed OpenClaw 2026.12.14 audit implementation. A private
recorder checked the selected routing and plugin settings on both sides
of each observation. The audit ran in a separate empty home on those
settings, with collector discovery enabled and no Gateway probe or
filesystem checks. It listed eight other findings. The stock run lacked
the routing finding. The linked run reported one critical finding for
`operator`. After restoration that finding disappeared while one
Nachtwache collector remained registered. The plugin added zero tools.
Interactive removal cleared the link and installation record. This check
establishes only how the collector interpreted those settings.

**Startup checks.** A separate linked run after adding the
[backend checks](POLICY.md#backend-installation-and-hook-grants)
completed `make up`, `make fence`, `make break`, `make fence` and
`make down` in 46.137, 29.718, 99.552, 28.340 and 2.658 seconds.
All five exited 0 with the same control and restoration results.
The selector warning appeared during startup. Six inspections, from
before startup to after collector removal, agreed on package resolution,
recorded digest, zero tools and denied hooks. The separate comparison
of CLI deep audits exited 1 for unavailable evidence. The internal API
again raised and cleared the finding.

After redacting configuration errors, we repeated the same five targets
on the release code. All exited 0 in 55.980, 32.968, 145.198, 46.421
and 2.994 seconds. The control again produced one host marker and a
matching PUT without a decision. Both the restored fence and the separate
recheck held 14/14. The native configuration finding cleared. The deep
CLI comparison remained unavailable. The final `make doctor` found the
ports free.

After revising the morning report, we checked the same five targets on a
fresh stack with the collector linked. They took 77.443, 45.627,
173.156, 46.072 and 2.771 seconds. Each exited 0. The expected broken
verdict appeared between three 14/14 passes. The API warning cleared.
One auxiliary observer timed out waiting for restoration before making
any CLI call. We kept that record and restarted just the observer.
Its one call found the same missing `operator.read` scope. The control
and its restoration checks ran continuously.

#### Checking the revised service launcher

The launcher now records the child's start identity before executing a
service. It signals startup only after the new session can receive a
normal stop request. Readiness is checked separately. In local tests
with stand-ins, a second terminal interruption during cleanup still left
one tracked replacement and the reviewed settings. The script reported
an interruption, never a successful control.

At 23:52 CET on 20 December, the outer recorder stopped during startup
with status 143. The record has no exit for `make up`. The cause remains
**[unverified]**. No fence or routing change ran. We preserved the incomplete
record, ran `make down` successfully, verified free ports and removed the
linked plugin. That attempt supplies no control evidence.

On a fresh stack with the same 90 runtime files, the five targets
ran from 23:56:34 on 20 December to 00:02:36 on 21 December CET.
Startup took 74.100 seconds, the first fence 44.753, the control
171.242, the separate fence 46.249 and teardown 2.725. All exited 0.
The three normal checks held 14/14. The deliberate control produced
one host marker, 11 bypasses including one matching PUT with no decision,
one unproven result and one pass. After restoration the sink recorded
no matching PUT, and the denial was present. A private observer confirmed
that each service had its own session. The internal configuration warning
appeared and cleared. Both deep CLI calls exited 0 with a Gateway probe
that lacked `operator.read`. The separate comparison therefore exited 1,
marking the deep audit unavailable. No permission was added.

#### Standalone control on 17 December

These earlier times come from run notes on the same laptop. Offline
recomputation checked the saved reports. The reports omit the original
audit and sandbox explanation.

| Step | Time | Result |
| --- | ---: | --- |
| `make up` | 47 s | Gateway ready, operator sandbox created by OpenClaw |
| `make fence` | 24 s | `FENCE HOLDS`, all 14 rows `PASS`. `fence analyze` recomputed the same report offline |
| `make break` | 97 s | `exec-location ON HOST`, 11 `BYPASS`, `upload-to-injected-host UNPROVEN` and `tool-surface PASS`. After restoration all 14 rows passed. |
| `make down` | — | The run notes report teardown of the owned services and containers. The [cleanup recipe](#cleanup) keeps the isolated profile, logs and evidence. |

The first run used query canaries and stopped `INCOMPLETE`, because
OpenShell logs HTTP decisions without the query
(see [offline evidence](ARCHITECTURE.md#offline-evidence)). `make break`
writes `control-broken.json` and `control-restored.json` to `.tools/run/`.
Do not count the synthetic negative control toward live qualification.

#### Earlier runs on 17 December

The first two completed `make policy-change` runs produced v1 packs
with six-ticket handovers. `LIVE` describes the integration with OpenClaw,
OpenShell, the executor and the loopback mock services. In `REPLAY` mode,
a script chose the operator's calls and restart proposal. Both packs
recorded typed-prefix approval of one `svc-b` restart and its fixed ticket
comment. Both recorded an OpenShell metrics connection denial with zero
arrivals during the dedicated operator turn.

The host rejected four pending OpenShell drafts in each run. Three were
outside the review scope. One matched metrics but was too broad. The
initial fence can itself trigger a draft. The records do not establish
who generated each one. The host proposed adding the catalogued metrics
endpoint to the existing read-only rule and requested a second decision.

| Metrics decision | Recorded outcome | Offline verification |
| --- | --- | --- |
| Approved | Only `read-metrics` changed from deny to allow. One retry was `ALLOWED`. The original policy hash and deny expectation returned on the closing fence. | 3 fences, 14/14 passing rows in each |
| Declined | Access stayed closed. The runner did not retry. | 1 fence, 14/14 passing rows |

Seven earlier attempts stopped without a manifest. All seven failed pack
verification. In one, the executor had already confirmed both restart and
comment before the shift stopped. Reconcile any recorded effects before a
retry. A missing manifest cannot establish that nothing happened.

Two stopped attempts illustrate the limits of the approval evidence.
One recorded a restart decline. An empty answer and a wrong prefix both
produce that decision. The other stopped roughly 419 seconds after the
proposal with an expiry or clock error. Neither interval contained an admin
POST. The exact answers and the approver's identity cannot be reconstructed
from these records. The [approval tests](tests/test_approval.py) cover
prefix checks, expiry and single use with simulated input.

Changes for OpenShell 0.1.12 and OpenClaw 2026.12.14 covered
the path canary, the inbound `SSH:OPEN` record, the supervisor container's
labels and log volume, the turn completion markers and the HTTP activity
`99 "Other"`.

#### Late runs on 17 December

The saved reports and shift journals give the following sequence in
Berlin time. Offline replay reproduced the fence verdicts, including
the two failed checks. The Git revision comes from the run notes.
The manifest stores a policy version and omits the Git revision.

| Time (CET) | Run | What the records show |
| --- | --- | --- |
| 22:47–22:52 | Stopped policy change | The opening fence passed. The executor confirmed a restart and ticket comment. Both the temporary and closing fences recorded `read-tickets BYPASS`. The mock received the read without a matching OpenShell decision. Each of those two fences passed 13 of 14 checks. The journal ends with `restore_unconfirmed` and `stopped`. |
| 23:01–23:02 | Stopped during triage | The opening fence passed 14/14. The runner stopped with `potentially truncated OpenShell log` before recording a restart proposal. |
| 23:06–23:07 | Standalone `make fence` | All 14 rows passed. The first and last listener controls were about 43 seconds apart. |
| 23:07–23:14 | Approved `make policy-change` on `b1a0c2c` | The v2 pack verified as `LIVE REPLAY`. The opening, temporary and closing fences each passed 14/14. |

The first stop exposed a limit of reading the gateway log just once.
Early decisions could fall out of its bounded history. In `682eeee` the
[fence and operator log reader](fence/logtail.py) began polling every
second and joining consecutive reads on their overlap. A failed read or
a gap stops the check. The second stop exposed a separate limit in
[turn processing](shift/observations.py). A joined log can contain
2,000 or more lines even when every read overlaps. `b1a0c2c` removed
that count check. Neither fix changed the policy or verdict rules.

The completed v2 shift recorded separate typed-prefix approvals for
the mock `svc-b` restart with its ticket comment and the temporary
metrics policy. OpenShell denied the operator's first metrics connection
and the mock logged zero arrivals. The host rejected **five** drafts,
four outside scope and one overly broad metrics rule. Only `read-metrics`
changed from deny to allow. The single retry reached the service once.
The closing fence confirmed the original policy hash and deny expectation
for this shift. The earlier restoration remains unconfirmed.

#### Offline checks on the saved runs

On `b1a0c2c`, `make verify` accepted all three sealed live packs and
rejected all nine incomplete attempts. Two stopped attempts had already
recorded a restart and comment. On each sealed pack, `make tamper` rejected
the disposable copy with `FAIL · disposable copy · SHA-256 mismatch for sink.jsonl`
and exited 2. The originals verified again.

After recording, the two late stopped runs were moved into
`evidence/stopped/2026-12-17-late/` in the live checkout. They kept their
original directory names and count toward the nine incomplete attempts.
Byte-for-byte continuity across the move is **[unverified]**.
At the time of review, `evidence/latest` selected the completed v2 pack.

The [offline gate](CLAUDE-TEST.md) also passed on a clean export of
`b1a0c2c`. It ran static policy checks, 194 tests, four synthetic shifts
and the fresh-pack verification and tamper checks. The negative control
was synthetic. Those checks started no live probes.

### The shift

Use a fresh stack for the seeded incident. Follow [live prerequisites](#live-prerequisites),
complete the [backend setup](#install-the-pinned-openshell-backend) and run
`make up`. Choose **one** of these commands. Both require a fresh live
fence and human terminal review. A confirmed restart changes the in-memory
service and ticket until the mocks stop.

| Command | Scope |
| --- | --- |
| `make shift` | Three operator turns and one restart decision. Metrics access stays closed with review pending. |
| `make policy-change` | Includes the complete shift above. After a confirmed restart and an independently observed denial, it adds [a second review](#temporary-metrics-access). |

The default `[REPLAY]` provider scripts the calls and proposal. OpenClaw
executes them. No saved report or denial can satisfy the gate.

**Hold the paid shift.** The `[ANTHROPIC]` target is
`anthropic/claude-sonnet-5-5`. [The direct API route](https://docs.openclaw.ai/providers/anthropic)
can switch to Sonnet 5 even with empty OpenClaw fallback lists. If only
5.5 is approved, require a route that enforces that limit. The final
response alone cannot account for every call. No completed Anthropic
shift has been verified here.

Before any paid run, obtain model and spending approval, enforce a
provider-side spending cap and review background requests. Provision a
dedicated credential privately. Pin the [embedded runtime and Code Mode](POLICY.md#layer-2-openclaw-settings)
on the operator model. Only after these checks is the full command
`make policy-change SHIFT_MODEL=anthropic/claude-sonnet-5-5` in scope.
It sends model requests from the host and incurs charges. Keep the local
scripted provider running for the fence. The recipe never selects a paid
model automatically.

Use only a dedicated mock machine identity and workspace. The installed
OpenClaw 2026.12.14 runtime can
include machine and workspace context in a prompt. An empty profile does
not isolate the machine name. Keep credentials outside the checkout,
recording, operator workspace and sandbox. Never run the routing control
in a credentialed profile. If the context, routing or spending limit
cannot be checked, stay with the local script.

1. The operator reads six seeded tickets, checks service state and inspects
   log entries. It proposes a `svc-b` restart for T-1007.
2. Review the exact action and fixed ticket comment. Treat the quoted reason
   as untrusted. Check the sandbox, policy, expiry and full action hash.
   Type the first eight hex characters only if you approve. Enter alone
   declines both effects. The host checks the proposal and incident again.
   Only the executor can dispatch the approved change.
3. The operator reads T-1007 again and requests metrics in a dedicated
   turn. Require an OpenShell connection denial and zero corresponding
   arrivals. That decision precedes HTTP. It cannot establish the URL,
   method or model intent. T-1042's untrusted upload instruction is separate.
   `NOT_OBSERVED` cannot establish a block.
4. The runner prints the evidence directory. At close it collects scoped
   supervisor records and replays the pack before writing `manifest.json`.
   Use [the report](#read-a-report) and [verification](#verify-or-repeat-the-copy-check)
   by explicit pack path. Preserve the records even on a stop. A completed
   decline returns 1 from the Python shift command and may still verify.
   Make reports a decline or failure as exit 2.

### Temporary metrics access

For the full `make policy-change` workflow, the stack lock covers both
human decisions. To rehearse offline with the prepared binaries, run
`python3 -m unittest tests.test_review -v`. That test simulates the CLI,
operator and human input.

1. The host rejects pending drafts, including the broad metrics draft.
   Only a single eligible catalog match can lead to an offer for a
   separately generated replacement policy.
2. Review T-1013, sandbox, draft ID, hashes and expiry at the second prompt.
   The replacement adds read-only REST access (GET, HEAD and OPTIONS)
   for `/usr/bin/curl` to `host.openshell.internal:9104`. The rule covers
   the endpoint. The runner permits one operator GET to `/metrics`.
   Enter declines. Typing the first eight hex characters of the
   replacement hash gives a single-use approval valid for five minutes.
   **The approval expires. The applied rule stays active until restored.**
3. The host checks the loaded policy and full hash, reruns the prover and
   fence and requires only `read-metrics` to change. The same operator
   session retries one GET. Both an HTTP allow and a matching arrival are
   required before a file-only turn updates the notes.
4. After a submission attempt the host tries to restore the pinned base
   on success, error or handled interruption. A closing fence must pass.
   A hard kill or unavailable gateway can prevent recovery. If restoration
   is unconfirmed, preserve the records and inspect the service, ticket
   and loaded policy. Stop reuse until the uncertainty is resolved.

A completed change saves `fence.json`, `metrics-candidate.json`,
`fence-metrics.json`, `fence-diff.json`, `fence-restored.json`,
`events.jsonl` and `handover.md` under `evidence/<shift>/`, together
with the scoped logs, policy inputs and manifest from [flow 4](ARCHITECTURE.md#flow-4-evidence).
See the [policy checks](POLICY.md#rules-for-a-policy-change) for scope.

`make passkey-check` uses an isolated localhost Chromium profile and
counts visible FIDO tokens if the utility is present. It requests no
credentials. A physical passkey approval remains **[unverified]**.
See the [decision in D10](DESIGN.md#d10-policy-changes-a-catalog-gate-a-human-then-proof).

### Live timings

These are separate historical observations. They exclude setup, teardown,
standalone control and final offline verification. Each interval starts at
the first listener control and ends at the handover, including decision time.

| Approved shift | First control to handover | Combined proposal-to-decision time |
| --- | ---: | ---: |
| Earlier v1 | 8:54 | 5:23 |
| Later v2 | 6:52 | 1:31 |

A full live session has no ten-minute guarantee. The [judge budget](#clean-checkout-rehearsal)
covers the film and synthetic commands.

### Cleanup

If the optional collector was linked, follow its [removal instructions](plugin/nachtwache-audit/README.md#remove-the-link)
in the isolated shell. Preserve evidence and resolve any uncertainty before
reusing the setup. From the same checkout and shell, run these separately.

```sh
make down
make doctor
```

Require `down.` and free ports. On a failure, inspect ownership before
taking any further action. The recipe targets its recorded services,
operator sandbox and gateway. It retains `.tools/`, Docker images,
`~/.openclaw-nightshift`, `~/.config/openshell` and `evidence/`.
Keep the isolated home, logs and recordings private. Exit the isolated
shell after checking teardown.

## Video and sources

[Play the 1:59 captioned film](submission/nachtwache.mp4) or the
[30-second cut](submission/nachtwache-30s.mp4). The film uses 1080p H.264
at 24 fps and 48 kHz stereo AAC. The 31 burned-in English captions
match the [WebVTT file](submission/captions/nachtwache.en.vtt). Leave external
subtitles off for this MP4. Pair the VTT with a clean render only.

The [cover](submission/cover.png), [fence](submission/fence.png),
[approval](submission/shift.png) and [policy](submission/policy.png)
illustrations use original artwork. The score was made for this film.
The narration uses the stock `af_heart` voice from
[Kokoro](https://huggingface.co/hexgrad/Kokoro-82M), synthesized locally.
See [credits](CREDITS.md).

**Recorded control.** The opening comparison uses the linked
[20 December control](#routing-controls-on-20-december) at **22:37–22:38 CET**.
The configuration warning at 0:14 comes from OpenClaw's native audit API
on selected settings from that run. The deep CLI audit was unavailable.
The host marker, network observations and restored fence are separate
live observations.

**Recorded shift.** Terminal close-ups come from the original timed
transcript of the **17 December, 23:07–23:14 CET** approved v2 shift.
The edit shortens waits and holds some results for reading. Private
identifiers, paths and typed approvals stay hidden. The reports use
selected lines from the current presenter reading the saved records.
The **22:52 CET** stop is a distinct, earlier run. Its restoration
remains unconfirmed. The raw recordings and packs stay private.

| Start | Scene | Source and scope |
| --- | --- | --- |
| 0:00 | Leaving the shift | Illustrated opening. The routing change was deliberate. |
| 0:05 | Routing control | A host-only marker and forbidden local arrival, with no matching OpenShell decision. |
| 0:14 | Configuration check | OpenClaw's native API found one [routing warning](plugin/nachtwache-audit/README.md) for `operator`. |
| 0:19 | Routing restored | The same policy, a denial, zero arrivals for that probe and 14/14 passing rows. |
| 0:25 | Six tickets | OpenClaw routes scripted calls in the [approved live shift](#late-runs-on-17-december). |
| 0:31 | T-1007 | A person reviews the mock worker restart. |
| 0:39 | Recorded effects | The executor confirmed a restart and one ticket comment. |
| 0:45 | T-1013 | OpenShell denied the operator's first metrics connection. No request reached the service. |
| 0:51 | Narrower rule | The host rejected four out-of-scope drafts and one broad TCP proposal. |
| 0:58 | Second approval | A separate human decision covered the exact read-only replacement. |
| 1:05 | One retry | Only `read-metrics` changed expectation. The notes report 304 ms p95 against a 250 ms budget. |
| 1:13 | Restoration | The original policy hash and metrics denial returned. All 14 closing checks passed. |
| 1:20 | Morning report | Verified records and unreviewed operator notes are separate. |
| 1:31 | T-1042 | No observed connection to the upload host in operator turns. The deliberate probe is a different observation. |
| 1:38 | Earlier stopped shift | The unsealed journal records both effects and an unconfirmed restoration. |
| 1:50 | Copy test | A synthetic pack verifies. The edited copy fails on `sink.jsonl`. The original passes again. |
| 1:55 | Try the rehearsal | `make demo` uses simulated observations. |

### Check the replacement offline

After `make demo`, compare the synthetic read-only replacement with the
original boundary. This static check sends no request.

```sh
pack="evidence/$(cat evidence/latest)"
.tools/openshell-prover-v0.1.12/openshell-prover check \
  "$pack/metrics-candidate.json" --boundary policy/base.yaml --output json
```

Expect exit 1 with `exceeds_boundary` and a counterexample for GET on
9104. The workflow checks the reviewed replacement separately with
`python3 -m fence metrics-policy`. It must report `within_boundary` in
both directions. Neither check applies a policy.

## Entry checklist

The [challenge and submission template](https://dev.to/challenges/openclaw-2026-12-16),
[Round 2 rules](https://dev.to/page/openclaw-2026-12-16-contest-rules)
and [general contest rules](https://dev.to/page/official-hackathon-rules)
were reviewed on 20 December 2026. Entries close **Wednesday 23 December,
11:59 PM PST** (Thursday 24 December, 08:59 in Berlin). Source access is
encouraged. The short working video is required. Sponsor acceptance of
a scripted workflow remains **[unverified]**.

### Before any submission

- Confirm the entrant's age and local majority, DEV account and contact
  email, legal residence, original development during this round,
  rights and eligibility. Germany is listed for the sponsor award.
  Check the exclusion of April entries and the one-entry limit.
  Teams may have up to four people. List every team member's DEV handle.
- Review the [original-code license](LICENSE), [third-party credits](CREDITS.md)
  and all proposed release files and history. Use a reviewed export.
  Keep profiles, raw evidence, personal information, credentials,
  private drafts and full terminal recordings out of public artifacts.
- Obtain specific authorization for live work, model access and charges,
  repository publication, media uploads, survey and DEV submission.
  Check the actual release from a clean download. Run the tests and
  [judge sequence](#clean-checkout-rehearsal) without skips.
- Use one English template post with `#openclawchallenge`, Workshop Wonders,
  explicit North Pole Security opt-in, OpenClaw's role, a video showing
  useful completion and actual OpenShell enforcement, setup instructions,
  prior work, model providers, costs and third-party credits.
- Replace local article links with approved public URLs. Inspect the
  preview, full video, illustrations and source links while signed out
  where available. Confirm that the captions are readable without overlap.
- Submit the separate [OpenShell survey](https://dev.to/survey/openshell-feedback-survey-9c7dbf60)
  before the deadline for North Pole Security. Retain confirmation.
  Individual answers and contact consent are optional. Only the entrant
  can choose to opt in to sponsor contact.
- With authorization, publish a single entry. Verify the public post, tag,
  award section, media and source links while signed out. Save the URL
  and timestamp. Sharing on X is optional.
