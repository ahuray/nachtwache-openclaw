#!/usr/bin/env bash
# Start a local OpenShell gateway (Docker driver) as a container, with all
# state under ./.tools/. No root, no system packages.
# Adapted from deploy/docker/ in ai-openshell/openshell v0.1.13.
set -euo pipefail

# shellcheck source=recipe/common.sh
source "$(dirname "${BASH_SOURCE[0]}")/common.sh"
DATA="$ROOT/.tools/os-data"          # must be the same absolute path on host and in the container
NAME="nightshift-osgw"
IMG="quay.io/ai-openshell/gateway:$VERSION"
DOCKER_GID="$(stat -c %g /var/run/docker.sock)"

mkdir -p "$DATA"

cat > "$DATA/gateway.toml" <<TOML
[openshell]
version = 2

[openshell.gateway]
bind_address        = "0.0.0.0:8080"
health_bind_address = "0.0.0.0:8081"
log_level           = "info"
compute_driver      = "docker"
disable_tls         = true

[openshell.gateway.auth]
allow_unauthenticated_users = true

[openshell.gateway.gateway_jwt]
signing_key_path = "$DATA/tls/jwt/signing.pem"
public_key_path  = "$DATA/tls/jwt/public.pem"
kid_path         = "$DATA/tls/jwt/kid"
gateway_id       = "nightshift"

[openshell.drivers.docker]
default_image         = "nvcr.io/nvidia/base/ubuntu:24.04"
sandbox_runtime_image = "quay.io/ai-openshell/sandbox:$VERSION"
supervisor_image      = "quay.io/ai-openshell/supervisor:$VERSION"
image_pull_policy     = "if_not_present"
sandbox_label         = "nightshift"
app_armor_profile     = "Unconfined"
TOML

common=(--user "$(id -u):$DOCKER_GID" -e "HOME=$DATA" -e "XDG_DATA_HOME=$DATA" -v "$DATA:$DATA")

if [ ! -f "$DATA/tls/jwt/signing.pem" ]; then
  local_docker run --rm "${common[@]}" "$IMG" generate-certs --output-dir "$DATA/tls"
fi

local_docker run -d --name "$NAME" --cidfile "$RUN/gateway.cid" --label "nachtwache.root=$ROOT" "${common[@]}" \
  -p "127.0.0.1:8080:8080" -p "127.0.0.1:8081:8081" \
  -v /var/run/docker.sock:/var/run/docker.sock \
  -e "OPENSHELL_GATEWAY_CONFIG=$DATA/gateway.toml" \
  -e "OPENSHELL_DB_URL=sqlite:$DATA/gateway.db?mode=rwc" \
  "$IMG" >/dev/null

for _ in {1..30}; do
  if curl -q --noproxy '*' -fsS --max-time 1 "http://127.0.0.1:8081/readyz" >/dev/null 2>&1; then
    echo "gateway ready on $ENDPOINT"
    exit 0
  fi
  sleep 1
done
echo "gateway did not become ready" >&2
exit 1
