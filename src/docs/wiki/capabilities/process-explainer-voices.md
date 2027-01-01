---
capability: process-explainer-voices
pin_algorithm: py3.13.xd4331a/ts5.9.3
pins:
  - cosa.agents.podcast_generator.tts_client.PodcastTTSClient.describe_request@5a2be47aad
  - cosa.agents.process_explainer.voices.PacingVoice@725ec4de85
  - cosa.agents.process_explainer.voices.narrator_of@bd24dc0ecf
  - cosa.agents.process_explainer.voices.rate_key@882599fa58
  - cosa.agents.process_explainer.voices.words_per_minute_of@2ae54d61ea
  - cosa.agents.process_explainer.voices.SavedVoice@370c453275
  - lupin_mcp.demo_video.retention.sweep_clips@06c3673181
---
# Process explainer voices
The two voices of a process explainer video ([[process-explainer]]). `PacingVoice` is for the preview and buys nothing. `SavedVoice` buys each sentence once. Either one goes to `make_video` ([[process-explainer-video]]), which hands it to `compose.voice_sentences` and then to `compose` ([[demo-video]]).

## What it does
- `SavedVoice( client, folder=None )` wraps a `PodcastTTSClient` that the caller makes, so nothing here buys speech by default. `await generate_segment_audio( segment, index, language="en" )` returns the saved clip, or buys the sentence and saves it.
- A clip is found by the hash of what `client.describe_request( segment, language )` returns, which is the whole address and every message. So a changed word, voice or client setting buys again. Another speaker name with the same voice, or another place in the script, does not.
- A result from a saved clip has the sentence's present number and a `character_count` of 0, because nothing was sent. So the sum of the counts is what a run bought.
- One `SavedVoice` keeps every sound in memory and looks there first. So the second pass of a video gets the sounds of the first, even if another run replaced or swept the files. A result without sound is not kept, so a retry buys it.
- Clips are raw sound in `io/process-explainer/clips`, `CLIPS_DIR` of the package, and every video shares them. A failed or empty speech saves nothing, and an empty clip file counts as missing.
- The service can close normally without saying the speech is complete. The result then has `success` True and `final_seen` False, and `SavedVoice` does not save it on disk. Its set `unconfirmed` holds the index of each such sentence, from 0. They may be cut off. Narrating again, with a new `SavedVoice`, buys only those.
- `PacingVoice( config_mgr=None )` returns silence as long as `explore.spoken_seconds` says at the rate of the sentence's speaker. A line with no word in it fails, so a preview finds it before any speech is bought. Its `unconfirmed` is always empty.
- `narrator_of( scenes, config_mgr=None )` returns the scene file's `speaker`. A file without one gets the INI key `process explainer default speaker`, shipped as Mr. Radio. A key that names no podcast voice raises `ValueError` before any speech is bought. Ordinary demo videos do not read the key and keep Maria.
- `speakers_of( scenes )` gives each line's voice: the line's own `speaker`, else `narrator_of`. `silences_of( scenes, speakers )` ends each scene in its `pause`, or the INI `process explainer default pause seconds`. Where the voice changes it adds `process explainer speaker change pause seconds`; where both apply, the longer. `times_for`, `compose` and `preview_seconds` all count it. A video with two voices starts each caption with the speaker's name. A changed speaker buys a new clip for that sentence only.
- `words_per_minute_of( speaker, config_mgr=None )` reads the rate of the speaker's voice, from the key `rate_key` names. Maria's key is `process explainer words per minute female voice`, shipped as 182.9. Mr. Radio's is `process explainer words per minute male voice`, shipped as 203.9. The preview, the stills and the word budget use these rates.
- `retention.sweep_clips` deletes a `.pcm` or `.part` file no video has used for 90 days. It runs in the demo video sweep ([[demo-video-folder]]). Reading a clip sets its modification time, which is the age the sweep reads.

## Don't
- Don't build the client for the two passes of one video from different settings. The second pass would buy everything again. `PodcastTTSClient()` with no `config_mgr` uses settings written in the code, and with one it uses the `podcast voice` keys.
- Don't change what the client sends without need: every saved clip is bought again after it.
- Don't expect an `OSError` to be a `ComposeError`. A clips folder that cannot be written stops the run with the first, before anything is bought.
- Don't make a second `SavedVoice` for the second pass of one video. Both passes must use the same object, or the picture can be timed to another sound than the one that plays.
