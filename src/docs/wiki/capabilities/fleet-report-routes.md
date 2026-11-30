---
capability: fleet-report-routes
pin_algorithm: py3.13.x918c89/ts5.9.3
pins:
  - cosa.rest.fleet_report_schema.NowWork@d3903bf1b9
  - cosa.rest.fleet_report_schema.FinishedWork@f4d74e7727
  - cosa.rest.fleet_report_schema.NextWork@8303ab93ef
  - cosa.rest.fleet_report_schema.BlockedOn@edbf086020
  - cosa.rest.fleet_report_schema.DependsOn@11884daa5f
  - cosa.rest.fleet_report_schema.SeatReportForm@5755b0c7eb
  - cosa.rest.fleet_report_schema.SeatReportPublish@30765a3c73
  - cosa.rest.db.repositories.seat_report_repository.SeatReportRepository@882050fda4
  - cosa.rest.routers.fleet_reports.publish_report@7d25fe3e64
  - cosa.rest.routers.fleet_reports.read_reports@a9c946e4c3
  - cosa.rest.routers.fleet_reports.read_map@88ddddc46a
  - cosa.rest.routers.fleet_reports.refresh_map@ffa7d0c9c8
  - cosa.rest.routers.fleet_reports.get_fleet_sessions@024b2d0ee6
  - cosa.rest.routers.fleet_reports.get_map_builder@22d95586c7
  - cosa.rest.routers.fleet_reports.get_refresher@bdd5ebc5a8
---
# Fleet report form and routes
The server side of a seat's own report. A seat publishes it as [[fleet-report-publish]] describes, and [[fleet-map-join-and-refresh]] joins it into the map.

## The form
- `SeatReportForm` holds a headline of at most 15 words, a work state, and `now` (`NowWork`).
- It also holds up to 3 `FinishedWork` and 3 `NextWork` entries, and up to 5 `BlockedOn` and 5 `DependsOn`.
- An unknown field, a row id shorter than 36 characters, or a time with no zone is refused. `BlockedOn` takes only the task store's blocker kinds.
- `SeatReportPublish` is the publish body: session id, stable session id, persona, project and the form.

## Storage
- `SeatReportRepository.save_latest` replaces the one row of a stable session id, and the caller commits.
- `list_reports` returns every row ordered by persona, or those matching one session id.

## The routes, under `/api/fleet`
- All take an API key or a Bearer token. `publish_report` (`POST /reports`) answers 409 when the fleet state lists that session under another persona.
- A seat the fleet state cannot vouch for is stored with `identity_verified` false and checked again on each read.
- `read_reports` returns `{ count, reports }`. `read_map` marks overdue asks, then serves the joined map.
- `refresh_map` (`POST /refresh`) asks only seats that have the tool and an old or missing report.
- `get_fleet_sessions` maps session to persona off the event loop, empty when the arbiter is unreachable.
- `get_refresher` builds the one refresher from the `fleet map` INI keys, and `get_map_builder` imports the join on first use.
