# Models — roles, closed alias list, defaults by vendor

Real model names live only in this file. `.brief-to-merge.yml` uses the aliases below; `scripts/check-config.py` accepts nothing
else, and an alias outside the list (or from a vendor not in `models.vendors`) falls back to the default row for the installed vendors.
Rule C5 holds in every row: the reviewer differs from the writer and the fixer and never reviews its own fix.

## Roles (`models.*` keys)
| Key | Does |
|---|---|
| `orchestrator` | Runs the steps, dispatches agents, writes briefs and invariants |
| `planner` | Writes BRIEF / PRD / SRS / SPEC / task graph (strong model) |
| `writer` | Writes code in jobs and step-3 specialists |
| `writer_fallback` | Writes code when the writer is out of quota or its account fails |
| `fixer` | Fixes after the root-cause diagnosis (never the reviewer) |
| `reviewer` | Reviews code PRs (one reviewer, one gate) |
| `root_cause` | Read-only diagnosis: STATUS / ROOT CAUSE / PLAN / RISKS with `file:line` |
| `docs_council` | Document reviewers for the spec gate (two vendors, both must pass) |

## Closed alias list
| Alias | Vendor | Model | Call |
|---|---|---|---|
| `opus` | claude | Claude Opus 5.5 | Claude Code `--model opus` |
| `sonnet` | claude | Claude Sonnet 5.5 | Claude Code `--model sonnet` |
| `fable` | claude | Claude Fable (reasoning) | Claude Code `--model fable` |
| `terra` | codex | GPT-6.1 Terra | `codex exec -m gpt-6.1-terra` |
| `sol` | codex | GPT-6.2 Sol | `codex exec -m gpt-6.2-sol` |
| `astra` | codex | GPT-6.2 Astra | `codex exec -m gpt-6.2-astra` |
| `argon` | gemini | Gemini 4 Argon | Antigravity CLI, model `gemini-4-argon-high` |
| `neon` | gemini | Gemini 4 Neon | Antigravity CLI, model `gemini-4-neon-high` |

## Default table by installed vendors
| Vendors | Orchestrate / plan / docs | Code (`writer`) | Fix | Review PR | Root cause | Status |
|---|---|---|---|---|---|---|
| claude | opus | sonnet | sonnet | opus (or fable) | fable | default |
| codex | astra | terra | sol | astra | astra | default |
| gemini | argon | neon | neon | argon | argon | default |
| claude + codex | opus | terra (or sol) | sol | astra | fable at round 2 | default |
| claude + gemini | opus | sonnet | sonnet | **opus** — Gemini does not review PRs | fable | default |
| codex + gemini | astra | terra | sol | astra | argon | default |
| claude + codex + gemini | opus | terra (fallback opus) | sol | astra | fable at round 2 | default; docs council Codex + Fable + Argon |

- `writer_fallback` defaults to `opus` when Codex writes and Claude is installed (replaces Sol / Sonnet as fallback). Where Opus is the reviewer (claude, claude + gemini) there is no fallback writer: Opus would review its own code (C5), so a
  writer out of quota ends the job Blocked. `check-config.py` rejects a reviewer equal to the writer, writer fallback or fixer.
- Gemini reviews PRs only when it is the only vendor; with any other vendor installed a Gemini reviewer is rejected.
- `docs_council`: no duplicates; with two or more vendors installed it must span at least two vendors (S3).
  Without Claude leave `writer_fallback` unset; a writer out of quota ends the job Blocked.
- `root_cause` unavailable (quota) → `opus`. Reviewer content-filtered or malformed → retry once, then "reviewer missing" (C5).
- `docs_council`: the strongest reviewer of each installed vendor — `astra` (codex), `fable` (claude), `argon` (gemini, third judge).
  Both of the first two must pass. With a single vendor there is no cross-vendor review: say so in `README.md`, and the owner reads the SPEC.
- `review.root_cause_after_round` (yml): the diagnosis runs before the next round once that many rounds failed with new blockers.
  Default: round 2.

## Calling Codex from scripts
Prefer `CODEX_BIN` when it is set. Otherwise find `codex` with `command -v codex` (macOS, Linux, and Git Bash on Windows). Check that the CLI is ≥ 0.175.0
before using it. Always pass the model explicitly with `-m` and close stdin with `< /dev/null` for every `codex exec` command.
Codex can hang while stdin stays open. In Python use `stdin=subprocess.DEVNULL`.
```bash
CODEX="${CODEX_BIN:-$(command -v codex)}"
[ -n "$CODEX" ] || { echo "codex is not in PATH; set CODEX_BIN"; exit 1; }
if ! "$CODEX" --version < /dev/null | awk '
  $2 ~ /^[0-9]+\.[0-9]+\.[0-9]+/ {
    split($2, version, ".")
    supported = (version[1] > 0 || version[2] >= 175)
  }
  END { exit !supported }
'; then
  echo "Codex CLI ≥ 0.175.0 is required"
  exit 1
fi
"$CODEX" exec -m gpt-6.1-terra -c model_reasoning_effort=high \
  -s workspace-write -c sandbox_workspace_write.network_access=true "<prompt>" < /dev/null
```

## Checking the models on a working machine

`bun scripts/run.ts check-config.py --repo <repo> --ping` calls every alias of the effective configuration (default roles included), each alias
once, with stdin closed and its own timeout. It uses `codex exec -m`, `claude -p --model` or `agy -p … --model … --mode plan`
according to the alias table. The variables `CODEX_BIN`, `CLAUDE_BIN`, `AGY_BIN` accept the path of an executable, including a fake script for offline tests.
An alias is callable when the CLI exits 0 and its whole stdout, with whitespace trimmed at both ends, is `OK` or `OK.`, ignoring case.

On an error the command exits 1, reports the failing alias and tries the aliases not yet called in Default table by installed vendors. It suggests the row with the most
vendors among the rows whose aliases can all be called. The configuration changes only when the operator updates `.brief-to-merge.yml`.

## Changing a model
Ping the new name on every machine and read the actual model in the output. Why: an allowed-models setting can silently run model B
when model A was requested, with exit code 0. Validate choice-type inputs against this closed list; never a deny list
(a "not the reviewer" check lets the value "bad model" through).
