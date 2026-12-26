#!/usr/bin/env bash
# How much of the code that the WebAssembly port added do its tests run?
#
#   scripts/wasm/coverage.sh [--fail-under PERCENT]
#
# 1. the Python unit tests (test pack generators, scripts) under coverage.py
# 2. the Node unit tests (web server, the engine's JavaScript library) with
#    Node's own coverage
# 3. a build of the engine with clang's source coverage (in build-wasm-cov,
#    next to the ordinary build), and the browser tests against it; they
#    also record what the browser ran of the page's script
# 4. the report: scripts/wasm/coverage-report.py, for the lines added since
#    the upstream commit in scripts/wasm/upstream-base.txt
#
# The report is also written to build-wasm-cov/coverage/summary.txt. Exit
# status is 0 only if every test passed and, with --fail-under, every group
# of files is covered to that percentage.
#
# Needs what scripts/wasm/verify.sh needs for the browser tests, and
# coverage.py (pip install coverage).
set -uo pipefail

ROOT=$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)
BUILD=${COVERAGE_BUILD_DIR:-$ROOT/build-wasm-cov}
OUT=$BUILD/coverage
FAILED=()
cd "$ROOT"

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

rm -rf "$OUT"
mkdir -p "$OUT"

step "Python unit tests"
export OPENJK_ROOT=$ROOT
export COVERAGE_FILE=$OUT/python.coverage
COVERAGE_PY=(python3 -m coverage)
RC=--rcfile=$ROOT/scripts/wasm/coveragerc
run "test pack generators" "${COVERAGE_PY[@]}" run "$RC" -m unittest discover -s tools/wasm-testdata/tests -t tools/wasm-testdata
run "scripts" "${COVERAGE_PY[@]}" run "$RC" -m unittest discover -s scripts/wasm/tests
"${COVERAGE_PY[@]}" combine "$RC" -q && "${COVERAGE_PY[@]}" json "$RC" -q -o "$OUT/python.json"

step "instrumented WebAssembly build"
wasm_build() {
	mkdir -p "$BUILD"
	WASM_COVERAGE=1 BUILD_DIR="$BUILD" "$ROOT/scripts/wasm/build.sh" >"$BUILD/coverage-build.log" 2>&1 ||
		{ tail -30 "$BUILD/coverage-build.log"; return 1; }
}
run "wasm build" wasm_build

step "Node unit tests"
# after the build: they also try the engine's library on the modules it built
run "node tests" env OPENJK_DIST="$BUILD/dist" node --test --experimental-test-coverage \
	--test-reporter=lcov --test-reporter-destination="$OUT/node.lcov" \
	--test-reporter=dot --test-reporter-destination=stdout "scripts/wasm/tests/*.test.mjs"

step "browser tests"
# The 1.3 GB pack is about memory, which the instrumented build and the
# browser's profiler change; a small one runs the same code.
run "browser tests" env OPENJK_COVERAGE="$OUT" OPENJK_BIGPAK_MB="${OPENJK_BIGPAK_MB:-64}" \
	node "$ROOT/scripts/wasm/smoke-test.mjs" "$BUILD/dist" "$BUILD/test-results"

step "engine coverage"
# llvm-profdata and llvm-cov have to be the compiler's own
engine_coverage() {
	local bin
	bin=$(dirname "$(command -v emcc 2>/dev/null || echo /nonexistent/emcc)")/../bin
	for candidate in "$bin" "${EMSDK:-}/upstream/bin" "$HOME/emsdk/upstream/bin" /opt/emsdk/upstream/bin; do
		if [ -x "$candidate/llvm-profdata" ]; then bin=$candidate; break; fi
	done
	local base files
	base=$(head -n 1 "$ROOT/scripts/wasm/upstream-base.txt")
	# the sources the port touched or added
	files=$( { git -C "$ROOT" diff --name-only "$base" -- '*.c' '*.cpp' '*.h';
		git -C "$ROOT" ls-files --others --exclude-standard -- '*.c' '*.cpp' '*.h'; } | sort -u)
	"$bin/llvm-profdata" merge -o "$OUT/engine.profdata" "$OUT"/engine-*.profraw &&
	# shellcheck disable=SC2086
	"$bin/llvm-cov" export -format=lcov -instr-profile="$OUT/engine.profdata" \
		"$BUILD/openjk_sp.wasm32.wasm" $files >"$OUT/engine.lcov" 2>"$OUT/llvm-cov.log"
}
run "engine coverage data" engine_coverage

step "coverage of the port"
LCOV=()
for file in "$OUT/engine.lcov" "$OUT/node.lcov" "$OUT"/*.js.lcov; do
	[ -s "$file" ] && LCOV+=("$file")
done
run "report" python3 "$ROOT/scripts/wasm/coverage-report.py" --lcov "${LCOV[@]}" --python-json "$OUT/python.json" \
	--runtime-js "$BUILD/dist/openjk_sp.wasm32.js" --out "$OUT/summary.txt" "$@"

if [ ${#FAILED[@]} -eq 0 ]; then
	echo "COVERAGE RUN PASSED"
	exit 0
fi
echo "COVERAGE RUN FAILED: ${FAILED[*]}"
exit 1
