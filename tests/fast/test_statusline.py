"""scripts/statusline.py: what it prints for the JSON of Claude Code, and that install changes nothing else."""
import contextlib
import importlib.util
import io
import json
import os
import re
import subprocess
import sys
import time
import unittest
from pathlib import Path
from unittest import mock

from tests.fast.support.isolated import fake_program, isolated_home

KIT = Path(__file__).resolve().parents[2] / "skills" / "brief-to-merge"
SCRIPT = KIT / "scripts" / "statusline.py"
RESET = 1798668000


class StatusLine(unittest.TestCase):
    def setUp(self):
        self.home = isolated_home(self)
        os.environ.pop("CLAUDE_CONFIG_DIR", None)
        cache = self.home / "cache" / "brief-to-merge"                    # a fresh release cache: no background refresh, no network
        cache.mkdir(parents=True)
        (cache / "latest.json").write_text(json.dumps({"checked": time.time(), "latest": None}))
        os.environ.update(XDG_CACHE_HOME=str(cache.parent), PYTHONDONTWRITEBYTECODE="1")
        self.project = self.home / "my-project"
        self.project.mkdir()
        self.settings = self.home / ".claude" / "settings.json"

    def run_script(self, *args, stdin=b""):
        return subprocess.run([sys.executable, str(SCRIPT), *args], input=stdin, capture_output=True, cwd=self.home, timeout=60)

    def show(self, **data):
        p = self.run_script(stdin=json.dumps({"workspace": {"current_dir": str(self.project)}, **data}).encode())
        self.assertEqual((p.returncode, p.stderr), (0, b""))
        return re.sub(r"\033\[[\d;]*m", "", p.stdout.decode())

    def test_shows_model_branch_project_context_and_limits(self):
        for args in (("init", "-q", "-b", "work"), ("-c", "user.name=t", "-c", "user.email=t@example.invalid", "commit", "-q",
                                                    "--allow-empty", "-m", "x")):
            subprocess.run(["git", *args], cwd=self.project, check=True, capture_output=True)
        os.environ["TZ"] = "UTC"
        out = self.show(model={"display_name": "Opus"},
                        context_window={"context_window_size": 1_000_000, "current_usage": {
                            "input_tokens": 400, "cache_read_input_tokens": 308_000, "cache_creation_input_tokens": None}},
                        rate_limits={"five_hour": {"used_percentage": 12.4, "resets_at": RESET},
                                     "seven_day": {"used_percentage": 84, "resets_at": RESET}}).splitlines()
        self.assertEqual(out[0], "Opus (work) | my-project | " + "█" * 6 + "░" * 14 + " ctx 31% | 308.4K ctx")
        self.assertEqual(out[1], "5h 12% ↻22:00 · week 84% ↻Wed 22:00")

    def test_without_limits_there_is_no_second_line(self):
        self.assertEqual(len(self.show(rate_limits=None).splitlines()), 1)

    def test_no_size_before_the_first_answer_and_after_compact(self):
        zeros = {"input_tokens": 0, "cache_creation_input_tokens": 0, "cache_read_input_tokens": 0}
        for usage in (None, zeros):                                       # what Claude Code sends then
            out = self.show(context_window={"context_window_size": 200_000, "current_usage": usage, "used_percentage": 90})
            self.assertTrue(out.endswith("my-project | ctx -"), out)

    def test_any_input_exits_0_and_prints_a_line(self):
        for raw in (b"", b"not json", b"[1]", b"\xff\xfe", b'{"model": 3, "workspace": [], "context_window": {"current_usage": "x"}}',
                    b'{"context_window": {"context_window_size": 0, "current_usage": {"input_tokens": -5}}, "transcript_path": 7}',
                    b'{"rate_limits": {"five_hour": {"used_percentage": 5, "resets_at": 99999999999999}}}', b'{"cwd": "/does/not/exist"}'):
            with self.subTest(raw):
                p = self.run_script(stdin=raw)
                self.assertEqual((p.returncode, p.stderr), (0, b""))
                self.assertIn(b"ctx", p.stdout)

    def test_a_closed_reader_still_exits_0(self):
        r, w = os.pipe()
        os.close(r)
        p = subprocess.run([sys.executable, str(SCRIPT)], input=b"{}", stdout=w, stderr=subprocess.PIPE, timeout=60)
        os.close(w)
        self.assertEqual((p.returncode, p.stderr), (0, b""))

    def test_names_cannot_send_control_characters_to_the_terminal(self):
        self.project = self.home / "a\x1b]0;x\x07b"
        if os.name != "nt":                                  # Windows allows no such folder; the name still arrives in the JSON
            self.project.mkdir()
        p = self.run_script(stdin=json.dumps({"cwd": str(self.project), "model": {"display_name": "O\x1b[2J\u202e\u061c\u2028p"}}).encode())
        self.assertNotIn(b"\x07", p.stdout)
        self.assertNotIn(b"\x1b]", p.stdout)
        self.assertNotIn(b"\x1b[2J", p.stdout)
        self.assertFalse(set("\u202e\u061c\u2028") & set(p.stdout.decode()))

    def test_install_adds_one_entry_and_keeps_every_other_byte(self):
        self.settings.parent.mkdir()
        for content in ('{"model": "opus", "note": "café"}', '{\n    "n": 1e-400, "x": 1, "x": 2\n}\n\n', "{}", ' { "a": {"statusLine": 1}}'):
            with self.subTest(content):
                self.settings.write_text(content)
                self.settings.chmod(0o640)
                mode = self.settings.stat().st_mode          # Windows keeps only the read-only bit
                for _ in range(2):
                    p = self.run_script("install")
                    self.assertEqual((p.returncode, p.stdout, p.stderr), (0, b"STATUS LINE: OK\n", b""))
                now = self.settings.read_text()
                entry = json.loads(now)["statusLine"]
                head, brace, tail = content.partition("{")
                self.assertTrue(now.startswith(head + brace) and now.endswith(tail), now)
                self.assertEqual(len(re.findall(r'(?m)^  "statusLine": ', now)), 1)
                self.assertEqual(self.settings.stat().st_mode, mode)
                p = subprocess.run(entry["command"], shell=True, input=b"{}", capture_output=True, cwd=self.home, timeout=60)
                self.assertIn(b"ctx", p.stdout)

    def test_install_creates_a_missing_settings_file(self):
        self.assertEqual(self.run_script("install").returncode, 0)
        self.assertEqual(list(json.loads(self.settings.read_text())), ["statusLine"])

    def test_install_uses_the_skill_link_so_an_update_keeps_working(self):
        link = self.home / ".claude" / "skills" / "brief-to-merge"
        link.parent.mkdir(parents=True)
        link.symlink_to(KIT)
        self.assertEqual(self.run_script("install").returncode, 0)
        self.assertEqual(json.loads(self.settings.read_text())["statusLine"],
                         {"type": "command", "command": f'bun "{link.as_posix()}/scripts/run.ts" statusline.py' if os.name == "nt"
                          else f"python3 {link}/scripts/statusline.py"})

    def test_install_never_touches_another_status_line_or_a_file_it_cannot_read(self):
        self.settings.parent.mkdir()
        for content in ('{"statusLine": {"type": "command", "command": "sh ~/mine.sh"}}', '{"statusLine": "x"}', "[]", "{broken", "",
                        '{"statusLine": null}', '{"statusLine": {"command": 5}}', '{"n": NaN}', "\ufeff{}",
                        '{"statusLine": {"command": "python3 /opt/personal/brief-to-merge/scripts/statusline.py"}}'):
            with self.subTest(content):
                self.settings.write_text(content)
                p = self.run_script("install")
                self.assertEqual((p.returncode, p.stdout), (2, b""))
                self.assertIn(b"not changed", p.stderr)
                self.assertEqual(self.settings.read_text(), content)
                self.assertEqual([x.name for x in self.settings.parent.iterdir()], ["settings.json"])

    def test_install_refuses_links_it_would_break(self):
        self.settings.parent.mkdir()
        self.settings.symlink_to("settings.json")
        self.assertEqual(self.run_script("install").returncode, 2)
        self.assertTrue(self.settings.is_symlink())
        self.settings.unlink()
        self.settings.write_text("{}")
        os.link(self.settings, self.home / "twin.json")
        self.assertEqual(self.run_script("install").returncode, 2)
        self.assertEqual(self.settings.read_text(), "{}")

    def test_install_gives_way_to_a_write_made_meanwhile(self):
        self.settings.parent.mkdir()
        self.settings.write_text("{}")
        mod = self.load()
        copy = mod.shutil.copystat
        def late(src, dst):
            copy(src, dst)
            self.settings.write_text('{"model": "new"}')
        with mock.patch.object(mod.shutil, "copystat", late), contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(mod.main(["install"]), 2)
        self.assertEqual(self.settings.read_text(), '{"model": "new"}')

    def test_works_with_a_space_in_home_and_keeps_extra_keys(self):
        home = self.home / "a b"
        link = home / ".claude" / "skills" / "brief-to-merge"
        link.parent.mkdir(parents=True)
        link.symlink_to(KIT)
        os.environ["USERPROFILE" if os.name == "nt" else "HOME"] = str(home)
        self.assertEqual(Path.home(), home)
        settings = home / ".claude" / "settings.json"
        self.assertEqual(self.run_script("install").returncode, 0)
        got = json.loads(settings.read_text())
        p = subprocess.run(got["statusLine"]["command"], shell=True, input=b"{}", capture_output=True, timeout=60)
        self.assertIn(b"ctx", p.stdout)
        got["statusLine"]["padding"] = 0
        settings.write_text(json.dumps(got))
        self.assertEqual(self.run_script("install").returncode, 0)
        self.assertEqual(json.loads(settings.read_text()), got)

    def test_a_failed_write_leaves_the_settings_and_no_temporary_file(self):
        self.settings.parent.mkdir()
        self.settings.write_text('{"model": "opus"}')
        mod = self.load()
        with mock.patch.object(mod.os, "replace", side_effect=OSError("full")), contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(mod.main(["install"]), 2)
        self.assertEqual(self.settings.read_text(), '{"model": "opus"}')
        self.assertEqual([p.name for p in self.settings.parent.iterdir()], ["settings.json"])

    def test_shows_the_kit_line_and_survives_a_broken_part(self):
        folder = self.home / "copy"
        folder.mkdir()
        copy = folder / "statusline.py"
        copy.write_bytes(SCRIPT.read_bytes())
        (folder / "b2m_common.py").write_bytes(SCRIPT.with_name("b2m_common.py").read_bytes())
        (folder / "kit-release.py").write_text("print('b2m 9.9.9 available\\x1b[2J')")
        p = subprocess.run([sys.executable, str(copy)], input=b"{}", capture_output=True, timeout=60)
        last = p.stdout.decode().splitlines()[-1]
        self.assertIn("⬆ b2m 9.9.9 available", last)
        self.assertNotIn("\x1b[2J", last)
        mod = self.load()
        with mock.patch.object(mod, "show", side_effect=RuntimeError):
            self.assertEqual(mod.main([]), 0)

    def test_a_git_that_hangs_does_not_hang_the_session(self):
        bin_dir = self.home / "bin"
        bin_dir.mkdir()
        fake_program(bin_dir, "git", "import time\ntime.sleep(40)\n")
        os.environ["PATH"] = f"{bin_dir}{os.pathsep}{os.environ['PATH']}"
        start = time.monotonic()
        self.assertIn("ctx", self.show())
        self.assertLess(time.monotonic() - start, 15)

    @staticmethod
    def load():
        spec = importlib.util.spec_from_file_location("statusline", SCRIPT)
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        return mod

    def test_install_writes_through_a_settings_link(self):
        real = self.home / "real.json"
        real.write_text("{}")
        self.settings.parent.mkdir()
        self.settings.symlink_to(real)
        self.assertEqual(self.run_script("install").returncode, 0)
        self.assertTrue(self.settings.is_symlink())
        self.assertIn("statusLine", json.loads(real.read_text()))


if __name__ == "__main__":
    unittest.main()
