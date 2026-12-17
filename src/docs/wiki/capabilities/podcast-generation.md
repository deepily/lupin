---
capability: podcast-generation
pin_algorithm: py3.13.xd4331a/ts5.9.3
pins:
  - cosa.agents.podcast_generator.job.PodcastGeneratorJob@873eeb759b
  - cosa.agents.podcast_generator.orchestrator.PodcastOrchestratorAgent@9434ebcddd
  - cosa.agents.podcast_generator.orchestrator.PodcastOrchestratorAgent.do_all_async@be2a724273
  - cosa.agents.podcast_generator.orchestrator.PodcastOrchestratorAgent.from_saved_script@c8ab07d7ed
  - cosa.agents.podcast_generator.orchestrator.PodcastOrchestratorAgent.pause@f6228a01d2
  - cosa.agents.podcast_generator.orchestrator.PodcastGenerationError@0a67abdebe
  - cosa.agents.podcast_generator.orchestrator.auto_approval_notice@4fc01a1320
  - cosa.agents.podcast_generator.state.PodcastScript@a6b53cc5cb
  - cosa.agents.podcast_generator.tts_client.PodcastTTSClient@d3c1df749e
  - cosa.agents.podcast_generator.audio_stitcher.PodcastAudioStitcher@7a56300067
  - cosa.agents.podcast_generator.config.PodcastConfig@4f8c3f6e28
  - cosa.agents.podcast_generator.config.read_owner_email@5549eda88a
---
# Podcast generation

`PodcastGeneratorJob` turns a research document into a two-host podcast: a script, then one MP3 per language, written under `io/podcasts/{user}`. The job runs `PodcastOrchestratorAgent`; the Claude calls are `PodcastAPIClient` in [[generator-sdk-clients]]. The job lifecycle is in [[agentic-job-contract]].

## What it does
- Order: load the document, analyze topics, generate the script, review it, translate and review each extra language, make audio per language, stitch. The state is an `OrchestratorState` (`get_state()` reports it). A script over its length's word ceiling gets one revision before review or audio; still over, the job fails and names the saved script ([[podcast-length-tiers]]). A script under the floor is kept with a warning. The job takes `length`, and its card shows the band beside the measured audio. Word count and duration come from counted spoken words, never from the model's estimate. `PodcastConfig.length` replaced the duration and exchange-count settings.
- `PodcastTTSClient` streams each segment from ElevenLabs as 24 kHz PCM; `PodcastAudioStitcher` joins them with silence between speakers into an MP3 (192k by default). The key is `ELEVENLABS_API_KEY`, else the key file `eleven11`. The cost in the completion summary is an estimate at 0.30 per 1,000 characters.
- `target_languages` defaults to `["en"]`; The English script is always generated, reviewed and saved; English audio is made only if "en" is listed. `max_segments` limits TTS to the first N segments. A language whose translation fails is not produced, and the card names it.
- `from_saved_script` with `do_review_only_async` or `do_audio_only_async` resumes from a script file; only the CLI uses them. A saved script records its type; an untyped one needs `script_type` and review-only refuses it.

## Invariants
- The script review gate fails open: no answer within `script_review_timeout_seconds` (600) continues as "Approve script". The completion notice says the script was approved automatically (`auto_approval_notice`). Each translated script has its own gate, with "Skip language". With review `one_shot` there is no gate ([[podcast-script-types]]). A job with `interactive` `False` runs as `one_shot` whatever review was requested (`effective_review_request`, [[agentic-job-contract]]).
- "Revise script" followed by silence raises `PodcastGenerationError` and the job fails; it is not turned into an approval. The feedback wait is 300 seconds.
- If the first script reply cannot be parsed, the job sends a low-priority note and asks for the script once more. A second parse failure fails the job, and the error gives the path of the saved raw reply. Script revision is not retried. A script with zero segments raises `PodcastGenerationError` before the gate; it is never offered for approval.
- If some segments fail, the job asks whether to continue with partial audio and takes "yes" when nobody can answer. A language with no successful segment is skipped; if no language has audio, the job fails with a `RuntimeError` that names `ELEVENLABS_API_KEY`.
- `PodcastConfig` has no model default in code: a missing `podcast script model` key raises `MissingConfigKeyError`. The shipped INI (`[Lupin: Baseline]`) sets it to `claude-opus-5`. Turns are at most 5 by code default, and `podcast script max turns` is 5 there too.
- With `publish_to_google_drive` on (off by default), the job copies the files to the user's Google Drive, and a Drive failure never fails the job. The job passes its `user_email` to the hook, and `podcast drive upload users` decides whether that user is uploaded ([[podcast-drive-publishing]]). `PodcastConfig` carries `drive_upload_users` (default `owner`) and `drive_owner_email` (default empty, meaning nobody). `read_owner_email( config_mgr )` is the one reader of `podcast drive owner email`. It returns the stripped value, or an empty string.

## How to extend
- A new phase gets an `OrchestratorState` value and a step in `do_all_async` followed by `_check_stop()`.

## Don't
- Don't call `pause()` and expect a pause: it sets `_pause_requested`, which nothing reads, and no code assigns `PAUSED`. Use `stop()` or the job's `request_cancel()`.
