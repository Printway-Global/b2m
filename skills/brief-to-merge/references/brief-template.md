# Brief templates

Part A is the feature `BRIEF.md` written in step 0. Part B are job briefs for unattended coding jobs: (B1) new job, (B2) fix round
on an open PR, (B3) splitting an oversize PR. Standard instructions (test scope, push hook, when to report Blocked, secrets) belong in
the runner's shared instruction, not in each brief — a mistake fixed per brief comes back in the next job.

## Part A — Feature BRIEF.md
Keep the order; drop sections that do not apply, add sections the feature needs.
```
# BRIEF — <feature name>

> Feature: `<slug>` · App: `<host>` · Status: not implemented
> Written by: owner (original note) + agent (survey + rewrite)
> Audience: implementing agents (PRD → SRS → SPEC → task graph → code)
> Read first: <links to related briefs/changelogs>

Mode: <small or full>
Estimated lines: <N>

| Item | Section |
|---|---|
| Problem | 1 |
| Target users | 1 |
| Scope | 3 |
| Core features | 5 |
| Success criteria | 9 |
| Constraints | 6 |
| Context | 2 |

0. Source of intent — step 0.1 result: which lines are (a) explicit, (b) inferred, (c) not mentioned; commit + date of the surveyed repo
1. Goal — MANDATORY three lines first (deliver goals, not step lists):
   - Goal: the business result to reach (money, time, customers, team — measurable), not a list of steps.
   - Owner's suggested approach (an example, not binding): the agent may choose another way if it reaches the goal better, with a reason.
   - Options: 2–3 options and one recommendation (with reason) BEFORE work starts. Unattended jobs still self-settle technical points
     without waiting; options + the chosen one go into the PR description / result file.
   Then: the problem being solved, and a measurable definition of done.
2. Current code (SURVEYED) — table "Exists, reusable" / list "Missing, must build" / "Not to touch"
2b. Competitor lessons — apps reviewed + sources; table: Criticised point (link) | How this module handles it | Priority (High/Med/Low);
    plus requested features (link) with "do / don't, why". Skipped → reason (steps/0-brief.md 2b)
3. Scope — in scope (numbered) + out of scope (do not do), each line with a reason
4. Contract / API / interface — request, response, error codes, real JSON examples
5. Work items — each: what, through which endpoint/function, where credentials live, known traps
6. Safety guardrails — what must never be touched, and at which layer it is blocked
7. Data model and execution — new tables/columns, sync or background, timeouts
8. UI (if any) — pages, actions, visible states
9. Acceptance criteria — numbered, each verifiable by a command or a test
10. Weak points and options (gain/loss tables) — steps/0-brief.md step 4
11. Decisions the owner must settle / missing inputs. Use the OWNER-QUESTIONS.md template in spec-gate.md S4 for each open group B question.
12. Order of work — numbered; which steps can start now, which wait for input
```
Put the two declaration lines at the top of `BRIEF.md`, each field on exactly one plain-text line. Replace `<N>` with a non-negative decimal
integer, counting added + deleted lines of code as in C3. `Mode: small` requires `Estimated lines: N` with N from 0 to 150.
`Mode: full`, or an older brief that declares no mode, takes the full path. The Scope section names the module and confirms any schema/permission change.

The `Item | Section` table lists the 7 items step 1 checks. `scripts/step-gate.py` reads it: at least 5 items must point at a section
that has text of its own (placeholders in `<...>`, headings and code blocks do not count). Write each section as a numbered heading
(`## 3. Scope`) and correct the numbers when the sections differ. An item without an answer: write `none` and list it in section 11.

Group-B decision table:
```
### Decision N — <one-line question>

Group: B (<category from spec-gate.md S4>)

| Option | Gain | Loss |
|---|---|---|
| A. <description> | <concrete benefit> | <concrete cost> |
| B. <description> | ... | ... |
```

## Part B — Job briefs

### Brief checklist (before dispatch)
- [ ] Goal in 1–2 sentences, scope, related files/screens, a **DO NOT MODIFY** list.
- [ ] Task ids (or `none`), `job-type: code`, `high-risk: true|false` fixed BEFORE the agent starts.
- [ ] Expected size within the PR cap (C3); in doubt → already split by layer.
- [ ] An **Acceptance criteria** section — the review checklist.
- [ ] Settled spec decisions quoted verbatim; no open questions left.
- [ ] Mandatory test cases (money: 0, negative/refund, threshold ± 1, period change; permissions: every role incl. anonymous; time: 23:59/00:00/00:01).
- [ ] Standard instructions come from the runner, not hand-copied (`steps/3-code.md` 3.10).
- [ ] Fix rounds: reviewer findings copied **verbatim**; extra requests carry an approver label.

### (B1) New coding job
```markdown
# <job-name>
job-type: code
high-risk: <true|false>          # true if it touches money or permissions; fixed BEFORE the agent starts
tasks: <TASK-ID, TASK-ID | none>
base: <branch>
spec: <path to SPEC section(s)> · task graph: <path>
expected-size: <~N lines of code, excluding tests/docs/generated>   # within the PR cap

## Goal
<1–2 sentences: what the user can do after this PR that they could not before>

## Scope
- Files / screens / endpoints to change: <…>
- Pattern files to copy from (read-only): <…>

## DO NOT MODIFY
- Spec documents (PRD/SRS/SPEC/task graph) — report Blocked instead.
- <files owned by other running jobs>

## Settled decisions (quoted verbatim)
- "Settled <date>: <option>" — <SPEC § section>
(no open questions may remain; if one appears, report Blocked quoting the paragraph)

## Acceptance criteria   <- the reviewer reviews against this list only (+ blocking groups)
1. <observable behaviour, with role and data>

## Mandatory test cases
- Money: 0 · negative/refund · threshold · threshold ± 1 · several periods · rate change mid-period · numeric examples from the decision table
- Permissions: every role, allowed and denied, including anonymous and former holders
- Time: 23:59 / 00:00 / 00:01 in the spec's time zone
- Concurrency: same request twice in parallel, retry after mid-way failure → same result as once
- Regression: a bug fix ships a test that is red on the parent commit and green after

## Self-check before the final push (results in the result file + PR "Self-check" section)
decision · evidence · money · recovery · access · concurrency · spec-drift · previous-round · time · scope
— each: `pass | n/a (<reason>) | missing (<what>)`, with the commit SHA checked.

## Agent decisions
Technical choices made without the spec (safe option + one-line reason). Nothing about money, customers or permissions.
```

### (B2) Fix round on an open PR
```markdown
# <job-name = PR branch name without the agent prefix>   # a different name opens a NEW PR
job-type: code
high-risk: <same value as the original job>
tasks: none
base: <same base as the PR>
pr: <number>

## Reviewer findings (verbatim — the only source of requirements)
<paste BLOCKER blocks exactly as the reviewer wrote them, all previous rounds, not just the last>

[extra request — approved by <role> <date time>]   # anything not from the reviewer carries this label

## Fix to the root
- Fix the shared mechanism, not the single case; add tests covering the whole class of issue.
- For each finding: fixed in commit <sha>, or why not.
- Spec-caused finding → do not reinterpret; report Blocked quoting the paragraph.

## From round 4 (money only)
A money blocker remains and a conservative option exists (warn only, never auto-debit/credit) → apply it; split the rest into a draft PR.
```
The runner merges the base branch into the PR branch before the agent's first turn when there is no conflict; on conflict it only warns.

### (B3) Splitting an oversize PR
```markdown
# <original-name>-p<k>
job-type: code
base: <default branch for slice 1; previous slice branch for slice k>
source-pr: <number> (kept as draft for reference until the whole chain is merged)

## Slice plan (by layer; each slice builds and tests on its own, within the PR cap)
p1 model / schema / migration (+ its tests)
p2 service / domain logic (+ its tests)
p3 routes / workers / jobs (+ its tests)
p4 web / UI (+ its tests)

## This slice
- Files taken from the source PR: <list>
- Must not include: <files belonging to later slices>
- Verify before opening the PR: every earlier slice is an ancestor (`git merge-base --is-ancestor origin/<prev> HEAD`)
```
Order: slice k is dispatched only after slice k−1 passed review; while a chain head waits, later slices are excluded from maintenance.
