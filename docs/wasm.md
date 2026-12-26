# OpenJK in WebAssembly

Jedi Academy single player (`openjk_sp`, the `jagame` game module and the
`rdsp-vanilla` renderer) built with Emscripten, running in a desktop browser.

The build ships a small original test level, so it runs without any game
files. To play the real game you point it at the `.pk3` files of your own copy
of Jedi Academy; they stay on your computer.

Multiplayer, Jedi Outcast and the rend2 renderer are not part of this port.

## Quick start

    scripts/wasm/setup.sh                 # installs the pinned Emscripten SDK
    source ~/emsdk/emsdk_env.sh
    scripts/wasm/build.sh                 # builds into build-wasm/dist
    node scripts/wasm/serve.mjs build-wasm/dist 8080

Then open <http://localhost:8080/> and choose **Play the test level**.

The build needs CMake, Ninja, Python 3 with Pillow and the DejaVu fonts (for
the test pack), and Node for the little web server. `build-wasm/dist` is a
plain directory of static files and any web server can host it. It needs no
special response headers. Serve `.wasm` as `application/wasm` if you can; the
page works without that, only slower to start.

| File | Size | gzip |
|------|------|------|
| `openjk_sp.wasm32.wasm` (engine) | 1.3 MB | 0.46 MB |
| `openjk_sp.wasm32.js` (Emscripten runtime) | 0.3 MB | 0.07 MB |
| `jagamewasm32.so` (game) | 1.8 MB | 0.63 MB |
| `rdsp-vanilla_wasm32.so` (renderer with gl4es) | 1.9 MB | 0.57 MB |
| `testpack/assets_wasmtest.pk3` | 0.7 MB | |

## Playing

Keyboard and mouse. Click the game to give it the mouse. Esc gives the mouse
back and opens the game's menu, and a click captures it again.

Keys of the test level: W A S D or the arrow keys to move and turn, Space to
jump, left mouse button or Ctrl to swing the sword, F5 quick save, F9 quick
load, P to switch between first and third person.

**Ctrl+W closes a browser tab**, and those are the attack and forward keys. A
page cannot prevent that. Two things soften it: the browser asks before a
running game is left, and in fullscreen (the button at the top right of the
game) Chrome and Edge give the game all keys. Attacking with the mouse button
avoids it altogether.

### Your own copy of Jedi Academy

On the start page, under *Your copy of Jedi Academy*, choose the `.pk3` files
of your `GameData/base` folder, choose the `GameData` or `base` folder itself,
or drop either on the page. Only `.pk3` files of the `base` folder are used.

- The files are read by the page on your computer. Nothing is uploaded.
- With *Keep a copy in this browser* ticked they are copied to the browser's
  private storage for the site (OPFS), and the next visit offers **Start with
  the stored files**. *Remove the stored copy* deletes them. A private window
  has little storage: there the copy is skipped and the game starts from the
  files as chosen.
- The engine reads its files synchronously, which a page can only do from
  memory. So all pk3 files are held in memory while the game runs: about
  1.3 GB for the retail game, on top of the engine's own memory.

Saved games, settings and screenshots are kept in the browser too (IndexedDB),
per site. Clearing the site's data removes them.

**Playing the retail game has not been tried yet.** Everything below was
developed and tested against the test pack only. See *Not verified yet*.

## How it works

### Three modules, as on the desktop

The desktop engine loads the renderer and the game as shared libraries. The
port keeps that: the engine is an Emscripten *main module*, the game and the
renderer are *side modules* that the runtime links at start-up, and
`Sys_LoadDll` finds them with the usual `dlopen`/`dlsym`. Each of the three
has its own copy of the shared code (`q_shared`, `q_math`, ...), exactly as in
a desktop build.

The desktop engine unloads and reloads these libraries, for instance the game
on every map change and the renderer on `vid_restart`, and relies on that to
reset their global state. WebAssembly modules cannot be unloaded. Instead,
when a module is "loaded" again its static memory is put back to its initial
state: zeroed, data segments applied again from the module's file, relocations
and static constructors run again (`Sys_EmscriptenResetModule` in
`shared/sys/sys_emscripten.cpp` and `shared/sys/sys_emscripten.js`). Heap
memory that only the old state pointed to is not recovered; see *Limits*.
If a module cannot be put back, the engine stops with a fatal error instead
of carrying on with what the module was left with.

Only the two modules of the build can be loaded. Asking for another one, with
a `cl_renderer` from the settings of a different build for instance, fails
the way a missing library does on the desktop, and the engine falls back to
its default renderer.

### Renderer

`rd-vanilla` is written for the fixed-function pipeline of desktop OpenGL 1.x,
which WebGL does not have. It is left as it is and runs on
[gl4es](https://github.com/ptitSeb/gl4es), which translates OpenGL 1.x/2.x to
OpenGL ES 2.0. gl4es is fetched by CMake at a pinned commit and linked into
the renderer module; Emscripten maps the ES 2.0 calls to WebGL.

- The dynamic glow effect is off: it uses ARB assembly programs that gl4es
  cannot translate.
- There is no hardware gamma in a browser. `r_gamma` is applied to textures as
  they are loaded, as the desktop renderer does on hardware without gamma
  support, so a change shows after `vid_restart`.
- The canvas is the window. The engine renders at the size of the page (device
  pixels, at most 1920 wide) and restarts its renderer when the window is
  resized or goes fullscreen.

### Platform layer

- `shared/sys/sys_emscripten.cpp` and `.js`: paths, the error and quit hooks
  to the page, the module reset, and a few exports for the page
  (`OpenJK_Exec`, `OpenJK_Cvar`, ...).
- `shared/sys/sys_main.cpp`: the `while (1)` main loop becomes a
  `requestAnimationFrame` callback. A fatal `Com_Error` is reported to the
  page, which shows it with the log.
- Input, sound and the window come from SDL2 (Emscripten's port).
- `code/qcommon/files.cpp` tells the page whenever a file below `fs_homepath`
  was written, renamed or removed; the page then syncs that directory to
  IndexedDB (and once more when the tab is hidden).
- Exceptions (`Com_Error` unwinds with a C++ `throw`) and `longjmp` (libpng,
  libjpeg) use the native WebAssembly exception handling.

All of it is behind `__EMSCRIPTEN__` or `if(EMSCRIPTEN)`. Two changes are not,
both harmless on the desktop: `lib/libpng/CMakeLists.txt` and a callback in
`code/client/cl_ui.cpp` whose return type was cast away.

### The page

`web/` is plain HTML, CSS and one script, with no build step. The script
downloads the engine, puts the pk3 files into Emscripten's in-memory
filesystem under `/game/base`, mounts IndexedDB storage on `/home/openjk`, and
starts the engine on the canvas.

URL parameters, mostly for tests:

| Parameter | Meaning |
|-----------|---------|
| `autostart=test` | start with the test pack, without a click |
| `autostart=empty` | start with no game data |
| `args=...` | extra engine command line, e.g. `args=%2Bset%20developer%201` |
| `w=..&h=..` | fixed render size; it then no longer follows the window |

In the browser's console, `openjk.exec('devmap wasm_test')` runs a console
command, `openjk.cvar('name')` reads a cvar and `openjk.shell.log` is the
engine's output. The **Log** button shows the same output.

## The test pack

`tools/wasm-testdata/` generates `assets_wasmtest.pk3`. Everything in it is
original and made by script: procedural textures, synthesised sounds, font
atlases, menus, a two-room level, and two Ghoul2 characters on one generated
skeleton with generated animations. The player is a wizard in patchwork robes
with a flame sword; the enemy in the second room is a skeleton with a steel
sword that uses the game's own duelist AI. Only file *names* that the engine
hard-codes are taken from the game.

    python3 tools/wasm-testdata/build.py --out some/dir

The level is described in `ttd/level.py`. After changing it, regenerate the
`.map` and compile the `.bsp` (both are committed) with q3map2 from
GtkRadiant:

    Q3MAP2=/path/to/q3map2 tools/wasm-testdata/compile-map.sh

The pack is far from complete. The engine logs many missing retail files
(HUD pictures, effects, sounds) while it runs; those are expected.

## Testing

    scripts/wasm/verify.sh

runs the unit tests, builds the native Linux engine from the same tree, runs
it under Xvfb with the test pack, builds the WebAssembly version, runs the
browser tests and compares the browser's pictures with the native ones. It
exits with status 0 only if everything passed. Besides the build tools it
needs a C/C++ compiler, SDL2, Mesa, Xvfb, xdotool, ImageMagick, and Node with
Playwright and Chromium.

### Unit tests

    python3 -m unittest discover -s tools/wasm-testdata/tests -t tools/wasm-testdata
    python3 -m unittest discover -s scripts/wasm/tests
    node --test "scripts/wasm/tests/*.test.mjs"

| Tests | What they check |
|-------|-----------------|
| `tools/wasm-testdata/tests/` | The generators of the test pack, and the pack. Models and animations are read back by a reader written from the engine's own structures and look-ups (`mdx_format.h`, `matcomp.cpp`); the ICARUS script against the ids in the engine's headers; the level's brushes, that its rooms are closed, that its waypoint links can be walked the way the game tries them; that every file the pack's menus, shaders, skins and definitions name is in the pack; that building it twice gives the same bytes. |
| `scripts/wasm/tests/test_*.py` | The screenshot comparison and the coverage report. |
| `scripts/wasm/tests/serve.test.mjs` | The web server: content types, paths outside its directory, stopping. |
| `scripts/wasm/tests/sys-emscripten-js.test.mjs` | The part of the module reset written in JavaScript: reading a module's data segments and putting them back into memory, on modules made by hand and on the two that were built. |

### Browser tests

The browser tests (`scripts/wasm/smoke-test.mjs`) run in headless Chromium
with WebGL on the SwiftShader software rasteriser. One test can be run alone:

    node scripts/wasm/smoke-test.mjs build-wasm/dist build-wasm/test-results level

| Test | What it checks |
|------|----------------|
| `no-assets` | without game data the engine's own fatal error reaches the page |
| `menu` | start-up, main menu, a dropped and a fatal error |
| `level` | map load from the menu, walking, turning, sound, `vid_restart`, a second map load, how much memory those two leave behind |
| `combat` | the wizard kills the skeleton; the skeleton hunts and hits the wizard; its ICARUS script runs |
| `save` | a saved game survives a page reload and loads to the same position; a deleted one stays deleted |
| `input` | mouse capture, Esc, fullscreen, window resize |
| `launcher` | file picker, folder picker, drop, the stored copy, a copy that cannot be stored |
| `bigpak` | a 1.3 GB pk3 is picked, stored and started from; memory use |
| `helpers` | the page's own functions without the engine: choosing pk3 files, reading dropped folders, downloads with and without a known length, the render size; a failed download |
| `failures` | an unknown renderer, the log window, a module that cannot be reset, errors and failed promises in the page, a `main()` that fails |
| `quit` | no IndexedDB, a double click on start, `quit` from the game |

`bigpak` writes its 1.3 GB file to the output directory while it runs.

### Coverage

    scripts/wasm/coverage.sh

runs all of the tests above with measurement on and reports, for the lines the
port added to upstream (the commit in `scripts/wasm/upstream-base.txt`), how
many were run. It needs coverage.py (`pip install coverage`).

| Code | Measured with | Lines run |
|------|---------------|-----------|
| Engine, C++ (`sys_emscripten.cpp` and the port's lines in upstream files) | clang source coverage in a second build (`build-wasm-cov`), the profile written out of the browser by the browser tests | 185 of 195 (94.9%) |
| Engine, JavaScript (`sys_emscripten.js`, the `EM_JS` blocks) | Node's coverage in the unit tests; the browser's for the `EM_JS` blocks | 119 of 119 |
| Page (`web/openjk.js`) | the browser's precise coverage during the browser tests | 397 of 397 |
| Test pack generators | coverage.py | 1425 of 1425 |
| Scripts (`serve.mjs`, `compare-images.py`, `coverage-report.py`) | Node's coverage, coverage.py | 280 of 280 |

That is 2406 of 2416 lines, as measured when this was written; the script
prints the current figures and the lines that were not run. The ten engine
lines that no test runs cannot be reached in this build:

- the notifications to the page in `FS_CopyFile`, `FS_Remove`, `FS_Rename`,
  `FS_SV_Rename`, `FS_SV_FOpenFileWrite` and `FS_FOpenFileAppend`
  (`files.cpp`): nothing in this build calls these functions, other than
  each other. The notifications are there so that a file changed that way
  would be saved all the same.
- the body of `GetConfigString` in `cl_ui.cpp`, whose signature the port
  corrected: the menu code never asks for a config string.
- two guards in `sys_emscripten.cpp`: a ninth module (there are two) and
  unloading a module that was never loaded (the callers check).

Not measured at all, and listed as such by the report:

- the renderer's set-up for gl4es (`tr_init.cpp`). It is in a side module,
  and resetting a side module also resets the counters. It runs at every
  start; the `menu` test checks that the renderer reports gl4es.
- shell scripts and CMake files. `build.sh`, `native-run.sh` and `verify.sh`
  run in the gate; `setup.sh` and `compile-map.sh` are not run by any test.
- the tests themselves.

A line counts as run if a test executed it, which says nothing about whether
the test would notice it going wrong. As a check on that, 27 single changes
were made to the generators, the scripts, the web server and the JavaScript
library (a wrong bit shift, a swapped pair of points, a removed path check,
and so on): the unit tests failed for each of them.

## Limits

- **Memory.** All pk3 files sit in the page's memory (measured: 1.5 to 1.6 GB
  for the page process with 1.3 GB of files). The engine's own memory is
  separate and can grow to 4 GB.
- **Main thread.** The engine runs on the page's main thread. The page does
  not repaint while a level loads, and a slow frame blocks input.
- **Module reset leaks.** Memory owned by a module's old globals is not freed
  when the module is reset. A renderer restart (window resize, fullscreen)
  leaves about 1.4 MB of heap behind and a map load about 0.2 MB; the `level`
  test measures both and fails above 4 MB. A long session grows slowly, and
  reloading the page clears it.
- **Browser keys.** Ctrl+W, Ctrl+T, Ctrl+N and the like belong to the browser
  outside fullscreen. Esc always releases the mouse first.
- **No glow** (see *Renderer*).
- **Desktop only.** No touch or gamepad input. Developed with Chromium; other
  browsers are untested.
- **Speed** has only been measured on a software rasteriser. Client-side
  vertex arrays are copied per draw call by Emscripten's GLES emulation, which
  is the first thing to look at if a real GPU turns out slow (gl4es
  `LIBGL_USEVBO`).

## Not verified yet

These need the retail assets, which were not available during development:

- retail shaders and effects files, and how well gl4es copes with them
- ROQ cinematics, MP3 music and voice
- retail ICARUS scripts and navigation data (the test level has one script
  and a small hand-linked waypoint graph)
- the NPC roster, weapons other than the sword, force powers, vehicles
- frame rate and memory use on real levels

Function pointer types were checked once with `-Wcast-function-type`, since a
call through a pointer of the wrong type traps in WebAssembly where the
desktop tolerates it. The one cast that changed a call's signature
(`cl_ui.cpp`) is fixed; the remaining ones only differ in pointer types.

## Licences

- OpenJK is GPLv2 (`LICENSE.txt`). The port and the test pack are part of
  this repository under the same licence. A hosted build must come with a
  pointer to its source, which a public fork provides.
- gl4es is MIT licensed. It is downloaded at build time and linked into
  `rdsp-vanilla_wasm32.so`.
- SDL2 (zlib licence) and the Emscripten runtime (MIT/NCSA) are linked into
  the engine. zlib, libpng and libjpeg come from `lib/` as on the desktop.
- The test pack's font atlases are rasterised from the DejaVu fonts (Bitstream
  Vera licence).
- q3map2 (GPL) is only a development tool for the test level.
- The Jedi Academy game data is not free and is not part of this repository
  or of any build. Do not host it.
