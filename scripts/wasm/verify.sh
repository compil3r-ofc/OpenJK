#!/usr/bin/env bash
# Verification gate for the WebAssembly port. Run before every push; a push
# happens only if this exits with status 0.
#
#   scripts/wasm/verify.sh
#
# 1. runs the unit tests of the test pack's generators and of the scripts
# 2. builds the native reference (same source tree), captures its menu and
#    the test level, and has the skeleton fight the wizard
# 3. builds the WebAssembly distribution
# 4. runs the unit tests of the web server and of the engine's JavaScript
#    library, the latter also on the modules just built
# 5. runs the browser smoke test against the distribution
# 6. compares the browser's rendering with the native reference
#
# scripts/wasm/coverage.sh measures how much of the port these tests run.
#
# Needs: Emscripten (scripts/wasm/setup.sh), CMake, Ninja, Node with
# Playwright and Chromium, Python 3 with Pillow, and for the native reference
# a C/C++ compiler, SDL2, OpenGL (Mesa), Xvfb and ImageMagick.
set -uo pipefail

ROOT=$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)
NATIVE=${NATIVE_BUILD:-$ROOT/build-native}
WASM=${BUILD_DIR:-$ROOT/build-wasm}
FAILED=()

step() { printf '\n==== %s ====\n' "$1"; }
run() {
	local name=$1; shift
	if "$@"; then
		echo "ok: $name"
	else
		echo "FAILED: $name"
		FAILED+=("$name")
	fi
}

step "unit tests (Python)"
run "test pack generators" python3 -m unittest discover -s "$ROOT/tools/wasm-testdata/tests" -t "$ROOT/tools/wasm-testdata"
run "scripts" python3 -m unittest discover -s "$ROOT/scripts/wasm/tests"

step "native reference build"
native_build() {
	mkdir -p "$NATIVE"
	cmake -G Ninja -S "$ROOT" -B "$NATIVE" -DCMAKE_BUILD_TYPE=RelWithDebInfo \
		-DBuildPortableVersion=ON \
		-DBuildSPEngine=ON -DBuildSPGame=ON -DBuildSPRdVanilla=ON \
		-DBuildMPEngine=OFF -DBuildMPRdVanilla=OFF -DBuildMPRend2=OFF -DBuildMPDed=OFF \
		-DBuildMPGame=OFF -DBuildMPCGame=OFF -DBuildMPUI=OFF \
		-DBuildJK2SPEngine=OFF -DBuildJK2SPGame=OFF -DBuildJK2SPRdVanilla=OFF >"$NATIVE/verify-configure.log" 2>&1 &&
	ninja -C "$NATIVE" >"$NATIVE/verify-build.log" 2>&1 &&
	python3 "$ROOT/tools/wasm-testdata/build.py" --out "$NATIVE/testpack"
}
run "native build" native_build

step "native reference run (menu)"
native_menu() {
	rm -rf "$NATIVE/test-results"
	SHOTS="" NATIVE_BUILD="$NATIVE" "$ROOT/scripts/wasm/native-run.sh" "$NATIVE/test-results" 6 >/dev/null 2>&1
	grep -q "Common Initialization Complete" "$NATIVE/test-results/native.log" &&
	[ -s "$NATIVE/test-results/native-final.png" ]
}
run "native menu" native_menu

step "native reference run (test level)"
# Started the way the browser test starts it: Down and Enter in the main menu.
native_level() {
	XDO=$'key Down\nsleep 0.4\nkey Return' SHOTS="" NATIVE_BUILD="$NATIVE" \
		"$ROOT/scripts/wasm/native-run.sh" "$NATIVE/test-results/level" 10 +set developer 1 >/dev/null 2>&1
	grep -q "SV_ClientEnterWorld" "$NATIVE/test-results/level/native.log" &&
	[ -s "$NATIVE/test-results/level/native-final.png" ]
}
run "native level" native_level

step "native reference run (combat)"
# The same fight the browser test has: the wizard walks into the corridor and
# waits there, and the skeleton has to come for him. "undying" keeps the
# wizard alive, g_debugDamage logs every hit, g_ICARUSDebug the commands of
# the skeleton's spawn script.
native_combat() {
	XDO=$'sleep 2\nkey u\nsleep 0.3\nkeydown w\nsleep 2.2\nkeyup w' \
		SHOTS="" NATIVE_BUILD="$NATIVE" "$ROOT/scripts/wasm/native-run.sh" "$NATIVE/test-results/combat" 22 \
		+set developer 1 +set g_debugDamage 1 +set g_ICARUSDebug 4 +bind u undying +devmap wasm_test >/dev/null 2>&1
	local log="$NATIVE/test-results/combat/native.log"
	grep -q 'set( "SET_CHASE_ENEMIES", "true" )' "$log" &&
	grep -Eq 'client:0 health:[0-9]+ damage:[1-9]' "$log"
}
run "native combat" native_combat

step "WebAssembly build"
wasm_build() {
	mkdir -p "$WASM"
	BUILD_DIR="$WASM" "$ROOT/scripts/wasm/build.sh" >"$WASM/verify-build.log" 2>&1 || { tail -30 "$WASM/verify-build.log"; return 1; }
	ls -l "$WASM/dist"
}
run "wasm build" wasm_build

step "unit tests (Node)"
run "web server and engine library" env OPENJK_DIST="$WASM/dist" \
	node --test --test-reporter=dot "$ROOT/scripts/wasm/tests/*.test.mjs"

step "browser smoke test"
run "browser smoke test" node "$ROOT/scripts/wasm/smoke-test.mjs" "$WASM/dist" "$WASM/test-results"

step "browser vs native rendering"
run "menu matches native" python3 "$ROOT/scripts/wasm/compare-images.py" \
	"$NATIVE/test-results/native-final.png" "$WASM/test-results/menu.png"
run "level matches native" python3 "$ROOT/scripts/wasm/compare-images.py" \
	"$NATIVE/test-results/level/native-final.png" "$WASM/test-results/level.png"

step "result"
if [ ${#FAILED[@]} -eq 0 ]; then
	echo "VERIFY PASSED ($(git -C "$ROOT" rev-parse --short HEAD 2>/dev/null || echo 'no git'))"
	exit 0
fi
echo "VERIFY FAILED: ${FAILED[*]}"
exit 1
