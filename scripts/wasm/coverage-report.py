#!/usr/bin/env python3
"""Coverage of the code the WebAssembly port added, from the data that
scripts/wasm/coverage.sh collects.

"Added" means added relative to the upstream commit the port is based on
(scripts/wasm/upstream-base.txt): every line of a new file, and the added
lines of a file that upstream has too. A line counts if it holds code that
can run: for C and C++ what the compiler instrumented, for Python what
coverage.py calls a statement, for JavaScript every line that is not blank,
a comment or only closing brackets.

    coverage-report.py [--lcov FILE...] [--python-json FILE...] [--runtime-js FILE]
                       [--base REV] [--fail-under PERCENT] [--out FILE]

--runtime-js names the JavaScript that Emscripten generated for the engine.
With it, the engine's inline JavaScript (the EM_JS blocks of
sys_emscripten.cpp) is reported from the browser's counts for that file.

Exit status is 1 if any group of files is below --fail-under, or if the
upstream commit is not in the repository (fetch it, or pass --base).
"""

import argparse
import json
import os
import re
import subprocess
import sys

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))

EM_JS_ROW = "shared/sys/sys_emscripten.cpp, its EM_JS blocks"

GROUPS = [
    ("Engine (C++, runs in the browser tests)", lambda p: p.endswith((".c", ".cpp", ".h"))),
    ("Engine's JavaScript", lambda p: p in ("shared/sys/sys_emscripten.js", EM_JS_ROW)),
    ("Web page script (runs in the browser tests)", lambda p: p.startswith("web/")),
    ("Test pack generators", lambda p: p.startswith("tools/wasm-testdata/")),
    ("Build and test scripts", lambda p: p.startswith("scripts/wasm/")),
]

# The tests themselves are not code under test.
TESTS = re.compile(r"/tests/|scripts/wasm/smoke-test\.mjs$")

# Port files with code in them that no tool here measures, and why.
NOT_MEASURED = [
    (r"code/rd-vanilla/tr_init\.cpp$",
     "renderer side module: its memory, counters included, is reset on every reload; "
     "the gl4es set-up it adds runs at every start (menu test: \"renderer runs on gl4es\")"),
    (r"shared/sys/sys_emscripten_module\.c$", "a constant, no code"),
    (r"\.h$", "declarations and macros, no code of their own"),
    (r"scripts/wasm/smoke-test\.mjs$", "the browser tests themselves"),
    (r"/tests/", "tests"),
    (r"scripts/wasm/(build|native-run|verify)\.sh$", "shell script; runs in the verification gate"),
    (r"scripts/wasm/coverage\.sh$", "shell script; the one that makes this report"),
    (r"scripts/wasm/setup\.sh$", "shell script; installs the Emscripten SDK, no test runs it"),
    (r"tools/wasm-testdata/compile-map\.sh$",
     "shell script; needs q3map2, no test runs it (the compiled level it leaves is checked against the level's source)"),
    (r"\.sh$", "shell script"),
    (r"CMakeLists\.txt$", "build description, exercised by every build"),
]


def git(*args):
    return subprocess.run(["git", "-C", ROOT, *args], check=True, capture_output=True, text=True).stdout


def added_lines(base):
    """path -> set of line numbers added since `base`; None for a whole new file."""
    added = {}
    current = None
    for line in git("diff", "-U0", "--no-color", base, "--").splitlines():
        if line.startswith("+++ "):
            current = line[6:] if line.startswith("+++ b/") else None
            if current is not None:
                added.setdefault(current, set())
        elif line.startswith("@@") and current is not None:
            match = re.match(r"@@ -\d+(?:,\d+)? \+(\d+)(?:,(\d+))? @@", line)
            start, count = int(match.group(1)), int(match.group(2) or "1")
            added[current].update(range(start, start + count))
    for path in git("ls-files", "--others", "--exclude-standard").splitlines():
        added[path] = None
    for path in git("diff", "--name-only", "--diff-filter=A", base, "--").splitlines():
        added[path] = None
    return added


def read_lcov(path):
    """file name -> {line: count}"""
    files, current = {}, None
    with open(path, encoding="utf-8") as handle:
        for line in handle:
            line = line.strip()
            if line.startswith("SF:"):
                current = files.setdefault(line[3:], {})
            elif line.startswith("DA:") and current is not None:
                number, count = line[3:].split(",")[:2]
                current[int(number)] = current.get(int(number), 0) + float(count)
    return files


def js_code_lines(text):
    """Numbers of the lines of a JavaScript source that hold code: not blank,
    not a comment, and more than the closing of something begun earlier."""
    numbers, in_comment = set(), False
    for number, line in enumerate(text.split("\n"), 1):
        line = line.strip()
        if in_comment:
            in_comment = "*/" not in line
            continue
        if line.startswith("/*") and "*/" not in line:
            in_comment = True
            continue
        if not line or line.startswith("//") or line.startswith("/*") or re.fullmatch(r"[\])}>;,]+", line):
            continue
        numbers.add(number)
    return numbers


def em_js_regions(runtime_js):
    """Line ranges of the EM_JS functions in the generated runtime."""
    with open(runtime_js, encoding="utf-8") as handle:
        lines = handle.read().split("\n")
    regions = []
    for index, line in enumerate(lines):
        if re.match(r"^function Sys_JS_\w+\(", line):
            end = index
            while end + 1 < len(lines) and lines[end] != "}":
                end += 1
            regions.append((index + 1, end + 1))
    return regions


def relative(path):
    path = os.path.normpath(path)
    if os.path.isabs(path):
        path = os.path.relpath(path, ROOT)
    return path.replace(os.sep, "/")


def line_ranges(numbers):
    out, numbers = [], sorted(numbers)
    for number in numbers:
        if out and number == out[-1][1] + 1:
            out[-1][1] = number
        else:
            out.append([number, number])
    return ", ".join(str(a) if a == b else f"{a}-{b}" for a, b in out)


def collect(lcov_files, python_json_files, runtime_js, added):
    """path -> {line: count} from everything that was measured."""
    measured = {}
    for path in lcov_files:
        for name, lines in read_lcov(path).items():
            if name == "openjk.js":                 # the page's script as the browser saw it
                name = "web/openjk.js"
            elif name == "openjk_sp.wasm32.js":
                # of the generated file, only the port's own functions; the
                # line numbers are the generated file's
                if runtime_js:
                    regions = em_js_regions(runtime_js)
                    measured.setdefault(EM_JS_ROW, {}).update(
                        {n: c for n, c in lines.items() if any(a <= n <= b for a, b in regions)})
                    added[EM_JS_ROW] = None
                continue
            name = relative(name)
            if name.endswith((".js", ".mjs")) and os.path.exists(os.path.join(ROOT, name)):
                with open(os.path.join(ROOT, name), encoding="utf-8") as handle:
                    code = js_code_lines(handle.read())
                lines = {n: c for n, c in lines.items() if n in code}
            target = measured.setdefault(name, {})
            for number, count in lines.items():
                target[number] = target.get(number, 0) + count
    for path in python_json_files:
        with open(path, encoding="utf-8") as handle:
            for name, data in json.load(handle)["files"].items():
                target = measured.setdefault(relative(name), {})
                for number in data["missing_lines"]:
                    target.setdefault(number, 0)
                for number in data["executed_lines"]:
                    target[number] = target.get(number, 0) + 1
    return measured


def report(measured, added):
    """(text lines, lowest percentage of a group)"""
    out, worst, seen, no_code = [], 100.0, set(), set()
    totals = [0, 0]
    for title, belongs in GROUPS:
        rows = []
        for path in sorted(measured):
            if path not in added or not belongs(path) or TESTS.search(path):
                continue
            lines = measured[path]
            if added[path] is not None:
                lines = {n: c for n, c in lines.items() if n in added[path]}
            if not lines:
                no_code.add(path)
                continue
            seen.add(path)
            missed = [n for n, c in lines.items() if not c]
            rows.append((path, len(lines), len(lines) - len(missed), missed, added[path] is None))
        if not rows:
            continue
        total = sum(row[1] for row in rows)
        covered = sum(row[2] for row in rows)
        totals[0] += covered
        totals[1] += total
        percent = 100.0 * covered / total
        worst = min(worst, percent)
        out.append(f"{title}: {covered} of {total} lines, {percent:.1f}%")
        for path, count, hit, missed, whole in rows:
            note = "" if whole else "  (the port's lines in an upstream file)"
            out.append(f"  {100.0 * hit / count:5.1f}%  {hit:4d}/{count:<4d}  {path}{note}")
            if missed:
                where = "lines of the generated runtime" if path == EM_JS_ROW else "lines"
                out.append(f"          not run, {where}: {line_ranges(missed)}")
        out.append("")
    if totals[1]:
        out.append(f"All measured: {totals[0]} of {totals[1]} lines, {100.0 * totals[0] / totals[1]:.1f}%")
        out.append("")

    unmeasured = []
    for path in sorted(added):
        full = os.path.join(ROOT, path)
        if path in seen or not os.path.isfile(full) or os.path.getsize(full) == 0:
            continue
        if path in no_code:
            unmeasured.append(f"  {path}: measured, but the port's lines in it hold no code that runs")
            continue
        for pattern, reason in NOT_MEASURED:
            if re.search(pattern, path):
                unmeasured.append(f"  {path}: {reason}")
                break
        else:
            if path.endswith((".c", ".cpp", ".js", ".mjs", ".py")):
                unmeasured.append(f"  {path}: NO DATA")
    if unmeasured:
        out.append("Not measured:")
        out.extend(unmeasured)
        out.append("")
    return out, worst


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--lcov", nargs="*", default=[])
    parser.add_argument("--python-json", nargs="*", default=[])
    parser.add_argument("--runtime-js")
    parser.add_argument("--base")
    parser.add_argument("--fail-under", type=float, default=0.0)
    parser.add_argument("--out")
    args = parser.parse_args()

    base = args.base
    if not base:
        with open(os.path.join(ROOT, "scripts/wasm/upstream-base.txt"), encoding="utf-8") as handle:
            base = handle.read().split()[0]
    try:
        git("cat-file", "-e", base + "^{commit}")
    except subprocess.CalledProcessError:
        print(f"error: upstream commit {base} is not in this repository.\n"
              f"       git fetch https://github.com/JACoders/OpenJK {base}", file=sys.stderr)
        return 1
    added = added_lines(base)
    measured = collect(args.lcov, args.python_json, args.runtime_js, added)
    out, worst = report(measured, added)

    text = "\n".join(out)
    print(text)
    if args.out:
        with open(args.out, "w", encoding="utf-8") as handle:
            handle.write(text + "\n")
    if worst < args.fail_under:
        print(f"FAILED: a group is below {args.fail_under:g}%", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
