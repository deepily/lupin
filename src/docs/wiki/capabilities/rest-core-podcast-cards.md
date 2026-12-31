---
capability: rest-core-podcast-cards
pin_algorithm: py3.13.xd4331a/ts5.9.3
pins: [
  cosa.rest.approved_jobs.approved_card_payload@2fd4d73a47, cosa.rest.approved_jobs.approved_payload_shape_ok@d0f8b03021, cosa.rest.approved_jobs.approved_card_text@bf22769da1,
  cosa.rest.approved_jobs.approved_card_state@ace5590aed, cosa.rest.podcast_proxy.StartRefusal@26f44c9ab4, cosa.rest.podcast_proxy.asker_label@cc8bd9c6ac,
  cosa.rest.podcast_proxy.binding_id@62a7fbe674, cosa.rest.podcast_proxy.default_yes_due@5b5523c13a, cosa.rest.podcast_proxy.answer_word@021aba4556,
  cosa.rest.podcast_proxy.max_age_seconds@21b01c71e6, cosa.rest.podcast_proxy.dry_run_enabled@e839d6ab46, cosa.rest.podcast_proxy.normalize_languages@5d6aea729f,
  cosa.rest.approved_jobs.follow_refusal_reason@2612f347df
]
---
# Approved-job cards: the payload, the words and the default

The card a person answers before a job of a document starts, as [[approved-job-door]] writes it. The file check is [[rest-core-podcast-door]].

## Card
- `approved_card_payload( facts, asker, session_id, kind, options )` stores `kind`, `job_kind`, `command`, `scope_path`, `server_path`, `name`, `size`, `sha256`, `asked_by` and `asked_by_session`, plus each option given.
- `kind` is the card kind `approved_job` and `job_kind` is the registry kind. Every value is server-made. The recipient is the card row's own `recipient_id`.
- `approved_payload_shape_ok( payload )` checks both kinds. Every key of `APPROVED_PAYLOAD_KEYS` must be present, and any other key must be one of that kind's options.
- `normalize_languages` turns a comma string or list into codes, or `None` for English only.
- `asker_label` reads `<persona> (<id>)`, else `an unrecognized session (<id>)`. `binding_id( session_id, seat )` is the first 8 characters of the seat's stable id.
- `approved_card_text( payload, recipient )` returns `(question, abstract)`. The question holds no path or hash. The abstract says the job starts as the reader on a yes.
- For a person's account the abstract adds that silence for 60 seconds starts it too. A recipient whose roles hold `service_account` gets no such clause.

## Where a card stands
- `approved_card_state( card, now, spent, max_age, lookup, job_lookup )` returns `( state, code )`. A spent row wins: `started`, `refused` with its recorded code, or `waiting` until `start_lost` past the max age. With no spent row, a card the judge would start reads `waiting`. A failed recipient lookup reads `waiting` until the max age, then `refused` / `no_recipient`. A recorded job the follower lane then turned away reads `refused` / `follower_busy`, and the card door's `reason` carries the queue's sentence (`follow_refusal_reason`).
- A yes posted with an API key is refused at the answer door and never stored. One stored before that check reads `refused` / `api_key_yes`. Any other yes not on the recipient's login `not_recipient`. A no or a neither reads `declined`.
- A card closed with no answer and no default yes, such as one dismissed with the ✕, reads `expired`.
- `default_yes_due( card, now )` is true when the card's default is yes and it timed out unanswered; a dismissed card never counts. `answer_word( value )` is the stance `extract_qualifier_comment` reads.

## Start
- `max_age_seconds` reads `podcast proxy card max age seconds`, default 900, and raises `ValueError` for zero or less. `StartRefusal` carries a status, a code and a message.
- `dry_run_enabled` is true when `LUPIN_PODCAST_PROXY_DRY_RUN` is `true`, `1` or `yes`, or the INI key is true. A dry run does every check, writes the spent-card row and queues nothing.
