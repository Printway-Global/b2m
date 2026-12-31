#!/usr/bin/env python3
"""Validate a project's `.brief-to-merge.yml` and optionally ping its configured models.

Usage: python3 check-config.py [--repo DIR] [--config FILE] [--print-effective] [--ping] [--links | --no-links]
  --repo DIR         project repo root (default: current directory); config defaults to DIR/.brief-to-merge.yml
  --config FILE      validate this file instead
  --print-effective  print the effective configuration (defaults and safe values applied) as JSON on stdout
  --ping             check each effective model alias; suggest a verified default row on failure
  --links            also check the legacy in-repo installation (links, VERSION, tree hash)
  --no-links         validate the config alone, skipping repository checks (compatibility)
Exit: 0 valid · 1 one or more errors (each printed with the safe value that applies) · 2 file missing or not parseable.

Schema and defaults: references/config-schema.md. DEFAULTS and MODEL_TABLE below are the executable copy; a fast test keeps them equal
to the documents. Every malformed value falls to the SAFE side (never "pass"): booleans that gate dispatch or merging fall to the
blocking value, numbers to the documented default, choice values to the closed list's default.

YAML: a deliberately small, deterministic subset is parsed with the standard library only — block maps and lists, flow maps `{}` and
lists `[]`, quoted or plain scalars, `#` comments. Anything else (anchors, multi-line strings, tags) is a parse error → exit 2.
"""
from __future__ import annotations

import argparse
import importlib.util
import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))
import b2m_common as common  # noqa: E402

DEFAULTS = {
    "docs.max_chars": 240000,
    "pr.max_lines": 800,
    "pr.mode": "chain",
    "pr.max_slices": 4,
    "review.max_rounds": 4,
    "review.root_cause_after_round": 2,
    "review.gate_reads_slices": False,
    "test.ci_required": True,
    "test.runs_on": "test",
    "auto_merge.class_a": False,
    "dispatch.keep_busy": False,
    "dispatch.idle_call_minutes": 10,
    "dispatch.idle_owner_minutes": 30,
    "dispatch.min_ready_tasks": 5,
    "kit.draft": False,
    "kit.draft_if_malformed": True,
    "project.default_branch": "main",
    "project.output_language": "en",
    "models.vendors": ["claude"],
    "docs.specs": "docs/product",
    "docs.prd_srs": "docs/product",
    "docs.decisions": "docs/decisions",
}
LINK_TARGET = "../../skills/brief-to-merge"
REL_PATH = re.compile(r"[A-Za-z0-9._-]+(?:/[A-Za-z0-9._-]+)*/?")
LINKS = (".claude/skills/brief-to-merge", ".agents/skills/brief-to-merge")
SKILL_DIR = "skills/brief-to-merge"
KIT_OWNED = (SKILL_DIR, ".claude", ".agents")   # document paths may not point inside these (the installer writes there)

ALIASES = {"opus": "claude", "sonnet": "claude", "fable": "claude", "terra": "codex", "sol": "codex", "astra": "codex",
           "argon": "gemini", "neon": "gemini"}
# CLI selections from references/models.md, in alias order.
MODEL_IDS = {"opus": "opus", "sonnet": "sonnet", "fable": "fable",
             "terra": "gpt-6.1-terra", "sol": "gpt-6.2-sol", "astra": "gpt-6.2-astra",
             "argon": "gemini-4-argon-high", "neon": "gemini-4-neon-high"}
PING_TIMEOUT = 60
VENDORS = ("claude", "codex", "gemini")
ROLES = ("orchestrator", "planner", "writer", "writer_fallback", "fixer", "reviewer", "root_cause")
# references/models.md "Default table by installed vendors" — keys are sorted vendor tuples.
MODEL_TABLE = {
    ("claude",): dict(orchestrator="opus", planner="opus", writer="sonnet", writer_fallback=None, fixer="sonnet",
                      reviewer="opus", root_cause="fable", docs_council=["fable"]),
    ("codex",): dict(orchestrator="astra", planner="astra", writer="terra", writer_fallback=None, fixer="sol",
                     reviewer="astra", root_cause="astra", docs_council=["astra"]),
    ("gemini",): dict(orchestrator="argon", planner="argon", writer="neon", writer_fallback=None, fixer="neon",
                      reviewer="argon", root_cause="argon", docs_council=["argon"]),
    ("claude", "codex"): dict(orchestrator="opus", planner="opus", writer="terra", writer_fallback="opus", fixer="sol",
                              reviewer="astra", root_cause="fable", docs_council=["astra", "fable"]),
    ("claude", "gemini"): dict(orchestrator="opus", planner="opus", writer="sonnet", writer_fallback=None, fixer="sonnet",
                               reviewer="opus", root_cause="fable", docs_council=["fable", "argon"]),
    ("codex", "gemini"): dict(orchestrator="astra", planner="astra", writer="terra", writer_fallback=None, fixer="sol",
                              reviewer="astra", root_cause="argon", docs_council=["astra", "argon"]),
    ("claude", "codex", "gemini"): dict(orchestrator="opus", planner="opus", writer="terra", writer_fallback="opus", fixer="sol",
                                        reviewer="astra", root_cause="fable", docs_council=["astra", "fable", "argon"]),
}
TOP_KEYS = {"kit", "project", "docs", "pr", "review", "test", "sensitive_paths", "auto_merge", "dispatch", "gates", "chains",
            "models", "machines"}
SENSITIVE_KEYS = {"config", "scripts", "db", "permissions", "money", "agent_rules"}


class ParseError(Exception):
    pass


# ---------------------------------------------------------------- minimal YAML subset
def _quoted(s: str, i: int):
    """s[i] is a quote. Return (value, index after the closing quote). Double quotes support \\" and \\\\ only."""
    q, out, j = s[i], [], i + 1
    while j < len(s):
        ch = s[j]
        if q == '"' and ch == "\\":
            if j + 1 >= len(s) or s[j + 1] not in '"\\':
                raise ParseError(f"unsupported escape in: {s[i:i + 40]}")
            out.append(s[j + 1])
            j += 2
            continue
        if ch == q:
            return "".join(out), j + 1
        out.append(ch)
        j += 1
    raise ParseError(f"unterminated quote: {s[i:i + 40]}")


def _strip_comment(line: str) -> str:
    q = None
    skip = False
    for i, ch in enumerate(line):
        if skip:
            skip = False
            continue
        if q:
            if q == '"' and ch == "\\":
                skip = True
            elif ch == q:
                q = None
        elif ch in "\"'":
            q = ch
        elif ch == "#" and (i == 0 or line[i - 1] in " \t"):
            return line[:i].rstrip()
    if q:
        raise ParseError(f"unterminated quote: {line.strip()}")
    return line.rstrip()


def _scalar(tok: str):
    t = tok.strip()
    if t == "" or t in ("~", "null"):
        return None
    if t[:1] in ("'", '"'):
        val, j = _quoted(t, 0)
        if t[j:].strip():
            raise ParseError(f"trailing content after string: {t}")
        return val
    if t in ("true", "True"):
        return True
    if t in ("false", "False"):
        return False
    if re.fullmatch(r"[-+]?\d+", t):
        return int(t)
    if re.fullmatch(r"[-+]?\d+\.\d+", t):
        return float(t)
    if t[0] in "&*!|>%@`" or t.startswith("- "):
        raise ParseError(f"unsupported YAML: {t}")
    return t


def _flow(s: str, i: int):
    """Parse a flow value starting at s[i]; return (value, next index)."""
    while i < len(s) and s[i] == " ":
        i += 1
    if i >= len(s):
        raise ParseError("unexpected end of flow value")
    if s[i] == "{":
        out, i = {}, i + 1
        while True:
            while i < len(s) and s[i] == " ":
                i += 1
            if i < len(s) and s[i] == "}":
                return out, i + 1
            m = re.match(r"\s*(\"[^\"]*\"|'[^']*'|[^:,{}\[\]]+?)\s*:(?=[\s,}\]]|$)", s[i:])
            if not m:
                raise ParseError(f"bad flow map near: {s[i:i + 30]}")
            key = _scalar(m.group(1))
            i += m.end()
            val, i = _flow(s, i)
            if not isinstance(key, str) or key in out:
                raise ParseError(f"bad or duplicate key: {key!r}")
            out[key] = val
            while i < len(s) and s[i] == " ":
                i += 1
            if i < len(s) and s[i] == ",":
                i += 1
            elif i < len(s) and s[i] == "}":
                return out, i + 1
            else:
                raise ParseError(f"expected , or }} near: {s[i:i + 30]}")
    if s[i] == "[":
        out, i = [], i + 1
        while True:
            while i < len(s) and s[i] == " ":
                i += 1
            if i < len(s) and s[i] == "]":
                return out, i + 1
            val, i = _flow(s, i)
            out.append(val)
            while i < len(s) and s[i] == " ":
                i += 1
            if i < len(s) and s[i] == ",":
                i += 1
            elif i < len(s) and s[i] == "]":
                return out, i + 1
            else:
                raise ParseError(f"expected , or ] near: {s[i:i + 30]}")
    if s[i] in "\"'":
        return _quoted(s, i)
    m = re.match(r"[^,{}\[\]]*", s[i:])
    return _scalar(m.group(0)), i + m.end()


def _inline(s: str):
    s = s.strip()
    if s[:1] in "{[":
        val, j = _flow(s, 0)
        if s[j:].strip():
            raise ParseError(f"trailing content: {s[j:]}")
        return val
    return _scalar(s)


def parse_yaml(text: str):
    lines = []
    for raw in text.splitlines():
        if "\t" in raw[: len(raw) - len(raw.lstrip())]:
            raise ParseError("tab indentation")
        body = _strip_comment(raw)
        if body.strip():
            lines.append([len(body) - len(body.lstrip(" ")), body.strip()])
    if not lines:
        return {}

    def is_item(c):
        return c == "-" or c.startswith("- ")

    def block(i, ind):
        if lines[i][0] != ind:
            raise ParseError(f"bad indentation: {lines[i][1]}")
        if is_item(lines[i][1]):
            out = []
            while i < len(lines) and lines[i][0] == ind and is_item(lines[i][1]):
                rest = lines[i][1][1:].strip()
                if not rest:
                    if i + 1 < len(lines) and lines[i + 1][0] > ind:
                        val, i = block(i + 1, lines[i + 1][0])
                    else:
                        val, i = None, i + 1
                elif rest[0] not in "{[\"'" and re.match(r"[^:]+:(\s|$)", rest):
                    lines[i] = [ind + 2, rest]  # "- key: v" starts a map at ind+2
                    val, i = block(i, ind + 2)
                else:
                    val, i = _inline(rest), i + 1
                out.append(val)
            return out, i
        out = {}
        while i < len(lines) and lines[i][0] == ind and not is_item(lines[i][1]):
            m = re.match(r"(\"[^\"]*\"|'[^']*'|[^:]+?)\s*:(\s+(.*))?$", lines[i][1])
            if not m:
                raise ParseError(f"expected 'key: value': {lines[i][1]}")
            key = _scalar(m.group(1))
            if not isinstance(key, str) or key in out:
                raise ParseError(f"bad or duplicate key: {key!r}")
            rest = (m.group(3) or "").strip()
            if rest:
                out[key], i = _inline(rest), i + 1
            elif i + 1 < len(lines) and (lines[i + 1][0] > ind or (lines[i + 1][0] == ind and is_item(lines[i + 1][1]))):
                out[key], i = block(i + 1, lines[i + 1][0])
            else:
                out[key], i = None, i + 1
        if i < len(lines) and lines[i][0] > ind:
            raise ParseError(f"bad indentation: {lines[i][1]}")
        return out, i

    val, i = block(0, lines[0][0])
    if i != len(lines):
        raise ParseError(f"unexpected content: {lines[i][1]}")
    return val


# ---------------------------------------------------------------- validation
class Checker:
    def __init__(self):
        self.errors: list[str] = []

    def err(self, path: str, problem: str, safe=None):
        tail = f" → safe value: {json.dumps(safe)}" if safe is not None else ""
        self.errors.append(f"{path}: {problem}{tail}")

    @staticmethod
    def is_pos_int(v) -> bool:
        return type(v) is int and v > 0

    def section(self, cfg: dict, key: str, required=True) -> dict:
        v = cfg.get(key)
        if v is None:
            if required:
                self.err(key, "missing")
            return {}
        if not isinstance(v, dict):
            self.err(key, f"must be a mapping, got {type(v).__name__}")
            return {}
        return v

    def pos_int(self, sec: dict, path: str, key: str):
        default = DEFAULTS[f"{path}.{key}"]
        if key not in sec or sec[key] is None:
            return default
        if not self.is_pos_int(sec[key]):
            self.err(f"{path}.{key}", f"must be a positive integer, got {sec[key]!r}", default)
            return default
        return sec[key]

    def boolean(self, sec: dict, path: str, key: str, safe, default=None):
        if key not in sec:
            return safe if default is None else default
        if type(sec[key]) is not bool:   # includes an explicit null / ~ : malformed → safe value
            self.err(f"{path}.{key}", f"must be true or false, got {sec[key]!r}", safe)
            return safe
        return sec[key]

    def rel_path(self, sec: dict, path: str, key: str):
        """Missing key → the layout default. Present → must match the closed pattern (relative, [A-Za-z0-9._-] segments joined by
        '/', no '.' or '..' segment); null, empty, other types or other characters → error, no new work is dispatched."""
        if key not in sec and f"{path}.{key}" in DEFAULTS:
            return DEFAULTS[f"{path}.{key}"]
        v = sec.get(key)
        if not isinstance(v, str) or not REL_PATH.fullmatch(v) or any(seg in (".", "..") for seg in v.rstrip("/").split("/")):
            self.err(f"{path}.{key}", f"{v!r} is not allowed: document paths use English names only — [A-Za-z0-9._-] segments "
                                      "joined by '/', no '.' or '..' segment. Rename the folder (e.g. 'docs/my specs' → "
                                      "'docs/my-specs') and update this key (no new work is dispatched until then)")
            return None
        return v.rstrip("/")


def validate(cfg) -> tuple[dict, list[str]]:
    c = Checker()
    eff: dict = {}
    if not isinstance(cfg, dict):
        c.err("(root)", "the file must be a mapping")
        return eff, c.errors
    for k in cfg:
        if k not in TOP_KEYS:
            c.err(str(k), "unknown top-level key")

    kit = c.section(cfg, "kit")
    ver = kit.get("version")
    if not (isinstance(ver, str) and re.fullmatch(r"\d+\.\d+\.\d+", ver)):
        c.err("kit.version", f"must be semver X.Y.Z, got {ver!r} (not dispatchable on this kit)")
        ver = None
    sha = kit.get("sha256")
    if not (isinstance(sha, str) and re.fullmatch(r"[0-9a-f]{64}", sha)):
        c.err("kit.sha256", f"must be 64 lowercase hex, got {sha!r} (not dispatchable on this kit)")
        sha = None
    commit = kit.get("commit")
    if commit is not None and not (isinstance(commit, str) and re.fullmatch(r"[0-9a-f]{40}", commit)):
        c.err("kit.commit", f"must be 40 lowercase hex, got {commit!r}")
        commit = None
    draft = c.boolean(kit, "kit", "draft", DEFAULTS["kit.draft_if_malformed"], DEFAULTS["kit.draft"])
    eff["kit"] = {"version": ver, "sha256": sha, "commit": commit, "draft": draft}

    proj = c.section(cfg, "project")
    name = proj.get("name")
    if not (isinstance(name, str) and name.strip()):
        c.err("project.name", "missing or not a string")
        name = None
    branch = proj.get("default_branch", DEFAULTS["project.default_branch"])
    if not (isinstance(branch, str) and branch.strip()):
        c.err("project.default_branch", f"must be a branch name, got {branch!r}", DEFAULTS["project.default_branch"])
        branch = DEFAULTS["project.default_branch"]
    lang = proj.get("output_language", DEFAULTS["project.output_language"])
    if not (isinstance(lang, str) and re.fullmatch(r"[a-z]{2,3}(-[A-Za-z0-9]{2,8})?", lang)):
        c.err("project.output_language", f"must be a language tag like 'en', got {lang!r}", DEFAULTS["project.output_language"])
        lang = DEFAULTS["project.output_language"]
    eff["project"] = {"name": name, "default_branch": branch, "output_language": lang}

    docs = c.section(cfg, "docs")
    eff["docs"] = {k: c.rel_path(docs, "docs", k) for k in ("specs", "prd_srs", "decisions")}
    for k, v in eff["docs"].items():
        for kit_path in KIT_OWNED:
            if v and (v == kit_path or v.startswith(kit_path + "/")):
                c.err(f"docs.{k}", f"{v!r} is inside {kit_path}/, which the kit installs and replaces — keep documents outside "
                                   f"{', '.join(p + '/' for p in KIT_OWNED)}")
                eff["docs"][k] = None
    eff["docs"]["max_chars"] = c.pos_int(docs, "docs", "max_chars")

    pr = c.section(cfg, "pr", required=False)
    rv = c.section(cfg, "review", required=False)
    default_mode = DEFAULTS["pr.mode"]
    mode = pr.get("mode", default_mode)
    gate_reads_slices = c.boolean(rv, "review", "gate_reads_slices", DEFAULTS["review.gate_reads_slices"])
    if mode not in ("chain", "slices"):
        c.err("pr.mode", f"must be 'chain' or 'slices', got {mode!r}", default_mode)
        mode = default_mode
    elif mode == "slices" and not gate_reads_slices:
        c.err("pr.mode", "'slices' requires review.gate_reads_slices: true", default_mode)
        mode = default_mode
    if "max_slices" in pr and pr["max_slices"] is None:
        c.err("pr.max_slices", "must be a positive integer, got None", DEFAULTS["pr.max_slices"])
    eff["pr"] = {"max_lines": c.pos_int(pr, "pr", "max_lines"), "mode": mode,
                 "max_slices": c.pos_int(pr, "pr", "max_slices")}

    rounds = c.pos_int(rv, "review", "max_rounds")
    rc = c.pos_int(rv, "review", "root_cause_after_round")
    if rc >= rounds:
        c.err("review.root_cause_after_round", f"must be smaller than max_rounds ({rounds}), got {rc}",
              DEFAULTS["review.root_cause_after_round"])
        rc = DEFAULTS["review.root_cause_after_round"]
    eff["review"] = {"max_rounds": rounds, "root_cause_after_round": rc, "gate_reads_slices": gate_reads_slices}

    test = c.section(cfg, "test")
    cmd = test.get("command")
    if not (isinstance(cmd, str) and cmd.strip()):
        c.err("test.command", "missing or not a string")
        cmd = None
    runs_on = test.get("runs_on", DEFAULTS["test.runs_on"])
    if runs_on not in ("test", "code"):
        c.err("test.runs_on", f"must be 'test' or 'code', got {runs_on!r}", DEFAULTS["test.runs_on"])
        runs_on = DEFAULTS["test.runs_on"]
    eff["test"] = {"command": cmd, "ci_required": c.boolean(test, "test", "ci_required", DEFAULTS["test.ci_required"]),
                   "runs_on": runs_on}

    sp = cfg.get("sensitive_paths")
    eff["sensitive_paths"] = {}
    if sp is not None and not isinstance(sp, dict):
        c.err("sensitive_paths", "must be a mapping of lists")
    for k, v in (sp or {}).items() if isinstance(sp, dict) else []:
        if k not in SENSITIVE_KEYS:
            c.err(f"sensitive_paths.{k}", f"unknown group (allowed: {', '.join(sorted(SENSITIVE_KEYS))})")
            continue
        if v is None:
            v = []
        if not isinstance(v, list) or not all(isinstance(x, str) for x in v):
            c.err(f"sensitive_paths.{k}", "must be a list of regular expressions")
            continue
        for x in v:
            try:
                re.compile(x)
            except re.error as e:
                c.err(f"sensitive_paths.{k}", f"pattern {x!r} does not compile: {e}")
        eff["sensitive_paths"][k] = v

    am = c.section(cfg, "auto_merge", required=False)
    eff["auto_merge"] = {"class_a": c.boolean(am, "auto_merge", "class_a", DEFAULTS["auto_merge.class_a"])}

    errors_before = len(c.errors)
    if "dispatch" in cfg and cfg["dispatch"] is None:
        c.err("dispatch", "must be a mapping, got None", DEFAULTS["dispatch.keep_busy"])
    dp = c.section(cfg, "dispatch", required=False)
    for k in dp:
        if f"dispatch.{k}" not in DEFAULTS:
            c.err(f"dispatch.{k}", "unknown key")
    busy = {"keep_busy": c.boolean(dp, "dispatch", "keep_busy", DEFAULTS["dispatch.keep_busy"])}
    for k in ("idle_call_minutes", "idle_owner_minutes", "min_ready_tasks"):
        if k in dp and dp[k] is None:
            c.err(f"dispatch.{k}", "must be a positive integer, got None", DEFAULTS[f"dispatch.{k}"])
        busy[k] = c.pos_int(dp, "dispatch", k)
    if busy["idle_owner_minutes"] <= busy["idle_call_minutes"]:
        c.err("dispatch.idle_owner_minutes", f"must be greater than idle_call_minutes ({busy['idle_call_minutes']}), got "
                                             f"{busy['idle_owner_minutes']}; both fall back",
              [DEFAULTS["dispatch.idle_call_minutes"], DEFAULTS["dispatch.idle_owner_minutes"]])
        for k in ("idle_call_minutes", "idle_owner_minutes"):
            busy[k] = DEFAULTS[f"dispatch.{k}"]
    if len(c.errors) > errors_before:   # any malformed part turns the whole rule off
        busy["keep_busy"] = DEFAULTS["dispatch.keep_busy"]
    eff["dispatch"] = busy

    if "gates" in cfg and cfg["gates"] is None:
        c.err("gates", "must be a mapping, got None")
    gates = c.section(cfg, "gates", required=False)
    for k in gates:
        if k not in ("since", "steps"):
            c.err(f"gates.{k}", "unknown key")
    since = gates.get("since")
    if "since" in gates and not (isinstance(since, str) and re.fullmatch(r"[0-9a-f]{40}", since)):
        c.err("gates.since", f"must be 40 lowercase hex, got {since!r}; every feature counts as new")
        since = None
    steps = gates.get("steps", "off")
    if steps not in ("off", "warn", "block"):
        c.err("gates.steps", f"must be off, warn or block, got {steps!r}; the step hooks stay off")
        steps = "off"
    eff["gates"] = {"since": since, "steps": steps}

    chains = cfg.get("chains", [])
    if chains is None:
        chains = []
    if not isinstance(chains, list):
        c.err("chains", f"must be a list, got {type(chains).__name__}", [])
        chains = []
    eff["chains"] = chains

    eff["models"] = validate_models(c, cfg.get("models"))
    eff["machines"] = validate_machines(c, cfg.get("machines"), eff["models"]["vendors"])
    return eff, c.errors


def validate_models(c: Checker, m) -> dict:
    if m is None:
        m = {}
    if not isinstance(m, dict):
        c.err("models", "must be a mapping")
        m = {}
    vendors = m.get("vendors")
    if vendors is None:
        vendors = list(DEFAULTS["models.vendors"])
    elif (not isinstance(vendors, list) or not vendors or any(v not in VENDORS for v in vendors)
          or len(set(vendors)) != len(vendors)):
        c.err("models.vendors", f"must be a non-empty list from {list(VENDORS)}, got {vendors!r}", DEFAULTS["models.vendors"])
        vendors = list(DEFAULTS["models.vendors"])
    key = tuple(v for v in VENDORS if v in vendors)
    table = MODEL_TABLE[key]
    out = {"vendors": list(key)}
    for role in ROLES:
        v = m.get(role)
        if v is None:
            out[role] = table[role]
        elif v not in ALIASES or ALIASES[v] not in key:
            c.err(f"models.{role}", f"{v!r} is not an alias of an installed vendor (references/models.md)", table[role])
            out[role] = table[role]
        else:
            out[role] = v
    dc = m.get("docs_council")
    if dc is None:
        out["docs_council"] = table["docs_council"]
    elif not isinstance(dc, list) or not dc or any(x not in ALIASES or ALIASES[x] not in key for x in dc):
        c.err("models.docs_council", f"must be a list of installed aliases, got {dc!r}", table["docs_council"])
        out["docs_council"] = table["docs_council"]
    else:
        out["docs_council"] = dc
    for k in m:
        if k not in ROLES and k not in ("vendors", "docs_council"):
            c.err(f"models.{k}", "unknown role")
    authors = {k: out[k] for k in ("writer", "writer_fallback", "fixer") if out[k] is not None}
    if out["reviewer"] in authors.values():
        c.err("models.reviewer", f"must differ from every code author {authors} — rule C5 (the reviewer never reviews its own code)")
    if ALIASES[out["reviewer"]] == "gemini" and len(key) > 1:
        c.err("models.reviewer", "Gemini does not review PRs when another vendor is installed (references/models.md)")
    dcv = out["docs_council"]
    if len(set(dcv)) != len(dcv):
        c.err("models.docs_council", f"duplicate reviewers {dcv} — the council needs distinct reviewers", table["docs_council"])
        out["docs_council"] = dcv = table["docs_council"]
    if len(key) > 1 and len({ALIASES[x] for x in dcv}) < 2:
        c.err("models.docs_council", f"{dcv}: with several vendors installed the council needs two reviewers from different vendors (S3)",
              table["docs_council"])
        out["docs_council"] = table["docs_council"]
    return out


def validate_machines(c: Checker, mc, vendors: list) -> dict:
    if not isinstance(mc, dict):
        c.err("machines", "missing or not a mapping (not dispatchable)")
        return {"split_code_test": None, "list": []}
    split = mc.get("split_code_test")
    if type(split) is not bool:
        c.err("machines.split_code_test", f"must be true or false, got {split!r} (not dispatchable)")
        split = None
    lst = mc.get("list")
    if not isinstance(lst, list) or not lst:
        c.err("machines.list", "must be a non-empty list (not dispatchable)")
        return {"split_code_test": split, "list": []}
    seen, good = set(), []
    for n, e in enumerate(lst):
        p = f"machines.list[{n}]"
        if not isinstance(e, dict):
            c.err(p, "must be a mapping {id, role, slots[, agents]}")
            continue
        ok = True
        if not (isinstance(e.get("id"), str) and e["id"].strip()) or e.get("id") in seen:
            c.err(f"{p}.id", f"missing, not a string, or duplicate: {e.get('id')!r}")
            ok = False
        else:
            seen.add(e["id"])
        if e.get("role") not in ("code", "test", "both"):
            c.err(f"{p}.role", f"must be code | test | both, got {e.get('role')!r}")
            ok = False
        if not Checker.is_pos_int(e.get("slots")):
            c.err(f"{p}.slots", f"must be an integer >= 1, got {e.get('slots')!r}")
            ok = False
        ag = e.get("agents")
        if ag is not None and (not isinstance(ag, list) or any(a not in vendors for a in ag)):
            c.err(f"{p}.agents", f"must be a subset of models.vendors {vendors}, got {ag!r}")
            ok = False
        unknown = set(e) - {"id", "role", "slots", "agents"}
        if unknown:
            c.err(p, f"unknown keys {sorted(unknown)}")
            ok = False
        if ok:
            good.append(e)
    roles = {e["role"] for e in good}
    if good and split is True and not ({"code", "test"} <= roles):
        c.err("machines.list", "split_code_test is true but there is not both a code and a test machine")
    if good and split is False and roles - {"both"}:
        c.err("machines.list", "split_code_test is false: every machine must have role 'both'")
    return {"split_code_test": split, "list": good}


def effective(text: str) -> tuple[dict, list[str]]:
    """THE one way to read a .brief-to-merge.yml: parse + validate → (effective values with safe defaults, errors).
    Every reader uses this; nobody reads the yml with its own regex."""
    return validate(parse_yaml(text.removeprefix("\ufeff")))        # a byte-order mark: some Windows editors add it


def _case_insensitive(real: str) -> bool:
    """Does the file system holding this existing path ignore case? Probed on the nearest component that has letters."""
    p = real
    while True:
        name = os.path.basename(p)
        if name.swapcase() != name:
            try:
                return os.path.samefile(p, os.path.join(os.path.dirname(p), name.swapcase()))
            except OSError:
                return False
        parent = os.path.dirname(p)
        if parent == p:
            return False
        p = parent


def place(path) -> tuple:
    """THE canonical form of a path, used for EVERY path comparison here: symlinks resolved (realpath), the
    deepest existing folder identified by (device, inode) — so two spellings of one folder (case, symlinks) compare equal — plus the
    components that do not exist yet (case-folded on a case-insensitive file system)."""
    p, rest = os.path.realpath(path), []
    while not os.path.exists(p):
        rest.insert(0, os.path.basename(p))
        p = os.path.dirname(p)
    st = os.stat(p)
    fold = _case_insensitive(p)
    return (st.st_dev, st.st_ino, *[r.casefold() if fold else r for r in rest])


def entry_place(path) -> tuple:
    """Canonical place of a directory ENTRY (a link itself, not where it leads): its parent's place plus its own name."""
    parent = place(os.path.dirname(os.path.abspath(path)))
    name = os.path.basename(os.path.abspath(path))
    probe = os.path.realpath(os.path.dirname(os.path.abspath(path)))
    fold = os.path.exists(probe) and _case_insensitive(probe)
    return (*parent, name.casefold() if fold else name)


def within(path, root) -> bool:
    """Is path (symlinks resolved) the root or inside it — compared by place(), never by spelling."""
    target, p = place(root), os.path.realpath(path)
    while True:
        if place(p) == target:
            return True
        parent = os.path.dirname(p)
        if parent == p:
            return False
        p = parent


class DiskView:
    """How check_repo sees the project: the disk, or another view with the same methods."""

    def __init__(self, repo: Path):
        self.repo = Path(repo)

    def lexists(self, rel: str) -> bool:
        return os.path.lexists(self.repo / rel)

    def is_symlink(self, rel: str) -> bool:
        return (self.repo / rel).is_symlink()

    def readlink(self, rel: str) -> str:
        return os.readlink(self.repo / rel)

    def is_dir(self, rel: str) -> bool:
        return (self.repo / rel).is_dir()

    def resolve(self, rel: str) -> Path:
        return (self.repo / rel).resolve()

    def location(self, rel: str) -> tuple:
        """Canonical place of the entry at rel (entry_place)."""
        return entry_place(self.repo / rel)

    def lands(self, rel: str) -> tuple:
        """Canonical place a symlink at rel leads to, resolved like the OS will (relative to the folder it really sits in)."""
        return place(os.path.join(os.path.realpath(self.repo / Path(rel).parent), self.readlink(rel)))

    def read_text(self, rel: str):
        p = self.repo / rel
        return p.read_text(encoding="utf-8") if p.is_file() else None

    def kit_hash(self, rel: str) -> str:
        spec = importlib.util.spec_from_file_location("kit_hash", Path(__file__).with_name("kit-hash.py"))
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        return mod.kit_hash(self.repo / rel)


def repo_path_errors(repo: Path, eff: dict, view=None) -> list[str]:
    """Paths the effective config points at must not be blocked: a document folder that exists but is not a folder (or is a symlink
    leading outside the repo) is an error. A missing folder is fine (the project creates it)."""
    v = view or DiskView(repo)
    errs = []
    for key in ("specs", "prd_srs", "decisions"):
        rel = (eff.get("docs") or {}).get(key)
        if not rel:
            continue
        cur = ""
        for part in Path(rel).parts:
            cur = f"{cur}/{part}" if cur else part
            if not v.lexists(cur):
                break
            if v.is_symlink(cur) and not within(v.resolve(cur), repo):
                errs.append(f"docs.{key}: {cur} is a symlink leading outside the repository")
                break
            if not v.is_dir(cur):
                errs.append(f"docs.{key}: {cur} exists and is not a folder")
                break
    return errs


def check_repo(repo: Path, eff: dict, errors: list[str], view=None) -> None:
    v = view or DiskView(repo)
    errors.extend(repo_path_errors(repo, eff, v))
    if len({v.location(link) for link in LINKS}) < len(LINKS):
        errors.append(f"{' and '.join(LINKS)} are the same place (a symlinked folder joins them): each agent needs its own link")
    kit_place = place(Path(repo) / SKILL_DIR)
    for link in LINKS:
        if not v.is_symlink(link):
            errors.append(f"{link}: must be a relative symlink to {LINK_TARGET} ({'missing' if not v.lexists(link) else 'not a symlink'})")
        elif v.readlink(link) != LINK_TARGET:
            errors.append(f"{link}: points to {v.readlink(link)!r}, must be {LINK_TARGET!r}")
        elif v.lands(link) != kit_place:
            errors.append(f"{link}: really sits at {os.path.realpath(Path(repo) / Path(link).parent)} and so does not lead to the kit "
                          f"{SKILL_DIR} — the agent would not find SKILL.md (a symlinked .claude/.agents folder moves the relative link)")
    if not v.is_dir(SKILL_DIR):
        errors.append(f"{SKILL_DIR}: missing")
        return
    if v.read_text(f"{SKILL_DIR}/SKILL.md") is None:
        errors.append(f"{SKILL_DIR}/SKILL.md: missing — no agent could load the skill")
    ver = v.read_text(f"{SKILL_DIR}/VERSION")
    ver = ver.strip() if ver is not None else None
    if ver != eff["kit"]["version"]:
        errors.append(f"{SKILL_DIR}/VERSION is {ver!r}, kit.version is {eff['kit']['version']!r}")
    h = v.kit_hash(SKILL_DIR)
    if h != eff["kit"]["sha256"]:
        errors.append(f"{SKILL_DIR}: tree hash {h} does not match kit.sha256 {eff['kit']['sha256']}")


def ping_command(alias: str) -> list[str]:
    prompt = "Reply with OK only. Do not use tools or read files."
    model = MODEL_IDS[alias]
    vendor = ALIASES[alias]
    if vendor == "codex":
        return [os.environ.get("CODEX_BIN") or "codex", "exec", "--sandbox", "read-only", "-m", model, prompt]
    if vendor == "claude":
        return [os.environ.get("CLAUDE_BIN") or "claude", "-p", "--model", model, prompt]
    return [os.environ.get("AGY_BIN") or "agy", "-p", prompt, "--model", model, "--mode", "plan",
            "--print-timeout", f"{PING_TIMEOUT}s"]


def model_aliases(models: dict) -> list[str]:
    return list(dict.fromkeys([*(models[r] for r in ROLES if models[r] is not None), *models["docs_council"]]))


def ping_models(models: dict, repo: Path) -> list[str]:
    results: dict[str, str | None] = {}

    def ping(alias: str) -> None:
        if alias in results:
            return
        argv = ping_command(alias)
        try:
            # Windows starts only .exe files by bare name; a tool installed by npm is a .cmd file
            p = subprocess.run([shutil.which(argv[0]) or argv[0], *argv[1:]], cwd=repo, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                               stderr=subprocess.DEVNULL, timeout=PING_TIMEOUT)
            error = f"exit {p.returncode}" if p.returncode else None
            if error is None and p.stdout.strip().upper() not in (b"OK", b"OK."):
                error = "stdout must be OK"
        except subprocess.TimeoutExpired:
            error = f"timeout ({PING_TIMEOUT}s)"
        except OSError as e:
            error = f"{argv[0]}: {e.strerror}"
        results[alias] = error
        print(f"PING {alias} ({ALIASES[alias]}, {MODEL_IDS[alias]}): {error or 'OK'}", file=sys.stderr)

    selected = model_aliases(models)
    for alias in selected:
        ping(alias)
    errors = [f"models ping: {alias} ({MODEL_IDS[alias]}) unavailable: {results[alias]}"
              for alias in selected if results[alias] is not None]
    if not errors:
        return []

    for row in MODEL_TABLE.values():
        for alias in model_aliases(row):
            ping(alias)
    for vendors in sorted(MODEL_TABLE, key=len, reverse=True):
        row = MODEL_TABLE[vendors]
        if all(results[a] is None for a in model_aliases(row)):
            print(f"Suggested defaults ({' + '.join(vendors)}; references/models.md):", file=sys.stderr)
            print("models:", file=sys.stderr)
            print(f"  vendors: {json.dumps(vendors)}", file=sys.stderr)
            for role, value in row.items():
                print(f"  {role}: {json.dumps(value)}", file=sys.stderr)
            break
    else:
        print("No fully callable default row from references/models.md.", file=sys.stderr)
    return errors


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--repo", default=".")
    ap.add_argument("--config")
    ap.add_argument("--print-effective", action="store_true")
    links = ap.add_mutually_exclusive_group()
    links.add_argument("--links", action="store_true", help="check legacy repo-level links and vendored kit")
    links.add_argument("--no-links", action="store_true", help="skip repository checks")
    ap.add_argument("--ping", action="store_true", help="ping configured model aliases")
    common.utf8_stdio()
    a = ap.parse_args(argv)
    repo = Path(a.repo)
    cfg_path = Path(a.config) if a.config else repo / ".brief-to-merge.yml"
    try:
        eff, errors = effective(cfg_path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        print(f"{cfg_path}: not found", file=sys.stderr)
        return 2
    except (OSError, UnicodeDecodeError, ParseError) as e:
        print(f"{cfg_path}: cannot parse: {e}", file=sys.stderr)
        return 2
    if a.links:
        check_repo(repo, eff, errors)
    elif not a.no_links:
        errors.extend(repo_path_errors(repo, eff))
    if a.ping and not errors:
        errors.extend(ping_models(eff["models"], repo))
    if a.print_effective:
        print(json.dumps(eff, indent=2, ensure_ascii=False))
    for e in errors:
        print(f"ERROR {e}", file=sys.stderr)
    if errors:
        print(f"{len(errors)} error(s) in {cfg_path}", file=sys.stderr)
        return 1
    print(f"OK {cfg_path}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
