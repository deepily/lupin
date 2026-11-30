---
capability: fleet-map-join-and-refresh
pin_algorithm: py3.13.x918c89/ts5.9.3
pins:
  - cosa.rest.fleet_map_join.build_fleet_map@2358a89b81
  - cosa.rest.fleet_map_join.mismatch_flags@0ca6a4a5f6
  - cosa.rest.fleet_map_join.is_seat_actor@54997e7de1
  - cosa.rest.fleet_refresh.FleetRefresher@57b6d318b1
---
# Fleet map: the join and the refresh
How the map's cards are built and how old reports are asked for again. The routes are on [[fleet-report-routes]].

## The join
- `build_fleet_map( db_session, fleet_sessions, reports, now )` returns one card per fleet-state seat and writes nothing.
- A fact comes from the records, and a claim from the seat's report. A seat's rows are found by persona.
- A seat is waiting on the operator only for an honoured hold, its own blocked row, or an unanswered ask that has not expired.
- `mismatch_flags` lists where report and records disagree, such as work on a closed row or an unrecorded wait.
- A seat with no report can carry only `blocked_on_finished_work`.
- `is_seat_actor` is True only when a task event's actor ends in a space and the seat's first 8 id characters.

## The refresh
- `FleetRefresher.start` asks each seat that has the tool and no report younger than the stale limit.
- Inside the cooldown it sends nothing. A send that fails shows as "request not sent".
- `answered` records a publish. `expire` marks asks past the reply limit `no_reply`.
- The state is in memory, so a bounce forgets a refresh in flight.
