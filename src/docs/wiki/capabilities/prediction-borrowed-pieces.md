---
capability: prediction-borrowed-pieces
pin_algorithm: py3.13.x58e977/ts5.9.3
pins:
  - cosa.agents.prediction_engine.blank_case.is_blank_case@004584ffe1
  - cosa.agents.prediction_engine.category_classifier.CategoryClassifier@1c6c0bc795
  - cosa.agents.prediction_engine.category_classifier.keyword_pattern@fcf67445cf
  - cosa.agents.prediction_engine.category_classifier.keyword_in_text@2bf27b5831
  - cosa.agents.prediction_engine.proxy_decision_embeddings.ProxyDecisionEmbeddings@8d13c9b4cc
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
