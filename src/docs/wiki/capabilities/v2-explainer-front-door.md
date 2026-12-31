---
capability: v2-explainer-front-door
pin_algorithm: py3.13.xd4331a/ts5.9.3
pins: [
  cosa.rest.v2.explainer_phrases.classify@918069bfd3, cosa.rest.v2.explainer_phrases.resolve@953ad47291, cosa.rest.v2.explainer_phrases.Outcome@75552a4a31,
  cosa.rest.v2.explainer_front_door.ExplainerCards@49d6186e63, cosa.rest.v2.explainer_front_door.ExplainerCards.choose@ee4a76fba4, cosa.rest.v2.explainer_front_door.ExplainerCards.ask_topic@42d8b5a4f7,
]
---
# Explainer front door

A spoken request for an explainer is matched by phrase, ahead of the router, because no model is trained for it. `AskFlow.ask` in [[v2-ask-flow]] calls it.

## The rule
- `classify` asks nothing. It returns `start`, `ask_kind` or `pass_through` as an `Outcome` with a topic when one was given.
- `start` needs a request saying "video process explainer" or "process explainer video". Any other request for an explainer is `ask_kind`.
- Only openers and ways of asking may precede the verb. Only courtesy or a topic may follow the noun; anything else passes through, a podcast included.
- `resolve` asks what is missing. It returns `start`, `explainer_podcast`, `pass_through` or `nothing`.
- Silence, "Neither", an unknown option and a declining answer all give `nothing`.

## The cards
- `ExplainerCards.choose` asks which kind and `ask_topic` asks what about. Each waits 60 seconds.
- A timeout, a non-response or a failed card returns `None`, so nothing starts.

## What the flow does with it
- Only an admin person gets a card, and none while a video explainer session runs. Either case is rejected and spoken.
- With nobody to ask, an open question comes back as `needs_input`.
- `start` submits the video explainer job ([[video-explainer-job]]). `explainer_podcast` goes to the podcast generator with `script_type="explainer"`.
