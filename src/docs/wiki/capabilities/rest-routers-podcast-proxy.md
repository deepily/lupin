---
capability: rest-routers-podcast-proxy
pin_algorithm: py3.13.xd4331a/ts5.9.3
pins:
  - cosa.rest.routers.podcast_proxy.ViewerIn@75de0b31c1
  - cosa.rest.routers.podcast_proxy.check_a_viewer_file@f21d3ce2e8
  - cosa.rest.routers.podcast_proxy.start_a_podcast_from_viewer@6f3e816960
---
# Podcast proxy: the viewer door

The `/api/podcast-proxy` routes a signed-in person uses from the doc viewer. A session that wants a job of a document asks through [[approved-job-door]], and a person's yes starts it. The old session routes (`/ask`, `/start` and `/card/{card_id}`) are deleted and answer 404 or 405. Every refusal the viewer doors raise themselves has the body `{ detail: { code, message } }`.

## What it does
- `ViewerIn` carries a `path` and the optional choices `script_type`, `languages`, `review` and `length`. An unknown type, mode or length fails validation. `check_a_viewer_file` is `GET /api/podcast-proxy/from-viewer/check?path=<scope>/<path>`. It says whether the viewer may offer a podcast, and returns `{ ok, name, size }`.
- `start_a_podcast_from_viewer` is `POST /api/podcast-proxy/from-viewer`. It treats the click as the yes and queues a job for the caller. The choices are part of the claim; a different choice is a new claim. `length` joins the claim only when chosen, so a claim made before it existed keeps its id. It answers 409 `spent` or `claimed_no_job` for a repeat of the same file and bytes inside the card's maximum age.
- The judged bytes are copied into `approved_jobs.copy_directory`, and queued through `queue_claimed_job` ([[approved-job-start]]).

## Don't
- Don't call the viewer doors with an API key alone. They answer 403 `not_a_person`.

## Invariants
- A failed queue call removes only its own copy and releases the claim (502 `queue_failed`).
