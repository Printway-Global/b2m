# Step 1 — Brief to PRD → SRS → SPEC, then the spec gate

Entered through `SKILL.md` (`/b2m spec`). Reads `README.md` (the brief) and produces `PRD.md`, `SRS.md`, `SPEC.md` in the
same folder. Each step spawns its own subagent (strong model, e.g. the yml `planner`) that reads the documents above it plus the real
codebase, writes the document below, and ends — a separate subagent per step gives each step a fresh context that is not diluted.
The orchestrator never writes PRD, SRS or SPEC itself; right after each writer subagent returns it records that subagent's id with
`spec-review.py measure` (the machine sees three different declared ids; that they are three real subagents stays a written rule).
Each document has a quality gate. Then the **spec gate**
(`references/spec-gate.md`, rule C1): only a SPEC that passes it moves to step 2.

## When to use and output
The full path produces `PRD.md`, `SRS.md`, `SPEC.md` and records the gate status in `README.md`. If the brief declares `Mode: small`,
follow the section Small work below.
Existing documents: rule A1 in `SKILL.md` — never regenerate; read and patch in place.

## Small work (`Mode: small`)

Needs at least two vendors in `models.vendors`. Only one vendor → declare `Mode: full` and take the full path.

1. Put the brief, with its mode already declared, into `BRIEF.md` in the module folder. Read the brief and survey the code as in step 1.1.
   The model `models.planner` writes one short `SPEC.md` directly in the folder.
   The SPEC has numbered sections: goal, rules, a table of numeric examples (input, expected result) and verifiable acceptance criteria.
   Give each criterion an ID `FR-XX-NNN`, which links tasks and tests in steps 2–4. Analyze requires at least one ID matching `--id-re`, and every
   task must reference an ID. Skip writing PRD/SRS, and skip the minimum size of the SPEC.
2. Keep S2 and S4 for money questions: every formula has an example worked out to a number, and choices not yet decided (rounding, negatives, caps
   where relevant) are settled with the project owner before code is dispatched. Batch the group B questions into one message, settle group A yourself and record `TD-xx`.
   Stop at the gate while a question is open, per C1.
3. Record the writer with `bun scripts/run.ts spec-review.py measure <folder> SPEC --writer <alias>`, then use `begin` and `close` as in step
   1.6. The ID may carry a suffix after one of the characters `-`, `.`, `_`, `:` (for example `opus-vat`). The simulated coder is a different model from the writer,
   reads the SPEC and must return `NONE`. Invite only the first alias in `models.docs_council` whose vendor differs from the SPEC writer recorded in the gate ledger.
   Use the `BLOCKERS` minutes of step 1.6 and supply exactly one `--verdict` / `--minutes` pair.
4. At most one review round and one fix round. If a fix is needed, the simulated coder reads the final version and the same reviewer confirms the changes in
   the second round, against the reported blockers and regressions from the fix. Still blocked → switch to `Mode: full` and take the full path. When switching modes
   after the gate ledger was opened, use `begin --new-series "<reason>"` once the required documents have been added. A version that passed and needs an edit
   also opens a new series and is checked again before code is dispatched.
5. `bun scripts/run.ts spec-review.py check <folder>` must pass on the exact versions of `BRIEF.md` and `SPEC.md`. Then run step 2,
   code, PR review and verify through the current gates.

## Step 1.0 — Prepare folder and README from the brief
1. Folder = `<docs.specs>/<slug>/` (a module sub-folder). Never write module PRD/SRS/SPEC over system-level documents; if given the
   docs root itself as the folder, stop and ask.
2. Brief as a file path → copy into `README.md`; inline text → write it; folder already has `README.md` and no new brief → use it.
3. README validation — needs ≥ 5 of 7: (1) problem statement, (2) target users (concrete roles), (3) scope incl. what NOT to do,
   (4) ≥ 3 core features, (5) success criteria, (6) constraints, (7) context in the existing system.
   Missing > 2 → stop, list them, ask the owner. Missing 1–2 → warn, ask whether to add or let the agent infer.
   Very rough note → run step 0 first.

## Step 1.1 — Codebase scan (before any subagent)
Pick the stack profile (`references/stacks.md`); a profile's SPEC-section mapping goes verbatim into the context. Read architecture
and system-level docs if present; list main directories; detect the stack from manifests/lockfiles; grep 3–5 representative files
(route, service, component); grep for similar existing features. Store as `CODEBASE_CONTEXT`, injected into every subagent prompt:
```
Stack profile: <name per references/stacks.md>
Tech stack: <framework, database, language>
Naming convention: <casing, file naming pattern>
Directory structure: <relevant dirs>
Existing related features: <list>
Key patterns: <auth, error handling, API style>
```

## Step 1.2 — PRD (subagent: Principal Product Manager)
```
You are a Principal Product Manager. Read the README and write a high-quality PRD.
Input: {FOLDER}/README.md · Output: write {FOLDER}/PRD.md · Codebase context (read first): {CODEBASE_CONTEXT}
Sections: 1 Overview (problem, goals, scope, users) · 2 Business goals + success metrics · 3 Personas & use cases ·
4 User stories per sub-module (Epic → Story → AC) · 5 Functional requirements (high level) · 6 Non-functional requirements ·
7 Business rules · 8 Constraints & assumptions · 9 Out of scope · 10 Success metrics & KPIs · 11 Release plan (phases) · 12 Open questions
Quality: write in {OUTPUT_LANGUAGE} (technical terms in English); stories "As a [role], I want [action] so that [benefit]" with
concrete AC; WHAT + WHY, not HOW; no emoji, no bold; header with version 0.1 + today's date; never invent a feature the README does
not mention — put it in Open questions; reference existing features to avoid duplicates.
Self-review: every story has measurable AC; no contradictions; out of scope is clear. Fix, then write the final file.
Start writing immediately with the Write tool. Return: "PRD.md written, X sections, Y user stories, Z KB".
```
**Quality gate 1:** file exists; PRD.md plus linked `PRD-*.md` chapters > 5,120 bytes, measured and recorded right after the subagent
returns: `bun scripts/run.ts spec-review.py measure <folder> PRD --writer <subagent id>` (`--existing` for a document that was already
there; `--path` for a PRD/SRS kept under `docs.prd_srs` of the yml; it reads only the PRD, with the same linked-chapter rule as the
analyzer; exit 1 = not passed); all 12 sections; ≥ 3 user stories with AC; ≤ 3
TODO/TBD/placeholders; every feature traces to the README. Fail → respawn with the concrete errors; second fail → escalate.

**Review stop 1:** print a short summary (stories, epics, goals, out of scope, open questions, size) and "Review before SRS? [y/N]".
Default: continue (only when the run config says `Stop after each`, wait).

## Step 1.3 — SRS (fresh subagent: Senior Systems Analyst)
```
You are a Senior Systems Analyst writing an IEEE 830 SRS. Input: {FOLDER}/PRD.md (also README.md, architecture docs).
Codebase context: {CODEBASE_CONTEXT} · Output: write {FOLDER}/SRS.md
Structure: 1 Introduction (purpose, scope, glossary, references, overview) · 2 Overall description · 3 Specific requirements:
3.1 external interfaces · 3.2 functional requirements FR-XX-NNN per module, each with ID, title, description, input, processing,
output, MoSCoW priority, dependencies, acceptance criteria (Given-When-Then) · 3.3 NFR-* · 3.4 data requirements DR-* ·
3.5 business rules BR-* · 3.6 use-case flows UC-* · 4 Traceability matrix (PRD story → SRS FR)
Quality: {OUTPUT_LANGUAGE}; measurable, concrete Given-When-Then; no implementation detail (schema, API signatures); no emoji/bold;
version 0.1 + date; as many FRs as needed, no padding, no quota; every FR traces to ≥ 1 PRD story.
Self-review: full matrix; no orphan FR; no generic AC ("system works correctly"). Return: "SRS.md written, X FR, Y NFR, Z BR, W UC, coverage X/Y stories, N KB".
```
**Quality gate 2:** exists; SRS + linked chapters > 8,192 bytes (`spec-review.py measure <folder> SRS --writer <subagent id>`); 4 top-level sections; FR format with Given-When-Then; non-empty matrix;
every PRD story has ≥ 1 FR; no duplicate FR IDs. Fail → respawn listing uncovered stories.
**Review stop 2:** summary (FR by MoSCoW, NFR, UC, traceability %, gaps, size); default continue.

FRs without measurable Given-When-Then cannot be verified in step 4 — that is why gate 2 insists on concrete AC.

## Step 1.4 — SPEC (fresh subagent: Principal Software Engineer)
```
You are a Principal Software Engineer. Read README, PRD, SRS (in that order) and write a detailed technical SPEC.
Codebase context: {CODEBASE_CONTEXT}. Read the project's architecture docs and grep/read real code for current patterns first.
The SPEC must let two developers split tasks and code for 6–8 weeks; every SRS FR is covered.
Sections: 1 Introduction · 2 System architecture (context, components, deployment, tech decisions) · 3 Data model (fields, indexes,
constraints, data-level permissions) · 4 API design (auth, route catalog table Method | Path | Role | Request | Response | Notes,
webhooks, errors, rate limits) · 5 Business logic / services (signatures, side effects, error cases) · 6 Frontend design ·
7 Background jobs · 8 Integrations · 9 Security (RBAC, data-level permissions, audit, data protection) · 10 Non-functional
implementation · 11 Testing strategy · 12 Migration plan · 13 Open questions & risks — one table row per question:
`OQ-<MOD>-NN | closed one-line question | owner | B (category) | status open|decided | decided_on | blocked task/FR` ·
14 Traceability matrix (SRS FR → SPEC section/endpoint/service) · 15 Sequence diagrams for the 3–5 most complex flows ·
16 Decision table (MANDATORY, spec gate S1) — ONE table, no numbered sub-headings (the analyzer treats numbered headings as sections needing tasks):
   | Class | FR / SPEC section | Question | Answer / example | Status |
   All 10 classes of references/spec-gate.md S1, ≥ 1 row each. Class not applicable → "N/A — <reason>". Empty cell = not Ready.
   Unanswered → status is an open OQ id. Settled → "Settled <YYYY-MM-DD>: <option>".
   Under the table, every money formula has ≥ 1 numeric example with its answer (step 3 turns it into a golden test):
   Formula: <…> · Input: <…> · Answer: <number> · Rounding remainder goes to: <…>
Quality: {OUTPUT_LANGUAGE}; data model as YAML-like or tables (not language interfaces); API as tables; signatures only, no
implementation; no emoji/bold; version 0.1 + date; names consistent with the codebase; trade-offs list options + reason; a decision
needing human judgement goes to Open questions. Walk EVERY FR × 10 classes for the decision table and write ALL questions in one pass.
Open an OQ for unresolved group B decisions per S4 of references/spec-gate.md. Settle technical group A choices and record TD-xx.
Self-review: matrix covers every FR; decision table complete; money examples present; naming consistent; ≤ 5 TODO; diagrams valid.
Return: "SPEC.md written, X tables, Y endpoints, Z services, W open questions, D decision rows, M money examples, N KB".
```
**Quality gate 3:**
1. SPEC + linked `SPEC-*.md` chapters > 15,360 bytes (`spec-review.py measure <folder> SPEC --writer <subagent id>`; completeness on
   root + chapters; length per file, item 8).
2. 16 sections (root + linked chapters). 3. Traceability matrix exists. 4. Every SRS FR is in the matrix.
5. ≥ 1 table/collection. 6. ≥ 1 endpoint. 7. Sequence diagrams exist.
8. Length — rule A12 below.
9. Decision table: 10 classes, no empty cell, N/A has a reason (N/A without reason = empty).
10. Money: every formula has ≥ 1 numeric example with the answer; no money → class 2 "N/A — <reason>".
11. Open questions: section 13 has the table form; count `open` rows.
Fail → respawn with feedback.

**A12.** **Each PRD/SRS/SPEC/BRD file ≤ `docs.max_chars` characters** (characters, not bytes, counted like the council does:
`bun scripts/run.ts spec-review.py chars SPEC.md` — newlines kept, `\r\n` = 1,
invalid byte = 1). Longer → **split by chapter**: `SPEC-<chapter>.md` (e.g. `SPEC-data-model.md`, `SPEC-api.md`), each within the
limit; `SPEC.md` keeps only the index, scope, shared definitions, traceability matrix and **markdown links to each chapter**
(`[API](SPEC-api.md)` on a normal line — not in a code block, quote or HTML comment). `spec-review.py`, `analyze.ts` and `inventory.ts`
read ONLY linked chapters, with one shared rule (`scripts/chapter-links.ts`; a same-prefix file like `SPEC-CHANGELOG.md` is not a
chapter); a linked chapter missing on disk, a symlinked chapter, or a chapter file named in the root without a valid link stops them. Why: reviewers cannot be relied on to read past their prompt limit. Check the limit as part of quality gate 3.

## Step 1.5 — Restated intent (no question asked)
Follow `references/restate.md`: the agent writes the four parts into the SPEC's last section `## Restated intent`, picks the safe
option for vague points and continues. The agent may self-settle **technical** points only (naming, patterns, defaults with no
business effect) and records them as `TD-xx`. Unresolved group B decisions get an OQ in section 13 and the decision table, then
go through S4. Summary line: `Restated intent: agent settled <n> points`.

## Step 1.6 — Spec gate (mandatory before step 2)
Procedure for S1–S4 of `references/spec-gate.md`. No "press Enter to continue" here, including in unattended runs.
Every review round is opened and closed in the gate ledger `.gate/ledger.json`, which only `scripts/spec-review.py` writes:
- `bun scripts/run.ts spec-review.py begin <folder>` BEFORE items 1 and 2. It prints `REVIEW s<series>-r<round> <hash>`; that line is the
  FIRST line of the simulated-coder output and of every reviewer's minutes (minutes of another version are refused).
- `bun scripts/run.ts spec-review.py close <folder> --coder none|guess --coder-output <file> --verdict <alias>=pass|fail …
  --minutes <alias>=<file> …` after both — one `--verdict` and one `--minutes` per alias of `models.docs_council`, no more, no less.
  `close` checks for document changes before validating the minutes. A change between `begin` and `close` makes the round void
  and it still counts. Each reviewer's minutes must contain exactly one `BLOCKERS` JSON array (`[]` for `pass`). `close` refuses
  an invalid or missing block and leaves the round open. Pass requires coder `none` and every effective vote `pass`. A valid
  array with no valid blocker reduces a `fail` vote to `pass` with suggestions per §6 of `references/spec-gate.md`.
1. **Simulated coder (S3).** A model **different from the SPEC writer** (default: the yml `writer`), read-only:
   ```
   You are about to code this module from {FOLDER}/SPEC.md (+ linked chapters) and SRS.md only. READ ONLY, do not edit files.
   List every place where you would have to GUESS to write code: missing numbers, missing error branches, two passages that disagree,
   unclear states/permissions, legacy data, money (rounding, negatives, caps), touchpoints with other modules. One line each:
   SPEC section · closed question · class (1–10 of the decision table) · why two readings produce different code.
   Exclude wording-only differences per spec-gate.md §6. If there is nothing to guess, return exactly "NONE".
   ```
   Any guess left → not Ready: use README/PRD/SRS/`docs.decisions` to patch the SPEC. Settle technical choices as `TD-xx` and
   open an OQ for unresolved group B decisions under S4.
2. **Document council with gate 7 "questions complete" (S3).** Reviewers per `models.docs_council` (two vendors, both must pass; one vendor installed → its single default reviewer, and the owner reads the SPEC too).
   Gate 7 sits next to the six safety gates; attach the simulated-coder output. If the council tool has no built-in gate 7, put this
   block in the task text:
   ```
   GATE 7 — SPEC answers every question (blocking): decision table has all 10 classes, no empty cell, N/A with reason; every money
   formula has a numeric example with its answer; no open OQ; no place the simulated coder must guess. Walk every FR × 10 classes
   and list ALL gaps in this round.
   ```
   Include this format in every reviewer brief and use the filled example in §6 of `references/spec-gate.md`:
   ````markdown
   REVIEW s<series>-r<round> <hash>
   ```json BLOCKERS
   []
   ```
   ````
   For each blocker, put an object with `quote`, `group` and `example` in the array. Describe wording differences that leave money,
   permissions and data unchanged in the suggestions. Carry those forward to the next document revision already needed.
   **Max 3 rounds** (the ledger refuses a 4th `begin`). Resolve remaining technical questions as `TD-xx` and batch unresolved
   group B questions (next item). After the owner answers and the SPEC is patched, open a new series of at most 3 rounds:
   `spec-review.py begin <folder> --new-series "<reason, e.g. owner answered OQ-…>"` — only then, or to edit a version that passed
   (written rule; the reason is recorded, the machine cannot tell whether the owner really answered).
   Long documents: each file within A12; a SPEC bundle above ~200,000 characters is reviewed **part by part** (one chapter per pass,
   with the root `SPEC.md`) so every reviewer reads all of it; re-review only the chapter that failed.
   Any edit after review = a new version, reviewed again. A document that passed the council is never edited afterwards, not even
   a status line — council status is recorded in `README.md`. This covers PRD, SRS and SPEC and every edit, even wording: after any
   edit, re-run the simulated coder (item 1) AND the council on the final version before step 2 — a new `begin` … `close` round.
   `bun scripts/run.ts spec-review.py check <folder>` (read-only) exits 0 only when the last round passed and every file on disk equals the version
   that round reviewed; it prints the root path of each document. Never edit `.gate/` by hand (it is in git; a hand edit shows in
   the diff): a ledger that is not the script's exact format is refused, and so is a folder still holding `.gate/review.json`,
   `simulated-coder.txt` or `council-round-*.md` from the dropped `stamp` command (remove them, then run a new round).
3. **Ask once, before code (S4).** Batch only remaining group B questions of one SPEC in **one message**. Use the
   `OWNER-QUESTIONS.md` template in `references/spec-gate.md` S4 and run the pre-send check in step 0.
   The agent records group A choices as `TD-xx`.
   Questions owned by a business owner go straight to that person. Settled answers go into the decision table and section 13
   (`status: decided`) on the default branch the same day, as a small docs PR, so later jobs never ask again.
4. **Pass conditions (S2, machine-countable):** decision table 0 empty cells and 10 classes · every money formula has a numeric
   example · simulated coder returned "NONE" · council (with gate 7) passed, recorded in `README.md` · section 13 has 0 `open` · every file within A12 ·
   `scripts/spec-review.py check <folder>` exits 0 (the last round passed and the reviewed version is the current version).

**A SPEC with an open question does not go to step 2** — rule C1 and its single exception.

**Review stop 3** — summary, and no invitation to step 2 unless the gate passed:
```
SPEC.md written: architecture <one line> · <N> tables · <M> endpoints · <K> services
Open questions: <count> (open: <open>) · Decision table: <D> rows, <na> N/A, <e> empty · money examples <m>/<formulas>
Spec gate: simulated coder <n guesses> · council round <v>/3 <PASS|NOT YET> · <PASSED | NOT PASSED — <q> questions batched>
Traceability: <X>/<Y> SRS FRs (<pct>%) · Size: <KB>
```

## Step 1.7 — Summary and next step
Print a table (document · size · key metrics), the traceability chain (README → PRD → SRS → SPEC, % each), the spec gate result,
and only when PASSED: "Next: `/b2m spec` continues with step 2 (`steps/2-taskgraph.md`)".

## Running and resuming
- Three subagents run SEQUENTIALLY; each ends with a short return string. Quality gate fails once → retry with feedback; twice → escalate.
- A subagent that runs long → tell it to write the file now.
- Partial runs: regenerate SRS only (keep PRD + README) · regenerate SPEC only (keep the old SPEC's restated-intent section and
  give it to the new prompt) · restated intent only · regenerate from PRD on (delete PRD + SRS + SPEC). Partial runs still run the
  quality gate of the step that ran; a changed SPEC re-runs the spec gate. An old SPEC without section 16: add the decision table
  and run the spec gate; do not regenerate the SPEC.
- SRS and SPEC are the reference sources for step 4.
