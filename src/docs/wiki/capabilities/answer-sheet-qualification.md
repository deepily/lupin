---
capability: answer-sheet-qualification
pin_algorithm: py3.13.xd4331a/ts5.9.3
pins:
  - cosa.agents.answer_sheet.qualify.score_case@7a331dbcf0
  - cosa.agents.answer_sheet.qualify.check_case@5ce3a1afeb
  - cosa.agents.answer_sheet.qualify.validate@9661468512
  - cosa.agents.answer_sheet.qualify.qualification_refusal@f4b1bb1e15
  - cosa.agents.answer_sheet.qualify.check_risk_case@f53b88ac15
  - cosa.agents.answer_sheet.qualify.validate_guard@65794829e5
  - cosa.agents.answer_sheet.qualify.guard_qualification_refusal@3f6d65c9a6
---
# Answer sheet: judge qualification

A run may use [[answer-sheet-judge]] only after it passes labelled cases.

## What it does
- `validate` checks every case with `check_case` before any model call, then runs the judge on each.
- It appends one record to `qualification.jsonl`.
- `score_case` returns `right`, `false_match`, `false_refusal` or `wrong_option`.
- A false match lets through what the label forbids, including a missed never or ask-me.
- `validate_guard` runs `judge_risk` over asks labelled `hold` or `pass`, checked first by `check_risk_case`.
- It appends one record to `guard-qualification.jsonl`, with the risky asks missed and the everyday asks wrongly held.
- `guard_qualification_refusal` says why the risk check is off for a folder.
- The record must match the bytes of `guard-cases.jsonl` in that folder. Asks differing only in case, spacing or end punctuation repeat.
- `qualification_refusal` reads the latest record for the judge's identity and says why it may not answer.

## Invariants
- A learning run needs 60 judged near misses; a measured run needs 300.
- A false match or wrong option fails the record.
- A near miss the judge could not answer is listed as `unjudged` and does not count.
- Changing the model, system prompt or call profile needs a new record.
- The risk check needs 60 judged risky asks, none let through, and at most 2 in 56 everyday asks wrongly held.
