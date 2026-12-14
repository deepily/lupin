---
capability: web-client-notifications-script
pin_algorithm: py3.13.xd4331a/ts5.9.3
pins:
  - src.lupin_app.static.js.chunk-sequencer.ChunkSequencer@fdc10aae06
  - src.lupin_app.static.js.chunk-sequencer.runComparisonTest@8debe294c2
  - src.lupin_app.static.js.chunk-sequencer.testOriginalMethod@2bc4eab913
  - src.lupin_app.static.js.chunk-sequencer.testSequencedMethod@7b68996755
  - src.lupin_app.static.js.chunk-sequencer.stopAllTests@9cfd017a99
  - src.lupin_app.static.js.chunk-sequencer.clearLogs@96c49f73ef
  - src.lupin_app.static.js.chunk-sequencer.getCurrentSettings@6e33e0d114
  - src.lupin_app.static.js.notifications.ccConsoleResetStream@1dc22525db
  - src.lupin_app.static.js.notifications.ccConsoleBlockBytes@df0fa3d87d
  - src.lupin_app.static.js.notifications.ccConsoleResolveSessionId@168643882d
  - src.lupin_app.static.js.notifications.ccConsoleCanWatch@c5c3cc039c
  - src.lupin_app.static.js.notifications.ccConsoleBuildPageHref@7800981618
  - src.lupin_app.static.js.notifications.ccConsoleParseSenderId@27fe075f49
  - src.lupin_app.static.js.notifications.ccConsolePaintSenderButtons@42382e1bb8
  - src.lupin_app.static.js.notifications.ccConsolePaintSenderCard@8219885626
  - src.lupin_app.static.js.notifications.ccConsoleRenderPlanFor@239a51dadf
  - src.lupin_app.static.js.notifications.ccConsoleShouldRender@30460dc3d0
  - src.lupin_app.static.js.notifications.ccConsoleIsFrame@db318e8b12
  - src.lupin_app.static.js.notifications.ccConsoleBeginWatch@9964fe5867
  - src.lupin_app.static.js.notifications.ccConsoleEndWatch@efe6f62fe9
  - src.lupin_app.static.js.notifications.ccConsoleApplyChunk@092a363890
  - src.lupin_app.static.js.notifications.ccConsoleApplyState@e88891a26b
  - src.lupin_app.static.js.notifications.NotificationsUI@baa3cb796a
---
# Web client notifications script

The older notifications page script and the chunk sequencer it plays speech through. [[web-client-notification-panes]] describes the newer panes. No file in this group imports another; each is loaded on its own by the code that calls it.
## What it does
- `chunk-sequencer.js` stamps its log lines with `LupinAppZone.time` from `app-zone.js`: the server zone, or labelled UTC. `chunk-sequencer.js`. `ChunkSequencer`: Chunk Sequencing Test Laboratory - ElevenLabs Audio Order Fix. `runComparisonTest`: Runs the original and then the sequenced method on the same text. `testOriginalMethod`: Runs one test with the play-on-arrival handler using the page settings. `testSequencedMethod`: Runs a single test with the sequenced handler using the current page settings. `stopAllTests`: Stops streaming on both the original and sequenced handlers. `clearLogs`: Empties the on-page console log and leaves a short cleared and ready message. `getCurrentSettings`: Reads the test text, voice, model and quality profile from the page controls. `NotificationsUI` wraps every card's forecast in a closed `details` fold. It reports the first paint and each opened fold to `/api/notify/prediction-seen`, and keeps an opened fold open on a repaint. A forecast that is not ready shows its state text and the always-yes line.
- `NotificationsUI` wires the [[web-client-fleet-map]] and the shared card splitter, pane title and row stamp ([[web-client-shared-helpers]]). It keeps sent messages in the card history. At a 0% slider an urgent item still speaks if the floor fraction is above zero. A session name is read-only.
- The `NotificationsUI` holding area has the same Creator / Assignee toggle, kept under the key `lupin.holdingArea.groupBy`.
- `NotificationsUI` listens for `prediction_hint_updated` on the queue socket. `handlePredictionHintUpdated` keeps the card's Haiku forecast and writes it into every fold of that card on the page. `_buildContextForecastLine` and `_contextForecastText` word it, with a multiple-choice value shown as `header: choice` pairs. Opening a fold that still reads forecasting calls `_refreshContextForecast`, which reads `/api/notify/prediction-hint/<id>` and changes nothing when the call fails. A fold-open report carries the draft answer. `_draftAtReveal( id )` returns `{ value }` or null. It reads its own controls and builds the draft with the shared `window.LUPIN_DRAFT_AT_REVEAL.buildDraft` ([[web-client-render-action-required-draft]]). A throw, including a missing shared module, returns null. `_peekCurrentQuestionAnswer` reads the question on screen and marks nothing invalid.
- `NotificationsUI` also claims a click on a one-click approve link, with its own document listener registered ahead of the doc-link one ([[task-approve-link]]). Its Reading Pane iframe listener leaves a folder listing's ↗ link alone ([[web-client-render-dom-and-doc-links]]). A second listener claims the 📋 ticket link, and a mutation observer checks newly drawn approve links. The link parsing, click handlers and redraw check live once in `shared/approve-link.js`, which publishes `window.LUPIN_APPROVE_LINK`. `NotificationsUI` keeps thin methods (`_handleApprovePriorityLinkClick`, `_handleBatchApproveLinkClick`, `_handleBatchViewLinkClick` and the single-row ones). They pass in the page's sender, row reader and tooltip ([[task-approve-priority-link]], [[task-approve-batch-link]]). When a sender card moves to the top, `_captureHistoryPaneScroll` records its scrolled history panes and the offsets are restored after the move. It starts a finished podcast in the Play Here overlay when the config says `podcast_auto_play_here_on_finish`; see [[web-client-podcast-autoplay]].
- The task list bar draws an All button and four status chips (`renderTaskStatusChips`). `toggleTaskStatusChip` and `clearTaskStatusChips` repaint from the rows held, with no fetch. `filterTasksByStatusChips` narrows only what is drawn, so the "store unreachable" replay keeps every row. The rules are in [[web-client-task-status-filter]].
- `_showAbstractFor( anchor, abstract, titleOverride, tooltipWhenPaneBlocked )` is the one place an abstract is shown. In horizontal layout it opens the reading pane, or closes it on a second click on the same text. Otherwise, and for an action-required card's own indicator, it uses the floating tooltip. A 📋 click and a 📋 ticket link both call it. The ✕ and Esc run `cancelActionRequired`, which POSTs `dismissed: true` with no answer.
- `notifications.js`. `ccConsoleResetStream`: Reset everything scoped to one epoch's byte stream, keeping the watched seat. `ccConsoleBlockBytes`: A block's size for the ring budget: the UTF-8 byte length of its text. `ccConsoleResolveSessionId`: Resolve a sender card's 8-hex session id to the full `cc_session_id` to watch. `ccConsoleCanWatch`: Whether a sender card should offer a "open console" affordance at all. `ccConsoleBuildPageHref`: The standalone console page's URL for one seat — the legacy twin of the multiplexer's `buildConsolePageHref`. `ccConsoleParseSenderId`: Split a sender id into its project and its hex id prefix, the way the multiplexer does. `ccConsolePaintSenderButtons`: Paint, move or remove the console button on every sender card in `container`. `ccConsolePaintSenderCard`: Paint one card's console button. See ccConsolePaintSenderButtons for the contract. `ccConsoleRenderPlanFor`: Decide how one block renders: which path, and whether it starts folded. `ccConsoleShouldRender`: Whether a block should be rendered at all. `ccConsoleIsFrame`: Whether a value is a plain frame object. `ccConsoleBeginWatch`: The envelopes to send when the console moves to a seat. `ccConsoleEndWatch`: Close the console: unwatch whatever is watched and clear everything. `ccConsoleApplyChunk`: Apply one `cc_transcript_append` frame. `ccConsoleApplyState`: Apply one `cc_transcript_state` frame. `NotificationsUI`: Models the notifications page: auth, WebSocket channels, TTS, and job cards. The research card's podcast type, Spanish and one-shot choices are read here too.
