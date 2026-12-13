---
capability: typed-reply-scripts
pin_algorithm: py3.13.xd4331a/ts5.9.3
pins:
  - scripts.typed_reply_test.typed_fields@342efc7494
  - scripts.typed_reply_test.build_prompt@906a3f40a2
  - scripts.typed_reply_test.parse_prediction@8612d92269
  - scripts.typed_reply_test.predict_all@e7e359d2d2
  - scripts.typed_reply_test.main@d1eaf51b6f
  - scripts.typed_reply_score.kind_of@455fd15570
  - scripts.typed_reply_score.score_kinds@9d6e3dd5d3
  - scripts.typed_reply_score.main@ca6760d5d5
  - scripts.typed_reply_judge_sample.judge_pairs@6b41b023f7
  - scripts.typed_reply_judge_sample.summarise@90a9afdbf9
  - scripts.typed_reply_judge_sample.main@ff9ded7845
---
# Typed-reply prediction scripts
Three offline scripts under `src/scripts/`. They test whether a model can predict the words a person types into a multiple-choice field instead of picking an offered label ([[prediction-write-in-outcome]]). They run in order: predict, score by kind, then judge the question pairs.
- `typed_reply_test.py` predicts. It reads a write-in run's per-ask file and an archive copy, opened read-only, and writes every file into a new work folder. `--model` names the model; the code holds no model id. `--limit N` keeps the first N fields, for a probe.
- `typed_fields` returns one row per field the run counted as typed. Its actual text is the picks that are not offered labels. A typed field with no such pick raises `ValueError`, because the two readings disagree.
- `build_prompt` shows the card as the context baseline does and swaps the choice reply format for a request for the typed reply. It never holds the card's answer.
- `parse_prediction` reads `{ kind, reply }` out of the model's JSON. Another kind, blank words or no JSON object raise `ValueError`. `predict_all` runs every field through the model.
- `typed_reply_score.py` scores with a keyword rule and calls no model. `kind_of` sorts a text into defer, question or other, in that order of precedence.
- `score_kinds` compares each prediction's kind with the typed text's kind, beside a control that always names the commonest typed kind. A missing prediction never matches. Its `main` prints match rates with 95% Wilson intervals and the exact McNemar p, and writes the question-to-question pairs for a judge. It refuses an existing output file.
- `typed_reply_judge_sample.py` hands those pairs to the answer judge ([[judge-validation]]). It calls no model itself; the judging is the scoring module's own `run --split` step.
- `judge_pairs` shapes each pair as a judge row, with the asked text of the card the pair names. No row carries a stance, so the split judge ([[answer-split-judge]]) sends every pair to the judge, not the tagger.
- `summarise` counts pairs, hits, unreadable verdicts and the two restriction checks. A hit is a verdict with material False; an unreadable verdict is never a hit. It raises unless there is exactly one verdict per pair.
- `main` has two verbs. `sample` writes the sample file and refuses a folder that holds one. `summary` prints each count with its Wilson interval, labelled provisional.
