---
capability: approved-job-door
pin_algorithm: py3.13.xd4331a/ts5.9.3
pins:
  - cosa.rest.approved_jobs.JobKind@39913997c2
  - cosa.rest.approved_jobs.job_kind@5aae721c0e
  - cosa.rest.approved_jobs.validated_options@78146f1e94
  - cosa.rest.routers.approved_jobs.AskJobIn@a3150bd857
  - cosa.rest.routers.approved_jobs.ask_for_a_job@1188013522
  - cosa.rest.routers.approved_jobs.approved_job_card_status@96e8aa9cd5
---
# The approved-job door

A session proposes a job of a document; a person's yes starts it, as that person. Rick's rulings of 2 December 2026 are in `src/rnd/v0.2.5/2026.12.02-approved-job-door-plan.md`. Card helpers: [[rest-core-podcast-cards]]. File check: [[rest-core-podcast-door]].

## Who does what
- The asking session proposes, with its API key or a login. Its key can ask and read status, never start a job.
- The card goes to the account the session names as `recipient`. The server never looks up an operator; a census guard fails on any call or import of `resolve_target_user` or `resolve_operator_account` in the door's modules.
- A yes on the recipient's own login starts the job as that account, by click, keypress or voice. A yes posted with an API key is refused at the answer door (403, `api_key_yes_refused`) and nothing is stored. The card stays open for the recipient.
- Silence for 60 seconds is a yes, and the job runs as the recipient. A service account's card starts nothing on timeout. A kind with `silence_starts` False, such as `host_run`, is carded with a default of no and stays open `answer_seconds`. Only a yes starts it ([[host-run-follower]]).

## The registry
- `REGISTRY` maps a job kind to a `JobKind`: its v2 `command`, its `options` with a validator each, and its card wording. The kinds are podcast, with `script_type`, `languages`, `review` and `length`, `process_explainer`, with `answers` ([[process-explainer-preview]]), and `host_run`, with none. A kind's `source_argument` also passes the original's `<scope>/<path>` beside the copy.
- `JobKind.bound_argument()` reads the document argument from the command's `arg_spec.file_args`, never restated.
- `job_kind` and `validated_options` refuse with `unknown_kind`, `unknown_option` or `bad_option`, each HTTP 400.

## The doors
- `ask_for_a_job` is `POST /api/approved-jobs/ask`, with the body `AskJobIn`: `{ kind, path, recipient, actor, options }`. It returns `{ card_id, expires_at }` at once.
- It answers 400 with a registry code, a file code or `bad_actor`. It answers 409 `waiting_card` while a card of the same kind for the same bytes waits.
- It answers 404 `no_recipient` for an unknown or inactive account. A database fault during the lookup reads the same way, and no card is raised.
- `approved_job_card_status` is `GET /api/approved-jobs/card/{card_id}`: file facts, `state`, `code`, `reason`, `spent` and `job_id`. Any other card is 404 `no_card`.

## The card
- The payload's `kind` is the card kind `approved_job`, and `job_kind` is the registry kind. Older `podcast_proxy_start` cards cannot match or start these, nor the reverse.
- The card says the job starts as the reader on a yes. For a person it adds: or after 60 seconds of silence.

## State words
- `waiting`: open, or a login yes or the default yes stands and no job is recorded yet. `started`, with `job_id`. A recorded job the follower lane then turned away reads `refused`, code `follower_busy`, with the queue's sentence in `reason`. `declined` for a no or a neither.
- `expired` for a card closed with no answer and no default yes. `refused`, with a `code`, for a card that cannot start a job.
- A yes posted with an API key is refused before it is stored, so the card reads `waiting`. A key yes stored before that check existed reads `api_key_yes`; a yes not stamped as the recipient's own login reads `not_recipient`. The start function and its codes are on [[approved-job-start]].
