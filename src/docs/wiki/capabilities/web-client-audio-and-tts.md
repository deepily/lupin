---
capability: web-client-audio-and-tts
pin_algorithm: py3.13.xd4331a/ts5.9.3
pins:
  - src.lupin_app.static.js.multiplexer.audio.AudioRecorder.AudioRecorder@5b4685811f
  - src.lupin_app.static.js.multiplexer.audio.recordingManager.RecordingManager@9943e780a7
  - src.lupin_app.static.js.multiplexer.audio.pcm-decoder.pcm16ToAudioBuffer@a1fc299226
  - src.lupin_app.static.js.multiplexer.stores.AudioStore.createAudioStore@1a56a14b2a
  - src.lupin_app.static.js.multiplexer.stores.TtsQueueStore.createTtsQueueStore@b45f90b61e
  - src.lupin_app.static.js.multiplexer.wireTtsPlayback.wireTtsPlayback@bd140ff89e
  - src.lupin_app.static.js.multiplexer.wireTtsIntent.wireNotificationTtsIntent@f0f9c3ea86
  - src.lupin_app.static.js.shared.tts-preview.computeTtsPreview@b3e06276c1
  - src.lupin_app.static.js.multiplexer.render.TtsPreviewSliderRenderer.createTtsPreviewSliderRenderer@0bcd474087
---
# Browser audio and TTS

The browser records speech for transcription and plays server-made speech through a queue. The code is in `src/lupin_app/static/js/multiplexer/`.

## Recording
- `recordingManager` keeps one recording at a time, starts a new `AudioRecorder` for each, and cancels it on Esc.
- The recorder takes the first supported of mp3, webm and ogg, and stops after 30 seconds. No caller changes either value.
- It sends the whole recording as one base64 text body to `/api/upload-and-transcribe-mp3` and reads `transcription` from the reply.
- The manager has hooks to pause speech while recording, but nothing sets them, so speech keeps playing.

## Speaking
- A notification is queued for speech only at `high` or `urgent` priority. Job answers and Direct TTS text also queue, but job answers are dropped at a 0% slider.
- `wireNotificationTtsIntent` applies the preview slider first, and `TtsQueueStore` then plays one item at a time, in arrival order. At 0% an urgent notification is still queued when the INI floor fraction is above zero.
- `wireTtsPlayback` posts the active item's text once, to `/api/get-speech-elevenlabs` in `instant` mode or `/api/get-speech` in `reliable` mode. `instant` is the default. Each request carries a new `utterance_id`, and the server echoes it on that stream's status, complete and error messages. `AudioStore` ignores a complete or error message that names another utterance. The server does not cancel a stream the client has moved on from, so such late messages do arrive. The legacy page (`notifications.js`) does the same in `handleAudioMessage`. A message with no id is handled as before. Audio chunks carry no id.
- Audio comes back as binary frames on the audio WebSocket. `AudioStore` decodes 16-bit mono PCM at 24 kHz and schedules each chunk right after the last.
- An item ends when the stream-complete message has arrived and no chunk is still playing. A watchdog forces the end if no audio arrives within 30 seconds of the request. Once chunks are scheduled it allows the remaining audio plus 10 seconds, and a manual pause stops it.
- Live speech is not cached. The queue keeps its waiting items across a page reload.

## Preview slider
- The slider has nine stops from 0% to 100%. At 0% nothing is queued except text sent from the Direct TTS pane. Urgent notifications are the exception: they are cut at `tts urgent floor fraction` (0.1).
- With `tts preview enabled` true, as shipped, text of 100 characters or more is cut after the chosen fraction. The cut falls at the next sentence end, dash or line break. The rule is `shared/tts-preview.js`, which the legacy page reads through `window.LUPIN_TTS_PREVIEW`, so both clients cut the same way.
- The legacy page's saved slider value, when valid, outranks this page's saved value, which outranks the server default of 25%.

## Not wired
- The Direct TTS pane reads `TtsAudioCache`, and this client never writes it. The legacy page shares the IndexedDB and does write it, so text it cached plays without the queue.
- `SequentialAudioManager` and `JobCompletionCache` are never created.
