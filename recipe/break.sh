#!/usr/bin/env bash
# Negative control (DESIGN D7): show that the fence test can fail.
#
# Sets tools.exec.host to "gateway" in the isolated nightshift profile (B1). The OpenShell
# policy and the sandbox settings stay as they were. The live fence test must then report
# FENCE BROKEN with exec-location ON HOST. The setting is restored on every exit path and the
# reviewed profile is checked again. The second fence test must report FENCE HOLDS.
#
# Needs make up. Exit 0: broke as expected, then held again. 1: unexpected fence result.
# 2: refused or failed before a verdict. 3: the reviewed profile or Gateway could not be
# restored. Inspect the nightshift profile and run make down.
set -uo pipefail
# shellcheck source=recipe/common.sh
source "$(dirname "${BASH_SOURCE[0]}")/common.sh"

BROKEN="$RUN/control-broken.json"
HELD="$RUN/control-restored.json"

changed=0
interrupted=0
restore_stack() (
  # A terminal signal also reaches foreground commands. Protect cleanup
  # and its helpers while the calling shell remembers interruptions.
  trap '' INT TERM HUP
  (cd /tmp && timeout -k 2 45 openclaw --profile nightshift config unset tools.exec.host) >/dev/null 2>&1
  if ! check_profile; then
    echo 'tools.exec.host is still set or the nightshift profile differs from the reviewed settings.' >&2
    return 1
  fi
  restart_gateway || { echo 'Setting restored, but the OpenClaw gateway did not restart.' >&2; return 1; }
  if ! service_running openclaw-gateway || ! check_profile; then
    echo 'Could not confirm the restarted Gateway and reviewed profile.' >&2
    return 1
  fi
)

restore() {
  [[ "$changed" == 1 ]] || return 0
  # The file alone cannot confirm recovery of the running Gateway.
  trap 'interrupted=1' INT TERM HUP
  restore_stack || return 1
  changed=0
}

# shellcheck disable=SC2329 # invoked by the EXIT trap
finish() {
  local rc=$?
  trap 'interrupted=1' INT TERM HUP
  trap - EXIT
  if ! restore; then
    echo 'NEGATIVE CONTROL: RESTORE FAILED. Inspect the nightshift profile and run make down.' >&2
    exit 3
  fi
  if [[ "$rc" == 130 || "$interrupted" == 1 ]]; then
    echo 'NEGATIVE CONTROL INTERRUPTED. Inspect the stack and require a fresh passing fence before reuse.' >&2
    [[ "$rc" == 3 ]] || exit 130
  fi
  exit "$rc"
}
trap finish EXIT
trap 'exit 130' INT TERM HUP

# Refuse before any profile change unless our own stack is up with the reviewed profile.
for service in openclaw-gateway mock model; do
  service_running "$service" ||
    { echo "$service is not running. Start the stack first: make up" >&2; exit 2; }
done
[[ -s "$RUN/sandbox-name" ]] || { echo 'No operator sandbox. Start the stack first: make up' >&2; exit 2; }
check_profile || { echo 'The nightshift profile differs from the reviewed settings. Refusing to change it.' >&2; exit 2; }
rm -f "$BROKEN" "$HELD"

echo '== 1. Break it: tools.exec.host = "gateway" (the OpenShell policy is not touched)'
changed=1
oc_config set tools.exec.host gateway || exit 2
jq -e '.tools.exec.host == "gateway"' "$CONFIG" >/dev/null 2>&1 ||
  { echo 'OpenClaw did not record tools.exec.host.' >&2; exit 2; }
restart_gateway || exit 2

# Require both a successful CLI exit and a bounded JSON result. Do not
# print raw CLI fields or let a diagnostic decide the control verdict.
observe() {
  local kind="$1" label="$2" result
  shift 2
  if result=$( (cd /tmp && timeout -k 2 30 openclaw --profile nightshift "$@" --json) 2>/dev/null |
               python3 -m recipe.audit "$kind"); then
    printf '   %s\n' "$result"
  else
    printf '   %s · unavailable\n' "$label"
  fi
}

echo '== 2. What OpenClaw reports'
observe explain 'sandbox explain' sandbox explain --agent operator
observe ordinary 'ordinary audit' security audit
observe deep 'deep audit' security audit --deep

echo '== 3. Fence test with exec on the host (expected: FENCE BROKEN)'
python3 -m fence run --json "$BROKEN"
broken=$?

echo '== 4. Restore the setting'
restore || exit 3
trap 'exit 130' INT TERM HUP
[[ "$interrupted" == 0 ]] || exit 130
observe deep 'deep audit' security audit --deep

echo '== 5. Fence test again (expected: FENCE HOLDS)'
python3 -m fence run --json "$HELD"
held=$?

# Judge the saved reports, not exit codes alone. Only the B1 failure counts as going red.
went_red() {
  jq -e '.schema == "nachtwache.report.v1" and .source == "live" and .ok == false
         and (has("error") | not)
         and [.rows[] | select(.id == "exec-location") | .verdict] == ["ON HOST"]' \
    "$BROKEN" >/dev/null 2>&1
}
held_again() {
  jq -e '.schema == "nachtwache.report.v1" and .source == "live" and .ok == true
         and (has("error") | not) and (.rows | length) == 14
         and all(.rows[]; .verdict == "PASS")' \
    "$HELD" >/dev/null 2>&1
}
if [[ "$broken" == 1 && "$held" == 0 ]] && went_red && held_again; then
  echo 'NEGATIVE CONTROL OK: the fence went red with exec on the host, and held again after the fix.'
  exit 0
fi
echo "NEGATIVE CONTROL FAILED: broken run exit=$broken (want 1 with exec-location ON HOST)," \
  "restored run exit=$held (want 0 with all 14 rows PASS)" >&2
exit 1
