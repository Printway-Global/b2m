"""kit-release.py: the `kit:` line rewrite, the status line and the release values of a tag."""
import base64
import importlib.util
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

from tests.fast.support.isolated import fake_program

SCRIPT = Path(__file__).resolve().parents[2] / "skills" / "brief-to-merge" / "scripts" / "kit-release.py"
spec = importlib.util.spec_from_file_location("kit_release", SCRIPT)
kr = importlib.util.module_from_spec(spec)
spec.loader.exec_module(kr)

LINE = 'kit:      { version: "0.1.4", sha256: "%s", commit: "%s", draft: false }' % ("a" * 64, "b" * 40)
CONFIG = f"{LINE}\nproject:  {{ name: \"x\", default_branch: main, output_language: vi }}\n"


def run_kit_cli(script, command, *args, **kwargs):
    """Run the CLI with detached workers mocked only in the test status process."""
    launcher = []
    if command == "status":
        launcher = ["-c", """
import runpy
import subprocess
import sys
from unittest.mock import patch

popen = subprocess.Popen

def without_detached_workers(*args, **kwargs):
    if kwargs.get("start_new_session") or kwargs.get("creationflags"):
        return None
    return popen(*args, **kwargs)

with patch.object(subprocess, "Popen", without_detached_workers):
    runpy.run_path(sys.argv.pop(1), run_name="__main__")
"""]
    return subprocess.run([sys.executable, *launcher, str(script), command, *args],
                          capture_output=True, text=True, **kwargs)


class KitLine(unittest.TestCase):
    def test_only_version_sha_and_commit_change(self):
        new = kr.replace_kit(CONFIG, "0.1.7", "c" * 64, "d" * 40)
        self.assertEqual(new, CONFIG.replace("0.1.4", "0.1.7").replace("a" * 64, "c" * 64).replace("b" * 40, "d" * 40))
        self.assertEqual(kr.kit_fields(new), {"version": "0.1.7", "sha256": "c" * 64, "commit": "d" * 40})

    def test_crlf_files_are_moved_and_keep_their_line_breaks(self):
        crlf = CONFIG.replace("\n", "\r\n")
        new = kr.replace_kit(crlf, "0.1.7", "c" * 64, "d" * 40)
        self.assertEqual(new, kr.replace_kit(CONFIG, "0.1.7", "c" * 64, "d" * 40).replace("\n", "\r\n"))

    def test_a_trailing_comment_is_kept(self):
        cfg = CONFIG.replace("draft: false }", "draft: false }  # pinned by release PR")
        self.assertEqual(kr.kit_fields(cfg)["version"], "0.1.4")
        self.assertIn("}  # pinned by release PR", kr.replace_kit(cfg, "0.1.7", "c" * 64, "d" * 40))

    def test_a_line_without_commit_gets_one(self):
        cfg = 'kit: { version: "0.1.0", sha256: "%s", draft: true }\n' % ("a" * 64)
        new = kr.replace_kit(cfg, "0.1.7", "c" * 64, "d" * 40)
        self.assertEqual(kr.kit_fields(new), {"version": "0.1.7", "sha256": "c" * 64, "commit": "d" * 40})
        self.assertIn("draft: true", new)

    def test_a_trailing_comma_stays_valid(self):
        cfg = 'kit: {version: "0.1.0", sha256: "%s", draft: false,}\n' % ("a" * 64)
        new = kr.replace_kit(cfg, "0.1.7", "c" * 64, "d" * 40)
        self.assertNotIn(",,", new)
        self.assertIn('draft: false, commit: "%s"' % ("d" * 40), new)

    def test_a_key_that_ends_in_commit_is_not_the_commit(self):
        cfg = 'kit: { version: "0.1.0", sha256: "%s", release_commit: "keep" }\n' % ("a" * 64)
        new = kr.replace_kit(cfg, "0.1.7", "c" * 64, "d" * 40)
        self.assertIn('release_commit: "keep"', new)
        self.assertEqual(kr.kit_fields(new)["commit"], "d" * 40)

    def test_other_forms_are_refused(self):
        for cfg in ("kit:\n  version: \"0.1.4\"\n", "", CONFIG + LINE + "\n", 'kit: { version: 0.1.4, sha256: "%s" }\n' % ("a" * 64),
                    'kit: { version: "0.1.4", version: "0.1.5", sha256: "%s" }\n' % ("a" * 64)):
            with self.subTest(cfg=cfg):
                with self.assertRaises(ValueError):
                    kr.replace_kit(cfg, "0.1.7", "c" * 64, "d" * 40)


class Status(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.repo = self.tmp / "repo"
        (self.repo / ".git").mkdir(parents=True)
        (self.repo / ".brief-to-merge.yml").write_text(CONFIG)
        self.cache = self.tmp / "cache" / "brief-to-merge" / "latest.json"
        self.cache.parent.mkdir(parents=True)

    def status(self, latest, checked=None, *, pins=None):
        cache = {"checked": time.time() if checked is None else checked, "latest": latest}
        if pins is not None:
            cache["pins"] = pins
        self.cache.write_text(json.dumps(cache))
        env = {**os.environ, "XDG_CACHE_HOME": str(self.tmp / "cache")}
        p = run_kit_cli(SCRIPT, "status", "--repo", str(self.repo), env=env, timeout=30)
        self.assertEqual(p.returncode, 0, p.stderr)
        return p.stdout.strip()

    def test_a_newer_release_names_the_pin(self):
        # the machine part depends on how this checkout sits (a branch here, detached in CI): the Update tests cover it
        if not (kr.CLONE / ".git").exists() or kr.clone_branch() is None:
            self.skipTest("no branch here (a zip or a detached checkout): it counts as an install")
        # English whatever the repository's output_language (the fixture config says vi)
        subprocess.run(["git", "init", "-q", str(self.repo)], check=True)
        subprocess.run(["git", "-C", str(self.repo), "remote", "add", "origin",
                        "https://github.com/example/owner.git"], check=True)
        (self.repo / kr.CONFIG).write_text(CONFIG.replace("0.1.4", "0.1.3"))
        pins = {"example/owner": {"version": "0.1.7", "checked": time.time()}}
        self.assertEqual(self.status("99.0.0", pins=pins), "b2m 99.0.0 available (repo pins 0.1.7) · merge its kit PR")

    def test_nothing_when_up_to_date_or_unknown(self):
        machine = (SCRIPT.parent.parent / "VERSION").read_text().strip()
        (self.repo / ".brief-to-merge.yml").write_text(CONFIG.replace("0.1.4", machine))
        self.assertEqual(self.status(machine), "")
        for latest in (None, "", "v1", "latest"):
            with self.subTest(latest=latest):
                self.assertEqual(self.status(latest), "")

    def test_a_broken_cache_prints_nothing_and_refresh_is_started_once(self):
        for raw in ("[]", "{", '"x"', '{"latest": 5}'):
            with self.subTest(raw=raw):
                self.cache.write_text(raw)
                env = {**os.environ, "XDG_CACHE_HOME": str(self.tmp / "cache"), "PATH": "/nonexistent"}
                p = run_kit_cli(SCRIPT, "status", "--repo", str(self.repo), env=env, timeout=30)
                self.assertEqual((p.returncode, p.stdout, p.stderr), (0, "", ""))
        mark = self.cache.with_name("refresh.started")
        self.assertTrue(mark.exists())
        before = mark.stat().st_mtime
        old_cache = kr.CACHE
        kr.CACHE = self.cache
        try:
            self.assertFalse(kr.claim_refresh())                          # claimed a moment ago
            os.utime(mark, (before - 700, before - 700))
            self.assertTrue(kr.claim_refresh())
        finally:
            kr.CACHE = old_cache

    def test_a_development_clone_is_never_behind(self):
        if not (kr.CLONE / ".git").exists() or kr.clone_branch() is None:
            self.skipTest("no branch here (a zip or a detached checkout): it counts as an install")
        (self.repo / ".brief-to-merge.yml").write_text(CONFIG.replace("0.1.4", "99.0.0"))
        self.assertEqual(self.status("99.0.0"), "")

    def test_an_overflowing_latest_timestamp_starts_a_refresh(self):
        self.cache.write_text(json.dumps({"checked": 10**400}))
        env = {**os.environ, "XDG_CACHE_HOME": str(self.tmp / "cache")}
        p = run_kit_cli(SCRIPT, "status", "--repo", str(self.repo), env=env, timeout=30)
        self.assertEqual((p.returncode, p.stdout, p.stderr), (0, "", ""))
        self.assertTrue(self.cache.with_name("refresh.started").exists())

    def test_unexpected_status_failure_exits_silently(self):
        with patch.object(kr, "read_cache", side_effect=RuntimeError("unexpected failure")), \
                patch("sys.stdout", new_callable=io.StringIO) as stdout, \
                patch("sys.stderr", new_callable=io.StringIO) as stderr:
            self.assertEqual(kr.main(["status"]), 0)
        self.assertEqual((stdout.getvalue(), stderr.getvalue()), ("", ""))


class GitHubPins(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.repo = self.tmp / "project"
        (self.repo / ".git").mkdir(parents=True)
        (self.repo / kr.CONFIG).write_text(CONFIG.replace("0.1.4", "0.1.3"))
        self.bin = self.tmp / "bin"
        self.bin.mkdir()
        self.env = {**os.environ, "PATH": str(self.bin), "XDG_CACHE_HOME": str(self.tmp / "cache")}
        self.cache = self.tmp / "cache" / "brief-to-merge" / "latest.json"
        self.cache.parent.mkdir(parents=True)
        self.gh_calls = self.tmp / "gh-calls"
        self.git_network = self.tmp / "git-network"
        self.seed = {"latest": "99.0.0", "checked": time.time(), "refused": {"v9.0.0": "old"}}
        self.cache.write_text(json.dumps(self.seed))
        self.fake_git("git@github.com:example/owner.git")
        self.fake_gh()

    def executable(self, name, code):
        fake_program(self.bin, name, f"import sys\nfrom pathlib import Path\n{code}")

    def fake_git(self, remote):
        self.executable("git", f"""
if sys.argv[3:] == ["remote", "get-url", "origin"]:
    print({remote!r})
elif sys.argv[3:] == ["ls-remote", "--tags", "origin"]:
    Path({str(self.git_network)!r}).touch()
    print("a\trefs/tags/v0.1.8")
else:
    sys.exit(1)
""")

    def fake_gh(self, exit_code=0):
        config = CONFIG.replace("0.1.4", "0.1.7")
        response = json.dumps({"content": base64.encodebytes(config.encode()).decode()})
        self.executable("gh", rf"""
with open({str(self.gh_calls)!r}, "a") as calls:
    print(*sys.argv[1:], sep="\n", file=calls)
print({response!r})
sys.exit({exit_code})
""")

    def call(self, command):
        return run_kit_cli(SCRIPT, command, "--repo", str(self.repo), env=self.env, check=True, timeout=30)

    def seed_pin(self, version):
        self.seed["pins"] = {"example/owner": {"version": version, "checked": time.time()}}
        self.cache.write_text(json.dumps(self.seed))

    def test_a_current_or_newer_github_pin_is_not_reported(self):
        for version in ("99.0.0", "100.0.0"):
            with self.subTest(version=version):
                self.seed_pin(version)
                self.assertNotIn("repo pins", self.call("status").stdout)

    def test_no_pin_in_a_legacy_cache_omits_the_repo_hint(self):
        # Suppress the worker so this test only exercises status with the legacy cache.
        with patch.object(kr, "CACHE", self.cache), patch.object(kr, "github_repo", return_value="example/owner"), \
                patch.object(kr.subprocess, "Popen") as spawn:
            with patch("sys.stdout", new_callable=io.StringIO) as output:
                self.assertEqual(kr.main(["status", "--repo", str(self.repo)]), 0)
            self.assertNotIn("repo pins", output.getvalue())
        self.assertEqual(spawn.call_args.args[0][-3:], ["refresh", "--repo", str(self.repo.resolve())])

    def test_refresh_reads_the_github_default_branch_and_keeps_other_cache_entries(self):
        self.seed["pins"] = {"example/other": {"version": "0.1.6", "checked": 1}}
        self.cache.write_text(json.dumps(self.seed))
        self.call("refresh")
        cache = json.loads(self.cache.read_text())
        self.assertEqual(cache["latest"], "0.1.8")
        self.assertEqual(cache["refused"], self.seed["refused"])
        self.assertEqual(cache["pins"]["example/other"], self.seed["pins"]["example/other"])
        pin = cache["pins"]["example/owner"]
        self.assertEqual(pin["version"], "0.1.7")
        self.assertGreaterEqual(pin["checked"], self.seed["checked"])
        self.assertEqual(self.gh_calls.read_text().splitlines()[:4],        # later calls may look up the age of the pinned commit
                         ["api", "repos/example/owner/contents/.brief-to-merge.yml", "--hostname", "github.com"])

    def pinned_commit(self, commit, times, *, tags="a\trefs/tags/v0.1.8", network=True, gh_date=None):
        """One refresh with the repository pinning 0.1.7 at `commit`; `times` maps commits this clone has to their time."""
        self.executable("git", f"""
times = {times!r}
if sys.argv[3:] == ["remote", "get-url", "origin"]:
    print("https://github.com/example/" + ("owner" if sys.argv[2] == {str(self.repo.resolve())!r} else "kit") + ".git")
elif sys.argv[3:] == ["ls-remote", "--tags", "origin"] and {network!r}:
    print({tags!r})
elif sys.argv[3] == "show" and sys.argv[-1].removesuffix("^{{commit}}") in times:
    print(times[sys.argv[-1].removesuffix("^{{commit}}")])
else:
    sys.exit(1)
""")
        config = 'kit: {{ version: "0.1.7", sha256: "s", commit: "{}", draft: false }}\n'.format(commit)
        content = json.dumps({"content": base64.b64encode(config.encode()).decode()})
        date = json.dumps({"commit": {"committer": {"date": gh_date}}})
        self.executable("gh", f"""
if sys.argv[2].startswith("repos/example/owner/contents/"):
    print({content!r})
elif sys.argv[2] == "repos/example/kit/commits/{commit}" and {gh_date!r}:
    print({date!r})
else:
    sys.exit(1)
""")
        run_kit_cli(SCRIPT, "refresh", "--repo", str(self.repo), env=self.env, timeout=30)
        return self.call("status").stdout

    def test_a_pin_that_is_not_a_release_is_judged_by_its_commit_not_its_label(self):
        pin, tag = "b" * 40, "a" * 40
        tags = f"{tag}\trefs/tags/v0.1.8"
        for name, times, extra, reported in (
            ("newer", {pin: 200, tag: 100}, {}, False),
            ("older", {pin: 50, tag: 100}, {}, True),
            ("same time", {pin: 100, tag: 100}, {}, True),
            ("unknown commit", {tag: 100}, {}, True),
            ("unknown release", {pin: 200}, {}, True),
            ("newer, read from GitHub", {tag: 100}, {"gh_date": "2026-12-24T03:11:43Z"}, False),
            ("older, read from GitHub", {tag: 4e9}, {"gh_date": "2026-12-24T03:11:43Z"}, True),
            ("bad date from GitHub", {tag: 100}, {"gh_date": "soon"}, True),
            ("newer, with a tag that is not a release", {pin: 200, tag: 100}, {"tags": f"{pin}\trefs/tags/checkpoint\n{tags}"}, False),
            ("an older release cut later", {pin: 200, tag: 100}, {"tags": f"{pin}\trefs/tags/v0.1.7\n{tags}"}, True),
        ):
            with self.subTest(name):
                times = {commit: int(value) for commit, value in times.items()}
                out = self.pinned_commit(pin, times, **{"tags": tags, **extra})
                self.assertEqual("repo pins 0.1.7" in out, reported, out)

    def test_a_pin_without_a_full_commit_is_judged_by_its_label(self):
        for commit in ("", "b" * 12, "--output=x"):
            with self.subTest(commit):
                self.assertIn("repo pins 0.1.7", self.pinned_commit(commit, {commit: 200, "a" * 40: 100}, tags="a" * 40 + "\trefs/tags/v0.1.8"))

    def test_the_verdict_survives_unreadable_tags_but_not_a_new_release_or_another_commit(self):
        pin, tag, other = "b" * 40, "a" * 40, "c" * 40
        times = {pin: 200, tag: 100, other: 300}
        tags = f"{tag}\trefs/tags/v0.1.8"
        self.assertNotIn("repo pins", self.pinned_commit(pin, times, tags=tags))
        self.assertNotIn("repo pins", self.pinned_commit(pin, times, network=False))
        self.assertIn("repo pins", self.pinned_commit(other, times, network=False))
        self.assertNotIn("repo pins", self.pinned_commit(pin, times, tags=tags))
        cache = json.loads(self.cache.read_text())
        cache["latest"] = "0.1.9"                                         # released since: this pin was never compared with it
        self.cache.write_text(json.dumps(cache))
        self.assertIn("b2m 0.1.9 available (repo pins 0.1.7", self.call("status").stdout)

    def test_failed_github_lookup_keeps_the_pin_and_its_age(self):
        self.seed_pin("0.1.6")
        self.fake_gh(exit_code=1)
        self.call("refresh")
        self.assertTrue(self.gh_calls.exists())
        self.assertEqual(json.loads(self.cache.read_text())["pins"], self.seed["pins"])

    def test_corrupt_base64_keeps_the_pin_and_its_age(self):
        self.seed_pin("0.1.6")
        content = "!" + base64.b64encode(CONFIG.encode()).decode()
        self.executable("gh", "print(" + repr(json.dumps({"content": content})) + ")")
        self.call("refresh")
        self.assertEqual(json.loads(self.cache.read_text())["pins"], self.seed["pins"])

    def test_invalid_github_payload_keeps_the_pin_and_its_age(self):
        responses = {
            "malformed JSON": "{",
            "JSON array": json.dumps([{"content": base64.b64encode(CONFIG.encode()).decode()}]),
            "non-string content": json.dumps({"content": ["unexpected"]}),
            "non-UTF-8 file": json.dumps({"content": base64.b64encode(b"\xff" + CONFIG.encode()).decode()}),
            "invalid version": json.dumps({
                "content": base64.b64encode(CONFIG.replace("0.1.4", "latest").encode()).decode(),
            }),
        }
        self.seed_pin("0.1.6")
        for case, response in responses.items():
            with self.subTest(case=case):
                self.executable("gh", f"print({response!r})")
                self.call("refresh")
                cache = json.loads(self.cache.read_text())
                self.assertEqual(cache["pins"], self.seed["pins"])
                self.assertEqual(cache["latest"], "0.1.8")

    def test_non_github_remote_does_not_call_gh_or_use_a_cached_pin(self):
        self.seed_pin("0.1.6")
        self.fake_git("https://github.com.example.invalid/example/owner.git")
        self.assertNotIn("repo pins", self.call("status").stdout)
        self.call("refresh")
        self.assertFalse(self.gh_calls.exists())

    def test_status_with_a_fresh_pin_calls_neither_gh_nor_network_git(self):
        self.seed_pin("0.1.7")
        self.assertIn("repo pins 0.1.7", self.call("status").stdout)
        self.assertFalse(self.gh_calls.exists())
        self.assertFalse(self.git_network.exists())

    def test_invalid_pin_timestamps_start_a_refresh_and_keep_the_status_hint(self):
        mark = self.cache.with_name("refresh-example%owner.started")
        for checked in (10**400, float("inf"), float("-inf"), float("nan"), "123", True, None, []):
            with self.subTest(checked=checked):
                self.seed_pin("0.1.7")
                self.seed["pins"]["example/owner"]["checked"] = checked
                self.cache.write_text(json.dumps(self.seed))
                p = self.call("status")
                self.assertIn("repo pins 0.1.7", p.stdout)
                self.assertEqual(p.stderr, "")
                self.assertTrue(mark.exists())
                mark.unlink()

    def test_stale_pins_start_a_refresh_per_repo_with_the_resolved_root(self):
        self.seed_pin("0.1.7")
        self.seed["pins"]["example/owner"]["checked"] -= 120
        self.cache.write_text(json.dumps(self.seed))
        child = self.repo / "child"
        child.mkdir()
        args = ["status", "--repo", str(child), "--max-age", "1"]
        with patch.object(kr, "CACHE", self.cache), patch.object(kr, "clone_branch", return_value="main"), \
                patch.object(kr, "github_repo", return_value="example/owner") as repo, \
                patch.object(kr.subprocess, "Popen") as spawn, patch("sys.stdout"):
            kr.main(args)
            kr.main(args)
            self.assertEqual(spawn.call_count, 1)
            repo.return_value = "example/other"
            kr.main(args)
            self.assertEqual(spawn.call_count, 2)
        for call in spawn.call_args_list:
            self.assertEqual(call.args[0][-3:], ["refresh", "--repo", str(self.repo.resolve())])
            self.assertTrue(call.kwargs["creationflags" if os.name == "nt" else "start_new_session"])   # it outlives the status line


class BumpResume(unittest.TestCase):
    """bump_one against a fake GitHub: a run that stopped half way is finished only when the branch holds nothing else."""

    def run_bump(self, *, branch=None, prs=(), compare=None, on_branch=None, at_base=None):
        if compare is not None:
            compare = {"merge_base_commit": {"sha": "mb"}, **compare}
        import base64
        enc = lambda t: base64.b64encode(t.encode()).decode()
        calls = []

        def gh(*args, body=None):
            path = next(a for a in args if a.startswith("repos/"))
            method = args[args.index("-X") + 1] if "-X" in args else "GET"
            calls.append((method, path))
            if method == "GET" and path == "repos/o/r":
                return {"default_branch": "main"}
            if method == "GET" and path == f"repos/o/r/contents/{kr.CONFIG}?ref=main":
                return {"content": enc(CONFIG), "sha": "s1"}
            if method == "GET" and path.endswith("/git/ref/heads/b2m-kit-0.1.7"):
                if branch is None:
                    raise RuntimeError("HTTP 404: Not Found")
                return {"object": {"sha": branch}}
            if method == "GET" and path.endswith("/git/ref/heads/main"):
                return {"object": {"sha": "m1"}}
            if method == "GET" and "/pulls?" in path:
                return [{"base": {"ref": b}, "html_url": f"u-{b}"} for b in prs]
            if method == "GET" and "/compare/" in path:
                return compare
            if method == "GET" and path.endswith("?ref=mb"):
                return {"content": enc(at_base if at_base is not None else CONFIG)}
            if method == "GET" and path.endswith("?ref=b2m-kit-0.1.7"):
                return {"content": enc(on_branch if on_branch is not None else CONFIG), "sha": "s2"}
            if method == "POST" and path.endswith("/pulls"):
                return {"html_url": "u-new"}
            return {}
        kr.gh, old = gh, kr.gh
        try:
            return kr.bump_one("o/r", "0.1.7", "c" * 64, "d" * 40, False), calls
        finally:
            kr.gh = old

    def test_a_fresh_run_creates_the_branch_writes_and_opens(self):
        out, calls = self.run_bump()
        self.assertEqual(out, "o/r: opened u-new")
        self.assertEqual([m for m, _ in calls if m != "GET"], ["POST", "PUT", "POST"])

    def test_an_open_pr_on_the_default_branch_is_reused_one_on_another_base_is_not(self):
        new = kr.replace_kit(CONFIG, "0.1.7", "c" * 64, "d" * 40)
        out, _ = self.run_bump(branch="m1", prs=("main",), compare={"behind_by": 0, "files": [{"filename": kr.CONFIG}]},
                               on_branch=new)
        self.assertEqual(out, "o/r: already open u-main")
        with self.assertRaises(ValueError):                               # an open PR whose branch holds more is not "done"
            self.run_bump(branch="m1", prs=("main",), compare={"behind_by": 0, "files": [{"filename": "README.md"}]})
        out, calls = self.run_bump(branch="m1", prs=("develop",), compare={"behind_by": 0, "files": []})
        self.assertEqual(out, "o/r: opened u-new")
        self.assertEqual([m for m, _ in calls if m != "GET"], ["PUT", "POST"])   # the branch was there, its config was not written

    def test_a_branch_already_holding_the_change_only_gets_its_pr(self):
        new = kr.replace_kit(CONFIG, "0.1.7", "c" * 64, "d" * 40)
        out, calls = self.run_bump(branch="x", compare={"behind_by": 0, "files": [{"filename": kr.CONFIG}]}, on_branch=new)
        self.assertEqual(out, "o/r: opened u-new")
        self.assertEqual([m for m, _ in calls if m != "GET"], ["POST"])

    def test_the_default_branch_moving_on_does_not_block_a_rerun(self):
        new = kr.replace_kit(CONFIG, "0.1.7", "c" * 64, "d" * 40)
        out, _ = self.run_bump(branch="x", prs=("main",), compare={"behind_by": 3, "files": [{"filename": kr.CONFIG}]},
                               on_branch=new)
        self.assertEqual(out, "o/r: already open u-main")
        out, calls = self.run_bump(branch="x", compare={"behind_by": 3, "files": []})
        self.assertEqual(out, "o/r: opened u-new")
        self.assertEqual([m for m, _ in calls if m != "GET"], ["PUT", "POST"])

    def test_another_line_changed_on_the_default_branch_does_not_block_a_rerun(self):
        started = CONFIG.replace("output_language: vi", "output_language: en")       # main changed this line since
        out, _ = self.run_bump(branch="x", prs=("main",), compare={"behind_by": 1, "files": [{"filename": kr.CONFIG}]},
                               on_branch=kr.replace_kit(started, "0.1.7", "c" * 64, "d" * 40), at_base=started)
        self.assertEqual(out, "o/r: already open u-main")

    def test_a_branch_with_anything_else_is_left_alone(self):
        new = kr.replace_kit(CONFIG, "0.1.7", "c" * 64, "d" * 40)
        for compare, on_branch in (({"behind_by": 0, "files": [{"filename": kr.CONFIG}, {"filename": "README.md"}]}, new),
                                   ({"behind_by": 0, "files": [{"filename": kr.CONFIG}]}, CONFIG),
                                   ({"behind_by": 0, "files": [{"filename": "README.md"}]}, None)):
            with self.subTest(compare=compare):
                with self.assertRaises(ValueError):
                    self.run_bump(branch="x", compare=compare, on_branch=on_branch)


class Release(unittest.TestCase):
    def test_bad_tag_is_refused(self):
        for tag in ("0.1.7", "v0.1", "v0.1.7-rc1", "main"):
            with self.subTest(tag=tag):
                with self.assertRaises(ValueError):
                    kr.release(tag)

    @unittest.skipUnless(subprocess.run(["git", "-C", str(kr.CLONE), "rev-parse", "-q", "--verify", "refs/tags/v0.1.7"],
                                        capture_output=True).returncode == 0, "tag v0.1.7 not in this clone")
    def test_release_values_match_kit_hash_of_the_tag(self):
        self.assertEqual(kr.release("v0.1.7"), ("0.1.7", "8614ff1ee9ec027f80a487c108ca2695bd915eb0231830772368c10ed697fa3b",
                                                "0123456789abcdef0123456789abcdef01234567"))


if __name__ == "__main__":
    unittest.main()


class Update(unittest.TestCase):
    """status and update in an install: a clone of the package checked out at a release tag (origin is a local repository)."""

    def setUp(self):
        self.tmp = Path(self.enterContext(tempfile.TemporaryDirectory()))
        run = lambda *a, cwd=None: subprocess.run(["git", *a], cwd=cwd, check=True, capture_output=True)
        self.git = run
        self.origin = self.tmp / "origin"
        self.origin.mkdir()
        run("init", "-q", "-b", "main", cwd=self.origin)
        for k, v in (("user.email", "t@example.invalid"), ("user.name", "t")):
            run("config", k, v, cwd=self.origin)
        skill = self.origin / "skills" / "brief-to-merge"
        (skill / "scripts").mkdir(parents=True)
        for source in (SCRIPT, SCRIPT.with_name("b2m_common.py")):                # the script under test, in both releases
            (skill / "scripts" / source.name).write_bytes(source.read_bytes())
        for version in ("0.1.6", "0.1.7"):
            (skill / "VERSION").write_text(version + "\n")
            run("add", "-A", cwd=self.origin)
            run("commit", "-q", "-m", version, cwd=self.origin)
            run("tag", "-a", f"v{version}", "-m", version, cwd=self.origin)
        self.clone = self.tmp / "install"
        run("clone", "-q", str(self.origin), str(self.clone))
        run("checkout", "-q", "v0.1.6", cwd=self.clone)
        self.script = self.clone / "skills" / "brief-to-merge" / "scripts" / "kit-release.py"
        self.cache = self.tmp / "cache"
        self.env = {**os.environ, "XDG_CACHE_HOME": str(self.cache)}

    def call(self, command, *args):
        return run_kit_cli(self.script, command, *args, env=self.env, cwd=self.tmp, timeout=60)

    def test_status_names_the_update_command_and_update_moves_to_the_newest_tag(self):
        (self.cache / "brief-to-merge").mkdir(parents=True)
        (self.cache / "brief-to-merge" / "latest.json").write_text(json.dumps({"checked": time.time(), "latest": "0.1.7"}))
        p = self.call("status")
        self.assertEqual(p.stdout.strip(), "b2m 0.1.7 available (machine 0.1.6) · /b2m update to get the new version")
        p = self.call("update")
        self.assertEqual((p.returncode, p.stdout.strip()), (0, "b2m 0.1.6 -> 0.1.7"), p.stderr)
        self.assertEqual((self.clone / "skills" / "brief-to-merge" / "VERSION").read_text().strip(), "0.1.7")
        self.assertEqual(self.call("status").stdout, "")
        self.assertEqual(self.call("update").stdout.strip(), "b2m 0.1.7: already the newest release")

    def test_a_local_tag_or_a_branch_named_like_a_tag_cannot_fool_update(self):
        self.git("tag", "v99.0.0", "HEAD", cwd=self.clone)                # only on this machine: origin decides the newest
        self.git("branch", "v0.1.7", "HEAD", cwd=self.clone)             # a branch shadowing the tag name
        p = self.call("update")
        self.assertEqual((p.returncode, p.stdout.strip()), (0, "b2m 0.1.6 -> 0.1.7"), p.stderr)
        self.assertEqual((self.clone / "skills" / "brief-to-merge" / "VERSION").read_text().strip(), "0.1.7")
        head = subprocess.run(["git", "-C", str(self.clone), "branch", "--show-current"], capture_output=True, text=True).stdout
        self.assertEqual(head.strip(), "")                                 # detached, as an install is

    def test_a_tag_whose_version_does_not_match_is_refused_before_checkout(self):
        self.git("tag", "-a", "v9.0.0", "v0.1.6", "-m", "wrong", cwd=self.origin)   # names 9.0.0, carries 0.1.6
        self.git("checkout", "-q", "v0.1.7", cwd=self.clone)
        p = self.call("update")
        self.assertEqual(p.returncode, 2)
        self.assertIn("carries VERSION", p.stderr)
        self.assertEqual((self.clone / "skills" / "brief-to-merge" / "VERSION").read_text().strip(), "0.1.7")
        self.assertEqual(self.call("status").stdout, "")                  # the refused tag is no longer offered
        self.assertEqual(self.call("refresh").returncode, 0)
        self.assertEqual(self.call("status").stdout, "")                  # not even after a refresh

    def test_a_tag_without_version_is_refused_and_the_valid_release_still_reached(self):
        self.git("checkout", "-q", "--orphan", "empty", cwd=self.origin)
        self.git("rm", "-rq", "--cached", ".", cwd=self.origin)
        self.git("commit", "-q", "--allow-empty", "-m", "nothing", cwd=self.origin)
        self.git("tag", "-a", "v9.0.0", "-m", "no VERSION", cwd=self.origin)
        self.git("checkout", "-q", "-f", "main", cwd=self.origin)
        p = self.call("update")
        self.assertEqual(p.returncode, 2)
        self.assertIn("carries VERSION None", p.stderr)
        p = self.call("update")                                           # the refused tag is skipped: 0.1.7 is reached
        self.assertEqual((p.returncode, p.stdout.strip()), (0, "b2m 0.1.6 -> 0.1.7"), p.stderr)

    def test_a_tag_fixed_on_origin_after_a_refusal_is_reached(self):
        self.git("tag", "-a", "v0.1.8", "v0.1.6", "-m", "wrong", cwd=self.origin)    # names 0.1.8, carries 0.1.6
        self.git("checkout", "-q", "v0.1.7", cwd=self.clone)
        self.assertEqual(self.call("update").returncode, 2)
        (self.origin / "skills" / "brief-to-merge" / "VERSION").write_text("0.1.8\n")
        self.git("commit", "-qam", "0.1.8", cwd=self.origin)
        self.git("tag", "-fa", "v0.1.8", "-m", "fixed", cwd=self.origin)             # the maintainer moves the tag
        p = self.call("update")
        self.assertEqual((p.returncode, p.stdout.strip()), (0, "b2m 0.1.7 -> 0.1.8"), p.stderr)

    def test_an_ignored_file_is_never_overwritten(self):
        (self.clone / ".git" / "info" / "exclude").write_text("notes.md\n")
        (self.clone / "notes.md").write_text("mine\n")
        (self.origin / "notes.md").write_text("theirs\n")
        (self.origin / "skills" / "brief-to-merge" / "VERSION").write_text("0.1.8\n")
        self.git("add", "-A", cwd=self.origin)
        self.git("commit", "-q", "-m", "0.1.8", cwd=self.origin)
        self.git("tag", "-a", "v0.1.8", "-m", "0.1.8", cwd=self.origin)
        p = self.call("update")
        self.assertEqual(p.returncode, 2, p.stdout)
        self.assertEqual((self.clone / "notes.md").read_text(), "mine\n")

    def test_both_hints_when_the_machine_and_the_repo_are_behind(self):
        repo = self.tmp / "project"
        self.git("init", "-q", str(repo))
        self.git("remote", "add", "origin", "https://github.com/example/owner.git", cwd=repo)
        (repo / ".brief-to-merge.yml").write_text(CONFIG)                 # output_language: vi — the line stays English
        (self.cache / "brief-to-merge").mkdir(parents=True)
        checked = time.time()
        (self.cache / "brief-to-merge" / "latest.json").write_text(json.dumps({
            "checked": checked, "latest": "0.1.7", "pins": {"example/owner": {"version": "0.1.4", "checked": checked}}
        }))
        out = self.call("status", "--repo", str(repo)).stdout.strip()
        self.assertEqual(out, "b2m 0.1.7 available (repo pins 0.1.4, machine 0.1.6) · /b2m update to get the new version · merge its kit PR")

    def test_update_refuses_a_branch_or_local_changes(self):
        self.git("config", "status.showUntrackedFiles", "no", cwd=self.clone)   # a setting must not hide a new file
        for change in ("edit", "new file"):
            with self.subTest(change):
                target = self.clone / "skills" / "brief-to-merge" / ("VERSION" if change == "edit" else "local-note.md")
                target.write_text("edited\n")
                p = self.call("update")
                self.assertEqual(p.returncode, 2)
                self.assertIn("local changes", p.stderr)
                self.assertIn(f"(skills/brief-to-merge/{target.name}", p.stderr)          # the whole path of the file to look at
                self.git("checkout", "-q", "--", ".", cwd=self.clone)
                (self.clone / "skills" / "brief-to-merge" / "local-note.md").unlink(missing_ok=True)

    def test_a_wrong_tag_in_a_development_clone_does_not_hide_a_newer_release(self):
        self.git("checkout", "-q", "main", cwd=self.clone)
        self.git("tag", "v9.9.9", "v0.1.6^{}", cwd=self.origin)           # its commit carries 0.1.6
        p = self.call("update")
        self.assertEqual(p.returncode, 0)
        self.assertIn("already contains the newest release 0.1.7", p.stdout)
        (self.origin / "skills" / "brief-to-merge" / "VERSION").write_text("0.1.8\n")
        self.git("commit", "-q", "-am", "0.1.8", cwd=self.origin)
        self.git("tag", "v0.1.8", cwd=self.origin)
        p = self.call("update")
        self.assertEqual((p.returncode, p.stdout), (2, ""))
        self.assertIn("does not contain the newest release 0.1.8", p.stderr)

    def test_update_reads_and_moves_its_own_clone_whatever_git_dir_says(self):
        other = self.tmp / "other"
        self.git("clone", "-q", str(self.origin), str(other))             # on main at 0.1.7, the newest release
        head = lambda repo: subprocess.run(["git", "rev-parse", "HEAD"], cwd=repo, capture_output=True, text=True).stdout
        newest, old = head(other), head(self.clone)
        self.env.update(GIT_DIR=str(other / ".git"), GIT_WORK_TREE=str(other), GIT_INDEX_FILE=str(other / ".git" / "index"))
        self.git("checkout", "-q", "-b", "work", cwd=self.clone)          # still at 0.1.6
        p = self.call("update")
        self.assertEqual((p.returncode, p.stdout), (2, ""))
        self.assertIn("does not contain the newest release 0.1.7", p.stderr)
        self.git("checkout", "-q", "v0.1.6", cwd=self.clone)
        self.git("checkout", "-q", "v0.1.6", cwd=other)
        self.assertEqual(self.call("update").stdout.strip(), "b2m 0.1.6 -> 0.1.7")
        self.assertEqual((head(self.clone), head(other)), (newest, old))  # this install moved, the other clone did not

    def test_update_downloads_nothing_into_a_partial_development_clone(self):
        self.git("config", "uploadpack.allowFilter", "true", cwd=self.origin)
        self.git("config", "uploadpack.allowAnySHA1InWant", "true", cwd=self.origin)
        self.clone = self.tmp / "partial"
        self.git("clone", "-q", "--filter=blob:none", self.origin.as_uri(), str(self.clone))
        self.script = self.clone / "skills" / "brief-to-merge" / "scripts" / "kit-release.py"
        objects = lambda: sorted(str(p) for p in (self.clone / ".git" / "objects").rglob("*") if p.is_file())
        before = objects()
        self.assertEqual(self.call("update").returncode, 0)               # VERSION of the checked-out release is here
        self.git("tag", "v0.1.9", "v0.1.6^{}", cwd=self.origin)
        self.assertEqual(self.call("update").returncode, 2)               # the commit is here, its VERSION is not
        (self.origin / "skills" / "brief-to-merge" / "VERSION").write_text("0.2.0\n")
        self.git("commit", "-q", "-am", "0.2.0", cwd=self.origin)
        self.git("tag", "v0.2.0", cwd=self.origin)
        self.assertEqual(self.call("update").returncode, 2)               # the commit itself is not here
        self.assertEqual(objects(), before)

    def test_update_never_moves_a_development_clone_and_says_where_it_stands(self):
        spaced = self.tmp / "dev clone"
        self.clone.rename(spaced)
        self.clone, self.script = spaced, spaced / "skills" / "brief-to-merge" / "scripts" / "kit-release.py"
        self.git("checkout", "-q", "main", cwd=self.clone)
        out = lambda *a: subprocess.run(["git", *a], cwd=self.clone, capture_output=True, text=True, check=True).stdout
        state = lambda: (out("rev-parse", "HEAD"), out("for-each-ref"), out("status", "--porcelain"), self.cache.exists())
        before = state()
        p = self.call("update")                                           # main carries 0.1.7, the newest release
        self.assertEqual((p.returncode, p.stderr), (0, ""))
        self.assertIn("b2m 0.1.7: nothing to update, it already contains the newest release 0.1.7", p.stdout)
        (self.origin / "skills" / "brief-to-merge" / "VERSION").write_text("0.1.8\n")
        self.git("commit", "-q", "-am", "0.1.8", cwd=self.origin)
        self.git("tag", "-a", "v0.1.8", "-m", "0.1.8", cwd=self.origin)
        p = self.call("update")
        self.assertEqual((p.returncode, p.stdout), (2, ""))
        self.assertIn("on branch main", p.stderr)
        self.assertIn("it carries VERSION 0.1.7 and does not contain the newest release 0.1.8", p.stderr)
        self.assertIn("/dev clone' pull --ff-only", p.stderr)             # quoted: it can be pasted as it is
        self.assertEqual(state(), before)
        # a branch that raised VERSION before the tag was cut has the number, not the release
        self.git("checkout", "-q", "-b", "work", cwd=self.clone)
        version = self.clone / "skills" / "brief-to-merge" / "VERSION"
        version.write_text("0.1.8\n")
        p = self.call("update")
        self.assertEqual((p.returncode, p.stdout), (2, ""))
        self.assertIn("does not contain the newest release 0.1.8", p.stderr)
        version.write_text("0.1.7\n")
        self.assertNotIn("pull", p.stderr)                                # a side branch does not get the release by pulling
        self.git("remote", "set-url", "origin", str(self.tmp / "gone"), cwd=self.clone)
        p = self.call("update")
        self.assertEqual(p.returncode, 2)
        self.assertIn("the newest release could not be read", p.stderr)
        self.assertEqual((out("rev-parse", "HEAD"), out("status", "--porcelain"), self.cache.exists()), (before[0], *before[2:]))
        self.assertEqual(self.call("status").stdout, "")                  # a development clone is never reported as behind
