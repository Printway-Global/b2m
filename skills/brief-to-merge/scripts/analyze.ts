#!/usr/bin/env bun
/**
 * Analyze — machine cross-check of SRS <-> SPEC <-> task-graph.json BEFORE coding (Step 2 -> Step 3).
 * Idea taken from the /analyze command of GitHub's Spec Kit.
 *
 * Purpose: catch missing/mismatched traceability while it's still cheap to fix (edit JSON), instead of
 * letting Step 3 burn money implementing before Step 4 finds the gap.
 *
 * Usage:
 *   bun analyze.ts --docs <folder> [--srs <path>] [--spec <path>] [--graph <path>] [--id-re <regex>] [--out <path>]
 *
 *   --docs   module folder (contains task-graph.json; SPEC.md/SRS.md also live here by default)
 *   --srs    explicit SRS path, may live outside the repo (default: source_docs.srs, the gate ledger, then {docs}/SRS.md)
 *            Mode: small in BRIEF.md uses SPEC as the FR source. Without a graph yet, only the two document files are checked.
 *   --spec   same idea for SPEC
 *   --id-re  requirement ID regex (default FR-XX-NNN, same as inventory.ts in Step 4)
 *   --out    result JSON file (default {docs}/.taskgraph/analyze.json)
 *   --check-owner-questions  only check the Group of OQ blocks in OWNER-QUESTIONS.md (if present), used before sending and before there is a graph
 *   --print-hash        only print the fingerprint (sha256) of the current SRS + SPEC + task-graph then exit — to stamp a layer-2 result
 *   --require-semantic  GATE INTO STEP 3: adds a blocking error if {docs}/.taskgraph/analyze-semantic.json (layer 2, agent) is missing,
 *                       stamped against a different document set than the current one (docs/graph changed after the agent last read them), or still has a `blocking` entry.
 *                       Spec gate in the same command: SRS/SPEC paths come ONLY from {docs}/.gate/ledger.json (`--srs`/`--spec`
 *                       → exit 2); `spec-review.py check {docs}` must exit 0; graph source_docs pointing at another file (realpath)
 *                       → blocking error; every file read (root + linked chapters) must be listed, same sha256, in the passed round.
 *   --semantic <path>   alternate path for the layer-2 file
 *   --require-ready     adds a `task_not_ready` blocking error for every task with an open question (open_questions status "open") or that
 *                       depends (directly/indirectly) on such a task — used when running the WHOLE module in one go
 *
 * Unresolved SPEC question attached to a task (SPEC gate):
 *   "open_questions": [{ "id": "OQ-XX-01", "question": "…", "owner": "owner", "group": "B (money)", "status": "open", "decided_on": null }]
 *   Malformed structure or an open question missing a valid group B = blocking error `open_question_invalid`, including the old string form.
 *   A resolved question (status "decided") needs decided_on "YYYY-MM-DD" and is exempt from the group check, to keep old data compatible.
 *   A task with an open question, and every task depending on it, → listed in the result's `not_ready` (not dispatched). Without --require-ready this is only reported, not blocking
 *   (the rest of the module can still be dispatched).
 *
 * Exit code: 0 = clean (warnings only), 1 = has blocking errors (must fix task-graph before Step 3), 2 = missing input.
 *
 * FR intentionally not done this round (SRS shared across several stages) → declare in task-graph:
 *   "out_of_scope": [{ "fr": "FR-XX-001", "reason": "stage 2" }]
 * An FR with no task and no declared reason = blocking error.
 */
import { createHash } from "crypto";
import { spawnSync } from "child_process";
import { existsSync, mkdirSync, readFileSync, statSync, writeFileSync } from "fs";
import { dirname, join, relative, resolve } from "path";
import { fileURLToPath } from "url";
import { chapterFiles } from "./chapter-links.ts";
import { NO_PYTHON, python, pythonEnv } from "./python.ts";
import { lf, readText, reviewedSourceMismatch, smallBrief, sourceDocs } from "./source-docs.ts";

const argv = process.argv.slice(2);
const arg = (k: string): string | undefined => {
  const i = argv.indexOf(`--${k}`);
  return i >= 0 ? argv[i + 1] : undefined;
};

const DOCS = arg("docs");
if (!DOCS) {
  console.error("Missing --docs <folder>");
  process.exit(2);
}
const docs = resolve(DOCS);

type Issue = { check: string; id: string; detail: string };
const errors: Issue[] = [];
const warnings: Issue[] = [];
const OQ_GROUPS = new Set(["B (money)", "B (customers)", "B (permissions)", "B (scope)", "B (irreversible)"]);
const OQ_GROUP_ERROR = "Group must be B (money|customers|permissions|scope|irreversible). Group A questions: the agent decides, records TD-xx, and does not send them to the owner";
const checkOwnerQuestions = argv.includes("--check-owner-questions");
const GATE = argv.includes("--require-semantic");
const printHash = argv.includes("--print-hash");
const requireReady = argv.includes("--require-ready");
if (checkOwnerQuestions && (GATE || printHash || requireReady)) {
  console.error("--check-owner-questions runs standalone with --docs, not together with --require-semantic, --require-ready or --print-hash");
  process.exit(2);
}
const ownerQuestionsPath = join(docs, "OWNER-QUESTIONS.md");
if (existsSync(ownerQuestionsPath)) {
  const text = readFileSync(ownerQuestionsPath, "utf8").replace(/^\uFEFF/, "");
  const questions = [...text.matchAll(/^[ \t]*(?:#[ \t]*|(?:[0-9]+[.)]|[-*+])[ \t]+)*(?:(?:\*\*|__|\*|_)[ \t]*)?(OQ-[A-Z0-9]+(?:-[A-Z0-9]+)*)(?![A-Za-z0-9])/gm)];
  for (const [i, question] of questions.entries()) {
    const block = text.slice(question.index, questions[i + 1]?.index);
    const groups = [...block.matchAll(/^[ \t]*Group:[ \t]*([^\r\n]*)/gm)];
    if (groups.length !== 1 || !OQ_GROUPS.has(groups[0][1].trim())) {
      errors.push({ check: "owner_question_invalid", id: question[1], detail: `OWNER-QUESTIONS.md: ${OQ_GROUP_ERROR}` });
    }
  }
}

function printInputErrors() {
  for (const { check, id, detail } of errors) console.error(`  ✗ [${check}] ${id}: ${detail}`);
}

if (checkOwnerQuestions) {
  if (!statSync(docs, { throwIfNoEntry: false })?.isDirectory()) {
    console.error(`Directory not found: ${docs}`);
    process.exit(2);
  }
  printInputErrors();
  if (!errors.length) console.log("Analyze: checked OWNER-QUESTIONS.md, 0 errors.");
  process.exit(errors.length ? 1 : 0);
}

const brief = smallBrief(docs);
const graphPath = resolve(arg("graph") ?? join(docs, "task-graph.json"));
const hasGraph = existsSync(graphPath);
const docsOnly = brief && !hasGraph && !GATE && !arg("graph") && !printHash && !requireReady;
if (!hasGraph && !docsOnly) {
  console.error(`Not found: ${graphPath}`);
  process.exit(2);
}
let graph: any;
const graphRaw = hasGraph ? readText(graphPath) : "{}";
try {
  graph = JSON.parse(graphRaw);
} catch (e) {
  console.error(`task-graph.json failed to parse: ${e}`);
  process.exit(2);
}
if (graph === null || typeof graph !== "object" || Array.isArray(graph)) {
  console.error("task-graph.json must be a JSON object");
  process.exit(2);
}
const tasks: any[] = Array.isArray(graph.tasks) ? graph.tasks.filter((t: unknown) => t !== null && typeof t === "object" && !Array.isArray(t)) : [];

if (Array.isArray(graph.tasks) && tasks.length !== graph.tasks.length)
  errors.push({ check: "task_invalid", id: graphPath, detail: `${graph.tasks.length - tasks.length} entries in tasks are not objects` });
if (brief && GATE && tasks.length === 0)
  errors.push({ check: "tasks_missing", id: graphPath, detail: "Mode: small needs at least one task before code is dispatched" });
// Gate mode: the ONE path of each document is the root recorded in the spec-gate ledger (steps/1-spec.md, spec-review.py).
const sources = sourceDocs(docs);
const { ledger } = sources;
if (GATE) {
  if (printHash) {
    console.error("--print-hash and --require-semantic are two different modes (hash for layer 2 vs the step-3 gate): use one");
    process.exit(2);
  }
  if (argv.includes("--srs") || argv.includes("--spec")) {
    console.error("--srs/--spec are not accepted with --require-semantic: the gate reads the roots recorded in .gate/ledger.json");
    process.exit(2);
  }
}
const pick = (doc: string, fromGraph: string | undefined): string => {
  if (GATE) {
    const graphDoc = sources.fromGraph(fromGraph);
    const chosen = sources.fromLedger(doc) ?? join(docs, `${doc}.md`);
    const mismatch = reviewedSourceMismatch(graphDoc, chosen);
    if (mismatch) errors.push({ check: "source_docs_not_reviewed", id: `${doc}.md`, detail: mismatch });
    return chosen;
  }
  return sources.pick(doc, fromGraph, { explicit: arg(doc.toLowerCase()) });
};
const srsPath = brief ? null : pick("SRS", graph.source_docs?.srs);
const specPath = pick("SPEC", graph.source_docs?.spec);
for (const [name, p] of [["SRS", srsPath], ["SPEC", specPath]] as const) {
  if (p && !existsSync(p)) {
    console.error(`Not found: ${name}: ${p} (pass --${name.toLowerCase()})`);
    process.exit(2);
  }
}
// Documents split by chapter: ONLY the chapters the root file LINKS to, in link order — shared rule in scripts/chapter-links.ts
// (same as spec-review.py). Headings, IDs and the input fingerprint are computed over the WHOLE bundle; rejection rules (missing
// chapter/symlink, a mention that isn't a valid link) → stop (exit code 2).
const filesRead: Record<string, string[]> = {};
const withChapters = (main: string, prefix: string): string => {
  const { files, problems } = chapterFiles(main, prefix);
  if (problems.length) {
    console.error(problems.join("\n"));
    process.exit(2);
  }
  filesRead[prefix] = files;
  return [readText(main), ...files.slice(1).map((f) => `\n\n<!-- chapter: ${relative(dirname(main), f)} -->\n` + readText(f))].join("");
};
const srs = srsPath ? withChapters(srsPath, "SRS") : "";
const spec = withChapters(specPath, "SPEC");
if (brief) {
  if (specPath !== join(docs, "SPEC.md") || filesRead.SPEC.length !== 1 || !spec.trim()) {
    console.error("Mode: small needs one SPEC.md file with content, not split into chapters");
    process.exit(2);
  }
  filesRead.BRIEF = [join(docs, "BRIEF.md")];
}

// ---------- extract IDs ----------
const FR_RE = arg("id-re") ? new RegExp(`\\b(?:${arg("id-re")})\\b`, "g") : /\bFR-[A-Z][A-Z0-9]*-\d+\b/g;
const idsIn = (text: string): Map<string, number> => {
  const m = new Map<string, number>();
  text.split("\n").forEach((line, i) => {
    for (const id of line.match(FR_RE) ?? []) if (!m.has(id)) m.set(id, i + 1);
  });
  return m;
};
const specFr = idsIn(spec);
const srsFr = brief ? specFr : idsIn(srs);
const requirementsDoc = brief ? "SPEC" : "SRS";
if (brief && specFr.size === 0) {
  errors.push({ check: "small_spec_no_fr", id: "SPEC.md", detail: "Mode: small needs at least one acceptance-criterion ID matching --id-re (default FR-XX-NNN)" });
}
if ((docsOnly || printHash) && errors.length) {
  printInputErrors();
  process.exit(1);
}
if (docsOnly) {
  console.log("Analyze: BRIEF.md and SPEC.md are valid for Mode: small. Run again once task-graph.json exists.");
  process.exit(0);
}
// Input-set fingerprint: layer 2 (agent) only stays valid when stamped against this exact set
const hasher = createHash("sha256").update(srs).update("\0").update(spec).update("\0").update(graphRaw);
if (brief) hasher.update("\0").update(brief);
const inputsHash = hasher.digest("hex");
if (printHash) {
  console.log(inputsHash);
  process.exit(0);
}

// SPEC section: heading "## 3." / "### 3.5 Name" / "#### 5.12.1 ..." → "3", "3.5", "5.12.1";
// also a subsection written at the start of a non-heading line ("8.1.3 New env", "**8.1.3** ...") — needs >= 1 dot
// so it isn't mistaken for a numbered list "1. ..."
const specSections = new Set<string>();
// FR mentioned in each section's body (up to the next section) — a section with an FR is a section specifying work to do
const sectionFrs = new Map<string, { line: number; frs: Set<string> }>();
const sectionTitle = new Map<string, string>();
// file paths in backticks per section — to warn about a SPEC-mentioned file no task writes
const FILE_RE = /`([\w@.\-/{}<>*]+\/[\w.\-{}<>*]+\.(?:ts|tsx|js|jsx|mjs|cjs|py|json|ya?ml|sh|sql|css|scss|vue|go|rs))`/g;
const sectionFiles = new Map<string, Map<string, number>>();
let inFence = false;
let cur: string | null = null;
spec.split("\n").forEach((line, i) => {
  if (/^\s*(```|~~~)/.test(line)) inFence = !inFence;
  if (!inFence) {
    const h = line.match(/^#{1,6}\s+(?:§\s*)?(\d+(?:\.\d+)*)\.?(?:\s|$)/);
    const p = line.match(/^(?:\*\*)?(?:§\s*)?(\d+(?:\.\d+)+)\.?(?:\*\*)?\s/);
    const m = h ?? p;
    if (m) {
      specSections.add(m[1]);
      cur = m[1];
      if (!sectionTitle.has(cur)) sectionTitle.set(cur, line);
      if (!sectionFrs.has(cur)) sectionFrs.set(cur, { line: i + 1, frs: new Set() });
    } else if (/^#{1,6}\s/.test(line)) cur = null; // unnumbered heading (table of contents, appendix...) — don't attribute to the previous section
  }
  if (cur) for (const id of line.match(FR_RE) ?? []) sectionFrs.get(cur)!.frs.add(id);
  if (cur) for (const m of line.matchAll(FILE_RE)) {
    if (!sectionFiles.has(cur)) sectionFiles.set(cur, new Map());
    if (!sectionFiles.get(cur)!.has(m[1])) sectionFiles.get(cur)!.set(m[1], i + 1);
  }
});
const sectionRefs = (s: unknown): string[] =>
  typeof s === "string" ? [...s.matchAll(/§\s*(\d+(?:\.\d+)*)/g)].map((m) => m[1]) : [];

// task-graph has 2 schema generations (same as inventory.ts): srs_refs|fr_refs, output_file|files
const frRefsOf = (t: any): string[] => t.srs_refs ?? t.fr_refs ?? [];
const outputsOf = (t: any): string[] => t.files ?? (t.output_file ? [t.output_file] : []);

// ---------- 1. task: duplicate id, missing FR, unknown FR, SPEC section not found ----------
const taskById = new Map<string, any>();
for (const t of tasks) {
  if (!t.id) {
    errors.push({ check: "task_no_id", id: t.name ?? "?", detail: "task has no id" });
    continue;
  }
  if (taskById.has(t.id)) errors.push({ check: "task_duplicate_id", id: t.id, detail: "duplicate id" });
  taskById.set(t.id, t);
}

const outOfScope = new Map<string, string>();
for (const o of graph.out_of_scope ?? []) {
  const fr = typeof o === "string" ? o : o?.fr;
  const reason = typeof o === "string" ? "" : o?.reason ?? "";
  if (!fr) continue;
  if (!reason.trim()) errors.push({ check: "out_of_scope_no_reason", id: fr, detail: "declared out of scope but no reason given" });
  if (!srsFr.has(fr)) warnings.push({ check: "out_of_scope_unknown_fr", id: fr, detail: "FR declared out of scope is not in the SRS" });
  outOfScope.set(fr, reason);
}

const frToTasks = new Map<string, string[]>();
for (const t of tasks) {
  const refs = frRefsOf(t);
  if (refs.length === 0)
    errors.push({ check: "task_no_fr", id: t.id, detail: "task doesn't trace to any FR (srs_refs empty)" });
  for (const r of refs) {
    if (!srsFr.has(r)) errors.push({ check: "task_unknown_fr", id: t.id, detail: `${r} is not in ${requirementsDoc}` });
    if (!frToTasks.has(r)) frToTasks.set(r, []);
    frToTasks.get(r)!.push(t.id);
  }
  const secs = sectionRefs(t.spec_section);
  if (secs.length === 0) {
    errors.push({ check: "task_no_spec_section", id: t.id, detail: `spec_section has no § section: ${JSON.stringify(t.spec_section ?? null)}` });
  } else {
    for (const s of secs)
      if (!specSections.has(s)) errors.push({ check: "task_unknown_spec_section", id: t.id, detail: `§${s} has no heading in SPEC` });
  }
  if (outputsOf(t).length === 0 && t.type !== "test")
    warnings.push({ check: "task_no_output_file", id: t.id, detail: "no output_file — Step 4 can't count the code" });
  // edit_files: the FULL list of files the task touches (step-gate.py). An old graph without this field is still valid.
  if (t.edit_files !== undefined) {
    const list: unknown[] = Array.isArray(t.edit_files) ? t.edit_files : [];
    const bad = list.filter((f) => typeof f !== "string" || f !== f.trim() || /[*?[\]\\<>{}\x00-\x1f\x7f]/.test(f) || /^[A-Za-z]:/.test(f) || f.split("/").some((p) => ["", ".", ".."].includes(p)));
    if (!list.length || bad.length)
      errors.push({ check: "edit_files_invalid", id: t.id, detail: `needs an array of exact paths from the repo root, got ${JSON.stringify(bad.length ? bad : t.edit_files)}` });
    else for (const f of outputsOf(t).filter((f) => !list.includes(f)))
      errors.push({ check: "edit_files_invalid", id: t.id, detail: `missing output_file ${f}` });
  }
}

// ---------- 2. FR: no task, out of scope but still has a task ----------
const frNoTask: string[] = [];
for (const [fr, line] of srsFr) {
  const covered = (frToTasks.get(fr) ?? []).length > 0;
  if (!covered && !outOfScope.has(fr)) {
    frNoTask.push(fr);
    errors.push({ check: "fr_no_task", id: fr, detail: `${requirementsDoc} line ${line}: no task covers this, and it isn't declared out_of_scope` });
  }
  if (covered && outOfScope.has(fr))
    warnings.push({ check: "out_of_scope_but_has_task", id: fr, detail: `declared out of scope but has a task: ${frToTasks.get(fr)!.join(", ")}` });
}

// ---------- 3. SPEC mentions an FR not in the SRS (SPEC invents its own requirement) ----------
for (const [fr, line] of specFr)
  if (!srsFr.has(fr)) errors.push({ check: "spec_unknown_fr", id: fr, detail: `SPEC line ${line} mentions an FR not in the SRS` });

// ---------- 4. dependencies: unknown id, phase out of order, cycle ----------
const PH = (p: string) => Number(String(p ?? "").replace(/\D/g, "")) || 0;
for (const t of tasks) {
  for (const d of t.depends_on ?? []) {
    const dt = taskById.get(d);
    if (!dt) errors.push({ check: "dep_unknown", id: t.id, detail: `depends_on ${d} does not exist` });
    else if (PH(dt.phase) > PH(t.phase))
      errors.push({ check: "dep_phase_order", id: t.id, detail: `${t.phase} depends on ${d} in ${dt.phase} (a later phase)` });
  }
}
const color = new Map<string, number>(); // 0 unvisited, 1 visiting, 2 done
const cycles: string[][] = [];
const visit = (id: string, stack: string[]) => {
  color.set(id, 1);
  for (const d of taskById.get(id)?.depends_on ?? []) {
    if (!taskById.has(d)) continue;
    if (color.get(d) === 1) cycles.push([...stack.slice(stack.indexOf(d)), d]);
    else if (!color.get(d)) visit(d, [...stack, d]);
  }
  color.set(id, 2);
};
for (const id of taskById.keys()) if (!color.get(id)) visit(id, [id]);
for (const c of cycles) errors.push({ check: "dep_cycle", id: c[0], detail: c.join(" → ") });

// ---------- 5. level-2 SPEC section (### x.y) no task points to — warning ----------
const referenced = new Set<string>();
for (const t of tasks) for (const s of sectionRefs(t.spec_section)) {
  // pointing to "§5.12.1" is treated as covering both "5.12" and "5"; pointing to "§3" covers every "3.x"
  const parts = s.split(".");
  for (let i = 1; i <= parts.length; i++) referenced.add(parts.slice(0, i).join("."));
  for (const sec of specSections) if (sec.startsWith(s + ".")) referenced.add(sec);
}
// A SPEC section that mentions an in-scope FR but no task points to it (even via a parent/child section) = a missed spec part → blocking error.
// This is the layer that catches "dropped 1 task" when that FR still has another task (a check per FR does not see it).
// Intro sections, glossary, traceability table that mention an FR but need no task → declare in task-graph:
//   "spec_sections_no_task": [{ "section": "1.2", "reason": "reference table" }]
const ignoredSections = new Map<string, string>();
for (const o of graph.spec_sections_no_task ?? []) {
  const s = String(typeof o === "string" ? o : o?.section ?? "").replace(/^§\s*/, "");
  const reason = typeof o === "string" ? "" : o?.reason ?? "";
  if (!s) continue;
  if (!reason.trim()) errors.push({ check: "spec_section_ignore_no_reason", id: `§${s}`, detail: "declared skipping this SPEC section but gave no reason" });
  ignoredSections.set(s, reason);
}
// Fixed reference sections of the Step 1 SPEC template (and their subsections): mention an FR but aren't work to code
const REFERENCE_TITLE =
  /introduction|giới thiệu|purpose|mục đích|references|tham chiếu|glossary|thuật ngữ|design goals|tech decision|quyết định stack|trade-?off|open questions?|câu hỏi mở|risks?\b|rủi ro|traceability|truy vết|thứ tự làm|đã làm rõ|nhắc lại ý|bảng quyết định|decision table|clarif/i;
const ancestors = (s: string) => s.split(".").map((_, i, a) => a.slice(0, i + 1).join("."));
const isIgnored = (s: string) =>
  ancestors(s).some((a) => ignoredSections.has(a) || REFERENCE_TITLE.test(sectionTitle.get(a) ?? ""));
const specFrUncovered: string[] = [];
for (const [s, { line, frs }] of sectionFrs) {
  const live = [...frs].filter((f) => srsFr.has(f) && !outOfScope.has(f));
  if (live.length === 0 || referenced.has(s) || isIgnored(s)) continue;
  specFrUncovered.push(s);
  errors.push({
    check: "spec_section_fr_no_task",
    id: `§${s}`,
    detail: `SPEC line ${line}: this section specifies ${live.slice(0, 4).join(", ")}${live.length > 4 ? "…" : ""} but no task points to it`,
  });
}
const specUncovered = [...specSections].filter(
  (s) => s.split(".").length === 2 && !referenced.has(s) && !specFrUncovered.includes(s) && !isIgnored(s),
);
for (const s of specUncovered)
  warnings.push({ check: "spec_section_no_task", id: `§${s}`, detail: "no task points to this SPEC section (ignore if it's an intro/reference section)" });

// ---------- 6. file mentioned by SPEC (outside reference sections) that no task writes — WARNING ----------
// Noise: SPEC often mentions core files only to read, sample files, path aliases. Not blocking; a suspect list for the semantic Analyze step.
const allOutputs = tasks.flatMap(outputsOf).map(String);
const fileHit = (p: string) => allOutputs.some((o) => o.endsWith(p) || p.endsWith(o));
const seenFile = new Set<string>();
for (const [s, files] of sectionFiles) {
  if (isIgnored(s)) continue;
  for (const [f, line] of files) {
    if (seenFile.has(f) || fileHit(f)) continue;
    seenFile.add(f);
    warnings.push({ check: "spec_file_no_task", id: f, detail: `SPEC §${s} line ${line} mentions this file, no task has a matching output_file (ignore if read-only/reference)` });
  }
}

// ---------- 6b. unresolved SPEC question on a task (open_questions) → task not ready to dispatch ----------
const OQ_STATUS = new Set(["open", "decided"]);
const DATE_RE = /^\d{4}-\d{2}-\d{2}$/;
const openOf = new Map<string, string[]>(); // task -> codes of its open questions
let oqTotal = 0;
let oqOpen = 0;
for (const t of tasks) {
  if (!t.id || t.open_questions === undefined) continue;
  const list = Array.isArray(t.open_questions) ? t.open_questions : [t.open_questions];
  for (const q of list) {
    oqTotal++;
    const bad: string[] = [];
    if (!q || typeof q !== "object" || Array.isArray(q)) bad.push("not an object");
    else {
      if (typeof q.id !== "string" || !q.id.trim()) bad.push("missing id");
      if (typeof q.question !== "string" || !q.question.trim()) bad.push("missing question");
      if (typeof q.owner !== "string" || !q.owner.trim()) bad.push("missing owner");
      if (!OQ_STATUS.has(q.status)) bad.push(`status must be open|decided, got ${JSON.stringify(q.status ?? null)}`);
      if (q.status === "decided" && !(typeof q.decided_on === "string" && DATE_RE.test(q.decided_on)))
        bad.push("status decided but missing decided_on YYYY-MM-DD");
    }
    if (q?.status !== "decided" && !OQ_GROUPS.has(q?.group))
      bad.push(OQ_GROUP_ERROR);
    const id = typeof q === "string" ? q : q?.id;
    const qid = typeof id === "string" ? id.trim() || "?" : "?";
    if (bad.length) {
      // malformed is treated as an OPEN question — never let a task be dispatched because it was recorded wrong
      errors.push({ check: "open_question_invalid", id: t.id, detail: `${qid}: ${bad.join("; ")}` });
      oqOpen++;
      openOf.set(t.id, [...(openOf.get(t.id) ?? []), qid]);
    } else if (q.status === "open") {
      oqOpen++;
      openOf.set(t.id, [...(openOf.get(t.id) ?? []), qid]);
    }
  }
}
// propagate through depends_on: a task depending (directly or indirectly) on a task with an open question is also not ready
const notReady = new Map<string, string>();
for (const [id, qs] of openOf) notReady.set(id, `open question ${qs.join(", ")}`);
let grew = true;
while (grew) {
  grew = false;
  for (const t of tasks) {
    if (!t.id || notReady.has(t.id)) continue;
    const dep = (t.depends_on ?? []).find((d: string) => notReady.has(d));
    if (dep) {
      notReady.set(t.id, `depends on ${dep}`);
      grew = true;
    }
  }
}
if (requireReady)
  for (const [id, why] of notReady) errors.push({ check: "task_not_ready", id, detail: why });

// ---------- 7. layer-2 gate (agent) — only when --require-semantic ----------
const semPath = resolve(arg("semantic") ?? join(docs, ".taskgraph", "analyze-semantic.json"));
let semantic: any = null;
if (GATE) {
  // spec gate: the reviewed version must be the current one, and every file read here must be in the passed round
  const py = python();
  if (!py) {
    console.error(`cannot check the spec gate: ${NO_PYTHON}`);
    process.exit(2);
  }
  const sr = spawnSync(py[0], [...py.slice(1), join(dirname(fileURLToPath(import.meta.url)), "spec-review.py"), "check", docs], { encoding: "utf8", env: pythonEnv() });
  if (sr.status !== 0)
    errors.push({ check: "spec_not_reviewed", id: docs, detail: `spec-review.py check exit ${sr.status}: ${(sr.stderr || sr.error || "").toString().trim().slice(0, 300)}` });
  const rounds = ledger?.series?.at?.(-1)?.rounds;
  const passed = Array.isArray(rounds) && rounds.at(-1)?.state === "pass" ? rounds.at(-1).files : null;
  for (const f of Object.values(filesRead).flat()) {
    const rel = relative(docs, f).split("\\").join("/");
    const sha = createHash("sha256").update(lf(readFileSync(f))).digest("hex");
    if (!Array.isArray(passed) || !passed.some((e: any) => e?.path === rel && e?.sha256 === sha))
      errors.push({ check: "spec_file_not_reviewed", id: rel, detail: "this file is read by the analyzer but is not in the passed review round with this content" });
  }
  if (!existsSync(semPath)) {
    errors.push({ check: "semantic_missing", id: semPath, detail: "layer-2 Analyze (agent reading comprehension) has not run — machine counting can't catch one dropped task" });
  } else {
    let parsed: unknown = undefined;
    let ok = true;
    try {
      parsed = JSON.parse(readFileSync(semPath, "utf8"));
    } catch {
      ok = false;
      errors.push({ check: "semantic_unreadable", id: semPath, detail: "layer-2 file failed to parse" });
    }
    // Only accept a real object (null, false, 0, "", an array = invalid → blocking, never silently waved through)
    if (ok && (parsed === null || typeof parsed !== "object" || Array.isArray(parsed))) {
      errors.push({ check: "semantic_invalid", id: semPath, detail: `layer-2 file must be a JSON object, got ${parsed === null ? "null" : Array.isArray(parsed) ? "array" : typeof parsed}` });
    } else if (ok) semantic = parsed;
    if (semantic) {
      if (semantic.inputs_hash !== inputsHash)
        errors.push({ check: "semantic_stale", id: semPath, detail: "SRS/SPEC/task-graph changed since the agent last read them → rerun layer 2 (at least the affected part) then stamp a fresh --print-hash" });
      if (!Array.isArray(semantic.blocking))
        errors.push({ check: "semantic_no_blocking_field", id: semPath, detail: "missing `blocking` array (empty = all handled)" });
      else for (const b of semantic.blocking)
        errors.push({ check: "semantic_blocking", id: String(b.id ?? b.section ?? "?"), detail: String(b.detail ?? b.deliverable ?? JSON.stringify(b)).slice(0, 200) });
    }
  }
}

// ---------- result ----------
const inScope = [...srsFr.keys()].filter((f) => !outOfScope.has(f));
const coveredInScope = inScope.filter((f) => (frToTasks.get(f) ?? []).length > 0);
const byCheck = (list: Issue[]) =>
  list.reduce<Record<string, number>>((a, i) => ((a[i.check] = (a[i.check] ?? 0) + 1), a), {});

const result = {
  generated_at: new Date().toISOString(),
  inputs: { graph: graphPath, srs: srsPath, spec: specPath, files: filesRead },
  inputs_hash: inputsHash,
  semantic: GATE ? { path: semPath, checked: true } : { checked: false },
  counts: {
    tasks: tasks.length,
    srs_frs: srsFr.size,
    out_of_scope: outOfScope.size,
    in_scope_frs: inScope.length,
    in_scope_covered: coveredInScope.length,
    spec_sections: specSections.size,
    open_questions: oqTotal,
    open_questions_open: oqOpen,
    not_ready_tasks: notReady.size,
    errors: errors.length,
    warnings: warnings.length,
  },
  errors_by_check: byCheck(errors),
  warnings_by_check: byCheck(warnings),
  not_ready: [...notReady].map(([task, reason]) => ({ task, reason })),
  errors,
  warnings,
};

const outPath = resolve(arg("out") ?? join(docs, ".taskgraph", "analyze.json"));
mkdirSync(dirname(outPath), { recursive: true });
writeFileSync(outPath, JSON.stringify(result, null, 2));

const pct = inScope.length ? Math.round((coveredInScope.length / inScope.length) * 100) : 100;
console.log(`Analyze: ${tasks.length} tasks · in-scope FR with a task ${coveredInScope.length}/${inScope.length} (${pct}%) · out of scope ${outOfScope.size}`);
if (oqTotal) console.log(`SPEC questions on tasks: ${oqTotal} (still open ${oqOpen}) · tasks not ready to dispatch: ${notReady.size}`);
console.log(`Blocking errors: ${errors.length} ${JSON.stringify(byCheck(errors))}`);
console.log(`Warnings: ${warnings.length} ${JSON.stringify(byCheck(warnings))}`);
for (const e of errors.slice(0, 15)) console.log(`  ✗ [${e.check}] ${e.id}: ${e.detail}`);
if (errors.length > 15) console.log(`  … ${errors.length - 15} more errors, see ${outPath}`);
console.log(`Result: ${outPath}`);
process.exit(errors.length ? 1 : 0);
