---
capability: answer-sheet-entries
pin_algorithm: py3.13.xd4331a/ts5.9.3
pins:
  - cosa.agents.answer_sheet.sheet.AnswerSheetError@b99056de6d
  - cosa.agents.answer_sheet.sheet.new_entry@e97bce7aae
  - cosa.agents.answer_sheet.sheet.slot_of@473c8afc4c
  - cosa.agents.answer_sheet.sheet.load_entries@26c18e8da6
  - cosa.agents.answer_sheet.sheet.effective@9a6260596a
  - cosa.agents.answer_sheet.sheet.append_entry@cd75f563be
---
# Answer sheet: the entries

Rick's decisions, one json line each in `sheet.jsonl`. Cuts of it are on [[answer-sheet-freeze-points]].

## What it does
- `new_entry` checks one decision of kind `answer`, `never` or `ask_me`. It needs a decision, a wording and a `verdict_ref`.
- The `verdict_ref` names where Rick gave the verdict. `answer` and `never` need an action; `ask_me` has none.
- `append_entry` adds `seq`, `entry_id` (`E` plus the number), `recorded_at` and `replaces`.
- `slot_of` gives a decision two slots: one for Answer or Ask me, one for Never.
- `effective` returns the latest entry in each slot.

## Don't
- Don't edit the file by hand. Add a new entry for the same slot.

## Invariants
- No line is rewritten. `load_entries` refuses a sheet whose `seq` numbers do not count up from 1.
- A broken rule raises `AnswerSheetError`, a `ValueError`.
