---
capability: repo-tools-code-health-gate-settings
pin_algorithm: py3.13.xd4331a/ts5.9.3
pins:
  - cosa.repo.code_health_settings.index_exclude_files@04432d4abc
  - cosa.repo.code_health_settings.index_module_base@136fcfdc30
  - cosa.repo.code_health_settings.optional_relative_path@a8582956b0
  - cosa.repo.code_health_settings.merge_gates@2f86c9be3e
  - cosa.repo.code_health_settings.merge_gate_command@9c1c661b5b
  - cosa.repo.code_health_settings.markdown_scope_file@a54a67abbc
  - cosa.repo.code_health_settings.optional_commit@f4f37fe128
  - cosa.repo.code_health_settings.reuse_merge_gate_since@f8455eeb9a
  - cosa.repo.code_health_settings.reuse_shortlist_since@0a26431dbd
  - cosa.repo.code_health_settings.repo_model_transport@20c7952960
  - cosa.repo.code_health_settings.checkout_model_transport@15f1c3b8fb
  - cosa.repo.code_health_settings.origin_repo_name@7fd95b3b5b
  - cosa.repo.code_health_settings.checkout_repo_name@a05fcd6d77
  - cosa.repo.symindex.spec.index_skips@2d57cfc17f
  - cosa.repo.symindex.spec.module_base_of@4f5581605d
---
# Code-health settings: gates, model transport and index skips
More per-repo readers of `cosa.repo.code_health_settings`; the rules they share are on [[repo-tools-code-health-settings]].

## Merge gates
- `merge_gates` lists the gates of the per-repo job, from `doclint`, `reuse`, `repo-command` and `docstring-presence`. A blank key means no job. An unknown or repeated entry is refused, as is `repo-command` with a blank `merge_gate_command`.
- `reuse_merge_gate_since` and `reuse_shortlist_since` read a commit through `optional_commit`: 7 to 40 lowercase hex characters, or None when blank.
- `markdown_scope_file`, `index_module_base` and `wiki_dir` read one relative path through `optional_relative_path`: None when blank, refused when absolute or holding `..`.

## Model transport and repo name
- `repo_model_transport` returns `claude` (also for a blank key) or `agy`, and refuses any other word. `checkout_model_transport( root=None )` reads it for the checkout's fleet data folder name.
- `checkout_repo_name( root, registered )` returns that folder name when registered, else the registered name from `origin_repo_name`, else the folder name. `origin_repo_name` returns None when git gives no origin.

## Index skips and module base
- `index_exclude_files` reads path patterns such as `tool/test_*.py`; blank skips nothing by path.
- `index_skips( detected, settings )` returns `( skip_parts, skip_globs )`: a set `index exclude` replaces the detected names, and the patterns come from `index exclude files`.
- `module_base_of` returns the detected base for a blank `index module base`, else that folder. On disk it must be a directory unless `missing_ok`.
