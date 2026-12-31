# Stack profiles — shared by steps 0 to 4

Every step reads this file during its codebase scan, picks EXACTLY ONE profile by its detection signs, and uses that profile's
commands and conventions instead of generic JavaScript defaults. No profile matches → the generic profile. A project may add its own
profile in its agent instructions file; that file wins for its repo.

## Safety rules (every profile, every agent — rule C9)
1. The pipeline NEVER deploys: no deploy script, no `ssh` into production to edit / migrate / restart, no framework update command on
   a server. Deploying is the owner's decision, done by hand after reading `VERIFY.md`.
2. Never run tests, migrations, seeds or data-writing scripts against a production site or database. Only the test environment declared
   in the profile or the project's instructions. No test environment → behave as `--no-run`, write "real tests not run" in the report,
   never build an environment on a server yourself.
3. Never commit secret files (`*credentials*`, `.env*`, `auth.json`); read the repo's `.gitignore`.
4. Pushing to GitHub is allowed (it does not deploy) — only to feature branches, never to the default branch.

## Profile — Frappe / ERPNext app
Detection: `apps/*/hooks.py` + `apps/frappe` / `apps/erpnext` (often submodules), or `pyproject.toml` declaring `frappe`. Read the repo's
agent instructions file first (server and deploy rules).
Code boundary: edit ONLY your own app `apps/<your_app>/`. `apps/frappe` and `apps/erpnext` are pinned to the production commit and are
read-only patterns. Change core behaviour through `override_doctype_class`, `doc_events`, `override_whitelisted_methods`, Custom
Field / Property Setter fixtures in `hooks.py`. Assets behind a long-lived CDN cache must use hashed bundles (`*.bundle.css|js`).

| SPEC section | In Frappe |
|---|---|
| Data model | DocType (`<module>/doctype/<name>/<name>.json` + `.py` controller), Child Table, Custom Field on existing ERPNext DocTypes |
| API | `@frappe.whitelist()` methods (`/api/method/<app>.<path>`), generated REST `/api/resource/<DocType>` |
| Business logic | controller hooks (`validate`, `before_submit`, `on_submit`, `on_cancel`), `doc_events` in `hooks.py` |
| Background jobs | `scheduler_events` in `hooks.py`, `frappe.enqueue` |
| Frontend | form script `<name>.js`, list view `<name>_list.js`, Page, Workspace, Script / Query Report |
| Permissions | Role + DocPerm in the DocType JSON, User Permission, `has_permission` hook |
| Migration | patch in `<app>/patches/` + a line in `patches.txt` (`[pre_model_sync]` / `[post_model_sync]`); DocType JSON applies on `bench migrate` |
| Accounting | NEVER write ledger entries by hand — go through ERPNext vouchers (Journal Entry, Payment Entry, Sales/Purchase Invoice) |

Conventions: tests `test_<doctype>.py` next to the controller, base class copied from a pattern file of the installed version (never
guessed). Module docs go in a module sub-folder; never overwrite system-level PRD/SRS. A system-level SRS may use `UC-NN` / `BR-NN`
ids; module SRS uses `FR-XX-NNN` and traces back. Tasks never have an `output_file` inside `apps/frappe/` or `apps/erpnext/` (a core
edit is overwritten on update): a new DocType is one task creating `.json` + `.py` (+ `.js`); a migration is a patch + its `patches.txt` line.
Migration patches only run when the owner deploys; agents never run them on production. Controllers never call `frappe.db.commit()`
(the request commits). Audit through `track_changes` / Version rather than a hand-written log.
Checks:
```bash
python3 -m compileall -q apps/<your_app>/<your_app>                       # static, always; on Windows write `py -3` for python3
for f in $(git ls-files 'apps/<your_app>/**/doctype/*/*.json'); do python3 -m json.tool "$f" >/dev/null || echo "bad JSON: $f"; done
(command -v ruff >/dev/null && ruff check apps/<your_app>) || true
[ -n "$ERP_TEST_CMD" ] && eval "$ERP_TEST_CMD"   # real tests ONLY on a test site; empty → skip and write "real tests not run"
```
`ERP_TEST_CMD` is set by the owner per machine (e.g. `bench --site <test-site> run-tests --app <your_app>` on a local bench).
Machines without a test bench run static checks only. Without it, QA returns `PASS` with `tests_run: 0`, `test_source: "static-only"`
and a note — never `FAIL` for a missing environment; those tasks are listed so step 4 keeps them yellow.

## Profile — pnpm + Turborepo TypeScript monorepo
Detection: `pnpm-workspace.yaml` + `turbo.json`. Read the repo's agent instructions files first.
Runner `pnpm` only (not yarn/npm/bun) at the Node version the repo pins. Build check: `pnpm typecheck && pnpm lint && pnpm build && pnpm test:unit`
— the unit-test runner does not typecheck, so always typecheck + build, not only tests. Per-package tests: `pnpm --filter <pkg> test`.
Integration tests need the dev database the repo documents; unavailable → state that they were skipped. Module docs under the repo's
docs folder unless its instructions say otherwise. Design tokens / styles: follow the repo's UI package.

## Profile — generic
Detect by lockfile: `pnpm-lock.yaml` → pnpm, `bun.lock(b)` → bun, `yarn.lock` → yarn, else npm; `pyproject.toml` / `requirements.txt` →
pytest; `go.mod` → `go test ./...`; `Cargo.toml` → `cargo test`. Run typecheck → lint → build → test from the scripts the repo defines.
