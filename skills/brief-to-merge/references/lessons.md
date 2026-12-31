# Field lessons — why the rules exist

Common failure patterns when agents write code, and the rule that prevents each. The rules live in `SKILL.md` and the step files.

| # | Failure pattern | Rule |
|---|---|---|
| 1 | An agent read the repo's pre-push hook, assumed pushing runs the full suite, and stopped without pushing | Fix a repeated mistake in the runner's shared instruction, not per brief (C11, `steps/3-code.md` 3.10) |
| 2 | The CI log sent to the agent lost the failing test names, then a filter missed them because of ANSI colours | Strip ANSI first, match bytewise, test a log filter on a real log |
| 3 | A PR passed review, but the default branch moved meanwhile and no merge card appeared | `references/merge-classes.md` "Default branch moved during review" |
| 4 | The PR cap lived in several places and each change missed some | One definition, one place (C10); one counting script (C3) |
| 5 | Very large PRs do not converge in review; open spec questions block jobs | C1–C4 |
| 6 | A reviewer fixed the code and then reviewed its own fix | C5; closed allow lists for choice inputs |
| 7 | Attacker-style review with unbounded edge cases kept finding new cases every round | Invariants written before coding (`references/review-invariants.md`) |
| 8 | A flaky test blocked the merge gate for nothing | `SKILL.md` "When stuck"; fake clocks, fewer slots on overloaded machines |
| 9 | Fix rounds repaired the single case and left the mechanism broken | FIX THE ROOT instruction (`steps/3-code.md` 3.6) |
| 10 | A read-only reviewer could not run tests | Review in a writable copy, network off |
| 11 | A code machine ran the full suite while other jobs ran → timeouts, false red | C6 |
| 12 | Auto-merge accepted a PR that touched build config and scripts | Closed grade A/B list + CI on the exact head (C8) |
| 13 | A model setting silently ran another model with exit 0 | Ping every model on every machine |
| 14 | Reviewer output was content-filtered or broken JSON | Retry exactly once, then "reviewer missing" (C5) |
| 15 | An agent bypassed a hook after a false positive | Bypass flags banned (C9), hard gate on GitHub |
| 16 | "Done" was inferred from logs on the code machine | C12 |
| 17 | Two sessions edited the same pipeline file | Claim files before editing |
| 18 | A dispatching session waited for a person while machines stood idle | Opt-in `dispatch.keep_busy` (`steps/operate.md`) |
