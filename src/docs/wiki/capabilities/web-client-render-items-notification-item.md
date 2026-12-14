---
capability: web-client-render-items-notification-item
pin_algorithm: py3.13.xd4331a/ts5.9.3
pins:
  - src.lupin_app.static.js.multiplexer.render.templates.notificationItem.renderNotificationItem@8f615ab128
  - src.lupin_app.static.js.multiplexer.render.templates.notificationItem.expiredBadge@fd988874c8
  - src.lupin_app.static.js.multiplexer.render.templates.notificationItem.cornerPauseButton@35b3ce7da1
  - src.lupin_app.static.js.multiplexer.render.templates.notificationItem.cornerStopButton@62f089c470
  - src.lupin_app.static.js.multiplexer.render.templates.predictionVoteControls.renderPredictionVoteControls@54c28368e7
  - src.lupin_app.static.js.multiplexer.render.templates.notificationItem.notDeliveredBadge@e29fd848eb
---
# Notification item and vote controls

Builds one chat-bubble row for a notification, plus the thumbs vote buttons a prediction hint can carry.

## Item
- `renderNotificationItem( notification, opts )` returns a `.sender-message` div with `data-id-hash` set. `opts` takes `appTimezone` and `predictionVote`. Vote controls are drawn only for a hint that carries a confidence, which only a ready forecast does. `dateAccordion.ts` calls it; `senderCard.ts` only forwards the options. A row with `not_delivered` shows a "not delivered" badge (`notDeliveredBadge`).
- The class adds `incoming` or `outgoing` from `direction` (default incoming), and `expired-response` when `was_expired` is true.
- It shows `time_display` or the formatted `ts`, and the message as inline markdown. A progress group wraps this in a head with a toggle and an empty history block.
- `expiredBadge()` returns the "EXPIRED" span nested after the message text.
- The 📋 comes from the shared `abstractIndicator` in `actionRequiredChrome.ts`, called with a null title. Its `data-abstract` holds the text. The template attaches no listener; `ReadingPaneRenderer.ts` and `abstractTooltip.ts` read it on click.
- `cornerPauseButton( idHash )` and `cornerStopButton( idHash )` return buttons carrying `data-notification-id`. They are added to incoming bubbles only and carry no listener.

## Votes
- `renderPredictionVoteControls( opts, handlers )` returns null when `notificationId` is empty or `confidencePct` is under `PREDICTION_VOTE_MIN_PCT`.
- Otherwise it returns a `.prediction-hint-vote` div with up and down buttons. A click marks that button `selected`, adds `voted`, and calls `handlers.onVote( dir )`.
- A `castVote` in `opts` pre-selects the matching button. `actionRequiredChrome.ts` and the item both call it.

The item decides which controls exist, and the list renderer's delegated handler gives the corner buttons their behaviour. With a `prediction_hint`, the item calls the vote template with `notificationId`, `confidencePct` and `castVote` (from its optional `predictionVote` option). The handler is `onVote`. The template can return nothing.
