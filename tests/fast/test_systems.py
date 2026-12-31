#!/usr/bin/env python3
"""Fast tier: what keeps the kit the same on macOS, Linux and Windows (scripts/b2m_common.py, scripts/run.ts)."""
import contextlib
import errno
import importlib.util
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

sys.dont_write_bytecode = True
REPO = Path(__file__).resolve().parents[2]
KIT = REPO / "skills" / "brief-to-merge"
SCRIPTS = KIT / "scripts"
JS = shutil.which("node") or shutil.which("bun")
WINDOWS = os.name == "nt"
sys.path.insert(0, str(SCRIPTS))
import b2m_common as common  # noqa: E402


def load(name, file):
    spec = importlib.util.spec_from_file_location(name, SCRIPTS / file)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def git(folder, *args):
    return subprocess.run(["git", "-C", str(folder), "-c", "user.name=t", "-c", "user.email=t@example.invalid", *args],
                          capture_output=True, check=True).stdout.decode().strip()


class Folder(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="b2m có dấu cách ")          # accents and spaces in every path of this file
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name).resolve()

    def child(self, code, *args, **options):
        return subprocess.Popen([sys.executable, "-c", f"import sys, time; sys.path.insert(0, {str(SCRIPTS)!r})\nimport b2m_common as common\n{code}",
                                 *map(str, args)], stdout=subprocess.PIPE, stderr=subprocess.PIPE, encoding="utf-8", **options)


class Lock(Folder):
    COUNT = """
lock, counter = sys.argv[1:]
for _ in range(60):
    with common.locked(lock):
        n = int(open(counter).read())
        time.sleep(0.001)
        open(counter, "w").write(str(n + 1))
"""
    HOLD = """
with common.locked(sys.argv[1]):
    print("held", flush=True)
    sys.stdin.readline()
"""

    def test_two_processes_never_hold_the_lock_together(self):
        counter = self.dir / "counter"
        counter.write_text("0")
        both = [self.child(self.COUNT, self.dir / "lock", counter) for _ in range(2)]
        for p in both:
            _, err = p.communicate(timeout=60)
            self.assertEqual(p.returncode, 0, err)
        self.assertEqual(counter.read_text(), "120")             # one lost update = the lock did not exclude

    def test_the_second_process_waits_or_is_told_and_a_dead_holder_frees_the_lock(self):
        lock = self.dir / "lock"
        holder = self.child(self.HOLD, lock, stdin=subprocess.PIPE)
        self.assertEqual(holder.stdout.readline().strip(), "held")
        with self.assertRaises(BlockingIOError):
            with common.locked(lock, wait=False):
                self.fail("entered while another process holds the lock")
        waiter = self.child("with common.locked(sys.argv[1]): print('in')", lock)
        with self.assertRaises(subprocess.TimeoutExpired):
            waiter.communicate(timeout=1.5)
        holder.kill()
        holder.communicate(timeout=30)
        out, err = waiter.communicate(timeout=30)
        self.assertEqual((waiter.returncode, out.strip()), (0, "in"), err)

    def test_a_lock_that_cannot_be_taken_stops_the_work(self):
        module, name = (__import__("msvcrt"), "locking") if WINDOWS else (__import__("fcntl"), "flock")
        with patch.object(module, name, side_effect=OSError(errno.ENOLCK, "no locks available")), self.assertRaises(OSError):
            with common.locked(self.dir / "lock"):
                self.fail("went on without the lock")
        review = load("spec_review_lock", "spec-review.py")
        (self.dir / "PRD.md").write_text("p" * 6000)
        with patch.object(common, "_try_lock", side_effect=OSError(errno.ENOLCK, "no locks available")), \
                contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(review.main(["measure", str(self.dir), "PRD", "--writer", "w"]), 2)
        self.assertFalse((self.dir / ".gate" / "ledger.json").exists())


class LineEnds(Folder):
    def test_a_crlf_checkout_of_a_reviewed_document_is_the_same_version(self):
        review = load("spec_review_crlf", "spec-review.py")
        prd = self.dir / "PRD.md"
        led = {"docs": {d: {"root": f"{d}.md"} for d in review.DOCS}}
        for d in review.DOCS:
            (self.dir / f"{d}.md").write_bytes(f"# {d}\nviệc\n".encode())
        before = review.bundle(self.dir, led)
        for d in review.DOCS:
            (self.dir / f"{d}.md").write_bytes(f"# {d}\r\nviệc\r\n".encode())
        self.assertEqual(review.bundle(self.dir, led), before)
        prd.write_bytes("# PRD\r\nviệc \r\n".encode())
        self.assertNotEqual(review.bundle(self.dir, led), before)

    @unittest.skipUnless(JS, "neither node nor bun installed")
    def test_the_analyzer_reads_crlf_like_lf(self):
        hashes = []
        for end in ("\n", "\r\n"):
            for name, text in (("SRS.md", "# SRS\n- FR-AB-001 Tạo\n"), ("SPEC.md", "# SPEC\n## 1. Tạo (FR-AB-001)\n"), ("task-graph.json", '{\n"tasks": []\n}\n')):
                (self.dir / name).write_bytes(text.replace("\n", end).encode())
            p = subprocess.run([JS, str(SCRIPTS / "analyze.ts"), "--docs", str(self.dir), "--print-hash"], capture_output=True, encoding="utf-8")
            self.assertRegex(p.stdout, r"^[0-9a-f]{64}\s*$", p.stderr)
            hashes.append(p.stdout)
        self.assertEqual(*hashes)

    def test_line_ends_do_not_count_as_code(self):
        git(self.dir, "init", "-q", "-b", "main")
        git(self.dir, "config", "core.autocrlf", "false")
        file = self.dir / "a.py"
        file.write_bytes(b"one\ntwo\nthree\n")
        git(self.dir, "add", "a.py")
        git(self.dir, "commit", "-q", "-m", "lf")
        file.write_bytes(b"one\r\ntwo\r\nchanged\r\n")
        git(self.dir, "commit", "-q", "-a", "-m", "crlf and one line")
        p = subprocess.run([sys.executable, str(SCRIPTS / "measure-pr.py"), "HEAD~1", "--repo", str(self.dir)], capture_output=True, encoding="utf-8")
        self.assertEqual(p.stdout.split(), ["2", "800"], p.stderr)

    def test_a_clone_made_with_autocrlf_has_the_same_kit_hash(self):
        kh = load("kit_hash_crlf", "kit-hash.py")
        origin, clone = self.dir / "origin", self.dir / "clone"
        shutil.copytree(KIT, origin / "skills" / "brief-to-merge", ignore=shutil.ignore_patterns("__pycache__", ".DS_Store"))
        shutil.copy(REPO / ".gitattributes", origin)
        git(origin, "init", "-q", "-b", "main")
        git(origin, "add", ".")
        git(origin, "commit", "-q", "-m", "kit")
        subprocess.run(["git", "-c", "core.autocrlf=true", "clone", "-q", str(origin), str(clone)], check=True, capture_output=True)
        self.assertEqual(kh.kit_hash(clone / "skills" / "brief-to-merge"), kh.kit_hash(KIT))

    def test_files_written_by_the_kit_have_lf(self):
        common.write_text(self.dir / "x", "một\nhai\n")
        self.assertEqual((self.dir / "x").read_bytes(), "một\nhai\n".encode())


class Text(Folder):
    def test_accents_are_printed_and_read_on_a_code_page_console(self):
        """cp1252 has no Vietnamese letters: without utf8_stdio these scripts would die on their own output."""
        env = {**{k: v for k, v in os.environ.items() if k != "PYTHONUTF8"}, "PYTHONIOENCODING": "cp1252"}
        file = self.dir / "đặc-tả.md"
        file.write_text("chữ có dấu", encoding="utf-8")
        p = subprocess.run([sys.executable, str(SCRIPTS / "spec-review.py"), "chars", str(file)], capture_output=True, env=env)
        self.assertEqual((p.returncode, p.stdout.decode("utf-8")), (0, f"10 {file}\n"), p.stderr)
        p = subprocess.run([sys.executable, str(SCRIPTS / "name-guard.py"), "scan"], input="báo-cáo\n".encode(), capture_output=True, env=env)
        self.assertEqual((p.returncode, "'báo-cáo'" in p.stdout.decode("utf-8")), (0, True), p.stderr)

    def test_a_config_saved_by_a_windows_editor_reads_the_same(self):
        config = load("check_config_bom", "check-config.py")
        text = (REPO / "tests" / "fixtures" / "spec-gate" / "brief-to-merge.yml").read_text(encoding="utf-8")
        self.assertEqual(config.effective("\ufeff" + text.replace("\n", "\r\n")), config.effective(text))
        self.assertEqual(config.effective(text)[1], [])

    def test_no_script_reads_or_writes_text_in_the_encoding_of_the_machine(self):
        import ast
        for path in sorted(SCRIPTS.glob("*.py")):
            for call in (n for n in ast.walk(ast.parse(path.read_text(encoding="utf-8"))) if isinstance(n, ast.Call)):
                name = getattr(call.func, "attr", getattr(call.func, "id", ""))
                keys = {k.arg for k in call.keywords}
                where = f"{path.name}:{call.lineno}"
                if name in ("read_text", "write_text") and getattr(getattr(call.func, "value", None), "id", "") not in ("common", "v"):
                    self.assertIn("encoding", keys, where)
                self.assertFalse(keys & {"text", "universal_newlines"}, where)
                if name in ("open", "fdopen"):
                    modes = [a.value for a in call.args if isinstance(a, ast.Constant) and isinstance(a.value, str)]
                    self.assertTrue("encoding" in keys or any("b" in m for m in modes) or getattr(getattr(call.func, "value", None), "id", "") in ("os", "tarfile") and name == "open", where)


class Paths(Folder):
    def test_a_replace_waits_for_a_reader(self):
        target, new = self.dir / "ledger.json", self.dir / "ledger.tmp"
        target.write_text("old")
        new.write_text("new")
        reader = self.child("fh = open(sys.argv[1]); print('open', flush=True); time.sleep(0.6)", target)
        self.assertEqual(reader.stdout.readline().strip(), "open")
        common.replace(new, target)
        self.assertEqual(target.read_text(), "new")
        reader.communicate(timeout=30)

    def test_inside_is_not_fooled_by_a_common_prefix(self):
        base = str(self.dir / "a")
        self.assertTrue(common.inside(base, base))
        self.assertTrue(common.inside(os.path.join(base, "b"), base))
        self.assertFalse(common.inside(base + "b", base))
        if WINDOWS:
            self.assertTrue(common.inside(os.path.join(base, "b").upper(), base.replace("\\", "/")))

    @unittest.skipUnless(WINDOWS, "junctions exist only on Windows")
    def test_a_junction_counts_as_a_link(self):
        (self.dir / "real").mkdir()
        subprocess.run(["cmd", "/c", "mklink", "/J", str(self.dir / "junction"), str(self.dir / "real")], check=True, capture_output=True)
        self.assertTrue(common.is_link(self.dir / "junction"))
        self.assertFalse(common.is_link(self.dir / "real"))
        gate = load("step_gate_junction", "step-gate.py")
        (self.dir / "real" / "BRIEF.md").write_text("x")
        self.assertEqual(gate.link_on_path(self.dir, "junction/BRIEF.md"), "junction")


@unittest.skipUnless(JS, "neither node nor bun installed")
class Runner(Folder):
    def run_ts(self, *args, js=(), **options):
        return subprocess.run([JS, *js, str(SCRIPTS / "run.ts"), *args], capture_output=True, encoding="utf-8", **options)

    def test_arguments_output_and_exit_code_pass_through(self):
        file = self.dir / "đặc tả 'một'.md"
        file.write_text("ab", encoding="utf-8")
        p = self.run_ts("spec-review.py", "chars", str(file))
        self.assertEqual((p.returncode, p.stdout), (0, f"2 {file}\n"), p.stderr)
        self.assertEqual(self.run_ts("name-guard.py", "check", "bao-cao").returncode, 1)
        self.assertEqual(self.run_ts("check-config.py", "--repo", str(self.dir)).returncode, 2)

    def test_only_scripts_of_the_kit_run(self):
        for args in ((), ("nope.py",), ("../../x.py",), ("b2m_common.py",)):
            p = self.run_ts(*args)
            self.assertEqual((p.returncode, "spec-review.py" in p.stderr), (2, True), p.stderr)

    def test_no_python_is_one_sentence_and_exit_2(self):
        env = {**os.environ, "PATH": str(self.dir), "Path": str(self.dir), "SystemRoot": os.environ.get("SystemRoot", "")}
        if WINDOWS:
            env = {k: v for k, v in env.items() if k.upper() != "PATH"} | {"PATH": str(self.dir)}
            if shutil.which("py", path=os.environ["SystemRoot"]):
                self.skipTest("this machine has the py launcher in the Windows folder, which is always searched")
        p = self.run_ts("kit-hash.py", env=env)
        self.assertEqual((p.returncode, p.stderr.count("\n"), "Python 3.9 or newer was not found" in p.stderr), (2, 1, True), p.stderr)


class Refusals(Folder):
    """On Windows the real-app tools must say no in one sentence and never report a pass."""

    def test_app_gate(self):
        gate = load("app_gate_windows", "app-gate.py")
        for argv in (["check", "--repo", "a/b", "--pr", "1", "--head", "a" * 40, "--json"], ["flows-lint", "--files", "x.yaml", "--json"]):
            out, err = io.StringIO(), io.StringIO()
            with patch.object(gate.common, "WINDOWS", True), patch.object(gate.common, "utf8_stdio"), \
                    patch.object(gate, "gh_api", side_effect=AssertionError("network")), \
                    contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
                code = gate.main(argv)
            result = json.loads(out.getvalue())
            self.assertEqual((code, result["verdict"], result["exit_code"]), (2, "error", 2))
            self.assertIn("does not run on Windows yet: nothing was checked", " ".join(result["reasons"]))

    @unittest.skipUnless(JS, "neither node nor bun installed")
    def test_app_check(self):
        mock = self.dir / "win.mjs"
        mock.write_text("Object.defineProperty(process, 'platform', { value: 'win32' });")
        preload = [] if WINDOWS else ["--import" if Path(JS).name == "node" else "--preload", mock.as_uri() if Path(JS).name == "node" else str(mock)]
        for args in ([], ["run", "--flows", "x.yaml"], ["check", "--flows", "x.yaml"], ["publish", "--report", "x"], ["runner"]):
            p = subprocess.run([JS, *preload, str(SCRIPTS / "app-check" / "app-check.ts"), *args], capture_output=True, encoding="utf-8", cwd=self.dir)
            self.assertEqual((p.returncode, p.stdout), (2, ""), p.stderr)
            self.assertIn("does not run on Windows yet: nothing was checked", p.stderr)


class ZipInstall(Folder):
    def test_update_in_an_unpacked_zip_changes_nothing_and_says_what_to_do(self):
        kit = self.dir / "b2m" / "skills" / "brief-to-merge"
        shutil.copytree(KIT, kit, ignore=shutil.ignore_patterns("__pycache__", ".DS_Store"))
        git(self.dir, "init", "-q")                               # a project around it: that repository must never be taken for the kit's
        env = {**os.environ, "XDG_CACHE_HOME": str(self.dir / "cache")}
        p = subprocess.run([sys.executable, str(kit / "scripts" / "kit-release.py"), "update"], capture_output=True, encoding="utf-8", env=env)
        self.assertEqual((p.returncode, p.stdout), (2, ""))
        self.assertIn("installed from a zip file", p.stderr)


if __name__ == "__main__":
    unittest.main()
