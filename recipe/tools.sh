#!/usr/bin/env bash
# Prepare the pinned offline tools without bootstrapping either gateway.
set -euo pipefail
# shellcheck source=recipe/common.sh
source "$(dirname "${BASH_SOURCE[0]}")/common.sh"
mkdir -p "$TOOLS"
fetch() ( # name-on-release, target name and checksum file
  local dir="$TOOLS/$2-v$VERSION" base="https://github.com/ai-openshell/openshell/releases/download/v$VERSION"
  [ -x "$dir/$2" ] && return 0
  local dl
  dl="$(mktemp -d "$TOOLS/dl.XXXXXX")"
  trap 'rm -r "$dl"' EXIT
  cd "$dl"
  curl -q -fsSLO "$base/$1"
  curl -q -fsSLO "$base/$3"
  awk -v file="$1" '$2 == file' "$3" | sha256sum -c - >/dev/null
  tar -xzf "$1" "$2"
  mkdir -p "$dir"
  mv "$2" "$dir/$2"
)
arch="$(uname -m)"
fetch "openshell-$arch-unknown-linux-musl.tar.gz" openshell openshell-checksums-sha256.txt
fetch "openshell-prover-$arch-unknown-linux-musl.tar.gz" openshell-prover openshell-prover-checksums-sha256.txt
[[ "$("$OS" --version)" == "openshell $VERSION" &&
   "$("$TOOLS/openshell-prover-v$VERSION/openshell-prover" --version)" == "openshell-prover $VERSION" ]] ||
  { echo "Expected OpenShell CLI and prover $VERSION" >&2; exit 1; }
echo "OpenShell CLI and prover $VERSION"
