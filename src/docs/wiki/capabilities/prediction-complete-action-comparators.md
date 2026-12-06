---
capability: prediction-complete-action-comparators
pin_algorithm: py3.13.xd4331a/ts5.9.3
pins:
  - cosa.agents.prediction_engine.accuracy_comparators.answered_texts@0b3703f249
  - cosa.agents.prediction_engine.accuracy_comparators.batch_card_texts@50f1526006
  - cosa.agents.prediction_engine.accuracy_comparators.with_conditions@906cea81d4
  - cosa.agents.prediction_engine.accuracy_comparators.compare_complete_action_multiple_choice@8b8853716d
  - cosa.agents.prediction_engine.accuracy_comparators.compare_complete_action_open_ended@512eb21043
  - cosa.agents.prediction_engine.accuracy_comparators.compare_complete_action_open_ended_batch@d0b5a826b0
  - cosa.agents.prediction_engine.accuracy_comparators.compare_complete_action_yes_no@ed4c48dea5
  - cosa.agents.prediction_engine.accuracy_comparators.decompose_atoms@3425168ac6
  - cosa.agents.prediction_engine.accuracy_comparators.predicted_answers_of@d515c69ef5
  - cosa.agents.prediction_engine.accuracy_comparators.asked_text@0dd7f2c830
  - cosa.agents.prediction_engine.accuracy_comparators.options_text@96528afff2
---
# Prediction complete-action comparators

Scores a forecast by the whole action, not by one field. The older per-field and similarity comparators are in [[prediction-accuracy-comparators]]. Each returns `( match, detail )`.

## What it does
- Every one returns `( None, ... )` when there is no answer to score. An abstention or empty forecast scores False with `abstained` set.
- `compare_complete_action_yes_no` checks the stance first. A wrong stance is False and never calls the judge.
- A right stance with the same condition, or none on either side, is True with no judge. Differing conditions go to the judge.
- With no judge, a case that needs one returns `( None, judge_required )`. The judge is called once per pair.
- The judge is told what was asked: it receives `asked_text( card, field_key, stance )`. A comparator takes `card=` for this, and calling the judge with no card raises `ValueError`.
- `asked_text` writes the question, the abstract when there is one, then the stance for yes/no, or the options (only the named field's). It never reads the stored answer. A yes/no card with no stance raises `ValueError`.
- `options_text` writes stored options as lines, and any other shape as indented JSON, so nothing is hidden.
- `compare_complete_action_open_ended` is True for the same words. Different words go to the judge, and `similarity` sits beside the verdict.
- `compare_complete_action_open_ended_batch` needs every question to pass. A missing question is abstained and fails the card. With no judge, an undecided question gives `( None, judge_required )`.
- With `whole_card` the batch comparator reads the card once. The judge gets one line per answered field on each side, and the conditions once.
- A card with a field the forecast has no gist for still fails, with no judge call. The key `prediction engine complete action whole card batch enabled` ships false.
- `batch_card_texts`, with `answered_texts` and `with_conditions`, writes those texts. `src/scripts/arm_forecast_pairs.py` writes its validation pairs with the same three.
- `compare_complete_action_multiple_choice` needs every field exact and none abstained. It takes a `judge` but never calls it.
- `predicted_answers_of( predicted )` returns the forecast's `answers` plus the write-in or re-frame text of each typed field. An `answers` entry is never replaced.
- `decompose_atoms` scores ( group, atom ) pairs and returns precision, recall, hits, contradictions, omissions and additions.
- A contradiction is a forecast atom in a single group where the answer gave another atom. The three flags are disjoint, so one miss counts once.
- Precision and recall read 1.0 for an empty side.
