# Operate — order of one module, dispatch, maintenance

Entered through `SKILL.md`. Holds the order of the steps, the end-to-end run, the 10-stage job pipeline, and what to do when asked
"is module X ready to code?" or when jobs keep ending Blocked. Machine names, scripts and capacities come from
`.brief-to-merge.yml` (`machines.*`, `models.*`, `test.*`), never from this file.

## Order of one module
```
0  steps/0-brief.md        note → BRIEF.md (real code survey, group A/B questions for the owner)
1  steps/1-spec.md         PRD → SRS → SPEC (+ decision table with 10 classes, numeric money examples)
   == SPEC GATE ==         simulated coder → document council with gate 7 (≤ 3 rounds) → one batched owner message
                           → "Settled <date>" on the default branch. SPEC with an open question → STOP here
2  steps/2-taskgraph.md    task-graph.json (structured open_questions, out_of_scope for other modules' FRs)
                           gate: analyze.ts --require-semantic exits 0
3  dispatch                single tasks / multi-task jobs / automatic dispatch; Ready tasks only (not_ready excluded)
4  steps/3-code.md         code machine writes → size check → full suite green on the exact commit (test machines)
                           → independent review (≤ 4 rounds, rounds 2–3 scope-locked, root cause per review.root_cause_after_round)
5  steps/4-verify.md       (optional in jobs) self-check + real-app verification (Playwright by FEATURE_MAP)
6  merge                   grade A auto-merge when enabled / grade B human click (references/merge-classes.md)
7  maintenance             open PR conflicted / head changed / not passed → a fix-review job; 3 rounds without fewer blockers → owner
```
Steps 0–2 run on the docs session/machine, never on code machines (a dispatcher refuses docs-only jobs).
Steps 3–4 run on code machines; the full suite only on test machines (`machines.list` with `role: test`, or Solo sequencing).

## End-to-end run (`spec` → `code` → `verify` in one go)
A thin orchestration over the steps; all logic stays in the step files.
1. Input: a BRIEF (inline text or a file) + a target folder. Missing folder → ask once; use `BRIEF.md` or the existing `README.md`
   brief when present. Small work follows `Mode: small` of step 1.
2. Run config: asked once (`SKILL.md` "Configuration"); unattended → yml + defaults.
3. A note missing more than two items → run the whole of step 0. A brief that is already complete → keep its content, and add the estimate and mode per step 0 if the work
   has no specification yet and the BRIEF declares no mode.
4. Steps run SEQUENTIALLY on the same folder; no parallelism between steps.
5. Step 3 receives: models from the yml, `auto-sequential`, phases from the run config, max retry 3 with `escalate`,
   parallelism from `machines.*`, `spec_feedback = defer` when document review is `Auto` (else `ask`).
6. Step 4 per the verify mode (`Auto-fix` → default flags with `--max-rounds 3`; `Report-only` → `--report-only`); `fr_reachability`
   < 50% → stop and tell the owner. Then the spec loop-back (`steps/4-verify.md`).
7. Ask the owner at most: once at the start (config) + once if the brief is too thin + one batched message at the spec gate.
   Step 4 never answers red questions on the owner's behalf.
8. Stop (escalate) only when: the brief misses > 2 checklist items · the spec gate has not passed (waiting for answers) · a step fails
   after its retry · Analyze still blocks after 2 rounds · step 3 escalates under its own rules · `fr_reachability` < 50% · the loop-back does not converge.
9. Resume: detect what exists (PRD/SRS/SPEC? restated-intent section? task graph? `--require-semantic` exits 0? `task-status.json`?
   `VERIFY.md`? `.product-e2e/loops.json`?) and continue from the first unfinished step; a loop-back in progress continues from its last logged round.
10. Choose the mode per step 0. If the documents already exist, go straight to the step that is needed.

Closing summary (print, then point to `VERIFY.md`; never dump it):
```
End-to-end done — <module>
Step 1: PRD <KB>, SRS <KB> (<N> FR), SPEC <KB> (<M> endpoints)
  Spec gate: decision table <D> rows (<na> N/A), money examples <m>/<f>, simulated coder <g> guesses, council <v>/3, questions asked <q> → <PASSED>
  Restated intent: agent settled <n> points; <m> owner decisions moved to VERIFY.md
Step 2: <total> tasks (P0..P3), <hours> h, <coverage>% FR · Analyze: <g> gaps added, <c> conflicts, <o> FRs out of scope, 0 blocking
Step 3: <done>/<target> tasks, build <pass/fail>, tests <pass/total>, spec issues <count>, PRs <urls>
Step 4: FRs with real code <X>/<Y> (<Z>%), build/test <PASS|FAIL>, <K> gaps fixed in <R> rounds, <D> refuted, owner questions <Q>
Spec loop-back: <L> rounds, <S> SPEC/SRS patches, <T> tasks added, <W> reworked, <G> spec gaps open (<reason>)
Folder: <folder>
```

## The 10-stage job pipeline
```
 1 Docs          SPEC + task graph on the docs session, reviewed by the document council, passed the spec gate
 2 Plan          tasks within the PR cap, no open questions, high-risk marked
 3 Dispatch      next Ready task into each free slot (per profile, below)
 4 Write code    runner: own worktree → agent writes + tests the touched package → push → draft PR
 5 Size check    over the cap → Blocked "needs split", no review
 6 Test          full suite on the exact SHA (Solo: same machine, sequential; else test machines); red → extracted error lines + tail to the agent (≤ 3 tries)
   + self-verify (UI/API PRs) real app, acceptance criteria, evidence on the PR (steps/4-verify.md Phase 7)
 7 Review        independent model; round 1 full scope, rounds 2–3 scope-locked
 8 Root cause    read-only diagnosis → a different model fixes → tests → re-review; still failing at the cap → stays draft
 9 Merge         security gate → base check → grade A auto-merge / grade B human click
10 Maintenance   open PR conflicted / head changed / not passed → fix-review job; 3 rounds no progress → escalate
```
Stage notes:
- **Dispatch by profile** (`references/machines.md`): *Solo* — you or a coordinator agent on the same machine takes the next Ready
  task in dependency order, exactly the declared number of parallel jobs (start with 1); a task list with `todo / doing / review / done`
  is enough. *Small team* — the code machine dispatches and codes; the test machine picks up test runs. *Fleet* — a central machine
  fills free slots up to the declared capacities. *All* — only Ready tasks · each within the cap · never a task (or base branch) someone
  is already on · a free slot takes first an open PR needing a fix-review round, then the next Ready task.
- **Tests:** green on the exact SHA before review; waiting past `machines`' timeout → no review. Test machine error → reassign ≤ 2 times.
- **Merge:** pass marker `head= base= round= job=` (+ `deferred=`) on the exact head; a legitimately advanced default branch still gets it (`references/merge-classes.md`).
- **Maintenance:** reviewer missing → cool down 60 minutes, then retry; "Blocked: waiting for owner" → never auto-redispatch.
  While a chain head waits, later slices are excluded from maintenance so no rounds are spent on PRs that will change.

## Keeping code machines busy (`dispatch.keep_busy: true` only)
Off by default: without `dispatch.keep_busy: true` nothing in this section applies. The numbers are `dispatch.*` in
`references/config-schema.md`.

**What the kit does today:** it states the rules and validates the numbers. It ships no watcher, no lock and no hook; the project's own
scheduler, or the dispatching session itself, measures and calls. Never report a machine as "watched" when nothing measures it.

Terms:
- **Work remains** = a Ready task nobody is on, or an open PR that needs a fix-review round. Tasks waiting for an owner's answer are not work.
- **Idle** = a machine with role `code` or `both` that runs 0 jobs while work remains that it may take. A machine that could not be
  read is "not checked", never idle and never busy.

Rules:
1. **The dispatching session never waits for a person.** No blocking question or popup in that session. A question for the owner goes out
   through the repo's notification channel with options, a recommendation and the tasks it holds; those tasks become not Ready, and the
   session goes on with the next Ready task. No answer is not approval: money, customers, permissions and irreversible actions stay
   Blocked until answered (C2, S4).
2. **One dispatching session per repo, named by a person.** The owner (or whoever runs the repo) names it; being open first, or seeing
   nobody dispatch, does not give a session the role. Every other session sends its requests to the named one. Not named, or cannot
   tell → do not dispatch, report it.
3. **An idle machine calls the repo's session first, not the owner.** Idle for `idle_call_minutes` → message the dispatching session; it is
   stuck or gone → a replacement may take the role only after the old one handed it over or is confirmed ended, and only one
   replacement is started, by whoever watches the machines; it is then the named session. Not confirmed → no second dispatcher. Still idle after
   `idle_owner_minutes` in total → tell the owner once per idle period, with what was tried and what blocks it.
4. **Report and refill before running out.** Fewer than `min_ready_tasks` Ready tasks → say so on the repo's channel once per drop below
   the threshold, and split approved work into more tasks (step 2) or unblock a
   waiting PR. Nothing left to split → say so on the channel; never invent work and never loosen a gate (C1, C2) to reach the number.
5. **One notification channel per repo.** Messages about a repo go only to that repo's channel. Channel missing or failing → keep the
   message in the local outbox and report that; never send it to another repo's channel or to a private chat instead.

## "Is module X ready to code?"
Check in order; stop at the first failure and say exactly what is missing:
1. SPEC on the default branch has the decision table (section 16) with 0 empty cells, and section 13 has no `open` row.
2. `README.md` records the council PASS with gate 7; `scripts/spec-review.py check <folder>` exits 0 (the last round in the gate
   ledger passed — simulated coder `none`, every reviewer `pass` — and no edit to PRD/SRS/SPEC since that round).
3. `task-graph.json` + `.taskgraph/analyze-semantic.json` exist on the base branch and `analyze.ts --docs <folder> --require-semantic` exits 0.
4. `not_ready` in `.taskgraph/analyze.json`: how many tasks wait on which question, and who answers it.
5. The dispatcher reads the `open_questions` object form (`steps/2-taskgraph.md` "Dispatcher compatibility") before automatic dispatch is enabled for the module.

## When jobs end Blocked / PRs do not converge
- Blocked on a spec question → never answer it inside one brief: route it through the spec gate (OQ in SPEC + tasks, one batched
  message); once settled write "Settled <date>" on the default branch.
- Same Blocked reason in ≥ 2 jobs → change the runner's shared instruction or add a machine gate (C11); changing pipeline files follows
  `references/review-invariants.md` (B).
- PR over the cap → split by layer before review (C3, C4). `pr.mode: slices`: the cap is per slice; a dispatcher keeps one job on the
  feature branch until `scripts/slices.py check` exits 0, and no slice of it is handed to a second job.
- 3 rounds without fewer blockers → stop, find the root (usually PR size or an open spec), propose to the owner.
