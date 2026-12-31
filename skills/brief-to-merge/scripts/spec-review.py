#!/usr/bin/env python3
"""Spec-gate ledger: sizes, declared writers and the exact reviewed version of PRD/SRS/SPEC (steps/1-spec.md, gates 1–3 and 1.6).

Only this script writes <module folder>/.gate/ledger.json. Submitted verdicts enter through flags; BLOCKERS JSON in the minutes
determines which fail votes count.

Usage:
  spec-review.py measure <folder> PRD|SRS|SPEC (--writer <agent id> | --existing) [--path <root file>]
  spec-review.py begin   <folder> [--new-series "<reason>"]
  spec-review.py close   <folder> --coder none|guess --coder-output <file>
                         --verdict <alias>=pass|fail ... --minutes <alias>=<file> ...
  spec-review.py check   <folder>
  spec-review.py chars   <file> ...
Exit: 0 ok · 1 gate not met · 2 bad input (the ledger is not changed).

measure  Right after the subagent of that document returns (quality gates 1/2/3). Records the document's root path, the declared
         writer id and the size. Size = bytes of the root plus its linked chapters; the gate needs MORE than 5,120 (PRD) /
         8,192 (SRS) / 15,360 (SPEC) bytes. Reads only that document (PRD does not need SRS or SPEC). Writer id: the whole argument
         must match ^[A-Za-z0-9][A-Za-z0-9._:-]{0,63}$ (no trimming); declared ids must differ (case-insensitive) across the three
         documents. --existing = a document that already existed (no writer). The machine only sees declared ids; that they are three
         real subagents is a written rule (checked in the behavior tier).
begin    Before the simulated coder and the council. Opens the next round (numbered by the machine) with the list (path, sha256,
         bytes) of every file of the three documents and the bundle hash, and prints `REVIEW s<series>-r<round> <bundle hash>`.
         That line must be the FIRST line of the coder output and of every reviewer's minutes. At most 3 rounds per series; a 4th
         `begin` exits 1. `--new-series "<reason>"` opens a new series (again at most 3 rounds) and records the reason — only after
         the owner answered the remaining questions, or to edit a version that passed (written rule; the machine cannot verify it).
close    Closes the open round. The verdict aliases and the minutes aliases must equal models.docs_council of .brief-to-merge.yml
         exactly (read through check-config's effective()). Every evidence file must start with the round's REVIEW line. Evidence is
         copied to .gate/evidence/ with its sha256. Each reviewer must provide one BLOCKERS JSON array (`[]` for pass), or the round
         stays open. A fail vote needs at least one valid BLOCKERS entry (references/spec-gate.md §6).
         Otherwise the vote becomes pass, with reasons and rejected entries recorded as suggestions. Result: pass iff --coder none
         and every effective verdict is pass; fail otherwise; void if the documents changed after begin (it still counts).
check    Start of step 2 and step 3. Exit 0 only when the last round of the last series is pass and the files on disk (recomputed
         from the recorded roots) equal that round's list. Prints the root path of each document: read exactly those.
chars    Characters of each file, to compare with docs.max_chars (steps/1-spec.md, A12). An invalid byte counts as one.
Small    Mode: small in BRIEF.md reviews BRIEF + one short SPEC, with the first council alias outside the recorded SPEC writer's vendor.
         Its series has an initial review and at most one round to verify fixes.

Linked chapters (one level, root only): a regular file (not a symlink) in the root's folder named <DOC>-<name>.md, linked as
`](DOC-x.md)`, `](./DOC-x.md)` or `](<DOC-x.md>)` (optional #anchor) on a NORMAL line: indent <= 3 spaces, not starting with `>`,
outside fenced blocks (CommonMark: the closing fence uses the same character, is at least as long, and has only spaces after it),
outside HTML comments, after removing inline code spans (backtick runs of equal length). A real <DOC>-*.md file in the folder
(except <DOC>-CHANGELOG.md) whose name appears in the root but not as a valid link → exit 1 naming it (no guessing). The same rule
and the same case table are used by analyze.ts and inventory.ts (scripts/chapter-links.ts).
Encoding: the root is read as UTF-8 bytes (invalid bytes → U+FFFD, one leading byte-order mark dropped). Sizes, hashes and
character counts take CRLF as LF, so a Windows checkout of a reviewed document is still the reviewed version.

Where documents may live: the module folder; PRD and SRS also anywhere under docs.prd_srs of .brief-to-merge.yml (read through
check-config's effective(), the one config reader) — for repos that keep PRD/SRS apart from the SPEC. Paths in the ledger are
relative to the module folder.
Integrity: every ledger change is read-check-write under one lock (.gate/ledger.lock); `check` is read-only (no lock, no write).
A ledger that is not this exact format (version 1, every pass/fail round with its coder result and one verdict plus one evidence
file per reviewer) is refused, never guessed; `check` also needs the deciding round's reviewers to equal models.docs_council of the
effective config (after a council change: open a new series so the new council reviews everything). Any change of the
documents between begin and close makes the round void (found by close or by the next begin); a void round keeps nothing
submitted for it.
A folder still holding the records of the dropped `stamp` command (.gate/review.json, simulated-coder.txt, council-round-*.md) is
refused until they are removed: one record, one answer.
"""
from __future__ import annotations

import argparse
import hashlib
import importlib.util
import json
import os
import re
import subprocess
import sys
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))
import b2m_common as common  # noqa: E402

DOCS = ("PRD", "SRS", "SPEC")
MIN_BYTES = {"PRD": 5120, "SRS": 8192, "SPEC": 15360}
MAX_ROUNDS = 3
SMALL_MAX_ROUNDS = 2
WRITER_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:-]{0,63}")
OPEN_FENCE = re.compile(r"^ {0,3}(`{3,}|~{3,})(.*)$")
CLOSE_FENCE = re.compile(r"^ {0,3}(`{3,}|~{3,})[ \t]*$")
BLOCKER_GROUPS = ("money", "permissions", "data")


class Refused(Exception):
    """The documents cannot be read without guessing (exit 1)."""


# ------------------------------------------------------------------ linked chapters (same rule as scripts/chapter-links.ts)
def _run(s: str, i: int) -> int:
    j = i
    while j < len(s) and s[j] == "`":
        j += 1
    return j - i


def _strip_inline(s: str, in_comment: bool) -> tuple[str, bool]:
    out, i = [], 0
    while i < len(s):
        if in_comment:
            j = s.find("-->", i)
            if j < 0:
                return "".join(out), True
            i, in_comment = j + 3, False
            continue
        if s.startswith("<!--", i):
            in_comment, i = True, i + 4
            continue
        if s[i] == "`":
            n = _run(s, i)
            j, end = i + n, -1
            while j < len(s):
                if s[j] == "`":
                    m = _run(s, j)
                    if m == n:
                        end = j + m
                        break
                    j += m
                else:
                    j += 1
            if end >= 0:
                out.append(" ")
                i = end
            else:
                out.append(s[i:i + n])
                i += n
            continue
        out.append(s[i])
        i += 1
    return "".join(out), in_comment


def normal_lines(text: str) -> list[str]:
    fence, in_comment, out = None, False, []
    for line in re.split(r"\r\n|\n|\r", text):
        if fence:
            m = CLOSE_FENCE.match(line)
            if m and m.group(1)[0] == fence[0] and len(m.group(1)) >= fence[1]:
                fence = None
            continue
        indent = len(line) - len(line.lstrip(" "))
        normal = indent <= 3 and line[indent:indent + 1] not in ("\t", ">")
        if not in_comment:
            m = OPEN_FENCE.match(line)
            if m and not (m.group(1)[0] == "`" and "`" in m.group(2)):
                fence = (m.group(1)[0], len(m.group(1)))
                continue
            if not normal:
                continue
        kept, in_comment = _strip_inline(line, in_comment)   # a comment may close on any line; only normal lines are kept
        if normal:
            out.append(kept)
    return out


def decode(data: bytes) -> str:
    """The text every reader sees: UTF-8, invalid bytes replaced by U+FFFD, one leading byte-order mark dropped."""
    text = data.decode("utf-8", "replace")
    return text[1:] if text.startswith("\ufeff") else text


def chapter_links(text: str, prefix: str) -> list[str]:
    """Names of the chapters a root document links, in link order (`[title](PREFIX-x.md)` on a normal line)."""
    name = re.escape(prefix) + r"-[A-Za-z0-9._-]+\.md"
    link = re.compile(r"\]\((?:<(?:\./)?(" + name + r")(?:#[^<>\s]*)?>|(?:\./)?(" + name + r")(?:#[^()<>\s]*)?)\)")
    links: list[str] = []
    for line in normal_lines(text):
        for m in link.finditer(line):
            n = m.group(1) or m.group(2)
            if n not in links:
                links.append(n)
    return links


def chapter_files(root: Path, prefix: str) -> list[Path]:
    """[root, linked chapters in link order]; raises Refused when the root or a chapter is not a plain file, a linked chapter is
    missing, or a real chapter file is named in the root without a valid link."""
    if common.is_link(root) or not root.is_file():
        raise Refused(f"{root.name}: the root document must be a regular file (not a symlink)")
    text = decode(root.read_bytes())
    links = chapter_links(text, prefix)
    problems, files = [], [root]
    for n in links:
        p = root.parent / n
        if not os.path.lexists(p):
            problems.append(f"{prefix}: linked chapter {n} is missing")
        elif common.is_link(p) or not p.is_file():
            problems.append(f"{prefix}: linked chapter {n} must be a regular file (not a symlink)")
        else:
            files.append(p)
    for n in sorted(os.listdir(root.parent)):
        if (n.startswith(prefix + "-") and n.endswith(".md") and n != f"{prefix}-CHANGELOG.md" and n not in links
                and n in text):
            problems.append(f"{prefix}: {n} is named in {root.name} but not as a valid chapter link "
                            f"(`[title]({n})` on a normal line) — link it or remove the mention")
    if problems:
        raise Refused("; ".join(problems))
    return files


# ------------------------------------------------------------------ ledger
STATES = ("open", "pass", "fail", "void")
OLD_RECORDS = ("review.json", "simulated-coder.txt")


def read_lf(p: Path) -> bytes:
    """A document or its evidence as it is hashed and measured: a CRLF checkout of the same text is the same version."""
    return common.lf(p.read_bytes())


def sha(p: Path) -> str:
    return hashlib.sha256(read_lf(p)).hexdigest()


def ledger_path(folder: Path) -> Path:
    return folder / ".gate" / "ledger.json"


class Malformed(ValueError):
    pass


def _int(x) -> bool:
    return type(x) is int


def small_brief(folder: Path) -> bytes | None:
    # Same BRIEF fields as scripts/source-docs.ts.
    path = folder / "BRIEF.md"
    if not os.path.lexists(path):
        return None
    if not path.is_file():
        raise ValueError("BRIEF.md must point to a regular file")
    if common.is_link(path):
        git = subprocess.run(["git", "-C", str(folder), "rev-parse", "--show-toplevel"], capture_output=True, encoding="utf-8")
        repo = Path(git.stdout.strip()) if git.returncode == 0 else folder
        if not inside(os.path.realpath(path), os.path.realpath(repo)):
            raise ValueError("BRIEF.md points outside the repository")
    data = read_lf(path)
    lines = [line.rstrip() for line in re.split(r"\r\n|\n|\r", decode(data))]
    if "Mode: small" not in lines:
        return None
    modes = [line for line in lines if line.startswith("Mode:")]
    estimates = [line for line in lines if line.startswith("Estimated lines:")]
    estimate = re.fullmatch(r"Estimated lines: ([0-9]+)", estimates[0]) if estimates else None
    if len(modes) != 1 or len(estimates) != 1 or not estimate or int(estimate[1]) > 150:
        raise ValueError("Mode: small needs one Mode and Estimated lines: N (0–150) in BRIEF.md")
    return data


def is_small_bundle(files: list[dict]) -> bool:
    return any(f["doc"] == "BRIEF" for f in files)


def _validate(led, folder: Path) -> None:
    """The one accepted format. Anything else → Malformed (never read as a default). The reviewers every closed round must
    have — one verdict and one evidence file each — come ONLY from models.docs_council of the effective config, never from the
    ledger itself."""
    def need(cond, what):
        if not cond:
            raise Malformed(f"ledger is malformed: {what}")
    need(isinstance(led, dict) and _int(led.get("version")) and led["version"] == 1, "version must be the number 1")
    need(isinstance(led.get("docs"), dict) and isinstance(led.get("series"), list), "docs and series are required")
    for doc, d in led["docs"].items():
        need(doc in DOCS and isinstance(d, dict) and isinstance(d.get("root"), str) and type(d.get("existing")) is bool
             and _int(d.get("bytes"))
             and (d["existing"] and d.get("writer") is None or not d["existing"] and isinstance(d.get("writer"), str)
                  and WRITER_ID.fullmatch(d["writer"])), f"docs.{doc}")
    for i, se in enumerate(led["series"], 1):
        need(isinstance(se, dict) and _int(se.get("n")) and se["n"] == i and isinstance(se.get("rounds"), list)
             and 1 <= len(se["rounds"]) <= MAX_ROUNDS
             and (i == 1 and se.get("reason") is None or isinstance(se.get("reason"), str) and se["reason"].strip() != ""),
             f"series {i} (a series after the first needs its reason)")
        need("kind" not in se, f"series {i}: unknown field kind")
        small_series = None
        for j, r in enumerate(se["rounds"], 1):
            where = f"series {i} round {j}"
            need(isinstance(r, dict) and _int(r.get("n")) and r["n"] == j and r.get("state") in STATES
                 and isinstance(r.get("files"), list) and r["files"]
                 and all(isinstance(f, dict) and set(f) == {"doc", "path", "sha256", "bytes"} and _int(f["bytes"])
                         and f["doc"] in (*DOCS, "BRIEF") and isinstance(f["path"], str) and isinstance(f["sha256"], str) for f in r["files"])
                 and r.get("bundle") == bundle_hash(r["files"]) and r.get("line") == f"REVIEW s{i}-r{j} {r['bundle']}", where)
            small = is_small_bundle(r["files"])
            if small_series is None:
                small_series = small
            need(small == small_series and (not small or j <= SMALL_MAX_ROUNDS and
                 [(f["doc"], f["path"]) for f in r["files"]] == [("BRIEF", "BRIEF.md"), ("SPEC", "SPEC.md")]),
                 f"{where}: small-work review series")
            need(r["state"] != "open" or (i, j) == (len(led["series"]), len(se["rounds"])), f"{where}: only the last round may be open")
            if r["state"] == "open":
                need(set(r) == {"n", "state", "files", "bundle", "line"}, f"{where}: an open round has no results")
                continue
            if r["state"] == "void":
                # a void round never decides anything; earlier kits also kept what was submitted for it
                need(set(r) <= {"n", "state", "files", "bundle", "line", "reason", "coder", "verdicts", "evidence"}
                     and isinstance(r.get("reason", ""), str), f"{where}: void round fields")
                continue
            need(set(r) - {"suggestions"} == {"n", "state", "files", "bundle", "line", "coder", "verdicts", "evidence"},
                 f"{where}: fields")
            v, ev = r["verdicts"], r["evidence"]
            need(r["coder"] in ("none", "guess"), f"{where}: coder result")
            need(isinstance(v, dict) and v and all(isinstance(k, str) and x in ("pass", "fail") for k, x in v.items()),
                 f"{where}: verdicts")
            need(isinstance(ev, list) and all(isinstance(e, dict) and set(e) == {"role", "path", "sha256"}
                                              and isinstance(e["path"], str) and isinstance(e["sha256"], str) for e in ev)
                 and sorted(e["role"] for e in ev) == sorted(["coder", *v]),
                 f"{where}: exactly one evidence file for the coder and for each reviewer with a verdict")
            suggestions = r.get("suggestions", [])
            need(isinstance(suggestions, list) and all(
                isinstance(x, dict) and isinstance(x.get("reviewer"), str) and x["reviewer"] in v
                and isinstance(x.get("reason"), str)
                and (set(x) == {"reviewer", "reason"} or
                     set(x) == {"reviewer", "reason", "index", "quote"} and _int(x["index"]) and x["index"] > 0
                     and (x["quote"] is None or isinstance(x["quote"], str)))
                for x in suggestions), f"{where}: suggestions")
            need(r["state"] == ("pass" if r["coder"] == "none" and all(x == "pass" for x in v.values()) else "fail"),
                 f"{where}: state does not follow from the recorded results")


def refuse_old_records(folder: Path) -> None:
    gate = folder / ".gate"
    old = [n for n in OLD_RECORDS if (gate / n).exists()] + sorted(p.name for p in gate.glob("council-round-*.md"))
    if old:
        raise Malformed(f".gate/ still holds records of the dropped `spec-review.py stamp` ({', '.join(old)}). They are not "
                        "migrated (they carry no REVIEW line): remove them (git rm), then measure and run a new review round")


def load(folder: Path) -> dict:
    refuse_old_records(folder)
    p = ledger_path(folder)
    if not p.exists():
        return {"version": 1, "docs": {}, "series": []}
    try:
        led = json.loads(p.read_text(encoding="utf-8"))
    except ValueError as e:
        raise Malformed(f"ledger is not JSON: {e}")
    _validate(led, folder)
    return led


def save(folder: Path, led: dict) -> None:
    _validate(led, folder)
    p = ledger_path(folder)
    tmp = p.with_name(p.name + ".tmp")
    common.write_text(tmp, json.dumps(led, indent=2) + "\n")
    common.replace(tmp, p)


def locked(folder: Path):
    """Every ledger read-check-write (measure, begin, close) runs under one exclusive lock on .gate/ledger.lock. `check` only
    reads: the ledger is always replaced whole (os.replace), so one read is a consistent snapshot without a lock."""
    (folder / ".gate").mkdir(exist_ok=True)
    return common.locked(folder / ".gate" / "ledger.lock")


def rel_to(folder: Path, p: Path) -> str:
    return Path(os.path.relpath(os.path.abspath(p), os.path.abspath(folder))).as_posix()


def bundle(folder: Path, led: dict, *, texts: list[str] | None = None) -> list[dict]:
    """Recompute the documents from the recorded roots and the current BRIEF."""
    brief = small_brief(folder)
    out = []

    def add(doc: str, path: str, data: bytes) -> None:
        out.append({"doc": doc, "path": path, "sha256": hashlib.sha256(data).hexdigest(), "bytes": len(data)})
        if texts is not None:
            texts.append(re.sub(r"\s+", "", decode(data)))

    if brief is not None:
        add("BRIEF", "BRIEF.md", brief)
    docs = ("SPEC",) if brief is not None else DOCS
    for doc in docs:
        d = led["docs"].get(doc)
        if not isinstance(d, dict) or not isinstance(d.get("root"), str):
            raise ValueError(f"{doc} was never measured — run `spec-review.py measure <folder> {doc} --writer <id>` first")
        paths = chapter_files(folder / d["root"], doc)
        for p in paths:
            data = read_lf(p)
            if brief is not None and (len(paths) != 1 or d["root"] != "SPEC.md" or not decode(data).strip()):
                raise ValueError("Mode: small requires one nonempty SPEC.md without linked chapters")
            add(doc, rel_to(folder, p), data)
    return out


def bundle_hash(files: list[dict]) -> str:
    return hashlib.sha256(json.dumps(files, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def gate_problems(led: dict, files: list[dict]) -> list[str]:
    if is_small_bundle(files):
        return []
    problems = []
    for doc in DOCS:
        size = sum(f["bytes"] for f in files if f["doc"] == doc)
        if size <= MIN_BYTES[doc]:
            problems.append(f"{doc} is {size} bytes (root + linked chapters); the gate needs more than {MIN_BYTES[doc]} bytes")
    ids = [led["docs"][d].get("writer") for d in DOCS if not led["docs"][d].get("existing")]
    if len({i.lower() for i in ids}) != len(ids):
        problems.append(f"declared writer ids must differ: {ids}")
    return problems


def last_round(led: dict):
    if not led["series"]:
        return None, None
    s = led["series"][-1]
    return s, s["rounds"][-1]


def config(folder: Path):
    """(repo root, effective config, checker) for the nearest .brief-to-merge.yml."""
    for d in [Path(os.path.abspath(folder)), *Path(os.path.abspath(folder)).parents]:
        y = d / ".brief-to-merge.yml"
        if y.is_file():
            spec = importlib.util.spec_from_file_location("check_config", Path(__file__).with_name("check-config.py"))
            cc = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(cc)
            eff, errors = cc.effective(y.read_text(encoding="utf-8"))
            if errors:
                raise ValueError(f"{y}: {len(errors)} config error(s) — run check-config.py and fix them first")
            return d, eff, cc
    return None, None, None


def council(folder: Path, led: dict, small: bool) -> list[str]:
    _, eff, cc = config(folder)
    if eff is None:
        raise ValueError("no .brief-to-merge.yml found above the module folder (models.docs_council names the reviewers)")
    models = eff["models"]
    aliases = models["docs_council"]
    if not small:
        return list(aliases)
    writer = led["docs"].get("SPEC", {}).get("writer") or ""
    writer_alias = re.split(r"[._:-]", writer.lower(), maxsplit=1)[0]
    writer_vendor = cc.ALIASES.get(writer_alias)
    if writer_vendor is None:
        raise ValueError("Mode: small needs a SPEC writer id starting with a model alias (measure SPEC --writer <alias>)")
    reviewer = next((alias for alias in aliases if cc.ALIASES[alias] != writer_vendor), None)
    if reviewer is None:
        raise ValueError(f"Mode: small needs one docs_council reviewer from a different vendor than the SPEC writer {writer!r}")
    return [reviewer]


def inside(p: str, base: str) -> bool:
    return common.inside(p, base)


# ------------------------------------------------------------------ commands
def locate(folder: Path, doc: str, root: Path) -> Path:
    """The absolute root path, or ValueError when it is not an existing document where that document may live."""
    root = Path(os.path.abspath(root))
    allowed = [os.path.abspath(folder)]
    if doc in ("PRD", "SRS") and not inside(str(root), allowed[0]):
        repo, eff, _ = config(folder)
        if eff is not None and eff["docs"].get("prd_srs"):
            allowed.append(os.path.abspath(repo / eff["docs"]["prd_srs"]))
    if not any(inside(str(root), b) for b in allowed) or not any(inside(os.path.realpath(root), os.path.realpath(b)) for b in allowed):
        raise ValueError(f"{root} is not inside the module folder{' or docs.prd_srs' if doc != 'SPEC' else ''} ({', '.join(allowed)})")
    if not os.path.lexists(root):
        raise ValueError(f"{root}: no such document")
    return root


def cmd_measure(folder: Path, a) -> int:
    if (a.writer is None) == (not a.existing):
        print("measure needs exactly one of --writer <agent id> or --existing", file=sys.stderr)
        return 2
    if a.writer is not None and not WRITER_ID.fullmatch(a.writer):
        print(f"writer id {a.writer!r} is not allowed: ^[A-Za-z0-9][A-Za-z0-9._:-]{{0,63}}$ on the whole argument", file=sys.stderr)
        return 2
    small = small_brief(folder) is not None
    if small and a.doc != "SPEC":
        print("Mode: small measures SPEC.md only", file=sys.stderr)
        return 2
    try:
        root = locate(folder, a.doc, Path(a.path) if a.path else folder / f"{a.doc}.md")
    except ValueError as e:
        print(str(e), file=sys.stderr)
        return 2
    try:
        files = chapter_files(root, a.doc)
    except Refused as e:
        print(f"REFUSED {e}", file=sys.stderr)
        return 1
    size = sum(len(read_lf(p)) for p in files)
    rel = rel_to(folder, root)
    if small and (rel != "SPEC.md" or len(files) != 1 or not decode(root.read_bytes()).strip()):
        print("Mode: small requires one nonempty SPEC.md without linked chapters", file=sys.stderr)
        return 1
    minimum = 0 if small else MIN_BYTES[a.doc]
    print(json.dumps({"doc": a.doc, "root": rel, "files": [rel_to(folder, p) for p in files], "bytes": size,
                      "needs_more_than": minimum}))
    if size <= minimum:
        print(f"{a.doc} is {size} bytes (root + linked chapters); quality gate needs more than {minimum} bytes — not recorded",
              file=sys.stderr)
        return 1
    with locked(folder):
        led = load(folder)
        other_docs = () if small else led["docs"].items()
        for doc, d in other_docs:
            if doc != a.doc and a.writer is not None and isinstance(d.get("writer"), str) and d["writer"].lower() == a.writer.lower():
                print(f"writer id {a.writer!r} already wrote {doc}: each document is written by its own subagent", file=sys.stderr)
                return 2
        led["docs"][a.doc] = {"root": rel, "writer": a.writer, "existing": bool(a.existing), "bytes": size}
        save(folder, led)
    return 0


def cmd_begin(folder: Path, a) -> int:
    if a.new_series is not None and not a.new_series.strip():
        print("--new-series needs a reason", file=sys.stderr)
        return 2
    with locked(folder):
        led = load(folder)
        s, r = last_round(led)
        if r and r["state"] == "open":
            if current_bundle(folder, led) == r["bundle"]:
                print(f"round {r['line'].split()[1]} is still open — close it first", file=sys.stderr)
                return 1
            void(r, "the documents changed after begin (found by the next begin)")
            save(folder, led)                                     # recorded even if this begin is refused below
        try:
            files = bundle(folder, led)
            problems = gate_problems(led, files)
        except (Refused, ValueError) as e:
            problems = [str(e)]
        if problems:
            for p in problems:
                print(f"NOT OPENED: {p}", file=sys.stderr)
            return 1
        small = is_small_bundle(files)
        max_rounds = SMALL_MAX_ROUNDS if small else MAX_ROUNDS
        if r and small != is_small_bundle(r["files"]) and a.new_series is None:
            print("Changing BRIEF mode requires --new-series with a reason", file=sys.stderr)
            return 1
        if small:
            aliases = council(folder, led, small)
            if r and is_small_bundle(r["files"]):
                if a.new_series is not None and r["state"] != "pass":
                    print("Mode: small uses the current series for fixes. If it cannot pass within two rounds, use the full path.", file=sys.stderr)
                    return 1
                if a.new_series is None and r["state"] == "pass":
                    print("Mode: small passed. If the reviewed version needs edits, open a new series with a reason.", file=sys.stderr)
                    return 1
                if a.new_series is None and "verdicts" in r and set(aliases) != set(r["verdicts"]):
                    print("Mode: small uses the original reviewer to verify fixes", file=sys.stderr)
                    return 1
        if a.new_series is None and s and len(s["rounds"]) >= max_rounds:
            if small:
                print("Mode: small already used its review and fix rounds. Use the full path for unresolved blockers, "
                      "or open a new series for edits to a passed version.", file=sys.stderr)
                return 1
            print(f"series {s['n']} already used {MAX_ROUNDS} rounds: no round {MAX_ROUNDS + 1}. Send the remaining questions to the "
                  "owner (S4); after the answers, open a new series with --new-series \"<reason>\"", file=sys.stderr)
            return 1
        reason = a.new_series
        if reason is not None or not s:
            led["series"].append({"n": len(led["series"]) + 1, "reason": reason, "rounds": []})
        s = led["series"][-1]
        n = len(s["rounds"]) + 1
        h = bundle_hash(files)
        line = f"REVIEW s{s['n']}-r{n} {h}"
        s["rounds"].append({"n": n, "state": "open", "files": files, "bundle": h, "line": line})
        save(folder, led)
    print(line)
    return 0


def _pairs(items, what: str, values=None) -> dict:
    out = {}
    for it in items or []:
        k, sep, v = it.partition("=")
        if not sep or not k or not v or k in out or (values and v not in values):
            raise ValueError(f"bad or duplicate --{what} {it!r}")
        out[k] = v
    return out


def current_bundle(folder: Path, led: dict, *, texts: list[str] | None = None):
    try:
        return bundle_hash(bundle(folder, led, texts=texts))
    except (Refused, ValueError, OSError):
        return None


def void(r: dict, why: str) -> None:
    """Documents changed between begin and close: the round becomes void and still counts. Nothing submitted for it is kept."""
    for k in ("coder", "verdicts", "evidence"):
        r.pop(k, None)
    r.update(state="void", reason=why)


def first_line(data: bytes) -> str:
    return re.split(r"\r\n|\n|\r", decode(data), maxsplit=1)[0]


def invalid_json_constant(value: str) -> None:
    raise ValueError(f"{value} is not a JSON value")


def read_blockers(data: bytes) -> list:
    lines = re.split(r"\r\n|\n|\r", decode(data))
    starts = [i for i, line in enumerate(lines) if line == "```json BLOCKERS"]
    if not starts:
        raise ValueError("BLOCKERS block is missing")
    if len(starts) != 1:
        raise ValueError("minutes must contain a single BLOCKERS block")
    start = starts[0] + 1
    try:
        end = lines.index("```", start)
    except ValueError:
        raise ValueError("BLOCKERS closing fence is missing") from None
    try:
        blockers = json.loads("\n".join(lines[start:end]), parse_constant=invalid_json_constant)
    except (ValueError, RecursionError) as e:
        raise ValueError(f"BLOCKERS is invalid JSON: {e}") from e
    if not isinstance(blockers, list):
        raise ValueError("BLOCKERS must be a JSON array")
    return blockers


def review_blockers(blockers: list, texts: list[str], verdict: str) -> tuple[str, list[dict]]:
    suggestions = []
    valid = False
    for index, blocker in enumerate(blockers, 1):
        quote = blocker.get("quote") if isinstance(blocker, dict) else None
        normalized = re.sub(r"\s+", "", quote) if isinstance(quote, str) else ""
        reasons = []
        if not isinstance(blocker, dict):
            reasons.append("entry must be a JSON object")
        else:
            if not normalized:
                reasons.append("quote must be a non-empty string")
            elif not any(normalized in doc for doc in texts):
                reasons.append("quote not found in the reviewed documents")
            if blocker.get("group") not in BLOCKER_GROUPS:
                reasons.append("group must be money, permissions or data")
            if not isinstance(blocker.get("example"), str) or not blocker["example"].strip():
                reasons.append("example must be a non-empty string")
        if reasons:
            suggestions.append({"index": index, "quote": quote if isinstance(quote, str) else None,
                                "reason": "; ".join(reasons)})
        else:
            valid = True
    if verdict == "fail" and not valid:
        suggestions.append({"reason": "fail → pass: no valid BLOCKERS entry"})
        verdict = "pass"
    return verdict, suggestions


def cmd_close(folder: Path, a) -> int:
    try:
        verdicts = _pairs(a.verdict, "verdict", ("pass", "fail"))
        minutes = _pairs(a.minutes, "minutes")
    except ValueError as e:
        print(str(e), file=sys.stderr)
        return 2
    with locked(folder):
        led = load(folder)
        s, r = last_round(led)
        if not r or r["state"] != "open":
            print("no open round — run `spec-review.py begin <folder>` first", file=sys.stderr)
            return 1
        tag = f"s{s['n']}-r{r['n']}"
        small = is_small_bundle(r["files"])
        aliases = council(folder, led, small)
        if small and r["n"] > 1:
            previous = s["rounds"][-2].get("verdicts")
            if previous and set(aliases) != set(previous):
                print("Mode: small uses the original reviewer to verify fixes", file=sys.stderr)
                return 2
        if not aliases or len(set(aliases)) != len(aliases) or set(verdicts) != set(aliases) or set(minutes) != set(aliases):
            print(f"--verdict and --minutes must name exactly the council {aliases} (got verdicts {sorted(verdicts)}, minutes "
                  f"{sorted(minutes)})", file=sys.stderr)
            return 2
        evidence = {"coder": Path(a.coder_output), **{al: Path(f) for al, f in minutes.items()}}
        for k, p in evidence.items():
            if not p.is_file():
                print(f"evidence file for {k} not found: {p}", file=sys.stderr)
                return 2
        texts: list[str] = []
        if current_bundle(folder, led, texts=texts) != r["bundle"]:
            void(r, "the documents changed between begin and close")
            save(folder, led)
            print(f"VOID {tag}: the documents changed between begin and close — this round counts and nothing submitted for it "
                  "is kept; begin a new one", file=sys.stderr)
            return 1
        submitted = {role: read_lf(path) for role, path in evidence.items()}
        blockers = {}
        for alias in aliases:
            try:
                blockers[alias] = read_blockers(submitted[alias])
                if verdicts[alias] == "pass" and blockers[alias]:
                    raise ValueError("pass verdict requires an empty BLOCKERS array []")
            except ValueError as e:
                print(f"REFUSED minutes for {alias}: {e}; the round stays open", file=sys.stderr)
                return 1
        stale = [role for role, data in submitted.items() if first_line(data) != r["line"]]
        if stale:
            print(f"REFUSED evidence {stale}: the first line must be exactly `{r['line']}` (minutes of another round are not "
                  "accepted); the round stays open", file=sys.stderr)
            return 1
        suggestions = []
        for alias in aliases:
            verdicts[alias], notes = review_blockers(blockers[alias], texts, verdicts[alias])
            suggestions.extend({"reviewer": alias, **note} for note in notes)
        ev_dir = folder / ".gate" / "evidence"
        ev_dir.mkdir(parents=True, exist_ok=True)
        recorded = []
        for k, p in evidence.items():
            dest = ev_dir / f"{tag}-{k}{p.suffix or '.txt'}"
            data = submitted[k]
            dest.write_bytes(data)
            recorded.append({"role": k, "path": rel_to(folder, dest), "sha256": hashlib.sha256(data).hexdigest()})
        r.update(coder=a.coder, verdicts=verdicts, evidence=recorded,
                 state="pass" if a.coder == "none" and all(v == "pass" for v in verdicts.values()) else "fail")
        if suggestions:
            r["suggestions"] = suggestions
        save(folder, led)
    print(f"{tag} {r['state'].upper()}")
    return 0 if r["state"] == "pass" else 1


def cmd_check(folder: Path, a) -> int:
    try:
        led = load(folder)              # read-only: one read of a file only ever replaced whole (os.replace) — no lock, no write
        s, r = last_round(led)
        if not r:
            raise ValueError("no review round recorded — the spec gate has not run (steps/1-spec.md 1.6)")
        if r["state"] != "pass":
            raise ValueError(f"last round {r['line'].split()[1]} is {r['state']}, not pass")
        council_set = set(council(folder, led, is_small_bundle(r["files"])))
        if set(r["verdicts"]) != council_set:
            raise ValueError(f"round {r['line'].split()[1]} was reviewed by {sorted(r['verdicts'])}, but models.docs_council is "
                             f"{sorted(council_set)} — open a new series (--new-series \"<reason>\") so this council reviews it")
        files = bundle(folder, led)
        problems = gate_problems(led, files)
    except (Refused, ValueError, OSError, KeyError, TypeError, AttributeError) as e:
        print(f"NOT REVIEWED: {e}", file=sys.stderr)
        return 1
    if files != r["files"]:
        old = {f["path"]: f for f in r["files"]}
        new = {f["path"]: f for f in files}
        changed = sorted(p for p in set(old) | set(new) if old.get(p) != new.get(p))
        problems.append(f"CHANGED SINCE REVIEW: {', '.join(changed)} — a new version: begin a new round (simulated coder + council)")
    for e in r["evidence"]:
        p = folder / e["path"]
        if linked(folder, p) or not p.is_file() or sha(p) != e["sha256"] or first_line(p.read_bytes()) != r["line"]:
            problems.append(f"evidence {e['path']} missing, changed or not of this round")
    for p in problems:
        print(p, file=sys.stderr)
    if problems:
        return 1
    for doc in dict.fromkeys(f["doc"] for f in files):
        root = "BRIEF.md" if doc == "BRIEF" else led["docs"][doc]["root"]
        print(f"{doc}: {(folder / root).as_posix()}")
    print(f"reviewed version {r['line'].split()[1]}: {len(files)} files unchanged")
    return 0


def cmd_chars(names: list[str]) -> int:
    for name in names:
        try:
            print(f"{len(read_lf(Path(name)).decode('utf-8', 'replace'))} {name}")
        except OSError as e:
            print(f"cannot read {name}: {e.strerror}", file=sys.stderr)
            return 2
    return 0


def linked(folder: Path, p: Path) -> bool:
    """True if `p` or any folder between the module folder and it is a symlink: evidence is read only from real files in .gate/."""
    q = p
    while q != folder and q != q.parent:
        if common.is_link(q):
            return True
        q = q.parent
    return False


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Spec-gate ledger (steps/1-spec.md).")
    sub = ap.add_subparsers(dest="cmd", required=True)
    m = sub.add_parser("measure")
    m.add_argument("folder")
    m.add_argument("doc", choices=DOCS)
    m.add_argument("--writer")
    m.add_argument("--existing", action="store_true")
    m.add_argument("--path")
    b = sub.add_parser("begin")
    b.add_argument("folder")
    b.add_argument("--new-series", metavar="REASON")
    c = sub.add_parser("close")
    c.add_argument("folder")
    c.add_argument("--coder", choices=("none", "guess"), required=True)
    c.add_argument("--coder-output", required=True)
    c.add_argument("--verdict", action="append")
    c.add_argument("--minutes", action="append")
    k = sub.add_parser("check")
    k.add_argument("folder")
    n = sub.add_parser("chars")
    n.add_argument("files", nargs="+")
    common.utf8_stdio()
    a = ap.parse_args(argv)
    if a.cmd == "chars":
        return cmd_chars(a.files)
    folder = Path(a.folder)
    if not folder.is_dir():
        print(f"module folder not found: {folder}", file=sys.stderr)
        return 2
    try:
        return {"measure": cmd_measure, "begin": cmd_begin, "close": cmd_close, "check": cmd_check}[a.cmd](folder, a)
    except (ValueError, OSError) as e:
        print(f"ledger error: {e}", file=sys.stderr)
        return 1 if a.cmd == "check" else 2


if __name__ == "__main__":
    sys.exit(main())
