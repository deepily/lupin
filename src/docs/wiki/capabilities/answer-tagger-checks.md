---
capability: answer-tagger-checks
pin_algorithm: py3.13.xd4331a/ts5.9.3
pins:
  - cosa.research.judge_validation.tag_checks.read_tag_pairs@6ab74c2c0d
  - cosa.research.judge_validation.tag_checks.run_tag_pair@60d189a25b
  - cosa.research.judge_validation.tag_checks.tag1_counts@5fd35dc490
  - cosa.research.judge_validation.tag_checks.run_counts@b8986afab1
  - cosa.research.judge_validation.tag_checks.build_tag_report@9598fdae3e
  - cosa.research.judge_validation.tag_checks.main@65b6352056
---
# Answer tagger checks

`cosa.research.judge_validation.tag_checks` checks the tags of the split judge on [[answer-split-judge]]. Its two steps are `pairs`, a sanity set run once per identity, and `report`, counts over split runs.

## The sanity set (`pairs`)
- `read_tag_pairs( path )` reads `{ "pairs": [ ... ] }`. Each pair carries `id`, `kind`, `message`, `stance`, `actual_text`, `matching_text` and `altered_text`.
- Each pair also names `expected_matching` and `expected_altered`, each `{ adds, changes_work }` from the tagger's tag sets. A missing field, a repeated id or an unknown tag raises ValueError.
- `run_tag_pair( judge, pair )` tags both sides once, with the pair's stance. A row passes only when both sides carry their expected tags.
- An unreadable reply does not pass, and the row's `error` holds the reason.
- `main pairs` records the split identity of `--split-mode` in the folder. It runs the set through `flips.run_set` with a `tagger-` file prefix, so one identity runs one set once.
- It prints the passed count and the misses, and exits 0 when every pair passed, 1 when one did not and 2 when refused.

## The counts (`report`)
- `tag1_counts( verdicts, reference, exclude )` counts tag 1 (`adds`) of one run against a blind reference, leaving out the excluded ids.
- A reference item with no tag in the run counts as `untagged`. Its confusion keys read `<reference> -> <run>`.
- `run_counts` gives one run's routes, its `adds` counts, right forecasts passed, wrong ones caught and unreadable replies. It also gives tag 1 with and without the exclusions.
- Its tag 2 count covers items tagged `condition` by both the reference and the run, with a settled label. It agrees when `changes_work` yes matches a label of True.
- `build_tag_report( runs, labels, reference, exclude )` holds `run_counts` per run, in order. `differ` counts the shared pairs whose material call, `adds` or `changes_work` differs between runs.
- `main report` reads repeatable `--verdicts` files, `--labels` and `--reference`, and prints the report as JSON. A verdict under a different identity from the first is refused with exit 2.

## Don't
- Don't read a report as a pass line. It counts only; adoption is decided on [[judge-validation]].
