---
name: b2m
description: "Agent coding pipeline from a short note to a merged PR: brief, PRD/SRS/SPEC behind a hard spec gate, task graph, small PRs, independent review, verification against the spec, merge rules. Start it yourself, without waiting for `/b2m`, when the user asks to turn a note or idea into a brief or spec, check whether a spec is ready to code, build a task graph, run or review agent coding jobs, split an oversize PR, choose writer / reviewer models, configure code and test machines, verify a module against its SRS/SPEC, decide whether a PR may merge, unblock jobs that keep ending Blocked, or change the pipeline. Vietnamese requests: \"làm brief\", \"viết spec\", \"viết PRD/SRS\", \"dùng b2m\", \"brief rồi triển khai\", \"chạy e2e\", \"chia task\", \"nghiệm thu module\". Not for a direct small edit, a question about code, or an ordinary bug fix unless the user names the pipeline. Subcommands: `brief` (step 0), `spec` (0-2), `code` (3), `verify` (4), `update` (newest kit)."
argument-hint: "brief <note> | spec <folder> | code <folder> | verify <folder> | update"
---

# brief-to-merge (`/b2m`)

One sentence: **a tight spec that passes a hard gate before any code, small PRs, the full suite green on separate machines,
a reviewer that is not the writer's model, review against a fixed standard, merge by machine-checked rules.**

This file holds the core rules in one place. Step files hold the procedure; `references/` holds templates, tables and lessons.

## Subcommands

| Command | Runs | Ends when |
|---|---|---|
| `/b2m brief <note>` | step 0 only | `BRIEF.md` and its batched owner questions are written; offer step 1, do not start it |
| `/b2m spec <folder>` | steps 0 → 1 → spec gate → 2 | `scripts/analyze.ts --docs <folder> --require-semantic` exits 0, or the spec gate stops with one batched owner message |
| `/b2m code <folder>` | step 3 | a chain of draft PRs, each within the PR cap (or, with `pr.mode: slices`, one draft PR per feature reviewed slice by slice), each green and reviewed — never merged by the agent |
| `/b2m verify <folder>` | step 4 | `VERIFY.md` + `FEEDBACK.md` written (always, even on failure) |
| `/b2m update` | runs `bun scripts/run.ts kit-release.py update` from this skill folder and reports its output line verbatim; nothing else | the machine's install is at the newest release (a clone on a branch: the branch contains it), or the script refused and said why |

In Claude Code each subcommand is also in the `/` menu, for example `/b2m:brief` (`commands/`); both forms do the same.

Started by the agent itself (the user did not type `/b2m`): take the subcommand from the user's own words, say in one line which
subcommand and folder you are running, and go on as if it had been typed, but stop where the request stops. Only a brief asked for:
run `brief`: run step 0, stop at `BRIEF.md` and its batched owner questions, and offer step 1 (this overrides "Continue with step 1"
in `steps/0-brief.md`). A request for a spec never goes on to `code`; "brief, then build it" runs `spec`, and `code` only after the
spec gate passes. Run `update` only when the user asks for it. If the words fit no single subcommand, use the no-subcommand rule below.

No subcommand, in an interactive session: call `AskUserQuestion` once with two questions, and start no step before the answer.
Question 1, the subcommand: `spec` / `code` / `verify`, plus "find the next step", which reads `steps/operate.md` "Order of one module"
and proposes a step for the owner to confirm; never pick a step on your own. Question 2, the run language: English / Tiếng Việt.
List first the option matching the effective `project.output_language` (`en` when the key or the yml is missing); for another tag
such as `fr`, list English first and add that tag as a third option. If the answer differs from the effective value, ask once at the end
of the run whether to save it as `project.output_language`. A run started with a subcommand, and every unattended job, does not ask:
its run language is the effective `project.output_language`.
Step files have no frontmatter on purpose: they never trigger on their own; always enter through this file.

## Where you are → what to read

| You are at | Read | Exit gate (machine-checked) |
|---|---|---|
| Note → brief | [steps/0-brief.md](steps/0-brief.md), [references/brief-template.md](references/brief-template.md) | brief has ≥ 5/7 required items, owner questions batched |
| Brief → specification | [steps/1-spec.md](steps/1-spec.md), [references/spec-gate.md](references/spec-gate.md), [references/restate.md](references/restate.md) | spec gate: reviewed full documents or short SPEC, 0 open questions |
| SPEC → task graph | [steps/2-taskgraph.md](steps/2-taskgraph.md) | `analyze.ts --require-semantic` exits 0 |
| Code + review | [steps/3-code.md](steps/3-code.md), [references/agent-briefs-code.md](references/agent-briefs-code.md), [references/stacks.md](references/stacks.md), [references/review-invariants.md](references/review-invariants.md) | PR within cap, full suite green on the exact commit, review PASS |
| Verify | [steps/4-verify.md](steps/4-verify.md), [references/agent-briefs-verify.md](references/agent-briefs-verify.md), [references/verify-template.md](references/verify-template.md) | `VERIFY.md` + `FEEDBACK.md` exist from the end of Phase 0 |
| Merge | [references/merge-classes.md](references/merge-classes.md) | grade A / B per `.brief-to-merge.yml` |
| Dispatch, operate, maintain | [steps/operate.md](steps/operate.md), [references/machines.md](references/machines.md), [references/models.md](references/models.md) | — |
| Install, configure | [install.md](install.md), [references/config-schema.md](references/config-schema.md), [references/repo-layout.md](references/repo-layout.md) | `scripts/check-config.py` exits 0 |
| Why a rule exists | [references/lessons.md](references/lessons.md) | — |

## Configuration

- Every `scripts/…`, `steps/…` and `references/…` path in this kit is relative to the folder of this `SKILL.md`, not to the project. Stay in the
  project and call scripts by full path, e.g. `bun "$HOME/.claude/skills/brief-to-merge/scripts/run.ts" spec-review.py …`.
- Start every Python script of this kit through `scripts/run.ts` with `bun` (or `node`), on every system: it finds a real Python ≥ 3.9 and sets
  UTF-8. `python3` alone is not safe: on Windows it is often a shortcut that only opens the Microsoft Store. Write `"$HOME/…"`, not `~/…`: `$HOME`
  works in bash, zsh and PowerShell.
- Per project, one file at the repo root: `.brief-to-merge.yml` (schema and safe defaults: `references/config-schema.md`).
  Validate with `bun scripts/run.ts check-config.py --repo <repo>`; any malformed value falls to the safe side and the script exits non-zero.
- Repo layout (where AGENTS.md, skills, docs, decisions, project memory and jobs live; repo boundaries): `references/repo-layout.md`.
- Paths: documents live under `docs.specs`, `docs.prd_srs`, `docs.decisions` of the yml (default `docs/product`, `docs/decisions`). Settled project decisions are read from
  `docs.decisions` in the repo — never from a location outside the repo.
- Models: `models.*` in the yml, closed alias list and the default table by available vendor in `references/models.md`.
  Run `bun scripts/run.ts check-config.py --repo <repo> --ping` before starting on each machine.
- Machines and capacity: `machines.*` in the yml (`references/machines.md`). **No capacity number in this skill is a default**;
  start conservative and raise only after measuring at the same concurrency.
- Reply and write documents in the run language (Subcommands): the language chosen at the start of the run, otherwise the effective
  `project.output_language`. Where a step file or template says `project.output_language` for documents (BRIEF, PRD, SRS, SPEC,
  VERIFY, FEEDBACK) or for replies, it means the run language, saved or not. Code comments and messages inside the product keep
  the effective `project.output_language` (`steps/3-code.md`). Code identifiers and these templates stay in English.

**Interactive run config (asked once, one numbered list, before starting an interactive end-to-end run):**
1. Phases for step 3: `P0` / `P0+P1 (MVP)` / `P0+P1+P2` / `All` — default `P0+P1`.
2. Model per step — only if the owner wants something other than the yml table; a reply like `step0: opus, step3: terra` is parsed directly.
3. Document review stop after PRD and SRS: `Auto` (default) / `Stop after each`. The spec gate is not part of this question: it always runs.
4. Verify mode: `Auto-fix` (default) / `Report-only` / `Skip`.
5. Spec loop-backs after step 4: `2` (default) / `1` / `0` — only with `Auto-fix`.
No answer or "just run" → all defaults. Unattended jobs never ask; they read the yml.

## Core rules

These hold in every profile (Solo, Small team, Fleet) and win over anything in a step file.

**C1.** **Spec gate before code.** Only a SPEC that passes the gate (`references/spec-gate.md`, S1–S4, Ready criteria R1–R7)
moves to task planning. A SPEC with any open question does not move on. Only exception: the owner explicitly allows the unaffected
part to proceed — the open question then goes onto every affected task. The gate is enforced by the analyzer and the dispatcher, not by advice. Any edit to PRD/SRS/SPEC after a pass is a new version and
is reviewed again; the gate ledger (`scripts/spec-review.py`, at most 3 review rounds per series) records each round, and `check`
refuses documents that differ from the version the last passed round reviewed. Small work (step 1) uses BRIEF + a short SPEC,
one reviewer from another vendor and, if needed, one round to confirm the fix.
Only one vendor installed (one entry in `models.vendors`) → always `Mode: full`: `spec-review.py` refuses `Mode: small` without a reviewer from another vendor.

**C2.** **Dispatch only Ready tasks.** A task with an `open` question in `open_questions`, or depending on one (`not_ready` in
`.taskgraph/analyze.json`), is never dispatched or coded. Multi-task jobs need `SPEC.md` + `task-graph.json` on the base branch;
code machines never write specs. During coding: a purely technical ambiguity → the agent picks the safe option, records it under
"agent decisions" and continues; anything touching money, customers, permissions or business rules → report Blocked, quoting the
exact SPEC paragraph; the question goes back through S4.

**C3.** **PR cap: 800 lines of code per PR** (`pr.max_lines`), counted as added + deleted, excluding test files, docs, generated files
and lockfiles; helper or runner code inside test/docs folders counts. Exactly 800 is within; 801 is over. Measure with
`bun scripts/run.ts measure-pr.py <base>` (exit 6 = over). The project's own review gate, if it has one, is authoritative; this script
mirrors it. Over the cap → no review, no test run; the job ends "Blocked: needs split". No per-PR exemption flags; an exception needs
the owner's explicit approval with a reason and removal date. Every task, and every group of tasks shipped as one PR, stays ≤ the cap.
With `pr.mode: slices` the cap applies to each **slice** (`measure-pr.py --range <base>..<head>`), never to a whole-PR review; at most
`pr.max_slices` slices per PR. Small work (`Mode: small`) is never sliced: its limit stays on the whole PR.

**C4.** **Split by layer, not one PR per module:** model/schema/migration → service/logic → route/worker → web. Each PR builds and
tests on its own, carries its own tests, and bases on the previous PR of the chain (or the default branch). This is `pr.mode: chain`, the
default. A project may opt into `pr.mode: slices`: the same layers become consecutive commit ranges of **one** PR per feature, each
reviewed before the next is written (`steps/3-code.md` 3.12). Work beyond `pr.max_slices` goes to another PR.

**C5.** **Independent review.** The reviewer is a different model from every code author (writer, writer fallback, fixer) and never reviews its own fix.
One reviewer, one review gate per code PR (`pr.mode: slices`: one gate per slice plus the final join gate). Content-filtered or malformed reviewer output → retry exactly once; still bad →
"reviewer missing", wait (no silent reviewer swap). If no second model exists at all, say so plainly: every merge then needs a human reviewer.

**C6.** **Full suite green on the exact commit before every review round.** Code machines run only typecheck + lint + tests of the
touched package (Solo: the full suite runs on the same machine, sequentially, with no other job writing). Not green on the exact
commit, or waiting past the configured timeout → no review, the PR stays draft.

**C7.** **Review rounds: cap 4 per job, no round 5.** A PR within `pr.max_lines` is reviewed in **one pass** (no splitting into parts).
With `pr.mode: slices` each slice is one review job with its own rounds; a reopened slice keeps counting from its earlier rounds. The
join gate has one review and one round to confirm the fix.
A reviewer finding **blocks only if it carries all three machine-checked fields**: `scope` (a verbatim quote from the brief or the PR's
closed table, or `outside_brief`), `group` (money · permissions · secrets/private data · data loss) and `repro: run` (a command run on the
exact head with expected/actual). Missing or invalid field, `outside_brief`, or `repro` = read-code / inject-fault → **deferred**, posted on
the PR. A missing test blocks only when a money/permissions criterion of the brief has **no test at all**; weak tests, missing edge cases,
changed old tests → deferred. Rounds 2–4 apply the same three-field rule; only last round's unfixed blockers and regressions caused by the
fix can block. Machine findings (red tests, secret scan, PR size) block as before. High-risk jobs follow the same rule. A reviewer that
ignores the format → all its findings deferred (still shown on the merge card; PRs with deferred findings never auto-merge).
Root-cause diagnosis: read-only, by a reasoning model, before the round after `review.root_cause_after_round`. Still failing after
round 4 → PR stays draft → split, or the owner looks. 3 consecutive rounds without fewer blockers → stop and find the root cause.

**C8.** **Merge by machine-checked classes.** Grade A (auto-merge allowed when `auto_merge.class_a` is on) only if: within the PR
cap, no sensitive paths (config/script/DB/permission/money), not high-risk, no deferred issues, review PASS and CI green on the exact
head. Everything else is grade B: a human clicks Merge. Money, high-risk, deferred issues, spec documents and agent-rule files always
go to a human. Full rule: `references/merge-classes.md`. The agent never marks ready, merges or deploys.

**C9.** **Secrets and safety.** Agents push with a dedicated non-admin account to a protected default branch and open draft PRs only.
Real `.env` files live outside the agent user's home; a readable real `.env` stops the job; never print or send a secret; scan the
diff before sending it to any model and on a hit do not send. Ban `--no-verify`, `SKIP_HOOKS=1`, force push. Never deploy, never run
tests, migrations or seeds against production, never push to the default branch (`references/stacks.md` safety rules). Test data
never comes from real logs or messages; fake secrets look obviously fake.

**C10.** **One definition, one place.** Every rule and every default number is defined once; other files point to it.
When a concept changes, update every place that uses it (gate code, merge code, docs) in the same change.

**C11.** **Repeated mistake → machine gate.** An agent mistake seen in ≥ 2 jobs becomes a gate (lint, test, hook, the runner's shared
instruction), proven against a real past failure — never a patch to individual briefs.

**C12.** **Done means verified on GitHub.** "Done" for chaining the next job = the branch head on GitHub equals the reviewed commit,
plus the report file. Never infer it from code-machine logs.

**A1.** **Existing PRD/SRS/SPEC/task graph are not regenerated.** Regenerating overwrites refinements that absorbed owner decisions.
They still pass the two gates before step 3, by reading and patching in place: (a) a full-mode SPEC without a restated-intent
section gets one written per `references/restate.md`; (b) the two-layer Analyze (`steps/2-taskgraph.md`) runs until `analyze.ts --require-semantic`
exits 0. A shared SRS spanning several stages declares later-stage FRs in `out_of_scope` with a reason, without deleting tasks.
Patch only a concrete gap that blocks coding (an FR no task covers, a task pointing at a pattern file that does not exist) and record what was patched.

## Roles

| Role | Does | Must not |
|---|---|---|
| Project owner | Settles spec questions, money, customers, permissions, irreversible actions; clicks Merge on grade B | Babysit machines |
| Reviewer of record (human or bot) | Samples auto-merged PRs on the default branch daily; holds a PR when risk appears | Fix code for the agent |
| Dispatcher | Hands out Ready tasks into free slots; reads truth from GitHub; posts commit statuses; runs the merge bot | Hand out tasks that failed the spec gate |
| Docs machine / session | Writes BRIEF, PRD/SRS/SPEC, task graph; runs the document council | Hand spec writing to code machines |
| Code machine | Runner: own worktree, writes code, tests the touched package, pushes, opens a draft PR | Edit spec documents |
| Test machine | Full suite on the exact commit, per slot | Write code |
| Writer / fixer / reviewer / root-cause models | Per `models.*` in the yml | Reviewer: review its own fix; any agent: merge |

Model names are examples of the current setup (`references/models.md`). When you swap models, keep the roles and C5.

## Relaxed by profile, never relaxed

- **Never relaxed:** C1–C12, A1.
- **Relaxed by profile** (`references/machines.md`): number of parallel jobs, where the full suite runs, how CI evidence is recorded,
  whether grade A auto-merge is on. Solo / Small team: start with every merge clicked by a human; enable grade A only after CI evidence is reliable.

## When to stop and ask the owner

- Procedural calls (wording to match code, alert thresholds, splitting PRs, machine-caused test failures): decide, log, continue.
- Money, customers, permissions, scope, irreversible actions, or a question a business owner must answer: one batched message,
  most expensive-if-wrong first, each question with options, a recommendation and the default applied on "as recommended" (S4).
  Questions owned by another person go straight to that person.
- Slow or repeated step → measure the cause before rerunning, then propose a better way.

## When stuck

- Same "Blocked" reason in ≥ 2 jobs → C11.
- Review not converging (new issues each round on a different path) → stop, diagnose the root cause (C7).
- Flaky test → rerun that file alone once; failing identically on the default branch and the PR branch = pre-existing, not a blocker,
  but report "N files not really tested"; dispatch a job to fix the flaky test. Never let a gate block silently.
- Missing tool, missing environment, missing input → say "not checked" in the report; never mark a check as passed without evidence.

## Scripts

| Script | Purpose |
|---|---|
| `scripts/run.ts` | Starts any Python script below the same way on macOS, Linux and Windows |
| `scripts/analyze.ts` | SRS ↔ SPEC ↔ task-graph analyzer; `--require-semantic` is the only gate into step 3 |
| `scripts/inventory.ts` | Deterministic inventory for step 4 (FR → task → file, runs, hard gaps) |
| `scripts/app-check/` | Real-app self-verification with Playwright (`scripts/app-check/README.md`) |
| `scripts/measure-pr.py` | PR size against the cap (C3); `--range` measures one slice |
| `scripts/slices.py` | `pr.mode: slices` only: slice ledger, review rounds per slice, join gate, coverage check before the merge card |
| `scripts/check-config.py` | Validate `.brief-to-merge.yml`; `--ping` checks the configured models |
| `scripts/kit-release.py` | `update` moves this install to the newest release; `status` prints one line when a newer release exists; `bump` opens a PR moving a project's `kit:` pin to a tag |
| `scripts/statusline.py` | Optional Claude Code status line: model, branch, project, context use, account limits, new kit release; `install` sets it. Never replaces another status line |
| `scripts/spec-review.py` | Spec-gate ledger: `measure` sizes + writer ids, `begin`/`close` review rounds, `check` = reviewed version is current |
| `scripts/step-gate.py` | Is the evidence of the earlier steps there: `start` / `pause` / `status`, `check --stage docs\|code\|done`. Run it by hand or from your own hook |
| `scripts/name-guard.py` | Checks new Vietnamese file and directory names on edits and commits, and new remote branch names on pushes. |
| `scripts/chapter-links.ts` | The linked-chapter rule shared by `analyze.ts` and `inventory.ts` (same as `spec-review.py`) |
| `scripts/kit-hash.py` | sha256 of the installed skill tree (pinned in `kit.sha256`) |

`analyze.ts` and `app-check` run with `bun` or Node ≥ 22.18 (type stripping); `inventory.ts` needs `bun` (it uses the `Bun` API).
Python scripts need Python ≥ 3.9 (the `/usr/bin/python3` of macOS) and only the standard library; start them with `scripts/run.ts`.

## On Windows

The kit runs natively, without WSL. The shell blocks in these files are for bash: run them with the Bash tool, which uses Git Bash from Git for
Windows, never the `bash.exe` of WSL (it sees another file system). One part has no Windows version yet:
`scripts/app-check/` and `scripts/app-gate.py` (the real-app check and its signed reports) stop with exit 2 and one sentence, on purpose. Step 4
Phase 7 then writes "real app NOT checked: Windows" in `VERIFY.md` and on the PR; that is never a PASS. Run the phase on macOS, Linux or WSL.
A command of a step that does not exist on this machine means "not checked", also when it printed nothing.
