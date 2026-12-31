---
capability: duplicate-check-candidates
pin_algorithm: py3.13.xd4331a/ts5.9.3
pins:
  - cosa.repo.duplicate_check.body_vectors.body_text@c765892c19
  - cosa.repo.duplicate_check.body_vectors.engine_tag@73eaf52263
  - cosa.repo.duplicate_check.body_vectors.ensure_vectors@2d53d3b675
  - cosa.repo.duplicate_check.candidates.build_pool@5aa79c432f
  - cosa.repo.duplicate_check.candidates.candidate_rows@3ff3492f07
  - cosa.repo.duplicate_check.candidates.candidates_for@ae0ccf4fb7
  - cosa.repo.duplicate_check.candidates.embedding_list@90fe1ae718
  - cosa.repo.duplicate_check.candidates.outside_pool@c4669d0ab8
  - cosa.repo.duplicate_check.candidates.partner_map@4fbdce1f26
  - cosa.repo.duplicate_check.candidates.same_slot@f80b350738
  - cosa.repo.duplicate_check.candidates.structural_list@e66a15e107
  - cosa.repo.duplicate_check.candidates.word_index@89acdb2f6b
  - cosa.repo.duplicate_check.candidates.word_list@9e5273886b
  - cosa.repo.duplicate_check.structural.clone_pairs@7e597bc8a3
  - cosa.repo.duplicate_check.structural.parse_jscpd@d21faa33ba
  - cosa.repo.duplicate_check.structural.python_clones@c57b6e0b42
  - cosa.repo.duplicate_check.structural.run_jscpd@73f07ec623
  - cosa.repo.duplicate_check.structural.script_clones@3f36ab5eaa
  - cosa.repo.duplicate_check.structural.dart_clones@336bec2551
---
# Duplicate checker: candidate stage
For each new definition, three ranked lists are joined by rank fusion into a short candidate row for the judge.
- `body_text` returns the text that is embedded and whether it was cut. `engine_tag` names the engine, so another engine's vectors are never reused.
- `ensure_vectors` embeds every definition and reads earlier embeddings from a cache keyed by text sha. Each batch is written to the cache as it returns, so a crash part way keeps the batches already done. It passes `REFUSAL_LIMIT` (32) to `embed_all`, so a saturated embeddings service stops the check with `SERVICE_SATURATED` instead of halving and retrying batch after batch. With the model server switched off and every vector cached, it reuses that folder and switches nothing on. A missing vector switches the server on ([[repo-tools-model-server-power]]).
- `build_pool` gathers the definitions a candidate may come from, with unit-length vectors. `same_slot` says whether two are one definition or its redefinition.
- `embedding_list` lists the nearest by cosine. `word_index` and `word_list` rank by shared words with BM25. Each takes `same_language=False`, and with it True drops candidates in another language.
- `structural_list` lists structural clones, with the same `same_language` flag. `partner_map` turns clone pairs into partners, and `outside_pool` counts partners not in the pool.
- `candidates_for` fuses the three lists for one definition. `candidate_rows` does so for every new definition. Both take `same_language` and pass it to the three lists. A repo set to one language then offers each definition candidates in its own language only.
- `run_jscpd( root, dirs, cfg, formats=JSCPD_FORMATS )` runs the installed jscpd with the frozen maximum file size, because jscpd skips a larger file without a word. `formats`, the jscpd `--format` list, is a parameter because the frozen configuration does not hold it. `parse_jscpd` turns its report into pairs.
- `python_clones` and `script_clones` map the pairs of `dups` onto Python and script definitions. A script definition pairs with script definitions only. A repeated name is numbered `~2`, `~3` as dups numbers it, and a left-out repeat keeps its slot.
- `dart_clones` maps the `dups` pairs among Dart files onto Dart definitions, which pair with Dart ones only.
- `clone_pairs` merges the pair lists of both sources. The index-side ranking is on [[candidate-stage]].
