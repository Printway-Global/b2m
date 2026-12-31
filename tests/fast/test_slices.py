"""Exercise the slice ledger through its CLI in disposable Git repositories."""
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest


SCRIPT = Path(__file__).resolve().parents[2] / "skills/brief-to-merge/scripts/slices.py"


class SliceCLI(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.repo = Path(tmp.name)
        self.module = self.repo / "module"
        self.module.mkdir()
        self.ledger = self.module / ".product-dev-team/slices.json"
        self.git("init", "-q", "-b", "main")
        self.git("config", "user.email", "test@example.invalid")
        self.git("config", "user.name", "Slice Test")
        self.git("config", "commit.gpgsign", "false")
        self.write(".gitignore", ".product-dev-team/\nminutes.txt\n")
        self.config()
        self.graph()
        self.commit("base")
        self.git("checkout", "-qb", "feature")

    def write(self, name, content):
        path = self.repo / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")

    def config(self, mode="slices", gate="true"):
        self.write(".brief-to-merge.yml", f"pr:\n  mode: {mode}\nreview:\n  gate_reads_slices: {gate}\n")

    def graph(self, dependencies=None):
        dependencies = dependencies or {}
        tasks = [{"id": t, "depends_on": dependencies.get(t, []), "output_file": t + ".py"} for t in "ABCDE"]
        self.write("module/task-graph.json", json.dumps({"tasks": tasks}))

    def git(self, *args):
        result = subprocess.run(["git", "-C", self.repo, *args], capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        return result.stdout.strip()

    def head(self):
        return self.git("rev-parse", "HEAD")

    def commit(self, message, **files):
        for path, content in files.items():
            self.write(path, content)
        self.git("add", "-A")
        self.git("commit", "-qm", message)
        return self.head()

    def cli(self, command, *args, code=0):
        result = subprocess.run([sys.executable, SCRIPT, command, self.module, *args],
                                cwd=self.module, text=True, capture_output=True)
        self.assertEqual(result.returncode, code, result.stdout + result.stderr)
        return result.stdout + result.stderr

    def init(self):
        self.cli("init", "--base", "main")

    def begin(self, *args, code=0):
        return self.cli("begin", "--suite-green", self.head(), *args, code=code)

    def close(self, review, verdict="pass", *, reviewer=None, args=(), code=0):
        minutes = self.repo / "minutes.txt"
        minutes.write_text(f"\n{review.splitlines()[0]}\nVERDICT: {(reviewer or verdict).upper()}\n")
        self.cli("close", "--verdict", verdict, "--minutes", str(minutes), *args, code=code)
        return hashlib.sha256(minutes.read_bytes().replace(b"\r\n", b"\n")).hexdigest()

    def slice(self, task, path=None):
        self.commit(task, **{path or task + ".py": task + "\n"})
        self.close(self.begin("--tasks", task))

    def merge(self, path, content, manual=None):
        self.git("checkout", "-q", "main")
        self.commit("main update", **{path: content})
        self.git("checkout", "-q", "feature")
        self.git("merge", "--no-ff", "--no-commit", "main")
        if manual:
            self.write(*manual)
        self.commit("sync main")

    def check(self, code=0, args=()):
        return self.cli("check", "--suite-green", self.head(), *args, code=code)

    def log(self, *names):
        path = self.module / ".product-dev-team/suite.log"
        path.write_text("".join(f"{n} (m.T.{n}) ... ok\n" for n in names), encoding="utf-8")
        return "--suite-log", str(path)

    def read(self):
        return json.loads(self.ledger.read_text())

    def test_two_slices_clean_sync_join_and_uncovered_commit(self):
        self.init()
        self.slice("A")
        self.slice("B")
        self.merge("main.py", "new upstream file\n")
        self.assertIn("sync clean", self.cli("sync"))
        self.assertIn("join pass", self.begin("--join"))
        self.assertIn("SLICES OK " + self.head(), self.check())
        self.merge("main.py", "another update\n")
        self.cli("sync")
        self.assertIn("grade B: a human clicks Merge", self.check())
        before = self.ledger.read_bytes()
        self.assertIn("| slice 2 | 1 | B | pass | 1 |", self.cli("report"))
        self.assertEqual(before, self.ledger.read_bytes())
        self.commit("uncovered", **{"extra.py": "extra\n"})
        self.assertIn("Unreviewed commits", self.check(1))
        review = self.begin("--fix")
        self.assertIn("REVIEW fix r1", review)
        self.assertIn("Counted slices: 2", review)
        self.close(review)
        self.check()
        self.assertIn("| fix | 1 |  | pass | 1 |", self.cli("report"))
        # The fallback slice owns the repair file for future syncs.
        self.merge("extra.py", "extra\n")
        self.assertIn("sync pending", self.cli("sync"))
        self.assertIn("Counted slices: 2", self.begin())

    def test_fix_rounds_before_join_keep_void_scope_and_charge_existing_slices(self):
        self.init()
        self.begin("--fix", code=1)
        self.slice("A")
        self.slice("B")
        self.begin("--fix", code=1)
        baseline = self.head()
        self.commit("large fix", **{"large.py": "line\n" * 801})
        before = self.ledger.read_bytes()
        self.begin("--fix", code=6)
        self.assertEqual(before, self.ledger.read_bytes())
        (self.repo / "large.py").unlink()
        self.commit("small fix", **{"A.py": "fixed A\n", "B.py": "fixed B\n"})
        review = self.begin("--fix")
        self.assertIn("Counted slices: 1, 2", review)
        self.commit("update open fix", **{"A.py": "updated A\n"})
        review = self.begin()
        self.assertIn(f"REVIEW fix r2 {baseline}..{self.head()}", review)
        self.assertIn('Files: ["A.py", "B.py"]', review)
        self.close(review, "fail")
        baseline = self.head()
        self.commit("address blocker", **{"A.py": "resolved A\n"})
        review = self.begin()
        self.assertIn(f"REVIEW fix r3 {baseline}..{self.head()}", review)
        self.assertIn('Files: ["A.py"]', review)
        self.close(review)
        self.slice("C")
        self.close(self.begin("--join"))
        self.check()
        report = self.cli("report")
        self.assertIn("| slice 1 | 1 | A | pass | 4 |", report)
        # Both slices own the files from the repair they reviewed together.
        self.assertIn("| slice 2 | 1 | B | pass | 4 |", report)
        self.commit("another A fix", **{"A.py": "one more fix\n"})
        self.assertIn("Review limit reached for slices [1, 2]", self.begin("--fix", code=1))

    def test_oversize_sync_keeps_ledger_unchanged(self):
        self.init()
        self.slice("A")
        self.merge("upstream.py", "main\n", ("large.py", "line\n" * 801))
        self.assertIn("Record merges from main", self.begin("--fix", code=1))
        before = self.ledger.read_bytes()
        self.assertIn("801 lines exceeds cap 800", self.cli("sync", code=6))
        self.assertEqual(before, self.ledger.read_bytes())

    def test_malformed_config_returns_input_error_without_traceback(self):
        self.write(".brief-to-merge.yml", 'pr: "unclosed\n')
        result = self.cli("init", "--base", "main", code=2)
        self.assertIn(".brief-to-merge.yml: unterminated quote", result)
        self.assertNotIn("Traceback", result)
        self.assertFalse(self.ledger.exists())

    def test_cap_and_slice_limit(self):
        self.init()
        self.commit("oversize", **{"big.py": "line\n" * 801})
        self.assertIn("801", self.begin("--tasks", "A", code=6))
        self.assertEqual(self.read()["ranges"], [])
        self.commit("trim one", **{"big.py": "line\n" * 800})
        self.close(self.begin("--tasks", "A"))
        for task in "BCD":
            self.slice(task)
        self.commit("fifth", **{"E.py": "e\n"})
        self.assertIn("Maximum", self.begin("--tasks", "E", code=1))

    def test_next_slice_cannot_begin_before_prior_pass(self):
        self.init()
        self.commit("first", **{"A.py": "a\n"})
        review = self.begin("--tasks", "A")
        self.commit("premature", **{"B.py": "b\n"})
        self.assertIn("Continue", self.begin("--tasks", "B", code=1))
        self.close(review, code=1)
        self.assertEqual(self.read()["ranges"][0]["rounds"][0]["result"], "void")
        retry = self.begin()
        self.assertIn('"A.py", "B.py"', retry)
        self.assertIn("r2 " + review.split()[3].split("..")[0], retry)

    def test_round_charges_reopen_slice_until_limit(self):
        self.init()
        self.write("A-only.py", "belongs only to A\n")
        self.slice("A")
        self.commit("B", **{"B.py": "b\n"})
        self.close(self.begin("--tasks", "B"), "fail")
        self.assertIn("Commit changes", self.begin(code=1))
        for i in range(2, 5):
            self.commit("fix both", **{"A.py": f"{i}\n", "B.py": f"{i}\n"})
            review = self.begin()
            self.assertIn("reopens slice 1", review)
            self.close(review, "pass" if i == 4 else "fail")
        self.close(self.begin("--join"))
        self.merge("main.py", "main\n", ("A-only.py", "manual\n"))
        self.cli("sync")
        self.assertIn("Review limit reached for slices [1]", self.begin(code=1))
        self.assertIn("| slice 1 | 2 | A | pass | 4 |", self.cli("report"))

    def test_void_scope_starts_after_last_decided_round(self):
        self.init()
        self.commit("A", **{"A.py": "a\n"})
        self.close(self.begin("--tasks", "A"), "fail")
        baseline = self.head()
        self.commit("first fix", **{"one.py": "one\n"})
        first = self.begin()
        self.assertEqual(first, self.begin())
        self.commit("second fix", **{"two.py": "two\n"})
        second = self.begin()
        self.assertIn(f"r3 {baseline}..{self.head()}", second)
        self.assertIn('"one.py", "two.py"', second)
        self.assertEqual([r["result"] for r in self.read()["ranges"][0]["rounds"]], ["fail", "void", "open"])

    def test_main_touches_slice_and_manual_merge_is_reviewed(self):
        self.init()
        self.slice("A")
        self.slice("B")
        # The net merge leaves A identical to the slice even though main touched it.
        self.git("checkout", "-q", "main")
        self.commit("main adds same A", **{"A.py": "A\n"})
        self.git("checkout", "-q", "feature")
        self.git("merge", "--no-ff", "--no-commit", "main")
        self.commit("merge with manual edit", **{"manual[1].py": "manual\n"})
        self.assertIn("pending", self.cli("sync"))
        review = self.begin()
        self.assertIn('"A.py", "manual[1].py"', review)
        self.assertIn("Counted slices: 1, 2", review)
        self.close(review, "fail")
        self.commit("sync repair", **{"A.py": "fixed\n", "new.py": "new\n"})
        self.close(self.begin())
        self.begin("--join")
        self.check()

    def test_conflicted_merge_tree_keeps_unrelated_main_files_out(self):
        self.init()
        self.slice("A")
        self.git("checkout", "-q", "main")
        self.commit("main conflicts", **{"A.py": "main\n", "unrelated.py": "upstream\n"})
        self.git("checkout", "-q", "feature")
        merge = subprocess.run(["git", "-C", self.repo, "merge", "--no-ff", "--no-commit", "main"],
                               capture_output=True)
        self.assertEqual(1, merge.returncode)
        self.commit("resolve", **{"A.py": "resolved\n"})
        self.cli("sync")
        self.assertIn('Files: ["A.py"]', self.begin())

    def test_join_links_and_two_round_limit(self):
        self.graph({"B": ["A"], "C": ["A"]})
        self.write("test_links.py", "def test_B(): pass\ndef test_C(): pass\n")      # committed with slice A
        self.init()
        self.slice("A", "shared[1].py")
        self.slice("B", "shared[1].py")
        self.slice("C")
        missing = self.begin("--join", code=1)
        self.assertIn("A -> B", missing)
        self.assertIn("A -> C", missing)
        self.cli("link", "--from", "B", "--to", "A", "--test", "test_links.py::test_B", code=1)
        self.cli("link", "--from", "A", "--to", "B", "--test", "test_links.py::test_Z", code=1)
        self.cli("link", "--from", "A", "--to", "C", "--test", "C.py::C", code=1)        # not a test file
        for task in "BC":
            self.cli("link", "--from", "A", "--to", task, "--test", f"test_links.py::test_{task}")
        self.assertIn("--suite-log is required", self.begin("--join", code=1))
        partial = self.begin("--join", *self.log("test_B"), code=1)                      # test_C only appears in the file, it never ran
        self.assertIn("did not pass in the suite log: A -> C", partial)
        self.assertNotIn("A -> B", partial)
        log = self.log("test_B", "test_C")
        review = self.begin("--join", *log)
        self.assertIn('Files: ["shared[1].py"]', review)
        self.assertIn("A -> B: test_links.py::test_B | outputs: A.py -> B.py", review)
        self.assertEqual(self.read()["ranges"][-1]["rounds"][0]["slices"], [])
        self.close(review, "fail")
        self.commit("fix join", **{"shared[1].py": "B fix\n"})
        self.assertIn("--suite-log is required", self.begin(code=1))
        review = self.begin(*log)
        self.assertIn("Counted slices: 1, 2", review)
        self.close(review, "fail")
        self.commit("another fix", **{"shared[1].py": "B fix again\n"})
        self.assertIn("Join review limit", self.begin(*log, code=1))

    def test_link_must_still_exist_on_head_at_gate(self):
        self.graph({"B": ["A"]})
        self.write("test_links.py", "def test_B(): pass\n")
        self.init()
        self.slice("A")
        self.slice("B")
        self.cli("link", "--from", "A", "--to", "B", "--test", "test_links.py::test_B")
        log = self.log("test_B")
        self.close(self.begin("--join", *log))
        self.check(args=log)
        self.assertIn("--suite-log is required", self.check(1))
        self.assertIn("did not pass", self.check(1, args=self.log("test_other")))
        self.assertIn("No such file", self.check(2, args=("--suite-log", "missing.log")))
        self.commit("remove test name", **{"test_links.py": "gone\n"})
        self.assertIn("Missing or invalid test link: A -> B", self.check(1))

    def test_uncommitted_graph_edit_cannot_hide_a_dependency(self):
        self.graph({"B": ["A"]})
        self.init()
        self.slice("A")
        self.slice("B")
        self.graph()
        self.assertIn("A -> B", self.begin("--join", code=1))

    def test_fix_round_is_capped_by_what_the_reviewer_reads(self):
        self.init()
        self.commit("v1", **{"a.py": "a = 1\n" * 800})
        self.close(self.begin("--tasks", "A"), "fail")
        self.commit("rewrite", **{"a.py": "b = 2\n" * 800})
        self.assertIn("1600", self.begin(code=6))
        self.assertEqual(len(self.read()["ranges"][0]["rounds"]), 1)

    def test_suite_log_proves_the_linked_test_ran(self):
        spec = importlib.util.spec_from_file_location("slices", SCRIPT)
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        for log, name in (("  ✔ keeps VAT (1.25ms)", "keeps VAT"), (" ✓ a.test.ts > money > keeps VAT 3ms", "keeps VAT"),
                          ("\x1b[32m✓\x1b[0m keeps VAT (3 ms)", "keeps VAT"), ("(pass) money > keeps VAT [0.10ms]", "keeps VAT"),
                          ("ok 3 - keeps VAT", "keeps VAT"), ("--- PASS: TestVat (0.00s)", "TestVat"),
                          ("tests/test_a.py::T::test_vat PASSED   [ 50%]", "test_vat"), ("test money::vat ... ok", "vat"),
                          ("test_vat (mod.T.test_vat) ... ok", "test_vat"), ("2026-12-19T01:02:03.4Z ✔ keeps VAT", "keeps VAT")):
            self.assertTrue(mod.ran(mod.passed_titles(log), name), log)
        for log, name in (("✖ keeps VAT (1ms)", "keeps VAT"), ("✔ keeps VAT and more (1ms)", "keeps VAT"), ("keeps VAT", "keeps VAT"),
                          ("ok 3 - keeps VAT # SKIP", "keeps VAT"), ("not ok 3 - keeps VAT", "keeps VAT"),
                          ("--- FAIL: TestVat (0.00s)", "TestVat"), ("t.py::test_vat SKIPPED", "test_vat"),
                          ("test_vat (mod.T.test_vat) ... skipped 'x'", "test_vat"), ("running ✔ keeps VAT", "keeps VAT"), ("", "x")):
            self.assertFalse(mod.ran(mod.passed_titles(log), name), log)

    def test_malformed_limits_stop_the_gate(self):
        for text in ("pr: {mode: slices, max_slices: false}\nreview: {gate_reads_slices: true}\n",
                     "pr: {mode: slices, max_slices: null}\nreview: {gate_reads_slices: true}\n",
                     "pr: {mode: slices}\nreview: {gate_reads_slices: true, max_rounds: \"9\"}\n"):
            self.write(".brief-to-merge.yml", text)
            self.assertIn("Fix .brief-to-merge.yml", self.cli("init", "--base", "main", code=2))

    def test_blank_deferred_text_is_refused(self):
        self.init()
        self.commit("A", **{"A.py": "A\n"})
        self.close(self.begin("--tasks", "A"), "pass", reviewer="fail", args=("--deferred", "   "), code=2)
        self.assertEqual(self.read()["ranges"][0]["rounds"][0]["result"], "open")

    def test_gate_recomputes_sync_and_round_attribution(self):
        self.init()
        self.slice("A")
        self.merge("main.py", "main\n", ("A.py", "manual\n"))
        self.cli("sync")
        self.close(self.begin())
        self.begin("--join")
        self.check()
        forged = self.read()
        forged["ranges"][1]["sync"]["files"] = []
        self.ledger.write_text(json.dumps(forged))
        result = self.check(1)
        self.assertIn("sync files changed", result)
        self.assertIn("invalid review scope", result)

    def test_unrecorded_main_and_first_parent_gap(self):
        self.init()
        self.slice("A")
        self.merge("upstream.py", "upstream\n")
        self.assertIn("Record merges from main", self.begin("--tasks", "B", code=1))
        self.git("checkout", "-qb", "different", "main")
        self.commit("different history", **{"B.py": "b\n"})
        self.assertIn("first-parent", self.begin("--tasks", "B", code=1))
        self.cli("sync", code=1)

    def test_state_files_excluded_from_intersections(self):
        self.init()
        state = "module/.product-dev-team/notes.py"
        for task in "AB":
            self.write(state, task + "\n")
            self.git("add", "-f", state)
            self.slice(task)
        self.assertIn("join pass", self.begin("--join"))
        self.check()

    def test_minutes_and_exact_green(self):
        self.init()
        self.commit("A", **{"A.py": "a\n"})
        self.cli("begin", "--suite-green", self.head()[:8], "--tasks", "A", code=1)
        self.cli("begin", "--suite-green", self.git("rev-parse", "main"), "--tasks", "A", code=1)
        review = self.begin("--tasks", "A")
        self.close("REVIEW wrong", code=2)
        self.close(review, reviewer="fail", code=2)
        self.assertEqual(self.read()["ranges"][0]["rounds"][0]["result"], "open")
        digest = self.close(review, reviewer="fail", args=("--deferred", "outside brief"))
        rd = self.read()["ranges"][0]["rounds"][0]
        self.assertEqual((rd["result"], rd["reviewer_verdict"], rd["minutes_sha256"]), ("pass", "fail", digest))

    def test_chain_small_and_tracked_ledger(self):
        self.config("chain")
        self.assertIn("PR chain", self.cli("init", "--base", "main", code=1))
        self.config(gate="false")
        self.cli("init", "--base", "main", code=1)
        self.config()
        self.write("module/BRIEF.md", "Mode: small\nEstimated lines: 100\n")
        self.assertIn("Mode: small", self.cli("init", "--base", "main", code=1))
        self.write("module/BRIEF.md", "Mode: full\n")
        self.init()
        self.cli("init", "--base", "main", code=1)
        self.config("chain")
        self.cli("report")
        self.git("add", "-f", str(self.ledger))
        self.commit("track ledger")
        self.assertIn("Remove slices.json", self.cli("report", code=2))

    def test_bad_ledger_shapes_and_base(self):
        for base in ("-main", "unknown"):
            self.cli("init", f"--base={base}", code=2)
        self.init()
        valid = self.read()
        for body in ("{", "null", json.dumps(dict(valid, version=True)), json.dumps(dict(valid, ranges=[{}])),
                     json.dumps(dict(valid, base_ref="--help"))):
            with self.subTest(body=body):
                self.ledger.write_text(body)
                self.cli("report", code=2)
        self.ledger.write_text(json.dumps(valid))
        self.slice("A")
        broken = self.read()
        broken["ranges"][0]["head_sha"] = "--not-a-sha"
        self.ledger.write_text(json.dumps(broken))
        self.cli("report", code=2)


if __name__ == "__main__":
    unittest.main()
