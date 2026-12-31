#!/usr/bin/env python3
"""Measure a PR against the size cap: lines of CODE (added + deleted), excluding tests, docs, generated files and lockfiles.

Usage: python3 measure-pr.py <base-ref> [--cap 800] [--repo .]
   or: python3 measure-pr.py --range <base>..<head> [--cap 800] [--repo .]
  Prints "<lines> <cap>". Exit 0 = within cap (exactly cap is within), 6 = over cap -> split the PR, 2 = cannot measure.
The counting patterns below must stay identical to those of the project's own review gate, if it has one.
A change of line ends only (CRLF against LF) is not a change of code.
Renames are counted as delete + add (`--no-renames`), so a moved file is new code to review.
Base = merge-base(<base>, HEAD). A gate that also subtracts default-branch code merged into the branch ("effective base") stays authoritative.
"""
from __future__ import annotations

import fnmatch
import argparse, os, re, subprocess, sys

# Code helper / runner files inside test or docs folders count as code; any path with whitespace is never exempt.
IS_TEST = re.compile(r"\A(?!.*\s)(.*\.(test|spec)\.[cm]?[jt]sx?\Z|(.*/)?(__tests__|tests?|e2e)/(?!.*\.([cm]?[jt]sx?|py|sh)\Z))", re.S)
IS_DOC = re.compile(r"\A(?!.*\s)(.*\.mdx?\Z|(docs/|(.*/)?\.product-dev-team/)(?!.*\.([cm]?[jt]sx?|py|sh)\Z))", re.S)
GENERATED = [":(exclude)pnpm-lock.yaml", ":(exclude)package-lock.json", ":(exclude)yarn.lock", ":(exclude)**/*.lock",
             ":(exclude)**/*.min.js", ":(exclude)**/*.snap"]
# Generated files are matched by FILE NAME (a folder named package-lock.json/ must not hide code inside it).
GENERATED_NAMES = ("pnpm-lock.yaml", "package-lock.json", "yarn.lock", "*.lock", "*.min.js", "*.snap")


def count_numstat(out: bytes) -> int:
    n = 0
    for rec in out.split(b"\0"):
        c = rec.split(b"\t", 2)
        if len(c) != 3 or not c[0].isdigit() or not c[1].isdigit() or not c[2]:
            continue  # binary files ("-") and rename headers carry no line counts
        path = os.fsdecode(c[2])
        if IS_TEST.search(path) or IS_DOC.search(path) or any(fnmatch.fnmatchcase(path.rsplit("/", 1)[-1], g) for g in GENERATED_NAMES):
            continue
        n += int(c[0]) + int(c[1])
    return n


def count_lines(repo, rev_args: list[str], paths: list[str] | None = None) -> int:
    """Count code changes from the repository root, optionally restricted to literal file names."""
    if paths == []:
        return 0
    root = subprocess.check_output(["git", "-C", repo, "rev-parse", "--show-toplevel"], stderr=subprocess.PIPE)
    out = subprocess.check_output(
        ["git", "-C", os.fsdecode(root.removesuffix(b"\n")), "--literal-pathspecs",
         "diff", "--numstat", "-z", "--no-renames", "--ignore-cr-at-eol", *rev_args, "--", *(paths if paths is not None else ["."])],
        stderr=subprocess.PIPE,
    )
    return count_numstat(out)


def count_range(repo, revision_range: str) -> int:
    refs = revision_range.split("..")
    if "..." in revision_range or len(refs) != 2 or any(not ref or ref.startswith("-") for ref in refs):
        raise ValueError("expected --range <base>..<head>")
    git = ["git", "-C", repo]
    base, head = [
        subprocess.check_output([*git, "rev-parse", "--verify", "--end-of-options", f"{ref}^{{commit}}"],
                                stderr=subprocess.PIPE, encoding="utf-8").strip()
        for ref in refs
    ]
    result = subprocess.run([*git, "merge-base", "--is-ancestor", base, head], capture_output=True)
    if result.returncode == 1:
        raise ValueError("range base must be an ancestor of head")
    result.check_returncode()
    return count_lines(repo, [f"{base}..{head}"])


def main() -> int:
    ap = argparse.ArgumentParser()
    revisions = ap.add_mutually_exclusive_group(required=True)
    revisions.add_argument("base", nargs="?")
    revisions.add_argument("--range")
    ap.add_argument("--cap", type=int, default=800)
    ap.add_argument("--repo", default=".")
    a = ap.parse_args()
    try:
        if a.range is not None:
            n = count_range(a.repo, a.range)
        else:
            out = subprocess.run(
                ["git", "-C", a.repo, "diff", "--numstat", "-z", "--no-renames", "--ignore-cr-at-eol", f"{a.base}...HEAD", "--", "."],
                capture_output=True, check=True,
            ).stdout
            n = count_numstat(out)
    except (subprocess.CalledProcessError, OSError, ValueError) as e:
        print(f"cannot measure: {e}", file=sys.stderr)
        return 2
    print(f"{n} {a.cap}")
    return 6 if n > a.cap else 0


if __name__ == "__main__":
    sys.exit(main())
