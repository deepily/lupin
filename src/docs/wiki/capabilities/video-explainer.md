# Video explainer: starting one by voice

`cosa.rest.v2.explainer_phrases`, `cosa.rest.v2.explainer_front_door`, `cosa.agents.video_explainer`.

A spoken request such as "make me a video process explainer about the cascaded review" starts a job that drafts
the video with you. A rule in code reads the sentence, ahead of the voice router. No model is trained for it.

## What a request does
- A request naming a "video process explainer" or a "process explainer video" starts the job. A missing topic is asked on a card.
- An answer to that card that reads as a refusal, such as "cancel that" or "no thanks", starts nothing.
- Any other request for an explainer asks which kind: the video, the explainer podcast, or neither.
- A question, a negation, or a sentence about an existing explainer goes to the voice router as before.
- Silence on either card starts nothing.
- The words of the rule are in `explainer_phrases`. Change them there.

## The job
- Only an admin person may start it, because its session writes files. Others are refused before any card.
- One session runs at a time. A request made meanwhile is refused.
- It runs one bounded Claude Code session that follows the `process-explainer-video` skill and asks its questions on cards.
- The session commits nothing. A later session commits the files.
- When the session names a scene file, the job queues the ordinary preview job, as in [[process-explainer-preview]].
- A cancel is seen before and after the session. A session already running is not stopped.
- `video explainer max turns` and `video explainer timeout seconds` in the INI limit the session.
- The session may read the registered repos, except `.env` files and key folders.
- It may write only under a docs explainer folder and to its result file.
- The one command it may run is the process explainer's own program. It loads no settings files.

## Not yet proven
- No card has been seen from such a session inside the server container.
- The tool limits were tried once with `claude` on the host, not inside the container.
