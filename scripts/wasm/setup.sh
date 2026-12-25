#!/usr/bin/env bash
# Install the Emscripten SDK version this port is built and tested with.
#
#   scripts/wasm/setup.sh [install-dir]      default: $EMSDK or ~/emsdk
#
# Afterwards: source <install-dir>/emsdk_env.sh
set -euo pipefail

ROOT=$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)
VERSION=$(tr -d '[:space:]' < "$ROOT/scripts/wasm/emsdk-version.txt")
DIR=${1:-${EMSDK:-$HOME/emsdk}}

if [ ! -d "$DIR/.git" ]; then
	git clone --depth 1 https://github.com/emscripten-core/emsdk.git "$DIR"
fi

"$DIR/emsdk" install "$VERSION"
"$DIR/emsdk" activate "$VERSION"

echo
echo "Emscripten $VERSION is installed in $DIR."
echo "Run:  source $DIR/emsdk_env.sh"
