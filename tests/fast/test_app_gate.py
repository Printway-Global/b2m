"""Wave 1 app-gate checks, with a read-only fake gh and no checkout."""
import base64
import hashlib
from inspect import getattr_static
import importlib.util
import json
import os
import shlex
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "skills/brief-to-merge/scripts/app-gate.py"
SPEC = importlib.util.spec_from_file_location("app_gate", SCRIPT)
GATE = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(GATE)

HEAD, BASE, EVIDENCE, PR_TREE = (char * 40 for char in "abcd")
BASE_TREES = tuple(f"{index:040x}" for index in range(10, 15))
REPO = "repos/acme/app"
PULL = f"{REPO}/pulls/7"
REF = f"{REPO}/git/ref/heads/app-check-evidence"
CONFIG_PATH = ".app-check.yml"
FEATURE_MAP = "docs/FEATURE_MAP.md"
FLOWS_DIR = "apps/web/e2e/flows"
FLOW_PATH = f"{FLOWS_DIR}/flows.yaml"
LOGIN = "apps/web/src/app/auth/pages/LoginPage.tsx"
CARDS = "apps/web/src/features/cards/pages/Cards.tsx"
DETAIL = "apps/web/src/features/cards/pages/CardDetail.tsx"
SHARED = "apps/web/src/i18n/vi.ts"
AUTH = "apps/web/src/features/auth/"
HEADER = "| Screen path | Code folder |\n| --- | --- |"
MAP = f"""{HEADER}
| `/login` | `{LOGIN}`<br>`{AUTH}`<br>`apps/api/src/modules/auth/` |
| `/cards` | `{CARDS}`<br/>`{AUTH}` |
| `/cards/:cardId` | `{DETAIL}`<br />`{AUTH}` |
"""
CONFIG = f"""version: 1
enforce: block
feature_map: "{FEATURE_MAP}"
flows_dir: "{FLOWS_DIR}"
ui_paths: ["apps/web/src/**"]
exclude: ["**/*.test.tsx"]
"""
BASE_FLOWS = """flows:
  - id: login
    route: /login
  - id: cards
    route: /cards
  - id: misc
"""
ROUTES = {"login": "/login", "cards": "/cards", "detail": "/cards/:cardId"}
FAKE_GH = """
import json
from pathlib import Path
import sys

root = Path(__file__).parent
args = sys.argv[1:]
with (root / "gh.log").open("a") as log:
    log.write(json.dumps(args) + "\\n")
routes = json.loads((root / "routes.json").read_text())
code, stdout, stderr = routes.get(args[-1], [1, "", "gh: Not Found (HTTP 404)"])
sys.stdout.write(stdout)
sys.stderr.write(stderr)
sys.exit(code)
"""


def flow(flow_id, status="passed", route=None):
    return {"id": flow_id, "status": status, "route": route or ROUTES.get(flow_id)}


def report(*flows, stamp="2026-12-22T00:00:00.000Z", **overrides):
    return {"tool": "app-check", "schemaVersion": 2, "sha": HEAD, "treeClean": True,
            "startedAt": stamp, "flows": list(flows), **overrides}


def content_endpoint(path, sha=BASE):
    return f"{REPO}/contents/{path}?ref={sha}"


def tree_endpoint(sha, recursive=False):
    return f"{REPO}/git/trees/{sha}" + ("?recursive=1" if recursive else "")


def tree_entry(path, kind, sha):
    return {"path": path, "type": kind, "sha": sha}


def world(*, files=(LOGIN,), base=None, head=None, reports=None):
    base = {CONFIG_PATH: CONFIG, FEATURE_MAP: MAP, FLOW_PATH: BASE_FLOWS} if base is None else base
    routes = {}

    def json_route(endpoint, data):
        routes[endpoint] = (0, json.dumps(data), "")

    json_route(PULL, {"head": {"sha": HEAD}, "base": {"ref": "main", "sha": "e" * 40}})
    json_route(f"{REPO}/commits/main", {"sha": BASE})
    for sha, content in ((BASE, base), (HEAD, head or {})):
        for path, source in content.items():
            routes[content_endpoint(path, sha)] = (0, source, "")
    json_route(f"{REPO}/git/commits/{BASE}", {"tree": {"sha": BASE_TREES[0]}})
    for name, parent, child in zip(FLOWS_DIR.split("/"), BASE_TREES, BASE_TREES[1:]):
        entries = [tree_entry(name, "tree", child)] if FLOW_PATH in base else []
        json_route(tree_endpoint(parent), {"truncated": False, "tree": entries})
    json_route(tree_endpoint(BASE_TREES[-1]), {
        "truncated": False, "tree": [tree_entry("flows.yaml", "blob", "f" * 40) | {"mode": "100644"}],
    })

    if FLOW_PATH in base:
        encoded = base64.b64encode(base[FLOW_PATH].encode()).decode()
        json_route(f"{REPO}/git/blobs/{'f' * 40}", {"encoding": "base64", "content": encoded})

    entries = [{"filename": item, "status": "modified"} if isinstance(item, str) else item for item in files]
    for offset in range(0, len(entries) + 1, 100):
        json_route(f"{PULL}/files?per_page=100&page={offset // 100 + 1}", entries[offset:offset + 100])

    if reports is not None:
        json_route(REF, {"object": {"sha": EVIDENCE}})
        json_route(tree_endpoint(EVIDENCE), {"truncated": False, "tree": [tree_entry("pr-7", "tree", PR_TREE)]})
        entries = []
        for index, (run, data) in enumerate(reports.items(), 1):
            sha = f"{index:040x}"
            entries.append(tree_entry(f"{run}/report.json", "blob", sha))
            raw = data if isinstance(data, str) else json.dumps(data)
            encoded = base64.encodebytes(raw.encode()).decode()
            json_route(f"{REPO}/git/blobs/{sha}", {"encoding": "base64", "content": encoded})
        json_route(tree_endpoint(PR_TREE, recursive=True), {"truncated": False, "tree": entries})
    return routes


OUTPUT_KEYS = {
    "tool", "schema", "repo", "pr", "head", "base", "verdict", "enforce",
    "would_block", "exit_code", "ui_files", "screens", "unmapped_files",
    "unmapped", "failed_flows", "reports", "notes", "reasons", "signed",
}


class AppGateTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.log = self.root / "gh.log"
        self.fake = self.root / "gh"
        self.fake.write_text(f"#!{sys.executable}\n" + FAKE_GH)
        self.fake.chmod(0o755)

    def invoke(self, routes, verdict, code, *extra, json_output=True, args=None):
        (self.root / "routes.json").write_text(json.dumps(routes))
        self.log.write_text("")
        if args is None:
            args = ["check", "--repo", "acme/app", "--pr", "7", "--head", HEAD]
        proc = subprocess.run(
            [sys.executable, str(SCRIPT), *args, *(["--json"] if json_output else []), *extra],
            cwd=self.root, env={**os.environ, "APP_CHECK_GH": str(self.fake)},
            capture_output=True, text=True, timeout=30,
        )
        self.calls = [json.loads(line) for line in self.log.read_text().splitlines()]
        self.assert_read_only(self.calls)
        self.assertEqual(proc.returncode, code, (proc.stdout, proc.stderr))
        self.assertIn(f"app-gate: {verdict}", proc.stderr if json_output else proc.stdout)
        self.human = proc.stderr if json_output else proc.stdout
        if not json_output:
            return None
        self.assertEqual(len(proc.stdout.splitlines()), 1)
        data = json.loads(proc.stdout)
        self.assertEqual(set(data), OUTPUT_KEYS)
        self.assertEqual((data["tool"], data["schema"]), ("app-gate", 1))
        self.assertEqual((data["verdict"], data["exit_code"]), (verdict, code))
        self.assertEqual(data["would_block"], verdict in ("block", "error"))
        self.assertEqual(set(data["base"]), {"ref", "sha"})
        self.assertEqual(set(data["reports"]), {"used", "ignored"})
        return data

    def assert_read_only(self, calls):
        # Exact argv shapes prevent write flags, including attached forms.
        for call in calls:
            self.assertEqual(call[0], "api")
            self.assertTrue(call[-1].startswith(f"{REPO}/"), call)
            self.assertIn(call[1:-1], [[], ["-H", "Accept: application/vnd.github.raw+json"]])

    def test_g01_no_ui(self):
        data = self.invoke(world(files=("apps/api/x.ts", "docs/a.md")), "skip", 0)
        self.assertIn("no UI file", data["reasons"][0])
        self.assertNotIn(REF, [call[-1] for call in self.calls])

    def test_g02_no_config_at_base(self):
        data = self.invoke(world(base={}), "skip", 0)
        self.assertEqual(data["reasons"], ["no .app-check.yml at base"])
        self.assertIsNone(data["enforce"])
        self.assertEqual(self.calls[-1][-1], content_endpoint(CONFIG_PATH))

    def test_g03_screen_passes(self):
        data = self.invoke(world(reports={"run1": report(flow("login"))}), "pass", 0)
        self.assertEqual(data["screens"], [{
            "route": "/login", "status": "pass", "files": [LOGIN],
            "flows": [{"id": "login", "status": "passed", "run": "run1",
                       "started_at": "2026-12-22T00:00:00.000Z"}],
        }])
        self.assertEqual(data["base"], {"ref": "main", "sha": BASE})
        self.assertIsNone(data["unmapped"])
        self.assertNotIn(content_endpoint(FLOWS_DIR), [call[-1] for call in self.calls])
        self.assertNotIn(f"{REPO}/git/commits/{BASE}", [call[-1] for call in self.calls])

    def test_g04_screen_missing(self):
        data = self.invoke(world(files=(DETAIL,), reports={"run1": report(flow("login"))}), "block", 1)
        self.assertEqual(data["screens"][0]["status"], "missing")
        self.assertIn("/cards/:cardId", self.human)

    def test_g05_wrong_sha(self):
        data = self.invoke(world(reports={"run1": report(flow("login"), sha=BASE)}), "block", 1)
        self.assertEqual(data["reports"]["ignored"], [{"run": "run1", "reason": "sha_mismatch"}])

    def test_g06_dirty_tree(self):
        data = self.invoke(world(reports={"run1": report(flow("login"), treeClean=False)}), "block", 1)
        self.assertEqual(data["reports"]["ignored"], [{"run": "run1", "reason": "dirty_tree"}])

    def test_g07_old_schema(self):
        old = report(flow("login"), sha=HEAD[:7])
        del old["schemaVersion"]
        data = self.invoke(world(reports={"run1": old}), "block", 1)
        self.assertEqual(data["reports"]["ignored"], [{"run": "run1", "reason": "old_schema"}])

    def test_c24_runner_report_schema(self):
        for version, verdict, code in ((3, "pass", 0), (4, "block", 1)):
            with self.subTest(version=version):
                routes = world(reports={"runner": {**report(flow("login")), "schemaVersion": version}})
                data = self.invoke(routes, verdict, code)
                if version == 4:
                    self.assertEqual(data["reports"]["ignored"], [{"run": "runner", "reason": "old_schema"}])

    def test_g08_failed_flow(self):
        data = self.invoke(world(reports={"run1": report(flow("login", "failed"))}), "block", 1)
        self.assertEqual(data["screens"][0]["status"], "fail")
        self.assertEqual(data["failed_flows"], [{"id": "login", "route": "/login", "run": "run1"}])
        data = self.invoke(world(reports={"run1": report(flow("login"), flow("misc", "failed"))}), "block", 1)
        self.assertEqual(data["screens"][0]["status"], "pass")
        self.assertEqual(data["failed_flows"][0]["id"], "misc")

    def test_g09_latest_per_flow(self):
        for early, late, verdict, code in (("failed", "passed", "pass", 0), ("passed", "failed", "block", 1)):
            with self.subTest(late=late):
                data = self.invoke(world(files=(LOGIN, CARDS), reports={
                    "run1": report(flow("login", early), flow("cards")),
                    "run2": report(flow("login", late), stamp="2026-12-22T00:00:01.000Z"),
                }), verdict, code)
                self.assertEqual([screen["flows"][0]["run"] for screen in data["screens"]], ["run1", "run2"])

    def test_g10_run_breaks_ties(self):
        data = self.invoke(world(reports={
            "runB": report(flow("login")), "runA": report(flow("login", "failed")),
        }), "pass", 0)
        self.assertEqual(data["screens"][0]["flows"][0]["run"], "runB")
        self.assertEqual([item["run"] for item in data["reports"]["used"]], ["runA", "runB"])

    def test_g11_latest_skipped_is_missing(self):
        data = self.invoke(world(reports={"run1": report(flow("login")),
                                          "run2": report(flow("login", "skipped"))}), "block", 1)
        self.assertEqual(data["screens"][0]["status"], "missing")
        self.assertEqual(data["screens"][0]["flows"][0]["status"], "skipped")

    def test_g12_warn_preserves_block_verdict(self):
        data = self.invoke(world(files=(DETAIL,), base={
            CONFIG_PATH: CONFIG.replace("block", "warn"), FEATURE_MAP: MAP,
        }), "block", 0)
        self.assertEqual(data["enforce"], "warn")
        self.assertIn("missing", self.human)

    def test_g13_head_cannot_remove_mapping(self):
        head = "\n".join(line for line in MAP.splitlines() if "`/cards`" not in line)
        data = self.invoke(world(files=(CARDS, FEATURE_MAP), head={FEATURE_MAP: head}), "block", 1)
        self.assertEqual(data["screens"][0]["route"], "/cards")

    def test_g14_head_can_add_mapping(self):
        path = "apps/web/src/features/new/page.tsx"
        head = f"{MAP}| `/new` | `{path}` |\n"
        for with_flow, verdict, code in ((True, "pass", 0), (False, "block", 1)):
            with self.subTest(with_flow=with_flow):
                data = self.invoke(world(files=(path, FEATURE_MAP), head={FEATURE_MAP: head},
                                         reports={"run1": report(*([flow("new", route="/new")] if with_flow else []))}),
                                   verdict, code)
                self.assertEqual(data["screens"][0]["route"], "/new")
                self.assertFalse(data["unmapped_files"])

    def test_g15_config_is_pinned_to_base(self):
        data = self.invoke(world(files=(LOGIN, CONFIG_PATH), head={
            CONFIG_PATH: CONFIG.replace("block", "warn").split("ui_paths:")[0],
        }), "block", 1)
        self.assertEqual(data["enforce"], "block")
        self.assertIn("applied the base version", self.human)
        self.assertEqual([call[-1] for call in self.calls if CONFIG_PATH in call[-1]],
                         [content_endpoint(CONFIG_PATH)])

    def test_g16_unmapped_all(self):
        for misc, verdict, code, status in (
            (None, "block", 1, "missing"), ("skipped", "block", 1, "missing"),
            ("failed", "block", 1, "fail"), ("passed", "pass", 0, "pass"),
        ):
            with self.subTest(misc=misc):
                evidence = [flow("login"), flow("cards")] + ([flow("misc", misc)] if misc else [])
                data = self.invoke(world(files=(SHARED,), reports={"run1": report(*evidence)}), verdict, code)
                self.assertEqual(data["unmapped_files"], [SHARED])
                self.assertEqual(data["unmapped"]["required_flows"], ["cards", "login", "misc"])
                self.assertEqual(data["unmapped"]["status"], status)

    def test_g17_unmapped_any(self):
        base = {CONFIG_PATH: CONFIG + "unmapped: any\n", FEATURE_MAP: MAP, FLOW_PATH: BASE_FLOWS}
        for evidence, verdict, code in (([flow("misc")], "pass", 0), ([], "block", 1)):
            with self.subTest(verdict=verdict):
                data = self.invoke(world(files=(SHARED,), base=base, reports={"run1": report(*evidence)}),
                                   verdict, code)
                self.assertEqual(data["unmapped"]["rule"], "any")
                self.assertNotIn(content_endpoint(FLOWS_DIR), [call[-1] for call in self.calls])
                self.assertNotIn(f"{REPO}/git/commits/{BASE}", [call[-1] for call in self.calls])

    def test_g18_unmapped_empty_base_falls_back_to_any(self):
        base = {CONFIG_PATH: CONFIG, FEATURE_MAP: MAP}
        data = self.invoke(world(files=(SHARED,), base=base, reports={"run1": report(flow("misc"))}), "pass", 0)
        self.assertEqual(data["unmapped"]["rule"], "any")
        self.assertIn("No base flows", self.human)
        self.invoke(world(files=(SHARED,), base=base), "block", 1)

    def test_g19_skipped_base_flow_not_required(self):
        base = {CONFIG_PATH: CONFIG, FEATURE_MAP: MAP, FLOW_PATH: BASE_FLOWS + '    skip: "later"\n'}
        data = self.invoke(world(files=(SHARED,), base=base,
                                 reports={"run1": report(flow("login"), flow("cards"))}), "pass", 0)
        self.assertEqual(data["unmapped"]["required_flows"], ["cards", "login"])

    def test_g20_invalid_config(self):
        data = self.invoke(world(base={CONFIG_PATH: CONFIG.replace("block", "warn") + "extra: true\n"}),
                           "error", 2)
        self.assertIn("extra: unknown key", self.human)
        self.assertIsNone(data["enforce"])

    def test_g21_shared_config_cases(self):
        cases = json.loads((ROOT / "tests/fixtures/app-check/config-cases.json").read_text())
        for case in cases:
            with self.subTest(case=case["name"]):
                try:
                    config = GATE.validate_config(GATE.parse_yaml(case["yaml"]))
                except (GATE.ConfigError, GATE.ParseError) as exc:
                    self.assertEqual(case["expect"], "invalid", str(exc))
                    if isinstance(exc, GATE.ConfigError):
                        keys = [line.split(":", 1)[0] for line in str(exc).splitlines()]
                        self.assertCountEqual(keys, case["keys"])
                else:
                    self.assertEqual(case["expect"], "ok")
                    self.assertEqual((config["unmapped"], config["exclude"]), ("all", []))
                    for key, value in case.get("values", {}).items():
                        self.assertEqual(config[key], value)

    def test_g22_paginates(self):
        files = [f"apps/api/{i}.ts" for i in range(100)] + [LOGIN]
        data = self.invoke(world(files=files, reports={"run1": report(flow("login"))}), "pass", 0)
        self.assertEqual(data["ui_files"], [LOGIN])
        self.assertIn(f"{PULL}/files?per_page=100&page=2", [call[-1] for call in self.calls])
        endpoints = [call[-1] for call in self.calls]
        self.assertEqual(endpoints[endpoints.index(f"{PULL}/files?per_page=100&page=2") + 1], PULL)

    def test_g23_rename_and_removal(self):
        files = [{"filename": "docs/login.tsx", "previous_filename": LOGIN, "status": "renamed"},
                 {"filename": CARDS, "status": "removed"}]
        data = self.invoke(world(files=files, reports={"run1": report(flow("login"), flow("cards"))}), "pass", 0)
        self.assertEqual(data["ui_files"], [LOGIN, CARDS])

    def test_g24_exclude_wins(self):
        self.invoke(world(files=(LOGIN.replace(".tsx", ".test.tsx"),)), "skip", 0)

    def test_g25_glob_matches(self):
        for pattern, path, expected in (
            ("a/**", "a", True), ("a/**", "a/x", True), ("a/**", "a/b/c", True),
            ("a/**", "ab/x", False), ("a/**/b", "a/b", True), ("a/**/b", "a/x/y/b", True),
            ("a/**/b", "a/b/y", False), ("**/*.test.ts", "x.test.ts", True),
            ("**/*.test.ts", "a/b/x.test.ts", True), ("a/*.ts", "a/.hidden.ts", True),
            ("a/*.ts", "a/x/y.ts", False), ("a/*x", "a/x", True),
            ("a/?/b", "a/?/b", True), ("a/?/b", "a/x/b", False),
            ("app/[id]/page.tsx", "app/[id]/page.tsx", True),
            ("app/[id]/page.tsx", "app/i/page.tsx", False),
            ("apps/web/*.config.ts", "apps/web/a/b.config.ts", False),
            ("apps/web/*.config.ts", "apps/web/a.config.ts", True),
            ("a/*", "A/file", False),
        ):
            with self.subTest(pattern=pattern, path=path):
                self.assertIs(GATE.glob_matches(pattern, path), expected)

    def test_feature_map_headers_in_english_and_vietnamese_read_the_same(self):
        self.assertTrue(MAP.startswith(HEADER))
        vietnamese = MAP.replace(HEADER, "| Đường dẫn màn hình | Thư mục code |\n| --- | --- |")
        self.assertNotEqual(vietnamese, MAP)
        self.assertEqual(GATE.parse_feature_map(vietnamese), GATE.parse_feature_map(MAP))
        self.assertTrue(GATE.parse_feature_map(MAP)[0])

    def test_g26_feature_map_tables(self):
        source = rf"""{MAP}
| **THƯ MỤC CODE** | Note | `ĐƯỜNG DẪN MÀN HÌNH` |
| :---- | --- | ---: |
| `./{LOGIN}`<BR />—<br>`apps/api/` | a\|b | Screen `/extra` |
| irrelevant | example | missing-slash |
| short |
"""
        mapping, short = GATE.parse_feature_map(source)
        self.assertEqual(short, 1)
        self.assertEqual(mapping, {
            "/login": {LOGIN, AUTH, "apps/api/src/modules/auth/"},
            "/cards": {CARDS, AUTH}, "/cards/:cardId": {DETAIL, AUTH},
            "/extra": {LOGIN, "apps/api/"},
        })
        self.invoke(world(files=("apps/api/example.ts",), base={CONFIG_PATH: CONFIG, FEATURE_MAP: source}), "skip", 0)

    def test_g27_file_can_require_multiple_screens(self):
        data = self.invoke(world(files=(AUTH + "shared.ts",), reports={"run1": report(flow("login"))}), "block", 1)
        self.assertEqual([(s["route"], s["status"]) for s in data["screens"]],
                         [("/cards", "missing"), ("/cards/:cardId", "missing"), ("/login", "pass")])

    def test_g28_gh_error_retries_once(self):
        routes = world()
        routes[PULL] = (1, "", "gh: Server Error (HTTP 500)\nsecond line")
        self.invoke(routes, "error", 2)
        self.assertEqual(self.calls, [["api", PULL], ["api", PULL]])
        self.assertIn("HTTP 500", self.human)
        self.assertNotIn("second line", self.human)

    def test_g29_base_map_required(self):
        for source in (None, "# no table"):
            with self.subTest(source=source):
                base = {CONFIG_PATH: CONFIG}
                if source is not None:
                    base[FEATURE_MAP] = source
                self.invoke(world(base=base), "error", 2)
                self.assertIn("FEATURE_MAP at base", self.human)

    def test_g30_head_moved(self):
        routes = world()
        routes[PULL] = (0, json.dumps({"head": {"sha": BASE}}), "")
        self.invoke(routes, "error", 2)
        self.assertIn("PR head moved", self.human)
        self.assertEqual(self.calls, [["api", PULL]])

    def test_g31_bad_reports_ignored(self):
        data = self.invoke(world(reports={
            "run1": "not JSON", "run2": report(flow("login"), stamp="not UTC"),
            "run3": report({"status": "passed"}), "run4": report(flow("login")),
        }), "pass", 0)
        self.assertEqual(data["reports"]["ignored"], [
            {"run": run, "reason": "invalid"} for run in ("run1", "run2", "run3")
        ])

    def test_g32_no_evidence_ref(self):
        data = self.invoke(world(), "block", 1)
        self.assertEqual(data["reports"], {"used": [], "ignored": []})
        self.assertEqual([call[-1] for call in self.calls].count(REF), 1)

    def test_g33_json_contract_and_human_output(self):
        for routes, verdict, code in (
            (world(reports={"run1": report(flow("login"))}), "pass", 0),
            (world(base={}), "skip", 0), (world(), "block", 1),
            (world(base={CONFIG_PATH: "unknown: true"}), "error", 2),
        ):
            with self.subTest(verdict=verdict):
                data = self.invoke(routes, verdict, code)
                self.assertEqual((data["repo"], data["pr"], data["head"]), ("acme/app", 7, HEAD))
        self.invoke(world(files=()), "skip", 0, json_output=False)
        self.assertIn("no UI file changed", self.human)

    def test_f01_f27_approval_ledger_validation(self):
        ledger = self.root / "approvals.jsonl"
        routes = world(base={CONFIG_PATH: CONFIG.replace("enforce: block", "enforce: warn")})
        for content, error in [(None, "readable file"), ("FIXTURE-DO-NOT-LOG", "line 1"),
                               *[(case["text"], None if case["ok"] else r"line \d+")
                                 for case in fixture_f("approved-flows-cases")],
                               ("#" * (GATE.APPROVAL_LIMIT + 1), "exceeds")]:
            if content is not None:
                ledger.write_text(content, encoding="utf-8")
            if error is None:
                GATE.read_approvals(ledger)
            else:
                self.invoke(routes, "error", 2, "--approved-flows", str(ledger))
                self.assertEqual(self.calls, [])
                self.assertRegex(self.human, error)
                self.assertNotIn("FIXTURE-DO-NOT-LOG", self.human)

    def test_f02_shared_selection(self):
        ledger = self.root / "approvals.jsonl"
        path = "flows/main.yaml"
        for case in fixture_f("flow-select-cases"):
            with self.subTest(case=case["name"]):
                ledger.write_text(case["ledger"])
                blobs, _ = GATE.select_flow_files(
                    {path: "a" * 40} if case["base"] else {},
                    {path: (case["head"] * 40, "a" * 64)} if case["head"] else {},
                    GATE.read_approvals(ledger), "acme/app")
                want = case["source"]
                self.assertEqual(blobs, {} if want is None else {path: (want, (case["head"] if want == "approved" else "a") * 40)})

    def test_g35_read_only_full_path(self):
        self.invoke(world(files=(LOGIN, SHARED, FEATURE_MAP), head={FEATURE_MAP: MAP},
                          reports={"run1": report(flow("login"), flow("cards"), flow("misc"))}), "pass", 0)
        self.assertEqual([call[-1] for call in self.calls], [
            PULL, f"{REPO}/commits/main", content_endpoint(CONFIG_PATH),
            f"{PULL}/files?per_page=100&page=1", PULL, content_endpoint(FEATURE_MAP),
            content_endpoint(FEATURE_MAP, HEAD), REF, tree_endpoint(EVIDENCE),
            tree_endpoint(PR_TREE, recursive=True), f"{REPO}/git/blobs/{1:040x}",
            f"{REPO}/git/commits/{BASE}", *(tree_endpoint(sha) for sha in BASE_TREES),
            content_endpoint(FLOW_PATH),
        ])

    def test_base_override_and_url_encoding(self):
        routes = world(files=())
        routes[f"{REPO}/commits/release%2Fone"] = routes.pop(f"{REPO}/commits/main")
        path = "docs/app%20map%23%C3%A9.md"
        routes[content_endpoint(CONFIG_PATH)] = (0, CONFIG.replace(FEATURE_MAP, "docs/app map#é.md"), "")
        routes[content_endpoint(path)] = (0, MAP, "")
        routes[f"{PULL}/files?per_page=100&page=1"] = (0, json.dumps([{"filename": LOGIN}]), "")
        data = self.invoke(routes, "block", 1, "--base", "release/one")
        self.assertEqual(data["base"], {"ref": "release/one", "sha": BASE})
        self.assertIn(content_endpoint(path), [call[-1] for call in self.calls])

    def test_unreadable_head_map_uses_base(self):
        for head in ({}, {FEATURE_MAP: "# no table"}):
            with self.subTest(head=head):
                data = self.invoke(world(files=(LOGIN, FEATURE_MAP), head=head,
                                         reports={"run1": report(flow("login"))}), "pass", 0)
                self.assertIn("using base", data["notes"][0])

    def test_head_map_api_failure_remains_an_error_in_warn_mode(self):
        routes = world(files=(LOGIN, FEATURE_MAP), base={
            CONFIG_PATH: CONFIG.replace("block", "warn"), FEATURE_MAP: MAP,
        })
        endpoint = content_endpoint(FEATURE_MAP, HEAD)
        routes[endpoint] = (1, "", "gh: Server Error (HTTP 500)")
        data = self.invoke(routes, "error", 2)
        self.assertEqual(data["enforce"], "warn")
        self.assertEqual([call[-1] for call in self.calls].count(endpoint), 2)

    def test_invalid_base_flow_file(self):
        base = {CONFIG_PATH: CONFIG, FEATURE_MAP: MAP, FLOW_PATH: "flows: [broken"}
        self.invoke(world(files=(SHARED,), base=base), "error", 2)
        self.assertIn("flows.yaml", self.human)

    def test_truncated_evidence_trees(self):
        for endpoint in (tree_endpoint(EVIDENCE), tree_endpoint(PR_TREE, recursive=True)):
            with self.subTest(endpoint=endpoint):
                routes = world(reports={})
                routes[endpoint] = (0, '{"truncated": true, "tree": []}', "")
                self.invoke(routes, "error", 2)
                self.assertIn("truncated", self.human)

    def test_pr_file_limit_counts_entries(self):
        self.invoke(world(files=(LOGIN,) * 3000), "error", 2)
        self.assertIn("3000 files", self.human)
        self.assertEqual(self.calls[-1][-1], f"{PULL}/files?per_page=100&page=30")

    def test_pr_head_moves_while_reading_files(self):
        files_endpoint = f"{PULL}/files?per_page=100&page=1"
        hook = f"""
if args[-1] == {PULL!r}:
    routes[args[-1]] = [0, json.dumps({{"head": {{"sha": "f"*40}}, "base": {{"ref": "main"}}}}), ""]
    routes[{files_endpoint!r}] = [0, '[{{"filename":"docs/a.md"}}]', ""]
    (root / "routes.json").write_text(json.dumps(routes))
"""
        self.fake.write_text(self.fake.read_text().replace(
            "sys.stdout.write(stdout)", hook + "\nsys.stdout.write(stdout)"
        ))
        data = self.invoke(world(files=(LOGIN,)), "error", 2)
        self.assertEqual(data["reasons"], ["PR head moved while reading"])
        self.assertEqual([call[-1] for call in self.calls[-2:]], [files_endpoint, PULL])

    def test_pr_base_moves_while_reading_files(self):
        hook = f"""
if args[-1] == {PULL!r}:
    pr = json.loads(stdout)
    pr["base"]["sha"] = "f" * 40
    routes[args[-1]] = [0, json.dumps(pr), ""]
    (root / "routes.json").write_text(json.dumps(routes))
"""
        self.fake.write_text(self.fake.read_text().replace(
            "sys.stdout.write(stdout)", hook + "\nsys.stdout.write(stdout)"
        ))
        data = self.invoke(world(files=(LOGIN,)), "error", 2)
        self.assertEqual(data["reasons"], ["PR base moved while reading"])

    def test_capped_contents_listing_cannot_hide_base_flows(self):
        routes = world(files=(SHARED,), reports={"run1": report(flow("login"))})
        entries = [{"name": f"{i:04}.md", "type": "file"} for i in range(1000)]
        routes[content_endpoint(FLOWS_DIR)] = (0, json.dumps(entries), "")
        endpoint = tree_endpoint(BASE_TREES[-1])
        directory = json.loads(routes[endpoint][1])
        directory["tree"].extend(tree_entry(item["name"], "blob", "f" * 40) for item in entries)
        routes[endpoint] = (0, json.dumps(directory), "")
        data = self.invoke(routes, "block", 1)
        self.assertEqual(data["unmapped"]["required_flows"], ["cards", "login", "misc"])
        self.assertEqual(data["unmapped"]["status"], "missing")
        self.assertNotIn(content_endpoint(FLOWS_DIR), [call[-1] for call in self.calls])

    def test_complete_999_entry_base_directory_with_stable_head_passes(self):
        routes = world(files=(SHARED,), reports={"run1": report(flow("login"), flow("cards"), flow("misc"))})
        endpoint = tree_endpoint(BASE_TREES[-1])
        directory = json.loads(routes[endpoint][1])
        directory["tree"].extend(tree_entry(f"{i:04}.md", "blob", "f" * 40) for i in range(998))
        routes[endpoint] = (0, json.dumps(directory), "")
        data = self.invoke(routes, "pass", 0)
        self.assertEqual(data["unmapped"]["required_flows"], ["cards", "login", "misc"])
        self.assertEqual([call[-1] for call in self.calls].count(PULL), 2)

    def test_truncated_base_trees_are_errors(self):
        for sha in (BASE_TREES[0], BASE_TREES[-1]):
            with self.subTest(sha=sha):
                routes = world(files=(SHARED,), reports={"run1": report(flow("login"))})
                routes[tree_endpoint(sha)] = (0, '{"truncated": true, "tree": []}', "")
                data = self.invoke(routes, "error", 2)
                self.assertIn("truncated", data["reasons"][0])

    def test_gh_rejects_nonstandard_json_constants(self):
        for value in (float("nan"), float("inf"), float("-inf")):
            with self.subTest(value=value):
                routes = world()
                routes[PULL] = (0, json.dumps({
                    "head": {"sha": HEAD}, "base": {"ref": "main"}, "id": value,
                }), "")
                data = self.invoke(routes, "error", 2)
                self.assertEqual(data["reasons"], [f"{PULL}: invalid JSON from gh"])
                self.assertEqual(self.calls, [["api", PULL]])

    def test_reports_with_nonstandard_json_constants_are_ignored(self):
        reports = {
            f"run{index}": report(flow("login"), extra=value)
            for index, value in enumerate((float("nan"), float("inf"), float("-inf")), 1)
        }
        data = self.invoke(world(reports=reports), "block", 1)
        self.assertEqual(data["reports"], {"used": [], "ignored": [
            {"run": run, "reason": "invalid"} for run in reports
        ]})

    def test_invalid_arguments_and_gh_json(self):
        for args in (
            ["check", "--repo", "acme/app", "--pr", "seven", "--head", HEAD],
            ["check", "--repo", "acme/app", "--pr", "0", "--head", HEAD],
            ["check", "--repo", "acme", "--pr", "7", "--head", HEAD],
            ["check", "--repo", "acme/app", "--pr", "7", "--head", HEAD[:7]],
        ):
            with self.subTest(args=args):
                self.invoke(world(), "error", 2, args=args)
                self.assertEqual(self.calls, [])
        routes = world()
        routes[PULL] = (0, "not JSON", "")
        self.invoke(routes, "error", 2)
        self.assertIn("invalid JSON from gh", self.human)

NONCE = "0123456789abcdef" * 2
NONCE_TWO = "ab" * 16
BASE_SIGNED = {
    CONFIG_PATH: CONFIG + 'require_signed: true\nstart: "node server.js"\nbase_url: "http://localhost:3000/"\n',
    FEATURE_MAP: MAP, FLOW_PATH: BASE_FLOWS,
}
BASE_CONFIG = {"build": None, "start": "node server.js", "base_url": "http://localhost:3000/",
               "flows_dir": FLOWS_DIR, "stack_env": []}
ARTIFACTS = {"report.md": "e" * 40, "login/01-proof.png": "a" * 40}
FAKE_NONCE = r"""
import argparse
import json
from pathlib import Path

parser = argparse.ArgumentParser()
parser.add_argument("action", choices=["consume"])
for name in ("nonce", "repo", "pr", "head"):
    parser.add_argument("--" + name, required=True)
args = parser.parse_args()
path = Path(__file__).with_name("nonce-ledger.json")
with path.with_name("nonce.log").open("a") as log:
    log.write(args.nonce + "\n")
if path.with_name("nonce-error").exists():
    raise SystemExit(7)
ledger = json.loads(path.read_text())
entry = ledger.get(args.nonce)
if entry != dict(repo=args.repo, pr=int(args.pr), head=args.head, used=False):
    raise SystemExit(1)
entry["used"] = True
path.write_text(json.dumps(ledger))
"""


def add_blob(routes, run, path, data, *, sha=None):
    sha = sha or hashlib.sha1(f"blob {len(data)}\0".encode() + data).hexdigest()
    endpoint = tree_endpoint(PR_TREE, recursive=True)
    listing = json.loads(routes[endpoint][1])
    name = f"{run}/{path}"
    listing["tree"] = [entry for entry in listing["tree"] if entry["path"] != name]
    listing["tree"].append(tree_entry(name, "blob", sha))
    routes[endpoint] = (0, json.dumps(listing), "")
    routes[f"{REPO}/git/blobs/{sha}"] = (0, json.dumps({"encoding": "base64",
                                                      "content": base64.encodebytes(data).decode()}), "")


class SignedAppGateTests(unittest.TestCase):
    invoke = AppGateTests.invoke
    assert_read_only = AppGateTests.assert_read_only

    @classmethod
    def setUpClass(cls):
        directory = tempfile.TemporaryDirectory()
        cls.addClassCleanup(directory.cleanup)
        cls.keys = Path(directory.name)
        for key, kind in (("runner", "ed25519"), ("other", "ed25519"), ("rsa", "rsa")):
            subprocess.run(["ssh-keygen", "-q", "-t", kind, "-N", "", "-f", str(cls.keys / key)],
                           check=True, capture_output=True, timeout=30)

    def setUp(self):
        AppGateTests.setUp(self)
        self.allowed = self.root / "allowed signers"
        self.authorize("runner")
        self.nonce_script = self.root / "nonce command.py"
        self.nonce_script.write_text(FAKE_NONCE)
        self.nonce_cmd = shlex.join([sys.executable, str(self.nonce_script)])
        self.ledger = self.root / "nonce-ledger.json"
        self.issue(NONCE)

    def authorize(self, key):
        public = (self.keys / f"{key}.pub").read_text()
        self.allowed.write_text('app-check-runner namespaces="app-check" ' + public)

    def issue(self, nonce, pr=7, head=HEAD):
        data = json.loads(self.ledger.read_text()) if self.ledger.exists() else {}
        data[nonce] = dict(repo="acme/app", pr=pr, head=head, used=False)
        self.ledger.write_text(json.dumps(data))

    def nonce_calls(self):
        log = self.root / "nonce.log"
        return log.read_text().splitlines() if log.exists() else []

    def signed_report(self, *flows, **overrides):
        if not flows:
            flows = (flow("login"),)
        meta = dict(schemaVersion=3, repo="acme/app", pr=7, nonce=NONCE,
                    runner={"id": "app-check-runner"}, config=BASE_CONFIG,
                    flowFiles=[{"path": FLOW_PATH, "blob": "f" * 40, "source": "base",
                                "sha256": hashlib.sha256(BASE_FLOWS.encode()).hexdigest()}],
                    evidence=[{"path": path, "blob": blob} for path, blob in ARTIFACTS.items()])
        return report(*[{
            "observed": {"routes": [], "shots": [item["route"]] if item.get("route") else [],
                         "api": [], "truncated": False},
            **item, "file": FLOW_PATH,
        } for item in flows], **(meta | overrides))

    def signed(self, payload, key="runner", ns="app-check"):
        raw = json.dumps(payload).encode()
        proc = subprocess.run(["ssh-keygen", "-Y", "sign", "-f", str(self.keys / key), "-n", ns],
                              input=raw, capture_output=True, check=True, timeout=30)
        return raw, proc.stdout

    def signed_world(self, runs=None, *, base=None, head_flows=None, **kwargs):
        runs = {"run1": self.signed(self.signed_report())} if runs is None else runs
        routes = world(base=BASE_SIGNED if base is None else base, reports={}, **kwargs)
        for run, (raw, sig) in runs.items():
            add_blob(routes, run, "report.json", raw)
            if sig is not None:
                add_blob(routes, run, "report.json.sig", sig)
            for path, sha in ARTIFACTS.items():
                add_blob(routes, run, path, b"artifact", sha=sha)
        if head_flows is not None:
            set_flow_tree(routes, HEAD, head_flows)
        return routes

    def check(self, routes=None, verdict="pass", code=0, *flags):
        return self.invoke(self.signed_world() if routes is None else routes, verdict, code,
                           "--allowed-signers", str(self.allowed), "--nonce-cmd", self.nonce_cmd, *flags)

    def ignored(self, reason, *, payload=None, key="runner", ns="app-check", runs=None, routes=None):
        if routes is None:
            if runs is None:
                runs = {"run1": self.signed(payload or self.signed_report(), key=key, ns=ns)}
            routes = self.signed_world(runs)
        data = self.check(routes, "block", 1)
        self.assertIn(reason, [entry["reason"] for entry in data["reports"]["ignored"]])
        return data

    def test_d01_accept_signature_and_consume_nonce(self):
        data = self.check()
        self.assertEqual(data["signed"], {"required": True, "preview": False})
        self.assertRegex(data["reports"]["used"][0]["signer"], r"^app-check-runner SHA256:")
        self.assertTrue(json.loads(self.ledger.read_text())[NONCE]["used"])

    def test_d02_untrusted_key(self):
        self.ignored("bad_signature", key="other")
        self.assertEqual(self.nonce_calls(), [])

    def test_d03_changed_report_bytes(self):
        raw, sig = self.signed(self.signed_report())
        modified = raw.replace(b'"passed"', b'"passes"', 1)
        self.assertEqual(sum(a != b for a, b in zip(raw, modified)), 1)
        self.ignored("bad_signature", runs={"run1": (modified, sig)})
        self.ignored("bad_signature", runs={"run1": (raw.replace(b": ", b":\t", 1), sig)})
        self.ignored("invalid", runs={"run1": (bytes([raw[0] ^ 1]) + raw[1:], sig)})
        self.assertEqual(self.nonce_calls(), [])

    def test_d04_swapped_signature(self):
        raw, _ = self.signed(self.signed_report())
        _, sig = self.signed(self.signed_report(nonce=NONCE_TWO))
        self.ignored("bad_signature", runs={"run1": (raw, sig)})

    def test_d05_wrong_namespace(self):
        self.ignored("bad_signature", ns="file")

    def test_d06_rsa_is_rejected_even_when_authorized(self):
        self.authorize("rsa")
        self.ignored("bad_signature", key="rsa")

    def test_d07_wrong_principal(self):
        self.ignored("bad_signature", payload=self.signed_report(runner={"id": "someone"}))

    def test_d08_unsigned_and_old_schema(self):
        payload = self.signed_report()
        self.ignored("unsigned", runs={"run1": (json.dumps(payload).encode(), None)})
        self.ignored("unsigned", runs={"run1": (json.dumps(payload).encode(), b"x" * 4097)})
        self.ignored("old_schema", runs={"run1": (json.dumps(report(flow("login"))).encode(), None)})

    def test_d09_nonce_replay(self):
        routes = self.signed_world()
        self.check(routes)
        self.ignored("nonce_rejected", routes=routes)
        self.assertEqual(self.nonce_calls(), [NONCE, NONCE])

    def test_d10_nonce_issued_for_another_pr(self):
        self.issue(NONCE, pr=8)
        self.ignored("nonce_rejected")

    def test_d11_report_claims_another_pr_or_repo(self):
        for overrides in (dict(pr=8), dict(repo="acme/elsewhere")):
            with self.subTest(overrides=overrides):
                self.ignored("wrong_target", payload=self.signed_report(**overrides))
        self.assertEqual(self.nonce_calls(), [])

    def test_d12_stale_head(self):
        self.ignored("sha_mismatch", payload=self.signed_report(sha=BASE))
        self.assertEqual(self.nonce_calls(), [])

    def test_d13_consume_only_when_all_screens_pass(self):
        runs = {"run1": self.signed(self.signed_report())}
        changed = (LOGIN, CARDS)
        data = self.check(self.signed_world(runs, files=changed), "block", 1)
        self.assertEqual([screen["status"] for screen in data["screens"]], ["missing", "pass"])
        self.assertFalse(json.loads(self.ledger.read_text())[NONCE]["used"])
        self.issue(NONCE_TWO)
        runs["run2"] = self.signed(self.signed_report(flow("cards"), nonce=NONCE_TWO))
        self.check(self.signed_world(runs, files=changed))
        self.assertEqual(self.nonce_calls(), [NONCE, NONCE_TWO])
        self.assertTrue(all(entry["used"] for entry in json.loads(self.ledger.read_text()).values()))

    def test_d14_preview_never_consumes(self):
        data = self.invoke(self.signed_world(), "pass", 0, "--allowed-signers", str(self.allowed), "--preview")
        self.assertTrue(data["signed"]["preview"])
        self.assertTrue(self.human.startswith("PREVIEW"))
        self.assertFalse(json.loads(self.ledger.read_text())[NONCE]["used"])
        self.assertEqual(self.nonce_calls(), [])

    def test_d15_invalid_signing_configuration_is_an_error_in_warn_mode(self):
        base = BASE_SIGNED | {CONFIG_PATH: BASE_SIGNED[CONFIG_PATH].replace("enforce: block", "enforce: warn")}
        routes = self.signed_world(base=base)
        missing = str(self.root / "missing")
        empty = self.root / "empty"
        empty.write_text(" \n")
        for flags in (["--nonce-cmd", self.nonce_cmd],
                      ["--allowed-signers", missing, "--nonce-cmd", self.nonce_cmd],
                      ["--allowed-signers", str(empty), "--nonce-cmd", self.nonce_cmd],
                      ["--allowed-signers", str(self.allowed)]):
            with self.subTest(flags=flags):
                self.invoke(routes, "error", 2, *flags)
        with patch.dict(os.environ, {"APP_CHECK_SSH_KEYGEN": missing}):
            self.check(routes, "error", 2)
        self.assertEqual(self.nonce_calls(), [])

    def test_d16_nonce_command_error(self):
        (self.root / "nonce-error").touch()
        self.check(self.signed_world(), "error", 2)
        self.invoke(self.signed_world(), "error", 2, "--allowed-signers", str(self.allowed),
                    "--nonce-cmd", shlex.quote(str(self.root / "missing")))

    def test_d17_changed_base_config(self):
        self.ignored("base_config_mismatch",
                     payload=self.signed_report(config=BASE_CONFIG | {"start": "node different.js"}))

    def test_d18_changed_base_flow_blob(self):
        routes = self.signed_world()
        listing = {"truncated": False, "tree": [tree_entry("flows.yaml", "blob", "0" * 40)]}
        routes[tree_endpoint(BASE_TREES[-1])] = (0, json.dumps(listing), "")
        data = self.check(routes, "block", 1)
        self.assertEqual(data["screens"][0]["status"], "missing")
        self.assertIn("ignored flow login", self.human)
        self.assertNotIn(content_endpoint(FLOW_PATH), [call[-1] for call in self.calls])
        self.assertEqual(self.nonce_calls(), [])

    def test_d19_evidence_blob_changed_or_missing(self):
        endpoint = tree_endpoint(PR_TREE, recursive=True)
        for missing in (False, True):
            with self.subTest(missing=missing):
                routes = self.signed_world()
                listing = json.loads(routes[endpoint][1])
                entry = next(item for item in listing["tree"] if item["path"].endswith(".png"))
                if missing:
                    listing["tree"].remove(entry)
                else:
                    entry["sha"] = "0" * 40
                routes[endpoint] = (0, json.dumps(listing), "")
                self.ignored("evidence_mismatch", routes=routes)

    def test_d20_malformed_or_missing_nonce(self):
        payload = self.signed_report(nonce="XYZ")
        self.ignored("bad_nonce", payload=payload)
        del payload["nonce"]
        self.ignored("bad_nonce", payload=payload)

    def test_d21_signature_checks_off(self):
        with patch.dict(os.environ, {"APP_CHECK_SSH_KEYGEN": str(self.root / "missing")}):
            self.check(world(reports={"run1": report(flow("login"))}))
            self.assertIn("signature checks OFF", self.human)
            config = BASE_SIGNED | {CONFIG_PATH: CONFIG}
            routes = self.signed_world({"run1": self.signed(self.signed_report(), key="other")}, base=config)
            self.check(routes)
            self.assertIn("signature checks OFF", self.human)
            entries = json.loads(routes[tree_endpoint(PR_TREE, recursive=True)][1])["tree"]
            signature_sha = next(item["sha"] for item in entries if item["path"].endswith(".sig"))
            self.assertNotIn(f"{REPO}/git/blobs/{signature_sha}", [call[-1] for call in self.calls])
        self.assertEqual(self.nonce_calls(), [])

    def test_d22_both_flag_and_base_can_enable_signing(self):
        for config, flags in ((BASE_SIGNED, []),
                              (BASE_SIGNED | {CONFIG_PATH: BASE_SIGNED[CONFIG_PATH].replace(
                                  "require_signed: true", "require_signed: false")}, ["--require-signed"])):
            data = self.check(self.signed_world(base=config), "pass", 0, "--preview", *flags)
            self.assertTrue(data["signed"]["required"])
            self.assertIn("signer", data["reports"]["used"][0])

    def test_d23_head_cannot_disable_signing(self):
        routes = self.signed_world(files=(LOGIN, CONFIG_PATH), head={CONFIG_PATH: CONFIG + "require_signed: false\n"})
        data = self.check(routes)
        self.assertTrue(data["signed"]["required"])
        self.assertIn("base version", self.human)
        self.assertNotIn(content_endpoint(CONFIG_PATH, HEAD), [call[-1] for call in self.calls])

    def test_d24_same_nonce_is_consumed_once(self):
        signed = self.signed(self.signed_report())
        self.check(self.signed_world({"run1": signed, "run2": signed}))
        self.assertEqual(self.nonce_calls(), [NONCE])
        self.issue(NONCE)
        runs = {"run1": signed, "run2": self.signed(self.signed_report(flow("cards")))}
        self.check(self.signed_world(runs, files=(LOGIN, CARDS)))
        self.assertEqual(self.nonce_calls(), [NONCE, NONCE])

    def test_d25_rejected_latest_run_falls_back_to_older_run(self):
        routes = self.signed_world({"run1": self.signed(self.signed_report()),
                                    "run2": self.signed(self.signed_report(nonce=NONCE_TWO))})
        data = self.check(routes)
        self.assertEqual(data["screens"][0]["flows"][0]["run"], "run1")
        self.assertEqual(data["reports"]["ignored"], [{"run": "run2", "reason": "nonce_rejected"}])
        self.assertEqual(self.nonce_calls(), [NONCE_TWO, NONCE])

    def observed_report(self, *, shots=("/login",), api=(), expect=None, item=None, truncated=False, **meta):
        item = flow("login") if item is None else item
        observed = {"routes": [], "shots": list(shots), "api": list(api), "truncated": truncated}
        extra = {} if expect is None else {"expect": expect}
        return self.signed_report(item | {"observed": observed} | extra, **meta)

    def observed_world(self, **kwargs):
        return self.signed_world({"run1": self.signed(self.observed_report(**kwargs))})

    def test_e01_signed_route_match(self):
        self.check(self.observed_world())

    def test_e02_signed_route_mismatch_blocks_without_consuming(self):
        data = self.check(self.observed_world(shots=["/dashboard"], truncated=True), "block", 1)
        self.assertIn("Flow login: route_mismatch in run1 (expected /login; captured /dashboard; observation truncated)",
                      data["reasons"])
        self.assertEqual(data["failed_flows"], [{"id": "login", "route": "/login", "run": "run1",
                                                "reason": "route_mismatch"}])
        self.assertFalse(json.loads(self.ledger.read_text())[NONCE]["used"])
        self.assertEqual(self.nonce_calls(), [])

    def test_e03_parameter_matches_one_segment(self):
        item = flow("detail")
        for shots, verdict in ((["/cards/:id"], "pass"), (["/cards"], "block")):
            self.issue(NONCE)
            routes = self.signed_world({"run1": self.signed(self.observed_report(shots=shots, item=item))},
                                       files=(DETAIL,))
            self.check(routes, verdict, int(verdict == "block"))

    def test_e04_explicit_route_overrides_mapping(self):
        for shot, verdict in (("/app/login", "pass"), ("/login", "block")):
            self.issue(NONCE)
            self.check(self.observed_world(shots=[shot], expect={"route": "/app/login"}),
                       verdict, int(verdict == "block"))

    def test_e05_api_requires_matching_method_path_and_status(self):
        cases = [
            ("GET /api/cards/:id", ["GET /api/cards/:id 200"], "pass"),
            ("GET /api/cards/:id", ["GET /api/cards/:id 304"], "pass"),
            ("GET /api/cards/:id", ["GET /api/cards/:id 500"], "block"),
            ("GET /api/cards/:id", [], "block"),
            ("GET /api/cards/:id 201", ["GET /api/cards/:id 200"], "block"),
            ("GET /api/cards/:id", ["POST /api/cards/:id 200"], "block"),
        ]
        for entry, api, verdict in cases:
            with self.subTest(entry=entry, api=api):
                self.issue(NONCE)
                data = self.check(self.observed_world(api=api, expect={"api": [entry]}),
                                  verdict, int(verdict == "block"))
                if verdict == "block":
                    self.assertEqual(data["failed_flows"][0]["reason"], "api_missing")
                    self.assertIn(f"Flow login: api_missing in run1 (expected {entry})", data["reasons"])

    def test_e06_missing_observations_only_ignores_passed_reports(self):
        payload = self.signed_report(flow("login"), flow("misc", "failed"))
        del payload["flows"][0]["observed"]
        del payload["flows"][1]["observed"]
        self.ignored("no_observations", payload=payload)
        payload["flows"].pop(0)
        data = self.check(self.signed_world({"run1": self.signed(payload)}), "block", 1)
        self.assertEqual(data["reports"]["ignored"], [])
        self.assertEqual(data["failed_flows"], [{"id": "misc", "route": None, "run": "run1"}])

    def test_e07_invalid_observation_shape(self):
        for key, value in (("api", ["x"]), ("shots", "/login"), ("truncated", "no"),
                           ("routes", ["/login?query=value"]), ("shots", ["/orders#details"])):
            with self.subTest(key=key):
                payload = self.signed_report()
                payload["flows"][0]["observed"][key] = value
                self.ignored("invalid", payload=payload)
        self.ignored("invalid", payload=self.observed_report(expect={"api": "GET /x"}))

    def test_e08_newer_mismatch_blocks_and_e09_newer_match_wins(self):
        for newer_matches in (False, True):
            with self.subTest(newer_matches=newer_matches):
                self.issue(NONCE)
                self.issue(NONCE_TWO)
                matched = ["/login"]
                mismatch = ["/dashboard"]
                runs = {
                    "run1": self.signed(self.observed_report(shots=mismatch if newer_matches else matched)),
                    "run2": self.signed(self.observed_report(shots=matched if newer_matches else mismatch,
                                                           nonce=NONCE_TWO, stamp="2026-12-22T00:01:00.000Z")),
                }
                data = self.check(self.signed_world(runs), "pass" if newer_matches else "block", int(not newer_matches))
                self.assertEqual(data["screens"][0]["flows"][0]["run"], "run2")
                if not newer_matches:
                    self.assertEqual(data["failed_flows"][0]["reason"], "route_mismatch")
                    self.assertEqual(self.nonce_calls(), [])

    def test_e10_unsigned_ignores_new_fields(self):
        for extra in ({}, {"observed": {"shots": ["/dashboard"]}, "expect": {"route": "/other"}}):
            payload = report(flow("login") | extra)
            data = self.invoke(world(reports={"run1": payload}), "pass", 0)
            self.assertNotIn("route_mismatch", json.dumps(data))

    def test_e11_unmapped_all_checks_api_without_route(self):
        item = flow("misc")
        self.assertIsNone(item["route"])
        runs = {"run1": self.signed(self.signed_report(flow("login"), flow("cards"),
                                                    item | {"expect": {"api": ["GET /api/items"]}}))}
        data = self.check(self.signed_world(runs, files=(SHARED,)), "block", 1)
        self.assertEqual(data["unmapped"]["rule"], "all")
        self.assertEqual(data["unmapped"]["status"], "fail")
        self.assertEqual(data["failed_flows"][0]["reason"], "api_missing")

    def test_e12_preview_mismatch_preserves_nonce_ledger(self):
        before = self.ledger.read_bytes()
        routes = self.observed_world(shots=["/dashboard"])
        checked = self.check(routes, "block", 1)
        preview = self.check(routes, "block", 1, "--preview")
        self.assertEqual(preview["reasons"], checked["reasons"])
        self.assertEqual(self.ledger.read_bytes(), before)

    def test_e13_shared_path_matching(self):
        cases = ROOT / "tests/fixtures/app-check/match-cases.json"
        for pattern, path, expected in json.loads(cases.read_text())["match-cases"]:
            with self.subTest(pattern=pattern, path=path):
                self.assertEqual(GATE.match_path(pattern, path), expected)

    def test_e_shared_expectation_patterns(self):
        cases = json.loads((ROOT / "tests/fixtures/app-check/match-cases.json").read_text())
        for key, patterns in cases["pattern-cases"].items():
            for value, valid in patterns:
                with self.subTest(key=key, value=value):
                    self.assertEqual(GATE.observation_shape({"expect": {key.removeprefix("expect_"): value}}), valid)

    def test_e_shared_loopback_hosts(self):
        cases = json.loads((ROOT / "tests/fixtures/app-check/match-cases.json").read_text())
        for value, allowed in cases["loopback-cases"]:
            host = ".".join(map(str, value)) if isinstance(value, list) else value
            with self.subTest(host=host):
                self.assertEqual(GATE.is_loopback_host(host), allowed)
                path = f"//{host}:8080/api/items"
                for expect in ({"route": path}, {"api": [f"GET {path}"]}):
                    self.assertEqual(GATE.observation_shape({"expect": expect}), allowed)

    def test_e_gate_matches_real_hidden_path_but_not_null(self):
        expect = {"route": "/:slug"}
        self.check(self.observed_world(shots=[None, "/:hidden"], expect=expect))
        self.issue(NONCE)
        world = self.observed_world(shots=[None], expect=expect)
        data = self.check(world, "block", 1)
        self.assertEqual(data["failed_flows"][0]["reason"], "route_mismatch")

    def test_e_shared_observed_shapes(self):
        cases = json.loads((ROOT / "tests/fixtures/app-check/match-cases.json").read_text())["observed-cases"]
        empty = {"routes": [], "shots": [], "api": [], "truncated": False}
        for key in ("routes", "shots", "api"):
            for value, valid, *normalized in cases["api" if key == "api" else "paths"]:
                with self.subTest(key=key, value=value):
                    self.assertEqual(GATE.observation_shape({"observed": empty | {key: [value]}}), valid)
                    if normalized:
                        self.assertTrue(GATE.observation_shape({"observed": empty | {key: normalized}}))

    def test_e14_oversized_signature_is_not_fetched(self):
        routes = self.signed_world()
        endpoint = tree_endpoint(PR_TREE, recursive=True)
        listing = json.loads(routes[endpoint][1])
        signature = next(entry for entry in listing["tree"] if entry["path"].endswith(".sig"))
        signature["size"] = 5000
        routes[endpoint] = (0, json.dumps(listing), "")
        self.ignored("unsigned", routes=routes)
        self.assertNotIn(f"{REPO}/git/blobs/{signature['sha']}", [call[-1] for call in self.calls])

    def test_e15_regular_failure_has_original_keys(self):
        runs = {"run1": self.signed(self.signed_report(flow("login", "failed")))}
        data = self.check(self.signed_world(runs), "block", 1)
        self.assertEqual(data["failed_flows"], [{"id": "login", "route": "/login", "run": "run1"}])

    # D26 uses G34. D27 is asserted on every gh invocation by invoke().
    def test_d28_published_runner_evidence_round_trip(self):
        self.runner_round_trip()

    def test_f48_approved_runner_to_gate_and_revocation(self):
        self.runner_round_trip(approved=True)

    def runner_round_trip(self, *, approved=False):
        bare = self.root / "app.git"
        subprocess.run(["git", "init", "--bare", "-q", str(bare)], check=True, capture_output=True)

        def git(*args, data=None):
            return subprocess.run(["git", "-C", str(bare), *args], input=data, check=True,
                                  capture_output=True, timeout=30).stdout

        def make_tree(files):
            entries = []
            for name in sorted({path.split("/")[0] for path in files}):
                if name in files:
                    sha = git("hash-object", "-w", "--stdin", data=files[name].encode()).strip().decode()
                    entries.append(f"100644 blob {sha}\t{name}\n")
                else:
                    children = {path.split("/", 1)[1]: text for path, text in files.items()
                                if path.startswith(name + "/")}
                    sha = make_tree(children)
                    entries.append(f"040000 tree {sha}\t{name}\n")
            return git("mktree", data="".join(entries).encode()).strip().decode()

        start = "exec sleep 30"
        url = "http://127.0.0.1:49152/"
        config = CONFIG + f"require_signed: true\nstart: {json.dumps(start)}\nbase_url: {json.dumps(url)}\n"
        flows = 'flows:\n  - id: login\n    route: /login\n    desc: Login\n    criteria: ["Login is visible"]\n    steps:\n      - goto: "/login"\n'
        files = {CONFIG_PATH: config, FEATURE_MAP: MAP, FLOW_PATH: flows}
        identity = ["-c", "user.name=app-check", "-c", "user.email=app-check@localhost"]
        base = git(*identity, "commit-tree", make_tree(files), "-m", "base").strip().decode()
        head_files, approval_flag = files | {LOGIN: "fixture"}, []
        if approved:
            head_files[FLOW_PATH] = flows.replace("    steps:", "    expect_api: []\n    steps:") + (
                '      - expect-visible: "#login"\n        shot: true\n')
        head = git(*identity, "commit-tree", make_tree(head_files), "-p", base, "-m", "head").strip().decode()
        git("update-ref", "refs/heads/main", base)
        git("update-ref", "refs/pull/7/head", head)
        routes = world(files=(LOGIN, FLOW_PATH) if approved else (LOGIN,), base=files, reports={})
        routes[f"{REPO}/commits/main"] = (0, json.dumps({"sha": base}), "")
        routes[PULL] = (0, json.dumps({"head": {"sha": head}, "base": {"ref": "main", "sha": base}}), "")
        for path, text in files.items():
            routes[content_endpoint(path, base)] = (0, text, "")
        for sha, text in ((base, flows), (head, head_files[FLOW_PATH])):
            blob = set_flow_tree(routes, sha, {"flows.yaml": text.encode()}, at_head=sha == head)["flows.yaml"]
            self.assertEqual(git("cat-file", "blob", blob), text.encode())
        if approved:
            result = FlowLintTests.lint(self, routes, "pass", 0,
                                        args=["--repo", "acme/app", "--pr", "7", "--head", head])
            entry, = result["files"]
            self.assertEqual(entry["blob"], blob)
            row = dict(repo=result["repo"], path=entry["path"], sha256=entry["sha256"], ticket="FR-0412")
            approval_flag = write_approvals(self.keys, row)
        self.issue(NONCE, head=head)
        fixture = ROOT / "tests/fixtures/app-check/fake-playwright"
        gh = self.root / "visibility"
        gh.write_text("#!/bin/sh\nprintf 'PRIVATE\\n'\n")
        gh.chmod(0o700)
        cli = SCRIPT.with_name("app-check") / "app-check.ts"
        proc = subprocess.run(
            ["node", "--import", str(fixture / "ready.mjs"), str(cli), "runner", "--repo", str(bare), "--slug", "acme/app", "--pr", "7", "--head", head,
             "--base", "main", "--nonce", NONCE, "--sign-key", str(self.keys / "runner"),
             "--publish", "--run-id", "round-trip", "--ready-timeout", "4", *approval_flag],
            cwd=self.root, env={**os.environ, "APP_CHECK_GH": str(gh), "APP_CHECK_PLAYWRIGHT": str(fixture)},
            capture_output=True, text=True, timeout=60,
        )
        self.assertEqual(proc.returncode, 0, (proc.stdout, proc.stderr))
        raw = None
        ref = "app-check-evidence:pr-7"
        for line in git("ls-tree", "-r", ref).decode().splitlines():
            metadata, name = line.split("\t", 1)
            _, _, blob = metadata.split()
            run, path = name.split("/", 1)
            data = git("cat-file", "blob", blob)
            add_blob(routes, run, path, data, sha=blob)
            if path == "report.json":
                raw = data
        args = ["check", "--repo", "acme/app", "--pr", "7", "--head", head]
        flags = ["--allowed-signers", str(self.allowed), "--nonce-cmd", self.nonce_cmd]
        self.invoke(routes, "pass", 0, *flags, *approval_flag, args=args)
        self.assertIsNotNone(raw)
        if approved:
            self.assertEqual(json.loads(raw)["flowFiles"][0]["sha256"], row["sha256"])
            write_approvals(self.keys)
            result = self.invoke(routes, "block", 1, *flags, *approval_flag, args=args)
            self.assertEqual(result["screens"][0]["status"], "missing")
        else:
            add_blob(routes, "round-trip", "report.json", raw.replace(b'"passed"', b'"passes"', 1))
            result = self.invoke(routes, "block", 1, *flags, args=args)
            self.assertEqual(result["reports"]["ignored"], [{"run": "round-trip", "reason": "bad_signature"}])
        self.assertEqual(self.nonce_calls(), [NONCE])


def fixture_f(name):
    return json.loads((ROOT / f"tests/fixtures/app-check/{name}.json").read_text())


def flow_blob_id(data):
    return hashlib.sha1(b"blob " + str(len(data)).encode() + b"\0" + data).hexdigest()


def set_flow_tree(routes, sha, files, *, at_head=None):
    trees = tuple(f"{index:040x}" for index in range(40, 45)) if (at_head or sha == HEAD) else BASE_TREES
    routes[f"{REPO}/git/commits/{sha}"] = (0, json.dumps({"tree": {"sha": trees[0]}}), "")
    for name, parent, child in zip(FLOWS_DIR.split("/"), trees, trees[1:]):
        routes[tree_endpoint(parent)] = (0, json.dumps({
            "truncated": False, "tree": [tree_entry(name, "tree", child)]}), "")
    blobs = {name: flow_blob_id(data) for name, data in files.items()}
    entries = []
    for name, blob in blobs.items():
        entries.append(tree_entry(name, "blob", blob) | {"mode": "100644"})
        routes[f"{REPO}/git/blobs/{blob}"] = (0, json.dumps({"encoding": "base64", "content": base64.b64encode(files[name]).decode()}), "")
    routes[tree_endpoint(trees[-1])] = (0, json.dumps({"truncated": False, "tree": entries}), "")
    return blobs


def write_approvals(root, *rows):
    ledger = root / "approvals.jsonl"
    ledger.write_text("\n".join(map(json.dumps, rows)))
    return ["--approved-flows", str(ledger)]


def approval_f(data, path=FLOW_PATH):
    return dict(repo="ACME/APP", path=path, sha256=hashlib.sha256(data).hexdigest(), ticket="FR-0412")


class ApprovedGateTests(unittest.TestCase):
    for name in ("setUpClass", "setUp", "authorize", "issue", "nonce_calls", "invoke",
                 "assert_read_only", "signed", "signed_world", "signed_report", "check"):
        locals()[name] = getattr_static(SignedAppGateTests, name)

    def manifest_world(self, payload, **kwargs):
        return self.signed_world({"run": self.signed(payload)}, **kwargs)

    def test_without_a_ledger(self):
        source = "flows: [{id: login}]\n"
        for name, configured, effective, passes, changes, kind in fixture_f("gate-main-cases"):
            with self.subTest(case=name):
                dirs = dict(base=FLOWS_DIR, inner=FLOWS_DIR.replace("/", "//", 1))
                directory, normalized = configured.format(**dirs), effective.format(**dirs)
                entry = self.signed_report()["flowFiles"][0] | changes | {"sha256": approval_f(source.encode())["sha256"]}
                manifest = [entry]
                raw = b"../target.yaml" if kind in ("symlink", "symlink-path") else BASE_SIGNED[CONFIG_PATH].encode()
                alias = {"config": "old-config.yaml", "bad-config": "old-config.yaml",
                         "symlink": "old.yaml", "symlink-path": "link.yaml"}.get(kind)
                if alias:
                    manifest.append(entry | dict(path=f"{FLOWS_DIR}/{alias}", blob=flow_blob_id(raw),
                                                 sha256="0" * 64 if kind == "bad-config" else approval_f(raw)["sha256"]))
                payload = self.signed_report(config=BASE_CONFIG | {"flows_dir": normalized}, flowFiles=manifest)
                runs = {} if kind == "absent" else {"run": self.signed(payload)}
                if kind == "shared":
                    runs["other"] = self.signed(payload | {"startedAt": "2026-12-22T00:01:00.000Z"})
                routes = self.signed_world(runs, files=(SHARED,), base=self.config_directory(directory) | {FLOW_PATH: source})
                routes[content_endpoint(f"{normalized}/flows.yaml", BASE)] = (0, source, "")
                if kind == "empty":
                    add_blob(routes, "run", "report.json", b"")
                if alias:
                    add_blob(routes, "run", "extra", raw, sha=manifest[-1]["blob"])
                    if kind in ("symlink", "symlink-path"):
                        self.add_tree_blob(routes, "link.yaml", manifest[-1]["blob"])
                        routes[content_endpoint(f"{FLOWS_DIR}/link.yaml")] = (0, "flows: []\n", "")
                    else:
                        self.add_tree_blob(routes, CONFIG_PATH, manifest[-1]["blob"], tree=BASE_TREES[0], mode="100644")
                blobs = [] if kind in ("absent", "empty") else [item["blob"] for item in manifest]
                rejects = kind == "bad-config" or "blob" in changes
                result = self.check_blobs(routes, ("pass", 0) if passes else ("block", 1), blobs,
                                           actual=("block", 1) if rejects else None)
                if rejects:
                    self.assertEqual(result["reports"], {"used": [], "ignored": [{"run": "run", "reason": "evidence_mismatch"}]})
                    self.assertEqual(self.nonce_calls(), [])

    def config_directory(self, directory):
        return BASE_SIGNED | {CONFIG_PATH: BASE_SIGNED[CONFIG_PATH].replace(
            f'flows_dir: "{FLOWS_DIR}"', f'flows_dir: "{directory}"')}

    def check_blobs(self, routes, outcome, blobs=(), *, actual=None, preview=True):
        result = self.check(routes, *(actual or outcome), *(["--preview"] if preview and actual is None else []))
        calls = [["api", f"{REPO}/git/blobs/{blob}"] for blob in blobs]
        self.assertCountEqual([call for call in self.calls if call in calls], calls)
        return result

    def add_tree_blob(self, routes, name, blob="9" * 40, *, tree=BASE_TREES[-1], mode="120000"):
        endpoint = tree_endpoint(tree)
        directory = json.loads(routes[endpoint][1])
        directory["tree"].append(tree_entry(name, "blob", blob) | {"mode": mode})
        routes[endpoint] = (0, json.dumps(directory), "")

    def test_unrelated_blob_is_read_once(self):
        routes = self.signed_world()
        self.add_tree_blob(routes, "other.yaml")
        self.check_blobs(routes, ("pass", 0), ["f" * 40], preview=False)
        self.assertTrue(json.loads(self.ledger.read_text())[NONCE]["used"])

    def test_head_flow_scope(self):
        other = f"{FLOWS_DIR}/other.yaml"
        edit = BASE_FLOWS.encode() + b"# changed head\n"
        for rows in ([], [approval_f(b"other", other)]):
            files = (LOGIN, FLOW_PATH, other) if rows else (LOGIN, FLOW_PATH)
            routes = self.signed_world(files=files, head_flows={"flows.yaml": edit, "other.yaml": b"other"})
            endpoint = f"{REPO}/git/blobs/{flow_blob_id(b'other')}"
            del routes[endpoint]
            data = self.check(routes, "pass", 0, "--preview", *write_approvals(self.root, *rows))
            self.assertNotIn(["api", endpoint], self.calls)
            self.assertEqual(data["reports"]["ignored"], [])
            self.assertTrue(any("base version applies" in note for note in data["notes"]))

    def test_f20_f29_no_flow_changes_no_extra_api_requests(self):
        routes = self.signed_world()
        expected = self.check(routes, "pass", 0, "--preview"), self.calls
        self.assertEqual((self.check(routes, "pass", 0, "--preview", *write_approvals(self.root)), self.calls), expected)

    def test_f26_approved_head_changes_required_ids(self):
        source = b"flows:\n  - id: login\n    skip: Removed\n  - id: new\n"
        routes = self.signed_world(files=(SHARED, FLOW_PATH), head_flows={"flows.yaml": source})
        result = self.check(routes, "block", 1, *write_approvals(self.root, approval_f(source)))
        self.assertEqual(result["unmapped"]["required_flows"], ["new"])
        self.assertEqual(self.nonce_calls(), [])

    def test_approved_manifest_selection(self):
        for name, directory, changes, ledger, verdict, reason, note, required, *scope in fixture_f("gate-manifest-cases"):
            with self.subTest(case=name):
                directory = directory.format(base=FLOWS_DIR, inner=FLOWS_DIR.replace("/", "//", 1))
                head = b"flows:\n  - id: login\n" if required else BASE_FLOWS.encode() + b"# HEAD edit\n"
                row = approval_f(head)
                payload = self.signed_report()
                base_entry = payload["flowFiles"][0]
                entry = (base_entry if changes.get("source") == "base" else
                         dict(path=FLOW_PATH, blob=flow_blob_id(head), source="approved", sha256=row["sha256"])) | changes
                if entry["sha256"] is None:
                    del entry["sha256"]
                payload["flowFiles"] = [entry]
                later = b"flows: []\n"
                if name == "first of two digests":
                    payload["flowFiles"].append(dict(base_entry, path=f"{FLOWS_DIR}/later.yaml",
                                                     blob=flow_blob_id(later), sha256=approval_f(later)["sha256"]))
                flow_changed = name != "bad BASE digest without flow changes"
                files = (SHARED if required else LOGIN, FLOW_PATH) if flow_changed else (LOGIN,)
                routes = self.manifest_world(payload, files=files, base=self.config_directory(directory),
                                             head_flows={"flows.yaml": head} if flow_changed else None)
                if len(payload["flowFiles"]) > 1:
                    add_blob(routes, "run", "later", later)
                    self.add_tree_blob(routes, "later.yaml", flow_blob_id(later), mode="100644")
                flags = write_approvals(self.root, *([] if ledger is None else [row | ledger]))
                result = self.check(routes, verdict, int(verdict == "block"), *(["--preview"] if verdict == "pass" else []), *flags)
                if reason:
                    self.assertEqual(result["reports"], {"used": [], "ignored": [{"run": "run", "reason": reason}]})
                if reason == "evidence_mismatch" and required is None:
                    self.assertEqual(result["screens"][0]["status"], "missing")
                if note:
                    self.assertTrue(any(note in line for line in result["notes"]))
                if required:
                    self.assertEqual(result["unmapped"]["required_flows"], required)
                    self.assertEqual([run["run"] for run in result["reports"]["used"]], [] if reason else ["run"])
                if scope:
                    total, last = scope
                    self.assertEqual(len(self.calls), total)
                    if last:
                        self.assertEqual(self.calls[-1][-1], last.format(repo=REPO, base_blob="f" * 40,
                                                                         head_blob=flow_blob_id(head), base_tree=BASE_TREES[-1]))
                    self.assertEqual(["api", f"{REPO}/git/commits/{HEAD}"] in self.calls, bool(required))
        self.assertEqual(self.nonce_calls(), [])

    def test_unflagged_manifest_digest_is_atomic(self):
        for alias in (False, True):
            with self.subTest(alias=alias):
                report = self.signed_report()
                if alias:
                    report["flowFiles"].append(dict(report["flowFiles"][0], path=f"{FLOWS_DIR}/old-name.yaml"))
                    self.check(self.manifest_world(report), "pass", 0, "--preview")
                report["flowFiles"][-1]["sha256"] = "0" * 64
                data = self.check(self.manifest_world(report), "block", 1)
                self.assertEqual(data["reports"], {"used": [], "ignored": [{"run": "run", "reason": "evidence_mismatch"}]})
        self.assertEqual(self.nonce_calls(), [])

    def test_stale_manifest_does_not_require_head_bytes(self):
        other = FLOWS_DIR + "/other.yaml"
        stale = self.signed_report()
        stale["flowFiles"][0].update(path=other, source="approved", blob="8" * 40)
        stale["flows"][0]["file"] = other
        good = self.signed(self.signed_report())
        raw = b"flows: []\n"
        blob = flow_blob_id(raw)
        endpoint = f"{REPO}/git/blobs/{blob}"
        for available, matches in ((True, False), (False, False), (False, True)):
            with self.subTest(available=available, matches=matches):
                stale["flowFiles"][0]["blob"] = blob if matches else "8" * 40
                routes = self.signed_world({"good": good, "stale": self.signed(stale)}, files=(LOGIN, other), head_flows={"other.yaml": raw})
                if not available:
                    del routes[endpoint]
                result = self.check(routes, "pass", 0, "--preview", *write_approvals(self.root, approval_f(raw, other)))
                self.assertEqual(["api", endpoint] in self.calls, matches)
                self.assertEqual([item["run"] for item in result["reports"]["used"]], ["good"])
                self.assertEqual(result["reports"]["ignored"], [{"run": "stale", "reason": "evidence_mismatch"}])

    def test_nonregular_flow_entries_in_base_and_head(self):
        kinds = (("link", "blob", "120000", "a"), ("module", "commit", "160000", "b"),
                 ("directory", "tree", "040000", "c"), ("missing", "blob", None, "e"))
        flags = write_approvals(self.root, *(approval_f(b"ignored", f"{FLOWS_DIR}/head-{name}.yaml")
                                             for name, *_ in kinds))
        routes = self.signed_world(files=(SHARED, f"{FLOWS_DIR}/head-link.yaml"), head_flows={})
        notes, forbidden = [], set()
        for revision, sha, tree_id in (("BASE", BASE, BASE_TREES[-1]), ("HEAD", HEAD, f"{44:040x}")):
            endpoint = tree_endpoint(tree_id)
            entries = json.loads(routes[endpoint][1])["tree"]
            if revision == "BASE":
                entries[0]["mode"] = "100755"
            for name, kind, mode, digit in kinds:
                name = f"{revision.lower()}-{name}.yaml"
                entries.append(tree_entry(name, kind, digit * 40) | ({"mode": mode} if mode else {}))
                notes.append(f"Flow file {FLOWS_DIR}/{name}: ignored non-regular entry in {revision}")
                forbidden.update((content_endpoint(f"{FLOWS_DIR}/{name}", sha), f"{REPO}/git/blobs/{digit * 40}"))
            routes[endpoint] = (0, json.dumps({"tree": entries, "truncated": False}), "")
        self.check_blobs(routes, ("error", 2), ["f" * 40])
        self.assertIn(["api", "-H", "Accept: application/vnd.github.raw+json",
                       content_endpoint(f"{FLOWS_DIR}/base-link.yaml")], self.calls)
        result = self.check(routes, "block", 1, "--preview", *flags)
        self.assertEqual(result["unmapped"]["required_flows"], ["cards", "login", "misc"])
        self.assertEqual([note for note in result["notes"] if "ignored non-regular" in note], notes)
        self.assertTrue(forbidden.isdisjoint(call[-1] for call in self.calls))

    def test_f28_signature_off_validates_but_ignores_ledger(self):
        result = self.invoke(world(reports={"run": report(flow("login"))}), "pass", 0, *write_approvals(self.root, approval_f(b"head")))
        self.assertIn("--approved-flows has no effect while signature checks are OFF", result["notes"])


LINT_KEYS = {"tool", "command", "schema", "repo", "pr", "head", "base", "verdict",
             "exit_code", "files", "removed", "notes", "reasons"}


class FlowLintTests(unittest.TestCase):
    setUp = AppGateTests.setUp
    assert_read_only = AppGateTests.assert_read_only

    def lint(self, routes, verdict, code, *extra, args=None):
        (self.root / "routes.json").write_text(json.dumps(routes))
        self.log.write_text("")
        if args is None:
            args = ["--repo", "acme/app", "--pr", "7", "--head", HEAD]
        proc = subprocess.run([sys.executable, str(SCRIPT), "flows-lint", *args, *extra, "--json"],
                              cwd=self.root, env={**os.environ, "APP_CHECK_GH": str(self.fake)},
                              capture_output=True, text=True, timeout=30)
        self.assert_read_only([json.loads(line) for line in self.log.read_text().splitlines()])
        self.assertEqual(proc.returncode, code, (proc.stdout, proc.stderr))
        self.assertIn(f"app-gate: {verdict}", proc.stderr)
        self.assertEqual(len(proc.stdout.splitlines()), 1)
        self.assertNotIn("FIXTURE-DO-NOT-LOG", proc.stdout + proc.stderr)
        result = json.loads(proc.stdout)
        self.assertEqual(set(result), LINT_KEYS)
        self.assertEqual((result["tool"], result["command"], result["schema"]), ("app-gate", "flows-lint", 1))
        self.assertEqual((result["verdict"], result["exit_code"]), (verdict, code))
        return result

    def test_roundtrip_ledger_key_with_short_fill(self):
        raw = b"""flows:
  - id: login
    desc: Login
    criteria: [Login]
    route: /login
    expect_api: []
    steps:
      - fill: '#quantity'
        value: 'a'
      - expect-visible: '#login'
"""
        routes = world(files=(FLOW_PATH,))
        set_flow_tree(routes, BASE, {})
        set_flow_tree(routes, HEAD, {"flows.yaml": raw})
        result = self.lint(routes, "pass", 0)
        row = result["files"][0]
        self.assertEqual((result["repo"], row["path"], row["sha256"]),
                         ("acme/app", FLOW_PATH, hashlib.sha256(raw).hexdigest()))
        self.assertEqual(row["flows"][0]["id"], "login")

    def test_unsafe_lint_identifiers_return_error_without_echo(self):
        path = self.root / "flows.json"
        source = fixture_f("lint-cases")["clean"]
        source["flows"][0]["id"] = "login?FIXTURE-DO-NOT-LOG"
        path.write_text(json.dumps(source))
        pr_args = ["--repo", "acme/app", "--pr", "7", "--head", HEAD]
        cases = [
            ["--files", str(path)],
            ["--files", str(path.with_name("bad#FIXTURE-DO-NOT-LOG.json"))],
            ["--repo", "acme/appé", *pr_args[2:]],
            [*pr_args, "--base", "main?FIXTURE-DO-NOT-LOG"],
        ]
        for args in cases:
            with self.subTest(args=args):
                self.assertEqual(self.lint(world(), "error", 2, args=args)["files"], [])
        filename = "bad#FIXTURE-DO-NOT-LOG.yaml"
        routes = world(files=(f"{FLOWS_DIR}/{filename}",))
        set_flow_tree(routes, BASE, {})
        set_flow_tree(routes, HEAD, {filename: b""})
        self.assertEqual(self.lint(routes, "error", 2)["files"], [])

    def test_missing_required_flow_key_is_l01_at_flow_position(self):
        path = self.root / "flows.json"
        for key in ("id", "desc", "criteria", "steps"):
            with self.subTest(key=key):
                data = fixture_f("lint-cases")["clean"]
                incomplete = {**data["flows"][0], "id": "FIXTURE-DO-NOT-LOG"}
                del incomplete[key]
                data["flows"].append(incomplete)
                path.write_text(json.dumps(data))
                findings = self.lint({}, "fail", 1, args=["--files", str(path)])["files"][0]["findings"]
                self.assertEqual([(item["rule"], item["flow"]) for item in findings], [("L01", 2)])

    round5_flow = (b"  - id: login\n    desc: Login\n    criteria: [Login]\n"
            b"    route: /login\n    expect_api: ['GET /login']\n"
            b"    steps:\n      - expect-visible: '#login'\n")

    def test_lint_role_matrix(self):
        other = f"{FLOWS_DIR}/other.yaml"
        clean = b"flows:\n" + self.round5_flow
        sibling = self.round5_flow.replace(b"id: login", b"id: sentinel")
        other_base = b"flows:\n" + sibling
        for case in fixture_f("lint-matrix-cases"):
            role, state, relation = (case[key] for key in ("role", "state", "relation"))
            with self.subTest(role=role, state=state, relation=relation):
                flow = self.round5_flow
                if relation == "distinct":
                    flow = flow.replace(b"id: login", b"id: search")
                if state == "missing-id":
                    flow = b"  - desc: Login\n" + flow.split(b"    desc: Login\n")[1]
                elif state == "invalid-id":
                    flow = flow.replace(b"\n", b".FIXTURE-DO-NOT-LOG\n", 1)
                elif state == "missing-assertion":
                    flow = flow.replace(b"expect-visible: '#login'", b"goto: /login")
                subject = b"flows:\n" + flow + sibling
                if state == "broken-yaml":
                    subject += b"  malformed FIXTURE-DO-NOT-LOG\n"

                base, head = {}, {"flows.yaml": clean}
                changed, args = [FLOW_PATH], []
                if role == "reviewed-head":
                    changed.append(other)
                    head["other.yaml"] = subject
                elif role == "approved-head":
                    base["other.yaml"] = clean
                    head["other.yaml"] = subject
                    ledger = self.root / "approved.jsonl"
                    ledger.write_text(json.dumps(approval_f(subject, other)))
                    args = ["--approved-flows", str(ledger)]
                else:
                    base["other.yaml"] = subject
                    if role == "deleted-base":
                        changed.append(other)
                    else:
                        head["other.yaml"] = other_base  # Unapproved HEAD must not replace BASE.

                routes = world(files=changed)
                base_blobs = set_flow_tree(routes, BASE, base)
                head_blobs = set_flow_tree(routes, HEAD, head)
                if state == "unreadable-blob":
                    blobs = head_blobs if role.endswith("-head") else base_blobs
                    routes[f"{REPO}/git/blobs/{blobs['other.yaml']}"] = (1, "", "FIXTURE-DO-NOT-LOG")
                result = self.lint(routes, case["verdict"], case["exit_code"], *args)
                paths = {FLOW_PATH, other} if role == "reviewed-head" else {FLOW_PATH}
                if case["exit_code"] == 2:
                    paths.clear()
                self.assertEqual({row["path"] for row in result["files"]}, paths)
                actual = {finding["rule"] for row in result["files"] for finding in row["findings"]}
                self.assertEqual(actual, set(case["rules"]))
                self.assertEqual(result["notes"], case["notes"])
                self.assertEqual(result["removed"], [other] if role == "deleted-base" else [])

    def test_f40_lint_rules(self):
        fixture = fixture_f("lint-cases")
        clean = {"flows": [], "findings": []}
        GATE.lint_file(clean, fixture["clean"], {}, {"login": 1}, {"/login"})
        self.assertEqual(clean["findings"], [])
        for case in fixture["cases"]:
            with self.subTest(rule=case["rule"]):
                entry = {"flows": [], "findings": []}
                previous = json.dumps(case["previous"]).encode()
                _, old, _ = GATE.read_lint_lenient(lambda *_a, **_kw: previous, None, "flows.json", "base", [])
                GATE.lint_file(entry, case["data"], old,
                               {"login": 2 if case["duplicate"] else 1}, {"/login"})
                self.assertIn((case["rule"], case["level"]),
                              [(item["rule"], item["level"]) for item in entry["findings"]])

    def test_f41_f45_pr_scope_contract_and_exits(self):
        other = f"{FLOWS_DIR}/new.yaml"
        gone = f"{FLOWS_DIR}/gone.yaml"
        source = ("flows:\r\n  - id: login\r\n    desc: Login\r\n    route: /login\r\n"
                  '    criteria: ["Login is visible"]\r\n    expect_api: ["GET /login"]\r\n'
                  '    steps:\r\n      - expect-visible: "#login"\r\n').encode()
        new = source.replace(b"id: login", b"id: new")
        old = source.replace(b"desc: Login", b"desc: Old")
        routes = world(files=(FLOW_PATH, other, gone))
        set_flow_tree(routes, BASE, {"flows.yaml": old, "gone.yaml": new, "unchanged.yaml": b"invalid"})
        blobs = set_flow_tree(routes, HEAD, {"flows.yaml": source, "new.yaml": new, "unchanged.yaml": b"invalid"})
        ledger = self.root / "approvals.jsonl"
        ledger.write_text(json.dumps(approval_f(source)))
        data = self.lint(routes, "fail", 1, "--approved-flows", str(ledger))
        self.assertEqual(data["removed"], [gone])
        self.assertEqual([entry["path"] for entry in data["files"]], [FLOW_PATH, other])
        first, second = data["files"]
        self.assertEqual(first, {
            "path": FLOW_PATH, "sha256": hashlib.sha256(source).hexdigest(), "blob": blobs["flows.yaml"],
            "status": "modified", "approved": True, "ticket": "FR-0412", "findings": [],
            "flows": [{"id": "login", "route": "/login", "asserts": 1, "expect_api": 1, "skip": False}],
        })
        self.assertEqual((second["status"], second["approved"], second["ticket"]), ("added", False, None))
        self.assertEqual(second["findings"], [
            {"rule": "L02", "level": "error", "flow": "new", "step": None, "message": "Duplicate flow ID"},
        ])
        set_flow_tree(routes, BASE, {"flows.yaml": old, "gone.yaml": old.replace(b"id: login", b"id: gone"),
                                     "unchanged.yaml": b"invalid"})
        set_flow_tree(routes, HEAD, {"flows.yaml": source, "new.yaml": new.replace(b'GET /login', b'GET /new'),
                                     "unchanged.yaml": b"invalid"})
        self.lint(routes, "pass", 0)
        set_flow_tree(routes, HEAD, {"flows.yaml": source, "new.yaml": new.replace(b"id: new", b"id: login")})
        routes[content_endpoint(CONFIG_PATH)] = (0, CONFIG.replace("enforce: block", "enforce: warn"), "")
        self.lint(routes, "fail", 1)
        self.lint(world(), "skip", 0)
        self.lint(world(base={CONFIG_PATH: "invalid"}), "error", 2)

    def test_f46_local_lint(self):
        path = self.root / "flows.json"
        feature_map = self.root / "FEATURE_MAP.md"
        feature_map.write_text(MAP)
        good = fixture_f("lint-cases")["clean"]
        good["flows"][0].update(route="/unknown", expect_api=[])
        path.write_text(json.dumps(good))
        args = ["--files", str(path)]
        data = self.lint({}, "pass", 0, args=args)
        self.assertEqual([item["rule"] for item in data["files"][0]["findings"]], ["L06"])
        self.assertIn("skipped L03", data["notes"][0])
        self.lint({}, "fail", 1, "--feature-map", str(feature_map), args=args)
        self.lint({}, "error", 2, "--repo", "acme/app", args=args)
        self.lint({}, "error", 2, args=["--files", "missing.yaml"])
        good["flows"][0]["steps"].append({"fill": "#password", "value": "FIXTURE-DO-NOT-LOG"})
        path.write_text(json.dumps(good))
        self.lint({}, "pass", 0, args=args)

    def test_f47_shared_flow_format(self):
        for case in fixture_f("flow-cases"):
            with self.subTest(case=case["name"]):
                data = GATE.lint_flow_data(case["text"].encode(), case["path"])
                entry = {"flows": [], "findings": []}
                GATE.lint_file(entry, data, {}, GATE.Counter(), None)
                self.assertEqual(not any(item["rule"] == "L01" for item in entry["findings"]), case["ok"])

    def test_yaml_parity(self):
        for case in fixture_f("yaml-parse-cases"):
            with self.subTest(case=case["name"]):
                data = GATE.lint_flow_data(case["text"].encode(), "flows.yaml")
                entry = {"flows": [], "findings": []}
                GATE.lint_file(entry, data, {}, GATE.Counter(), None)
                self.assertEqual(not any(item["rule"] == "L01" for item in entry["findings"]), case["ok"])

    def test_yaml_unsupported(self):
        path = self.root / "uncertain.yaml"
        path.write_text("1.5: key requires JS number-to-string conversion\n")
        data = self.lint({}, "error", 2, args=["--files", str(path)])
        self.assertEqual(data["reasons"], ["unsupported YAML for lint"])
        self.assertEqual(data["files"], [])

    def test_secret_paths(self):
        good = fixture_f("lint-cases")["clean"]
        flow = good["flows"][0]
        flow["route"] = "/login/123/user%40example.com/FIXTURE-DO-NOT-LOG?token=OTHER#fragment"
        flow["steps"].extend([
            {"fill": "#password", "value": "FIXTURE-DO-NOT-LOG"},
            {"goto": "https://example.com/?token=OTHER#fragment"},
        ])
        path = self.root / "flows.json"
        path.write_text(json.dumps(good))
        data = self.lint({}, "fail", 1, args=["--files", str(path)])
        self.assertEqual(data["files"][0]["flows"][0]["route"], "/login/:id/:id/:id")
        self.assertNotIn("OTHER", json.dumps(data))
        self.assertNotIn("fragment", json.dumps(data))

    def test_scope(self):
        routes = world(files=(FLOW_PATH,))
        set_flow_tree(routes, BASE, {"advanced.yaml": b"new on base"})
        set_flow_tree(routes, HEAD, {"flows.yaml": b"invalid", "advanced.yaml": b"older on head"})
        result = self.lint(routes, "fail", 1)
        self.assertEqual([f["path"] for f in result["files"]], [FLOW_PATH])

    def test_bad_blob_response(self):
        routes = world(files=(FLOW_PATH,))
        set_flow_tree(routes, BASE, {})
        blob = set_flow_tree(routes, HEAD, {"flows.yaml": b"fixture"})["flows.yaml"]
        for response in ((0, "{}", ""), (0, '{"encoding":"utf-8","content":"Zg=="}', ""),
                         (1, "", "FIXTURE-DO-NOT-LOG")):
            with self.subTest(response=response):
                routes[f"{REPO}/git/blobs/{blob}"] = response
                result = self.lint(routes, "error", 2)
                self.assertEqual(result["files"], [])

    def test_lint_regular_git_modes(self):
        routes = world(files=(FLOW_PATH,))
        set_flow_tree(routes, BASE, {})
        set_flow_tree(routes, HEAD, {"flows.yaml": b"flows:\n" + self.round5_flow})
        key = tree_endpoint(f"{44:040x}")
        tree = json.loads(routes[key][1])
        for mode in (None, "120000", "100644", "100755"):
            entry = {k: v for k, v in tree["tree"][0].items() if k != "mode"}
            if mode is not None:
                entry["mode"] = mode
            routes[key] = (0, json.dumps({**tree, "tree": [entry]}), "")
            self.lint(routes, "pass" if mode in ("100644", "100755") else "skip", 0)

    def test_comparison_cases(self):
        other = f"{FLOWS_DIR}/other.yaml"
        for case in fixture_f("lint-comparison-cases"):
            with self.subTest(case=case["name"]):
                base = {name: raw.encode() for name, raw in case["base"].items()}
                head = {name: raw.encode() for name, raw in case["head"].items()}
                changed = [FLOW_PATH] + [f"{FLOWS_DIR}/{name}" for name in case.get("changed", [])]
                routes = world(files=changed)
                set_flow_tree(routes, BASE, base)
                blobs = set_flow_tree(routes, HEAD, head)
                flags = write_approvals(self.root, *(approval_f(head[name], f"{FLOWS_DIR}/{name}")
                                                    for name in case.get("approved", [])))
                if case.get("unreadable"):
                    routes[f"{REPO}/git/blobs/{blobs['other.yaml']}"] = (1, "", "FIXTURE-DO-NOT-LOG")
                code = case.get("code", 0)
                result = self.lint(routes, ("pass", "fail", "error")[code], code, *flags)
                self.assertEqual(result["removed"], [other] if other in changed and "other.yaml" not in head else [])
                if code == 2:
                    self.assertEqual(result["files"], [])
                    continue
                row, = result["files"]
                self.assertEqual((row["path"], row["status"], row["sha256"]), (
                    FLOW_PATH, "modified" if "flows.yaml" in base else "added",
                    hashlib.sha256(head["flows.yaml"]).hexdigest(),
                ))
                self.assertEqual(row["approved"], "flows.yaml" in case.get("approved", []))
                self.assertEqual(result["notes"], case.get("notes", []))
                self.assertEqual(sorted({f["rule"] for f in row["findings"]}), case.get("rules", []))
                self.assertEqual([[f["flow"], f["message"]] for f in row["findings"] if f["rule"] == "L14"],
                                 case.get("l14", []))
