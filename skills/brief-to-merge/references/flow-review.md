# Flow review

Provide the reviewer with the `flows-lint --json` result for the exact PR head, the
base and head flow diff, FEATURE_MAP, the SPEC or acceptance criteria referenced by
the flows, and the PR's UI code diff.

Review each file against the SHA-256 in the lint result. Record YES or NO for
every criterion and cite supporting flow lines and SPEC sections. Address every lint
warning in the applicable criterion.

| Criterion | Question |
|---|---|
| R1 | Did lint pass for this exact SHA-256 at the current head? |
| R2 | Do the steps reach the declared `route`, and is any different `expect_route` (L13) justified? |
| R3 | Does every `criteria` item cite a real SPEC criterion and have a step that asserts it? |
| R4 | Do assertions prove a feature outcome such as loaded data, a saved change, or a visible state after an action? |
| R5 | Does `expect_api` cover the calls required by the SPEC or implementation? Does each write flow assert the write call and its success code? Is an empty list (L06) used only for a static screen? |
| R6 | Does the PR include a corresponding product change for each L14 warning? |
| R7 | Does every `skip` (L12) give a reason and a condition for removing it? |
| R8 | Do selectors target UI that real users can see? |
| R9 | Are credentials supplied outside the flow (L11), and does masking leave asserted areas visible? |

One NO fails the file. Approve only the exact SHA-256 in the lint result.
Conditional approvals are invalid. The overall result is FAIL if any file fails.

Start the response with `FLOW-REVIEW: PASS|FAIL`. Then provide one
`FILE <path> <sha256> PASS|FAIL` line per file, followed by an R1–R9 table per file.

The review job records entries only for PASS files. Copy `repo`, `path`, and
`sha256` from the lint JSON and add the review ticket.
