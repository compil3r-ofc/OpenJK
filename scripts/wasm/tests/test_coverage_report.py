"""Tests of the coverage summary (scripts/wasm/coverage-report.py), run
against a small repository made for the purpose."""
import contextlib
import importlib.util
import io
import json
import os
import subprocess
import sys
import tempfile
import unittest

SCRIPT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "coverage-report.py")
spec = importlib.util.spec_from_file_location("coverage_report", SCRIPT)
coverage_report = importlib.util.module_from_spec(spec)
spec.loader.exec_module(coverage_report)

PAGE_SCRIPT = """// the page

/*
 * a comment of
 * several lines
 */
function start() {
\tconst a = 1;
\tif (a) {
\t\treturn a;
\t}
\treturn 0; /* trailing */
}

/* one line */
start();
"""

RUNTIME = """var Module = {};
function other() {
  return 1;
}
function Sys_JS_Error(message, log) {
  shell.onError(message, log);
}
function Sys_JS_Quit(code) {
  if (code) {
    shell.failed();
  }
  shell.onQuit(code);
}
var after = 1;
"""


class Repository:
    """A git repository with an "upstream" commit and the port's changes on top."""

    def __init__(self, root):
        self.root = root
        self.git("init", "-q")
        self.write("code/engine.cpp", "".join("line %d\n" % n for n in range(1, 11)))
        self.write("shared/platform.h", "#define A 1\n")
        self.write("code/common.cpp", "int upstream() { return 1; }\n")
        self.write("README.md", "upstream\n")
        self.git("add", "-A")
        self.commit("upstream")
        self.base = self.git("rev-parse", "HEAD").strip()

        # the port: three lines in the middle of an upstream file and one at its end ...
        lines = ["line %d\n" % n for n in range(1, 11)]
        lines[3:3] = ["port a\n", "port b\n", "port c\n"]
        lines.append("port d\n")
        self.write("code/engine.cpp", "".join(lines))
        self.write("shared/platform.h", "#define A 1\n#define B 2\n")
        self.write("code/common.cpp", "// a note by the port\nint upstream() { return 1; }\n")
        # ... and files of its own
        self.write("code/renderer_glue.cpp", "int x;\n")
        self.write("shared/sys/sys_emscripten.js", "addToLibrary({\n\tf: () => {\n\t\treturn 1;\n\t},\n});\n")
        self.write("web/openjk.js", PAGE_SCRIPT)
        self.write("scripts/wasm/serve.mjs", "// server\nexport function serve() {\n\treturn 1;\n}\n")
        self.write("scripts/wasm/build.sh", "#!/bin/sh\n")
        self.write("tools/other.sh", "#!/bin/sh\n")
        self.write("tools/wasm-testdata/ttd/__init__.py", "")
        self.write("scripts/wasm/smoke-test.mjs", "run();\n")
        self.write("scripts/wasm/tests/serve.test.mjs", "test();\n")
        self.write("scripts/wasm/upstream-base.txt", self.base + "\n")
        self.write("docs/wasm.md", "# notes\n")
        self.git("add", "-A")
        self.commit("port")
        # not committed yet
        self.write("tools/wasm-testdata/ttd/sounds.py", "a = 1\nb = 2\nc = 3\nd = 4\n")
        self.write("tools/wasm-testdata/tests/test_sounds.py", "assert True\n")

    def git(self, *arguments):
        return subprocess.run(["git", "-C", self.root, *arguments], check=True, capture_output=True, text=True).stdout

    def commit(self, message):
        self.git("-c", "user.name=test", "-c", "user.email=test@example.invalid", "-c", "commit.gpgsign=false",
                 "commit", "-q", "-m", message)

    def write(self, path, text):
        full = os.path.join(self.root, path)
        os.makedirs(os.path.dirname(full), exist_ok=True)
        with open(full, "w", encoding="utf-8") as f:
            f.write(text)
        return full


class Report(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.directory = tempfile.TemporaryDirectory()
        cls.repository = Repository(os.path.realpath(cls.directory.name))
        cls.root = cls.repository.root
        cls.real_root = coverage_report.ROOT
        coverage_report.ROOT = cls.root
        # what the tools would have written, in a build directory outside the sources
        cls.out = tempfile.TemporaryDirectory()

        def write(name, text):
            path = os.path.join(cls.out.name, name)
            with open(path, "w", encoding="utf-8") as f:
                f.write(text)
            return path

        cls.write = staticmethod(write)
        cls.engine = write("engine.lcov", "\n".join([
            "SF:%s/code/engine.cpp" % cls.root,
            "DA:1,5", "DA:2,0",                 # upstream lines: not the port's business
            "DA:4,3", "DA:5,0", "DA:6,1", "DA:14,0",
            "end_of_record",
            "SF:%s/shared/platform.h" % cls.root, "DA:2,7", "end_of_record",
            "SF:%s/code/common.cpp" % cls.root, "DA:2,9", "end_of_record", ""]))
        cls.page = write("openjk.js.lcov", "\n".join([
            "SF:openjk.js", "DA:7,1", "DA:8,1", "DA:9,1", "DA:10,0", "DA:12,1", "DA:16,1", "end_of_record", ""]))
        cls.runtime_counts = write("openjk_sp.wasm32.js.lcov", "\n".join(
            ["SF:openjk_sp.wasm32.js"] + ["DA:%d,%d" % (n, 0 if n in (3, 9) else 2) for n in range(1, 14)]
            + ["end_of_record", ""]))
        cls.runtime = write("openjk_sp.wasm32.js", RUNTIME)
        cls.node = write("node.lcov", "\n".join([
            "SF:scripts/wasm/serve.mjs", "DA:1,1", "DA:2,1", "DA:3,0", "DA:4,1", "end_of_record",
            "SF:scripts/wasm/tests/serve.test.mjs", "DA:1,1", "end_of_record",
            "SF:shared/sys/sys_emscripten.js", "DA:1,1", "DA:2,1", "DA:3,4", "DA:4,1", "DA:5,1", "end_of_record", ""]))
        cls.python = write("python.json", json.dumps({"files": {
            "tools/wasm-testdata/ttd/sounds.py": {"executed_lines": [1, 2, 3], "missing_lines": [4]},
            "tools/wasm-testdata/ttd/__init__.py": {"executed_lines": [], "missing_lines": []},      # an empty file
            "tools/wasm-testdata/tests/test_sounds.py": {"executed_lines": [1], "missing_lines": []}}}))
        cls.python_again = write("python2.json", json.dumps({"files": {
            os.path.join(cls.root, "tools/wasm-testdata/ttd/sounds.py"): {"executed_lines": [4], "missing_lines": [1, 2, 3]}}}))

    @classmethod
    def tearDownClass(cls):
        coverage_report.ROOT = cls.real_root
        cls.out.cleanup()
        cls.directory.cleanup()

    def run_main(self, *arguments):
        printed, errors = io.StringIO(), io.StringIO()
        argv = sys.argv
        sys.argv = ["coverage-report.py", *arguments]
        try:
            with contextlib.redirect_stdout(printed), contextlib.redirect_stderr(errors):
                status = coverage_report.main()
        finally:
            sys.argv = argv
        return status, printed.getvalue(), errors.getvalue()

    def everything(self, *more):
        return self.run_main("--lcov", self.engine, self.page, self.runtime_counts, self.node,
                             "--python-json", self.python, "--runtime-js", self.runtime, *more)

    # ---- the parts

    def test_added_lines(self):
        added = coverage_report.added_lines(self.repository.base)
        self.assertEqual(added["code/engine.cpp"], {4, 5, 6, 14})
        self.assertEqual(added["shared/platform.h"], {2})
        self.assertIsNone(added["web/openjk.js"])                              # a new file: all of it
        self.assertIsNone(added["tools/wasm-testdata/ttd/sounds.py"])          # new and not committed yet
        self.assertNotIn("README.md", added)                                   # upstream's, untouched

    def test_read_lcov(self):
        path = self.write("twice.lcov", "DA:9,9\nSF:a.c\nDA:1,2\nDA:2,0\nend_of_record\n"
                                     "SF:b.c\nDA:1,0\nend_of_record\nSF:a.c\nDA:1,3\nDA:3,1,extra\nend_of_record\n")
        self.assertEqual(coverage_report.read_lcov(path), {"a.c": {1: 5.0, 2: 0.0, 3: 1.0}, "b.c": {1: 0.0}})

    def test_javascript_code_lines(self):
        self.assertEqual(coverage_report.js_code_lines(PAGE_SCRIPT), {7, 8, 9, 10, 12, 16})

    def test_em_js_regions(self):
        self.assertEqual(coverage_report.em_js_regions(self.runtime), [(5, 7), (8, 13)])

    def test_line_ranges(self):
        self.assertEqual(coverage_report.line_ranges([5, 1, 2, 3, 9, 10, 20]), "1-3, 5, 9-10, 20")
        self.assertEqual(coverage_report.line_ranges([]), "")

    def test_paths_are_made_relative_to_the_repository(self):
        self.assertEqual(coverage_report.relative(os.path.join(self.root, "code", "engine.cpp")), "code/engine.cpp")
        self.assertEqual(coverage_report.relative("./web/../web/openjk.js"), "web/openjk.js")

    # ---- the whole

    def test_report(self):
        status, printed, errors = self.everything()
        self.assertEqual((status, errors), (0, ""))
        expected = """Engine (C++, runs in the browser tests): 3 of 5 lines, 60.0%
   50.0%     2/4     code/engine.cpp  (the port's lines in an upstream file)
          not run, lines: 5, 14
  100.0%     1/1     shared/platform.h  (the port's lines in an upstream file)

Engine's JavaScript: 11 of 12 lines, 91.7%
   88.9%     8/9     shared/sys/sys_emscripten.cpp, its EM_JS blocks
          not run, lines of the generated runtime: 9
  100.0%     3/3     shared/sys/sys_emscripten.js

Web page script (runs in the browser tests): 5 of 6 lines, 83.3%
   83.3%     5/6     web/openjk.js
          not run, lines: 10

Test pack generators: 3 of 4 lines, 75.0%
   75.0%     3/4     tools/wasm-testdata/ttd/sounds.py
          not run, lines: 4

Build and test scripts: 1 of 2 lines, 50.0%
   50.0%     1/2     scripts/wasm/serve.mjs
          not run, lines: 3

All measured: 23 of 29 lines, 79.3%

Not measured:
  code/common.cpp: measured, but the port's lines in it hold no code that runs
  code/renderer_glue.cpp: NO DATA
  scripts/wasm/build.sh: shell script; runs in the verification gate
  scripts/wasm/smoke-test.mjs: the browser tests themselves
  scripts/wasm/tests/serve.test.mjs: tests
  tools/other.sh: shell script
  tools/wasm-testdata/tests/test_sounds.py: tests

"""
        self.assertEqual(printed, expected)

    def test_runs_add_up(self):
        """A line that any run executed counts as run."""
        _status, printed, _errors = self.run_main("--python-json", self.python, self.python_again)
        self.assertIn("Test pack generators: 4 of 4 lines, 100.0%", printed)
        _status, printed, _errors = self.run_main("--lcov", self.engine, self.engine)
        self.assertIn("   50.0%     2/4     code/engine.cpp", printed)

    def test_generated_runtime_is_left_out_unless_it_is_given(self):
        _status, printed, _errors = self.run_main("--lcov", self.runtime_counts)
        self.assertNotIn("EM_JS", printed)
        self.assertNotIn("openjk_sp", printed)

    def test_nothing_measured(self):
        status, printed, _errors = self.run_main()
        self.assertEqual(status, 0)
        self.assertTrue(printed.startswith("Not measured:\n"), printed)
        self.assertIn("  web/openjk.js: NO DATA", printed)
        self.assertNotIn("docs/wasm.md", printed)                              # not code

    def test_fail_under(self):
        status, _printed, errors = self.everything("--fail-under", "50")
        self.assertEqual((status, errors), (0, ""))
        status, printed, errors = self.everything("--fail-under", "60")       # the scripts are at 50%
        self.assertEqual(status, 1)
        self.assertEqual(errors, "FAILED: a group is below 60%\n")
        self.assertIn("All measured:", printed)                                # the report is printed all the same

    def test_out_file(self):
        out = os.path.join(self.out.name, "summary.txt")
        _status, printed, _errors = self.everything("--out", out)
        with open(out, encoding="utf-8") as f:
            self.assertEqual(f.read(), printed)

    def test_base(self):
        # with only the port's own commit as the base, nothing but the uncommitted file is new
        head = self.repository.git("rev-parse", "HEAD").strip()
        _status, printed, _errors = self.everything("--base", head)
        self.assertNotIn("code/engine.cpp", printed)
        self.assertIn("tools/wasm-testdata/ttd/sounds.py", printed)

        status, printed, errors = self.everything("--base", "0123456789012345678901234567890123456789")
        self.assertEqual((status, printed), (1, ""))
        self.assertIn("upstream commit 0123456789012345678901234567890123456789 is not in this repository", errors)
        self.assertIn("git fetch https://github.com/JACoders/OpenJK", errors)

    def test_as_a_program_in_the_real_repository(self):
        with open(os.path.join(self.real_root, "scripts/wasm/upstream-base.txt"), encoding="utf-8") as f:
            base = f.read().split()[0]
        known = subprocess.run(["git", "-C", self.real_root, "cat-file", "-e", base + "^{commit}"], capture_output=True)
        if known.returncode:
            self.skipTest("the upstream commit is not in this clone")
        result = subprocess.run([sys.executable, SCRIPT, "--fail-under", "0"], capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("Not measured:", result.stdout)
        self.assertIn("  scripts/wasm/smoke-test.mjs: the browser tests themselves", result.stdout)


if __name__ == "__main__":
    unittest.main()
