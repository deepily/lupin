---
capability: reuse-run-harness-host-check
pin_algorithm: py3.13.xd4331a/ts5.9.3
pins:
  - lupin_mcp.reuse_harness.host_check.host_spec@9bcb710af0
  - lupin_mcp.reuse_harness.host_check.check@149e2fb9ab
  - lupin_mcp.reuse_harness.host_check.plan_text@3dffcdfc2f
  - lupin_mcp.reuse_harness.host_check.parse@34b80abac1
  - lupin_mcp.reuse_harness.host_check.main@dd4b213e63
---
# Reuse run harness: the host check

This page covers the check that the host's own tests pass on a tree holding only the host. See [[reuse-run-harness-worktree]] for that tree.

## What it does
- `python -m lupin_mcp.reuse_harness.host_check` takes the repo, a data root and a commit. Without `--execute` it prints its plan and starts nothing.
- `host_spec` takes the test ids of `test_accounts.py` and `test_session.py` at that commit. The commit need not be on main, because the check comes before the freeze.
- `host_spec` builds the run spec for the `everything` arm.
- `check` runs the shared boot sequence ([[reuse-run-harness-boot-run]]). That cuts the tree as a run does, boots a run server and a throwaway database, and seeds the sender account. `check` adds the tree check before the server starts and the database-owner check before the seed. The harness's own test port (`boot_tests`) then runs those tests.
- The server, database and tree are removed on every exit.
- It starts no session, so it spends no tokens.

## What it returns
- The summary is written to `host-check.json` in the run's folder under the data root.
- The exit code is 0 when every host test passed, 1 when one failed and 2 for a refusal.

## Don't
- Don't read the notifications tests from this check. They fail on a host-only tree.
