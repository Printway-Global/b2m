#!/usr/bin/env node
/**
 * app-check — self-verifies using the real app (Playwright): walks the acceptance flow, takes screenshots, video/trace on failure,
 * outputs report.md + report.json. Exit code: 0 all flows passed · 1 some flow failed · 2 config/environment error.
 * Usage: see README.md in the same directory (`node app-check.ts run --flows flows.yaml`).
 */
import { existsSync, mkdirSync, mkdtempSync, readFileSync, readdirSync, realpathSync, renameSync, rmSync, statSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { createRequire } from "node:module";
import { basename, isAbsolute, join, relative, resolve, sep } from "node:path";
import { execFileSync } from "node:child_process";
import { pathToFileURL } from "node:url";
import { ConfigError, createTotpSource, parseTotpOffset, parseTotpSecret, reportHashes, blobUrl, buildReport, checkEvidence, DIRTY_TREE_WARNING, flowsFromFeatureMap, isTreeCleanForOutput, maskSensitive, parseFlowsText, parseGithubRemote,
  createObservation, matchPath, observationProblem, installNonceOverlay, SIGNATURE_FILE, SIGNATURE_HEADER, parseYaml, publishFiles, renderMarkdown, renderPrComment, safeSegment, suspiciousLines, toYaml, validateAppCheckConfig } from "./lib.ts";
import type { Flow, FlowFile, FlowResult, Report, Step } from "./lib.ts";

const USAGE = `Usage:
  node app-check.ts init  --feature-map docs/FEATURE_MAP.md [--out flows.yaml] [--force]
  node app-check.ts check-config [--file .app-check.yml]
  node app-check.ts check (--flows flows.yaml | --flows-dir DIR)
  node app-check.ts run   (--flows flows.yaml | --flows-dir DIR) [--mode solo|sandbox] [--base-url URL] [--out DIR]
                          [--only id1,id2] [--smoke] [--totp-offset-ms <integer>] [--pr <number>] [--headed] [--publish ...publish flags]
  node app-check.ts publish --report <report directory> [--pr <number>] [--evidence-branch app-check-evidence]
                          [--run-id ID] [--remote origin] [--repo owner/repo] [--flows flows.yaml | --flows-dir DIR]
                          [--dry-run] [--post] [--allow-public]
  node app-check.ts runner --repo URL --pr N --head SHA --base BRANCH [--out DIR] [--publish]`;

const argv = process.argv.slice(2);
const cmd = argv[0];
const opt = (n: string) => { const i = argv.indexOf(`--${n}`); return i > 0 ? argv[i + 1] : undefined; };
const flag = (n: string) => argv.includes(`--${n}`);

if (process.platform === "win32") {
  console.error("app-check does not run on Windows yet: nothing was checked. Run it on macOS, Linux or WSL (install.md, section WSL).");
  process.exit(2);
}

function fail(msg: string): never { if (cmd === "runner") throw new ConfigError(msg); console.error(`app-check: ${msg}`); process.exit(2); }

function checkConfig() {
  const file = opt("file") ?? ".app-check.yml";
  let config;
  try {
    config = validateAppCheckConfig(parseYaml(readFileSync(file, "utf8")));
  } catch (e) {
    const detail = e instanceof ConfigError ? e.message : "file: could not be read";
    fail(`${file} is malformed:\n- ${detail.split("\n").join("\n- ")}`);
  }
  console.log(`OK ${file}: enforce=${config.enforce} · ui_paths ${config.ui_paths.length} · exclude ${config.exclude.length}`);
}

function loadFlowSet(file = opt("flows"), dir = opt("flows-dir")) {
  if (file && dir || cmd !== "runner" && flag("flows") && flag("flows-dir")) fail("--flows and --flows-dir are mutually exclusive");
  if (!file && !dir) fail("missing --flows <file.yaml|json> or --flows-dir <dir>\n" + USAGE);
  if (file && !existsSync(file)) fail(`flow file not found: ${file}`);
  let paths = file ? [file] : [];
  if (dir) {
    if (!existsSync(dir) || !statSync(dir).isDirectory()) fail(`flows directory not found: ${dir}`);
    const names = readdirSync(dir, { withFileTypes: true }).filter((entry) => entry.isFile()).map((entry) => entry.name).sort();
    const ignored = names.filter((name) => /\.(yml|json)$/i.test(name));
    if (ignored.length) console.error(`app-check: ignoring files other than *.yaml: ${ignored.join(", ")}`);
    paths = names.filter((name) => name.endsWith(".yaml")).map((name) => join(dir, name));
    if (!paths.length) fail(`no *.yaml files in ${dir}`);
  }

  const files: FlowFile[] = [];
  const flows: { flow: Flow; ff: FlowFile }[] = [];
  const seen = new Map<string, string>();
  const errors: string[] = [];
  for (const path of paths) {
    let ff: FlowFile;
    try { ff = parseFlowsText(readFileSync(path, "utf8"), path); } catch (e) {
      if (!dir) throw e;
      errors.push(`${path}: ${e instanceof ConfigError ? e.message : "could not read file"}`);
      continue;
    }
    files.push(ff);
    for (const flow of ff.flows) {
      const earlier = seen.get(flow.id);
      if (earlier) errors.push(`id '${flow.id}' duplicate: ${earlier}, ${path}`);
      else seen.set(flow.id, path);
      flows.push({ flow, ff });
    }
  }
  if (errors.length) fail(errors.join("\n"));
  return { files, flows, env: [...new Set(files.flatMap((ff) => ff.env))] };
}

function isLocal(u: URL) { return u.protocol === "file:" || ["localhost", "127.0.0.1", "[::1]", "0.0.0.0"].includes(u.hostname); }

function pickBaseUrl(ff: FlowFile, mode: string): URL {
  const raw = mode === "solo" ? opt("base-url") ?? ff.baseUrl ?? "http://localhost:3000"
    : opt("base-url") ?? process.env.APP_CHECK_BASE_URL ?? ff.sandboxUrl;
  if (!raw) fail("sandbox mode needs --base-url, APP_CHECK_BASE_URL, or 'sandboxUrl' in flows");
  let u: URL;
  try { u = new URL(raw.endsWith("/") || raw.startsWith("file:") ? raw : raw + "/"); } catch { fail(`invalid base URL: ${raw}`); }
  if (mode === "solo" && !isLocal(u)) fail(`solo mode only runs localhost/file:// — target ${u.host} → use --mode sandbox`);
  if (mode === "sandbox" && !/^https?:$/.test(u.protocol)) fail("sandbox mode needs an http(s) URL");
  // Block sending passwords to an unknown target: when allowHosts is set, a non-local target must be in it.
  if (ff.allowHosts.length && !isLocal(u) && !ff.allowHosts.includes(u.hostname)) fail(`target ${u.hostname} is not in allowHosts — stopping before sending login credentials`);
  return u;
}

async function loadPlaywright(work?: string): Promise<any> {
  const req = createRequire(work ? import.meta.url : join(process.cwd(), "noop.js"));
  if (work) {
    try {
      const path = process.env.APP_CHECK_PLAYWRIGHT;
      if (!path || !isAbsolute(path)) throw new Error();
      const inside = (p: string) => p === work || p.startsWith(work + sep);
      if (inside(resolve(path)) || inside(realpathSync(path))) throw new Error();
      const entry = realpathSync(req.resolve(path));
      if (inside(entry)) throw new Error();
      const m = await import(pathToFileURL(entry).href);
      const pw = m.chromium ? m : m.default;
      if (typeof pw?.chromium?.launch === "function") return pw;
    } catch { /* Use a fixed message without module diagnostics. */ }
    throw new ConfigError("APP_CHECK_PLAYWRIGHT must point to a working absolute installation outside the work directory");
  }
  const cands: string[] = [];
  const names = [process.env.APP_CHECK_PLAYWRIGHT ? resolve(process.env.APP_CHECK_PLAYWRIGHT) : "", "playwright", "@playwright/test", "playwright-core"];
  for (const n of names.filter(Boolean)) { try { cands.push(req.resolve(n)); } catch { /* try next */ } }
  for (const p of cands) {
    try { const m = await import(pathToFileURL(p).href); const pw = m.chromium ? m : m.default; if (pw?.chromium) return pw; } catch { /* try next */ }
  }
  fail("Playwright not found. In the target repo: `npm i -D playwright` (or @playwright/test), or set APP_CHECK_PLAYWRIGHT=<node_modules/playwright directory>; then `npx playwright install chromium`");
}

function readHead(): string | undefined {
  try {
    const sha = runGit(["rev-parse", "HEAD"]);
    return /^[0-9a-f]{40}$/.test(sha) ? sha : undefined;
  } catch { return undefined; }
}

function gitState(outDir: string) {
  const sha = readHead();
  if (!sha) return { sha, treeClean: false };
  try {
    const root = runGit(["rev-parse", "--show-toplevel"]);
    const status = runGit(["status", "--porcelain=v1", "-z", "--untracked-files=all"]);
    return { sha, treeClean: isTreeCleanForOutput(status, root, outDir) };
  } catch { return { sha, treeClean: false }; }
}

const stepLabel = (s: Step) => s.name ?? `${s.action} ${s.arg}`;

async function runStep(page: any, s: Step, base: URL, timeout: number, fillValue: string | undefined, shoot: (n: string) => Promise<void>) {
  const loc = () => page.locator(s.arg).first();
  switch (s.action) {
    case "goto": await page.goto(new URL(s.arg, base).href, { timeout, waitUntil: "load" }); break;
    case "click": await loc().click({ timeout }); break;
    case "fill":
      if (s.env || s.totp) await loc().evaluate((el: any) => { el.style.webkitTextSecurity = "disc"; }, undefined, { timeout });
      await loc().fill(fillValue ?? s.value ?? "", { timeout });
      break;
    case "expect-visible": await loc().waitFor({ state: "visible", timeout }); break;
    case "expect-text": await page.locator(s.arg, { hasText: s.text }).first().waitFor({ state: "visible", timeout }); break;
    case "expect-url": {
      const re = /^\/(.+)\/([a-z]*)$/.exec(s.arg);
      const test = re ? (u: URL) => new RegExp(re[1], re[2]).test(u.href) : (u: URL) => u.href.includes(s.arg);
      await page.waitForURL(test, { timeout });
      break;
    }
    case "screenshot": await shoot(s.arg); break;
  }
  if (s.shot && s.action !== "screenshot") await shoot(s.name ?? s.action);
}

let videoOk = true;
const flowsLimit = "flows time limit reached";
type FlowSet = ReturnType<typeof loadFlowSet>;
type FlowOptions = {
  secrets: Record<string, string>; totp: ReturnType<typeof prepareSecrets>["totp"]; generated: Set<string>;
  pw?: any; only?: string; smoke?: boolean; headed?: boolean; signal?: AbortSignal;
  paths?: Map<string, string>; overlay?: string; totpOffsetMs?: number; maskValues?: string[];
};

async function within<T>(operation: Promise<T>, signal?: AbortSignal): Promise<T> {
  if (!signal) return operation;
  let abort: () => void;
  try {
    return await Promise.race([operation, new Promise<never>((_, reject) => {
      abort = () => reject(signal.reason);
      if (signal.aborted) abort();
      else signal.addEventListener("abort", abort, { once: true });
    })]);
  } finally { signal.removeEventListener("abort", abort!); }
}

async function runFlow(browser: any, ff: FlowFile, flow: Flow, base: URL, outDir: string, opts: FlowOptions, nextCode: ReturnType<typeof createTotpSource>, observation: ReturnType<typeof createObservation>): Promise<FlowResult> {
  const { secrets, signal } = opts;
  const t0 = Date.now();
  const res: FlowResult = { id: flow.id, route: flow.route, desc: flow.desc, criteria: flow.criteria, status: "passed", durationMs: 0, screenshots: [], expect: flow.expect };
  if (flow.skip) return { ...res, status: "skipped", error: flow.skip };
  res.observed = observation.data;
  let recording = true;
  const dir = join(outDir, flow.id);
  const vidTmp = join(dir, ".video");
  mkdirSync(dir, { recursive: true });
  const viewport = { width: 1280, height: 720 };
  signal?.throwIfAborted();
  const newContext = async (video: boolean) => {
    const context = await browser.newContext(video ? { recordVideo: { dir: vidTmp, size: viewport }, viewport } : { viewport });
    context.on("response", (response: any) => { if (recording) observation.response(response); });
    if (opts.overlay) await context.addInitScript(installNonceOverlay, opts.overlay);
    return context;
  };
  let ctx = await newContext(videoOk);
  let page: any;
  try { page = await ctx.newPage(); } catch (e) {
    if (!/ffmpeg/i.test(String(e))) throw e;
    videoOk = false; // ffmpeg missing → keep going without video, warn once
    console.error("app-check: ffmpeg missing — could not record video (run `npx playwright install ffmpeg`)");
    await ctx.close(); ctx = await newContext(false); page = await ctx.newPage();
  }
  page.on("framenavigated", (frame: any) => {
    if (recording && frame === page.mainFrame()) observation.route(frame.url());
  });
  const steps = [...(flow.login ? ff.login : []), ...flow.steps];
  // Trace records fill arguments + input values in the DOM snapshot → only enabled AFTER the step following the last secret-fill step
  // (usually clicking login), and clears any fields still holding secret values beforehand. The "real run" test checks the trace contains no password.
  const lastSecret = steps.reduce((k, s, i) => (s.env || s.totp ? i + 1 : k), -1);
  const filledSecrets = new Set<string>();
  let tracing = false;
  const startTrace = async () => {
    if (tracing) return;
    if (filledSecrets.size) {
      try { await page.evaluate((v: string[]) => document.querySelectorAll("input,textarea").forEach((el: any) => { if (v.includes(el.value)) el.value = ""; }), [...filledSecrets]); }
      catch { if (steps.some((s) => s.totp)) return; }
    }
    await ctx.tracing.start({ screenshots: true, snapshots: true });
    tracing = true;
  };
  const maskSel = [...ff.mask, ...steps.filter((s) => s.env || s.totp).map((s) => s.arg)]; // fields filled from env are always masked in screenshots
  let n = 0;
  const overlayMissing = async () => opts.overlay &&
    !await within(page.evaluate(() => !!document.getElementById("__app_check_nonce")), signal);
  const shoot = async (name: string) => {
    let file: string | undefined;
    for (const timeout of [5000, undefined]) {
      try {
        signal?.throwIfAborted();
        if (!recording) return;
        if (await overlayMissing()) break;
        signal?.throwIfAborted();
        if (!recording) return;
        file ??= join(dir, `${String(++n).padStart(2, "0")}-${name.replace(/[^\w.-]+/g, "-").slice(0, 60)}.png`);
        const options = { path: file, mask: maskSel.map((m) => page.locator(m)), animations: "disabled" };
        const shot = observation.shot(page.url());
        await page.screenshot(timeout === undefined ? options : { ...options, timeout });
        if (recording) {
          res.screenshots.push(relative(outDir, file));
          observation.data.shots.push(shot);
        }
        return;
      } catch (e) {
        signal?.throwIfAborted();
        if (timeout === undefined || !recording) throw e;
      }
    }
    throw new Error("nonce overlay missing");
  };
  try {
    signal?.throwIfAborted();
    if (lastSecret < 0) await startTrace();
    for (let i = 0; i < steps.length; i++) {
      const s = steps[i];
      try {
        signal?.throwIfAborted();
        let value = s.env ? secrets[s.env] : undefined;
        if (s.totp) {
          value = await nextCode(opts.totp.get(s.totp)!, signal);
          opts.generated.add(value);
        }
        await within(runStep(page, s, base, s.timeout ?? ff.timeout, value, shoot), signal);
        if (value) filledSecrets.add(value);
      } catch (e) {
        res.status = "failed"; res.failedStep = i + 1; res.failedStepName = stepLabel(s);
        res.error = String((e as Error)?.message ?? e).replace(/\x1b\[[0-9;]*m/g, "").split("\n").slice(0, 12).join("\n");
        if (signal?.aborted) break;
        try { await shoot("ERROR"); } catch { /* page already closed */ }
        break;
      }
      if (i === lastSecret && !signal?.aborted) await startTrace();
    }
    const checkEnd = async () => {
      if (res.status === "passed" && !flow.steps.some((s) => s.action === "screenshot")) await shoot("final");
      if (await overlayMissing()) throw new Error("nonce overlay missing");
    };
    if (!signal?.aborted && res.status === "passed") {
      if (opts.overlay) {
        try { await checkEnd(); }
        catch (e) {
          res.status = "failed"; res.failedStep = steps.length;
          res.error = String((e as Error).message ?? e);
        }
      } else await checkEnd();
    }
    if (!signal?.aborted && res.status === "passed" && flow.expect) {
      const problem = observationProblem(flow.expect, observation.data);
      if (problem) { res.status = "failed"; res.error = problem; }
    }
    if (!signal?.aborted && res.status === "passed" && opts.paths && flow.route && !flow.expect?.route &&
        !observation.data.shots.some((path) => matchPath(flow.route!, path))) {
      const route = maskSensitive(flow.route, [...(opts.maskValues ?? Object.values(secrets)), ...opts.generated]);
      console.error(`note: flow ${opts.maskValues ? maskSensitive(flow.id, opts.maskValues) : flow.id} never captured its route ${route}; the merge gate will not count it`);
    }
  } finally {
    recording = false;
    if (tracing && !signal?.aborted) {
      if (res.status === "failed") { await ctx.tracing.stop({ path: join(dir, "trace.zip") }); res.trace = relative(outDir, join(dir, "trace.zip")); }
      else await ctx.tracing.stop();
    }
    const video = page.video();
    await ctx.close();
    if (res.status === "failed" && video && !signal?.aborted) {
      try { const p = await video.path(); renameSync(p, join(dir, "video.webm")); res.video = relative(outDir, join(dir, "video.webm")); } catch { /* no video */ }
    }
    rmSync(vidTmp, { recursive: true, force: true });
  }
  res.durationMs = Date.now() - t0;
  return res;
}

function prepareSecrets(set: FlowSet, runner = false, supplied?: Map<string, string>, pending?: Set<string>) {
  const value = (name: string) => pending?.has(name) ? undefined : supplied?.get(name) ?? process.env[name];
  const steps = set.files.flatMap((ff) => [...ff.login, ...ff.flows.flatMap((f) => f.steps)]);
  const used = new Set(steps.map((s) => s.env));
  const names = [...new Set(steps.flatMap((s) => s.totp ? [s.totp] : []))];
  const miss = set.env.filter((e) => !pending?.has(e) && !value(e) && (used.has(e) || names.includes(e)));
  if (miss.length) {
    if (runner || miss.some((e) => names.includes(e))) throw new ConfigError(`Missing environment variables: ${miss.join(", ")}`);
    fail(`missing environment variables: ${miss.join(", ")} (only declare names in flows; set values in env)`);
  }
  const seeds = new Set(names.filter((name) => !pending?.has(name)).map(value));
  for (const name of used) {
    if (name && seeds.has(value(name))) throw new ConfigError(`TOTP secret cannot be used as an env fill: ${name}`);
  }
  return {
    secrets: Object.fromEntries(set.env.map((e) => [e, value(e) ?? ""])),
    totp: new Map(names.filter((name) => !pending?.has(name)).map((e) => [e, parseTotpSecret(value(e)!, e)])),
  };
}

async function executeFlows(set: FlowSet, base: URL, outDir: string, opts: Omit<FlowOptions, "generated">) {
  const only = opts.only?.split(",").map((x) => x.trim());
  const flows = set.flows.filter(({ flow }) => (!only || only.includes(flow.id)) && (!opts.smoke || flow.smoke));
  const unknown = only?.filter((id) => !set.flows.some(({ flow }) => flow.id === id)) ?? [];
  if (unknown.length || !flows.length) {
    if (opts.paths) throw new ConfigError(unknown.length ? `Unknown --only flow IDs: ${unknown.join(", ")}` : "No flows selected");
    fail(unknown.length ? `--only has nonexistent ids: ${unknown.join(", ")}` : "no flows left to run (check --only / --smoke)");
  }
  mkdirSync(outDir, { recursive: true });
  const startedAt = new Date().toISOString();
  const generated = new Set<string>();
  const maskValues = opts.maskValues ?? Object.values(opts.secrets);
  const offset = opts.totpOffsetMs;
  const nextCode = createTotpSource(offset ? () => Date.now() + offset : undefined);
  const results: FlowResult[] = [];
  const signal = opts.signal;
  const pw = opts.pw ?? await loadPlaywright();
  let browser: any;
  try {
    const seeds = new Set([...opts.totp.keys()].map((name) => opts.secrets[name]));
    const env = Object.fromEntries(Object.entries(process.env).filter(([, value]) => value !== undefined && !seeds.has(value)));
    const launch = pw.chromium.launch({ headless: !opts.headed, executablePath: process.env.APP_CHECK_CHROMIUM || undefined,
      chromiumSandbox: true, env });
    try { browser = await within(launch, signal); }
    catch (e) {
      if (signal?.aborted) void launch.then((b: any) => b.close()).catch(() => {});
      throw e;
    }
  } catch (e) {
    if (!signal?.aborted) {
      if (opts.paths) throw new ConfigError("Could not launch Chromium");
      fail(`could not launch Chromium — run \`npx playwright install chromium\`. ${maskSensitive(String((e as Error).message).split("\n")[0])}`);
    }
  }
  try {
    for (const { flow: f, ff } of flows) {
      const file = opts.paths?.get(f.id);
      const skipped: FlowResult = { id: f.id, route: f.route, desc: f.desc, criteria: f.criteria, file,
        status: "skipped", error: "not run: flows time limit", durationMs: 0, screenshots: [], expect: f.expect };
      if (signal?.aborted) { results.push(skipped); continue; }
      let r: FlowResult;
      const observation = createObservation(base, maskValues, generated);
      try { r = await within(runFlow(browser, ff, f, base, outDir, { ...opts, generated }, nextCode, observation), signal); }
      catch (e) {
        if (!signal?.aborted) {
          if (generated.size) throw new ConfigError(maskSensitive((e as Error).message, [...maskValues, ...generated]));
          throw e;
        }
        r = { ...skipped, status: "failed", error: flowsLimit, observed: { ...observation.data, shots: [] } };
      }
      results.push({ ...r, file });
      if (opts.paths) console.log(`${r.status}: ${opts.maskValues ? maskSensitive(f.id, maskValues) : f.id}`);
      else console.log(`${r.status === "passed" ? "PASS " : r.status === "failed" ? "FAIL " : "SKIP "} ${f.id}${r.failedStep ? ` (step ${r.failedStep})` : ""}`);
    }
  } finally {
    if (browser) {
      try { await within(browser.close(), signal?.aborted ? AbortSignal.timeout(5000) : signal); }
      catch (e) { if (!signal?.aborted) throw e; }
    }
  }
  return { results, startedAt, generated };
}

async function run() {
  const totpOffsetMs = flag("totp-offset-ms") ? parseTotpOffset(opt("totp-offset-ms"), "--totp-offset-ms") : undefined;
  const outDir = resolve(opt("out") ?? join(".app-check", new Date().toISOString().replace(/[:.]/g, "-")));
  const state = gitState(outDir);
  const set = loadFlowSet();
  const mode = opt("mode") ?? "solo";
  if (!["solo", "sandbox"].includes(mode)) fail("--mode only accepts solo | sandbox");
  const urls = set.files.map((ff) => pickBaseUrl(ff, mode));
  const base = urls[0];
  if (urls.some((url) => url.href !== base.href)) fail("baseUrl differs between files — use --base-url");
  const prepared = prepareSecrets(set);
  const { results, startedAt, generated } = await executeFlows(set, base, outDir, {
    ...prepared, totpOffsetMs, only: opt("only"), smoke: flag("smoke"), headed: flag("headed"),
  });
  const secrets = prepared.secrets;
  const treeClean = readHead() === state.sha && state.treeClean;
  if (!treeClean) console.error("app-check: " + DIRTY_TREE_WARNING);
  const report = buildReport({ mode: flag("smoke") ? `${mode}+smoke` : mode, baseUrl: base.href, startedAt,
    durationS: Math.round((Date.now() - Date.parse(startedAt)) / 100) / 10, sha: state.sha, treeClean }, results, [...Object.values(secrets), ...generated]);
  writeFileSync(join(outDir, "report.json"), JSON.stringify(report, null, 2) + "\n");
  writeFileSync(join(outDir, "report.md"), renderMarkdown(report));
  const t = report.totals;
  console.log(`\nTotal: passed ${t.passed} · failed ${t.failed} · skipped ${t.skipped} → ${join(outDir, "report.md")}`);
  if (t.failed && flag("smoke")) console.log(`SMOKE RED: ${results.filter((r) => r.status === "failed").map((r) => r.id).join(", ")} — notify the deploy owner with report.md`);
  const pr = opt("pr");
  if (pr && !/^\d+$/.test(pr)) fail("--pr needs a PR number");
  if (flag("publish")) publish(outDir, Object.values(secrets), false);
  else if (pr) console.log(`\nSample command to attach the report to the PR (does NOT run automatically — review the report first; screenshots/video are published with --publish):\n  gh pr comment ${pr} --body-file ${join(outDir, "report.md")}`);
  process.exit(t.failed ? 1 : 0);
}

// ---------- publish evidence: orphan branch in the project's private repo ----------

function runGit(args: string[], env: Record<string, string> = {}, input?: Buffer): string {
  const output = execFileSync("git", args, { stdio: [input ? "pipe" : "ignore", "pipe", "pipe"], input, env: { ...process.env, ...env }, maxBuffer: 1 << 26 }).toString();
  return args.includes("-z") ? output : output.trim();
}
const errText = (e: unknown) => maskSensitive(String((e as any)?.stderr ?? (e as Error)?.message ?? e).trim().split("\n").slice(0, 4).join(" | "));
const ghBin = () => process.env.APP_CHECK_GH || "gh"; // tests replace gh with a fake script

/** PRIVATE | INTERNAL | PUBLIC | UNKNOWN (no gh / not logged in / network error). */
function repoVisibility(slug: string): string {
  try {
    return execFileSync(ghBin(), ["repo", "view", slug, "--json", "visibility", "-q", ".visibility"], { stdio: ["ignore", "pipe", "ignore"], timeout: 30_000 })
      .toString().trim().toUpperCase() || "UNKNOWN";
  } catch { return "UNKNOWN"; }
}

function commitIdentity(git: typeof runGit): Record<string, string> {
  try { if (git(["config", "user.email"])) return {}; } catch { /* not configured yet */ }
  return { GIT_AUTHOR_NAME: "app-check", GIT_AUTHOR_EMAIL: "app-check@localhost", GIT_COMMITTER_NAME: "app-check", GIT_COMMITTER_EMAIL: "app-check@localhost" };
}

/** Build a commit using a temp index (no checkout, does not change the current branch/worktree), push normally; rejected because the branch just changed → retry up to 3 times. */
function pushEvidence(git: typeof runGit, remote: string, branch: string, dir: string, outDir: string, files: string[], scanned: Map<string, Buffer>, msg: string): string {
  for (let attempt = 1; ; attempt++) {
    const tmp = mkdtempSync(join(tmpdir(), "app-check-idx-"));
    const env = { GIT_INDEX_FILE: join(tmp, "index") };
    try {
      let head = "";
      try { head = git(["ls-remote", remote, `refs/heads/${branch}`]).split(/\s/)[0] ?? ""; } catch (e) { fail(`could not read remote ${remote}: ${errText(e)}`); }
      if (head) {
        try { git(["fetch", "--no-tags", "--quiet", remote, `refs/heads/${branch}`]); } catch (e) { fail(`could not fetch branch ${branch}: ${errText(e)}`); }
        if (git(["ls-tree", "--name-only", head, dir])) fail(`${dir}/ already exists on branch ${branch} — set a different --run-id`);
        git(["read-tree", head], env);
      } else git(["read-tree", "--empty"], env); // branch doesn't exist yet → first commit has no parent = orphan branch
      for (const p of files) {
        const bytes = scanned.get(p);
        const sha = bytes ? git(["hash-object", "-w", "--stdin"], {}, bytes) : git(["hash-object", "-w", "--", join(outDir, p)]);
        git(["update-index", "--add", "--cacheinfo", `100644,${sha},${dir}/${p.split("\\").join("/")}`], env);
      }
      const tree = git(["write-tree"], env);
      const commit = git(["commit-tree", tree, ...(head ? ["-p", head] : []), "-m", msg], commitIdentity(git));
      try { git(["push", "--quiet", remote, `${commit}:refs/heads/${branch}`]); return commit; } catch (e) {
        const t = errText(e);
        if (attempt < 3 && /rejected|non-fast-forward|fetch first|stale/i.test(t)) continue;
        fail(`push to branch ${branch} failed (no force): ${t}`);
      }
    } finally { rmSync(tmp, { recursive: true, force: true }); }
  }
}

function publish(outDirArg: string, runSecrets?: string[], warnDirty = true, over?: { slug: string; pr: string; runId: string; gitPrefix?: string[] }) {
  const git: typeof runGit = (args, env, input) => runGit([...(over?.gitPrefix ?? []), ...args], env, input);
  const outDir = resolve(/report\.json$/.test(outDirArg) ? join(outDirArg, "..") : outDirArg);
  const rj = join(outDir, "report.json");
  if (!existsSync(rj)) fail(`not found: ${rj} — run 'run' first or point --report to the correct directory`);
  const json = readFileSync(rj);
  let report: Report;
  try { report = JSON.parse(json.toString("utf8")); } catch { fail(`report.json is corrupted: ${rj}`); }
  if (!report || report.tool !== "app-check" || !Array.isArray(report.flows)) fail("report.json is not from app-check");
  const pr = over?.pr ?? opt("pr");
  if (pr && !/^\d+$/.test(pr)) fail("--pr needs a PR number");
  if (flag("post") && !pr) fail("--post needs --pr <number>");
  const remote = opt("remote") ?? "origin";
  let remoteUrl = "";
  try { remoteUrl = git(["remote", "get-url", remote]); } catch { fail(`could not read remote '${remote}' — run inside the project repo being checked`); }
  const slug = over?.slug ?? opt("repo") ?? parseGithubRemote(remoteUrl);
  if (!slug || !/^[\w.-]+\/[\w.-]+$/.test(slug)) fail("could not get owner/repo from the GitHub remote — add --repo owner/repo");
  const branch = opt("evidence-branch") ?? "app-check-evidence";
  try { git(["check-ref-format", "--branch", branch]); } catch { fail(`invalid evidence branch name: ${branch}`); }
  let cur = "detached";
  try { cur = git(["rev-parse", "--abbrev-ref", "HEAD"]); } catch { /* repo has no commits yet */ }
  const dir = `${pr ? `pr-${pr}` : safeSegment(cur)}/${safeSegment(over?.runId ?? opt("run-id") ?? basename(outDir))}`;

  // 1) Files: report.json + report.md + screenshots + video; block trace/zip, unknown files, > 20 MB.
  const files = publishFiles(report);
  const hasSignature = existsSync(join(outDir, SIGNATURE_FILE));
  if (hasSignature) files.push(SIGNATURE_FILE);
  const size = (p: string) => { const a = join(outDir, p); return existsSync(a) && statSync(a).isFile() ? statSync(a).size : null; };
  const errs = checkEvidence(files.map((p) => ({ path: p, size: size(p) })));
  if (errs.length) fail("refusing to push evidence:\n- " + errs.join("\n- "));
  const signature = hasSignature ? readFileSync(join(outDir, SIGNATURE_FILE)) : undefined;
  if (signature && (signature.length > 4096 || !signature.toString("utf8").startsWith(SIGNATURE_HEADER))) {
    fail("Invalid report.json.sig header or size");
  }
  // 2) Scan exactly the report content that will be pushed and the comment content.
  const secrets = runSecrets ?? (flag("flows") || flag("flows-dir") ? loadFlowSet().env.map((e) => process.env[e] ?? "") : []);
  const link = (p: string) => blobUrl(slug, branch, `${dir}/${p}`);
  const ignore = [...files, ...files.map(link), ...report.flows.flatMap((f) => [f.id, f.trace ?? ""]), ...reportHashes(report)];
  const md = readFileSync(join(outDir, "report.md"));
  const scanned = new Map([["report.md", md], ["report.json", json]]);
  const body = renderPrComment(report, link, { branch, dir });
  for (const [name, bytes] of [...scanned, ["PR comment", Buffer.from(body)]] as const) {
    const bad = suspiciousLines(bytes.toString("utf8"), secrets, ignore);
    if (bad.length) fail(`${name} still contains suspected secrets on line ${bad.join(", ")} — NOT pushed. Mask/fix then rerun.`);
  }
  if (signature) scanned.set(SIGNATURE_FILE, signature);
  if (warnDirty && report.treeClean === false) console.error("app-check: " + DIRTY_TREE_WARNING);
  // 3) Repo must be private (checked via gh); public or unverifiable → refuse, unless --allow-public.
  const vis = repoVisibility(slug);
  if (vis !== "PRIVATE" && vis !== "INTERNAL") {
    if (!flag("allow-public")) fail(vis === "PUBLIC" ? `repo ${slug} is PUBLIC — screenshots/video would be exposed publicly; refusing (add --allow-public if intentional)`
      : `could not verify whether ${slug} is private or public (needs gh logged in) — treating as uncertain, refusing (add --allow-public if certainly private)`);
    console.error(`app-check: WARNING repo ${slug} visibility=${vis}, pushing anyway because of --allow-public`);
  }
  const commentFile = join(outDir, "pr-comment.md");
  writeFileSync(commentFile, body);
  console.log(`\nEvidence (${files.length} files) → branch ${branch}:${dir}/  [repo ${slug}, ${vis}]`);
  for (const p of files) console.log(`  ${p}`);
  if (flag("dry-run")) {
    console.log(`\nDRY-RUN: checks complete, NOT pushed. Comment content: ${commentFile}`);
    return;
  }
  const t = report.totals;
  const commit = pushEvidence(git, remote, branch, dir, outDir, files, scanned, `app-check: evidence ${dir} (passed ${t.passed} · failed ${t.failed} · skipped ${t.skipped})`);
  console.log(`Pushed ${commit.slice(0, 10)} to ${remote}/${branch}. PR comment: ${commentFile}\n\n${body}`);
  if (!pr) console.log("Command to post the comment: gh pr comment <PR number> --body-file " + commentFile);
  else if (!flag("post")) console.log(`Command to post the comment (not run yet — add --post to post automatically):\n  gh pr comment ${pr} --repo ${slug} --body-file ${commentFile}`);
  else {
    try { execFileSync(ghBin(), ["pr", "comment", pr, "--repo", slug, "--body-file", commentFile], { stdio: ["ignore", "pipe", "pipe"], timeout: 60_000 }); }
    catch (e) { fail(`evidence was pushed but posting the comment failed: ${errText(e)} — run manually: gh pr comment ${pr} --repo ${slug} --body-file ${commentFile}`); }
    console.log(`Posted the comment to PR #${pr}.`);
  }
  return `${branch}:${dir}`;
}

function init() {
  const fm = opt("feature-map");
  if (!fm || !existsSync(fm)) fail("--feature-map <FEATURE_MAP.md> must exist");
  const out = opt("out") ?? "flows.yaml";
  if (existsSync(out) && !flag("force")) fail(`${out} already exists — add --force to overwrite`);
  const data = flowsFromFeatureMap(readFileSync(fm, "utf8"));
  const head = `# Acceptance flow skeleton generated from ${fm} — fill in every TODO (leftover TODO makes 'run' refuse, exit code 2).\n# Only declare environment variable NAMES in 'env'; set values in the shell, not in this file.\n`;
  writeFileSync(out, /\.json$/i.test(out) ? JSON.stringify(data, null, 2) + "\n" : head + toYaml(data).trimStart() + "\n");
  console.log(`Generated ${(data.flows as unknown[]).length} flows → ${out}`);
}

try {
  if (cmd === "init") init();
  else if (cmd === "check-config") checkConfig();
  else if (cmd === "check") { const set = loadFlowSet(); console.log(`valid flows: ${set.flows.length} flows`); }
  else if (cmd === "runner") await (await import("./runner.ts")).runner(argv, { executeFlows, publish, loadFlowSet, prepareSecrets, loadPlaywright });
  else if (cmd === "run") await run();
  else if (cmd === "publish") { const r = opt("report"); if (!r) fail("missing --report <directory containing report.json>\n" + USAGE); publish(r); }
  else { console.error(USAGE); process.exit(2); }
} catch (e) {
  if (e instanceof ConfigError) fail(e.message);
  console.error(`app-check: unexpected error: ${maskSensitive(String((e as Error)?.stack ?? e))}`);
  process.exit(2);
}
