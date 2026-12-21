#!/usr/bin/env bash
# Shared by up and down. Keep the profile and gateway local.
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)" || exit 1
cd "$ROOT" || exit 1
umask 077
for key in "${!OPENCLAW_@}" "${!OPENSHELL_@}" PI_CODING_AGENT_DIR; do unset "$key"; done
VERSION=0.1.12
TOOLS="$ROOT/.tools"
RUN="$TOOLS/run"
OS="$TOOLS/openshell-v$VERSION/openshell"
ENDPOINT=http://127.0.0.1:8080
PROFILE=nightshift
CONFIG="$HOME/.openclaw-$PROFILE/openclaw.json"
PORT=19789

if [[ -L "$HOME/.openclaw-nightshift" || -L "$CONFIG" ]]; then
  echo 'Refusing a symlinked nightshift profile or config.' >&2
  exit 1
fi

local_docker() { docker --host unix:///var/run/docker.sock "$@"; }
oc() { (cd /tmp && openclaw --profile nightshift "$@"); }
os_cli() { "$OS" --gateway-endpoint "$ENDPOINT" --workspace default "$@"; }

# A failed patch or validation can quote private config and local paths.
oc_config() {
  if ! oc config "$@" >/dev/null 2>&1; then
    echo 'OpenClaw nightshift configuration failed. Inspect the isolated profile privately.' >&2
    return 1
  fi
}

# The fresh-profile installer can offer prompt modification by default.
# A disabled marker can remain after the optional collector is removed.
check_plugin_hooks() {
  [[ -f "$CONFIG" && ! -L "$CONFIG" ]] &&
    jq -es '
      def denied: .hooks.allowPromptModification == false and .hooks.allowConversationAccess == false;
      length == 1 and (.[0].plugins.entries |
        (.openshell | denied) and
        (.["nachtwache-audit"] | . == null or .enabled == false or denied))
    ' "$CONFIG" >/dev/null 2>&1
}

# Require the reviewed local install before any download, profile patch or
# service startup. Inspect recorded npm metadata against the reviewed
# tarball digest. This does not rehash the installed files.
check_backend() (
  set -o pipefail
  check_plugin_hooks || exit 1
  cd /tmp || exit 1
  local selector
  selector=$(timeout -k 2 30 openclaw --profile nightshift plugins inspect openshell --json 2>/dev/null |
    jq -ers '
      select(length == 1) | .[0] |
      select(
        (has("error") | not) and .plugin.id == "openshell" and
        .plugin.enabled == true and .plugin.status == "loaded" and
        .plugin.version == "2026.12.14" and .plugin.packageName == "@openclaw/openshell-sandbox" and
        .plugin.toolNames == [] and .tools == [] and
        .policy.allowPromptInjection == false and .policy.allowConversationAccess == false and
        .install.source == "npm" and .install.resolvedName == "@openclaw/openshell-sandbox" and
        .install.artifactKind == null and .install.sourcePath == null and
        .install.resolvedSpec == "@openclaw/openshell-sandbox@2026.12.14" and
        (.install.spec == .install.resolvedName or .install.spec == .install.resolvedSpec) and
        .install.resolvedVersion == "2026.12.14" and
        .install.integrity == "sha512-jbHvSg335fkzJg8BNENC5Bd3p3OUd5Fybs25H/iroVb23u0M2W3ah2c7e0EqrAFjH9vB6flG31PGj5YtOwrraw==") |
      if .install.spec == .install.resolvedSpec then "exact" else "bare" end
    ' 2>/dev/null) || exit 1
  case "$selector" in
    exact) ;;
    bare) echo 'Warning: OpenShell backend 2026.12.14 resolved, but its update selector is unpinned. See DEMO.md.' >&2 ;;
    *) exit 1 ;;
  esac
)

# A patch merges with any prior nightshift settings. Check the result before
# starting a Gateway or asking OpenClaw to bootstrap the operator sandbox.
check_profile() {
  check_plugin_hooks || return 1
  jq -e --arg model "${1:-scripted/probe}" --arg os "$OS" --arg endpoint "$ENDPOINT" --arg root "$ROOT" --arg version "$VERSION" \
    --slurpfile spec "$ROOT/policy/fence.json" '
    .agents.entries.operator as $agent |
    .plugins.entries.openshell as $plugin |
    ($model == "scripted/probe" or
     ($agent.models[$model].codeMode == false and
      ($agent.models[$model].agentRuntime.id // .agents.defaults.models[$model].agentRuntime.id)
       == "openclaw")) and
    .gateway.mode == "local" and .gateway.auth.mode == "token" and
    .gateway.bind == "loopback" and .gateway.port == 19789 and
    $agent.model.primary == "scripted/probe" and
    ($agent.model.fallbacks // []) == [] and (.agents.defaults.model.fallbacks // []) == [] and
    .models.providers.scripted.baseUrl == "http://127.0.0.1:9300/v1" and
    .tools.toolSearch == false and .tools.elevated.enabled == false and
    .tools.exec.host == null and $agent.tools.exec.host == null and
    $agent.tools.elevated.enabled != true and $agent.tools.toolSearch != true and
    (.tools.alsoAllow // []) == [] and ($agent.tools.alsoAllow // []) == [] and
    ($agent.tools.allow | sort) == ($spec[0].expected_tools | sort) and
    ($agent.tools.deny | index("skills_read") != null) and
    $agent.workspace == ($root + "/.tools/run/ws-operator") and
    $agent.sandbox.mode == "all" and $agent.sandbox.backend == "openshell" and
    $agent.sandbox.scope == "agent" and $agent.sandbox.workspaceAccess == "rw" and
    $plugin.enabled == true and $plugin.config.command == $os and
    $plugin.config.gateway == "nightshift" and $plugin.config.gatewayEndpoint == $endpoint and
    $plugin.config.workspace == "default" and $plugin.config.mode == "mirror" and
    $plugin.config.from == ("nightshift-sandbox:" + $version) and
    $plugin.config.policy == ($root + "/policy/base.yaml") and
    $plugin.config.autoProviders == false and ($plugin.config.providers // []) == []
  ' "$CONFIG" >/dev/null 2>&1
}

# A stale PID file must never let make down signal another process.
process_start() {
  # /proc/PID/stat field 22, after stripping PID and the parenthesized name.
  awk '{sub(/^.*\) /, ""); if ($1 != "Z") print $20}' "/proc/$1/stat" 2>/dev/null
}

service_running() {
  local pid start
  [[ -s "$RUN/$1.pid" && -s "$RUN/$1.start" ]] || return 1
  pid=$(<"$RUN/$1.pid")
  start=$(<"$RUN/$1.start")
  [[ "$pid" =~ ^[1-9][0-9]+$ && "$start" =~ ^[0-9]+$ && "$(process_start "$pid")" == "$start" ]]
}

stop_service() {
  local name=$1
  if service_running "$name"; then
    kill "$(<"$RUN/$name.pid")" || return 1
    for _ in {1..100}; do service_running "$name" || break; sleep 0.2; done
    if service_running "$name"; then
      echo "$name did not stop" >&2
      return 1
    fi
  fi
  rm -f "$RUN/$name.pid" "$RUN/$name.start"
}

start_service() (
  local name=$1 ready
  shift
  # A terminal interrupt must not leave a running service without a
  # start record. Save the child's own identity before it can exec.
  # With job control off, setsid keeps this PID. Restore normal TERM
  # handling in the new session so stop_service can always stop it.
  set +m
  trap '' INT TERM HUP
  IFS= read -r ready < <(
    pid=$BASHPID
    printf '%s\n' "$pid" >"$RUN/$name.pid" || exit 1
    process_start "$pid" >"$RUN/$name.start" || exit 1
    [[ -s "$RUN/$name.start" ]] || exit 1
    # Acknowledge only after leaving the foreground group and
    # re-enabling TERM. An immediate stop must reach this same PID.
    exec nohup setsid env --default-signal=TERM bash -c '
      echo recorded || exit 1
      exec "$@" >&2
    ' "$name" "$@" </dev/null 2>"$RUN/$name.log"
  ) && [[ "$ready" == recorded ]]
)

wait_ready() {
  local name=$1 url=$2
  for _ in {1..120}; do
    service_running "$name" || break
    if curl -q --noproxy '*' -fs --max-time 1 "$url" >/dev/null; then return 0; fi
    sleep 0.5
  done
  echo "$name failed readiness at $url. See $RUN/$name.log" >&2
  return 1
}

restart_gateway() {
  stop_service openclaw-gateway || return 1
  if [[ -n "$(ss -H -ltn "sport = :$PORT")" ]]; then
    echo "Port $PORT already in use" >&2
    return 1
  fi
  start_service openclaw-gateway openclaw --profile nightshift gateway run --port "$PORT" || return 1
  if ! wait_ready openclaw-gateway "http://127.0.0.1:$PORT/readyz"; then
    stop_service openclaw-gateway
    return 1
  fi
}
