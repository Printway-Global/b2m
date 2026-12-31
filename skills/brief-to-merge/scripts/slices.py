#!/usr/bin/env python3
"""Record commit slices and check their review coverage before a grade B merge."""
import argparse
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import re
import shlex
import subprocess
import sys
from contextlib import nullcontext

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))
import b2m_common as common  # noqa: E402


def sibling(name):
    spec = importlib.util.spec_from_file_location(name, Path(__file__).with_name(name + ".py"))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


# A link must name a test file: a code file in a test folder, or one named like a test.
CODE_EXT = r"\.(?:[cm]?[jt]sx?|py|go|rs|rb|php|java|kt|cs|swift)"
TEST_FILE = re.compile(rf"(?:(?:.*/)?(?:tests?|__tests__|specs?|e2e)/.+{CODE_EXT}|(?:.*/)?(?:test_[^/]+|[^/]+[._-](?:test|spec)){CODE_EXT})", re.I)


LOG_NOISE = re.compile(r"\x1b\[[0-9;]*[A-Za-z]|^\d{4}-\d\d-\d\dT\S+Z ", re.M)
# One passing test per line, closed list: node/vitest/jest ticks, bun, TAP, go -v, pytest -v, cargo, unittest -v. Other lines prove nothing.
PASS_LINES = [re.compile(p) for p in (
    r"\s*(?:[✔✓√]|\(pass\))\s+(.+?)(?:\s+(?:\([\d.]+ ?m?s\)|\[[\d.]+ ?m?s\]|[\d.]+ ?m?s))?\s*",
    r"\s*ok \d+ - (.+?)\s*", r"\s*--- PASS: (\S+) \([\d.]+s\)\s*", r"(\S+::\S+) PASSED(?:\s+\[\s*\d+%\])?\s*",
    r"test (\S+) \.\.\. ok\s*", r"(\w+) \([\w.]+\) \.\.\. ok\s*")]
NOT_RUN = re.compile(r"#\s*(?:skip|todo)\b|\bskipped\b", re.I)


def passed_titles(log):
    """Titles of the tests a suite log reports as passed."""
    lines = [line for line in LOG_NOISE.sub("", log).splitlines() if not NOT_RUN.search(line)]
    return {m.group(1) for line in lines for m in (p.fullmatch(line) for p in PASS_LINES) if m}


def ran(titles, name):
    """The whole title, or its last part after the suite or file name."""
    return any(title == name or title.endswith((" > " + name, " › " + name, "::" + name)) for title in titles)


class Refused(Exception):
    def __init__(self, message, code=1):
        super().__init__(message)
        self.code = code


def require(condition, message, code=1):
    if not condition:
        raise Refused(message, code)


def hex_id(value, length=40):
    return isinstance(value, str) and re.fullmatch(r"[0-9a-f]{%d}" % length, value)


def strings(value):
    return isinstance(value, list) and all(isinstance(s, str) and s.strip() for s in value)


def fields(value, keys):
    return isinstance(value, dict) and value.keys() == set(keys.split())


def base_ref(value):
    return isinstance(value, str) and value and not value.startswith("-")


def validate(ledger):
    """Check the ledger's shape before using any of its revisions or paths."""
    def need(condition):
        require(condition, "Invalid slices.json schema", 2)

    need(fields(ledger, "version base_ref ranges links"))
    need(type(ledger["version"]) is int and ledger["version"] == 1 and base_ref(ledger["base_ref"]))
    need(isinstance(ledger["ranges"], list) and isinstance(ledger["links"], list))
    for r in ledger["ranges"]:
        need(fields(r, "kind n base_sha head_sha tasks verdict sync rounds"))
        kind = r["kind"]
        need(kind in ("slice", "sync", "join", "fix") and hex_id(r["base_sha"]) and hex_id(r["head_sha"]))
        need(strings(r["tasks"]) and isinstance(r["rounds"], list))
        if kind == "slice":
            need(type(r["n"]) is int and r["n"] > 0 and r["tasks"] and r["sync"] is None)
        else:
            need(r["n"] is None and not r["tasks"])
            if kind == "sync":
                sync = r["sync"]
                need(fields(sync, "merged_sha files") and hex_id(sync["merged_sha"]) and strings(sync["files"]))
            else:
                need(r["sync"] is None)
        need(r["verdict"] in ("pending", "pass", "fail", "clean"))
        for n, rd in enumerate(r["rounds"], 1):
            need(fields(rd, "n base_sha head_sha slices result reviewer_verdict deferred minutes_sha256"))
            need(type(rd["n"]) is int and rd["n"] == n and hex_id(rd["base_sha"]) and hex_id(rd["head_sha"]))
            ids = rd["slices"]
            need(isinstance(ids, list) and all(type(k) is int and k > 0 for k in ids) and ids == sorted(set(ids)))
            need(strings(rd["deferred"]) and rd["result"] in ("open", "void", "pass", "fail"))
            if rd["result"] in ("pass", "fail"):
                need(rd["reviewer_verdict"] in ("pass", "fail") and hex_id(rd["minutes_sha256"], 64))
                need(rd["result"] != "pass" or rd["reviewer_verdict"] != "fail" or rd["deferred"])
            else:
                need(rd["reviewer_verdict"] is None and rd["minutes_sha256"] is None and not rd["deferred"])
                need(rd["result"] != "open" or n == len(r["rounds"]))
    pairs = set()
    for link in ledger["links"]:
        need(fields(link, "from to test") and strings(list(link.values())))
        pair = link["from"], link["to"]
        need(pair not in pairs)
        pairs.add(pair)


def review_line(r, rd):
    label = f"slice-{r['n']}" if r["kind"] == "slice" else r["kind"]
    return f"REVIEW {label} r{rd['n']} {rd['base_sha']}..{rd['head_sha']}"


class Slices:
    def __init__(self, folder):
        self.folder = folder.resolve()
        self.repo = self.folder
        self.repo = Path(os.fsdecode(self.git("rev-parse", "--show-toplevel").rstrip(b"\n"))).resolve()
        state = self.folder / ".product-dev-team"
        self.path = state / "slices.json"
        self.state_prefix = state.relative_to(self.repo).as_posix() + "/"

    def git(self, *args):
        return subprocess.run(["git", "--literal-pathspecs", "-C", self.repo, *args],
                              capture_output=True, check=True).stdout

    def commit(self, ref):
        return self.git("rev-parse", "--verify", "--end-of-options", ref + "^{commit}").decode().strip()

    def paths(self, start, end):
        files = self.git("diff", "--name-only", "-z", "--no-renames", start, end, "--")
        return {os.fsdecode(p) for p in files.split(b"\0") if p and not os.fsdecode(p).startswith(self.state_prefix)}

    def lines(self, start, end, paths=None):
        return self.measure(self.repo, [f"{start}..{end}"], paths)

    def run(self, a):
        self.head = self.commit("HEAD")
        tracked = self.git("ls-tree", "-z", self.head, "--", self.path.relative_to(self.repo).as_posix())
        require(not tracked, "Remove slices.json from Git tracking, ignore it, and restart from an untracked ledger.", 2)
        self.measure = sibling("measure-pr").count_lines
        if a.command != "report":
            config = self.repo / ".brief-to-merge.yml"
            checker = sibling("check-config")
            try:
                effective, errors = checker.effective(config.read_text(encoding="utf-8") if config.exists() else "{}")
            except checker.ParseError as e:
                raise Refused(f"{config.name}: {e}", 2) from None
            require(effective["pr"]["mode"] == "slices", "Use the PR chain. " + " ".join(errors))
            limits = [e for e in errors if e.startswith(("pr:", "pr.", "review:", "review."))]
            require(not limits, "Fix .brief-to-merge.yml: " + " ".join(limits), 2)
            self.cap = effective["pr"]["max_lines"]
            self.max_slices = effective["pr"]["max_slices"]
            self.max_rounds = effective["review"]["max_rounds"]
        exists = self.path.exists()
        if exists:
            self.ledger = json.loads(self.path.read_text(encoding="utf-8"))
            validate(self.ledger)
        if a.command == "init":
            require(not exists, "slices.json already exists")
            require(base_ref(a.base), "Invalid --base ref", 2)
            require(sibling("spec-review").small_brief(self.folder) is None, "Mode: small uses one whole PR")
            self.ledger = {"version": 1, "base_ref": a.base, "ranges": [], "links": []}
            self.commit(a.base)
            self.save()
            return
        require(exists, "Run init to create slices.json", 2)
        self.ranges = self.ledger["ranges"]
        if a.command != "report":
            self.main = self.commit(self.ledger["base_ref"])
            outgoing = self.git("rev-list", "--first-parent", self.head, "^" + self.main).decode().splitlines()
            self.split = self.commit(outgoing[-1] + "^1") if outgoing else self.head
            self.tip = self.ranges[-1]["head_sha"] if self.ranges else self.split
        return getattr(self, a.command)(a)

    def save(self):
        validate(self.ledger)
        tmp = self.path.with_suffix(".tmp")
        common.write_text(tmp, json.dumps(self.ledger, indent=2) + "\n")
        common.replace(tmp, self.path)

    def follows(self, start, end):
        if start == end:
            return True
        return start.encode() in self.git("rev-list", "--first-parent", end).splitlines()

    def contains_main(self, start, end):
        args = ("rev-list", "--count", end, "^" + start)
        return self.git(*args) != self.git(*args, "^" + self.main)

    def graph(self):
        """The graph committed on HEAD: an uncommitted edit must not remove a dependency from the gate."""
        path = (self.folder / "task-graph.json").relative_to(self.repo).as_posix()
        graph = json.loads(self.git("show", f"{self.head}:{path}").decode("utf-8"))
        require(isinstance(graph, dict) and isinstance(graph.get("tasks"), list), "Invalid task-graph.json", 2)
        tasks = {}
        for task in graph["tasks"]:
            require(isinstance(task, dict) and strings([task.get("id")]) and task["id"] not in tasks
                    and strings(task.get("depends_on", [])), "Invalid task-graph.json task", 2)
            tasks[task["id"]] = task
        return tasks

    def owners(self):
        return {task: r["n"] for r in self.ranges if r["kind"] == "slice" for task in r["tasks"]}

    def crossings(self):
        owners = self.owners()
        graph = self.graph() if owners else {}
        require(owners.keys() <= graph.keys(), "Slice task missing from task-graph.json", 2)
        pairs = [(dep, task) for task in owners for dep in graph[task].get("depends_on", [])
                 if dep in owners and owners[dep] != owners[task]]
        return sorted(set(pairs)), graph

    def valid_test(self, test):
        path, sep, name = test.partition("::")
        if not (TEST_FILE.fullmatch(path) and sep and name.strip()):
            return False
        entry = self.git("ls-tree", "-z", self.head, "--", path)
        meta, _, filename = entry.partition(b"\t")
        if filename != os.fsencode(path) + b"\0" or not meta.startswith((b"100644 blob ", b"100755 blob ")):
            return False
        blob = meta.split()[-1].decode()
        return name.encode() in self.git("cat-file", "blob", blob)

    def links(self):
        return {(link["from"], link["to"]): link["test"] for link in self.ledger["links"]}

    def link_problems(self, pairs, suite_log):
        """Every pair needs a linked test that the suite log of this commit reports as passed."""
        links = self.links()
        bad = [p for p in pairs if p not in links or not self.valid_test(links[p])]
        problems = [f"Missing or invalid test link: {x} -> {y}" for x, y in bad]
        linked = [p for p in pairs if p not in bad]
        if linked and suite_log is None:
            return problems + ["--suite-log is required: the log of the green suite on HEAD"]
        titles = passed_titles(Path(suite_log).read_text(encoding="utf-8", errors="replace")) if linked else set()
        return problems + [f"Linked test did not pass in the suite log: {x} -> {y}: {links[x, y]}" for x, y in linked
                           if not ran(titles, links[x, y].partition("::")[2].strip())]

    def link(self, a):
        pair = a.source, a.to
        require(pair in self.crossings()[0], "Link must follow a dependency across slices")
        require(self.valid_test(a.test), "Test file and name must be present on HEAD")
        links = self.links()
        links[pair] = a.test
        self.ledger["links"] = [{"from": x, "to": y, "test": test} for (x, y), test in links.items()]
        self.save()

    def counts(self):
        counts = {}
        for r in self.ranges:
            for rd in r["rounds"]:
                for k in rd["slices"]:
                    counts[k] = counts.get(k, 0) + 1
        return counts

    def slice_files(self, ranges):
        files = {}
        for r in ranges:
            if r["kind"] == "slice":
                files[r["n"]] = self.paths(r["base_sha"], r["head_sha"])
                continue
            for rd in r["rounds"]:
                self.add_repair(r, rd, files)
        return files

    def add_repair(self, r, rd, files):
        start = rd["base_sha"]
        if r["kind"] == "sync" and start == r["base_sha"]:
            start = r["sync"]["merged_sha"]
        if start != rd["head_sha"]:
            fix = self.paths(start, rd["head_sha"])
            for k in rd["slices"]:
                if k in files:
                    files[k].update(fix)

    def sync_files(self, start, merge, files):
        parents = self.git("show", "-s", "--format=%P", merge).decode().split()
        require(len(parents) == 2 and parents[0] == start, "Expected a two-parent merge of main")
        p1, p2 = parents
        ancestor = self.git("merge-base", p1, p2).decode().strip()
        require(ancestor != p2 and self.git("rev-list", "--count", p2, "^" + self.main).strip() == b"0",
                "Second parent must bring in new commits from main")
        try:
            auto = self.git("merge-tree", "--write-tree", p1, p2)
        except subprocess.CalledProcessError as e:
            auto = e.stdout if e.returncode == 1 else b""
        tree = auto.split(b"\n", 1)[0].decode("ascii", errors="replace")
        manual = self.paths(tree if hex_id(tree) else p1, merge)
        touched = self.paths(ancestor, p2) & set().union(*files.values())
        return touched | manual

    def new_range(self, kind, tasks=None, n=None):
        return {"kind": kind, "n": n, "base_sha": self.tip, "head_sha": self.head,
                "tasks": tasks or [], "verdict": "pending", "sync": None, "rounds": []}

    def sync(self, a):
        require(self.ranges and self.ranges[-1]["verdict"] in ("pass", "clean"), "Finish the current review first")
        r = self.new_range("sync")
        files = self.sync_files(self.tip, self.head, self.slice_files(self.ranges))
        self.check_cap(self.lines(self.tip, self.head, sorted(files)))
        r["sync"] = {"merged_sha": self.head, "files": sorted(files)}
        r["verdict"] = "pending" if files else "clean"
        self.ranges.append(r)
        self.save()
        print(f"sync {r['verdict']}")

    def check_cap(self, lines):
        require(lines <= self.cap, f"{lines} lines exceeds cap {self.cap}", 6)

    def scope(self, r, rd, files):
        """Return the diff segments and slice charges for a review."""
        start, end = rd["base_sha"], rd["head_sha"]
        kind = r["kind"]
        segments = []
        if kind == "sync" and start == r["base_sha"]:
            original = r["sync"]["merged_sha"]
            affected = set(r["sync"]["files"])
            segments.append((start, original, sorted(affected)))
        elif kind == "join" and start == r["base_sha"] and not any(
                prev["result"] == "fail" for prev in r["rounds"][:rd["n"] - 1]):
            original = r["base_sha"]
            shared = {p for group in files.values() for p in group if sum(p in f for f in files.values()) >= 2}
            merge_base = self.git("merge-base", self.main, original).decode().strip()
            segments.append((merge_base, original, sorted(shared)))
            affected = set()
        else:
            original, affected = start, set()
        fix = self.paths(original, end)
        if original != end or not segments:
            segments.append((original, end, None))
        charges = {k for k, paths in files.items() if paths & (affected | fix)}
        if files and (affected - set().union(*files.values()) or (kind == "fix" and not charges)):
            charges.add(max(files))
        if kind == "slice":
            if start == r["base_sha"]:
                # An unreviewed first attempt still needs full coverage after it goes void.
                fix = self.paths(r["rounds"][rd["n"] - 2]["head_sha"], end) if rd["n"] > 1 else set()
                charges = {k for k, paths in files.items() if paths & fix}
            charges.add(r["n"])
        return segments, charges

    def join_info(self, pairs, graph):
        links = self.links()
        for x, y in pairs:
            outputs = [graph[t].get("files", graph[t].get("output_file", "")) for t in (x, y)]
            print(f"{x} -> {y}: {links[x, y]} | outputs: {outputs[0]} -> {outputs[1]}")

    def begin(self, a):
        require(a.suite_green == self.head, "--suite-green must be the full current HEAD")
        continuing = self.ranges and self.ranges[-1]["verdict"] in ("pending", "fail")
        prior = self.ranges[:-1] if continuing else self.ranges
        files = self.slice_files(prior)
        pairs, graph = [], {}
        if continuing:
            require(a.tasks is None and not (a.join or a.fix), "Continue the current range without --tasks, --join or --fix")
            r = self.ranges[-1]
        elif a.fix:
            require(files and self.head != self.tip, "Fix requires a passing slice and new commits")
            r = self.new_range("fix")
        elif a.join:
            require(files and not any(r["kind"] == "join" for r in prior), "Join requires slices and can run only once")
            require(self.head == self.tip, "Unreviewed commits before join")
            r = self.new_range("join")
        else:
            require(a.tasks is not None and not any(r["kind"] == "join" for r in prior),
                    "Use --tasks before join or --fix for repair commits")
            tasks = [t.strip() for t in a.tasks.split(",")]
            require(strings(tasks) and len(tasks) == len(set(tasks)), "Invalid --tasks", 2)
            require(len(files) < self.max_slices, "Maximum number of slices reached")
            require(set(tasks) <= self.graph().keys() and not (set(tasks) & self.owners().keys()),
                    "Tasks must exist and belong to only one slice")
            require(self.head != self.tip, "Slice must contain commits")
            r = self.new_range("slice", tasks, len(files) + 1)
        if r["kind"] == "join":
            pairs, graph = self.crossings()
            problems = self.link_problems(pairs, a.suite_log)
            require(not problems, "\n".join(problems))
        rounds = r["rounds"]
        last = rounds[-1] if rounds else None
        if last and last["result"] == "open" and last["head_sha"] != self.head:
            last["result"] = "void"
            self.save()
        same = last and last["result"] == "open"
        reviewed = next((rd for rd in reversed(rounds) if rd["result"] in ("pass", "fail")), None)
        start = reviewed["head_sha"] if reviewed else r["base_sha"]
        require(self.head != start or (not reviewed and r["kind"] in ("sync", "join")), "Commit changes before starting another review")
        require(self.follows(r["base_sha"], self.head) and self.follows(start, self.head),
                "HEAD must continue the range on first-parent history")
        original = r["sync"]["merged_sha"] if r["kind"] == "sync" else r["base_sha"]
        require(self.follows(original, self.head) and not self.contains_main(original, self.head),
                "Record merges from main with sync")
        rd = last if same else {"n": len(rounds) + 1, "base_sha": start, "head_sha": self.head,
                                "slices": [], "result": "open", "reviewer_verdict": None,
                                "deferred": [], "minutes_sha256": None}
        if r["kind"] != "slice":
            for prev in rounds[:rd["n"] - 1]:
                self.add_repair(r, prev, files)
        segments, charges = self.scope(r, rd, files)
        if r["kind"] == "join" and not rounds and not pairs and not segments[0][2]:
            r["verdict"] = "pass"
            self.ranges.append(r)
            self.save()
            print("join pass")
            return
        lines = sum(self.lines(x, y, p) for x, y, p in segments)
        self.check_cap(lines)                                          # what the reviewer reads this round
        if r["kind"] == "slice":
            self.check_cap(self.lines(r["base_sha"], self.head))       # the whole slice
        if not same:
            require(r["kind"] != "join" or len(rounds) < 2, "Join review limit reached. Keep PR draft for human review.")
            counts = self.counts()
            exhausted = sorted(k for k in charges if counts.get(k, 0) >= self.max_rounds)
            require(not exhausted, f"Review limit reached for slices {exhausted}. Keep PR draft for human review.")
            rd["slices"] = sorted(charges)
            rounds.append(rd)
            r.update(head_sha=self.head, verdict="pending")
            if not continuing:
                self.ranges.append(r)
            self.save()
        print(review_line(r, rd))
        print(f"Lines: {lines}/{self.cap}")
        print("Counted slices: " + ", ".join(map(str, rd["slices"])))
        for k in rd["slices"]:
            if k != r["n"]:
                print(f"reopens slice {k}")
        if reviewed:
            print(f"Include previous blocking findings from minutes SHA-256 {reviewed['minutes_sha256']}")
        for x, y, paths in segments:
            selected = sorted(self.paths(x, y)) if paths is None else paths
            print("Files: " + json.dumps(selected))
            if paths != []:
                print(shlex.join(["git", "--literal-pathspecs", "-C", self.repo.as_posix(), "diff",
                                  "-z", "--no-renames", f"{x}..{y}", "--", *(paths or [])]))
        self.join_info(pairs, graph)

    def close(self, a):
        r = self.ranges[-1] if self.ranges else None
        require(r and r["rounds"] and r["rounds"][-1]["result"] == "open", "No open review")
        rd = r["rounds"][-1]
        if rd["head_sha"] != self.head:
            rd["result"] = "void"
            self.save()
            raise Refused("HEAD changed; review is void")
        minutes = common.lf(Path(a.minutes).read_bytes())
        lines = [line for line in minutes.decode("utf-8-sig").splitlines() if line.strip()]
        verdicts = [line for line in lines if line.strip().startswith("VERDICT:")]
        require(lines and lines[0] == review_line(r, rd) and verdicts in (["VERDICT: PASS"], ["VERDICT: FAIL"]),
                "Minutes need the exact REVIEW header and one VERDICT: PASS or VERDICT: FAIL", 2)
        reviewer = verdicts[0].split()[1].lower()
        require(reviewer != "fail" or a.verdict != "pass" or a.deferred,
                "A reviewer FAIL needs --deferred findings before closing as pass", 2)
        require(strings(a.deferred), "Deferred findings must be nonempty", 2)
        rd.update(result=a.verdict, reviewer_verdict=reviewer, deferred=a.deferred,
                  minutes_sha256=hashlib.sha256(minutes).hexdigest())
        r["verdict"] = a.verdict
        self.save()

    def check(self, a):
        problems = []
        def check(ok, message):
            if not ok:
                problems.append(message)

        check(hex_id(a.suite_green) and a.suite_green == self.head, "--suite-green must be the full current HEAD")
        previous, n, joined, tasks = self.split, 0, False, set()
        pairs, _ = self.crossings()
        problems.extend(self.link_problems(pairs, a.suite_log))
        for i, r in enumerate(self.ranges):
            label = f"range {i + 1} ({r['kind']})"
            kind, start, end, rounds = r["kind"], r["base_sha"], r["head_sha"], r["rounds"]
            check(start == previous and self.follows(start, end), f"{label}: broken first-parent coverage")
            check(not joined or kind in ("sync", "fix"), f"{label}: only sync and fix can follow join")
            previous = end
            files = self.slice_files(self.ranges[:i])
            original = start
            if kind == "slice":
                n += 1
                check(r["n"] == n and n <= self.max_slices and start != end, f"{label}: invalid slice number or empty slice")
                check(len(set(r["tasks"])) == len(r["tasks"]) and not tasks.intersection(r["tasks"]),
                      f"{label}: duplicate slice tasks")
                tasks.update(r["tasks"])
                check(self.lines(start, end) <= self.cap, f"{label}: line cap exceeded")
            elif kind == "sync":
                original = r["sync"]["merged_sha"]
                try:
                    affected = self.sync_files(start, original, files)
                    check(sorted(affected) == r["sync"]["files"], f"{label}: sync files changed")
                    if r["verdict"] == "clean":
                        check(not affected and end == original and not rounds, f"{label}: sync is not clean")
                except Refused as e:
                    problems.append(f"{label}: {e}")
            elif kind == "join":
                joined = r["verdict"] == "pass"
                check(n > 0 and len(rounds) <= 2, f"{label}: invalid join")
            else:
                check(n > 0 and start != end, f"{label}: fix requires a slice and new commits")
            check(self.follows(original, end) and not self.contains_main(original, end),
                  f"{label}: commits from main outside recorded sync")
            last_reviewed = start
            for rd in rounds:
                segments, charges = self.scope(r, rd, files)
                check(rd["base_sha"] == last_reviewed and self.follows(original, rd["head_sha"])
                      and self.follows(last_reviewed, rd["head_sha"]) and rd["slices"] == sorted(charges),
                      f"{label}: invalid review scope in round {rd['n']}")
                if kind == "fix":
                    check(rd["head_sha"] != last_reviewed and not self.contains_main(start, rd["head_sha"]),
                          f"{label}: invalid fix commits in round {rd['n']}")
                check(sum(self.lines(x, y, p) for x, y, p in segments) <= self.cap,
                      f"{label}: round {rd['n']} line cap exceeded")
                if kind != "slice":
                    self.add_repair(r, rd, files)
                if rd["result"] in ("pass", "fail"):
                    last_reviewed = rd["head_sha"]
                if rd is not rounds[-1]:
                    check(rd["result"] in ("fail", "void"), f"{label}: invalid review sequence")
            if kind == "join" and not rounds:
                shared = sum(map(len, files.values())) != len(set().union(*files.values()))
                check(r["verdict"] == "pass" and start == end and not (shared or pairs), f"{label}: missing join review")
            elif kind != "sync" or r["verdict"] != "clean":
                check(r["verdict"] == "pass" and rounds and rounds[-1]["result"] == "pass"
                      and rounds[-1]["head_sha"] == end, f"{label}: missing pass on range head")
        check(previous == self.head, "Unreviewed commits after the last range")
        check(joined, "A passing join is required")
        for k, count in self.counts().items():
            check(1 <= k <= n and count <= self.max_rounds, f"Slice {k}: invalid review count {count}")
        require(not problems, "\n".join(problems))
        print(f"SLICES OK {self.head}\ngrade B: a human clicks Merge")

    def report(self, a):
        counts = self.counts()
        print("| Range | Lines | Tasks | Verdict | Rounds | Deferred |\n| --- | --- | --- | --- | --- | --- |")
        for r in self.ranges:
            kind, n = r["kind"], r["n"]
            paths = r["sync"]["files"] if kind == "sync" else None
            lines = self.lines(r["base_sha"], r["head_sha"], paths) if kind != "join" else "-"
            deferred = [d.replace("|", "\\|").replace("\n", "<br>") for rd in r["rounds"] for d in rd["deferred"]]
            label = f"slice {n}" if kind == "slice" else kind
            print(f"| {label} | {lines} | {', '.join(r['tasks'])} | {r['verdict']} | "
                  f"{counts.get(n, len(r['rounds']))} | {', '.join(deferred)} |")
        for (x, y), test in self.links().items():
            print(f"- {x} -> {y}: `{test}`")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    for name in ("init", "begin", "close", "sync", "link", "check", "report"):
        cmd = commands.add_parser(name)
        cmd.add_argument("folder", type=Path)
        if name == "init":
            cmd.add_argument("--base", required=True)
        if name in ("begin", "check"):
            cmd.add_argument("--suite-green", required=True)
            cmd.add_argument("--suite-log")
        if name == "begin":
            mode = cmd.add_mutually_exclusive_group()
            mode.add_argument("--tasks")
            mode.add_argument("--join", action="store_true")
            mode.add_argument("--fix", action="store_true")
        if name == "close":
            cmd.add_argument("--verdict", required=True, choices=("pass", "fail"))
            cmd.add_argument("--minutes", required=True)
            cmd.add_argument("--deferred", action="append", default=[])
        if name == "link":
            cmd.add_argument("--from", dest="source", required=True)
            cmd.add_argument("--to", required=True)
            cmd.add_argument("--test", required=True)
    common.utf8_stdio()
    a = parser.parse_args()
    try:
        job = Slices(a.folder)
        lock = nullcontext()
        if a.command not in ("check", "report"):
            job.path.parent.mkdir(exist_ok=True)
            lock = common.locked(job.path.with_suffix(".lock"))
        with lock:
            return job.run(a) or 0
    except Refused as e:
        print(e, file=sys.stderr)
        return e.code
    except subprocess.CalledProcessError as e:
        print(f"Git error: {os.fsdecode(e.stderr).strip() or e}", file=sys.stderr)
    except (OSError, ValueError) as e:
        print(e, file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main())
