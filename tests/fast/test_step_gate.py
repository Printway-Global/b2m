"""The step gate (scripts/step-gate.py): real ledger, real analyzer, real git worktrees."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

from tests.fast import test_package as kit
from tests.fast.support.isolated import fake_program, rmtree

GATE = kit.SCRIPTS / "step-gate.py"
TABLE = ("| Item | Section |\n|---|---|\n| Problem | 1 |\n| Target users | 1 |\n| Scope | 3 |\n| Core features | §3.1 |\n"
         "| Success criteria | 9 |\n| Constraints | none |\n| Context | 2 |\n")
BRIEF = ("# BRIEF\nMode: full\nEstimated lines: 300\n" + TABLE + "## 1. Goal\nStaff lose time.\n## 2. Current code\nNothing yet.\n"
         "## 3. Scope\n### 3.1 In scope\nCreate one.\n## 9. Acceptance criteria\nOne exists.\n")
TASKS = [{"id": "BE-P1-001", "type": "backend", "phase": "P1", "depends_on": [], "spec_section": "SPEC §1", "srs_refs": ["FR-AB-001"],
          "output_file": "src/a.ts", "edit_files": ["src/a.ts", "src/a.test.ts"]},
         {"id": "BE-P1-002", "type": "backend", "phase": "P1", "depends_on": [], "spec_section": "SPEC §1", "srs_refs": ["FR-AB-001"],
          "output_file": "src/b.ts", "open_questions": [{"id": "OQ-AB-01", "question": "Round?", "owner": "owner",
                                                          "group": "B (money)", "status": "open"}]},
         {"id": "BE-P1-003", "type": "backend", "phase": "P1", "depends_on": ["BE-P1-002"], "spec_section": "SPEC §1",
          "srs_refs": ["FR-AB-001"], "output_file": "src/c.ts"},
         {"id": "BE-P1-004", "type": "backend", "phase": "P1", "depends_on": [], "spec_section": "SPEC §1", "srs_refs": ["FR-AB-001"],
          "output_file": "src/d.ts"}]


class StepGateBase(kit.GateBase):
    """A fixture repository and the step-gate.py commands (test_step_hooks.py uses it too)."""

    def setUp(self):
        super().setUp()
        kit.git(self.repo, "init", "-q")
        self.brief = self.d / "BRIEF.md"
        self.brief.write_text(BRIEF)

    def gate(self, *args, rc=0, says="", cwd=None, env=None):
        p = subprocess.run([sys.executable, str(GATE), *args], cwd=cwd or self.repo, capture_output=True, text=True, env=env)
        self.assertEqual(p.returncode, rc, p.stdout + p.stderr)
        self.assertIn(says, p.stdout + p.stderr)
        return p.stdout + p.stderr

    def start(self, *tasks):
        self.gate("start", "docs/specs/m", *(x for t in tasks for x in ("--task", t)))

    def docs(self, doc, **kw):
        return self.gate("check", "--stage", "docs", "--doc", doc, **kw)

    def code(self, **kw):
        return self.gate("check", "--stage", "code", **kw)

    def done(self, **kw):
        return self.gate("check", "--stage", "done", **kw)

    def commit(self):
        kit.git(self.repo, "add", ".")
        kit.git(self.repo, "-c", "user.name=Fixture", "-c", "user.email=fixture@example.invalid", "commit", "-qm", "fixture")
        return subprocess.check_output(["git", "-C", self.repo, "rev-parse", "HEAD"], text=True).strip()

    def since(self, value):
        with open(self.repo / ".brief-to-merge.yml", "a") as f:
            f.write(f'gates: {{ since: "{value}" }}\n')

    def graph(self, tasks=TASKS):
        (self.d / "task-graph.json").write_text(json.dumps({"tasks": tasks}))
        kit.SpecGateAnalyzer.stamp_semantic(self)

    def ready(self):
        self.measure_all()
        self.passed_round()
        self.graph()


@unittest.skipUnless(kit.JS, "neither node nor bun installed")
class StepGate(StepGateBase):
    # ---- declaration
    def test_nothing_declared(self):
        self.code(rc=1, says="step-gate.py start")
        self.docs("PRD", rc=1)
        self.done()
        self.gate("pause", "waiting", rc=1)
        self.gate("status", says="declared: nothing")

    def test_bad_usage_is_not_a_missing_step(self):
        for args in (["start"], ["start", "."], ["start", "/"], ["start", ".brief-to-merge.yml"], ["start", "--no-spec", " "],
                     ["start", "docs/specs/m", "--no-spec", "x"], ["start", "--no-spec", "x", "--task", "T"],
                     ["check", "--stage", "docs"], ["check", "--stage", "code", "--doc", "PRD"]):
            with self.subTest(args):
                self.gate(*args, rc=2)
        with kit.tempfile.TemporaryDirectory() as outside:
            self.gate("status", rc=2, cwd=outside, says="not inside a git worktree")

    def test_declaration_is_per_worktree_and_never_committed(self):
        self.commit()
        self.start()
        other = self.repo / "other"
        kit.git(self.repo, "worktree", "add", "-q", str(other))
        self.gate("status", cwd=other, says="declared: nothing")
        self.gate("status", cwd=self.d, says="start docs/specs/m")
        status = subprocess.check_output(["git", "-C", self.repo, "status", "--porcelain"], text=True)
        self.assertEqual(status.split(), ["??", "other/"])

    def test_damaged_declaration_asks_for_a_new_start(self):
        self.start()
        state = self.repo / ".git" / "brief-to-merge-step.json"
        good = json.loads(state.read_text())
        for bad in ("{", "[]", json.dumps({**good, "feature": None}), json.dumps({**good, "tasks": "T"}),
                    json.dumps({**good, "no_spec": True}), json.dumps({**good, "no_spec": "x"}), json.dumps({**good, "paused": ""})):
            with self.subTest(bad):
                state.write_text(bad)
                self.done(rc=1, says="start")
        state.unlink()
        state.symlink_to(self.repo / "gone.json")                    # a broken link is not "nothing declared"
        self.done(rc=1, says="start")
        state.unlink()
        state.mkdir()
        self.code(rc=1, says="start")
        self.done(rc=1, says="start")

    def test_a_link_put_on_the_declared_folder_is_not_followed(self):
        self.ready()
        self.start("BE-P1-001")
        self.code()
        shutil.copytree(self.d, self.d.with_name("other"))
        rmtree(self.d)
        self.d.symlink_to("other")
        self.code(rc=1, says="docs/specs/m is a symbolic link")
        self.done(rc=1, says="docs/specs/m is a symbolic link")

    def test_pause_lets_the_turn_end_but_blocks_work_until_started_again(self):
        self.start("BE-P1-001")
        self.done(rc=1)
        self.gate("pause", "owner must answer OQ-1")
        self.done(says="owner must answer OQ-1")
        self.code(rc=1, says="start docs/specs/m --task BE-P1-001")
        self.docs("PRD", rc=1)

    def test_no_spec_allows_code_with_a_note_but_no_documents(self):
        self.gate("start", "--no-spec", "production is down")
        self.code(says="approved exception")
        self.done(says="approved exception")
        self.docs("PRD", rc=1)

    # ---- documents
    def test_documents_come_in_order(self):
        self.start()
        self.docs("PRD")
        self.docs("SRS", rc=1, says="measure docs/specs/m PRD")
        self.docs("SPEC", rc=1)
        kit.sr(self.d, "measure", "PRD", "--writer", "w-prd")
        self.docs("SRS")
        self.docs("SPEC", rc=1, says="SRS has no recorded size")
        kit.sr(self.d, "measure", "SRS", "--writer", "w-srs")
        self.docs("SPEC")

    def test_brief_needs_five_items_that_point_at_text(self):
        self.start()
        cases = {
            "no table": BRIEF.replace(TABLE, ""),
            "two tables": BRIEF.replace(TABLE, TABLE + "\n" + TABLE),
            "table only in a code block": BRIEF.replace(TABLE, f"```\n{TABLE}```\n"),
            "empty headings": BRIEF.replace("Staff lose time.", "").replace("Create one.", ""),
            "placeholders": BRIEF.replace("Staff lose time.", "<problem>").replace("Create one.", "<!-- later -->"),
            "unknown item": BRIEF.replace("| Context |", "| Budget |"),
            "repeated item": BRIEF.replace("| Context |", "| Scope |"),
            "missing sections": BRIEF.replace("| 9 |", "| 7 |").replace("§3.1", "8"),
            "two sections with one number": BRIEF + "## 1. Goal again\nText.\n",
            "six rows": BRIEF.replace("| Constraints | none |\n", ""),
            "table under an empty heading": BRIEF.replace(TABLE, "## 4. Inputs\n" + TABLE.replace("| 1 |", "| 4 |").replace("| 3 |", "| 4 |")
                                                       .replace("| §3.1 |", "| 4 |").replace("| 9 |", "| 4 |")),
            "empty file": "",
        }
        for name, text in cases.items():
            with self.subTest(name):
                self.brief.write_text(text)
                self.docs("PRD", rc=1, says="BRIEF.md")
        self.brief.write_text(BRIEF.replace("| 9 |", "| none |"))      # 5 of 7 left
        self.docs("PRD")

    def test_readme_is_enough_only_without_a_brief(self):
        self.start()
        readme = self.d / "README.md"
        readme.write_text("# Module\nStaff need this.\n")
        self.brief.write_text("# BRIEF\n")
        self.docs("PRD", rc=1)
        self.brief.unlink()
        self.docs("PRD")
        readme.write_text("# Module\n## Goal\n")
        self.docs("PRD", rc=1, says="no text")
        readme.unlink()
        self.docs("PRD", rc=1, says="no step 1 input")
        with kit.tempfile.NamedTemporaryFile("w", suffix=".md") as outside:
            readme.symlink_to(outside.name)
            self.docs("PRD", rc=1, says="symbolic link")

    def test_small_work_goes_from_brief_to_spec(self):
        self.start()
        small = BRIEF.replace("Mode: full", "Mode: small").replace("300", "100")
        self.brief.write_text(small)
        self.docs("SPEC")
        self.docs("PRD", rc=1, says="Mode: full")
        self.brief.write_text(small.replace(TABLE, ""))
        self.docs("SPEC", rc=1)
        self.brief.write_text(small.replace("100", "151"))
        self.docs("SPEC", rc=1, says="Estimated lines")
        self.brief.write_text(BRIEF)
        self.ready()
        self.start("BE-P1-001")
        self.code()
        self.brief.write_text(small)
        self.done(rc=1, says="Mode: small")                            # declared tasks do not skip the documents
        self.start()
        os.rename(self.d / "SPEC.md", self.repo / "SPEC.md")
        self.done(rc=1, says="Mode: small")                            # PRD.md and SRS.md were written in small mode

    def test_features_older_than_the_gate_need_no_table(self):
        self.brief.write_text("# BRIEF\nStaff lose time.\n")
        old = self.commit()
        self.start()
        self.docs("PRD", rc=1)
        self.since(old)
        self.docs("PRD")
        self.brief.unlink()
        self.docs("PRD")                                              # its PRD.md was there at gates.since: adopted
        self.ready()
        self.start("BE-P1-001")
        self.code()                                                   # adopted module: documents recorded, no brief
        shutil.copytree(self.d, self.d.with_name("new"))
        self.gate("start", "docs/specs/new", "--task", "BE-P1-001")
        self.code(rc=1, says="no step 1 input")

    def test_documents_written_after_the_gate_follow_the_order_even_in_an_old_folder(self):
        for doc in ("PRD", "SRS", "SPEC", "SPEC-api"):
            os.rename(self.d / f"{doc}.md", self.repo / f"{doc}.md")
        self.brief.unlink()
        (self.d / "README.md").write_text("# Module\nStaff need this.\n")
        old = self.commit()
        self.since(old)
        os.rename(self.repo / "SRS.md", self.d / "SRS.md")
        kit.sr(self.d, "measure", "SRS", "--writer", "w-srs")
        self.start()
        self.done(rc=1, says="SRS comes after PRD")
        self.docs("SRS", rc=1)

    def test_an_old_document_deleted_since_is_no_evidence(self):
        self.brief.unlink()
        old = self.commit()
        self.since(old)
        for doc in ("PRD", "SRS", "SPEC", "SPEC-api"):
            (self.d / f"{doc}.md").unlink()
        (self.d / "notes.txt").write_text("x")
        self.start()
        self.done(rc=1, says="no step 1 input")

    def test_an_old_prd_excuses_neither_the_mode_nor_a_folder_in_its_place(self):
        self.brief.unlink()
        for doc in ("SRS", "SPEC", "SPEC-api"):
            (self.d / f"{doc}.md").unlink()
        self.since(self.commit())
        kit.sr(self.d, "measure", "PRD", "--writer", "w-prd")
        self.start()
        self.done()
        self.brief.write_text(BRIEF.replace("Mode: full", "Mode: small").replace("300", "100"))
        self.done(rc=1, says="Mode: small")
        self.brief.unlink()
        (self.d / "PRD.md").unlink()
        (self.d / "PRD.md").mkdir()
        (self.d / "PRD.md" / "x").write_text("x")
        self.done(rc=1, says="no step 1 input")

    def test_no_file_or_folder_the_gate_reads_may_be_a_link(self):
        self.ready()
        self.start("BE-P1-001")
        self.code()
        outside = Path(tempfile.mkdtemp())
        self.addCleanup(rmtree, outside)
        (self.repo / "copy").mkdir()
        cases = {"inside the repository": lambda p: self.repo / "copy" / p.name, "outside": lambda p: outside / p.name,
                 "broken": lambda p: outside / "gone"}
        for rel in ("PRD.md", "SPEC.md", "SPEC-api.md", "BRIEF.md", ".gate/ledger.json", "task-graph.json", ".taskgraph/analyze-semantic.json"):
            path = self.d / rel
            for kind, target in cases.items():
                with self.subTest(rel=rel, kind=kind):
                    keep = target(path)
                    if kind != "broken":
                        shutil.copy2(path, keep)
                    os.rename(path, self.repo / "copy" / ("moved-" + path.name))
                    path.symlink_to(keep)
                    self.code(rc=1, says=f"docs/specs/m/{rel} is a symbolic link")
                    self.done(rc=1, says="symbolic link")
                    path.unlink()
                    os.rename(self.repo / "copy" / ("moved-" + path.name), path)
                    self.code()
        os.rename(self.repo / "docs", self.repo / "real-docs")                      # a parent folder that is a link
        (self.repo / "docs").symlink_to("real-docs")
        self.code(rc=1, says="docs is a symbolic link")
        self.done(rc=1, says="docs is a symbolic link")
        (self.repo / "docs").unlink()
        os.rename(self.repo / "real-docs", self.repo / "docs")
        self.code()

    def test_a_folder_declared_through_a_link_is_refused(self):
        self.ready()
        outside = Path(tempfile.mkdtemp())
        self.addCleanup(rmtree, outside)
        (self.repo / "alias").symlink_to(Path("docs/specs/m"))                      # the folder itself, a parent, from outside
        (self.repo / "d2").symlink_to("docs")
        (outside / "m").symlink_to(self.d)
        (outside / "root").symlink_to(self.repo)                                      # a link that is the repository folder
        for typed, says in (("alias", "alias is a symbolic link"), ("d2/specs/m", "d2 is a symbolic link"),
                            (str(outside / "m"), "through a symbolic link"), (str(outside / "root" / "docs/specs/m"), "through the symbolic link")):
            with self.subTest(typed):
                self.assertTrue((self.repo / typed).is_dir())                         # a link that works, also on Windows (it follows no "/")
                self.gate("start", typed, "--task", "BE-P1-001", rc=1, says=says)
        self.start("BE-P1-001")
        self.code()

    def test_paths_in_the_ledger_are_checked_where_the_reader_opens_them(self):
        self.ready()
        self.start("BE-P1-001")
        self.code()
        ledger = self.d / ".gate" / "ledger.json"
        good = ledger.read_text()
        outside = Path(tempfile.mkdtemp())
        self.addCleanup(rmtree, outside)
        (outside / "PRD.md").write_bytes((self.d / "PRD.md").read_bytes())
        led = json.loads(good)
        led["docs"]["PRD"]["root"] = str(outside / "PRD.md")                       # an absolute path outside the repository
        ledger.write_text(json.dumps(led))
        self.code(rc=1, says="lies outside the repository")
        self.done(rc=1, says="lies outside the repository")
        led["docs"]["PRD"]["root"] = str(self.d / "PRD.md")                         # absolute, even to the file the reader would open
        ledger.write_text(json.dumps(led))
        self.code(rc=1, says="lies outside the repository")
        ledger.write_text(good)
        ev = json.loads(good)["series"][-1]["rounds"][-1]["evidence"][0]["path"]   # a link only the ledger names
        path = Path(os.path.normpath(self.d / ev))
        os.rename(path, self.repo / "moved")
        path.symlink_to(self.repo / "moved")
        self.code(rc=1, says=f"{path.relative_to(self.repo).as_posix()} is a symbolic link")
        path.unlink()
        os.rename(self.repo / "moved", path)
        self.code()

    def test_a_prd_in_docs_prd_srs_recorded_with_dots_still_passes(self):
        shared = self.repo / "docs" / "prd-srs"
        shared.mkdir()
        os.rename(self.d / "PRD.md", shared / "PRD.md")
        p = kit.sr(self.d, "measure", "PRD", "--writer", "w-prd", "--path", str(shared / "PRD.md"))
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertTrue(self.ledger()["docs"]["PRD"]["root"].startswith("../"))
        for doc, w in (("SRS", "w-srs"), ("SPEC", "w-spec")):
            self.assertEqual(kit.sr(self.d, "measure", doc, "--writer", w).returncode, 0)
        self.passed_round()
        self.graph()
        self.start("BE-P1-001")
        self.code()
        self.done()

    def test_the_config_is_checked_where_the_reader_finds_it_above_the_repository(self):
        self.ready()
        top = Path(tempfile.mkdtemp()).resolve()          # the gate prints the real path, the temporary folder can be a short one (RUNNER~1)
        self.addCleanup(rmtree, top)
        old, self.repo = self.repo, top / "repo"
        os.rename(old, self.repo)
        self.addCleanup(os.rename, self.repo, old)
        self.d = self.repo / "docs" / "specs" / "m"
        os.rename(self.repo / ".brief-to-merge.yml", top / "real.yml")
        (top / ".brief-to-merge.yml").symlink_to(top / "real.yml")
        self.start("BE-P1-001")
        self.code(rc=1, says=f"{top / '.brief-to-merge.yml'} is a symbolic link")
        (top / ".brief-to-merge.yml").unlink()
        os.rename(top / "real.yml", top / ".brief-to-merge.yml")
        self.code()

    def test_a_markdown_link_the_gate_does_not_read_is_left_alone(self):
        self.ready()
        self.start("BE-P1-001")
        outside = Path(tempfile.mkdtemp())
        self.addCleanup(rmtree, outside)
        (outside / "notes.md").write_text("# Notes\n")
        (self.d / "personal.md").symlink_to(outside / "notes.md")
        (self.d / "SPEC-old.md").symlink_to(outside / "gone.md")                   # not linked from SPEC.md
        self.code()
        self.done()

    def test_an_old_file_with_the_folder_name_is_not_an_old_feature(self):
        os.rename(self.d, self.repo / "m")
        self.d.write_text("a file, not a feature folder\n")
        old = self.commit()
        self.d.unlink()
        os.rename(self.repo / "m", self.d)
        self.brief.write_text("# BRIEF\nStaff lose time.\n")
        self.since(old)
        self.start()
        self.docs("PRD", rc=1, says="Item | Section")

    def test_a_commit_missing_from_a_full_clone_is_wrong_config_but_a_shallow_clone_cannot_check(self):
        old = self.commit()
        (self.repo / "later").write_text("x\n")
        self.commit()
        shallow = self.repo.parent / (self.repo.name + "-shallow")
        subprocess.run(["git", "clone", "-q", "--depth", "1", f"file://{self.repo}", str(shallow)], check=True)
        self.addCleanup(rmtree, shallow)
        with open(shallow / ".brief-to-merge.yml", "a") as f:
            f.write(f'gates: {{ since: "{old}" }}\n')
        self.gate("start", "docs/specs/m", cwd=shallow)
        self.gate("check", "--stage", "docs", "--doc", "PRD", cwd=shallow, rc=2, says="shallow")
        blob = subprocess.check_output(["git", "-C", shallow, "rev-parse", "HEAD:later"], text=True).strip()
        with open(shallow / ".brief-to-merge.yml", "a") as f:
            f.write("")
        yml = (shallow / ".brief-to-merge.yml").read_text().replace(old, blob)
        (shallow / ".brief-to-merge.yml").write_text(yml)
        self.gate("check", "--stage", "docs", "--doc", "PRD", cwd=shallow, rc=1, says="not a commit")
        self.since("a" * 40)
        self.start()
        self.docs("PRD", rc=1, says="not a commit")

    def test_gates_config_errors(self):
        self.start()
        yml = self.repo / ".brief-to-merge.yml"
        good = yml.read_text()
        for line, rc in (('gates: { since: "main" }', 1), ("gates: { since: null }", 1), ("gates: { steps: block }", 0), ("gates: { steps: on }", 1), ("gates:", 1),
                         ("gates: []", 1), ("gates: {}", 0), (f'gates: {{ since: "{"a" * 40}" }}', 1)):
            with self.subTest(line):
                yml.write_text(good + line + "\n")
                self.docs("PRD", rc=rc)

    # ---- code and done
    def test_code_needs_review_analyzer_and_ready_tasks(self):
        self.start("BE-P1-001")
        self.code(rc=1, says="spec gate is not passed")
        self.measure_all()
        self.passed_round()
        self.code(rc=1, says="task-graph.json")
        self.graph()
        self.assertNotIn("NOTE", self.code())
        self.start("BE-P1-001", "BE-P1-004")
        self.code(says="BE-P1-004 has no edit_files")
        for task, says in (("BE-P1-002", "OQ-AB-01"), ("BE-P1-003", "BE-P1-002"), ("BE-P1-009", "not in task-graph.json")):
            with self.subTest(task):
                self.start("BE-P1-001", task)
                self.code(rc=1, says=says)
        self.start()
        self.code(rc=1, says="no task declared")
        self.brief.write_text("# BRIEF\n")
        self.start("BE-P1-001")
        self.code(rc=1, says="BRIEF.md")

    def test_any_edit_after_the_review_closes_the_code_step_until_reviewed_again(self):
        self.ready()
        self.start("BE-P1-001")
        self.code()
        spec = self.d / "SPEC-api.md"
        spec.write_text(spec.read_text() + "more\n")
        self.code(rc=1, says="CHANGED SINCE REVIEW")
        self.passed_round("--new-series", "API text changed")
        self.code(rc=1, says="semantic_stale")
        self.graph()
        self.code()

    def test_done_looks_only_at_steps_that_were_begun(self):
        for doc in ("PRD", "SRS", "SPEC", "SPEC-api"):
            os.rename(self.d / f"{doc}.md", self.repo / f"{doc}.md")
        self.start()
        self.done()
        for doc in ("PRD", "SRS", "SPEC"):
            for name in (doc, "SPEC-api") if doc == "SPEC" else (doc,):
                os.rename(self.repo / f"{name}.md", self.d / f"{name}.md")
            self.done(rc=1, says=f"{doc} written but not measured")
            kit.sr(self.d, "measure", doc, "--writer", f"w-{doc}")
            if doc != "SPEC":
                self.done()
        self.done(rc=1, says="spec gate")
        self.passed_round()
        self.done()
        (self.d / "task-graph.json").write_text(json.dumps({"tasks": TASKS}))
        self.done(rc=1, says="semantic_missing")
        self.graph()
        self.done()
        self.start("BE-P1-002")
        self.done(rc=1, says="not ready")

    def test_done_checks_the_input_and_the_order_of_measured_documents(self):
        self.start()
        kit.sr(self.d, "measure", "SRS", "--writer", "w-srs")
        self.done(rc=1, says="SRS comes after PRD")
        kit.sr(self.d, "measure", "PRD", "--writer", "w-prd")
        self.brief.unlink()
        self.done(rc=1, says="no step 1 input")

    def test_check_writes_nothing_in_the_repository(self):
        self.ready()
        self.start("BE-P1-001")
        before = {p: p.read_bytes() for p in self.repo.rglob("*") if p.is_file()}
        self.code()
        self.done()
        self.gate("status")
        self.assertEqual({p: p.read_bytes() for p in self.repo.rglob("*") if p.is_file()}, before)

    def test_damaged_evidence_is_missing_but_a_broken_tool_is_cannot_check(self):
        self.ready()
        self.start("BE-P1-001")
        tools = self.repo / "tools"
        tools.mkdir()
        if os.name == "nt":                                 # git.exe looks for its parts next to itself: no link, its own folder
            env = {**os.environ, "PATH": f"{tools};{Path(shutil.which('git')).parent}"}
        else:
            for name in ("git", "python3"):
                (tools / name).symlink_to(shutil.which(name))
            env = {**os.environ, "PATH": str(tools)}
        self.code(rc=2, env=env, says="needs bun or Node")
        fake_program(tools, "node", "import sys\nsys.exit('crashed')\n")
        self.code(rc=2, env=env, says="does not run")
        graph = self.d / "task-graph.json"
        good = graph.read_text()
        for bad in ("null", "[]", '"x"'):
            with self.subTest(bad):
                graph.write_text(bad)
                self.code(rc=1)
                self.done(rc=1)
        graph.write_text(json.dumps({"tasks": [None, *TASKS]}))       # stamped as current: only the structure is wrong
        kit.SpecGateAnalyzer.stamp_semantic(self)
        self.code(rc=1, says="task_invalid")
        self.start()
        self.done(rc=1, says="task_invalid")
        graph.write_text(good)
        self.start("BE-P1-001")
        ledger = self.d / ".gate" / "ledger.json"
        data = json.loads(ledger.read_text())
        data["series"][0]["rounds"][0]["evidence"][0]["role"] = 7
        ledger.write_text(json.dumps(data))
        self.code(rc=1)
        ledger.write_text("{")
        self.code(rc=1, says="ledger")
        ledger.unlink()
        ledger.mkdir()
        (ledger / "x").write_text("x")
        self.code(rc=1)
        self.done(rc=1)


class GatesConfig(unittest.TestCase):
    cc = kit.Defaults.cc

    def errors(self, line):
        good = kit.GATE_YML.read_text()
        eff, errors = self.cc.effective(good + line + "\n")
        return eff["gates"]["since"], [e for e in errors if "gates" in e]

    def test_since_is_one_commit_or_an_error(self):
        commit = "a" * 40
        self.assertEqual(self.errors(""), (None, []))
        self.assertEqual(self.errors("gates: {}"), (None, []))
        self.assertEqual(self.errors(f'gates: {{ since: "{commit}" }}'), (commit, []))
        for line in ('gates: { since: "main" }', "gates: { since: null }", f'gates: {{ since: "{commit.upper()}" }}',
                     "gates: { other: 1 }", "gates:", "gates: []"):
            with self.subTest(line):
                since, errors = self.errors(line)
                self.assertIsNone(since)
                self.assertTrue(errors)

    def test_steps_is_off_warn_or_block(self):
        steps = lambda line: self.cc.effective(kit.GATE_YML.read_text() + line + "\n")
        self.assertEqual(steps("")[0]["gates"]["steps"], "off")
        for level in ("off", "warn", "block"):
            eff, errors = steps(f"gates: {{ steps: {level} }}")
            self.assertEqual((eff["gates"]["steps"], [e for e in errors if "gates" in e]), (level, []))
        for bad in ("on", "true", "null", "[block]", "Block"):
            with self.subTest(bad):
                eff, errors = steps(f"gates: {{ steps: {bad} }}")
                self.assertEqual(eff["gates"]["steps"], "off")
                self.assertTrue([e for e in errors if "gates.steps" in e])


@unittest.skipUnless(kit.JS, "neither node nor bun installed")
class EditFiles(unittest.TestCase):
    def test_list_is_exact_and_old_graphs_stay_valid(self):
        good = {k: v for k, v in TASKS[0].items() if k != "edit_files"}
        for value, ok in ((None, True), (["src/a.ts"], True), (["src/a.ts", "a b.md"], True), ([], False), ("src/a.ts", False), (["src/a.ts", "C:/src/a.ts"], False), (["src/a.ts", "src/a\x00.ts"], False), (["src/a.ts", "src/a\x7f.ts"], False), (["src/a.ts", "src/[ab].ts"], False),
                          (["src/b.ts"], False), *((["src/a.ts", bad], False) for bad in
                                                   ("/x", "../x", "./x", "a//b", "src/", "src/*.ts", "", " x", "a\\b", 1, None))):
            with self.subTest(value):
                task = good if value is None else {**good, "edit_files": value}
                d = kit.analyze_repo("# SPEC\n## 1. Create (FR-AB-001)\n", {"tasks": [task]})
                self.addCleanup(rmtree, d)
                p = kit.run_analyze(d)
                self.assertEqual((p.returncode, "edit_files_invalid" in p.stdout), (0, False) if ok else (1, True), p.stdout + p.stderr)

    def test_a_graph_that_is_not_an_object_is_refused_as_input(self):
        for bad in ("null", "[]", '"x"', "1"):
            with self.subTest(bad):
                d = kit.analyze_repo("# SPEC\n## 1. Create (FR-AB-001)\n", {})
                self.addCleanup(rmtree, d)
                (d / "task-graph.json").write_text(bad)
                p = kit.run_analyze(d)
                self.assertEqual(p.returncode, 2, p.stdout + p.stderr)
                self.assertIn("must be a JSON object", p.stderr)
        for tasks in ([None, TASKS[0]], [[], TASKS[0]], ["BE-P1-001", TASKS[0]]):
            with self.subTest(tasks):
                d = kit.analyze_repo("# SPEC\n## 1. Create (FR-AB-001)\n", {"tasks": tasks})
                self.addCleanup(rmtree, d)
                p = kit.run_analyze(d)
                self.assertEqual(p.returncode, 1, p.stdout + p.stderr)
                self.assertIn("task_invalid", p.stdout)


if __name__ == "__main__":
    unittest.main()
