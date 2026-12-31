# Reviewing against a fixed standard — and classifying findings

Open-ended review ("find every way this can break") never runs dry: it produces new edge cases every round. Fixed lists converge. Two kinds of review: **(A) code PRs written by agents** and
**(B) changes to the pipeline itself.** The project's own review gate, if it has one, is authoritative; this file is the principle.

## 1. Classification (both kinds)
| Class | Meaning | Effect |
|---|---|---|
| **Blocking** | Violates the brief/SPEC acceptance criteria or a listed invariant, **or** falls in a blocking group: money · secrets/private data · permissions · data loss/corruption · breaks behaviour that was correct before, and carries the three fields `scope` · `group` · `repro: run` (C7) | PR stays draft until fixed |
| **Deferred** | Real issue outside the blocking groups, found in rounds 2–3 in code not touched by the fix, or a blocker not reproducible on the exact head; any finding missing one of the three fields; `outside_brief`; edge cases outside the brief | Posted as a PR comment; the PR may pass but never auto-merges; shown on the merge card |
| **Backlog** | Outside the invariant list (pipeline reviews), or a case whose only effect is that a PR wrongly stays draft (**safe side**) | Logged, does not block |
| **Procedural** | Wording, formatting, outdated evidence lines | Fix if cheap; never a reason for another round on its own |

Rules (they restate nothing numeric; caps are in C7):
- The reviewer adds **no new criteria**: brief/SPEC + blocking groups (+ invariants for pipeline changes).
- Every blocker carries the three fields of C7; the machine checks them and downgrades anything else to deferred. No keyword filter
  decides blocking (a keyword list blocks harmless findings, for example because of `example.com`).
- Round 1 full scope; rounds 2–3 only (a) last round's blockers — fixed correctly? (b) new blockers caused by the new change. An unfixed
  old blocker always blocks. High-risk jobs (money/permissions): no scope lock, but out-of-group issues without reproduction are still deferred.
- Root-cause round: read-only diagnosis by a reasoning model → a model other than the reviewer fixes → full tests → review against all previous rounds' issues.
- 3 rounds with no fewer blockers → stop; look for the root cause (oversize PR, open spec, wrong design), do not patch case by case.
- Reuse a pass only if `git patch-id --verbatim` is unchanged and the default branch did not touch the PR's files.

## 2. Prompt — (A) agent code PR
```
You are the reviewer. You did not write or fix this code.
Job: <one line>. Brief: <path>. Diff: merge-base..HEAD <path>. Head: <sha>. Full test suite: green on <sha> (<machine/run id>).
STANDARD (complete — add nothing):
  1. Acceptance criteria from the brief: <list or path>
  2. Settled spec decisions quoted in the brief
  3. Blocking groups: MONEY · SECRETS/PRIVATE-DATA · PERMISSIONS · DATA-LOSS · REGRESSION
  4. Test rules (steps/3-code.md 3.3): label c1–c4
Round: <N>. Rounds ≥ 2: check only these previous blockers <list> and the newly changed diff <head-prev..HEAD>.
High-risk job: <true|false>.
Slice of a larger PR (pr.mode: slices only): first copy the line `REVIEW …` printed by slices.py. Judge only its range and files; earlier
slices are read-only reference. Join round: judge the listed files, and whether each linked test really runs through both ends.
Also read the diff for green-but-fake tests and docs promising what code does not return (steps/4-verify.md "Three failures").
First line (after the `REVIEW` line, if any): "VERDICT: PASS" or "VERDICT: FAIL".
Each blocker:
### BLOCKER-<n> [<criterion or group>] source=<previous_round|new_change|old_code> severe=<true|false>
File: <path:line>
Reproduce:
Command: <command run in your writable copy>
Expected: <…>
Actual: <real output>
Each deferred issue: ### DEFERRED-<n> <one paragraph, file:line>
```

## 3. Prompt — (B) pipeline change
Process: a reasoning model designs → a coding model writes → a different model reviews **against invariants written up front** →
the coordinator merges. Add no mechanism outside the invariant list; a new rule must replace an old gate. A scope question → stop and
ask the owner. One pipeline file is edited by one session at a time (claim it first). Each invariant has at least one test that runs for real (real script, temporary git repo),
never a test that greps the source for a string. A pre-commit refuses pipeline commits without a PASS record matching the staged content.
```
You are the reviewer. Change: <one sentence>. Diff: <path>. Owner's decision: <quote>.
INVARIANTS (fixed list for this change — review only against these):
  B0. (fixed for every change) Any new input this change reads (env var, JSON/YAML config, date/time, number, on/off flag,
      response from another machine or GitHub) that is malformed, wrongly typed or unreadable → the safe side (block / apply the rule),
      never pass. Choice-type inputs (model, machine, mode, flag) are validated against a CLOSED ALLOW LIST; anything else → safe default.
      (test: each new input has ≥ 1 malformed case — a date missing digits, "03" as a number, "false" as a string, empty string)
  B0b. (fixed) State shared by two writers is read-compared-written inside the same lock.
  B0c. (fixed) Removing or replacing a job migrates or cleans up the old job's data.
  B1. <…>   (test: <name>)
Block only on B0…Bn or the safety labels: [REGRESSION] breaks behaviour that was correct · [SECRET] leaks credentials ·
[MONEY-PERMISSION] touches money / permissions / real data outside scope. Anything else → BACKLOG.
Rounds ≥ 2: only whether last round's blockers are fixed + new blockers caused by the fix.
First line: "VERDICT: PASS" or "VERDICT: FAIL". Run commands in the copy; three non-empty lines per blocker:
### BLOCKER-<n> [B3]
Command: <…>
Expected: <…>
Actual: <real output>
### BACKLOG-<n>
<description>
```
Why B0 uses an allow list: a deny list ("model != reviewer") lets a value such as "bad model" slip through.
Why B0b and B0c are fixed: most repeat blockers in pipeline changes belong to these two groups.

## 4. Operating the review
- Review in a **writable copy** of exactly the staged / pushed content, network off, temp dir inside the copy; delete it afterwards.
- Scan the diff and the prompt for secrets before sending; on a hit, do not send.
- Content-filtered or malformed output → retry once with the same prompt; still failing → "reviewer missing", wait. Never swap reviewers silently.
- Record the verdict with a fingerprint of the reviewed content; the pre-commit (pipeline) or the merge bot (code PRs) refuses anything whose fingerprint does not match.
- Log review duration per round. A single round > ~20 min or ≥ 3 rounds on one change → propose splitting the change.
