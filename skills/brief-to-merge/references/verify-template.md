# VERIFY.md and FEEDBACK.md templates

`VERIFY.md` is **the only thing the owner reads** after step 4. Fixed order: conclusion first, details after, the owner's tier on top.
Write it in `project.output_language`; the tier markers (red / yellow / green circles) stay as they are.

## VERIFY.md
```markdown
# VERIFY — <module> · round <N> · <YYYY-MM-DD HH:mm>
<"INCOMPLETE — stopped at Phase <k>: <reason>" while the run is not finished (A11)>

FR coverage: <X>/<Y> with real code (<Z>%) · build/test: <PASS|FAIL> · auto-fix: <K> gaps fixed in <R> rounds · owner: <Q> questions

> Reading the 🔴 section is enough. Skim 🟡 if time allows. 🟢 needs no reading.

---

## 🔴 OWNER DECIDES (<Q> questions)

### Q1 — <one-line closed question>
- Where: `path/file.ts:42`
- A: <option A> · B: <option B>
- Recommended: A — <one-line reason>
- Cost if wrong: <one clause>

---

## 🟡 NO MACHINE EVIDENCE — skim (<M> items)

Code exists, but no test or command proves it right. Spot-check 2–3.

| # | What | Where | Why it is worth a look |
|---|---|---|---|
| 1 | ... | `path:line` | ... |

---

## 🟢 MACHINE EVIDENCE — no reading needed (<P> items)

<details><summary>Expand to check</summary>

| FR | Task | Code | Verify command | Result |
|---|---|---|---|---|
| FR-XX-001 | BE-P1-003 | `path:12` | `bun test x.test.ts` | 5/5 pass |

</details>

---

## Fixed this round (<K>)

| Gap | What changed | Evidence |
|---|---|---|
| GAP-B-002 | ... | `bun test y` → 3/3 pass |

## Refuted (<D> false alarms)

<details><summary>Expand</summary>

| Finding | Why it is not a defect |
|---|---|

</details>
```
Real-app results (Phase 7): the criterion table with screenshot/video paths goes into 🟢 (passed with evidence) or 🔴 (failed).
No feature map or no app run → write "real app not checked" — never PASS.

With `--feedback` (round ≥ 2), insert right under the header:
```markdown
## CHANGES SINCE THE OWNER'S LAST REVIEW

| Feedback | What was done | Evidence | Diff |
|---|---|---|---|
| FB-001 | ... | `command` → output | `git diff <prev_sha>..HEAD -- path` |

New gaps caused by these fixes: <0 or list>
```
In round 2 the owner reads only this table — the biggest time saving of the whole step.

## FEEDBACK.md
Generated; the owner fills only the last column.
```markdown
# FEEDBACK — <module> · round <N>
Fill the "Owner" column, then run: /b2m verify <folder> --feedback

| ID | Item | Content | Owner (A/B/OK/CHANGE: ...) |
|---|---|---|---|
| FB-001 | Q1 | <question> | |
| FB-002 | Q2 | <question> | |
| FB-003 | 🟡 | <spot-check item> | |

## Owner adds (free text)
-
```
