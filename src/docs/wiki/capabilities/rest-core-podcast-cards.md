---
capability: rest-core-podcast-cards
pin_algorithm: py3.13.x918c89/ts5.9.3
pins:
  - cosa.rest.podcast_proxy.StartRefusal@26f44c9ab4
  - cosa.rest.podcast_proxy.asker_label@cc8bd9c6ac
  - cosa.rest.podcast_proxy.binding_id@62a7fbe674
  - cosa.rest.podcast_proxy.default_yes_due@5b5523c13a
  - cosa.rest.podcast_proxy.answer_word@021aba4556
  - cosa.rest.podcast_proxy.max_age_seconds@21b01c71e6
  - cosa.rest.podcast_proxy.dry_run_enabled@e839d6ab46
  - cosa.rest.podcast_proxy.card_options@3e7e5d6325
  - cosa.rest.podcast_proxy.normalize_languages@5d6aea729f
---
# Approved-job cards: the payload, the words and the default

The card a person answers before a job of a document starts, as [[approved-job-door]] writes it. The file check is [[rest-core-podcast-door]].

## Card
- `approved_card_payload( facts, asker, session_id, job, options )` is what the server stores. Its keys are `kind`, `job_kind`, `command`, `scope_path`, `server_path`, `name`, `size`, `sha256`, `asked_by` and `asked_by_session`, plus each option given.
- `kind` is the card kind `approved_job` and `job_kind` is the registry kind. Every value is server-made. The recipient is the card row's own `recipient_id`.
- `approved_payload_shape_ok( payload )` checks the card kind and the registry kind. Every key of `APPROVED_PAYLOAD_KEYS` must be present, and any other key must be one of that kind's options.
- `card_options( payload )` returns `( script_type, languages, review, length )`, each `None` when absent. `normalize_languages` turns a comma string or list into codes, or `None` for English only.
- `asker_label` reads `<persona> (<id>)` for a session the bridge knows, else `an unrecognized session (<id>)`. The caller's actor string is never in it.
- `binding_id( session_id, seat )` is the first 8 characters of the seat's stable id. Without a seat or a stable id it is the given id.
- `approved_card_text( payload, recipient )` returns the `(question, abstract)` pair. The question holds no path or hash.
- The abstract says who asked and that the job starts as the reader on a yes. For a person's account it adds that silence for 60 seconds starts it too.
- A recipient whose roles hold `service_account` gets no 60-second clause, because its timeout starts nothing.

## Where a card stands
- `approved_card_state( card, now )` returns `( state, code )`, and `code` is None unless the state is `refused`.
- A login yes from the card's recipient reads `waiting` until a job is recorded. So does a card whose own default of yes stands.
- A yes posted with an API key reads `refused` with code `api_key_yes`. A no or a neither reads `declined`.
- A card closed with no answer and no default yes, such as one dismissed with the ✕, reads `expired`. The full list is on [[approved-job-door]].
- `default_yes_due( card, now )` is true when the card's default is yes and it timed out unanswered. A card dismissed with the ✕ never counts. `answer_word( value )` is the stance `extract_qualifier_comment` reads, so a typed comment is dropped. A value with no recognised stance, or not a string, gives `""`.

## Start
- `max_age_seconds` reads the INI age `podcast proxy card max age seconds`, default 900. It raises `ValueError` for zero or less.
- `dry_run_enabled` is true when `LUPIN_PODCAST_PROXY_DRY_RUN` is `true`, `1` or `yes`, or the INI key is true. A dry run does every check, writes the spent-card row and queues nothing.
- `StartRefusal` carries the HTTP status, the client-facing code and the message of a start the server refuses.
