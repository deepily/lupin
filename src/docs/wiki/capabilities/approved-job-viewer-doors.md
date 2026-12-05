---
capability: approved-job-viewer-doors
pin_algorithm: py3.13.xd4331a/ts5.9.3
pins:
  - cosa.rest.routers.approved_jobs.ViewerJobIn@706ccf3a8f
  - cosa.rest.routers.approved_jobs.check_a_viewer_file@f21d3ce2e8
  - cosa.rest.routers.approved_jobs.start_a_job_from_viewer@123d604eae
  - cosa.rest.routers.approved_jobs.viewer_variant@9f31a9b048
---
# The approved-job door: the doc viewer's doors

In the doc viewer the signed-in person's click is the yes, so no card is made. A session that wants a job of a document asks through [[approved-job-door]] instead. Every refusal has the body `{ detail: { code, message } }`.

## What it does
- `check_a_viewer_file` is `GET /api/approved-jobs/from-viewer/check?path=<scope>/<path>`. It answers `{ ok, name, size }`, or 400 with the file code, and writes nothing.
- `start_a_job_from_viewer` is `POST /api/approved-jobs/from-viewer`, with the body `ViewerJobIn`: `{ path, script_type, languages, review, length }`.
- The choices go through the podcast entry's `validated_options`, so a bad one is 400 `unknown_option` or `bad_option`, before the file is read. A field the body does not know is 422.
- The claim id is `viewer_claim_id` of the person, the file, its bytes and `viewer_variant` of the checked choices. A list of languages and the same comma string are one claim.
- The judged bytes are copied and queued through `queue_claimed_job` ([[approved-job-start]]), as the person who clicked.

## The old URLs
- Every `/api/podcast-proxy/` URL is deleted and answers 404 or 405: the session routes (`/ask`, `/start` and `/card/{card_id}`) and the viewer pair (`/from-viewer` and `/from-viewer/check`).
- The phone app has called `/api/approved-jobs/from-viewer` since lupin-mobile 4228bfe; an older phone build gets 404 from the old pair.

## Don't
- Don't call either door with an API key alone. They answer 403 `not_a_person`.

## Invariants
- A second click inside the card max age is 409 `spent`, with `job_id`; a claim with no job yet is 409 `claimed_no_job`.
- A failed queue call removes only its own copy and releases the claim (502 `queue_failed`), so pressing the button again works.
