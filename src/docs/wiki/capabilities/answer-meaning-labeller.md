---
capability: answer-meaning-labeller
pin_algorithm: py3.13.xd4331a/ts5.9.3
pins:
  - cosa.agents.answer_meaning.rules.card_text_of@ca318cf5b1
  - cosa.agents.answer_meaning.rules.draft_of@8557bf6418
  - cosa.agents.answer_meaning.rules.is_cancelled@ae6bc7800b
  - cosa.agents.answer_meaning.rules.entry_of@61c99a8fcd
  - cosa.agents.answer_meaning.rules.pending_keys@fc11215d5c
  - cosa.agents.answer_meaning.labeller.model_id@72963a4143
  - cosa.agents.answer_meaning.labeller.annotator_of@e24f2a8ea5
  - cosa.agents.answer_meaning.labeller.allowed_relations@3d72cdd2ad
  - cosa.agents.answer_meaning.labeller.build_user_prompt@49eb79b33e
  - cosa.agents.answer_meaning.labeller.label@1596f89d2b
---
# Answer meaning labeller

Reads what one stored answer meant, field by field: plain code first, a model only for what is left. Rows are stored as [[rest-answer-meaning-record]]; runs are [[answer-meaning-labeller-runs]].

## Plain code (`rules`)
- `draft_of` reads one stored answer into a draft: stance, option ids, recommended match, empty selection, timeout or cancel. A card dismissed with the ✕ reads as cancel, with no field. `is_cancelled` is true for the cancelled marker, as plain text or as a JSON `cancelled` flag. `card_text_of` joins its title, message and abstract.
- A field with no relation is left to the model; `pending_keys` lists them. `entry_of` builds the stored entry of a field.

## The model (`labeller`)
- `label` makes at most one bounded Claude Code call per answer. `model_id` reads the model from the INI, and turns a tier name into that tier's model id; `annotator_of` names model, prompt version and schema.
- `allowed_relations` limits the model by field kind. `build_user_prompt` writes only named draft keys, so no forecast or id reaches the model.
- A failed or unusable reply leaves the field with no relation and adds `unreadable_payload`. A rate limit, dead login, unavailable service or spent cap is raised.
