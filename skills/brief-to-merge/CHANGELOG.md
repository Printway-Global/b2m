# Changelog

## 0.2.4 — shorter menu commands

- The Claude Code menu now lists `/b2m:brief`, `/b2m:spec`, `/b2m:code`, `/b2m:verify` and `/b2m:update`.
- The old names are gone: `/b2m:b2m-<subcommand>` in the menu, and `/b2m-<subcommand>` when typed. Use `/b2m:<subcommand>` instead.
  `/b2m <subcommand>` works as before.

## 0.2.3 — first public release

Runs directly on Windows, without WSL:
- Every Python script starts through `scripts/run.ts` (`bun …/run.ts <script>.py`), the same command on macOS, Linux and Windows.
- File locks, UTF-8 text, line ends (CRLF or LF) and paths behave the same on the three systems (`scripts/b2m_common.py`).
- `scripts/app-check/` and `scripts/app-gate.py` have no Windows version yet: they stop with one sentence and exit code 2.
- `install.md` has a PowerShell path and an install from a zip file. `spec-review.py chars` counts the characters of a document.

What the kit contains:
- `/b2m` with the subcommands `brief`, `spec`, `code`, `verify` and `update`, also in the Claude Code menu as `/b2m:b2m-<subcommand>`.
- A spec gate with a review ledger (`scripts/spec-review.py`) and a task-graph analyzer (`scripts/analyze.ts`) that must pass before code.
- A pull-request size check, optional review slice by slice, and rules for which pull requests a person must merge.
- `scripts/app-check/` and `scripts/app-gate.py`: check a feature in the real app with Playwright and keep the evidence.
- Optional helpers: a step gate, a check for Vietnamese file names, a Claude Code status line.

Known limits:
- No job runner, test-machine pool or merge bot. `steps/operate.md`, `references/machines.md` and `references/merge-classes.md` only give the rules.
- `Mode: small` needs a reviewer from another vendor. With one vendor installed, use `Mode: full`.
- Tried on macOS and on one Windows 11 computer. On Windows: the install, and one small sample project from `brief` through `spec` and `code` to `verify`, with
  Claude alone and without GitHub, so opening pull requests there has not been tried. Linux and WSL have not been tried from start to end.
