#!/usr/bin/env python3
"""Check app-check evidence for the changed UI in a pull request.

Usage: app-gate.py check --repo OWNER/REPO --pr N --head SHA [--base REF] [--json]
Exit 0: pass, skip, or a block in warn mode. Exit 1: block. Exit 2: gate error.
"""

import argparse
import base64
from collections import Counter
from datetime import datetime
from fnmatch import fnmatchcase
from functools import cache, partial
from hashlib import sha256
import importlib.util
from ipaddress import IPv4Address
import json
import os
from pathlib import Path
import re
import shlex
from stat import S_ISREG
import subprocess
import sys
import tempfile
from urllib.parse import quote, unquote, urlsplit
from unicodedata import category

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))
import b2m_common as common  # noqa: E402

_yaml_spec = importlib.util.spec_from_file_location(
    "check_config", Path(__file__).with_name("check-config.py")
)
_yaml = importlib.util.module_from_spec(_yaml_spec)
_yaml_spec.loader.exec_module(_yaml)
parse_yaml, ParseError = _yaml.parse_yaml, _yaml.ParseError

CONFIG_PATH = ".app-check.yml"
CONFIG_KEYS = {
    "version", "enforce", "feature_map", "flows_dir", "ui_paths", "unmapped",
    "exclude", "build", "start", "base_url", "ready_timeout_s", "build_timeout_s", "flows_timeout_s", "stack_env", "require_signed",
    "run_env_file", "run_env", "totp_offset_env",
}
SHA = re.compile(r"[0-9a-f]{40}")
ISO_UTC = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}(?:\.[0-9]+)?Z")
STATUSES = ("passed", "failed", "skipped")


class GateError(Exception):
    pass


class NotFound(GateError):
    pass


class ConfigError(GateError):
    pass


class FeatureMapError(GateError):
    pass


def config_string(value):
    return isinstance(value, str) and bool(value.strip()) and all(
        ch != "\\" and category(ch) != "Cc" for ch in value
    )


def glob_problem(pattern):
    if not config_string(pattern):
        return "must be a non-empty string without backslashes or control characters"
    if pattern.startswith(("/", "!")) or any(ch in pattern for ch in "{},"):
        return "must be a relative glob without negation, braces or commas"
    if pattern.endswith("/"):
        return "use dir/** instead of a trailing slash"
    parts = pattern.split("/")
    if any(part in ("", ".", "..") for part in parts):
        return "must not contain empty, . or .. segments"
    if any(part != "**" and "**" in part for part in parts):
        return "** must be a whole segment"
    return None


def allowed_run_env_name(name):
    return (isinstance(name, str) and re.fullmatch(r"[A-Z_][A-Z0-9_]*", name)
            and not re.match(r"^(?:(?:GH|GITHUB|SSH|APP_CHECK)_|(?:GIT_SSH|DEPLOY_(?:SSH_)?KEY)(?:_|$))", name))


def validate_config(raw):
    if not isinstance(raw, dict) or not raw:
        raise ConfigError("root: must be a mapping")
    errors = [f"{key}: unknown key" for key in sorted(raw.keys() - CONFIG_KEYS)]
    version = raw.get("version")
    if isinstance(version, bool) or version != 1:
        errors.append("version: must be 1")
    if raw.get("enforce") not in ("warn", "block"):
        errors.append("enforce: must be warn or block")
    for key in ("feature_map", "flows_dir"):
        value = raw.get(key)
        if (not config_string(value) or value.startswith("/")
                or any(part in (".", "..") for part in value.split("/"))):
            errors.append(f"{key}: must be a relative path")
    if raw.get("unmapped", "all") not in ("all", "any"):
        errors.append("unmapped: must be all or any")
    for key in ("ui_paths", "exclude"):
        patterns = raw.get(key, [] if key == "exclude" else None)
        if not isinstance(patterns, list) or (key == "ui_paths" and not patterns):
            expected = "a non-empty list" if key == "ui_paths" else "a list"
            errors.append(f"{key}: must be {expected}")
            continue
        for index, pattern in enumerate(patterns):
            problem = glob_problem(pattern)
            if problem:
                errors.append(f"{key}[{index}]: {problem}")
    for key in ("build", "start"):
        if raw.get(key) is not None and not config_string(raw[key]):
            errors.append(f"{key}: must be a non-empty string")
    url = raw.get("base_url")
    if url is not None and (not config_string(url) or not url.startswith(("http://", "https://"))):
        errors.append("base_url: must be an http(s) URL")
    ready_timeout = raw.get("ready_timeout_s")
    if ready_timeout is not None:
        valid_ready_timeout = False
        if type(ready_timeout) in (int, float):
            try:
                # Match the JavaScript Number produced by the TypeScript YAML parser.
                number = float(ready_timeout)
                valid_ready_timeout = number.is_integer() and number > 0
            except OverflowError:
                pass
        if not valid_ready_timeout:
            errors.append("ready_timeout_s: must be a positive integer")
    max_timeout_s = 86_400
    for key in ("build_timeout_s", "flows_timeout_s"):
        timeout = raw.get(key)
        if key not in raw:
            continue
        if (type(timeout) not in (int, float) or not 0 < timeout <= max_timeout_s
                or (isinstance(timeout, float) and not timeout.is_integer())):
            errors.append(f"{key}: must be a positive integer at most {max_timeout_s}")
    names = raw.get("stack_env", [])
    if not isinstance(names, list) or any(
        not isinstance(name, str) or not re.fullmatch(r"[A-Z_][A-Z0-9_]*", name) for name in names
    ):
        errors.append("stack_env: must be a list of environment variable names")
    file = raw.get("run_env_file")
    names = raw.get("run_env")
    offset = raw.get("totp_offset_env")
    if "run_env_file" in raw and (
        not isinstance(file, str) or "/" not in file or re.search(r"[^A-Za-z0-9._/-]", file)
        or any(part.lower() in ("", ".", "..", ".git") for part in file.split("/"))
    ):
        errors.append("run_env_file: must be a safe relative checkout path")
    if ("run_env_file" in raw) != ("run_env" in raw):
        errors.append("run_env: requires run_env_file and vice versa")
    if "run_env" in raw and (
        not isinstance(names, list) or not names or not all(map(allowed_run_env_name, names))
        or len(set(names)) != len(names)
    ):
        errors.append("run_env: must be a nonempty list of unique allowed environment variable names")
    if "totp_offset_env" in raw and (
        not allowed_run_env_name(offset) or (isinstance(names, list) and offset in names)
    ):
        errors.append("totp_offset_env: must name an allowed variable outside run_env")
    if type(raw.get("require_signed", False)) is not bool:
        errors.append("require_signed: must be a boolean")
    if errors:
        raise ConfigError("\n".join(errors))
    config = {"unmapped": "all", "exclude": [], **raw}
    config["flows_dir"] = config["flows_dir"].removesuffix("/")
    return config


def glob_matches(pattern, path):
    # reachable[i] means the pattern so far matches the first i path segments.
    segments = path.split("/")
    reachable = [True] + [False] * len(segments)
    for part in pattern.split("/"):
        if part == "**":
            for index in range(1, len(reachable)):
                reachable[index] |= reachable[index - 1]
        else:
            literal = part.replace("[", "[[]").replace("?", "[?]")
            reachable = [False] + [
                reached and fnmatchcase(segment, literal)
                for reached, segment in zip(reachable, segments)
            ]
    return reachable[-1]


def reject_json_constant(token):
    raise ValueError(f"Invalid JSON constant: {token}")


def gh_api(endpoint, *, raw=False, attempts=2):
    command = [os.environ.get("APP_CHECK_GH", "gh"), "api"]
    if raw:
        command.extend(["-H", "Accept: application/vnd.github.raw+json"])
    command.append(endpoint)
    for _ in range(attempts):
        try:
            proc = subprocess.run(command, capture_output=True, encoding="utf-8", timeout=60)
        except (OSError, subprocess.TimeoutExpired, UnicodeError) as exc:
            message = str(exc).splitlines()[0]
            continue
        if proc.returncode == 0:
            if raw:
                return proc.stdout
            try:
                return json.loads(proc.stdout, parse_constant=reject_json_constant)
            except ValueError as exc:
                raise GateError(f"{endpoint}: invalid JSON from gh") from exc
        message = next(iter(proc.stderr.splitlines()), f"gh exited {proc.returncode}")
        if "HTTP 404" in proc.stderr:
            raise NotFound(f"{endpoint}: {message}")
    raise GateError(f"{endpoint}: {message}")


def contents(repo, path, sha):
    encoded = "/".join(quote(part, safe="") for part in path.split("/"))
    return gh_api(f"{repo}/contents/{encoded}?ref={sha}", raw=True)


def changed_files(pull):
    files = set()
    for page in range(1, 31):
        entries = gh_api(f"{pull}/files?per_page=100&page={page}")
        if not isinstance(entries, list) or len(entries) > 100:
            raise GateError("Invalid PR files page from gh")
        for entry in entries:
            if not isinstance(entry, dict) or "filename" not in entry:
                raise GateError("Invalid PR file entry from gh")
            for key in ("filename", "previous_filename"):
                if key in entry or key == "filename":
                    path = entry[key]
                    if not isinstance(path, str) or not path:
                        raise GateError(f"Invalid {key} in PR files")
                    files.add(path)
        if len(entries) < 100:
            return files
    raise GateError("PR has at least 3000 files; GitHub caps the list at 3000")


def table_cells(line):
    cells = re.split(r"(?<!\\)\|", line.rstrip())
    if cells and not cells[0].strip():
        cells.pop(0)
    if cells and not cells[-1].strip():
        cells.pop()
    return [cell.strip() for cell in cells]


FEATURE_MAP_HEADERS = (("screen path", "code folder"), ("đường dẫn màn hình", "thư mục code"))    # English or Vietnamese documents


def parse_feature_map(source):
    lines = source.splitlines()
    routes, found, short_rows = {}, False, 0
    for index, line in enumerate(lines[:-1]):
        if not line.startswith("|"):
            continue
        separator = table_cells(lines[index + 1])
        if not separator or not all(re.fullmatch(r":?-{3,}:?", cell) for cell in separator):
            continue
        header = [cell.replace("`", "").replace("*", "").strip().casefold() for cell in table_cells(line)]
        names = next((pair for pair in FEATURE_MAP_HEADERS if set(pair).issubset(header)), None)
        if names is None:
            continue
        found = True
        route_col, code_col = header.index(names[0]), header.index(names[1])
        for row in lines[index + 2:]:
            if not row.startswith("|"):
                break
            cells = table_cells(row)
            if len(cells) < len(header):
                short_rows += 1
                continue
            quoted = re.search(r"`([^`]*)`", cells[route_col])
            route = quoted[1] if quoted else cells[route_col]
            if not route.startswith("/"):
                continue
            paths = routes.setdefault(route, set())
            for item in re.split(r"<br\s*/?>", cells[code_col], flags=re.IGNORECASE):
                path = item.strip().strip("`").strip().removeprefix("./")
                if path and path != "—":
                    paths.add(path)
    if not found:
        raise FeatureMapError("no readable table")
    return routes, short_rows


def read_feature_maps(repo, path, changed, result):
    routes = {}
    refs = [("base", result["base"]["sha"])]
    if path in changed:
        refs.append(("head", result["head"]))
    for label, sha in refs:
        try:
            source = contents(repo, path, sha)
            mapping, short_rows = parse_feature_map(source)
        except (NotFound, FeatureMapError) as exc:
            if label == "base":
                raise GateError(f"FEATURE_MAP at base: {exc}") from exc
            result["notes"].append(f"FEATURE_MAP at head unreadable; using base: {exc}")
            continue
        if short_rows:
            result["notes"].append(f"FEATURE_MAP at {label}: ignored {short_rows} short row(s)")
        for route, paths in mapping.items():
            routes.setdefault(route, set()).update(paths)
    return routes


def tree(repo, sha, *, recursive=False):
    if not isinstance(sha, str) or not SHA.fullmatch(sha):
        raise GateError("Invalid tree SHA from gh")
    query = "?recursive=1" if recursive else ""
    data = gh_api(f"{repo}/git/trees/{sha}{query}")
    if data.get("truncated") is True:
        raise GateError("GitHub truncated the tree")
    if data.get("truncated") is not False or not isinstance(data.get("tree"), list):
        raise GateError("Invalid Git tree from gh")
    return data["tree"]


def report_date(value):
    if not isinstance(value, str) or not ISO_UTC.fullmatch(value):
        raise ValueError("Invalid startedAt")
    whole, _, fraction = value[:-1].partition(".")
    # Validate the calendar date and preserve all fractional digits for ordering.
    datetime.fromisoformat(whole)
    return whole, fraction.rstrip("0")


def valid_flow(flow):
    return (isinstance(flow, dict) and isinstance(flow.get("id"), str) and bool(flow["id"])
            and flow.get("status") in STATUSES
            and (flow.get("route") is None or isinstance(flow["route"], str)))


def check_report_shape(report, ctx):
    if (not isinstance(report, dict) or report.get("tool") != "app-check"
            or not isinstance(report.get("flows"), list)):
        return "invalid"
    try:
        report_date(report.get("startedAt"))
    except ValueError:
        return "invalid"
    return None


def check_report_schema(report, ctx):
    return "old_schema" if report.get("schemaVersion") not in (2, 3) else None


def check_report_sha(report, ctx):
    return "sha_mismatch" if report.get("sha") != ctx["head"] else None


def check_report_tree(report, ctx):
    return "dirty_tree" if report.get("treeClean") is not True else None


REPORT_CHECKS = [check_report_shape, check_report_schema, check_report_sha, check_report_tree]


NONCE = re.compile(r"[0-9a-f]{32}")
RUNNER_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9._@-]{0,63}")
SIGNED_CONFIG = {"build": None, "start": None, "base_url": None, "flows_dir": None, "stack_env": []}


def run_tool(command, name, *, data=None):
    try:
        return subprocess.run(
            command, input=data if data is not None else b"", capture_output=True,
            timeout=30, env={**os.environ, "LC_ALL": "C", "SSH_ASKPASS_REQUIRE": "never"},
        )
    except (OSError, ValueError, subprocess.TimeoutExpired) as exc:
        raise GateError(f"{name} could not run or timed out") from exc


def signing_settings(args):
    if not args.allowed_signers:
        raise GateError("Signed evidence requires --allowed-signers")
    allowed = Path(args.allowed_signers)
    try:
        if not allowed.is_file() or not allowed.read_bytes().strip():
            raise GateError("--allowed-signers must be a non-empty file")
    except OSError as exc:
        raise GateError("Could not read --allowed-signers") from exc
    nonce_cmd = []
    if not args.preview:
        try:
            nonce_cmd = shlex.split(args.nonce_cmd or "")
        except ValueError as exc:
            raise GateError("Invalid --nonce-cmd") from exc
        if not nonce_cmd:
            raise GateError("Signed evidence requires --nonce-cmd outside preview")
    ssh = os.environ.get("APP_CHECK_SSH_KEYGEN") or "ssh-keygen"
    # Probe the verify operation even when the evidence tree has no reports.
    probe = run_tool([ssh, "-Y", "verify"], "ssh-keygen")
    if b"missing namespace" not in probe.stderr:
        raise GateError("ssh-keygen does not support SSH signature verification")
    return ssh, str(allowed), nonce_cmd


def blob_reader(repo):
    blobs = {}

    def read(sha, *, flow=False):
        if not isinstance(sha, str) or not SHA.fullmatch(sha):
            raise GateError("Invalid blob SHA from gh")
        if sha not in blobs:
            try:
                blob = gh_api(f"{repo}/git/blobs/{sha}", attempts=1 if flow else 2)
                data = base64.b64decode("".join(blob["content"].split()), validate=True)
                blobs[sha] = (data, blob.get("encoding"))
            except GateError as exc:
                blobs[sha] = exc
            except (KeyError, AttributeError, TypeError, ValueError):
                blobs[sha] = (None, None)
        cached = blobs[sha]
        if isinstance(cached, GateError):
            raise cached
        data, encoding = cached
        if flow and (data is None or encoding != "base64"):
            raise GateError("Invalid flow blob from gh")
        return data

    return read


PATH_WHITESPACE = "\t\n\v\f\r \xa0\u1680" + "".join(map(chr, range(0x2000, 0x200B))) + "\u2028\u2029\u202f\u205f\u3000\ufeff"
# JavaScript's whitespace set keeps path validation identical to app-check.
PATH_SPACE = re.escape(PATH_WHITESPACE)
API_EXPECT = re.compile(rf"(GET|POST|PUT|PATCH|DELETE) (/[^{PATH_SPACE}]*)(?: ([1-5][0-9]{{2}}))?")
API_OBSERVED = re.compile(rf"([!#$%&'*+.^_`|~0-9A-Za-z-]+) (/[^?#{PATH_SPACE}]*) ([1-5][0-9]{{2}})")
PATH_PARAMETER = re.compile(r":.+")
PATH_AUTHORITY = re.compile(r"//(\[[^/\[\]]+\]|[^/:\[\]]+)(?::[0-9]+)?/")
PATH_PATTERN = re.compile(rf"/[^{PATH_SPACE}?*]*")
OBSERVED_PATH = re.compile(rf"/[^?#{PATH_SPACE}]*(#/[^?&={PATH_SPACE}]*)?")
ID_LIKE = re.compile(r"(?:[0-9]+|[0-9a-f]{12,}|[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12})", re.I)
BAD_ESCAPE = re.compile(r"%(?![0-9a-fA-F]{2})")


def is_loopback_host(host):
    if host in ("localhost", "[::1]"):
        return True
    try:
        return IPv4Address(host).is_loopback
    except ValueError:
        return False


def decode_segment(segment):
    # decodeURIComponent leaves the whole segment unchanged on malformed input.
    if BAD_ESCAPE.search(segment):
        return segment
    try:
        return unquote(segment, errors="strict")
    except UnicodeDecodeError:
        return segment


def observed_path_shape(value):
    if value is None:
        return True
    parsed = isinstance(value, str) and OBSERVED_PATH.fullmatch(value)
    return bool(parsed) and (parsed[1] is None or not re.search(r"[?&=]", decode_segment(parsed[1])))


def match_path(pattern, path):
    if not PATH_PATTERN.fullmatch(pattern) or path is None or not path.startswith("/"):
        return False
    expected = pattern.removesuffix("/").split("/")
    actual = path.removesuffix("/").split("/")
    return len(expected) == len(actual) and all(
        bool(part) if PATH_PARAMETER.fullmatch(segment) else segment == part
        for segment, part in zip(expected, actual)
    )


def path_pattern(value):
    if not isinstance(value, str) or not PATH_PATTERN.fullmatch(value):
        return False
    if value.startswith("//"):
        authority = PATH_AUTHORITY.match(value)
        if authority is None or not is_loopback_host(authority[1]):
            return False
    return not any(not PATH_PARAMETER.fullmatch(segment) and ID_LIKE.fullmatch(decode_segment(segment))
                   for segment in value.removesuffix("/").split("/"))


def list_matches(value, check):
    return isinstance(value, list) and all(check(item) for item in value)


def observation_shape(flow):
    if "observed" in flow:
        observed = flow["observed"]
        if (not isinstance(observed, dict) or type(observed.get("truncated")) is not bool
                or not all(list_matches(observed.get(key), observed_path_shape) for key in ("routes", "shots"))
                or not list_matches(observed.get("api"), lambda item: isinstance(item, str) and API_OBSERVED.fullmatch(item))):
            return False
    if "expect" not in flow:
        return True
    expect = flow["expect"]
    if not isinstance(expect, dict) or ("route" in expect and not path_pattern(expect["route"])):
        return False
    if "api" not in expect:
        return True

    def api_pattern(entry):
        parsed = isinstance(entry, str) and API_EXPECT.fullmatch(entry)
        return bool(parsed) and path_pattern(parsed[2])

    return list_matches(expect["api"], api_pattern)


def observation_problem(flow):
    observed = flow["observed"]
    expect = flow.get("expect", {})
    route = expect.get("route", flow.get("route"))
    if route is not None and not any(match_path(route, path) for path in observed["shots"]):
        captured = ", ".join(path or "" for path in observed["shots"][:5])
        return "route_mismatch", f"expected {route}; captured {captured}"

    calls = [API_OBSERVED.fullmatch(entry).groups() for entry in observed["api"]]
    for entry in expect.get("api", []):
        method, path, code = API_EXPECT.fullmatch(entry).groups()
        if not any(method == actual_method and match_path(path, actual_path)
                   and (code == actual_code if code is not None else 200 <= int(actual_code) <= 399)
                   for actual_method, actual_path, actual_code in calls):
            return "api_missing", f"expected {entry}"
    return None


def signed_shape(report, approved=False):
    runner = report.get("runner")
    if not isinstance(runner, dict) or not isinstance(runner.get("id"), str) or not RUNNER_ID.fullmatch(runner["id"]):
        return False
    manifest = report.get("flowFiles")
    evidence = report.get("evidence")
    if not isinstance(manifest, list) or not isinstance(evidence, list) or not isinstance(report.get("config"), dict):
        return False
    for entry in manifest + evidence:
        if (not isinstance(entry, dict) or not isinstance(entry.get("blob"), str) or not SHA.fullmatch(entry["blob"])
                or not config_string(entry.get("path")) or any(part in ("", ".", "..") for part in entry["path"].split("/"))):
            return False
    paths = {entry["path"] for entry in manifest}
    if approved and (len(paths) != len(manifest) or any(
        entry.get("source") not in ("base", "approved") or not isinstance(entry.get("sha256"), str)
        or not DIGEST.fullmatch(entry["sha256"]) for entry in manifest
    )):
        return False
    return all(isinstance(flow, dict) and isinstance(flow.get("file"), str) and flow["file"] in paths and observation_shape(flow)
               for flow in report["flows"])


def check_signed_report(report, data, read_blob, run, blobs, sizes, result, config, signing, *, approved):
    reason = check_report_shape(report, result)
    if reason or (report.get("schemaVersion") == 3 and not signed_shape(report, approved)):
        return "invalid", None
    if report.get("schemaVersion") != 3:
        return "old_schema", None
    sig_path = f"{run}/report.json.sig"
    if sizes.get(sig_path, 0) > 4096:
        return "unsigned", None
    sha = blobs.get(sig_path)
    signature = read_blob(sha) if sha else None
    if signature is None or len(signature) > 4096:
        return "unsigned", None
    ssh, allowed, _ = signing
    principal = report["runner"]["id"]
    with tempfile.TemporaryDirectory(prefix="app-check-signature-") as directory:
        path = Path(directory, "report.json.sig")
        path.write_bytes(signature)
        proc = run_tool([ssh, "-Y", "verify", "-f", allowed, "-I", principal, "-n", "app-check",
                         "-s", str(path)], "ssh-keygen", data=data)
    # A file error must remain a tool error even if the file changed after startup.
    if b"Could not open allowed signers file" in proc.stderr or proc.returncode < 0:
        raise GateError("ssh-keygen verification could not run")
    prefix = f'Good "app-check" signature for {principal} with ED25519 key SHA256:'.encode()
    match = re.match(re.escape(prefix) + rb"([A-Za-z0-9+/]+={0,2})\r?$", proc.stdout, flags=re.MULTILINE)
    if proc.returncode or match is None:
        return "bad_signature", None
    if not all(map(valid_flow, report["flows"])):
        return "invalid", None
    target = report.get("repo")
    if (not isinstance(target, str) or target.lower() != result["repo"].lower()
            or type(report.get("pr")) is not int or report["pr"] != result["pr"]):
        return "wrong_target", None
    reason = check_report_sha(report, result) or check_report_tree(report, result)
    if reason:
        return reason, None
    nonce = report.get("nonce")
    if not isinstance(nonce, str) or not NONCE.fullmatch(nonce):
        return "bad_nonce", None
    if any(key not in report["config"] or report["config"][key] != config.get(key, default)
           for key, default in SIGNED_CONFIG.items()):
        return "base_config_mismatch", None
    if any(blobs.get(f"{run}/{entry['path']}") != entry["blob"] for entry in report["evidence"]):
        return "evidence_mismatch", None
    if any(flow["status"] == "passed" and "observed" not in flow for flow in report["flows"]):
        return "no_observations", None
    return None, f"{principal} SHA256:{match[1].decode('ascii')}"


def flow_allowed(flow, ctx, report):
    return any(entry["path"] == flow["file"] and entry.get("source") == "base"
               and entry["blob"] == ctx.get(flow["file"]) for entry in report["flowFiles"])


def load_reports(repo, result, config, signing, read_blob, *, approved):
    try:
        ref = gh_api(f"{repo}/git/ref/heads/app-check-evidence")
    except NotFound:
        return []
    root = tree(repo, ref["object"]["sha"])
    pr_tree = next((item["sha"] for item in root
                    if item["path"] == f"pr-{result['pr']}" and item["type"] == "tree"), None)
    if pr_tree is None:
        return []

    valid = []
    entries = [item for item in tree(repo, pr_tree, recursive=True) if item["type"] == "blob"]
    blobs = {item["path"]: item["sha"] for item in entries}
    sizes = {item["path"]: item["size"] for item in entries if type(item.get("size")) is int} if signing else {}
    for path, blob_sha in sorted(blobs.items()):
        if not re.fullmatch(r"[^/]+/report\.json", path):
            continue
        run = path.split("/")[0]
        decoded = read_blob(blob_sha)
        try:
            report = json.loads(decoded, parse_constant=reject_json_constant)
        except (TypeError, ValueError):
            report = None
        signer = None
        if signing:
            reason, signer = check_signed_report(
                report, decoded, read_blob, run, blobs, sizes, result, config, signing, approved=approved)
        else:
            reason = next((error for check in REPORT_CHECKS if (error := check(report, result))), None)
            if reason is None and not all(map(valid_flow, report["flows"])):
                reason = "invalid"
        if reason:
            result["reports"]["ignored"].append({"run": run, "reason": reason})
        else:
            valid.append((run, report, signer))
    return valid


def latest_flows(valid, result, allowed_flows=None):
    latest = {}
    for run, report, _ in sorted(valid, key=lambda entry: (report_date(entry[1]["startedAt"]), entry[0])):
        for index, flow in enumerate(report["flows"]):
            if allowed_flows is not None and index not in allowed_flows[run]:
                continue
            latest[flow["id"]] = {**flow, "run": run, "started_at": report["startedAt"]}
    result["reports"]["used"] = [
        {"run": run, "started_at": report["startedAt"], "flows": len(report["flows"]),
         **({"signer": signer} if signer is not None else {})}
        for run, report, signer in valid
    ]
    return latest


def base_flow_blobs(repo, directory, sha, *, notes=None, at_head=False):
    commit = gh_api(f"{repo}/git/commits/{sha}")
    entries = tree(repo, commit["tree"]["sha"])
    for part in filter(None, directory.split("/")):
        entry = next((item for item in entries if item["path"] == part), None)
        if entry is None or at_head and entry["type"] != "tree":
            return {}
        if entry["type"] != "tree":
            raise GateError(f"Base flows path is not a directory: {directory}")
        entries = tree(repo, entry["sha"])
    if notes is not None:
        revision = "HEAD" if at_head else "BASE"
        entries = [item for item in entries if is_flow_path(f"{directory}/{item['path']}", directory)]
        for item in entries:
            if item.get("mode") not in ("100644", "100755"):
                notes.append(f"Flow file {directory}/{item['path']}: ignored non-regular entry in {revision}")
        entries = [item for item in entries if item.get("mode") in ("100644", "100755")]
    return {f"{directory}/{item['path']}": item["sha"] for item in entries
            if item["type"] == "blob" and item["path"].endswith(".yaml")}


def base_flows(repo, directory, sha, *, effective=None):
    flows = {}
    selected, raw = effective if effective is not None else (
        {path: ("base", blob) for path, blob in base_flow_blobs(repo, directory, sha).items()}, {})
    for path, (origin, blob) in selected.items():
        name = path.rsplit("/", 1)[-1]
        try:
            source = (raw[blob].decode("utf-8", errors="replace") if origin == "approved"
                      else contents(repo, path, sha))
            data = parse_yaml(source) if effective is None else flow_yaml(source)
            if not isinstance(data, dict) or not isinstance(data.get("flows"), list):
                raise GateError("expected a flows list")
            for flow in data["flows"]:
                if not isinstance(flow, dict) or not isinstance(flow.get("id"), str) or not flow["id"]:
                    raise GateError("expected a flow with a non-empty id")
                if flow["id"] in flows:
                    raise GateError(f"duplicate flow id {flow['id']}")
                flows[flow["id"]] = "skip" in flow
        except (GateError, ParseError, ValueError, RecursionError) as exc:
            if effective is None and isinstance(exc, (ValueError, RecursionError)):
                raise
            message = f"Base flow file {name}: {exc}" if effective is None else "Invalid effective flow file"
            raise GateError(message) from exc
    return flows


def flow_summary(flow, *fields):
    return {key: flow.get(key) for key in ("id", *fields)}


def flow_status(flows):
    statuses = {flow["status"] for flow in flows}
    if "failed" in statuses:
        return "fail"
    return "pass" if "passed" in statuses else "missing"


def grade(result, screens, latest, repo, config, *, effective=None):
    flows = [latest[flow_id] for flow_id in sorted(latest)]
    reasons = result["reasons"]
    for route, files in screens.items():
        evidence = [flow for flow in flows if flow.get("route") == route]
        status = flow_status(evidence)
        result["screens"].append({
            "route": route, "status": status, "files": files,
            "flows": [flow_summary(flow, "status", "run", "started_at") for flow in evidence],
        })
        if status != "pass":
            reasons.append(f"Screen {route}: {status}")

    if result["unmapped_files"]:
        rule = config["unmapped"]
        required = []
        if rule == "all":
            base = base_flows(repo, config["flows_dir"], result["base"]["sha"], effective=effective)
            if not base:
                rule = "any"
                result["notes"].append("No base flows; using unmapped: any")
            required = sorted(flow_id for flow_id, skip in base.items() if not skip)
        if rule == "all":
            evidence = [latest[flow_id] for flow_id in required if flow_id in latest]
            passed = sum(flow["status"] == "passed" for flow in evidence)
            if any(flow["status"] == "failed" for flow in evidence):
                status = "fail"
            else:
                status = "pass" if passed == len(required) else "missing"
        else:
            evidence = flows
            status = "pass" if any(flow["status"] == "passed" for flow in flows) else "missing"
        result["unmapped"] = {
            "rule": rule, "status": status, "required_flows": required,
            "flows": [flow_summary(flow, "status", "run") for flow in evidence],
        }
        if status != "pass":
            reasons.append(f"Unmapped UI files ({rule}): {status}")

    for flow in flows:
        if flow["status"] == "failed":
            result["failed_flows"].append(flow_summary(flow, "route", "run"))
            reasons.append(f"Flow {flow['id']} failed in {flow['run']}")
    return "block" if reasons else "pass"


def grade_reports(result, screens, valid, repo, config, nonce_cmd, read_blob, *, effective=None):
    allowed = {} if nonce_cmd is not None and effective is None else None
    if allowed is not None and valid:
        blobs = base_flow_blobs(repo, config["flows_dir"], result["base"]["sha"])
        valid = retain_reports(valid, result, partial(manifest_digests_match, read_blob))
        for run, report, _ in valid:
            indexes = allowed[run] = set()
            for index, flow in enumerate(report["flows"]):
                if flow_allowed(flow, blobs, report):
                    indexes.add(index)
                else:
                    result["notes"].append(f"Run {run}: ignored flow {flow['id']} (base flow file changed)")
    accepted = set()
    notes_before_grade = len(result["notes"])
    while True:
        latest = latest_flows(valid, result, allowed)
        downgraded = {}
        for flow_id, flow in sorted(latest.items()) if nonce_cmd is not None else ():
            if flow["status"] != "passed":
                continue
            problem = observation_problem(flow)
            if problem is None:
                continue
            reason, detail = problem
            if flow["observed"]["truncated"]:
                detail += "; observation truncated"
            flow["status"] = "failed"
            downgraded[flow_id] = reason
            result["reasons"].append(f"Flow {flow_id}: {reason} in {flow['run']} ({detail})")
        verdict = grade(result, screens, latest, repo, config, effective=effective)
        for failure in result["failed_flows"]:
            if failure["id"] in downgraded:
                failure["reason"] = downgraded[failure["id"]]
        if nonce_cmd is None or verdict != "pass" or result["signed"]["preview"]:
            return verdict
        contributors = {flow["run"] for flow in latest.values()}
        for run, report, _ in valid:
            nonce = report["nonce"]
            if run not in contributors or nonce in accepted:
                continue
            proc = run_tool(nonce_cmd + ["consume", "--nonce", nonce, "--repo", result["repo"],
                                        "--pr", str(result["pr"]), "--head", result["head"]], "Nonce command")
            if proc.returncode == 1:
                for rejected_run, rejected, _ in valid:
                    if rejected["nonce"] == nonce:
                        result["reports"]["ignored"].append({"run": rejected_run, "reason": "nonce_rejected"})
                valid = [entry for entry in valid if entry[1]["nonce"] != nonce]
                result.update(screens=[], unmapped=None, failed_flows=[], reasons=[])
                del result["notes"][notes_before_grade:]
                break
            if proc.returncode:
                raise GateError(f"Nonce command exited with status {proc.returncode}")
            accepted.add(nonce)
        else:
            return verdict


def check(args, result):
    approvals = read_approvals(args.approved_flows) if args.approved_flows is not None else None
    result.update(repo=args.repo, pr=args.pr, head=args.head)
    if not re.fullmatch(r"[\w.-]+/[\w.-]+", args.repo):
        raise GateError("--repo must be OWNER/REPO")
    if args.pr < 1:
        raise GateError("--pr must be a positive integer")
    if not SHA.fullmatch(args.head):
        raise GateError("--head must be 40 lowercase hex characters")
    repo = f"repos/{quote(args.repo, safe='/')}"
    pull = f"{repo}/pulls/{args.pr}"
    pr = gh_api(pull)
    if pr["head"]["sha"] != args.head:
        raise GateError("PR head moved")
    ref = args.base if args.base is not None else pr["base"]["ref"]
    result["base"]["ref"] = ref
    base_sha = gh_api(f"{repo}/commits/{quote(ref, safe='')}")["sha"]
    if not isinstance(base_sha, str) or not SHA.fullmatch(base_sha):
        raise GateError("Invalid base SHA from gh")
    result["base"]["sha"] = base_sha
    try:
        source = contents(repo, CONFIG_PATH, base_sha)
    except NotFound:
        if args.require_signed:
            signing_settings(args)
        result["reasons"].append("no .app-check.yml at base")
        return "skip"
    try:
        config = validate_config(parse_yaml(source))
    except (ParseError, ConfigError) as exc:
        raise GateError(f"{CONFIG_PATH} at base: {exc}") from exc
    result["enforce"] = config["enforce"]
    result["signed"]["required"] |= config.get("require_signed", False)
    signing = signing_settings(args) if result["signed"]["required"] else None

    changed = changed_files(pull)
    current_pr = gh_api(pull)
    if current_pr["head"]["sha"] != args.head:
        raise GateError("PR head moved while reading")
    if any(current_pr["base"][key] != pr["base"][key] for key in ("ref", "sha")):
        raise GateError("PR base moved while reading")
    if CONFIG_PATH in changed:
        result["notes"].append(f"{CONFIG_PATH} changed; applied the base version")
    result["ui_files"] = [
        path for path in sorted(changed)
        if any(glob_matches(pattern, path) for pattern in config["ui_paths"])
        and not any(glob_matches(pattern, path) for pattern in config["exclude"])
    ]
    if not result["ui_files"]:
        result["reasons"].append("no UI file changed")
        return "skip"

    mappings = read_feature_maps(repo, config["feature_map"], changed, result)
    screens, mapped = {}, set()
    for route, paths in sorted(mappings.items()):
        matches = [
            path for path in result["ui_files"]
            if any(path == item or (item.endswith("/") and path.startswith(item)) for item in paths)
        ]
        if matches:
            screens[route] = matches
            mapped.update(matches)
    result["unmapped_files"] = sorted(set(result["ui_files"]) - mapped)
    approved = signing is not None and approvals is not None
    if approved:
        config["flows_dir"] = re.sub(r"/+", "/", config["flows_dir"]).removesuffix("/")
    read_blob = blob_reader(repo)
    valid = load_reports(repo, result, config, signing, read_blob, approved=approved)
    valid, effective = (verify_flow_manifests(repo, config, result, approvals, valid, changed, read_blob)
                        if approved else (valid, None))
    return grade_reports(result, screens, valid, repo, config, signing[2] if signing else None, read_blob, effective=effective)


def manifest_digests_match(read_blob, report):
    return all(sha256(read_blob(entry["blob"], flow=True)).hexdigest() == entry.get("sha256")
               for entry in report["flowFiles"])


def retain_reports(valid, result, accepts):
    admitted = []
    for entry in valid:
        try:
            if accepts(entry[1]):
                admitted.append(entry)
                continue
        except GateError:
            pass
        result["reports"]["ignored"].append({"run": entry[0], "reason": "evidence_mismatch"})
    return admitted


DIGEST = re.compile(r"[0-9a-f]{64}")
LEDGER_REPO = re.compile(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+")
TICKET = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:-]{0,63}")
APPROVAL_LIMIT = 1024 * 1024


def read_approvals(path):
    try:
        with open(path, "rb", opener=lambda name, flags: os.open(name, flags | os.O_NONBLOCK)) as ledger:
            if not S_ISREG(os.fstat(ledger.fileno()).st_mode):
                raise OSError()
            raw = ledger.read(APPROVAL_LIMIT + 1)
    except OSError:
        raise GateError("Approved flows ledger must be a readable file") from None
    if len(raw) > APPROVAL_LIMIT:
        raise GateError("Approved flows ledger exceeds 1 MiB")
    approvals = {}
    for index, raw_line in enumerate(raw.split(b"\n"), 1):
        try:
            line = raw_line.decode("utf-8").strip(PATH_WHITESPACE)
            if not line or line.startswith("#"):
                continue
            row = json.loads(line, parse_int=float, parse_constant=reject_json_constant)
            repo, path, digest, ticket = (row[key] for key in ("repo", "path", "sha256", "ticket"))
            if not (LEDGER_REPO.fullmatch(repo) and DIGEST.fullmatch(digest) and TICKET.fullmatch(ticket)
                    and isinstance(path, str) and path.strip(PATH_WHITESPACE)
                    and not re.search(r"[\\\x00-\x1f\x7f-\x9f]", path)
                    and not {"", ".", ".."}.intersection(path.split("/"))):
                raise ValueError()
            key = (repo.lower(), path, digest)
            if key in approvals:
                raise ValueError()
            approvals[key] = ticket
        except (ValueError, TypeError, KeyError, RecursionError):
            raise GateError(f"Invalid approved flows ledger at line {index}") from None
    return approvals


def select_flow_files(base, head, approvals, repo, *, need_flows=True):
    selected = {path: ("base", blob) for path, blob in base.items()} if need_flows else {}
    notes = []
    for path, (blob, digest) in sorted(head.items()):
        if base.get(path) == blob:
            continue
        ticket = approvals.get((repo.lower(), path, digest))
        if ticket is not None:
            if need_flows:
                selected[path] = ("approved", blob)
            message = f"approved at head (ticket {ticket})"
        else:
            message = "not approved; base version applies" if path in base else "not approved; ignored"
        notes.append(f"Flow file {path}: {message}")
    return selected, notes


def is_flow_path(path, directory):
    return path.rpartition("/")[0] == directory and path.endswith(".yaml")


def verify_flow_manifests(repo, config, result, approvals, valid, files, read_blob):
    need_flows = result["unmapped_files"] and config["unmapped"] == "all"
    if not (valid or need_flows):
        return valid, ({}, {})
    directory, notes = config["flows_dir"], result["notes"]
    base = base_flow_blobs(repo, directory, result["base"]["sha"], notes=notes)
    slug = result["repo"].lower()
    raw, entries = {}, {}

    @cache
    def changed_head():
        head = (base_flow_blobs(repo, directory, result["head"], notes=notes, at_head=True)
                if any(is_flow_path(path, directory) for path in files) else {})
        return {path: blob for path, blob in head.items() if base.get(path) != blob}

    @cache
    def resolve(path):
        blob = changed_head().get(path)
        if blob is None:
            return False
        digest = None
        if any(owner == slug and name == path for owner, name, _ in approvals):
            raw[blob] = read_blob(blob, flow=True)
            digest = sha256(raw[blob]).hexdigest()
        entries[path] = blob, digest
        return (slug, path, digest) in approvals

    def accepts(report):
        manifest = report["flowFiles"]
        for entry in manifest:
            tree_blobs = base if entry["source"] == "base" else changed_head()
            if tree_blobs.get(entry["path"]) != entry["blob"]:
                return False
        return manifest_digests_match(read_blob, report) and all(
            resolve(entry["path"]) == (entry["source"] == "approved") for entry in manifest)

    admissible = retain_reports(valid, result, accepts)
    # Unmapped UI needs its flow list even when every report was rejected.
    if need_flows:
        for path in sorted(changed_head()):
            resolve(path)
    elif not entries:
        return admissible, ({}, {})
    selected, selection_notes = select_flow_files(base, entries, approvals, slug, need_flows=need_flows)
    notes.extend(selection_notes)
    return admissible, (selected, raw)


YAML_TOKEN = re.compile(r"""("[^"]*(?:"|$)|'[^']*(?:'|$))|(?<= )#.*|^#.*""")
YAML_COLON = re.compile(r":(?= |$)")
JS_OBJECT_KEYS = set("__proto__ constructor toString valueOf toLocaleString hasOwnProperty "
                     "isPrototypeOf propertyIsEnumerable __defineGetter__ __defineSetter__ "
                     "__lookupGetter__ __lookupSetter__".split())


def flow_scalar(text):
    if text.startswith('"'):
        return json.loads(text, parse_constant=reject_json_constant)
    if text.startswith("'") and text.endswith("'") and len(text) >= 2:
        return text[1:-1].replace("''", "'")
    if text.startswith("[") and text.endswith("]"):
        inner = text[1:-1].strip(PATH_WHITESPACE)
        return [flow_scalar(item.strip(PATH_WHITESPACE)) for item in inner.split(",")] if inner else []
    if text == "{}":
        return {}
    if text.startswith(("'", "[", "{", "|", ">", "&", "*")):
        raise ValueError()
    if text in ("", "null", "~", "true", "false"):
        return {"true": True, "false": False}.get(text)
    return float(text) if re.fullmatch(r"-?[0-9]+(?:\.[0-9]+)?", text) else text


def flow_yaml_key(value, *, lint=False):
    # TS coerces keys with String(), including Array#toString and null elements.
    if isinstance(value, list):
        return ",".join("" if item is None else flow_yaml_key(item, lint=lint) for item in value)
    if isinstance(value, dict):
        return "[object Object]"
    if isinstance(value, float) and value.is_integer() and abs(value) < 1e21:
        return str(int(value))
    if isinstance(value, float):
        if lint:
            raise UnsupportedLintYaml("unsupported YAML for lint")
        raise ValueError()
    return value if isinstance(value, str) else json.dumps(value)


def flow_yaml(source, *, lint=False):
    """Read the app-check YAML subset with its scalar and indentation rules."""
    lines = []
    for raw in re.split(r"\r?\n", source):
        body = YAML_TOKEN.sub(lambda match: match[1] or "", raw)
        indent = len(raw) - len(raw.lstrip(PATH_WHITESPACE))
        if "\t" in raw[:indent]:
            raise ValueError()
        if value := body.strip(PATH_WHITESPACE):
            lines.append((indent, value))

    def item(text):
        return text == "-" or text.startswith("- ")

    def block(index, indent):
        sequence = item(lines[index][1])
        out = [] if sequence else {}
        while index < len(lines) and lines[index][0] == indent:
            _, text = lines[index]
            if sequence and not item(text):
                break
            rest = text[1:].strip(PATH_WHITESPACE) if sequence else text
            start = rest.find(rest[0], 1) if rest.startswith(('"', "'")) else -2
            colon = None if start == -1 else YAML_COLON.search(rest, max(0, start + 1))
            if sequence and colon and not rest.startswith(('"', "[")):
                sub = indent + len(text) - len(rest)
                lines[index] = (sub, rest)
                value, index = block(index, sub)
                out.append(value)
                continue
            if not sequence:
                if colon is None:
                    raise ValueError()
                key = flow_yaml_key(flow_scalar(rest[:colon.start()].strip(PATH_WHITESPACE)), lint=lint)
                if key in out or key in JS_OBJECT_KEYS:
                    raise ValueError()
                rest = rest[colon.end():].strip(PATH_WHITESPACE)
            index += 1
            child, token = lines[index] if index < len(lines) else (-1, "")
            if not rest and (child > indent or (not sequence and child == indent and token.startswith("-"))):
                value, index = block(index, child)
            else:
                value = flow_scalar(rest)
            if sequence:
                out.append(value)
            else:
                out[key] = value
        return out, index

    data, end = block(0, lines[0][0]) if lines else (None, 0)
    if end != len(lines):
        raise ValueError()
    return data


FLOW_KEYS = set("id desc criteria steps smoke skip login route expect_route expect_api".split())
FLOW_TOP = set("baseUrl sandboxUrl allowHosts env login mask timeout flows".split())
ACTIONS = set("goto click fill expect-visible expect-text expect-url screenshot".split())
STEP_OPTIONS = set("name timeout shot value env totp text".split())
FLOW_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]*")
TRIVIAL = set("body html * :root head main div span #root #app #__next".split())


class UnsupportedLintYaml(GateError):
    pass


def lint_flow_data(raw, path):
    text = raw.decode("utf-8", errors="replace")
    yaml = path.lower().endswith((".yaml", ".yml"))
    try:
        if yaml:
            return flow_yaml(text, lint=True)
        if path.lower().endswith(".json"):
            return json.loads(text, parse_float=float, parse_int=float, parse_constant=reject_json_constant)
    except (ValueError, RecursionError) as exc:
        if yaml and isinstance(exc, RecursionError):
            raise UnsupportedLintYaml("unsupported YAML for lint") from None


def flow_string(value):
    return isinstance(value, str) and bool(re.search(rf"[^{PATH_SPACE}]", value))


def positive_number(value):
    return type(value) in (int, float) and value > 0


def flow_shape(data, *, allow_duplicate_ids=False):
    def optional(obj, keys, predicate):
        return all(key not in obj or predicate(obj[key]) for key in keys)

    def step_shape(step):
        if not isinstance(step, dict) or step.keys() - ACTIONS - STEP_OPTIONS:
            return False
        actions = step.keys() & ACTIONS
        if len(actions) != 1 or not optional(step, actions | {"name"}, flow_string):
            return False
        action = next(iter(actions))
        inputs = step.keys() & {"value", "env", "totp"}
        return (optional(step, ["timeout"], positive_number)
                and ("text" in step) == (action == "expect-text") and optional(step, ["text"], flow_string)
                and len(inputs) == int(action == "fill")
                and optional(step, ["value"], lambda v: isinstance(v, str))
                and optional(step, ["env", "totp"], lambda v: flow_string(v) and v in env))

    def valid_flow_shape(flow):
        if not isinstance(flow, dict) or flow.keys() - FLOW_KEYS:
            return False
        flow_id = flow.get("id")
        return (isinstance(flow_id, str) and bool(FLOW_ID.fullmatch(flow_id))
                and flow_string(flow.get("desc"))
                and bool(flow.get("criteria")) and list_matches(flow["criteria"], flow_string)
                and bool(flow.get("steps")) and list_matches(flow["steps"], step_shape)
                and optional(flow, ["skip", "route"], flow_string)
                and optional(flow, ["expect_route"], path_pattern)
                and optional(flow, ["expect_api"], lambda entries: list_matches(entries, api_expect)))

    def api_expect(value):
        match = isinstance(value, str) and API_EXPECT.fullmatch(value)
        return bool(match and path_pattern(match[2]))

    if not isinstance(data, dict) or data.keys() - FLOW_TOP or "TODO" in json.dumps(data):
        return False
    env = [] if data.get("env") is None else data["env"]
    ids = list(lint_ids(data))
    return ((allow_duplicate_ids or len(ids) == len(set(ids)))
            and list_matches(env, lambda name: isinstance(name, str) and re.fullmatch(r"[A-Z_][A-Z0-9_]*", name))
            and optional(data, ["baseUrl", "sandboxUrl"], flow_string)
            and optional(data, ["timeout"], positive_number)
            and optional(data, ["allowHosts", "mask"], lambda v: v is None or list_matches(v, flow_string))
            and optional(data, ["login"], lambda v: v is None or list_matches(v, step_shape))
            and bool(data.get("flows")) and list_matches(data["flows"], valid_flow_shape))


def lint_flow_items(data):
    items = data.get("flows") if isinstance(data, dict) else None
    return items if isinstance(items, list) else ()


def lint_ids(data):
    for flow in lint_flow_items(data):
        if isinstance(flow, dict) and "id" in flow:
            flow_id = flow["id"]
            if isinstance(flow_id, str) and FLOW_ID.fullmatch(flow_id):
                yield flow_id


def trivial_selector(value):
    return value.strip(PATH_WHITESPACE).lower() in TRIVIAL


# Match the sensitive shapes used by app-check's maskSensitive.
LINT_SECRET = re.compile(
    rf"\beyJ[\w-]{{5,}}\.[\w-]{{5,}}\.[\w-]*"
    rf"|\b(?i:Bearer|Basic|Token)[{PATH_SPACE}]+[\w.\-~+/=]{{8,}}"
    rf"|\b(?i:(?:access_|refresh_|id_|csrf_?)?token|api[_-]?key|pass(?:word|wd)?|pwd|secret|"
    rf"session(?:id)?|sid|cookie|set-cookie|authorization|auth|otp)"
    rf"""["']?[{PATH_SPACE}]*[:=][{PATH_SPACE}]*["']?[^{PATH_SPACE}&"',;}}]+"""
    r"|[A-Za-z0-9][A-Za-z0-9._%+-]*@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)*\.[A-Za-z]{2,}"
    r"|\b(?=[A-Za-z0-9_-]*\d)(?=[A-Za-z0-9_-]*[A-Za-z])[A-Za-z0-9_-]{32,}\b",
    re.ASCII,
)
LINT_PHONE = re.compile(r"(?<![\w.:/-])\+?\d[\d ().-]{7,}\d(?![\w-])", re.ASCII)


def lint_sensitive(value, secrets):
    decoded = decode_segment(value)
    return any(
        any(secret in text for secret in secrets)
        or LINT_SECRET.search(text)
        or any(9 <= len(re.sub(r"[^0-9]", "", match[0])) <= 15 for match in LINT_PHONE.finditer(text))
        or any(category(ch) in ("Cc", "Cs") for ch in text)
        for text in (value, decoded)
    )


def lint_route(value, secrets):
    try:
        url = urlsplit((value or "").replace("\\", "/"))
    except ValueError:
        return None
    pathname = url.path or ("/" if url.netloc else "")
    if url.scheme not in ("", "http", "https") or not pathname.startswith("/") or pathname.startswith("//"):
        return None

    def scrub(segment):
        decoded = decode_segment(segment)
        if (ID_LIKE.fullmatch(decoded) or len(decoded.encode("utf-16-le", "surrogatepass")) > 128
                or lint_sensitive(segment, secrets)):
            return ":id"
        return segment

    # Emit the pathname alone, even when the input uses an absolute URL.
    path = "/".join(map(scrub, pathname.split("/")))
    return path if len(path.encode("utf-16-le", "surrogatepass")) <= 600 and not lint_sensitive(path, secrets) else None


def safe_lint_path(value, *, absolute=False):
    if absolute and isinstance(value, str):
        value = value.removeprefix("/")
    return (isinstance(value, str) and re.fullmatch(r"[A-Za-z0-9._/-]+", value)
            and not {"", ".", ".."}.intersection(value.split("/")))


def lint_fill_values(data):
    if not isinstance(data, dict):
        return
    groups = [data.get("login"), *(flow.get("steps") for flow in lint_flow_items(data) if isinstance(flow, dict))]
    for steps in groups:
        if not isinstance(steps, list):
            continue
        for step in steps:
            if isinstance(step, dict) and "fill" in step and isinstance(step.get("value"), str) and step["value"]:
                yield step["value"]


def flow_facts(flow):
    asserts = [i for i, step in enumerate(flow["steps"])
               if ("expect-visible" in step and not trivial_selector(step["expect-visible"]))
               or ("expect-text" in step and len(step["text"]) >= 3)]
    return {"id": flow["id"], "route": flow.get("route"), "asserts": len(asserts),
            "expect_api": len(flow.get("expect_api", [])), "skip": "skip" in flow}, asserts


def read_lint_strict(raw, path):
    data = lint_flow_data(raw, path)
    ids = Counter(lint_ids(data))
    if sum(ids.values()) != sum(isinstance(flow, dict) and "id" in flow for flow in lint_flow_items(data)):
        raise GateError("Invalid lint flow ID")
    return data, ids


def read_lint_lenient(read_blob, blob, path, label, notes):
    try:
        data = lint_flow_data(read_blob(blob, flow=True), path)
    except GateError:
        data = None
    if not isinstance(data, dict) or not isinstance(data.get("flows"), list):
        notes.append(f"{label} flow YAML unreadable; ignored")
    ids = Counter(lint_ids(data))
    comparison = {}
    for flow in lint_flow_items(data):
        flow_id = flow.get("id") if isinstance(flow, dict) else None
        if not isinstance(flow_id, str) or flow_id not in ids:
            notes.append(f"{label} flow without valid id ignored")
            continue
        if ids[flow_id] > 1:
            notes.append(f"{label} flow with duplicate id ignored")
            continue
        if not (list_matches(flow.get("steps"), lambda step: isinstance(step, dict)
                             and ("expect-visible" not in step or flow_string(step["expect-visible"]))
                             and ("expect-text" not in step or flow_string(step.get("text"))))
                and all(key not in flow or flow_string(flow[key]) for key in ("route", "skip"))
                and list_matches(flow.get("expect_api", []), flow_string)):
            notes.append(f"{label} flow with invalid comparison fields ignored")
            continue
        facts, assertions = flow_facts(flow)
        if not assertions:
            notes.append(f"{label} flow without concrete assertion ignored")
            continue
        comparison[flow_id] = facts
    return data, comparison, ids


def lint_file(entry, data, old, ids, routes):
    def finding(rule, message, flow=None, step=None):
        entry["findings"].append({"rule": f"L{rule:02}", "level": "warn" if rule in (4, 6, 11, 12, 13, 14) else "error",
                                  "flow": flow, "step": step, "message": message})

    own_ids = Counter(lint_ids(data))
    duplicates = {flow_id for flow_id, count in own_ids.items() if count > 1 or ids[flow_id] > count}
    valid = flow_shape(data, allow_duplicate_ids=True)
    missing_keys = [index for index, flow in enumerate(lint_flow_items(data), 1)
                    if isinstance(flow, dict) and {"id", "desc", "criteria", "steps"} - flow.keys()]
    for index in missing_keys:
        finding(1, "Flow is missing required keys", index)
    if (not valid and not missing_keys) or any(count > 1 for count in own_ids.values()):
        finding(1, "Invalid flow schema or unfinished TODO")
    for flow_id in sorted(duplicates):
        finding(2, "Duplicate flow ID", flow_id)
    if not valid:
        return
    for flow_id in sorted(old.keys() - own_ids.keys()):
        finding(14, "Removed flow ID", flow_id)

    def lint_steps(steps, flow_id):
        for index, step in enumerate(steps, 1):
            if "goto" in step and (not step["goto"].startswith("/") or step["goto"].startswith("//")
                                   or re.search(r"[\\\x00-\x1f]", step["goto"])):
                finding(9, "Goto must use an in-app path", flow_id, index)
            if "value" in step and re.search(r"pass|otp|secret|token", step["fill"], re.I):
                finding(11, "Use env for sensitive fills", flow_id, index)

    lint_steps(data.get("login") or [], None)
    if any(map(trivial_selector, data.get("mask") or [])):
        finding(10, "Mask contains a trivial selector")
    for flow in data["flows"]:
        facts, asserts = flow_facts(flow)
        entry["flows"].append(facts)
        flow_id, route = facts["id"], facts["route"]
        lint_steps(flow["steps"], flow_id)
        if facts["skip"]:
            finding(12, "Flow is skipped", flow_id)
        else:
            if route and routes is not None and route not in routes:
                finding(3, "Route is absent from FEATURE_MAP", flow_id)
            if not route:
                finding(4, "Flow has no route", flow_id)
            elif "expect_api" not in flow:
                finding(5, "A routed flow must declare expect_api", flow_id)
            if not asserts:
                finding(7, "Flow needs a concrete assertion", flow_id)
        if flow.get("expect_api") == []:
            finding(6, "Confirm this screen is static", flow_id)
        shots = [i for i, step in enumerate(flow["steps"]) if "screenshot" in step or step.get("shot") is True]
        if shots and (not asserts or shots[-1] < asserts[0]):
            finding(8, "Capture evidence at or after a concrete assertion", flow_id)
        if "expect_route" in flow and flow["expect_route"] != route:
            finding(13, "Explain why expect_route differs from route", flow_id)
        before = old.get(flow_id)
        if before and (facts["asserts"] < before["asserts"] or facts["expect_api"] < before["expect_api"]
                       or route != before["route"] or facts["skip"] and not before["skip"]):
            finding(14, "Flow coverage changed or weakened", flow_id)


def effective_flow_files(repo, directory, result, approvals, *, review=(), base=None, head=None, read_blob=None):
    # Use the same selector as check. Lint supplies hypothetical approvals for reviewed files.
    if base is None:
        base = base_flow_blobs(repo, directory, result["base"]["sha"], notes=[])
    if head is None:
        head = base_flow_blobs(repo, directory, result["head"], notes=[], at_head=True)
    read_blob = read_blob or blob_reader(repo)
    slug = result["repo"].lower()
    assumed = dict(approvals)
    candidates = {path for owner, path, _ in approvals if owner == slug} | set(review)
    entries, raw, omitted = {}, {}, set()
    for path in sorted(head.keys() & candidates):
        blob = head[path]
        if base.get(path) == blob:
            continue
        try:
            raw[blob] = read_blob(blob, flow=True)
        except GateError:
            if path in review:
                raise
            result["notes"].append("comparison flow blob unreadable; ignored")
            omitted.add(path)
            continue
        digest = sha256(raw[blob]).hexdigest()
        entries[path] = blob, digest
        if path in review:
            assumed[slug, path, digest] = "lint"
    selected, _ = select_flow_files({path: blob for path, blob in base.items() if path not in omitted},
                                    entries, assumed, slug)
    return selected, raw


def lint_pr_sources(args, result, approvals):
    if args.feature_map is not None or None in (args.repo, args.pr, args.head):
        raise GateError("PR mode requires --repo, --pr and --head")
    if not LEDGER_REPO.fullmatch(args.repo) or args.pr < 1 or not SHA.fullmatch(args.head):
        raise GateError("Invalid lint PR identifiers")
    repo = f"repos/{quote(args.repo, safe='/')}"
    pull = f"{repo}/pulls/{args.pr}"
    pr = gh_api(pull)
    if pr["head"]["sha"] != args.head:
        raise GateError("PR head moved")
    ref = args.base if args.base is not None else pr["base"]["ref"]
    if not safe_lint_path(ref):
        raise GateError("Invalid lint base ref")
    base_sha = gh_api(f"{repo}/commits/{quote(ref, safe='')}")["sha"]
    if not isinstance(base_sha, str) or not SHA.fullmatch(base_sha):
        raise GateError("Invalid base SHA from gh")
    result.update(repo=args.repo, pr=args.pr, head=args.head, base={"ref": ref, "sha": base_sha})
    try:
        config = validate_config(parse_yaml(contents(repo, CONFIG_PATH, base_sha)))
    except NotFound:
        result["reasons"].append("no .app-check.yml at base")
        return None
    changed = changed_files(pull)
    current = gh_api(pull)
    if current["head"]["sha"] != args.head or any(current["base"][k] != pr["base"][k] for k in ("ref", "sha")):
        raise GateError("PR moved while reading")
    directory = re.sub(r"/+", "/", config["flows_dir"]).removesuffix("/")
    flow_paths = {path for path in changed if is_flow_path(path, directory)}
    if not all(map(safe_lint_path, flow_paths)):
        raise GateError("Invalid lint flow path")
    if not flow_paths:
        return None
    base = base_flow_blobs(repo, directory, base_sha, notes=[])
    head = base_flow_blobs(repo, directory, args.head, notes=[], at_head=True)
    review = {path for path in flow_paths & head.keys() if base.get(path) != head[path]}
    result["removed"] = sorted(flow_paths & (base.keys() - head.keys()))
    if not review:
        return None

    notes = result["notes"]
    map_result = {**result, "notes": []}
    routes = read_feature_maps(repo, config["feature_map"], changed, map_result)
    for note in map_result["notes"]:
        notes.append(note.split(": ", 1)[0] if "unreadable" in note else note)
    read_blob = blob_reader(repo)
    selected, raw = effective_flow_files(repo, directory, result, approvals, review=review,
                                         base=base, head=head, read_blob=read_blob)
    sources = {path: (head[path], raw[head[path]]) for path in review}
    previous, ids, secrets = {}, Counter(), set()
    for path, (source, blob) in sorted(selected.items()):
        if path in review:
            if path in base:
                parsed, previous[path], _ = read_lint_lenient(read_blob, base[path], path, "base", notes)
                secrets.update(lint_fill_values(parsed))
        else:
            label = "head" if source == "approved" else "base"
            parsed, _, comparison_ids = read_lint_lenient(read_blob, blob, path, label, notes)
            ids.update(comparison_ids)
            secrets.update(lint_fill_values(parsed))
    return sources, previous, ids, secrets, routes


def lint(args, result, approvals):
    if args.files is None:
        loaded = lint_pr_sources(args, result, approvals)
        if loaded is None:
            return "skip"
        sources, previous, ids, secrets, routes = loaded
    else:
        if any(value is not None for value in (args.repo, args.pr, args.head, args.base, args.approved_flows)):
            raise GateError("--files requires local mode")
        if not all(safe_lint_path(path, absolute=True) for path in args.files):
            raise GateError("Invalid lint file path")
        sources = {path: (None, Path(path).read_bytes()) for path in args.files}
        previous, ids, secrets = {}, Counter(), set()
        if args.feature_map is None:
            routes = None
            result["notes"].append("No --feature-map supplied; skipped L03")
        else:
            routes, _ = parse_feature_map(Path(args.feature_map).read_text(encoding="utf-8"))

    data = {}
    for path, (_, raw) in sorted(sources.items()):
        data[path], own_ids = read_lint_strict(raw, path)
        ids.update(own_ids)
        secrets.update(lint_fill_values(data[path]))
    for path, (blob, raw) in sorted(sources.items()):
        digest = sha256(raw).hexdigest()
        ticket = approvals.get((args.repo.lower(), path, digest)) if args.repo is not None else None
        entry = {"path": path, "sha256": digest, "blob": blob, "status": "modified" if path in previous else "added",
                 "approved": ticket is not None, "ticket": ticket, "flows": [], "findings": []}
        lint_file(entry, data[path], previous.get(path, {}), ids, routes)
        for flow in entry["flows"]:
            flow["route"] = lint_route(flow["route"], secrets)
        result["files"].append(entry)
    return "fail" if any(item["level"] == "error" for entry in result["files"] for item in entry["findings"]) else "pass"


def lint_main(parser, argv):
    result = dict(tool="app-gate", command="flows-lint", schema=1, repo=None, pr=None, head=None,
                  base={"ref": None, "sha": None}, verdict="error", exit_code=2,
                  files=[], removed=[], notes=[], reasons=[])
    try:
        args = parser.parse_args(argv)
    except GateError:
        result["reasons"].append("Invalid flows-lint arguments")
    else:
        try:
            if reason := common.not_on_windows("app-gate"):
                raise GateError(reason)
            approvals = read_approvals(args.approved_flows) if args.approved_flows is not None else {}
        except GateError as exc:
            result["reasons"].append(str(exc))
        else:
            try:
                verdict = lint(args, result, approvals)
                result.update(verdict=verdict, exit_code=int(verdict == "fail"))
            except Exception as exc:
                result.update(repo=None, pr=None, head=None, base={"ref": None, "sha": None},
                              files=[], removed=[], notes=[])
                reason = str(exc) if isinstance(exc, UnsupportedLintYaml) else (
                    "Could not lint flow files: invalid configuration or tool error")
                result["reasons"].append(reason)
    as_json = "--json" in argv
    if as_json:
        print(json.dumps(result))
    output = sys.stderr if as_json else sys.stdout
    print(f"app-gate: {result['verdict']}", file=output)
    for row in result["files"]:
        for finding in row["findings"]:
            location = f" (flow #{finding['flow']})" if type(finding["flow"]) is int else ""
            print(f"  {row['path']}{location}: {finding['rule']} {finding['level']}: {finding['message']}", file=output)
    for line in result["notes"] + result["reasons"]:
        print(f"  {line}", file=output)
    return result["exit_code"]


class ArgumentParser(argparse.ArgumentParser):
    def error(self, message):
        raise GateError(message)


def main(argv=None) -> int:
    common.utf8_stdio()
    argv = sys.argv[1:] if argv is None else argv
    as_json = "--json" in argv
    result = {
        "tool": "app-gate", "schema": 1, "repo": None, "pr": None, "head": None,
        "base": {"ref": None, "sha": None}, "verdict": "error", "enforce": None,
        "would_block": True, "exit_code": 2, "ui_files": [], "screens": [],
        "unmapped_files": [], "unmapped": None, "failed_flows": [],
        "reports": {"used": [], "ignored": []}, "notes": [], "reasons": [],
        "signed": {"required": False, "preview": False},
    }
    parser = ArgumentParser(description=__doc__, allow_abbrev=False)
    commands = parser.add_subparsers(dest="command", required=True)
    command = commands.add_parser("check", help="Check a pull request", allow_abbrev=False)
    command.add_argument("--repo", required=True)
    command.add_argument("--pr", required=True, type=int)
    command.add_argument("--head", required=True)
    command.add_argument("--base")
    command.add_argument("--json", action="store_true")
    command.add_argument("--allowed-signers")
    command.add_argument("--nonce-cmd")
    command.add_argument("--require-signed", action="store_true")
    command.add_argument("--preview", action="store_true")
    command.add_argument("--approved-flows")
    local = commands.add_parser("flows-lint", help="Lint flow files", allow_abbrev=False)
    for name in ("repo", "head", "base", "feature-map", "approved-flows"):
        local.add_argument("--" + name)
    local.add_argument("--pr", type=int)
    local.add_argument("--files", nargs="+")
    local.add_argument("--json", action="store_true")
    if argv[:1] == ["flows-lint"]:
        return lint_main(parser, argv)
    args = None
    try:
        args = parser.parse_args(argv)
        if reason := common.not_on_windows("app-gate"):
            raise GateError(reason)
        result["signed"] = {"required": args.require_signed, "preview": args.preview}
        verdict = check(args, result)
        result.update(
            verdict=verdict, would_block=verdict == "block",
            exit_code=int(verdict == "block" and result["enforce"] == "block"),
        )
    except GateError as exc:
        result["reasons"].append(str(exc))
    except Exception as exc:
        result["reasons"].append(f"Unexpected gate error ({type(exc).__name__}): {exc}")
    if not result["signed"]["required"]:
        result["notes"].append("signature checks OFF")
        if args and args.approved_flows is not None:
            result["notes"].append("--approved-flows has no effect while signature checks are OFF")
    if as_json:
        print(json.dumps(result, ensure_ascii=False))
    output = sys.stderr if as_json else sys.stdout
    if result["signed"]["preview"]:
        print("PREVIEW — nonce not consumed; not valid for merge", file=output)
    print(f"app-gate: {result['verdict']}", file=output)
    for line in result["notes"] + result["reasons"]:
        print(f"  {line}", file=output)
    return result["exit_code"]


if __name__ == "__main__":
    sys.exit(main())
