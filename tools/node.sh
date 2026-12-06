#!/usr/bin/env bash
# Node for the island's tests, without sudo, a version manager or a system
# package. Downloads the pinned release into var/tooling/ (gitignored) on first
# use, then runs it.
#
#   tools/node.sh --test ui/tests/map_math.test.mjs
#   tools/node.sh --version
#
# The version here is the same one CI uses (.nvmrc), so a test that passes
# locally is running the same engine as the one that gates a merge.
set -euo pipefail

VERSION="${NODE_VERSION:-$(tr -d '[:space:]' < "$(dirname "${BASH_SOURCE[0]}")/../.nvmrc")}"
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
TOOLING="$ROOT/var/tooling"
BIN="$TOOLING/node-v$VERSION-linux-x64/bin/node"

if [ ! -x "$BIN" ]; then
  mkdir -p "$TOOLING"
  ARCHIVE="$TOOLING/node-v$VERSION.tar.xz"
  echo "fetching node v$VERSION into var/tooling" >&2
  curl -sSL --fail \
    "https://nodejs.org/dist/v$VERSION/node-v$VERSION-linux-x64.tar.xz" \
    -o "$ARCHIVE"
  tar xJf "$ARCHIVE" -C "$TOOLING"
  rm -f "$ARCHIVE"
fi

exec "$BIN" "$@"
