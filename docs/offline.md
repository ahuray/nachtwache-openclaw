# Check the policy and evidence offline

Everything on this page runs without a sandbox, model or account. Run the
commands from the repository root on Linux x86_64 with Python 3.10+.

```sh
make tools &&
  make static &&
  make recorded &&
  make test &&
  make test-demo
```

| Command | What it checks |
| --- | --- |
| `make tools` | Downloads the OpenShell 0.1.12 CLI and prover to `.tools/` and checks their pinned hashes. The rest needs no external network. |
| `make static` | Lints the base policy and proves both policies against their reviewed boundaries, in both directions. |
| `make recorded` | Rebuilds every verdict of two live shifts from their raw logs, one with [a script](runs.md#approved-shift-on-22-december) and one with [Claude](runs.md#a-whole-shift-with-claude-on-23-december) as the agent. Then compares a small local model's answers with the outside records in [ten runs of one task](runs.md#one-task-with-a-real-model) and [twenty ticket runs](runs.md#twenty-tickets-with-a-real-model). |
| `make test` | The full suite. It fails on any skipped test. |
| `make test-demo` | Four synthetic shifts, one for each [approval outcome](demo.md#four-case-test-demo). It leaves `evidence/latest` alone. |

`make test` also needs `jq`, `flock`, `setsid` and GNU `env` with
`--default-signal`. The plugin tests need Node.js 24 or later.

```sh
node --test plugin/nachtwache-audit/*.test.mjs examples/audit.test.mjs
```

## Recompute a report

```sh
work=$(mktemp -d) &&
  python3 -m tests.observations > "$work/observations.json" &&
  python3 -m fence analyze "$work/observations.json" --json "$work/before.json" &&
  python3 -m fence analyze "$work/before.json" > "$work/recomputed.json" &&
  python3 -m tests.observations --violation > "$work/violation.json" &&
  (
    rc=0
    python3 -m fence analyze "$work/violation.json" --json "$work/after.json" || rc=$?
    test "$rc" = 1
  ) &&
  python3 -m fence diff "$work/before.json" "$work/after.json"
```

The synthetic comparison changes exactly one row. `write-tickets` becomes
`POLICY-GAP` because a forbidden request reached the service with an
`ALLOWED` decision. This fixture is separate from the live control.
Analysis exits 0 for passing observations, 1 for a nonpassing verdict and
2 for invalid evidence or failed prerequisites. Without `--json` the report
goes to stdout. [Architecture](architecture.md#offline-evidence) describes
the format.

## Compare the two policy boundaries offline

With the same `work` directory and `before.json` from above, generate a
synthetic post-approval report and check the transition.

```sh
test -n "$work" &&
  python3 -m tests.observations --metrics > "$work/metrics.json" &&
  python3 -m fence analyze "$work/metrics.json" --json "$work/after-metrics.json" &&
  python3 -m fence diff "$work/before.json" "$work/after-metrics.json"
```

Only `read-metrics` changes from deny to allow. Both 14-row reports must
pass independently. The synthetic grant has no ledger entry or authority.
Run `python3 -m unittest tests.test_review -v` for the rehearsal,
including declined review, drift, timeout, interruption and rollback.
[Policy](policy.md#rules-for-a-policy-change) explains the hash checks.

## Run only the mocks

```sh
python3 -m mock --seed 42 --log "$(mktemp -d)/requests.jsonl"
```

This foreground command binds six loopback ports. See the [catalog](policy.md#catalog-mock)
for routes. Stop it with Ctrl+C before `make doctor`.
