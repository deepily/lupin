---
capability: answer-sheet-judge
pin_algorithm: py3.13.xd4331a/ts5.9.3
pins:
  - cosa.agents.answer_sheet.judge.JudgeError@da41c5925e
  - cosa.agents.answer_sheet.judge.judge_identity@53a0a324df
  - cosa.agents.answer_sheet.judge.check_billing@80f5fd8b2c
  - cosa.agents.answer_sheet.judge.build_user_prompt@bd767ede5b
  - cosa.agents.answer_sheet.judge.parse_verdict@2315b0d3fe
  - cosa.agents.answer_sheet.judge.judge_question@b273adf95a
---
# Answer sheet: the meaning judge

A model decides which [[answer-sheet-entries]] ask the same thing as a new question.

## What it does
- `judge_question` calls the model twice with the question and sheet view from `build_user_prompt`.
- `parse_verdict` refuses a reply with missing keys, entries not in view, or labels not offered.
- The default call is bounded Claude Code on the Max plan, with a 120 second timeout.
- `check_billing` refuses when `ANTHROPIC_API_KEY` or `CLAUDE_CODE_USE_VERTEX` is set.
- `judge_identity` is the model id plus a hash of the system prompt and call profile.

## Invariants
- Both calls must agree, or `JudgeError` is raised. A `never` that either call reports is kept.
- With no options, two differing recommendation texts leave the recommendation empty.
- `JudgeError` keeps the calls made and what any verdict forbade, so a failure still honours a never.
