---
capability: demo-seeded-recording
pin_algorithm: py3.13.xd4331a/ts5.9.3
pins:
  - cosa.agents.test_suite.demo_seed.DemoSeed@351a81b3fe
  - cosa.agents.test_suite.demo_seed.record_seeded@a47d9cfafb
---
# Seeded demo recording

`cosa.agents.test_suite.demo_seed.record_seeded` records a demo that writes. It makes an account on the test server, replays the script as that account, and removes the account's rows. The recording is done by [[demo-video-replay]], in a process of its own.

## The seed
A seed is a JSON file with a `demo_id`, `jobs` and `notifications`. `DemoSeed` writes the user `demo-<demo_id>@test.com` and those rows. It refuses any database but `lupin_db_test`, and a user that already exists. On leaving, it deletes the rows it made and every job the user owns, then counts what is left. Anything left raises `DemoSeedRefused`.

The password is made for each run. It reaches the replay through the environment only.

## What the replay may do
The replay runs with `--seeded`, which needs venue 8000 and an address a seed made.
- Its steps may write to that server, and a browser question is answered yes. `report.json` lists the writes as `allowed_writes`.
- The words in `ALWAYS_DENIED` stay refused, because they may buy speech.
- `guard_writes` still turns away every other address and the two reads that change the server.

## Running it
Submit it through [[scheduled-test-suite]]: suite `e2e_b`, `-k demo_seeded_recording`. The test variables `LUPIN_TEST_DEMO_SCRIPT` and `LUPIN_TEST_DEMO_SEED` name your own files, and then the demo's folder is kept. Without them a built-in demo deletes one job, and its folder is removed.
