---
capability: web-client-shared-helpers
pin_algorithm: py3.13.xd4331a/ts5.9.3
pins: [
  src.lupin_app.static.js.multiplexer.shared.types.sentReceipt@e2aa4c83e7, src.lupin_app.static.js.shared.card-splitter.answerFloor@e7bab2f551,
  src.lupin_app.static.js.shared.card-splitter.cardHeight@88b0af1252, src.lupin_app.static.js.shared.card-splitter.initCardSplitter@45a160aed7,
  src.lupin_app.static.js.shared.card-splitter.publishOnWindow@80ea196edd, src.lupin_app.static.js.shared.operator-message.operatorMessagePath@d6f64eb037,
  src.lupin_app.static.js.shared.operator-message.operatorMessageReceipt@269aed43f0, src.lupin_app.static.js.shared.operator-message.publishOnWindow@b3bbcf6655,
  src.lupin_app.static.js.shared.pane-title.paneTitle@aeb4ff8bdb, src.lupin_app.static.js.shared.pane-title.publishOnWindow@2436e1b875,
  src.lupin_app.static.js.shared.row-stamp.formatShortStamp@e9d18ccbbb, src.lupin_app.static.js.shared.row-stamp.publishOnWindow@e362c422c6,
  src.lupin_app.static.js.shared.reply-format.formatMultipleChoiceResponse@c7a5e01790, src.lupin_app.static.js.shared.reply-format.formatReplyText@b2f8de608c,
  src.lupin_app.static.js.shared.reply-format.publishOnWindow@3fd760421e, src.lupin_app.static.js.shared.row-stamp.formatDateTime@254886ee30,
  src.lupin_app.static.js.shared.row-stamp.formatDay@c1b54d5dcc, src.lupin_app.static.js.shared.row-stamp.formatTimeOfDay@c82d35180b,
  src.lupin_app.static.js.shared.row-stamp.reportRejectedZone@67e0185d5f, src.lupin_app.static.js.shared.row-stamp.expectConfiguredZone@fea3ca2148,
  src.lupin_app.static.js.shared.row-stamp.setConfiguredZone@d06fc293fd, src.lupin_app.static.js.shared.row-stamp.formatAmendmentStamps@423ededaa7,
  src.lupin_app.static.js.shared.row-stamp.readAppTimezone@e50641883b
]
---
# Web client: helpers shared by both clients

Small modules in `static/js/shared/` that the multiplexer imports and `notifications.js` reads from a window global. Each has a `publishOnWindow`.

## Reading pane
- `paneTitle( cardInPane, entryTitle )` gives the header: the entry title, or "Action Required", followed by the title after a middle dot when there is one.
- `initCardSplitter` wires the drag bar between the action-required card and the content. It returns an unbind function.
- `answerFloor` is the least slot height that keeps the answer row in view. `cardHeight` clamps a drag between that floor and the content minimum.

## Task rows
- `formatShortStamp( iso, zone )` reads as "2026.12.08 at 10:48:00", in the app zone or labelled UTC. Bad input gives "—". `formatTimeOfDay` gives "11:20" and `formatDay` gives "2026.12.31". All three use `formatDateTime`; `reportRejectedZone` tells the caller about a bad zone name. `formatAmendmentStamps( body, zone )` shows a ticket body's two amendment divider times that way, for display only.
- `setConfiguredZone` keeps the server's zone for a caller that passes none. After `expectConfiguredZone`, such a caller gets no time until that call. `readAppTimezone` asks the server for the zone, reports why there is none, and returns null.

## Messages to a seat
- `operatorMessagePath` builds the `/api/notify` request with `direction=human_to_ai`.
- `operatorMessageReceipt` reads the reply. Nobody got it and no row id means a failure; with a row id the message is kept as not delivered.
- `sentReceipt`, in the multiplexer's `types.ts`, returns just the receipt.

## Replies to an ask
- `formatReplyText`, in `reply-format.js`, makes a stored multiple-choice or batch reply readable and leaves any other text alone. `formatMultipleChoiceResponse` does the work: the answers without their headers, joined with " • ".
- `notifications.js` reads them from `window.LUPIN_REPLY_FORMAT`, which `publishOnWindow` sets.
