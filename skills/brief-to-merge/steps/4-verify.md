# Step 4 — Verify gate (self-check against SRS/SPEC + the real app)

Entered through `SKILL.md` (`/b2m verify`). Compares implemented code with SPEC/SRS using a deterministic inventory
(machine counts), three adversarial hunters, a refuter that kills false positives, a scope-locked auto-fix loop, and real-app
self-verification; ends with ONE `VERIFY.md` in three tiers plus a `FEEDBACK.md` with ids.

**Position in the pipeline: a SELF-CHECK before independent review, never a replacement for it.** Step 4 passing is not "PR passed":
the PR still needs the full suite green on the exact commit and an independent reviewer (C5–C7). In unattended jobs step 4 is optional.

## Why this step
Why: after step 3 `task-status.json` says done but the module is usually not complete; without this step the owner is the first to
find gaps, and prose feedback makes the second review as expensive as the first. Three inversions:
1. **Machines count, models judge.** Coverage, stubs, tests, build are deterministic — a script computes them.
2. **Agents close the fix loop before the owner looks.**
3. **The owner reads only the red tier** — one file, three tiers by confidence, at most 5 closed questions.
Target: owner verification time scales with the number of decisions, not with module size.

Usable on hand-written code too. Templates: `references/verify-template.md`. Prompts: `references/agent-briefs-verify.md`.

## Invoke
`/b2m verify <folder> [flags]` — no folder → ask.

| Flag | Default | Meaning |
|---|---|---|
| `--report-only` | off | Report only, no auto-fix |
| `--max-rounds N` | 3 | Max hunt ↔ fix rounds (rounds 2+ scope-locked, Phase 4) |
| `--no-app` | off | Skip Phase 7 — only for PRs without UI/API (state why) |
| `--no-run` | off | Skip build/test runs (missing env/DB) |
| `--feedback` | — | Round ≥ 2: read `FEEDBACK.md`, fix per id, regenerate `VERIFY.md` with a delta section |
| `--base <ref>` | auto | Git base for the diff (auto from `.product-dev-team/task-status.json`) |

**A11.** **Step 4 writes `VERIFY.md` + `FEEDBACK.md` IN EVERY CASE** — even when it breaks midway or a gate is red. "It broke so there
is no report" is exactly when the owner needs the report most. A partial report says at the top that it is incomplete, at which phase it stopped, and why.

## Phase 0 — Preconditions and skeleton
1. SPEC and `task-graph.json` are required. The full path also needs the SRS (it may be shared, see Phase 1). Small work uses the criteria in the SPEC
   wherever a prompt cites the SRS. `.product-dev-team/task-status.json` is optional. Documents missing → step 1, graph missing → step 2.
2. Repo root: `git rev-parse --show-toplevel` from the docs folder.
3. Previous `VERIFY.md` exists → keep its finding ids to compute the delta.
4. Write the skeleton `VERIFY.md` ("INCOMPLETE — stopped at Phase 0") and `FEEDBACK.md` now (A11); every later phase overwrites them.
5. If the BRIEF declares `Mode: small`, measure the PR again as in step 3 against the PR's base, also after verify fixed code itself. Over 300 lines →
   record the measurement in the report and go back to the full path before continuing.

## Phase 1 — Deterministic inventory (no model)
```bash
bun scripts/inventory.ts --docs {FOLDER} [--no-run] [--base <ref>] [--srs <path>] [--id-re '<regex>']
```
If the gate ledger records an SRS, inventory reads that file. The graph's `source_docs.srs` and `--srs`, when present, must resolve to the same file,
otherwise it reports `source_docs_not_reviewed`. While the ledger records no SRS, inventory prefers `--srs` (which may point outside the repo),
then the graph's `source_docs.srs`, or `SRS.md` in the folder. An SRS file declared in the graph or the ledger must exist inside the repo.
Inventory reads `SPEC.md` in the module folder. For small work, inventory takes the FRs from that file.
Writes `{FOLDER}/.verify/inventory.json`: FR list, FR → task map, task status, whether output files really exist, changed files,
test files, REAL typecheck/build/test results, and `hard_gaps` (FR without task, FR without output file, task done without file, task
done without test, stub hits, failed runs). The stack profile is detected per `references/stacks.md`; profiles whose tests need a
dedicated test environment only run them when that environment's command is configured (otherwise `test=SKIPPED` and no FR rises
above the yellow tier). A system-level SRS with another id scheme → `--id-re 'UC-\d+'`.
**This is the base of the whole report; hunters never recount what it counted.** `fr_reachability` is a NECESSARY condition only (an
output file exists), not coverage — never report it to the owner as coverage. `fr_reachability.percent_with_output_file` < 50% →
warn and ask before spending agents: step 3 probably ran partially or against the wrong base.

## Phase 2 — Hunter panel (3 agents in parallel, adversarial)
| Agent | Lens | Model | Finds |
|---|---|---|---|
| Hunter A | `fr-coverage` | strong | SRS FRs without real executing code |
| Hunter B | `stub` | fast | empty / hard-coded / error-swallowing code, fake or skipped tests |
| Hunter C | `spec-drift` | strong | code that behaves DIFFERENTLY from the SPEC (the most dangerous) |
Posture: **missing until a `file:line` proves present**; a completed task is not evidence. Merge findings, dedupe by `(location, fr_refs)`.

## Phase 3 — Refute (kill false positives)
One fast agent per finding, in parallel, trying to PROVE it wrong. `REFUTED` needs a `file:line` or command output → dropped;
`NARROWED` → kept with corrected claim/severity; `CONFIRMED` → kept. Never skip: a noisy report makes the owner stop trusting it.

## Phase 3b — Real app
PRs with UI/API and no `--no-app`: run Phase 7 here; failing criteria become red "real app" findings in Phase 4's `GAP_LIST`.

## Phase 4 — Auto-fix loop (on by default; off with `--report-only`)
**Scope lock:** round 1 searches the full scope; **rounds 2+ only fix and re-check the gaps listed in round 1** (`GAP_LIST`) plus the
code just changed. New findings outside the 4 blocking groups → yellow "deferred", not fixed this run; new findings inside the
blocking groups → recorded (red if reproducible), fixed next round. Why: open-scope review rounds surface
new issues every time and do not converge.
```
GAP_LIST = CONFIRMED findings of round 1; round = 1
while round <= max_rounds:
    fixable = GAP_LIST items CONFIRMED, auto_fixable, root_cause == "code", not yet fixed
    empty → break
    spawn one fixer per finding in parallel (strong model for logic, fast model for tests/format)
    re-run Phase 1 — numbers update themselves; never trust a fixer's word
    round ≥ 2: hunters check only (a) are GAP_LIST items closed, (b) does the new diff break a blocking group
    new non-blocking-group findings → yellow deferred, NOT added to GAP_LIST
    all closed → break;  open count did not drop vs last round → break and go to Phase 5
    round++
```
Fixer returns `needs_decision` → never self-decide; it becomes an owner question in Phase 5.
Findings with `root_cause == "spec"` never go to a fixer (fixing code to a wrong SPEC makes it wrong for sure). Write them all to
`{FOLDER}/.verify/spec-gaps.json` (always written, `[]` when empty, so callers can tell "none" from "not run"):
with a `spec_source` → the loop-back below patches the SPEC (standalone run: yellow with "SPEC missed this from <spec_source>");
`spec_source == null` → Phase 5 owner question. Log every round in `.verify/rounds.json`.

## Phase 5 — Judge: at most 5 questions
One strong agent (Judge brief). Input: CONFIRMED findings not auto-fixable + `needs_decision` + spec gaps with no source.
Output: ≤ 5 **closed** questions, each with `file:line`, 2 options, a recommendation and "cost if wrong"; the rest drops to spot-check.
Legacy assumptions file `{FOLDER}/.clarify/assumptions.json` (from older runs): each assumption becomes a red question keeping its
`CL-xx` id ("coded on assumption X — correct?"), ranked **before** other findings because code already follows it; beyond 5 → yellow
"assumption not reviewed". The owner changing an assumption via `FEEDBACK.md` = a spec gap whose `spec_source` is the owner's answer.

## Phase 6 — Write VERIFY.md
Write `{FOLDER}/VERIFY.md` and `{FOLDER}/FEEDBACK.md` per `references/verify-template.md`. Print exactly 5 lines: coverage, auto-fix
rounds, gaps fixed, owner questions, path to `VERIFY.md`. Never dump the report to the terminal.

## Phase 7 — Self-verify in the real app ("hands and eyes")
A diff review cannot see "the screen does not open", "the button does nothing" or "the API returns 500 on real-shaped data". Running
the app can. It is also a prerequisite before widening auto-merge. Applies to every PR with UI or API; docs/test/pure-config PRs skip it with a reason.
1. **Feature map:** keep `docs/FEATURE_MAP.md` — per feature: route/URL, role to log in as, click path, main API endpoints, seed data.
   `scripts/app-gate.py` reads its table by the column headers `Screen path` and `Code folder` (or the Vietnamese `Đường dẫn màn hình` and `Thư mục code`).
   Agents navigate by the map, never guess URLs; a PR that adds or changes a screen/route updates the map in the same PR. A repo
   without a map → first a separate docs-only PR creating it, then Phase 7 for that repo.
2. **Every PR with UI/API:** start the app from the EXACT PR commit (dev/preview command of the stack profile) with seed/test data —
   **never real customer data, never production**. Walk every acceptance criterion (Given-When-Then in the SRS, "Acceptance criteria"
   of the brief) with Playwright (preferred, headless) or Chrome DevTools: log in with the right role, click, type, check the screen;
   for APIs call the real endpoint and check status + body. Evidence: a screenshot per key step, video/trace for multi-step flows,
   console + network errors, kept under `.verify/app/<PR>/` (heavy files are not committed if the repo forbids it). Attach a table to
   the PR: `criterion | PASS/FAIL | screenshot/video | note`. **No evidence = not checked; never mark PASS without it.**
   A failing criterion becomes a red "real app" finding with reproduction steps.
3. **After each sandbox deploy:** a browser smoke suite over the main flows of the feature map (one login per role). **Red → automatically
   revert that deploy to the previous one and report** (PR, failing step, screenshot). Sandbox only; production always stays behind a human.
4. **Repetition lives in a script, not in briefs:** `scripts/app-check/` (log in by role, open by map, capture, write the evidence
   table, publish to the PR — `scripts/app-check/README.md`). Repeated agent mistakes while verifying (wrong role, too-short waits,
   wrong clicks) → fix the script or add a machine check, not more words in the brief.
   **On Windows this script does not run** (it stops with exit 2): write "real app NOT checked: Windows" in `VERIFY.md` and on the PR.
5. **Solo:** Playwright on the code machine (`npx playwright install chromium` once), app on a local port, headless, AFTER the full
   suite finishes and while no other job writes or tests. No sandbox → skip item 3 and say "no post-deploy smoke".

**App-check merge gate limits (wave 1).** The gate catches missing runs. The code-writing machine produces the
evidence and the evidence branch can still be written directly, so forged reports can pass. The next wave runs
app-check on the test runner and signs reports. See [the app-check guide](../scripts/app-check/README.md).

**A10.** **Run gates on the MERGED result, not three times in three worktrees.** The state after merging is what matters. Run the
**real build** (the stack profile's command), not only a typecheck — many test runners do not typecheck, so a green test run can
hide a red build. Profiles with a dedicated test environment: static checks plus that environment's test command, NEVER against production.

## Three failures a green gate does NOT catch — the orchestrator reads the diff for them
1. **A test comparing a string with itself** — `expect(x).toBe('{{shopName}}')` where `x` is that very string. Always green whatever
   the code does.
2. **A test reading source code as text** — `expect(source).toContain('CONSTANT_NAME')`. Checks no behaviour; replace with a behaviour test.
3. **Docs and samples promising what the code does not return** — dead links in guides, a sample declaring an absolute URL while the
   code returns a relative path. No red test, but users follow it wrongly.

## Spec loop-back (after step 4, `Auto-fix` and `spec_loops` > 0)
Steps 1 → 4 run one way: step 4 fixes code that is wrong against the SPEC but cannot fix a wrong SPEC. This closes the loop at the design level.
Input (merged, deduped by SPEC section + FR): `.verify/spec-gaps.json` and unprocessed `.product-dev-team/spec-issues.jsonl`. Take only
items **patchable without the owner**: a `spec_source` exists (the answer is already in PRD/SRS/BRIEF; the SPEC copied it incompletely
or wrongly). Everything else stays red in `VERIFY.md` — the loop-back never makes design decisions.
For small work, patch exactly the affected part of the SPEC and open a new series per step 1 before running Analyze again.
```
loop = 1; prev = number of patchable items
while loop <= spec_loops and prev > 0:
  1. spec patcher (step-1 model): patch EXACTLY the affected SRS/SPEC sections (A1 — never regenerate); one line per patch in
     SPEC-CHANGELOG.md (round, section, before → after, source); the patched part re-runs the spec gate.
  2. task-graph patcher (step-2 model): add tasks for new SPEC parts (id suffix -R<loop>, depends_on, srs_refs); set "needs_rework"
     on completed tasks written against changed SPEC text; re-validate and re-run Analyze.
  3. step 3 with task_filter = new + needs_rework tasks, same config.
  4. step 4 again (Auto-fix), overwriting VERIFY.md / spec-gaps.json.
  5. now = new patchable count; now >= prev → STOP, escalate "loop-back does not converge" with the round history in VERIFY.md
     prev = now; loop++
```
Log rounds in `{FOLDER}/.product-e2e/loops.json` (round, items patched, tasks added/reworked, gaps left); commit to the same branch/PR
as step 3 (never a second PR). Rounds exhausted with items left → yellow "spec gap not closed after <N> rounds".
Auto-fix commits from step 4 also go to the same branch/PR as step 3.

## Feedback round (`--feedback`)
`FEEDBACK.md` is generated; the owner fills only the last column. Then:
1. Parse rows with a non-empty owner column. 2. One fixer per item in parallel; "OK" → closed, no agent.
3. The free-text "Owner adds" section → one strong agent turns it into new FB items with ids before fixers run.
4. Re-run Phases 1–3 to catch gaps caused by the fixes.
5. Regenerate `VERIFY.md` WITH the "Changes since the owner's last review" table at the top.
Hard rule: **every FB item gets its own answer with real run evidence** — never "fixed everything".

## Anti-noise rules
1. Hunters default to MISSING; only a `file:line` makes something PRESENT. 2. Every finding passes the refuter before the report.
3. Fixers paste REAL command output; "tests passed" without output is not accepted. 4. The judge asks ≤ 5 questions; anything the SPEC answers is not asked.
5. Numbers in `VERIFY.md` come from `inventory.json`, never from an agent's words. 6. Auto-fix rounds 2+ touch only listed gaps.
7. Step 4 passing ≠ PR passing (full suite on the exact commit + independent reviewer still required).
The owner's feedback round is not part of an end-to-end run: the owner fills `FEEDBACK.md`, then runs `/b2m verify <folder> --feedback`.
