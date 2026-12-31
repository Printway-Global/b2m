# Spec gate — Definition of Ready

The gate sits between "spec written" and "first task dispatched" (rule C1 in `SKILL.md`). A task that fails it is not dispatched,
however urgent. The procedure that applies it is `steps/1-spec.md` step 1.6.

With `Mode: small`, use the procedure Small work in `steps/1-spec.md`. The check of money questions, the simulated coder, the blocker rule
of §6 and the check of the exact document version all stay. The short SPEC holds the rules, examples and criteria that the scope of the work needs.

## 1. Why
A spec can be reviewed many times and still leak gaps when nobody lists all the questions once: every round reveals new cases, and the
missing answers surface during coding as Blocked jobs or as hidden agent decisions. The gate forces one complete question list first.

## 2. Gap classes that leak most often
Legacy data and migration · sensitive data without a closed list · drift from code or another module's spec · money rules · known open
questions dispatched anyway · state edge cases and races · permissions · ownership change mid-flight · notifications and wording ·
deadlines and thresholds. The decision table in S1 covers them.

## 3. Why ordinary gates miss them
A form-only quality gate checks sections, not answers. An "Open questions" section that is only counted does not stop dispatch. A
review without a "questions complete" gate finds gaps a few at a time.

## 4. The four parts

**S1.** **Ask hard — a decision table with 10 mandatory classes.** The SPEC gets one decision table (section 16). For every requirement
touching a class, each row has an answer, an example, or an open-question id:
1. **Legacy data & source migration:** records created before the rule applies; legacy source off / failing / late / duplicated vs the new source; are closed periods recomputed; backfill.
2. **Money:** rounding (which step, which mode, where the remainder goes); negative / 0 / null valid?; total vs per line; caps; **≥ 1 numeric example with the expected answer per formula**.
3. **State table:** state × event, including rerun, manual run, rollback, the object changing between submit and approve, two people racing.
4. **Permission matrix:** role × action × state, including former holders (moved unit, left) and roles with nobody assigned yet.
5. **Ownership change mid-flight:** who owns pending tasks, alerts and money, from which moment.
6. **Sensitive data:** a **closed list** of data classes to redact, with positive/negative examples; outside the list = backlog, not a blocker.
7. **Touchpoints with other modules:** shared concepts / error codes / fields, with a quote from the other module's spec; they must match.
8. **Deadlines & thresholds:** every waiting state has a maximum duration + who acts on expiry; every threshold has a number; period cut-offs state the time zone and holidays.
9. **Notifications:** for every waiting/error state — who is told, through which channel, with what wording.
10. **Errors:** error code + HTTP status + UI behaviour for every failure branch.

Numeric example format (money):
```
Formula: discount = round_half_even(sum(net_line_amount) × rate, 2)
Example: lines 10.005, −2.000, 0.000; rate 0.03 → sum 8.005 → 0.24015 → 0.24
Remainder: <where the rounding difference goes>
Golden test: generated directly from this example
```

**S2.** **Check hard — Ready criteria, machine-checkable.** All of R1–R7 hold:

**R1.** Decision table covers all 10 classes for every relevant requirement: 0 empty cells.

**R2.** Structured `open_questions` on every task, `[{id, question, owner, group, status: open|decided, decided_on}]`. Open entries
require an S4 group B value. A spec with any open question does not move to task planning (C1 exception aside). The dispatcher
and the task-graph analyzer enforce the hold on tasks with an open question and their dependents. Malformed entries count as open.

**R3.** Every money formula has ≥ 1 numeric example with the answer (100%); golden tests are generated from them.

**R4.** Each spec file within `docs.max_chars` characters (rule A12).

**R5.** Touchpoints with other modules cross-checked against the other modules' specs for behavioral consistency (see §6).

**R6.** "Agent decided" at spec time: 0 in money / permission / customer-data classes; others listed in the decision table for the owner to skim.

**R7.** Requirement ↔ task traceability 100%; settled decisions written as "Settled <date>: <option>" with 0 contradictions; every task within the PR cap (C3).

**S3.** **Review hard.**
- Writer: a strong model on the docs session. Reviewers: two models from different vendors (`models.docs_council`) — one for logic,
  numbers and edge cases, one for operations and users; both must pass. One vendor installed: the single `models.docs_council` reviewer (a model other than the
  SPEC writer) must pass, and the owner also reads the SPEC.
- **Gate 7 "questions complete"** (document review only): reviewers walk the S1 table requirement × class, marking complete / missing,
  and **list ALL gaps in one round** instead of a few per round. It sits next to your safety gates.
- **Simulated-coder pass:** a model **different from the spec writer** (e.g. the code-writing model), read-only, reads the spec as if
  about to code it and lists every place it would have to guess. This directly measures the class of question that causes Blocked jobs. Any guess left = not Ready.
- Long specs: each file within A12; a bundle above ~200,000 characters is reviewed part by part (one chapter per pass, with the index file).
- **Max 3 review rounds.** At the end of round 3, use S4 to resolve group A as technical decisions and batch remaining group B questions.
- Any edit after a pass is a new version and is reviewed again.

**S4.** **Ask the owner once.** Collect the open group B questions of one spec into **one message before coding starts**, ordered most
expensive-if-wrong first (money, permissions). The agent settles **group A** (naming, patterns, technical defaults, test style) and
records each choice as a technical decision `TD-xx` with a reason. Only **group B** goes in `OWNER-QUESTIONS.md` and in the batch
sent for a decision. Questions owned by another person (a business approver, another team) go straight to that person.
Use this `OWNER-QUESTIONS.md` template for each open question:
```
OQ-<MOD>-NN — <one-line closed question>
Group: B (money)
Context: <one line> · Spec: <file § section> · Blocks: <task ids>
Options: A. <…> · B. <…> (· C. <…>)
Recommended: <option> because <reason>. Default if "as recommended": <option>
If wrong we lose: <concrete cost>
```
Choose one category per question (`money`, `customers`, `permissions`, `scope`, or `irreversible`). The Markdown template has no
answered marker, so Analyze checks every `OQ-…` block left in `OWNER-QUESTIONS.md` for exactly one valid `Group` line. The check
also recognizes OQ titles formatted as Markdown headings, list items or bold text. Run the
pre-send check in step 0. Where the task graph carries the question, copy the `Group` value to `group`, for example
`"group": "B (money)"`. Analyze checks the group on open graph entries. Historical graph entries with `status: decided` can omit
`group`. Missing or invalid groups are errors. Apply “the agent decides, records TD-xx” to technical questions before sending the batch.

Move settled answers into the decision table on the default branch the same day as "Settled <date>: <option>" and set the
question's graph `status` to `decided`.

## 5. After the gate — questions found during coding
Technical ambiguity with no money / customer / permission impact → the agent decides the safe option, records it, continues.
Anything else → Blocked quoting the paragraph; the question goes through S4; the miss is logged by class so S1 grows from real misses.

## 6. Blocking a SPEC review
A SPEC-review finding can block when a concrete example shows a change to money, permissions, or data (loss, corruption, or a
customer-data leak). Wording differences between documents that leave these outcomes unchanged and new edge cases outside settled
decisions are suggestions. Carry suggestions to the next document revision already needed for other work.

Each reviewer puts exactly one fenced JSON array in their minutes. Keep the first-line `REVIEW` header. Put the opening and closing
fences on their own lines exactly as shown below. Use `[]` for a `pass` vote. If the block is missing, repeated or malformed, or a
`pass` vote carries entries, `close` refuses the minutes and leaves the ledger and evidence intact.

````markdown
REVIEW s<series>-r<round> <hash>
```json BLOCKERS
[
  {
    "quote": "Round tax half-up to the nearest whole yen per line.",
    "group": "money",
    "example": "For two lines of 10,010 yen at 5%, per-line rounding gives 1,002 yen in tax. Rounding once per invoice gives 1,001 yen."
  }
]
```
````

`spec-review.py close` reads each `--minutes <alias>=<file>` and validates each array entry. The nonempty `quote` must occur within
one file in the reviewed PRD/SRS/SPEC bundle (including linked chapters) after removing all whitespace from both strings. The
`group` must be `money`, `permissions`, or `data`. The `example` must be a nonempty string. The reviewer is responsible for
showing the actual impact in the example.

A submitted `fail` without a valid blocker becomes `pass`. The ledger records the downgrade reason and rejected entries as
`suggestions`, with their array positions and reasons, and preserves the original minutes as evidence. The recorded vote is
the effective vote. A wording suggestion alone does not open a review round. Editing the reviewed documents still requires a
review of the new version under C1.

