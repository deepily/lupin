---
capability: answer-meaning-labeller-runs
pin_algorithm: py3.13.x918c89/ts5.9.3
pins:
  - cosa.agents.answer_meaning.runner.bound_labeller@f237dd996c
  - cosa.agents.answer_meaning.runner.meaning_of@14b055702c
  - cosa.agents.answer_meaning.runner.record_one@09f327391c
  - cosa.agents.answer_meaning.runner.stored_answer_ids@373f67b753
  - cosa.agents.answer_meaning.runner.run@b7211f175a
  - cosa.agents.answer_meaning.runner.main@7024765e1c
  - cosa.agents.answer_meaning.on_store.is_enabled@29cc6cbe2a
  - cosa.agents.answer_meaning.on_store.record_after_answer@a4aed3d7fd
  - cosa.repo.labelling.gold_progress.stamp_line@fd7f39c409
  - cosa.repo.labelling.gold_progress.labeller_pass_line@fe8b81b23c
  - cosa.repo.labelling.gold_progress.gold_progress@6a57bf92ee
---
# Answer meaning runs

Writing the rows of [[answer-meaning-labeller]] over stored answers, and what a run may claim.

## Runs
- `python -m cosa.agents.answer_meaning.runner [--ids-file F] [--limit N]` (`main`, `run`) labels stored answers and prints counts and the stamp.
- `record_one` appends one row. It calls no model when the row exists, and writes none when a model field failed, so a rerun retries it.
- `meaning_of` builds the columns without writing; `bound_labeller` binds the model; `stored_answer_ids` lists the answers.
- The answer door calls `record_after_answer`; `is_enabled` reads `prediction learner answer meaning on store enabled`, which ships false.

## The stamp
- `stamp_line` writes the certified and uncertified classes. `gold_progress` counts Rick's own and the settled no and neither labels from [[labelling-gold-labels]].
- A class is triggered by 20 of Rick's own; `labeller_pass_line` says whether the slice holds 30 of it, so it can be scored.
- The stamp's last line, `yes_pass_line`, says the yes certificate is unproven; its count of minority slice cards is `slice_counts["yes_minority"]`.
