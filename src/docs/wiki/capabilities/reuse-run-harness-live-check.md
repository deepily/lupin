---
capability: reuse-run-harness-live-check
pin_algorithm: py3.13.xd4331a/ts5.9.3
pins:
  - lupin_mcp.reuse_harness.live_check.plan_text@1c46aba120
  - lupin_mcp.reuse_harness.live_check.boot_check@5ff7611f52
  - lupin_mcp.reuse_harness.live_check.parse@26d283fd73
  - lupin_mcp.reuse_harness.live_check.main@6032b4c7cc
  - lupin_mcp.reuse_harness.mcp_config.write_config@d3a2cd3821
---
# Reuse run harness: the live check

The harness is proven against simulators. This script is the first time the real CLI and a real container run together, before a pilot is paid for. The run itself is in [[reuse-run-harness]].

## The command
- `python -m lupin_mcp.reuse_harness.live_check` takes the repo, a data root, a frozen sha, a model id and an optional `--mcp-config`.
- Without `--mcp-config`, `write_config` writes one `mcp.json` for both arms, naming the cosa-voice server of the harness's own checkout. It refuses unless `LUPIN_REUSE_JEV_PACK_SIZE` and `LUPIN_REUSE_JEV_TOKEN_CEILING` are set. The arms differ only in their deny rules. The server reads the config block named in the environment, or the default block when none is. The file also keeps the server's records and spend ledger inside the run's own tree. With `LUPIN_JEV_URL` set it also writes that address and a dummy word as the Jev key, never the operator's key.
- That file also sets `LUPIN_REUSE_ONLY_FOLDER` to the client folder. Lookups then read only its scripts, skip `dist`, and judge them all.
- With the setting, the similar-code search is off, so no app server key is needed. Test lookups are refused.
- Without `--execute` it prints the plan with the exact command and starts nothing. `plan_text` builds it.
- The sha only has to hold the acceptance tests and be on main. It need not be Rick's freeze.

## What `--execute` does
- Each arm of the first pair, `everything` and `nothing`, goes through `driver.dry_run` with the real CLI: four short probe sessions per arm. A wrong answer on any surface stops the check with its code.
- The init event of each arm's latest probe is written under `<data root>/live-check/`, named by the arm label. Scrub it before it is committed as a fixture.
- `boot_check` then runs the shared boot sequence ([[reuse-run-harness-boot-run]]) on an `everything` tree. It reads whether the database is fresh before the seed, and samples the container after it. The harness's own test port then runs the acceptance tests once. With no client they are expected to fail. That proves they reach the server.
- It removes the server, the database and the tree on every exit. `gone_after_stop` is true when a sample taken afterwards finds no container.
- `live-check.json` holds the answers per surface and the boot result.

## Don't
- Don't run it with `--execute` without the plan's go: it pays for 8 probe sessions.
- Don't read a passing boot as a passing client. No client exists yet.
