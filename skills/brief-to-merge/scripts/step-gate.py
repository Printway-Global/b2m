#!/usr/bin/env python3
"""Step gate: is the evidence of the earlier steps there before the next step starts? (design: every hook and the merge check call this)

Usage:
  step-gate.py start <feature folder> [--task <id> ...]   declare the feature (and the tasks) this worktree works on
  step-gate.py start --no-spec "<reason>"                 work without a SPEC; merging then needs an approved exception
  step-gate.py pause "<reason>"                           stop midway; `start` again to continue
  step-gate.py status                                     what is declared and what is still missing
  step-gate.py check --stage docs --doc PRD|SRS|SPEC      may this document be CREATED (editing an existing one is always allowed)
  step-gate.py check --stage code                         may code be edited
  step-gate.py check --stage done                         may the turn end as finished
Exit: 0 met · 1 a step is missing or its evidence is not valid · 2 cannot check (no git, no bun/node, a tool crashed) or bad usage.

Read-only towards the repository: `check` and `status` run `spec-review.py check` and `analyze.ts --require-semantic` (its report goes to a
temporary file) and never measure, begin or close a round. The declaration lives in the git folder of this worktree
(`git rev-parse --git-path`), so it is never committed and worktrees do not share it.

docs   PRD needs the step 1 input, SRS a recorded size of the PRD, SPEC a recorded size of the SRS. `Mode: small`: SPEC needs BRIEF.md.
       The ledger only proves that the earlier document WAS measured, not that it is unchanged; the reviewed version is compared at `code`.
code   The step 1 input, the spec gate, the analyzer gate, and at least one declared task, none of them in the analyzer's `not_ready`.
done   Every step that was begun is finished: an existing BRIEF.md is valid, existing documents are measured, an existing SPEC passed
       its review, an existing task graph passed the analyzer, declared tasks may be coded. A paused feature may always stop.

Step 1 input: BRIEF.md with the table of references/brief-template.md (all 7 items, at least 5 pointing at a section that has text), or a
README.md with text when there is no BRIEF.md. A feature folder that already existed at the commit `gates.since` of .brief-to-merge.yml
needs no table, and no step 1 input once its PRD or SPEC is recorded.
"""
from __future__ import annotations

import argparse
import contextlib
import importlib.util
import io
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import b2m_common as common  # noqa: E402

STATE = "brief-to-merge-step.json"
ITEMS = ("problem", "target users", "scope", "core features", "success criteria", "constraints", "context")
MIN_ITEMS = 5
BEFORE = {"SRS": "PRD", "SPEC": "SRS"}


class Missing(Exception):
    """A step is missing or its evidence is not valid (exit 1)."""


class CannotCheck(Exception):
    """The check itself could not run (exit 2)."""


def _spec_review():
    spec = importlib.util.spec_from_file_location("spec_review", HERE / "spec-review.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


sr = _spec_review()


def git(cwd: Path, *args: str) -> subprocess.CompletedProcess:
    try:
        return subprocess.run(["git", "-C", str(cwd), *args], capture_output=True, encoding="utf-8")
    except OSError as e:
        raise CannotCheck(f"git did not run: {e}")


def repo_root(cwd: Path) -> Path:
    p = git(cwd, "rev-parse", "--show-toplevel")
    if p.returncode:
        raise CannotCheck(f"not inside a git worktree: {cwd}")
    return Path(p.stdout.rstrip("\n"))


# ------------------------------------------------------------------ declaration
def state_path(repo: Path) -> Path:
    p = git(repo, "rev-parse", "--git-path", STATE)
    if p.returncode:
        raise CannotCheck(p.stderr.strip())
    return repo / p.stdout.rstrip("\n")


def read_state(repo: Path) -> dict | None:
    path = state_path(repo)
    if not os.path.lexists(path):
        return None
    try:
        if common.is_link(path) or not path.is_file():
            raise ValueError("not a regular file")
        state = json.loads(path.read_text(encoding="utf-8"))
        text = lambda v: isinstance(v, str) and v.strip() != ""
        either = lambda a, b: text(a) and b is None or a is None and text(b)
        ok = (set(state) == {"feature", "tasks", "no_spec", "paused"} and either(state["feature"], state["no_spec"])
              and (state["no_spec"] is None or not state["tasks"])
              and isinstance(state["tasks"], list) and all(text(t) for t in state["tasks"])
              and (state["paused"] is None or text(state["paused"])))
    except (ValueError, TypeError, OSError):
        ok = False
    if not ok:
        raise Missing(f"{path} is not a valid declaration: run `step-gate.py start` again")
    return state


def write_state(repo: Path, state: dict) -> None:
    path = state_path(repo)
    tmp = path.with_name(path.name + ".tmp")
    common.write_text(tmp, json.dumps(state, indent=2) + "\n")
    common.replace(tmp, path)


def start_command(state: dict | None) -> str:
    if state is None:
        return "step-gate.py start <feature folder> --task <id>"
    if state["no_spec"]:
        return f"step-gate.py start --no-spec {json.dumps(state['no_spec'], ensure_ascii=False)}"
    return " ".join(["step-gate.py start", state["feature"], *(f"--task {t}" for t in state["tasks"])])


# ------------------------------------------------------------------ step 1 input
def has_text(lines: list[str]) -> bool:
    """Text a reader can use: template placeholders (<...>) and table rulers do not count."""
    return any(re.search(r"\w", re.sub(r"<[^<>]*>", "", line)) for line in lines)


def sections(lines: list[str], skip: set[int]) -> dict[str, bool]:
    """Number of each `## N. Title` heading -> whether the section, with its sub-sections, has text below its headings
    (lines in `skip`, the input table itself, do not count)."""
    heads = [(i, len(m[1]), m[2]) for i, line in enumerate(lines)
             if (m := re.match(r" {0,3}(#{1,6})[ \t]+(?:§[ \t]*)?(?:([0-9]+[a-z]?(?:\.[0-9]+)*)[.)]?(?=[ \t]|$))?", line))]
    at = {i for i, _, _ in heads}
    out: dict[str, bool] = {}
    for k, (i, level, number) in enumerate(heads):
        if number is None:
            continue
        end = next((j for j, other, _ in heads[k + 1:] if other <= level), len(lines))
        if number in out:
            raise Missing(f"BRIEF.md has two sections numbered {number}")
        out[number] = has_text([line for j, line in enumerate(lines[i + 1:end], i + 1) if j not in at and j not in skip])
    return out


def input_table_problem(text: str) -> str | None:
    lines = sr.normal_lines(text)
    cells = [[c.strip() for c in line.strip().strip("|").split("|")] if line.lstrip().startswith("|") else None for line in lines]
    starts = [i for i, row in enumerate(cells) if row and [c.lower() for c in row] == ["item", "section"]]
    if len(starts) != 1:
        return "BRIEF.md needs exactly one `| Item | Section |` table (references/brief-template.md part A)"
    end = next((i for i in range(starts[0] + 1, len(cells)) if cells[i] is None), len(cells))
    known, seen, good, why = sections(lines, set(range(starts[0], end))), set(), 0, []
    for row in cells[starts[0] + 1:end]:
        if all(re.fullmatch(r":?-+:?", c) for c in row):
            continue
        item = row[0].lower()
        if len(row) != 2 or item not in ITEMS or item in seen:
            return f"BRIEF.md input table: unknown, repeated or malformed row {' | '.join(row)!r}; items are {', '.join(ITEMS)}"
        seen.add(item)
        number = re.sub(r"^§\s*", "", row[1])
        if known.get(number):
            good += 1
        else:
            why.append(f"{item}: section {number or '(empty)'} {'has no text' if number in known else 'not found'}")
    if missing := [item for item in ITEMS if item not in seen]:
        return f"BRIEF.md input table has no row for {', '.join(missing)} (write `none` for an item without an answer)"
    return None if good >= MIN_ITEMS else f"BRIEF.md answers {good} of 7 step 1 items, at least {MIN_ITEMS} needed ({'; '.join(why)})"


def since_commit(repo: Path, config: dict | None) -> str | None:
    since = (config or {}).get("gates", {}).get("since")
    if since is None:
        return None
    kind = git(repo, "cat-file", "-t", since)
    if kind.returncode == 0 and kind.stdout.strip() != "commit":
        raise Missing(f"gates.since {since} is a {kind.stdout.strip()}, not a commit")
    if kind.returncode:
        if git(repo, "rev-parse", "--is-shallow-repository").stdout.strip() == "true":
            raise CannotCheck(f"gates.since {since} is not in this shallow clone: fetch the full history")
        raise Missing(f"gates.since {since} is not a commit of this repository")
    return since


def at_since(repo: Path, since: str | None, rel: str, kind: str) -> bool:
    """Whether `rel` (relative to the repository) was a `kind` ("tree" or "blob") at the commit gates.since."""
    if since is None:
        return False
    p = git(repo, "cat-file", "-t", f"{since}:{rel}")
    return p.returncode == 0 and p.stdout.strip() == kind


def link_on_path(repo: Path, rel: str) -> str | None:
    """The first part of repo/rel, below the repository folder, that is a symbolic link (followed or broken), else None.
    The gate reads only plain files and folders: a link could hand it another feature's evidence or something outside the repository."""
    parts, cur = Path(os.path.normpath(rel)).parts, repo
    if not parts or parts[0] == ".." or Path(rel).is_absolute():
        return rel                                       # outside the repository: never plain evidence
    for i, part in enumerate(parts):
        cur = cur / part
        if common.is_link(cur):
            return "/".join(parts[:i + 1])
    return None


# ------------------------------------------------------------------ one feature
class Feature:
    def __init__(self, repo: Path, name: str, root: Path | None = None):
        """`root` holds the files to check (a snapshot of the index or of a commit, for the git hooks); git runs in `repo`."""
        self.repo, self.name = repo, name
        self.root = root or repo
        self.folder = self.root / name
        self.refuse_links([name, *(f"{name}/{n}" for n in (".gate", ".gate/ledger.json", "task-graph.json", ".taskgraph/analyze-semantic.json",
                                                             "BRIEF.md", "README.md",
                                                             *(f"{d}.md" for d in sr.DOCS)))])
        if os.path.normcase(os.path.realpath(self.folder)) != os.path.normcase(os.path.join(os.path.realpath(self.root), *name.split("/"))):
            raise Missing(f"{name} now resolves somewhere else: run `step-gate.py start` again")
        self.refuse_config_link()
        _, self.config, _ = sr.config(self.folder)
        self.small = sr.small_brief(self.folder) is not None
        self.ledger = sr.load(self.folder)
        roots = {f"{d}.md": d for d in sr.DOCS}
        roots.update((e["root"], d) for d, e in self.ledger["docs"].items() if isinstance(e.get("root"), str))
        recorded = [e.get("root") for e in self.ledger["docs"].values()]
        recorded += [f.get("path") for s in self.ledger["series"] for r in s.get("rounds", []) for k in ("files", "evidence") for f in r.get(k) or [] if isinstance(f, dict)]
        self.refuse_links(p if os.path.isabs(p) else self.in_repo(p) for p in recorded if isinstance(p, str))   # absolute: refused
        chapters = []                                    # the chapters each root links: the reader opens them too
        for root, doc in roots.items():
            path = Path(os.path.join(self.folder, root))
            if path.is_file() and not common.is_link(path):
                chapters += [self.in_repo(os.path.join(os.path.dirname(root), n)) for n in sr.chapter_links(sr.decode(path.read_bytes()), doc)]
        self.refuse_links(chapters)
        self.since = since_commit(repo, self.config)
        self.old = at_since(repo, self.since, name, "tree")

    def in_repo(self, p: str) -> str:
        """A path recorded relative to the feature folder, as the reader opens it (an absolute path stays absolute), relative to the
        repository; it starts with `..` when it lies outside."""
        return os.path.relpath(os.path.normpath(os.path.join(self.folder, p)), self.root)

    def refuse_config_link(self) -> None:
        """The .brief-to-merge.yml that sr.config() reads, found by its own upward search, may not be a link (above the repository too)."""
        for d in [Path(os.path.abspath(self.folder)), *Path(os.path.abspath(self.folder)).parents]:
            y = d / ".brief-to-merge.yml"
            if common.is_link(y):
                raise Missing(f"{y} is a symbolic link: the gate reads only plain files and folders")
            if y.is_file():
                return

    def refuse_links(self, paths) -> None:
        for rel in paths:
            if link := link_on_path(self.root, rel):
                raise Missing(f"{link} is a symbolic link or lies outside the repository: the gate reads only plain files and folders")

    def measured(self, doc: str) -> bool:
        return doc in self.ledger["docs"]

    def exists(self, doc: str) -> bool:     # doc is PRD, SRS or SPEC
        return os.path.lexists(self.folder / f"{doc}.md")

    def older(self, doc: str) -> bool:
        """The document was already in the feature folder at gates.since, so it may predate the order of the steps."""
        return self.old and (self.folder / f"{doc}.md").is_file() and at_since(self.repo, self.since, f"{self.name}/{doc}.md", "blob")

    def need_input(self) -> None:
        if self.older("PRD") or self.older("SPEC"):
            return                                       # adopted module: its documents are the evidence
        for name in ("BRIEF.md", "README.md"):
            path = self.folder / name
            if not os.path.lexists(path):
                continue
            if not path.is_file():
                raise Missing(f"{self.name}/{name} must be a regular file")
            text = sr.decode(path.read_bytes())
            if not has_text([line for line in sr.normal_lines(text) if not re.match(r" {0,3}#", line)]):
                raise Missing(f"{self.name}/{name} has no text (step 0)")
            problem = input_table_problem(text) if name == "BRIEF.md" and not self.old else None
            if problem:
                raise Missing(problem)
            return
        raise Missing(f"no step 1 input: write {self.name}/BRIEF.md (step 0)")

    def may_create(self, doc: str) -> None:
        if self.small:
            if doc != "SPEC":
                raise Missing(f"BRIEF.md says Mode: small, which has no {doc}; switch to Mode: full first")
            return self.need_input()
        before = BEFORE.get(doc)
        if before is None:
            return self.need_input()
        if not self.measured(before):
            raise Missing(f"{doc} comes after {before}, and {before} has no recorded size: finish it, then run "
                          f"`spec-review.py measure {self.name} {before} --writer <id>`")

    def reviewed(self) -> None:
        err = io.StringIO()
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(err):
            code = sr.cmd_check(self.folder, None)
        if code:
            raise Missing(f"the spec gate is not passed (step 1.6): {err.getvalue().strip()}")

    def analyzed(self) -> dict:
        """The analyzer's report when its step 3 gate passes."""
        runtime = shutil.which("bun") or shutil.which("node")
        if runtime is None:
            raise CannotCheck("analyze.ts needs bun or Node >= 22.18")
        with tempfile.TemporaryDirectory() as tmp:
            probe = subprocess.run([runtime, str(HERE / "analyze.ts"), "--docs", tmp], capture_output=True, encoding="utf-8")
            if probe.returncode != 2 or "task-graph.json" not in probe.stderr:   # an empty folder: the analyzer refuses, by name
                raise CannotCheck(f"analyze.ts does not run with {runtime}: {(probe.stderr or probe.stdout).strip()[-300:]}")
            out = Path(tmp) / "analyze.json"
            p = subprocess.run([runtime, str(HERE / "analyze.ts"), "--docs", str(self.folder), "--require-semantic", "--out", str(out)],
                               capture_output=True, encoding="utf-8")
            report = json.loads(out.read_text(encoding="utf-8")) if out.exists() else None
        if report is None:                           # the analyzer runs (probe above): no report means this module's input
            raise Missing(f"analyze.ts stopped on this module (step 2): {(p.stderr or p.stdout).strip()[-500:]}")
        if p.returncode:
            found = "; ".join(f"[{e['check']}] {e['id']}: {e['detail']}" for e in report["errors"][:5])
            raise Missing(f"the analyzer gate is not passed (step 2): {found}")
        return report

    def may_code(self, tasks: list[str]) -> list[str]:
        """Raise when code may not be edited; return notes for the author."""
        self.need_input()
        self.reviewed()
        report = self.analyzed()
        graph = json.loads((self.folder / "task-graph.json").read_text(encoding="utf-8"))
        known = {t["id"]: t for t in graph["tasks"]}      # the analyzer passed: every task is an object with an id
        if not tasks:
            raise Missing(f"no task declared: step-gate.py start {self.name} --task <id>")
        if unknown := [t for t in tasks if t not in known]:
            raise Missing(f"not in task-graph.json: {', '.join(unknown)}")
        waiting = {w["task"]: w["reason"] for w in report["not_ready"]}
        if held := [f"{t} ({waiting[t]})" for t in tasks if t in waiting]:
            raise Missing(f"tasks not ready: {', '.join(held)}")
        return [f"{t} has no edit_files: add the list before the code PR (steps/2-taskgraph.md)"
                for t in tasks if "edit_files" not in known[t]]

    def may_stop(self, tasks: list[str]) -> list[str]:
        begun = [d for d in sr.DOCS if self.exists(d) or self.measured(d)]
        self.need_input()
        for d in begun:
            if self.small and d != "SPEC" or not self.older(d):    # history excuses the order, never the mode
                self.may_create(d)
        if unmeasured := [d for d in begun if not self.measured(d)]:
            raise Missing(f"{', '.join(unmeasured)} written but not measured: spec-review.py measure {self.name} <doc> --writer <id>")
        if tasks:
            return self.may_code(tasks)
        if "SPEC" in begun:
            self.reviewed()
        if os.path.lexists(self.folder / "task-graph.json"):
            self.analyzed()
        return []


# ------------------------------------------------------------------ commands
def check(repo: Path, stage: str, doc: str | None, root: Path | None = None) -> list[str]:
    state = read_state(repo)
    if state is None:
        if stage == "done":
            return []
        raise Missing(f"nothing declared: run `{start_command(None)}`, or `step-gate.py start --no-spec \"<reason>\"`")
    if state["paused"]:
        if stage == "done":
            return [f"paused, put this in the report: {state['paused']}"]
        raise Missing(f"paused ({state['paused']}): run `{start_command(state)}` to continue")
    if state["no_spec"]:
        if stage == "docs":
            raise Missing("declared as work without a SPEC: run `step-gate.py start <feature folder>` before writing its documents")
        return [f"no SPEC ({state['no_spec']}): merging needs an approved exception"]
    try:
        feature = Feature(repo, state["feature"], root)
        if stage == "docs":
            feature.may_create(doc)
            return []
        return feature.may_code(state["tasks"]) if stage == "code" else feature.may_stop(state["tasks"])
    except (CannotCheck, Missing):
        raise
    except Exception as e:                            # anything the repository's files can cause: the evidence is not valid
        raise Missing(f"{type(e).__name__}: {e}" if not isinstance(e, (sr.Refused, ValueError)) else str(e))


def cmd_start(repo: Path, a) -> list[str]:
    if (a.folder is None) == (a.no_spec is None) or a.no_spec is not None and (a.task or not a.no_spec.strip()):
        raise CannotCheck("start needs a feature folder (with --task), or --no-spec with a reason")
    name = None
    if a.folder is not None:
        real, root = Path(os.path.realpath(a.folder)), Path(os.path.realpath(repo))
        if real == root or not sr.inside(str(real), str(root)) or os.path.lexists(real) and not real.is_dir():
            raise CannotCheck(f"{a.folder} is not a folder inside the repository")
        name = real.relative_to(root).as_posix()
        given, parts = Path(os.path.abspath(a.folder)), []          # the path as typed, below the repository folder
        while os.path.normcase(os.path.realpath(given)) != os.path.normcase(root):
            if given == given.parent:
                raise Missing(f"{a.folder} reaches the repository through a symbolic link: declare the folder itself")
            parts.insert(0, given.name)
            given = given.parent
        if common.is_link(given):                                     # a link that IS the repository folder, e.g. /tmp -> /private/tmp
            raise Missing(f"{a.folder} reaches the repository through the symbolic link {given}: declare the folder itself")
        if link := link_on_path(root, "/".join(parts)):
            raise Missing(f"{link} is a symbolic link: declare the folder itself, the gate reads only plain files and folders")
    if any(not t.strip() for t in a.task):
        raise CannotCheck("--task needs an id")
    write_state(repo, {"feature": name, "tasks": list(dict.fromkeys(a.task)), "no_spec": a.no_spec, "paused": None})
    return []


def cmd_pause(repo: Path, a) -> list[str]:
    state = read_state(repo)
    if state is None:
        raise Missing("nothing declared, nothing to pause")
    if not a.reason.strip():
        raise CannotCheck("pause needs a reason")
    write_state(repo, {**state, "paused": a.reason})
    return []


def cmd_status(repo: Path, a) -> list[str]:
    state = read_state(repo)
    print("declared: " + (start_command(state) if state else "nothing"))
    for stage in ("code", "done"):
        try:
            notes = check(repo, stage, None)
            print(f"{stage}: ok" + "".join(f"\n  note: {n}" for n in notes))
        except Missing as e:
            print(f"{stage}: MISSING: {e}")
    return []


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Step gate (see the header of this file).")
    sub = ap.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("start")
    s.add_argument("folder", nargs="?")
    s.add_argument("--task", action="append", default=[])
    s.add_argument("--no-spec", metavar="REASON")
    sub.add_parser("pause").add_argument("reason")
    sub.add_parser("status")
    c = sub.add_parser("check")
    c.add_argument("--stage", choices=("docs", "code", "done"), required=True)
    c.add_argument("--doc", choices=sr.DOCS)
    common.utf8_stdio()
    a = ap.parse_args(argv)
    if a.cmd == "check" and (a.stage == "docs") != (a.doc is not None):
        ap.error("--doc goes with --stage docs, and only there")
    try:
        repo = repo_root(Path.cwd())
        if a.cmd == "check":
            notes = check(repo, a.stage, a.doc)
        else:
            notes = {"start": cmd_start, "pause": cmd_pause, "status": cmd_status}[a.cmd](repo, a)
    except Missing as e:
        print(f"STEP MISSING: {e}", file=sys.stderr)
        return 1
    except (CannotCheck, OSError) as e:
        print(f"CANNOT CHECK: {e}", file=sys.stderr)
        return 2
    except Exception as e:                             # a bug here must never read as "a step is missing"
        print(f"CANNOT CHECK: {type(e).__name__}: {e}", file=sys.stderr)
        return 2
    for note in notes:
        print(f"NOTE: {note}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
