# brief-to-merge (b2m)

[Tiếng Việt](README.vi.md)

A skill that makes a coding agent work through fixed steps with checks between them: a short note becomes a brief, the brief becomes a
specification, the specification must pass a gate before any code is written, and the code arrives as small pull requests that a
different model reviews. You make the decisions and click Merge.

It is a process for building software (rules, templates and check scripts), not a finished application.

**For:** people who build software with Claude Code, alone or in a small team, and want to settle open questions before the agent codes.
**Not for:** a quick one-line fix, or work where you do not want to read a specification.

## What it does

| Command | Result |
|---|---|
| `/b2m brief <note>` | `BRIEF.md` plus the questions only you can answer |
| `/b2m spec <folder>` | the specification, reviewed through the spec gate, then a task graph. `Mode: full` writes PRD, SRS and SPEC; `Mode: small` one short SPEC |
| `/b2m code <folder>` | draft pull requests, tested and reviewed; never merged by the agent. By default each stays within 800 lines of code; with `pr.mode: slices` one pull request per feature is reviewed slice by slice |
| `/b2m verify <folder>` | a report comparing the code with the specification |
| `/b2m update` | moves an install made with git to the newest release |

The Claude Code `/` menu lists the same commands with a colon, for example `/b2m:brief`.

## What it does not do yet

- It does not hand out jobs to several machines, run a pool of test machines or merge pull requests. The rules for that are written
  down; the runner is yours to bring.
- The short path for small work (`Mode: small`) needs models from two vendors. With Claude alone, every task takes the full path.
- On Windows the real-app check (Playwright) and its signed reports do not run yet. They say so and never report a pass. The rest runs without WSL.
- Tried on macOS and on one Windows 11 computer. On Windows: the install, and one small sample project from `brief` through `spec` and `code` to `verify`, with
  Claude alone and without GitHub, so opening pull requests there has not been tried. Linux and WSL have not been tried from start to end.
- We have no published measurements of how much it improves results.

## Install

Follow [install.md](skills/brief-to-merge/install.md) ([tiếng Việt](skills/brief-to-merge/install.vi.md)): paste a few blocks on a Mac or in
PowerShell on Windows, from the repository or from a zip file. You need Claude Code, git, Python 3.9 or newer, and `bun`. A GitHub account and the `gh` command are needed from the
`code` step on. Codex and the Antigravity CLI are optional. Code is always reviewed by a
different model from the one that wrote it, by default from the same vendor. Codex adds a reviewer from another vendor for specifications; next to another vendor, Antigravity reviews specifications only.

## First example

In a project set up as in `install.md`, open Claude Code and type:

```
/b2m brief I want a page where my team can save useful links with a short note and find them again by keyword. Ask me what is unclear in one message, suggest the smallest useful first version, and use Mode: full.
```

Answer the questions, read `BRIEF.md`, then continue with `/b2m spec <the folder it created>`.

## Contributing and security

See [CONTRIBUTING.md](CONTRIBUTING.md) and [SECURITY.md](SECURITY.md). Changes are listed in
[CHANGELOG.md](skills/brief-to-merge/CHANGELOG.md).

## License

Apache License 2.0, see [LICENSE](LICENSE) and [NOTICE](NOTICE). Copyright 2026 Printway Global Inc.

This project is not affiliated with, endorsed by or sponsored by Anthropic, OpenAI or Google. Claude, Codex, Gemini and other product
names belong to their owners and are used only to say what the kit works with.
