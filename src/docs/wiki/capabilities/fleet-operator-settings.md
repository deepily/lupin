---
capability: fleet-operator-settings
pin_algorithm: py3.13.xd4331a/ts5.9.3
pins:
  - lupin_mcp.fleet_operator_settings.settings_path@1f15222819
  - lupin_mcp.fleet_operator_settings.persistence_enabled@19653031d8
  - lupin_mcp.fleet_operator_settings.read_cap@70b94aec91
  - lupin_mcp.fleet_operator_settings.read_skeleton@cc959e5df2
  - lupin_mcp.fleet_operator_settings.write_value@d5bf87adc1
---
# Fleet operator settings file

The fleet panel's cap and skeleton crew switch, kept in a JSON file outside the deployed configuration file. A test VM deploy resets `lupin-app.ini` to dev's copy, so the file is what keeps the operator's choice. The INI dials are in [[fleet-cap-and-skeleton-crew-switches]].

## What it does
- `settings_path` names the file. It is `LUPIN_FLEET_OPERATOR_SETTINGS_FILE` when set, else the `LUPIN_SKELETON_CREW_INI` path plus `.operator.json`.
- Otherwise it is `fleet-operator-settings.json` in the configuration write lock's folder, the flow-ratio folder outside the checkout.
- `persistence_enabled( ini_path )` is True only when the loaded block sets `cc session fleet operator settings persist` to the text true. It never raises.
- `read_cap` returns the stored `fleet_size_cap` when it is an integer of at least 1, and a JSON boolean is not one. Otherwise it returns None.
- `read_skeleton( quiet )` returns the stored `skeleton_crew_enabled` when it is a JSON boolean, else None. `quiet` suppresses the tagged line, for the Stop hook.
- Both readers return None for a missing file or field, and print a tagged line for a bad value or an unreadable file. Neither raises.
- `write_value( ini_path, field, value, set_by )` writes nothing and returns False unless `persistence_enabled` is true.
- Otherwise it sets the field, `<field>_set_by` and `<field>_since`, keeps every other field and returns True. It replaces the file atomically under the configuration write lock.
- It raises ValueError for an unknown field or a value of the wrong type, before any check of the switch.

## Who reads and writes it
- `default_disk_cap_reader` ([[fleet-cap-census-and-admission]]) and `read_state_from_disk` with no path take the file's value first. The readers are not gated by the persist key.
- `put_fleet_size_cap` and `put_skeleton_crew` ([[rest-routers-arbiter-switches]]) call `write_value` after writing the INI file.

## Invariants
- Only the test VM's block sets the persist key, so the dev host never creates the file. A fresh VM has no file and reads the INI's values.
- Deleting the file falls back to the INI lines.
