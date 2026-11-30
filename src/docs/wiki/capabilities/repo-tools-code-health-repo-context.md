---
capability: repo-tools-code-health-repo-context
pin_algorithm: py3.13.x918c89/ts5.9.3
pins:
  - cosa.repo.code_health_settings.repo_context@ec4ee23de3
  - cosa.repo.code_health_settings.read_required_text@8d2476f0d9
  - cosa.repo.code_health_settings.read_languages@e2caf0bb31
  - cosa.repo.code_health_settings.duplicate_check_languages@2aad49176e
  - cosa.repo.code_health_settings.duplicate_check_same_language_only@eff6bb8e8e
---
# Which repo is this, and its language settings
More readers of `cosa.repo.code_health_settings`. The other per-repo settings are on [[repo-tools-code-health-settings]].

## The repo context
- `repo_context( root )` answers which repo a checkout is: its name, settings, data folders, task project, title prefix, triage owner, accountable manager and manager roster.
- The name is the fleet data folder name, so a worktree answers with its main repo's name.
- A checkout not named in `external repos` is refused, as is a blank triage owner or accountable manager.
- `read_required_text( config, key )` reads a key that has no default. A blank or absent value raises `CodeHealthSettingError` naming the key.

## Duplicate check languages
- `read_languages( config, key )` returns the listed tokens, each `py`, `ts` or `dart`. A blank key gives an empty list, and any other token is refused.
- `duplicate_check_languages( config, name )` reads one repo's list, with `ts` meaning any script file. A blank key means `py` and `ts`.
- `duplicate_check_same_language_only( config, name )` is True only for `true`. A blank key or `false` is False, and any other word is refused.
