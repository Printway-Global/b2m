#!/usr/bin/env python3
"""Check newly introduced Vietnamese names in Git and PreToolUse edit hooks."""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
from fnmatch import fnmatchcase
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import unicodedata

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))
import b2m_common as common  # noqa: E402

CONFIG = ".name-guard.txt"
PROJECT = ".brief-to-merge.yml"
DIVERSE_MARKS = re.compile(r"[\u0111\u0103\u01a1\u01b0\u0129\u0169\u1ea0-\u1ef9\u0323\u0309\u031b]")
SHARED_MARKS = re.compile(r"[\u00e0\u00e1\u00e2\u00e3\u00e8\u00e9\u00ea\u00ec\u00ed\u00f2\u00f3\u00f4\u00f5\u00f9\u00fa\u00fd]")
SYLLABLE = re.compile(r"(ngh|ng|nh|gh|gi|kh|ph|qu|th|tr|ch|[bcdghklmnprstvx])?[aeiouy]{1,3}(ch|ng|nh|[cmnpt])?")
ZERO = re.compile(r"0{40}(0{24})?")
EDIT_TOOLS = {"Write", "Edit", "MultiEdit", "NotebookEdit"}

STRONG = set("""
viec nhom nhap thieu khong kiem soat nhac khach xuong ngay sach hinh tieng xoa nguoi khau truy duyet thuc
trien chep rieng cuoi tren duoi truoc vao chuyen duoc nhieu nghiep tiep tieu nhiem chuan biet hoat khoang xuat phieu
buoc lenh khung nguon cheo chenh thiet xung chua chot chiu giu chieu loai nghiem luat truot trich nguong xong kho sua
""".split())
PAIRS = set("""
bao-cao ke-toan trang-thai tom-tat doi-soat so-lieu phan-tich don-hang khach-hang van-hanh du-an quy-trinh huong-dan
danh-sach cau-hinh dich-vu dang-ky thanh-toan chi-phi bien-ban ket-qua hoan-tien tai-chinh phong-ban nhan-su hop-dong ban-giao
rui-ro du-bao canh-bao tong-hop tong-quan hanh-chinh phap-ly dao-tao tuyen-dung chinh-sach cai-dat tai-lieu hang-ngay hang-tuan
hang-thang mat-khau tai-khoan hoa-don cong-ty thong-tin thong-bao tin-nhan san-pham ban-hang bang-gia cong-viec giao-viec ho-so
ke-hoach muc-tieu chien-luoc tra-loi kiem-tra sua-loi ghi-chu du-lieu he-thong phan-hoi quyet-dinh ket-noi tu-dong nhan-vien
danh-gia gop-y so-sanh cau-hoi thiet-ke kien-truc dong-bo yeu-cau xac-nhan hoan-thanh luu-tru giao-hang du-phong to-chuc mac-dinh
san-xuat van-chuyen dong-goi nghiem-thu dac-ta cap-nhat them-moi chinh-sua tim-kiem dang-nhap dang-xuat nguoi-dung quan-ly
quan-tri doanh-thu loi-nhuan ton-kho nhap-kho xuat-kho giao-dich khuyen-mai gio-hang dia-chi so-luong don-gia tong-tien trang-chu
gioi-thieu lien-he tin-tuc bai-viet hinh-anh noi-dung tieu-de mo-ta chi-tiet lich-su phan-quyen vai-tro chuc-nang giao-dien
bao-mat sao-luu khoi-phuc xu-ly kich-hoat thu-nghiem trien-khai phat-trien ban-nhap cung-cap doi-tac hoa-hong cong-no thu-chi
ngan-hang chuyen-khoan lich-hop bien-dong ty-gia gia-von gia-ban bo-nho ghi-nho nhac-viec hang-doi cau-noi phan-bien hoi-dong
cham-diem thu-lai chay-thu bai-hoc ban-dich mo-rong tinh-huong doi-thu canh-tranh bang-chung dinh-nghia ten-mien
da-gui lan-sau hop-tuan truyen-thong van-hoa giai-trinh du-toan ngan-sach ke-khai to-khai hai-quan nha-may
nguyen-lieu thanh-pham ton-dong xu-huong thi-truong doi-chieu
""".split())
JOINED = {pair.replace("-", "") for pair in PAIRS if len(pair) >= 7} - {"morong"}


def tokens(component):
    words = []
    current = ""
    for i, char in enumerate(text := unicodedata.normalize("NFC", component)):
        if char.isalpha():
            if current and char.isupper() and (
                current[-1].islower() or current[-1].isupper() and text[i + 1:i + 2].islower()
            ):
                words.append(current.lower())
                current = ""
            current += char
        elif current and unicodedata.category(char).startswith("M"):
            current += char  # retain combining marks without a precomposed form
        elif current:
            words.append(current.lower())
            current = ""
    if current:
        words.append(current.lower())
    return words


def unaccent(word):
    return "".join(c for c in unicodedata.normalize("NFD", word) if not unicodedata.category(c).startswith("M")).replace("\u0111", "d")


def vietnamese(component, exempt_words):
    marked = 0
    reasons = []
    words = tokens(component)
    for word in words:
        plain = unaccent(word)
        if plain in exempt_words:
            continue
        if DIVERSE_MARKS.search(word):
            reasons.append(f"Vietnamese marks in {word!r}")
        if SHARED_MARKS.search(word) and SYLLABLE.fullmatch(plain):
            marked += 1
        if word in STRONG or word in JOINED:
            reasons.append(f"Vietnamese word or joined phrase {word!r}")
    if marked >= 2:
        reasons.append("multiple accented Vietnamese syllables")
    # Keep original adjacency, including the gaps left by exempt words.
    for first, second in zip(words, words[1:]):
        pair = f"{first}-{second}"
        if first not in exempt_words and second not in exempt_words and pair in PAIRS:
            reasons.append(f"Vietnamese phrase {pair!r}")
    return reasons


def read_config(text):
    mode, words, globs, warnings = "block", set(), [], []
    for lineno, raw in enumerate(text.splitlines(), 1):
        line = raw.partition("#")[0].strip()
        if not line:
            continue
        key, _, value = (part.strip() for part in line.partition(":"))
        if key == "mode":
            if value in {"block", "warn", "off"}:
                mode = value
            else:
                mode = "block"
                warnings.append(f"{CONFIG} line {lineno}: invalid mode; using block")
        elif key == "word" and value.isalpha() and value == unaccent(value.lower()):
            words.add(value)
        elif key == "path" and value:
            globs.append(value)
        else:
            warnings.append(f"{CONFIG} line {lineno}: invalid setting ignored")
    return mode, words, globs, warnings


def git(repo, *args, stdin=None, allowed=(0,)):
    result = subprocess.run(["git", "-C", str(repo), *args], input=stdin, capture_output=True)
    if result.returncode not in allowed:
        raise RuntimeError(f"git {args[0]}: {result.stderr.decode(errors='replace').strip()}")
    return result


def top(repo):
    return Path(os.fsdecode(git(repo, "rev-parse", "--show-toplevel").stdout.rstrip(b"\n")))


def config_text(repo, spec):
    """Return None for a repository without either opt-in marker."""
    path = repo / CONFIG
    enabled = os.path.lexists(repo / PROJECT) or os.path.lexists(path)
    if spec is None:
        return path.read_text(encoding="utf-8") if os.path.lexists(path) else ("" if enabled else None)

    queries = f"{spec}{CONFIG}\n{spec}{PROJECT}\n".encode()
    config, project = git(repo, "cat-file", "--batch-check", stdin=queries).stdout.splitlines()
    if not config.endswith(b" missing"):
        return git(repo, "cat-file", "blob", f"{spec}{CONFIG}").stdout.decode("utf-8")
    return "" if enabled or not project.endswith(b" missing") else None


def config(repo, spec):
    text = config_text(repo, spec)
    return ("off", set(), [], []) if text is None else read_config(text)


def findings(name, cfg, *, prefix="", is_new=lambda path, part: True):
    _, words, globs, _ = cfg
    path = prefix
    found = []
    for part in name.split("/"):
        path += part
        if part and not any(fnmatchcase(path, glob) for glob in globs):
            reasons = vietnamese(part, words)
            if reasons and is_new(path, part):
                found.append((prefix + name, part, ", ".join(reasons)))
        path += "/"
    return found


def staged_changes(repo):
    raw = git(repo, "diff", "--cached", "--name-status", "-M", "--diff-filter=AR", "--no-relative", "-z").stdout
    fields = iter(os.fsdecode(raw).split("\0")[:-1])
    for status in fields:
        old = set(next(fields).split("/")) if status.startswith("R") else set()
        yield next(fields), old


def staged_new(repo, cfg, changes):
    known = set()
    merge_head = repo / os.fsdecode(git(repo, "rev-parse", "--git-path", "MERGE_HEAD").stdout.rstrip(b"\n"))
    try:
        merge_parents = merge_head.read_text(encoding="ascii").splitlines()
    except FileNotFoundError:
        merge_parents = []
    for ref in ("HEAD", "CHERRY_PICK_HEAD", "REVERT_HEAD", *merge_parents):
        revision = git(repo, "rev-parse", "--verify", "--quiet", f"{ref}^{{tree}}", allowed=(0, 1))
        if revision.returncode == 0:
            tree = revision.stdout.strip().decode("ascii")
            out = git(repo, "ls-tree", "-r", "-t", "-z", "--name-only", tree).stdout
            known.update(os.fsdecode(out).split("\0"))
    return [hit for name, old in changes
            for hit in findings(name, cfg, is_new=lambda path, part: path not in known and part not in old)]


def created_new(repo, path, cfg):
    name = path.relative_to(repo).as_posix()
    found = findings(name, cfg, is_new=lambda path, part: not os.path.lexists(repo / path))
    if found and git(repo, "check-ignore", "-q", "--", name, allowed=(0, 1)).returncode == 1:
        return found
    return []


def pushed_new(lines):
    for line in lines.splitlines():
        if not line.strip():
            continue
        _, local, remote_ref, remote = line.split()
        if remote_ref.startswith("refs/heads/") and ZERO.fullmatch(remote) and not ZERO.fullmatch(local):
            if not re.fullmatch(r"[0-9a-f]{40}(?:[0-9a-f]{24})?", local):
                raise ValueError("invalid local object ID")
            yield remote_ref.removeprefix("refs/heads/"), local


def log(repo, entry):
    try:
        override = os.environ.get("NAME_GUARD_LOG")
        if override:
            path = Path(override)
        else:
            common = git(repo, "rev-parse", "--git-common-dir").stdout.rstrip(b"\n")
            path = repo / os.fsdecode(common) / "name-guard.log.jsonl"
        with path.open("a", encoding="utf-8") as stream:
            stream.write(json.dumps({"time": datetime.now(timezone.utc).isoformat(), **entry}) + "\n")
    except Exception:
        pass


def bypass(layer, repo, names):
    reason = os.environ.get("NAME_GUARD_OK", "").strip()
    if reason:
        log(repo, {"event": "bypass", "layer": layer, "names": names, "reason": reason})
        return f"name guard: bypassed (NAME_GUARD_OK: {reason}); logged"
    return ""


def report(layer, repo, groups):
    warnings = list(dict.fromkeys(w for cfg, _ in groups for w in cfg[3]))
    issues = [(cfg[0], hits) for cfg, hits in groups if hits]
    messages = [f"name guard: warning: {warning}" for warning in warnings]
    names = list(dict.fromkeys(name for _, hits in issues for name, _, _ in hits))
    if not names:
        return 0, "\n".join(messages)
    if message := bypass(layer, repo, names):
        return 0, "\n".join([*messages, message])
    blocked = False
    for mode in ("warn", "block"):
        hits = [hit for level, found in issues if level == mode for hit in found]
        if not hits:
            continue
        blocked |= mode == "block"
        details = "\n".join(f"  {name!r}: new component {part!r}: {reason}" for name, part, reason in hits)
        heading = f"NAME GUARD ({layer})" + (" warning" if mode == "warn" else "")
        messages.append(f"{heading}\n{details}\nRename it, add a word: or path: exception to {CONFIG}, "
                        "or set NAME_GUARD_OK to a reason.")
        log(repo, {"event": mode, "layer": layer, "names": list(dict.fromkeys(name for name, _, _ in hits)), "reason": details})
    return (2 if layer == "edit" else 1) if blocked else 0, "\n".join(messages)


DEFAULT = ("block", frozenset(), (), ())


def guard(what, payload):
    try:
        if what == "edit":
            event = json.loads(payload or "{}") if isinstance(payload, str) else payload
            if event.get("tool_name") not in EDIT_TOOLS | {None}:
                return 0, ""
            tool = event.get("tool_input") or {}
            target = tool.get("file_path") or tool.get("notebook_path")
            if not target:
                return 0, ""
            cwd = Path(event.get("cwd") or os.getcwd()).resolve()
            path = Path(os.path.abspath(cwd / target))
            path = path.parent.resolve() / path.name
            repo = top(cwd).resolve()
            if not path.is_relative_to(repo) or path.relative_to(repo).parts[:1] == (".git",):
                return 0, ""
            cfg = config(repo, None)
            return report(what, repo, [(cfg, [] if cfg[0] == "off" else created_new(repo, path, cfg))])

        cwd = Path.cwd()
        if what == "pre-commit":
            changes = [(name, old) for name, old in staged_changes(cwd)
                       if findings(name, DEFAULT, is_new=lambda path, part: part not in old)]
            if not changes:
                return 0, ""
            repo = top(cwd)
            cfg = config(repo, ":")
            changes = [(name, old) for name, old in changes
                       if findings(name, cfg, is_new=lambda path, part: part not in old)]
            hits = staged_new(repo, cfg, changes) if changes and cfg[0] != "off" else []
            return report(what, repo, [(cfg, hits)])

        branches = [(name, oid) for name, oid in pushed_new(payload) if findings(name, DEFAULT, prefix="refs/heads/")]
        if not branches:
            return 0, ""
        repo = top(cwd)
        configs = {}
        groups = []
        for name, oid in branches:
            if oid not in configs:
                configs[oid] = config(repo, f"{oid}:")
            cfg = configs[oid]
            groups.append((cfg, [] if cfg[0] == "off" else findings(name, cfg, prefix="refs/heads/")))
        return report(what, repo, groups)
    except Exception as error:
        return 0, f"name guard failed ({type(error).__name__}: {error}); let through"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=("hook", "pre-commit", "pre-push", "check", "scan"))
    parser.add_argument("names", nargs="*")
    common.utf8_stdio()
    args = parser.parse_args()
    if args.command in ("check", "scan"):
        names = args.names if args.command == "check" else sys.stdin.read().splitlines()
        flagged = 0
        for name in names:
            hits = findings(name, DEFAULT)
            if hits:
                flagged += 1
                for path, part, reason in hits:
                    print(f"{path!r}: {part!r}: {reason}")
        if args.command == "scan":
            print(f"flagged {flagged} of {len(names)}")
            return 0
        return int(flagged > 0)
    try:
        payload = "" if args.command == "pre-commit" else sys.stdin.read()
    except Exception as error:
        code, message = 0, f"name guard failed ({type(error).__name__}: {error}); let through"
    else:
        code, message = guard("edit" if args.command == "hook" else args.command, payload)
    if message:
        print(message, file=sys.stderr)
    return code


if __name__ == "__main__":
    sys.exit(main())
