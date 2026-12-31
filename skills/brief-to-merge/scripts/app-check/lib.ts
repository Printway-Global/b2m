/**
 * app-check — pure part (no browser needed): reads + validates the flows schema, minimal YAML,
 * generates a skeleton from FEATURE_MAP.md, masks sensitive data, builds report.md / report.json.
 * Runs with `node` (>= 22.18, strips TypeScript types itself) or `bun`.
 */

import { createHmac } from "node:crypto";
import { isIPv4 } from "node:net";
import { setTimeout as delay } from "node:timers/promises";
import { realpathSync } from "node:fs";
import { basename, dirname, isAbsolute, join, relative, sep } from "node:path";

export class ConfigError extends Error {}

export const ACTIONS = ["goto", "click", "fill", "expect-visible", "expect-text", "expect-url", "screenshot"] as const;
const STEP_OPTS = ["name", "timeout", "shot", "value", "env", "totp", "text"];
const TOP_KEYS = ["baseUrl", "sandboxUrl", "allowHosts", "env", "login", "mask", "timeout", "flows"];
const FLOW_KEYS = ["id", "desc", "criteria", "steps", "smoke", "skip", "login", "route", "expect_route", "expect_api"];

export type Step = { action: string; arg: string; value?: string; env?: string; totp?: string; text?: string; name?: string; timeout?: number; shot?: boolean };
export type Flow = { id: string; desc: string; criteria: string[]; steps: Step[]; smoke: boolean; skip?: string; login: boolean; route?: string; expect?: ObservationExpect };
export type FlowFile = { baseUrl?: string; sandboxUrl?: string; allowHosts: string[]; env: string[]; login: Step[]; mask: string[]; timeout: number; flows: Flow[] };

// ---------- minimal YAML (map/list blocks, scalar, inline list [a, b]) ----------

type Line = { indent: number; text: string; no: number };

function stripComment(s: string): string {
  let q = "";
  for (let i = 0; i < s.length; i++) {
    const c = s[i];
    if (q) { if (c === q) q = ""; continue; }
    if (c === '"' || c === "'") q = c;
    else if (c === "#" && (i === 0 || s[i - 1] === " ")) return s.slice(0, i);
  }
  return s;
}

function keySplit(s: string): [string, string] | null {
  let q = "";
  for (let i = 0; i < s.length; i++) {
    const c = s[i];
    if (q) { if (c === q) q = ""; continue; }
    if ((c === '"' || c === "'") && i === 0) q = c;
    else if (c === ":" && (i === s.length - 1 || s[i + 1] === " ")) return [s.slice(0, i).trim(), s.slice(i + 1).trim()];
  }
  return null;
}

function scalar(s: string, no: number): unknown {
  if (s === "") return null;
  if (s.startsWith('"')) { try { return JSON.parse(s); } catch { throw new ConfigError(`YAML line ${no}: invalid "..." string`); } }
  if (s.startsWith("'")) { if (!s.endsWith("'") || s.length < 2) throw new ConfigError(`YAML line ${no}: invalid '...' string`); return s.slice(1, -1).replace(/''/g, "'"); }
  if (s.startsWith("[")) {
    if (!s.endsWith("]")) throw new ConfigError(`YAML line ${no}: list [..] missing ]`);
    const inner = s.slice(1, -1).trim();
    return inner ? inner.split(",").map((x) => scalar(x.trim(), no)) : [];
  }
  if (s === "{}") return {};
  if (/^[|>]/.test(s) || s.startsWith("{") || s.startsWith("&") || s.startsWith("*")) throw new ConfigError(`YAML line ${no}: syntax '${s[0]}' not supported — use a one-line "..." string`);
  if (s === "true") return true;
  if (s === "false") return false;
  if (s === "null" || s === "~") return null;
  if (/^-?\d+(\.\d+)?$/.test(s)) return Number(s);
  return s;
}

function parseBlock(lines: Line[], i: number, indent: number): [unknown, number] {
  const first = lines[i];
  if (first.text === "-" || first.text.startsWith("- ")) {
    const out: unknown[] = [];
    while (i < lines.length && lines[i].indent === indent && (lines[i].text === "-" || lines[i].text.startsWith("- "))) {
      const rest = lines[i].text.slice(1).trimStart();
      if (!rest) {
        if (i + 1 < lines.length && lines[i + 1].indent > indent) { const [v, j] = parseBlock(lines, i + 1, lines[i + 1].indent); out.push(v); i = j; }
        else { out.push(null); i++; }
      } else if (keySplit(rest) && !rest.startsWith('"') && !rest.startsWith("[")) {
        const sub = indent + (lines[i].text.length - rest.length);
        lines[i] = { indent: sub, text: rest, no: lines[i].no };
        const [v, j] = parseBlock(lines, i, sub); out.push(v); i = j;
      } else { out.push(scalar(rest, lines[i].no)); i++; }
    }
    return [out, i];
  }
  const obj: Record<string, unknown> = {};
  while (i < lines.length && lines[i].indent === indent) {
    const ln = lines[i];
    const kv = keySplit(ln.text);
    if (!kv) throw new ConfigError(`YAML line ${ln.no}: expected 'key: value'`);
    const key = String(scalar(kv[0], ln.no));
    if (key in obj) throw new ConfigError(`YAML line ${ln.no}: key '${key}' repeated`);
    i++;
    if (kv[1] !== "") obj[key] = scalar(kv[1], ln.no);
    else if (i < lines.length && (lines[i].indent > indent || (lines[i].indent === indent && lines[i].text.startsWith("-")))) {
      const [v, j] = parseBlock(lines, i, lines[i].indent); obj[key] = v; i = j;
    } else obj[key] = null;
  }
  return [obj, i];
}

export function parseYaml(src: string): unknown {
  const lines: Line[] = [];
  src.split(/\r?\n/).forEach((raw, k) => {
    if (/^\s*\t/.test(raw)) throw new ConfigError(`YAML line ${k + 1}: do not use tabs for indentation`);
    const t = stripComment(raw).trimEnd();
    if (t.trim()) lines.push({ indent: t.length - t.trimStart().length, text: t.trim(), no: k + 1 });
  });
  if (!lines.length) return null;
  const [v, i] = parseBlock(lines, 0, lines[0].indent);
  if (i < lines.length) throw new ConfigError(`YAML line ${lines[i].no}: invalid indentation`);
  return v;
}

export function toYaml(v: unknown, ind = ""): string {
  if (Array.isArray(v)) {
    if (!v.length) return " []";
    return v.map((x) => {
      if (x && typeof x === "object" && !Array.isArray(x)) {
        const body = toYaml(x, ind + "  ").replace(/^\n\s*/, "");
        return `\n${ind}- ${body}`;
      }
      return `\n${ind}-${toYaml(x, ind + "  ")}`;
    }).join("");
  }
  if (v && typeof v === "object") {
    return Object.entries(v).map(([k, x]) => `\n${ind}${k}:${toYaml(x, ind + "  ")}`).join("");
  }
  return " " + JSON.stringify(v);
}

// ---------- read + validate flows schema ----------

const isStr = (x: unknown): x is string => typeof x === "string" && x.trim() !== "";

// ---------- .app-check.yml (validation only; the merge gate matches globs) ----------

export type AppCheckConfig = {
  version: 1; enforce: "warn" | "block"; feature_map: string; flows_dir: string;
  ui_paths: string[]; unmapped: "all" | "any"; exclude: string[];
  build_timeout_s?: number; flows_timeout_s?: number; stack_env?: string[]; require_signed?: boolean;
  run_env_file?: string; run_env?: string[]; totp_offset_env?: string;
  build?: string | null; start?: string | null; base_url?: string | null; ready_timeout_s?: number | null;
};

const CONFIG_KEYS = ["version", "enforce", "feature_map", "flows_dir", "ui_paths", "unmapped",
  "exclude", "build", "start", "base_url", "ready_timeout_s", "build_timeout_s", "flows_timeout_s", "stack_env", "require_signed",
  "run_env_file", "run_env", "totp_offset_env"];
const configString = (v: unknown): v is string => isStr(v) && !/[\\\p{Cc}]/u.test(v);
const dotSegment = (part: string) => part === "." || part === "..";

export function globProblem(p: unknown): string | null {
  if (!configString(p)) return "must be a non-empty string without backslashes or control characters";
  if (/^[\/!]/.test(p) || /[{},]/.test(p)) return "must be a relative glob without negation, braces or commas";
  if (p.endsWith("/")) return "use dir/** instead of a trailing slash";
  const parts = p.split("/");
  if (parts.some((part) => !part || dotSegment(part))) return "must not contain empty, . or .. segments";
  if (parts.some((part) => part !== "**" && part.includes("**"))) return "** must be a whole segment";
  return null;
}

const envName = (v: unknown): v is string => typeof v === "string" && /^[A-Z_][A-Z0-9_]*$/.test(v);
export const reservedStackName = (name: string, isolated = true) =>
  /^(GH|GITHUB|SSH|APP_CHECK)_/.test(name) || (isolated && /^(GIT_SSH|DEPLOY_(SSH_)?KEY)(_|$)/.test(name));

export function parseTotpOffset(value: string | undefined, name: string): number {
  if (value === undefined || !/^-?(0|[1-9][0-9]*)$/.test(value) || Math.abs(Number(value)) > 400 * 86_400_000) {
    throw new ConfigError(`Invalid or missing TOTP offset in ${name}`);
  }
  return Number(value);
}

export function validateAppCheckConfig(raw: unknown): AppCheckConfig {
  if (!raw || typeof raw !== "object" || Array.isArray(raw)) throw new ConfigError("root: must be a mapping");
  const d = raw as Record<string, unknown>;
  const errs = Object.keys(d).filter((k) => !CONFIG_KEYS.includes(k)).map((k) => k + ": unknown key");
  if (d.version !== 1) errs.push("version: must be 1");
  if (d.enforce !== "warn" && d.enforce !== "block") errs.push("enforce: must be warn or block");
  for (const k of ["feature_map", "flows_dir"]) {
    const v = d[k];
    if (!configString(v) || v.startsWith("/") || v.split("/").some(dotSegment)) errs.push(k + ": must be a relative path");
  }
  if (d.unmapped !== undefined && d.unmapped !== "all" && d.unmapped !== "any") errs.push("unmapped: must be all or any");
  for (const k of ["ui_paths", "exclude"]) {
    const v = d[k];
    if (k === "exclude" && v === undefined) continue;
    if (!Array.isArray(v) || (k === "ui_paths" && !v.length)) {
      errs.push(k === "ui_paths" ? "ui_paths: must be a non-empty list" : "exclude: must be a list");
      continue;
    }
    v.forEach((p, i) => { const problem = globProblem(p); if (problem) errs.push(k + "[" + i + "]: " + problem); });
  }
  for (const k of ["build", "start"]) {
    if (d[k] != null && !configString(d[k])) errs.push(k + ": must be a non-empty string");
  }
  if (d.base_url != null && (!configString(d.base_url) || !/^https?:\/\//.test(d.base_url))) errs.push("base_url: must be an http(s) URL");
  if (d.ready_timeout_s != null && (!Number.isInteger(d.ready_timeout_s) || (d.ready_timeout_s as number) <= 0)) {
    errs.push("ready_timeout_s: must be a positive integer");
  }
  const maxTimeoutS = 86_400;
  for (const k of ["build_timeout_s", "flows_timeout_s"]) {
    const timeout = d[k];
    if (timeout === undefined) continue;
    if (typeof timeout !== "number" || !Number.isInteger(timeout) || timeout <= 0 || timeout > maxTimeoutS) {
      errs.push(`${k}: must be a positive integer at most ${maxTimeoutS}`);
    }
  }
  if (d.require_signed !== undefined && typeof d.require_signed !== "boolean") {
    errs.push("require_signed: must be a boolean");
  }
  if (d.stack_env !== undefined && (!Array.isArray(d.stack_env) ||
      d.stack_env.some((v) => !envName(v)))) {
    errs.push("stack_env: must be a list of environment variable names");
  }
  const { run_env_file: file, run_env: names, totp_offset_env: offset } = d;
  if (file !== undefined && (typeof file !== "string" || !file.includes("/") ||
      /[^A-Za-z0-9._/-]/.test(file) || file.split("/").some((part) => ["", ".", "..", ".git"].includes(part.toLowerCase())))) {
    errs.push("run_env_file: must be a safe relative checkout path");
  }
  if ((file === undefined) !== (names === undefined)) errs.push("run_env: requires run_env_file and vice versa");
  if (names !== undefined && (!Array.isArray(names) || !names.length || new Set(names).size !== names.length ||
      names.some((name) => !envName(name) || reservedStackName(name)))) {
    errs.push("run_env: must be a nonempty list of unique allowed environment variable names");
  }
  if (offset !== undefined && (!envName(offset) || reservedStackName(offset) || (Array.isArray(names) && names.includes(offset)))) {
    errs.push("totp_offset_env: must name an allowed variable outside run_env");
  }
  if (errs.length) throw new ConfigError(errs.join("\n"));
  const config = d as AppCheckConfig;
  return { unmapped: "all", exclude: [], ...config, flows_dir: config.flows_dir.replace(/\/$/, "") };
}

function checkStep(raw: unknown, where: string, envs: string[], errs: string[]): Step | null {
  if (!raw || typeof raw !== "object" || Array.isArray(raw)) { errs.push(`${where}: step must be an object`); return null; }
  const o = raw as Record<string, unknown>;
  const acts = Object.keys(o).filter((k) => (ACTIONS as readonly string[]).includes(k));
  const unknown = Object.keys(o).filter((k) => !acts.includes(k) && !STEP_OPTS.includes(k));
  if (unknown.length) errs.push(`${where}: unknown key ${unknown.join(", ")} (valid: ${ACTIONS.join(", ")})`);
  if (acts.length !== 1) { errs.push(`${where}: need exactly 1 action among ${ACTIONS.join("/")}`); return null; }
  const action = acts[0];
  const arg = o[action];
  if (!isStr(arg)) { errs.push(`${where}: '${action}' needs a string`); return null; }
  const s: Step = { action, arg };
  if (o.name !== undefined) { if (!isStr(o.name)) errs.push(`${where}: name needs a string`); else s.name = o.name; }
  if (o.timeout !== undefined) { if (typeof o.timeout !== "number" || o.timeout <= 0) errs.push(`${where}: timeout needs a number of ms > 0`); else s.timeout = o.timeout; }
  if (o.shot !== undefined) s.shot = o.shot === true;
  if (action === "fill") {
    if (o.totp !== undefined) {
      if (o.value !== undefined || o.env !== undefined) errs.push(`${where}: fill requires exactly one of value, env or totp`);
      if (!isStr(o.totp) || !envs.includes(o.totp)) errs.push(`${where}: totp must name a variable declared in env`);
      else s.totp = o.totp;
    } else if ((o.value === undefined) === (o.env === undefined)) errs.push(`${where}: fill needs exactly one of 'value' or 'env'`);
    if (o.value !== undefined) { if (typeof o.value !== "string") errs.push(`${where}: value needs a string`); else s.value = o.value; }
    if (o.env !== undefined) {
      if (!isStr(o.env) || !envs.includes(o.env)) errs.push(`${where}: env '${String(o.env)}' not declared in the 'env' list at the top of the file`);
      else s.env = o.env;
    }
  } else if (o.value !== undefined || o.env !== undefined) errs.push(`${where}: value/env only valid for fill`);
  if (action !== "fill" && o.totp !== undefined) errs.push(`${where}: totp is only valid on fill`);
  if (action === "expect-text") { if (!isStr(o.text)) errs.push(`${where}: expect-text needs 'text'`); else s.text = o.text; }
  else if (o.text !== undefined) errs.push(`${where}: 'text' only valid for expect-text`);
  return s;
}

/** Validate the schema; invalid → ConfigError collects every error (CLI returns exit code 2). */
export function validateFlows(data: unknown): FlowFile {
  const errs: string[] = [];
  if (!data || typeof data !== "object" || Array.isArray(data)) throw new ConfigError("flows: root must be an object with 'flows'");
  const d = data as Record<string, unknown>;
  const todo = JSON.stringify(d).match(/[^"]*TODO[^"]*/g);
  if (todo) errs.push(`${todo.length} unfilled TODO spot(s) remain (e.g.: ${todo[0].slice(0, 80)})`);
  for (const k of Object.keys(d)) if (!TOP_KEYS.includes(k)) errs.push(`unknown top-level key: ${k}`);
  const envs = d.env === undefined || d.env === null ? [] : d.env;
  if (!Array.isArray(envs) || !envs.every((e) => typeof e === "string" && /^[A-Z_][A-Z0-9_]*$/.test(e))) errs.push("env: list of UPPERCASE environment variable names (names only, no values)");
  const envList = Array.isArray(envs) ? (envs as string[]) : [];
  const strList = (k: string) => { const v = d[k]; if (v === undefined || v === null) return []; if (!Array.isArray(v) || !v.every(isStr)) { errs.push(`${k}: needs a list of strings`); return []; } return v as string[]; };
  for (const k of ["baseUrl", "sandboxUrl"]) if (d[k] !== undefined && !isStr(d[k])) errs.push(`${k}: needs a URL string`);
  if (d.timeout !== undefined && (typeof d.timeout !== "number" || d.timeout <= 0)) errs.push("timeout: needs a number of ms > 0");
  const login: Step[] = [];
  if (d.login !== undefined && d.login !== null) {
    if (!Array.isArray(d.login)) errs.push("login: needs a list of steps");
    else d.login.forEach((s, j) => { const x = checkStep(s, `login step ${j + 1}`, envList, errs); if (x) login.push(x); });
  }
  const flows: Flow[] = [];
  if (!Array.isArray(d.flows) || !d.flows.length) errs.push("flows: needs a list of at least 1 flow");
  else {
    const seen = new Set<string>();
    d.flows.forEach((f, n) => {
      const w = `flows[${n + 1}]`;
      if (!f || typeof f !== "object" || Array.isArray(f)) { errs.push(`${w}: must be an object`); return; }
      const o = f as Record<string, unknown>;
      for (const k of Object.keys(o)) if (!FLOW_KEYS.includes(k)) errs.push(`${w}: unknown key ${k}`);
      const id = isStr(o.id) && /^[A-Za-z0-9][\w-]*$/.test(o.id) ? o.id : "";
      if (!id) errs.push(`${w}: id needs a [A-Za-z0-9_-] string`);
      else if (seen.has(id)) errs.push(`${w}: id '${id}' duplicate`);
      seen.add(id);
      if (!isStr(o.desc)) errs.push(`${w} ${id}: missing desc (description)`);
      if (!Array.isArray(o.criteria) || !o.criteria.length || !o.criteria.every(isStr)) errs.push(`${w} ${id}: criteria needs a list of acceptance criteria excerpted from the SPEC`);
      if (o.skip !== undefined && !isStr(o.skip)) errs.push(`${w} ${id}: skip needs a reason string`);
      if (o.route !== undefined && !isStr(o.route)) errs.push(`${w} ${id}: route needs a non-empty string`);
      const expect: ObservationExpect = {};
      if (o.expect_route !== undefined) {
        const problem = pathPatternProblem(o.expect_route);
        if (problem) errs.push(`${w}: expect_route: ${problem}`);
        else expect.route = o.expect_route as string;
      }
      if (o.expect_api !== undefined) {
        if (!Array.isArray(o.expect_api)) errs.push(`${w}: expect_api must be a list`);
        else {
          for (const entry of o.expect_api) {
            const parsed = parseApiExpect(entry);
            const problem = parsed ? pathPatternProblem(parsed.path) : "expected METHOD /path [status]";
            if (problem) errs.push(`${w}: expect_api: ${problem}`);
          }
          expect.api = o.expect_api;
        }
      }
      const steps: Step[] = [];
      if (!Array.isArray(o.steps) || !o.steps.length) errs.push(`${w} ${id}: steps needs at least 1 step`);
      else o.steps.forEach((s, j) => { const x = checkStep(s, `${id} step ${j + 1}`, envList, errs); if (x) steps.push(x); });
      flows.push({ id, desc: String(o.desc ?? ""), criteria: (o.criteria as string[]) ?? [], steps, smoke: o.smoke === true,
        skip: o.skip as string | undefined, login: o.login !== false && login.length > 0, route: o.route as string | undefined, expect: Object.keys(expect).length ? expect : undefined });
    });
  }
  const allowHosts = strList("allowHosts");
  const mask = strList("mask");
  if (errs.length) throw new ConfigError("flows is malformed:\n- " + errs.join("\n- "));
  return { baseUrl: d.baseUrl as string | undefined, sandboxUrl: d.sandboxUrl as string | undefined, allowHosts, env: envList, login, mask,
    timeout: (d.timeout as number) ?? 10_000, flows };
}

export function parseFlowsText(src: string, file: string): FlowFile {
  let data: unknown;
  if (/\.json$/i.test(file)) { try { data = JSON.parse(src); } catch (e) { throw new ConfigError(`Invalid JSON: ${(e as Error).message}`); } }
  else if (/\.ya?ml$/i.test(file)) data = parseYaml(src);
  else throw new ConfigError(`flow file must be .yaml/.yml/.json: ${file}`);
  return validateFlows(data);
}

// ---------- generate skeleton from FEATURE_MAP.md ----------

const cells = (row: string) => row.trim().replace(/^\|/, "").replace(/\|$/, "").split("|").map((c) => c.trim());
const plain = (c: string) => c.replace(/<br\s*\/?>/gi, " ").replace(/[`*]/g, "").trim();
const UNKNOWN = /^(—|-|chưa rõ|n\/a|)$/i;

export function slug(s: string): string {
  return s.normalize("NFD").replace(/[\u0300-\u036f]/g, "").replace(/đ/gi, "d").replace(/([a-z])([A-Z])/g, "$1-$2")
    .toLowerCase().replace(/[^a-z0-9]+/g, "-").replace(/^-|-$/g, "") || "flow";
}

/** Read a markdown table with a path column → flow skeleton (TODO marks spots to fill in; leftover TODO makes 'run' refuse). */
export function flowsFromFeatureMap(md: string): Record<string, unknown> {
  const lines = md.split(/\r?\n/);
  const flows: Record<string, unknown>[] = [];
  const ids = new Set<string>();
  for (let i = 0; i + 1 < lines.length; i++) {
    if (!lines[i].trim().startsWith("|") || !/^\s*\|?\s*:?-{3,}/.test(lines[i + 1])) continue;
    const head = cells(lines[i]).map((h) => h.toLowerCase());
    const col = (re: RegExp) => head.findIndex((h) => re.test(h));
    const cPath = col(/đường dẫn|path|route|url/);
    if (cPath < 0) continue;
    const cName = Math.max(0, col(/tính năng|màn hình|screen|feature|page|tên/));
    const cFr = col(/\bfr\b|mã fr|requirement/);
    const cTitle = col(/tiêu đề|title|heading/);
    for (i += 2; i < lines.length && lines[i].trim().startsWith("|"); i++) {
      const c = cells(lines[i]);
      const route = (c[cPath] ?? "").match(/`([^`]+)`/)?.[1] ?? plain(c[cPath] ?? "");
      if (!route.startsWith("/") && !/^https?:/.test(route)) continue;
      const name = plain(c[cName] ?? "") || route;
      let id = slug(name);
      for (let k = 2; ids.has(id); k++) id = `${slug(name)}-${k}`;
      ids.add(id);
      const fr = cFr >= 0 ? plain(c[cFr]).match(/[A-Z]{2,}(?:-[A-Z0-9]+)+/g) ?? [] : [];
      const title = cTitle >= 0 ? plain(c[cTitle]) : "";
      const dynamic = /[:{[]/.test(route);
      const steps: Record<string, unknown>[] = [{ goto: dynamic ? `TODO: replace the parameter in ${route}` : route }];
      steps.push(UNKNOWN.test(title) ? { "expect-visible": "TODO: selector proving the screen has loaded" } : { "expect-text": "body", text: title });
      steps.push({ "TODO-step": "add click/fill/expect per the acceptance flow in the SPEC" });
      steps.push({ screenshot: id });
      flows.push({ id, desc: `TODO: describe the flow ${name} (${route})`, route,
        criteria: fr.length ? fr.map((f) => `${f}: TODO excerpt the acceptance criterion from the SPEC`) : ["TODO: FR code + acceptance criterion excerpted from the SPEC"], steps });
    }
  }
  if (!flows.length) throw new ConfigError("FEATURE_MAP: no table found with a 'Path'/'path'/'route' column whose values start with /");
  return { baseUrl: "http://localhost:3000", env: ["APP_CHECK_USER", "APP_CHECK_PASSWORD"],
    login: [{ goto: "TODO: /login" }, { fill: "TODO: email field selector", env: "APP_CHECK_USER" },
      { fill: "TODO: password field selector", env: "APP_CHECK_PASSWORD" }, { click: "TODO: login button selector" }],
    flows };
}

// ---------- mask sensitive data ----------

/** Mask email, phone number, token, sensitive key=value pairs, and known secret values (taken from env). */
export function maskSensitive(text: string, secrets: string[] = []): string {
  let s = String(text ?? "");
  for (const v of [...secrets].filter((x) => x && x.length >= 3).sort((a, b) => b.length - a.length)) s = s.split(v).join("***");
  s = s.replace(/\beyJ[\w-]{5,}\.[\w-]{5,}\.[\w-]*/g, "[token]");
  s = s.replace(/\b(Bearer|Basic|Token)\s+[\w\-.~+/=]{8,}/gi, "$1 [token]");
  s = s.replace(/\b((?:access_|refresh_|id_|csrf_?)?token|api[_-]?key|apikey|pass(?:word|wd)?|pwd|secret|session(?:id)?|sid|cookie|set-cookie|authorization|auth|otp)(["']?\s*[:=]\s*["']?)([^\s&"',;}]+)/gi, "$1$2***");
  s = s.replace(/([A-Za-z0-9])[A-Za-z0-9._%+-]*@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)*\.[A-Za-z]{2,}/g, "$1***@***");
  s = s.replace(/\b(?=[A-Za-z0-9_-]*\d)(?=[A-Za-z0-9_-]*[A-Za-z])[A-Za-z0-9_-]{32,}\b/g, "[token]");
  s = s.replace(/(?<![\w.:/-])\+?\d[\d ().-]{7,}\d(?![\w-])/g, (m) => {
    const d = m.replace(/\D/g, "");
    return d.length >= 9 && d.length <= 15 ? `***${d.slice(-2)}` : m;
  });
  return s;
}

// ---------- route and API observations ----------

export type ObservationExpect = { route?: string; api?: string[] };
type ObservedPath = string | null;
export type Observation = { routes: ObservedPath[]; shots: ObservedPath[]; api: string[]; truncated: boolean };

const idLike = /^(?:[0-9]+|[0-9a-f]{12,}|[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12})$/i;
const parameter = /^:.+/;
const pathAuthority = /^\/\/(\[[^/\[\]]+\]|[^/:\[\]]+)(?::[0-9]+)?\//;

export function isLoopbackHost(host: string): boolean {
  return host === "localhost" || host === "[::1]" || (host.startsWith("127.") && isIPv4(host));
}

const pathSegments = (path: string) => path.replace(/\/$/, "").split("/");
const decodeSegment = (segment: string) => {
  try { return decodeURIComponent(segment); } catch { return segment; }
};

function pathPatternProblem(path: unknown): string | undefined {
  if (typeof path !== "string" || !path.startsWith("/") || /[\s?*]/.test(path)) {
    return "expected a path pattern starting with /";
  }
  if (path.startsWith("//") && !isLoopbackHost(pathAuthority.exec(path)?.[1] ?? "")) {
    return "expected a loopback host in //host[:port]/path";
  }
  if (pathSegments(path).some((segment) => !parameter.test(segment) && idLike.test(decodeSegment(segment)))) {
    return "use :param for id-like segments";
  }
}

export function matchPath(pattern: string, path: ObservedPath): boolean {
  if (path === null || !pattern.startsWith("/") || !path.startsWith("/") || /[\s?*]/.test(pattern)) return false;
  const expected = pathSegments(pattern);
  const actual = pathSegments(path);
  return expected.length === actual.length &&
    expected.every((segment, i) => parameter.test(segment) ? Boolean(actual[i]) : segment === actual[i]);
}

export function parseApiExpect(value: unknown) {
  const match = typeof value === "string" && /^(GET|POST|PUT|PATCH|DELETE) (\/\S*)(?: ([1-5][0-9]{2}))?$/.exec(value);
  if (!match || match[0] !== value) return undefined;
  return { method: match[1], path: match[2], status: match[3] === undefined ? undefined : Number(match[3]) };
}

function safeObservation(value: string, secrets: string[]): boolean {
  return suspiciousLines("  " + JSON.stringify(value) + ",", secrets).length === 0 &&
    !secrets.some((secret) => secret && decodeSegment(value).includes(secret));
}

function hashRouteShape(hash: string): boolean {
  return hash.startsWith("#/") && !/\s/.test(hash.slice(1)) && !/[?&=]/.test(decodeSegment(hash));
}

export function observedPath(value: string, base: URL, secrets: string[], kind: "page" | "api" = "page"): ObservedPath {
  let url: URL;
  try { url = new URL(value); } catch { return null; }
  if (!/^https?:$/.test(url.protocol) || !isLoopbackHost(url.hostname)) return null;
  const sameOrigin = url.origin === base.origin;
  if (sameOrigin && url.pathname.startsWith("//")) return null;
  const scrub = (path: string) => path.split("/").map((segment) => {
    const decoded = decodeSegment(segment);
    return idLike.test(decoded) || decoded.length > 64 || maskSensitive(decoded, secrets) !== decoded ||
      secrets.some((secret) => secret && decoded.includes(secret)) ? ":id" : segment;
  }).join("/");
  const hash = kind === "page" && hashRouteShape(url.hash) ? "#" + scrub(url.hash.slice(1)) : "";
  const path = (sameOrigin ? "" : "//" + url.host) + scrub(url.pathname) + hash;
  return path.length <= 300 && safeObservation(path, secrets) ? path : null;
}

export function createObservation(base: URL, secrets: string[], generated: Set<string>) {
  const data: Observation = { routes: [], shots: [], api: [], truncated: false };
  const currentSecrets = () => [...secrets, ...generated];
  const path = (url: string, kind?: "page" | "api") => observedPath(url, base, currentSecrets(), kind);
  const add = <T>(entries: T[], value: T, max: number) => {
    if (entries.includes(value)) return;
    if (entries.length < max) entries.push(value);
    else data.truncated = true;
  };
  return {
    data,
    route(url: string) {
      add(data.routes, path(url), 100);
    },
    shot(url: string) {
      return path(url);
    },
    response(response: any) {
      if (response.fromServiceWorker()) return;
      const request = response.request();
      const method = request.method();
      const type = request.resourceType();
      if (!method || /[^!#$%&'*+.^_`|~0-9A-Za-z-]/.test(method) || (type !== "fetch" && type !== "xhr" && !(type === "document" && method !== "GET"))) return;
      const observed = path(response.url(), "api");
      const status = response.status();
      if (observed !== null && Number.isInteger(status) && status >= 100 && status <= 599) {
        const entry = `${method} ${observed} ${status}`;
        if (safeObservation(entry, currentSecrets())) add(data.api, entry, 300);
      }
    },
  };
}

export function observationProblem(expect: ObservationExpect, observed: Observation): string | undefined {
  const truncated = observed.truncated ? "; observation truncated" : "";
  if (expect.route && !observed.shots.some((path) => matchPath(expect.route!, path))) {
    return `expected route not captured: ${expect.route} (captured: ${observed.shots.slice(0, 5).join(", ")}${truncated})`;
  }
  const missing = expect.api?.find((entry) => {
    const { method, path, status } = parseApiExpect(entry)!;
    return !observed.api.some((call) => {
      const [actualMethod, actualPath, code] = call.split(" ");
      return method === actualMethod && matchPath(path, actualPath) &&
        (status === undefined ? Number(code) >= 200 && Number(code) <= 399 : Number(code) === status);
    });
  });
  if (missing) return `expected API call not observed: ${missing}${truncated}`;
}

// ---------- report ----------

export const REPORT_SCHEMA = 2;
export const DIRTY_TREE_WARNING = "the tree is dirty: this report is NOT evidence for the head";

function realpathForOutput(path: string): string {
  try {
    return realpathSync(path);
  } catch (error) {
    const parent = dirname(path);
    if ((error as NodeJS.ErrnoException).code !== "ENOENT" || parent === path) throw error;
    return join(realpathForOutput(parent), basename(path));
  }
}

export function isTreeCleanForOutput(porcelainZ: string, root: string, outDir: string): boolean {
  const out = relative(realpathSync(root), realpathForOutput(outDir));
  const inside = out && !isAbsolute(out) && out !== ".." && !out.startsWith(".." + sep);
  return isTreeClean(porcelainZ, inside ? [out.split(sep).join("/")] : []);
}

/** Porcelain v1 -z uses repo-relative paths, including both paths of a rename or copy. */
export function isTreeClean(porcelainZ: string, ignore: string[]): boolean {
  const dirs = [".app-check", ...ignore].map((dir) => dir.replace(/\/+$/, "")).filter(Boolean);
  const ignored = (p: string) => dirs.some((dir) => p.startsWith(dir + "/"));
  const entries = porcelainZ.split("\0");
  for (let i = 0; i < entries.length - 1; i++) {
    const entry = entries[i];
    if (!ignored(entry.slice(3))) return false;
    if (/[RC]/.test(entry.slice(0, 2)) && !ignored(entries[++i] ?? "")) return false;
  }
  return entries.at(-1) === "";
}

export type TotpSecret = { key: Buffer; digits: number; period: number; algorithm: string };

export function parseTotpSecret(value: string, variable = "TOTP_SECRET"): TotpSecret {
  let digits = 6, period = 30, algorithm = "sha1";
  try {
    if (value.startsWith("otpauth:")) {
      const url = new URL(value);
      if (url.hostname !== "totp") throw new Error();
      const params = url.searchParams;
      value = params.get("secret") ?? "";
      digits = Number(params.get("digits") ?? 6);
      period = Number(params.get("period") ?? 30);
      algorithm = (params.get("algorithm") ?? "sha1").toLowerCase();
    }
    const normalized = value.replace(/[\s=-]/g, "").toUpperCase();
    if (!/^[A-Z2-7]+$/.test(normalized) || ![6, 8].includes(digits) ||
        !Number.isSafeInteger(period) || period <= 0 || !["sha1", "sha256", "sha512"].includes(algorithm)) throw new Error();
    const bytes: number[] = [];
    let bits = 0, acc = 0;
    for (const c of normalized) {
      acc = (acc << 5) | "ABCDEFGHIJKLMNOPQRSTUVWXYZ234567".indexOf(c);
      bits += 5;
      if (bits >= 8) { bits -= 8; bytes.push((acc >>> bits) & 255); }
    }
    if (!bytes.length || bits >= 5 || (acc & ((1 << bits) - 1))) throw new Error();
    return { key: Buffer.from(bytes), digits, period, algorithm };
  } catch {
    throw new ConfigError(`Invalid TOTP secret in ${variable}`);
  }
}

export function totpCode(secret: TotpSecret, timeMs: number, opts: Partial<Omit<TotpSecret, "key">> = {}): string {
  const { key, digits, period, algorithm } = { ...secret, ...opts };
  const counter = Buffer.alloc(8);
  counter.writeBigUInt64BE(BigInt(Math.floor(timeMs / (period * 1000))));
  const mac = createHmac(algorithm, key).update(counter).digest();
  return String((mac.readUInt32BE(mac[mac.length - 1] & 15) & 0x7fffffff) % 10 ** digits).padStart(digits, "0");
}

export function createTotpSource(now = Date.now, sleep = (ms: number, signal?: AbortSignal) => delay(ms, undefined, { signal })) {
  const last = new Map<string, { window: number; code: string }>();
  return async (secret: TotpSecret, signal?: AbortSignal) => {
    const key = `${secret.key.toString("hex")}:${secret.period}:${secret.algorithm}:${secret.digits}`;
    const period = secret.period * 1000;
    while (true) {
      signal?.throwIfAborted();
      const time = now(), window = Math.floor(time / period), previous = last.get(key);
      const code = totpCode(secret, time);
      const end = (Math.max(window, previous?.window ?? window) + 1) * period;
      if ((!previous || window > previous.window && code !== previous.code) && (period <= 3000 || end - time >= 3000)) {
        last.set(key, { window, code });
        return code;
      }
      const wait = end - time;
      console.error(`waiting ${Math.ceil(wait / 1000)}s for a fresh TOTP window`);
      await sleep(Math.min(wait, 2 ** 31 - 1), signal);
    }
  };
}

export type RunnerPhase = { name: string; status: "ok" | "failed" | "timeout" | "skipped"; durationS: number; limitS: number | null };
export type RunnerMetadata = {
  repo: string; pr: number; base: { ref: string; sha: string }; runner: { id: string; kit: string };
  config: { build: string | null; start: string; base_url: string; flows_dir: string; stack_env: string[] };
  flowFiles: { path: string; sha256: string; blob: string; source: "base" | "approved" }[];
  phases: RunnerPhase[];
  nonce?: string; evidence?: { path: string; blob: string }[];
};

export function reportHashes(r: Report): string[] {
  return [r.sha, r.base?.sha, r.runner?.kit, r.nonce,
    ...(Array.isArray(r.evidence) ? r.evidence.map((e) => e?.blob) : []), ...(Array.isArray(r.flowFiles) ? r.flowFiles : []).flatMap((f) => [f?.sha256, f?.blob])]
    .filter((v): v is string => typeof v === "string" && /^[0-9a-f]{32,64}$/.test(v));
}

export type FlowResult = {
  id: string; desc: string; criteria: string[]; status: "passed" | "failed" | "skipped"; route?: string;
  failedStep?: number; failedStepName?: string; error?: string; durationMs: number;
  screenshots: string[]; observed?: Observation; expect?: ObservationExpect; file?: string; video?: string; trace?: string;
};
export type Report = Partial<RunnerMetadata> & { tool: "app-check"; mode: string; baseUrl: string; startedAt: string; durationS: number; sha?: string;
  schemaVersion?: number; treeClean?: boolean;
  totals: { passed: number; failed: number; skipped: number }; flows: FlowResult[] };

export function buildReport(meta: Omit<Report, "tool" | "totals" | "flows">, flows: FlowResult[], secrets: string[] = []): Report {
  const m = (x?: string) => (x === undefined ? undefined : maskSensitive(x, secrets));
  const masked = flows.map((f) => ({ ...f, desc: m(f.desc)!, criteria: f.criteria.map((c) => m(c)!), error: m(f.error), failedStepName: m(f.failedStepName) }));
  const n = (st: string) => masked.filter((f) => f.status === st).length;
  return { tool: "app-check", schemaVersion: REPORT_SCHEMA, ...meta, baseUrl: m(meta.baseUrl)!, totals: { passed: n("passed"), failed: n("failed"), skipped: n("skipped") }, flows: masked };
}

const cell = (s: string) => s.replace(/\|/g, "\\|").replace(/\r?\n/g, " ");
const ICON: Record<string, string> = { passed: "PASS", failed: "**FAIL**", skipped: "skipped" };

export const SIGNATURE_FILE = "report.json.sig";
export const SIGNATURE_HEADER = "-----BEGIN SSH SIGNATURE-----";

function signedLine(r: Report): string[] {
  return r.nonce && r.runner && r.base
    ? [`Runner: ${r.runner.id} · Nonce: ${r.nonce} · Base: ${r.base.sha.slice(0, 12)} · signed`, ""]
    : [];
}

export function installNonceOverlay(label: string) {
  if (window.top !== window) return;
  const id = "__app_check_nonce";
  const overlay = document.createElement("div");
  overlay.id = id;
  overlay.style.cssText = "position:fixed;right:0;bottom:0;z-index:2147483647;pointer-events:none";
  const text = document.createElement("span");
  text.style.cssText = "display:block;padding:2px 4px;font:11px/12px monospace;color:white;background:black;white-space:pre";
  text.textContent = label;
  overlay.attachShadow({ mode: "closed" }).append(text);
  const attach = () => {
    if (!overlay.isConnected) document.documentElement?.append(overlay);
  };
  attach();
  document.addEventListener("DOMContentLoaded", attach);
  setInterval(attach, 500);
}

/** report.md — evidence paths relative to the report directory. Input is already masked by buildReport. */
export function renderMarkdown(r: Report): string {
  const t = r.totals;
  const verdict = t.failed ? `**FAIL ${t.failed}/${r.flows.length} flows**` : `**PASS ${t.passed}/${r.flows.length} flows**`;
  const out = [`# App check — ${verdict}`, "",
    `- Mode: ${r.mode} · Target: ${r.baseUrl}${r.sha ? ` · Commit: ${r.sha.slice(0, 12)}` : ""}`,
    `- Started: ${r.startedAt} · Duration: ${r.durationS}s · Passed ${t.passed} · Failed ${t.failed} · Skipped ${t.skipped}`, "",
    ...signedLine(r),
    ...(!r.nonce && r.runner ? [`Runner: ${r.runner.id} · Base: ${r.base?.ref} (${r.base?.sha.slice(0, 12)})`, ""] : []),
    ...(r.treeClean === false ? ["> " + DIRTY_TREE_WARNING, ""] : []),
    "| Flow | Acceptance criterion (SPEC) | Result | Evidence |", "| --- | --- | --- | --- |"];
  for (const f of r.flows) {
    const ev = [...f.screenshots.map((p) => `[screenshot](${p})`), f.video ? `[video](${f.video})` : "", f.trace ? `trace: \`${f.trace}\`` : ""].filter(Boolean).join(" ");
    const res = ICON[f.status] + (f.status === "failed" ? ` at step ${f.failedStep}${f.failedStepName ? ` (${f.failedStepName})` : ""}` : f.status === "skipped" ? `: ${f.error ?? ""}` : "");
    out.push(`| \`${f.id}\` ${cell(f.desc)} | ${cell(f.criteria.join("; "))} | ${cell(res)} | ${ev || "—"} |`);
  }
  const failed = r.flows.filter((f) => f.status === "failed");
  if (failed.length) {
    out.push("", "## Errors");
    for (const f of failed) out.push("", `### ${f.id} — step ${f.failedStep}`, "", "```", (f.error ?? "").slice(0, 1500), "```");
  }
  out.push("", "> The trace (`trace.zip`) may contain cookies/login sessions — view it locally only with `npx playwright show-trace`, do not attach it to a PR.");
  return out.join("\n") + "\n";
}

// ---------- publish evidence (orphan branch in a private repo) ----------

export const EVIDENCE_MAX_BYTES = 20 * 1024 * 1024;
const EVIDENCE_EXT = /\.(png|webm|md)$/i;

/** owner/repo from a GitHub remote URL (https, ssh, git@); not GitHub → null. */
export function parseGithubRemote(url: string): string | null {
  const m = /^(?:https?:\/\/(?:[^@/]+@)?github\.com\/|ssh:\/\/git@github\.com\/|git@github\.com:)([\w.-]+)\/([\w.-]+?)(?:\.git)?\/?$/.exec(url.trim());
  return m ? `${m[1]}/${m[2]}` : null;
}

/** Safe path segment for the directory name on the evidence branch. */
export const safeSegment = (s: string) => s.replace(/[^\w.-]+/g, "-").replace(/^[-.]+|-+$/g, "").slice(0, 80) || "run";

export function blobUrl(slug: string, branch: string, path: string): string {
  const enc = (p: string) => p.split("/").map(encodeURIComponent).join("/");
  return `https://github.com/${slug}/blob/${enc(branch)}/${enc(path)}?raw=1`;
}

/** Evidence allowed to be published: report.md + screenshots + video. NEVER trace. */
export function evidenceFiles(r: Report): string[] {
  const out = ["report.md"];
  for (const f of r.flows) out.push(...f.screenshots, ...(f.video ? [f.video] : []));
  return [...new Set(out)];
}

export function publishFiles(r: Report): string[] {
  return [...new Set([...evidenceFiles(r), "report.json"])];
}

/** Check each file before pushing: inside the report directory, correct type, no trace/zip, no more than 20 MB. */
export function checkEvidence(entries: { path: string; size: number | null }[], maxBytes = EVIDENCE_MAX_BYTES): string[] {
  const errs: string[] = [];
  for (const { path: p, size } of entries) {
    if (p.startsWith("/") || p.split(/[\\/]/).includes("..")) errs.push(`${p}: path escapes the report directory`);
    else if (/trace|\.zip$/i.test(p)) errs.push(`${p}: trace/zip is never pushed (may contain cookies)`);
    else if (p !== "report.json" && p !== SIGNATURE_FILE && !EVIDENCE_EXT.test(p)) errs.push(`${p}: only .png/.webm/report.md may be published`);
    else if (size === null) errs.push(`${p}: file not found`);
    else if (p === SIGNATURE_FILE && size > 4096) errs.push(`${p}: signature exceeds 4 KB`);
    else if (size > maxBytes) errs.push(`${p}: ${(size / 1048576).toFixed(1)} MB > ${maxBytes / 1048576} MB`);
  }
  return errs;
}

/** Line numbers (starting at 1) that still contain suspected secrets, including strings already decoded within JSON. */
export function suspiciousLines(text: string, secrets: string[] = [], ignore: string[] = []): number[] {
  const ignored = [...ignore].filter(Boolean).sort((a, b) => b.length - a.length);
  const suspicious = (value: string): boolean => {
    if (secrets.some((secret) => secret && value.includes(secret))) return true;
    for (const p of ignored) value = value.split(p).join("");
    return maskSensitive(value) !== value;
  };
  let json = false;
  try { JSON.parse(text); json = true; } catch { /* plain text */ }
  const out: number[] = [];
  text.split(/\r?\n/).forEach((ln, i) => {
    // Valid JSON has no string spanning multiple source lines. Scan every literal
    // to keep line numbers, including keys and values at any depth or under duplicate keys.
    const raw = json ? ln.replace(/("(?:[^"\\]|\\.)*")|\bnull\b/g, (token, literal) => literal ?? " ".repeat(token.length)) : ln;
    if (suspicious(raw) || (json && [...ln.matchAll(/"(?:[^"\\]|\\.)*"/g)]
      .some(([literal]) => suspicious(JSON.parse(literal))))) out.push(i + 1);
  });
  return out;
}

/** PR comment content: flow table — result — screenshot/video links on the evidence branch. */
export function renderPrComment(r: Report, link: (p: string) => string, where: { branch: string; dir: string }): string {
  const t = r.totals;
  const verdict = t.failed ? `FAIL ${t.failed}/${r.flows.length} flows` : `PASS ${t.passed}/${r.flows.length} flows`;
  const out = [`### App check — **${verdict}**`, "",
    `Mode: ${r.mode}${r.sha ? ` · Commit: ${r.sha.slice(0, 12)}` : ""} · Passed ${t.passed} · Failed ${t.failed} · Skipped ${t.skipped} · [report.md](${link("report.md")})`, "",
    ...signedLine(r),
    ...(!r.nonce && r.runner ? [`Runner: ${r.runner.id} · Base: ${r.base?.ref} (${r.base?.sha.slice(0, 12)})`, ""] : []),
    ...(r.treeClean === false ? ["> " + DIRTY_TREE_WARNING, ""] : []),
    "| Flow | Acceptance criterion (SPEC) | Result | Evidence |", "| --- | --- | --- | --- |"];
  for (const f of r.flows) {
    const ev = [...f.screenshots.map((p, i) => `[screenshot ${i + 1}](${link(p)})`), f.video ? `[video](${link(f.video)})` : ""].filter(Boolean).join(" ");
    const res = ICON[f.status] + (f.status === "failed" ? ` at step ${f.failedStep}${f.failedStepName ? ` (${f.failedStepName})` : ""}` : f.status === "skipped" ? `: ${f.error ?? ""}` : "");
    out.push(`| \`${f.id}\` ${cell(f.desc)} | ${cell(f.criteria.join("; "))} | ${cell(res)} | ${ev || "—"} |`);
  }
  out.push("", `<sub>Evidence on branch \`${where.branch}\` (private repo), directory \`${where.dir}/\`. Trace is not pushed — view it locally.</sub>`);
  return out.join("\n") + "\n";
}

const approvalKey = (repo: string, path: string, sha256: string) => JSON.stringify([repo.toLowerCase(), path, sha256]);
export const APPROVAL_LIMIT = 1024 * 1024;

export function parseApprovedFlows(bytes: Uint8Array): Set<string> {
  if (bytes.length > APPROVAL_LIMIT) throw new ConfigError("Approved flows ledger exceeds 1 MiB");
  const approvals = new Set<string>();
  const decoder = new TextDecoder("utf-8", { fatal: true, ignoreBOM: true });
  for (const [index, raw] of Buffer.from(bytes).toString("latin1").split("\n").entries()) {
    try {
      const line = decoder.decode(Buffer.from(raw, "latin1")).trim();
      if (!line || line.startsWith("#")) continue;
      const { repo, path, sha256, ticket } = JSON.parse(line);
      const matches = (value: unknown, pattern: RegExp) => typeof value === "string" && pattern.exec(value)?.[0] === value;
      if (!matches(repo, /^[\w.-]+\/[\w.-]+$/) || !matches(sha256, /^[a-f0-9]{64}$/) ||
          !matches(ticket, /^[A-Za-z0-9][A-Za-z0-9._:-]{0,63}$/) || !configString(path) ||
          path.split("/").some((part: string) => ["", ".", ".."].includes(part))) throw new Error();
      const key = approvalKey(repo, path, sha256);
      if (approvals.has(key)) throw new Error();
      approvals.add(key);
    } catch {
      throw new ConfigError(`Invalid approved flows ledger at line ${index + 1}`);
    }
  }
  return approvals;
}

export function selectFlowFiles<T extends Omit<RunnerMetadata["flowFiles"][number], "source">>(base: T[], head: T[], approvals: Set<string>, repo: string) {
  const selected = new Map<string, T & { source: RunnerMetadata["flowFiles"][number]["source"] }>(
    base.map((file) => [file.path, { ...file, source: "base" }]));
  const notes: { path: string; message: string }[] = [];
  for (const file of head) {
    const previous = selected.get(file.path);
    if (previous?.blob === file.blob) continue;
    const approved = approvals.has(approvalKey(repo, file.path, file.sha256));
    if (approved) selected.set(file.path, { ...file, source: "approved" });
    notes.push({ path: file.path, message: approved ? "approved at head" :
      previous ? "not approved; base version applies" : "not approved; ignored" });
  }
  return { files: [...selected.values()], notes };
}
