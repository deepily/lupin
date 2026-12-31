---
capability: agent-ini-config-loader
pin_algorithm: py3.13.xd4331a/ts5.9.3
pins:
  - cosa.agents.shared.config_loader.load_kwargs_from_ini@f500fc4304
  - cosa.agents.shared.config_loader.load_dataclass_from_ini@d57cdf477c
  - cosa.agents.shared.config_loader.model_field@73be90fe01
  - cosa.agents.shared.config_loader.required_model_id@68bab04a31
  - cosa.agents.shared.config_loader.required_positive_int@9d680bd9bb
  - cosa.agents.shared.config_loader.required_non_negative_float@cec3da842f
  - cosa.agents.shared.config_loader.required_text@b9456d63a1
---
# Agent INI config loader

The one loop the expediter, swe-team and deep research config dataclasses share to read their fields from the INI file. The INI itself is in [[configuration]].

## What it does
- `load_kwargs_from_ini( cls, config_mgr, key_map, debug=False, label=None, silent=False )` reads one INI value per mapped field and returns them as constructor keywords.
- The read type follows the field type: `boolean` for bool, `int` for int, `float` for float and `string` for anything else. A type written as a string such as `bool` counts too.
- A field missing from the INI takes its dataclass default. A `model_field` field has none: a missing or blank key raises `MissingConfigKeyError`. A tier name it holds becomes that tier's model id ([[util-model-tiers]]). With `debug` it prints one line per field naming the INI key.
- With `silent=True` every read passes `silent=True`, so the manager prints no banner for a key the INI lacks. With `silent=False` the argument is left out.
- `load_dataclass_from_ini` calls the same loop and returns `cls( **kwargs )`.
- `model_field( key )` declares a config field with no code default. A constructor call that omits it reads `key` through `required_model_id`.
- `required_model_id( key, config_mgr=None )` reads one model setting from the INI with `get_required`, at call time. A tier name returns that tier's id, and a full id returns unchanged. With no manager it builds its own and sends the banner to stderr.
- `required_positive_int( key, config_mgr=None )` reads one INI count with `get_required`, at call time. A missing key raises `MissingConfigKeyError`, and a value under 1 raises `ValueError`. `required_non_negative_float` does the same for a length in seconds, and refuses one below 0.

## Don't
- Don't map a name that is not a field of the class. It raises `KeyError`.

## Invariants
- Every mapped field must have a default, because the default is passed to the reader. The exception is a `model_field`, which is read with `get_required`.
- `BugFixExpediterConfig`, `SweTeamConfig` and `TestFixExpediterConfig` use it.
- `PodcastConfig` reads its 31 scalar fields through it with `silent=True`; hosts, voices, languages and owner email stay its own.
- `PresentationConfig` reads through `load_kwargs_from_ini` with a module key map, then turns a blank slide count into `None`.
- `ResearchConfig` reads through `load_kwargs_from_ini` with `silent=True`, then turns a blank `audience_context` into `None` and prints its own one debug line.

- `required_text( key, config_mgr=None )` reads one INI key that must hold text and has no default in code. It reads when called, and raises `MissingConfigKeyError` naming the key, the block and the file when the key is absent or blank. Building the process's own manager writes its start-up banner to stderr, never stdout.
