---
capability: prediction-candidate-filter
pin_algorithm: py3.13.x918c89/ts5.9.3
pins:
  - cosa.agents.prediction_engine.candidate_filter.thin_candidates@942d13e31b
  - cosa.agents.prediction_engine.candidate_filter.rank_with_category@50a90cea9d
  - cosa.agents.prediction_engine.candidate_filter.lexical_candidates@878e251916
---
# Prediction candidate filter

The rules that choose which retrieved cases may vote on a forecast ([[prediction-engine]]). Every switch ships off.

## What it does
- `thin_candidates` drops retry copies and over-represented question templates, then cuts to the neighbour limit. A retry group keeps its earliest voted case, else its earliest.
- `rank_with_category` merges a same-category and an any-category retrieval. A case of the asked category is ranked as nearer by the boost, and the reported similarity is unchanged.
- `lexical_candidates` ranks cases by BM25 over the words their question shares with the ask. A case sharing no word is left out.

## Settings
The INI keys start with `prediction engine`:
- `candidate retry dedupe enabled`, `candidate template cap enabled` and `candidate template cap` (3).
- `category as ranking` and `category rank boost` (0.05).
- `lexical candidates enabled` and `lexical candidates mode`: `fused` merges the word ranking with the cosine one, `lexical` replaces it.

## Invariants
- With either thinning switch on, the engine fetches extra cases, so a dropped copy's place goes to the next nearest case.
- The engine refuses a cap below 1, an unknown mode, and lexical candidates with a retrieval metric other than cosine.
