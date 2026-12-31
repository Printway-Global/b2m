// Test app-check. Run: node --test tests/fast/app-check/app-check.test.ts   (or: bun test …)
import { test, type TestContext } from "node:test";
import { inflateSync } from "node:zlib";
import assert from "node:assert/strict";
import { spawnSync } from "node:child_process";
import { chmodSync, existsSync, mkdirSync, mkdtempSync, readFileSync, readdirSync, realpathSync, rmSync, statSync, symlinkSync, writeFileSync } from "node:fs";
import { createRequire } from "node:module";
import { tmpdir, homedir } from "node:os";
import { dirname, join } from "node:path";
import { fileURLToPath, pathToFileURL } from "node:url";
import { ConfigError, blobUrl, buildReport, checkEvidence, createObservation, evidenceFiles, flowsFromFeatureMap, isLoopbackHost, maskSensitive, matchPath, observedPath, parseFlowsText, parseGithubRemote, parseYaml, parseApprovedFlows, selectFlowFiles,
  renderMarkdown, renderPrComment, suspiciousLines, toYaml } from "../../../skills/brief-to-merge/scripts/app-check/lib.ts";

import { isTreeClean, isTreeCleanForOutput, validateAppCheckConfig } from "../../../skills/brief-to-merge/scripts/app-check/lib.ts";

const HERE = dirname(fileURLToPath(import.meta.url));
const CLI = join(HERE, "../../../skills/brief-to-merge/scripts/app-check/app-check.ts");
const FIX = join(HERE, "../../fixtures/app-check");
const tmp = () => mkdtempSync(join(tmpdir(), "app-check-"));
const cli = (args: string[], env: Record<string, string> = {}, cwd = HERE) =>
  spawnSync(process.execPath, [CLI, ...args], { cwd, encoding: "utf8", env: { ...process.env, ...env }, timeout: 120_000 });

const GOOD_YAML = `# sample flow
baseUrl: "http://localhost:3000"
env: [APP_USER, APP_PASS]
login:
  - goto: "/login"
  - fill: "#email"
    env: APP_USER
  - fill: "#pass"
    env: APP_PASS
  - click: "button[type=submit]"
flows:
  - id: dashboard
    desc: "After logging in, sees the overview"
    criteria:
      - "FR-XX-007: correct login → goes to /dashboard"
    smoke: true
    steps:
      - expect-url: "/dashboard/"
      - expect-text: "h1"
        text: "Overview"
        name: "sees the title"
      - screenshot: overview
`;

// ---------- read flows ----------

test("valid YAML → reads flow, steps, env correctly", () => {
  const ff = parseFlowsText(GOOD_YAML, "flows.yaml");
  assert.deepEqual(ff.env, ["APP_USER", "APP_PASS"]);
  assert.equal(ff.login.length, 4);
  assert.equal(ff.login[1].env, "APP_USER");
  assert.equal(ff.flows[0].smoke, true);
  assert.equal(ff.flows[0].login, true);
  assert.deepEqual(ff.flows[0].steps[1], { action: "expect-text", arg: "h1", text: "Overview", name: "sees the title" });
});

test("YAML and JSON give the same result; toYaml reads back correctly", () => {
  const data = parseYaml(GOOD_YAML);
  assert.deepEqual(parseFlowsText(JSON.stringify(data), "f.json"), parseFlowsText(GOOD_YAML, "f.yaml"));
  assert.deepEqual(parseYaml(toYaml(data)), data);
});

test("malformed → ConfigError collects multiple errors", () => {
  const bad = { env: ["APP_PASS"], flows: [
    { id: "a", desc: "x", criteria: ["c"], steps: [{ click: "#b", goto: "/" }] },
    { id: "a", criteria: [], steps: [{ fill: "#p", env: "NOT_DECLARED" }, { hover: "#x" }] },
  ] };
  assert.throws(() => parseFlowsText(JSON.stringify(bad), "f.json"), (e: Error) => {
    assert.ok(e instanceof ConfigError);
    for (const s of ["exactly 1 action", "duplicate", "missing desc", "criteria", "NOT_DECLARED", "unknown key hover"]) assert.match(e.message, new RegExp(s));
    return true;
  });
  assert.throws(() => parseFlowsText("{", "f.json"), ConfigError);
  assert.throws(() => parseFlowsText("flows:\n\t- x", "f.yaml"), /tab/);
  assert.throws(() => parseFlowsText("a: 1", "f.txt"), /yaml/);
});

test("CLI: malformed → code 2; missing env → code 2; solo pointing outside → code 2", () => {
  const d = tmp();
  try {
    writeFileSync(join(d, "bad.yaml"), "flows: []\n");
    assert.equal(cli(["check", "--flows", join(d, "bad.yaml")]).status, 2);
    writeFileSync(join(d, "ok.yaml"), GOOD_YAML);
    assert.equal(cli(["check", "--flows", join(d, "ok.yaml")]).status, 0);
    const noEnv = cli(["run", "--flows", join(d, "ok.yaml"), "--out", join(d, "o")], { APP_USER: "", APP_PASS: "" });
    assert.equal(noEnv.status, 2);
    assert.match(noEnv.stderr, /APP_USER/);
    const remote = cli(["run", "--flows", join(d, "ok.yaml"), "--base-url", "https://example.com"], { APP_USER: "u", APP_PASS: "p" });
    assert.equal(remote.status, 2);
    assert.match(remote.stderr, /solo/);
    writeFileSync(join(d, "hosts.yaml"), GOOD_YAML.replace("env:", 'allowHosts: ["sandbox.example.com"]\nenv:'));
    const wrongHost = cli(["run", "--mode", "sandbox", "--flows", join(d, "hosts.yaml"), "--base-url", "https://evil.example.org"], { APP_USER: "u", APP_PASS: "p" });
    assert.equal(wrongHost.status, 2);
    assert.match(wrongHost.stderr, /allowHosts/);
    assert.equal(cli(["nope"]).status, 2);
  } finally { rmSync(d, { recursive: true, force: true }); }
});

// ---------- generate skeleton from FEATURE_MAP ----------

test("FEATURE_MAP → flow skeleton with TODO, dynamic route flagged, non-route row skipped", () => {
  const data = flowsFromFeatureMap(readFileSync(join(FIX, "FEATURE_MAP.sample.md"), "utf8")) as any;
  assert.equal(data.flows.length, 2);
  const [login, detail] = data.flows;
  assert.equal(login.id, "login-page");
  assert.deepEqual(login.steps[0], { goto: "/login" });
  assert.deepEqual(login.steps[1], { "expect-text": "body", text: "Log in to the app" });
  assert.match(login.criteria[0], /^FR-XX-007: TODO/);
  assert.equal(detail.id, "article-detail");
  assert.match(detail.steps[0].goto, /TODO.*:id/);
  assert.equal(detail.criteria.length, 2);
  assert.throws(() => validateRoundTrip(data), /TODO/); // unfilled skeleton → run refuses
  assert.throws(() => flowsFromFeatureMap("# no table"), ConfigError);
});
const validateRoundTrip = (d: unknown) => parseFlowsText(toYaml(d), "f.yaml");

test("a FEATURE_MAP with Vietnamese headers gives the same flows", () => {
  const viMd = `# Bản đồ tính năng (mẫu cho test)

| Tính năng | Đường dẫn màn hình | Mã FR | Tiêu đề hiển thị | Ghi chú |
| --- | --- | --- | --- | --- |
| LoginPage | \`/login\` | FR-XX-007 (docs/SPEC.md) | Đăng nhập ứng dụng | — |
| ArticleDetail | \`/articles/:id\` | FR-XX-002<br>FR-XX-003 | CHƯA RÕ | — |
| Ghi chú không phải route | — | — | — | — |
`;
  const viData = flowsFromFeatureMap(viMd) as any;
  const enData = flowsFromFeatureMap(readFileSync(join(FIX, "FEATURE_MAP.sample.md"), "utf8")) as any;
  assert.equal(viData.flows.length, enData.flows.length);
  assert.deepEqual(viData.flows.map((f: any) => f.id), enData.flows.map((f: any) => f.id));
  assert.deepEqual(viData.flows.map((f: any) => f.route), enData.flows.map((f: any) => f.route));
});

test("CLI init: writes flows.yaml, does not overwrite without --force", () => {
  const d = tmp();
  try {
    const out = join(d, "flows.yaml");
    const fm = join(FIX, "FEATURE_MAP.sample.md");
    assert.equal(cli(["init", "--feature-map", fm, "--out", out]).status, 0);
    assert.match(readFileSync(out, "utf8"), /login-page/);
    assert.equal(cli(["init", "--feature-map", fm, "--out", out]).status, 2);
    assert.equal(cli(["check", "--flows", out]).status, 2); // TODO remains
  } finally { rmSync(d, { recursive: true, force: true }); }
});

// ---------- mask data ----------

test("maskSensitive masks email, phone number, token, key=value, known secrets", () => {
  const raw = [
    "user nguyen.van.a@example.com login", "call 0912 345 678 or +1 (415) 555-0199",
    "Authorization: Bearer abcDEF123456789xyz", "jwt eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxIn0.sig_part",
    "url /cb?token=s3cr3tv4lue&x=1", '{"password":"hunter2!"}', "Cookie: sid=AbC123",
    "key 9f8e7d6c5b4a39281706f5e4d3c2b1a0ffeeddcc", "mật khẩu là SuperPass#2026",
  ].join("\n");
  const m = maskSensitive(raw, ["SuperPass#2026"]);
  for (const leak of ["van.a@example.com", "345 678", "555-0199", "abcDEF123456789xyz", "eyJhbGciOiJIUzI1NiJ9", "s3cr3tv4lue", "hunter2", "AbC123", "9f8e7d6c5b4a", "SuperPass#2026"])
    assert.ok(!m.includes(leak), `leaked: ${leak}\n${m}`);
  assert.match(m, /n\*\*\*@\*\*\*/);
  assert.match(m, /\*\*\*78/);
});

test("maskSensitive does not wrongly mask date/time, port, step number, screenshot path", () => {
  const ok = "2026-01-15T10:00:00Z localhost:3000 step 3 timeout 10000ms dashboard/01-overview.png exit code: 1 passed: 3";
  assert.equal(maskSensitive(ok), ok);
});

// ---------- report ----------

test("buildReport + renderMarkdown: totals, masked errors, evidence table", () => {
  const email = "a" + "@" + "b.com";
  const r = buildReport({ mode: "solo", baseUrl: "http://localhost:3000/?token=abc12345", startedAt: "2026-01-15T00:00:00Z", durationS: 3.2, sha: "abc1234" }, [
    { id: "ok", desc: "flow | passed", criteria: ["FR-1: sees A"], status: "passed", durationMs: 10, screenshots: ["ok/01-a.png"] },
    { id: "bad", desc: "flow failed", criteria: ["FR-2: sees B"], status: "failed", failedStep: 2, failedStepName: "click #x", error: "Timeout waiting for " + email + " password P@ssw0rd!", durationMs: 20, screenshots: ["bad/01-ERROR.png"], video: "bad/video.webm", trace: "bad/trace.zip" },
    { id: "skip", desc: "no permission yet", criteria: ["FR-3"], status: "skipped", error: "missing Editor role", durationMs: 0, screenshots: [] },
  ], ["P@ssw0rd!"]);
  assert.deepEqual(r.totals, { passed: 1, failed: 1, skipped: 1 });
  assert.ok(!JSON.stringify(r).includes("P@ssw0rd!") && !JSON.stringify(r).includes(email) && !r.baseUrl.includes("abc12345"));
  const md = renderMarkdown(r);
  assert.match(md, /^# App check — \*\*FAIL 1\/3 flows\*\*/);
  assert.match(md, /\| `ok` flow \\\| passed \| FR-1: sees A \| PASS \| \[screenshot\]\(ok\/01-a\.png\) \|/);
  assert.match(md, /FAIL\*\* at step 2 \(click #x\).*\[video\]\(bad\/video\.webm\)/);
  assert.match(md, /skipped: missing Editor role/);
  assert.match(md, /### bad — step 2/);
});

// ---------- publish evidence ----------

const SAMPLE_FLOWS = [
  { id: "ok", desc: "flow passed", criteria: ["FR-1: sees A"], status: "passed" as const, durationMs: 10, screenshots: ["ok/01-company-detail-from-customer-list-2026.png"] },
  { id: "bad", desc: "flow failed", criteria: ["FR-2: sees B"], status: "failed" as const, failedStep: 2, failedStepName: "click #x", error: "Timeout", durationMs: 20,
    screenshots: ["bad/01-ERROR.png"], video: "bad/video.webm", trace: "bad/trace.zip" },
];
const sampleReport = () => buildReport({ mode: "solo", baseUrl: "http://localhost:3000/", startedAt: "2026-01-15T05:06:07.123Z", durationS: 3.2, sha: "abc1234" }, SAMPLE_FLOWS);

test("publish (pure): GitHub remote, blob link, selects files without trace, blocks > 20 MB/zip, scans secrets", () => {
  for (const u of ["https://github.com/acme/app.git", "git@github.com:acme/app.git", "ssh://git@github.com/acme/app", "https://x-access-token" + "@github.com/acme/app"])
    assert.equal(parseGithubRemote(u), "acme/app", u);
  assert.equal(parseGithubRemote("/tmp/origin.git"), null);
  assert.equal(blobUrl("acme/app", "app-check-evidence", "pr-7/r 1/ok/a.png"), "https://github.com/acme/app/blob/app-check-evidence/pr-7/r%201/ok/a.png?raw=1");
  const r = sampleReport();
  assert.deepEqual(evidenceFiles(r), ["report.md", "ok/01-company-detail-from-customer-list-2026.png", "bad/01-ERROR.png", "bad/video.webm"]);
  const errs = checkEvidence([{ path: "a.png", size: 21 * 1048576 }, { path: "bad/trace.zip", size: 1 }, { path: "../x.png", size: 1 }, { path: "x.txt", size: 1 }, { path: "y.png", size: null }, { path: "ok.webm", size: 5 }]);
  assert.equal(errs.length, 5);
  assert.match(errs.join("\n"), /20 MB[\s\S]*trace[\s\S]*escapes[\s\S]*only \.png[\s\S]*not found/);
  const md = renderMarkdown(r);
  assert.deepEqual(suspiciousLines(md, [], evidenceFiles(r)), [], "ordinary report.md should not be flagged as suspicious");
  assert.deepEqual(suspiciousLines(md + "Authorization: Bearer abcdefgh12345678\n", [], evidenceFiles(r)), [md.split("\n").length]);
  assert.ok(suspiciousLines(md, []).length > 0, "screenshot name ≥ 32 characters looks like a key → known paths must be ignored");
  const body = renderPrComment(r, (p) => blobUrl("acme/app", "ev", `pr-7/run/${p}`), { branch: "ev", dir: "pr-7/run" });
  assert.match(body, /FAIL 1\/2 flows/);
  assert.match(body, /\[video\]\(https:\/\/github\.com\/acme\/app\/blob\/ev\/pr-7\/run\/bad\/video\.webm\?raw=1\)/);
  assert.ok(!body.includes("trace.zip"));
});

function gitT(cwd: string, ...args: string[]) {
  const r = spawnSync("git", ["-c", "user.name=t", "-c", "user.email=t@example.invalid", ...args], { cwd, encoding: "utf8" });
  if (r.status !== 0) throw new Error(`git ${args.join(" ")}: ${r.stderr}`);
  return r.stdout.trim();
}

test("CLI publish: orphan branch with the right files, no trace, does not change the current branch; blocks 20 MB, secrets, public repo; --post only then calls gh", () => {
  const d = tmp();
  try {
    const bare = join(d, "origin.git"), work = join(d, "work");
    gitT(d, "init", "--bare", "-q", "-b", "main", bare);
    gitT(d, "clone", "-q", bare, work);
    writeFileSync(join(work, "a.txt"), "x\n");
    gitT(work, "add", "a.txt"); gitT(work, "commit", "-q", "-m", "init"); gitT(work, "push", "-q", "origin", "HEAD:main");
    const mainSha = gitT(bare, "rev-parse", "main");
    // fake report
    const out = join(d, "run1");
    const r = sampleReport();
    for (const p of [...evidenceFiles(r).slice(1), "bad/trace.zip"]) { mkdirSync(join(out, dirname(p)), { recursive: true }); writeFileSync(join(out, p), "bin-" + p); }
    writeFileSync(join(out, "report.json"), JSON.stringify(r));
    writeFileSync(join(out, "report.md"), renderMarkdown(r));
    // fake gh: logs the command, returns visibility per FAKE_VIS
    const log = join(d, "gh.log"), gh = join(d, "gh");
    writeFileSync(gh, `#!/bin/sh\necho "$@" >> "${log}"\nif [ "$1 $2" = "repo view" ]; then echo "$FAKE_VIS"; fi\nexit 0\n`, { mode: 0o755 });
    const pub = (args: string[], vis = "PRIVATE", ghPath = gh) =>
      cli(["publish", "--report", out, "--repo", "acme/app", ...args], { APP_CHECK_GH: ghPath, FAKE_VIS: vis }, work);
    const ghLog = () => (existsSync(log) ? readFileSync(log, "utf8") : "");

    const ok = pub(["--pr", "7"]);
    assert.equal(ok.status, 0, ok.stderr + ok.stdout);
    const files = gitT(bare, "ls-tree", "-r", "--name-only", "app-check-evidence").split("\n");
    assert.deepEqual(files.sort(), ["pr-7/run1/bad/01-ERROR.png", "pr-7/run1/bad/video.webm", "pr-7/run1/ok/01-company-detail-from-customer-list-2026.png", "pr-7/run1/report.json", "pr-7/run1/report.md"]);
    assert.equal(gitT(bare, "rev-list", "--count", "app-check-evidence"), "1"); // orphan: no shared history with main
    assert.equal(gitT(bare, "rev-parse", "main"), mainSha);
    assert.equal(gitT(work, "rev-parse", "--abbrev-ref", "HEAD"), "main");
    assert.equal(gitT(work, "status", "--porcelain"), "");
    assert.match(ok.stdout, /https:\/\/github\.com\/acme\/app\/blob\/app-check-evidence\/pr-7\/run1\/bad\/video\.webm\?raw=1/);
    assert.match(ok.stdout, /gh pr comment 7 --repo acme\/app --body-file/);
    assert.match(ghLog(), /repo view acme\/app/);
    assert.doesNotMatch(ghLog(), /pr comment/, "without --post, gh pr comment is not called");

    assert.equal(pub(["--pr", "7"]).status, 2, "publishing a duplicate run-id → rejected");
    const posted = pub(["--pr", "7", "--run-id", "run2", "--post"]);
    assert.equal(posted.status, 0, posted.stderr);
    assert.match(ghLog(), /pr comment 7 --repo acme\/app --body-file .*pr-comment\.md/);
    assert.equal(gitT(bare, "rev-list", "--count", "app-check-evidence"), "2");
    assert.equal(pub(["--post"]).status, 2, "--post missing --pr");

    const dry = pub(["--pr", "7", "--run-id", "run3", "--dry-run"]);
    assert.equal(dry.status, 0, dry.stderr);
    assert.match(dry.stdout, /DRY-RUN/);
    assert.ok(!gitT(bare, "ls-tree", "--name-only", "app-check-evidence", "pr-7/").includes("run3"));

    const pubVis = pub(["--pr", "7", "--run-id", "run4", "--dry-run"], "PUBLIC");
    assert.equal(pubVis.status, 2); assert.match(pubVis.stderr, /PUBLIC/);
    assert.equal(pub(["--pr", "7", "--run-id", "run4", "--dry-run", "--allow-public"], "PUBLIC").status, 0);
    const noGh = pub(["--pr", "7", "--run-id", "run4", "--dry-run"], "", join(d, "khong-co-gh"));
    assert.equal(noGh.status, 2); assert.match(noGh.stderr, /could not verify/);

    writeFileSync(join(out, "report.md"), renderMarkdown(r) + "\nlog: Authorization: Bearer abcdefgh12345678XYZ\n");
    const leak = pub(["--pr", "7", "--run-id", "run5"]);
    assert.equal(leak.status, 2); assert.match(leak.stderr, /suspected secrets/);
    assert.ok(!(leak.stderr + leak.stdout).includes("abcdefgh12345678XYZ"));
    writeFileSync(join(out, "report.md"), renderMarkdown(r));

    writeFileSync(join(out, "bad/01-ERROR.png"), Buffer.alloc(21 * 1024 * 1024));
    const big = pub(["--pr", "7", "--run-id", "run6"]);
    assert.equal(big.status, 2); assert.match(big.stderr, /20 MB/);
    assert.ok(!gitT(bare, "ls-tree", "--name-only", "app-check-evidence", "pr-7/").includes("run6"));
    assert.ok(!gitT(bare, "ls-tree", "-r", "--name-only", "app-check-evidence").includes("trace"));
  } finally { rmSync(d, { recursive: true, force: true }); }
});

// ---------- real run against a static file:// page ----------

function findPlaywright(): string | null {
  const cands = [process.env.APP_CHECK_PLAYWRIGHT ?? ""];
  try { cands.push(dirname(createRequire(join(process.cwd(), "x.js")).resolve("playwright/package.json"))); } catch { /* not present */ }
  const npx = join(homedir(), ".npm/_npx");
  if (existsSync(npx)) for (const d of readdirSync(npx)) cands.push(join(npx, d, "node_modules/playwright"));
  return cands.find((c) => c && existsSync(join(c, "package.json"))) ?? null;
}

async function browserOk(pw: string): Promise<string | null> {
  try {
    const m = await import(pathToFileURL(createRequire(join(pw, "x.js")).resolve(pw)).href);
    const b = await (m.chromium ?? m.default.chromium).launch({ chromiumSandbox: true, executablePath: process.env.APP_CHECK_CHROMIUM || undefined });
    await b.close();
    return null;
  } catch (e) { return String((e as Error).message).split("\n")[0]; }
}

const PW = findPlaywright();
const SKIP = !PW ? "machine has no playwright package (set APP_CHECK_PLAYWRIGHT)" : await browserOk(PW).then((err) => (err ? `could not launch Chromium: ${err.slice(0, 120)}` : false));

test("real run: 1 flow passed + 1 flow failed → code 1, screenshot, video, trace, report masks password", { skip: SKIP }, () => {
  const d = tmp();
  try {
    const flows = {
      baseUrl: pathToFileURL(join(FIX, "site") + "/").href, env: ["APP_USER", "APP_PASS"],
      login: [{ goto: "index.html" }, { fill: "#email", env: "APP_USER" }, { fill: "#pass", env: "APP_PASS" }, { click: "#go" }],
      timeout: 3000,
      flows: [
        { id: "open-overview", desc: "log in and see the overview", criteria: ["FR-1: goes to dashboard"], smoke: true,
          steps: [{ "expect-url": "/dashboard\\.html$/" }, { "expect-text": "h1", text: "Overview" }, { screenshot: "overview" }] },
        { id: "has-export-button", desc: "has an Export button (deliberately fails)", criteria: ["FR-2: sees the Export button"],
          steps: [{ "expect-visible": "#export", name: "sees the Export button" }] },
        { id: "no-permission", desc: "no permission yet", criteria: ["FR-3"], skip: "missing role", steps: [{ goto: "index.html" }] },
      ],
    };
    writeFileSync(join(d, "flows.json"), JSON.stringify(flows));
    const out = join(d, "out");
    const env = { APP_CHECK_PLAYWRIGHT: PW!, APP_USER: "tester@example.com", APP_PASS: "Pw-Secret-9911" };
    const r = cli(["run", "--flows", join(d, "flows.json"), "--out", out, "--pr", "42"], env, d);
    assert.equal(r.status, 1, r.stderr + r.stdout);
    assert.match(r.stdout, /gh pr comment 42 --body-file/);
    const rep = JSON.parse(readFileSync(join(out, "report.json"), "utf8"));
    assert.deepEqual(rep.totals, { passed: 1, failed: 1, skipped: 1 });
    const bad = rep.flows.find((f: any) => f.id === "has-export-button");
    assert.equal(bad.failedStep, 5); // 4 login steps + step 1 of the flow
    // video needs Playwright's ffmpeg; when missing, the runner must warn clearly and keep going
    if (!bad.video) assert.match(r.stderr, /ffmpeg missing/);
    for (const p of [bad.video, bad.trace, ...bad.screenshots, ...rep.flows[0].screenshots].filter(Boolean)) assert.ok(existsSync(join(out, p)), p);
    assert.ok(!existsSync(join(out, "open-overview/video.webm")), "a passed flow does not keep video");
    const all = readFileSync(join(out, "report.md"), "utf8") + JSON.stringify(rep) + r.stdout + r.stderr;
    assert.ok(!all.includes("Pw-Secret-9911") && !all.includes("tester@example.com"));
    // trace starts after the password-fill step → contains no password
    const unzip = spawnSync("unzip", ["-p", join(out, bad.trace)], { encoding: "latin1", maxBuffer: 1 << 28 });
    if (unzip.status === 0) assert.ok(!unzip.stdout.includes("Pw-Secret-9911"), "trace contains the password");
    // only run smoke flows → code 0
    assert.equal(cli(["run", "--flows", join(d, "flows.json"), "--out", join(d, "o2"), "--smoke"], env, d).status, 0);
  } finally { rmSync(d, { recursive: true, force: true }); }
});


const CONFIG_YAML = `version: 1
enforce: "warn"
feature_map: "docs/FEATURE_MAP.md"
flows_dir: "apps/web/e2e/flows/"
unmapped: "all"
ui_paths:
  - "apps/web/src/features/**"
  - "apps/web/src/app/**"
  - "apps/web/src/components/**"
  - "apps/web/src/ui-primitives/**"
  - "apps/web/src/i18n/**"
  - "apps/web/src/assets/**"
  - "apps/web/src/app.tsx"
  - "apps/web/src/main.tsx"
  - "apps/web/src/index.css"
  - "apps/web/index.html"
  - "packages/ui/src/**"
exclude:
  - "**/*.test.ts"
  - "**/*.test.tsx"
  - "**/__tests__/**"
  - "apps/web/src/test/**"
  - "apps/web/e2e/**"
  - "apps/web/scripts/**"
  - "apps/web/src/lib/**"
  - "apps/web/*.config.ts"
  - "apps/web/tsconfig.json"
  - "apps/web/package.json"
  - "docs/**"
build: "pnpm install --frozen-lockfile && pnpm --filter @acme/web build"
start: "pnpm --filter @acme/web preview"
base_url: "http://localhost:3005"
ready_timeout_s: 120
`;

test("A1 config contract and defaults", () => {
  const config = validateAppCheckConfig(parseYaml(CONFIG_YAML));
  assert.equal(config.flows_dir, "apps/web/e2e/flows");
  assert.equal(config.ui_paths.length, 11);
  assert.equal(config.exclude.length, 11);
  assert.equal(config.unmapped, "all");
  const defaults = validateAppCheckConfig(parseYaml(
    'version: 1\nenforce: "block"\nfeature_map: "docs/FEATURE_MAP.md"\nflows_dir: "e2e/flows"\nui_paths: ["src/**"]\n',
  ));
  assert.equal(defaults.unmapped, "all");
  assert.deepEqual(defaults.exclude, []);
});

const configCases: { name: string; yaml: string; expect: "ok" | "invalid"; keys?: string[]; values?: Record<string, unknown> }[] =
  JSON.parse(readFileSync(join(FIX, "config-cases.json"), "utf8"));
for (const row of configCases) {
  test(`A2 config: ${row.name}`, () => {
    let parsed: unknown;
    try { parsed = parseYaml(row.yaml); } catch (e) {
      assert.equal(row.expect, "invalid");
      assert.ok(e instanceof ConfigError);
      return;
    }
    if (row.expect === "ok") {
      const config = validateAppCheckConfig(parsed);
      for (const [key, value] of Object.entries(row.values ?? {})) {
        assert.deepEqual(config[key as keyof typeof config], value);
      }
    }
    else assert.throws(() => validateAppCheckConfig(parsed), (err: unknown) => {
      assert.ok(err instanceof ConfigError);
      if (row.keys) assert.deepEqual(err.message.split("\n").map((line) => line.split(":")[0]).sort(), [...row.keys].sort());
      return true;
    });
  });
}

test("A3 CLI check-config: default, unknown key, missing file and --file", () => {
  const d = tmp();
  try {
    const check = (...args: string[]) => cli(["check-config", ...args], {}, d);
    const missing = check();
    assert.equal(missing.status, 2);
    assert.match(missing.stderr, /\.app-check\.yml is malformed/);
    writeFileSync(join(d, ".app-check.yml"), CONFIG_YAML);
    const ok = check();
    assert.equal(ok.status, 0, ok.stderr);
    assert.match(ok.stdout, /OK \.app-check\.yml: enforce=warn · ui_paths 11 · exclude 11/);
    writeFileSync(join(d, ".app-check.yml"), CONFIG_YAML + "extra: true\n");
    const bad = check();
    assert.equal(bad.status, 2);
    assert.match(bad.stderr, /- extra: unknown key/);
    writeFileSync(join(d, "custom.yml"), CONFIG_YAML);
    assert.equal(check("--file", "custom.yml").status, 0);
    writeFileSync(join(d, "custom.yml"), "version: [\n");
    assert.match(check("--file", "custom.yml").stderr, /custom\.yml is malformed:\n- YAML/);
  } finally { rmSync(d, { recursive: true, force: true }); }
});

function writeFlow(dir: string, file: string, id: string, options: Record<string, unknown> = {}) {
  const { flow, ...settings } = options;
  writeFileSync(join(dir, file), toYaml({
    ...settings, flows: [{ id, desc: "Test screen", criteria: ["FR-1"], steps: [{ goto: "/" }], ...(flow as object) }],
  }).trimStart());
}

test("A4–A7 CLI flows-dir: merging, duplicate id, mutually exclusive flags, empty, and mismatched URL", () => {
  const d = tmp();
  try {
    const dirs = ["--flows-dir", d];
    const empty = cli(["check", ...dirs]);
    assert.equal(empty.status, 2);
    assert.match(empty.stderr, /no \*\.yaml files/);
    writeFlow(d, "b.yaml", "b", { baseUrl: "http://localhost:3001" });
    writeFlow(d, "a.yaml", "a", { baseUrl: "http://localhost:3000" });
    writeFileSync(join(d, "ignored.yml"), "invalid");
    writeFileSync(join(d, "ignored.json"), "invalid");
    mkdirSync(join(d, "nested"));
    writeFileSync(join(d, "nested", "broken.yaml"), "invalid");
    const ok = cli(["check", ...dirs]);
    assert.equal(ok.status, 0, ok.stderr);
    assert.match(ok.stdout, /2 flows/);
    assert.match(ok.stderr, /ignoring.*ignored\.json.*ignored\.yml/);
    const conflict = cli(["check", ...dirs, "--flows", join(d, "a.yaml")]);
    assert.equal(conflict.status, 2);
    assert.match(conflict.stderr, /mutually exclusive/);
    const mismatch = cli(["run", ...dirs]);
    assert.equal(mismatch.status, 2);
    assert.match(mismatch.stderr, /baseUrl differs between files/);
    writeFlow(d, "b.yaml", "a");
    const duplicate = cli(["check", ...dirs]);
    assert.equal(duplicate.status, 2);
    assert.match(duplicate.stderr, /id 'a' duplicate: .*a\.yaml, .*b\.yaml/);
    writeFileSync(join(d, "a.yaml"), "invalid");
    writeFileSync(join(d, "b.yaml"), "invalid");
    const corrupt = cli(["check", ...dirs]);
    assert.equal(corrupt.status, 2);
    assert.match(corrupt.stderr, /a\.yaml: YAML[^\n]*\n[^\n]*b\.yaml: YAML/);
  } finally { rmSync(d, { recursive: true, force: true }); }
});

test("A8 route must be a non-empty string", () => {
  const flows = { flows: [{ id: "x", desc: "screen", criteria: ["FR-1"], steps: [{ goto: "/" }], route: 12 }] };
  assert.throws(() => validateRoundTrip(flows), { constructor: ConfigError, message: /route needs a non-empty string/ });
});

test("A9 isTreeClean: ignores the results directory, checks both ends of a rename", () => {
  assert.equal(isTreeClean("", []), true);
  assert.equal(isTreeClean("?? .app-check/\0", []), true);
  assert.equal(isTreeClean(" M src/a.ts\0", []), false);
  assert.equal(isTreeClean("?? new.ts\0", []), false);
  assert.equal(isTreeClean("?? logs/out/report.json\0", ["logs/out"]), true);
  assert.equal(isTreeClean("?? logs/outside/report.json\0", ["logs/out"]), false);
  assert.equal(isTreeClean("R  .app-check/moved\0src/a.ts\0", []), false);
  assert.equal(isTreeClean("R  logs/out/a\0.app-check/b\0", ["logs/out"]), true);
});

test("tree is clean when a nested out passes through a symlink to the repo", () => {
  const d = tmp();
  try {
    const repo = join(d, "repo"), alias = join(d, "alias");
    mkdirSync(repo);
    symlinkSync(repo, alias, "dir");
    gitT(repo, "init", "-q");
    gitT(repo, "commit", "--allow-empty", "-qm", "init");
    const root = gitT(alias, "rev-parse", "--show-toplevel");
    const out = join(alias, "results", "out");
    const status = () => gitT(alias, "status", "--porcelain=v1", "-z", "--untracked-files=all");
    assert.equal(isTreeCleanForOutput(status(), root, out), true);
    mkdirSync(out, { recursive: true });
    writeFileSync(join(out, "report.json"), "{}");
    assert.equal(isTreeCleanForOutput(status(), root, out), true);
  } finally { rmSync(d, { recursive: true, force: true }); }
});

test("A10 real run with multiple files: separate login, schema, route, HEAD, and clean/dirty tree", { skip: SKIP }, () => {
  const d = tmp();
  try {
    gitT(d, "init", "-q");
    const flows = join(d, "flows");
    mkdirSync(flows);
    const baseUrl = pathToFileURL(join(FIX, "site") + "/").href;
    writeFlow(flows, "b.yaml", "login", {
      baseUrl, env: ["ACME_PASS"], login: [{ goto: "index.html" }, { fill: "#pass", env: "ACME_PASS" }, { click: "#go" }],
      flow: { route: "/dashboard/:id", steps: [{ "expect-text": "h1", text: "Overview" }] },
    });
    writeFlow(flows, "a.yaml", "guest", {
      baseUrl, login: [{ goto: "index.html" }], flow: { route: "/login", steps: [{ "expect-visible": "#go" }] },
    });
    gitT(d, "add", "flows");
    gitT(d, "commit", "-qm", "fixtures");
    const head = gitT(d, "rev-parse", "HEAD");
    const out = join(d, "results", "out");
    const run = () => {
      const r = cli(["run", "--flows-dir", flows, "--out", out], { APP_CHECK_PLAYWRIGHT: PW!, ACME_PASS: "fake-password" }, d);
      assert.equal(r.status, 0, r.stderr + r.stdout);
      return { ...r, report: JSON.parse(readFileSync(join(out, "report.json"), "utf8")) };
    };
    const clean = run();
    assert.match(clean.report.sha, /^[0-9a-f]{40}$/);
    assert.equal(clean.report.sha, head);
    assert.equal(clean.report.treeClean, true);
    assert.equal(clean.report.schemaVersion, 2);
    assert.deepEqual(clean.report.flows.map(({ id, route, status }: { id: string; route: string; status: string }) => [id, route, status]),
      [["guest", "/login", "passed"], ["login", "/dashboard/:id", "passed"]]);
    assert.equal(run().report.treeClean, true, "a nested out directory is still ignored once it has results");
    writeFileSync(join(flows, "a.yaml"), "\n# change a tracked file\n", { flag: "a" });
    const dirty = run();
    assert.equal(dirty.report.treeClean, false);
    assert.match(dirty.stderr, /the tree is dirty/);
    assert.match(readFileSync(join(out, "report.md"), "utf8"), /NOT evidence for the head/);
  } finally { rmSync(d, { recursive: true, force: true }); }
});

test("scans a declared secret inside a quoted JSON string", () => {
  const quoted = 'fixture"only';
  assert.deepEqual(suspiciousLines(JSON.stringify({route: '/' + quoted}), [quoted]), [1]);
  const escapedKey = "fixture\\key\nonly";
  const nested = JSON.stringify({ outer: [{ [escapedKey]: true }] }, null, 2);
  assert.deepEqual(suspiciousLines(nested, [escapedKey]), [4]);
});

test("scans a declared secret containing a flow id that is exempt from scanning", () => {
  const overlapping = 'guest-fixture';
  assert.deepEqual(suspiciousLines(JSON.stringify({route: '/' + overlapping}), [overlapping], ['guest']), [1]);
  assert.deepEqual(suspiciousLines("/guest-fixture", [overlapping], ["guest"]), [1]);
});

test("A11–A13 publish: raw bytes, 40-char SHA, and rejects secrets in JSON", () => {
  const d = tmp();
  try {
    const bare = join(d, "origin.git"), work = join(d, "work"), out = join(d, "run");
    gitT(d, "init", "--bare", "-q", bare);
    mkdirSync(work);
    mkdirSync(out);
    gitT(work, "init", "-q");
    gitT(work, "commit", "--allow-empty", "-qm", "init");
    gitT(work, "remote", "add", "origin", bare);
    const gh = join(d, "gh");
    writeFileSync(gh, "#!/bin/sh\necho PRIVATE\n", { mode: 0o755 });
    const pub = (id: string, ...args: string[]) =>
      cli(["publish", "--report", out, "--repo", "acme/web", "--pr", "7", "--run-id", id, ...args], { APP_CHECK_GH: gh }, work);
    const sha = "0123456789abcdef0123456789abcdef01234567";
    const flow = { id: "guest", route: "/login", desc: "Test screen", criteria: ["FR-1"], status: "passed" as const, durationMs: 1, screenshots: [] };
    const report = buildReport({ ...sampleReport(), sha, treeClean: true }, [flow]);
    const json = JSON.stringify(report, null, 2) + "\r\n\n";
    writeFileSync(join(out, "report.json"), json);
    const md = renderMarkdown(report);
    assert.match(md, /Commit: 0123456789ab\b/);
    assert.ok(!md.includes(sha));
    writeFileSync(join(out, "report.md"), md);
    const ok = pub("run1");
    assert.equal(ok.status, 0, ok.stderr);
    const blob = spawnSync("git", ["show", "app-check-evidence:pr-7/run1/report.json"], { cwd: bare });
    assert.equal(blob.status, 0, blob.stderr.toString());
    assert.deepEqual(blob.stdout, Buffer.from(json));

    const secret = "FakeBearer123456789";
    writeFileSync(join(out, "report.json"), JSON.stringify({ ...report, flows: [{ ...flow, error: "Authorization: Bearer " + secret }] }));
    const leak = pub("run2");
    assert.equal(leak.status, 2, leak.stderr);
    assert.match(leak.stderr, /report\.json.*suspected secrets/);
    assert.ok(!(leak.stdout + leak.stderr).includes(secret));
    assert.equal(gitT(bare, "ls-tree", "--name-only", "app-check-evidence", "pr-7/run2"), "");

    const flows = join(d, "flows");
    mkdirSync(flows);
    writeFlow(flows, "a.yaml", "guest", { env: ["ACME_JSON_SECRET"] });
    writeFileSync(join(out, "report.json"), JSON.stringify({ ...report, treeClean: false, flows: [{ ...flow, error: "fixture-creds" }] }));
    const envLeak = cli(["publish", "--report", out, "--repo", "acme/web", "--flows-dir", flows, "--dry-run"],
      { APP_CHECK_GH: gh, ACME_JSON_SECRET: "fixture-creds" }, work);
    assert.equal(envLeak.status, 2);
    assert.match(envLeak.stderr, /report\.json.*suspected secrets/);

    const head = gitT(bare, "rev-parse", "app-check-evidence");
    for (const [id, declared] of [["quoted", 'fixture"only'], ["overlap", "guest-fixture"]]) {
      writeFileSync(join(out, "report.json"), JSON.stringify({ ...report, flows: [{ ...flow, route: "/" + declared }] }));
      const result = cli(["publish", "--report", out, "--repo", "acme/web", "--pr", "7", "--run-id", id, "--flows-dir", flows],
        { APP_CHECK_GH: gh, ACME_JSON_SECRET: declared }, work);
      assert.equal(result.status, 2);
      assert.match(result.stderr, /report\.json.*suspected secrets/);
      const output = result.stdout + result.stderr;
      assert.ok(!output.includes(declared));
      assert.ok(!output.includes(JSON.stringify(declared).slice(1, -1)));
      assert.equal(gitT(bare, "rev-parse", "app-check-evidence"), head);
    }

    writeFileSync(join(out, "report.json"), JSON.stringify({ ...report, treeClean: false }));
    const dirty = pub("dirty", "--dry-run");
    assert.equal(dirty.status, 0, dirty.stderr);
    assert.match(dirty.stderr, /the tree is dirty/);
    assert.match(readFileSync(join(out, "pr-comment.md"), "utf8"), /NOT evidence for the head/);
  } finally { rmSync(d, { recursive: true, force: true }); }
});

test("A14 only allows report.json at the root", () => {
  assert.deepEqual(checkEvidence([{ path: "report.json", size: 10 }]), []);
  for (const path of ["x/report.json", "data.json"]) assert.equal(checkEvidence([{ path, size: 10 }]).length, 1);
});

import { createHash, randomInt } from "node:crypto";
import { createServer } from "node:http";
import { execFile } from "node:child_process";
import { promisify } from "node:util";
import { createTotpSource, parseTotpSecret, totpCode } from "../../../skills/brief-to-merge/scripts/app-check/lib.ts";

const vectorSecret = "GEZDGNBVGY3TQOJQGEZDGNBVGY3TQOJQ";
const fakePw = join(FIX, "fake-playwright", "index.js");

test("C1 TOTP RFC 6238 SHA-1 vectors", () => {
  const key = parseTotpSecret(vectorSecret);
  for (const [time, code] of [[59, "94287082"], [1111111109, "07081804"], [1234567890, "89005924"], [2000000000, "69279037"]] as const) {
    assert.equal(totpCode(key, time * 1000, { digits: 8 }), code);
    assert.equal(totpCode(key, time * 1000), code.slice(-6));
  }
});

test("C2 TOTP base32 and otpauth parsing", () => {
  const key = parseTotpSecret(vectorSecret);
  assert.deepEqual(parseTotpSecret(vectorSecret.toLowerCase().replace(/(.{8})/g, "$1 - ") + "="), key);
  assert.deepEqual(parseTotpSecret(`otpauth://totp/acme?secret=${vectorSecret}&digits=8&period=60&algorithm=SHA256`),
    { ...key, digits: 8, period: 60, algorithm: "sha256" });
  assert.throws(() => parseTotpSecret("abc!", "ACME_OTP"),
    (e) => e instanceof ConfigError && e.message.includes("ACME_OTP") && !e.message.includes("abc!"));
});

test("C3 TOTP waits for a fresh window", async () => {
  const key = parseTotpSecret(vectorSecret);
  let time = 1000;
  const waits: number[] = [];
  const source = createTotpSource(() => time, async (ms) => { waits.push(ms); time += ms; });
  const first = await source(key);
  assert.notEqual(await source(key), first);
  assert.deepEqual(waits, [29000]);
  time = 58000;
  assert.equal(await source(key), totpCode(key, 60000));
  assert.deepEqual(waits, [29000, 2000]);
  time = 118000;
  const fresh = createTotpSource(() => time, async (ms) => { waits.push(ms); time += ms; });
  assert.equal(await fresh(key), totpCode(key, 120000));
  assert.deepEqual(waits, [29000, 2000, 2000]);
});

const flowData = (id: string, steps: Record<string, string>[] = [{ "expect-visible": "#ok" }]) =>
  ({ id, desc: id, criteria: ["FR-1"], steps });
const otpFlow = (steps: Record<string, string>[]) => ({
  env: ["ACME_OTP"], login: [{ fill: "#otp", totp: "ACME_OTP" }], flows: [flowData("login", steps)],
});

test("C4 TOTP step validation", () => {
  for (const step of [{ fill: "#otp", env: "ACME_OTP", totp: "ACME_OTP" },
    { fill: "#otp", totp: "MISSING" }, { click: "#otp", totp: "ACME_OTP" }]) {
    assert.throws(() => parseFlowsText(JSON.stringify({ ...otpFlow([step]), login: [] }), "flow.json"), ConfigError);
  }
});

test("C5 TOTP stays out of output and waits to start tracing", () => {
  const d = tmp();
  const seed = "JBSWY3DPEHPK3PXP";
  try {
    const flow = join(d, "flow.json"), log = join(d, "browser.jsonl"), out = join(d, "out");
    for (const clicks of [["#submit"], ["#fail"], ["#submit", "#fail"]]) {
      const immediateFailure = clicks[0] === "#fail";
      const steps = clicks.map((click) => ({ click }));
      writeFileSync(flow, JSON.stringify(otpFlow(steps)));
      writeFileSync(log, "");
      const run = cli(["run", "--flows", flow, "--out", out], {
        APP_CHECK_PLAYWRIGHT: fakePw, ACME_PLAYWRIGHT_LOG: log, ACME_OTP: seed,
      }, d);
      assert.equal(run.status, clicks.includes("#fail") ? 1 : 0, run.stderr);
      const browserLog = readFileSync(log, "utf8");
      assert.ok(!browserLog.includes(seed), "TOTP seed appeared in Playwright arguments");
      const calls = browserLog.trim().split("\n").map((line) => JSON.parse(line));
      assert.ok(!calls.some(([action]) => action === "unexpected TOTP seed"), "TOTP seed appeared in Playwright arguments");
      const fill = calls.findIndex(([action]) => action === "fill");
      const code = calls[fill][2];
      assert.match(code, /^\d{6}$/);
      const disguise = calls.slice(0, fill).findLast(([action, selector]) => action === "evaluate locator" && selector === "#otp");
      assert.match(disguise?.[2], /webkitTextSecurity.*disc/);
      assert.ok(calls.some(([action, mask]) => action === "screenshot" && mask.includes("#otp")));
      const trace = calls.findIndex(([action]) => action === "tracing.start");
      if (immediateFailure) assert.equal(trace, -1);
      else {
        assert.ok(trace > calls.findIndex(([action, sel]) => action === "click" && sel === "#submit"));
        const cleanup = calls.slice(fill + 1, trace).find(([action]) => action === "evaluate page");
        assert.deepEqual(cleanup?.[2], [code]);
      }
      const output = [run.stdout, run.stderr, ...["report.json", "report.md"].map((p) => readFileSync(join(out, p), "utf8")),
        ...readdirSync(out, { recursive: true }).map(String)].join("\n");
      const key = parseTotpSecret(seed);
      const now = Date.now();
      for (const secret of [seed, code, ...[-30_000, 0, 30_000].map((offset) => totpCode(key, now + offset))]) {
        assert.ok(!output.includes(secret), "TOTP value appeared in evidence");
      }
    }
  } finally { rmSync(d, { recursive: true, force: true }); }
});

function inputGit(cwd: string, input: string, ...args: string[]) {
  const r = spawnSync("git", ["-c", "user.name=Acme", "-c", "user.email=acme@example.invalid", ...args], { cwd, input, encoding: "utf8" });
  assert.equal(r.status, 0, r.stderr);
  return r.stdout.trim();
}

function bareCommit(repo: string, files: Record<string, string>, parent?: string) {
  const tree = (entries: [string, string][]) => {
    const nested = new Map<string, [string, string][]>();
    const rows: string[] = [];
    for (const [path, text] of entries) {
      const slash = path.indexOf("/");
      if (slash < 0) rows.push(`100644 blob ${inputGit(repo, text, "hash-object", "-w", "--stdin")}\t${path}`);
      else {
        const dir = path.slice(0, slash);
        if (!nested.has(dir)) nested.set(dir, []);
        nested.get(dir)!.push([path.slice(slash + 1), text]);
      }
    }
    for (const [dir, files] of nested) rows.push(`040000 tree ${tree(files)}\t${dir}`);
    return inputGit(repo, rows.join("\n") + "\n", "mktree");
  };
  return inputGit(repo, "fixture\n", "commit-tree", tree(Object.entries(files)), ...(parent ? ["-p", parent] : []));
}

type RunnerFixture = {
  config?: Record<string, unknown>; flow?: Record<string, unknown>; headFiles?: Record<string, string>; count?: number; port?: number;
};

function runnerFixture(t: { after: (f: () => void) => void }, opts: RunnerFixture = {}) {
  const d = tmp(), bare = join(d, "app.git"), out = join(d, "evidence"), work = join(d, "work");
  t.after(() => rmSync(d, { recursive: true, force: true }));
  const port = opts.port ?? randomInt(49152, 65536);
  const base_url = `http://127.0.0.1:${port}/`;
  const start = `exec node -e 'require("node:http").createServer((req,res)=>res.end("ok")).listen(${port},"127.0.0.1")'`;
  const yaml = (extra: Record<string, unknown>) => toYaml({ version: 1, enforce: "block", feature_map: "docs/FEATURE_MAP.md",
    flows_dir: "flows", ui_paths: ["src/**"], base_url, build: "echo ok > built.txt", start, ...opts.config, ...extra }).trimStart();
  const data = opts.flow ?? { flows: ["login", "dashboard", "settings"].slice(0, opts.count ?? 2).map((id) => flowData(id)) };
  const flow = toYaml(data).trimStart();
  const files = { ".app-check.yml": yaml({}), "flows/main.yaml": flow, "README.md": "fixture\n" };
  gitT(d, "init", "--bare", "-q", bare);
  const base = bareCommit(bare, files);
  const head = bareCommit(bare, { ...files, ...opts.headFiles }, base);
  gitT(bare, "update-ref", "refs/heads/main", base);
  gitT(bare, "update-ref", "refs/pull/7/head", head);
  const browserLog = join(d, "browser.jsonl");
  const gh = join(d, "gh");
  writeFileSync(gh, "#!/bin/sh\nprintf 'PRIVATE\\n'\n", { mode: 0o700 });
  const argv = ["--repo", bare, "--slug", "acme/app", "--pr", "7", "--head", head,
    "--base", "main", "--out", out, "--work-root", work, "--keep-work", "--ready-timeout", "4"];
  const env = { APP_CHECK_PLAYWRIGHT: fakePw, ACME_PLAYWRIGHT_LOG: browserLog, APP_CHECK_GH: gh };
  const readResult = (stdout: string, stderr: string) => {
    const line = stdout.trimEnd().split("\n").at(-1) ?? "";
    assert.ok(line.startsWith("RUNNER_RESULT "), stdout + stderr);
    const res = JSON.parse(line.slice("RUNNER_RESULT ".length));
    assert.deepEqual(Object.keys(res).sort(), ["result", "phase", "exit_code", "repo", "pr", "head",
      "limit_s", "elapsed_s", "totals", "evidence", "reason"].sort());
    return res;
  };
  const run = (expected: number, args = argv, extra: Record<string, string> = {}) => {
    const p = cli(["runner", ...args], { ...env, ...extra }, d);
    const res = readResult(p.stdout ?? "", p.stderr ?? "");
    assert.equal(p.status, expected, p.stdout + p.stderr);
    assert.equal(res.exit_code, expected);
    return { ...p, res };
  };
  const replace = (key: string, value?: string) => {
    const i = argv.indexOf(key);
    return [...argv.slice(0, i), ...(value !== undefined ? [key, value] : []), ...argv.slice(i + 2)];
  };
  const dir = () => join(work, readdirSync(work)[0]);
  const report = () => JSON.parse(readFileSync(join(out, "report.json"), "utf8"));
  return { d, bare, base, head, out, port, argv, env, flow, browserLog, run, replace, dir, report, readResult };
}

test("C6 missing and malformed TOTP fail before browser or runner build", (t) => {
  const f = runnerFixture(t, { flow: otpFlow([{ click: "#submit" }]) });
  for (const value of ["", "abc!"]) {
    const extra = { ACME_OTP: value };
    writeFileSync(join(f.d, "flow.json"), JSON.stringify(otpFlow([{ click: "#submit" }])));
    const direct = cli(["run", "--flows", join(f.d, "flow.json")], { ...f.env, ...extra }, f.d);
    assert.equal(direct.status, 2);
    assert.match(direct.stderr, /ACME_OTP/);
    assert.equal(f.run(2, f.argv, extra).res.phase, "config");
  }
  assert.ok(!existsSync(f.browserLog));
  for (const dir of readdirSync(join(f.d, "work"))) assert.ok(!existsSync(join(f.d, "work", dir, "logs", "build.log")));
});

test("C7 runner builds and records base metadata and a clean head", (t) => {
  const f = runnerFixture(t);
  assert.equal(f.run(0).res.result, "passed");
  const r = f.report();
  assert.equal(r.schemaVersion, 3);
  assert.equal(r.mode, "runner");
  assert.equal(r.repo, "acme/app");
  assert.equal(r.pr, 7);
  assert.equal(r.sha, f.head);
  assert.equal(r.treeClean, true);
  assert.deepEqual(r.base, { sha: f.base, ref: "main" });
  assert.match(r.runner.kit, /^(?:[a-f0-9]{40}|unknown)$/);
  assert.equal(r.runner.id, "app-check-runner");
  assert.deepEqual(Object.keys(r.config).sort(), ["base_url", "build", "flows_dir", "stack_env", "start"]);
  assert.deepEqual(r.flowFiles, [{ path: "flows/main.yaml", source: "base",
    blob: gitT(f.bare, "rev-parse", "main:flows/main.yaml"), sha256: createHash("sha256").update(f.flow).digest("hex") }]);
  assert.deepEqual(r.flows.map(({ id, file }) => [id, file]), [["login", "flows/main.yaml"], ["dashboard", "flows/main.yaml"]]);
  assert.deepEqual(r.phases.map(({ name }) => name), ["args", "clone", "config", "build", "start", "flows"]);
  assert.equal(readFileSync(join(f.dir(), "repo", "built.txt"), "utf8").trim(), "ok");
});

test("C8 head cannot replace flows or the build command", (t) => {
  const f = runnerFixture(t, { headFiles: { ".app-check.yml": "build: exit 1\n", "flows/main.yaml": "flows: [{id: evil}]\n" } });
  f.run(0);
  assert.deepEqual(f.report().flows.map(({ id }) => id), ["login", "dashboard"]);
  assert.ok(existsSync(join(f.dir(), "repo", "built.txt")));
});

test("C9 PR head mismatch is rejected before build", (t) => {
  const f = runnerFixture(t);
  const p = f.run(2, f.replace("--head", "f".repeat(40)));
  assert.equal(p.res.phase, "clone");
  assert.match(p.stderr, /PR head is .*expected/);
  assert.ok(!existsSync(join(f.dir(), "logs", "build.log")));
});

test("C10 build deadline kills the process group and produces no report", (t) => {
  const f = runnerFixture(t, { config: { build: "sleep 30 & pid=$!; echo $pid > sleep.pid; trap 'wait $pid; exit 0' TERM; wait $pid" } });
  const { res, stderr } = f.run(3, [...f.argv, "--build-timeout", "1"]);
  assert.deepEqual([res.result, res.phase, res.limit_s], ["timeout", "build", 1]);
  assert.match(stderr, /TIMEOUT phase=build limit=1s/);
  const pid = Number(readFileSync(join(f.dir(), "repo", "sleep.pid"), "utf8"));
  assert.throws(() => process.kill(pid, 0), { code: "ESRCH" });
  assert.ok(!existsSync(join(f.out, "report.json")));
});

test("C11 start deadline and early stack exit", (t) => {
  for (const [start, code] of [["exec sleep 30", 3], ["echo stack-failed >&2; exit 3", 2]] as const) {
    const f = runnerFixture(t, { config: { start } });
    const p = f.run(code, f.replace("--ready-timeout", "1"));
    assert.equal(p.res.phase, "start");
    assert.match(p.stderr, code === 3 ? /TIMEOUT phase=start limit=1s/ : /stack-failed/);
    assert.ok(!existsSync(join(f.out, "report.json")));
  }
});

test("C12 flows timeout records partial evidence and skips remaining flows", (t) => {
  const f = runnerFixture(t, { flow: { flows: [flowData("slow", [{ click: "#slow" }]), flowData("next"), flowData("last")] } });
  const { res } = f.run(3, [...f.argv, "--flows-timeout", "1", "--publish"]);
  assert.deepEqual([res.phase, res.limit_s], ["flows", 1]);
  const r = f.report();
  assert.deepEqual(r.flows.map(({ status }) => status), ["failed", "skipped", "skipped"]);
  assert.equal(r.flows[0].error, "flows time limit reached");
  assert.equal(r.flows[1].error, "not run: flows time limit");
  assert.equal(r.phases.find(({ name }) => name === "flows").status, "timeout");
  assert.match(res.evidence, /^app-check-evidence:pr-7\//);
});

test("C13 nonzero build exits with runner error", (t) => {
  const { run } = runnerFixture(t, { config: { build: "exit 7" } });
  const p = run(2);
  assert.deepEqual([p.res.phase, p.res.result], ["build", "error"]);
  assert.match(p.stderr, /status 7/);
});

test("C14 modifications to tracked files are rejected after build", (t) => {
  const { run } = runnerFixture(t, { config: { build: "echo x >> README.md" } });
  const { res } = run(2);
  assert.equal(res.phase, "build");
  assert.match(res.reason, /build changed tracked files.*README\.md/);
});

test("C15 a stale HTTP stack is rejected before build", async (t) => {
  const f = runnerFixture(t);
  const server = createServer((_, res) => { res.statusCode = 503; res.end("stale"); });
  await new Promise<void>((resolve, reject) => { server.once("error", reject); server.listen(f.port, "127.0.0.1", resolve); });
  try {
    const error = await promisify(execFile)(process.execPath, [CLI, "runner", ...f.argv],
      { cwd: f.d, env: { ...process.env, ...f.env }, timeout: 15000 }).catch((e) => e);
    assert.equal(error.code, 2, error.stderr);
    assert.equal(f.readResult(error.stdout, error.stderr).phase, "config");
    assert.match(error.stderr, /stale stack/);
    assert.ok(!existsSync(join(f.dir(), "logs", "build.log")));
  } finally { await new Promise<void>((resolve) => server.close(() => resolve())); }
});

test("C16 build and start share the filtered environment", (t) => {
  const f = runnerFixture(t, { config: { build: "env > env.txt", start: "env > start-env.txt; exit 3", stack_env: ["FOO"] },
    flow: { ...otpFlow([{ click: "#submit" }]), env: ["ACME_OTP", "ACME_PASS"],
      login: [{ fill: "#pass", env: "ACME_PASS" }] } });
  assert.equal(f.run(2, f.argv, { GH_TOKEN: "tok-xyz", ACME_PASS: "fake-password", FOO: "1" }).res.phase, "start");
  for (const file of ["env.txt", "start-env.txt"]) {
    const env = readFileSync(join(f.dir(), "repo", file), "utf8");
    assert.match(env, /^FOO=1$/m);
    assert.match(env, /^CI=1$/m);
    assert.match(env, /^PATH=/m);
    assert.doesNotMatch(env, /^(GH_TOKEN|ACME_PASS|APP_CHECK_\w+)=/m);
  }
});

test("C17 disallowed stack_env names are rejected", (t) => {
  for (const name of ["ACME_OTP", "GH_TOKEN"]) {
    const f = runnerFixture(t, { config: { stack_env: [name] }, flow: otpFlow([{ click: "#submit" }]) });
    const { res } = f.run(2, f.argv, { ACME_OTP: vectorSecret });
    assert.equal(res.phase, "config");
    assert.match(res.reason, new RegExp(name));
  }
});

test("C18 Playwright must be absolute and outside the work directory", (t) => {
  const f = runnerFixture(t);
  const relative = f.run(2, f.argv, { APP_CHECK_PLAYWRIGHT: "./relative.js" });
  assert.match(relative.res.reason, /APP_CHECK_PLAYWRIGHT/);
  // The package entry resolves to the clone even though the package directory is outside it.
  const entry = join(f.d, "pw");
  mkdirSync(entry);
  const fakeGitDir = join(f.d, "bin");
  mkdirSync(fakeGitDir);
  const gitBin = spawnSync("which", ["git"], { encoding: "utf8" }).stdout.trim();
  writeFileSync(join(fakeGitDir, "git"), `#!/bin/sh
"${gitBin}" "$@" || exit $?
if [ "$1" = checkout ]; then
  cp "${fakePw}" driver.js
  ln -sf "$PWD/driver.js" "${join(entry, "index.js")}"
fi
`, { mode: 0o700 });
  const p = f.run(2, f.argv, { APP_CHECK_PLAYWRIGHT: entry, PATH: fakeGitDir + ":" + process.env.PATH });
  assert.equal(p.res.phase, "config");
  assert.match(p.res.reason, /outside the work directory/);
  assert.ok(!existsSync(f.browserLog));
});

test("C19 unsupported and missing runner options fail with the expected reason", (t) => {
  const f = runnerFixture(t);
  for (const [args, reason] of [
    [[...f.argv, "--nonce", "x"], /available from PR D/], [[...f.argv, "--sign-key", "k"], /available from PR D/],
    [[...f.argv, "--approved-flows"], /Missing value for --approved-flows/], [[...f.argv, "--flows", "f"], /base revision/],
    [[...f.argv, "--bogus"], /Unknown runner option/], [f.replace("--base"), /Missing --base/],
    [f.replace("--repo", "https://user:pass@" + "github.com/acme/app"), /must not contain credentials/],
    [[...f.argv, "--runner-id", "--publish"], /Missing value/],
  ] as const) {
    const p = f.run(2, [...args]);
    assert.equal(p.res.phase, "args");
    assert.match(p.res.reason, reason);
    assert.ok(!p.stdout.includes("user:pass@"));
  }
});

test("C20 runner requires local base_url and start from base", (t) => {
  for (const config of [
    { base_url: "https://example.invalid" },
    { base_url: "http://127.0.0.2:3100" },
    { base_url: "http://0.0.0.0:3100" },
    { base_url: "file:///index.html" },
    { start: null },
  ]) {
    const f = runnerFixture(t, { config });
    assert.equal(f.run(2).res.phase, "config");
    assert.ok(!existsSync(join(f.dir(), "logs", "build.log")));
  }
});

test("C21 runner publishes report and screenshots to the bare remote", (t) => {
  const f = runnerFixture(t);
  const { res } = f.run(0, [...f.argv, "--publish", "--run-id", "fixture"]);
  assert.equal(res.evidence, "app-check-evidence:pr-7/fixture");
  const files = gitT(f.bare, "ls-tree", "-r", "--name-only", "app-check-evidence").split("\n");
  assert.deepEqual(files, ["dashboard/01-final.png", "login/01-final.png", "report.json", "report.md"].map((p) => "pr-7/fixture/" + p));
  const blob = spawnSync("git", ["show", res.evidence + "/report.json"], { cwd: f.bare });
  assert.equal(blob.status, 0);
  assert.deepEqual(blob.stdout, readFileSync(join(f.out, "report.json")));
});
// C22 is checked by every runnerFixture.run call. C23 uses the shared config cases above.
// C24 is covered by test_app_gate.py. C25 is covered by the original tests above.

const D_NONCE = "0123456789abcdef".repeat(2);
function signedRunnerFixture(t: { after: (f: () => void) => void }, flow?: RunnerFixture["flow"]) {
  const f = runnerFixture(t, { flow, config: { base_url: "http://127.0.0.1:49152/", start: "exec sleep 30" } });
  const preload = pathToFileURL(join(dirname(fakePw), "ready.mjs")).href;
  return { ...f, run: (expected: number, args = f.argv, extra: Record<string, string> = {}) =>
    f.run(expected, args, { NODE_OPTIONS: `--import=${preload}`, ...extra }) };
}

function signingFixture(t: { after: (f: () => void) => void }) {
  const dir = tmp(), key = join(dir, "runner"), allowed = join(dir, "allowed_signers");
  t.after(() => rmSync(dir, { recursive: true, force: true }));
  const ssh = (args: string[], input?: Buffer) => {
    const proc = spawnSync("ssh-keygen", args, { input, timeout: 30_000 });
    assert.equal(proc.status, 0, String(proc.error ?? proc.stderr));
    return proc.stdout;
  };
  ssh(["-q", "-t", "ed25519", "-N", "", "-f", key]);
  writeFileSync(allowed, 'app-check-runner namespaces="app-check" ' + readFileSync(key + ".pub", "utf8"));
  return { key, allowed, ssh, args: ["--nonce", D_NONCE, "--sign-key", key] };
}

test("D30 runner signs the published report bytes and records artifact blob IDs", (t) => {
  const f = signedRunnerFixture(t);
  const { args, ssh, allowed } = signingFixture(t);
  f.run(0, [...f.argv, ...args, "--publish", "--run-id", "signed"]);
  const ref = "app-check-evidence:pr-7/signed/";
  const raw = spawnSync("git", ["-C", f.bare, "show", ref + "report.json"]);
  assert.equal(raw.status, 0, String(raw.stderr));
  assert.deepEqual(raw.stdout, readFileSync(join(f.out, "report.json")));
  assert.equal(gitT(f.bare, "show", ref + "report.json.sig").trim(),
    readFileSync(join(f.out, "report.json.sig"), "utf8").trim());
  ssh(["-Y", "verify", "-f", allowed, "-I", "app-check-runner", "-n", "app-check",
    "-s", join(f.out, "report.json.sig")], raw.stdout);
  const report = f.report();
  assert.equal(report.nonce, D_NONCE);
  assert.deepEqual(report.evidence.map((item: { path: string }) => item.path), evidenceFiles(report));
  for (const { path, blob } of report.evidence) {
    assert.equal(blob, gitT(f.bare, "hash-object", join(f.out, path)).trim());
    assert.equal(blob, gitT(f.bare, "rev-parse", ref + path).trim());
  }
  for (const filename of ["report.md", "pr-comment.md"]) {
    assert.ok(readFileSync(join(f.out, filename), "utf8").includes(
      `Runner: app-check-runner · Nonce: ${D_NONCE} · Base: ${f.base.slice(0, 12)} · signed`));
  }
});

test("D31 signing flags, nonce length, key permissions and key location", (t) => {
  const f = runnerFixture(t);
  const { key } = signingFixture(t);
  const inside = join(f.d, "inside");
  writeFileSync(inside, "fixture", { mode: 0o600 });
  const open = key + ".open";
  writeFileSync(open, "fixture", { mode: 0o644 });
  for (const args of [["--nonce", D_NONCE], ["--sign-key", key],
    ...[[D_NONCE.slice(1), key], [D_NONCE + "\n", key], [D_NONCE, open], [D_NONCE, inside]]
      .map(([nonce, path]) => ["--nonce", nonce, "--sign-key", path])]) {
    assert.equal(f.run(2, [...f.argv, ...args]).res.phase, "args");
  }
});

test("D32 every signed context gets only the overlay label before newPage", (t) => {
  const f = signedRunnerFixture(t);
  const { args } = signingFixture(t);
  f.run(0, [...f.argv, ...args]);
  const log = () => readFileSync(f.browserLog, "utf8").trim().split("\n").map((line) => JSON.parse(line));
  const calls = log();
  const contexts = calls.flatMap(([action], i) => action === "newContext" ? [i] : []);
  assert.equal(contexts.length, 2);
  for (const i of contexts) {
    assert.equal(calls[i + 1][0], "addInitScript");
    assert.deepEqual(calls[i + 1].slice(2), [`app-check ${D_NONCE} ${f.head.slice(0, 12)}`]);
    assert.equal(calls[i + 2][0], "newPage");
  }
  const overlayChecks = calls.filter(([action, fn]) => action === "evaluate page" && fn.includes("__app_check_nonce"));
  assert.equal(overlayChecks.length, 4);
  assert.ok(overlayChecks.every((call) => call.length === 2));
  writeFileSync(f.browserLog, "");
  assert.match(f.run(0).stderr, /UNSIGNED/);
  assert.ok(log().every(([action]) => action !== "addInitScript"));
});

// Decode Chromium's non-interlaced 8-bit RGB/RGBA screenshot rows.
function pngCorner(png: Buffer) {
  const width = png.readUInt32BE(16), height = png.readUInt32BE(20);
  const channels = ({ 2: 3, 6: 4 } as Record<number, number>)[png[25]];
  assert.equal(png[24], 8);
  assert.equal(png[28], 0);
  assert.ok(channels && width >= 300 && height >= 16);
  const parts = [];
  for (let offset = 8; offset < png.length;) {
    const size = png.readUInt32BE(offset);
    if (png.toString("ascii", offset + 4, offset + 8) === "IDAT") parts.push(png.subarray(offset + 8, offset + 8 + size));
    offset += size + 12;
  }
  const bytes = inflateSync(Buffer.concat(parts));
  const stride = width * channels;
  let previous = Buffer.alloc(stride);
  const colors = new Set<string>();
  for (let y = 0, offset = 0; y < height; y++) {
    const filter = bytes[offset++];
    const row = Buffer.alloc(stride);
    for (let x = 0; x < stride; x++) {
      const left = row[x - channels] ?? 0, up = previous[x], upperLeft = previous[x - channels] ?? 0;
      const p = left + up - upperLeft;
      const dl = Math.abs(p - left), du = Math.abs(p - up), dul = Math.abs(p - upperLeft);
      const paeth = dl <= du && dl <= dul ? left : du <= dul ? up : upperLeft;
      row[x] = bytes[offset++] + [0, left, up, (left + up) >> 1, paeth][filter];
    }
    if (y >= height - 16) {
      for (let x = width - 300; x < width; x++) colors.add(row.subarray(x * channels, x * channels + 3).toString("hex"));
    }
    previous = row;
  }
  return [...colors].map((color) => Buffer.from(color, "hex"));
}

test("D33 real Chromium paints the nonce in the bottom-right screenshot pixels", { skip: SKIP }, (t) => {
  const pageFixture = (steps: Record<string, string>[]) => {
    const port = randomInt(49152, 65536);
    // Keep the inline HTML free of attribute quotes so start contains no backslashes.
    const html = '<!doctype html><style>html{background:#bce7bd}</style><body></body>';
    const start = `exec node -e 'require("node:http").createServer((req,res)=>{res.setHeader("Content-Type","text/html");res.end(${JSON.stringify(html)})}).listen(${port},"127.0.0.1")'`;
    return runnerFixture(t, { config: { base_url: `http://127.0.0.1:${port}/`, start },
      flow: { flows: [flowData("login", steps)] } });
  };
  const f = pageFixture([{ goto: "/" }, { "expect-visible": "#__app_check_nonce" }]);
  const clean = pageFixture([{ goto: "/" }]);
  const { args } = signingFixture(t);
  f.run(0, [...f.argv, ...args], { APP_CHECK_PLAYWRIGHT: PW! });
  clean.run(0, clean.argv, { APP_CHECK_PLAYWRIGHT: PW! });
  const colors = (fixture: typeof f) => pngCorner(readFileSync(join(fixture.out, fixture.report().flows[0].screenshots[0])));
  const signedColors = colors(f);
  assert.ok(signedColors.some((rgb) => rgb.every((value) => value < 20)), "nonce background is missing from the bottom-right crop");
  assert.ok(signedColors.some((rgb) => rgb.every((value) => value > 235)), "nonce text is missing from the bottom-right crop");
  assert.deepEqual(colors(clean), [Buffer.from("bce7bd", "hex")]);
});

for (const { name, env, exit, error, attempts } of [
  { name: "a navigates and retries", env: { ACME_SCREENSHOT_ERRORS: "1", ACME_SCREENSHOT_REDIRECT: "/new" },
    exit: 0, attempts: 2 },
  { name: "b reports the second capture error", env: { ACME_SCREENSHOT_ERRORS: "2" },
    exit: 1, error: "fixture screenshot error 2", attempts: 2 },
  { name: "c detects missing nonce on retry", env: { ACME_SCREENSHOT_ERRORS: "1", ACME_REMOVE_NONCE: "2" },
    exit: 1, error: "nonce overlay missing", attempts: 1 },
  { name: "d detects missing nonce immediately", env: { ACME_REMOVE_NONCE: "1" },
    exit: 1, error: "nonce overlay missing", attempts: 0 },
  { name: "e stops after abort during capture", env: { ACME_SCREENSHOT_ERRORS: "1", ACME_SCREENSHOT_DELAY: "1500" },
    exit: 3, error: "flows time limit reached", attempts: 1 },
  { name: "f recovers from a destroyed nonce context", env: { ACME_NONCE_ERROR: "1" },
    exit: 0, attempts: 1 },
]) {
  test(`Screenshot retry ${name}`, (t) => {
    const f = signedRunnerFixture(t, { flows: [flowData("login", [{ goto: "/old" }, { screenshot: "proof" }])] });
    const { args } = signingFixture(t);
    f.run(exit, [...f.argv, ...args, ...(exit === 3 ? ["--flows-timeout", "1"] : [])], env as Record<string, string>);
    const [flow] = f.report().flows;
    const calls = readFileSync(f.browserLog, "utf8").trim().split("\n").map((line) => JSON.parse(line));
    const shots = calls.filter(([action]) => action === "screenshot");
    const proof = shots.filter(([, , options]) => options.path.endsWith("/01-proof.png"));
    assert.equal(proof.length, attempts);
    assert.equal(flow.error, error);
    if (exit === 0) {
      assert.equal(flow.status, "passed");
      assert.deepEqual(flow.screenshots, ["login/01-proof.png"]);
      assert.deepEqual(readdirSync(join(f.out, "login")).filter((file) => file.endsWith(".png")), ["01-proof.png"]);
      assert.deepEqual(flow.observed.shots, [env.ACME_SCREENSHOT_REDIRECT ?? "/old"]);
    } else if (exit === 1) {
      assert.equal(flow.status, "failed");
      assert.equal(flow.failedStep, 2);
      assert.deepEqual(flow.screenshots, attempts === 2 ? ["login/02-ERROR.png"] : []);
      assert.equal(flow.observed.shots.length, flow.screenshots.length);
    } else {
      assert.equal(shots.length, 1);
      assert.ok(calls.some(([action]) => action === "screenshot error"));
    }
    if (env.ACME_SCREENSHOT_REDIRECT) {
      assert.equal(proof[0][2].timeout, 5000);
      assert.equal(proof[1][2].timeout, undefined);
    }
    if (attempts === 0) assert.equal(shots.length, 0);
  });
}

test("Screenshot retry g handles real Chromium navigation after click", { skip: SKIP, timeout: 59_000 }, (t) => {
  const delays = [3, 8, 16, 24, 36, 50, 70, 90];
  const steps = delays.flatMap((ms) => [
    { goto: `/from-${ms}` }, { click: "button", shot: true },
    { "expect-url": `/to-${ms}` }, { screenshot: `settled-${ms}` },
  ]);
  const port = randomInt(49152, 65536);
  const server = `
    require("node:http").createServer((req, res) => {
      const ms = Number(req.url.split("-")[1]);
      if (req.url.startsWith("/wait-")) return setTimeout(() => res.writeHead(204).end(), ms);
      res.setHeader("Content-Type", "text/html");
      res.end(\`<button>Go</button><script>
        document.querySelector("button").onclick = async () => {
          await fetch("/wait-\${ms}", { method: "POST" });
          location.assign("/to-\${ms}");
        };
      </script>\`);
    }).listen(${port}, "127.0.0.1")`;
  // The config parser rejects newlines and backslashes in start.
  const start = `exec node -e 'eval(atob("${btoa(server)}"))'`;
  const f = runnerFixture(t, {
    config: { base_url: `http://127.0.0.1:${port}/`, start },
    flow: { flows: [{ ...flowData("login"), steps }] },
  });
  const { args } = signingFixture(t);
  const run = spawnSync(process.execPath, [CLI, "runner", ...f.argv, ...args, "--flows-timeout", "45"], {
    cwd: f.d, env: { ...process.env, ...f.env, APP_CHECK_PLAYWRIGHT: PW! }, encoding: "utf8", timeout: 52_000,
  });
  assert.ifError(run.error);
  assert.equal(run.status, 0, run.stdout + run.stderr);
  const [flow] = f.report().flows;
  assert.equal(flow.status, "passed");
  assert.equal(flow.screenshots.length, delays.length * 2);
  assert.equal(flow.observed.shots.length, flow.screenshots.length);
  for (const [i, ms] of delays.entries()) {
    assert.ok([`/from-${ms}`, `/to-${ms}`].includes(flow.observed.shots[2 * i]));
    assert.equal(flow.observed.shots[2 * i + 1], `/to-${ms}`);
  }
});

test("D34 missing overlay fails a flow both at capture and after the last step", (t) => {
  const f = signedRunnerFixture(t, { flows: [flowData("login", [{ screenshot: "proof" }])] });
  const { args } = signingFixture(t);
  f.run(1, [...f.argv, ...args], { ACME_REMOVE_NONCE: "1" });
  assert.equal(f.report().flows[0].status, "failed");
  assert.match(f.report().flows[0].error, /nonce overlay missing/);
  assert.deepEqual(f.report().flows[0].screenshots, []);
  f.run(1, [...f.argv, ...args], { ACME_REMOVE_NONCE: "2" });
  assert.match(f.report().flows[0].error, /nonce overlay missing/);
  assert.equal(f.report().flows[0].screenshots.length, 1);
});

test("D35 signing failure reports phase sign without publishing", (t) => {
  const f = signedRunnerFixture(t);
  const { args, key } = signingFixture(t);
  writeFileSync(key, "invalid fixture");
  assert.equal(f.run(2, [...f.argv, ...args, "--publish"]).res.phase, "sign");
  assert.equal(gitT(f.bare, "for-each-ref", "refs/heads/app-check-evidence"), "");
});

test("D36 only the root report.json.sig is publishable and is capped at 4 KB", () => {
  assert.deepEqual(checkEvidence([{ path: "report.json.sig", size: 4096 }]), []);
  for (const path of ["x/report.json.sig", "a.sig", "report.json.sig"]) {
    assert.equal(checkEvidence([{ path, size: path === "report.json.sig" ? 4097 : 1 }]).length, 1);
  }
});

test("E13 real Chromium observes pushState and network responses, excluding service worker responses", { skip: SKIP }, async (t) => {
  const { createServer } = await import("node:http");
  const { spawn } = await import("node:child_process");
  const site = createServer((req, res) => {
    if (req.url === "/sw.js") {
      res.setHeader("Content-Type", "text/javascript");
      res.end(`self.addEventListener("activate", e => e.waitUntil(self.clients.claim()));
        self.addEventListener("fetch", e => {
          if (new URL(e.request.url).pathname === "/api/cached") e.respondWith(new Response("cached"));
        });`);
    } else if (req.url === "/") {
      res.setHeader("Content-Type", "text/html");
      res.end(`<h1>Loading</h1><script>
        (async () => {
          const controlled = new Promise(resolve => navigator.serviceWorker.addEventListener("controllerchange", resolve, { once: true }));
          await navigator.serviceWorker.register("/sw.js");
          if (!navigator.serviceWorker.controller) await controlled;
          const cached = await fetch("/api/cached");
          if (await cached.text() !== "cached") throw new Error("Expected service worker response");
          await fetch("/api/items");
          history.pushState({}, "", "/items/7");
          document.querySelector("h1").textContent = "Ready";
        })();
      </script>`);
    } else if (req.url === "/api/items") res.end("items");
    else res.writeHead(404).end();
  });
  try {
    await new Promise<void>((resolve, reject) => {
      site.once("error", reject);
      site.listen(0, "127.0.0.1", resolve);
    });
  } catch (error) {
    if ((error as NodeJS.ErrnoException).code !== "EPERM") throw error;
    t.skip("Sandbox prevents listening on loopback");
    return;
  }
  const d = tmp();
  try {
    const baseUrl = `http://127.0.0.1:${(site.address() as { port: number }).port}`;
    const pw = await import(pathToFileURL(createRequire(join(PW!, "x.js")).resolve(PW!)).href);
    const browser = await (pw.chromium ?? pw.default.chromium).launch({
      executablePath: process.env.APP_CHECK_CHROMIUM || undefined,
    });
    try {
      const context = await browser.newContext();
      const responses = new Map<string, boolean>();
      context.on("response", (response: { url(): string; fromServiceWorker(): boolean }) => {
        responses.set(new URL(response.url()).pathname, response.fromServiceWorker());
      });
      const page = await context.newPage();
      const routes: string[] = [];
      page.on("framenavigated", (frame: { url(): string }) => {
        if (frame === page.mainFrame()) routes.push(new URL(frame.url()).pathname);
      });
      await page.goto(baseUrl);
      await page.locator("h1", { hasText: "Ready" }).waitFor({ timeout: 10_000 });
      assert.ok(routes.includes("/items/7"), "pushState did not emit framenavigated");
      assert.equal(responses.get("/api/items"), false, "Expected a network response on BrowserContext");
      assert.equal(responses.get("/api/cached"), true, "Expected a service worker response on BrowserContext");
    } finally {
      await browser.close();
    }
    writeFileSync(join(d, "flows.json"), JSON.stringify({
      baseUrl, flows: [{ id: "items", desc: "Items", criteria: ["Items load"],
        expect_route: "/items/:id", expect_api: ["GET /api/items"],
        steps: [{ goto: "/" }, { "expect-text": "h1", text: "Ready" }, { screenshot: "items" }] }],
    }));
    const child = spawn(process.execPath, [CLI, "run", "--flows", "flows.json", "--out", "out"], {
      cwd: d, env: { ...process.env, APP_CHECK_PLAYWRIGHT: PW! }, timeout: 30_000,
    });
    let stderr = "";
    child.stderr.on("data", (chunk) => { stderr += chunk; });
    const code = await new Promise((resolve, reject) => {
      child.once("error", reject);
      child.once("close", resolve);
    });
    assert.equal(code, 0, stderr);
    const { observed } = JSON.parse(readFileSync(join(d, "out/report.json"), "utf8")).flows[0];
    assert.deepEqual(observed.routes, ["/", "/items/:id"]);
    assert.deepEqual(observed.shots, ["/items/:id"]);
    assert.deepEqual(observed.api, ["GET /api/items 200"]);
  } finally {
    site.close();
    rmSync(d, { recursive: true, force: true });
  }
});

const matchCases = JSON.parse(readFileSync(join(FIX, "match-cases.json"), "utf8"));

test("E1 shared path matching", () => {
  for (const [pattern, path, expected] of matchCases["match-cases"]) {
    assert.equal(matchPath(pattern, path), expected, JSON.stringify({ pattern, path }));
  }
});

test("E2 paths strip query, normalize IDs, and protect secrets", () => {
  const base = new URL("http://localhost:3000/");
  const path = (url: string) => observedPath(new URL(url, base).href, base, ["fake-password"]);
  const cases = [
    ["/login?token=secret#access_token=secret", "/login"],
    ["/#/cards/7", "/#/cards/:id"],
    ["/#/cards/7?token=secret", "/"],
    ["/#/cards/7%26next", "/"],
    ["/cards/550e8400-e29b-41d4-a716-446655440000/abcdef012345", "/cards/:id/:id"],
    ["/cards/" + "x".repeat(65), "/cards/:id"],
    ["/login/fake%2Dpassword/test%40example.com", "/login/:id/:id"],
    ["/reset/abcde12345abcde12345abcde12345abcde12345", "/reset/:id"],
    ["/" + "segment/".repeat(45), null],
    ["https://example.com/api/items", null],
    ["file:///api/items", null],
    ["http://localhost:8080/api/items", "//localhost:8080/api/items"],
  ];
  for (const [url, expected] of cases) assert.equal(path(url!), expected);
});

test("E shared expectation patterns", () => {
  for (const [key, cases] of Object.entries(matchCases["pattern-cases"] as Record<string, [unknown, boolean][]>)) {
    for (const [value, valid] of cases) {
      const input = { ...flowData("items"), [key]: value };
      const parse = () => parseFlowsText(JSON.stringify({ flows: [input] }), "flows.json");
      if (valid) assert.doesNotThrow(parse, JSON.stringify(input));
      else assert.throws(parse, ConfigError, JSON.stringify(input));
    }
  }
});

function fetchResponse(url: URL, method = "GET", status = 200) {
  return {
    url: () => url.href,
    status: () => status,
    fromServiceWorker: () => false,
    request: () => ({ resourceType: () => "fetch", method: () => method }),
  };
}

test("E shared observed shapes at recording", () => {
  const base = new URL("http://localhost/");
  for (const [path, valid, normalized] of matchCases["observed-cases"].paths) {
    const obs = createObservation(base, [], new Set());
    const url = path === null ? "about:blank" : new URL(path, base).href;
    obs.route(url);
    assert.deepEqual(obs.data.routes, [normalized], url);
    assert.equal(obs.shot(url), normalized, url);
    assert.equal(normalized === path, valid, url);
  }
  for (const [entry, valid, normalized] of matchCases["observed-cases"].api) {
    const [method, path, status] = entry.split(" ");
    const obs = createObservation(base, [], new Set());
    obs.response(fetchResponse(new URL(path, base), method, Number(status)));
    assert.deepEqual(obs.data.api, valid ? [entry] : normalized ? [normalized] : [], entry);
  }
});

test("E API recording requires loopback even for same-origin responses", () => {
  const internal = "http://localhost:3000/";
  const external = "https://app.example.test/";
  for (const [base, target, expected] of [
    [internal, internal, ["GET /api/items 200"]],
    [internal, "http://localhost:8080/", ["GET //localhost:8080/api/items 200"]],
    [internal, external, []],
    [external, external, []],
    [external, "https://other.example.test/", []],
    [external, internal, ["GET //localhost:3000/api/items 200"]],
  ] as const) {
    const obs = createObservation(new URL(base), [], new Set());
    obs.response(fetchResponse(new URL("api/items", target)));
    assert.deepEqual(obs.data.api, expected, JSON.stringify({ base, target }));
  }
});

test("E route, screenshot, and API observations share loopback rules", () => {
  const privateHost = [10, 0, 0, 1].join(".");
  const targets = [
    ["http://127.0.0.1:3100", ""],
    ["http://127.0.0.2:3200", "//127.0.0.2:3200"],
    ["http://localhost:3200", "//localhost:3200"],
    ["http://[::1]:3200", "//[::1]:3200"],
    [`http://${privateHost}`, null],
    ["http://example.test", null],
  ] as const;
  const base = new URL("http://127.0.0.1:3100");
  const cases = (pathname: string): [URL, string | null][] => [
    ...targets.map(([origin, prefix]): [URL, string | null] => [
      new URL(pathname, origin), prefix === null ? null : prefix + pathname,
    ]),
    [new URL(base.origin + "//127.0.0.2:3200" + pathname), null],
    [new URL("/a//b", base), "/a//b"],
  ];
  for (const [page, observedPage] of cases("/items")) {
    for (const [request, observedRequest] of cases("/api/items")) {
      const obs = createObservation(base, [], new Set());
      obs.route(page.href);
      obs.data.shots.push(obs.shot(page.href));
      obs.response(fetchResponse(request));
      assert.deepEqual(obs.data, {
        routes: [observedPage],
        shots: [observedPage],
        api: observedRequest === null ? [] : [`GET ${observedRequest} 200`],
        truncated: false,
      }, JSON.stringify({ base, page, request }));
    }
  }

  const external = new URL("http://example.test/items");
  const obs = createObservation(external, [], new Set());
  obs.route(external.href);
  obs.data.shots.push(obs.shot(external.href));
  obs.response(fetchResponse(external));
  assert.deepEqual(obs.data, { routes: [null], shots: [null], api: [], truncated: false });
});

test("E shared loopback hosts at recording and expectation parsing", () => {
  const base = new URL("http://localhost:3000/");
  for (const [value, allowed] of matchCases["loopback-cases"]) {
    const host = Array.isArray(value) ? value.join(".") : value;
    assert.equal(isLoopbackHost(host), allowed, host);
    const path = `//${host}:8080/api/items`;
    const target = new URL(path, base);
    const obs = createObservation(base, [], new Set());
    obs.response(fetchResponse(target));
    assert.deepEqual(obs.data.api, allowed ? [`GET ${path} 200`] : [], host);
    for (const expect of [{ expect_route: path }, { expect_api: [`GET ${path}`] }]) {
      const parse = () => parseFlowsText(JSON.stringify({
        flows: [{ ...flowData("items"), ...expect }],
      }), "flows.json");
      if (allowed) assert.doesNotThrow(parse, host);
      else assert.throws(parse, ConfigError, host);
    }
  }
});

test("E unavailable observations use null and preserve publish safety", () => {
  const base = new URL("http://localhost/");
  const longPath = new URL("x".repeat(60) + "/y".repeat(125) + "/short/".repeat(45), base);
  for (const secret of ["redacted", "/:redacted", "/", "null"]) {
    const obs = createObservation(base, [secret], new Set());
    obs.route(longPath.href);
    obs.response(fetchResponse(longPath));
    obs.data.shots.push(obs.shot(longPath.href), obs.shot("https://other.example.test/"));
    assert.deepEqual(obs.data.routes, [null]);
    assert.deepEqual(obs.data.api, []);
    assert.deepEqual(obs.data.shots, [null, null]);
    assert.deepEqual(suspiciousLines(JSON.stringify(obs.data, null, 2), [secret]), []);
  }
  assert.deepEqual(suspiciousLines('{"shots":[null,"/null"]}', ["null"]), [1]);
  assert.deepEqual(suspiciousLines("plain text containing null", ["null"]), [1]);
});

test("E3 new flow keys validate at flow level only", () => {
  const flow = flowData("items");
  for (const extra of [{ steps: [{ goto: "/", expect_route: "/items" }] }, { steps: [{ goto: "/", expect_api: [] }] }]) {
    assert.throws(() => parseFlowsText(JSON.stringify({ flows: [{ ...flow, ...extra }] }), "flows.json"), ConfigError);
  }
  for (const extra of [{ expect_route: "/items" }, { expect_api: [] }]) {
    assert.throws(() => parseFlowsText(JSON.stringify({ ...extra, flows: [flow] }), "flows.json"), ConfigError);
  }
  assert.throws(() => parseFlowsText(JSON.stringify({ flows: [{ ...flow, expect_route: "/items/abcdef012345" }] }),
    "flows.json"), /use :param for id-like segments/);
  const valid = parseFlowsText(`flows:
  - id: items
    desc: Items
    criteria: [Visible]
    expect_route: "/#/items/:id"
    expect_api:
      - "GET //localhost:8080/api/items/:id"
      - "POST /api/items 201"
    steps:
      - goto: "/"
`, "flows.yaml");
  assert.deepEqual(valid.flows[0].expect, {
    route: "/#/items/:id", api: ["GET //localhost:8080/api/items/:id", "POST /api/items 201"],
  });
});

function observationRun(t: { after: (f: () => void) => void }, file: Record<string, unknown>,
  responses: Record<string, unknown>[] = [], env: Record<string, string> = {}) {
  const d = tmp();
  t.after(() => rmSync(d, { recursive: true, force: true }));
  writeFileSync(join(d, "flows.json"), JSON.stringify({ baseUrl: "http://localhost:3000/", ...file }));
  const log = join(d, "playwright.log");
  const run = cli(["run", "--flows", "flows.json", "--out", "out"], {
    APP_CHECK_PLAYWRIGHT: fakePw, ACME_RESPONSES: JSON.stringify(responses), ACME_PLAYWRIGHT_LOG: log, ...env,
  }, d);
  return { run, log: readFileSync(log, "utf8"), json: readFileSync(join(d, "out/report.json"), "utf8"),
    markdown: readFileSync(join(d, "out/report.md"), "utf8") };
}

test("E CLI preserves shot order when an oversized URL is unavailable", (t) => {
  const { run, json } = observationRun(t, {
    env: ["ACME_A", "ACME_B", "ACME_C"],
    flows: [flowData("items", [
      { goto: "/short".repeat(60) }, { screenshot: "one" },
      { goto: "/items" }, { screenshot: "two" },
    ])],
  }, [], { ACME_A: "redacted", ACME_B: "omitted", ACME_C: "hidden" });
  assert.equal(run.status, 0, run.stderr);
  const [flow] = JSON.parse(json).flows;
  assert.equal(flow.screenshots.length, 2);
  assert.deepEqual(flow.observed.shots, [null, "/items"]);
  assert.deepEqual(flow.observed.routes, [null, "/items"]);
});

test("E CLI matches a real /:hidden URL against /:slug", (t) => {
  const { run, json } = observationRun(t, {
    flows: [{ ...flowData("items", [{ goto: "/:hidden" }]), expect_route: "/:slug" }],
  });
  assert.equal(run.status, 0, run.stderr);
  const [flow] = JSON.parse(json).flows;
  assert.equal(flow.status, "passed");
  assert.deepEqual(flow.observed.shots, ["/:hidden"]);
});

test("E solo preserves the base URL policy", (t) => {
  const d = tmp();
  t.after(() => rmSync(d, { recursive: true, force: true }));
  writeFileSync(join(d, "flows.json"), JSON.stringify({
    flows: [flowData("items", [{ goto: "/items" }])],
  }));
  for (const [url, status] of [
    ["http://0.0.0.0:3100", 0],
    ["http://localhost:3100", 0],
    ["http://127.0.0.1:3100", 0],
    ["http://[::1]:3100", 0],
    ["file:///index.html", 0],
    ["http://127.0.0.2:3100", 2],
  ] as const) {
    const out = `out-${new URL(url).hostname.replace(/[^\w.]/g, "_")}`;
    const run = cli(["run", "--mode", "solo", "--base-url", url, "--flows", "flows.json", "--out", out],
      { APP_CHECK_PLAYWRIGHT: fakePw }, d);
    assert.equal(run.status, status, `${url}: ${run.stderr}`);
    if (status === 0) {
      const [flow] = JSON.parse(readFileSync(join(d, out, "report.json"), "utf8")).flows;
      assert.equal(flow.status, "passed", url);
    } else {
      assert.match(run.stderr, /solo/);
    }
  }
});

test("E sandbox CLI records a same-origin API on 127.0.0.2", (t) => {
  const d = tmp();
  t.after(() => rmSync(d, { recursive: true, force: true }));
  writeFileSync(join(d, "flows.json"), JSON.stringify({
    flows: [{ ...flowData("items", [{ goto: "/items" }]), expect_api: ["GET /api/items"] }],
  }));
  const run = cli(["run", "--mode", "sandbox", "--base-url", "http://127.0.0.2:3100",
    "--flows", "flows.json", "--out", "out"], {
    APP_CHECK_PLAYWRIGHT: fakePw, ACME_RESPONSES: JSON.stringify([{ path: "/api/items" }]),
  }, d);
  assert.equal(run.status, 0, run.stderr);
  const [flow] = JSON.parse(readFileSync(join(d, "out/report.json"), "utf8")).flows;
  assert.equal(flow.status, "passed");
  assert.deepEqual(flow.observed.api, ["GET /api/items 200"]);
});

test("E4 keeps ordered unique observations within the limits and a path for each screenshot", (t) => {
  const steps = [...Array.from({ length: 101 }, (_, i) => ({ goto: `/page-${i}` })),
    ...Array.from({ length: 3 }, (_, i) => ({ screenshot: `shot-${i}` }))];
  const paths = [{ path: "/api/first" }, ...Array.from({ length: 400 }, (_, i) => ({ path: `/api/call-${i}` }))];
  const { json, run } = observationRun(t, { flows: [flowData("items", steps)] }, paths);
  assert.equal(run.status, 0, run.stderr);
  const [{ observed, screenshots }] = JSON.parse(json).flows;
  assert.equal(observed.routes.length, 100);
  assert.deepEqual(observed.routes.slice(0, 2), ["/page-0", "/page-1"]);
  assert.equal(observed.api.length, 300);
  assert.deepEqual(observed.api.slice(0, 2), ["GET /api/first 200", "GET /api/call-0 200"]);
  assert.equal(observed.truncated, true);
  assert.equal(observed.shots.length, screenshots.length);
  assert.deepEqual(observed.shots, ["/page-100", "/page-100", "/page-100"]);
  const duplicate = observationRun(t, { flows: [flowData("items", [{ goto: "/" }])] }, Array(5).fill(paths[0]));
  assert.deepEqual(JSON.parse(duplicate.json).flows[0].observed, {
    routes: ["/"], shots: ["/"], api: ["GET /api/first 200"], truncated: false,
  });
});

test("E5 run checks every explicit API expectation and response status", (t) => {
  const flow = flowData("items", [{ goto: "/" }]);
  for (const [status, expected] of [[201, 0], [undefined, 1], [500, 1], [200, 1]]) {
    const responses: Record<string, unknown>[] = [{ path: "/api/items/7" }];
    const expectation = "POST /api/items/:id/notes 201";
    if (status !== undefined) responses.push({ path: "/api/items/7/notes", method: "POST", status });
    const { run, json } = observationRun(t, {
      flows: [{ ...flow, expect_api: ["GET /api/items/:id", expectation] }],
    }, responses);
    assert.equal(run.status, expected, run.stderr);
    const [{ error }] = JSON.parse(json).flows;
    assert.equal(error, expected ? `expected API call not observed: ${expectation}` : undefined);
  }
});

test("E6 an earlier visit cannot satisfy an explicit route when the screenshot is on login", (t) => {
  const { run, json } = observationRun(t, { flows: [
    { ...flowData("items", [{ goto: "/cards/1" }, { screenshot: "proof" }]), expect_route: "/cards/:id" },
  ] }, [], { ACME_REDIRECT: "/login" });
  assert.equal(run.status, 1, run.stderr);
  const [flow] = JSON.parse(json).flows;
  assert.deepEqual(flow.observed.routes, ["/cards/:id", "/login"]);
  assert.deepEqual(flow.observed.shots, ["/login"]);
  assert.equal(flow.error, "expected route not captured: /cards/:id (captured: /login)");
});

test("E7 runner warns about an implicit route mismatch and preserves passed status", (t) => {
  const f = signedRunnerFixture(t, { flows: [
    { ...flowData("items", [{ goto: "/login" }]), route: "/cards/:id" },
  ] });
  const result = f.run(0);
  assert.equal(f.report().flows[0].status, "passed");
  assert.match(result.stderr, /note: flow items never captured its route \/cards\/:id; the merge gate will not count it/);
});

test("E8 observed paths never expose environment secrets or TOTP codes or consult payload accessors", (t) => {
  const password = "fake-pw-for-acme";
  const otp = otpFlow([{ click: "#submit" }, { screenshot: "proof" }]);
  const { run, log, json, markdown } = observationRun(t, {
    ...otp, env: [...otp.env, "ACME_PASS"], login: [{ goto: "/" }, ...otp.login],
  }, [
    { path: `/api/${password}?password=${password}` },
    { path: "/api/check/otp-{code}?code={code}", at: "#submit" },
  ], { ACME_PASS: password, ACME_OTP: "JBSWY3DPEHPK3PXP", ACME_REDIRECT: `/verify/${password}?p=${password}` });
  assert.equal(run.status, 0, run.stderr);
  const calls = log.trim().split("\n").map((line) => JSON.parse(line));
  const code = calls.find(([action]) => action === "fill")[2];
  assert.match(code, /^\d{6}$/);
  for (const output of [json, markdown, run.stdout, run.stderr]) {
    assert.ok(!output.includes(password) && !output.includes(code), "Secret in report or command output");
  }
  assert.ok(!calls.some(([action]) => action === "unexpected network accessor"));
  assert.deepEqual(JSON.parse(json).flows[0].observed, {
    routes: ["/", "/verify/:id"], shots: ["/verify/:id"],
    api: ["GET /api/:id 200", "GET /api/check/:id 200"], truncated: false,
  });
});

test("E9 records fetch, xhr and non-GET documents but excludes service workers and static resources", (t) => {
  const { json, run } = observationRun(t, { flows: [flowData("items", [{ goto: "/" }])] }, [
    { path: "/worker", worker: true }, { path: "/image", type: "image" },
    { path: "/script", type: "script" }, { path: "/css", type: "stylesheet" },
    { path: "/submit", method: "POST", type: "document" }, { path: "/page", type: "document" },
    { path: "/api/fetch" }, { path: "/api/xhr", type: "xhr" },
  ]);
  assert.equal(run.status, 0, run.stderr);
  assert.deepEqual(JSON.parse(json).flows[0].observed.api, [
    "POST /submit 200", "GET /api/fetch 200", "GET /api/xhr 200",
  ]);
});

test("E10 and E12 observed publish-safe endpoints and expectations are signed in the published blob", (t) => {
  const paths = ["/api/auth/session", "/api/token", "/api/password-reset"];
  const expect_api = paths.map((path) => `GET ${path}`);
  const f = signedRunnerFixture(t, { flows: [{ ...flowData("login", [{ goto: "/login" }]),
    expect_route: "/login", expect_api }] });
  const { args, ssh, allowed } = signingFixture(t);
  f.run(0, [...f.argv, ...args, "--publish", "--run-id", "observed"], {
    ACME_RESPONSES: JSON.stringify(paths.map((path) => ({ path }))),
  });
  const raw = spawnSync("git", ["-C", f.bare, "show", "app-check-evidence:pr-7/observed/report.json"]);
  assert.equal(raw.status, 0, String(raw.stderr));
  ssh(["-Y", "verify", "-f", allowed, "-I", "app-check-runner", "-n", "app-check",
    "-s", join(f.out, "report.json.sig")], raw.stdout);
  const [{ observed, expect }] = JSON.parse(raw.stdout.toString()).flows;
  assert.deepEqual(observed.api, paths.map((path) => `GET ${path} 200`));
  assert.deepEqual(expect, { route: "/login", api: expect_api });
});

test("E11 preserves explicit expectations and omits unconfigured expectations and skipped observations", (t) => {
  const empty = { ...flowData("explicit", [{ goto: "/login" }]), expect_route: "/login/", expect_api: [] };
  const implicit = { ...empty, id: "implicit", expect_route: undefined, expect_api: undefined };
  const skipped = { ...empty, id: "skipped", skip: "Fixture" };
  const { json, run } = observationRun(t, { flows: [empty, implicit, skipped] });
  assert.equal(run.status, 0, run.stderr);
  const [a, b, c] = JSON.parse(json).flows;
  assert.deepEqual(a.expect, { route: "/login/", api: [] });
  assert.equal(b.expect, undefined);
  assert.equal(c.observed, undefined);
  assert.deepEqual(c.expect, a.expect);
});

test("E14 a missing nonce overlay does not overwrite a failed step", (t) => {
  const f = signedRunnerFixture(t, { flows: [flowData("login", [{ click: "#fail" }])] });
  const { args } = signingFixture(t);
  f.run(1, [...f.argv, ...args], { ACME_REMOVE_NONCE: "1" });
  assert.equal(f.report().flows[0].error, "fixture step failed");
});

function stackFixture(t: { after: (f: () => void) => void }, opts: RunnerFixture = {}) {
  const f = runnerFixture(t, { ...opts, config: {
    build: "touch built.txt", start: "touch fixture-ready; exec sleep 30", ...opts.config,
    stack_env: ["ACME_KILL_MODE", "ACME_STACK_VALUE", ...(opts.config?.stack_env as string[] ?? [])],
  } });
  const script = join(FIX, "stack-wrapper.sh");
  const exec = `/bin/sh ${script} run`, kill = `/bin/sh ${script} kill`;
  const args = ["--stack-exec", exec, "--stack-kill", kill];
  const env = { ...f.env, ACME_WORK_ROOT: join(f.d, "work"),
    NODE_OPTIONS: `--import=${pathToFileURL(join(FIX, "stack-ready.mjs")).href}` };
  const run = (code: number, more: string[] = [], extra: Record<string, string> = {}) =>
    f.run(code, [...(more.includes("--ready-timeout") ? f.replace("--ready-timeout") : f.argv), ...args, ...more], { ...env, ...extra });
  const read = (file: string) => readFileSync(join(f.dir(), "repo", file), "utf8").trimEnd();
  const events = () => read("fixture-stack-events").split("\n");
  return { ...f, env, exec, kill, args, run, read, events };
}

test("stack wrappers require a pair and reject shell metacharacters", (t) => {
  const f = stackFixture(t);
  for (const args of [["--stack-exec", f.exec], ["--stack-kill", f.kill]]) {
    const result = cli(["runner", ...f.argv, ...args], f.env, f.d);
    assert.equal(result.status, 2);
    assert.match(result.stderr, /--stack-exec and --stack-kill must be supplied together/);
    assert.equal(f.readResult(result.stdout, result.stderr).phase, "args");
  }
  for (const [flag, prefix] of [["--stack-exec", f.exec], ["--stack-kill", f.kill]]) {
    for (const character of [";", "|", "&", "$", "`", "<", ">", "'", '"', "\\", " "]) {
      const args = f.args.slice();
      args[args.indexOf(flag) + 1] = character === " " ? "   " : prefix + character;
      const result = cli(["runner", ...f.argv, ...args], f.env, f.d);
      assert.equal(result.status, 2, result.stdout + result.stderr);
      assert.match(result.stderr, new RegExp(`${flag} requires a whitespace-separated prefix`));
    }
  }
  assert.ok(!existsSync(join(f.d, "work")));
});

test("stack uses base commands, isolates env and permissions, then signs and publishes", (t) => {
  const flow = { ...otpFlow([{ screenshot: "proof" }]), env: ["ACME_OTP", "ACME_PASS"],
    login: [{ fill: "#otp", totp: "ACME_OTP" }, { fill: "#pass", env: "ACME_PASS" }] };
  const f = stackFixture(t, { flow, headFiles: { ".app-check.yml": "build: exit 77\nstart: exit 78\n" },
    config: { build: "touch built.txt; git remote set-url origin ./fixture-unused.git", stack_env: ["ACME_TRANSPORT"] } });
  const { key, args, allowed, ssh } = signingFixture(t);
  const result = f.run(0, [...args, "--publish", "--run-id", "wrapped"], {
    ACME_PASS: "fixture-password", ACME_OTP: vectorSecret, GH_TOKEN: "fixture-gh-token",
    GITHUB_TOKEN: "fixture-github-token", APP_CHECK_SIGN_KEY: key, APP_CHECK_NONCE: D_NONCE,
    SSH_AUTH_SOCK: "fixture-agent", APP_CHECK_DEPLOY_KEY: "fixture-deploy-key",
    ACME_TRANSPORT: "ssh", GIT_SSH_COMMAND: "ssh", ACME_STACK_VALUE: "allowed",
  });
  assert.deepEqual(f.events(), ["build", "start", "kill"]);
  const work = realpathSync(join(f.dir(), "repo"));
  assert.equal(f.read("fixture-build.argv"), `build\n${work}`);
  assert.equal(f.read("fixture-start.argv"), `start\n${work}`);
  assert.equal(f.read("fixture-kill.argv"), work);
  assert.ok(existsSync(join(work, "built.txt")));
  for (const phase of ["build", "start", "kill"]) {
    const env = f.read(`fixture-${phase}.env`);
    assert.match(env, /^ACME_STACK_VALUE=allowed$/m);
    assert.match(env, /^CI=1$/m);
    assert.doesNotMatch(env, /^(ACME_OTP|ACME_PASS|GIT_SSH_COMMAND|GH_TOKEN|GITHUB_TOKEN|SSH_\w+|APP_CHECK_\w+)=/m);
    for (const secret of [key, D_NONCE, vectorSecret]) assert.ok(!env.includes(secret));
  }
  const requireSetgid = process.platform !== "darwin" && process.platform !== "freebsd";
  const workRootGid = statSync(f.env.ACME_WORK_ROOT).gid;
  for (const dir of [f.dir(), work, join(work, "flows"), join(work, ".git")]) {
    assert.equal(statSync(dir).mode & 0o070, 0o070);
    if (requireSetgid) assert.equal(statSync(dir).mode & 0o2000, 0o2000);
    else assert.equal(statSync(dir).gid, workRootGid);
  }
  assert.equal(statSync(join(work, "README.md")).mode & 0o070, 0o060);
  assert.equal(statSync(f.dir()).mode & 0o1777, 0o1770);
  assert.equal(statSync(join(f.dir(), "private")).mode & 0o077, 0);
  assert.equal(statSync(key).mode & 0o777, 0o600);
  for (const file of ["report.json", "report.json.sig", "report.md"]) {
    assert.ok(!existsSync(join(work, file)));
    assert.equal(statSync(join(f.dir(), "private", "out", file)).mode & 0o777, 0o600);
  }
  assert.ok(!existsSync(join(work, "out")));
  const launch = JSON.parse(readFileSync(f.browserLog, "utf8").split("\n")[0]);
  assert.equal(launch[0], "launch");
  assert.equal(launch[1].chromiumSandbox, true);
  assert.ok(!launch[1].args?.includes("--no-sandbox"));
  const report = readFileSync(join(f.out, "report.json"));
  assert.deepEqual(spawnSync("git", ["-C", f.bare, "show", result.res.evidence + "/report.json"]).stdout, report);
  ssh(["-Y", "verify", "-f", allowed, "-I", "app-check-runner", "-n", "app-check", "-s", join(f.out, "report.json.sig")], report);
});

test("direct build and start omit credentials from the stack environment", (t) => {
  const f = runnerFixture(t, {
    config: { build: "env > fixture-build.env", start: "env > fixture-start.env; exit 7", stack_env: ["ACME_VALUE"] },
    flow: { ...otpFlow([{ click: "#submit" }]), env: ["ACME_OTP", "ACME_PASS"],
      login: [{ fill: "#otp", totp: "ACME_OTP" }, { fill: "#pass", env: "ACME_PASS" }] },
  });
  const { key, args } = signingFixture(t);
  const extra = { ACME_OTP: vectorSecret, ACME_PASS: "fixture-password", APP_CHECK_NONCE: D_NONCE,
    APP_CHECK_SIGN_KEY: key, GH_TOKEN: "fixture-gh-token", GITHUB_TOKEN: "fixture-github-token",
    DEPLOY_KEY: "fixture-deploy-key", GIT_SSH_COMMAND: "fixture-ssh-command", ACME_VALUE: "allowed" };
  assert.equal(f.run(2, [...f.argv, ...args], extra).res.phase, "start");
  for (const name of ["fixture-build.env", "fixture-start.env"]) {
    const env = readFileSync(join(f.dir(), "repo", name), "utf8");
    assert.match(env, /^ACME_VALUE=allowed$/m);
    for (const [secret, value] of Object.entries(extra)) {
      if (secret === "ACME_VALUE") continue;
      assert.ok(!env.includes(secret + "=") && !env.includes(value), secret);
    }
  }
});

for (const scenario of [
  { name: "failed flow", code: 1, phase: null, flow: { flows: [flowData("login", [{ click: "#fail" }])] } },
  { name: "build timeout", code: 3, phase: "build", config: { build: "exec sleep 30" }, options: ["--build-timeout", "1"] },
  { name: "readiness timeout", code: 3, phase: "start", config: { start: "exec sleep 30" }, options: ["--ready-timeout", "1"] },
  { name: "tracked build change", code: 2, phase: "build", config: { build: "echo changed >> README.md" } },
  { name: "early start exit", code: 2, phase: "start", config: { start: "exit 7" } },
  { name: "flows timeout", code: 3, phase: "flows", flow: { flows: [flowData("login", [{ click: "#slow" }])] }, options: ["--flows-timeout", "1"] },
  { name: "flows error", code: 2, phase: "flows", options: ["--only", "missing"] },
]) {
  test(`stack kill runs after ${scenario.name}`, (t) => {
    const f = stackFixture(t, scenario);
    const result = f.run(scenario.code, scenario.options);
    assert.equal(result.res.phase, scenario.phase);
    assert.deepEqual(f.events(), scenario.phase === "build" ? ["build", "kill"] : ["build", "start", "kill"]);
    if (scenario.name === "flows timeout") assert.equal(f.report().totals.failed, 1);
    if (scenario.name === "tracked build change") assert.match(result.res.reason, /build changed tracked files or HEAD:.*README.md/);
  });
}

test("stack kill errors preserve the primary error and block signing after successful flows", (t) => {
  const failed = stackFixture(t, { config: { build: "exit 9" } });
  const first = failed.run(2, [], { ACME_KILL_MODE: "fail" });
  assert.match(first.res.reason, /Build exited with status 9/);
  assert.match(first.stderr, /--stack-kill failed: Stack cleanup exited with status 17/);
  assert.deepEqual(failed.events(), ["build", "kill"]);

  const passed = stackFixture(t);
  const { args } = signingFixture(t);
  const second = passed.run(2, args, { ACME_KILL_MODE: "fail" });
  assert.match(second.res.reason, /--stack-kill failed/);
  assert.doesNotMatch(second.stderr, /phase=sign/);
  assert.ok(!existsSync(passed.out));
});

test("stack kill hangs for at most its own deadline", (t) => {
  const f = stackFixture(t, { config: { start: "exit 7" } });
  const result = f.run(2, [], { ACME_KILL_MODE: "hang" });
  assert.match(result.stderr, /Stack cleanup timed out after 5 seconds/);
  assert.match(result.res.reason, /Stack exited before readiness \(status 7\)/);
  assert.ok(result.res.elapsed_s < 12);
  assert.deepEqual(f.events(), ["build", "start", "kill"]);
});

for (const signal of ["SIGINT", "SIGTERM"] as const) {
  test(`stack kill runs on ${signal}`, async (t) => {
    const f = stackFixture(t, { config: { start: "exec sleep 30" } });
    const { spawn } = await import("node:child_process");
    const child = spawn(process.execPath, [CLI, "runner", ...f.argv, ...f.args],
      { cwd: f.d, env: { ...process.env, ...f.env } });
    t.after(() => { child.kill("SIGKILL"); });
    let stdout = "", stderr = "";
    child.stdout.on("data", (buf) => { stdout += buf; });
    child.stderr.on("data", (buf) => { stderr += buf; });
    const done = new Promise((resolve) => child.once("close", resolve));
    for (let i = 0; i < 150; i++) {
      if (existsSync(f.env.ACME_WORK_ROOT) && readdirSync(f.env.ACME_WORK_ROOT).length &&
          existsSync(join(f.dir(), "repo", "fixture-start.pid"))) break;
      await new Promise((resolve) => setTimeout(resolve, 20));
    }
    assert.ok(existsSync(join(f.dir(), "repo", "fixture-start.pid")), stderr);
    child.kill(signal);
    assert.equal(await done, 2, stdout + stderr);
    assert.equal(f.readResult(stdout, stderr).reason, `Interrupted by ${signal}`);
    assert.deepEqual(f.events(), ["build", "start", "kill"]);
  });
}

test("public transport setting survives direct build", (t) => {
  const f = runnerFixture(t, { config: { stack_env: ["ACME_TRANSPORT"],
    build: 'test "$ACME_TRANSPORT" = ssh || exit 47', start: "exit 7" } });
  const result = f.run(2, f.argv, { GIT_SSH_COMMAND: "ssh", ACME_TRANSPORT: "ssh" });
  assert.equal(result.res.phase, "start", result.res.reason);
});

test("exported evidence in a shared parent stays private", (t) => {
  const f = stackFixture(t);
  chmodSync(f.d, 0o755);
  mkdirSync(f.out, { mode: 0o755 });
  f.run(0);
  const checkModes = (dir: string) => {
    assert.equal(statSync(dir).mode & 0o777, 0o700, dir);
    for (const entry of readdirSync(dir, { withFileTypes: true })) {
      const path = join(dir, entry.name);
      if (entry.isDirectory()) checkModes(path);
      else assert.equal(statSync(path).mode & 0o777, 0o600, path);
    }
  };
  checkModes(f.out);
});

test("Chromium receives sandboxed argv from run and both runner modes", { skip: !PW }, (t) => {
  const f = stackFixture(t);
  const shim = join(f.d, "browser-argv");
  const log = shim + ".log";
  writeFileSync(shim, '#!/bin/sh\nprintf "%s\\n" "$@" > "$0.log"\nexit 1\n', { mode: 0o700 });
  const env = { ...f.env, APP_CHECK_PLAYWRIGHT: PW!, APP_CHECK_CHROMIUM: shim };
  const flows = join(f.d, "flows.yaml");
  writeFileSync(flows, f.flow);
  for (const argv of [["run", "--flows", flows, "--out", f.out],
    ["runner", ...f.argv], ["runner", ...f.argv, ...f.args]]) {
    if (existsSync(log)) rmSync(log);
    if (existsSync(join(f.d, "work"))) rmSync(join(f.d, "work"), { recursive: true });
    const result = cli(argv, env, f.d);
    assert.ok(existsSync(log), result.stderr + result.stdout);
    assert.ok(!readFileSync(log, "utf8").split("\n").includes("--no-sandbox"), argv.join(" "));
  }
});

test("runner rejects stack_env aliases before build without leaking values", (t) => {
  const f = stackFixture(t, {
    config: { stack_env: ["ACME_ALIAS"] },
    flow: { ...otpFlow([{ click: "#submit" }]), env: ["ACME_OTP", "ACME_PASS"],
      login: [{ fill: "#otp", totp: "ACME_OTP" }, { fill: "#pass", env: "ACME_PASS" }] },
  });
  const { args, key } = signingFixture(t);
  const credential = "synthetic-fixture-only";
  for (const [name, value] of [
    ["DEPLOY_SSH_KEY", credential], ["DEPLOY_KEY_BACKUP", credential], ["SSH_AUTH_SOCK", credential],
    ["GH_OTHER", credential], ["GITHUB_OTHER", credential], ["APP_CHECK_OTHER", credential],
    ["GIT_SSH_COMMAND", credential], ["ACME_PASS", credential], ["ACME_OTP", vectorSecret],
    ["nonce", D_NONCE], ["key", key],
  ]) {
    const result = f.run(2, args, { ACME_PASS: "fixture-password", ACME_OTP: vectorSecret, [name]: value, ACME_ALIAS: value });
    assert.equal(result.res.phase, "config");
    assert.equal(result.res.reason, "Forbidden values in stack_env variables: ACME_ALIAS");
    assert.ok(!(result.stderr + result.stdout).includes(value));
    assert.doesNotMatch(result.stderr, /phase=build/);
  }
});

test("wrapper tree checks and publish ignore checkout hooks and fsmonitor", (t) => {
  const f = stackFixture(t, {
    headFiles: { "fixture-hook.sh": "#!/bin/sh\ntouch fixture-hook-ran\nexit 1\n" },
    config: { build: [
      "set -e",
      "mkdir -p fixture-hooks .git/hooks",
      "cp fixture-hook.sh .git/hooks/pre-push",
      "chmod +x .git/hooks/pre-push",
      "cp .git/hooks/pre-push fixture-hooks/pre-push",
      "git config core.fsmonitor $PWD/fixture-hooks/pre-push",
      "git config core.hooksPath $PWD/fixture-hooks",
    ].join("; ") },
  });
  const result = f.run(0, ["--publish", "--run-id", "checkout-hooks"]);
  assert.equal(f.report().treeClean, true);
  assert.deepEqual(f.events(), ["build", "start", "kill"]);
  assert.ok(!existsSync(join(f.dir(), "repo", "fixture-hook-ran")));
  assert.ok(!existsSync(join(f.dir(), "private", "publish", "fixture-hook-ran")));
  assert.equal(result.res.evidence, "app-check-evidence:pr-7/checkout-hooks");
  assert.equal(gitT(f.bare, "show", result.res.evidence + "/report.json"), readFileSync(join(f.out, "report.json"), "utf8").trim());
});

test("ordinary HEAD change rejects build", (t) => {
  const f = stackFixture(t, { config: { build: "git checkout --quiet --detach refs/app-check/base" } });
  const result = f.run(2);
  assert.equal(result.res.phase, "build");
  assert.match(result.res.reason, /build changed tracked files or HEAD/);
  assert.deepEqual(f.events(), ["build", "kill"]);
});

for (const [selector, code] of [["#fail", 1], ["#slow", 3]] as const) {
  test("cleanup failure preserves flow exit " + code, (t) => {
    const f = stackFixture(t, { flow: { flows: [flowData("login", [{ click: selector }])] } });
    const { args } = signingFixture(t);
    const result = f.run(code, [...args, "--flows-timeout", "1"], { ACME_KILL_MODE: "fail" });
    assert.match(result.stderr, /--stack-kill failed/);
    assert.doesNotMatch(result.stderr, /phase=sign/);
    assert.deepEqual(f.events(), ["build", "start", "kill"]);
  });
}

test("compares forbidden values at the 16-character boundary", (t) => {
  const f = stackFixture(t, { config: { stack_env: ["ACME_ALIAS"], build: "exit 19" } });
  for (const length of [15, 16]) {
    const value = "x".repeat(length);
    const result = f.run(2, [], { ACME_ALIAS: value, GITHUB_TOKEN: value });
    assert.equal(result.res.phase, length === 15 ? "build" : "config");
    assert.ok(!result.res.reason.includes(value));
  }
});

test("wrapper accepts an inherited checkout group on Darwin without setgid", (t) => {
  const f = stackFixture(t);
  f.run(0, [], { ACME_STACK_PLATFORM: "darwin" });
  assert.deepEqual(f.events(), ["build", "start", "kill"]);
});

for (const { name, platform, fault, message, rel } of [
  { name: "Linux loses setgid", platform: "linux", fault: "", message: /require setgid/, rel: "repo/flows" },
  { name: "Darwin inherits a different group", platform: "darwin", fault: "group", message: /group mismatch/, rel: "repo/flows" },
  { name: "checkout loses group write", platform: "darwin", fault: "checkout-mode", message: /require group rwx/, rel: "repo/flows" },
  { name: "per-run parent loses group write", platform: "darwin", fault: "parent-mode", message: /require group rwx/, rel: "" },
]) {
  test(`wrapper rejects directory permissions before build when ${name}`, (t) => {
    const f = stackFixture(t);
    const result = f.run(2, [], { ACME_STACK_PLATFORM: platform, ACME_STACK_DIRECTORY_FAULT: fault });
    assert.match(result.res.reason, message);
    const path = join(realpathSync(f.dir()), rel);
    assert.ok(result.res.reason.includes(`${path} (mode 0o`), result.res.reason);
    assert.match(result.res.reason, /mode 0o[0-7]+/);
    assert.doesNotMatch(result.stderr, /phase=build/);
    assert.ok(!existsSync(join(f.dir(), "repo", "fixture-stack-events")));
  });
}

test("F1 shared approval ledger cases", () => {
  for (const { name, text, ok } of JSON.parse(readFileSync(join(FIX, "approved-flows-cases.json"), "utf8"))) {
    const parse = () => parseApprovedFlows(Buffer.from(text));
    if (ok) assert.doesNotThrow(parse, name);
    else assert.throws(parse, ConfigError, name);
  }
});

test("F2 shared effective flow selection cases", () => {
  const file = { path: "flows/main.yaml", blob: "a".repeat(40), sha256: "b".repeat(64) };
  for (const { name, base, head, ledger, source } of JSON.parse(readFileSync(join(FIX, "flow-select-cases.json"), "utf8"))) {
    const { files } = selectFlowFiles(base ? [file] : [],
      head ? [{ ...file, blob: head.repeat(40), sha256: "a".repeat(64) }] : [],
      parseApprovedFlows(Buffer.from(ledger)), "acme/app");
    assert.deepEqual(files.map((row) => row.source), source ? [source] : [], name);
    if (source === "approved") assert.equal(files[0].blob, head.repeat(40), name);
    if (source === "base") assert.deepEqual(files[0], { ...file, source }, name);
  }
});

test("F3–F9 runner uses exact approved head blobs, with base fallback", async (t) => {
  for (const mode of ["modified", "added", "deleted", "unapproved", "added without approval", "no flag", "duplicate"]) {
    await t.test(mode, (t) => {
      const name = mode === "duplicate" ? "login" : "new";
      const source = toYaml({ flows: [flowData(name)] }).trimStart().replaceAll("\n", "\r\n");
      const path = ["added", "added without approval", "duplicate"].includes(mode) ? "flows/new.yaml" : "flows/main.yaml";
      const f = runnerFixture(t, { headFiles: { [path]: source },
        config: { base_url: "http://127.0.0.1:49152/", start: "exec sleep 30" } });
      if (mode === "deleted") {
        const head = bareCommit(f.bare, { ".app-check.yml": "not used\n" }, f.base);
        gitT(f.bare, "update-ref", "refs/pull/7/head", head);
        f.argv[f.argv.indexOf("--head") + 1] = head;
      }
      const directory = tmp(), ledger = join(directory, "approvals.jsonl");
      t.after(() => rmSync(directory, { recursive: true, force: true }));
      const sha256 = createHash("sha256").update(source).digest("hex");
      const approved = !["unapproved", "added without approval"].includes(mode);
      writeFileSync(ledger, approved ? JSON.stringify({ repo: "ACME/APP", path, sha256, ticket: "FR-FIXTURE" }) : "");
      const preload = pathToFileURL(join(dirname(fakePw), "ready.mjs")).href;
      const args = mode === "no flag" ? f.argv : [...f.argv, "--approved-flows", ledger];
      const p = f.run(mode === "duplicate" ? 2 : 0, args, { NODE_OPTIONS: `--import=${preload}` });
      assert.doesNotMatch(p.stdout + p.stderr, /FR-FIXTURE/);
      if (mode === "duplicate") {
        assert.equal(p.res.phase, "config");
        assert.match(p.res.reason, /duplicate/i);
        return;
      }
      const report = f.report();
      assert.doesNotMatch(JSON.stringify(report), /FR-FIXTURE/);
      if (["modified", "added"].includes(mode)) {
        const blob = gitT(f.bare, "rev-parse", `${f.head}:${path}`);
        assert.deepEqual(report.flowFiles.find((entry) => entry.path === path), { path, blob, sha256, source: "approved" });
        assert.ok(report.flows.some((flow) => flow.id === "new"));
      } else {
        assert.deepEqual(report.flowFiles.map((entry) => entry.source), ["base"]);
        assert.deepEqual(report.flows.map((flow) => flow.id), ["login", "dashboard"]);
      }
      if (mode === "unapproved") assert.match(p.stderr, /not approved; base version applies/);
      if (mode === "added without approval") assert.match(p.stderr, /not approved; ignored/);
    });
  }
});

test("F7 invalid ledgers fail before cloning and do not echo their content", (t) => {
  const f = runnerFixture(t);
  const directory = tmp(), ledger = join(directory, "approvals.jsonl");
  t.after(() => rmSync(directory, { recursive: true, force: true }));
  writeFileSync(ledger, "# comment\nFIXTURE-DO-NOT-LOG");
  writeFileSync(join(f.d, "approvals.jsonl"), "");
  for (const path of [ledger, "approvals.jsonl", join(directory, "absent")]) {
    const p = f.run(2, [...f.argv, "--approved-flows", path]);
    assert.equal(p.res.phase, "args");
    assert.doesNotMatch(p.stdout + p.stderr, /phase=clone|FIXTURE-DO-NOT-LOG/);
    if (path === ledger) assert.match(p.res.reason, /line 2/);
  }
});

test("F1 runner with the flag selects approved HEAD flows for normalized directories", (t) => {
  const directory = tmp();
  t.after(() => rmSync(directory, { recursive: true, force: true }));
  const ledger = join(directory, "approvals.jsonl");
  const path = "flows/main.yaml";
  const source = toYaml({ flows: [flowData("approved")] }).trimStart();
  const sha256 = createHash("sha256").update(source).digest("hex");
  writeFileSync(ledger, JSON.stringify({ repo: "acme/app", path, sha256, ticket: "FR-FIXTURE" }));
  const preload = pathToFileURL(join(dirname(fakePw), "ready.mjs")).href;
  for (const flows_dir of ["flows/", "flows//"]) {
    const f = runnerFixture(t, { headFiles: { [path]: source },
      config: { flows_dir, base_url: "http://127.0.0.1:49152/", start: "exec sleep 30" } });
    f.run(0, [...f.argv, "--approved-flows", ledger], { NODE_OPTIONS: `--import=${preload}` });
    const report = f.report();
    assert.equal(report.config.flows_dir, "flows");
    assert.deepEqual(report.flowFiles, [{ path, sha256, source: "approved", blob: gitT(f.bare, "rev-parse", `${f.head}:${path}`) }]);
    assert.deepEqual(report.flows.map((flow) => flow.id), ["approved"]);
  }
});

test("F47 shared flow format cases", () => {
  for (const { name, text, path, ok } of JSON.parse(readFileSync(join(FIX, "flow-cases.json"), "utf8"))) {
    const parse = () => parseFlowsText(text, path);
    if (ok) assert.doesNotThrow(parse, name);
    else assert.throws(parse, ConfigError, name);
  }
});

test("F47 YAML parser cases from main", () => {
  for (const { name, text, ok } of JSON.parse(readFileSync(join(FIX, "yaml-parse-cases.json"), "utf8"))) {
    const parse = () => parseFlowsText(text, "flows.yaml");
    if (ok) assert.doesNotThrow(parse, name);
    else assert.throws(parse, ConfigError, name);
  }
});

const localLintCases = JSON.parse(readFileSync(join(FIX, "lint-local-cases.json"), "utf8"));
function localLint(t: TestContext, flow: object, args: string[]) {
  const cwd = tmp();
  t.after(() => rmSync(cwd, { recursive: true, force: true }));
  writeFileSync(join(cwd, "flows.json"), JSON.stringify({ flows: [flow] }));
  const proc = spawnSync("python3", [join(dirname(CLI), "../app-gate.py"), "flows-lint", ...args, "--json"],
    { cwd, encoding: "utf8", timeout: 30_000 });
  assert.ifError(proc.error);
  return { status: proc.status, report: JSON.parse(proc.stdout) };
}

for (const { name, text, verdict, code, rules } of localLintCases.shortAssertion.cases) {
  test(`L07 assertion with ${name}`, (t) => {
    const flow = { ...localLintCases.shortAssertion.flow, steps: [{ "expect-text": "#status", text }] };
    const { status, report } = localLint(t, flow, ["--files", "flows.json"]);
    assert.equal(status, code);
    assert.equal(report.verdict, verdict);
    assert.deepEqual(report.files[0].findings.map((item: { rule: string }) => item.rule), rules);
  });
}

for (const { name, args } of localLintCases.invalidPaths.cases) {
  test(`flows-lint rejects ${name}`, (t) => {
    const { status, report } = localLint(t, localLintCases.invalidPaths.flow, args);
    assert.equal(status, 2);
    assert.equal(report.verdict, "error");
    assert.deepEqual(report.notes, []);
  });
}

type RunEnvCase = {
  name: string; offset?: string; expected?: number; real?: boolean; shell?: boolean; legacy?: boolean; wrapper?: boolean;
  setup?: string; tracked?: boolean; contents?: string; append?: string; password?: string; seed?: string; reason?: string;
  early?: boolean; missing?: boolean; alias?: boolean; simulated?: boolean; absent?: boolean; artifact?: boolean; noOffset?: boolean;
  totpArtifact?: boolean; totpInNonce?: boolean;
};
const runtimeCases: RunEnvCase[] = JSON.parse(readFileSync(join(FIX, "run-env-cases.json"), "utf8"));
for (const row of runtimeCases) {
  test(`run env: ${row.name}`, { timeout: 30_000 }, (t) => {
    const password = row.password ?? "fixture-password-123", seed = row.seed ?? "JBSWY3DPEHPK3PXP";
    const offset = row.offset ?? "0", fromFile = !row.shell && !row.legacy;
    const offsetLine = row.noOffset ? "" : `TEST_CLOCK_OFFSET=${offset}\n`;
    const contents = (row.contents ?? `ACME_PASS=${password}\nACME_OTP=${seed}\n${offsetLine}`) + (row.append ?? "");
    const port = randomInt(49152, 65536), url = `http://127.0.0.1:${port}/`;
    const setup = row.absent || row.tracked || !fromFile ? ":" :
      `mkdir -p run; printf %s ${JSON.stringify(Buffer.from(contents).toString("base64"))} | base64 -d > run/vars; ${row.setup ?? ":"}`;
    const encodedLogin = Buffer.from(JSON.stringify([password, seed, offset])).toString("base64");
    const launch = row.real ? `exec "${process.execPath}" "${join(FIX, "run-env-stack.mjs")}" ${port} ${encodedLogin}` :
      "touch fixture-ready; exec sleep 30";
    const flow = {
      env: ["ACME_PASS", "ACME_OTP", ...(row.missing ? ["ACME_REQUIRED"] : [])],
      login: [{ goto: "/" }, { fill: "#pass", env: "ACME_PASS" }, { fill: "#otp", totp: "ACME_OTP" }, { click: "#submit" }],
      flows: [{ ...flowData("login", row.missing ? [{ fill: "#extra", env: "ACME_REQUIRED" }] : [{ screenshot: "proof" }]),
        desc: `sign in using ${password}` }],
    };
    const config = {
      base_url: url,
      ...(!row.legacy && !row.noOffset ? { totp_offset_env: "TEST_CLOCK_OFFSET" } : {}),
      ...(fromFile ? { run_env_file: "run/vars", run_env: ["ACME_PASS", "ACME_OTP"] } : {}),
      ...(row.alias ? { stack_env: ["ACME_PASS"] } : {}),
      start: fromFile ? [
        'test -z "${ACME_PASS+x}${ACME_OTP+x}" || exit 13',
        ...(row.noOffset ? [] : ['test -z "${TEST_CLOCK_OFFSET+x}" || exit 13']),
        setup,
        `printf %s ${Buffer.from(`${password}\n${seed}\n`).toString("base64")} | base64 -d >&2`,
        launch,
      ].join("; ") : launch,
    };
    const headFiles = {
      ...(row.tracked ? { "run/vars": contents } : {}),
      ...(fromFile ? { ".app-check.yml": "run_env_file: ignored-by-runner\n" } : {}),
    };
    const fixture = { port, flow, config, headFiles };
    const wrapped = row.wrapper ? stackFixture(t, fixture) : undefined;
    const f = wrapped ?? runnerFixture(t, fixture);
    const { args: signing } = signingFixture(t);
    const env: Record<string, string> = {
      ...(!row.real ? {
        ACME_WORK_ROOT: join(f.d, "work"),
        NODE_OPTIONS: `--import=${pathToFileURL(join(FIX, "stack-ready.mjs")).href}`,
      } : { NODE_OPTIONS: "", ACME_LOGIN_URL: url }),
      ...(fromFile ? { ACME_PASS: "fixture-shell-password", TEST_CLOCK_OFFSET: "not-an-offset" } : { ACME_PASS: password, ACME_OTP: seed }),
      ...(row.shell ? { TEST_CLOCK_OFFSET: row.offset ?? "" } : {}),
    };
    const clock = "2026-02-01T12:00:10.000Z";
    const code = row.simulated ? totpCode(parseTotpSecret(seed), Date.parse(clock) + Number(offset)) : "";
    if (row.totpInNonce) signing[signing.indexOf("--nonce") + 1] = code.padEnd(32, "a");
    if (row.simulated) Object.assign(env, {
      ACME_FIXED_CLOCK: clock,
      ...(row.artifact ? { ACME_ARTIFACT_TEXT: password } : {}),
      ...(row.totpArtifact ? { ACME_ARTIFACT_TEXT: code } : {}),
      ACME_EXPECT_LOGIN: JSON.stringify([password, totpCode(parseTotpSecret(seed), Date.parse(clock) + Number(offset))]),
      ACME_REDIRECT: `/account/${password}`,
      ACME_RESPONSES: JSON.stringify([{ path: `/api/${password}` }]),
    });
    const started = Date.now();
    const result = f.run(row.expected ?? 2, row.wrapper ? signing : [...f.argv, ...signing], env);
    const logDir = join(f.dir(), ...(row.wrapper ? ["private"] : []), "logs");
    const output = [result.stdout, result.stderr, ...(existsSync(f.out) ?
      readdirSync(f.out, { withFileTypes: true }).filter((entry) => entry.isFile()).map(({ name }) => readFileSync(join(f.out, name), "utf8")) : [])].join("\n");
    if (fromFile && !row.early) {
      const names = row.wrapper ? ["build", "start", "kill"] : ["build", "start"];
      for (const name of names) assert.equal(statSync(join(logDir, name + ".log")).mode & 0o777, 0o600);
      assert.ok(readFileSync(join(logDir, "start.log"), "utf8").includes(password));
    }
    if (row.seed) assert.match(result.stderr, /\n\*\*\*\n\*\*\*\n/);
    for (const value of [password, seed, "fixture-shell-password", "fixture-unexpected-value", "fixture-duplicate-value"]) {
      assert.ok(!output.includes(value), "fixture secret appeared in runner output");
    }
    if (row.reason) {
      assert.match(result.res.reason, new RegExp(row.reason));
      assert.equal(existsSync(f.out), false);
      assert.equal(existsSync(join(f.dir(), "repo", "built.txt")), !row.early);
      assert.equal(existsSync(f.browserLog), !!(row.artifact || row.totpArtifact));
      if (row.totpArtifact) {
        const screenshot = readFileSync(f.browserLog, "utf8").trim().split("\n")
          .map((line) => JSON.parse(line)).find(([action]) => action === "screenshot");
        assert.ok(screenshot);
        const path = screenshot[2].path;
        assert.equal(existsSync(path), false);
        for (const file of ["report.json", "report.md", "report.json.sig"]) {
          assert.equal(existsSync(join(f.dir(), "out", file)), false);
        }
        assert.ok(!(result.stdout + result.stderr).includes(code), "generated code appeared in runner output");
      }
    } else {
      const report = f.report();
      assert.equal(report.totals.passed, 1);
      if (row.simulated) {
        assert.equal(report.startedAt, clock);
        assert.deepEqual(report.flows[0].observed.shots, ["/account/:id"]);
        assert.deepEqual(report.flows[0].observed.api, ["GET /api/:id 200"]);
      } else assert.ok(Date.parse(report.startedAt) >= started && Date.parse(report.startedAt) <= Date.now());
      assert.ok(existsSync(join(f.out, "report.json.sig")));
      if (row.totpInNonce) assert.ok(report.nonce.startsWith(code));
      if (row.totpArtifact) {
        assert.ok(readFileSync(join(f.out, report.flows[0].screenshots[0]), "utf8") === code);
      }
    }
    if (wrapped) assert.deepEqual(wrapped.events(), ["build", "start", "kill"]);
  });
}

test("run env: build failure includes the last 20 lines of build output", (t) => {
  const f = runnerFixture(t, { config: { run_env_file: "run/vars", run_env: ["ACME_PASS"],
    build: "echo omitted-build-line; seq 20; exit 7" } });
  const result = f.run(2);
  assert.equal(result.res.phase, "build");
  assert.match(result.stderr, /Build exited with status 7\n1\n2\n/);
  assert.doesNotMatch(result.stderr, /omitted-build-line/);
});

for (const keep of [false, true]) {
  test(`run env: start failure with keep-work=${keep}`, (t) => {
    const secret = "fixture-start-secret";
    const f = stackFixture(t, { config: { run_env_file: "run/vars", run_env: ["ACME_PASS"],
      start: `echo ${secret}; exit 7` } });
    const args = keep ? f.argv : f.argv.filter((arg) => arg !== "--keep-work");
    const proc = cli(["runner", ...args, ...f.args], f.env, f.d);
    assert.equal(proc.status, 2);
    assert.equal(f.readResult(proc.stdout, proc.stderr).phase, "start");
    assert.match(proc.stderr, /Stack exited before readiness \(status 7\)/);
    assert.match(proc.stderr, /Start log tail withheld because run_env_file has not been read/);
    assert.ok(!(proc.stdout + proc.stderr).includes(secret));
    if (keep) {
      const log = join(f.dir(), "private", "logs", "start.log");
      assert.ok(proc.stderr.includes(log));
      assert.equal(statSync(log).mode & 0o777, 0o600);
      assert.equal(readFileSync(log, "utf8").trim(), secret);
    } else assert.match(proc.stderr, /Rerun with --keep-work and inspect the start log/);
  });
}

test("run accepts only bounded integer --totp-offset-ms values and runner rejects the flag", (t) => {
  const option = "--totp-offset-ms";
  for (const args of [[], ["+1"], ["01"], ["1e3"], ["1\n"], [" 1"], ["34560000001"], ["-34560000001"]]) {
    const result = cli(["run", option, ...args]);
    assert.equal(result.status, 2);
    assert.match(result.stderr, /Invalid or missing TOTP offset in --totp-offset-ms/);
  }
  for (const offset of ["34560000000", "-34560000000", "-0"]) {
    const result = cli(["run", option, offset]);
    assert.equal(result.status, 2);
    assert.doesNotMatch(result.stderr, /Invalid or missing TOTP offset/);
  }
  const f = runnerFixture(t);
  assert.match(f.run(2, [...f.argv, option, "1"]).res.reason, /Unknown runner option/);
});

test("run uses the flag for TOTP and keeps report timestamps on the real clock", (t) => {
  const dir = tmp(), clock = "2026-02-01T12:00:10.000Z", seed = "JBSWY3DPEHPK3PXP";
  t.after(() => rmSync(dir, { recursive: true, force: true }));
  const flows = join(dir, "flows.yaml");
  writeFileSync(flows, toYaml(otpFlow([{ click: "#submit" }])));
  const code = totpCode(parseTotpSecret(seed), Date.parse(clock) - 60000);
  const result = cli(["run", "--flows", flows, "--out", "out", "--totp-offset-ms", "-60000"], {
    APP_CHECK_PLAYWRIGHT: fakePw, ACME_OTP: seed, ACME_EXPECT_LOGIN: JSON.stringify([null, code]),
    ACME_FIXED_CLOCK: clock, NODE_OPTIONS: `--import=${pathToFileURL(join(FIX, "stack-ready.mjs")).href}`,
  }, dir);
  assert.equal(result.status, 0, result.stderr);
  assert.equal(JSON.parse(readFileSync(join(dir, "out/report.json"), "utf8")).startedAt, clock);
});

function runtimeExitFixture(t: TestContext, options: {
  wrapper?: boolean; legacy?: boolean; steps?: Record<string, string>[]; setup?: string;
  fault?: "extras" | "symlink" | "remove" | "stdout"; video?: boolean; passingFlow?: boolean; failStart?: boolean;
} = {}) {
  const secret = "fixture-runtime-secret";
  const opts = {
    config: {
      ...(options.legacy ? {} : { run_env: ["ACME_PASS"], run_env_file: "run/vars" }),
      start: `mkdir run; printf ACME_PASS= > run/vars; printf %s ${Buffer.from(secret).toString("base64")} | base64 -d >> run/vars; ${options.setup ?? ""} ${options.failStart ? "exit 7" : "touch fixture-ready; exec sleep 30"}`,
    },
    flow: { flows: [flowData("login", options.steps ?? [{ screenshot: "proof" }]),
      ...(options.passingFlow ? [flowData("dashboard")] : [])] },
  };
  const wrapped = options.wrapper ? stackFixture(t, opts) : undefined;
  const f = wrapped ?? runnerFixture(t, opts);
  const work = join(f.d, "work");
  const outside = join(f.d, "outside");
  mkdirSync(outside, { mode: 0o500 });
  const removes = join(f.d, "remove-attempts");
  const preload = join(f.d, "runtime-exit.mjs");
  writeFileSync(preload, `
import ${JSON.stringify(pathToFileURL(join(FIX, "stack-ready.mjs")).href)};
import fs from "node:fs";
import { execFileSync } from "node:child_process";
import { dirname, join } from "node:path";
import { syncBuiltinESMExports } from "node:module";

const fault = ${JSON.stringify(options.fault ?? "")};
const { rmSync, writeFileSync } = fs;
const denied = () => Object.assign(new Error("fixture injected filesystem error"), { code: "EACCES" });
fs.rmSync = (path, ...args) => {
  if (fault === "remove" && typeof path === "string" &&
      dirname(path) === fs.realpathSync(${JSON.stringify(work)}) && path.includes("/app-check-runner-")) {
    fs.appendFileSync(${JSON.stringify(removes)}, path + "\\n");
    throw denied();
  }
  return rmSync(path, ...args);
};
fs.writeFileSync = (path, data, ...args) => {
  if (fault === "stdout" && path === 1 && String(data).startsWith("RUNNER_RESULT ")) throw denied();
  if (fault === "symlink" && typeof path === "string" && path.endsWith("/01-proof.png")) {
    const target = ${JSON.stringify(join(f.d, "artifact-target"))};
    writeFileSync(target, data, ...args);
    fs.symlinkSync(target, path);
    return;
  }
  if (fault === "extras" && typeof path === "string" && path.endsWith("/out/report.md")) {
    const out = dirname(path);
    writeFileSync(join(out, "unlisted.txt"), "unlisted fixture payload");
    if (${!(options.legacy && options.wrapper)}) fs.symlinkSync("unlisted.txt", join(out, "unlisted-link"));
    fs.mkdirSync(join(out, "unlisted-empty"));
    if (${!options.legacy}) execFileSync("mkfifo", [join(out, "unlisted-fifo")]);
  }
  return writeFileSync(path, data, ...args);
};
syncBuiltinESMExports();
`);
  const driver = join(f.d, "video.cjs");
  if (options.video) writeFileSync(driver, `
const { chromium } = require(${JSON.stringify(fakePw)});
const { writeFileSync } = require("node:fs");
const path = ${JSON.stringify(join(f.d, "recorded.webm"))};
exports.chromium = { async launch(...args) {
  const browser = await chromium.launch(...args);
  return { ...browser, async newContext(...args) {
    const context = await browser.newContext(...args);
    return { ...context, async newPage(...args) {
      const page = await context.newPage(...args);
      return { ...page, video: () => ({ async path() {
        writeFileSync(path, "fixture video");
        return path;
      } }) };
    } };
  } };
} };
`);
  const run = (args: string[] = [], env: Record<string, string> = {}) =>
    cli(["runner", ...f.argv.filter((arg) => arg !== "--keep-work"), ...(wrapped?.args ?? []), ...args],
      { ...f.env, ACME_WORK_ROOT: work, NODE_OPTIONS: `--import=${pathToFileURL(preload).href}`,
        ...(options.video ? { APP_CHECK_PLAYWRIGHT: driver } : {}), ...env }, f.d);
  return { ...f, work, outside, removes, run, secret };
}

function runtimeExitResult(proc: ReturnType<typeof cli>, expected: number) {
  const lines = proc.stdout.trimEnd().split("\n");
  const prefix = "RUNNER_RESULT ";
  assert.equal(lines.filter((line) => line.startsWith(prefix)).length, 1, proc.stdout + proc.stderr);
  assert.ok(lines.at(-1)!.startsWith(prefix), proc.stdout + proc.stderr);
  const result = JSON.parse(lines.at(-1)!.slice(prefix.length));
  assert.equal(proc.status, expected, proc.stdout + proc.stderr);
  assert.equal(result.exit_code, expected);
  return result;
}

for (const wrapper of [false, true]) {
  test(`runtime export and cleanup: partial screenshot on timeout with wrapper=${wrapper}`, (t) => {
    const f = runtimeExitFixture(t, { wrapper, steps: [{ screenshot: "proof" }, { click: "#slow" }] });
    const proc = f.run(["--flows-timeout", "1", ...signingFixture(t).args], { ACME_ARTIFACT_TEXT: f.secret });
    const res = runtimeExitResult(proc, 3);
    assert.deepEqual([res.result, res.phase, res.cleanup], ["timeout", "flows", undefined]);
    assert.deepEqual(f.report().flows.map(({ status, screenshots }) => [status, screenshots]), [["failed", []]]);
    assert.deepEqual(readdirSync(f.out).sort(), ["report.json", "report.json.sig", "report.md"]);
    assert.match(proc.stderr, /--out omitted 1 unapproved entries\n/);
    assert.doesNotMatch(proc.stderr, /01-proof\.png|fixture-runtime-secret/);
    assert.deepEqual(readdirSync(f.work), []);
  });

  test(`runtime export and cleanup: signed evidence and legacy export with wrapper=${wrapper}`, (t) => {
    const signing = signingFixture(t);
    for (const legacy of [true, false]) {
      const f = runtimeExitFixture(t, { wrapper, legacy, fault: "extras", video: true, passingFlow: true,
        steps: [{ screenshot: "proof" }, { click: "#fail" }] });
      const proc = f.run(signing.args);
      assert.equal(runtimeExitResult(proc, 1).cleanup, undefined);
      const { flows } = f.report();
      const flow = flows.find(({ id }) => id === "login");
      const passed = flows.find(({ id }) => id === "dashboard");
      assert.equal(passed.status, "passed");
      assert.deepEqual(readdirSync(join(f.out, "dashboard")), ["01-final.png"]);
      assert.ok(flow.screenshots.includes("login/01-proof.png"));
      assert.equal(flow.video, "login/video.webm");
      assert.equal(flow.trace, "login/trace.zip");
      assert.deepEqual(readdirSync(join(f.out, "login")).sort(),
        [...flow.screenshots.map((path: string) => path.split("/").at(-1)), "trace.zip", "video.webm"].sort());
      const files = ["dashboard", "login", "report.json", "report.json.sig", "report.md"];
      if (legacy) files.push("unlisted-empty", ...(!wrapper ? ["unlisted-link"] : []), "unlisted.txt");
      assert.deepEqual(readdirSync(f.out).sort(), files);
      if (legacy) assert.doesNotMatch(proc.stderr, /--out omitted/);
      else assert.match(proc.stderr, /--out omitted 4 unapproved entries\n/);
      assert.doesNotMatch(proc.stderr, /unlisted-(?:empty|link|fifo)|unlisted\.txt|unlisted fixture payload/);
      assert.equal(readFileSync(join(f.out, flow.video), "utf8"), "fixture video");
      assert.equal(readFileSync(join(f.out, flow.trace), "utf8"), "fixture trace");
      assert.deepEqual(readdirSync(f.work), []);
    }
  });
}

test("runtime export and cleanup: named screenshot symlink fails before signing and publish", (t) => {
  const f = runtimeExitFixture(t, { fault: "symlink" });
  const proc = f.run([...signingFixture(t).args, "--publish"]);
  const res = runtimeExitResult(proc, 2);
  assert.match(res.reason, /Could not scan a report artifact as a regular file/);
  assert.ok(!existsSync(f.out));
  assert.ok(!gitT(f.bare, "for-each-ref", "refs/heads/app-check-evidence"));
  assert.ok(existsSync(join(f.d, "artifact-target")));
});

test("runtime export and cleanup: retry real 0500 directory without following work symlink",
  { skip: process.getuid?.() === 0 ? "root can remove entries from a 0500 directory without retrying" : false }, (t) => {
    const f = runtimeExitFixture(t, { failStart: true,
      setup: 'ln -s "$ACME_OUTSIDE" run/link; chmod 500 run;' });
    try {
      const proc = f.run([], { ACME_OUTSIDE: f.outside });
      const res = runtimeExitResult(proc, 2);
      assert.deepEqual([res.phase, res.cleanup, readdirSync(f.work)], ["start", undefined, []]);
      assert.doesNotMatch(proc.stderr, /Work cleanup failed/);
      assert.equal(statSync(f.outside).mode & 0o777, 0o500);
    } finally {
      for (const entry of readdirSync(f.work)) {
        const dir = join(f.work, entry, "repo", "run");
        if (existsSync(dir)) chmodSync(dir, 0o700);
      }
    }
  });

for (const code of [0, 1, 2, 3]) {
  test(`runtime export and cleanup: persistent rm failure after exit ${code}`, (t) => {
    const steps = code === 0 || code === 2 ? undefined : [{ click: code === 1 ? "#fail" : "#slow" }];
    for (const legacy of code === 2 ? [false] : [true, false]) {
      const f = runtimeExitFixture(t, { legacy, fault: "remove", steps, failStart: code === 2 });
      const proc = f.run(code === 3 ? ["--flows-timeout", "1"] : []);
      const expected = legacy || code === 3 ? code : 2;
      const res = runtimeExitResult(proc, expected);
      const work = realpathSync(f.dir());
      assert.deepEqual(readFileSync(f.removes, "utf8").trim().split("\n"), legacy ? [work] : [work, work]);
      if (legacy) {
        assert.equal(res.cleanup, undefined);
        assert.doesNotMatch(proc.stderr, /Work cleanup failed/);
      } else {
        assert.equal(res.cleanup, "failed");
        assert.equal(res.result, code === 3 ? "timeout" : "error");
        assert.match(res.reason, /Work cleanup failed/);
        assert.ok(proc.stderr.includes(`[runner] Work cleanup failed: ${work}\n`));
      }
    }
  });
}

test("runtime export and cleanup: stdout write errors preserve legacy exit behavior", (t) => {
  for (const legacy of [true, false]) {
    const f = runtimeExitFixture(t, { legacy, fault: "stdout" });
    const proc = f.run();
    if (!legacy) assert.equal(proc.status, 0, proc.stderr + proc.stdout);
    assert.doesNotMatch(proc.stdout, /^RUNNER_RESULT /m);
    if (legacy) assert.match(proc.stderr, /fixture injected filesystem error/);
    else assert.doesNotMatch(proc.stderr, /fixture injected filesystem error/);
    assert.deepEqual(readdirSync(f.work), []);
  }
});
