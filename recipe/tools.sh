#!/usr/bin/env bash
# Prepare the pinned offline tools without bootstrapping either gateway.
set -euo pipefail
# shellcheck source=recipe/common.sh
source "$(dirname "${BASH_SOURCE[0]}")/common.sh"
mkdir -p "$TOOLS"
fetch() ( # release file, target name and the SHA-256 reviewed for this version
  local dir="$TOOLS/$2-v$VERSION" base="https://github.com/ai-openshell/openshell/releases/download/v$VERSION"
  [ -x "$dir/$2" ] && return 0
  local dl
  dl="$(mktemp -d "$TOOLS/dl.XXXXXX")"
  trap 'rm -r "$dl"' EXIT
  cd "$dl"
  curl -q -fsSLO "$base/$1"
  sha256sum -c - <<<"$3  $1" >/dev/null 2>&1 || { echo "$1 does not match the pinned SHA-256. Nothing was installed." >&2; exit 1; }
  tar -xzf "$1" "$2"
  mkdir -p "$dir"
  mv "$2" "$dir/$2"
)
# Pinned here, so a changed release and a changed checksum file cannot agree with each other.
arch="$(uname -m)"
case "$arch" in
  x86_64)
    cli=c7a405a031cd2900d04a6489980a01653b6adac003b821dba0d5cc0e46240b5d
    prover=4347d75c950208f1c6b180bee8f7c4e765d66a3afdc86fd17b2797d617cd5211 ;;
  aarch64)
    cli=8eb74835466f39ca82d053462441680704b858410eacc42a9d5d9b735ea9f6bd
    prover=217ce890dc99059bf14f70286431921bfc89db751b6af725a7c9d772fbc8d9ae ;;
  *) echo "No pinned OpenShell $VERSION tools for $arch" >&2; exit 1 ;;
esac
fetch "openshell-$arch-unknown-linux-musl.tar.gz" openshell "$cli"
fetch "openshell-prover-$arch-unknown-linux-musl.tar.gz" openshell-prover "$prover"
[[ "$("$OS" --version)" == "openshell $VERSION" &&
   "$("$TOOLS/openshell-prover-v$VERSION/openshell-prover" --version)" == "openshell-prover $VERSION" ]] ||
  { echo "Expected OpenShell CLI and prover $VERSION" >&2; exit 1; }
echo "OpenShell CLI and prover $VERSION"
