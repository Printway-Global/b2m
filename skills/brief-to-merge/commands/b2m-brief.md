---
name: b2m-brief
description: "Turn a note into BRIEF.md with its open questions for the owner, then stop (step 0)"
argument-hint: "<note file or folder>"
disable-model-invocation: true
---
Read `${CLAUDE_PLUGIN_ROOT}/SKILL.md` in full, then run its subcommand `brief` exactly as if the user had typed `/b2m brief $ARGUMENTS`.
