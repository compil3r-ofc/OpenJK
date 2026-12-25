#!/usr/bin/env bash
# Regenerates static/maps/wasm_test.map from ttd/level.py and compiles it to
# static/maps/wasm_test.bsp with q3map2.
#
#   Q3MAP2=/path/to/q3map2 tools/wasm-testdata/compile-map.sh
#
# Only needed after changing the level; the compiled .bsp is committed.
# q3map2 is the GPL map compiler from GtkRadiant (tools/quake3/q3map2).
set -euo pipefail

HERE=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
Q3MAP2=${Q3MAP2:-q3map2}
# no dots in the path: q3map2 treats the last one as a file extension
WORK=$(mktemp -d "${TMPDIR:-/tmp}/wasmtestmap-XXXXXX")
trap 'rm -rf "$WORK"' EXIT

# q3map2 reads shaders and texture sizes from a game directory
python3 "$HERE/build.py" --out "$WORK" >/dev/null
mkdir -p "$WORK/base/maps"
(cd "$HERE" && python3 -m ttd.level) > "$HERE/static/maps/wasm_test.map"
cp "$HERE/static/maps/wasm_test.map" "$WORK/base/maps/"

run() { "$Q3MAP2" -game ja -fs_basepath "$WORK" -fs_game base "$@" "$WORK/base/maps/wasm_test.map"; }
run -meta
run -vis
run -light -fast -samples 2 -bounce 1 -patchshadows

cp "$WORK/base/maps/wasm_test.bsp" "$HERE/static/maps/wasm_test.bsp"
ls -l "$HERE/static/maps/"
