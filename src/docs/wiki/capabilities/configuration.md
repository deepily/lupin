---
capability: configuration
pin_algorithm: py3.13.xd4331a/ts5.9.3
pins:
  - cosa.config.configuration_manager.singleton@1206695711
  - cosa.config.configuration_manager.ConfigurationManager.__init__@06546422b1
  - cosa.config.configuration_manager.ConfigurationManager.init@a7dbb70162
  - cosa.config.configuration_manager.ConfigurationManager.get@4823b81d18
  - cosa.config.configuration_manager.ConfigurationManager.get_required@05c9dab6fc
  - cosa.config.cache_registry.register_invalidator@5a214bf5f2
  - cosa.config.cache_registry.invalidate_all@180d5fb949
  - cosa.rest.dependencies.config.get_config_manager@003624209d
  - cosa.config.switch_reader.read_switch@af3b452e5b
  - cosa.config.configuration_manager.ConfigurationManager@abbdf8929e
  - cosa.config.configuration_manager.MissingConfigKeyError@f0a6466fda
---
# Configuration manager

`ConfigurationManager` reads one block of `src/conf/lupin-app.ini`. For the API key side see [[utils-config-secrets-and-vertex]].

## Building it
- `singleton` wraps the class, so the name is a function. The first construction wins and later arguments are ignored. `_reset_singleton=True` rebuilds it, and there is no lock.
- Callers pass `env_var_name="LUPIN_CONFIG_MGR_CLI_ARGS"`. Its value is space-separated `name=value` tokens and must carry `config_path`, `splainer_path` and `config_block_id`. Text after a second `=` in a token is dropped.
- Both paths get the project root in front: `LUPIN_ROOT`, else a warning and `/var/lupin`. In `config_block_id`, `+` becomes a space, so `Lupin:+Development` is `Lupin: Development`.
- At construction only that token picks the block, and `LUPIN_ENV` does not. `/api/init` later switches it. The INI holds Production, Development, Testing, Testing-GCS and Baseline, plus a `default` block with a few keys. Passing no arguments, or both an env name and paths, raises `ValueError`. A missing INI file or block raises `AssertionError`.

## Overrides and defaults
- Extra tokens set keys through `set_config`, which writes memory only. Tokens split on spaces, so a key containing a space cannot be overridden. Most INI keys contain spaces.
- Values may hold `${VAR}`. `get` and `get_required` expand it on every read, and an unset variable stays literal.
- A block may `inherits` another block or an INI file. A key in the `default` block applies only when a block neither sets it nor inherits it. An immutable key, one that starts with `@_`, is the exception: its `default` value always wins. `init()` re-reads the file in place. It drops the token overrides and any `set_config` values.

## Reading
- `get( key, default, silent, return_type )` with a missing key and a default prints a banner unless `silent` or `mute_splainer`, then returns the converted default. With no default it prints a banner and returns `None`, whatever `silent` or `mute_splainer` say. A missing key never raises. A bad `return_type` raises `ValueError`, except for a missing key with no default, which returns `None` first.
- `get_required` raises `MissingConfigKeyError` for an absent key or a blank value. The error names the key, the block and the config path. `exists` is case-insensitive and tells whether a key is in the block. `in_config` is its deprecated twin, and `get_keys` lists the keys. `print_configuration`, `print_sections` and `splain_me` print to the console.
- `return_type` is `boolean`, `float`, `int`, `string`, `list-string`, `json` or `dict`. `bool` raises `ValueError`. Boolean is true only for the text `true`, so `yes` and `1` read false. Any type starting `int` or `str` is accepted. The splainer file loads at construction and again on `init()`, from `splainer_path` with the root put in front once. Values are read as written, so a `%` in an explanation is only a character. The file is opened directly, so a missing one raises `FileNotFoundError` and the splainer is never silently empty. `splain_me( key )` prints the explanation from the file's `default` section, or an error line when the key has none. Before `7601dd2b8` the root was put in front of a full path and the read skipped the missing file, so the splainer was empty everywhere.

## Cache invalidation and the app
- `register_invalidator` stores a named function and raises `ValueError` for an empty name, `TypeError` for a non-callable. `invalidate_all` runs each outside the lock, catches `BaseException` per function and returns the names that succeeded. Three register at import: `dm_length_thresholds`, `prediction_engine` and `scope_registry`. `snapshot_mgr` registers in the app's startup. Only the `/api/init` handler calls `invalidate_all`, right after `init()`.
- `get_config_manager` in `cosa.rest.dependencies.config` builds one manager lazily in a module global. The speech and voice persona routers define their own functions of that name.
- `read_switch( manager, key, default, on_unreadable )` in `cosa.config.switch_reader` reads one boolean switch with `return_type` boolean. It returns the manager's answer. When the manager or the read raises, it prints `on_unreadable( error )` and returns False, so a missing or malformed settings file reads as off. The caller passes the manager class and keeps its own key, default and printed line.
