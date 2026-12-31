---
capability: reuse-seat-lockout
pin_algorithm: py3.13.xd4331a/ts5.9.3
pins:
  - lupin_mcp.reuse_harness.seat_wrapper.locked@5f513eb039
  - lupin_mcp.reuse_harness.seat_wrapper.open_to_seat@6cbf769465
  - lupin_mcp.reuse_harness.seat_wrapper.readable@f137404c23
  - lupin_mcp.reuse_harness.seat_client.SeatClient.locked@10e3b4f453
  - lupin_mcp.reuse_harness.session.FleetSessions.find_route_reads@40ba5b8084
---
# Reuse run harness: what the builder's account cannot read
A run's seats must not read the web client, its tests, pictures or git history, or an earlier build's tree. Their reuse server still runs from the harness's checkout.
- The account keeps only what `SEAT_MAY_ENTER` and `IN_CHECKOUT` name: tool folders, profiles, test trees, and the checkout's `.venv`, `src` and `node_modules`. Of `node_modules` only `typescript` stays, named in `IN_PACKAGES`: lookups read the compiler there. `jscpd` stays closed.
- `reuse-seat-lockout.sh` closes everything else and the pushed git bundle. It shuts `/mnt/lupin-data/projects-data` and the live checkout `/mnt/lupin-data/lupin` to the seat alone, with `setfacl`. `setfacl -x u:lupin-seat <folder>` undoes that. It moves earlier runs and `rights-clone` out of the seat's home, deleting nothing.
- `reuse-seat-install.sh` runs it, so before each build run `sudo bash src/scripts/lib/reuse-seat-lockout.sh`, or the installer again.
- Both refuse while a seat process or a harness program is alive (`reuse-seat-idle.sh`), so neither runs under a build.
- `locked` is the wrapper verb every run asks before the seat gets its tree. `open_to_seat` lists what is still readable, using `readable`.
- `SeatClient.locked` calls the verb, and anything else than the locked answer fails the start.
- The rest of `/mnt/lupin-data` and port 7999 stay open. `find_route_reads` lists the seats' tool calls that name them, in the stop record's `open_route_reads`.
- That list matches text, so an empty list is not proof that no seat read them.
