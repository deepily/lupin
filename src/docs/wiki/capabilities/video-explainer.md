# Video explainer: starting one by voice

`cosa.rest.v2.explainer_phrases`, `cosa.rest.v2.explainer_front_door`, `cosa.agents.video_explainer`.

A spoken request such as "make me a video process explainer about the cascaded review" starts a job that drafts
the video with you. A rule in code reads the sentence, ahead of the voice router. No model is trained for it.

## What a request does
- A request naming a "video process explainer" or a "process explainer video" starts the job. A missing topic is asked on a card.
- An answer to that card that reads as a refusal, such as "cancel that" or "no thanks", starts nothing.
- Any other request for an explainer asks which kind: the video, the explainer podcast, or neither.
- A request is read only when nothing but ways of asking stands before the verb. Another command that names an explainer goes to the router.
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
- The session may read the repos' docs folders and top-level Markdown, the project's skills and the stills.
- It never reads `.env` files or key folders. It starts in its own run folder.
- The job sets `PYTHONPATH` and `LUPIN_EXTERNAL_PROJECTS`, which the server process does not have.
- It may write only under a docs explainer folder and to its result file.
- The one command it may run is the process explainer's own program. It loads no settings files.

## Not yet proven
- No card has been seen from such a session inside the server container.
- The tool limits were tried with `claude` on the host, not inside the container.
- The program's `check` passed inside the dev container on the cascaded review explainer, with those variables.
