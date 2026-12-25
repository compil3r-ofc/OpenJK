#!/usr/bin/env bash
# Runs the native reference build under a virtual X display and captures
# screenshots. Used to develop the test pack and to produce the reference
# images the wasm build is compared against.
#
#   native-run.sh <out-dir> <seconds> [engine args...]
#
# Environment:
#   NATIVE_BUILD  build directory (default: <repo>/build-native)
#   TESTPACK      directory containing base/ (default: $NATIVE_BUILD/testpack)
#   XDO           optional xdotool script run 3 s after start (one command per line)
#   SHOTS         space-separated capture times in seconds (default: end only)
set -u
ROOT="$(cd "$(dirname "$0")/../.." && pwd)"
NATIVE_BUILD="${NATIVE_BUILD:-$ROOT/build-native}"
TESTPACK="${TESTPACK:-$NATIVE_BUILD/testpack}"
mkdir -p "$1"
OUT="$(cd "$1" && pwd)"; SECS="$2"; shift 2
RUN="$NATIVE_BUILD/run"
mkdir -p "$RUN"
ln -sf "$NATIVE_BUILD/openjk_sp.x86_64" "$RUN/"
ln -sf "$NATIVE_BUILD/code/rd-vanilla/rdsp-vanilla_x86_64.so" "$RUN/"
ln -sf "$NATIVE_BUILD/code/game/jagamex86_64.so" "$RUN/"
rm -rf "$RUN/base"; ln -s "$TESTPACK/base" "$RUN/base"

DISP=":$((90 + RANDOM % 400))"
Xvfb "$DISP" -screen 0 800x600x24 >/dev/null 2>&1 &
XPID=$!
sleep 1
export DISPLAY="$DISP" SDL_AUDIODRIVER=dummy LIBGL_ALWAYS_SOFTWARE=1
cd "$RUN"
./openjk_sp.x86_64 +set fs_basepath "$RUN" +set fs_homepath "${HOMEPATH:-$OUT/home}" \
    +set r_fullscreen 0 +set r_mode 4 +set in_nograb 1 +set com_maxfps 60 "$@" >"$OUT/native.log" 2>&1 &
GPID=$!
START=$(date +%s)
if [ -n "${XDO:-}" ]; then
  ( sleep 3; while IFS= read -r line; do [ -n "$line" ] && eval "xdotool $line"; done <<<"$XDO" ) &
fi
for t in ${SHOTS:-}; do
  while [ $(( $(date +%s) - START )) -lt "$t" ]; do sleep 0.2; done
  import -display "$DISP" -window root "$OUT/native-$t.png" 2>/dev/null
done
while [ $(( $(date +%s) - START )) -lt "$SECS" ] && kill -0 $GPID 2>/dev/null; do sleep 0.2; done
import -display "$DISP" -window root "$OUT/native-final.png" 2>/dev/null
kill $GPID 2>/dev/null; sleep 0.3; kill -9 $GPID 2>/dev/null
kill $XPID 2>/dev/null
wait 2>/dev/null
exit 0
