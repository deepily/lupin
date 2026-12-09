---
capability: duplicate-check-proof-command
pin_algorithm: py3.13.xd4331a/ts5.9.3
pins:
  - cosa.repo.duplicate_check.proof.proof_cli.load_run@a7b8805f04
  - cosa.repo.duplicate_check.proof.proof_cli.run_provenance@1d26ea0308
  - cosa.repo.duplicate_check.proof.proof_cli.monolith_spec@dd3b46a501
  - cosa.repo.duplicate_check.proof.proof_cli.check_originals@18cf7cbebe
  - cosa.repo.duplicate_check.proof.proof_cli.plant_failures@04b771fe12
  - cosa.repo.duplicate_check.proof.proof_cli.rewrite_sources@73c700fda3
  - cosa.repo.duplicate_check.proof.proof_cli.staged_name@9954b3a871
  - cosa.repo.duplicate_check.proof.proof_cli.stage_pool@814d647043
  - cosa.repo.duplicate_check.proof.proof_cli.check_found@ace172d09d
  - cosa.repo.duplicate_check.proof.proof_cli.staged_pairs@2e551f1fa8
  - cosa.repo.duplicate_check.proof.proof_cli.structural_source@c48304283b
  - cosa.repo.duplicate_check.proof.proof_cli.build_spec@f985340796
  - cosa.repo.duplicate_check.proof.proof_cli.label_state@8ec08d23ed
  - cosa.repo.duplicate_check.proof.proof_cli.read_supplement@df61e47244
  - cosa.repo.duplicate_check.proof.proof_cli.trial_state@d160c5852a
  - cosa.repo.duplicate_check.proof.proof_cli.base_wiring@1c74fccdfb
  - cosa.repo.duplicate_check.proof.proof_cli.live_parts@0bd430cac9
  - cosa.repo.duplicate_check.proof.proof_cli.proof_ledger@a993799e54
  - cosa.repo.duplicate_check.proof.proof_cli.main@26a968d594
  - cosa.repo.duplicate_check.proof.proof_cli.json_stdout@8fc89b4c01
---
# Duplicate checker proof: the command
Builds `proof_run`'s spec and wiring from a labelling run folder, then checks them (`--check`) or runs the proof once. The run folder comes from [[duplicate-check-proof-label-packets]] and [[duplicate-check-proof-label-planting]]; the labels from [[duplicate-check-proof-label-loader]]; the run itself is [[duplicate-check-proof-run]].

## What it does
- `load_run` reads `key/planted.json` and `key/answer-key.json`. It also returns the key's `source_commit` and `index_generation`, or None for a key written before they were recorded. `run_provenance` returns both or raises `PROVENANCE_MISSING`; the 25 Oct run's commit is inferred, not recorded. `monolith_spec` turns the key's monolith items into pairs, and names any id the pinned monolith does not define.
- `check_originals` refuses a tree whose planted originals changed since planting. `build_spec` assembles the spec and calls it. It carries the label `provenance`, the list of `unsure_pairs` and the `excluded` map (empty by default), all from [[duplicate-check-proof-label-loader]].
- `plant_failures` lists the planted pairs both reviewers labelled False; a pair either has not labelled is not one. `label_state` reads the two labels files, plus a third rater's file and a supplement when given, and says what is owed. Given `exclusions`, a map of pair key to reason for unresolved pairs to leave out, it also returns `excluded`. That holds each pair's reason and every rater's leaning (same job or not). `read_supplement` builds the supplement from `--supplement-key` and two `--supplement-labels`, plus `--supplement-third` for a third rater's file on its disputed pairs. It refuses the key or files without each other, and any use with `--trial`. `trial_state` does the same for the one file of a trial run.
- `rewrite_sources` finds each rewrite's file under `key/rewrites/<NNN>/`. `stage_pool` copies the pool into one temporary tree: server and monolith files under `tree/`, each rewrite under `proof-new/<NNN>/`, so a rewrite never overwrites its original.
- `staged_pairs` finds the structural clone pairs of the whole pool in that tree and maps them back to pool ids. With Dart in the pool, jscpd also reads the dart format and dups runs over the staged Dart files. The analyzer's scratch project sits under the data folder of `root`, never under the staged tree. It hands dups every staged definition, because dups numbers a repeated name `~2` before the node cut. It keys a staged definition by file and line span, not name, because a class-member rewrite is recorded as `destroy` but extracted as `PlantedWrapper.destroy`. `check_found` raises if a pool definition is missing from the staged tree. `structural_source` caches `staged_pairs` by the pool's ids, so the second slot stages nothing. `base_wiring( ..., root=None )` builds the wiring the proof and the daily check share, short of the ledger. Its data folder is the code-health folder of `root`, the checked repo's checkout, else the project root. Its backend follows the checked repo's `external repo <name> model transport` setting. That is the Claude Code one for `claude`, the default. For `agy` it is `judge.AgyBackend`, a direct agy call through `model_transport` ([[duplicate-check-judge-and-pipeline]]). It sends the judge model under the name set by `duplicate check agy judge model`. A blank agy judge model, or any other transport word, raises `CodeHealthSettingError`, and an agy judge model that `agy models` does not list raises `ValueError`. It writes nothing, though an agy backend pins the agy binary for the process. `live_parts` wires the real tree with it and writes nothing. It reads no monolith when the root is not a Lupin checkout, since no other repo has that stratum. It uses the root's own data folder. `main` is the command.
- `proof_ledger` makes the record folder and the judge ledger, bound with `judge.ledger_binding`. The folder is the proof's own unless a trial run names one. Only a real run calls it, and a real run needs `--claude-cli-path`. `main` prints its JSON through `json_stdout`, and banners go to stderr, so `json.loads` of stdout works. The owed flag pairs are added by [[duplicate-check-proof-flag-items]]. A change of Claude Code version makes `proof_ledger` refuse the ledger; the daily check uses [[duplicate-check-daily-ledger]] instead.

## Don't
- Don't run without `--check` first; it prints the pool, pair and label counts, makes no model call and writes nothing.
- Don't give `main` a run folder planted under another `config_sha`; it refuses.
