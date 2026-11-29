---
capability: unit-database-guard
pin_algorithm: py3.13.xaad549/ts5.9.3
pins:
  - cosa.utils.testing_server.in_testing_server@cc7fb5e108
  - cosa.utils.unit_db_guard.RealDatabaseCommandRefused@076c4a0272
  - cosa.utils.unit_db_guard.RealDatabaseRefused@7a5863991b
  - cosa.utils.unit_db_guard.allowing@201c1da3fa
  - cosa.utils.unit_db_guard.arm@8daf6678c7
  - cosa.utils.unit_db_guard.database_of@81504d06b7
  - cosa.utils.unit_db_guard.guarded_connect@0b4105e878
  - cosa.utils.unit_db_guard.guarded_popen@48e3d2f3a1
  - cosa.utils.unit_db_guard.is_database_command@c13d134bfc
  - cosa.utils.unit_db_guard.is_unit_path@ac941346e6
  - cosa.utils.unit_db_guard.parsed@b59ba4cd56
  - cosa.utils.unit_db_guard.set_context@c37e5614d1
  - cosa.utils.unit_db_guard.summary_lines@2fd42414dd
---
# Unit database guard

`cosa.utils.unit_db_guard` refuses a real database connection, or a database command, from a unit-tier test. The network half is [[unit-network-guard-and-collection-diagnosis]].

## What it does
- The root conftest calls `arm()`, which wraps the driver's connect (`guarded_connect`) and the process constructor (`guarded_popen`) once.
- `set_context( path, node_id, marked )` records what is in flight. `is_unit_path` tells the tier from the path, so a bare pytest run is covered with no environment variable.
- A refused connection raises `RealDatabaseRefused`, which is the driver's own cannot-connect error. A refused command raises `RealDatabaseCommandRefused`. `is_database_command` decides what counts as one.
- A test marked `allows_real_database`, or a block under `allowing()`, may reach a database that is not protected. The development and production databases stay refused.
- `database_of( dsn, kwargs )` names the database a connect asks for, reading the connection string with `parsed`.
- `summary_lines()` reports the attempts. Any attempt fails the whole run, even when the code under test caught the refusal.
- `cosa.utils.testing_server.in_testing_server` says whether the process runs in the testing server's container. The network guard asks it before refusing port 7999.

## Don't
- Don't expect it to reach a child process, a command hidden in a shell string, or a write made through a running server.
