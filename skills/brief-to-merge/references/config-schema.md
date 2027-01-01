# `.brief-to-merge.yml` — schema and safe defaults

One file at the root of the project repo. Create it from the sample below, then run `scripts/check-config.py` from the machine's install and in CI.
**This file and `scripts/check-config.py` are the one place where default numbers are declared** (C10); the script's
`DEFAULTS` table is the executable copy; change both together.

```yaml
kit:      { version: "0.2.4", sha256: "<64 hex>", commit: "<40 hex of the tag>", draft: false }
project:  { name: my-app, default_branch: main, output_language: en }
docs:     { specs: docs/product, prd_srs: docs/product, decisions: docs/decisions, max_chars: 240000 }   # layout: references/repo-layout.md
pr:       { max_lines: 800, mode: chain, max_slices: 4 }
review:   { max_rounds: 4, root_cause_after_round: 2, gate_reads_slices: false }
test:     { command: "pnpm run ci", ci_required: true, runs_on: test }      # runs_on: test | code
sensitive_paths:            # copy of the merge bot's own lists; the merge bot wins until it reads this file
  config: []
  scripts: []
  db: []
  permissions: []
  money: []
  agent_rules: []
auto_merge: { class_a: false }
dispatch: { keep_busy: false, idle_call_minutes: 10, idle_owner_minutes: 30, min_ready_tasks: 5 }   # steps/operate.md
# gates: { since: "<40 hex>", steps: off }   # optional, scripts/step-gate.py
chains: []
models:
  vendors: [claude, codex]            # closed list: claude | codex | gemini
  orchestrator: opus
  planner: opus
  writer: terra
  writer_fallback: opus              # none where Opus reviews (references/models.md)
  fixer: sol
  reviewer: astra
  root_cause: fable
  docs_council: [astra, fable]
machines:
  split_code_test: true
  list:
    - { id: code-1, role: code, slots: 4, agents: [claude, codex] }
    - { id: test-1, role: test, slots: 2 }
```

| Field | Type · default when missing · result when malformed | Read by |
|---|---|---|
| `kit.version` | semver `X.Y.Z`, must equal the installed kit's `VERSION` · missing/malformed → error; a dispatcher must not dispatch on the new kit | dispatcher, runner, install |
| `kit.sha256` | 64 lowercase hex, must equal `scripts/kit-hash.py` of the installed tree · missing/malformed/mismatch → error | dispatcher, runner, install |
| `kit.commit` | 40 hex (commit of the tag) · optional; malformed → error | install, audit |
| `kit.draft` | boolean · missing → `false`; wrong type, including an explicit `null` / `~` → treated as `true` (not dispatchable) + error; a reinstall keeps the project's value | dispatcher |
| `project.name` | non-empty string · missing → error | all |
| `project.default_branch` | non-empty string · missing → `main` | all |
| `project.output_language` | short language tag (`en`, `vi`, …) · missing → `en`; malformed → `en` + error | steps 0–4 |
| `docs.specs`, `docs.prd_srs`, `docs.decisions` | **English names only** (check-config tells you to rename otherwise): relative path matching `[A-Za-z0-9._-]` segments joined by `/`, no `.` / `..` segment · key missing → `docs/product`, `docs/product`, `docs/decisions` (the standard layout, `references/repo-layout.md`; older repos keep their own paths under the same keys); present but null, empty, another type or other characters → error, no new group dispatched | skill, dispatcher, review gate |
| `docs.max_chars` | positive integer · missing → 240000; malformed (`"03"`, 0, string, bool) → 240000 + error | `steps/1-spec.md` A12 |
| `pr.max_lines` | positive integer · missing → 800; malformed → 800 + error | `scripts/measure-pr.py`, C3 |
| `pr.mode` | `chain` \| `slices` · missing → chain; any other value or `slices` without `review.gate_reads_slices: true` → chain + error | C3, `scripts/slices.py` |
| `pr.max_slices` | positive integer · missing → 4; malformed (including `null`) → 4 + error, and `scripts/slices.py` refuses to run | `scripts/slices.py` |
| `review.max_rounds` | positive integer · missing → 4; malformed → 4 + error | C7 (the runner keeps its own number) |
| `review.root_cause_after_round` | positive integer < `max_rounds` · missing → 2; malformed → 2 + error | C7, `steps/3-code.md` 3.6 |
| `review.gate_reads_slices` | boolean · missing → false; wrong type → false + error. Set to `true` if the project's review and merge gates read `slices.json` and review by slice, or if the project has no separate gate and uses the kit's `scripts/slices.py` | `scripts/check-config.py`, C3 |
| `test.command` | non-empty string · missing → error | runner, CI |
| `test.ci_required` | boolean · missing → `true`; wrong type → `true` + error | merge rules |
| `test.runs_on` | `test` \| `code` · missing → `test`; other → `test` + error | runner |
| `sensitive_paths.*` | groups `config`, `scripts`, `db`, `permissions`, `money`, `agent_rules`; lists of regular expressions (`(?i)` for case-insensitive) · install writes the patterns of the merge rules in use; missing → `[]`; unknown group or non-compiling pattern → error | merge bot (handover), C8 |
| `auto_merge.class_a` | boolean · missing → `false`; wrong type → `false` + error | merge bot |
| `dispatch` | mapping of the four keys below · missing → the rule is off; `null`, another type or an unknown key → error. Any error in this group also sets `keep_busy` to false | dispatching session |
| `dispatch.keep_busy` | boolean · missing → false; wrong type → false + error. `true` turns on "Keeping code machines busy" | `steps/operate.md`, dispatching session |
| `dispatch.idle_call_minutes` | positive integer · missing → 10; malformed (including `null`) → 10 + error | same; no effect while `keep_busy` is false |
| `dispatch.idle_owner_minutes` | positive integer > `idle_call_minutes` · missing → 30; malformed (including `null`) → 30 + error; not greater → both minutes fall back to their defaults + error | same |
| `dispatch.min_ready_tasks` | positive integer · missing → 5; malformed (including `null`) → 5 + error | same |
| `gates.since` | 40 hex (commit of the default branch when the step gate was turned on), quoted when it is all digits · missing → every feature counts as new; malformed (including `null`) or an unknown key in `gates` → error | `scripts/step-gate.py`: a feature folder that existed at that commit needs no step 1 input table |
| `gates.steps` | `off`, `warn` or `block` · missing → `off`; anything else → `off` + error | keep `off`: the hooks that read it are not part of this release |
| `chains` | list · missing → `[]`; other type → `[]` + error | merge bot |
| `models.vendors` | non-empty subset of `claude, codex, gemini` · missing → `[claude]`; unknown entry → error | install, `references/models.md` |
| `models.<role>` | alias of `references/models.md` from an installed vendor · missing → default row; outside the list or vendor → default row + error | skill, dispatcher, council |
| `models.reviewer` | as above, and ≠ `writer`, ≠ `writer_fallback`, ≠ `fixer` (C5); not a Gemini alias when another vendor is installed · violation → error | review gate |
| `models.docs_council` | list of installed aliases, no duplicates, ≥ 2 vendors when ≥ 2 are installed · violation → default row + error | spec gate |
| `machines.split_code_test` | boolean · wrong type → error | install, dispatcher |
| `machines.list[]` | `id` non-empty string (unique), `role` `code`\|`test`\|`both`, `slots` integer ≥ 1, `agents` ⊆ `models.vendors` · any malformed entry → error, not dispatchable | install, dispatcher |

The default check assumes the machine-level install of `install.md`. `--links` is only for checking old installs that still live inside the repo.
`check-config.py` checks that `kit.version` and `kit.sha256` match the skill tree in the repo only with `--links`.
`--no-links` is still accepted for compatibility with old commands. Add `--ping` to check the model aliases of `references/models.md`.

Exit codes: `0` valid · `1` one or more errors (each printed with the safe value that applies) · `2` file missing or not parseable.
`--print-effective` prints the effective configuration (defaults and safe values applied) as JSON.

Hard rule for merging: a PR touching `.brief-to-merge.yml`, `skills/brief-to-merge/**`, `.claude/skills/**` or `.agents/skills/**` is
never auto-merged; it goes to the owner's merge click (`references/merge-classes.md`). Infrastructure reads this file at a pinned commit
on GitHub, never from a worktree an agent can edit.
