#!/usr/bin/env python3
"""Claude Code status line: model, branch, project, context use, the account's limits, and a new kit release if there is one.

Usage: statusline.py             Reads the JSON Claude Code sends on stdin and prints up to three lines. Always exits 0: Claude Code
                                 hides the whole status line on any other code.
       statusline.py install     Adds `statusLine` to the user settings (~/.claude/settings.json, or CLAUDE_CONFIG_DIR) and leaves
                                 every other byte as it is. Refuses, changing nothing, when a status line is already set or the
                                 file is not a plain JSON object file. Remove it with `/statusline delete` in Claude Code.

Line 1   Opus (main) | my-project | ██████░░░░░░░░░░░░░░ ctx 31% | 308.4K ctx
Line 2   5h 12% ↻14:30 · week 84% ↻Thu 05:00     from `rate_limits` of the same JSON; left out when Claude Code does not send it
         Before the first answer and right after /compact Claude Code sends no size: line 1 then shows `ctx -`.
Line 3   ⬆ b2m 0.2.2 available (machine 0.2.1) · /b2m update to get the new version

Runs git and kit-release.py, nothing else to install. The limits need no login or key: Claude Code sends them for the account in use.
Python >= 3.9, standard library only.
"""
from __future__ import annotations

import json
import os
import shlex
import shutil
import stat
import subprocess
import sys
import tempfile
import time
from pathlib import Path

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve()
sys.path.insert(0, str(HERE.parent))
import b2m_common as common  # noqa: E402

RST, DIM, BOLD = "\033[0m", "\033[2m", "\033[1m"
GREEN, YELLOW, ORANGE, RED = "\033[32m", "\033[33m", "\033[38;5;208m", "\033[31m"
TEAL, ORCHID = "\033[38;5;44m", "\033[38;5;170m"
SEP = f"{DIM} | {RST}"


def table(value) -> dict:
    return value if isinstance(value, dict) else {}


def number(value) -> float | None:
    ok = isinstance(value, (int, float)) and not isinstance(value, bool) and value == value and 0 <= value < 1e15
    return float(value) if ok else None


def text(value) -> str:
    """Names come from folders and branches: no control, line-break or text-direction character may reach the terminal."""
    return "".join(c for c in value if c.isprintable()) if isinstance(value, str) else ""


def color(pct: float) -> str:
    return RED if pct >= 90 else ORANGE if pct >= 80 else YELLOW if pct >= 70 else GREEN


def short(n: float) -> str:
    for size, unit, digits in ((1e9, "B", 1), (1e6, "M", 1), (1e3, "K", 1)):
        if n >= size:
            return f"{n / size:.{digits}f}{unit}"
    return f"{n:.0f}"


def used_tokens(usage) -> float:
    return sum(number(table(usage).get(k)) or 0 for k in ("input_tokens", "cache_creation_input_tokens", "cache_read_input_tokens"))


def run(*args) -> str:
    try:
        return subprocess.run(args, capture_output=True, stdin=subprocess.DEVNULL, timeout=3).stdout.decode(errors="replace").strip()
    except (OSError, ValueError, subprocess.SubprocessError):
        return ""


def first_line(data: dict) -> str:
    cwd = table(data.get("workspace")).get("current_dir") or data.get("cwd")
    cwd = cwd if isinstance(cwd, str) and cwd else os.environ.get("PWD", "/")
    cwd = Path(cwd).as_posix() if common.WINDOWS else cwd
    left = text(table(data.get("model")).get("display_name")) or "Claude"
    branch = text(run("git", "-C", cwd, "symbolic-ref", "--short", "-q", "HEAD") or run("git", "-C", cwd, "rev-parse", "--short", "-q", "--verify", "HEAD"))
    if branch:
        left += f" {DIM}({branch}){RST}"
    name = text(os.path.basename(cwd.rstrip("/"))) or "/"
    project = f"{TEAL}{BOLD}⑂ {name}{RST}" if "/.claude/worktrees/" in cwd else f"{ORCHID}{BOLD}{name}{RST}"
    window = table(data.get("context_window"))
    used, size = used_tokens(window.get("current_usage")), number(window.get("context_window_size")) or 0
    if not used or size < 1:
        return SEP.join((left, project, f"{DIM}ctx -{RST}"))
    pct = min(100, round(used / size * 100))
    bar = "█" * (pct // 5) + "░" * (20 - pct // 5)
    return SEP.join((left, project, f"{color(pct)}{bar} ctx {pct}%{RST}", f"{short(used)} ctx"))


def limits_line(data: dict) -> str:
    out = []
    for key, label, form in (("five_hour", "5h", "%H:%M"), ("seven_day", "week", "%a %H:%M")):
        limit = table(table(data.get("rate_limits")).get(key))
        pct, reset = number(limit.get("used_percentage")), number(limit.get("resets_at"))
        if pct is None:
            continue
        part = f"{label} {color(pct)}{int(pct)}%{RST}"
        if reset:
            try:
                part += f" {DIM}↻{time.strftime(form, time.localtime(reset))}{RST}"
            except (OverflowError, ValueError, OSError):
                pass
        out.append(part)
    return " · ".join(out)


def kit_line(_data: dict) -> str:
    kit = text(run(sys.executable, str(HERE.with_name("kit-release.py")), "status"))
    return f"{YELLOW}⬆ {kit}{RST}" if kit else ""


def show() -> int:
    try:
        data = table(json.loads(sys.stdin.buffer.read() or b"{}"))
    except ValueError:
        data = {}
    lines = []
    for make in (first_line, limits_line, kit_line):
        try:
            lines.append(make(data))
        except Exception:                                   # one broken line must not hide the others
            continue
    os.write(1, "\n".join(line for line in lines if line).encode("utf-8", "replace"))    # unbuffered: nothing left to fail at exit
    return 0


def command() -> str:
    linked = Path.home() / ".claude" / "skills" / "brief-to-merge" / "scripts" / HERE.name
    script = linked if linked.exists() and linked.resolve() == HERE else HERE
    if common.WINDOWS:                                      # no python3 there (scripts/run.ts); double quotes work in Git Bash, PowerShell and cmd
        runner = script.with_name("run.ts").as_posix()
        return f"bun {shlex.quote(runner) if set(runner) & set('$`') else chr(34) + runner + chr(34)} {HERE.name}"
    return f"python3 {shlex.quote(str(script))}"


def not_json(word: str):
    raise ValueError(f"{word} is not JSON")


def install() -> int:
    folder = os.environ.get("CLAUDE_CONFIG_DIR")
    named = (Path(folder) if folder else Path.home() / ".claude") / "settings.json"
    path, wanted = Path(os.path.realpath(named)), {"type": "command", "command": command()}
    tmp = None
    try:
        found = os.path.lexists(path)
        if found and (not stat.S_ISREG(path.lstat().st_mode) or path.lstat().st_nlink > 1):
            raise ValueError("not a plain file, or it has other hard links")
        old = path.read_bytes() if found else b"{}\n"
        settings = json.loads(old.decode("utf-8"), parse_constant=not_json)
        if not isinstance(settings, dict):
            raise ValueError("not a JSON object")
        if table(settings.get("statusLine")).get("command") == wanted["command"]:
            print("STATUS LINE: OK")
            return 0
        if "statusLine" in settings:
            print(f"another status line is set in {path}: not changed", file=sys.stderr)
            return 2
        start = old.index(b"{") + 1                         # one entry goes in after the first brace, the rest stays byte for byte
        entry = f'\n  "statusLine": {json.dumps(wanted, ensure_ascii=False)}{"," if settings else chr(10)}'.encode("utf-8")
        new = old[:start] + entry + old[start:]
        if json.loads(new) != {**settings, "statusLine": wanted}:
            raise ValueError("the entry cannot be added safely")
        path.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=".settings-")
        with os.fdopen(fd, "wb") as fh:
            fh.write(new)
        if found:
            shutil.copystat(path, tmp)
        if (path.read_bytes() if os.path.lexists(path) else b"{}\n") != old:
            raise ValueError("it was changed by another program meanwhile, run this again")
        common.replace(tmp, path)
        tmp = None
        print("STATUS LINE: OK")
        return 0
    except (OSError, ValueError, RecursionError) as e:
        print(f"cannot set the status line in {path}: {e}: not changed", file=sys.stderr)
        return 2
    finally:
        if tmp:
            os.unlink(tmp)


def main(argv: list[str]) -> int:
    common.utf8_stdio()
    if not argv:
        try:
            return show()
        except Exception:                                   # see the exit code above
            return 0
    if argv == ["install"]:
        return install()
    print(__doc__.split("\n\n")[1], file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
