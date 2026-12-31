---
capability: repo-tools-code-health-settings
pin_algorithm: py3.13.xd4331a/ts5.9.3
pins:
  - cosa.repo.code_health_settings.CodeHealthSettingError@3886071770
  - cosa.repo.code_health_settings.repo_key@30bc8ac55c
  - cosa.repo.code_health_settings.read_text@4dbb975cea
  - cosa.repo.code_health_settings.read_entries@33aa6dc865
  - cosa.repo.code_health_settings.read_positive_int@d3ba262ce5
  - cosa.repo.code_health_settings.read_optional_positive_int@465376f0fe
  - cosa.repo.code_health_settings.check_relative@cc2a90655b
  - cosa.repo.code_health_settings.index_languages@b2c9ea1451
  - cosa.repo.code_health_settings.relative_paths@c9b0c77bdb
  - cosa.repo.code_health_settings.index_exclude@cacd233598
  - cosa.repo.code_health_settings.wiki_dir@05d5c17890
  - cosa.repo.code_health_settings.filed_title_prefix@2ee0b01577
  - cosa.repo.code_health_settings.duplicate_check_ceiling@43d8bd203d
  - cosa.repo.code_health_settings.purpose_jobs_per_hour@c730a8d33e
  - cosa.repo.code_health_settings.jev_token_limit@1314be1287
  - cosa.repo.code_health_settings.data_subdir@074c3255ea
  - cosa.repo.code_health_settings.data_dir@0e71aba9d8
  - cosa.repo.code_health_settings.repo_settings@f13bd52374
  - cosa.repo.code_health_settings.repo_of@d955f04565
  - cosa.repo.code_health_settings.registry_repo_names@1c2ebff5fe
  - cosa.repo.code_health_settings.name_mismatches@07f8a1b7c2
  - cosa.repo.code_health_settings.check_registry_names@c4061ea4ba
  - cosa.repo.symindex.spec.detected_spec@7a0be26984
  - cosa.repo.symindex.spec.configured_dirs@f254442193
  - cosa.repo.symindex.spec.check_module_base@3373953a56
  - cosa.repo.symindex.spec.override_spec@96cb733d49
---
# Code-health settings: per-repo keys in Lupin's INI
`cosa.repo.code_health_settings` reads the code-health settings of one repo through `ConfigurationManager`. Each per-repo key is named `external repo <name> <kind>`, and one global key, `code health data subdir`, names the data folder. Every key has a twin in `src/conf/lupin-app-splainer.ini`.
## Rules
- A blank or absent detection key (`index languages`, `index source dirs`, `index test dirs`, `index exclude`, `wiki dir`) means detect. A blank `index exclude files` skips no file by its path. The reader returns an empty list, or None for `wiki dir`.
- `filed title prefix` falls back to the repo name in capitals inside brackets. `data_subdir` falls back to `code-health`, and `data_dir( root )` is `<fleet data root>/<data subdir>`, outside the repo tree.
- `duplicate check ceiling` and `jev token limit` have no code default. `read_positive_int` refuses a blank, zero, negative or non-numeric value and names the key. `duplicate check daily cap` and `purpose jobs per hour` may be left unset. `purpose_jobs_per_hour( config, name )` returns None then, so that repo's purpose-line jobs are not held back; `candidate_build` passes it to `BoundedJobWriter` as `jobs_per_hour`. Both go through `read_optional_positive_int`, which returns None for a blank or absent key and otherwise refuses what `read_positive_int` refuses. A path entry is refused when absolute or holding `..`. An `index exclude` entry is refused when it holds a slash. An `index exclude files` entry is a path pattern such as `tool/test_*.py`, matched against the whole path by pathlib's full_match. `reuse merge gate since` and `reuse shortlist since` each hold a commit or nothing; `optional_commit` refuses any other text. The :8000 per-repo reuse step passes them to the gate as `--since` and `--shortlist-since`. A blank key checks everything since the merge base and leaves the shortlist check off. A language outside py, ts and dart is refused.
- `repo_of` names a registry job's repo (lupin without the key). `registry_repo_names` lists the repos with a row in `src/conf/job-registry.json`, and `name_mismatches` reports a name that differs from its checkout's directory name. `check_registry_names( registry, config )` raises, naming each repo whose name differs from its directory name or that lacks `external repo <name> path`. An empty registry also raises.
- `spec_for( root, config, name )` and `tests_spec( root, config, name )` read the `index` keys, which `repo_settings` gathers with `wiki_dir` and the title prefix. With no config they return the detected spec, `detected_spec`. `override_spec` applies the keys field by field. Source dirs go to the roots of each listed language: py to `py_roots`, ts to `js_roots`, dart to `dart_roots`. A source or test dir that is not a directory is refused, naming the key. `configured_dirs` and `override_spec` take `missing_ok`, which leaves a missing dir out instead. When none exists the listed languages have no roots. The daily check passes it, because its root may be an older commit. `index_languages( config, name )` reads the listed languages, and an empty list means detection.
- Exclude names replace the skip set, and `tests_spec` still lets `tests` through. The librarian, filing and daily-check modules adopt the other keys in later steps. `module_base` is `src` for a lupin tree and the root otherwise, unless `index module base` names another folder. With the root as base, `check_module_base` refuses Python dirs that all lie under `src/`. With any other base it refuses a Python dir outside it. With `on_disk=False`, `override_spec` takes dirs as paths and looks for none. The gate, transport and skip settings are on [[repo-tools-code-health-gate-settings]].
