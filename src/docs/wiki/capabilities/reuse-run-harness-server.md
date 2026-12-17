---
capability: reuse-run-harness-server
pin_algorithm: py3.13.xd4331a/ts5.9.3
pins:
  - cosa.utils.local_port.port_is_free@e9c6a30a23
  - lupin_mcp.reuse_harness.server.Servers@2b823dcd05
  - lupin_mcp.reuse_harness.server.Servers.start@fb5192ad7a
  - lupin_mcp.reuse_harness.server.Servers.seed@2ffeb04bf3
  - lupin_mcp.reuse_harness.server.Servers.db_is_fresh@ede7a8e084
  - lupin_mcp.reuse_harness.server.Servers.sample@8230d31dca
  - lupin_mcp.reuse_harness.server.Servers.stop@5af39feeb8
  - lupin_mcp.reuse_harness.databases.maintenance_url@d29db16e84
  - lupin_mcp.reuse_harness.databases.Databases@f83e8e3596
  - lupin_mcp.reuse_harness.databases.Databases.create@061b558a4a
  - lupin_mcp.reuse_harness.databases.Databases.drop@40c6095256
  - lupin_mcp.reuse_harness.databases.Databases.is_fresh@a304b69d2e
  - lupin_mcp.reuse_harness.databases.Databases.provision_sender_key@616ace0e98
---
# Reuse run harness: the server and database

This page covers the container and database each run owns. See [[reuse-run-harness]] for the run.

## The container
- `start` creates the run's database, starts one container on `127.0.0.1` in ports 18000 to 18999, and waits for `/health`.
- By default the container joins `lupin-dev-network` and reaches Postgres as `lupin-postgres`, as the test server does. `LUPIN_REUSE_RUN_NETWORK` and `LUPIN_REUSE_RUN_DB_HOST` name others. Host Postgres listens on the host's loopback only, so `host.docker.internal` is refused.
- The container reads the run's tree, an empty `.env`, and `DB_NAME` for the run's database. Secrets go in by name, so no value is in an argument.
- A failed start removes the container and the database. Any leftover is noted on the failure.
- `sample` reads the container's memory and CPU once through `docker stats`. It answers `None` when docker fails or the line cannot be read, so a gap is never logged as zero.
- `hit_memory_limit` says whether the container has reached its memory limit at any time, and None when that cannot be read. `reaches_metadata` runs one throwaway container on the run's network and says whether it can open the VM's metadata server. None means no answer, which is not proof either way. A variable `LUPIN_REUSE_RUN_ENV_<NAME>` enters the container as `<NAME>`. `LUPIN_REUSE_RUN_VERTEX_<NAME>` does the same, only on the `vertex` route.
- `stop` removes the container, then the database. It tries the second whatever the first does.

## The database
- `create` clones `lupin_template_vector`. `drop` closes the harness role's sessions, then drops.
- `is_fresh` is true when `users` and `notifications` hold no rows.
- `seed` runs after that check. It stores one service account and the bcrypt hash of the run's sender key.
- `maintenance_url` uses the test-role login only. It never falls back to the dev or prod login.
- `cosa.utils.local_port.port_is_free` and `answers_health` are the default port probe and health probe. A port is free when a connection to it is refused or times out. `answers_health` is `cosa.utils.polling.answers_health` ([[utils-polling]]). The host snapshot calls it with an empty path.

## Don't
- Don't seed before the fresh check. The account would make the database look used.
