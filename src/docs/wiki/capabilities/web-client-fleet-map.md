---
capability: web-client-fleet-map
pin_algorithm: py3.13.xd4331a/ts5.9.3
pins:
  - src.lupin_app.static.js.multiplexer.render.fleetMapLauncher.mountFleetMap@78322036fd
  - src.lupin_app.static.js.shared.fleet-map.applySeatUpdate@686c0e8e98
  - src.lupin_app.static.js.shared.fleet-map.createFleetMap@214b1f29ea
  - src.lupin_app.static.js.shared.fleet-map.headerState@ead16edc2c
  - src.lupin_app.static.js.shared.fleet-map.orderSeats@d407d9e0d7
  - src.lupin_app.static.js.shared.fleet-map.publishOnWindow@ee4363dcca
  - src.lupin_app.static.js.shared.fleet-map.snapshotFromReports@7f6768c5c4
---
# Web client: the fleet map

The globe overlay that shows every seat, what it reports and what waits on the operator. Both clients build it from `shared/fleet-map.js`; the multiplexer mounts it through `mountFleetMap`.

Drawing the cards and messaging a manager are on [[web-client-fleet-map-cards]].

## The overlay
- `createFleetMap` builds one controller. Nothing is drawn until `open`, which reads `/api/fleet/map`; `close` returns focus to the opener.
- `mountFleetMap` wires `#fleet-map-globe-btn` and the `fleet_report_update` event, and throws without the button.
- On a 404, unless a live map is already shown, it reads the stored reports instead: `snapshotFromReports` makes a reports-only snapshot with no live facts.
- Refresh posts `/api/fleet/refresh`; a cooldown disables it. `headerState` words the refresh count and the seats waiting on the operator.
- While a seat is asked, the map is read again after 95 s. If that read fails, asked seats show no reply.
- `applySeatUpdate` folds a pushed update into the snapshot. `orderSeats` lists each root followed by everyone who reports to it.

## Classic page
- `publishOnWindow` sets `LUPIN_FLEET_MAP` for `notifications.js`.
