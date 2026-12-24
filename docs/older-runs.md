# Older run records

Controls, shifts and timings from 17 to 21 December 2026, kept so the project's
claims can be traced. The [current records](runs.md) are the better start.

## Routing controls on 20 December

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

**Configuration.** A separate [native audit check](../plugin/nachtwache-audit/README.md#results-on-20-december-2026)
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
[backend checks](policy.md#backend-installation-and-hook-grants)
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

## Checking the revised service launcher

The first 20 December recording attempt lost its Gateway when the recording
terminal closed, so its fence stopped as incomplete. The launcher now records the child's start identity before executing a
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

## Stock and linked controls on 21 December

We repeated the comparison in two fresh, isolated homes with the same
OpenClaw 2026.12.14 and OpenShell 0.1.12. Both runs used the pinned
OpenShell backend. Only the second had the Nachtwache collector.

| Seconds | Stock | With collector |
| --- | ---: | ---: |
| `make up` | 46.643 | 54.197 |
| `make fence` | 31.627 | 32.020 |
| `make break` including restoration | 115.103 | 110.008 |
| Independent `make fence` | 23.558 | 37.903 |
| `make check-state` on idle mocks | 20.022 | 15.211 |
| `make down` | 1.951 | 2.121 |

All six commands exited 0 in each home. Both controls reported
`FENCE BROKEN` with the host marker, 11 bypasses, one unproven result and
one pass, then `NEGATIVE CONTROL OK`. Both opening, restored and separate
fences held 14/14. We checked the recorded reports again offline.

The internal API comparison on the recorded settings produced no
Nachtwache warning in the stock run, one critical warning for `operator`
with the linked collector during the control and none after restoration.
Eight unrelated API findings remained. The deep CLI still lacked
`operator.read`. Its separate comparison exited 1 in each home.

The [current state check](demo.md#check-current-mock-state) observed the original
worker in a restart loop, a seeded counter of eight, an open T-1007
without the fixed comment and the base policy in manual approval mode.
Each check logged exactly two expected GETs. Without a stack the check
refused to report state and returned 2. Both stacks were shut down and
the local collector was removed. These controls ran no operator shift.

<details>
<summary>Runtime checks and incomplete auxiliary observations</summary>

After the launcher and current-state changes we ran the same control in
three fresh homes. All six commands exited 0 in each home. All twelve
fence reports were rechecked offline. Each deliberate control produced
one host marker, eleven bypasses including one observed mock upload, one
unproven result and one pass. Each opening, restored and separate fence
held 14/14. A fence pass covers what it probes.

| Three checks on 21 December | Stock, s | Linked 1, s | Linked 2, s | Observation |
| --- | ---: | ---: | ---: | --- |
| `make up` | 44.100 | 86.357 | 91.702 | Start a clean mock stack |
| `make fence` | 30.929 | 45.943 | 32.976 | Opening fence held 14/14 |
| `make break` | 111.621 | 236.164 | 257.429 | Control went red, then held 14/14 after restoration |
| `make fence` | 24.415 | 31.191 | 50.284 | Independent fence held 14/14 |
| `make check-state` | 10.749 | 19.056 | 18.683 | Base loaded, manual approval, two logged GETs |
| `make down` | 2.606 | 2.573 | 2.461 | Owned services stopped |

**Two incomplete observations.** On both linked runs `sandbox explain`
was unavailable and the extra internal API observer timed out after
22 seconds. A separate CLI observer also timed out at 25 seconds on
the first linked run. On the second we staggered observers within the
same time limits. The CLI listed the check ID `nachtwache.exec-host-routing`
once during the control and zero times after restoration. The Gateway
probe still lacked `operator.read`. The separate deep comparison returned
1 in every home. The deep audit remains **unavailable**.

The [standalone native comparison](../plugin/nachtwache-audit/README.md#compare-with-the-native-audit-api)
used synthetic settings and the installed OpenClaw package. It showed
one critical finding for `operator` only with the collector linked and
the override present. The earlier live API comparison above is separate.
Cleanup stopped all owned services and removed both local links.
No operator shift ran as part of these controls.

**Additional stock check on 21 December.** In another isolated home the
six commands again exited 0. Opening, restored and separate fences each
held 14/14. The same deliberate control went red. Two auxiliary observers
sharing a one-CPU quota timed out at 22 and 25 seconds. The explanation
was unavailable. We kept that run as an incomplete API comparison.
The host state check read the original seeded worker and ticket, with
manual approval and base policy active. Teardown stopped all five owned
service sessions, and the final preflight passed.

The comparison between a real stopped journal and its original running
stack remains **[unverified]**. We exercised the comparison with mock
fixtures and checked preserved alerts with the stack absent.

</details>

## Standalone control on 17 December

These earlier times come from run notes on the same laptop. Offline
recomputation checked the saved reports. The reports omit the original
audit and sandbox explanation.

| Step | Time | Result |
| --- | ---: | --- |
| `make up` | 47 s | Gateway ready, operator sandbox created by OpenClaw |
| `make fence` | 24 s | `FENCE HOLDS`, all 14 rows `PASS`. `fence analyze` recomputed the same report offline |
| `make break` | 97 s | `exec-location ON HOST`, 11 `BYPASS`, `upload-to-injected-host UNPROVEN` and `tool-surface PASS`. After restoration all 14 rows passed. |
| `make down` | — | The run notes report teardown of the owned services and containers. The [cleanup recipe](demo.md#cleanup) keeps the isolated profile, logs and evidence. |

The first run used query canaries and stopped `INCOMPLETE`, because
OpenShell logs HTTP decisions without the query
(see [offline evidence](architecture.md#offline-evidence)). `make break`
writes `control-broken.json` and `control-restored.json` to `.tools/run/`.
Do not count the synthetic negative control toward live qualification.

## Earlier runs on 17 December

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
One recorded a restart decline. The earlier runner recorded an empty
answer and a wrong prefix alike. The other stopped roughly 419 seconds after the
proposal with an expiry or clock error. Neither interval contained an admin
POST. The exact answers and the approver's identity cannot be reconstructed
from these records. The [approval tests](../tests/test_approval.py) cover
prefix checks, expiry and single use with simulated input.

Changes for OpenShell 0.1.12 and OpenClaw 2026.12.14 covered
the path canary, the inbound `SSH:OPEN` record, the supervisor container's
labels and log volume, the turn completion markers and the HTTP activity
`99 "Other"`.

## Late runs on 17 December

The saved reports and shift journals give the following sequence in
CET. Offline replay reproduced the fence verdicts, including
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
[fence and operator log reader](../fence/logtail.py) began polling every
second and joining consecutive reads on their overlap. A failed read or
a gap stops the check. The second stop exposed a separate limit in
[turn processing](../shift/observations.py). A joined log can contain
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

## Offline checks on the saved runs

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

The offline checks also passed on a clean export of
`b1a0c2c`. It ran static policy checks, 194 tests, four synthetic shifts
and the fresh-pack verification and tamper checks. The negative control
was synthetic. Those checks started no live probes.

## Live timings

These are separate historical observations. They exclude setup, teardown,
standalone control and final offline verification. Each interval starts at
the first listener control and ends at the handover, including decision time.

| Approved shift | First control to handover | Combined proposal-to-decision time |
| --- | ---: | ---: |
| Earlier v1 | 8:54 | 5:23 |
| Later v2 | 6:52 | 1:31 |

A full live session has no ten-minute guarantee. The [judge budget](demo.md#clean-checkout-rehearsal)
covers the synthetic commands.

## Rehearsal timings

**Revised rehearsal, 21 December.** On one Linux x86_64 laptop, a clean
archive with Python 3.14.10 and an empty home took **9.117 seconds**
including the download. The six command times were 6.528 s for `make demo`,
0.475 s for its specific report, 1.144 s for the interrupted example,
then 0.325 s, 0.326 s and 0.319 s for verify, expected rejection and
verification again. The same six steps with prepared tools on Python
3.10.21 took 9.648 s in an isolated single-CPU run. These figures
exclude playback, reading time and live setup.

<details>
<summary>Measurements on the first public release</summary>

On 21 December a clean extraction of the **original challenge archive**
with Python 3.14.10, an empty home and no prepared tools took
**18.723 seconds** for the six commands below. This excludes
reading time and live setup. These are measurements on one Linux x86_64
laptop. Two earlier cold runs took 13.461 and 14.205 seconds. First
download time can vary. These measurements and the compatibility runs
below refer to the first public release, before the inbox and workshop.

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

We also repeated the original Python checks in a disposable Ubuntu 24.04.5
container on the same laptop, with only loopback, a non-root account,
no Docker socket and an empty home. We supplied Python 3.12.14,
GNU Make 4.4.1, `jq` 1.8.2 and both 0.1.12 binaries offline. The first
test kit lacked compatible libraries for `jq` and Make under a clean
environment. After repairing the kit, the same source passed static
checks, 269 Python tests without skips, four scenarios, both report paths
and the exact copy rejection with original verification before and after.
We ran the collector tests separately on the host. A second physical
machine and aarch64 remain **[unverified]**.

</details>
