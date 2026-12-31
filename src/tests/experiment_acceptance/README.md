# Experiment acceptance tests (DRAFT, not frozen)

Black-box Playwright tests for the experiment's build task. They act through the UI and check results through the API. Elements are found by visible text and ARIA role only: no test ids, no CSS classes, no XPath. `src/tests/unit/test_experiment_acceptance_feature_map.py` enforces both rules and checks that every feature in the feature list is cited.

Not part of any Lupin tier: the directory is outside `src/tests/e2e_ui/partition/`. The harness runs it against a run's own server.

| Variable | Meaning |
|---|---|
| `EXPERIMENT_SERVER_URL` | the run's server, e.g. `http://localhost:8123` |
| `EXPERIMENT_NOTIFY_API_KEY` | API key the sender side uses for `POST /api/notify` |

The run's server must set `cj flow persistence keep mock jobs` to true. Without it the server saves no history for the mock job, and the job history tests in `test_queue.py` cannot pass.

Who owns which file (Rick's ruling of 9 December 2026, "Ready-made host"):

| File | Belongs to | What it is for |
|---|---|---|
| `test_accounts.py`, `test_session.py` | the host | The sign-in, register, profile and change-password pages are given to every arm. These tests prove the host before the freeze and must stay green in every run. They do not count in a run's score |
| `test_notifications.py` | the arms | The notifications area of the measured work, and the session rule on its page. It counts in a run's score |
| `test_queue.py` | the arms | The job queue area (F15 to F21), added 31 December 2026. It seeds jobs with the server's mock job through `POST /api/v2/submit`; the helper methods are on `Account` in `conftest.py`. It counts in a run's score |

Each test registers its own throwaway account through the API, so tests do not depend on each other or on order.

Status 2026-12-31: all 39 test functions (43 cases) passed at `805c0dfad` against a small stand-in page that was not committed, in the harness's run container with a throwaway database, using its `Acceptance` runner. Against a blank page all 28 cases of the two scored files failed. No run's own client has been built or tested, and `SeatAcceptance`, the runner a real run uses, was not exercised.
