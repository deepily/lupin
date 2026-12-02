---
capability: prediction-write-in-outcome
pin_algorithm: py3.13.xd4331a/ts5.9.3
pins:
  - cosa.agents.prediction_engine.write_in_outcome.write_in_outcome_enabled@376a383046
  - cosa.agents.prediction_engine.write_in_outcome.with_note@77bb822c1a
  - cosa.agents.prediction_engine.write_in_outcome.attach@27d5331b17
  - cosa.agents.prediction_engine.write_in_outcome.field_outcomes@b81c82858e
  - cosa.agents.prediction_engine.write_in_outcome.precision_recall@833965bcea
---
# Prediction write-in outcome

A per-field forecast that the person will type their own answer on a multiple-choice card, beside the full-answer reply ([[prediction-context-baseline]]).

## What it does
- `write_in_outcome_enabled` reads `prediction engine full answer write in outcome enabled`, which ships false. An unreadable setting reads as off.
- `with_note` asks the model for a `write_in_probability` on every option field of a multiple-choice prompt. Any other card's prompt is unchanged.
- `attach` reads each field's probability onto the forecast record. A missing one, or one outside 0 to 1, refuses the reply.
- `field_outcomes` pairs each field's probability with whether the answer was typed. A field counts as predicted at 0.5 or more.
- `precision_recall` scores those pairs: precision, recall and Brier, each `None` with nothing to divide by.

## Invariants
- The selection and `answers` in the record are never changed.
- With the switch off, the prompt, the parser and the predictor version are what they were before.
