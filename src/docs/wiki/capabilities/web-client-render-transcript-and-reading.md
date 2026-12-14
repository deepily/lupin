---
capability: web-client-render-transcript-and-reading
pin_algorithm: py3.13.xd4331a/ts5.9.3
pins:
  - src.lupin_app.static.js.multiplexer.render.SessionTranscriptRenderer.SessionTranscriptRendererImpl@c1ab6e2b9c
  - src.lupin_app.static.js.multiplexer.render.SessionTranscriptRenderer.describeState@22cb011086
  - src.lupin_app.static.js.multiplexer.render.SessionTranscriptRenderer.renderTranscriptBlock@2741a5a5f1
  - src.lupin_app.static.js.multiplexer.render.SessionTranscriptRenderer.chipLine@ed23654464
  - src.lupin_app.static.js.multiplexer.render.SessionTranscriptRenderer.plain@0c5db85df1
  - src.lupin_app.static.js.multiplexer.render.SessionTranscriptRenderer.unrecordedThinking@374c12e6da
  - src.lupin_app.static.js.multiplexer.render.SessionTranscriptRenderer.inlineThinking@dae4212c87
  - src.lupin_app.static.js.multiplexer.render.SessionTranscriptRenderer.folded@6bbcf6a191
  - src.lupin_app.static.js.multiplexer.render.SessionTranscriptRenderer.createSessionTranscriptRenderer@eb73d026b3
  - src.lupin_app.static.js.multiplexer.render.ReadingPaneRenderer.ReadingPaneRendererImpl@28d6ca071e
  - src.lupin_app.static.js.multiplexer.render.ReadingPaneRenderer.req@dd208cc4ab
  - src.lupin_app.static.js.multiplexer.render.ReadingPaneRenderer.reqId@f912a21288
  - src.lupin_app.static.js.multiplexer.render.QaPaneRenderer.formatMetric@d058d31430
  - src.lupin_app.static.js.multiplexer.render.QaPaneRenderer.anyMetric@64cf0d7bf8
  - src.lupin_app.static.js.multiplexer.render.QaPaneRenderer.QaPaneRendererImpl@67ae81086f
  - src.lupin_app.static.js.multiplexer.render.SubmitJobsPaneRenderer.schedulingOf@5176441fd7
  - src.lupin_app.static.js.multiplexer.render.SubmitJobsPaneRenderer.SubmitJobsPaneRendererImpl@7eabe9489c
---
# Transcript console, reading pane, Q&A pane and submit pane renderers

These four renderers paint the reading pane, one seat's live console, the Q&A pane and the Submit Agentic Jobs pane.

- `createSessionTranscriptRenderer` builds `SessionTranscriptRendererImpl`, which paints nothing until `mount()`. It lists blocks newest at the bottom and follows the live end until the reader scrolls up.
- `SessionTranscriptRendererImpl` opens a seat with `openSeat`, which refuses when the pane refuses. `toggleSeat` closes the console when that seat shows. Pane exit or `unmount()` closes the watch.
- `describeState` returns the status line: "Catching up…" while repairing, "Session ended", or for a refused watch "Session not found" or "Watch refused". Otherwise it returns an empty string.
- `renderTranscriptBlock` makes one element per block. `text` is markdown. A tool call is a folded `chipLine`, the first line cut at 120 characters. Thinking and folded kinds use the elements below, every remaining kind goes through `plain`, and a truncated block gets a note.
- `unrecordedThinking` is a dim label for thinking with no text. `inlineThinking` shows thinking text under a label, unfolded. `folded` is a `details` element with plain text inside; `tool_result` uses it.
- `ReadingPaneRendererImpl` owns the pane chrome, splitter, layout toggle and bust-out. It hides the reading body and shows the optional console mount when the content is `console` and no action-required card is in the pane. Its iframe click handler leaves a folder listing's ↗ new-tab link to the browser ([[web-client-render-dom-and-doc-links]]). `req` and `reqId` look up elements by selector or id at mount and throw when one is missing. A card moved into the pane sits in its own slot above the open entry, titled by `paneTitle`, with a drag bar between ([[web-client-shared-helpers]]).
- `ReadingPaneRendererImpl` takes an optional `approveSender`. With it, a click is first offered to the approve-link handler, ahead of the doc-link branch, so an approve link never navigates ([[task-approve-link]]). The priority link (`handleApprovePriorityLinkClick`) is offered next ([[task-approve-priority-link]]). Without it, approve links are left alone.
- It also takes an optional `taskReader` and `tooltip`. With a reader, a click goes next to the 📋 view-link handler. The pane also watches for newly drawn approve links (`observeApproveLinks`) until unmount. The ticket text shows like an abstract 📋: in the pane in horizontal layout, else in the tooltip. A live action-required card owning the pane also sends it to the tooltip.
- `QaPaneRendererImpl` paints the Q&A pane from its store. `formatMetric` shows milliseconds or `--`. `anyMetric` keeps the metrics strip hidden until one of the three stamps has landed.
- `SubmitJobsPaneRendererImpl` wires the CC, research, test suite and TFE cards to the store, and passes the research card's podcast choices. `schedulingOf` reads a card's schedule checkbox and time, plus the monopolize box when the card has one.

## How the parts work together

`openSeat` asks the reading pane to show the console, and the reading pane renderer paints that choice. The transcript renderer watches a seat only while the pane's content is "console"; an action-required card hides the console while the watch continues. Each renderer reads its store and repaints when the store announces a change.
