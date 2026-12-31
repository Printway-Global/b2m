# Project repo layout

The standard layout of a project repo. Install brief-to-merge once per machine following `install.md`. The project repo adds `.brief-to-merge.yml`
and creates the document folders it needs.

**Document folder names are English only:** every path used in `docs.*` of `.brief-to-merge.yml` is made of `[A-Za-z0-9._-]`
segments joined by `/`, with no `.` or `..` segment (`docs/product` yes; `docs/my specs`, `docs/spécs` no — rename the folder).

```
AGENTS.md                      # agent instructions for every vendor (the one source)
CLAUDE.md                      # contains the line `@AGENTS.md` (Claude Code reads AGENTS.md through it)
.brief-to-merge.yml            # kit config (references/config-schema.md)

skills/<name>/SKILL.md         # optional skills owned by this project
.claude/skills/<name>  ->  ../../skills/<name>   # relative symlink (Claude Code)
.agents/skills/<name>  ->  ../../skills/<name>   # relative symlink (Codex)

docs/
  product/                     # PRD / SRS / SPEC, one sub-folder per module (default docs.specs and docs.prd_srs)
  decisions/                   # settled project decisions, one dated file or line each (docs.decisions)
  runbooks/                    # how to operate, deploy, recover
  conventions/                 # code and naming conventions
  security/                    # threat notes, sensitive-data lists, access rules
  uat/                         # acceptance test plans and results
  inbox/                       # requests from other repos / sessions to change this repo
  roadmap.md
  FEATURE_MAP.md               # feature → route, role, click path, endpoints, seed data (steps/4-verify.md Phase 7)

ops/                           # operational config and notes of this project
jobs/                          # this project's scheduled / pipeline jobs
memory/                        # this project's lessons; agents write project lessons HERE

apps/  packages/  tests/  scripts/  deploy/  .github/    # code — whatever the stack needs
```

## What belongs where
- **Instructions:** `AGENTS.md` holds the rules for every agent; `CLAUDE.md` only imports it (`@AGENTS.md`) so there is one source.
- **Skills owned by the project:** use `skills/<name>/` as the source when agents need to share it. Brief-to-merge itself is loaded from the
  machine-level install of `install.md`.
- **Product documents:** module folders under `docs/product/<module>/` (BRIEF/README, PRD, SRS, SPEC, task-graph, VERIFY, FEEDBACK).
  `docs.specs` / `docs.prd_srs` in `.brief-to-merge.yml` may point elsewhere for older repos; the keys stay.
- **Decisions:** when the owner settles a project question, it is written into `docs/decisions/` (and "Settled <date>" into the SPEC)
  on the default branch the same day. Reviewers read decisions from here, never from a location outside the repo.
- **Lessons:** project lessons go to `memory/` of this repo — never to a personal or machine-wide memory.
- **Jobs and ops:** jobs that serve only this project live in `jobs/`, their configuration in `ops/`.

## Boundaries between repos
- Each repo owns its files. A session works in one repo and never edits another repo, not even "just one line".
- Reading another repo is fine. To ask another repo's owner something, send a message to the session/person working there.
- To request a change in another repo, drop a note into that repo's `docs/inbox/`; the owning session makes the change.
  If nobody works in that repo, the request goes to the owner.
