#!/usr/bin/env bash
# Build the WebAssembly version of the single-player engine and assemble a
# directory that any static web server can host.
#
#   scripts/wasm/build.sh            release build into build-wasm/
#   BUILD_TYPE=Debug scripts/wasm/build.sh
#   WASM_COVERAGE=1 BUILD_DIR=build-wasm-cov scripts/wasm/build.sh
#                                    instrumented build, see coverage.sh
#
# Output: $BUILD_DIR/dist/
set -euo pipefail

ROOT=$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)
BUILD_DIR=${BUILD_DIR:-$ROOT/build-wasm}
BUILD_TYPE=${BUILD_TYPE:-Release}
DIST=$BUILD_DIR/dist

if ! command -v emcmake >/dev/null 2>&1; then
	# not activated in this shell: look where setup.sh puts it
	for EMSDK_DIR in "${EMSDK:-}" "$HOME/emsdk" /opt/emsdk; do
		if [ -n "$EMSDK_DIR" ] && [ -f "$EMSDK_DIR/emsdk_env.sh" ]; then
			# shellcheck disable=SC1091
			source "$EMSDK_DIR/emsdk_env.sh" >/dev/null 2>&1
			break
		fi
	done
	if ! command -v emcmake >/dev/null 2>&1; then
		echo "error: emcmake not found. Run scripts/wasm/setup.sh or activate the Emscripten SDK." >&2
		exit 1
	fi
fi

COVERAGE=OFF
if [ -n "${WASM_COVERAGE:-}" ] && [ "$WASM_COVERAGE" != 0 ]; then
	COVERAGE=ON
fi

emcmake cmake -G Ninja -S "$ROOT" -B "$BUILD_DIR" \
	-DCMAKE_BUILD_TYPE="$BUILD_TYPE" -DWasmCoverage="$COVERAGE" \
	-DBuildSPEngine=ON -DBuildSPGame=ON -DBuildSPRdVanilla=ON \
	-DBuildMPEngine=OFF -DBuildMPRdVanilla=OFF -DBuildMPRend2=OFF -DBuildMPDed=OFF \
	-DBuildMPGame=OFF -DBuildMPCGame=OFF -DBuildMPUI=OFF \
	-DBuildJK2SPEngine=OFF -DBuildJK2SPGame=OFF -DBuildJK2SPRdVanilla=OFF

ninja -C "$BUILD_DIR"

# The stand-in test level (original content, generated from scripts).
python3 "$ROOT/tools/wasm-testdata/build.py" --out "$BUILD_DIR/testpack"

rm -rf "$DIST"
mkdir -p "$DIST/testpack"
cp "$ROOT"/web/* "$DIST/"
cp "$BUILD_DIR/openjk_sp.wasm32.js" "$BUILD_DIR/openjk_sp.wasm32.wasm" "$DIST/"
cp "$BUILD_DIR/code/game/jagamewasm32.so" "$BUILD_DIR/code/rd-vanilla/rdsp-vanilla_wasm32.so" "$DIST/"
cp "$BUILD_DIR/testpack/assets_wasmtest.pk3" "$DIST/testpack/"
if [ -f "$BUILD_DIR/openjk_sp.wasm32.wasm.map" ]; then
	cp "$BUILD_DIR/openjk_sp.wasm32.wasm.map" "$DIST/"
fi

echo
echo "Built $DIST:"
ls -l "$DIST" "$DIST/testpack"
echo
echo "Serve it with: node scripts/wasm/serve.mjs $DIST"
