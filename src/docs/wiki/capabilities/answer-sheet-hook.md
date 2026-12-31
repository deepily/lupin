---
capability: answer-sheet-hook
pin_algorithm: py3.13.xd4331a/ts5.9.3
pins:
  - lupin_mcp.answer_sheet_hook.sheet_answered@7edbfc51d5
---
# Answer sheet: the ask tool wrapper

`sheet_answered` wraps `converse`, `ask_yes_no`, `ask_multiple_choice` and `ask_open_ended_batch`.

## What it does
- It acts only when `LUPIN_RUN_PROFILE` names a profile with an `answer_sheet` object ([[run-profile]]).
- It asks [[answer-sheet-decide]] and writes the reply to [[answer-sheet-register]] before returning it.
- A push, delete or spend ask gets an automatic no.
- A recommendation or no-default reply also sends a notification that waits for nothing.
- Sheet answers and refusals send none.
- A text reply starts `[sheet]`; multiple choice and batch replies carry `answer_source` `sheet`.

## Don't
- Don't expect an in-process caller that unwraps a tool, such as self re-spin consent, to be answered.

## Invariants
- A card goes out only when the profile or arguments cannot be read, or the register cannot be written.
- Any other failure still refuses a guarded ask and takes a recommendation.
