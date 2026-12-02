---
capability: approved-job-door
---
# The approved-job door

A session proposes a job of a document; a person's yes starts it, as that person. One door serves every registered job kind, podcasts first. Rick's rulings of 2 December 2026 are listed in `src/rnd/v0.2.5/2026.12.02-approved-job-door-plan.md`. The card helpers are on [[rest-core-podcast-cards]], and the file check is on [[rest-core-podcast-door]].

## Who does what
- The asking session proposes, with its API key or a login. Its key can ask and read status, never start a job.
- The card goes to the account the session names as `recipient`. The server never looks up an operator.
- A yes on the recipient's own login starts the job as that account, by click, keypress or voice.
- A yes posted with an API key starts nothing.
- Silence for 60 seconds is a yes, and the job runs as the recipient. A service account's card starts nothing on timeout.
- A census guard fails on any call or import of `resolve_target_user` or `resolve_operator_account` in the door's modules.

## The registry
- `REGISTRY` in `cosa.rest.approved_jobs` maps a job kind to a `JobKind`: its v2 `command`, its allowed `options` with a validator each, and its card wording.
- The bound document argument is read from the command's `arg_spec.file_args`, never restated.
- Podcast is the only kind. Its options are `script_type`, `languages`, `review` and `length`.
- `validated_options( kind, options )` refuses with `unknown_kind`, `unknown_option` or `bad_option`, each HTTP 400.

## The doors
- `POST /api/approved-jobs/ask` takes `{ kind, path, recipient, actor, options }` and returns `{ card_id, expires_at }` at once.
- It answers 400 with a registry code, a file code or `bad_actor`.
- It answers 404 `no_recipient` for an unknown or inactive account. A database fault during the lookup reads the same way; no card is raised.
- It answers 409 `waiting_card` while a card of the same kind for the same file and bytes waits.
- `GET /api/approved-jobs/card/{card_id}` returns the card's file facts, `state`, `code`, `spent` and `job_id`. Any other card is 404 `no_card`.

## The card
- The payload's `kind` is the card kind `approved_job`, and `job_kind` is the registry kind.
- Older `podcast_proxy_start` cards carry a different `kind`, so neither door can match or start the other's card.
- The card says the job is asked by the session and starts as the reader on a yes. For a person it adds: or after 60 seconds of silence.

## State words
- `waiting`: open, or a login yes or the default yes stands and no job is recorded yet.
- `started`, with `job_id`; `declined` for a no or a neither; `expired` for a card closed with no answer and no default yes.
- `refused`, with a `code`, for a card that cannot start a job. A yes posted with an API key reads `api_key_yes`.
- The other codes arrive with the start function, listed in the plan. Until it lands, no `approved_job` card starts a job.
