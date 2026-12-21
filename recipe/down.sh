#!/usr/bin/env bash
# Keep downloads, images, profile, logs and evidence. Only remove our own resources.
set -euo pipefail
# shellcheck source=recipe/common.sh
source "$(dirname "${BASH_SOURCE[0]}")/common.sh"

failed=0
owned_mock=0
if service_running mock; then owned_mock=1; fi
for name in openclaw-gateway model mock; do stop_service "$name" || failed=1; done
if [[ "$owned_mock" == 1 && ! -e "$RUN/mock.pid" && ! -L "$RUN/private" &&
      -f "$RUN/private/mock-token" && ! -L "$RUN/private/mock-token" ]]; then
  unlink "$RUN/private/mock-token"
fi
if [[ "$failed" == 1 ]]; then exit 1; fi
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
    if grep -Fxq "$sb" <<<"$names"; then
      os_cli sandbox delete "$sb"
    fi
    rm -f "$RUN/sandbox-name"
  fi
  if [[ -n "$state" ]]; then local_docker rm -f "$cid" >/dev/null; fi
  rm -f "$RUN/gateway.cid"
fi
echo "down."
