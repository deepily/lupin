---
capability: demo-video-seed
pin_algorithm: py3.13.xd4331a/ts5.9.3
pins:
  - cosa.agents.test_suite.demo_seed.DemoSeed@7d367c5e55
  - cosa.agents.test_suite.demo_seed.DemoSeedRefused@c0ac37de45
  - cosa.agents.test_suite.demo_seed.check_test_database@a80e8fcf93
  - cosa.agents.test_suite.demo_seed.load_seed@d5414b6240
---
# Demo account seed

`cosa.agents.test_suite.demo_seed` gives a feature demo on `:8000` a user and believable rows to show, then removes them. Recording is on [[demo-video-recording]].

## What it does
- `load_seed` reads a JSON seed with `demo_id`, `jobs` and `notifications`. A missing or odd `demo_id`, or a section that is not a list, raises `DemoSeedRefused`.
- `check_test_database` refuses any database but `lupin_db_test`, before anything is written.
- `DemoSeed` is a context manager. It creates the user `demo-<demo_id>@test.com` and the rows, and records the id of each.
- `DemoSeed.remove` deletes exactly those ids, never by pattern, then checks that none is left. It runs on exit, also after an error, and calling it twice is harmless.

## Limits
- A job the demo itself creates is not recorded, so it outlives the user until the reset between suites clears it.
- A process killed while recording leaves the demo user behind. A later run of the same `demo_id` is refused until that reset.
