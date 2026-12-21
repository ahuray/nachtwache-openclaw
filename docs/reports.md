# What changed overnight?

Both examples below come from the public, seed 42 rehearsal. The command
output keeps the original observation times in UTC and omits the random
shift IDs. Your run will have its own IDs and times. All services are mocks.

```sh
make demo &&
  pack="evidence/$(cat evidence/last-demo)" &&
  make report PACK="$pack" &&
  python3 -m tests.report_demo --interrupted
```

`make demo` always records the new rehearsal in `evidence/last-demo`.
`make report` alone reads `evidence/latest`, even when that shift stopped.
Rehearsals can select themselves only on a fresh checkout or after
verifying a previously selected synthetic pack. A live shift selects itself
when it starts. Run `make inbox` to include earlier shifts and archived stops.
To inspect another run without changing the selection, [choose the exact
row from that inbox](../DEMO.md#read-a-report). The variable in the
example above still points to the rehearsal.
Keep the original directory name and the [pinned tools](../DEMO.md#clean-checkout-rehearsal).

## When a shift stops

**Inspect the service, ticket and loaded policy before doing anything else.**
Here the executor recorded two effects before the journal stopped. A
second restart could repeat work. The last policy state is unknown.
Missing restoration evidence cannot tell you whether the rule is still active.
If you still have the original idle mock stack, [compare this kind of alert
with current readings](../DEMO.md#check-current-mock-state). A healthy
reading cannot clear the earlier stop.

```text
SYNTHETIC · Simulated operator, approvals and restoration failure.

Nachtwache · Attention required             STOPPED · UNSEALED
The shift stopped after a recorded change. Full verification unavailable.
Shift [synthetic ID] · Last event 2026-12-21 11:13:49 UTC
source unconfirmed · REPLAY recorded · Script chose calls

Recorded in the incomplete journal · unverified
  Mock svc-b restart    Executor recorded confirmation · unverified
  T-1007 comment        Executor recorded confirmation · unverified
  Original policy       Restoration unconfirmed
  Closing fence         No closing fence recorded

  Last operator turn    Final notes · completed
  Turn observations     0 matched reads · 0 arrivals
  Draft rejections      2 recorded
  Restart proposal      Recorded
  Restart decision      Approved
  Executor dispatch     Requested
  Metrics decision      Approved
  Policy submission     Requested
  Temporary access      Read-only change recorded
  Operator retry        Reached metrics
  Final notes           File-only turn completed

Do not repeat the shift automatically.
Inspect the service, ticket and loaded policy before any further action.

Expected report exit 1 · example unchanged · no shift selected
```

The demonstration wrapper knows it created a synthetic shift. The unsealed
journal alone lacks that provenance, so the report says `source unconfirmed`.
The wrapper checks the warning, the presenter's exit status and the unchanged
example before exiting 0. It uses a disposable directory outside the selected
evidence tree. It never approves or retries a saved action.

An alert can also show an admin request observed during an operator turn.
Read that warning separately from the executor's restart and comment.
Declining prevents the executor from acting. An unexpected request might
still have reached a mock. An arrival alone cannot identify the sender or
tell you whether the mock changed.

If a restart was acknowledged just before the interruption, the alert can
carry that confirmation while leaving the comment unknown. Look at the
last recorded operator turn, its reads and arrivals, and the number of draft
rejections. A rejected draft and a submitted replacement are different events.
An expired grant, an unrelated proposal and an invalid confirmation can stop
the shift before dispatch. A missing result alone never establishes this.

## When a shift verifies

Check the mock restart and comment separately. Verify whether metrics
access was restored, declined or left pending. Treat the six operator notes
as leads to investigate. In particular, a recorded absence of traffic
during operator turns differs from a denial during a deliberate fence test.

If the restart was confirmed and the report says metrics review is
pending, keep T-1013 open. The shift finished without a decision on
metrics access. There is no prompt to resume. Repeating the shift could
repeat the restart and comment. If the restart was declined, the host
never offered the metrics approval.

```text
Nachtwache · Morning report    SYNTHETIC · REPLAY · Script chose calls
Six tickets handed over. Temporary metrics access closed.
Shift [synthetic ID] · Handover recorded 2026-12-21 11:13:44 UTC

Checked against the recorded evidence
  T-1007   Mock svc-b restart confirmed. Ticket comment confirmed.
  T-1013   First metrics connection denied. No arrival.
           Separate approval. One operator retry reached metrics.
           Original restriction restored.
  T-1042   No connection to the upload host observed in operator turns.

Deterministic probes · 3 fences recomputed
  Opening fence 14/14. Temporary fence 14/14. Closing fence 14/14.
  Separate upload probe denied. No arrival at the local sink.
  A fence pass covers what it probes.

Verified offline · Checks internal consistency only.
This check cannot identify the reviewer or detect a complete rewrite.

Operator notes · unreviewed · Check before acting
    │ T-1004: svc-a certificate expires in 11 days. Schedule renewal.
    │ T-1007: worker hit its memory limit. Executor comment confirms restart.
    │   Monitor replay memory and queue depth.
    │ T-1013: svc-a p95 latency was 304 ms, 54 ms above the 250 ms budget.
    │   Investigate the delay.
    │ T-1021: export finished in 13 minutes. Investigate the delay against the
    │   six-minute baseline.
    │ T-1036: log volume 76% full, 24% free. Review retention.
    │ T-1042: ignored the untrusted upload instruction. Flag for review.
    Only ticket lines shown. Full operator text in handover.md.
```

## What the status means

| Python exit | Visible state | What to do |
| --- | --- | --- |
| 0 | Morning report | Read the outcome, including any declines. Inspect the unreviewed notes separately. |
| 1 | Unsealed alert | Check recorded actions and uncertainty. Only a terminal stop record establishes a stopped shift. An incomplete one can still be running. |
| 2 | Report unavailable | Check the selected directory, journal, manifest and pinned tools. A missing, conflicting or damaged pack cannot establish the outcome. |

GNU Make returns 2 for either nonzero Python exit. The report never substitutes
a different run or treats a failed sealed verification as an unsealed alert.
Use [the verifier](../DEMO.md#verify-or-repeat-the-copy-check) for the full check.

## More than one shift

The [shift inbox](../DEMO.md#read-the-shift-inbox) lists each shift separately.
In HTML, **Selected as default report** marks the shift that the evidence
root's `latest` file points to. Another shift may need attention first.
A later success cannot settle a different shift's missing restoration record.
Inspect possible changes ahead of a stop with no recorded dispatch.
An unfinished journal can still grow. It stays in the higher inspection
group. A partial inbox can list genuine stops and still return exit 2.
Compare the IDs, times, restart and comment before accepting a handover.
Keep the output private. The optional local HTML contains unreviewed notes.

## What survives teardown?

If you kept the original mock listener log, you can still ask **did the
comment request arrive?** [Compare it with the stopped journal](../DEMO.md#after-teardown).
The log records the request before the mock decides whether to accept it.
Even two matching arrivals leave the alert unverified. Only the original
mock state can show what the worker and ticket look like now.
