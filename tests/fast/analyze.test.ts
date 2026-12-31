// Test analyze.ts using a fake module: each case plants 1 error, Analyze must catch exactly that kind of error.
// Run: bun test tests/fast/analyze.test.ts   (no bun: tests/fast/run.sh uses node + a shim)
// Add a real-world case: ANALYZE_REAL=<module folder with a clean task-graph> -> drop 1 task, must yield fr_no_task.
import { python } from "../../skills/brief-to-merge/scripts/python.ts";
import { describe, expect, test } from "bun:test";
import { copyFileSync, cpSync, existsSync, mkdirSync, mkdtempSync, readFileSync, rmSync, symlinkSync, writeFileSync } from "fs";
import { tmpdir } from "os";
import { basename, dirname, join } from "path";
import { fileURLToPath } from "url";

const SCRIPT = join(dirname(fileURLToPath(import.meta.url)), "../../skills/brief-to-merge/scripts/analyze.ts");
const INVENTORY = join(dirname(SCRIPT), "inventory.ts");
const INVENTORY_CMD = process.versions.bun ? ["bun", INVENTORY] :
  [process.execPath, "--import", new URL("support/bun-shim-register.mjs", import.meta.url).href, INVENTORY]; // a URL: node takes no C:\ path here
const SPEC_REVIEW = join(dirname(SCRIPT), "spec-review.py");
const GATE_YML = join(dirname(fileURLToPath(import.meta.url)), "../fixtures/spec-gate/brief-to-merge.yml");
const PAD = ("x".repeat(99) + "\n").repeat(170); // 17,000 bytes: keeps SRS/SPEC above the spec-gate size floors
const NO_BLOCKERS = "```json BLOCKERS\n[]\n```\n";

const SRS = `# SRS
## FR
- FR-AB-001 Create order
- FR-AB-002 Cancel order
- FR-AB-003 Report (stage 2)
`;
const SPEC = `# SPEC
## 1. Introduction
### 1.1 Purpose
## 3. Data Model
### 3.1 Order
## 4. API
### 4.1 Create order (FR-AB-001)
4.1.1 Body
### 4.2 Cancel order (FR-AB-002)
\`\`\`
9.9 inside a code block is not a section
\`\`\`
`;
const baseGraph = () => ({
  version: "1.0",
  module: "demo",
  source_docs: { spec: "SPEC.md", srs: "SRS.md" },
  out_of_scope: [{ fr: "FR-AB-003", reason: "stage 2" }],
  tasks: [
    { id: "MG-P0-001", type: "migration", phase: "P0", depends_on: [], spec_section: "SPEC §3.1", srs_refs: ["FR-AB-001", "FR-AB-002"], output_file: "a.ts" },
    { id: "BE-P1-001", type: "backend", phase: "P1", depends_on: ["MG-P0-001"], spec_section: "SPEC §4.1, §4.1.1", srs_refs: ["FR-AB-001"], output_file: "b.ts" },
    { id: "BE-P1-002", type: "backend", phase: "P1", depends_on: ["MG-P0-001"], spec_section: "SPEC §4.2", srs_refs: ["FR-AB-002"], output_file: "c.ts" },
  ],
});

function setup(graph: any, srs = SRS, spec = SPEC) {
  const dir = mkdtempSync(join(tmpdir(), "analyze-"));
  writeFileSync(join(dir, "SRS.md"), srs);
  writeFileSync(join(dir, "SPEC.md"), spec);
  writeFileSync(join(dir, "task-graph.json"), JSON.stringify(graph));
  return dir;
}
function runIn(dir: string, extra: string[] = []) {
  const p = Bun.spawnSync(["bun", SCRIPT, "--docs", dir, ...extra], { stdout: "pipe", stderr: "pipe" });
  const out = JSON.parse(readFileSync(join(dir, ".taskgraph", "analyze.json"), "utf8"));
  return { code: p.exitCode, out, checks: out.errors.map((e: any) => e.check) as string[] };
}
function run(graph: any, srs = SRS, spec = SPEC) {
  return runIn(setup(graph, srs, spec));
}
const hashOf = (dir: string) =>
  new TextDecoder().decode(Bun.spawnSync(["bun", SCRIPT, "--docs", dir, "--print-hash"], { stdout: "pipe" }).stdout).trim();
// Spec gate (steps/1-spec.md 1.6) passed for real: measure → begin → close with the REVIEW line, through spec-review.py.
const sr = (dir: string, ...args: string[]) => {
  const p = Bun.spawnSync([...python()!, SPEC_REVIEW, args[0], dir, ...args.slice(1)], { stdout: "pipe", stderr: "pipe" });
  return { code: p.exitCode, out: new TextDecoder().decode(p.stdout).trim(), err: new TextDecoder().decode(p.stderr) };
};
function setupReviewed(graph: any) {
  const dir = setup(graph, SRS + PAD, SPEC + PAD);
  copyFileSync(GATE_YML, join(dir, ".brief-to-merge.yml"));
  writeFileSync(join(dir, "PRD.md"), "# PRD\n" + PAD);
  for (const [doc, w] of [["PRD", "w-prd"], ["SRS", "w-srs"], ["SPEC", "w-spec"]]) expect(sr(dir, "measure", doc, "--writer", w).code).toBe(0);
  const line = sr(dir, "begin").out;
  writeFileSync(join(dir, "coder.txt"), line + "\nNONE\n");
  for (const f of ["astra.md", "fable.md"]) writeFileSync(join(dir, f), line + "\n" + NO_BLOCKERS);
  const c = sr(dir, "close", "--coder", "none", "--coder-output", join(dir, "coder.txt"), "--verdict", "astra=pass", "--verdict", "fable=pass",
    "--minutes", `astra=${join(dir, "astra.md")}`, "--minutes", `fable=${join(dir, "fable.md")}`);
  expect(c.code).toBe(0);
  return dir;
}
const stamp = (dir: string, blocking: any[] = []) =>
  writeFileSync(join(dir, ".taskgraph", "analyze-semantic.json"), JSON.stringify({ inputs_hash: hashOf(dir), gaps: [], blocking }));

describe("analyze.ts", () => {
  test("clean graph -> exit 0, no errors", () => {
    const r = run(baseGraph());
    expect(r.code).toBe(0);
    expect(r.out.errors).toEqual([]);
    expect(r.out.counts.in_scope_covered).toBe(2);
  });

  test("a SPEC with Vietnamese headings passes the gate like the English one", () => {
    const viSrs = `# SRS
## FR
- FR-AB-001 Tạo đơn
- FR-AB-002 Huỷ đơn
- FR-AB-003 Báo cáo (chặng 2)
`;
    const viSpec = `# SPEC
## 1. Giới thiệu
### 1.1 Mục đích
## 3. Data Model
### 3.1 Đơn
## 4. API
### 4.1 Tạo đơn (FR-AB-001)
4.1.1 Body
### 4.2 Huỷ đơn (FR-AB-002)
\`\`\`
9.9 trong code block không phải mục
\`\`\`
## 16. Bảng quyết định
| Tiền | FR-AB-001 | N/A — không có tiền |
`;
    const g = baseGraph();
    g.out_of_scope = [{ fr: "FR-AB-003", reason: "chặng 2" }];
    const r = run(g, viSrs, viSpec);
    expect(r.code).toBe(0);
    expect(r.out.errors).toEqual([]);
    const ids = r.out.warnings.map((w: any) => w.id);
    expect(ids).not.toContain("§1.1");
    expect(ids).not.toContain("§16");
  });

  test("OWNER-QUESTIONS.md needs the correct group B on each OQ, even before a graph exists", () => {
    const dir = mkdtempSync(join(tmpdir(), "owner-questions-"));
    const questions = join(dir, "OWNER-QUESTIONS.md");
    const runAnalyze = (...flags: string[]) =>
      Bun.spawnSync(["bun", SCRIPT, "--docs", dir, ...flags], { stdout: "pipe", stderr: "pipe" });
    try {
      const valid = "OQ-VAT-01 — How should tax rounding work?\nGroup: B (money)\n";
      const missing = "OQ-VAT-02 — How should the test be written?\nRecommended: A\n";
      const technical = "\n## OQ-VAT-03 — What should the function be named?\nGroup: A\n";
      writeFileSync(questions, "\uFEFF" + missing);
      expect(runAnalyze("--check-owner-questions").exitCode).toBe(1);
      for (const prefix of ["", "1. ", "- ", "* ", "# ", "#", "**", "## 1. **", "1. __", "_"]) {
        writeFileSync(questions, valid + "\n" + prefix + missing + technical);
        const standalone = runAnalyze("--check-owner-questions");
        const diagnostics = new TextDecoder().decode(standalone.stderr);
        expect(standalone.exitCode).toBe(1);
        expect(diagnostics).toContain("[owner_question_invalid] OQ-VAT-02: OWNER-QUESTIONS.md");
        expect(diagnostics).toContain("[owner_question_invalid] OQ-VAT-03: OWNER-QUESTIONS.md");
        expect(diagnostics).toContain("the agent decides, records TD-xx");
      }
      writeFileSync(questions, valid + "\n__OQ-VAT-04__\nHow should the test be written?\nGroup: A\n");
      expect(runAnalyze("--check-owner-questions").exitCode).toBe(1);
      expect(existsSync(join(dir, ".taskgraph"))).toBe(false);
      writeFileSync(join(dir, "BRIEF.md"), "# VAT\nMode: small\nEstimated lines: 50\n");
      writeFileSync(join(dir, "SPEC.md"), "# VAT\n## 1. Acceptance\nFR-VAT-001 VAT at 10% of 100 is 10.\n");
      expect(runAnalyze().exitCode).toBe(1);
      writeFileSync(questions, valid);
      expect(runAnalyze("--check-owner-questions").exitCode).toBe(0);
      expect(runAnalyze("--check-owner-questions", "--require-semantic").exitCode).toBe(2);
      expect(runAnalyze().exitCode).toBe(0);

      writeFileSync(join(dir, "BRIEF.md"), "# Full module\n");
      writeFileSync(join(dir, "SPEC.md"), SPEC);
      writeFileSync(join(dir, "SRS.md"), SRS);
      writeFileSync(join(dir, "task-graph.json"), JSON.stringify(baseGraph()));
      writeFileSync(questions, valid + "\n1. " + missing);
      const result = runIn(dir);
      expect(result.code).toBe(1);
      expect(result.out.errors).toEqual([expect.objectContaining({ check: "owner_question_invalid", id: "OQ-VAT-02" })]);
    } finally {
      rmSync(dir, { recursive: true });
    }
  });

  test("a short BRIEF + SPEC pair is valid only in Mode: small", () => {
    const dir = mkdtempSync(join(tmpdir(), "analyze-small-"));
    const runSmall = (...flags: string[]) => Bun.spawnSync(["bun", SCRIPT, "--docs", dir, ...flags], { stderr: "pipe", stdout: "pipe" });
    try {
      writeFileSync(join(dir, "SPEC.md"), "# SPEC\n## 1. VAT calculation\nFR-VAT-001 VAT at 10% of 100 is 10.\n");
      writeFileSync(join(dir, "BRIEF.md"), "# VAT\nMode: small\nEstimated lines: 50\n");
      expect(runSmall().exitCode).toBe(0);
      expect(runSmall("--require-semantic").exitCode).toBe(2);
      writeFileSync(join(dir, "BRIEF.md"), "# VAT\nMode: small\nEstimated lines: 151\n");
      expect(runSmall().exitCode).toBe(2);
      writeFileSync(join(dir, "BRIEF.md"), "# VAT\nEstimated lines: 50\n");
      expect(runSmall().exitCode).toBe(2);
      writeFileSync(join(dir, "task-graph.json"), '{"tasks": []}');
      const p = runSmall();
      expect(p.exitCode).toBe(2);
      expect(new TextDecoder().decode(p.stderr)).toContain("Not found: SRS");
    } finally {
      rmSync(dir, { recursive: true });
    }
  });

  test("a small SPEC needs an acceptance ID and a task must always reference an ID", () => {
    const dir = mkdtempSync(join(tmpdir(), "small-spec-id-"));
    try {
      writeFileSync(join(dir, "BRIEF.md"), "# VAT\nMode: small\nEstimated lines: 50\n");
      writeFileSync(join(dir, "SPEC.md"), "# VAT\n## 1. Acceptance\nUC-1 VAT at 10% of 100 is 10.\n");
      const analyzeDocs = (...flags: string[]) =>
        Bun.spawnSync(["bun", SCRIPT, "--docs", dir, ...flags], { stdout: "pipe", stderr: "pipe" });
      const noId = analyzeDocs();
      expect(noId.exitCode).toBe(1);
      expect(new TextDecoder().decode(noId.stderr)).toContain("small_spec_no_fr");
      expect(analyzeDocs("--id-re", "UC-\\d+").exitCode).toBe(0);

      const task = { ...baseGraph().tasks[1], depends_on: [], spec_section: "SPEC §1", srs_refs: [] as string[] };
      const graphPath = join(dir, "task-graph.json");
      writeFileSync(graphPath, JSON.stringify({ tasks: [task] }));
      const result = runIn(dir);
      expect(result.code).toBe(1);
      expect(result.checks).toContain("small_spec_no_fr");
      expect(result.checks).toContain("task_no_fr");
      task.srs_refs = ["UC-1"];
      writeFileSync(graphPath, JSON.stringify({ tasks: [task] }));
      expect(runIn(dir, ["--id-re", "UC-\\d+"]).code).toBe(0);
    } finally {
      rmSync(dir, { recursive: true });
    }
  });

  test("small work passes the Step 3 gate with a reviewed SPEC and is read by inventory", () => {
    const dir = mkdtempSync(join(tmpdir(), "small-gate-"));
    try {
      copyFileSync(GATE_YML, join(dir, ".brief-to-merge.yml"));
      const brief = join(dir, "BRIEF.md");
      writeFileSync(brief, "# VAT\nMode: small\nEstimated lines: 50\n");
      writeFileSync(join(dir, "SPEC.md"), "# VAT\n## 1. Acceptance\nFR-VAT-001 VAT at 10% of 100 is 10.\n");
      const graph = { source_docs: { spec: "SPEC.md" }, tasks: [{
        ...baseGraph().tasks[1], depends_on: [], spec_section: "SPEC §1", srs_refs: ["FR-VAT-001"],
      }] };
      writeFileSync(join(dir, "task-graph.json"), JSON.stringify(graph));
      expect(sr(dir, "measure", "SPEC", "--writer", "opus-vat").code).toBe(0);
      const review = sr(dir, "begin");
      expect(review.code).toBe(0);
      const coder = join(dir, "coder.md");
      const minutes = join(dir, "astra.md");
      writeFileSync(coder, review.out + "\nNONE\n");
      writeFileSync(minutes, review.out + "\n" + NO_BLOCKERS);
      expect(sr(dir, "close", "--coder", "none", "--coder-output", coder, "--verdict", "astra=pass",
        "--minutes", `astra=${minutes}`).code).toBe(0);
      expect(runIn(dir).code).toBe(0);
      stamp(dir);
      expect(runIn(dir, ["--require-semantic"]).code).toBe(0);
      const p = Bun.spawnSync([...INVENTORY_CMD, "--docs", dir, "--no-run"], { stdout: "pipe", stderr: "pipe" });
      expect(p.exitCode).toBe(0);
      const report = JSON.parse(readFileSync(join(dir, ".verify", "inventory.json"), "utf8"));
      expect(report.fr_to_tasks["FR-VAT-001"]).toEqual(["BE-P1-001"]);
      writeFileSync(brief, "# VAT\nMode: small\nEstimated lines: 51\n");
      expect(runIn(dir, ["--require-semantic"]).checks).toContain("spec_not_reviewed");
    } finally {
      rmSync(dir, { recursive: true });
    }
  });

  test("inventory reads a shared SRS from the graph or the gate ledger and blocks a path outside the repo", () => {
    const temp = mkdtempSync(join(tmpdir(), "verify-shared-srs-"));
    try {
      const repo = join(temp, "repo");
      const docs = join(repo, "stage");
      const srs = join(repo, "SRS.md");
      const override = join(repo, "SRS-override.md");
      const outside = join(temp, "outside.md");
      mkdirSync(join(docs, ".gate"), { recursive: true });
      expect(Bun.spawnSync(["git", "-C", repo, "init", "-q"]).exitCode).toBe(0);
      writeFileSync(srs, "# SRS\nFR-AB-001 Shared requirement\n");
      writeFileSync(override, "# SRS\nFR-AB-002 Replacement requirement\n");
      writeFileSync(outside, "# SRS\nFR-AB-003 Outside the repo\n");
      symlinkSync(outside, join(repo, "SRS-outside.md"));
      writeFileSync(join(docs, "SPEC.md"), "# SPEC\n## 1. Rules\n");
      const graph = { source_docs: { srs: "../SRS.md (1.0)" }, tasks: [] };
      const graphPath = join(docs, "task-graph.json");
      const runInventory = (...flags: string[]) =>
        Bun.spawnSync([...INVENTORY_CMD, "--docs", docs, "--no-run", ...flags], { stdout: "pipe", stderr: "pipe" });
      const ids = () => JSON.parse(readFileSync(join(docs, ".verify", "inventory.json"), "utf8")).frs.map((f: any) => f.id);
      writeFileSync(graphPath, JSON.stringify(graph));
      expect(runInventory().exitCode).toBe(0);
      expect(ids()).toEqual(["FR-AB-001"]);
      expect(runInventory("--srs", override).exitCode).toBe(0);
      expect(ids()).toEqual(["FR-AB-002"]);
      expect(runInventory("--srs", outside).exitCode).toBe(0);
      expect(ids()).toEqual(["FR-AB-003"]);
      graph.source_docs.srs = "../SRS-outside.md";
      writeFileSync(graphPath, JSON.stringify(graph));
      const blocked = runInventory();
      expect(blocked.exitCode).toBe(2);
      expect(new TextDecoder().decode(blocked.stderr)).toContain("outside the repository");
      writeFileSync(graphPath, JSON.stringify({ ...graph, source_docs: {} }));
      const ledgerPath = join(docs, ".gate", "ledger.json");
      writeFileSync(ledgerPath, JSON.stringify({ docs: { SRS: { root: "../SRS.md" } } }));
      expect(runInventory().exitCode).toBe(0);
      expect(ids()).toEqual(["FR-AB-001"]);
      symlinkSync("SRS.md", join(repo, "SRS-alias.md"));
      graph.source_docs.srs = "../SRS-alias.md";
      writeFileSync(graphPath, JSON.stringify(graph));
      expect(runInventory().exitCode).toBe(0);
      expect(ids()).toEqual(["FR-AB-001"]);

      graph.source_docs.srs = "../SRS-override.md";
      writeFileSync(graphPath, JSON.stringify(graph));
      const mismatch = runInventory();
      expect(mismatch.exitCode).toBe(2);
      expect(new TextDecoder().decode(mismatch.stderr)).toContain("[source_docs_not_reviewed] SRS.md");
      expect(ids()).toEqual(["FR-AB-001"]);

      writeFileSync(graphPath, JSON.stringify({ ...graph, source_docs: {} }));
      writeFileSync(ledgerPath, JSON.stringify({ docs: { SRS: { root: "../SRS-outside.md" } } }));
      const externalLedger = runInventory();
      expect(externalLedger.exitCode).toBe(2);
      expect(new TextDecoder().decode(externalLedger.stderr)).toContain("outside the repository");
    } finally {
      rmSync(temp, { recursive: true });
    }
  });

  test("inventory rejects a declared SRS that is missing, and --srs mismatching the gate ledger", () => {
    const dir = setup(baseGraph());
    try {
      const local = join(dir, "SRS.md");
      const shared = join(dir, "shared.md");
      const graphPath = join(dir, "task-graph.json");
      const ledgerPath = join(dir, ".gate", "ledger.json");
      const graph = baseGraph();
      const runInventory = (...flags: string[]) =>
        Bun.spawnSync([...INVENTORY_CMD, "--docs", dir, "--no-run", ...flags], { stdout: "pipe", stderr: "pipe" });
      graph.source_docs.srs = "shared.md";
      writeFileSync(graphPath, JSON.stringify(graph));
      const missingGraph = runInventory();
      writeFileSync(graphPath, JSON.stringify({ ...graph, source_docs: {} }));
      mkdirSync(dirname(ledgerPath));
      writeFileSync(ledgerPath, JSON.stringify({ docs: { SRS: { root: "shared.md" } } }));
      const missingLedger = runInventory();
      for (const result of [missingGraph, missingLedger]) {
        expect(result.exitCode).toBe(2);
        expect(new TextDecoder().decode(result.stderr)).toContain(shared);
      }

      writeFileSync(shared, SRS);
      const mismatch = runInventory("--srs", local);
      expect(mismatch.exitCode).toBe(2);
      expect(new TextDecoder().decode(mismatch.stderr)).toContain("[source_docs_not_reviewed] SRS.md");
      symlinkSync("shared.md", join(dir, "srs-alias.md"));
      expect(runInventory("--srs", join(dir, "srs-alias.md")).exitCode).toBe(0);
      expect(runIn(dir, ["--srs", local]).code).toBe(0);
    } finally {
      rmSync(dir, { recursive: true });
    }
  });

  test("inventory still reads the module's SPEC.md when graph.source_docs.spec points to PRD.md", () => {
    const graph = baseGraph();
    graph.source_docs.spec = "PRD.md";
    const dir = setup(graph);
    try {
      writeFileSync(join(dir, "PRD.md"), "# PRD\n");
      const linked = join(dir, "SPEC-api.md");
      writeFileSync(join(dir, "SPEC.md"), SPEC + "\n[API](SPEC-api.md)\n");
      writeFileSync(linked, "# API\n");
      const result = Bun.spawnSync([...INVENTORY_CMD, "--docs", dir, "--no-run"], { stdout: "pipe", stderr: "pipe" });
      expect(result.exitCode).toBe(0);
      const report = JSON.parse(readFileSync(join(dir, ".verify", "inventory.json"), "utf8"));
      expect(report.inputs.files.SPEC).toEqual([join(dir, "SPEC.md"), linked]);
    } finally {
      rmSync(dir, { recursive: true });
    }
  });

  test("inventory finds stubs in files whose names have accents or spaces, also after a rename", () => {
    const dir = setup(baseGraph());
    const git = (...args: string[]) => expect(Bun.spawnSync(["git", "-C", dir, "-c", "user.name=t", "-c", "user.email=t@example.invalid", ...args]).exitCode).toBe(0);
    try {
      git("init", "-q");
      writeFileSync(join(dir, "old.ts"), "// TODO old\n".repeat(20));
      git("add", ".");
      git("commit", "-qm", "base");
      writeFileSync(join(dir, "café.ts"), "// TODO one\n");
      git("add", ".");
      git("commit", "-qm", "code");
      git("mv", "old.ts", "đổi tên.ts");
      writeFileSync(join(dir, "mới a.ts"), "// TODO two\n");
      const p = Bun.spawnSync([...INVENTORY_CMD, "--docs", dir, "--no-run", "--base", "HEAD~1"], { stdout: "pipe", stderr: "pipe" });
      expect(p.exitCode).toBe(0);
      const hits = JSON.parse(readFileSync(join(dir, ".verify", "inventory.json"), "utf8")).hard_gaps.stub_hits;
      expect([...new Set(hits.map((h: any) => h.file.normalize("NFC")))].sort()).toEqual(["café.ts", "mới a.ts", "đổi tên.ts"]);
    } finally {
      rmSync(dir, { recursive: true });
    }
  });

  test("inventory really runs ERP_TEST_CMD, on Windows with Git Bash, and records its exit code", () => {
    const dir = setup(baseGraph());
    try {
      mkdirSync(join(dir, "apps", "frappe"), { recursive: true });
      mkdirSync(join(dir, "apps", "shop", "shop"), { recursive: true });
      writeFileSync(join(dir, "apps", "shop", "shop", "hooks.py"), "app_name = 'shop'\n");
      expect(Bun.spawnSync(["git", "-C", dir, "init", "-q"]).exitCode).toBe(0);
      const env = { ...process.env, ERP_TEST_CMD: 'echo "ran in $(basename "$BASH"), CHERE_INVOKING=$CHERE_INVOKING"; pwd; [ -f apps/shop/shop/hooks.py ] && echo "at the repo root"; exit 3' };
      const p = Bun.spawnSync([...INVENTORY_CMD, "--docs", dir], { stdout: "pipe", stderr: "pipe", env });
      expect(p.exitCode).toBe(0);
      const run = JSON.parse(readFileSync(join(dir, ".verify", "inventory.json"), "utf8")).runs.find((r: any) => r.label === "test");
      expect(run.exit_code).toBe(3);
      expect(run.output_tail).toContain("ran in bash");
      expect(run.output_tail).toContain("CHERE_INVOKING=1");
      expect(run.output_tail).toContain(basename(dir)); // pwd
      expect(run.output_tail).toContain("at the repo root");
    } finally {
      rmSync(dir, { recursive: true });
    }
  });

  test("analyze outside the gate does not take the SRS from the gate ledger (as before 0.1.4)", () => {
    const graph: any = baseGraph();
    delete graph.source_docs.srs;
    const dir = setup(graph);
    try {
      mkdirSync(join(dir, ".gate"), { recursive: true });
      writeFileSync(join(dir, "other-srs.md"), "# SRS\nFR-ZZ-999 Other\n");
      writeFileSync(join(dir, ".gate", "ledger.json"), JSON.stringify({ docs: { SRS: { root: "other-srs.md" } } }));
      const r = runIn(dir, []);
      expect(r.code).toBe(0);
      expect(r.out.errors).toEqual([]);
    } finally {
      rmSync(dir, { recursive: true });
    }
  });

  test("analyze --srs explicit still reads an SRS outside the repo", () => {
    const dir = setup(baseGraph(), "# Default SRS\nFR-AB-999\n");
    const outside = mkdtempSync(join(tmpdir(), "analyze-explicit-srs-"));
    try {
      const srs = join(outside, "SRS.md");
      writeFileSync(srs, SRS);
      expect(runIn(dir).code).toBe(1);
      const result = runIn(dir, ["--srs", srs]);
      expect(result.code).toBe(0);
      expect(result.out.counts.in_scope_covered).toBe(2);
      const hash = Bun.spawnSync(["bun", SCRIPT, "--docs", dir, "--srs", srs, "--print-hash"], { stdout: "pipe" });
      expect(hash.exitCode).toBe(0);
      expect(/^[a-f0-9]{64}$/.test(new TextDecoder().decode(hash.stdout).trim())).toBe(true);
    } finally {
      rmSync(dir, { recursive: true });
      rmSync(outside, { recursive: true });
    }
  });

  test("dropping the only task of FR-AB-002 -> fr_no_task", () => {
    const g = baseGraph();
    g.tasks = g.tasks.filter((t) => t.id !== "BE-P1-002");
    g.tasks[0].srs_refs = ["FR-AB-001"];
    const r = run(g);
    expect(r.code).toBe(1);
    expect(r.out.errors).toContainEqual(expect.objectContaining({ check: "fr_no_task", id: "FR-AB-002" }));
  });

  test("an undeclared out-of-scope FR -> fr_no_task; declared without a reason -> out_of_scope_no_reason", () => {
    const g1 = baseGraph();
    g1.out_of_scope = [];
    expect(run(g1).checks).toContain("fr_no_task");
    const g2 = baseGraph();
    g2.out_of_scope = [{ fr: "FR-AB-003", reason: " " }];
    expect(run(g2).checks).toContain("out_of_scope_no_reason");
  });

  test("a task pointing to an unknown FR, with no FR, and a missing SPEC section -> 3 errors", () => {
    const g = baseGraph();
    g.tasks.push({ id: "FE-P1-001", type: "frontend", phase: "P1", depends_on: [], spec_section: "SPEC §9.9", srs_refs: ["FR-ZZ-999"], output_file: "d.tsx" });
    g.tasks.push({ id: "FE-P1-002", type: "frontend", phase: "P1", depends_on: [], spec_section: "SPEC §4.2", srs_refs: [], output_file: "e.tsx" });
    const r = run(g);
    expect(r.checks).toEqual(expect.arrayContaining(["task_unknown_fr", "task_no_fr", "task_unknown_spec_section"]));
  });

  test("a dependency cycle, an unknown id, phase out of order", () => {
    const g = baseGraph();
    g.tasks[1].depends_on = ["BE-P1-002"];
    g.tasks[2].depends_on = ["BE-P1-001"];
    g.tasks[0].depends_on = ["BE-P1-001", "XX-P9-404"];
    const r = run(g);
    expect(r.checks).toEqual(expect.arrayContaining(["dep_cycle", "dep_unknown", "dep_phase_order"]));
  });

  test("SPEC mentions an FR not in the SRS -> spec_unknown_fr", () => {
    const r = run(baseGraph(), SRS, SPEC + "\n### 4.3 Export file (FR-AB-077)\n");
    expect(r.out.errors).toContainEqual(expect.objectContaining({ check: "spec_unknown_fr", id: "FR-AB-077" }));
  });

  test("a level-2 SPEC section with no FR and no task -> only a warning; a reference section (1.1 Purpose) is self-excluded", () => {
    const r = run(baseGraph(), SRS, SPEC + "\n### 3.2 Inventory metrics\nnote\n");
    const ids = r.out.warnings.map((w: any) => w.id);
    expect(ids).toContain("§3.2");
    expect(ids).not.toContain("§1.1");
    expect(r.code).toBe(0);
  });

  test("a SPEC section with an FR that no task points to -> spec_section_fr_no_task (the FR still has a task elsewhere)", () => {
    const r = run(baseGraph(), SRS, SPEC + "\n### 4.3 Bulk cancel (FR-AB-002)\n");
    expect(r.out.errors).toContainEqual(expect.objectContaining({ check: "spec_section_fr_no_task", id: "§4.3" }));
  });

  test("a file SPEC mentions that no task writes -> only a warning", () => {
    const r = run(baseGraph(), SRS, SPEC + "\n### 4.4 Export (FR-AB-001)\nWrite \`src/export/csv.ts\`\n");
    expect(r.out.warnings).toContainEqual(expect.objectContaining({ check: "spec_file_no_task", id: "src/export/csv.ts" }));
  });

  describe("gate into Step 3 (--require-semantic)", () => {
    test("no layer 2 yet -> semantic_missing, exit 1 even though the machine layer is clean", () => {
      const dir = setup(baseGraph());
      expect(runIn(dir).code).toBe(0);
      const r = runIn(dir, ["--require-semantic"]);
      expect(r.code).toBe(1);
      expect(r.checks).toContain("semantic_missing");
    });

    test("layer 2 stamped against the right document set, nothing blocking -> exit 0", () => {
      const dir = setupReviewed(baseGraph());
      runIn(dir);
      stamp(dir);
      const r = runIn(dir, ["--require-semantic"]);
      expect(r.checks).toEqual([]);
      expect(r.code).toBe(0);
    });

    test("dropping 1 task while its FR + SPEC section are still covered by another task: the machine layer does NOT see it, the gate still blocks because the layer-2 stamp is stale", () => {
      const g = baseGraph();
      g.tasks.push({ id: "BE-P1-003", type: "backend", phase: "P1", depends_on: ["MG-P0-001"], spec_section: "SPEC §4.1", srs_refs: ["FR-AB-001"], output_file: "b2.ts" });
      const dir = setupReviewed(g);
      runIn(dir);
      stamp(dir); // the agent has read the full set
      g.tasks = g.tasks.filter((t) => t.id !== "BE-P1-003");
      writeFileSync(join(dir, "task-graph.json"), JSON.stringify(g));
      expect(runIn(dir).code).toBe(0); // known limit of the machine layer
      const r = runIn(dir, ["--require-semantic"]);
      expect(r.code).toBe(1);
      expect(r.checks).toContain("semantic_stale");
    });

    test("layer 2 still has a blocking entry -> semantic_blocking", () => {
      const dir = setupReviewed(baseGraph());
      runIn(dir);
      stamp(dir, [{ id: "GAP-1", detail: "SPEC §4.2 is missing a task to send the notification" }]);
      const r = runIn(dir, ["--require-semantic"]);
      expect(r.code).toBe(1);
      expect(r.out.errors).toContainEqual(expect.objectContaining({ check: "semantic_blocking", id: "GAP-1" }));
    });

    for (const bad of ["null", "false", "0", '""', "[]", "{}", "not json"]) {
      test(`layer-2 file = ${bad} -> blocked`, () => {
        const dir = setup(baseGraph());
        runIn(dir);
        writeFileSync(join(dir, ".taskgraph", "analyze-semantic.json"), bad);
        const r = runIn(dir, ["--require-semantic"]);
        expect(r.code).toBe(1);
        expect(r.checks.length).toBeGreaterThan(0);
      });
    }

    test("rerunning the machine layer does not delete the layer-2 file", () => {
      const dir = setup(baseGraph());
      runIn(dir);
      stamp(dir);
      runIn(dir);
      expect(existsSync(join(dir, ".taskgraph", "analyze-semantic.json"))).toBe(true);
    });
  });

  describe("open_questions (SPEC gate)", () => {
    const oq = (status: string, extra: any = {}) => ({ id: "OQ-AB-01", question: "How should rounding work?", owner: "owner", status, ...extra });

    test("an open question with a valid Group B -> only puts the task and its dependents into not_ready", () => {
      const g = baseGraph();
      (g.tasks[0] as any).open_questions = [oq("open", { group: "B (money)" })];
      const r = run(g);
      expect(r.code).toBe(0);
      expect(r.out.errors).toEqual([]);
      expect(r.out.counts.open_questions_open).toBe(1);
      expect(r.out.not_ready.map((x: any) => x.task).sort()).toEqual(["BE-P1-001", "BE-P1-002", "MG-P0-001"]);
      expect(r.out.not_ready).toContainEqual({ task: "MG-P0-001", reason: "open question OQ-AB-01" });
    });

    test("--require-ready -> task_not_ready blocks", () => {
      const g = baseGraph();
      (g.tasks[2] as any).open_questions = [oq("open", { group: "B (money)" })];
      const r = runIn(setup(g), ["--require-ready"]);
      expect(r.code).toBe(1);
      expect(r.out.errors).toContainEqual(expect.objectContaining({ check: "task_not_ready", id: "BE-P1-002" }));
      expect(r.checks.filter((c) => c === "task_not_ready").length).toBe(1);
    });

    test("an open question missing Group, with Group A, or the wrong Group B type -> the agent decides, records TD-xx", () => {
      for (const fields of [{}, { group: "A" }, { group: "B (wording)" }]) {
        const g = baseGraph();
        (g.tasks[2] as any).open_questions = [oq("open", fields)];
        const r = run(g);
        expect(r.code).toBe(1);
        const error = r.out.errors.find((e: any) => e.check === "open_question_invalid" && e.id === "BE-P1-002");
        expect(error?.detail).toContain("the agent decides, records TD-xx");
        expect(r.out.not_ready).toContainEqual({ task: "BE-P1-002", reason: "open question OQ-AB-01" });
      }
    });

    test("an old question already decided with decided_on and no Group -> ready even with --require-ready", () => {
      const g = baseGraph();
      (g.tasks[0] as any).open_questions = [oq("decided", { decided_on: "2026-01-15" })];
      const r = runIn(setup(g), ["--require-ready"]);
      expect(r.code).toBe(0);
      expect(r.out.not_ready).toEqual([]);
    });

    test("malformed structure (unknown status, decided with no date, missing owner) -> open_question_invalid and still treated as open", () => {
      for (const bad of [oq("maybe", { group: "B (money)" }), oq("decided"),
        { id: "OQ-AB-02", question: "x", status: "open", group: "B (money)" }]) {
        const g = baseGraph();
        (g.tasks[2] as any).open_questions = [bad];
        const r = run(g);
        expect(r.code).toBe(1);
        expect(r.checks).toContain("open_question_invalid");
        expect(r.out.not_ready.map((x: any) => x.task)).toContain("BE-P1-002");
      }
    });

    test("the old string form -> error for missing Group, still treated as open", () => {
      const g = baseGraph();
      (g.tasks[2] as any).open_questions = ["OQ-AB-09"];
      const r = run(g);
      expect(r.code).toBe(1);
      expect(r.checks).toContain("open_question_invalid");
      expect(r.out.not_ready).toContainEqual({ task: "BE-P1-002", reason: "open question OQ-AB-09" });
    });

    test("a '## 16. Decision table' section mentioning an FR needs no task (reference section)", () => {
      const r = run(baseGraph(), SRS, SPEC + "\n## 16. Decision table\n| Money | FR-AB-001 | N/A — no money involved |\n");
      expect(r.code).toBe(0);
    });
  });

  const REAL = process.env.ANALYZE_REAL;
  // Known limit: dropping 1 task from a group of several tasks sharing an FR + SPEC section usually is NOT caught by the machine layer; the semantic Analyze layer (agent) handles that case.
  // The machine case it must catch: forgetting an entire feature = dropping EVERY task of 1 FR.
  test.skipIf(!REAL || !existsSync(join(REAL ?? "", "task-graph.json")))("real module: dropping every task of 1 FR -> fr_no_task", () => {
    const dir = mkdtempSync(join(tmpdir(), "analyze-real-"));
    cpSync(REAL!, dir, { recursive: true });
    const g = JSON.parse(readFileSync(join(dir, "task-graph.json"), "utf8"));
    const count = new Map<string, number>();
    for (const t of g.tasks) for (const f of t.srs_refs ?? []) count.set(f, (count.get(f) ?? 0) + 1);
    // the FR with the fewest tasks
    const lone = [...count.entries()].sort((a, b) => a[1] - b[1])[0][0];
    const gone = new Set(g.tasks.filter((t: any) => (t.srs_refs ?? []).includes(lone)).map((t: any) => t.id));
    g.tasks = g.tasks.filter((t: any) => !gone.has(t.id));
    for (const t of g.tasks) t.depends_on = (t.depends_on ?? []).filter((d: string) => !gone.has(d));
    writeFileSync(join(dir, "task-graph.json"), JSON.stringify(g));
    const p = Bun.spawnSync(["bun", SCRIPT, "--docs", dir], { stdout: "pipe" });
    const out = JSON.parse(readFileSync(join(dir, ".taskgraph", "analyze.json"), "utf8"));
    expect(p.exitCode).toBe(1);
    expect(out.errors).toContainEqual(expect.objectContaining({ check: "fr_no_task", id: lone }));
  });
});
