> Part 9 of 9 of the [Lupin REST API Quick Reference](../rest-api-reference.md): job id prefixes and cross-reference.

## Job ID Prefixes

| Prefix | Job Type | Submit Endpoint |
|--------|----------|-----------------|
| `dr-` | Deep Research | `/api/v2/submit` with `"agent router go to deep research"` (`/api/deep-research/submit` is now 410) |
| `pg-` | Podcast Generator | `/api/v2/ask` with `"agent router go to podcast generator"` (`/api/podcast-generator/submit` is now 410) |
| `rp-` | Research-to-Podcast | `/api/v2/submit` with `"agent router go to research to podcast"` (`/api/deep-research-to-podcast/submit` is now 410) |
| `cc-` | Claude Code | `/api/v2/submit` with `"agent router go to claude code"` (both `/api/claude-code/*` doors are now 410) |
| `swe-` | SWE Team | `/api/v2/submit` with `"agent router go to swe team"` (`/api/swe-team/submit` is now 410) |
| `ts-` | Test Suite | `/api/v2/submit` with `"agent router go to test suite"` (`/api/test-suite/submit` is now 410) |
| `bfe-` | Bug Fix Expediter | `/api/v2/ask` with `"agent router go to bug fix expediter"` (`/api/push` is now 410) |
| `tfe-` | Test Fix Expediter | `/api/v2/ask` with `"agent router go to test fix expediter"` (`/api/push` is now 410) |
| `mock-` | Mock Job | `/api/v2/submit` with `"agent router go to mock job"` (`/api/mock-job/submit` is now 410) |
| `px-` | Process Explainer preview | `/api/v2/submit` with `"agent router go to process explainer"`, an admin person only; or the `process_explainer` kind of `POST /api/approved-jobs/ask` |

---

## Cross-Reference: Deep-Dive Documentation

| Topic | Document |
|-------|----------|
| Notification system | [`notification-api.md`](../notification-api.md) |
| WebSocket architecture | [`websocket-architecture.md`](../websocket-architecture.md) |
| WebSocket events | [`websocket-events.md`](../websocket-events.md) |
| CC transcript console | [`websocket-events.md`](../websocket-events.md) § CC Transcript Console Events |
| WebSocket troubleshooting | [`websocket-troubleshooting.md`](../websocket-troubleshooting.md) |
| Interactive testing | [`automated-interactive-testing.md`](../automated-interactive-testing.md) |
| Frontend architecture | [`lupin-mpa-frontend-architecture.md`](../lupin-mpa-frontend-architecture.md) |

## 30. Background Jobs (`/api/jobs/*`)

One endpoint for every scheduled or looping job. The reader computes health by the rules of the reporting design; the page computes nothing about it.
Each job's promise is in `src/conf/job-registry.json`. Each run's report is a `job-summary.json` written by the job. Guide: [job-reporting-backend.md](../job-reporting-backend.md).

| Method | Path | Auth | Summary |
|---|---|---|---|
| GET | `/api/jobs/summary` | API key or JWT | `jobs-summary/1` plus `caller_is_operator` (true only for the operator login): one entry per registered job (23 today), worst state first, each with state, reasons, debts, schedule, strip, `runnable` and targets |
| POST | `/api/jobs/{job}/run` | Operator login only | Starts one run with trigger `hand`: 200 started, 403 not the operator, 404 unknown job, 409 run lock held, 422 not runnable |

## 31. Scheduled Jobs (`/api/cron-jobs`)

Each registry job has an on/off switch, the key `cron job <job> enabled` in `lupin-app.ini`. The job reads it at its next start; a run already going is not stopped. Every read comes fresh from the file, never from the configuration manager. Who flipped a switch is kept in `cron-job-switches-state.json` beside the write lock (attribution only; the switch is the key). Code: `cosa/rest/cron_job_switches.py`, `cosa/rest/routers/cron_jobs.py`.

| Method | Path | Auth | Summary |
|---|---|---|---|
| GET | `/api/cron-jobs` | API key or JWT | `{ jobs, caller_is_admin }`. A row per registry job: `job`, `title`, `schedule`, `key`, `enabled` (true, false, or null when the key is absent, duplicated or not a boolean), `honoured` (true only for a `cron_managed` job, the ones `lupin_mcp.job_run` runs), `drift` (the file disagrees with the record: edited outside the endpoint), `last_changed_by`, `last_changed_at` |
| PUT | `/api/cron-jobs/{job}/enabled` | Admin login only | Body `{ "on": bool }`. 200 the row re-read from the file; 403 an API key alone or a non-admin login (nothing written); 404 unknown job; 409 the job is not `honoured`, or the file lacks the key or defines it twice (nothing written); 422 a body that is not a bare boolean; 500 the file cannot be written. Emits the `cron_job_switch_changed` WebSocket event. It is the only writer of these keys; `test_every_cron_job_switch_has_one_writer.py` fails on another |

## 29. Pair Labelling (`/api/pair-labelling/*`)

A reviewer labels the pairs of a blind `semdup_pair` packet from the page `/app/pair-labelling?reviewer=<name>`. The default reviewer is `rick`.
The packet is `packet-<reviewer>.jsonl` in the folder named by `LUPIN_PAIR_LABELLING_DIR`, which defaults to the packets folder of the run named in `pair_labelling.py`.
Labels go to `labels-<reviewer>.jsonl` beside it, and `read_labels` accepts the file. The router never opens the run's key folder.
Each label is written to a temp file, checked with `read_labels`, and renamed over the old file. A re-answer therefore replaces the pair's line.

| Method | Path | Auth | Summary |
|---|---|---|---|
| GET | `/api/pair-labelling/state` | API key or JWT | `{ reviewer, total, labelled, unsure, resume }`; `resume` is the first unlabelled position, else the first unsure one, else null |
| GET | `/api/pair-labelling/item` | API key or JWT | One pair by `position`: `{ position, total, labelled, item_id, a, b, label }`, with nothing about its type or origin |
| POST | `/api/pair-labelling/label` | API key or JWT | Write `{ item_id, same_job, unsure, note, reviewer }`, then answer as `state` does |

`same_job` true is `AS_PROPOSED`, false is `NONE`, `symbols` is empty, and `OTHER` is never written.
Unsure is the leaning choice plus a note that starts `UNSURE:`.
The rule is `SAME_JOB_OF_CHOICE` in `src/cosa/repo/labelling/pair_labels.py`. The proof reads labels with `same_job_labels( path )`.

Failures:

- 404: an unknown reviewer, pair or position.
- 422: a bad reviewer name, or a note over 2,000 characters.
- 500: a packet or labels file that fails validation.

## 32. Fleet Map Seat Reports (`/api/fleet/*`)

Each seat reports what it is doing through a fixed form, published by the `publish_fleet_report` MCP tool. One latest report is kept per stable session id, in the `seat_reports` table.
The form and its limits are in `src/cosa/rest/fleet_report_schema.py`.

| Method | Path | Auth | Summary |
|---|---|---|---|
| POST | `/api/fleet/reports` | API key or JWT | Body `{ session_id, stable_session_id, persona, project, report }`. 200 the stored record; 409 `persona_mismatch` when the fleet state names another persona for the stable id; 422 a bad form |
| GET | `/api/fleet/reports` | API key or JWT | `{ count, reports }`; `?session_id=` matches the stable id or the id at publish time |
| GET | `/api/fleet/map` | API key or JWT | `{ snapshot_age, as_of, refresh, seats }`, one card per fleet session |
| POST | `/api/fleet/refresh` | API key or JWT | Asks each seat that has the report tool and an old or missing report, then answers as the map does. Inside the cooldown it is 200 and sends nothing |

A record carries `as_of` (server time, UTC) and `identity_verified`. The latter is false while the fleet state cannot confirm the persona. That check catches mistakes, not spoofing.
Each answer or miss during a refresh is pushed as the `fleet_report_update` WebSocket event.

## 33. Process Explainer (`/api/explainers/*`)

What the viewer page reads of one process explainer preview run, its Redraw, and Accept. The run id is its demo id, such as `demo-20261217T170000Z-a1b2`. Capability page: `src/docs/wiki/capabilities/process-explainer-preview.md`.

| Method | Path | Auth | Summary |
|---|---|---|---|
| GET | `/api/explainers/preview?id=<run id>` | Admin JWT | `{ run_id, folder, title, source, dry_run, answers, stage, stopped_because, checks_pending, busy, checks, may_narrate, why_not, target_seconds, seconds, video, scenes, default_pause, key_point_limit }`; each scene has its `pause`, `key_point`, `key_point_page`, and its lines with verdicts, times and `written_by`. Reads files and changes none. A non-admin gets 403 before any file is read. Every id that names no readable run gets the same 404 `not_found` |
| POST | `/api/explainers/redraw?id=<run id>` | Admin JWT | Body `{ scenes_sha256, scenes: [ { name, boxes } ] }`, one box per line the page showed. Saves the words and queues a `px` job for the same run; returns `{ job_id, status, queue_position }`. 409 `busy` with `holder` while another job holds the run; 409 `changed` when the words changed since the page read them; 422 `words_refused` with `refusals: [ { scene, box, message } ]`; 403 `refused` when the job cannot be built. None of these changes a file. 502 `queue_failed` keeps the words, marks the run failed and frees it. Same 403 and 404 rules as the view |
| POST | `/api/explainers/frames?id=<run id>` | Admin JWT | Submit's body plus `scene`. Returns `{ fps, width, height, start, end, font, frames: [ { at, svg } ], captions: [ { start, end, text, speaker } ] }` for that scene. Saves nothing and buys no speech. |
| POST | `/api/explainers/relisten?id=<run id>` | Admin JWT | `{ scenes_sha256, pauses: { scene: seconds or null } }`. Saves the pauses and queues the narration with saved speech only. 409 `would_buy` when a sentence is not saved. |
| POST | `/api/explainers/submit?id=<run id>` | Admin JWT | Body `{ scenes_sha256, scenes: [ { name, boxes, pause, key_point, key_point_page, note } ], dropped: [ name ], add_to_document: [ { scene, box } ] }`, the scenes in their new order. Edits alone queue a `px` job and return `{ job_id, status, queue_position }`. With a note or an addition the edits are saved, `notes.json` is written and the reply is `{ job_id: null, status: "notes_sent", queue_position: null }`. 409 `busy`, `changed`, `notes_sent` or `nothing_to_send`; 422 `words_refused`; 403 `refused`; 502 `queue_failed`. Same 403 and 404 rules as the view |
| POST | `/api/explainers/accept?id=<run id>` | Admin JWT | Body `{ scene, line, rests_on, fault, reason }`, exactly as the view showed the line. Records the login's acceptance; returns `{ scene, line, acceptance }`. 409 `not_accepted` with the reason, and nothing written, when the line passed, changed, or a quote is false. Same 403 and 404 rules as the view |
