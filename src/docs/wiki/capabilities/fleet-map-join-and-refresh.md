---
capability: fleet-map-join-and-refresh
pin_algorithm: py3.13.x58e977/ts5.9.3
pins:
  - cosa.rest.fleet_map_join.build_fleet_map@a1644588ea
  - cosa.rest.fleet_map_join.mismatch_flags@015c18b636
  - cosa.rest.fleet_map_join.is_seat_actor@54997e7de1
  - cosa.rest.fleet_refresh.FleetRefresher@57b6d318b1
---
# Fleet map: the join and the refresh
How the map's cards are built and how old reports are asked for again. The routes are on [[fleet-report-routes]].

## The join
- `build_fleet_map( db_session, fleet_sessions, reports, now )` returns one card per fleet-state seat and writes nothing.
- A fact comes from the records, and a claim from the seat's report. A seat's rows are found by persona.
- A seat is waiting on the operator only for four things. They are an honoured hold and its own blocked row.
- The others are an unanswered ask that has not expired, and a `not_approved` row its report names.
- A held row no report names is left off the map, so the holding area does not fill it.
- Each open question carries `ask`, one plain sentence saying what the operator is asked, and the row's `title`.
- A worker never shows as waiting on the operator. Its questions move to the card of the row's accountable manager, else of the manager that spawned it. With neither listed, they stay on the worker.
- Only a card marked as a manager receives them. A card lists each row once and names everyone waiting.
- A card push carries the reporting seat and every manager's card, because a wait can move between them.
- A report that claims a wait with nothing on record adds one `report_claim` question, which does not mark the seat as waiting.
- The overlay draws 🙋 on each waiting question, and on listed rows that wait, never on a card's header.
- `mismatch_flags` lists where report and records disagree, such as work on a closed row or an unrecorded wait.
- A seat with no report can carry only `blocked_on_finished_work`.
- `is_seat_actor` is True only when a task event's actor ends in a space and the seat's first 8 id characters.

## The refresh
- `FleetRefresher.start` asks each seat that has the tool and no report younger than the stale limit.
- Inside the cooldown it sends nothing. A send that fails shows as "request not sent".
- `answered` records a publish. `expire` marks asks past the reply limit `no_reply`.
- The state is in memory, so a bounce forgets a refresh in flight.
