#!/usr/bin/env bun
/**
 * Step 4 — Verify: deterministic inventory.
 *
 * Collect EVERY machine-checkable fact BEFORE calling any agent.
 * Principle: don't pay an LLM to count. An LLM is only for judgment calls.
 *
 * Usage:
 *   bun inventory.ts --docs <module-docs-folder> [--repo <root>] [--base <git-ref>] [--srs <path>] [--no-run] [--id-re <regex>]
 *
 *   --srs        explicit SRS path. When the gate ledger records an SRS, every declared path must point at that same file.
 *   --id-re      requirement ID regex within the SRS (default FR-XX-NNN; an ERPNext system-level SRS uses 'UC-\d+')
 *   ERP_TEST_CMD (env) command that runs Frappe tests on the TEST SITE. Empty → static checks only. Never point it at production.
 *
 * Output: <docs>/.verify/inventory.json
 */

import { existsSync, readdirSync, readFileSync, mkdirSync, statSync } from "node:fs";
import { join, dirname, resolve, relative, sep } from "node:path";
import { chapterFiles } from "./chapter-links.ts";
import { python, pythonEnv } from "./python.ts";
import { readText, smallBrief, sourceDocs } from "./source-docs.ts";

// ---------- args ----------

const argv = process.argv.slice(2);
function arg(name: string): string | undefined {
  const i = argv.indexOf(`--${name}`);
  return i >= 0 ? argv[i + 1] : undefined;
}
const flag = (name: string) => argv.includes(`--${name}`);

const DOCS = resolve(arg("docs") ?? process.cwd());
const NO_RUN = flag("no-run");

if (!existsSync(DOCS)) {
  console.error(`docs folder does not exist: ${DOCS}`);
  process.exit(1);
}

// ---------- shell ----------

function sh(cmd: string[], cwd: string, timeout = 600_000) {
  let p;
  try {
    // Windows starts only .exe files by bare name: pnpm, npm and yarn are .cmd files, found by their full path
    // CHERE_INVOKING: a login Git Bash stays in cwd, whatever the user's profile does
    p = Bun.spawnSync([Bun.which(cmd[0]) ?? cmd[0], ...cmd.slice(1)], { cwd, stdout: "pipe", stderr: "pipe", timeout, env: { ...pythonEnv(), CHERE_INVOKING: "1" } });
  } catch (e) {
    return { code: -1, stdout: "", stderr: `could not start ${cmd[0]}: ${e}` };
  }
  return {
    code: p.exitCode ?? -1,
    stdout: new TextDecoder().decode(p.stdout ?? new Uint8Array()),
    stderr: new TextDecoder().decode(p.stderr ?? new Uint8Array()),
  };
}

// ---------- repo root ----------

const REPO = resolve(
  arg("repo") ?? (sh(["git", "rev-parse", "--show-toplevel"], DOCS).stdout.trim() || DOCS)
);

const rel = (p: string) => relative(REPO, resolve(REPO, p)).split(sep).join("/") || p;

// ---------- load docs ----------

const read = (p: string) => (existsSync(p) ? readText(p) : null);

const graphPath = join(DOCS, "task-graph.json");
const graphRaw = read(graphPath);
if (!graphRaw) {
  console.error(`Missing required file: ${graphPath}`);
  process.exit(2);
}
let graph: any;
try {
  graph = JSON.parse(graphRaw);
} catch (e: any) {
  console.error(`task-graph.json failed to parse: ${e.message}`);
  process.exit(2);
}
const brief = smallBrief(DOCS);
const sources = sourceDocs(DOCS);
const srsPath = brief ? null : sources.pick("SRS", graph.source_docs?.srs, { explicit: arg("srs"), matchLedger: true });
const specPath = join(DOCS, "SPEC.md");

// Documents split by chapter: ONLY the chapters the root file LINKS to, in link order — shared rule in scripts/chapter-links.ts
// (same as spec-review.py and analyze.ts); rejection rules (missing chapter/symlink, a mention that isn't a valid link) → stop (exit code 2).
const filesRead: Record<string, string[]> = {};
const withChapters = (main: string, prefix: string): string | null => {
  if (!existsSync(main)) return null;
  const { files, problems } = chapterFiles(main, prefix);
  if (problems.length) {
    console.error(problems.join("\n"));
    process.exit(2);
  }
  filesRead[prefix] = files;
  return [readText(main), ...files.slice(1).map((f) => `\n\n<!-- chapter: ${relative(DOCS, f)} -->\n` + readText(f))].join("");
};
const spec = withChapters(specPath, "SPEC");
const requirements = srsPath ? withChapters(srsPath, "SRS") : spec;

const missingDocs = [
  !requirements && srsPath,
  !spec && "SPEC.md",
].filter(Boolean);

if (missingDocs.length) {
  console.error(`Missing required file in ${DOCS}: ${missingDocs.join(", ")}`);
  process.exit(2);
}

if (brief && (filesRead.SPEC.length !== 1 || !spec?.trim())) {
  console.error("Mode: small needs one SPEC.md file with content, not split into chapters");
  process.exit(2);
}

const tasks: any[] = graph.tasks ?? [];
const conventions = graph.conventions ?? {};

// step3 state (optional — the module may not have run step3 through the pipeline yet)
const statePath = join(DOCS, ".product-dev-team", "task-status.json");
const state = (() => {
  const s = read(statePath);
  if (!s) return null;
  try {
    return JSON.parse(s);
  } catch {
    return null;
  }
})();

// ---------- FR extraction ----------

const FR_RE = arg("id-re") ? new RegExp(`\\b(?:${arg("id-re")})\\b`, "g") : /\bFR-[A-Z][A-Z0-9]*-\d+\b/g;

type FR = { id: string; line: number; heading: string };
const frMap = new Map<string, FR>();
requirements!.split("\n").forEach((line, idx) => {
  const hits = line.match(FR_RE);
  if (!hits) return;
  for (const id of hits) {
    if (!frMap.has(id)) {
      frMap.set(id, { id, line: idx + 1, heading: line.trim().slice(0, 160) });
    }
  }
});
const frs = [...frMap.values()];

// ---------- FR <-> task mapping ----------

// task-graph has 2 schema generations: the new one uses `fr_refs` + `files[]` + `title`,
// the old one uses `srs_refs` + `output_file` + `name`. Both are readable.
const frRefsOf = (t: any): string[] => t.fr_refs ?? t.srs_refs ?? [];
const outputFilesOf = (t: any): string[] =>
  t.files ?? (t.output_file ? [t.output_file] : []);

const taskById = new Map<string, any>(tasks.map((t) => [t.id, t]));
const frToTasks = new Map<string, string[]>();
for (const fr of frs) frToTasks.set(fr.id, []);
for (const t of tasks) {
  for (const ref of frRefsOf(t)) {
    if (!frToTasks.has(ref)) frToTasks.set(ref, []);
    frToTasks.get(ref)!.push(t.id);
  }
}

// FR mentioned in the SRS but no task covers it
const frNoTask = frs.filter((f) => (frToTasks.get(f.id) ?? []).length === 0).map((f) => f.id);
// task references an FR that doesn't exist in the SRS (reverse spec drift)
const taskRefsUnknownFr = tasks
  .flatMap((t) => frRefsOf(t).map((r: string) => ({ task: t.id, fr: r })))
  .filter((x) => !frMap.has(x.fr));

// ---------- git diff base ----------

function detectBase(): { ref: string | null; how: string } {
  const explicit = arg("base");
  if (explicit) return { ref: explicit, how: "arg" };

  // preferred: the commit right before step3 started.
  // The new task-status.json schema has no `started_at` — infer it from the earliest
  // `at` timestamp among the task entries.
  const startedAt: string | undefined =
    state?.started_at ??
    Object.values(state ?? {})
      .map((v: any) => (v && typeof v === "object" && typeof v.at === "string" ? v.at : null))
      .filter(Boolean)
      .sort()[0];
  if (startedAt) {
    const r = sh(["git", "rev-list", "-1", `--before=${startedAt}`, "HEAD"], REPO);
    if (r.code === 0 && r.stdout.trim()) return { ref: r.stdout.trim(), how: `task-status.started_at=${startedAt}` };
  }

  for (const b of ["origin/main", "origin/master", "main", "master"]) {
    const r = sh(["git", "merge-base", "HEAD", b], REPO);
    if (r.code === 0 && r.stdout.trim()) return { ref: r.stdout.trim(), how: `merge-base HEAD ${b}` };
  }
  return { ref: null, how: "could not be determined — only checking that files exist" };
}

const base = detectBase();

// git prints paths relative to the GIT ROOT, not REPO. When REPO is a
// subdirectory of the git repo (a project nested inside a parent repo), the prefix
// must be stripped for resolve(REPO, f) to point at the right file. The prefix is empty when REPO is the git root itself.
const REPO_PREFIX = (() => {
  const r = sh(["git", "rev-parse", "--show-prefix"], REPO);
  return r.code === 0 ? r.stdout.trim() : "";
})();

function toRepoRelative(f: string): string | null {
  if (!REPO_PREFIX) return f;
  if (!f.startsWith(REPO_PREFIX)) return null; // outside REPO — skip
  return f.slice(REPO_PREFIX.length);
}

function changedFiles(): string[] {
  const out = new Set<string>();
  const add = (f: string) => {
    const r = toRepoRelative(f);
    if (r) out.add(r);
  };
  if (base.ref) {
    const d = sh(["git", "diff", "--name-only", "-z", base.ref, "HEAD"], REPO); // -z: names with accents or spaces come as they are
    if (d.code === 0) d.stdout.split("\0").filter(Boolean).forEach(add);
  }
  // uncommitted + untracked
  const st = sh(["git", "status", "--porcelain", "-z"], REPO);
  if (st.code === 0) {
    const entries = st.stdout.split("\0").filter(Boolean);
    for (let i = 0; i < entries.length; i++) {
      add(entries[i].slice(3));
      if (/[RC]/.test(entries[i].slice(0, 2))) i++; // the next entry is the old name
    }
  }
  return [...out];
}

const changed = changedFiles();
const changedSet = new Set(changed);

// ---------- task output-file reality check ----------

function fileFacts(p: string) {
  const abs = resolve(REPO, p);
  if (!existsSync(abs)) return { exists: false, is_dir: false, bytes: 0, lines: 0 };
  const st = statSync(abs);
  // a task can also declare a directory (e.g. `db/migrations/`) — it existing
  // is enough; it has no lines to count, so don't treat it as a missing file.
  if (st.isDirectory()) return { exists: true, is_dir: true, bytes: 0, lines: 0 };
  if (!st.isFile()) return { exists: false, is_dir: false, bytes: 0, lines: 0 };
  const content = readFileSync(abs, "utf8");
  return { exists: true, bytes: st.size, lines: content.split("\n").length };
}

// state has 2 schema generations: the new one maps taskId -> {status, at, ...} directly,
// the old one wraps it in { tasks: { taskId: {...} } }.
const taskStatus = (id: string) => state?.tasks?.[id]?.status ?? state?.[id]?.status ?? "unknown";

type TaskFact = {
  id: string;
  name: string;
  type: string;
  phase: string;
  status: string;
  qa_result: string | null;
  srs_refs: string[];
  output_file: string | null;
  output_files: string[];
  missing_files: string[];
  file_exists: boolean;
  file_lines: number;
  file_changed: boolean;
  has_test: boolean;
  test_files: string[];
};

// test file discovery: every changed file that looks like a test, indexed by its root basename
const TEST_HINT = /(\.test\.|\.spec\.|__tests__\/|\/tests?\/|_test\.|(^|\/)test_[^/]+\.py$)/i;
const testFiles = changed.filter((f) => TEST_HINT.test(f));

function testsFor(outputFile: string | null): string[] {
  if (!outputFile) return [];
  const basePart = outputFile
    .split("/")
    .pop()!
    .replace(/\.[^.]+$/, "");
  if (!basePart) return [];
  return testFiles.filter((t) => t.includes(basePart));
}

const taskFacts: TaskFact[] = tasks.map((t) => {
  const ofs = outputFilesOf(t);
  const facts = ofs.map((f) => ({ f, ...fileFacts(f) }));
  const tf = [...new Set(ofs.flatMap((f) => testsFor(f)))];
  return {
    id: t.id,
    name: t.title ?? t.name ?? "",
    type: t.type ?? "",
    phase: t.phase ?? "",
    status: taskStatus(t.id),
    qa_result: state?.tasks?.[t.id]?.qa_result ?? state?.[t.id]?.qa_result ?? null,
    srs_refs: frRefsOf(t),
    output_file: ofs[0] ?? null,
    output_files: ofs,
    missing_files: facts.filter((x) => !x.exists || (!x.is_dir && x.lines < 5)).map((x) => x.f),
    file_exists: facts.some((x) => x.exists),
    file_lines: facts.reduce((n, x) => n + x.lines, 0),
    file_changed: facts.some((x) => changedSet.has(rel(x.f)) || changedSet.has(x.f)),
    has_test: tf.length > 0,
    test_files: tf,
  };
});

// ---------- deterministic red flags (no LLM needed) ----------

const doneNoFile = taskFacts.filter(
  (t) => t.status === "completed" && t.missing_files.length > 0
);
const doneNoTest = taskFacts.filter(
  (t) => t.status === "completed" && t.type !== "ops" && !t.has_test
);
const notCompleted = taskFacts.filter((t) => t.status !== "completed");

// FR with no existing output file at all. Note: a file EXISTING doesn't mean the FR was
// implemented correctly — that's Hunter A's job. This only asserts the NECESSARY condition.
const frNoOutputFile = frs
  .filter((f) => (frToTasks.get(f.id) ?? []).length > 0)
  .filter((f) =>
    (frToTasks.get(f.id) ?? []).every((tid) => {
      const tf = taskFacts.find((x) => x.id === tid);
      return !tf || !tf.file_exists || tf.file_lines < 5;
    })
  )
  .map((f) => f.id);

// ---------- stub / fake scan ----------

const CODE_EXT = /\.(ts|tsx|js|jsx|mjs|cjs|vue|svelte|py|go|rb|php|java|kt|sql)$/i;

// A line that looks like a comment. Used to block false positives: `placeholder=` in JSX,
// a variable named TODO_STATUS... — only counts when the keyword sits inside a comment, where a note actually lives.
const COMMENT_RE = /(^|\s)(\/\/|\/\*|\*\s|#\s|<!--)/;

const STUB_PATTERNS: { key: string; re: RegExp; severity: "high" | "medium"; commentOnly?: boolean }[] = [
  { key: "not_implemented", re: /not[\s_-]?implemented|NotImplementedError|unimplemented/i, severity: "high" },
  { key: "todo_marker", re: /\b(TODO|FIXME|HACK|XXX)\b/, severity: "medium", commentOnly: true },
  { key: "placeholder", re: /\b(placeholder|dummy data|fake data|stub|tạm thời|làm sau)\b/i, severity: "medium", commentOnly: true },
  { key: "empty_catch", re: /catch\s*\([^)]*\)\s*\{\s*\}/, severity: "high" },
  { key: "tautological_test", re: /expect\(\s*true\s*\)\.toBe\(\s*true\s*\)|assert\(\s*true\s*\)/, severity: "high" },
  { key: "skipped_test", re: /\b(it|test|describe)\.skip\s*\(|\bx(it|describe)\s*\(/, severity: "high" },
  { key: "focused_test", re: /\b(it|test|describe)\.only\s*\(/, severity: "high" },
  { key: "hardcoded_return", re: /return\s+(true|\[\]|\{\}|null)\s*;?\s*\/\/\s*(tmp|temp|for now|tạm)/i, severity: "medium" },
];

type StubHit = { file: string; line: number; key: string; severity: string; text: string };
const stubHits: StubHit[] = [];

for (const f of changed) {
  if (!CODE_EXT.test(f)) continue;
  const abs = resolve(REPO, f);
  if (!existsSync(abs)) continue;
  let content: string;
  try {
    if (statSync(abs).size > 1_000_000) continue;
    content = readFileSync(abs, "utf8");
  } catch {
    continue;
  }
  content.split("\n").forEach((line, i) => {
    for (const p of STUB_PATTERNS) {
      if (p.commentOnly && !COMMENT_RE.test(line)) continue;
      if (p.re.test(line)) {
        stubHits.push({
          file: f,
          line: i + 1,
          key: p.key,
          severity: p.severity,
          text: line.trim().slice(0, 200),
        });
      }
    }
  });
}

// ---------- run the real build + tests ----------

const pkgPath = join(REPO, "package.json");
const pkg = (() => {
  const s = read(pkgPath);
  if (!s) return null;
  try {
    return JSON.parse(s);
  } catch {
    return null;
  }
})();

const hasBunLock = existsSync(join(REPO, "bun.lockb")) || existsSync(join(REPO, "bun.lock"));
const hasYarnLock = existsSync(join(REPO, "yarn.lock"));
const hasPnpmLock = existsSync(join(REPO, "pnpm-lock.yaml"));
const detectedRunner = hasPnpmLock ? "pnpm" : hasBunLock ? "bun" : hasYarnLock ? "yarn" : "npm";

// Frappe profile (see the skill's references/stacks.md): a bench-style repo has apps/<app>/<app>/hooks.py
// and the apps/frappe submodule. There's no local bench — real tests only run via ERP_TEST_CMD (a test site).
const frappeApps = (() => {
  const appsDir = join(REPO, "apps");
  if (!existsSync(join(appsDir, "frappe"))) return [] as string[];
  return readdirSync(appsDir)
    .sort()
    .filter((a) => !a.startsWith(".") && a !== "frappe" && a !== "erpnext" && existsSync(join(appsDir, a, a, "hooks.py")));
})();
const isFrappe = frappeApps.length > 0;

// `conventions.test_runner` is a field the writer fills in, so it's often a descriptive
// sentence rather than a command name — e.g. task-graph might say "yarn workspace <pkg> test".
// Passing that string straight into spawn dies with ENOENT ("Executable not found in $PATH")
// and breaks the whole inventory run. Only accept it when it's a SINGLE real token.
const runnerFromConventions: string | undefined = conventions.test_runner;
const runnerIsUsable =
  typeof runnerFromConventions === "string" &&
  runnerFromConventions.trim() !== "" &&
  !/\s/.test(runnerFromConventions.trim()) &&
  !runnerFromConventions.includes("<");
const runner: string = runnerIsUsable ? runnerFromConventions!.trim() : detectedRunner;
const scripts = pkg?.scripts ?? {};

function pickScript(...names: string[]): string | null {
  for (const n of names) if (scripts[n]) return n;
  return null;
}

// The bash of Git for Windows, found from git itself. A bare `bash` can be the one of WSL, which sees another file system.
function gitBash(): string | undefined {
  let dir = sh(["git", "--exec-path"], REPO).stdout.trim();
  while (dir && dir !== dirname(dir)) {
    if (existsSync(join(dir, "bin", "bash.exe")) && existsSync(join(dir, "cmd", "git.exe"))) return join(dir, "bin", "bash.exe");
    dir = dirname(dir);
  }
}

const commands: { label: string; cmd: string[] }[] = [];
const buildScript = pickScript("build", "compile");
const typeScript_ = pickScript("typecheck", "tsc", "type-check");
const testScript = pickScript("test", "test:unit");

const ERP_TEST_CMD = process.env.ERP_TEST_CMD?.trim() ?? "";
const skippedRuns: { label: string; reason: string }[] = [];

if (isFrappe) {
  // Only static checks on the local machine. NEVER call bench against production.
  const appPaths = frappeApps.map((a) => `apps/${a}/${a}`);
  const py = python() ?? ["python3"]; // none found: the run fails and says so
  commands.push({ label: "compile", cmd: [...py, "-m", "compileall", "-q", ...appPaths] });
  const jsonCheck =
    "import json,sys,glob\nbad=[]\nfor p in sys.argv[1:]:\n  for f in glob.glob(p+'/**/doctype/*/*.json',recursive=True):\n    try: json.load(open(f))\n    except Exception as e: bad.append(f+': '+str(e))\nprint('\\n'.join(bad)); sys.exit(1 if bad else 0)";
  commands.push({ label: "doctype-json", cmd: [...py, "-c", jsonCheck, ...appPaths] });
  const bash = process.platform === "win32" ? gitBash() : "bash";
  if (ERP_TEST_CMD && !bash) skippedRuns.push({ label: "test", reason: "ERP_TEST_CMD needs Git Bash (Git for Windows), not found — the real tests did NOT run" });
  else if (ERP_TEST_CMD) commands.push({ label: "test", cmd: [bash!, "-lc", ERP_TEST_CMD] });
  else skippedRuns.push({ label: "test", reason: "ERP_TEST_CMD is empty — no test site yet, not running real tests" });
} else {
  if (typeScript_) commands.push({ label: "typecheck", cmd: [runner, "run", typeScript_] });
  if (buildScript) commands.push({ label: "build", cmd: [runner, "run", buildScript] });
  if (testScript) commands.push({ label: "test", cmd: [runner, "run", testScript] });
}

const runs = NO_RUN
  ? []
  : commands.map(({ label, cmd }) => {
      const r = sh(cmd, REPO);
      const tail = (s: string) => s.split("\n").slice(-40).join("\n");
      return {
        label,
        cmd: cmd.join(" "),
        exit_code: r.code,
        passed: r.code === 0,
        output_tail: tail(r.stdout + (r.stderr ? "\n--- stderr ---\n" + r.stderr : "")),
      };
    });

// ---------- output ----------

const inventory = {
  generated_by: "product-step4-verify/inventory.ts",
  docs: DOCS,
  inputs: { files: filesRead },
  repo: REPO,
  git_base: base,
  step3_state_found: !!state,
  stack_profile: isFrappe ? "frappe" : hasPnpmLock ? "pnpm" : "generic",
  skipped_runs: skippedRuns,

  totals: {
    frs: frs.length,
    tasks: tasks.length,
    tasks_completed: taskFacts.filter((t) => t.status === "completed").length,
    changed_files: changed.length,
    test_files_changed: testFiles.length,
    stub_hits: stubHits.length,
  },

  // A NECESSARY condition, not a SUFFICIENT one. Hunter A is the one who concludes whether an FR
  // was implemented correctly. Don't report this number to the owner as if it were real coverage.
  fr_reachability: {
    total: frs.length,
    with_task: frs.length - frNoTask.length,
    with_output_file: frs.length - frNoTask.length - frNoOutputFile.length,
    percent_with_output_file:
      frs.length === 0
        ? 0
        : Math.round(((frs.length - frNoTask.length - frNoOutputFile.length) / frs.length) * 100),
  },

  frs,
  fr_to_tasks: Object.fromEntries(frToTasks),
  tasks: taskFacts,
  changed_files: changed,
  runs,

  // Gaps ALREADY CONFIRMED BY THE MACHINE — the hunter doesn't need to re-find these, only judge severity
  hard_gaps: {
    fr_no_task: frNoTask,
    fr_no_output_file: frNoOutputFile,
    task_refs_unknown_fr: taskRefsUnknownFr,
    task_done_no_file: doneNoFile.map((t) => ({ id: t.id, missing_files: t.missing_files, lines: t.file_lines })),
    task_done_no_test: doneNoTest.map((t) => ({ id: t.id, output_file: t.output_file })),
    task_not_completed: notCompleted.map((t) => ({ id: t.id, status: t.status })),
    failing_runs: runs.filter((r) => !r.passed).map((r) => r.label),
    stub_hits: stubHits,
  },
};

const outDir = join(DOCS, ".verify");
mkdirSync(outDir, { recursive: true });
const outPath = join(outDir, "inventory.json");
await Bun.write(outPath, JSON.stringify(inventory, null, 2));

// Summary to stdout so the orchestrator can read it without opening the file
const hg = inventory.hard_gaps;
console.log(
  [
    `inventory: ${outPath}`,
    `FR reachability: ${inventory.fr_reachability.with_output_file}/${inventory.fr_reachability.total} have an existing output file (${inventory.fr_reachability.percent_with_output_file}%) — NECESSARY CONDITION, Hunter A decides right/wrong`,
    `tasks: ${inventory.totals.tasks_completed}/${inventory.totals.tasks} completed${state ? "" : " (NO task-status.json — unknown whether Step 3 has run)"}`,
    `changed files: ${changed.length} (test files: ${testFiles.length})`,
    `runs: ${[...runs.map((r) => `${r.label}=${r.passed ? "PASS" : "FAIL"}`), ...skippedRuns.map((r) => `${r.label}=SKIPPED`)].join(" ") || "(skipped)"}`,
    ...skippedRuns.map((r) => `  ${r.label} SKIPPED: ${r.reason}`),
    `hard gaps: fr_no_task=${hg.fr_no_task.length} fr_no_output_file=${hg.fr_no_output_file.length} done_no_file=${hg.task_done_no_file.length} done_no_test=${hg.task_done_no_test.length} not_completed=${hg.task_not_completed.length} stubs=${hg.stub_hits.length}`,
  ].join("\n")
);
