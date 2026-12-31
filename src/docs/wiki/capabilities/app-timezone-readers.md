---
capability: app-timezone-readers
pin_algorithm: py3.13.xd4331a/ts5.9.3
pins:
  - cosa.config.app_timezone.InvalidAppTimezoneError@07c4aa3130
  - cosa.config.app_timezone.get_zone_for_key@fb1b5bc0d1
  - cosa.config.app_timezone.get_app_timezone@03183a0b2c
  - cosa.config.app_timezone.process_config_mgr@59c5b9aa3f
  - cosa.config.app_timezone.get_arbiter_journal_timezone@ed535a1757
  - cosa.config.app_timezone.read_arbiter_journal_timezone@2890049c0e
  - cosa.config.app_timezone.get_app_zone@f262347138
  - cosa.config.app_timezone.format_app_time@2eaccc8d47
---
# Time zone keys and their one reader

`cosa.config.app_timezone` is the only reader of the two INI keys that name a time zone. It has no default, and no caller may supply one. See [[configuration]].

## Keys
- The keys are `app timezone` and `arbiter journal local timezone`.
- `get_zone_for_key( config_mgr, key )` reads a key with `get_required` and checks the value against `zoneinfo`. It returns the stripped name.
- It raises `MissingConfigKeyError` for an absent or blank key. It raises `InvalidAppTimezoneError` for a name `zoneinfo` does not know.

## Wrappers
- `get_app_zone( config_mgr )` returns the `get_app_timezone` zone as a `ZoneInfo`.
- `get_app_timezone` and `get_arbiter_journal_timezone` fix the key for a manager the caller holds.
- `read_arbiter_journal_timezone` builds the manager from `LUPIN_CONFIG_MGR_CLI_ARGS` first. It raises `ValueError` when no configuration is loaded.
- `process_config_mgr( started_config_mgr )` returns the app's manager when startup has set it. Before startup `lupin_app.main.config_mgr` is `None`, as in a test process or a smoke block, so it loads the process configuration instead. Its start-up banner goes to stderr. `model_spec` uses it too when no manager is passed. The notification queue and the notifications router use it before calling `get_app_timezone`. It raises `ValueError` when no configuration is loaded.

## Times a person reads
- `format_app_time( value, config_mgr )` renders an aware time or ISO string as `2026.12.31 at 11:20:36` in the app zone.
- A naive time, a non-time or an unreadable zone comes back as given. It never raises, and it is for message text only.

## Don't
- Do not catch these errors to fall back to a zone. A missing zone is meant to stop the caller.
- `InvalidAppTimezoneError` is a `ValueError`, so an `except ValueError` also catches it.
