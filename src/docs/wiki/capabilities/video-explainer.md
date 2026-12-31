# Video explainer: starting one by voice

`cosa.rest.v2.explainer_phrases`, `cosa.rest.v2.explainer_front_door`, `cosa.agents.video_explainer`.

A spoken request such as "make me a video process explainer about the cascaded review" starts a job that drafts
the video with you. The phrases are matched by a table in code, ahead of the voice router. No model is trained for them.

## What a request does
- A request naming a "video process explainer" or a "process explainer video" starts the job. A missing topic is asked on a card.
- "Explainer", "video explainer", "explainer video" or "process explainer" alone asks which kind: the video, the explainer podcast, or neither.
- Silence on either card starts nothing.
- The tables are in `explainer_phrases`. Change a phrase there.

## The job
- Only an admin person's request builds it, because its session writes files in the repos.
- It runs one bounded Claude Code session that follows the `process-explainer-video` skill and asks its questions on cards.
- The session commits nothing. A later session commits the files.
- When the session names a scene file, the job queues the ordinary preview job, as in [[process-explainer-preview]].
- A cancel is seen before and after the session. A session already running is not stopped.
- `video explainer max turns` and `video explainer timeout seconds` in the INI limit the session.

## Not yet proven
- No card has been seen from such a session inside the server container.
