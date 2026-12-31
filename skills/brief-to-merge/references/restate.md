# Restated intent — written, never asked

Do not ask the owner "Right / Change?" after the SPEC and wait: it adds friction even when nothing is ambiguous. The known cost: a
misread technical point surfaces only at PR review. The spec gate (`references/spec-gate.md`) catches business questions before code.

## Do not
- Ask "Right / Change?" anywhere, write a pending-confirmation file, or end the turn to wait for a card. Continue.

## Do (record, wait for nobody)
The agent writes four short parts, then continues — so the PR reviewer and the owner can see how the agent understood the work:
1. **What the work is** · 2. **What it does not do** · 3. **When it is done** (a checkable condition) ·
4. **Settled by the agent:** vague points where two readings produce different code; one line each: question → chosen option (prefer the
   safe, reversible option that matches the brief and `docs.decisions`) → what is lost if wrong. None → "None".

Where:
- With a SPEC (steps 1 and the end-to-end run): the SPEC's last section `## Restated intent` (unnumbered), first line
  `Settled by the agent <YYYY-MM-DD>`. Fix the SPEC paragraph to match the chosen option. A SPEC that already passed review becomes a new version and is reviewed again.
- Ordinary coding job: one line in the result file `Settled by the agent: <k> points` + the four parts in the PR description.
- Points owned by the owner (money, prices, customers, permissions, real/production data, business rules) that the brief and
  `docs.decisions` do not answer: in specs, never self-settle — open OQ through the spec gate (step 1.5). In a coding job, pick the safe
  option to keep going only when it is purely technical; otherwise report Blocked (C2).

## Legacy
A SPEC that already has a restated-intent section (or an older "clarified" section) keeps it; do not rewrite it.
