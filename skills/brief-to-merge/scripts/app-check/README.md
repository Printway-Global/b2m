Usage: `node app-check.ts run --flows flows.yaml [--mode solo|sandbox] [--base-url URL] [--out DIR] [--only id1,id2] [--smoke] [--pr <n>] [--publish]` · publish evidence: `node app-check.ts publish --report <dir> [--pr <n>] [--dry-run] [--post]` · scaffold: `node app-check.ts init --feature-map docs/FEATURE_MAP.md --out flows.yaml` · validate: `node app-check.ts check --flows flows.yaml` (`bun` works too). Exit codes: **0** all flows passed · **1** a flow failed · **2** configuration/environment error.

# app-check — self-verification in the real app

Part of step 4 Phase 7 (`steps/4-verify.md`). The agent **opens the real app with Playwright**, walks the acceptance flows taken from
the SPEC, takes a screenshot per step, records video + trace on failure, writes `report.md` (flow table — pass/fail — evidence) +
`report.json`, and attaches the evidence to the PR. After a deploy: run the `smoke` flows; red → report. Works for any web repo.
No model calls, no external services.

## Install
- macOS or Linux (also WSL). On Windows `app-check.ts` and `app-gate.py` stop with exit 2 and check nothing.
- Node ≥ 22.18 (strips TypeScript types, no build) or Bun.
- Playwright package: looked up as `playwright` / `@playwright/test` in `node_modules` of the **current directory** (the target repo).
  Not there → `npm i -D playwright`, or point `APP_CHECK_PLAYWRIGHT=<path>/node_modules/playwright`.
- Browser: `npx playwright install chromium` (plus `ffmpeg` for video; without it the run continues and says "no video").
  Package and browser versions must match; another Chromium build → `APP_CHECK_CHROMIUM=<chrome executable>`.

## Flow file (`flows.yaml` or `.json`)
```yaml
baseUrl: "http://localhost:3000"          # solo mode; sandbox takes --base-url / APP_CHECK_BASE_URL / sandboxUrl
sandboxUrl: "https://app-sandbox.example.com"
allowHosts: ["app-sandbox.example.com"]   # when set, an unknown host is refused BEFORE a password is sent (exit 2)
env: [APP_CHECK_USER, APP_CHECK_PASSWORD] # variable NAMES only; values come from the shell, never the file
mask: [".account-email"]                  # selectors blacked out in screenshots (fields filled from env are always masked)
timeout: 10000                            # ms per step (override per step with timeout:)
login:                                    # runs at the start of each flow (a flow with login: false skips it)
  - goto: "/login"
  - fill: "#email"
    env: APP_CHECK_USER
  - fill: "#password"
    env: APP_CHECK_PASSWORD
  - click: "button[type=submit]"
flows:
  - id: article-detail
    desc: "Open an article's detail page from the list"
    criteria: ["FR-AR-002: click a row → the detail page shows the article title"]   # quoted from the SPEC
    smoke: true                           # included in --smoke after deploy (prefer read-only flows)
    steps:
      - goto: "/articles"
      - click: "table tbody tr >> nth=0"
      - expect-url: "/\\/articles\\/\\d+$/"   # string = contains; /regex/ = regular expression
      - expect-text: "h1"
        text: "Article"
        shot: true                        # screenshot after this step
      - expect-visible: "[data-testid=article-tabs]"
      - screenshot: article-detail
  - id: monthly-report
    desc: "See the monthly report"
    criteria: ["FR-RP-001: an editor sees the monthly report table"]
    skip: "test account has no editor role yet"   # skipped with a reason, never by bypassing permissions
    steps:
      - goto: "/reports/monthly"
```
Actions: `goto` · `click` · `fill` (+ `value` or `env`) · `expect-visible` · `expect-text` (+ `text`) · `expect-url` · `screenshot`.
Per-step options: `name`, `timeout`, `shot`. The YAML reader is minimal: block maps/lists, one-line `"..."` strings, `[a, b]` lists;
**a selector containing `#` must be quoted** (otherwise it becomes a comment). Any remaining `TODO` → the command refuses (exit 2).

## Procedure
1. **Scaffold:** `node app-check.ts init --feature-map docs/FEATURE_MAP.md` reads a table with a path/route column (+ FR, title columns
   when present), one flow per screen; dynamic routes (`:id`) and criteria are left as `TODO` for the agent to fill from the SPEC.
2. **Solo (code machine):** run the app on localhost, then `APP_CHECK_USER=... APP_CHECK_PASSWORD=... node app-check.ts run --flows flows.yaml`.
   Solo accepts only localhost / `file://`.
3. **Sandbox:** `node app-check.ts run --mode sandbox --base-url https://<sandbox> --flows flows.yaml`. Never production
   (except `--smoke` with read-only flows, below).
4. Results in `.app-check/<timestamp>/` (or `--out`): `report.md`, `report.json`, `<flow>/NN-*.png`; failing flows add `video.webm` +
   `trace.zip`. Passing flows keep no video.

## Publishing evidence (a private shared place + links on the PR)
Run inside the project repo: `node app-check.ts publish --report .app-check/<run> --pr <n>` (or `run ... --pr <n> --publish`).
- **Shared place** = orphan branch `app-check-evidence` (change with `--evidence-branch`) in the project's own private repo; files under
  `pr-<n>/<run-id>/` (no `--pr` → `<current branch>/<run-id>/`; run-id defaults to the report folder name, `--run-id` to change; duplicates refused).
- Only `report.md`, `report.json`, `.png` screenshots and `.webm` videos are pushed. The commit is built with a temporary index: **no checkout,
  no change to the current branch/worktree**; normal push (never force); the branch is created orphan if missing; rejected because the branch just moved → retry ≤ 3 times.
- **Refused (exit 2, nothing pushed)** when: a trace/`.zip` or unknown file type is present · a file > 20 MB · `report.md`, `report.json` or the PR comment still
  contains suspected secrets (re-running `maskSensitive` still changes it; pass `--flows flows.yaml` or `--flows-dir DIR` to scan values of the declared login variables too) ·
  the repo is **PUBLIC** or visibility cannot be checked (`gh repo view --json visibility`; no `gh` / not logged in = unknown) — unless `--allow-public`.
- Writes `pr-comment.md` next to the report: flow table — pass/fail — links `https://github.com/<owner>/<repo>/blob/<branch>/<path>?raw=1`
  (owner/repo from `git remote get-url origin`; non-GitHub remote → `--repo owner/repo`). By default it only **prints** the content and the
  `gh pr comment <n> --repo ... --body-file ...` command; `--post` calls `gh` itself. `--dry-run`: all checks (files, secrets, private) without pushing.
- **Trace warning:** `trace.zip` may contain cookies/session data → **never pushed**, never attached; view it locally with `npx playwright show-trace`.
  Links open only for people with repo access; screenshots may still show data → run on test data only.

## `.app-check.yml` and the merge gate

Put the v1 configuration at the project root. The merge gate reads the version on the PR base branch. Use
`node app-check.ts check-config [--file .app-check.yml]` to validate a local copy. It checks the configuration shape
and glob syntax without opening the feature map or the flows directory.

```yaml
version: 1
enforce: "warn"
feature_map: "docs/FEATURE_MAP.md"
flows_dir: "apps/web/e2e/flows"
unmapped: "all"
ui_paths:
  - "apps/web/src/**"
exclude:
  - "**/*.test.ts"
build: "pnpm --filter @acme/web build"
start: "pnpm --filter @acme/web preview"
base_url: "http://localhost:3005"
ready_timeout_s: 120
```

Pass `--flows-dir apps/web/e2e/flows` in place of `--flows` to `check`, `run` or `publish`. Each immediate
`*.yaml` file supplies its own login, environment variable names, masks and timeout. Flow IDs must be unique across
the directory. For `run`, all files must resolve to the same base URL. Use `--base-url` to set it explicitly.
In wave 1, `run` and `publish` take the flows location from the command line.

Give each flow a `route` that exactly matches its screen route in the feature map. The published `report.json`
records `schemaVersion: 2`, that unchanged route when present, the full 40-character Git `sha` when available,
and `treeClean`. A dirty tree still allows running and publishing. Its report and PR comment warn that it cannot
serve as evidence for the PR head. Output under `.app-check/` or the selected `--out` directory is ignored by
the initial Git status check.

## app-gate

```sh
bun scripts/run.ts app-gate.py check --repo acme/app --pr 7 \
  --head aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa --json
```

The gate uses read-only `gh api` calls and can run without checking out the project.
It verifies the PR head and resolves the current tip of the PR base branch to one SHA.
Use `--base REF` to override the branch. A PR that changes `.app-check.yml` uses the
configuration at that base SHA. The feature map combines the base mappings with
additions from the PR. If the head map is missing or lacks a readable table, the gate
uses the base map and adds a note. A changed UI file can require evidence for several screens.

The gate reads `pr-N/*/report.json` from `app-check-evidence`. It uses schema 2 and 3 reports
for the requested head with `treeClean: true`. Each flow's latest result takes
precedence, ordered by `startedAt` and then run name. Each required screen needs a
passing flow with the matching route. Any latest failed flow blocks the PR.

The gate reads the feature map from the table whose headers include `Screen path` and `Code folder`
(Vietnamese: `Đường dẫn màn hình` and `Thư mục code`); a code folder cell may list several paths separated by `<br>`.

For changed UI files without a screen mapping, `unmapped: all` requires passing
results for the non-skipped flows in the base directory. With zero base flows the gate
applies `any`, which requires at least one passing flow. In YAML read by the gate,
double-quoted strings support only the escapes `\"` and `\\`.

Exit 0 means pass, skip, or a would-be block under `enforce: warn`. A missing base
configuration or a PR without changed UI files produces a skip. Exit 1 means block
under `enforce: block`. Exit 2 means invalid arguments, configuration, or a gate
error, including in warn mode. With `--json`, stdout contains one result object
and stderr carries the human-readable explanation. A warn-mode block keeps
`verdict: "block"` and `would_block: true`.

**Limits (wave 1).** The merge gate catches missing app-check runs. The code-writing machine creates the evidence
and the evidence branch can still be written directly, so forged reports can pass. Wave 2 can require signed evidence from a dedicated runner.

## After deploy (smoke)
`node app-check.ts run --mode sandbox --base-url <just-deployed URL> --flows flows.yaml --smoke --out <dir>` runs only `smoke: true` flows.
Exit 1 → the script prints a `SMOKE` red line per failing flow; the deploy job reports to the owner with `report.md` (sending the message
is the deploy job's work, not this script's).

## Security
- Login values are read only from env; report/log mask every env value, emails, phone numbers, JWTs, `Bearer ...`, `token=`/`password=`/`cookie`,
  and long key-like strings (`maskSensitive` in `lib.ts`, tested).
- Tracing starts only after the step following the last secret fill (usually the login click), and secret values left in inputs are
  cleared before it starts — a real-run test checks that the trace contains no password.
- Screenshots: env-filled fields and `mask` selectors are blacked out. Screens may still show real data → sandboxes use test data.

## Runner (wave 2)

Use Node 22.18 or later. Install Playwright and Chromium separately from the target repository and point
`APP_CHECK_PLAYWRIGHT` at the absolute path to that installation.

```sh
node app-check.ts runner --repo https://github.com/acme/app.git --pr 7 \
  --head "$HEAD_SHA" --base main --out ./app-check-result
```

For a Git URL outside GitHub, supply `--slug OWNER/REPO`. Choose `--out`, `--publish`, or both.
Publishing uses the runner's Git credentials and verifies repository visibility with `gh`.
Use `--publish --post` to post the evidence links to the PR. The other publish options are
`--evidence-branch`, `--run-id`, `--allow-public`, and `--dry-run`. Use `--only` to select flow IDs
and `--runner-id` to identify the runner in the report. `--work-root` sets the parent for temporary
work and `--keep-work` retains the checkout and local logs.

The runner fetches the PR head and the named base branch. It uses `.app-check.yml` and the
`*.yaml` flow files from base, then builds and starts the app from the requested head.
Base configuration requires `start` and a loopback HTTP(S) `base_url` with a free port.
Build must leave tracked files unchanged. The stack receives `PATH HOME USER LOGNAME SHELL LANG
LC_* TMPDIR TZ`, `CI=1`, and variable names in `stack_env`. Flow variables and names starting
with `GH_`, `GITHUB_`, `SSH_`, or `APP_CHECK_` are forbidden in `stack_env`. Use
`stack_env` only for variables the PR code may read.

Clone, build, readiness, and flows default to 600, 1800, 120, and 1800 seconds.
Base can set `build_timeout_s` and `flows_timeout_s` to integers from 1 to 86400 seconds.
`ready_timeout_s` accepts a positive integer under JavaScript `Number.isInteger` or `null` to use the default.
The flags `--clone-timeout`, `--build-timeout`, `--ready-timeout`, and `--flows-timeout`
take precedence. The last stdout line is `RUNNER_RESULT` followed by JSON.
Exit codes are 0 for pass, 1 for failed flows, 2 for runner errors, and 3 for timeout.
Build and readiness timeouts produce no report. A flows timeout preserves the partial report
and publishes it when requested.

For a TOTP login, declare the secret variable under `env` and use `totp: VARIABLE_NAME`
on a `fill` step. The value can be a base32 secret or an `otpauth://totp/` URI.
The same step works with `run`. The runner records schema 3. Update the app-gate installation
before adding runner configuration keys to a target repository.

### Per-run login values and TOTP clock offset

Upgrade `app-gate.py` before adding these keys to BASE's `.app-check.yml`.

```yaml
run_env_file: ".local/app-check.env"
run_env: [TEST_PASSWORD, TEST_TOTP_SEED]
totp_offset_env: TEST_CLOCK_OFFSET
```

Declare the flow's login names in its `env` as usual. The stack must finish writing the file
before it opens the port. Use mode `0640` and the shared group when the stack and runner use
different accounts, or mode `0600` for the same account. Use a checkout-relative path with at least
one slash and only characters from `[A-Za-z0-9._/-]`. Empty segments, `.`, `..`, and `.git`
in any case are forbidden. The runner reads the path once after readiness. It requires an untracked UTF-8 regular file
of at most 4096 bytes, with no symlinks or hard links. It checks directory and file identities and
the resolved path around the read. Node has no directory-relative `openat` API, so these path
checks cannot rule out every transient parent replacement. The stack can also mutate file
contents while the runner reads them.

Write one literal `NAME=value` assignment per line with LF separators, including exactly the
names in `run_env` and the optional `totp_offset_env`. Use names matching `[A-Z_][A-Z0-9_]*`.
Values for `run_env` need at least eight
characters. File values take precedence over shell values and stay in the runner.
Build, start, and cleanup output goes to local logs with mode `0600` under `logs/`
(`private/logs/` with stack wrappers). Build exit errors include the last 20 lines
with known secrets redacted. On a start failure before the runner reads and validates
`run_env_file`, it withholds the log tail and tells you to rerun with `--keep-work`
or gives you the log path if that flag is already set. After the file is read and
validated, the runner redacts newly loaded secrets before selecting the last 20 lines
for a start error. With `--keep-work`, the retained work directory
(checkout, `run_env_file`, logs, and unscanned screenshots, video, or traces when the run stops
before the artifact scan) can contain raw runtime secrets. Delete it after debugging. Never
use this flag on a host that holds a signing key; its entry script must reject the flag.

With `run_env_file` configured, screenshots, videos, and traces named in the report must
be readable regular files with no symlinks anywhere under the output directory. The runner
scans their bytes for per-run secrets and generated TOTP codes. It deletes matching artifacts
and exits 2 on a match or scan failure before signing, exporting, or publishing. Report checks
use per-run secrets only. A file or value error exits 2 and runs stack cleanup.

With or without stack wrappers, `--out` copies only the report files (including the signature
when signing is enabled) and the named artifacts that passed the scan. Stderr reports the count
of omitted entries without identifying them. A flow timeout still exits 3 and exports the
failure report and its signature when enabled. Unlisted partial screenshots are omitted.
Without `run_env_file`, `--out` copies the entire output directory.

With `run_env_file` configured and `--keep-work` off, the runner retries failed work cleanup
after adding owner read, write, and execute permissions to real directories under work.
When the stack runs under a different account, directories it creates must allow group write
and traversal so the runner can remove their contents. If work remains, stderr gives its path
and the final `RUNNER_RESULT` includes `"cleanup": "failed"` and explains the failure in
`reason`. Exit codes 0 and 1 become 2 with result `error`. Exit codes 2 and 3 keep their values.
A successful retry adds no field. Without `run_env_file`, cleanup remains best effort and silent.

The offset is a signed decimal integer in milliseconds with no leading zeros and a maximum
magnitude of 400 days. It affects both TOTP codes and the wait for a fresh code. To get the
offset from the runner's environment, declare only `totp_offset_env`. That variable is required
when configured. For local `run`, pass `--totp-offset-ms <integer>` and supply flow values in the shell.

### Run build and start under a separate account

Supply both `--stack-exec` and `--stack-kill` to enable wrappers.

```sh
node app-check.ts runner --repo https://github.com/acme/app.git --pr 7 \
  --head "$HEAD_SHA" --base main --out ./app-check-result --work-root /srv/app-check-work \
  --stack-exec "sudo -n -u appstack /usr/local/lib/app-check/stack-run" \
  --stack-kill "sudo -n -u appstack /usr/local/lib/app-check/stack-kill"
```

Each prefix is split on whitespace and spawned directly. Shell operators, backslash, and quotes
are rejected. Configure trusted wrapper executables outside the checkout. The runner and stack
accounts need a shared group and a trusted work root owned by the runner in that group. On Linux,
configure the work root with setgid. The runner grants group read/write access and traversal to
each checkout directory and the per-run parent, then reads their modes back before build.
Linux requires setgid on those directories. On macOS and FreeBSD, the runner checks that their
group matches the work root's group. A failed check exits with code 2 before build and reports
the directory path and observed mode. The per-run parent uses the sticky bit to protect
runner-owned entries from renames or deletions by the stack account. Logs, flows, Git metadata
used to publish, and evidence stay in its mode-0700 `private/` directory, outside the checkout.
Keep keys, credentials, and any exported `--out` destination in runner-controlled locations.

| Wrapper | Arguments after prefix | stdin | Exit contract |
| --- | --- | --- | --- |
| `stack-exec` | `build <absolute-workdir>` or `start <absolute-workdir>` | UTF-8 command from the fetched BASE configuration, through EOF | Build exits 0 on success and nonzero on failure. Start stays in the foreground while the stack is running. An exit before readiness is an error. |
| `stack-kill` | `<absolute-workdir>` | Closed | Exit 0 once all processes for the workdir have stopped, including after a partial launch. A nonzero exit or the five-second deadline is a cleanup error. |

The selected head supplies the files in the checkout. Read the command from stdin, execute it as the
stack account in the supplied workdir, and close command input before launching the app. Leave build
with no background processes. Keep enough process state to stop a partial build or start even if the
launcher has exited. Keep wrappers idempotent and restrict cleanup to the supplied workdir. The runner
starts wrappers with the filtered stack environment described above. Wrapper mode also forbids
`GIT_SSH`, `DEPLOY_KEY`, `DEPLOY_SSH_KEY`, and their underscore-suffixed variants. It checks
for exact matches against values of forbidden variables, flow and TOTP secrets, signing key paths,
and the nonce when those values have at least 16 characters. A match in `stack_env` stops the
runner before build with exit code 2 and reports the variable name. Account-switching tools may
reset it. Configure only the safe values the stack needs, use the stack account's own home and caches,
and use a group-writable umask if build outputs need to be shared.

Cleanup runs once after any attempted wrapped build or start, including phase timeouts, errors,
SIGINT, and SIGTERM. It runs before report signing and publishing. If cleanup fails, the runner
logs the error and preserves any existing failure or timeout code. If flows passed, cleanup failure
exits with code 2. The runner stops before signing, publishing, or exporting evidence when cleanup
fails. By default wrapper output stays in local build, start, and kill logs. With wrappers, evidence directories
use mode `0700` and files use mode `0600`, including copies exported with `--out`. Use a new or
empty destination directory for `--out`. The runner checks the tree and publishes using its private Git
metadata with hooks and fsmonitor disabled.

### Chromium sandbox

Both `run` and `runner` enable the Chromium sandbox, including direct and wrapper runs. On Linux
hosts that block unprivileged user namespaces, Chromium reports a launch error and the runner
keeps sandboxing enabled. Install an AppArmor profile that permits user namespaces for the
Chromium executable used by Playwright, following your Linux distribution's guidance.

## Require signed evidence (wave 2)

The runner accepts `--nonce <32 lowercase hex characters>` and `--sign-key <path>` together.
Use OpenSSH with SSH signature support (8.1 or later) and a passphrase-free Ed25519 key in a
private file outside the working directories (mode 600). Use a nonce issued for the repository,
PR number and exact head SHA. The runner overlays it on the page and signs the exact report JSON
bytes after stopping the stack. To publish the report, signature and artifacts, add `--publish`.
A runner invoked without the two signing options writes an unsigned report.

Enable signing enforcement with `require_signed: true` in the base branch's `.app-check.yml`
or supply `--require-signed` to `app-gate.py check`. Update the installed app-gate before adding the
configuration key. Supply both `--allowed-signers FILE` and `--nonce-cmd CMD` in enforcing mode.
An allowed-signers entry starts with the runner ID (default `app-check-runner`), followed by
`namespaces="app-check"` and the runner's OpenSSH public key.

The gate verifies reports against the current base configuration and flow blob IDs, and verifies
artifact blob IDs against the evidence tree. Before returning a pass, it calls the nonce command
with `consume --nonce X --repo OWNER/REPO --pr N --head SHA` for the contributing signed reports.
The command must return 0 on consumption, 1 on rejection and another code on tool error.
Use `--preview` for status checks that leave nonces available for the merge check.
Until enforcement is enabled, schema 2 and 3 reports follow the wave 1 rules.

## Limits (wave 2)

- Without the stack wrappers, build and start execute PR code under the runner account.
  Use the wrapper options with a separate OS account to isolate the stack from runner credentials
  and other files. The runner signs after stopping the stack.
- TOTP may wait for another window. Use one runner at a time per TOTP account.
- The app controls what it renders, including login pages. Use a dedicated test account and review
  evidence before relying on it. Build and start logs stay local.
- The PR app controls page rendering and can cover or paint over the overlay. The runner checks
  for the overlay element before screenshots and at the end of each flow. Review the rendered
  evidence to confirm what appears on screen. Video overlay pixels are outside the automated gate checks.

## Layer 3

`run` and `runner` record main-frame navigation, the URL at each successful screenshot, and API
responses from fetch, XHR, and non-GET document requests. The JSON report stores these as
`flows[].observed.routes`, `shots`, and `api`. Skipped flows have no observations. Paths drop query
strings and ordinary fragments, normalize ID-like and sensitive segments to `:id`, and keep
hash-router paths such as `/#/items/:id`. Request headers, bodies, and service worker responses
are excluded. Route and screenshot paths that cannot be recorded safely are stored as JSON
`null`. The `shots` array has one entry per screenshot in the same order, including unavailable
paths. A `null` entry never matches a route pattern.
App-check retries a screenshot once if capture or the nonce check throws, with a 5-second timeout on the first capture.

Optional flow-level expectations are checked by both commands:

```yaml
expect_route: "/app/items/:itemId"
expect_api:
  - "GET /api/items/:id"
  - "POST /api/items/:id/notes 201"
```

A `:param` matches one nonempty segment. Literal segments are case-sensitive, one trailing slash
is ignored, and wildcards are unsupported. Use a parameter for numeric IDs, UUIDs, and long hex IDs.
API expectations accept GET, POST, PUT, PATCH, and DELETE. With no explicit status, 200–399 counts.
Route, screenshot, and API observations are limited to loopback hosts
(`localhost`, `127.0.0.0/8`, and `[::1]`). Same-origin observations use a path such as
`/items`. A same-origin pathname beginning with `//` yields null route and screenshot observations
and no API entry. For a different loopback origin, observations and expectations include the authority,
as in `//localhost:8080/items`. Other hosts yield null route and screenshot observations
and no API entries. An empty API list is valid.

With signed evidence required, app-gate checks that a passing flow has a screenshot matching
`expect_route` or, by default, its existing `route`. It also checks each `expect_api` entry against
the signed observations. A mismatch in the newest admissible run counts as a failed flow and leaves
its nonce unconsumed. Runner output warns about an implicit route mismatch while retaining the
flow status. Unsigned grading keeps its existing behavior.

Schema versions remain 2 for `run` and 3 for `runner`. Signed reports with passed flows that
lack observations are ignored as `no_observations`. Upgrade the runner before upgrading a gate
that requires signatures.

## Layer 4: flows-lint

Check local flows before opening a PR.

```sh
bun scripts/run.ts app-gate.py flows-lint --files flows/login.yaml --feature-map docs/FEATURE_MAP.md
```

The review job can lint changed flow blobs directly from a PR.

```sh
bun scripts/run.ts app-gate.py flows-lint --repo acme/app --pr 7 --head "$HEAD_SHA" \
  --approved-flows "$LEDGER" --json
```

Lint reads the base configuration and checks added or modified `*.yaml` files
directly inside its `flows_dir` that appear in the PR's file list. It lists
deletions separately. Exit 0 covers a pass or skip, exit 1 indicates an error
finding, and exit 2 indicates a configuration or tool error, including an
unreadable GitHub blob or unsupported YAML in the files being linted. A missing
required flow key produces L01 with the flow's one-based position. An identifier
present with an invalid value returns exit 2 and the output omits that value.
For L14, lint compares base flows individually. It skips a base flow with an
invalid, missing, or duplicated ID, invalid comparison fields, or no concrete
assertion and emits a fixed note. Unreadable base YAML produces a file-level
note. L02 checks IDs against the gate and runner's effective flow selection.
Lint combines the real approval ledger with hypothetical approvals for the
changed blobs under review. A deleted flow file keeps its base version in
that selection and also appears in `removed`. Lint omits unreadable comparison
blobs from the comparison and records a fixed note. Local lint checks L03 only
when given a feature map.

A valid PR result preserves the exact `repo`, `files[].path`, and
`files[].sha256` for the review job to copy into the ledger after approval.
Route summaries contain scrubbed pathnames. Use
[the flow review template](../../references/flow-review.md) to review each file
at the SHA-256 in the lint result and decide each warning.

## Approved flows

Pass `--approved-flows FILE` to both runner and `app-gate.py check` to enable
approved head flows. The runner requires the ledger outside its working directory.
Both commands read a UTF-8 JSON Lines ledger with `repo`, `path`, `sha256`, and
`ticket` on each approval. The SHA-256 covers the exact Git blob bytes. Repo
matching ignores case. Empty ledgers are valid. A malformed or unreadable
ledger, including a repeated `(repo, path, sha256)` with any ticket, returns
exit 2. With signature checks off, app-gate validates the ledger
and grades with the existing unsigned rules.

An approved edit replaces its base file and an approved addition joins the flow
set. An unapproved edit or deletion keeps its base version. An unapproved
addition is ignored. To retire a flow in the current PR, get a change to
`skip` approved. Delete the file in a later PR. Without the flag, both commands
use the base flow set. With the ledger enabled, both commands select only modes
`100644` and `100755` and report skipped non-regular entries in BASE or HEAD.
With the ledger, both commands collapse repeated slashes and strip trailing
slashes from `flows_dir` before comparing flow paths.

| Check rule | GitHub reads and outcome |
|---|---|
| Signed check without a ledger | Keeps the base check's listing, YAML parser, and per-flow source and blob ID checks. The approved exception to BASE behavior adds one `gh api …/git/blobs/{id}` call for each distinct manifest blob ID, with reuse across reports in the same run. All other API calls follow the base check. |
| Signed check with a ledger | Checks the entire manifest against Git tree IDs before fetching flow bytes. Only ledger candidates for those paths need HEAD bytes. With `unmapped: all`, the gate also resolves candidates needed for the required flow list and reads selected BASE files through the contents endpoint. |
| Manifest digest for signed checks with or without a ledger | After report shape and blob ID checks, verify every manifest entry’s SHA-256 against bytes from `git/blobs`. This includes entries for flows that did not contribute to the verdict. Cache blob reads by ID for the run. A mismatch gives `evidence_mismatch` for the entire report before nonce consumption. |
| Manifest mismatch with a ledger | An invalid manifest shape gives `invalid`. A mismatch in source or blob gives `evidence_mismatch`. Both reject the report before nonce consumption. |
| Flow read error | An unreadable blob during manifest verification gives `evidence_mismatch` for that report. If the gate cannot read a file needed to determine the required flows for `unmapped: all`, it returns exit 2. |

Update both read-only ledger copies before rerunning after a review.

## Limits (wave 3)

- Screenshots establish the URL at capture time. The app controls the page content, and its
  server can return fixture data. Review the screenshot and the flow alongside these checks.
- API evidence identifies a method, path, and status. Actions that share a single endpoint,
  such as GraphQL operations, are indistinguishable.
- Navigation and API observations are deduplicated and limited to 100 and 300 entries per flow.
  A required observation beyond the limit can be missing, with `observation truncated` in the
  failure detail. A screenshot whose URL is unavailable or redacted cannot satisfy a route.
- The real-browser layer 3 test requires Chromium and a loopback listener. Set
  `APP_CHECK_CHROMIUM` to the installed executable when using a browser from another cache.
