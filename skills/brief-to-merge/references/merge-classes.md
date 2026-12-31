# Merge classes — grade A / grade B

Rule C8 in `SKILL.md`. The merge bot of the project applies this; the agent never marks ready, merges or deploys.
The bot's own path lists are authoritative; `sensitive_paths`, `auto_merge`, `chains` in `.brief-to-merge.yml` are a copy until the bot reads them.

## Grade A — auto-merge allowed (when `auto_merge.class_a` is on)
All must hold: within the PR cap (C3) · no sensitive paths (config / script / DB / permission / money) · not high-risk · no deferred
issues · targets the default branch · review PASS **on the exact head** · CI green **on the exact head** (except docs-only, below).
ONE rule covers three kinds of PR:
- (a) a single PR targeting the default branch;
- (b) a docs-only PR — no CI needed, but agent-rule files (`AGENTS.md`, `CLAUDE.md` and similar) stay grade B. A PR that changes tests
  still waits for green CI: tests are running code, and a broken test merged turns the default branch red and blocks every PR after it.
  Code helper / runner files inside test or docs folders are code: a PR with such a file is not docs-only;
- (c) a slice of a split chain — when the slice below lands **as the exact commit that was reviewed**, the job retargets the next slice
  to the default branch and evaluates it as an ordinary grade A PR. Landed as a different commit → block merge until the next slice passes re-review.
One flag turns all three on/off; hold a single PR with a hold command. Do not write a separate per-project chain-merge job.

## Grade B — a human clicks Merge
A closed list, path match including old names on rename → a merge card for the owner. Always grade B: money, high-risk, deferred issues,
spec documents, agent-rule files, DB changes, config / scripts / build files, PRs over the cap, every PR reviewed in slices
(`pr.mode: slices`), and anything touching
`.brief-to-merge.yml`, `skills/brief-to-merge/**`, `.claude/skills/**`, `.agents/skills/**`.
Why: without this closed list and CI on the exact head, a PR touching `package.json` / build config / scripts can auto-merge untested.

## Sensitive paths match real files only
Models, migrations, indexes, seeds, build config files — never a word in a folder name (e.g. "schema" in a shared data-validation
schema file, or a feature folder named "migration").

## DB changes stay grade B
Schema mistakes are the hardest to roll back. After measuring your own project, consider letting additive-only DB changes (new field/index, no rename or
delete) auto-merge. Chain card "merge the whole chain": the human clicks once on the grade B slice; grade A slices above it then auto-merge in order.

## Default branch moved during review
Accept when the default branch advanced only through merged PRs, touched none of this PR's files, and a trial merge is clean → still mark
ready + record the pass (the marker keeps the reviewed base SHA). Why: with small PRs merging continuously, passing PRs would
otherwise fall through a "base changed after review" check and get no merge card.

## Mechanics
- Merge by approving pinned to the commit + `gh pr merge --match-head-commit`; confirm MERGED and both parents in order.
- Pass marker on the PR: `head= base= round= job=` (+ `deferred=`).
- "Done" for chaining = the branch head on GitHub equals the reviewed commit (C12).
- Agent-written spec documents get CODEOWNERS so they never merge without the owner.

## Pre-merge checklist
- [ ] PASS marker on the **current head** (or matching patch-id and the default branch did not touch the PR's files).
- [ ] Full CI green **on the current head**, run by a test machine, status from the pinned App (docs-only exempt; PRs touching tests are not).
- [ ] PR size within the cap, re-measured on the final head. `pr.mode: slices`: `scripts/slices.py check` exits 0 on the final head
      instead (it re-measures each slice and proves no commit is outside a reviewed range), and the description has the slice table.
- [ ] No unreviewed deferred issues; no spec documents; no overlap with files the default branch changed since merge-base; GitHub `MERGEABLE`.
- [ ] Grade A/B from the closed list; money / high-risk / agent-rule files → human click.
- [ ] Security gate: no high-severity finding, no "could not review". Attacker-style security review before leaving draft runs
      read-only on a snapshot of the exact commit with secret files and customer data removed; two secret-scanning layers (review gate + security gate).
- [ ] Chains: the slice below is on the default branch as the exact reviewed commit → retarget and grade as a normal PR; landed as a
      different commit → block until re-review passes. DB slices: human click, then the grade A slices above follow.
