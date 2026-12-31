---
capability: approved-job-start
pin_algorithm: py3.13.xd4331a/ts5.9.3
pins:
  - cosa.rest.approved_jobs.answer_door_refusal@533adbdad5
  - cosa.rest.approved_jobs.start_after_answer@e5982eaed5
  - cosa.rest.approved_jobs.approved_start_refusal@67666f35bb
  - cosa.rest.approved_jobs.StartAs@38c825cf88
  - cosa.rest.approved_jobs.start_approved_card@6b0efad745
  - cosa.rest.approved_jobs.queue_claimed_job@c4e46bcb1f
  - cosa.rest.approved_jobs.copy_directory@1e0fec326a
  - cosa.rest.approved_jobs.run_start_pass@f7d45a5c41
  - cosa.rest.approved_jobs.startable_cards@0111b841e8
---
# Approved-job start

How a yes on an approved-job card becomes a job, at most once. The door and its state words are in [[approved-job-door]]; the card payload and its state are in [[rest-core-podcast-cards]].

## The answer door
- `answer_door_refusal( card_kind, response_value, answered_by )` returns `{ code: "api_key_yes_refused", message }` for a yes posted with an API key on an `approved_job` card.
- It returns None for any other card kind, an answer on a login or with no stamp, and a no or neither. The notification answer route raises it as a 403 and stores nothing. After an answer is stored, the route calls `start_after_answer( card_id, card_kind )`. For an `approved_job` card it starts one daemon thread that calls the start function once.
- It returns `{ queued, reason }`. Any other kind returns `not_approved_job` and starts nothing. The answer never waits on the start, and a start that raises is only printed.

## The judge
- `approved_start_refusal( card, now, max_age, lookup )` returns `( None, StartAs )` when the card starts, else `( StartRefusal, None )` for the first failed check.
- `StartAs` is a frozen `( user_id, email, started_by )`: the account the job runs as, and the spent row's `started_by`.
- It refuses `no_card`, then `bad_card` for a payload this door did not write. A due default yes starts as the recipient, unless the lookup fails (`no_recipient`). A kind with `silence_starts` False takes no default yes, whatever the card stores.
- A default yes also refuses `timeout_needs_person` for a service account and `recipient_inactive` for a deactivated one.
- Otherwise it refuses `not_answered`, `declined` for a no or neither, `api_key_yes`, or `not_recipient` for a yes not on the recipient's login. `too_old` is checked last.

## The start
- `start_approved_card( card_id )` returns `{ card_id, started, code, job_id }` and never raises for a refusal. A card with a spent row answers `spent`.
- A judge refusal writes nothing, so a later pass may judge again. Otherwise it claims the card first, and a loser answers `spent`.
- After the claim, a refusal keeps it and records `refused:<code>`: the file check's code, `hash_mismatch`, or `queue_failed`. The claim is never released, since a release racing a slow queue could start two jobs.
- `queue_claimed_job` copies the bytes and submits the registry command as the `StartAs` account, with the card's options. A card's job is submitted with `interactive: False` and asks the user nothing. So a podcast gets no Script Review card. `queue_claimed_job` defaults to `interactive=True`, which leaves the key out. It records the job id, and returns `( outcome, None )` or `( None, failure )`. The copies go to `copy_directory`, `io/podcast-proxy` under the project root.
- A failed copy or queue removes only its own copy. With `podcast proxy dry run` on it queues nothing and records a `dry-run-` job id. The viewer door uses it too.

## The timed pass
- `run_start_pass` is the second trigger, run every registry `every_seconds` (10) by `approved_job_start_loop` behind `cron job approved-job-start enabled`. `startable_cards` narrows to cards inside the max age with no spent row and no service-account recipient; the judge picks.
- It starts a due default yes and a login yes whose answer thread was lost to a bounce. When both triggers fire at one card, the spent row's key lets one claim win.
