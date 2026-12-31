# Machines, test pool and CI

Do not assume a fleet. The install asks (see `install.md`) and writes the answers into `machines.*` and `test.*` of
`.brief-to-merge.yml`; later runs never ask again. **No capacity number here is a default**: job counts, slot counts, number of test
machines and wait timeouts come from the answers. Start conservative and raise only after measuring RAM/CPU and test duration at the
same concurrency.

## Setup questions (one message, in order)
1. How many code machines does this project use? One → `role: both` (that machine codes and tests). More than one → "Split code and
   test machines?" — recommended: Yes.
2. How many jobs may each machine run at most? No default; start low.
3. Is Codex available? Is Gemini available? (Claude is assumed; Gemini is optional.) → `models.vendors` and the default row of `references/models.md`.
4. Does the repo have CI: hosted cloud CI, self-run CI on your own machines, or none yet?

## Profiles
| | Solo | Small team | Fleet |
|---|---|---|---|
| Machines | 1 machine codes and tests (`role: both`) | 1 code + 1 test machine | several code machines + a test pool |
| Parallel jobs | the declared number (typically very few, tests share the machine) | the declared number for the code machine | per code machine; test slots per test machine — all in one config |
| Where the full suite runs | same machine, **sequentially after the writer finishes**, never while another job writes | test machine, exact commit | test pool, exact commit, commit status on GitHub |
| CI evidence | the local run is the evidence: command + commit + result in the PR | self-run CI posts a status, or hosted CI if affordable | self-run CI + status signed by a dedicated GitHub App |
| Reviewer | another vendor's model if available; otherwise another model family; never the writer | same | same |

## Rules
- Small team / Fleet: **code machines never run the full suite** — only typecheck + lint + tests of the touched package (C6).
  Solo: the full suite runs on the same machine, sequentially, with no other job writing at the same time.
- **Before EVERY review round, the full suite is green on the exact commit.** Waiting longer than the configured timeout → no review,
  the PR stays draft. Test machine error → reassign ≤ 2 times.
- Test machines and slot counts live in **one config place** (`machines.list`, or the project's own host list referenced from it),
  with an enabled flag and a note (date + approver). Change slot counts only after comparing at the **same concurrency**.
- Commit status from your own test machines: the dispatcher posts a status on the exact SHA, signed by a dedicated GitHub App with only
  the "Commit statuses" permission, and the required check is **pinned to that app id** (an agent's token with repo scope could otherwise post a fake status).
- Slow suite → measure first; shard and split cores per slot; never drop tests.
- CI log back to the agent: ANSI stripped, matched bytewise, ≤ 150 error lines from the WHOLE log + the tail (`steps/3-code.md` 3.10).
- Code machines run agents under a dedicated non-admin OS user; real `.env` files live outside that user's home, mode 600, owned by
  another user. Before every model turn the runner scans the code folder; a readable real `.env` stops the job. A hook blocks `.env`
  reads for **every** agent type; a missing or untrusted hook → switch to an agent that has the block. Verify with a real decoy file.
- After merging pipeline work with manual follow-up steps (trusting a hook, syncing machines) → do and verify them on every machine immediately.

## `machines` in the yml
```yaml
machines:
  split_code_test: true
  list:
    - { id: code-1, role: code, slots: 4, agents: [claude, codex] }   # role: code | test | both
    - { id: test-1, role: test, slots: 2 }
```
Ids are labels, not host names; how a dispatcher reaches each machine is the dispatcher's own configuration. Until the dispatcher reads
this block, it is a copy of the dispatcher's numbers and the dispatcher wins.
