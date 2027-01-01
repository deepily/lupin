---
capability: code-health-offboarding
pin_algorithm: py3.13.xd4331a/ts5.9.3
pins:
  - lupin_mcp.code_health_offboard.main@6cf5905577
  - lupin_mcp.code_health_offboard.plan_settings@5df74242c9
  - lupin_mcp.code_health_offboard.apply_settings@f21fb108e0
  - lupin_mcp.code_health_offboard.compose_remove@ba028eeb56
  - lupin_mcp.code_health_offboard.host_checkout_of@0ffc244aef
  - lupin_mcp.code_health_offboard.remove_hooks@2a22dd541f
  - lupin_mcp.code_health_offboard.naming_lines@01bf4dd329
  - lupin_mcp.fleet_cap_ini_io.remove_keys_from_disk@3147c1cf1b
---
# Taking a repo off code health

The undo of [[code-health-onboarding]]. `python -m lupin_mcp.code_health_offboard <name> [--part all|settings|host] [--checkout <path>] [--dry-run]` (`main`).

## What it does
- `--part settings` removes the repo's keys and job switches from both INI files, its registry rows, and its mounts and search root in `docker-compose.yml`.
- `--part host` removes the two git hook links and nothing else. `all`, the default, does the hooks first and then the settings.
- `plan_settings` works out every write and makes none. It refuses when there is nothing of the repo to remove, so a half-onboarded repo is cleaned the same way.
- The doc-viewer entry goes only when the splainer says the onboarding wrote it.
- The stale-set title leaves the self-closing list, unless another registered repo has the same title.
- `apply_settings` makes the writes. A registry the cron generator refuses is put back.
- `compose_remove` takes out the repo's data mounts and its search root from both servers, and leaves every other line.
- `host_checkout_of` takes `--checkout`, else the registry rows' checkout, else the folder of that name beside Lupin.
- `remove_hooks` runs the hook installer with `--remove`.
- `naming_lines` lists the lines of the two hand-edited compose files that still name the repo.

## Invariants
- It deletes no data. The fleet data folder holds the spend ledger and the call log, so it is named and left.
- It removes no cron line. It prints the tags of the lines a person deletes.
- Exits: 0 done, 1 refused before any write, 2 stopped partway.
- With `--part all` on a host that lacks the checkout, the hooks are skipped and it says so.

## Settings removal
- `remove_keys_from_disk`, in `fleet_cap_ini_io`, deletes every defining line of each key in every section and returns the count. With nothing to remove it writes nothing.
