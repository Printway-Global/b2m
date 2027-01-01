#!/usr/bin/env python3
"""Fast tier (0 tokens): package hygiene, rule map, scripts. Run: python3 -m unittest tests/fast/test_package.py (or tests/fast/run.sh)."""
import ast
import contextlib
import hashlib
import importlib.util
import io
import json
import os
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from tests.fast.support.isolated import fake_program, rmtree

sys.dont_write_bytecode = True
REPO = Path(__file__).resolve().parents[2]
KIT = REPO / "skills" / "brief-to-merge"
SCRIPTS = KIT / "scripts"
JS = shutil.which("node") or shutil.which("bun")                # analyze.ts runs with either
TEXT_EXT = {".md", ".txt", ".json", ".py", ".sh", ".ts", ".js", ".mjs", ".yml", ".yaml", ".toml", ".tsv", ".csv", ".html"}
STABLE_PATHS = ["SKILL.md", "VERSION", "steps/3-code.md", "steps/4-verify.md", "references/restate.md", "references/stacks.md",
                "references/agent-briefs-code.md", "references/agent-briefs-verify.md", "scripts/analyze.ts", "scripts/inventory.ts",
                "scripts/measure-pr.py", "scripts/check-config.py", "scripts/app-gate.py", "scripts/name-guard.py"]
RULE_IDS = {"A": 12, "C": 12, "S": 4, "R": 7}


def load(name, file):
    spec = importlib.util.spec_from_file_location(name, SCRIPTS / file)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def slug(h: str) -> str:
    return re.sub(r"[^\w\- ]", "", h.strip().lower()).replace(" ", "-")


def headings(path: Path) -> list[str]:
    out, fence = [], False
    for line in path.read_text(encoding="utf-8").splitlines():
        if line.startswith("```"):
            fence = not fence
            continue
        m = None if fence else re.match(r"^#{1,6} (.+?)\s*$", line)
        if m:
            out.append(m.group(1))
    return out


def text_files(*roots: Path):
    for root in roots:
        for p in sorted(root.rglob("*")):
            if p.is_file() and p.suffix in TEXT_EXT and "__pycache__" not in p.parts:
                yield p


# ------------------------------------------------------------------ Python 3.9 (macOS /usr/bin/python3)
class OldPython(unittest.TestCase):
    scripts = sorted((KIT / "scripts").glob("*.py"))

    def test_unions_in_annotations_are_not_evaluated(self):
        for path in self.scripts:
            tree = ast.parse(path.read_text(encoding="utf-8"))
            notes = [n for node in ast.walk(tree) for n in (getattr(node, "annotation", None), getattr(node, "returns", None)) if n]
            unions = any(isinstance(x, ast.BinOp) and isinstance(x.op, ast.BitOr) for n in notes for x in ast.walk(n))
            future = any(isinstance(n, ast.ImportFrom) and n.module == "__future__" and n.names[0].name == "annotations" for n in tree.body)
            self.assertTrue(future or not unions, f"{path.name}: X | None in an annotation needs `from __future__ import annotations`")

    def test_every_script_loads_on_python_3_9(self):
        old = next((p for p in ("/usr/bin/python3", shutil.which("python3.9")) if p and Path(p).exists() and subprocess.run(
            [p, "-c", "import sys; sys.exit(sys.version_info[:2] != (3, 9))"], capture_output=True).returncode == 0), None)
        if not old:
            self.skipTest("no Python 3.9 on this machine")
        self.assertTrue(self.scripts)
        for path in self.scripts:
            p = subprocess.run([old, "-B", "-c", "import runpy, sys; sys.path.insert(0, sys.argv[2]); runpy.run_path(sys.argv[1], run_name='loaded')",
                                str(path), str(path.parent)], capture_output=True, text=True)
            self.assertEqual(p.returncode, 0, f"{path.name}: {p.stderr}")


    def test_without_an_extraction_filter_links_are_refused_before_any_write(self):
        kh = load("kit_hash", "kit-hash.py")
        def archive(*entries):
            data = io.BytesIO()
            with tarfile.open(fileobj=data, mode="w") as tf:
                for name, kind, link in entries:
                    m = tarfile.TarInfo(name)
                    m.type, m.linkname, m.mode, m.size = kind, link, 0o755, 1 if kind == tarfile.REGTYPE else 0
                    tf.addfile(m, io.BytesIO(b"x") if m.size else None)
            return tarfile.open(fileobj=io.BytesIO(data.getvalue()))
        plain = ("kit", tarfile.DIRTYPE, ""), ("kit/a", tarfile.REGTYPE, "")
        for old in (True, False):
            with tempfile.TemporaryDirectory() as tmp, contextlib.ExitStack() as stack:
                if old and hasattr(tarfile, "data_filter"):
                    stack.enter_context(patch.object(tarfile, "data_filter"))
                    del tarfile.data_filter
                    # An old Python extracts everything as it is; Python 3.14 would look for the filter just removed.
                    stack.enter_context(patch.object(tarfile.TarFile, "extraction_filter", staticmethod(tarfile.fully_trusted_filter)))
                dest, outside = Path(tmp) / "x", Path(tmp) / "outside"
                outside.mkdir()
                kh.extract(archive(*plain), dest)
                self.assertEqual((dest / "kit/a").read_bytes(), b"x")
                if old:
                    for bad in (("kit/Link", tarfile.SYMTYPE, str(outside)), ("kit/h", tarfile.LNKTYPE, "kit/a"),
                                ("../up", tarfile.REGTYPE, ""), ("/abs", tarfile.REGTYPE, ""), ("kit/p", tarfile.FIFOTYPE, "")):
                        clean = Path(tmp) / "clean"
                        with self.assertRaisesRegex(ValueError, "unsafe entry"):
                            kh.extract(archive(*plain, bad, ("kit/link/evil", tarfile.REGTYPE, "")), clean)
                        self.assertFalse(clean.exists())
                    self.assertEqual(list(outside.iterdir()), [])


# ------------------------------------------------------------------ SKILL.md and structure
class SkillMd(unittest.TestCase):
    text = (KIT / "SKILL.md").read_text(encoding="utf-8")

    def test_line_cap(self):
        n = len(self.text.splitlines())
        self.assertLessEqual(n, 260, f"SKILL.md has {n} lines (cap 260)")

    def test_frontmatter(self):
        m = re.match(r"^---\n(.*?)\n---\n", self.text, re.S)
        self.assertIsNotNone(m)
        fm = m.group(1)
        self.assertRegex(fm, r"(?m)^name: b2m$")
        self.assertNotIn("disable-model-invocation", fm)             # agents start the skill themselves
        self.assertRegex(fm, r"(?m)^argument-hint: \".*update\"$")   # the / menu shows the subcommands
        d = re.search(r'(?m)^description: "(.*)"$', fm)
        self.assertIsNotNone(d, "description must be one quoted line")
        self.assertLessEqual(len(d.group(1)), 1024)
        for phrase in ("làm brief", "viết spec", "dùng b2m", "brief rồi triển khai", "Not for a direct small edit"):
            self.assertIn(phrase, d.group(1))

    def test_links_and_step_table_targets_exist(self):
        links = re.findall(r"\]\(([^)#\s]+)", self.text)
        ticks = re.findall(r"`((?:steps|references|scripts)/[\w./-]+)`", self.text)
        self.assertGreater(len(links), 10)
        missing = sorted({p for p in links + ticks if not (KIT / p).exists()})
        self.assertEqual(missing, [], f"SKILL.md points to missing files: {missing}")

    def test_step_files_have_no_frontmatter(self):
        for p in (KIT / "steps").glob("*.md"):
            self.assertFalse(p.read_text(encoding="utf-8").startswith("---"), f"{p.name} must not have frontmatter")

    def test_each_subcommand_has_one_menu_command_that_only_points_here(self):
        subs = re.findall(r"(?m)^\| `/b2m (\w+)", self.text)
        plugin = json.loads((KIT / ".claude-plugin" / "plugin.json").read_text())["name"]
        self.assertEqual(plugin, "b2m")                              # the prefix the menu shows before each command
        self.assertEqual(subs, ["brief", "spec", "code", "verify", "update"])
        self.assertEqual(sorted(p.name for p in (KIT / "commands").iterdir()), sorted(f"{s}.md" for s in subs))
        for s in subs:
            head, body = (KIT / "commands" / f"{s}.md").read_text(encoding="utf-8").split("---\n", 2)[1:]
            self.assertRegex(head, r'(?m)^description: ".+"$')
            self.assertIn("disable-model-invocation: true", head)    # the model starts the skill itself, not these
            self.assertEqual(body, "Read `${CLAUDE_PLUGIN_ROOT}/SKILL.md` in full, then run its subcommand "
                                   f"`{s}` exactly as if the user had typed `/b2m {s}{'' if s == 'update' else ' $ARGUMENTS'}`.\n")

    def test_no_menu_command_repeats_the_plugin_name(self):
        plugin = json.loads((KIT / ".claude-plugin" / "plugin.json").read_text(encoding="utf-8"))["name"]
        repeated = []
        for p in sorted((KIT / "commands").rglob("*.md")):
            head = p.read_text(encoding="utf-8").split("---\n", 2)[1]
            names = [p.stem] + re.findall(r"(?m)^[\"']?name[\"']?[ \t]*:[ \t]*[\"']?([^\"'\n]*)", head)
            repeated += [f"{p.name}: {n}" for n in names if n.lower().startswith(plugin)]
        self.assertEqual(repeated, [], f"the menu already puts /{plugin}: before each command")

    def test_small_work_continues_from_brief_to_spec_review(self):
        step = (KIT / "steps/0-brief.md").read_text(encoding="utf-8")
        after_brief = step.split("## After the BRIEF\n", 1)[1].split("\n## ", 1)[0]
        for required in ("`Mode: small`", "`steps/1-spec.md`", "short SPEC", "simulated coder", "reviewer from another vendor"):
            self.assertIn(required, after_brief)
        self.assertNotIn("stop at the brief", after_brief)

    def test_self_started_run_does_only_what_was_asked(self):
        rule = self.text.split("Started by the agent itself", 1)[1].split("\n\n", 1)[0]
        for required in ("from the user's own words", "stop where the request stops", "run step 0, stop at `BRIEF.md`",
                         "never goes on to `code`", "spec gate passes", "`update` only when the user asks",
                         "use the no-subcommand rule below"):
            self.assertIn(required, rule)

    def test_no_subcommand_also_asks_the_language(self):
        rule = self.text.split("No subcommand,", 1)[1].split("\n\n", 1)[0]
        for required in ("`AskUserQuestion` once with two questions", "start no step before the answer",
                         "`spec` / `code` / `verify`", "never pick a step on your own", "English / Tiếng Việt",
                         "effective `project.output_language`", "add that tag as a third option",
                         "ask once at the end", "started with a subcommand, and every unattended job, does not ask"):
            self.assertIn(required, rule)
        rule = self.text.split("Reply and write documents in the run language", 1)[1].split("\n- ", 1)[0]
        self.assertIn("it means the run language, saved or not", rule)
        self.assertIn("Code comments and messages inside the product keep\n  the effective `project.output_language`", rule)

    def test_stable_paths_exist(self):
        self.assertEqual([p for p in STABLE_PATHS if not (KIT / p).exists()], [])

    def test_backticked_package_paths_exist_everywhere(self):
        missing = []
        for p in text_files(KIT):
            if p.suffix != ".md":
                continue
            for ref in re.findall(r"`((?:steps|references)/[\w.-]+\.(?:md|tsv))`", p.read_text(encoding="utf-8")):
                if not (KIT / ref).exists():
                    missing.append(f"{p.relative_to(KIT)} -> {ref}")
        self.assertEqual(missing, [])

    def test_repo_layout_doc_exists_and_is_linked(self):
        self.assertTrue((KIT / "references" / "repo-layout.md").is_file())
        self.assertIn("](references/repo-layout.md)", self.text)
        doc = (KIT / "references" / "repo-layout.md").read_text(encoding="utf-8")
        for item in ("AGENTS.md", "@AGENTS.md", "skills/<name>/SKILL.md", ".claude/skills/<name>", ".agents/skills/<name>",
                     "docs/", "inbox/", "decisions/", "memory/", "FEATURE_MAP.md", "roadmap.md"):
            self.assertIn(item, doc)

    def test_version_consistent(self):
        v = (KIT / "VERSION").read_text().strip()
        self.assertRegex(v, r"^\d+\.\d+\.\d+$")
        self.assertEqual(json.loads((KIT / ".claude-plugin" / "plugin.json").read_text())["version"], v)
        first = re.search(r"(?m)^## \[?(\d+\.\d+\.\d+)", (KIT / "CHANGELOG.md").read_text())
        self.assertEqual(first.group(1), v)


# ------------------------------------------------------------------ rule ids
class RuleIds(unittest.TestCase):
    def test_each_rule_id_defined_exactly_once(self):
        found: dict[str, list[str]] = {}
        for p in text_files(KIT):
            if p.suffix != ".md":
                continue
            for m in re.finditer(r"\*\*([ACSR]\d{1,2})\.\*\*", p.read_text(encoding="utf-8")):
                found.setdefault(m.group(1), []).append(str(p.relative_to(KIT)))
        dup = {k: v for k, v in found.items() if len(v) != 1}
        self.assertEqual(dup, {}, f"rule ids defined more than once: {dup}")
        expected = {f"{p}{i}" for p, n in RULE_IDS.items() for i in range(1, n + 1)}
        self.assertEqual(sorted(expected - set(found)), [], "rule ids never defined")
        self.assertEqual(sorted(set(found) - expected), [], "unexpected rule ids")


# ------------------------------------------------------------------ defaults declared once and kept equal
class Defaults(unittest.TestCase):
    cc = load("check_config", "check-config.py")

    def test_schema_doc_matches_script_defaults(self):
        doc = (KIT / "references" / "config-schema.md").read_text(encoding="utf-8")
        d = self.cc.DEFAULTS
        for field, value in (("docs.max_chars", d["docs.max_chars"]), ("pr.max_lines", d["pr.max_lines"]),
                             ("pr.mode", d["pr.mode"]), ("pr.max_slices", d["pr.max_slices"]),
                             ("review.gate_reads_slices", str(d["review.gate_reads_slices"]).lower()),
                             ("dispatch.keep_busy", str(d["dispatch.keep_busy"]).lower()),
                             ("dispatch.idle_call_minutes", d["dispatch.idle_call_minutes"]),
                             ("dispatch.idle_owner_minutes", d["dispatch.idle_owner_minutes"]),
                             ("dispatch.min_ready_tasks", d["dispatch.min_ready_tasks"]),
                             ("review.max_rounds", d["review.max_rounds"]),
                             ("review.root_cause_after_round", d["review.root_cause_after_round"])):
            row = next(l for l in doc.splitlines() if l.startswith(f"| `{field}`"))
            self.assertIn(f"missing → {value}", row, field)

    def test_measure_pr_default_cap_matches(self):
        src = (SCRIPTS / "measure-pr.py").read_text()
        cap = int(re.search(r'"--cap", type=int, default=(\d+)', src).group(1))
        self.assertEqual(cap, self.cc.DEFAULTS["pr.max_lines"])
        self.assertIn(f"{cap} lines of code per PR", (KIT / "SKILL.md").read_text())

    def test_models_doc_matches_model_table(self):
        doc = (KIT / "references" / "models.md").read_text(encoding="utf-8")
        seen = 0
        for line in doc.splitlines():
            m = re.match(r"^\| ((?:claude|codex|gemini)(?: \+ (?:claude|codex|gemini))*) \| (.*)", line)
            if not m:
                continue
            key = tuple(v for v in self.cc.VENDORS if v in m.group(1).split(" + "))
            cols = [c.strip() for c in m.group(2).split("|")]
            first = lambda c: re.sub(r"[^a-z].*$", "", c.replace("**", "").strip())
            t = self.cc.MODEL_TABLE[key]
            self.assertEqual((first(cols[0]), first(cols[1]), first(cols[2]), first(cols[3]), first(cols[4])),
                             (t["orchestrator"], t["writer"], t["fixer"], t["reviewer"], t["root_cause"]), key)
            seen += 1
        self.assertEqual(seen, 7)
        for row in self.cc.MODEL_TABLE.values():
            self.assertNotIn(row["reviewer"], (row["writer"], row["fixer"]), "rule C5")


# ------------------------------------------------------------------ check-config.py
GOOD = """kit:      { version: "0.1.0", sha256: "%s", draft: false }
project:  { name: demo, default_branch: main, output_language: en }
docs:     { specs: docs/specs, prd_srs: docs/prd-srs, decisions: docs/decisions, max_chars: 240000 }
pr:       { max_lines: 800 }
review:   { max_rounds: 4, root_cause_after_round: 2 }
test:     { command: "pnpm run ci", ci_required: true, runs_on: test }   # comment
sensitive_paths:
  config: ['(^|/)package\\.json$']
auto_merge: { class_a: false }
chains: []
models:
  vendors: [claude, codex]
  writer: terra
  fixer: sol
  reviewer: astra
machines:
  split_code_test: true
  list:
    - { id: code-1, role: code, slots: 3, agents: [claude, codex] }
    - id: test-1
      role: test
      slots: 2
""" % ("a" * 64)


class CheckConfig(unittest.TestCase):
    cc = load("check_config", "check-config.py")

    def run_cfg(self, text):
        d = tempfile.mkdtemp()
        self.addCleanup(rmtree, d)
        f = Path(d) / "c.yml"
        f.write_text(text)
        p = subprocess.run([sys.executable, str(SCRIPTS / "check-config.py"), "--config", str(f), "--no-links", "--print-effective"],
                           capture_output=True, text=True)
        eff = json.loads(p.stdout) if p.stdout.strip() else None
        return p.returncode, eff, p.stderr

    def test_good_config_passes(self):
        code, eff, err = self.run_cfg(GOOD)
        self.assertEqual(code, 0, err)
        self.assertEqual(eff["models"]["root_cause"], "fable")
        self.assertEqual([m["id"] for m in eff["machines"]["list"]], ["code-1", "test-1"])

    def test_slice_config_defaults(self):
        code, eff, err = self.run_cfg(GOOD)
        self.assertEqual(code, 0, err)
        self.assertEqual(eff["pr"], {"max_lines": 800, "mode": "chain", "max_slices": 4})
        self.assertIs(eff["review"]["gate_reads_slices"], False)

    def test_slices_with_gate_declaration(self):
        cfg = GOOD.replace("max_lines: 800", "max_lines: 800, mode: slices, max_slices: 3")
        cfg = cfg.replace("max_rounds: 4", "max_rounds: 4, gate_reads_slices: true")
        code, eff, err = self.run_cfg(cfg)
        self.assertEqual(code, 0, err)
        self.assertEqual(eff["pr"], {"max_lines": 800, "mode": "slices", "max_slices": 3})
        self.assertIs(eff["review"]["gate_reads_slices"], True)

    def test_slices_requires_boolean_true_gate(self):
        cfg = GOOD.replace("max_lines: 800", "max_lines: 800, mode: slices")
        for gate in (None, "false", "null", '"true"', "[true]", "1"):
            with self.subTest(gate=gate):
                text = cfg if gate is None else cfg.replace("max_rounds: 4", f"max_rounds: 4, gate_reads_slices: {gate}")
                eff, errors = self.cc.effective(text)
                self.assertEqual(eff["pr"]["mode"], "chain")
                self.assertIs(eff["review"]["gate_reads_slices"], False)
                self.assertTrue(any(e.startswith("pr.mode:") for e in errors), errors)
                self.assertEqual(any(e.startswith("review.gate_reads_slices:") for e in errors), gate not in (None, "false"))

    def test_invalid_pr_mode_falls_back_to_chain(self):
        for mode in ("null", "true", "Slices", "[slices]", "other"):
            with self.subTest(mode=mode):
                eff, errors = self.cc.effective(GOOD.replace("max_lines: 800", f"max_lines: 800, mode: {mode}"))
                self.assertEqual(eff["pr"]["mode"], "chain")
                self.assertTrue(any(e.startswith("pr.mode:") for e in errors), errors)

    def test_malformed_max_slices_is_an_error_with_the_default(self):
        for value in ("0", "-1", "true", '"3"', "[3]", "null"):
            with self.subTest(value=value):
                eff, errors = self.cc.effective(GOOD.replace("max_lines: 800", f"max_lines: 800, max_slices: {value}"))
                self.assertEqual(eff["pr"]["max_slices"], 4)
                self.assertTrue(any(e.startswith("pr.max_slices:") for e in errors))

    DISPATCH_OFF = {"keep_busy": False, "idle_call_minutes": 10, "idle_owner_minutes": 30, "min_ready_tasks": 5}

    def test_keep_busy_is_off_unless_declared(self):
        code, eff, err = self.run_cfg(GOOD)
        self.assertEqual(code, 0, err)
        self.assertEqual(eff["dispatch"], self.DISPATCH_OFF)
        code, eff, err = self.run_cfg(GOOD + "dispatch: { min_ready_tasks: 8 }\n")
        self.assertEqual(code, 0, err)
        self.assertEqual(eff["dispatch"], {**self.DISPATCH_OFF, "min_ready_tasks": 8})

    def test_keep_busy_custom_thresholds(self):
        code, eff, err = self.run_cfg(
            GOOD + "dispatch: { keep_busy: true, idle_call_minutes: 5, idle_owner_minutes: 45, min_ready_tasks: 8 }\n")
        self.assertEqual(code, 0, err)
        self.assertEqual(eff["dispatch"], {"keep_busy": True, "idle_call_minutes": 5, "idle_owner_minutes": 45, "min_ready_tasks": 8})

    def test_malformed_dispatch_falls_to_the_safe_side(self):
        bad = {"keep_busy": ("null", '"true"', "1", "[true]"),
               "idle_call_minutes": ("0", "-1", "true", '"10"', "null", "[10]"),
               "idle_owner_minutes": ("0", "-1", "true", '"30"', "null", "[30]"),
               "min_ready_tasks": ("0", "-1", "true", '"5"', "null", "[5]")}
        for key, values in bad.items():
            for value in values:
                with self.subTest(key=key, value=value):
                    eff, errors = self.cc.effective(GOOD + f"dispatch: {{ {key}: {value} }}\n")
                    self.assertEqual(eff["dispatch"], self.DISPATCH_OFF)
                    self.assertEqual(len([e for e in errors if e.startswith(f"dispatch.{key}:")]), 1, errors)
        for value in ("null", "true", "[]", "5"):
            with self.subTest(dispatch=value):
                eff, errors = self.cc.effective(GOOD + f"dispatch: {value}\n")
                self.assertEqual(eff["dispatch"], self.DISPATCH_OFF)
                self.assertTrue(any(e.startswith("dispatch:") for e in errors), errors)

    def test_any_malformed_part_turns_the_rule_off(self):
        for bad in ("min_ready_tasks: false", "idle_call_minutes: 0", "idle_owner_minutes: null", "idle_minutes: 10"):
            with self.subTest(bad=bad):
                eff, errors = self.cc.effective(GOOD + f"dispatch: {{ keep_busy: true, {bad} }}\n")
                self.assertEqual(eff["dispatch"], self.DISPATCH_OFF)
                self.assertTrue(any(e.startswith("dispatch." + bad.split(":")[0] + ":") for e in errors), errors)
        # an error elsewhere in the file does not touch this group
        eff, errors = self.cc.effective(GOOD.replace("max_lines: 800", "max_lines: 0") + "dispatch: { keep_busy: true }\n")
        self.assertTrue(errors)
        self.assertIs(eff["dispatch"]["keep_busy"], True)

    def test_owner_is_never_told_before_the_session_is_called(self):
        for pair in ("idle_call_minutes: 30", "idle_owner_minutes: 10", "idle_call_minutes: 50, idle_owner_minutes: 40"):
            with self.subTest(pair=pair):
                eff, errors = self.cc.effective(GOOD + f"dispatch: {{ keep_busy: true, {pair} }}\n")
                self.assertEqual(eff["dispatch"], self.DISPATCH_OFF)
                self.assertTrue(any(e.startswith("dispatch.idle_owner_minutes:") for e in errors), errors)

    def test_keep_busy_rules_are_gated_and_claim_no_enforcement(self):
        ops = (KIT / "steps" / "operate.md").read_text(encoding="utf-8")
        section = ops.split("## Keeping code machines busy", 1)[1].split("\n## ", 1)[0]
        self.assertIn("without `dispatch.keep_busy: true` nothing in this section applies", section)
        self.assertIn("ships no watcher, no lock and no hook", section)
        for key in ("idle_call_minutes", "idle_owner_minutes", "min_ready_tasks"):
            self.assertIn(f"`{key}`", section)
        self.assertIsNone(re.search(r"\b(10|30) minutes|\b5 (Ready|tasks)", section), "numbers live in config-schema.md (C10)")

    def test_each_malformed_field_falls_to_the_safe_side(self):
        cases = [
            ("max_chars: 240000", 'max_chars: "03"', ("docs", "max_chars"), 240000),
            ("max_chars: 240000", "max_chars: 0", ("docs", "max_chars"), 240000),
            ("max_lines: 800", "max_lines: true", ("pr", "max_lines"), 800),
            ("max_lines: 800", 'max_lines: "800"', ("pr", "max_lines"), 800),
            ("max_rounds: 4,", "max_rounds: -1,", ("review", "max_rounds"), 4),
            ("root_cause_after_round: 2", "root_cause_after_round: 9", ("review", "root_cause_after_round"), 2),
            ("draft: false", 'draft: "false"', ("kit", "draft"), True),
            ("ci_required: true", "ci_required: no", ("test", "ci_required"), True),
            ("runs_on: test", "runs_on: laptop", ("test", "runs_on"), "test"),
            ("class_a: false", 'class_a: "yes"', ("auto_merge", "class_a"), False),
            ("output_language: en", "output_language: English!", ("project", "output_language"), "en"),
            ("writer: terra", "writer: gpt-x", ("models", "writer"), "terra"),
            ("reviewer: astra", "reviewer: argon", ("models", "reviewer"), "astra"),
            ("specs: docs/specs", "specs: ../outside", ("docs", "specs"), None),
            ("specs: docs/specs", "specs: /abs/path", ("docs", "specs"), None),
        ]
        for old, new, path, safe in cases:
            with self.subTest(new=new):
                self.assertIn(old, GOOD)
                code, eff, err = self.run_cfg(GOOD.replace(old, new, 1))
                self.assertEqual(code, 1, f"{new}: expected an error\n{err}")
                self.assertEqual(eff[path[0]][path[1]], safe, new)

    def test_other_malformed_inputs_are_errors(self):
        cases = [GOOD.replace('sha256: "' + "a" * 64, 'sha256: "' + "a" * 63), GOOD.replace('version: "0.1.0"', "version: 1"),
                 GOOD.replace("vendors: [claude, codex]", "vendors: [claude, openai]"),
                 GOOD.replace("writer: terra", "writer: astra"),                        # reviewer == writer (C5)
                 GOOD.replace("slots: 3", "slots: 0"), GOOD.replace("role: code", "role: build"),
                 GOOD.replace("split_code_test: true", 'split_code_test: "true"'),
                 GOOD.replace("agents: [claude, codex]", "agents: [gemini]"),
                 GOOD.replace("'(^|/)package\\.json$'", "'(unclosed'"), GOOD.replace("chains: []", "chains: yes"),
                 GOOD.replace('command: "pnpm run ci", ', ""), GOOD + "unknown_key: 1\n"]
        for text in cases:
            with self.subTest(i=cases.index(text)):
                self.assertEqual(self.run_cfg(text)[0], 1)

    def test_missing_doc_paths_default_to_standard_layout(self):
        text = GOOD.replace("docs:     { specs: docs/specs, prd_srs: docs/prd-srs, decisions: docs/decisions, max_chars: 240000 }",
                            "docs:     { max_chars: 240000 }")
        code, eff, err = self.run_cfg(text)
        self.assertEqual(code, 0, err)
        self.assertEqual((eff["docs"]["specs"], eff["docs"]["prd_srs"], eff["docs"]["decisions"]),
                         ("docs/product", "docs/product", "docs/decisions"))

    def test_unparseable_is_exit_2(self):
        for text in ["kit: { version: 0.1.0\n", "kit: &a {x: 1}\n", "a: 1\na: 2\n", "  bad: indent\nx: 1\n", "s: 'open\n"]:
            with self.subTest(text=text):
                self.assertEqual(self.run_cfg(text)[0], 2)
        p = subprocess.run([sys.executable, str(SCRIPTS / "check-config.py"), "--config", "/nonexistent.yml", "--no-links"],
                           capture_output=True)
        self.assertEqual(p.returncode, 2)

    def test_repo_checks_links_version_and_hash(self):
        d = Path(tempfile.mkdtemp())
        self.addCleanup(rmtree, d)
        shutil.copytree(KIT, d / "skills/brief-to-merge", ignore=shutil.ignore_patterns("__pycache__"))
        kh = load("kit_hash", "kit-hash.py")
        (d / ".brief-to-merge.yml").write_text(GOOD.replace("a" * 64, kh.kit_hash(d / "skills/brief-to-merge"))
                                               .replace('"0.1.0"', '"%s"' % (KIT / "VERSION").read_text().strip()))
        run = lambda *flags: subprocess.run([sys.executable, str(SCRIPTS / "check-config.py"), "--repo", str(d), *flags],
                                           capture_output=True, text=True)
        self.assertEqual(run().returncode, 0)                         # machine-level installation
        self.assertEqual(run("--no-links").returncode, 0)
        self.assertEqual(run("--links").returncode, 1)                # legacy links missing
        for link in (".claude/skills/brief-to-merge", ".agents/skills/brief-to-merge"):
            (d / link).parent.mkdir(parents=True)
            os.symlink("../../skills/brief-to-merge", d / link)
        self.assertEqual(run("--links").returncode, 0)
        (d / ".agents/skills/brief-to-merge").unlink()
        os.symlink(str(d / "skills/brief-to-merge"), d / ".agents/skills/brief-to-merge")  # absolute target → wrong
        self.assertEqual(run("--links").returncode, 1)
        (d / ".agents/skills/brief-to-merge").unlink()
        os.symlink("../../skills/brief-to-merge", d / ".agents/skills/brief-to-merge")
        with open(d / "skills/brief-to-merge/SKILL.md", "a") as f:
            f.write(" ")                                               # one byte changed → hash mismatch
        self.assertEqual(run("--links").returncode, 1)

    def test_ping_closed_stdin_and_suggests_callable_default_row(self):
        with tempfile.TemporaryDirectory() as folder:
            d = Path(folder)
            (d / ".brief-to-merge.yml").write_text(GOOD)
            fake = fake_program(d, "fake-model", """import pathlib
import sys

assert sys.stdin.read() == ""
flag = "-m" if sys.argv[1] == "exec" else "--model"
model = sys.argv[sys.argv.index(flag) + 1]
with pathlib.Path("model-calls").open("a") as calls:
    calls.write(model + "\\n")
if model == "gpt-6.2-sol" or model.startswith("gemini-"):
    sys.exit(9)
print("OK")
""")
            env = {**os.environ, "CODEX_BIN": str(fake), "CLAUDE_BIN": str(fake), "AGY_BIN": str(fake)}
            cmd = [sys.executable, str(SCRIPTS / "check-config.py"), "--repo", str(d)]
            self.assertEqual(subprocess.run(cmd, env=env, capture_output=True).returncode, 0)
            self.assertFalse((d / "model-calls").exists())
            p = subprocess.run([*cmd, "--ping", "--print-effective"], env=env, input="not EOF unless closed",
                               capture_output=True, text=True, timeout=10)
            self.assertEqual(p.returncode, 1, p.stderr)
            self.assertEqual(json.loads(p.stdout)["models"]["fixer"], "sol")
            self.assertIn("PING astra (codex, gpt-6.2-astra): OK", p.stderr)
            self.assertIn("PING sol (codex, gpt-6.2-sol): exit 9", p.stderr)
            self.assertIn("Suggested defaults (claude;", p.stderr)
            self.assertIn('writer: "sonnet"', p.stderr)
            self.assertCountEqual((d / "model-calls").read_text().splitlines(),
                                  ["opus", "fable", "sonnet", "gpt-6.1-terra", "gpt-6.2-astra", "gpt-6.2-sol",
                                   "gemini-4-argon-high", "gemini-4-neon-high"])

    def test_ping_rejects_echoed_prompt_and_discovers_gemini_without_a_configured_role(self):
        with tempfile.TemporaryDirectory() as folder:
            d = Path(folder)
            (d / ".brief-to-merge.yml").write_text(GOOD.replace("vendors: [claude, codex]", "vendors: [claude, codex, gemini]")
                                                 .replace("  writer: terra", "  docs_council: [astra, fable]\n  writer: terra"))
            fake = fake_program(d, "fake-model", """import sys

assert sys.stdin.read() == ""
if "--mode" in sys.argv:
    print("  oK.  ")
elif sys.argv[1] == "exec":
    print(sys.argv[-1])
else:
    print("Response without the requested acknowledgement")
    print("OK", file=sys.stderr)
""")
            env = {**os.environ, "CODEX_BIN": str(fake), "CLAUDE_BIN": str(fake), "AGY_BIN": str(fake)}
            p = subprocess.run([sys.executable, str(SCRIPTS / "check-config.py"), "--repo", str(d), "--ping"],
                               env=env, capture_output=True, text=True, timeout=10)
            self.assertEqual(p.returncode, 1, p.stderr)
            self.assertIn("PING astra (codex, gpt-6.2-astra): stdout must be OK", p.stderr)
            self.assertIn("PING fable (claude, fable): stdout must be OK", p.stderr)
            self.assertIn("ERROR models ping: astra", p.stderr)
            self.assertIn("PING argon (gemini, gemini-4-argon-high): OK", p.stderr)
            self.assertIn("PING neon (gemini, gemini-4-neon-high): OK", p.stderr)
            self.assertIn("Suggested defaults (gemini;", p.stderr)
            self.assertIn('  vendors: ["gemini"]', p.stderr)


# ------------------------------------------------------------------ kit-hash.py
class KitHash(unittest.TestCase):
    kh = load("kit_hash", "kit-hash.py")

    def test_deterministic_and_sensitive(self):
        d = Path(tempfile.mkdtemp())
        self.addCleanup(rmtree, d)
        (d / "a").mkdir()
        (d / "a/x.md").write_text("x")
        (d / "b.txt").write_text("b")
        h1 = self.kh.kit_hash(d)
        self.assertRegex(h1, r"^[0-9a-f]{64}$")
        self.assertEqual(h1, self.kh.kit_hash(d))
        (d / ".DS_Store").write_text("junk")
        (d / "__pycache__").mkdir()
        (d / "__pycache__/m.pyc").write_bytes(b"\0")
        self.assertEqual(h1, self.kh.kit_hash(d), "ignored files changed the hash")
        (d / "b.txt").write_text("c")
        self.assertNotEqual(h1, self.kh.kit_hash(d), "one byte change must change the hash")
        (d / "b.txt").write_text("b")
        (d / "a/x.md").rename(d / "a/y.md")
        self.assertNotEqual(h1, self.kh.kit_hash(d), "a rename must change the hash")
        (d / "a/y.md").rename(d / "a/x.md")
        os.symlink("a", d / "link")
        self.assertNotEqual(h1, self.kh.kit_hash(d), "a symlink must count")


# ------------------------------------------------------------------ measure-pr.py
def git(cwd, *args):
    subprocess.run(["git", "-c", "user.email=t@example.com", "-c", "user.name=t", *args], cwd=cwd, check=True, capture_output=True)


class MeasureBase(unittest.TestCase):
    def repo(self):
        d = Path(tempfile.mkdtemp())
        self.addCleanup(rmtree, d)
        git(d, "init", "-q", "-b", "main")
        (d / "README.md").write_text("x\n")
        git(d, "add", ".")
        git(d, "commit", "-qm", "base")
        git(d, "checkout", "-qb", "feat")
        return d

    def measure(self, d):
        p = subprocess.run([sys.executable, str(SCRIPTS / "measure-pr.py"), "main", "--repo", str(d)], capture_output=True, text=True)
        return p.returncode, p.stdout.split()

    def commit(self, d, files):
        for name, n in files.items():
            (d / name).parent.mkdir(parents=True, exist_ok=True)
            (d / name).write_text("".join(f"l{i}\n" for i in range(n)))
        git(d, "add", ".")
        git(d, "commit", "-qm", "c")



class MeasurePr(MeasureBase):
    def test_cap_boundary_and_exclusions(self):
        d = self.repo()
        self.commit(d, {"src/a.ts": 800, "src/a.test.ts": 500, "docs/guide.md": 300, "pnpm-lock.yaml": 900, "tests/data.json": 50})
        self.assertEqual(self.measure(d), (0, ["800", "800"]))         # exactly the cap is within
        self.commit(d, {"src/b.ts": 1})
        self.assertEqual(self.measure(d), (6, ["801", "800"]))          # 801 is over

    def test_helper_code_in_test_folders_counts(self):
        d = self.repo()
        self.commit(d, {"e2e/runner.ts": 10, "docs/tool.py": 5, "e2e/login.spec.ts": 40})
        self.assertEqual(self.measure(d), (0, ["15", "800"]))

    def test_bad_base_is_exit_2(self):
        d = self.repo()
        p = subprocess.run([sys.executable, str(SCRIPTS / "measure-pr.py"), "nope", "--repo", str(d)], capture_output=True)
        self.assertEqual(p.returncode, 2)


class MeasureRange(MeasureBase):
    def run_measure(self, repo, *args):
        p = subprocess.run([sys.executable, str(SCRIPTS / "measure-pr.py"), "--repo", str(repo), *args],
                           capture_output=True, text=True)
        return p.returncode, p.stdout.split()

    def test_range_cap_and_explicit_endpoints(self):
        d = self.repo()
        self.commit(d, {"prior.py": 100, "src/removed.py": 1})
        git(d, "tag", "slice-base")
        self.commit(d, {"src/removed.py": 0, "src/a.ts": 799, "src/a.test.ts": 500, "pnpm-lock.yaml": 900})
        git(d, "tag", "slice-head")
        self.commit(d, {"later.py": 1})
        self.assertEqual(self.run_measure(d / "src", "--range", "slice-base..slice-head"), (0, ["800", "800"]))
        self.assertEqual(self.run_measure(d, "--range", "slice-base..HEAD"), (6, ["801", "800"]))
        self.assertEqual(self.run_measure(d, "--range", "slice-base..HEAD", "--cap", "801"), (0, ["801", "801"]))

    def test_requires_exactly_one_revision_argument(self):
        d = self.repo()
        self.assertEqual(self.run_measure(d), (2, []))
        self.assertEqual(self.run_measure(d, "main", "--range", "main..HEAD"), (2, []))
        self.assertEqual(self.run_measure(d, "--range", "main..HEAD"), (0, ["0", "800"]))

    def test_invalid_ranges_are_exit_2(self):
        d = self.repo()
        self.commit(d, {"a.py": 1})
        git(d, "checkout", "-qb", "other", "main")
        self.commit(d, {"b.py": 1})
        self.assertEqual(self.run_measure(d, "--range", "main..HEAD"), (0, ["1", "800"]))
        for value in ("main", "..HEAD", "main..", "main...HEAD", "main..HEAD..main", "-main..HEAD",
                      "main..-HEAD", "missing..HEAD", "main..missing", "main..HEAD:a.py",
                      "HEAD..main", "feat..HEAD"):
            with self.subTest(value=value):
                self.assertEqual(self.run_measure(d, f"--range={value}"), (2, []))

    def test_count_lines_accepts_root_relative_literal_paths(self):
        measure = load("measure_pr", "measure-pr.py")
        d = self.repo()
        name = "src/[ab].py" if os.name == "nt" else "src/[ab]*?.py"       # Windows allows no * or ? in a file name
        self.commit(d, {name: 3, "src/a1.py": 11, "src/help.test.ts": 20, "outside.py": 7})
        revs = ["main", "HEAD"]
        self.assertEqual(measure.count_lines(d / "src", revs), 21)
        self.assertEqual(measure.count_lines(d / "src", revs, [name, "src/help.test.ts"]), 3)
        self.assertEqual(measure.count_lines(d / "src", revs, []), 0)
        with self.assertRaises(subprocess.CalledProcessError):
            measure.count_lines(d, ["missing", "HEAD"])
        with patch.object(measure.subprocess, "check_output", side_effect=OSError):
            with self.assertRaises(OSError):
                measure.count_lines(d, revs)


# ------------------------------------------------------------------ regressions for the independent review
def cfg_run(text: str, *extra):
    d = Path(tempfile.mkdtemp())
    try:
        f = d / "c.yml"
        f.write_text(text)
        p = subprocess.run([sys.executable, str(SCRIPTS / "check-config.py"), "--config", str(f), "--no-links", "--print-effective", *extra],
                           capture_output=True, text=True)
        return p.returncode, (json.loads(p.stdout) if p.stdout.strip() else None), p.stderr
    finally:
        rmtree(d)


def tree_state(*roots: Path) -> dict:
    """Everything under the roots, symlinks not followed: type, link target, file bytes."""
    out = {}
    for root in roots:
        for dirpath, dirs, files in os.walk(root, followlinks=False):
            for n in dirs + files:
                p = Path(dirpath) / n
                key = f"{root.name}/{p.relative_to(root)}"
                if p.is_symlink():
                    out[key] = ("link", os.readlink(p))
                elif p.is_dir():
                    out[key] = ("dir",)
                else:
                    out[key] = ("file", hashlib.sha256(p.read_bytes()).hexdigest())
    return out


# ------------------------------------------------------------------ spec-gate ledger (spec-review-design.md, invariants B-a … B-k)
GATE_YML = REPO / "tests" / "fixtures" / "spec-gate" / "brief-to-merge.yml"     # models.docs_council = [astra, fable]
CHAPTER_CASES = json.loads((REPO / "tests" / "fixtures" / "chapter-links" / "cases.json").read_text(encoding="utf-8"))["cases"]
SHIM = REPO / "tests" / "fast" / "support" / "bun-shim-register.mjs"


def ts_cmd(script: str) -> list[str]:
    """Run a kit .ts script with bun, or with node (+ the bun shim for Bun.* APIs) when bun is absent."""
    if shutil.which("bun"):
        return ["bun", str(SCRIPTS / script)]
    return ["node", "--no-warnings", "--import", SHIM.as_uri(), str(SCRIPTS / script)]      # a URL: node takes no C:\\ path here


def sr(folder, cmd, *extra):
    return subprocess.run([sys.executable, str(SCRIPTS / "spec-review.py"), cmd, str(folder), *extra], capture_output=True, text=True)


def blocker_block(entries):
    return f"```json BLOCKERS\n{json.dumps(entries)}\n```\n"


class SmallSpecGate(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.repo = Path(tmp.name)
        shutil.copyfile(GATE_YML, self.repo / ".brief-to-merge.yml")
        self.d = self.repo / "docs" / "vat"
        self.d.mkdir(parents=True)
        self.brief = self.d / "BRIEF.md"
        self.brief.write_text("# VAT\nMode: small\nEstimated lines: 150\n")
        self.spec = self.d / "SPEC.md"
        self.spec.write_text("# SPEC\n## 1. Goal\nCalculate VAT\n## 2. Rule\nApply tax once.\n"
                             "## 3. Examples\n| Net | Rate | Tax |\n|---|---|---|\n| 100 | 10% | 10 |\n"
                             "## 4. Acceptance\nFR-VAT-001 Net 100 at 10% gives tax 10.\n")

    def measure(self):
        return sr(self.d, "measure", "SPEC", "--writer", "opus-vat")

    def close(self, verdict, entries=()):
        begin = sr(self.d, "begin")
        self.assertEqual(begin.returncode, 0, begin.stderr)
        coder = self.repo / "coder.md"
        minutes = self.repo / "astra.md"
        coder.write_text(begin.stdout + "NONE\n")
        minutes.write_text(begin.stdout + blocker_block(list(entries)))
        return sr(self.d, "close", "--coder", "none", "--coder-output", str(coder),
                  "--verdict", f"astra={verdict}", "--minutes", f"astra={minutes}")

    def test_short_spec_passes_and_brief_is_pinned(self):
        result = self.measure()
        self.assertEqual(result.returncode, 0, result.stderr)
        result = self.close("pass")
        self.assertEqual(result.returncode, 0, result.stderr)
        result = sr(self.d, "check")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("BRIEF:", result.stdout)
        self.assertIn("SPEC:", result.stdout)
        self.assertNotIn("SRS:", result.stdout)
        self.brief.write_text("# VAT\nMode: small\nEstimated lines: 149\n")
        self.assertIn("CHANGED SINCE REVIEW: BRIEF.md", sr(self.d, "check").stderr)
        self.brief.write_text("# VAT\nEstimated lines: 150\n")
        self.assertNotEqual(sr(self.d, "check").returncode, 0)
        self.assertNotEqual(self.measure().returncode, 0)

    def test_one_reviewer_and_only_one_fix_round(self):
        self.assertEqual(self.measure().returncode, 0)
        result = self.close("fail", [{"quote": "Apply tax once.", "group": "money", "example": "rounding rule absent"}])
        self.assertEqual(result.returncode, 1, result.stderr)
        self.assertIn("s1-r1 FAIL", result.stdout)
        self.spec.write_text(self.spec.read_text().replace("Apply tax once.", "Round tax after multiplying."))
        result = self.close("fail", [{"quote": "Round tax after multiplying.", "group": "money", "example": "rounding precision absent"}])
        self.assertEqual(result.returncode, 1, result.stderr)
        self.assertIn("s1-r2 FAIL", result.stdout)
        for flags in [(), ("--new-series", "Try another round")]:
            self.assertIn("full path", sr(self.d, "begin", *flags).stderr)

    def test_planner_change_cannot_make_the_spec_writer_its_reviewer(self):
        config = self.repo / ".brief-to-merge.yml"
        original = config.read_text()
        config.write_text(original.replace("  writer: terra", "  planner: astra\n  writer: terra"))
        result = sr(self.d, "measure", "SPEC", "--writer", "astra")
        self.assertEqual(result.returncode, 0, result.stderr)
        begin = sr(self.d, "begin")
        self.assertEqual(begin.returncode, 0, begin.stderr)
        config.write_text(original.replace("  writer: terra", "  planner: opus\n  writer: terra"))
        coder = self.repo / "coder.md"
        minutes = self.repo / "review.md"
        coder.write_text(begin.stdout + "NONE\n")
        minutes.write_text(begin.stdout + blocker_block([]))

        def close_as(alias):
            return sr(self.d, "close", "--coder", "none", "--coder-output", str(coder),
                      "--verdict", f"{alias}=pass", "--minutes", f"{alias}={minutes}")

        result = close_as("astra")
        self.assertEqual(result.returncode, 2, result.stderr)
        self.assertIn("council ['fable']", result.stderr)
        result = close_as("fable")
        self.assertEqual(result.returncode, 0, result.stderr)
        result = sr(self.d, "check")
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_invalid_estimate_and_missing_cross_vendor_reviewer(self):
        self.brief.write_text("# VAT\nMode: small\nEstimated lines: 151\n")
        self.assertIn("0–150", self.measure().stderr)
        self.brief.write_text("# VAT\nMode: small\nEstimated lines: 150\n")
        self.assertEqual(self.measure().returncode, 0)
        config = self.repo / ".brief-to-merge.yml"
        config.write_text(re.sub(r"(?ms)^models:.*?(?=^machines:)", "", config.read_text()).replace("[claude, codex]", "[claude]"))
        result = sr(self.d, "begin")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("different vendor", result.stderr)


class GateBase(unittest.TestCase):
    """A repo with .brief-to-merge.yml and one module folder whose PRD/SRS/SPEC are above the size floors."""

    def setUp(self):
        self.repo = Path(tempfile.mkdtemp())
        self.addCleanup(rmtree, self.repo)
        shutil.copyfile(GATE_YML, self.repo / ".brief-to-merge.yml")
        self.d = self.repo / "docs" / "specs" / "m"
        self.d.mkdir(parents=True)
        (self.d / "PRD.md").write_text("# PRD\n" + "p" * 6000 + "\n")
        (self.d / "SRS.md").write_text("# SRS\n- FR-AB-001 Create\n" + "s" * 9000 + "\n")
        (self.d / "SPEC.md").write_text("# SPEC\n## 1. Create (FR-AB-001)\nSee [API](SPEC-api.md).\n" + "x" * 8000 + "\n")
        (self.d / "SPEC-api.md").write_text("# API\n" + "y" * 8000 + "\n")
        self.ev = self.repo / "evidence"
        self.ev.mkdir()

    def ledger(self) -> dict:
        return json.loads((self.d / ".gate" / "ledger.json").read_text())

    def ledger_bytes(self):
        p = self.d / ".gate" / "ledger.json"
        return p.read_bytes() if p.exists() else None

    def measure_all(self):
        for doc, w in (("PRD", "w-prd"), ("SRS", "w-srs"), ("SPEC", "w-spec")):
            p = sr(self.d, "measure", doc, "--writer", w)
            self.assertEqual(p.returncode, 0, p.stderr)

    def begin(self, *extra) -> str:
        p = sr(self.d, "begin", *extra)
        self.assertEqual(p.returncode, 0, p.stderr)
        return p.stdout.strip()

    def evidence(self, line: str, body="NONE\n", name="r") -> dict:
        files = {}
        for k in ("coder", "astra", "fable"):
            f = self.ev / f"{name}-{k}.md"
            f.write_text(f"{line}\n{body}" + (blocker_block([]) if k != "coder" else ""))
            files[k] = f
        return files

    def close(self, files: dict, coder="none", astra="pass", fable="pass", extra=()):
        return sr(self.d, "close", "--coder", coder, "--coder-output", str(files["coder"]), "--verdict", f"astra={astra}",
                  "--verdict", f"fable={fable}", "--minutes", f"astra={files['astra']}", "--minutes", f"fable={files['fable']}", *extra)

    def passed_round(self, *begin_extra):
        line = self.begin(*begin_extra)
        p = self.close(self.evidence(line, name=line.split()[1]))
        self.assertEqual(p.returncode, 0, p.stderr)
        return line


class SpecGateLedger(GateBase):
    def test_b_a_check_passes_only_on_the_reviewed_version(self):
        self.measure_all()
        self.passed_round()
        self.assertEqual(sr(self.d, "check").returncode, 0)
        spec = self.d / "SPEC.md"
        spec.write_bytes(spec.read_bytes() + b" ")                       # one byte after the pass
        p = sr(self.d, "check")
        self.assertEqual(p.returncode, 1)
        self.assertIn("SPEC.md", p.stderr)
        line = self.begin()                                               # a new round is open: still not reviewed
        self.assertEqual(sr(self.d, "check").returncode, 1)
        files = self.evidence(line, name="r2")
        files["fable"].write_text(line + "\n" + blocker_block([
            {"quote": "Create (FR-AB-001)", "group": "permissions", "example": "A guest can create an order without approval."}]))
        self.assertEqual(self.close(files, fable="fail").returncode, 1)
        self.assertEqual(sr(self.d, "check").returncode, 1)              # the round failed
        self.passed_round()
        self.assertEqual(sr(self.d, "check").returncode, 0)              # a new round passed on this version

    def test_b_b_minutes_must_carry_the_open_rounds_review_line(self):
        self.measure_all()
        line1 = self.begin()
        old = self.evidence(line1, name="r1")
        self.assertEqual(self.close(old).returncode, 0)
        spec = self.d / "SPEC.md"
        spec.write_bytes(spec.read_bytes() + b" ")
        line2 = self.begin()
        self.assertNotEqual(line1, line2)
        before = self.ledger_bytes()
        p = self.close(old)                                               # minutes of the previous version
        self.assertEqual(p.returncode, 1)
        self.assertIn(line2, p.stderr)
        self.assertEqual(self.ledger_bytes(), before)
        self.assertEqual(self.ledger()["series"][-1]["rounds"][-1]["state"], "open")
        self.assertEqual(sr(self.d, "check").returncode, 1)

    def test_b_c_edit_between_begin_and_close_voids_the_round_and_it_counts(self):
        self.measure_all()
        line = self.begin()
        api = self.d / "SPEC-api.md"
        api.write_bytes(api.read_bytes() + b"!")
        p = self.close(self.evidence(line))
        self.assertEqual(p.returncode, 1)
        self.assertIn("VOID", p.stderr)
        rounds = self.ledger()["series"][-1]["rounds"]
        self.assertEqual([r["state"] for r in rounds], ["void"])
        self.assertEqual(sr(self.d, "check").returncode, 1)
        self.assertTrue(self.begin().startswith("REVIEW s1-r2 "))

    def test_close_voids_changed_spec_before_validating_the_minutes(self):
        self.measure_all()
        line = self.begin()
        files = self.evidence(line)
        spec = self.d / "SPEC.md"
        spec.write_bytes(spec.read_bytes() + b"!")
        files["astra"].write_text(line + "\nVERDICT: PASS\n")
        result = self.close(files)
        self.assertEqual(result.returncode, 1, result.stderr)
        self.assertIn("VOID s1-r1", result.stderr)
        round_record = self.ledger()["series"][-1]["rounds"][-1]
        self.assertEqual(round_record["state"], "void")
        self.assertFalse((self.d / ".gate" / "evidence").exists())

    def test_b_d_three_rounds_per_series_and_a_reasoned_new_series(self):
        """Fails on a kit without the ledger."""
        self.measure_all()
        for _ in range(3):
            line = self.begin()
            self.assertEqual(self.close(self.evidence(line, name=line.split()[1]), coder="guess").returncode, 1)
        before = self.ledger_bytes()
        p = sr(self.d, "begin")
        self.assertEqual(p.returncode, 1)                                 # no round 4 in a series
        self.assertIn("owner", p.stderr)
        (self.d / ".gate" / "council-round-4.md").write_text("VERDICT: PASS\n")   # a hand-made 4th round has no effect
        (self.d / ".gate" / "simulated-coder.txt").write_text("NONE\n")
        self.assertEqual(sr(self.d, "check").returncode, 1)
        (self.d / ".gate" / "council-round-4.md").unlink()
        (self.d / ".gate" / "simulated-coder.txt").unlink()
        self.assertEqual(sr(self.d, "begin", "--new-series", "  ").returncode, 2)   # a new series needs a reason
        self.assertEqual(self.ledger_bytes(), before)
        line = self.begin("--new-series", "owner answered OQ-M-01 and OQ-M-02 on 2026-01-15")
        self.assertTrue(line.startswith("REVIEW s2-r1 "))
        self.assertEqual(self.ledger()["series"][1]["reason"], "owner answered OQ-M-01 and OQ-M-02 on 2026-01-15")
        self.assertEqual(self.close(self.evidence(line, name="s2r1"), coder="guess").returncode, 1)
        for _ in range(2):
            line = self.begin()
            self.close(self.evidence(line, name=line.split()[1]), coder="guess")
        self.assertEqual(sr(self.d, "begin").returncode, 1)              # the new series has 3 rounds too

    def test_b_e_result_comes_from_flags_and_aliases_equal_the_council(self):
        self.measure_all()
        line = self.begin()
        files = self.evidence(line, body="VERDICT: PASS\nVERDICT: BLOCKED\nVERDICT: PASS\n")
        before = self.ledger_bytes()
        bad = [
            ["--verdict", "astra=pass", "--minutes", f"astra={files['astra']}"],                                   # missing fable
            ["--verdict", "astra=pass", "--verdict", "fable=pass", "--verdict", "argon=pass",
             "--minutes", f"astra={files['astra']}", "--minutes", f"fable={files['fable']}", "--minutes", f"argon={files['fable']}"],
            ["--verdict", "astra=pass", "--verdict", "astra=pass", "--verdict", "fable=pass",
             "--minutes", f"astra={files['astra']}", "--minutes", f"fable={files['fable']}"],                       # duplicate
            ["--verdict", "astra=PASSED", "--verdict", "fable=pass",
             "--minutes", f"astra={files['astra']}", "--minutes", f"fable={files['fable']}"],                       # not pass|fail
        ]
        for extra in bad:
            with self.subTest(extra=extra):
                p = sr(self.d, "close", "--coder", "none", "--coder-output", str(files["coder"]), *extra)
                self.assertEqual(p.returncode, 2, p.stderr)
                self.assertEqual(self.ledger_bytes(), before)
        files["astra"].write_text(line + "\nVERDICT: PASS\n" + blocker_block([
            {"quote": "Create (FR-AB-001)", "group": "permissions", "example": "A guest can create an order without approval."}]))
        p = self.close(files, astra="fail")                               # prose says PASS; the fail flag has a valid blocker
        self.assertEqual(p.returncode, 1)
        self.assertEqual(self.ledger()["series"][-1]["rounds"][-1]["state"], "fail")
        self.assertEqual(sr(self.d, "check").returncode, 1)

    def test_close_refuses_invalid_blocker_blocks_without_recording(self):
        self.measure_all()
        line = self.begin()
        files = self.evidence(line)
        before = self.ledger_bytes()
        for body, verdict, reason in (
            ("VERDICT: PASS\n", "pass", "BLOCKERS block is missing"),
            ("VERDICT: FAIL\n", "fail", "BLOCKERS block is missing"),
            ("```json BLOCKERS\n[\n```\n", "fail", "BLOCKERS is invalid JSON"),
            (blocker_block([]) * 2, "pass", "minutes must contain a single BLOCKERS block"),
            (blocker_block([{"quote": "Create", "group": "permissions", "example": "A guest can create an order."}]),
             "pass", "pass verdict requires an empty BLOCKERS array"),
        ):
            with self.subTest(body=body, verdict=verdict):
                files["astra"].write_text(line + "\n" + body)
                p = self.close(files, astra=verdict)
                self.assertEqual(p.returncode, 1, p.stderr)
                self.assertIn(f"minutes for astra: {reason}", p.stderr)
                self.assertIn("the round stays open", p.stderr)
                self.assertEqual(self.ledger_bytes(), before)
                self.assertEqual(self.ledger()["series"][-1]["rounds"][-1]["state"], "open")
                self.assertFalse((self.d / ".gate" / "evidence").exists())
        self.assertEqual(self.close(self.evidence(line)).returncode, 0)

    def test_fail_without_a_blocker_is_downgraded_and_recorded(self):
        self.measure_all()
        files = self.evidence(self.begin())
        p = self.close(files, astra="fail")
        self.assertEqual(p.returncode, 0, p.stderr)
        r = self.ledger()["series"][-1]["rounds"][-1]
        self.assertEqual(r["state"], "pass")
        self.assertEqual(r["verdicts"]["astra"], "pass")
        self.assertIn({"reason": "fail → pass: no valid BLOCKERS entry", "reviewer": "astra"}, r["suggestions"])
        minutes = next(e for e in r["evidence"] if e["role"] == "astra")
        self.assertEqual((self.d / minutes["path"]).read_bytes(), files["astra"].read_bytes().replace(b"\r\n", b"\n"))
        self.assertEqual(sr(self.d, "check").returncode, 0)

    def test_rejected_blockers_are_recorded_as_suggestions(self):
        (self.d / "SPEC-unlinked.md").write_text("Tax is rounded down per line.")
        self.measure_all()
        line = self.begin()
        files = self.evidence(line)
        entries = [
            {"quote": "Tax is rounded down per line.", "group": "money", "example": "1.95 rounds to 1 instead of 2."},
            {"quote": "Create (FR-AB-001)", "group": "wording", "example": "The titles differ."},
            {"quote": " \t ", "group": "permissions", "example": "  "},
        ]
        files["astra"].write_text(line + "\n" + blocker_block(entries))
        files["fable"].write_text(line + "\n" + blocker_block(entries[:1]))
        p = self.close(files, astra="fail", fable="fail")
        self.assertEqual(p.returncode, 0, p.stderr)
        r = self.ledger()["series"][-1]["rounds"][-1]
        self.assertEqual(r["verdicts"], {"astra": "pass", "fable": "pass"})
        rejected = {(s["reviewer"], s["index"]): s for s in r["suggestions"] if "index" in s}
        self.assertEqual(set(rejected), {("astra", 1), ("astra", 2), ("astra", 3), ("fable", 1)})
        self.assertEqual(rejected["astra", 1]["quote"], entries[0]["quote"])
        self.assertIn("quote not found", rejected["astra", 1]["reason"])
        self.assertIn("group must be", rejected["astra", 2]["reason"])
        self.assertIn("quote must be", rejected["astra", 3]["reason"])
        self.assertIn("example must be", rejected["astra", 3]["reason"])

    def test_valid_blocker_from_linked_chapter_keeps_fail_despite_whitespace_differences(self):
        api = self.d / "SPEC-api.md"
        api.write_text(api.read_text() + "Round tax per line.\n")
        self.measure_all()
        line = self.begin()
        files = self.evidence(line)
        files["astra"].write_text(line + "\n" + blocker_block([
            {"quote": "Round\ttax\nper\u00a0line.", "group": "money", "example": "Two half yen lines round to 2 instead of 1."},
            {"quote": "A quote from outside the bundle.", "group": "data", "example": "A saved order disappears."},
        ]))
        p = self.close(files, astra="fail")
        self.assertEqual(p.returncode, 1, p.stderr)
        r = self.ledger()["series"][-1]["rounds"][-1]
        self.assertEqual(r["state"], "fail")
        self.assertEqual(r["verdicts"]["astra"], "fail")
        self.assertEqual([s["index"] for s in r["suggestions"]], [2])
        self.assertEqual(sr(self.d, "check").returncode, 1)

    def test_b_f_writer_ids_are_exact_and_distinct(self):
        self.assertEqual(sr(self.d, "measure", "PRD", "--writer", "a1").returncode, 0)
        before = self.ledger_bytes()
        for bad in (" a1", "a1 ", "A1", "", "a b", "-a1"):
            with self.subTest(writer=bad):
                p = sr(self.d, "measure", "SRS", "--writer", bad)
                self.assertEqual(p.returncode, 2, p.stderr)
                self.assertEqual(self.ledger_bytes(), before)
        self.assertEqual(sr(self.d, "measure", "SRS", "--writer", "a2").returncode, 0)

    def test_b_g_measure_reads_only_its_own_document(self):
        d = self.repo / "docs" / "specs" / "new"
        d.mkdir()
        (d / "PRD.md").write_bytes(b"#" * 6000)
        p = sr(d, "measure", "PRD", "--writer", "w1")
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertEqual(json.loads(p.stdout)["bytes"], 6000)
        (d / "SRS.md").write_bytes(b"#" * 9000)
        self.assertEqual(sr(d, "measure", "SRS", "--writer", "w2").returncode, 0)

    def test_b_h_example_inside_a_longer_fence_is_refused_not_counted(self):
        spec = ("# SPEC\n" + "z" * 7900 + "\n````markdown\n```\n[example](SPEC-api.md)\n````\n").encode()
        spec += b"w" * (8053 - len(spec))
        (self.d / "SPEC.md").write_bytes(spec)
        (self.d / "SPEC-api.md").write_bytes(b"a" * 8014)
        p = sr(self.d, "measure", "SPEC", "--writer", "w-spec")
        self.assertEqual(p.returncode, 1)
        self.assertIn("SPEC-api.md", p.stderr)
        self.assertNotIn("16067", p.stdout + p.stderr)
        self.assertFalse((self.d / ".gate" / "ledger.json").exists())

    def test_b_j_regular_files_and_raw_byte_floor(self):
        (self.d / "SPEC-api.md").unlink()
        (self.d / "real-api.md").write_text("# API\n" + "y" * 8000 + "\n")
        os.symlink("real-api.md", self.d / "SPEC-api.md")
        p = sr(self.d, "measure", "SPEC", "--writer", "w-spec")
        self.assertEqual(p.returncode, 1)
        self.assertIn("symlink", p.stderr)
        for size, code in ((5120, 1), (5121, 0)):
            with self.subTest(size=size):
                (self.d / "PRD.md").write_bytes(b"#" * size)
                self.assertEqual(sr(self.d, "measure", "PRD", "--writer", "w-prd").returncode, code)


class Round2Ledger(GateBase):
    """Ledger design: integrity."""

    def passed(self):
        self.measure_all()
        return self.passed_round()

    @unittest.skipUnless(JS, "neither node nor bun installed")
    def test_gate_mode_never_answers_zero_without_a_passed_round(self):
        (self.d / "task-graph.json").write_text(json.dumps({"tasks": []}))
        p = gate_analyze(self.d, "--require-semantic", "--print-hash")
        self.assertEqual(p.returncode, 2, p.stdout + p.stderr)         # two modes in one call: refused, no hash printed
        self.assertEqual(p.stdout.strip(), "")
        self.assertNotEqual(gate_analyze(self.d, "--require-semantic").returncode, 0)
        self.measure_all()                                                # measured, but no round yet
        p = sr(self.d, "check")
        self.assertEqual(p.returncode, 1)
        self.assertIn("no review round", p.stderr)

    def test_concurrent_writes_keep_every_record(self):
        import threading
        import time
        mod = load("spec_review_under_test", "spec-review.py")
        orig = mod.load

        def slow(folder):
            led = orig(folder)
            if threading.current_thread().name == "prd":
                time.sleep(1.0)                                           # PRD has read the ledger and is about to write
            return led
        mod.load = slow
        codes = {}
        mod.print = lambda *a, **k: None                                  # keep the test output clean
        run = lambda doc, w: codes.__setitem__(doc, mod.main(["measure", str(self.d), doc, "--writer", w]))
        t1 = threading.Thread(target=run, args=("PRD", "p1"), name="prd")
        t2 = threading.Thread(target=run, args=("SRS", "s1"), name="srs")
        t1.start()
        time.sleep(0.3)
        t2.start()
        t1.join()
        t2.join()
        self.assertEqual(codes, {"PRD": 0, "SRS": 0})
        self.assertEqual(sorted(self.ledger()["docs"]), ["PRD", "SRS"])

    def test_a_ledger_missing_results_is_refused(self):
        self.passed()
        self.assertEqual(sr(self.d, "check").returncode, 0)
        good = self.ledger()

        def last(led):
            return led["series"][-1]["rounds"][-1]
        mutations = {
            "no evidence": lambda led: last(led).pop("evidence"),
            "no verdicts": lambda led: last(led).pop("verdicts"),
            "no coder": lambda led: last(led).pop("coder"),
            "unknown version": lambda led: led.__setitem__("version", "unknown"),
            "evidence of one reviewer missing": lambda led: last(led)["evidence"].pop(),
            "pass although the coder guessed": lambda led: last(led).__setitem__("coder", "guess"),
        }
        for name, mutate in mutations.items():
            with self.subTest(mutation=name):
                led = json.loads(json.dumps(good))
                mutate(led)
                (self.d / ".gate" / "ledger.json").write_text(json.dumps(led))
                p = sr(self.d, "check")
                self.assertEqual(p.returncode, 1, p.stdout)
                self.assertIn("malformed", p.stderr)
                self.assertEqual(sr(self.d, "begin").returncode, 2)       # writers refuse it too

    def test_records_of_the_dropped_stamp_command_are_refused(self):
        self.passed()
        (self.d / ".gate" / "review.json").write_text('{"documents": {}}')
        p = sr(self.d, "check")
        self.assertEqual(p.returncode, 1)
        self.assertIn("stamp", p.stderr)
        self.assertEqual(sr(self.d, "measure", "PRD", "--writer", "w-prd").returncode, 2)
        (self.d / ".gate" / "review.json").unlink()
        self.assertEqual(sr(self.d, "check").returncode, 0)

    def test_any_change_between_begin_and_close_voids_the_round(self):
        line1 = self.passed()
        old = {k: self.ev / f"{line1.split()[1]}-{k}.md" for k in ("coder", "astra", "fable")}
        line2 = self.begin()
        spec = self.d / "SPEC.md"
        spec.write_bytes(spec.read_bytes() + b" ")
        p = self.close(old)                                               # round-1 evidence, documents changed
        self.assertEqual(p.returncode, 1)
        self.assertIn("VOID", p.stderr)
        r2 = self.ledger()["series"][-1]["rounds"][-1]
        self.assertEqual(r2["state"], "void")                             # void at once, whatever was submitted
        self.assertNotIn("evidence", r2)                                  # nothing submitted for a void round is kept
        self.assertEqual(sorted(x.name for x in (self.d / ".gate" / "evidence").glob("s1-r2-*")), [])
        self.assertEqual(sr(self.d, "check").returncode, 1)
        self.assertTrue(self.begin().startswith("REVIEW s1-r3 "))         # the void round counted
        spec.write_bytes(spec.read_bytes() + b" ")                        # changed again while r3 is open, never closed
        p = sr(self.d, "begin")                                           # the next begin voids r3 (not "close it first") …
        self.assertEqual(p.returncode, 1)
        self.assertIn("no round 4", p.stderr)                             # … and the 3-round cap still holds
        self.assertEqual([r["state"] for r in self.ledger()["series"][0]["rounds"]], ["pass", "void", "void"])
        self.assertTrue(self.begin("--new-series", "owner answered").startswith("REVIEW s2-r1 "))
        self.assertIn("close it first", sr(self.d, "begin").stderr)       # open and unchanged → close it first

    def test_prd_srs_folder_of_the_config_is_measured_there(self):
        shared = self.repo / "docs" / "prd-srs" / "m"                    # GATE_YML: docs.prd_srs = docs/prd-srs
        shared.mkdir(parents=True)
        (self.d / "SRS.md").rename(shared / "SRS.md")
        p = sr(self.d, "measure", "SRS", "--existing", "--path", str(shared / "SRS.md"))
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertEqual(json.loads(p.stdout)["root"], "../../prd-srs/m/SRS.md")
        (self.repo / "elsewhere").mkdir()
        (self.repo / "elsewhere" / "SRS.md").write_text("s" * 9000)
        self.assertEqual(sr(self.d, "measure", "SRS", "--existing", "--path", str(self.repo / "elsewhere" / "SRS.md")).returncode, 2)
        shutil.copyfile(self.d / "SPEC.md", shared / "SPEC.md")
        self.assertEqual(sr(self.d, "measure", "SPEC", "--writer", "w", "--path", str(shared / "SPEC.md")).returncode, 2)
        self.assertEqual(sr(self.d, "measure", "PRD", "--writer", "w-prd").returncode, 0)
        self.assertEqual(sr(self.d, "measure", "SPEC", "--writer", "w-spec").returncode, 0)
        self.passed_round()
        p = sr(self.d, "check")
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertIn("prd-srs/m/SRS.md", p.stdout)


class Round3Ledger(GateBase):
    """Ledger design: reviewers and read-only check."""

    def test_reviewers_come_only_from_the_effective_config(self):
        self.measure_all()
        self.passed_round()
        good = self.ledger()

        def last(led):
            return led["series"][-1]["rounds"][-1]

        def drop_fable(led):
            last(led)["verdicts"].pop("fable")
            last(led)["evidence"] = [e for e in last(led)["evidence"] if e["role"] != "fable"]

        def add_argon(led):
            last(led)["verdicts"]["argon"] = "pass"
            last(led)["evidence"].append(dict(last(led)["evidence"][-1], role="argon"))
        mutations = {
            "one reviewer dropped from verdicts and evidence alike": drop_fable,
            "a reviewer not in the config added": add_argon,
            "version true instead of 1": lambda led: led.__setitem__("version", True),
            "round number true instead of 1": lambda led: last(led).__setitem__("n", True),
            "series number 1.0": lambda led: led["series"][-1].__setitem__("n", 1.0),
        }
        for name, mutate in mutations.items():
            with self.subTest(mutation=name):
                led = json.loads(json.dumps(good))
                mutate(led)
                (self.d / ".gate" / "ledger.json").write_text(json.dumps(led))
                p = sr(self.d, "check")
                self.assertEqual(p.returncode, 1, p.stdout)
                self.assertTrue("malformed" in p.stderr or "models.docs_council" in p.stderr, p.stderr)
        (self.d / ".gate" / "ledger.json").write_text(json.dumps(good))
        self.assertEqual(sr(self.d, "check").returncode, 0)                 # control: the untouched ledger
        y = self.repo / ".brief-to-merge.yml"                               # the config now names other reviewers:
        y.write_text(y.read_text().replace("vendors: [claude, codex]", "vendors: [claude, codex]\n  docs_council: [astra, opus]"))
        p = sr(self.d, "check")
        self.assertEqual(p.returncode, 1)                                   # the old round no longer has the required verdicts
        self.assertIn("models.docs_council", p.stderr)

    def test_check_only_reads(self):
        self.measure_all()
        self.passed_round()
        lock = self.d / ".gate" / "ledger.lock"
        lock.unlink()
        modes = {}
        for p in [self.d / ".gate", *(self.d / ".gate").rglob("*")]:
            modes[p] = p.stat().st_mode
        for p in sorted(modes, key=lambda x: -len(x.parts)):
            p.chmod(0o555 if p.is_dir() else 0o444)
        self.addCleanup(lambda: [p.chmod(m) for p, m in modes.items()])
        p = sr(self.d, "check")
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertFalse(lock.exists())                                     # reading created nothing


class Round4Ledger(GateBase):
    """Ledger design: void rounds and a changed council."""

    def council_close(self, line, aliases, name):
        files = {"coder": self.ev / f"{name}-coder.md"}
        files["coder"].write_text(f"{line}\nNONE\n")
        args = []
        for al in aliases:
            f = self.ev / f"{name}-{al}.md"
            f.write_text(f"{line}\nVERDICT: PASS\n" + blocker_block([]))
            args += ["--verdict", f"{al}=pass", "--minutes", f"{al}={f}"]
        return sr(self.d, "close", "--coder", "none", "--coder-output", str(files["coder"]), *args)

    def test_a_void_round_written_by_an_earlier_kit_does_not_block_the_last_pass(self):
        self.measure_all()
        line = self.begin()
        files = self.evidence(line, name="r1")
        spec = self.d / "SPEC.md"
        spec.write_bytes(spec.read_bytes() + b" ")
        self.assertEqual(self.close(files).returncode, 1)                  # void
        led = self.ledger()                                                 # rewrite r1 the way the earlier kit stored a void round
        r1 = led["series"][0]["rounds"][0]
        r1.pop("reason")
        r1.update(coder="none", verdicts={"astra": "pass", "fable": "pass"},
                  evidence=[{"role": k, "path": f".gate/evidence/s1-r1-{k}.md", "sha256": "0" * 64} for k in ("coder", "astra", "fable")])
        (self.d / ".gate" / "ledger.json").write_text(json.dumps(led))
        self.passed_round()                                                 # r2 passes
        p = sr(self.d, "check")
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertTrue(self.begin("--new-series", "upgrade: re-review on the new kit").startswith("REVIEW s2-r1 "))

    def test_after_a_council_change_a_new_series_lets_the_new_council_review(self):
        self.measure_all()
        self.passed_round()
        y = self.repo / ".brief-to-merge.yml"
        y.write_text(y.read_text().replace("vendors: [claude, codex]", "vendors: [claude, codex]\n  docs_council: [astra, opus]"))
        p = sr(self.d, "check")
        self.assertEqual(p.returncode, 1)                                   # reviewed by the old council: not enough now
        self.assertIn("new series", p.stderr)
        line = self.begin("--new-series", "council changed to astra + opus")
        self.assertTrue(line.startswith("REVIEW s2-r1 "))
        p = self.council_close(line, ["astra", "opus"], "s2r1")
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertEqual(sr(self.d, "check").returncode, 0)


class ChapterLinkCases(unittest.TestCase):
    """B-i: one case table through the three readers — spec-review.py, analyze.ts and inventory.ts — run on the SRS prefix.
    Each chapter carries its own requirement id, so the TS readers are observed through what they really read (the ids they report),
    not through a report field; a reader that fails or reports in another shape is a recorded mismatch, never a crash."""
    PREFIX = "SRS"

    def build(self, case):
        d = Path(tempfile.mkdtemp())
        self.addCleanup(rmtree, d)
        P = self.PREFIX
        sub = lambda x: x.replace("DOC", P)
        root = bytes.fromhex(case.get("root_prefix_hex", "")) + sub(case["root"]).encode("utf-8")
        if case.get("root_symlink"):
            (d / "real-root.md").write_bytes(root)
            os.symlink("real-root.md", d / f"{P}.md")
        else:
            (d / f"{P}.md").write_bytes(root)
        ids = {}
        for i, (n, t) in enumerate(sorted(case["files"].items())):
            ids[f"FR-CH{i}-001"] = sub(n)
            (d / sub(n)).write_text(sub(t) + f"\n- FR-CH{i}-001 chapter marker\n")
        for n, target in case.get("symlinks", {}).items():
            os.symlink(sub(target), d / sub(n))
        (d / "SPEC.md").write_text("# SPEC\n")
        (d / "task-graph.json").write_text('{"tasks": []}')
        return d, ids

    def readers(self, d: Path, ids: dict):
        def chapters_from_ids(found):
            return [ids[i] for i in found if i in ids]
        p = sr(d, "measure", self.PREFIX, "--writer", "w1")
        try:
            files = [Path(f).name for f in json.loads(p.stdout)["files"][1:]]
        except (ValueError, KeyError, TypeError):
            files = None
        yield "spec-review.py", p.returncode, files, p.stderr
        out = d / "analyze-out.json"
        p = subprocess.run([*ts_cmd("analyze.ts"), "--docs", str(d), "--out", str(out)], capture_output=True, text=True)
        try:
            files = chapters_from_ids([e["id"] for e in json.loads(out.read_text())["errors"] if e["check"] == "fr_no_task"])
        except (OSError, ValueError, KeyError, TypeError):
            files = None
        yield "analyze.ts", p.returncode, files, p.stderr
        p = subprocess.run([*ts_cmd("inventory.ts"), "--docs", str(d), "--no-run"], capture_output=True, text=True)
        try:
            files = chapters_from_ids([f["id"] for f in json.loads((d / ".verify" / "inventory.json").read_text())["frs"]])
        except (OSError, ValueError, KeyError, TypeError):
            files = None
        yield "inventory.ts", p.returncode, files, p.stderr

    def test_b_i_three_readers_agree_on_every_case(self):
        self.assertGreaterEqual(len(CHAPTER_CASES), 38)
        wrong = []
        for case in CHAPTER_CASES:
            d, ids = self.build(case)
            exp = {k: [n.replace("DOC", self.PREFIX) for n in v] for k, v in case["expect"].items()}
            for reader, code, files, err in self.readers(d, ids):
                if "refuse" in exp:
                    ok = code != 0 and files is None and all(n in err for n in exp["refuse"])
                else:
                    ok = files == exp["chapters"]
                if not ok:
                    wrong.append((reader, case["name"], code, files))
        per = {r: sum(1 for w in wrong if w[0] == r) for r in ("spec-review.py", "analyze.ts", "inventory.ts")}
        self.assertEqual(wrong, [], f"{len(wrong)} wrong of {3 * len(CHAPTER_CASES)} (reader x case) {per}")


def gate_analyze(d: Path, *extra):
    return subprocess.run([JS, str(SCRIPTS / "analyze.ts"), "--docs", str(d), *extra], capture_output=True, text=True)


@unittest.skipUnless(JS, "neither node nor bun installed")
class SpecGateAnalyzer(GateBase):
    TASK = {"id": "BE-P1-001", "type": "backend", "phase": "P1", "depends_on": [], "spec_section": "SPEC §1",
            "srs_refs": ["FR-AB-001"], "output_file": "a.ts"}

    def stamp_semantic(self):
        h = subprocess.run([JS, str(SCRIPTS / "analyze.ts"), "--docs", str(self.d), "--print-hash"], capture_output=True,
                           text=True).stdout.strip()
        (self.d / ".taskgraph").mkdir(exist_ok=True)
        (self.d / ".taskgraph" / "analyze-semantic.json").write_text(json.dumps({"inputs_hash": h, "gaps": [], "blocking": []}))

    def test_full_module_accepts_a_brief_symlink_within_the_repo(self):
        git(self.repo, "init", "-q")
        readme = self.repo / "README.md"
        readme.write_text("# Full module\nEstimated lines: 100\n")
        brief = self.d / "BRIEF.md"
        brief.symlink_to(os.path.relpath(readme, self.d))
        (self.d / "task-graph.json").write_text(json.dumps({"tasks": [self.TASK]}))
        self.measure_all()
        self.passed_round()
        p = sr(self.d, "check")
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertIn("SRS:", p.stdout)
        self.stamp_semantic()
        p = gate_analyze(self.d, "--require-semantic")
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        with tempfile.TemporaryDirectory() as outside:
            external = Path(outside) / "README.md"
            external.write_text(readme.read_text())
            brief.unlink()
            brief.symlink_to(external)
            self.assertIn("BRIEF.md points outside the repository", sr(self.d, "check").stderr)
            p = gate_analyze(self.d, "--require-semantic")
            self.assertEqual(p.returncode, 2, p.stdout + p.stderr)
            self.assertIn("BRIEF.md points outside the repository", p.stderr)

    def test_b_k_step_3_gate_reads_only_reviewed_files(self):
        (self.d / "task-graph.json").write_text(json.dumps({"source_docs": {"srs": "SRS.md", "spec": "SPEC.md"}, "tasks": [self.TASK]}))
        self.measure_all()
        self.passed_round()
        self.stamp_semantic()
        p = gate_analyze(self.d, "--require-semantic")
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)              # control: the reviewed SPEC
        (self.d / "alternate").mkdir()
        (self.d / "alternate" / "SPEC.md").write_text("# SPEC\n## 1. Create (FR-AB-001)\nanother version\n")
        (self.d / "task-graph.json").write_text(json.dumps({"source_docs": {"srs": "SRS.md", "spec": "alternate/SPEC.md"},
                                                            "tasks": [self.TASK]}))
        self.stamp_semantic()
        p = gate_analyze(self.d, "--require-semantic")
        self.assertEqual(p.returncode, 1, p.stdout + p.stderr)
        checks = [e["check"] for e in json.loads((self.d / ".taskgraph" / "analyze.json").read_text())["errors"]]
        self.assertIn("source_docs_not_reviewed", checks)
        p = gate_analyze(self.d, "--require-semantic", "--spec", str(self.d / "alternate" / "SPEC.md"))
        self.assertEqual(p.returncode, 2, p.stdout + p.stderr)
        (self.d / "task-graph.json").write_text(json.dumps({"source_docs": {"srs": "SRS.md", "spec": "SPEC.md"}, "tasks": [self.TASK]}))
        api = self.d / "SPEC-api.md"
        api.write_bytes(api.read_bytes() + b" ")                              # a chapter edited after the pass
        self.stamp_semantic()
        p = gate_analyze(self.d, "--require-semantic")
        self.assertEqual(p.returncode, 1)
        checks = [e["check"] for e in json.loads((self.d / ".taskgraph" / "analyze.json").read_text())["errors"]]
        self.assertIn("spec_not_reviewed", checks)
        self.assertIn("spec_file_not_reviewed", checks)


class SpecGateDocs(unittest.TestCase):
    def test_rule_wording_and_ledger_commands_in_the_steps(self):
        """Guards the wording of the step files and the ledger commands they name."""
        one = (KIT / "steps" / "1-spec.md").read_text(encoding="utf-8")
        self.assertIn("re-run the simulated coder (item 1) AND the council on the final version", one)
        self.assertIn("a separate subagent per step gives each step a fresh context", one)
        for cmd in ("spec-review.py measure", "spec-review.py begin", "spec-review.py close", "--new-series"):
            self.assertIn(cmd, one)
        self.assertNotIn("spec-review.py stamp", one)                  # the dropped command is only named as dropped
        self.assertIn("spec-review.py check", (KIT / "steps" / "2-taskgraph.md").read_text(encoding="utf-8"))
        self.assertIn("--require-semantic", (KIT / "steps" / "3-code.md").read_text(encoding="utf-8"))


def analyze_repo(spec: str, graph: dict) -> Path:
    d = Path(tempfile.mkdtemp())
    git(d, "init", "-q")
    (d / "SRS.md").write_text("# SRS\n- FR-AB-001 Create\n")
    (d / "SPEC.md").write_text(spec)
    (d / "task-graph.json").write_text(json.dumps(graph))
    return d


def run_analyze(d: Path, *extra):
    return subprocess.run([JS, str(SCRIPTS / "analyze.ts"), "--docs", str(d), "--out", str(d / "out.json"), *extra],
                          capture_output=True, text=True)


@unittest.skipUnless(JS, "neither node nor bun installed")
class AnalyzeRegressions(unittest.TestCase):
    TASK = {"id": "BE-P1-001", "type": "backend", "phase": "P1", "depends_on": [], "spec_section": "SPEC §1",
            "srs_refs": ["FR-AB-001"], "output_file": "a.ts"}

    def test_source_docs_outside_repo_exit_2(self):
        outside = Path(tempfile.mkdtemp())
        (outside / "SRS.md").write_text("# SRS\n- FR-AB-001 x\n")
        d = analyze_repo("# SPEC\n## 1. Create (FR-AB-001)\n", {"source_docs": {"srs": str(outside / "SRS.md"), "spec": "SPEC.md"},
                                                                   "tasks": [self.TASK]})
        try:
            p = run_analyze(d, "--print-hash")
            self.assertEqual(p.returncode, 2, p.stdout + p.stderr)
            self.assertIn("outside the repository", p.stderr)
            g = json.loads((d / "task-graph.json").read_text())
            g["source_docs"]["srs"] = "SRS.md"
            (d / "task-graph.json").write_text(json.dumps(g))
            self.assertEqual(run_analyze(d, "--print-hash").returncode, 0)   # control: inside the repo
        finally:
            rmtree(d)
            rmtree(outside)

    def test_section_merely_mentioning_restated_intent_still_needs_a_task(self):
        spec = "# SPEC\n## 1. Create (FR-AB-001)\n## 2. Save restated intent to audit log (FR-AB-001)\n"
        d = analyze_repo(spec, {"source_docs": {"srs": "SRS.md", "spec": "SPEC.md"}, "tasks": [self.TASK]})
        try:
            p = run_analyze(d)
            self.assertEqual(p.returncode, 1, p.stdout + p.stderr)
            errs = json.loads((d / "out.json").read_text())["errors"]
            self.assertIn(("spec_section_fr_no_task", "§2"), [(e["check"], e["id"]) for e in errs])
        finally:
            rmtree(d)


class MeasureRegressions(MeasureBase):
    def test_renames_count_like_the_running_gate(self):
        d = self.repo()
        self.commit(d, {"src/big.ts": 900})
        git(d, "checkout", "-q", "main")
        git(d, "merge", "-q", "--ff-only", "feat")
        git(d, "checkout", "-qb", "move")
        (d / "src/big.ts").rename(d / "lib-big.ts")
        with open(d / "lib-big.ts", "a") as f:
            f.write("extra\n")
        git(d, "add", "-A")
        git(d, "commit", "-qm", "move")
        p = subprocess.run([sys.executable, str(SCRIPTS / "measure-pr.py"), "main", "--repo", str(d)], capture_output=True, text=True)
        self.assertEqual((p.returncode, p.stdout.split()), (6, ["1801", "800"]))   # delete 900 + add 901, as with --no-renames


class DocRegressions(unittest.TestCase):
    def test_resume_dirty_task_owner_decides(self):
        text = (KIT / "steps" / "3-code.md").read_text(encoding="utf-8")
        section = text[text.index("## 3.8"):text.index("## 3.9")]
        for word in ("re-QA", "keep as-is", "re-run the task", "owner decides"):
            self.assertIn(word, section)


if __name__ == "__main__":
    unittest.main()
