---
capability: answer-split-judge
pin_algorithm: py3.13.xd4331a/ts5.9.3
pins: [
  cosa.agents.prediction_engine.answer_tagger.build_user_prompt@4118f3fea9, cosa.agents.prediction_engine.answer_tagger.parse_tags@ceddd01d49, cosa.agents.prediction_engine.answer_tagger.is_bare_yes@b12e43c03e, cosa.agents.prediction_engine.answer_tagger.material_of@9b9171714b, cosa.agents.prediction_engine.answer_tagger.hybrid_material_of@5c3181ec4d, cosa.agents.prediction_engine.answer_tagger.split_identity@8f49340339, cosa.agents.prediction_engine.answer_tagger.make_split_judge@1114c89d10,
]
---
# The split answer judge

`cosa.agents.prediction_engine.answer_tagger` follows Rick's ruling of 2 Dec 2026, "Split the job". A model tags a forecast of a bare yes, and code decides whether it is a miss. Every other pair goes to the judge on [[judge-validation]], unchanged.

## Route and tags
- `make_split_judge` returns `judge( predicted_text, actual_text, asked, stance=None )`.
- A bare yes is stance `yes` with no answer text (`is_bare_yes`). It is tagged with the rubric `src/conf/prompts/answer-tagger-rubric.txt`. `build_user_prompt` shows the model only the question and the forecast, in tags no text can close.
- `parse_tags` reads `adds` (`none`, `condition` or `other`) and `changes_work` (`yes` or `no` for a condition, else null). A condition must quote the forecast.
- A step or a wait the standing process already requires, such as a memento before a clear, counts as `changes_work` `no`.

## The rule in code
- The default mode is `hybrid`, which Rick chose on 2 Dec. `hybrid_material_of` passes a bare yes tagged `none`, and every other pair goes to `answer_judge`.
- Mode `split` keeps the full split. `material_of` applies Rick's rule of 1 Dec: `none` passes, and so does a condition that does not change the work. A condition that changes the work is a miss, and `other` goes to `answer_judge`.
- Each verdict carries `route` (`tagger` or `judge`), the three tags and `tagger_reply`.

## Identity
- `split_identity` is the judge's identity plus `tagger_rubric_sha256`, `tagger_prompt_sha256` and `split_mode`. `check_identity` refuses a field only one side carries.
- `scoring run --split` and `flips --split` judge with it, in `--split-mode` (default `hybrid`), and the judge is given each pair's stance.
- `tag_checks pairs` runs a tagger sanity set, whose pairs name the tags expected on each side, once per identity. `tag_checks report` counts split runs: routes, rates, tag 1 against a blind reference and tag 2 against the labels.
