---
capability: rest-routers-podcast-proxy
pin_algorithm: py3.13.x918c89/ts5.9.3
pins:
  - cosa.rest.routers.podcast_proxy.AskIn@65510cf450
  - cosa.rest.routers.podcast_proxy.ask_for_a_podcast@2155698452
  - cosa.rest.routers.podcast_proxy.StartIn@835326d441
  - cosa.rest.routers.podcast_proxy.copy_directory@1e0fec326a
  - cosa.rest.routers.podcast_proxy.start_a_podcast@f8357a5664
  - cosa.rest.routers.podcast_proxy.podcast_card_status@e1921af7a0
  - cosa.rest.routers.podcast_proxy.ViewerIn@75de0b31c1
  - cosa.rest.routers.podcast_proxy.check_a_viewer_file@f21d3ce2e8
  - cosa.rest.routers.podcast_proxy.start_a_podcast_from_viewer@6f3e816960
---
# Podcast proxy doors

The `/api/podcast-proxy` routes. A seat asks, the operator answers yes on a card, and the seat starts the job. A signed-in person can start one from the doc viewer. Every refusal the doors raise themselves has the body `{ detail: { code, message } }`.

## What it does
- `ask_for_a_podcast` is `POST /api/podcast-proxy/ask`. It takes `AskIn` (`path`, `actor`, and optional `script_type`, `languages`, `review`, `length`). It judges the file, writes the yes/no card itself and returns `card_id` with `name`, `size`, `sha256`, `asked_by`, `expires_at` and `pushed`. A live card for the same file and bytes answers 409 `waiting_card`. The card waits 60 seconds and defaults to yes. It answers 404 `no_operator` when the operator's email is not configured on this server or the account is not found, and the message says which.
- `ask_for_a_podcast` and `start_a_podcast` need an `actor` shaped like `<persona> <hex tail>` (a tail of 6 or more lowercase hex characters), or they answer 400 `bad_actor`. Ask does not compare the tail to the caller's session. Start answers 403 `wrong_session` when the card was asked by another session.
- `start_a_podcast` is `POST /api/podcast-proxy/start`. It takes `StartIn` (`card_id`, `actor`), re-reads the card and the file, spends the card once, and queues the job with the card's options.
- `podcast_card_status` is `GET /api/podcast-proxy/card/{card_id}`. It describes a card: `state`, `spent` and `job_id`. A card this feature did not write answers 404 `no_card`.
- `ViewerIn` carries a `path` and the same four optional choices. An unknown type, mode or length fails validation. `check_a_viewer_file` is `GET /api/podcast-proxy/from-viewer/check?path=<scope>/<path>`. It says whether the viewer may offer a podcast, and returns `{ ok, name, size }`.
- `start_a_podcast_from_viewer` is `POST /api/podcast-proxy/from-viewer`. It treats the click as the yes and queues a job for the caller. The choices are part of the claim; a different choice is a new claim. `length` joins the claim only when chosen, so a claim made before it existed keeps its id. It answers 409 `spent` or `claimed_no_job` for a repeat of the same file and bytes inside the card's maximum age.
- `copy_directory` is `io/podcast-proxy` under the project root, where the judged bytes are copied.

## Don't
- Don't start twice on one card. A yes covers one job.
- Don't call the viewer doors with an API key alone. They answer 403 `not_a_person`.

## Invariants
- A failed queue call removes only its own copy and releases the claim (502 `queue_failed`).
