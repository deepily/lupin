---
capability: rest-dm-cross-host-addressing
pin_algorithm: py3.13.xd4331a/ts5.9.3
pins:
  - cosa.rest.dm_address.split_qualified@51c5dd7b9f
  - cosa.rest.dm_address.route_recipient@4474f84fb9
  - cosa.rest.dm_address.read_relay_settings@a710b53c20
  - cosa.rest.dm_address.read_remote_rosters@8dbc0a437b
  - cosa.rest.dm_address.add_remote_hint@d34ad7c754
  - cosa.rest.routers.dm.make_dm_recipient_resolver@bf69ad0701
  - cosa.rest.routers.dm.get_dm_relay_capability@ae602f1f53
  - cosa.rest.dm_address.read_relay_entry@3634549887
  - cosa.rest.dm_address.relay_state_path@6a581418ce
---
# Cross-host DM addresses

A DM server resolves only seats on its own host. An address such as `maria@test-vm` names a host, and is routed before any name matching.

## What it does
- `split_qualified` splits at the last `@`. `route_recipient` sends a configured remote label to the relay mailbox and this host's own label to local matching.
- It refuses with 422 when this server has no host label, a part is empty, or the label is unknown.
- `read_relay_settings` reads `dm relay host label`, `dm relay remote hosts` and `dm relay mailbox tag`. A read failure turns cross-host addressing off.
- `make_dm_recipient_resolver` wraps the send path's resolver. A relayed send is addressed to the mailbox and its 201 carries `relayed: "pending"`. A local label matches by exact name only.
- A bare name never crosses hosts. When it is not found, `add_remote_hint` may suggest the same name on a remote host, from `read_remote_rosters`.
- `relay_state_path` names the relay's state file under the fleet data root, for its writer and every reader. `read_relay_entry` returns what the relay recorded about one message id, or None, and never raises. The `dm_status` tool reads through it.
- `get_dm_relay_capability`, `GET /api/dm/relay-capability`, returns `host_label` and `rule_version`. The relay reads it before posting.
- A send from the relay mailbox tag skips the DM tutor, because the sending host already ran its own.
- The job `vm-dm-daily-check` (`python -m lupin_mcp.vm_dm_daily_check`) tests the whole path daily at 10:30. It sends to a made-up name on `test-vm` and expects `recipient_not_found` within five minutes, else alerts. It ships switched off, and a person installs its cron line with `PYTHONPATH=src python -m lupin_mcp.cron_generate --only vm-dm-daily-check --install`.

## Don't
- Don't let a qualified address reach the persona guesser. It could match `maria@test-vm` to a local `maria`.
- Don't add a third host here. The module calls this two-host form a stopgap.
