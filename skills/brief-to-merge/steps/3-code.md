# Step 3 — Code (orchestrator + specialists), review, hand-off

Entered through `SKILL.md` (`/b2m code`). An orchestrator drives specialist agents (backend, frontend, migration, test,
ops, QA, review) from PRD + SRS + SPEC + `task-graph.json` of one module up to a chain of draft PRs. The core rules C2–C9 of
`SKILL.md` win over anything here. This step is **not** acceptance: `task-status.json` "done" only means per-task QA passed;
run step 4 afterwards. Agent prompts: `references/agent-briefs-code.md`. Job brief templates: `references/brief-template.md` part B.

## 3.0 Preconditions
1. Check the documents required by the mode of step 1, and `task-graph.json` (`TEST-CASES.md` is optional). Graph missing → step 2, documents missing
   → step 1. For small work, use the rules and acceptance criteria in the SPEC wherever a prompt or QA cites the SRS.
2. `analyze.ts --docs <folder> --require-semantic` exits 0 — the only gate in, one command: it reads SRS/SPEC only from the paths in
   the gate ledger (`--srs`/`--spec` are refused), runs `scripts/spec-review.py check <folder>` itself, and blocks when the graph's
   `source_docs` points at another file or any file it reads (root or linked chapter) is not in the passed review round. Tasks in `not_ready` are skipped and listed in the report (C2).
3. `task-graph.json` parses with `tasks[]`, `phases{}`, `conventions{}`.
4. Stack profile from `references/stacks.md`; TypeScript or not. The profile's safety rules are pasted verbatim into every agent brief.
5. Print: module, folder, task counts per phase and type, `TEST-CASES.md` yes/no, estimate hours, TypeScript yes/no.

## 3.1 Setup
Unattended jobs: models, parallelism and machines come from `.brief-to-merge.yml` (`models.*`, `machines.*`); nothing is asked.
Interactive runs ask once, in one numbered list (no pickers), only what the yml does not fix:
1. Model per role — default from `models.*` (`references/models.md`); the review role must differ from every writer role (C5) — reject and re-ask otherwise.
2. Mode: `auto-sequential` (default, P0 → P3 without stopping) or `step-by-step` (stop after each phase for review).
3. Phases: P0 / P0+P1 / P0+P1+P2 / all / custom list.
4. Max retries on QA failure (default 3) and on exhaustion `escalate` (default) or `skip`.
5. Parallel independent tasks: yes/no and the maximum — **no default number**; take the machine capacity declared in the yml and start conservative.
   A batch is spawned in ONE message (several agent calls at once); spawning one by one makes the maximum a number on paper.
Write `{folder}/.product-dev-team/config.json`:
```json
{ "version": "2.0", "created_at": "<ISO>", "module_folder": "<abs path>", "is_typescript": true,
  "agents": { "orchestrator": {"model": "<alias>"}, "backend": {"model": "<alias>"}, "frontend": {"model": "<alias>"},
              "migration": {"model": "<alias>"}, "test": {"model": "<alias>"}, "ops": {"model": "<alias>"},
              "qa": {"model": "<alias>"}, "review": {"model": "<alias ≠ every writer>"} },
  "mode": "auto-sequential", "phases": ["P0","P1"], "max_retry": 3, "on_max_retry": "escalate",
  "parallel": true, "max_parallel": <from machines>, "build_check_interval": 5, "integration_test_interval": 10,
  "spec_feedback": "ask", "task_filter": null }
```
Set only by a caller, never asked: `spec_feedback` = `ask` (ask the owner at phase end) or `defer` (only append `spec-issues.jsonl`
and continue; the caller handles it — used by the spec loop-back in step 4); `task_filter` = null or a list of task ids (run only those
plus their unfinished dependencies, ignoring the phase filter — used after a SPEC patch).

## 3.2 Execution flow
```
LOAD task-graph.json; FILTER by task_filter (plus unfinished deps) else by phases; treat "needs_rework" as pending
LOAD task-status.json (resume with dirty check); TOPO SORT by depends_on
FOR each phase:
  WHILE unblocked tasks remain:
    parallel → batch = up to max_parallel independent tasks; spawn all at once; QA each result
    sequential → next unblocked task; skip completed; specialist + QA
    every build_check_interval tasks → build check (broken → stop phase, escalate)
    every integration_test_interval tasks → integration test (critical failures → warn)
  end of phase: typecheck (TypeScript) → full suite on the EXACT commit to be reviewed (test machine; Solo: sequential here)
    not green → fix (≤ 3 tries); NEVER review on red (C6)
  review (model ≠ any writer; rounds 2–3 scope-locked, §3.6) → PHASE-<phase>-REPORT.md
  step-by-step → show report + diff summary, wait for confirmation
ALL PHASES (pr.mode: slices → §3.12 replaces this block and the phase review): measure the diff (C3); over the cap → split into a chain by layer (C4)
  build a PR description per PR; remote exists → branch + push + gh pr create --draft (base = previous PR of the chain)
  no remote → print the descriptions for the owner
```
**Measuring the PR of small work:** before the PR review, run `bun scripts/run.ts measure-pr.py <base> --cap 300`, counted as in C3.
Exit 6 (over 300 lines of code) → keep the draft, record the measurement, change the BRIEF to `Mode: full` and go back to step 1 to review the documents, then run
Analyze again. The project's `pr.max_lines` applies as well. Measure the exact head again after every fix. Small work is never sliced, even when
the project turns on `pr.mode: slices`.

**Batch selection:** status `pending` or `failed_transient`; all `depends_on` completed; current phase; order migration → backend →
frontend → test; at most `max_parallel`; no two tasks in a batch with the same `output_file`.
**Specialist:** one agent call per task with the model of `config.agents[task.type]` and the matching brief; it returns JSON; keep `output_files`.
**QA:** after each task (QA brief). Test source priority: matching cases in `TEST-CASES.md` (by FR id in `srs_refs` or by
`spec_section`), else the Given-When-Then AC of those FRs in SRS §3.2. QA writes the test file per project convention and runs it.
**Build check:** the stack profile's build-check command (`references/stacks.md`) — typecheck + lint + build + unit tests. Never a lone
`tsc --noEmit`: it misses framework client/server boundary errors, and many test runners do not typecheck. Broken → find the task
(blame + error file), spawn its specialist to fix; fix fails → escalate.
**Integration test:** full runner every `integration_test_interval` tasks (where allowed by the profile). < 3 failures → specialist fixes; ≥ 3 → warn, ask continue/stop.
**Type check:** TypeScript → after each build check and before each phase review; errors fixed immediately.

## 3.3 Test-writing rules (for every writer; they match exactly what the reviewer checks)
1. Every acceptance criterion / FR has ≥ 1 test with the FR id in its name (one test may cover several). The PR description carries a
   `criterion / FR | test name` table. Every money example with an expected result in the SPEC → a test on exactly that example.
2. Tests check real behaviour and fail when the code is wrong: not only asserting on mocks the test built itself, no always-true
   assertions (comparing a value to itself), no empty snapshots, no test without an assertion.
3. Every row of the SPEC decision table gets a test case; rows with a threshold add threshold − 1 / at / + 1.
4. Money: every formula with a numeric example → a test on that example **plus property-based tests** of the money invariants
   (totals balance, no wrong negatives, consistent rounding, refund ≤ collected, …).
5. Never edit / delete / disable / skip an existing test unless the brief has the line `allow-test-change: <test name> — <reason>` (the reviewer looks for this exact token); name it in the PR.
6. Slow suite → measure where the time goes, shard or parallelise across machines; never drop tests.
The reviewer tags each test finding with one label: (c1) criterion or
money example without a test → `test:missing` · (c2) fake test that cannot fail → `test:fake` · (c3) decision-table row /
edge case without a test → `test:edge` · (c4) existing test changed or deleted without a reason in brief/SPEC → `test:old-changed`. Test findings in money / permissions / secrets / data stay blocking; others are
deferred and posted on the PR (an unfixed test finding from the previous round, or a high-risk brief → still blocking).

## 3.4 Parallel lanes (several agents writing the same repo in git worktrees)
Applies when lanes run in parallel worktrees; in one sequential working tree only A2, A3, A6, A7 matter.

**A2.** **`owns` is not built from `output_file`.** `output_file` is what a task CREATES. Use `edit_files` when
the task has it. Older tasks name the files they must EDIT only in `description`:
extract every path from `description` + `output_file` + `pattern_files`, then split into to-edit and read-only-pattern files; merging
them invites collisions. Each lane brief has a **DO NOT MODIFY** list naming the files other lanes own.

**A3.** **Never combine "work strictly in order" with "stop at an obstacle".** Together they turn one stuck task into a stuck chain. Instead: "a task you cannot do → SKIP it, record why with the EXACT missing file name, continue; stop only when every remaining task is blocked."

**A4.** **Before opening ANY lane: `git -C <worktree> rev-list --count HEAD..<group-branch>` must be 0.** A worktree reused across
batches goes stale on every merge into the group branch, and the lane cannot tell from inside.
Symptom afterwards: a lane reports a test baseline **lower** than the current one.

**A5.** **One live lane per worktree.** Count before opening (must print nothing):
```bash
for p in $(pgrep -x codex); do
  cwd=$(lsof -a -p "$p" -d cwd -Fn 2>/dev/null | grep '^n' | cut -c2-)
  case "$cwd" in "<worktree>") echo "$p";; esac
done
```
Windows has neither `pgrep` nor `lsof`, so the block above proves nothing there. List the running lanes instead, and open a new one only when the
list is empty or every line names another worktree after `-C`; a line without `-C` counts as this worktree:
```bash
powershell.exe -NoProfile -Command 'Get-CimInstance Win32_Process | Where-Object Name -like "codex*" | ForEach-Object { "$($_.ProcessId) $($_.CommandLine)" }'
```

**A6.** **`git stash` is banned in every lane brief.** `refs/stash` is shared repo-wide, not per worktree — two lanes stashing at the
same time can swap each other's work. Same ban group: `checkout -- .`, `reset --hard`, `clean`. Safe alternatives (per worktree): a temporary
worktree to run the typecheck, or a temporary WIP commit then `git reset --soft HEAD^`. Already stashed: nothing is lost —
`git fsck --unreachable` finds it, `git log -1 --format='%s'` shows "WIP on <branch>"; **anchor it with `git tag` at once** so gc cannot remove it.

**A7.** **Write the baseline into the brief WITH UNITS**, e.g. "api 120 **test cases** · web 45 · shared 10". Without the
unit an agent may count test FILES, see a mismatch and raise a false baseline alarm.

## 3.5 Monitoring lanes
**A8.** **Report as soon as a lane is opened; do not wait for its result.** A promised lane that never opened goes unnoticed.
File/process watchers cannot see an agent thinking — an agent's silence is indistinguishable from death.

**A9.** **Watch in three layers; silence must have exactly ONE meaning: healthy.** Layer 1: an optional lane-watch script given by an
ABSOLUTE path (a relative path made an agent in another repo conclude it did not exist); `--attention` prints only lanes needing
action and exits 0 otherwise; missing script → write "layer 1 absent" in the report and rely on layers 2–3, never conclude a lane is
dead. Layer 2: the orchestrator sets its own watch in the same turn it opens a lane. Layer 3: a 15-minute safety net for the main
session, silent when healthy, with an hourly "alive" ping. Evidence of "done" needs **both the report file AND a new commit** — some
agents are configured never to write report-style `.md` files.
Idle machines and an emptying queue: `steps/operate.md` "Keeping code machines busy" (only with `dispatch.keep_busy: true`).

## 3.6 Review rounds, retries, root cause
- Standard = brief/SPEC acceptance criteria + settled decisions quoted in the brief + the 4 blocking groups (C7). The reviewer adds no
  new criteria. Prompt and classification: `references/review-invariants.md` (A).
- Review in a **writable copy** of exactly the pushed content, network off, temp dir inside the copy, deleted afterwards
  (a read-only reviewer cannot run most tests, so issues surfaced one round at a time).
- Fix rounds get the shared **FIX THE ROOT** instruction: fix the shared mechanism, add tests covering the whole class, answer each issue
  (fixed in commit X, or why not); a spec-caused issue → fix the exact source paragraph through the docs flow, or report Blocked.
  Fix-round briefs copy reviewer findings verbatim, all previous rounds; any extra request carries an approver label.
- Retry: pass `qa_result.failures[]` + the previous diff to the specialist.
- **Root-cause diagnosis:** when `review.root_cause_after_round` rounds have failed (and the latest round raised NEW blockers, not only
  unfixed old ones), before the next round a reasoning model (yml `root_cause`), **read-only**, returns
  `STATUS / ROOT CAUSE / PLAN / RISKS` with `file:line` → a model other than the reviewer (yml `fixer`) fixes → full suite → re-review
  against all previous rounds' issues. Not available → fall back per `references/models.md`. Still failing at the cap → PR stays draft, escalate.
- From round 4, a remaining money blocker with a conservative option (warn only, never auto-debit/credit) → apply it; split the rest into a draft PR.
- Reuse a review result when the head changed but `git patch-id --verbatim` is unchanged **and** the default branch touched none of the
  PR's files (`--stable` ignores whitespace, so a Python re-indent would wrongly match).
- Changing a model name in any role → ping it on every machine and read the actual model in the output (a request for model A can
  silently run model B with exit 0).
- Escalation payload: `Task <id> FAIL after <n> retries · QA reason · file · spec section · options: (a) fix by hand then resume, (b) skip, (c) abort phase`.

## 3.7 Escalate (always pause) when
Missing pattern file (never guess a new path) · output file exists but the task says "create" · the migration agent reports high risk
(production data could break) · test suite fails > 5 tasks in a row (runner setup likely broken) · build broken after a build check ·
> 10 type errors after a fix attempt · 2+ tasks modify the same file unexpectedly.
```
PAUSED — owner decision needed. Stopped at task <id>. Reason: <reason>. Files: <files>. Context: <short>.
Reply one of: "resume" (fixed by hand) · "skip" · "abort" · "retry" · "explain"
```
Persist state in `task-status.json` first; on session timeout, re-invoking resumes from it.

## 3.8 State, resume, lock
- `{folder}/.product-dev-team/task-status.json` is the ONLY status file (never a second copy at the repo root): per task status,
  timestamps, retries, output files + sha256 hashes, QA result, tests run, test source, specialist model; phase reports; build checks;
  integration tests.
- Resume: reuse the old config unless told otherwise (ask: old config or set up again; default old). Dirty check every completed
  task (sha256 of its output files vs `output_hashes`): a mismatch → warn "<path> changed outside the pipeline, task <id> may need
  re-QA" and **the owner decides, per dirty task: re-QA, keep as-is, or re-run the task** — never decided by the agent.
  Print `<N> completed, <M> pending, <K> failed, <D> dirty, phase <P>`; then continue from the first unblocked unfinished task.
  A failed task may be retried (retries reset to 0), skipped by hand, or marked fixed by hand by the owner.
- `.product-dev-team/LOCK` `{pid, started_at, expires_at}` — created at start, removed at end; expired → stale, remove + warn;
  not expired → ask before overriding. Default expiry 4 hours after start.
- Log: `.product-dev-team/log-<timestamp>.jsonl`, one event per line (task_start, task_complete, qa_pass, qa_fail, escalate, build_check, integration_test).
- Commits: per task (default) or per phase, repo convention, and the last line MUST be `Refs: <task.id>` (several: `Refs: BE-P2-003, FE-P2-001`)
  — progress tooling counts tasks from it. Never commit in the middle of a task.

## 3.9 Spec feedback
Specialists and QA return `spec_issue {section, problem, suggestion}`; the orchestrator appends `.product-dev-team/spec-issues.jsonl`.
At phase end: `defer` → list in the phase report "Spec feedback" and continue (step 4's loop-back handles it); `ask` → list, then ask
"<N> spec issues in phase <P>. Update the SPEC before continuing? [Y/n]". This step NEVER edits the SPEC itself.

## 3.10 Unattended job runner (one job = one PR-sized task group)
- Standard instructions come from the runner's shared instruction, never hand-copied into briefs: test only the touched package;
  "this job's pre-push hook only scans for secrets and does not run the full suite: just `git push`; do not infer anything from the
  repo's hook file"; report Blocked only when a real command is rejected, quoting the error.
- Fixing an existing PR → the runner merges the base branch in before the agent's first turn when conflict-free (on conflict, only warn).
  Fix job name = PR branch name (another name opens a new PR).
- CI log sent back to the agent: strip ANSI colours, match bytewise, ≤ 150 error lines extracted from the WHOLE log + the tail.
  Test any log filter on a real log before enabling it.
- Size check before review measures only what the agent changed.

## 3.11 Hand-off
Phase report `PHASE-<phase>-REPORT.md` (format in `references/agent-briefs-code.md`, Review agent). After the last phase, per PR:
```
feat: module <name> — <phases>   (PR k/n in chain when split)
Refs: PRD §…, SRS §3.2, SPEC §…
## Changes  ## Tests (criterion / FR | test name)  ## Risk (high-risk: true|false)  ## Spec issues found  ## Agent decisions  ## Rollback
```
Split branches: `feat/<module>-<phase>-1-schema` → `-2-service` → `-3-route` → `-4-web` (skip empty layers), each based on the
previous one. Never merge, never push the default branch, never deploy. Keep `.product-dev-team/` (step 4 reads it); never declare
the module "complete" — that is `VERIFY.md`'s job. Print one line: `Verify: /b2m verify <folder>`.

## 3.12 One PR per feature, reviewed slice by slice (`pr.mode: slices`)
Only when the effective config says `slices` (`check-config.py --print-effective`); the default `chain` keeps §3.2 and §3.11 as they are.
The reviewer still never reads more than `pr.max_lines` lines at once: the unit is a **slice**, a run of consecutive commits of one
layer (schema → service → route/worker → web). `scripts/slices.py` keeps `.product-dev-team/slices.json`; nobody edits it by hand.
Never commit that file: such a commit would lie outside every slice. It moves between machines with the job's state.

1. **Plan** before coding: group the phase's tasks into at most `pr.max_slices` slices by layer, each within the cap. More work → a second PR.
   `bun scripts/run.ts slices.py init <folder> --base origin/<default branch>` on the feature branch.
2. **Write slice n only after slice n−1 passed.** Full suite of the branch green on the exact commit (C6), then
   `slices.py begin <folder> --suite-green <sha> --tasks <ids>`. `<sha>` is the commit the test machine reported green, never a guess.
   Exit 6 → the slice is too large: split it, no review.
3. **Review** only the range and files `begin` prints. Earlier slices are read-only reference. The reviewer's output starts with the printed
   `REVIEW` line and has one `VERDICT:` line. Apply the three-field rule of C7, then
   `slices.py close <folder> --verdict pass|fail --minutes <file>`, with one `--deferred "<text>"` per deferred finding.
   Failed → fix, full suite, `begin` again without `--tasks`: the next round covers the fix and the previous blockers.
   Root-cause diagnosis (§3.6) applies per slice.
4. **A fix that touches files of a passed slice reopens that slice**: only the fix is reviewed, and the round counts for both slices.
   A slice that has used `review.max_rounds` → the PR stays draft and goes to a person. A fix needed while no review is open (red suite
   after a merge, a change asked for at the merge card) uses `begin --fix`, before or after the join gate.
5. **After each passed slice merge the default branch** into the feature branch (a merge commit, nothing else in it), then
   `slices.py sync <folder>`. Untouched files and an unedited merge → earlier passes stand. Otherwise the affected files need a
   review round (`begin` / `close`) before the next slice. Exit 6 → too much to review at once: undo that local merge and merge the default
   branch in smaller steps. A merge inside a slice is refused.
6. **Join gate**, after the last slice: for every task whose `depends_on` lies in another slice record at least one test running through
   both ends: `slices.py link <folder> --from <task> --to <dependent task> --test "<path>::<test name>"`. The script checks the test
   exists. Then `begin --join --suite-green <sha> --suite-log <file>`: the log of that green suite must report each linked test as
   **passed**, by its exact title (keep that title unique in the repo), so the suite must print test names (`-v` for pytest, unittest,
   go test). The reviewer gets the files two or more slices changed plus the linked pairs, and checks each test really exercises
   both ends. One review and one round to confirm the fix.
7. **Before the merge card:** fetch the PR head from GitHub (C12), then `slices.py check <folder> --suite-green <sha> --suite-log <file>`. It recomputes from
   git that the ranges cover every commit from the split point to the head, each passed on its exact commit. Not 0 → no merge card.
   Paste `slices.py report <folder>` into the PR description under `## Slices`. The PR is always grade B.

## Quality principles (every specialist)
Follow pattern files 100% · comments and user messages in `project.output_language`, identifiers in English · no emoji, no bold in
code/comments/reports · audit log for every mutation per project convention · no TODO/placeholder · consistent error format ·
TypeScript typecheck passes before a phase ends.
