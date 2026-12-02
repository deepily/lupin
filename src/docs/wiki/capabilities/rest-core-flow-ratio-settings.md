---
capability: rest-core-flow-ratio-settings
pin_algorithm: py3.13.x58e977/ts5.9.3
pins:
  - cosa.rest.flow_ratio_settings.settings_override_path@ccb75150dd
  - cosa.rest.flow_ratio_settings.override_path@f6c4683cc4
  - cosa.rest.flow_ratio_settings.get_window_hours@dabc60bcf2
  - cosa.rest.flow_ratio_settings.get_allow_below@873d45af3b
  - cosa.rest.flow_ratio_settings.get_enforcement_active@74f3e59fae
  - cosa.rest.flow_ratio_settings.set_overrides@c210f272c4
  - cosa.rest.flow_ratio_settings.clear_overrides@1087dde9bd
  - cosa.rest.flow_ratio_settings.current_settings@d86955eea4
  - cosa.rest.flow_ratio_settings.get_free_creates@82ac176407
---
# Flow-ratio settings

The window, threshold, free creates and enforcement switch for the closed-to-new task ratio gate. One module holds them so the endpoint header and the create gate cannot disagree. The task store is on [[task-store]].

## Layers
- A persisted override file wins. A non-numeric stored window, threshold or free-creates value skips the INI and takes the built-in fallback. The boot default is the INI: `task flow ratio window hours`, `task flow ratio allow below` and `task flow ratio free creates`. So is `task flow ratio enforcement active`. A built-in fallback is last.
- `settings_override_path( filename )` is `$LUPIN_FLOW_RATIO_DIR/<filename>` when that variable is set, else `flow-ratio/<filename>` under the fleet data root. The approval settings module uses it too.
- `override_path` is that path for `flow-ratio-settings.json`.

## Reads
- `get_window_hours` returns an int inside the allowed range.
- `get_allow_below` returns a float inside the allowed range. The gate opens on a ratio strictly below it.
- `get_free_creates` returns an int from 0 to 100000: the creates a window holds before the ratio rule applies. 0 turns the allowance off. The built-in fallback is 60.
- `get_enforcement_active` says whether a create is refused or only warned about. An unparseable INI value gives `False`, so a broken config warns rather than blocking writes. A stored override is read with `bool()`, so the string `"false"` reads as true.
- `current_settings` returns the window, threshold, enforcement flag and free creates, with a source for each, `override` or `config`. An operator can see a masked INI edit.

## Writes
- `set_overrides( window_hours, allow_below, enforcement_active, free_creates )` validates, clamps and writes atomically, and can raise `ValueError` or `OSError`. A value left as `None` is unchanged.
- `clear_overrides` deletes the file, so the INI governs again, and returns the live settings. A missing file is not an error, but other `OSError`s propagate.

## Don't
- Don't hard-code the window, threshold or free creates at a call site. Read them here.
