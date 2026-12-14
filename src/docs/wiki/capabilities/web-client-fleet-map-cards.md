---
capability: web-client-fleet-map-cards
pin_algorithm: py3.13.xd4331a/ts5.9.3
pins:
  - src.lupin_app.static.js.shared.fleet-map.block@dcbfa97e42
  - src.lupin_app.static.js.shared.fleet-map.card@35c1d7fc0c
  - src.lupin_app.static.js.shared.fleet-map.cardRefreshText@0ff0ea6df6
  - src.lupin_app.static.js.shared.fleet-map.controlName@4f70ce24d5
  - src.lupin_app.static.js.shared.fleet-map.drawerBody@ba463bc0d1
  - src.lupin_app.static.js.shared.fleet-map.el@4411260582
  - src.lupin_app.static.js.shared.fleet-map.floatPopup@0fe74e6700
  - src.lupin_app.static.js.shared.fleet-map.isManager@24584e80b9
  - src.lupin_app.static.js.shared.fleet-map.itemParts@9feef6f271
  - src.lupin_app.static.js.shared.fleet-map.messageJobId@9290d9b7e6
  - src.lupin_app.static.js.shared.fleet-map.messagePath@ea3af22cbc
  - src.lupin_app.static.js.shared.fleet-map.questionParts@2bb1e3b024
  - src.lupin_app.static.js.shared.fleet-map.rowLink@eb0e0422ed
  - src.lupin_app.static.js.shared.fleet-map.seatSenderIds@dfb7f0bfb0
  - src.lupin_app.static.js.shared.fleet-map.timelineLane@ea4999c4b9
  - src.lupin_app.static.js.shared.fleet-map.topicList@efad4145d2
  - src.lupin_app.static.js.shared.fleet-map.topicMark@2cbce9890a
  - src.lupin_app.static.js.shared.fleet-map.usable@3fd29c3435
  - src.lupin_app.static.js.shared.fleet-map.whereText@4be29c2462
---
# Web client: fleet map cards and messages

How [[web-client-fleet-map]] draws a seat and messages a manager. All of it is in `shared/fleet-map.js`.

## Drawing
- `el` builds nodes with text only, never HTML. `card` draws one seat and `drawerBody` its detail, through `block`, `itemParts` and `timelineLane`.
- `cardRefreshText` words a card's refresh state. `topicList`, `topicMark`, `questionParts` and `whereText` draw waiting topics. `rowLink` links a task row.
- `controlName` and `usable` keep keyboard focus on the same control through a repaint.

## Messaging a manager
- Only a seat where `isManager` is true can be messaged. `messagePath` builds the request, and `seatSenderIds` names the card that files it.
- `floatPopup` makes the pop-up draggable and resizable. A refused send stays in the pop-up with its reason.
