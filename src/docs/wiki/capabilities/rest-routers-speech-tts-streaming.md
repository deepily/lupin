---
capability: rest-routers-speech-tts-streaming
pin_algorithm: py3.13.xd4331a/ts5.9.3
pins:
  - cosa.rest.routers.speech.get_tts_audio@2befff43b2
  - cosa.rest.routers.speech.get_tts_audio_elevenlabs@1522c86d4c
  - cosa.rest.routers.speech.validate_tts_request@53e747d98d
  - cosa.rest.routers.speech.require_live_session@1ef0870903
  - cosa.rest.routers.speech.stream_tts_hybrid@8457fec2fa
  - cosa.rest.routers.speech.stream_tts_elevenlabs@14e7d8deb6
  - cosa.rest.routers.speech.websocket_pcm_tts_endpoint@f85afa39b6
---
# Speech routes: text-to-speech streaming

Text goes in by POST, and audio comes back over the caller's already-open audio WebSocket, not in the HTTP reply. The upload helpers are on [[rest-routers-speech-upload-helpers]].

## What it does
- `get_tts_audio` (`POST /api/get-speech`) takes `session_id` and `text`. It strips links for speech ([[utils-speech-text]]), starts OpenAI streaming in the background and replies at once with `status: success`. A user token is required. On the testing server it answers 403 and starts no paid OpenAI speech.
- `get_tts_audio_elevenlabs` (`POST /api/get-speech-elevenlabs`) does the same through ElevenLabs, with the same link stripping. It also takes optional `voice_id`, `model_id`, `stability`, `similarity_boost`, `speed`, `style`, `use_speaker_boost` and `quality_profile`, and replies with the provider and voice.
- `validate_tts_request` and `require_live_session` are the request check and the session check both POST doors share. The first checks the fields, the lengths and the empty text, then reduces links. The ElevenLabs door's voice-setting check runs between the length check and the trim. The second answers 404 unless the session is connected and belongs to the caller. An open socket that has not signed in yet gets three seconds to do so first.
- `stream_tts_hybrid` forwards each 8192-byte OpenAI MP3 chunk to the WebSocket as it arrives, then sends a completion frame with timing and chunk count. Failures go to the client as error frames.
- `stream_tts_elevenlabs` streams text to ElevenLabs and forwards decoded audio chunks the same way.
- `websocket_pcm_tts_endpoint` (`/api/ws/pcm-tts`) is a WebSocket demo door with no credential check. The browser connects with optional `model_id` and `voice_id` query values. It takes no client text: the server speaks one fixed test sentence and relays the raw 24000 Hz PCM from ElevenLabs.
- Every JSON frame of the two POST streams carries `utterance_id` when the request had one. PCM frames carry none.

## Don't
- Don't send `text` over 10,000 characters or a `session_id` over 255. Both answer 400.
- Don't call either POST door before the WebSocket for that `session_id` is open. It answers 404 at once, as it does for another user's session.
- Don't send ElevenLabs `stability` or `similarity_boost` outside 0.0 to 1.0, or `speed` outside 0.1 to 3.0. Each answers 400.

## Invariants
- `active_tasks` holds the latest task per `session_id`. A second POST overwrites the entry and does not cancel the first stream.
