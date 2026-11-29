---
capability: rest-core-podcast-cards
pin_algorithm: py3.13.xaad549/ts5.9.3
pins:
  - cosa.rest.podcast_proxy.StartRefusal@26f44c9ab4
  - cosa.rest.podcast_proxy.start_refusal@30958cd5aa
  - cosa.rest.podcast_proxy.asker_label@cc8bd9c6ac
  - cosa.rest.podcast_proxy.binding_id@62a7fbe674
  - cosa.rest.podcast_proxy.card_payload@328714bdc3
  - cosa.rest.podcast_proxy.card_text@a5102e2561
  - cosa.rest.podcast_proxy.card_state@ea4823328c
  - cosa.rest.podcast_proxy.default_yes_due@5b5523c13a
  - cosa.rest.podcast_proxy.answer_word@021aba4556
  - cosa.rest.podcast_proxy.max_age_seconds@21b01c71e6
  - cosa.rest.podcast_proxy.dry_run_enabled@e839d6ab46
  - cosa.rest.podcast_proxy.card_options@3e7e5d6325
  - cosa.rest.podcast_proxy.normalize_languages@5d6aea729f
  - cosa.rest.podcast_proxy.payload_shape_ok@464e36b640
---
# Podcast proxy: the approval card and the start

The question the operator answers, and the checks before a job starts. The file check is [[rest-core-podcast-door]].

## Card
- `card_payload( facts, asker, session_id )` is what the server stores: `kind`, `command`, `scope_path`, `server_path`, `name`, `size`, `sha256`, `asked_by` and `asked_by_session`. Every value is server-made.
- It adds `script_type`, `languages`, `review` and `length` only when given. `payload_shape_ok` takes the required keys plus any of those four, so an old card passes.
- `card_options( payload )` returns `( script_type, languages, review, length )`, each `None` when absent. `normalize_languages` turns a comma string or list into codes, or `None` for English only.
- `asker_label` reads `<persona> (<id>)` for a session the bridge knows, else `an unrecognized session (<id>)`. The caller's actor string is never in it.
- `binding_id( session_id, seat )` is the first 8 characters of the seat's stable id. Without a seat or a stable id it is the given id. A re-spun seat finds its card. It is a courtesy, not a lock.
- `card_text( payload )` returns the `(question, abstract)` pair. The question holds no path or hash. The question names a status report or an explainer podcast as such. The abstract lists the chosen options, length included, and says whether a Script Review card follows. Silence for a minute is a yes.
- `card_state( card, now )` is one of `waiting`, `yes`, `wrong_login`, `no`, `default_answer` or `expired`. It is `yes` once the card's own default of yes stands.
- `default_yes_due( card, now )` is true when the card's default is yes and it timed out unanswered. A card dismissed with the ✕ never counts. `answer_word( value )` is the stance `extract_qualifier_comment` reads, so a typed comment is dropped. A value with no recognised stance, or not a string, gives `""`.

## Start
- `start_refusal( card, actor_session, now, max_age )` is `None` only when all of these hold. The card exists with this feature's payload. It was asked and answered. Either the card's own default of yes now stands, or a person gave a yes on the operator's own login. A typed comment after the word is allowed. The caller is the asking seat by stable id. The card is no older than `max_age`. Otherwise it returns a `StartRefusal` with status, code and message.
- `max_age_seconds` reads the INI age, default 900. It raises `ValueError` for zero or less.
- `dry_run_enabled` is true when `LUPIN_PODCAST_PROXY_DRY_RUN` is `true`, `1` or `yes`, or the INI key is true. A dry run does every check, writes the spent-card row and queues nothing.
