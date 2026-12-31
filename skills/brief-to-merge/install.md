# Install brief-to-merge (`/b2m`)

[Tiếng Việt](install.vi.md)

Install **once per machine**. Paste one block, check for the text after **Expect**, then go to the next block.
This page sets up one machine with Claude Code only. Codex and the Antigravity CLI are optional, at the end.

**You need first:** an account that can use Claude Code.

**Which blocks are yours:**
- **Mac** → the blocks marked **Mac**, in the app Terminal (Command + space, type `Terminal`, Enter).
- **Windows 10 or 11** → the blocks marked **Windows**, in an ordinary PowerShell window (Windows key, type `PowerShell`, Enter; **not** as
  administrator). No WSL and no Ubuntu needed.
- **Ubuntu** → first block W4 at the end of this page, then the blocks marked **Mac** from step 2 on.

A block without a mark is the same everywhere.

## Step 1: basic tools
**Mac**
```bash
xcode-select --install
```
Click Install in the window that opens and wait. `already installed` is fine too. This provides `git` and `python3`.

**Windows**
```powershell
winget install -e --id Git.Git --source winget --accept-package-agreements --accept-source-agreements
winget install -e --id Python.Python.3.13 --source winget --accept-package-agreements --accept-source-agreements
```
**Git needs administrator rights:** Windows asks once, click Yes (on a company computer IT may have to do it). Python installs for your user only.
`already installed` is fine. Git also brings Git Bash, which Claude Code uses to run commands.
**Expect:** `Successfully installed` twice. `winget` is not recognized: install "App Installer" from the Microsoft Store.

## Step 2: Claude Code and bun
These commands download and run the official installers. No administrator rights needed.

**Mac**
```bash
curl -fsSL https://claude.ai/install.sh | bash
curl -fsSL https://bun.sh/install | bash
```
**Windows**
```powershell
winget install -e --id Oven-sh.Bun --source winget --accept-package-agreements --accept-source-agreements
irm https://claude.ai/install.ps1 | iex
```
**Close the window and open it again**, then check.

**Mac**
```bash
for t in git python3 bun claude; do command -v $t >/dev/null && echo "OK $t" || echo "MISSING $t"; done; python3 --version
```
**Windows**
```powershell
foreach ($t in 'git', 'python', 'bun', 'claude') { if (& { try { & $t --version 2>$null } catch {} }) { "OK $t" } else { "MISSING $t" } }; python --version
```
**Expect:** four `OK` lines and Python 3.9 or newer.

Something is still missing: see "When something goes wrong".

## Step 3: sign in and set your name
```
claude
```
Follow the sign-in on the screen (if no browser opens, copy the link), then type `/exit`.

Set the name git writes into the history; change the text in quotes first. Skip this if you already use git.
```
git config --global user.name "Your name"
git config --global user.email "email@example.com"
```

## Step 4: install the kit
Use the first pair of blocks. Received a zip file instead of an address? Use "From a zip file" below.

**Mac**
```bash
(
  set -e
  R=~/.local/share/b2m
  L=~/.claude/skills/brief-to-merge
  if [ -e "$R/skills/brief-to-merge" ] && [ "$(cd -P "$L" 2>/dev/null && pwd)" = "$(cd -P "$R/skills/brief-to-merge" && pwd)" ]; then
    echo "KIT INSTALLED: OK $(cat "$L/VERSION") (it was already there, nothing changed; for a newer release see Update)"
    exit 0
  fi
  if [ -e "$L" ] || [ -L "$L" ]; then
    S="$(date +%Y%m%d-%H%M%S)"
    echo "b2m is already on this machine: nothing overwritten, stopping."
    echo "1) Move the old copy aside with this command, then paste the step 4 block again:"
    echo "     mv ~/.claude/skills/brief-to-merge ~/b2m-old-$S"
    echo "2) To go back to the old copy later, run these two commands:"
    echo "     mv ~/.claude/skills/brief-to-merge ~/b2m-new-$S"
    echo "     mv ~/b2m-old-$S ~/.claude/skills/brief-to-merge"
    exit 1
  fi
  HAD=""; if [ -e "$R" ]; then HAD=1; fi
  if [ ! -e "$R" ]; then git clone -q https://github.com/Printway-Global/b2m.git "$R"; fi
  cd "$R"
  OLD="$(git rev-parse HEAD)"
  git fetch -q --tags origin
  TAG="$(git tag --sort=-v:refname | grep -E '^v[0-9]+[.][0-9]+[.][0-9]+$' | head -1)"
  if [ -z "$TAG" ]; then echo "No release tag found in the repository: nothing installed."; exit 1; fi
  git checkout -q --detach "$TAG"
  if [ -n "$HAD" ] && [ "$(git rev-parse HEAD)" != "$OLD" ]; then
    echo "This folder was on another version before. To go back to that version, run:"
    echo "     git -C ~/.local/share/b2m checkout --detach $OLD"
  fi
  mkdir -p ~/.claude/skills
  ln -s "$R/skills/brief-to-merge" "$L"
  echo "KIT INSTALLED: OK $(cat "$L/VERSION")"
)
```
**Windows**
```powershell
& {
  $ErrorActionPreference = 'Stop'
  $R = "$HOME\.local\share\b2m"
  $S = "$R\skills\brief-to-merge"
  $L = "$HOME\.claude\skills\brief-to-merge"
  function Run-Git { git @args; if ($LASTEXITCODE) { throw "git $($args -join ' '): failed, nothing installed" } }
  $old = Get-Item $L -Force -ErrorAction SilentlyContinue
  if ($old -and $old.LinkType -eq 'Junction' -and @($old.Target)[0] -eq $S -and (Test-Path "$S\VERSION")) {
    "KIT INSTALLED: OK $(Get-Content "$S\VERSION") (it was already there, nothing changed; for a newer release see Update)"
    return
  }
  if ($old) {
    $D = Get-Date -Format 'yyyyMMdd-HHmmss'
    "b2m is already on this machine: nothing overwritten, stopping."
    "1) Move the old copy aside with this command, then paste the step 4 block again:"
    "     Move-Item `"$L`" `"$HOME\b2m-old-$D`""
    "2) To go back to the old copy later, run these two commands:"
    "     Move-Item `"$L`" `"$HOME\b2m-new-$D`""
    "     Move-Item `"$HOME\b2m-old-$D`" `"$L`""
    return
  }
  $had = Test-Path $R
  if (-not $had) { Run-Git clone -q https://github.com/Printway-Global/b2m.git $R }
  $before = Run-Git -C $R rev-parse HEAD
  Run-Git -C $R fetch -q --tags origin
  $tag = Run-Git -C $R tag --sort=-v:refname | Where-Object { $_ -match '^v\d+\.\d+\.\d+$' } | Select-Object -First 1
  if (-not $tag) { "No release tag found in the repository: nothing installed."; return }
  Run-Git -C $R checkout -q --detach $tag
  if ($had -and (Run-Git -C $R rev-parse HEAD) -ne $before) {
    "This folder was on another version before. To go back to that version, run:"
    "     git -C `"$R`" checkout --detach $before"
  }
  New-Item -ItemType Directory -Force "$HOME\.claude\skills" | Out-Null
  New-Item -ItemType Junction -Path $L -Target $S | Out-Null
  "KIT INSTALLED: OK $(Get-Content "$L\VERSION")"
}
```
**Expect:** `KIT INSTALLED: OK` and the version number.

The block downloads the repository to `.local/share/b2m` in your home folder, selects the newest release and links it into Claude Code's skill
folder (on Windows the link is a junction, which needs no administrator rights). Running it again changes nothing. If another copy of b2m is in the
skill folder, it stops and prints the commands to move that copy aside and to go back; copy them before you close the window.

### From a zip file
Save the zip in your Downloads folder. Its name must stay as it was, for example `b2m-0.2.3.zip`; for another version change the name in the block.
Safari may unpack it by itself and move the zip to the Trash: put the zip back into Downloads first.

**Mac**
```bash
(
  set -e
  Z=~/Downloads/b2m-0.2.3.zip
  R=~/.local/share/"$(basename "$Z" .zip)"
  L=~/.claude/skills/brief-to-merge
  if [ -e "$L" ] && [ ! -L "$L" ]; then
    echo "There is already a b2m folder on this machine: nothing changed. Move it aside with this command, then paste the block again:"
    echo "     mv ~/.claude/skills/brief-to-merge ~/b2m-old-$(date +%Y%m%d-%H%M%S)"
    exit 1
  fi
  if [ ! -e "$R" ]; then mkdir -p ~/.local/share; unzip -q "$Z" -d ~/.local/share; fi
  if [ ! -f "$R/skills/brief-to-merge/VERSION" ]; then echo "Not the b2m zip: $Z"; exit 1; fi
  if [ -L "$L" ]; then echo "b2m pointed here before (that folder stays): $(readlink "$L")"; rm "$L"; fi
  mkdir -p ~/.claude/skills
  ln -s "$R/skills/brief-to-merge" "$L"
  echo "KIT INSTALLED: OK $(cat "$L/VERSION")"
)
```
**Windows**
```powershell
& {
  $ErrorActionPreference = 'Stop'
  $Z = "$HOME\Downloads\b2m-0.2.3.zip"
  $R = "$HOME\.local\share\$((Get-Item $Z).BaseName)"
  $L = "$HOME\.claude\skills\brief-to-merge"
  $old = Get-Item $L -Force -ErrorAction SilentlyContinue
  if ($old -and $old.LinkType -ne 'Junction') {
    "There is already a b2m folder on this machine: nothing changed. Move it aside with this command, then paste the block again:"
    "     Move-Item `"$L`" `"$HOME\b2m-old-$(Get-Date -Format 'yyyyMMdd-HHmmss')`""
    return
  }
  if (-not (Test-Path $R)) { Expand-Archive $Z "$HOME\.local\share" }
  if (-not (Test-Path "$R\skills\brief-to-merge\VERSION")) { throw "Not the b2m zip: $Z" }
  if ($old) {
    "b2m pointed here before (that folder stays): $(@($old.Target)[0])"
    cmd /c rmdir "$L"
  }
  New-Item -ItemType Directory -Force "$HOME\.claude\skills" | Out-Null
  New-Item -ItemType Junction -Path $L -Target "$R\skills\brief-to-merge" | Out-Null
  "KIT INSTALLED: OK $(Get-Content "$L\VERSION")"
}
```
**Expect:** `KIT INSTALLED: OK` and the version number.

The zip is unpacked into its own folder in `.local/share`. For a newer version, save the new zip and run the block again with the new name: the link moves,
the old folder stays. `/b2m update` cannot update a zip install and says so.

## Step 5: a project to try
**Mac**
```bash
(
  set -e
  P=~/Code/my-project
  K=~/.claude/skills/brief-to-merge
  if [ -e "$P" ]; then echo "$P already exists: nothing overwritten, stopping"; exit 1; fi
  if [ ! -f "$K/VERSION" ]; then echo "The kit is not installed yet: do step 4 first"; exit 1; fi
  mkdir -p "$P/docs/product" "$P/docs/decisions"
  cd "$P"
  git init -q
  git symbolic-ref HEAD refs/heads/main
  cat > AGENTS.md <<'X'
# my-project
Explain things in plain words. The project owner reads every specification before code is written.
X
  echo '@AGENTS.md' > CLAUDE.md
  cat > .brief-to-merge.yml <<X
kit: { version: "$(cat "$K/VERSION")", sha256: "$(bun "$K/scripts/run.ts" kit-hash.py)" }
project: { name: my-project, default_branch: main, output_language: en }
docs: { specs: docs/product, prd_srs: docs/product, decisions: docs/decisions }
test: { command: "bun test", ci_required: false, runs_on: code }
models: { vendors: [claude] }
machines:
  split_code_test: false
  list:
    - { id: laptop, role: both, slots: 1, agents: [claude] }
X
  bun "$K/scripts/run.ts" check-config.py --repo .
  git add AGENTS.md CLAUDE.md .brief-to-merge.yml
  git commit -q -m "Start the project"
  echo "PROJECT: OK"
)
```
**Windows**
```powershell
& {
  $ErrorActionPreference = 'Stop'
  $P = "$HOME\Code\my-project"
  $K = "$HOME\.claude\skills\brief-to-merge"
  if (Test-Path $P) { "$P already exists: nothing overwritten, stopping"; return }
  if (-not (Test-Path "$K\VERSION")) { "The kit is not installed yet: do step 4 first"; return }
  function Save-Text($name, $text) { [IO.File]::WriteAllText("$P\$name", ($text -replace "`r", '') + "`n") }
  function Check($what) { if ($LASTEXITCODE) { throw "$what failed: stopping" } }
  $sha = bun "$K\scripts\run.ts" kit-hash.py; Check 'kit-hash.py'
  New-Item -ItemType Directory -Force "$P\docs\product", "$P\docs\decisions" | Out-Null
  Save-Text 'AGENTS.md' @'
# my-project
Explain things in plain words. The project owner reads every specification before code is written.
'@
  Save-Text 'CLAUDE.md' '@AGENTS.md'
  Save-Text '.brief-to-merge.yml' @"
kit: { version: "$(Get-Content "$K\VERSION")", sha256: "$sha" }
project: { name: my-project, default_branch: main, output_language: en }
docs: { specs: docs/product, prd_srs: docs/product, decisions: docs/decisions }
test: { command: "bun test", ci_required: false, runs_on: code }
models: { vendors: [claude] }
machines:
  split_code_test: false
  list:
    - { id: laptop, role: both, slots: 1, agents: [claude] }
"@
  Set-Location $P
  git init -q; Check 'git init'
  git symbolic-ref HEAD refs/heads/main; Check 'git symbolic-ref'
  bun "$K\scripts\run.ts" check-config.py --repo .; Check 'check-config.py'
  git add AGENTS.md CLAUDE.md .brief-to-merge.yml; Check 'git add'
  git commit -q -m "Start the project"; Check 'git commit'
  "PROJECT: OK"
}
```
**Expect:** `OK .brief-to-merge.yml` and `PROJECT: OK`. On Windows, `LF will be replaced by CRLF` is only a note from git.

Check that your account can call the models (up to a few minutes; uses a little of your Claude quota). In the project folder:
```
cd "$HOME/Code/my-project"
bun "$HOME/.claude/skills/brief-to-merge/scripts/run.ts" check-config.py --repo . --ping
```
**Expect:** every `PING` line ends in `OK` (usually three lines, two if you removed `fable`) and the last line is `OK .brief-to-merge.yml`.
A line `ERROR models ping`: see "When something goes wrong".

## Step 6: first run
```
cd "$HOME/Code/my-project"
claude
```
Type `/b2m`. **Expect:** Claude asks which step to run and in which language. Press Esc, then start with a brief:
```
/b2m brief I want a page where my team can save useful links with a short note and find them again by keyword. Ask me what is unclear in one message, suggest the smallest useful first version, and use Mode: full.
```
**Expect:** a `BRIEF.md` in `docs/product/<name>/` with its questions, and Claude stops for your answers. Read and correct the brief, then type
`/b2m spec <folder>`, later `/b2m code <folder>` and `/b2m verify <folder>`.

To look at the project's files, open a second window and paste `open "$HOME/Code/my-project"` on a Mac, or `explorer "$HOME\Code\my-project"` on Windows.

With Claude alone there is no reviewer from another vendor: read the specification yourself before the code step.

## What does not run on Windows yet
The steps `brief`, `spec`, `code` and `verify` work on Windows, except **the real-app check** (`scripts/app-check/`, Playwright) and its signed reports (`scripts/app-gate.py`). They stop with one sentence, and the verify report says
the real app was not checked; they never report a pass. Use a Mac, Linux, or WSL (end of this page).

## Before the code step
- **GitHub, before `/b2m code`:** the rules count work as done only when it is on GitHub, where you review and merge it. Install the GitHub CLI
  (https://cli.github.com) and run `gh auth login`. **You** put `main` there the first time, because the agent never pushes to the default branch. In the project folder:
  ```
  git switch main
  gh repo create my-project --private --source . --push
  ```
  From then on the agent pushes only working branches and opens draft pull requests. GitHub Free cannot protect a branch of a private repository: there this is
  a rule the agent follows, not a lock. Without GitHub, Claude leaves the code on a local branch, prints the
  pull-request text and stops there.
- **A test browser, before the first `/b2m verify` with a screen (Mac, Linux, WSL):** once the project has code, ask Claude to install Playwright and
  Chromium for it, following `scripts/app-check/README.md` of the kit. Without them the report says the real app was not checked.

## Use it in an existing project
Do not copy the kit into the project. Add `.brief-to-merge.yml` at its root (step 5 shows a minimal file, `references/config-schema.md` all
fields) and check it. `test.command` is the command that runs the project's tests. `kit.sha256` identifies the installed kit; the first command prints it.
```
bun "$HOME/.claude/skills/brief-to-merge/scripts/run.ts" kit-hash.py
bun "$HOME/.claude/skills/brief-to-merge/scripts/run.ts" check-config.py --repo .
```

## Update
Type `/b2m update` in Claude Code, or:
```
bun "$HOME/.claude/skills/brief-to-merge/scripts/run.ts" kit-release.py update
```
It reads the release tags of the repository you installed from, moves the clone to the newest one, and refuses if you changed files in the clone.
Then update `kit.version` and `kit.sha256` in each project. Open a new Claude Code session. Installed from a zip: repeat "From a zip file" with the new zip.

By hand, or to return to an older release: `git -C "$HOME/.local/share/b2m" fetch --tags`, then
`git -C "$HOME/.local/share/b2m" checkout --detach <tag>`.

## Uninstall
**Mac**
```bash
rm ~/.claude/skills/brief-to-merge
```
**Windows**
```powershell
cmd /c rmdir "$HOME\.claude\skills\brief-to-merge"
```
This removes only the link, and that is enough. If you added them, also remove the Codex link `.agents/skills/brief-to-merge` in the same way and the
status line (`/statusline delete` in Claude Code). Your projects are not touched.

To free the disk space as well, first run `git -C "$HOME/.local/share/b2m" status --short`. It prints nothing when you changed no file in the clone; copy any file it
lists somewhere else. Then delete `.local/share/b2m` in your home folder, and `.cache/brief-to-merge` if it exists. Installed from a zip: there is no such
check; copy anything you added in `.local/share/b2m-<version>` somewhere else, then delete that folder.

## When something goes wrong
| You see | Do |
|---|---|
| `MISSING bun` or `MISSING claude` | Close the window, open it again, repeat the check of step 2. On a Mac, still missing: paste `for f in ~/.zshrc ~/.bashrc; do echo 'export PATH="$HOME/.local/bin:$HOME/.bun/bin:$PATH"' >> "$f"; done`, close and reopen |
| `MISSING claude` on Windows after reopening | Claude Code is in `.local\bin` of your home folder. Settings → search "environment variables" → "Edit environment variables for your account" → `Path` → New → `%USERPROFILE%\.local\bin`, then open a new window |
| `MISSING python` on Windows, or the Microsoft Store opens | Windows starts its Store shortcut instead of Python. Repeat the Python line of step 1, open a new window. Still the same: Settings → search "app execution aliases" → turn off `python.exe` and `python3.exe` |
| `Python 3.9 or newer was not found` | Same as the row above; on a Mac do step 1 |
| `Could not resolve host` or `not found` in step 4 | Check the network and the repository address, paste the block again |
| `b2m is already on this machine` | Run the printed command that moves the old copy, paste the block again |
| `No release tag found` | The repository has no release yet; try later |
| `my-project already exists` | Rename that folder, or change `my-project` in the block |
| `Please tell me who you are` | Do the name part of step 3, rename the folder `my-project`, paste step 5 again |
| `/b2m` is unknown | `/exit`, then start `claude` again inside the project |
| `requires git-bash` or `git-bash not found` when `claude` starts on Windows | Git is missing: repeat step 1, open a new window |
| `ERROR models ping` names `opus`, `sonnet` and `fable` | Not signed in: repeat step 3 (ignore `PING` lines of other vendors, the script tries them as alternatives) |
| `ERROR models ping` names only `fable` | Your account does not have it: use `models: { vendors: [claude], root_cause: opus, docs_council: [sonnet] }` |
| `Mode: small needs one docs_council reviewer from a different vendor` | Ask Claude to switch the task to `Mode: full` and write PRD, SRS and SPEC |

## Optional
**Status line** (model, branch, context use, limits, new release):
```
bun "$HOME/.claude/skills/brief-to-merge/scripts/run.ts" statusline.py install
```
**Expect:** `STATUS LINE: OK`. It never replaces another status line. Remove it with `/statusline delete` in Claude Code.

**Codex.** Gives you a reviewer from another vendor and the short path for small work. Install the Codex CLI ≥ 0.175.0, run `codex login`, then link the kit.
Mac:
```bash
mkdir -p ~/.agents/skills && ln -s "$(readlink ~/.claude/skills/brief-to-merge)" ~/.agents/skills/brief-to-merge
```
Windows:
```powershell
New-Item -ItemType Directory -Force "$HOME\.agents\skills" | Out-Null
New-Item -ItemType Junction -Path "$HOME\.agents\skills\brief-to-merge" -Target @((Get-Item "$HOME\.claude\skills\brief-to-merge").Target)[0]
```
In `.brief-to-merge.yml` use `vendors: [claude, codex]` and `agents: [claude, codex]`, then run the `--ping` check again.

**Antigravity CLI (Gemini models).** The program is `agy`, the value in the yml is `gemini`, the link goes to `~/.gemini/config/skills/brief-to-merge`.
See `references/models.md`.

**Vietnamese file names.** `scripts/name-guard.py pre-commit` in a project's pre-commit hook reports new files and folders named in Vietnamese;
`pre-push` does the same for branches. `.name-guard.txt` with `mode: warn` or `mode: off` relaxes it.

## WSL: only for the real-app check on Windows
Skip this unless you need the real-app check on a Windows machine. WSL is a Windows feature that runs Ubuntu. It is a second, separate install: after block W4 do
steps 2 to 5 again **in the Ubuntu window with the Mac blocks**. Windows 11, or Windows 10 version 2004 or newer. This path has not been tried from start to end.

**W1. See what you have. Paste in PowerShell.** Press the Windows key, type `PowerShell`, choose **Run as administrator**, click Yes:
```powershell
wsl -l -v
```
| You see | Do |
|---|---|
| A line `Ubuntu-22.04` or `Ubuntu-24.04`, VERSION `2` | Skip W2, go to W3 and open that one |
| A line `Ubuntu` without a number | Paste `wsl -d Ubuntu -- cat /etc/os-release` and read `VERSION_ID`. `22.04` or higher: use it, as in the row above (VERSION `1`: see the next row). Lower: as in the `Ubuntu-20.04` row |
| One of these lines with VERSION `1` | Paste `wsl --set-version Ubuntu-24.04 2` (put the exact NAME in place of `Ubuntu-24.04`), wait, go to W3 |
| Only `Ubuntu-20.04` or `Ubuntu-18.04` | Too old: do W2 to add Ubuntu-24.04, the old one stays. In W3 open the app `Ubuntu 24.04` |
| No distribution, only `docker-desktop`, or WSL is not installed (asked to press a key to install: press Ctrl + C) | Do W2 |

**W2. Install Ubuntu. Paste in PowerShell as administrator:**
```powershell
wsl --install -d Ubuntu-24.04
```
Wait, then **restart Windows** if asked.
**Expect:** after the restart `wsl -l -v` shows `Ubuntu-24.04` with VERSION `2`.

**W3. Open Ubuntu.** Press the Windows key, type `Ubuntu`, open the app. The first time it asks for a user name (lower case, no spaces) and a
password. **Nothing appears while you type the password**; that is normal. Remember it.
**Expect:** a line ending in `$`.

**W4. Basic tools. Paste in the Ubuntu window** (right-click pastes). Paste this block alone and wait until it has finished:
```bash
sudo apt update && sudo apt install -y git python3 curl unzip
```
**Expect:** the `$` is back and no line starts with `E:`. From here on **every block goes into the Ubuntu window**.

| You see | Do |
|---|---|
| `wsl` is not recognized, or does not know `--install` | Run Windows Update, restart, repeat W1 |
| Error `0x80370102`, or a request to enable virtualization / Virtual Machine Platform | Task Manager → Performance → CPU → Virtualization. `Disabled`: enable Intel VT-x or AMD SVM in the BIOS. `Enabled`: paste `wsl --install --no-distribution` in PowerShell as administrator, restart, repeat W2 |
| `requires elevation` or `Access is denied` in PowerShell | Open PowerShell with Run as administrator |
| Python older than 3.9 in Ubuntu | Ubuntu is too old: do W2, open `Ubuntu 24.04`, continue from W4 |
| Nothing appears while you type the Ubuntu password | Normal: type it and press Enter |
| Forgotten Ubuntu password | In PowerShell: `wsl -d Ubuntu-24.04 -u root passwd NAME` (the NAME column of `wsl -l -v`, then your Ubuntu user name) |
| `sudo`, `apt` or `export` is not recognized | You pasted an Ubuntu block into PowerShell (its prompt starts with `PS C:\`). Paste it into the Ubuntu window |
| `wsl: command not found` | You pasted into Ubuntu. Blocks with `wsl` go into PowerShell |
| `Temporary failure resolving` in W4 | Turn off the VPN, paste `wsl --shutdown` in PowerShell, open Ubuntu again |
