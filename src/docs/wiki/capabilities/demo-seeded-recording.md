---
capability: demo-seeded-recording
pin_algorithm: py3.13.xd4331a/ts5.9.3
pins:
  - cosa.agents.test_suite.demo_seed.DemoSeed@351a81b3fe
  - cosa.agents.test_suite.demo_seed.record_seeded@16108bc67d
---
# Seeded demo recording

`cosa.agents.test_suite.demo_seed.record_seeded` records a demo that writes. It makes an account on the test server, replays the script as that account, and removes the account's rows. The recording is done by [[demo-video-replay]], in a process of its own.

## The seed
A seed is a JSON file with a `demo_id`, `jobs` and `notifications`. `DemoSeed` writes the user `demo-<demo_id>@test.com` and those rows. It refuses any database but `lupin_db_test`, and a user that already exists. On leaving, it deletes the rows it made and every job the user owns, then counts what is left. Anything left raises `DemoSeedRefused`. The login's line in the auth audit log stays until the next reset of the test database.

The password is made for each run. It reaches the replay through the environment only.

## What the replay may do
The replay runs with `--seeded`, which needs venue 8000 and an address a seed made.
- Its steps may delete, and may answer a notification (`SEEDED_WRITES`). A browser question is answered yes. `report.json` lists these as `allowed_writes`.
- `guard_writes` turns away every other write, such as speech or a new job, whatever the control is called. Pages post by themselves, so the list names what is allowed.
- It also turns away other addresses and the two reads that change the server. It does not see where an allowed request is redirected.
- The words in `ALWAYS_DENIED` stay refused, so a demo never shows a dead speech control.

## Running it
Submit it through [[scheduled-test-suite]]: suite `e2e_b`, `-k demo_seeded_recording`. The test variables `LUPIN_TEST_DEMO_SCRIPT` and `LUPIN_TEST_DEMO_SEED` name your own files, and then the demo's folder is kept. Without them a built-in demo deletes one job, and its folder is removed.
