# Step 0 — Note to BRIEF

Entered through `SKILL.md` (`/b2m brief`, `/b2m spec`). Turns a rough note (a few bullet lines) into a `BRIEF.md` good enough for an
implementing agent to read and for step 1 to consume directly. The brief template is `references/brief-template.md` part A.

Gap to close: step 1 needs ≥ 5 of 7 items (problem, target users, scope, core features, success criteria, constraints, context).
An owner's note usually covers 2–3. This step fills the rest with **facts from the repo**, not general knowledge.

## When to use
- The owner has a feature idea in a few lines and wants a brief an implementing agent can act on.
- An old or scattered note needs rewriting before step 1.
- You need to see the weak points and trade-offs of an idea before building it.

If an existing brief needs one more item, edit it in place.

## Input — three cases
1. A path to a note file — read it.
2. The note pasted in chat — use the message text.
3. Nothing — ask exactly one question: "Where is the source note (path), or paste it here?" Never invent the feature.

The note may be a long decision log instead of 10 lines: take only the lines about this feature; when dated updates overlap, the
**newest wins** and you state which line it replaces. Terse, abbreviated notes are normal, not a reason to stop and ask.

## Output — where to write
- Follow the project's agent instructions file first. Default: one folder per feature under `docs.specs` of `.brief-to-merge.yml`:
  `<docs.specs>/<feature-slug>/BRIEF.md` (slug = kebab-case from the note).
- System-level documents (BRD, PRD, SRS, architecture) already in the repo: never overwrite them, but **read** them (use cases,
  business rules) so the module brief does not contradict them.
- Read-only repo (no write access): write the brief outside the repo and say so at the top of the brief.
- File already exists — never overwrite silently. Read it, then ask once (numbered list):
  1. Write a sibling brief `BRIEF-<variant>.md` in the same folder (recommended when the note extends an existing feature).
  2. Update `BRIEF.md` in place, keep what is still right, rewrite only what the note touches (recommended when the old brief is stale).
  3. A new feature: new folder, name from the owner.

## Procedure

### 1. Read the note, extract intent
List (do not write yet): what the feature should do, who uses it, constraints the owner stated, vague spots.
Mark each as (a) stated explicitly, (b) inferred from the note, (c) not mentioned.
(a) is inviolable — the brief must not contradict it. (c) goes to "to settle" or is filled by the codebase survey — never invented.

### 2. Survey the real codebase (mandatory)
This separates a usable brief from a useless one. "Customize the existing way" is useless; "add an event hook for invoice
submission in `<path>/hooks.py`; the pattern controller is `<path>/journal_entry.py`" is usable. Use real tools (glob, grep, read):
1. Read the project's agent instructions file: dev rules, conventions, prohibitions.
2. Read README / architecture / deploy docs if present; detect the stack profile per `references/stacks.md`.
3. Record the commit + date of the repo you read (`git log -1`). Local copy older than origin and fetching is allowed → fetch and read
   the newer one; otherwise write "surveyed at <commit> on <date>".
4. `ls` the main directories and confirm a file exists BEFORE citing it. Reading blind from an assumed path is the most common mistake.
5. Grep every concept in the note: does it exist? Where, which function, which line? "0 hits" is a fact, not a failure.
6. Read 2–3 pattern files closest to the work: naming, error handling, response shape, test style.
7. Check cross-cutting project rules that will constrain the feature (permission model, accounting rules, customization mechanism).

Results go into brief section 2: a table "Exists, reusable" (Thing | Path with line when pointing at a function | Note) and a list
"Missing, must build" (each line says it was grepped and not found).
Citation rule: every path/function/table in the brief was just read. Anything guessed carries **UNVERIFIED** in place, plus how to
verify it (e.g. an external API's response shape not yet called → the first implementation task calls it and fixes the SPEC).
Heavy survey → spawn read-only search subagents per area with verified absolute paths; the brief writer still reads the most important pattern file itself.

### 2b. Read competitor reviews
Purpose: learn from what users criticise in similar apps, so the module avoids it from the brief on.
1. Pick 2–3 public apps of the same kind; read reviews about **the same feature**, not the whole app. One line on why each was chosen.
2. Read public reviews with web search / fetch. Sources: review sites, app stores, Reddit, the app's own community forum (feature requests).
   Prefer 1–3 star and recent reviews. A search-result snippet whose page you could not open is **not** a source.
   Some large review sites refuse automated fetches (HTTP 403); community forums and app stores usually work.
3. Extract: the 5–10 most-criticised points (merge reviews saying the same thing) and 3–5 features users ask for that the app lacks.
   Every point carries a link you actually opened; no source → "no data". Web tools fail → write "reviews not read: no web tool", never write from memory.
4. Put it in brief section 2b; points that change scope also go into section 3 (scope) or 9 (acceptance criteria).

Boundaries: take only the **idea** behind complaints and requests — never copy another app's UI, names, logos, wording or brand
assets. No third-party skill sets for this. Skip when the module is internal with no comparable public app: section 2b says "Skipped: <reason>".

### 3. Write the BRIEF
Use `references/brief-template.md` part A. Quality rules:
- After surveying the repo, estimate the lines of code as counted in C3 and write `Mode` + `Estimated lines` in `BRIEF.md`.
  Only one vendor in `models.vendors` → always `full`, whatever the size: `spec-review.py` refuses `Mode: small` without a reviewer from another vendor.
  Choose `small` when the estimate is ≤ 150 lines of code, the scope is exactly one module, and neither the data schema nor permissions change. Otherwise choose
  `full`. Write the basis of the estimate and the scope into the brief. If the actual PR exceeds 300 lines, apply the PR measurement of step 3.
- Write in `project.output_language`; technical terms stay in English. No emoji, no bold; emphasise with short capitals (MUST, NOT, UNVERIFIED).
- Every claim about code points to a file. No sentence like "use the existing service".
- Write for an agent: short sentences, clear imperatives, no metaphors. State consequences of traps plainly
  (e.g. "change the schema file but skip the migration command → the column is missing in the DB").
- Call out where the original note is WRONG or outdated per the survey — the brief is where it gets corrected.
- Length follows the feature, not a quota (a five-channel feature may be 400+ lines; one endpoint may be 80).

### 4. Weak points, trade-offs, decision boundary
Every rough idea has holes; the brief exposes them. Split every hole into two groups and never confuse them:

**Group A — the agent decides now, in the brief, without asking:** file/function/table/route names per repo convention; choice
among existing pattern files; implementation order and task split; defaults, log format, test style. Record each as `TD-xx` with a one-line reason.

**Group B — changes the feature's direction; the owner decides, the agent NEVER picks:** which credential / service account (least
privilege, blast radius); speed vs coverage; human approval step vs direct delete; dropping or keeping a running tool/flow; anything
irreversible (deleting data, removing access that an API cannot restore).

Group B uses the trade-off table in `references/brief-template.md` part A ("Decision N"). Rules:
- Gains/losses concrete and checkable ("the owner must create a private app and grant scope X per store"), never "more complex".
- State the agent's recommendation with a reason, clearly marked as a recommendation; the decision is the owner's.
- Name a trap as a trap and explain why (e.g. writing ledger entries directly skips period checks, cannot be cancelled/amended, reports drift).
- Give context needed before deciding, especially when a project rule seems to forbid something but on close reading does not cover
  the case — present both sides, do not lean.
- Missing inputs (credential not yet issued, a script the owner used before) go to their own list: what each blocks, what can be
  built now. Default: build full code and configuration UI; without a credential return `skipped (not configured)` — supply it and it runs, no code change.

### 5. Ask the owner (if group B exists)
Batch group B questions in **one** response, each with options and a recommendation. Use the `OWNER-QUESTIONS.md` template in
`references/spec-gate.md` S4 and fill in `Group: B (<category>)` for each question. Before sending `OWNER-QUESTIONS.md`, run
`bun scripts/analyze.ts --docs <folder> --check-owner-questions` and fix any errors. This command works before the task graph exists
in either mode.
The brief is written to file **before** asking, with section 11 listing every pending decision. After the owner settles, update the
brief in place ("Settled <date>"), never rewrite from scratch.

### 6. Closing summary (mandatory, exact format, printed in chat, not written into BRIEF.md)
```
BRIEF written: <absolute path> (<N> lines)

Will do:
1. <action — one line, verb first>

Outcome when done:
1. <new, observable state of the system>

Decided by the agent (no owner approval needed):
1. <decision + one-line reason>

Owner must settle before implementation:
1. <question> — A) <option> B) <option>. Recommended: <A or B> because <reason>

Next step: <exact command>
```
Rules: "Will do" are actions, not feature descriptions. "Outcome" is a state you can see or measure, not an adjective. The two
lists match: every action leads to at least one outcome. More than 5 group-B questions → merge by topic, most expensive-if-wrong
first; the summary prints only question + one-line recommendation, the trade-off tables stay in the brief. No group B → drop that
section and say the brief is ready.

## Self-check before reporting done
1. Every path/function/line cited was actually read; every guess is labelled UNVERIFIED.
2. Section 2b: every criticised point has a link that was opened ("no data" otherwise), or one line saying why it was skipped. No copied UI/brand.
3. ≥ 5/7 of the items step 1 checks: problem, target users, scope, core features (≥ 3), success criteria, constraints, context — and the `Item | Section` table points at them.
4. "Out of scope" is not empty — a brief that does not say what NOT to do gets expanded at will.
5. Acceptance criteria are verifiable by a command or a test; no line like "works correctly".
6. No group-B decision was picked on the owner's behalf.
7. No contradiction with the project's agent instructions file; a note that contradicts a rule is recorded in section 11, not silently resolved.
8. Section 1 has its three lines: goal / owner's suggested approach (an example, not binding) / 2–3 options with one recommended.

## After the BRIEF
- `/b2m brief` stops here and offers step 1; the next bullet does not apply to it.
- Otherwise continue with step 1. For `Mode: small`, follow Small work in `steps/1-spec.md` for the short SPEC, the simulated coder and
  the review by one reviewer from another vendor. For `Mode: full`, follow the full procedure in step 1.
- Step 1 reads `README.md` in the folder: if missing, create `README.md` pointing to (or copying) `BRIEF.md`. Never rename `BRIEF.md`; it is the source.

## Notes
- This step only WRITES the brief: no code, no pipeline run, no edits outside the feature folder.
- The owner's original note stays where it is, untouched.
- The brief is a living document: when implementation proves it wrong, update it in place with a date and say which old decision lapsed and why.
