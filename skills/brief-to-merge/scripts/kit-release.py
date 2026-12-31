#!/usr/bin/env python3
"""After a kit release: move project pins to it, and tell a machine that a newer kit exists.

Usage:
  kit-release.py bump   --tag vX.Y.Z (--repo OWNER/NAME ... | --owner OWNER) [--dry-run]
  kit-release.py status [--repo DIR] [--max-age MINUTES]
  kit-release.py refresh [--repo DIR]
  kit-release.py update
Exit: 0 ok · 1 a repository could not be moved (bump) · 2 bad input or the tag cannot be read.

bump     Run by whoever pushed the tag, right after. Reads the tag from this package clone: kit.version = the tag's VERSION,
         kit.sha256 = kit-hash.py of the tag's skill tree, kit.commit = the tag's commit. For each repository (given, or every
         repository of OWNER, forks included and archived ones left out, whose default branch has .brief-to-merge.yml), reads .brief-to-merge.yml on
         the default branch. A pin already at or above the tag is skipped. Otherwise opens one PR on branch b2m-kit-<version>
         that changes only the `kit:` line (one flow-mapping line, as install writes it; `draft` and anything else on the line is kept).
         A repository whose `kit:` line has another form, or whose branch already exists, is reported and left alone. Uses `gh`.
status   One line for a status bar, or nothing. Compares the newest cached release with the cached GitHub default-branch pin
         of the repository at DIR (default: current git root) and with this installed kit (VERSION beside this script). Prints e.g.
         `b2m 0.1.7 available (repo pins 0.1.4, machine 0.1.6)`; always in English (one status line for every repository and person).
         Never touches the network itself. An expired release cache or an expired or missing GitHub pin starts `refresh`
         in the background (maximum age defaults to 60 minutes). Omits the repo hint until a GitHub pin is cached, and for a pin
         on a kit commit that is not a release (no vX.Y.Z tag) and was made after the newest one, whatever VERSION it carries.
update   Moves this machine's install (the package clone, checked out at a release tag) to the newest release tag: fetches the
         tags, checks out the newest, refreshes the cache. Refuses, changing nothing, when the clone has local changes. A clone on a
         branch (a development clone) is never changed: it only says whether the branch contains the newest release. The status line prints this command when the machine is behind.
refresh  Caches the release tags of this clone's origin (`git ls-remote --tags`) and the kit pin from the GitHub origin's
         default branch for the repository at DIR (default: current git root). Reads the pin with `gh api` and keeps the
         last cached pin if the lookup fails. The cache is ~/.cache/brief-to-merge/latest.json by default.
"""
from __future__ import annotations

import argparse
import base64
import calendar
import importlib.util
import io
import json
import math
import os
import re
import shlex
import subprocess
import sys
import tarfile
import tempfile
import time
from pathlib import Path

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import b2m_common as common  # noqa: E402

SKILL = HERE.parent
CLONE = SKILL.parent.parent
CACHE = Path(os.environ.get("XDG_CACHE_HOME") or Path.home() / ".cache") / "brief-to-merge" / "latest.json"
CONFIG = ".brief-to-merge.yml"
TAG = re.compile(r"v([0-9]+)\.([0-9]+)\.([0-9]+)")
KIT_LINE = re.compile(r"(?m)^kit:[ \t]*\{(?P<body>[^{}\r\n#]*)\}[ \t]*(?:#[^\r\n]*)?\r?$")   # a trailing comment and LF/CRLF are kept
FIELD = re.compile(r'(?<![\w-])(?P<key>version|sha256|commit)\s*:\s*"(?P<value>[^"]*)"')   # whole key names only
REPO = re.compile(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+")


def semver(text):
    m = re.fullmatch(r"([0-9]+)\.([0-9]+)\.([0-9]+)", text if isinstance(text, str) else "")
    return tuple(int(x) for x in m.groups()) if m else None


def kit_fields(config: str) -> dict | None:
    """version/sha256/commit of the one-line `kit:` mapping, or None when the file has no such line."""
    m = KIT_LINE.search(config)
    return {f["key"]: f["value"] for f in FIELD.finditer(m["body"])} if m else None


def replace_kit(config: str, version: str, digest: str, commit: str) -> str:
    """The config with only version, sha256 and commit of the `kit:` line changed. ValueError on any other form."""
    found = KIT_LINE.findall(config)
    if len(found) != 1:
        raise ValueError(f"{CONFIG} must have exactly one one-line `kit: {{ … }}` mapping")
    new = {"version": version, "sha256": digest, "commit": commit}
    m = KIT_LINE.search(config)
    keys = [f["key"] for f in FIELD.finditer(m["body"])]
    if sorted(keys) not in (["sha256", "version"], ["commit", "sha256", "version"]):
        raise ValueError("the `kit:` line must name version and sha256 once each, quoted (and commit at most once)")
    body = FIELD.sub(lambda f: f'{f["key"]}: "{new[f["key"]]}"', m["body"])
    if "commit" not in keys:
        body = body.rstrip().rstrip(",").rstrip() + f', commit: "{commit}" '
    return config[:m.start("body")] + body + config[m.end("body"):]


REPO_VARS = ("GIT_DIR", "GIT_WORK_TREE", "GIT_COMMON_DIR", "GIT_INDEX_FILE", "GIT_OBJECT_DIRECTORY", "GIT_NAMESPACE",
             "GIT_ALTERNATE_OBJECT_DIRECTORIES", "GIT_SHALLOW_FILE", "GIT_GRAFT_FILE", "GIT_PREFIX", "GIT_REPLACE_REF_BASE")


def git_env(**extra) -> dict:
    """The caller's environment without what points git at another repository (a git hook or a tool sets GIT_DIR)."""
    return {**{k: v for k, v in os.environ.items() if k not in REPO_VARS}, **extra}


def git(*args, cwd=CLONE, data=False, env=None):
    out = subprocess.run(["git", "-C", str(cwd), *args], capture_output=True, check=True, timeout=60, env=env or git_env())
    return out.stdout if data else out.stdout.decode().strip()


def gh(*args, body=None):
    p = subprocess.run(["gh", *args], input=json.dumps(body).encode() if body is not None else None,
                       capture_output=True, timeout=60)
    if p.returncode:
        raise RuntimeError(p.stderr.decode(errors="replace").strip() or f"gh {' '.join(args[:2])} failed")
    return json.loads(p.stdout or b"null")


def release(tag: str) -> tuple[str, str, str]:
    """(version, sha256, commit) of a tag of this clone, the sha256 computed exactly as kit-hash.py does."""
    if not TAG.fullmatch(tag):
        raise ValueError(f"--tag must look like v1.2.3, got {tag!r}")
    commit = git("rev-parse", "--verify", f"refs/tags/{tag}^{{commit}}")
    version = git("show", f"{commit}:skills/brief-to-merge/VERSION")
    if version != tag[1:]:
        raise ValueError(f"{tag}: skills/brief-to-merge/VERSION is {version!r}")
    spec = importlib.util.spec_from_file_location("kit_hash", HERE / "kit-hash.py")
    kit_hash = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(kit_hash)
    with tempfile.TemporaryDirectory() as tmp:
        kit_hash.extract(tarfile.open(fileobj=io.BytesIO(git("archive", "--format=tar", commit, "skills/brief-to-merge", data=True))), Path(tmp))
        digest = kit_hash.kit_hash(Path(tmp) / "skills" / "brief-to-merge")
    return version, digest, commit


def owner_repos(owner: str) -> list[str]:
    """Every repository of OWNER (forks included, archived ones left out) whose default branch has the config at its root."""
    repos = gh("repo", "list", owner, "--limit", "1000", "--json", "nameWithOwner,isArchived")
    if len(repos) >= 1000:
        raise ValueError(f"{owner} has 1000 or more repositories, the list may be cut: name them with --repo")
    found = []
    for r in sorted(x["nameWithOwner"] for x in repos if not x["isArchived"]):
        try:
            gh("api", f"repos/{r}/contents/{CONFIG}")
            found.append(r)
        except RuntimeError as e:
            if "404" not in str(e) and "Not Found" not in str(e):
                raise
    return found


def bump_one(repo: str, version: str, digest: str, commit: str, dry: bool) -> str:
    meta = gh("api", f"repos/{repo}")
    base = meta["default_branch"]
    f = gh("api", f"repos/{repo}/contents/{CONFIG}?ref={base}")
    config = base64.b64decode(f["content"]).decode("utf-8")
    pin = (kit_fields(config) or {}).get("version")
    if semver(pin) and semver(pin) >= semver(version):
        return f"{repo}: already pins {pin}, skipped"
    new = replace_kit(config, version, digest, commit)
    branch = f"b2m-kit-{version}"
    if dry:
        return f"{repo}: would open a PR {pin} -> {version} on {branch}"
    owner = repo.split("/")[0]
    write = True
    if branch_exists(repo, branch):                     # an earlier run stopped half way: finish only that exact change
        cmp = gh("api", f"repos/{repo}/compare/{base}...{branch}")    # what the branch changed since it left the default branch
        files = [x["filename"] for x in cmp.get("files", [])]
        there = gh("api", f"repos/{repo}/contents/{CONFIG}?ref={branch}")
        if not files:
            f = there                                   # created, the config not written yet: write it on the branch's version
            new = replace_kit(base64.b64decode(there["content"]).decode("utf-8"), version, digest, commit)
        elif files == [CONFIG] and base64.b64decode(there["content"]).decode("utf-8") == replace_kit(base64.b64decode(
                gh("api", f"repos/{repo}/contents/{CONFIG}?ref={cmp['merge_base_commit']['sha']}")["content"]).decode("utf-8"),
                version, digest, commit):           # exactly this change, made on the version the branch started from
            write = False
            for pr in gh("api", f"repos/{repo}/pulls?state=open&head={owner}:{branch}"):
                if pr["base"]["ref"] == base:
                    return f"{repo}: already open {pr['html_url']}"
        else:
            raise ValueError(f"branch {branch} already exists with other changes: remove it or move the pin by hand")
    else:
        head = gh("api", f"repos/{repo}/git/ref/heads/{base}")["object"]["sha"]
        gh("api", "-X", "POST", f"repos/{repo}/git/refs", "--input", "-", body={"ref": f"refs/heads/{branch}", "sha": head})
    if write:
        gh("api", "-X", "PUT", f"repos/{repo}/contents/{CONFIG}", "--input", "-", body={
            "message": f"brief-to-merge kit {version}", "branch": branch, "sha": f["sha"],
            "content": base64.b64encode(new.encode("utf-8")).decode()})
    pr = gh("api", "-X", "POST", f"repos/{repo}/pulls", "--input", "-", body={
        "title": f"brief-to-merge kit {version}", "head": branch, "base": base,
        "body": f"Moves the kit pin from {pin} to {version} (tag v{version}, commit {commit}). Only the `kit:` line changes.\n"
                f"What changed: skills/brief-to-merge/CHANGELOG.md of the package, {pin} to {version}."})
    return f"{repo}: opened {pr['html_url']}"


def branch_exists(repo: str, branch: str) -> bool:
    try:
        gh("api", f"repos/{repo}/git/ref/heads/{branch}")
        return True
    except RuntimeError as e:
        if "404" in str(e) or "Not Found" in str(e):
            return False
        raise


def cmd_bump(a) -> int:
    try:
        version, digest, commit = release(a.tag)
        repos = a.repo or owner_repos(a.owner)
        bad = [r for r in repos if not REPO.fullmatch(r)]
        if bad:
            raise ValueError(f"not OWNER/NAME: {', '.join(bad)}")
    except (ValueError, RuntimeError, subprocess.SubprocessError, OSError) as e:
        print(f"cannot bump: {e}", file=sys.stderr)
        return 2
    failed = 0
    for repo in repos:
        try:
            print(bump_one(repo, version, digest, commit, a.dry_run))
        except (ValueError, RuntimeError, KeyError, subprocess.SubprocessError) as e:
            failed += 1
            print(f"{repo}: NOT MOVED: {e}", file=sys.stderr)
    return 1 if failed else 0


def read_cache() -> dict:
    try:
        cache = json.loads(CACHE.read_text(encoding="utf-8"))
        return cache if isinstance(cache, dict) else {}
    except (OSError, ValueError):
        return {}


def cached_table(cache, key) -> dict:
    table = cache.get(key)
    return table if isinstance(table, dict) else {}


def cache_timestamp(value) -> float:
    if type(value) not in (int, float):
        return 0.0
    try:
        return float(value) if math.isfinite(value) else 0.0
    except (OverflowError, ValueError, TypeError):
        return 0.0


def is_stale(entry, max_age) -> bool:
    return time.time() - cache_timestamp(entry.get("checked")) > max_age * 60


def read_refused(cache: dict | None = None) -> dict:
    """Tags `update` refused (name -> commit): their VERSION does not match the name."""
    refused = cached_table(read_cache() if cache is None else cache, "refused")
    return {tag: sha for tag, sha in refused.items() if isinstance(sha, str)}


def write_cache(latest, refused: dict | None = None, *, remote=None, repo=None, pin=None, keep_latest=False) -> None:
    CACHE.parent.mkdir(parents=True, exist_ok=True)
    with common.locked(CACHE.with_name("latest.lock")):
        cache = read_cache()
        refused = read_refused(cache) if refused is None else refused
        if keep_latest:
            latest = cache.get("latest")
        if remote is not None:
            newest = newest_release(remote, refused)
            latest = newest[1:] if newest else None
        pins = cached_table(cache, "pins")
        if pin is not None:
            old = cached_table(pins, repo)
            if remote is None and pin.get("commit") and old.get("commit") == pin["commit"] and "newer_than" in old:
                pin["newer_than"] = old["newer_than"]    # tags unreadable now: keep the last verdict on this same commit
            pins[repo] = pin
        replace_cache({"checked": time.time(), "latest": latest, "refused": refused, "pins": pins})


def replace_cache(cache) -> None:
    fd, tmp = tempfile.mkstemp(dir=CACHE.parent, prefix=".latest-")    # one temporary file per writer
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        json.dump(cache, fh)
    common.replace(tmp, CACHE)


def remote_tags(out: str) -> dict:
    """`git ls-remote --tags` output -> release tag name -> the commit it points at (annotated tags peeled)."""
    remote = {}
    for line in out.splitlines():
        sha, _, ref = line.partition("\t")
        name = ref[len("refs/tags/"):].removesuffix("^{}")
        if TAG.fullmatch(name) and (ref.endswith("^{}") or name not in remote):
            remote[name] = sha
    return remote


def newest_release(remote: dict, refused: dict) -> str | None:
    usable = [t for t, sha in remote.items() if refused.get(t) != sha]
    return max(usable, key=lambda t: semver(t[1:]), default=None)


def github_repo(root: Path | None) -> str | None:
    if root is None:
        return None
    try:
        url = git("remote", "get-url", "origin", cwd=root)
    except (subprocess.SubprocessError, OSError, UnicodeError):
        return None
    prefix = re.match(r"(?i)(?:https://github\.com/|ssh://(?:git@)?github\.com/|git@github\.com:)", url)
    repo = url[prefix.end():].removesuffix("/").removesuffix(".git") if prefix else ""
    return repo.lower() if REPO.fullmatch(repo) else None


def github_pin(repo: str | None) -> dict | None:
    if repo is None:
        return None
    try:
        response = gh("api", f"repos/{repo}/contents/{CONFIG}", "--hostname", "github.com")
        content = response.get("content") if isinstance(response, dict) else None
        if not isinstance(content, str):
            return None
        config = base64.b64decode(content.replace("\r", "").replace("\n", ""), validate=True).decode("utf-8")
        fields = kit_fields(config) or {}
        if not semver(fields.get("version")):
            return None
        return {"version": fields["version"], "commit": fields.get("commit"), "checked": time.time()}
    except (OSError, RuntimeError, subprocess.SubprocessError, ValueError):
        return None


def commit_time(commit: str) -> int | None:
    """Committer time of a kit commit: from this clone, or from GitHub when an install does not have the commit."""
    try:
        return int(git("show", "-s", "--format=%ct", f"{commit}^{{commit}}"))
    except (subprocess.SubprocessError, OSError, ValueError):
        pass
    kit = github_repo(CLONE)
    if kit is None:
        return None
    try:
        date = gh("api", f"repos/{kit}/commits/{commit}", "--hostname", "github.com")["commit"]["committer"]["date"]
        return calendar.timegm(time.strptime(date, "%Y-%m-%dT%H:%M:%SZ"))
    except (OSError, RuntimeError, subprocess.SubprocessError, ValueError, KeyError, TypeError):
        return None


def newer_than(commit, remote: dict, tag: str | None) -> str | None:
    """The version of release `tag` when `commit` is a kit commit made after it that is not itself a release, else None. Releases
    are cut from a side branch, so ancestry cannot answer this; a release is judged by its version alone (0.1.9 may be cut after
    0.2.0). `remote` holds release tags only: any other tag does not make a commit a release."""
    if tag is None or not re.fullmatch(r"[0-9a-f]{40}", commit or "") or commit in remote.values():
        return None
    pinned, released = commit_time(commit), commit_time(remote[tag])
    return tag[1:] if pinned is not None and released is not None and pinned > released else None


def cmd_refresh(a) -> int:
    repo = github_repo(repo_root(Path(a.repo or Path.cwd()).resolve()))
    pin = github_pin(repo)
    try:
        remote = remote_tags(git("ls-remote", "--tags", "origin"))
    except (subprocess.SubprocessError, OSError) as e:
        write_cache(None, repo=repo, pin=pin, keep_latest=True)
        print(f"cannot read tags: {e}", file=sys.stderr)
        return 2
    if pin is not None:
        pin["newer_than"] = newer_than(pin["commit"], remote, newest_release(remote, read_refused()))
    write_cache(None, remote=remote, repo=repo, pin=pin)
    return 0


def claim_refresh(repo: str | None = None) -> bool:
    """Allow one background refresh per repository every 10 minutes."""
    mark = CACHE.with_name(f"refresh-{repo.replace('/', '%')}.started" if repo else "refresh.started")
    try:
        CACHE.parent.mkdir(parents=True, exist_ok=True)
        with common.locked(CACHE.with_name("latest.lock"), wait=False):
            if mark.exists() and time.time() - mark.stat().st_mtime < 600:
                return False
            mark.touch()
            return True
    except OSError:
        return False


def repo_root(start: Path) -> Path | None:
    for d in (start, *start.parents):
        if (d / ".git").exists():
            return d
    return None


def cmd_status(a) -> int:
    try:
        return show_status(a)
    except Exception:
        # Status line callers must still succeed when an optional kit check fails.
        return 0


def show_status(a) -> int:
    cache = read_cache()
    latest = cache.get("latest")
    root = repo_root(Path(a.repo or Path.cwd()).resolve())
    repo = github_repo(root)
    entry = cached_table(cached_table(cache, "pins"), repo)
    pin = entry.get("version")
    stale_pin = repo is not None and (not semver(pin) or is_stale(entry, a.max_age))
    if (is_stale(cache, a.max_age) or stale_pin) and claim_refresh(repo):
        args = [sys.executable, str(Path(__file__).resolve()), "refresh"]
        if root:
            args.extend(["--repo", str(root)])
        detached = ({"creationflags": subprocess.CREATE_NO_WINDOW | subprocess.CREATE_NEW_PROCESS_GROUP} if common.WINDOWS
                    else {"start_new_session": True})
        subprocess.Popen(args, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                         stderr=subprocess.DEVNULL, **detached)
    if not semver(latest):
        return 0
    try:
        machine = None if clone_branch() else (SKILL / "VERSION").read_text(encoding="utf-8").strip()   # a development clone is never "behind"
    except OSError:
        machine = None
    if entry.get("newer_than") == latest:                # the pinned commit is newer than this release, its label is not
        pin = None
    behind = [(w, v) for w, v in (("repo", pin), ("machine", machine)) if semver(v) and semver(v) < semver(latest)]
    if not behind:
        return 0
    words = {"repo": "repo pins", "machine": "machine"}
    line = f"b2m {latest} available ({', '.join(f'{words[w]} {v}' for w, v in behind)})"
    if any(w == "machine" for w, _ in behind):
        line += " · /b2m update to get the new version"
    if any(w == "repo" for w, _ in behind):
        line += " · merge its kit PR"
    print(line)
    return 0


def shown(p: Path) -> str:
    home = str(Path.home())
    return "~" + str(p)[len(home):] if str(p).startswith(home + os.sep) else str(p)


def clone_branch() -> str | None:
    """The branch the package clone is on, read from .git without running git (the status line must stay fast); None when
    the clone is detached, as an install at a release tag is."""
    dot = CLONE / ".git"
    if dot.is_file():                                   # a worktree: .git names the real folder
        m = re.match(r"gitdir:\s*(.+)", dot.read_text(encoding="utf-8").strip())
        dot = (CLONE / m.group(1)).resolve() if m else dot
    head = (dot / "HEAD").read_text(encoding="utf-8").strip()
    return head[len("ref: refs/heads/"):] if head.startswith("ref: refs/heads/") else None


def local_git(*args) -> str:
    """git on the objects already in the clone: a partial clone would otherwise download a missing one while it reads."""
    return git(*args, data=True, env=git_env(GIT_ALLOW_PROTOCOL="none")).decode(errors="replace").strip()


def branch_state(branch: str) -> int:
    """A development clone is never moved: its branch may hold unreleased work. Says whether this branch already
    contains the commit of the newest release: VERSION alone cannot tell, a branch raises it before the tag is cut."""
    here = (SKILL / "VERSION").read_text(encoding="utf-8", errors="replace").strip()
    where = f"the package clone {shown(CLONE)} is on branch {branch} (a development clone)"
    state = "the newest release could not be read"
    try:
        remote, refused = remote_tags(git("ls-remote", "--tags", "origin")), read_refused()
        contained = set(local_git("rev-list", "HEAD").split())
        rel = SKILL.resolve().relative_to(CLONE.resolve()).as_posix()
        while newest := newest_release(remote, refused):
            if remote[newest] not in contained:
                state = f"it carries VERSION {here} and does not contain the newest release {newest[1:]}"
                break
            if local_git("show", f"{remote[newest]}:{rel}/VERSION") == newest[1:]:
                print(f"b2m {here}: nothing to update, it already contains the newest release {newest[1:]}; {where}")
                return 0
            refused[newest] = remote[newest]                        # a tag on another version is not that release: try the next
    except (subprocess.SubprocessError, OSError):
        pass
    how = f"git -C {shlex.quote(CLONE.as_posix())} pull --ff-only" if branch in ("main", "master") else "bring the release into this branch"
    print(f"{where}: not changed; {state}. Update it with git: {how}", file=sys.stderr)
    return 2


def cmd_update(_a=None) -> int:
    if not (CLONE / ".git").exists():
        print(f"b2m in {shown(CLONE)} was installed from a zip file, not from git: nothing changed. To update, repeat "
              "the part \"From a zip file\" of install.md with the newest zip", file=sys.stderr)
        return 2
    try:
        branch = clone_branch()
        if branch:
            return branch_state(branch)
        dirty = [line for line in git("status", "--porcelain", "--untracked-files=all", "--ignored=no", data=True).decode(errors="replace").splitlines()
                 if not re.search(r"(^|/)(__pycache__/|\.DS_Store$)", line[3:])]        # what kit-hash.py also leaves out
        if dirty:
            print(f"the package clone {shown(CLONE)} has local changes ({dirty[0][3:]}…): not changed", file=sys.stderr)
            return 2
        remote = remote_tags(git("ls-remote", "--tags", "origin"))      # origin decides, not local tags
        refused = read_refused()
        newest = newest_release(remote, refused)
        if newest is None:
            print("no release tag found on origin", file=sys.stderr)
            return 2
        before = (SKILL / "VERSION").read_text(encoding="utf-8").strip()
        if semver(before) and semver(before) >= semver(newest[1:]):
            print(f"b2m {before}: already the newest release")
            write_cache(newest[1:])
            return 0
        # origin's tag replaces a stale local copy (a tag moved on origin after a bad release): this clone only mirrors origin
        git("fetch", "--quiet", "--force", "origin", f"+refs/tags/{newest}:refs/tags/{newest}")
        if git("rev-parse", f"refs/tags/{newest}^{{commit}}") != remote[newest]:
            print(f"the tag {newest} moved on origin while updating: not changed, run update again", file=sys.stderr)
            return 2
        rel = SKILL.resolve().relative_to(CLONE.resolve()).as_posix()
        try:                                                            # read before moving: never a downgrade
            after = git("show", f"{remote[newest]}:{rel}/VERSION").strip()
        except subprocess.CalledProcessError:
            after = None                                                # no VERSION at that commit: not a release
        if after != newest[1:]:
            refused[newest] = remote[newest]                                # status stops offering it until the tag moves
            fallback = newest_release(remote, refused)
            write_cache(fallback[1:] if fallback else None, refused)
            print(f"{newest} carries VERSION {after!r}: not changed; tell the package maintainer. Run update again for the "
                  "newest valid release.", file=sys.stderr)
            return 2
        git("checkout", "--quiet", "--no-overwrite-ignore", "--detach", remote[newest])   # never replaces an ignored file          # the commit itself: no branch or tag name can shadow it
        print(f"b2m {before} -> {after}")
        write_cache(after)
        return 0
    except (subprocess.SubprocessError, OSError) as e:
        err = getattr(e, "stderr", b"") or b""
        print(f"cannot update: {err.decode(errors='replace').strip() or e}", file=sys.stderr)
        return 2


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Move project pins to a kit release; report a newer release.")
    sub = ap.add_subparsers(dest="cmd", required=True)
    b = sub.add_parser("bump")
    b.add_argument("--tag", required=True)
    who = b.add_mutually_exclusive_group(required=True)
    who.add_argument("--repo", action="append")
    who.add_argument("--owner")
    b.add_argument("--dry-run", action="store_true")
    s = sub.add_parser("status")
    s.add_argument("--repo")
    s.add_argument("--max-age", type=float, default=60)
    sub.add_parser("refresh").add_argument("--repo")
    sub.add_parser("update")
    common.utf8_stdio()
    a = ap.parse_args(argv)
    return {"bump": cmd_bump, "status": cmd_status, "refresh": cmd_refresh, "update": cmd_update}[a.cmd](a)


if __name__ == "__main__":
    sys.exit(main())
