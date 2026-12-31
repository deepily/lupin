---
capability: prediction-borrowed-pieces
pin_algorithm: py3.13.xd4331a/ts5.9.3
pins:
  - cosa.agents.prediction_engine.blank_case.is_blank_case@004584ffe1
  - cosa.agents.prediction_engine.category_classifier.CategoryClassifier@1c6c0bc795
  - cosa.agents.prediction_engine.category_classifier.keyword_pattern@fcf67445cf
  - cosa.agents.prediction_engine.category_classifier.keyword_in_text@2bf27b5831
  - cosa.agents.prediction_engine.proxy_decision_embeddings.ProxyDecisionEmbeddings@8d13c9b4cc
  - scripts.recategorise_prediction_decisions.recategorise@39731dfb42
  - scripts.recategorise_prediction_decisions.main@0daa277e88
---
# Pieces the forecaster took from the retired decision proxy
Three modules of `cosa.agents.prediction_engine` that outlived the trust system. The engine is on [[prediction-engine]].

## What they do
- `is_blank_case( record )` is True for a retrieved case that carries no usable answer, so it casts no vote. That is a `shadow` row, or one with an empty decision value.
- `CategoryClassifier` is the abstract classifier: `classify` returns a category and a confidence, and `get_categories` lists them.
- `keyword_pattern` finds a keyword as a whole word with its common endings, so "pip" never matches inside "pipeline".
- `keyword_in_text` is True when that pattern matches.
- `ProxyDecisionEmbeddings` stores past decisions with their question embeddings and finds similar ones for case-based retrieval.
- Its writes and searches are best-effort: a failure is logged, never raised, and a failed search returns an empty list.

## Re-categorising stored cases
- `src/scripts/recategorise_prediction_decisions.py` re-reads stored cases with the whole-word rule. Run it before turning on `prediction engine whole word classifier enabled`, so stored cases and new asks share one rule.
- `recategorise` counts the cases whose category would move, and the moves by old and new category. It skips a decision-proxy row, one with no response type or answer source `proxy`, a case with no question, and an `open_ended_batch` case.
- An `open_ended_batch` case stores its question texts, while a live ask is categorised from its message. Re-reading the stored text would give a category no live ask gets.
- `main` only reports unless `--write` is given. A write run first dumps each changing row's id and old category to `--dump-path`, or a stamped file under `io/`.
