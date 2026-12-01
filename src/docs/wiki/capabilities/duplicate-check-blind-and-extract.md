---
capability: duplicate-check-blind-and-extract
pin_algorithm: py3.13.x918c89/ts5.9.3
pins:
  - cosa.repo.duplicate_check.blind.assert_blind@44209a6a27
  - cosa.repo.duplicate_check.blind.redact_tool_names@03c8a313df
  - cosa.repo.duplicate_check.blind.blind_definition@772d3c1de8
  - cosa.repo.duplicate_check.blind.candidate_order@f1e6d8fe1a
  - cosa.repo.duplicate_check.blind.opaque_id@a27114c110
  - cosa.repo.duplicate_check.blind.relative_path@2d6d6b1b07
  - cosa.repo.duplicate_check.blind.scrub_tokens@8f47aa59e9
  - cosa.repo.duplicate_check.blind.strip_comment_lines@1add6a8e41
  - cosa.repo.duplicate_check.errors.DuplicateCheckError@e28f044c60
  - cosa.repo.duplicate_check.extract.completeness@365de72b11
  - cosa.repo.duplicate_check.extract.definition_id@02d329f84e
  - cosa.repo.duplicate_check.extract.extract_python@754ecf32d2
  - cosa.repo.duplicate_check.extract.extract_script@38a377efc8
  - cosa.repo.duplicate_check.extract.extract_tree@3803986534
  - cosa.repo.duplicate_check.blind.breaching_ids@fae4d8bccc
  - cosa.repo.duplicate_check.extract.extract_dart_definitions@7257b5aa6f
---
# Duplicate checker: blinding and extraction
The semantic duplicate checker counts surplus copies a run wrote. This page covers what goes in: every definition, and the blinding of what the judge sees.
- `extract_tree( root, files, origin, data_root=None )` extracts every definition of the given Python, script and Dart files, in that order. It also accounts for what could not be read: `skipped_python`, `skipped_script`, `skipped_dart`, `script_accounts` and `dart_accounts`. A Dart file without `data_root`, the target repo's data folder, raises `ValueError`. `extract_python` and `extract_script` read one file kind each.
- `extract_dart_definitions` reads Dart files through the analyzer, one record per definition with a body, with its `kind`. A missing dart or analyzer raises `DEPENDENCY_MISSING`.
- `extract_python` includes nested and private definitions. It reads the repo's `index *` keys for its spec. A configured source dir that does not exist counts as empty, since the root may be an older commit. `extract_script` takes the compiler's own node count.
- `completeness` refuses a partial extraction of script or Dart files. It refuses a skipped file, and a file whose reported plus anonymous count differs from the parser's own. `definition_id` is `d-` and ten hex digits of a sha256.
- `blind_definition` returns what the judge may see of a definition. With `redact_tools` it swaps each reuse-tool name left in a field for the word `TOOLNAME` (`redact_tool_names`), longest name first. A definition that names a reuse tool is then still judged. Without it the name is a breach. `opaque_id` replaces its id with `x-` and ten hex digits.
- `scrub_tokens` builds the list of reuse-tool tokens and arm labels. `strip_comment_lines` removes comment lines that hold one.
- `assert_blind` refuses text that still carries a scrub token. `relative_path` drops a worktree prefix.
- `breaching_ids` names the definitions that `blind_definition` would refuse, as sorted ids, given the same `redact_tools` flag. It blinds nothing for use.
- `candidate_order` orders blinded definitions by the sha of their opaque ids, so position tells nothing.
- `DuplicateCheckError` names every failure by a code, so a caller never reads a message. See [[duplicate-check-candidates]] and [[duplicate-check-judge-and-pipeline]].
