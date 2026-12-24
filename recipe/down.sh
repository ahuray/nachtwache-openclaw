#!/usr/bin/env bash
# Keep downloads, images, profile, logs and evidence. Only remove our own resources.
set -euo pipefail
# shellcheck source=recipe/common.sh
source "$(dirname "${BASH_SOURCE[0]}")/common.sh"

services=(openclaw-gateway model mock)
owned_mock=0
# Check all records before stopping anything. Recheck each PID at signal time.
for name in "${services[@]}"; do
  if service_running "$name"; then
    if [[ "$name" == mock ]]; then owned_mock=1; fi
  elif [[ $? != 1 ]]; then
    echo "Cannot confirm $name identity. Retaining ownership records." >&2
    exit 1
  fi
done
for name in "${services[@]}"; do stop_service "$name" || exit 1; done
if [[ "$owned_mock" == 1 && ! -e "$RUN/mock.pid" && ! -L "$RUN/private" &&
      -f "$RUN/private/mock-token" && ! -L "$RUN/private/mock-token" ]]; then
  unlink "$RUN/private/mock-token"
fi
if [[ ! -s "$RUN/gateway.cid" ]]; then
  # Docker may leave an empty cidfile if startup failed before creation.
  if [[ -e "$RUN/sandbox-name" ]]; then
    echo "Missing gateway ID. Cannot confirm sandbox ownership." >&2
    exit 1
  fi
  rm -f "$RUN/gateway.cid"
else
  cid=$(<"$RUN/gateway.cid")
  [[ "$cid" =~ ^[a-f0-9]{64}$ ]] || { echo "Invalid gateway container ID" >&2; exit 1; }
  state=$(local_docker ps -a --no-trunc --filter "id=$cid" --filter "label=nachtwache.root=$ROOT" --format '{{.State}}')
  if [[ -e "$RUN/sandbox-name" ]]; then
    # Never send delete to a different listener that took over port 8080.
    [[ "$state" == running ]] || { echo "Cannot confirm a running owned gateway for sandbox cleanup." >&2; exit 1; }
    sb=$(<"$RUN/sandbox-name")
    [[ "$sb" =~ ^oc-[a-zA-Z0-9-]+$ ]] || { echo "Invalid operator sandbox name" >&2; exit 1; }
    names=$(os_cli sandbox list --names)
    if grep -Fx "$sb" <<<"$names" >/dev/null; then
      os_cli sandbox delete "$sb"
    elif [[ $? != 1 ]]; then
      # Only status 1 means a successful lookup with no matching name.
      echo "Sandbox lookup failed. Retaining the gateway and ownership records." >&2
      exit 1
    fi
    rm -f "$RUN/sandbox-name"
  fi
  if [[ -n "$state" ]]; then local_docker rm -f "$cid" >/dev/null; fi
  rm -f "$RUN/gateway.cid"
fi
echo "down."
