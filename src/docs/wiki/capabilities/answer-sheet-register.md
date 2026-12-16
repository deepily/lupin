---
capability: answer-sheet-register
pin_algorithm: py3.13.xd4331a/ts5.9.3
pins:
  - cosa.agents.answer_sheet.register.load_register@42fd2de71b
  - cosa.agents.answer_sheet.register.record_ask@aa96fa19d7
  - cosa.agents.answer_sheet.register.record_outcome@fc46766004
  - cosa.agents.answer_sheet.register.record_boundary@27cd24b19c
  - cosa.agents.answer_sheet.__main__.review_text@cf10b6c4d7
  - cosa.agents.answer_sheet.__main__.main@fffb5b5723
---
# Answer sheet: the run register and command line

`register.jsonl` holds what each run asked, and `python -m cosa.agents.answer_sheet` manages the folder.

## What it does
- `record_ask` appends a question, and the run's own row the first time. `load_register` reads rows.
- `record_outcome` adds a run's outcome. `record_boundary` notes a bug fix promoted during the campaign.
- `main` takes `--folder` and one command: `review`, `add`, `cut`, `validate`, `validate-guard`, `outcome` or `boundary`.
- `add` takes `--entry`; `cut` takes `--model`; `validate` and `validate-guard` take `--model` and `--cases`.
- `review` takes an optional `--run`; `outcome` takes `--run` and `--outcome`; `boundary` takes `--note` and `--commit`.
- `review_text` is the morning review, with flagged questions first.
- `add` and `cut` also rebuild the boundary file of [[answer-sheet-freeze-points]].

## Invariants
- Register writes hold a file lock, and raise `OSError` rather than write without it.
- `record_outcome` raises `ValueError` for a run with no row.
- A refused command prints why and exits 1.
