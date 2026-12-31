"""Name detection and real Git and PreToolUse hook coverage."""
import importlib.util
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unicodedata
import unittest

SCRIPTS = Path(__file__).resolve().parents[2] / "skills" / "brief-to-merge" / "scripts"
SCRIPT = SCRIPTS / "name-guard.py"
sys.dont_write_bytecode = True
spec = importlib.util.spec_from_file_location("name_guard", SCRIPT)
guard = importlib.util.module_from_spec(spec)
spec.loader.exec_module(guard)


class Detection(unittest.TestCase):
    def detected(self, names, expected):
        for name in names:
            with self.subTest(name=name):
                self.assertEqual(bool(guard.findings(name, guard.DEFAULT)), expected)

    def test_english_names(self):
        self.detected(("to-do.md can-do ten-files them-all man-page ban-list tin-can long-term gui.py GUI loi-template "
                       "neu-theme lich-king moi.txt chia-seeds tong.py hop-count mat-table.ts cap-table.xlsx CAC.md GOP.md "
                       "xem.md README.vi.md vi.json i18n tsconfig.base.json feature/login-page release/1.2.0").split(), False)

    def test_other_languages(self):
        self.detected("café.txt résumé.pdf São-Paulo.md José.txt piñata.png voilà.md façade.ts".split(), False)

    def test_vietnamese_marks(self):
        self.detected(["hướng-dẫn.md", "đơn hàng.xlsx", "tài-liệu", "Báo cáo.docx",
                       unicodedata.normalize("NFD", "hướng-dẫn.md"), "q\u0323.txt", "d\u0309.txt", "b\u031b.txt"], True)

    def test_unaccented_vietnamese(self):
        self.detected(("bao-cao-tuan.md BaoCaoThang.xlsx danh_sach_khach.csv baocao.md thongbao.ts viec-can-lam.md "
                       "kiem-tra-don.py xuat-kho.sql").split(), True)

    def test_intentionally_ambiguous_names(self):
        self.detected("lich.md tin.md ban-do.md là.md morong.md".split(), False)

    @unittest.skipUnless(Path("/usr/share/dict/words").is_file(), "English word list is unavailable")
    def test_english_dictionary(self):
        words = set(Path("/usr/share/dict/words").read_text(encoding="utf-8").lower().splitlines())
        self.assertEqual((guard.STRONG | guard.JOINED) & words, set())

    def test_pairs_with_two_everyday_english_words(self):
        words = set(("so do to ten file them on can tin man ban hang van don hop top mat long term in an "
                     "no he she son con may line pin day log ban an key bin cat chat test plan").split())
        both = {pair for pair in guard.PAIRS if set(pair.split("-")) <= words}
        self.assertEqual(both, {"don-hang", "ban-hang"})


class Hooks(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name).resolve()
        self.repo = self.root / "repo"
        self.repo.mkdir()
        self.env = {k: v for k, v in os.environ.items() if not k.startswith(("GIT_", "NAME_GUARD_"))}
        self.env.update(GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=os.devnull, GIT_TEMPLATE_DIR="",
                        GIT_AUTHOR_NAME="Example", GIT_AUTHOR_EMAIL="example@example.invalid",
                        GIT_COMMITTER_NAME="Example", GIT_COMMITTER_EMAIL="example@example.invalid")
        self.git("init", "-q", "-b", "main")
        self.write(".brief-to-merge.yml", "")
        self.git("add", ".brief-to-merge.yml")

    def command(self, args, rc=0, *, input=None, cwd=None, env=None):
        p = subprocess.run(args, cwd=cwd or self.repo, input=input, env={**self.env, **(env or {})},
                           capture_output=True, text=True)
        self.assertEqual(p.returncode, rc, p.stdout + p.stderr)
        return p

    def git(self, *args, **kwargs):
        return self.command(["git", *args], **kwargs).stdout.strip()

    def hook(self, what, rc=0, *, script=SCRIPT, **kwargs):
        return self.command([sys.executable, str(script), what], rc, **kwargs)

    def edit(self, path, rc=0, *, tool="Write", script=SCRIPT):
        event = {"cwd": str(self.repo), "tool_name": tool,
                 "tool_input": {"notebook_path" if tool == "NotebookEdit" else "file_path": str(path)}}
        return self.hook("hook" if script == SCRIPT else "edit", rc, script=script, input=json.dumps(event))

    def write(self, name, content="seed\n"):
        path = self.repo / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")
        return path

    def stage(self, name, content="seed\n"):
        self.write(name, content)
        self.git("add", "--", name)

    def commit(self, *names):
        for name in names:
            self.stage(name)
        self.git("commit", "-qm", "Seed")

    def install(self):
        """Git hooks as a project would write them: its own local hook first, then the name guard."""
        for name in ("pre-commit", "pre-push"):
            path = self.repo / ".git/hooks" / name
            path.parent.mkdir(exist_ok=True)
            if path.exists():
                path.rename(path.with_name(name + ".local"))
            path.write_text(f'#!/bin/sh\n[ ! -x "$0.local" ] || "$0.local" "$@" </dev/null || exit 1\nexec "{sys.executable}" "{SCRIPT}" {name}\n')
            path.chmod(0o755)

    def push_line(self, ref, *, local=None, remote=None):
        local = self.git("rev-parse", "HEAD") if local is None else local
        return f"refs/heads/main {local} {ref} {remote or '0' * len(local)}\n"

    def log(self, path=None):
        path = path or self.repo / ".git/name-guard.log.jsonl"
        return [json.loads(line) for line in path.read_text().splitlines()]

    def test_commit_blocks_new_file(self):
        self.commit()
        self.install()
        self.stage("docs/bao-cao.md")
        result = self.command(["git", "commit", "-qm", "Add document"], 1)
        self.assertIn("NAME GUARD (pre-commit)", result.stderr)
        self.assertIn("bao-cao", result.stderr)

    def test_existing_file_content_change(self):
        self.commit("docs/bao-cao.md")
        self.install()
        self.stage("docs/bao-cao.md", "updated")
        trace = self.root / "trace"
        env = {"GIT_TRACE": str(trace)}
        self.assertEqual(self.hook("pre-commit", env=env).stderr, "")
        commands = [line for line in trace.read_text().splitlines() if "built-in: git " in line]
        self.assertEqual(len(commands), 1, commands)
        self.assertIn(" diff ", commands[0])
        result = self.command(["git", "commit", "-qm", "Update document"], env=env)
        self.assertNotIn("ls-tree", trace.read_text())
        self.assertEqual(result.stderr, "")

    def test_new_file_in_old_directory(self):
        self.commit("bao-cao/old.md")
        self.stage("bao-cao/summary.md")
        self.assertEqual(self.hook("pre-commit").stderr, "")

    def test_renamed_file(self):
        self.commit("docs/bao-cao.md")
        self.git("mv", "docs/bao-cao.md", "docs/bao-cao-thang.md")
        self.assertIn("bao-cao-thang.md", self.hook("pre-commit", 1).stderr)

    def test_move_retaining_old_name(self):
        self.commit("docs/bao-cao.md")
        (self.repo / "archive").mkdir()
        self.git("mv", "docs/bao-cao.md", "archive/bao-cao.md")
        self.assertEqual(self.hook("pre-commit").stderr, "")

    def test_move_into_new_directory(self):
        self.commit("a.md")
        (self.repo / "tai-lieu").mkdir()
        self.git("mv", "a.md", "tai-lieu/a.md")
        self.assertIn("new component 'tai-lieu'", self.hook("pre-commit", 1).stderr)

    def test_merge_accepts_names_from_other_parent(self):
        self.commit("shared.md")
        self.git("checkout", "-qb", "topic")
        self.stage("shared.md", "topic\n")
        self.commit("ke-hoach.md")
        self.git("checkout", "-q", "main")
        self.stage("shared.md", "main\n")
        self.commit()
        self.install()
        self.git("merge", "topic", rc=1)
        self.stage("shared.md", "resolved\n")
        self.assertEqual(self.hook("pre-commit").stderr, "")
        self.git("commit", "-qm", "Merge topic")

    def test_octopus_merge_accepts_names_from_all_parents(self):
        self.stage(".name-guard.txt", "")
        self.git("commit", "-qm", "base")
        self.git("switch", "-qc", "first")
        self.stage("first.txt", "")
        self.git("commit", "-qm", "first")
        self.git("switch", "-qc", "second", "main")
        self.stage("bao-cao.md", "")
        self.git("commit", "-qm", "second")
        self.git("switch", "-q", "main")
        self.git("merge", "--no-commit", "--no-ff", "first", "second")
        self.assertEqual(self.hook("pre-commit").stderr, "")

    def test_initial_commit(self):
        self.stage("bao-cao.md")
        self.assertIn("bao-cao.md", self.hook("pre-commit", 1).stderr)

    def test_staged_word_exception(self):
        self.stage(".name-guard.txt", "word: kho # exempt token\n")
        self.stage("kho/readme.md")
        self.assertEqual(self.hook("pre-commit").stderr, "")
        self.stage(".name-guard.txt", "")
        self.hook("pre-commit", 1)
        self.assertFalse(guard.vietnamese("bao-example-cao", {"example"}))

    def test_path_exception(self):
        self.stage(".name-guard.txt", "path: docs/legacy/*\n")
        self.stage("docs/legacy/bao-cao.md")
        self.stage("docs/bao-cao.md")
        message = self.hook("pre-commit", 1).stderr
        self.assertIn("docs/bao-cao.md", message)
        self.assertNotIn("docs/legacy/bao-cao.md", message)

    def test_unstaged_exception_is_ignored(self):
        self.write(".name-guard.txt", "mode: off\n")
        self.stage("bao-cao.md")
        self.hook("pre-commit", 1)

    def test_modes_and_invalid_config(self):
        self.stage("bao-cao.md")
        self.stage(".name-guard.txt", "mode: warn\n")
        self.assertIn("warning", self.hook("pre-commit").stderr)
        self.assertEqual(self.log()[0]["event"], "warn")
        self.stage(".name-guard.txt", "mode: off\n")
        self.assertEqual(self.hook("pre-commit").stderr, "")
        self.stage(".name-guard.txt", "mode: xyz\nbroken\n")
        message = self.hook("pre-commit", 1).stderr
        self.assertIn("invalid mode", message)
        self.assertIn("invalid setting ignored", message)

    def test_bypass_is_logged(self):
        self.stage("docs/bao-cao.md")
        self.assertIn("bypassed", self.hook("pre-commit", env={"NAME_GUARD_OK": "approved"}).stderr)
        entry, = self.log()
        self.assertEqual({k: v for k, v in entry.items() if k != "time"},
                         {"event": "bypass", "layer": "pre-commit", "names": ["docs/bao-cao.md"], "reason": "approved"})
        self.assertTrue(entry["time"].endswith("+00:00"))

    def test_blank_bypass_does_not_allow(self):
        self.stage("bao-cao.md")
        self.hook("pre-commit", 1, env={"NAME_GUARD_OK": "  "})

    def test_new_edit_paths(self):
        for tool in ("Write", "Edit", "MultiEdit", "NotebookEdit"):
            with self.subTest(tool=tool):
                self.assertIn("NAME GUARD (edit)", self.edit("docs/bao-cao.md", 2, tool=tool).stderr)

    def test_allowed_edit_paths(self):
        self.write("bao-cao/bao-cao.md")
        self.write(".gitignore", "ignored/\n")
        for path in ("bao-cao/bao-cao.md", "bao-cao/index.md", "docs/index.md", "ignored/tai-lieu.md",
                     self.root / "bao-cao.md", ".git/bao-cao.md"):
            with self.subTest(path=path):
                self.assertEqual(self.edit(path).stderr, "")

    def test_new_remote_branch(self):
        self.commit()
        line = self.push_line("refs/heads/feature/them-bao-cao")
        self.assertIn("feature/them-bao-cao", self.hook("pre-push", 1, input=line).stderr)

    def test_allowed_push_refs(self):
        self.commit()
        oid = self.git("rev-parse", "HEAD")
        lines = [self.push_line("refs/heads/bao-cao", remote=oid),
                 self.push_line("refs/heads/bao-cao", local="0" * len(oid), remote=oid),
                 self.push_line("refs/tags/bao-cao"), self.push_line("refs/heads/feature/login")]
        self.assertEqual(self.hook("pre-push", input="".join(lines)).stderr, "")

    def test_hook_errors_let_through(self):
        self.assertIn("let through", self.hook("hook", input="{").stderr)
        self.assertIn("let through", self.hook("pre-commit", cwd=self.root).stderr)
        (self.repo / ".name-guard.txt").mkdir()
        self.assertIn("let through", self.edit("bao-cao.md").stderr)

    def test_hooks_let_through_with_closed_stdin(self):
        for script, command in ((SCRIPT, "hook"), (SCRIPT, "pre-push")):
            with self.subTest(script=script.name, command=command):
                if os.name == "nt":
                    self.skipTest("Windows always gives a new process a standard input; only a POSIX shell can close it (<&-)")
                result = self.command(["sh", "-c", 'exec "$@" <&-', "sh", sys.executable, str(script), command])
                self.assertIn("let through", result.stdout + result.stderr)
                self.assertNotIn("Traceback", result.stderr)

    def test_scan_and_check(self):
        result = self.hook("scan", input="README.md\ndocs/bao-cao.md\nfeature/login\n")
        self.assertIn("flagged 1 of 3", result.stdout)
        self.command([sys.executable, str(SCRIPT), "check", "feature/sua-loi"], 1)

    def test_installed_git_hooks_and_local_hook_order(self):
        self.commit()
        for name in ("pre-commit", "pre-push"):
            path = self.write(f".git/hooks/{name}", f"#!/bin/sh\necho '{name} local ran' >&2\n")
            path.chmod(0o755)
        self.install()
        self.stage("docs/bao-cao.md")
        result = self.command(["git", "commit", "-qm", "Add document"], 1)
        self.assertLess(result.stderr.index("pre-commit local ran"), result.stderr.index("NAME GUARD"))
        remote = self.root / "remote.git"
        self.git("init", "-q", "--bare", str(remote))
        result = self.command(["git", "push", str(remote), "HEAD:refs/heads/feature/them-bao-cao"], 1)
        self.assertLess(result.stderr.index("pre-push local ran"), result.stderr.index("NAME GUARD (pre-push)"))
        self.git("push", str(remote), "HEAD:refs/heads/feature/login")

    def test_push_exceptions_use_each_pushed_commit(self):
        self.stage(".name-guard.txt", "path: refs/heads/release/*\n")
        self.commit()
        exempt = self.git("rev-parse", "HEAD")
        self.stage(".name-guard.txt", "")
        self.commit()
        self.write(".name-guard.txt", "mode: off\n")
        lines = self.push_line("refs/heads/release/bao-cao", local=exempt) + self.push_line("refs/heads/feature/bao-cao")
        message = self.hook("pre-push", 1, input=lines).stderr
        self.assertIn("refs/heads/feature/bao-cao", message)
        self.assertNotIn("refs/heads/release/bao-cao", message)

    def test_log_override_and_common_directory(self):
        self.commit()
        worktree = self.root / "linked"
        self.git("worktree", "add", "-qb", "linked", str(worktree))
        path = worktree / "bao-cao.md"
        path.write_text("seed")
        self.git("add", path.name, cwd=worktree)
        self.hook("pre-commit", 1, cwd=worktree)
        self.assertEqual(self.log()[0]["event"], "block")
        override = self.root / "guard.jsonl"
        self.hook("pre-commit", cwd=worktree, env={"NAME_GUARD_OK": "approved", "NAME_GUARD_LOG": str(override)})
        self.assertEqual(self.log(override)[0]["event"], "bypass")

    def test_inactive_without_opt_in(self):
        self.git("rm", "-f", ".brief-to-merge.yml")
        self.stage("bao-cao.md")
        self.assertEqual(self.hook("pre-commit").stderr, "")
        self.assertEqual(self.edit("tai-lieu.md").stderr, "")
