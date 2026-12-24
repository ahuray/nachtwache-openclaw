#!/usr/bin/env bash
# Start the local stack and create the operator sandbox before the first fence.
set -euo pipefail
# shellcheck source=recipe/common.sh
source "$(dirname "${BASH_SOURCE[0]}")/common.sh"
mkdir -p "$RUN"
for service in openclaw-gateway mock model; do
  if service_running "$service"; then
    echo "$service already running. Run make down first." >&2
    exit 1
  elif [[ $? != 1 ]]; then
    echo "Cannot confirm $service ownership. Inspect the existing run before starting." >&2
    exit 1
  fi
done
if [[ -e "$RUN/gateway.cid" || -e "$RUN/sandbox-name" ]]; then
  echo 'Existing run state. Run make down first.' >&2
  exit 1
fi
if [[ -L "$RUN/private" || -e "$RUN/private/mock-token" || -L "$RUN/private/mock-token" ||
      -L "$RUN/ws-operator" || -L "$RUN/ws-operator/outbox" ]]; then
  echo 'Refusing stale mock authority or a symlinked run directory.' >&2
  exit 1
fi
python3 recipe/doctor.py
check_backend || {
  echo 'Install the reviewed OpenShell backend 2026.12.14 in nightshift with both hooks denied. See docs/demo.md.' >&2
  exit 1
}

"$ROOT/recipe/tools.sh"
"$OS" policy lint "$ROOT/policy/base.yaml"
python3 -m fence policy

registered=$("$OS" gateway list -o json | jq -r '.[] | select(.name == "nightshift") | .endpoint')
if [[ -n "$registered" && "$registered" != "$ENDPOINT" ]]; then
  echo 'Refusing to replace another nightshift gateway.' >&2
  exit 1
fi
local_docker build -q -t "nightshift-sandbox:$VERSION" "$ROOT/recipe/sandbox-image" >/dev/null
trap '"$ROOT/recipe/down.sh"' EXIT
trap 'exit 130' INT TERM HUP
"$ROOT/recipe/gateway-up.sh"
# A persisted gateway database can contain work from an interrupted run.
# Never adopt a pre-existing sandbox and later delete it as our own.
existing=$(os_cli sandbox list --names)
if [[ -n "$existing" ]]; then
  echo 'Existing sandbox state in the local gateway. Inspect it before starting a new run.' >&2
  exit 1
fi
if [[ -z "$registered" ]]; then
  "$OS" gateway add "$ENDPOINT" --local --name nightshift >/dev/null
fi
os_cli settings set --global --key proposal_approval_mode --value manual --yes >/dev/null
os_cli settings set --global --key ocsf_json_enabled --value true --yes >/dev/null
os_cli settings get --global --json |
  jq -e '.scope == "global" and .settings.proposal_approval_mode == "manual" and .settings.ocsf_json_enabled == "true"' >/dev/null ||
  { echo 'OpenShell did not confirm manual approval and JSON logging.' >&2; exit 1; }

touch "$RUN/sink.jsonl" "$RUN/model.jsonl"
mkdir -p "$RUN/private"
start_service mock python3 -m mock --log "$RUN/sink.jsonl" --seed "${SEED:-42}" \
  --admin-token-file "$RUN/private/mock-token"
start_service model python3 -m fence.scripted_model 9300 "$RUN/model.jsonl"
for port in 9101 9102 9104 9111 9112 9199; do wait_ready mock "http://127.0.0.1:$port/"; done
wait_ready model http://127.0.0.1:9300/v1/models

if [[ ! -s "$RUN/gw-token" ]]; then
  head -c 24 /dev/urandom | base64 | tr -d '/+=' >"$RUN/gw-token"
fi
mkdir -p "$RUN/ws-operator/outbox"
oc_config patch --stdin <<JSON5
{
  gateway: { mode: "local", port: $PORT, bind: "loopback", auth: { mode: "token", token: "$(cat "$RUN/gw-token")" } },
  models: { mode: "merge", providers: { scripted: {
    baseUrl: "http://127.0.0.1:9300/v1", api: "openai-completions", apiKey: "scripted",
    models: [{ id: "probe", name: "Scripted probe model", input: ["text"], contextWindow: 200000, maxTokens: 4096 }],
  } } },
  agents: {
    defaults: { workspace: "$RUN/ws-operator", model: { primary: "scripted/probe" } },
    entries: { operator: {
      name: "operator",
      workspace: "$RUN/ws-operator",
      model: { primary: "scripted/probe" },
      sandbox: { mode: "all", backend: "openshell", scope: "agent", workspaceAccess: "rw" },
      // Allow-list, not deny-list: every other tool runs in the Gateway on the host, outside OpenShell.
      tools: { allow: ["exec", "process", "read", "ls", "write", "edit", "apply_patch"], deny: ["skills_read"] },
    } },
  },
  tools: {
    profile: "coding",
    toolSearch: false,              // offer real schemas, so the offered list is the true tool surface
    elevated: { enabled: false },   // elevated exec would run on the host
    // tools.exec.host is deliberately unset ("auto"): "gateway" here runs exec on the host
    // while "openclaw sandbox explain" still reports "runtime: sandboxed".
  },
  plugins: { entries: { openshell: { enabled: true, config: {
    command: "$OS", gateway: "nightshift", gatewayEndpoint: "$ENDPOINT", workspace: "default",
    from: "nightshift-sandbox:$VERSION",
    mode: "mirror", policy: "$ROOT/policy/base.yaml", autoProviders: false,
  } } } },
}
JSON5
oc_config validate
check_profile || { echo 'Unexpected nightshift sandbox, provider, Gateway or tool settings.' >&2; exit 1; }
restart_gateway
python3 -m fence bootstrap
# Startup maintenance can change the install record after Gateway readiness.
if ! check_profile || ! check_backend; then
  echo 'Post-bootstrap review failed. Check the nightshift profile and backend before reuse.' >&2
  exit 1
fi
trap - EXIT INT TERM HUP
echo 'up. Next: make fence'
