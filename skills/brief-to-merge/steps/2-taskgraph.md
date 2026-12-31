# Step 2 — SPEC to task graph

Entered through `SKILL.md` (`/b2m spec`). Produces `task-graph.json` from SPEC + SRS (+ PRD), then runs the two-layer
Analyze. `analyze.ts --require-semantic` exiting 0 is the **only** gate into step 3 — for a new run, a resume, existing documents
(rule A1) or a dispatched job alike.

## Purpose and when to use
The task graph is not only for step 3: step 4 uses it as the FR → task → file map to count gaps by machine. A task without
`srs_refs`, or with a wrong `output_file`, makes step 4 report false gaps.

Run after the SPEC passes gate C1. The full path uses PRD + SRS + SPEC. Small work may write the task graph by hand, then runs the same gate.

With `Mode: small`, use the `FR-XX-NNN` criteria and numbered sections of the SPEC in place of the SRS in the steps below. `source_docs` needs only
`"spec": "SPEC.md"`, and `srs_refs` point at the IDs in the SPEC. Before a graph exists, `analyze.ts --docs <folder>` checks only the BRIEF/SPEC pair.
Dispatching code still needs the task graph and `--require-semantic`. For small work the `--print-hash` stamp also covers the BRIEF.

## 2.0 Preconditions
1. Folder exists; use the documents recorded in the gate ledger, according to the mode of step 1.
2. Full path: SPEC has a decision table (section 16) with no empty cell, section 13 has no `open` row, `README.md` records the
   council pass with gate 7, and `bun scripts/run.ts spec-review.py check {FOLDER}` exits 0 (the last review round passed and nothing
   changed since). Not passed → stop and point to `steps/1-spec.md` step 1.6 (unless the owner approved the C1 exception).
   `check` prints the root path of PRD, SRS and SPEC recorded in the gate ledger: {SPEC} and {SRS} below are exactly those paths,
   and `source_docs` in the graph names the same files (step 3 refuses a graph whose `source_docs` points at another file).
   Small work uses the pass conditions in the section Small work of step 1. `check` prints the paths of the reviewed BRIEF and SPEC.
3. `task-graph.json` exists → ask: overwrite or merge? (Unattended: never overwrite — A1.)

## 2.1 Codebase scan
Stack profile from `references/stacks.md` (test command, file locations, naming). Read architecture docs; list main directories;
detect stack and test runner; grep 3–5 pattern files for file naming, export style, test location. Keep in memory, do not write a file.

## 2.2 Decompose (one subagent: Principal Technical Lead)
```
You are a Principal Technical Lead. Read SPEC + SRS and decompose into a task graph.
Input in order: {SPEC} (main source, + its linked chapters), {SRS} (FR IDs), {FOLDER}/PRD.md if present (business context).
Codebase context: {CODEBASE_CONTEXT}. Output: write {FOLDER}/task-graph.json

1. GRANULARITY: 1 task = 1 output file or the smallest independently testable unit. Split tasks expected > 200 LOC; merge tasks
   < 20 LOC into a related one. Target 30–150 LOC, 1–4 hours. HARD CAP: a task, and any group of tasks shipped as one PR, stays
   within the PR cap (SKILL.md rule C3) — split before dispatch.
2. DEPENDENCIES: schema before logic, service before controller, API before UI, shared utils/types before consumers; no cycles;
   keep chains shallow (< 5 levels).
3. PHASES: P0 prep (migration, schema, shared types, middleware, config) · P1 MVP (core CRUD, main flows, essential UI) ·
   P2 complete (secondary flows, edge cases, advanced UI) · P3 polish (optimisation, analytics, admin tools).
4. TYPES: migration · backend · frontend · test · ops. ID prefix MG/BE/FE/TE/OP + phase + number, e.g. BE-P1-015.
5. TRACEABILITY: every task has spec_section ("SPEC §5.4, §9.2" — numbers match real SPEC headings) and srs_refs. Every SRS FR
   appears in ≥ 1 task, or is declared in out_of_scope with a reason ("stage 2", "SPEC §13.1 OQ-04 pending"). A shared SRS covering
   OTHER modules: declare their FRs out_of_scope with reason "other module: <name> (shared SRS)" right away, not as a flood of
   fr_no_task later. Every SPEC section that specifies work (mentions an FR) is pointed to by ≥ 1 task.
5b. OPEN QUESTIONS: a SPEC that passed the gate → every task has "open_questions": []. A question exists only under the C1 exception
   or when it appears after the gate (Analyze finds an unsourced conflict, a coding job reports Blocked). Write each open group B
   question on EVERY affected task as {"id": "OQ-<MOD>-NN", "question": "<one closed sentence>", "owner": "<role>",
   "group": "B (money)", "status": "open", "decided_on": null}. Use the same id as SPEC section 13 / decision table and copy the
   Group value from OWNER-QUESTIONS.md (S4). Settle group A as TD-xx. Settled → "status": "decided", "decided_on": "YYYY-MM-DD".
   The SPEC says "Settled <date>: <option>" on the default branch. A task with an open question, or depending on one, is NOT READY.
6. PATTERN FILES: pattern_files = existing files with the same pattern; none found → [] plus a note.
7. OUTPUT FILE: output_file = expected path per naming convention; an existing file → say "modify" in the description.
   edit_files = EVERY file the task may create, modify or delete, output_file and tests included: exact paths from the repository
   root, no globs. Files only read go in pattern_files. A file missing from this list is outside the task.
   Stack-specific limits (e.g. never write inside vendored framework code) come from references/stacks.md.
Format:
{ "version": "1.0", "module": "<name>", "generated_at": "<ISO>",
  "source_docs": { "spec": "SPEC.md", "srs": "SRS.md", "prd": "PRD.md" },
  "conventions": { "test_runner": "<ONE token: pnpm|bun|yarn|npm|bench…>", "test_pattern": "<glob>", "naming": "<casing>",
                   "framework": "<name>", "stack_profile": "<profile>" },
  "out_of_scope": [ { "fr": "FR-XX-009", "reason": "stage 2 (SPEC §1.1)" } ],
  "spec_sections_no_task": [ { "section": "8.3", "reason": "placeholder for a later stage, no code" } ],
  "phases": { "P0": { "name": "Prep", "description": "…" }, "P1": {…}, "P2": {…}, "P3": {…} },
  "tasks": [ { "id": "BE-P1-015", "name": "<short, English>", "description": "<detailed, {OUTPUT_LANGUAGE}>",
      "type": "backend", "phase": "P1", "depends_on": ["MG-P0-001"], "spec_section": "SPEC §5.4", "srs_refs": ["FR-XX-001"],
      "pattern_files": ["path/to/example.ts"], "output_file": "path/to/new-file.ts",
      "edit_files": ["path/to/new-file.ts", "path/to/new-file.test.ts", "path/to/existing.ts"], "action": "create|modify|delete",
      "estimate_hours": 2, "risk": "low|medium|high", "high_risk": false,
      "open_questions": [], "notes": "" } ] }
Mark high_risk true for tasks touching money or permission paths (the PR description carries the flag).
After writing: verify FR coverage (or out_of_scope), no cycles (DFS), P0 never depends on P1+, then count tasks per phase/type and hours.
Return: "<N> tasks (<P0>+<P1>+<P2>+<P3>), <types>, <hours>h, <coverage>% FR coverage". No emoji, no bold.
```
`source_docs` paths are relative to the folder (or the repo); never point outside the repo.

## 2.3 Validation (orchestrator)
1. JSON parses; > 0 tasks. 2. Topological sort succeeds. 3. P0 depends on no P1+. 4. Every SRS FR in some `srs_refs` (or out_of_scope).
5. `pattern_files` exist (missing → warn, not block: an earlier task may create it). 6. Stack-specific forbidden output paths → respawn (blocking).
7. Task and PR-group size within the cap — over → split. 8. `open_questions` well-formed. The analyzer reports
`open_question_invalid` for open entries lacking a valid S4 `group`, including legacy strings. Decided entries can omit `group`
to preserve compatibility with recorded decisions. 9. `edit_files` well-formed (`edit_files_invalid`). Graphs written before this field
keep working; add it to a task before its code starts, not to every old task.
Fail → respawn with the concrete error (cycle, missing FRs).

## 2.4 Analyze — SRS ↔ SPEC ↔ task graph (mandatory before step 3)
Catch gaps while fixing them is cheap (editing JSON). Two layers; run both.

**Layer 1 — machine count** (seconds, no tokens):
```bash
bun scripts/analyze.ts --docs {FOLDER} [--srs <path>] [--spec <path>]     # or: node scripts/analyze.ts …
```
Writes `{FOLDER}/.taskgraph/analyze.json`; exit 1 on blocking errors: in-scope FR with no task (`fr_no_task`), task pointing at an
FR not in the SRS or at no FR, `spec_section` pointing at a missing §, SPEC mentioning an FR absent from the SRS, a SPEC section with an
FR but no task, cycles / unknown ids / reversed phases, out_of_scope without a reason. Warnings (not blocking; suspects for layer 2):
SPEC sections no task points to, files the SPEC names that no `output_file` matches. Reference sections (introduction, glossary,
tech decisions, open questions, risks, traceability, restated intent, decision table) are skipped automatically.

**Layer 2 — agent reading** (one read-only subagent, step-2 model). Needed because layer 1 cannot see "one deliverable dropped" while
the FR and the SPEC section are still covered by other tasks. A dropped task is usually
invisible to layer 1 and found by layer 2.
```
You are a Principal Technical Lead, READ ONLY. Folder {FOLDER}: SPEC.md, SRS.md, task-graph.json, .taskgraph/analyze.json
(warnings are SUSPECTS, mostly noise — confirm or reject each).
1. Walk the SPEC section by section from §2 (skip introduction, glossary, open questions, risks, traceability). Per section list the
   concrete deliverables: table/collection, field, endpoint/method, service function, screen/form, job/scheduler, patch/migration,
   fixture, seed, mandatory test suite, named file to create.
2. For each deliverable find the task doing it (output_file, description, name, spec_section). None → GAP.
3. For each task: does it do something SPEC/SRS does not ask for → EXTRA TASK.
4. SPEC and SRS disagree in behavior (numbers, roles, states, limits) → CONFLICT, quoting both lines.
Return JSON: {"gaps":[{id,section,line,deliverable,nearest_tasks,confidence}], "extra_tasks":[...],
"conflicts":[{id,spec_line,srs_line,detail,spec_source}], "warnings_verdict":[{id,real,reason}]}. Report only with evidence.
```
Write the result to its **own file** `{FOLDER}/.taskgraph/analyze-semantic.json` (layer 1 overwrites `analyze.json` on every run) with two extra fields:
- `inputs_hash` from `analyze.ts --docs {FOLDER} --print-hash`, taken **right before the agent reads** — stamps the exact SRS/SPEC/graph it read.
- `blocking`: items not yet handled (high/medium-confidence gaps without a task, conflicts not patched). Empty = done.

**Handling** (orchestrator, max 2 rounds):
- High-confidence GAP or layer-1 error → edit `task-graph.json`: add tasks (format above, with `depends_on`, `srs_refs`, `spec_section`),
  fix wrong refs, declare out_of_scope where the SPEC already places the FR in a later stage.
- EXTRA TASK → remove it, or record in `notes` why it stays (e.g. infrastructure serving several FRs).
- Wording differences that leave money, permissions and data unchanged follow the suggestions rule in `references/spec-gate.md` §6.
- CONFLICT with a `spec_source` (SRS/PRD/BRIEF is clear, the SPEC copied it wrong) → patch exactly that SPEC section, log it in
  `SPEC-CHANGELOG.md`, and re-run the spec gate for the patched part. If the source leaves a decision open, record a group A
  choice as `TD-xx` or open a group B question on the affected tasks and in SPEC section 13 per S4.
- After edits the old stamp is stale → re-run layer 2 on the affected part (give it the previous semantic file + the list of edits),
  stamp a new `--print-hash`, update `blocking`.
- Many `fr_no_task` with another module's prefix (shared SRS) → declare out_of_scope "other module: <name>" in one pass; no fake tasks.
- **Always write `analyze-semantic.json`**, even when layer 2 finds nothing (`"blocking": []`) — a missing file blocks the step-3 gate
  (`semantic_missing`). Then run the gate command and see exit 0 before reporting done.
- Still blocking after 2 rounds → stop, report the list to the owner; never run step 3 on a graph with holes.

**Gate into step 3** (checks both layers against the current documents):
```bash
bun scripts/analyze.ts --docs {FOLDER} --require-semantic
```
Exit 1 with `semantic_missing` / `semantic_stale` / `semantic_blocking` = Analyze not finished, not "almost passed".
Any later manual edit of task graph, SRS or SPEC makes the stamp stale; the gate blocks until layer 2 re-runs on the affected part.

**Open questions in the result:** `analyze.json` lists `not_ready` (tasks with an open question + their dependents). Single-task
dispatch → the dispatcher skips them (C2). Running a whole module in one go → add `--require-ready`, or pass a `task_filter` of Ready tasks only.
Dispatcher compatibility: a dispatcher that only understands the legacy string form of `open_questions` would ignore the object form
and could dispatch a not-ready task. Before writing the object form into a graph that a dispatcher reads automatically, confirm the
dispatcher reads it; until then keep those task ids out of automatic dispatch by the dispatcher's own exclusion list.

## 2.5 Summary
```
task-graph.json written — module <name>
Tasks <total> (P0=<n>, P1=<n>, P2=<n>, P3=<n>) · types migration=<n> backend=<n> frontend=<n> test=<n> ops=<n>
Estimate <hours> h · FR coverage <covered>/<total> (<pct>%) · dependency depth <d> · high-risk tasks <h>
Analyze: <e> blocking left, <g> gaps added as tasks, <c> conflicts (<cs> patched in SPEC, <ca> open questions/agent decisions), <o> FRs out of scope
Open questions: <q> on tasks, <nr> tasks not ready (analyze.json not_ready)
Ready: /b2m code <folder>
```
Notes: estimates are a rough guide, not a commitment. The graph may be edited by hand before step 3 (then re-run Analyze).
A module over ~300 tasks → suggest splitting it into smaller modules.
