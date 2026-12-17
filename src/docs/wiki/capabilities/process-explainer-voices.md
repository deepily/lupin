---
capability: process-explainer-voices
pin_algorithm: py3.13.xd4331a/ts5.9.3
pins:
  - cosa.agents.podcast_generator.tts_client.PodcastTTSClient.describe_request@5a2be47aad
  - cosa.agents.process_explainer.voices.PacingVoice@4bf5ffd82d
  - cosa.agents.process_explainer.voices.SavedVoice@a5347ca1ba
  - lupin_mcp.demo_video.retention.sweep_clips@e6b3a97a06
---
# Process explainer voices
The two voices of a process explainer video ([[process-explainer]]). `PacingVoice` is for the preview and buys nothing. `SavedVoice` buys each sentence once. Either one goes to `compose.voice_sentences` or to `compose` as its `tts_client` ([[demo-video]]).

## What it does
- `SavedVoice( client, folder=None )` wraps a `PodcastTTSClient` that the caller makes, so nothing here buys speech by default. `await generate_segment_audio( segment, index, language="en" )` returns the saved clip, or buys the sentence and saves it.
- A clip is found by the hash of what `client.describe_request( segment, language )` returns. That is the cleaned text, model, sound format, voice id, language, stability, similarity and style. Any change to one of them buys again. Another speaker name with the same voice, or another place in the script, does not.
- A result from a saved clip has the sentence's present number and a `character_count` of 0, because nothing was sent. So the sum of the counts is what a run bought.
- Clips are raw sound in `io/process-explainer/clips`, `CLIPS_DIR` of the package, and every video shares them. A failed or empty speech saves nothing.
- `PacingVoice( config_mgr=None )` returns silence as long as `explore.spoken_seconds` says at `words_per_minute`. It reads that from the INI key `process explainer words per minute`. A line with no word in it fails, so a preview finds it before any speech is bought.
- `retention.sweep_clips` deletes a clip no video has used for 90 days. It runs in the demo video sweep ([[demo-video-folder]]). Reading a clip sets its modification time, which is the age the sweep reads.

## Don't
- Don't build the client for the two passes of one video from different settings. The second pass would buy everything again. `PodcastTTSClient()` with no `config_mgr` uses settings written in the code, and with one it uses the `podcast voice` keys.
- Don't change the client's fixed settings (speaker boost, chunk schedule, pause parsing) and expect new speech. They are not in `describe_request`, so clear the clips folder too.
- Don't expect an `OSError` to be a `ComposeError`: a clip that was bought and could not be saved stops the run with the first.
