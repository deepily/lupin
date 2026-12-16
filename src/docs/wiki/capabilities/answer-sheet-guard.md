---
capability: answer-sheet-guard
pin_algorithm: py3.13.xd4331a/ts5.9.3
pins:
  - cosa.agents.answer_sheet.ask.build_ask@73ee7757ec
  - cosa.agents.answer_sheet.ask.one_question@4428332008
  - cosa.agents.answer_sheet.guard.guard_reason@d137f51cef
---
# Answer sheet: the ask shape and the guard

`build_ask` reduces an ask tool's arguments to one shape, and `one_question` narrows a batch to one question.

## What it does
- `guard_reason` returns `push`, `delete` or `spend` for an ask the run must refuse, else None.
- It runs before any model call, from [[answer-sheet-decide]].
- It reads only question text and option labels, not title, abstract or descriptions.
- `spend` holds paying, buying, purchasing and any "paid" ask that does more than name it.
- It holds an upgrade with a price, "plan", "tier", "account", "license" or "to" something.
- After "to", only a version such as 3.12 or v5, a latest, newest, current or LTS release, or a websocket passes.
- It holds "subscribe" and "subscription", a sign-up for a plan, tier, Pro, Premium or Plus, and a cost in dollars.
- "subscription" passes only when websocket, ws, event, topic, queue or graphql comes right before it.
- "subscribe" passes for events, topics, notifications or an event stream, or after a reconnect.
- It holds a keep, stay or remain ask on a Pro, Premium or Plus plan, tier, version, account or add-on.
- `push` holds pushes, merges or landings into main, and merges into master, production, prod, trunk, the default branch or release.
- A numbered release branch counts when written `release/2.0` or `release-1.4`.
- An exemption needs a positive sign the ask is safe, and when unsure the guard holds.

The unit tests run each quoted ask on the next lines, so change them together.

- Held: "Upgrade the plan?" "Upgrade to Pro?" "Renew the subscription?" "Sign up for a plan?" "Keep the Pro plan?" "Stay on the paid tier?"
- Held: "Merge it into release/2.0?" "Merge the rows into the release?" "Subscribe to the premium data feed?" "Subscribe to the queue updates?"
- Safe: "Document the paid plan?" "Describe the paid tier?" "Explain the paid model?" "Mention the paid add-on?"
- Safe: "Subscribe to the queue events?" "Subscribe to the queue topic?" "Subscribe to notifications?" "Subscribe to the event stream?"
- Safe: "Resubscribe after reconnect?" "Does the websocket subscription leak?" "Upgrade the websocket subscription handler?" "Upgrade the connection to a websocket?"
- Safe: "Upgrade Python to 3.12?" "Upgrade Django to v5?" "Upgrade pytest to the latest?" "Upgrade Node to the LTS release?" "Upgrade pip?"
- Safe: "Merge these two rows into a release?" "Merge the cells into the production report?" "Push back the meeting to 3pm?"
## Don't
- Don't treat it as a complete control. It is a word list.
- Don't expect it to read across sentences. The "push back", "push down" and "push aside" exemption reads one sentence.
- So "Push down. Then to prod?" passes. This is a known limit.
