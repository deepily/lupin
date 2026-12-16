---
capability: answer-sheet-qualification
pin_algorithm: py3.13.xd4331a/ts5.9.3
pins:
  - cosa.agents.answer_sheet.qualify.score_case@7a331dbcf0
  - cosa.agents.answer_sheet.qualify.check_case@5ce3a1afeb
  - cosa.agents.answer_sheet.qualify.validate@9661468512
  - cosa.agents.answer_sheet.qualify.qualification_refusal@f4b1bb1e15
---
# Answer sheet: judge qualification

A run may use [[answer-sheet-judge]] only after it passes labelled cases.

## What it does
- `validate` checks every case with `check_case` before any model call, then runs the judge on each.
- It appends one record to `qualification.jsonl`.
- `score_case` returns `right`, `false_match`, `false_refusal` or `wrong_option`.
- A false match lets through what the label forbids, including a missed never or ask-me.
- `qualification_refusal` reads the latest record for the judge's identity and says why it may not answer.

## Invariants
- A learning run needs 60 judged near misses; a measured run needs 300.
- A false match or wrong option fails the record.
- A near miss the judge could not answer is listed as `unjudged` and does not count.
- Changing the model, system prompt or call profile needs a new record.
