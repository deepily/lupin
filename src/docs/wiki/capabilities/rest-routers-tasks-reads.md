---
capability: rest-routers-tasks-reads
pin_algorithm: py3.13.xd4331a/ts5.9.3
pins:
  - cosa.rest.routers.tasks.query_tasks@38ebc89df8
  - cosa.rest.routers.tasks.query_event_stream@5bc1fb024a
  - cosa.rest.routers.tasks.get_flow_ratio@257e2c64af
  - cosa.rest.routers.tasks.FlowRatioSettingsRequest@8ecb708536
  - cosa.rest.routers.tasks.get_flow_ratio_settings@19a40cdd2a
  - cosa.rest.routers.tasks.patch_flow_ratio_settings@37957a39c8
  - cosa.rest.routers.tasks.delete_flow_ratio_settings@394f1ffeb2
  - cosa.rest.routers.tasks.list_promotion_tickets@0006ec0f91
  - cosa.rest.routers.tasks.get_promotion_ticket@5a79b7fc16
  - cosa.rest.routers.tasks.get_task@7e8446a939
  - cosa.rest.routers.tasks.get_task_events@00562e21db
  - cosa.rest.routers.tasks.get_epic_stories@3876b4aef0
---
# Task store query and report routes

The read routes of `cosa.rest.routers.tasks`, under `/api`, plus the flow-ratio settings. Writes are in [[rest-routers-tasks-writes]].

## What it does
- `query_tasks`, `GET /tasks`: exact-match filters, newest first, `limit` up to 500. `origin_ref` matches exactly and `created_since` bounds creation time. It returns `tasks`, `count`, `total`, `has_more`, `truncated` and `warnings`. `count_only=true` returns a true count with a per-status `breakdown` and a `priority_breakdown`. Without `unscoped_audit=true`, a row query (not `count_only`) that would return over 50 live non-terminal rows with no narrowing filter is 400.
- `query_event_stream`, `GET /tasks/events`: the audit trail across all items, newest first, filtered by actor, transition, `to_status`, project and `since` and `until` on the event time. An unknown `to_status` is 422.
- `get_task`, `GET /tasks/{id}`: one item by full UUID or a hex prefix of 4 or more characters. An ambiguous prefix or a junk reference is 422, and no match is 404.
- `get_task_events`: one item's events, oldest first. 404 for an unknown item.
- `get_flow_ratio`, `GET /tasks/flow-ratio`: created against closed over a rolling window (`window_hours` 1 to 8760, optional `project`). It returns `ratio`, `verdict`, `room_for`, `close_needed`, `headroom` and `free_creates`. The verdict is `idle` for an empty window, else what the create gate says, free creates included. `ratio` is null when nothing is closed. Show `room_for`. It is `0` at capacity but still legal (the board says `FULL`). It is null when the gate already refuses, which is `close_needed`, not zero. `headroom` is one higher wherever `room_for` is a number.
- `get_flow_ratio_settings`, `patch_flow_ratio_settings` and `delete_flow_ratio_settings`, `/tasks/flow-ratio/settings`: read the live settings with their sources, set an override, or clear it. The override is admin only, takes a partial `FlowRatioSettingsRequest` of `window_hours`, `allow_below` and `free_creates`, and a body with none is 422.
- `list_promotion_tickets` (`GET /tasks/promotions`) lists pending tickets by default, newest first, `state=all` for every state. `get_promotion_ticket` returns one with its `response_body`, or 404.
- `get_epic_stories` (`GET /api/epic-stories`) serves `src/conf/epic-stories.json` with a `count`. A missing file is 200 with no stories, and an invalid one is 500.

## Don't
- Don't read `count` as the result size. Use `total` and `has_more`.

## Invariants
- A junk enum filter is 422, never an empty result.
