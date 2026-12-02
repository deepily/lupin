---
capability: unit-network-guard-live-servers
pin_algorithm: py3.13.x58e977/ts5.9.3
pins:
  - cosa.utils.unit_network_guard.LiveServerRefused@28c12a7733
  - cosa.utils.unit_network_guard.dial_mode@b6ed772a7d
  - cosa.utils.unit_network_guard.is_live_server@44a4903599
  - cosa.utils.unit_network_guard.live_summary_lines@98394fb65c
  - cosa.utils.unit_network_guard.run_mode@021179e9e1
  - cosa.utils.unit_network_guard.set_current_path@4b04a7558f
  - cosa.utils.unit_network_guard.take_worker_records@06242a617f
  - cosa.utils.unit_network_guard.worker_records@cda7daf68b
---
# Unit network guard: live servers and the run report

The part of [[unit-network-guard-and-collection-diagnosis]] that refuses dials to running fleet servers and judges the whole run. The database side is [[unit-database-guard]].

## What it does
- `is_live_server` names a local address on a fleet server port. `LiveServerRefused` is the error such a dial raises, and no marker exempts it.
- Port 7999 is not refused inside the testing server's own container.
- `dial_mode` says how to treat a dial now, and `run_mode` how to judge the whole run.
- `set_current_path` records whether the file in flight is in a unit tier.
- `live_summary_lines` reports the refused live-server dials.
- `worker_records` and `take_worker_records` carry an xdist worker's records to the controller.
