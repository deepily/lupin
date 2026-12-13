---
capability: test-made-row-scripts
pin_algorithm: py3.13.xd4331a/ts5.9.3
pins:
  - scripts.test_row_growth.RunLockHeld@bb4c7f434a
  - scripts.test_row_growth.run_lock@2ae9405136
  - scripts.test_row_growth.owned_rows@492449115e
  - scripts.test_row_growth.new_rows@9b9ace084e
  - scripts.test_row_growth.removing_new_rows@93c07c7149
  - scripts.test_row_growth.main@46339ef990
  - scripts.cleanup_test_made_rows.Rule@1af18fe94d
  - scripts.cleanup_test_made_rows.CheckFailed@15956719ef
  - scripts.cleanup_test_made_rows.VerifyFailed@65c6a8b0a6
  - scripts.cleanup_test_made_rows.matching_ids@c3be030b55
  - scripts.cleanup_test_made_rows.back_up@59f00b97c6
  - scripts.cleanup_test_made_rows.clean_table@7393c6b1b9
  - scripts.cleanup_test_made_rows.report@0c5cf63c01
  - scripts.cleanup_test_made_rows.run@d194eb6551
  - scripts.cleanup_test_made_rows.main@20df9c90d2
---
# Test-made rows in the development database
Two scripts under `src/scripts/` that keep tests from leaving rows in `lupin_db_dev`. On any other database the first does nothing and the second refuses.
- `test_row_growth.py` fails a test run that leaves rows owned by a test account. A test account is a user at test.com or example.com, plus the login in `LUPIN_TEST_INTERACTIVE_MOCK_JOBS_EMAIL`. `src/scripts/lib/test-row-growth.sh` wraps the lupin smoke and WebSocket smoke runners in it.
- `owned_rows` reads, per table of `OWNED_TABLES`, the hashed ids of rows a test account owns, by user id or by email. `new_rows` returns the ids that a snapshot did not hold. Live fleet traffic is not owned by a test account, so it cannot turn the check red.
- Every run logs in as the same accounts, so runs take turns. `run_lock` holds a Postgres advisory lock and yields the backend id that holds it. A second run waits, 600 seconds unless `LUPIN_ROW_GROWTH_LOCK_WAIT_S` says otherwise, then raises `RunLockHeld` naming the holder.
- `removing_new_rows` is the in-process form. It holds the lock, runs the block and waits until no new row appears for a few reads. Then it deletes the test-account rows new since the block began in the tables of `MADE_BY_TESTS`, even when the block raised.
- `main` has three verbs: `hold`, `snapshot` and `check`. `check --purge-tokens` first deletes the run's new refresh tokens, its only write. Exit 1 is rows left, 3 could not check, 4 the lock was not had, 5 the run's own holder lost the lock.
- The audit log and `input_and_output` rows with no user id are not checked. Neither are rows from a run that does not take the lock.
- `cleanup_test_made_rows.py` deletes rows tests already left behind. It is a dry run unless `--apply`. A `Rule` names a table and the SQL condition that picks out its test-made rows. There are two: one for the audit log and one for the notification queue smoke test's messages.
- `matching_ids` selects the ids, reading only. `back_up` dumps those rows to `<table>.jsonl`, reads the file back and writes its sha256 beside it. The module docstring shows the one-line insert that puts a row back.
- `clean_table` backs up and deletes one table in one transaction, and deletes only the ids it selected. A count or read-back mismatch raises `CheckFailed`, which rolls the table back. A committed delete that does not read back clean raises `VerifyFailed`.
- `report` prints the per-rule counts in a read-only transaction. `run` and `main` return 0 when clean, 2 for the wrong database and 3 for a rollback. They return 4 for a committed delete that did not read back clean. A database or disk error is not caught: it ends the run with a traceback and exit 1.
