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
- `spend` covers paying and buying, paid plans, upgrades, subscriptions and sign-ups. A keep or stay ask on a paid plan counts too.
- `push` covers pushes and merges into main or a branch that ships, numbered release branches included.
- An exemption needs a positive sign the ask is safe, and when unsure the guard holds.
- Safe: subscribing to events, topics or notifications, and upgrading to a version number or the latest release.
- [[answer-sheet-decide]] also runs it over each sheet or recommended answer.
- A held answer becomes the conservative reply.

## Don't
- Don't treat it as a complete control. It is a word list.
- Don't expect it to read across sentences. The "push back", "push down" and "push aside" exemption reads one sentence.
- So "Push down. Then to prod?" passes. This is a known limit.
