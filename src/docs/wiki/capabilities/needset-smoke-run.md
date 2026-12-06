---
capability: needset-smoke-run
pin_algorithm: py3.13.xd4331a/ts5.9.3
pins:
  - lupin_mcp.reuse_needset.smoke.parse_args@d7f6061408
  - lupin_mcp.reuse_needset.smoke.resolve_second_models@541859772e
  - lupin_mcp.reuse_needset.smoke.kind_split@9af7ff40ce
  - lupin_mcp.reuse_needset.smoke.Timed@265424ee74
  - lupin_mcp.reuse_needset.smoke.index_parts@aafee3c84e
  - lupin_mcp.reuse_needset.smoke.candidate_parts@307e96b916
  - lupin_mcp.reuse_needset.smoke.assemble_env@c288f16a30
  - lupin_mcp.reuse_needset.smoke.live_build_env@6d415d4343
  - lupin_mcp.reuse_needset.smoke.smoke_report@288b2c4bda
  - lupin_mcp.reuse_needset.smoke.main@dcce947413
---
# Need set: smoke run

A small live run of ten needs that measures and sets no pass bar. It takes a test-only kind split and a named commit, and marks every need smoke. The drafting it drives is on [[needset-drafting-run]].

## Time of day
- A live run goes ahead at any hour. No clock check is made, and the record carries no window field. Older records that carry `window_lifted_by` are history and are not read.

## Arguments
- `parse_args` reads the command line. The root, output folder, source commit, seed, vector folders and the three matched-kind counts are required.
- `resolve_second_models` fills each named model argument the caller left out with the `reuse need second model` INI value, read at call time. An argument that holds a model id is left alone, and a blank or absent key raises `CodeHealthSettingError`. The drafting runs that share these arguments call it too.
- `kind_split` returns the split the arguments name. No default stands in for the real split. `--partner-floor` is optional and off by default, so draws made without it are unchanged. `--total` and `--none` set the counts, ten and two by default. `--langs` names the repo's two languages, `ts,py` by default.

## Building the run
- `index_parts` builds the index of a tree and everything the run reads from it. A root that is neither the lupin tree nor a registered repo raises `NOT_LUPIN_TREE`. In another repo the duplicate finder also reads Dart files, and twin ids take the `<repo>:` prefix.
- `candidate_parts` loads the live vector set and builds the word stage and the query embedder.
- `assemble_env` puts the index, the candidate parts and the model calls into a run environment. The seed pool is the eligible symbols with a row in the vector set. A symbol newer than the vector set is left out. It also opens a `SharedCallLog` at `ledger-calls.jsonl` and passes `--partner-floor` on as `screen_floor`.
- `live_build_env` first points `model_transport` at the `--cli-path` binary, or the SDK's own when none is given. The binary the ledgers name is then the one that runs.
- A path that is not an executable file raises `ValueError`. The environment is then built with the real drafter, second model and embeddings client.
- `Timed` times every model call and counts the ones that raise, by the model's label.

## Report
- `main` drafts `--total` needs, ten by default, and measures. It writes `needset-smoke.json` beside the plan, the drafts and the draft report, and returns the report.
- `smoke_report` gives the date, host, commit, split, languages and seed, plus the calls of both models and the failure rate. It states in a note that it is a measurement and not a pass bar.
