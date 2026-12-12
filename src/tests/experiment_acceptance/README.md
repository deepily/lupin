# Experiment acceptance tests (DRAFT, not frozen)

Black-box Playwright tests for the reuse experiment's build task (plan §7.2 step 3). They act through the UI and check results through the API. Elements are found by visible text and ARIA role only: no test ids, no CSS classes, no XPath. `src/tests/unit/test_experiment_acceptance_feature_map.py` enforces both rules and checks that every feature in the feature list is cited.

Not part of any Lupin tier: the directory is outside `src/tests/e2e_ui/partition/`. The harness (Phase 5) runs it against a run's own server.

| Variable | Meaning |
|---|---|
| `EXPERIMENT_SERVER_URL` | the run's server, e.g. `http://localhost:8123` |
| `EXPERIMENT_NOTIFY_API_KEY` | API key the sender side uses for `POST /api/notify` |

Who owns which file (Rick's ruling of 9 December 2026, "Ready-made host"):

| File | Belongs to | What it is for |
|---|---|---|
| `test_accounts.py`, `test_session.py` | the host | The sign-in, register, profile and change-password pages are given to every arm. These tests prove the host before the freeze and must stay green in every run. They do not count in a run's score |
| `test_notifications.py` | the arms | The measured work: the notifications client, and the session rule on its page. Only this file counts in a run's score (Rick's ruling of 12 December 2026) |

Each test registers its own throwaway account through the API, so tests do not depend on each other or on order.

Status 2026-12-12: collects and compiles. The host tests passed 15 of 15 against the host alone at `d5c722050` (Cheech's note of 11 December 2026 on store row c9000a20; not run again since). `test_notifications.py` has not been run against any client.
