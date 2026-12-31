import { spawn, execFileSync } from "node:child_process";
import { createHash } from "node:crypto";
import { chmodSync, closeSync, constants, cpSync, createReadStream, fstatSync, lstatSync, mkdirSync, mkdtempSync, openSync, readFileSync, readdirSync, readSync, realpathSync, renameSync, rmSync, statSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { basename, dirname, isAbsolute, join, relative, resolve, sep } from "node:path";
import { setTimeout as delay } from "node:timers/promises";
import { APPROVAL_LIMIT, parseApprovedFlows, selectFlowFiles as selectEffectiveFlows, ConfigError, SIGNATURE_FILE, SIGNATURE_HEADER, buildReport, evidenceFiles, maskSensitive, parseGithubRemote, parseTotpOffset, parseYaml, reservedStackName, renderMarkdown, safeSegment, validateAppCheckConfig } from "./lib.ts";
import type { Flow, FlowFile, FlowResult, Report, RunnerMetadata, RunnerPhase, TotpSecret } from "./lib.ts";

type FlowSet = { files: FlowFile[]; flows: { flow: Flow; ff: FlowFile }[]; env: string[] };
type Secrets = { secrets: Record<string, string>; totp: Map<string, TotpSecret> };
type RunnerHooks = {
  loadFlowSet: (file?: string, dir?: string) => FlowSet;
  prepareSecrets: (set: FlowSet, runner: boolean, supplied?: Map<string, string>, pending?: Set<string>) => Secrets;
  loadPlaywright: (work: string) => Promise<any>;
  executeFlows: (set: FlowSet, base: URL, out: string, opts: Secrets & {
    pw: any; totpOffsetMs?: number; maskValues?: string[]; signal: AbortSignal; paths: Map<string, string>; only?: string; overlay?: string;
  }) => Promise<{ results: FlowResult[]; startedAt: string; generated: Set<string> }>;
  publish: (out: string, secrets: string[], warnDirty: boolean, over: { slug: string; pr: string; runId: string; gitPrefix?: string[] }) => string | undefined;
};

const values = new Set(["repo", "slug", "pr", "head", "base", "evidence-branch", "run-id", "out", "only",
  "clone-timeout", "build-timeout", "ready-timeout", "flows-timeout", "runner-id", "work-root", "nonce", "sign-key", "stack-exec", "stack-kill", "approved-flows"]);
const flags = new Set(["publish", "post", "allow-public", "dry-run", "keep-work"]);
const baseOnly = new Set(["flows", "flows-dir", "mode", "base-url", "smoke"]);
const limits = { clone: 600, build: 1800, start: 120, flows: 1800, kill: 5 };

function parseArgs(argv: string[]) {
  const args = new Map<string, string>();
  for (let i = 1; i < argv.length; i++) {
    const arg = argv[i], name = arg.slice(2);
    if (!arg.startsWith("--")) throw new ConfigError("Expected a runner option");
    if (baseOnly.has(name)) throw new ConfigError(`${arg} is governed by the base revision in runner mode`);
    if (!values.has(name) && !flags.has(name)) throw new ConfigError(`Unknown runner option: ${arg}`);
    if (args.has(name)) throw new ConfigError(`Duplicate runner option: ${arg}`);
    const value = flags.has(name) ? "true" : argv[++i];
    if (!value || (!flags.has(name) && value.startsWith("--"))) throw new ConfigError(`Missing value for ${arg}`);
    if (name.endsWith("-timeout") && (!/^\d+$/.test(value) || !Number.isSafeInteger(Number(value)) || Number(value) <= 0)) {
      throw new ConfigError(`${arg} must be a positive integer`);
    }
    args.set(name, value);
  }
  for (const k of ["repo", "pr", "head", "base"]) if (!args.has(k)) throw new ConfigError(`Missing --${k}`);
  if (!args.has("out") && !args.has("publish")) throw new ConfigError("Runner requires --out or --publish");
  if (!/^\d+$/.test(args.get("pr")!) || !Number.isSafeInteger(Number(args.get("pr"))) || Number(args.get("pr")) < 1) {
    throw new ConfigError("--pr must be a positive integer");
  }
  if (!/^[0-9a-f]{40}$/i.test(args.get("head")!)) throw new ConfigError("--head must be a 40-digit Git SHA");
  if (args.has("nonce") !== args.has("sign-key")) {
    throw new ConfigError("--nonce and --sign-key must be supplied together (available from PR D)");
  }
  const nonce = args.get("nonce");
  if (nonce !== undefined && (nonce.length !== 32 || /[^0-9a-f]/.test(nonce))) {
    throw new ConfigError("--nonce must be 32 lowercase hexadecimal characters");
  }
  return args;
}

function stackPrefix(args: Map<string, string>, name: string) {
  const value = args.get(name);
  if (value === undefined) return;
  if (!value.trim() || /[;|&$`<>"'\\]/.test(value)) {
    throw new ConfigError(`--${name} requires a whitespace-separated prefix without shell characters or quotes`);
  }
  return value.trim().split(/\s+/);
}

function restrictEvidenceModes(dir: string) {
  chmodSync(dir, 0o700);
  for (const entry of readdirSync(dir, { withFileTypes: true })) {
    const path = join(dir, entry.name);
    if (entry.isDirectory()) restrictEvidenceModes(path);
    else if (entry.isFile()) chmodSync(path, 0o600);
    else throw new ConfigError("Unexpected file type in runner evidence");
  }
}

function verifyStackDirectory(path: string, requireSetgid: boolean, expectedGid: number) {
  const { mode, gid } = statSync(path);
  const actual = (mode & 0o7777).toString(8);
  if ((mode & 0o070) !== 0o070) {
    throw new ConfigError(`Stack directory permissions require group rwx: ${path} (mode 0o${actual})`);
  }
  if (requireSetgid && !(mode & 0o2000)) {
    throw new ConfigError(`Stack directory permissions require setgid: ${path} (mode 0o${actual})`);
  }
  if (!requireSetgid && gid !== expectedGid) {
    throw new ConfigError(`Stack directory group mismatch: ${path} (mode 0o${actual}, gid ${gid}, expected gid ${expectedGid})`);
  }
}

function checkedOutHead(cwd: string, head: string) {
  // Read the shared HEAD as data. Its Git configuration is writable by the stack.
  try {
    const fd = openSync(join(cwd, ".git", "HEAD"), constants.O_RDONLY | constants.O_NOFOLLOW | constants.O_NONBLOCK);
    try {
      const bytes = Buffer.alloc(42);
      return fstatSync(fd).isFile() && readSync(fd, bytes) === 41 && bytes.subarray(0, 41).toString() === head + "\n";
    } finally { closeSync(fd); }
  } catch { return false; }
}

const RUN_ENV_LIMIT = 4096;

function readRunEnv(cwd: string, file: string, expected: Set<string>, offsetName?: string) {
  let contents: string;
  try {
    const parts = file.split("/");
    const path = join(cwd, file);
    const parents = parts.map((_, i) => join(cwd, ...parts.slice(0, i)));
    const identity = (p: string, directory: boolean) => {
      const stat = lstatSync(p, { bigint: true });
      if (directory ? !stat.isDirectory() : !stat.isFile()) throw new Error();
      return `${stat.dev}:${stat.ino}`;
    };
    const before = parents.map((p) => identity(p, true));
    const real = join(realpathSync(cwd), file);
    const fd = openSync(path, constants.O_RDONLY | constants.O_NOFOLLOW | constants.O_NONBLOCK);
    try {
      const stat = fstatSync(fd, { bigint: true });
      if (!stat.isFile() || stat.nlink !== 1n || stat.size > RUN_ENV_LIMIT) throw new Error();
      const verifyPath = () => {
        if (realpathSync(path) !== real || identity(path, false) !== `${stat.dev}:${stat.ino}` ||
            parents.some((p, i) => identity(p, true) !== before[i])) throw new Error();
      };
      // Node has no openat for pinning each parent directory during traversal.
      verifyPath();
      const bytes = Buffer.alloc(RUN_ENV_LIMIT + 1);
      let size = 0, count: number;
      while (size < bytes.length && (count = readSync(fd, bytes, size, bytes.length - size, null))) size += count;
      if (size > RUN_ENV_LIMIT || fstatSync(fd, { bigint: true }).nlink !== 1n) throw new Error();
      verifyPath();
      contents = new TextDecoder("utf-8", { fatal: true, ignoreBOM: true }).decode(bytes.subarray(0, size));
    } finally { closeSync(fd); }
  } catch {
    throw new ConfigError("run_env_file must be a readable, regular UTF-8 file of at most 4096 bytes, with no symlinks or hard links");
  }
  const supplied = new Map<string, string>();
  for (const line of contents.replace(/\n$/, "").split("\n")) {
    if (/\p{Cc}/u.test(line)) throw new ConfigError("Control character in run_env_file");
    const eq = line.indexOf("=");
    const name = line.slice(0, eq);
    if (eq < 1 || !expected.has(name)) throw new ConfigError("Unexpected assignment in run_env_file");
    if (supplied.has(name)) throw new ConfigError(`Duplicate variable in run_env_file: ${name}`);
    const value = line.slice(eq + 1);
    if (name !== offsetName && [...value].length < 8) throw new ConfigError(`Value too short in run_env_file: ${name}`);
    supplied.set(name, value);
  }
  for (const name of expected) {
    if (!supplied.has(name)) throw new ConfigError(`Missing variable in run_env_file: ${name}`);
  }
  return supplied;
}

function regularArtifact(out: string, artifact: string) {
  const parts = artifact.split("/");
  if (parts.some((part) => !part || part === "." || part === "..")) throw new Error();
  let path = out;
  for (const part of parts) {
    if (!lstatSync(path).isDirectory()) throw new Error();
    path = join(path, part);
  }
  if (!lstatSync(path).isFile()) throw new Error();
  return path;
}

function copyRunEvidence(out: string, dst: string, allowed: Set<string>, isolated: boolean) {
  let omitted = 0;
  const walk = (dir: string, prefix: string) => {
    const entries = readdirSync(dir);
    if (prefix && !entries.length) omitted++;
    for (const name of entries) {
      const path = join(dir, name), rel = prefix + name;
      const stat = lstatSync(path, { throwIfNoEntry: false });
      if (stat?.isDirectory()) walk(path, rel + "/");
      else if (stat?.isFile() && allowed.has(rel)) {
        const target = join(dst, rel);
        mkdirSync(dirname(target), { recursive: true });
        cpSync(regularArtifact(out, rel), target);
      } else omitted++;
    }
  };
  if (!lstatSync(out).isDirectory()) throw new ConfigError("Runner evidence directory is not a real directory");
  walk(out, "");
  if (isolated) restrictEvidenceModes(dst);
  if (omitted) console.error(`[runner] --out omitted ${omitted} unapproved entries`);
}

function makeWorkRemovable(dir: string) {
  const stat = lstatSync(dir, { throwIfNoEntry: false });
  if (!stat?.isDirectory()) return;
  try { chmodSync(dir, (stat.mode & 0o7777) | 0o700); } catch { /* try accessible children */ }
  for (const entry of readdirSync(dir)) {
    try { makeWorkRemovable(join(dir, entry)); } catch { /* continue with siblings */ }
  }
}

async function containsRunSecret(path: string, secrets: Buffer[]) {
  const overlap = Math.max(...secrets.map((secret) => secret.length)) - 1;
  let tail = Buffer.alloc(0);
  const fd = openSync(path, constants.O_RDONLY | constants.O_NOFOLLOW | constants.O_NONBLOCK);
  try {
    if (!fstatSync(fd).isFile()) throw new Error();
    for await (const chunk of createReadStream(path, { fd, autoClose: false })) {
      const bytes = Buffer.concat([tail, chunk]);
      if (secrets.some((secret) => bytes.includes(secret))) return true;
      tail = Buffer.from(bytes.subarray(Math.max(0, bytes.length - overlap)));
    }
    return false;
  } finally { closeSync(fd); }
}

function readApprovalLedger(path: string, original: string) {
  const bytes = Buffer.alloc(APPROVAL_LIMIT + 1);
  let size = 0;
  try {
    const file = realpathSync(path);
    const rel = relative(realpathSync(original), file);
    if (!isAbsolute(rel) && rel !== ".." && !rel.startsWith(".." + sep)) throw new Error();
    const fd = openSync(file, constants.O_RDONLY | constants.O_NONBLOCK);
    try {
      if (!fstatSync(fd).isFile()) throw new Error();
      let count: number;
      while (size < bytes.length && (count = readSync(fd, bytes, size, bytes.length - size, null))) size += count;
    } finally { closeSync(fd); }
  } catch {
    throw new ConfigError("--approved-flows requires a readable file outside the working directory");
  }
  return parseApprovedFlows(bytes.subarray(0, size));
}

function signingKey(path: string, original: string, work: string): string {
  try {
    const key = realpathSync(path);
    const stat = statSync(key);
    if (!stat.isFile() || (stat.mode & 0o077)) throw new Error();
    for (const dir of [realpathSync(original), work]) {
      const rel = relative(dir, key);
      if (!isAbsolute(rel) && rel !== ".." && !rel.startsWith(".." + sep)) throw new Error();
    }
    return key;
  } catch {
    throw new ConfigError("--sign-key requires a private file outside the working directories");
  }
}

function signReport(key: string, out: string) {
  const input = readFileSync(join(out, "report.json"));
  const options = { input, stdio: "pipe" as const, timeout: 30_000, killSignal: "SIGKILL" as const,
    env: { ...process.env, SSH_ASKPASS_REQUIRE: "never", LC_ALL: "C" } };
  const binary = process.env.APP_CHECK_SSH_KEYGEN || "ssh-keygen";
  try {
    const signature = execFileSync(binary, ["-Y", "sign", "-f", key, "-n", "app-check"], options);
    if (signature.length > 4096 || !signature.toString("utf8").startsWith(SIGNATURE_HEADER)) throw new Error();
    const path = join(out, SIGNATURE_FILE);
    writeFileSync(path, signature);
    const checked = execFileSync(binary, ["-Y", "check-novalidate", "-n", "app-check", "-s", path], options);
    if (!/^Good "app-check" signature with ED25519 key SHA256:/.test(checked.toString())) throw new Error();
  } catch {
    throw new ConfigError("Could not sign and verify report.json with an ED25519 key");
  }
}

function selectFlowFiles(listing: string, directory: string, skip?: (path: string) => void) {
  return listing.split("\0").flatMap((row) => {
    const [, mode, type, blob, path] = /^(\d+) (\w+) ([0-9a-f]{40})\t(.+\.yaml)$/s.exec(row) ?? [];
    if (!path || (skip ? path.slice(0, path.lastIndexOf("/")) !== directory : path.slice(directory.length + 1).includes("/"))) return [];
    if (mode === "100644" || mode === "100755") return type === "blob" ? [{ blob, path }] : [];
    skip?.(path);
    return [];
  });
}

class PhaseTimeout extends Error {}

function stopGroup(pid: number, signal: NodeJS.Signals | 0) {
  try { process.kill(-pid, signal); return true; } catch { return false; }
}

async function probe(base: URL, signal?: AbortSignal) {
  try {
    const timeout = AbortSignal.timeout(1000);
    const r = await fetch(base, { redirect: "manual", signal: signal ? AbortSignal.any([signal, timeout]) : timeout });
    await r.body?.cancel();
    return { ready: r.status < 500 };
  } catch { return null; }
}

export async function runner(argv: string[], hooks: RunnerHooks) {
  const started = Date.now();
  const seconds = (since: number) => Math.round((Date.now() - since) / 100) / 10;
  const original = process.cwd();
  let work: string | undefined, keep = false, isolated = false, runEnvFile = false;
  const interrupted = new AbortController();
  const wrappers = new Set<ReturnType<typeof launch>["child"]>();
  let wrapperInvoked = false;
  let cleanupStack: (() => Promise<void>) | undefined;
  let startLogDetail: (() => string) | undefined;
  let phase: string | null = "args", limit: number | null = null, reason = "", timedOut = false;
  let repo: string | null = null, pr: number | null = null, head: string | null = null, evidence: string | null = null;
  let totals: Report["totals"] | null = null, secrets: string[] = [];
  const groups = new Set<number>();
  const phases: RunnerPhase[] = [];
  const redact = (msg: string) => maskSensitive(msg, secrets);
  process.on("exit", (code) => {
    for (const pid of groups) stopGroup(pid, "SIGKILL");
    let cleanupFailed = false;
    if (work && !keep) {
      const remove = () => rmSync(work!, { recursive: true, force: true });
      if (runEnvFile) {
        try { process.chdir(original); } catch { /* work is absolute */ }
        const remains = () => {
          try { return lstatSync(work!, { throwIfNoEntry: false }) !== undefined; }
          catch { return true; }
        };
        let retry = false;
        try { remove(); } catch { retry = true; }
        if (retry || remains()) {
          try { makeWorkRemovable(work); } catch { /* still retry removal */ }
          try { remove(); } catch { /* check whether work remains */ }
          cleanupFailed = remains();
        }
      } else {
        try { process.chdir(original); remove(); } catch { /* best effort on exit */ }
      }
    }
    let exit_code = code || (timedOut ? 3 : 0);
    if (cleanupFailed) {
      try { writeFileSync(2, `[runner] Work cleanup failed: ${work}\n`); } catch { /* stderr unavailable */ }
      reason = reason ? `Work cleanup failed. ${reason}` : "Work cleanup failed";
      if (exit_code === 0 || exit_code === 1) exit_code = 2;
    }
    if (runEnvFile) process.exitCode = exit_code;
    const result = exit_code === 3 ? "timeout" : exit_code === 2 ? "error" : exit_code === 1 ? "failed" : "passed";
    const writeResult = () => writeFileSync(1, "RUNNER_RESULT " + JSON.stringify({ result, phase, exit_code, repo, pr, head,
        limit_s: limit, elapsed_s: seconds(started), totals, evidence, reason: redact(reason).replace(/[\r\n]+/g, " ").slice(0, 1000),
        ...(cleanupFailed ? { cleanup: "failed" } : {}) }) + "\n");
    if (!runEnvFile) {
      writeResult();
      return;
    }
    try {
      writeResult();
    } catch { /* stdout unavailable */ }
  });
  for (const signal of ["SIGINT", "SIGTERM"] as const) {
    process.on(signal, () => {
      const error = new ConfigError(`Interrupted by ${signal}`);
      if (isolated) interrupted.abort(error);
      else { reason = error.message; process.exit(2); }
    });
  }

  const exitAfterOutput = async (code: number) => {
    await Promise.all([process.stdout, process.stderr].map((stream) =>
      new Promise<void>((resolve) => { stream.write("", () => resolve()); })));
    process.exit(code);
  };

  const stop = async (pid?: number) => {
    if (!pid || !groups.has(pid)) return;
    if (stopGroup(pid, "SIGTERM")) {
      const end = Date.now() + 5000;
      while (Date.now() < end && stopGroup(pid, 0)) await delay(50);
      stopGroup(pid, "SIGKILL");
    }
    groups.delete(pid);
  };

  const stage = async <T>(name: string, cap: number | null, run: (signal: AbortSignal) => Promise<T>, skip = false) => {
    phase = name;
    limit = cap;
    const begin = Date.now();
    const controller = new AbortController();
    const signal = isolated ? AbortSignal.any([controller.signal, interrupted.signal]) : controller.signal;
    const expiry = new PhaseTimeout(`TIMEOUT phase=${name} limit=${cap}s`);
    const schedule = () => {
      const remaining = begin + cap! * 1000 - Date.now();
      if (remaining <= 0) controller.abort(expiry);
      else timer = setTimeout(schedule, Math.min(remaining, 2 ** 31 - 1));
    };
    let timer: ReturnType<typeof setTimeout> | undefined;
    if (cap !== null) schedule();
    let status: RunnerPhase["status"] = skip ? "skipped" : "ok";
    console.error(`[runner] phase=${name} start limit=${cap === null ? "none" : cap + "s"}`);
    try {
      interrupted.signal.throwIfAborted();
      const data = await run(signal);
      interrupted.signal.throwIfAborted();
      if (controller.signal.aborted) {
        if (name !== "flows") throw expiry;
        status = "timeout";
        timedOut = true;
        reason = expiry.message;
        console.error(reason);
      }
      return data;
    } catch (e) {
      status = controller.signal.aborted ? "timeout" : "failed";
      throw controller.signal.aborted ? expiry : e;
    } finally {
      clearTimeout(timer);
      phases.push({ name, status, durationS: seconds(begin), limitS: cap });
      console.error(`[runner] phase=${name} done ${seconds(begin)}s`);
    }
  };

  let stack: ReturnType<typeof launch> | undefined;
  function launch(bin: string, args: string[], cwd: string, env: NodeJS.ProcessEnv, fd?: number, stdin?: number) {
    const child = spawn(bin, args, { cwd, env, shell: false, detached: true, stdio: [stdin ?? "ignore", fd ?? "pipe", fd ?? "pipe"] });
    if (child.pid) groups.add(child.pid);
    const done = new Promise<number | null>((res, rej) => {
      child.once("error", rej);
      child.once("close", (code) => res(code));
    });
    // A stack can fail before the next readiness poll observes its status.
    void done.catch(() => {});
    return { child, done };
  }

  try {
    const { args, url, dst, key, stackExec, stackKill, privateWork, approvals } = await stage("args", null, async () => {
      const args = parseArgs(argv);
      if (args.has("stack-exec") !== args.has("stack-kill")) {
        throw new ConfigError("--stack-exec and --stack-kill must be supplied together");
      }
      const stackExec = stackPrefix(args, "stack-exec"), stackKill = stackPrefix(args, "stack-kill");
      isolated = !!stackExec;
      let url = args.get("repo")!;
      if (/^https?:\/\//i.test(url)) {
        const remote = new URL(url);
        if (remote.username || remote.password) throw new ConfigError("HTTP repository URLs must not contain credentials");
      }
      repo = args.get("slug") ?? parseGithubRemote(url) ?? null;
      if (!repo || !/^[\w.-]+\/[\w.-]+$/.test(repo)) throw new ConfigError("--slug OWNER/REPO is required for non-GitHub repositories");
      pr = Number(args.get("pr"));
      head = args.get("head")!.toLowerCase();
      if (!/^(?:https?|ssh|file):\/\//i.test(url) && !/^[\w.-]+@[\w.-]+:.+$/.test(url)) {
        if (/^[\w+-]+::/.test(url)) throw new ConfigError("Unsupported repository URL");
        url = resolve(url);
      }
      const approvals = args.has("approved-flows") ? readApprovalLedger(args.get("approved-flows")!, original) : undefined;
      const root = resolve(args.get("work-root") ?? tmpdir());
      const dst = args.has("out") ? resolve(args.get("out")!) : undefined;
      mkdirSync(root, { recursive: true });
      work = mkdtempSync(join(realpathSync(root), "app-check-runner-"));
      keep = args.has("keep-work");
      const privateWork = isolated ? join(work, "private") : work;
      if (isolated) {
        process.umask(0o077);
        mkdirSync(privateWork, { mode: 0o700 });
      }
      mkdirSync(join(work, "repo"));
      for (const d of ["flows", "logs", "out"]) mkdirSync(join(privateWork, d));
      if (keep) console.error(`[runner] work=${work}`);
      const key = args.has("sign-key") ? signingKey(args.get("sign-key")!, original, work) : undefined;
      return { args, url, dst, key, stackExec, stackKill, privateWork, approvals };
    });
    const nonce = args.get("nonce");
    const runnerId = args.get("runner-id") ?? "app-check-runner";
    if (nonce && (!/^[A-Za-z0-9][A-Za-z0-9._@-]{0,63}$/.test(runnerId) || /[\s]/.test(runnerId))) throw new ConfigError("Invalid signed runner ID");
    const cwd = join(work!, "repo"), out = join(privateWork, "out"), flowDir = join(privateWork, "flows");
    const gitPrefix = isolated ? ["-c", "core.fsmonitor=false", "-c", "core.hooksPath=/dev/null"] : [];
    let trustedRepo: string | undefined;
    const git = (argv: string[]) => execFileSync("git", [
      ...gitPrefix, ...(trustedRepo && argv[0] === "status"
        ? ["--git-dir=" + join(trustedRepo, ".git"), "--work-tree=" + cwd] : []), ...argv,
    ], {
      cwd: trustedRepo ?? cwd, stdio: ["ignore", "pipe", "pipe"], maxBuffer: 1 << 26,
      env: trustedRepo ? { ...process.env, GIT_CONFIG_NOSYSTEM: "1", GIT_CONFIG_GLOBAL: "/dev/null" } : undefined,
    });
    const sha = (ref: string) => git(["rev-parse", ref]).toString().trim();
    const headMatches = () => trustedRepo ? checkedOutHead(cwd, head!) : sha("HEAD") === head;
    const status = () => git(["status", "--porcelain", "--untracked-files=no"]).toString().trimEnd();
    const cap = (k: string, fallback: number) => Number(args.get(k) ?? fallback);
    const baseRef = args.get("base")!;
    await stage("clone", cap("clone-timeout", limits.clone), async (signal) => {
      const cloneGit = async (...args: string[]) => {
        signal.throwIfAborted();
        const { child, done } = launch("git", [...gitPrefix, ...args], cwd, { ...process.env, GIT_TERMINAL_PROMPT: "0" });
        let stdout = "", err = "";
        child.stdout?.on("data", (buf) => { stdout = (stdout + buf).slice(-4000); });
        child.stderr?.on("data", (buf) => { err = (err + buf).slice(-4000); });
        const abort = () => { if (child.pid) stopGroup(child.pid, "SIGKILL"); };
        signal.addEventListener("abort", abort, { once: true });
        try {
          if (await done !== 0) throw new ConfigError(`Git ${args[0]} failed: ${err.trim()}`);
          return stdout.trim();
        } finally {
          signal.removeEventListener("abort", abort);
          await stop(child.pid);
        }
      };
      await cloneGit("init", "--quiet");
      await cloneGit("check-ref-format", `refs/heads/${baseRef}`);
      await cloneGit("remote", "add", "origin", url);
      await cloneGit("fetch", "--no-tags", "--depth=1", "--", url, `+refs/pull/${pr}/head:refs/app-check/head`);
      await cloneGit("fetch", "--no-tags", "--depth=1", "--", url, `+refs/heads/${baseRef}:refs/app-check/base`);
      const actual = await cloneGit("rev-parse", "refs/app-check/head");
      if (actual !== head) throw new ConfigError(`PR head is ${actual}, expected ${head}`);
      await cloneGit("checkout", "--quiet", "--detach", head!);
    });

    const { set, base, baseSha, config, flowFiles, paths, prepared, pw, env, pending, tracked, shellOffset } = await stage("config", null, async () => {
      const baseSha = sha("refs/app-check/base");
      const config = validateAppCheckConfig(parseYaml(git(["show", `${baseSha}:.app-check.yml`]).toString()));
      runEnvFile = !!config.run_env_file;
      if (!config.start || !config.base_url) throw new ConfigError("Base configuration requires start and base_url");
      const base = new URL(config.base_url);
      if (!["localhost", "127.0.0.1", "[::1]"].includes(base.hostname) || base.username || base.password) {
        throw new ConfigError("base_url must use localhost without credentials");
      }
      const flowFiles: RunnerMetadata["flowFiles"] = [];
      const list = (ref: string, skip?: (path: string) => void) => selectFlowFiles(
        git(["--literal-pathspecs", "ls-tree", "-z", ref, "--", `${config.flows_dir}/`]).toString(), config.flows_dir, skip);
      type Candidate = { path: string; blob: string; sha256: string; bytes?: Buffer };
      let files: (Candidate & { source: "base" | "approved" })[];
      const fromBase = ({ path, blob }: { path: string; blob: string }) => ({ path, blob, sha256: "", source: "base" as const });
      if (approvals === undefined) {
        files = list(baseSha).map(fromBase);
      } else {
        config.flows_dir = config.flows_dir.replace(/\/+/g, "/").replace(/\/$/, "");
        const skip = (revision: string) => (path: string) =>
          console.error(redact(`[runner] flow file ${path}: ignored non-regular entry in ${revision}`));
        const baseFiles = list(baseSha, skip("BASE")).map(fromBase);
        const baseBlobs = new Map(baseFiles.map(({ path, blob }) => [path, blob]));
        const changed = list(head!, skip("HEAD")).filter(({ path, blob }) => baseBlobs.get(path) !== blob)
          .map(({ path, blob }) => {
            const bytes = git(["show", `${head}:${path}`]);
            return { path, blob, bytes, sha256: createHash("sha256").update(bytes).digest("hex") };
          });
        const selected = selectEffectiveFlows<Candidate>(baseFiles, changed, approvals, repo!);
        for (const { path, message } of selected.notes) console.error(redact(`[runner] flow file ${path}: ${message}`));
        files = selected.files;
      }
      for (const { blob, path, source, bytes: headBytes, sha256 } of files) {
        const bytes = headBytes ?? git(["show", `${baseSha}:${path}`]);
        writeFileSync(join(flowDir, basename(path)), bytes);
        flowFiles.push({ path, blob, sha256: sha256 || createHash("sha256").update(bytes).digest("hex"), source });
      }
      if (!flowFiles.length) throw new ConfigError("No *.yaml flow files in the base directory");
      let set: FlowSet;
      try { set = hooks.loadFlowSet(undefined, flowDir); } catch (error) {
        if (flowFiles.some(({ source }) => source === "approved")) {
          throw new ConfigError("Invalid or duplicate flows in the effective flow files");
        }
        throw error;
      }
      const sortedFiles = [...flowFiles].sort((a, b) => a.path < b.path ? -1 : a.path > b.path ? 1 : 0);
      const paths = new Map(set.flows.map(({ flow, ff }) => [flow.id,
        sortedFiles[set.files.indexOf(ff)].path]));
      const offsetName = config.totp_offset_env;
      const runNames = new Set([...(config.run_env ?? []), ...(offsetName ? [offsetName] : [])]);
      const pending = config.run_env_file ? runNames : undefined;
      const shellOffset = offsetName && !pending ? parseTotpOffset(process.env[offsetName], offsetName) : undefined;
      // The checkout is still pristine. Checking the filesystem also catches Git paths
      // reached with a different spelling on case-insensitive or normalization-aware filesystems.
      const file = config.run_env_file;
      const tracked = file !== undefined && (git(["--literal-pathspecs", "ls-tree", "-z", head!, "--", file]).length > 0 ||
        file.split("/").every((_, i, parts) => {
          const stat = lstatSync(join(cwd, ...parts.slice(0, i + 1)), { throwIfNoEntry: false });
          return i === parts.length - 1 ? stat !== undefined : stat?.isDirectory();
        }));
      secrets = set.env.filter((name) => name !== offsetName).map((name) => process.env[name] ?? "").filter(Boolean);
      const prepared = hooks.prepareSecrets(set, true, undefined, pending);
      const extra = config.stack_env ?? [];
      const forbiddenName = (name: string) => set.env.includes(name) || runNames.has(name) || reservedStackName(name, isolated);
      const forbidden = extra.filter(forbiddenName);
      if (forbidden.length) throw new ConfigError(`Forbidden stack_env variables: ${forbidden.join(", ")}`);
      const entries = Object.entries(process.env);
      const sensitive = new Set<string>();
      if (isolated) {
        const values = entries.filter(([name]) => forbiddenName(name)).map(([, value]) => value);
        for (const value of [...values, nonce, key, args.get("sign-key")]) {
          if (value && value.length >= 16) sensitive.add(value);
        }
        const aliases = extra.filter((name) => sensitive.has(process.env[name] ?? ""));
        if (aliases.length) throw new ConfigError(`Forbidden values in stack_env variables: ${aliases.join(", ")}`);
      }
      const env = Object.fromEntries(entries.filter(([name, value]) => !forbiddenName(name) &&
        !sensitive.has(value ?? "") && (/^(PATH|HOME|USER|LOGNAME|SHELL|LANG|LC_.*|TMPDIR|TZ)$/.test(name) || extra.includes(name))));
      if (!set.env.includes("CI") && !runNames.has("CI")) env.CI = "1";
      const pw = await hooks.loadPlaywright(work);
      if (await probe(base)) throw new ConfigError("base_url already responds (stale stack?)");
      return { set, base, baseSha, config, flowFiles, paths, prepared, pw, env, pending, tracked, shellOffset };
    });

    const log = (name: string) => join(privateWork, "logs", name + ".log");
    if (stackExec && stackKill) {
      trustedRepo = join(privateWork, "publish");
      mkdirSync(trustedRepo);
      cpSync(join(cwd, ".git"), join(trustedRepo, ".git"), { recursive: true, verbatimSymlinks: true });
      const requireSetgid = process.platform !== "darwin" && process.platform !== "freebsd";
      const { gid } = statSync(dirname(work!));
      execFileSync("chmod", ["-R", "g+rwX", cwd]);
      if (requireSetgid) execFileSync("find", [cwd, "-type", "d", "-exec", "chmod", "g+s", "{}", "+"]);
      // Group write must not let the stack rename runner-owned entries in the parent.
      chmodSync(work!, 0o1770 | (requireSetgid ? 0o2000 : 0));
      const parent = statSync(work!);
      if (!(parent.mode & 0o1000)) {
        throw new ConfigError(`Stack directory permissions require sticky bit: ${work} (mode 0o${(parent.mode & 0o7777).toString(8)})`);
      }
      verifyStackDirectory(work!, requireSetgid, gid);
      verifyStackDirectory(cwd, requireSetgid, gid);
      for (const entry of readdirSync(cwd, { recursive: true, withFileTypes: true })) {
        if (entry.isDirectory()) verifyStackDirectory(join(entry.parentPath, entry.name), requireSetgid, gid);
      }

      const [bin, ...prefix] = stackKill;
      let cleanup: Promise<void> | undefined;
      cleanupStack = () => cleanup ??= (async () => {
        let child: ReturnType<typeof launch>["child"] | undefined;
        let timer: ReturnType<typeof setTimeout> | undefined;
        try {
          const proc = launchLogged("kill", bin, [...prefix, cwd], work!);
          child = proc.child;
          const timeout = new Promise<never>((_, reject) => {
            timer = setTimeout(() => reject(new ConfigError(`Stack cleanup timed out after ${limits.kill} seconds`)), limits.kill * 1000);
          });
          const code = await Promise.race([proc.done, timeout]);
          if (code !== 0) throw new ConfigError(`Stack cleanup exited with status ${code}`);
        } catch (e) {
          const error = new ConfigError(`--stack-kill failed: ${(e as Error).message}`);
          console.error(redact(error.message));
          throw error;
        } finally {
          clearTimeout(timer);
          for (const proc of [...wrappers, child]) {
            if (proc?.pid) {
              stopGroup(proc.pid, "SIGKILL");
              groups.delete(proc.pid);
              proc.unref();
            }
          }
          wrappers.clear();
        }
      })();
    }

    function launchLogged(name: string, bin: string, argv: string[], dir: string, stdin?: number) {
      const fd = openSync(log(name), "w", 0o600);
      try { return launch(bin, argv, dir, env, fd, stdin); }
      finally { closeSync(fd); }
    }

    const start = (name: string, command: string) => {
      if (!stackExec) return launchLogged(name, "sh", ["-c", command], cwd);
      const [bin, ...prefix] = stackExec;
      const input = join(privateWork, name + ".command");
      writeFileSync(input, command, { mode: 0o600 });
      const stdin = openSync(input, "r");
      try {
        const proc = launchLogged(name, bin, [...prefix, name, cwd], cwd, stdin);
        wrapperInvoked = true;
        wrappers.add(proc.child);
        proc.child.once("exit", () => {
          wrappers.delete(proc.child);
          if (proc.child.pid) groups.delete(proc.child.pid);
        });
        return proc;
      } finally { closeSync(stdin); }
    };
    const lastLines = (value: string) => value.trimEnd().split("\n").slice(-20).join("\n");
    const failure = (name: string, msg: string) =>
      new ConfigError(`${msg}\n${redact(lastLines(readFileSync(log(name), "utf8")))}`);
    let loadedRunEnv = false;
    const buildLimit = cap("build-timeout", config.build_timeout_s ?? limits.build);
    await stage("build", buildLimit, async (signal) => {
      if (config.build) {
        const proc = start("build", config.build);
        try {
          const pending = new AbortController();
          const cancelled = AbortSignal.any([signal, pending.signal]);
          const expired = new Promise<never>((_, reject) => {
            cancelled.addEventListener("abort", () => reject(cancelled.reason), { once: true });
          });
          const code = await Promise.race([proc.done, expired]).finally(() => pending.abort());
          if (code !== 0) throw failure("build", `Build exited with status ${code}`);
        } finally {
          if (!stackExec) await stop(proc.child.pid);
        }
      }
      const changed = status();
      if (changed || !headMatches()) throw new ConfigError(`build changed tracked files or HEAD: ${changed.split("\n").slice(0, 5).join(", ")}`);
    }, !config.build);
    await stage("start", cap("ready-timeout", config.ready_timeout_s ?? limits.start), async (signal) => {
      stack = start("start", config.start!);
      if (pending) {
        startLogDetail = () => {
          if (loadedRunEnv) return lastLines(redact(readFileSync(log("start"), "utf8")));
          const next = keep ? `See ${log("start")}.` : "Rerun with --keep-work and inspect the start log.";
          return `Start log tail withheld because run_env_file has not been read. ${next}`;
        };
      }
      const ended = stack.done.then((code) => {
        const msg = `Stack exited before readiness (status ${code})`;
        throw pending ? new ConfigError(msg) : failure("start", msg);
      });
      const probeController = new AbortController();
      // Stop polling on an early exit as well as on timeout.
      await Promise.race([ended, (async () => {
        const readiness = AbortSignal.any([signal, probeController.signal]);
        while (!(await probe(base, readiness))?.ready) await delay(1000, undefined, { signal: readiness });
      })()]).finally(() => probeController.abort());
    });

    let flowSecrets = prepared, totpOffsetMs = shellOffset;
    let runSecrets: string[] = [];
    if (pending) {
      if (tracked) throw new ConfigError("run_env_file is tracked at HEAD");
      const offsetName = config.totp_offset_env;
      const supplied = readRunEnv(cwd, config.run_env_file!, pending, offsetName);
      runSecrets = config.run_env!.map((name) => supplied.get(name)!);
      secrets.push(...runSecrets);
      loadedRunEnv = true;
      if (offsetName) totpOffsetMs = parseTotpOffset(supplied.get(offsetName), offsetName);
      flowSecrets = hooks.prepareSecrets(set, true, supplied);
    }

    let finished;
    const flowLimit = cap("flows-timeout", config.flows_timeout_s ?? limits.flows);
    try {
      finished = await stage("flows", flowLimit, (signal) =>
        hooks.executeFlows(set, base, out, { ...flowSecrets, totpOffsetMs, maskValues: pending || config.totp_offset_env ? secrets : undefined, pw, signal, paths, only: args.get("only"),
          overlay: nonce ? `app-check ${nonce} ${head!.slice(0, 12)}` : undefined }));
    } finally {
      if (!stackExec) await stop(stack.child.pid);
    }
    if (cleanupStack) {
      try { await cleanupStack(); }
      catch (e) {
        interrupted.signal.throwIfAborted();
        if (!timedOut && !finished.results.some((flow) => flow.status === "failed")) throw e;
        if (timedOut) await exitAfterOutput(3);
        process.exitCode = 1;
        return;
      }
      interrupted.signal.throwIfAborted();
    }
    const treeClean = headMatches() && !status();
    let kit = "unknown";
    try { kit = execFileSync("git", [...gitPrefix, "rev-parse", "HEAD"], { cwd: import.meta.dirname, stdio: ["ignore", "pipe", "ignore"] }).toString().trim(); } catch { /* installed kit */ }
    const report = buildReport({ schemaVersion: 3, mode: "runner", sha: head!, treeClean, baseUrl: base.href,
      startedAt: finished.startedAt, durationS: seconds(Date.parse(finished.startedAt)), repo: repo!, pr: pr!,
      base: { sha: baseSha, ref: baseRef }, runner: { id: runnerId, kit }, nonce,
      config: { build: config.build ?? null, start: config.start!, base_url: config.base_url!, flows_dir: config.flows_dir, stack_env: config.stack_env ?? [] },
      flowFiles, phases }, finished.results, [...secrets, ...finished.generated]);
    totals = report.totals;
    const markdown = renderMarkdown(report);
    const json = () => JSON.stringify(report, null, 2) + "\n";
    const checkRunSecrets = () => {
      if (!runSecrets.length) return;
      const encoded = json();
      if (runSecrets.some((secret) => markdown.includes(secret) || encoded.includes(JSON.stringify(secret).slice(1, -1)))) {
        throw new ConfigError("Report contains a runtime secret");
      }
    };
    let allowed: Set<string> | undefined;
    if (pending) {
      const needles = [...runSecrets, ...finished.generated].map((secret) => Buffer.from(secret));
      const artifacts = [...evidenceFiles(report).slice(1), ...report.flows.flatMap((flow) => flow.trace ? [flow.trace] : [])];
      let found = false;
      for (const artifact of new Set(artifacts)) {
        try {
          const path = regularArtifact(out, artifact);
          if (await containsRunSecret(path, needles)) {
            rmSync(path);
            found = true;
          }
        } catch { throw new ConfigError("Could not scan a report artifact as a regular file"); }
      }
      if (found) throw new ConfigError("Artifact contains a runtime secret");
      allowed = new Set([...artifacts, "report.md", "report.json", ...(key ? [SIGNATURE_FILE] : [])]);
    }
    checkRunSecrets();
    writeFileSync(join(out, "report.md"), markdown);
    if (key) {
      await stage("sign", null, async () => {
        report.evidence = evidenceFiles(report).map((path) => ({
          path, blob: git(["hash-object", "--no-filters", "--", join(out, path)]).toString().trim(),
        }));
        checkRunSecrets();
        writeFileSync(join(out, "report.json"), json());
        signReport(signingKey(key, original, work!), out);
      });
    } else {
      console.error("UNSIGNED");
      writeFileSync(join(out, "report.json"), json());
    }

    if (args.has("publish")) {
      const runId = safeSegment(args.get("run-id") ?? new Date().toISOString().replace(/[-:]|\.\d+/g, "") + "-" + head!.slice(0, 7));
      process.chdir(trustedRepo ?? cwd);
      evidence = await stage("publish", null, async () => hooks.publish(out, secrets, false, { slug: repo!, pr: String(pr), runId, gitPrefix }) ?? null);
      process.chdir(original);
    }
    if (isolated) {
      if (!allowed) restrictEvidenceModes(out);
      if (dst) {
        const parent = dirname(dst);
        mkdirSync(parent, { recursive: true });
        const copy = mkdtempSync(join(parent, ".app-check-out-"));
        try {
          if (allowed) copyRunEvidence(out, copy, allowed, true);
          else cpSync(out, copy, { recursive: true });
          renameSync(copy, dst);
        } finally { rmSync(copy, { recursive: true, force: true }); }
      }
    } else if (dst) {
      if (allowed) copyRunEvidence(out, dst, allowed, false);
      else cpSync(out, dst, { recursive: true });
    }
    phase = timedOut ? "flows" : null;
    limit = timedOut ? flowLimit : null;
    process.exitCode = timedOut ? 3 : totals.failed ? 1 : 0;
    if (timedOut) {
      // A timed-out Playwright operation may still hold event-loop handles.
      await exitAfterOutput(3);
    }
  } catch (e) {
    if (wrapperInvoked) await cleanupStack?.().catch(() => {});
    if (!isolated) await stop(stack?.child.pid);
    if (interrupted.signal.aborted) e = interrupted.signal.reason;
    reason = (e as Error).message ?? String(e);
    if (phase === "start" && startLogDetail) reason += "\n" + startLogDetail();
    process.exitCode = e instanceof PhaseTimeout ? 3 : 2;
    console.error(redact(reason));
    if (interrupted.signal.aborted) await exitAfterOutput(2);
  }
}
