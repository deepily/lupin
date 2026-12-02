/* c8 ignore next */ // tsx phantom-branch artifact on file-header line.
// Multiplexer — the TTS preview limiter (P0, Rick's broadcast a090b845, 2026-09-10).
//
// WHAT BROKE: Rick has the TTS slider at 0% on the legacy page and the multiplexer
// spoke 100% of every notification. The multiplexer HAD a slider
// (TtsPreviewSliderRenderer) that persisted the fraction, but nothing on the speech
// path read it — wireTtsIntent enqueued `ttsText` whole. It went unnoticed until
// 7221b484 made the tab receive notifications at all (before that, a shared WebSocket
// session id left it deaf, so it spoke nothing).
//
// The rule and the boundary cut live once, in shared/tts-preview.js, which the legacy page
// also reads through window.LUPIN_TTS_PREVIEW (row 49c239e2). This file keeps the types and
// re-exports the two functions (src/rnd/v0.1.7/2026.05.22-tts-limiter-boundary-scan.md):
//   - fraction === 0                          → "skip": nothing is spoken
//   - disabled, fraction >= 1, or shorter
//     than minChars                           → "full": the whole text
//   - otherwise                               → "preview": cut forward from the
//                                               fraction mark at the next boundary;
//                                               "full" if that reaches the end
// Pure: no DOM, no storage, no bus.

/* c8 ignore next */ // tsx phantom-branch artifact: this file's only emitted statement, so the header artifact lands here.
export { computeTtsPreview, truncateAtBoundary } from "../../shared/tts-preview.js";

/**
 * What the limiter decided.
 *
 * Speak the `full` text, speak a `preview` cut, or `skip` and speak nothing.
 */
export type TtsPreviewStage = "full" | "preview" | "skip";

/**
 * The limiter's inputs.
 *
 * `fraction` is the slider position from 0 to 1. `enabled` and `minChars` come from the server's INI settings.
 */
export interface TtsPreviewSettings {
  fraction : number;    // slider fraction in [0, 1]
  enabled  : boolean;   // INI `tts preview enabled` (legacy: false until config loads)
  minChars : number;    // INI `tts preview min chars` (legacy default 100)
  // INI `tts urgent floor fraction`: the fraction an urgent notification is spoken at when the slider is
  // at 0. Optional: absent, or 0, means urgent is silent at 0 like every other priority.
  urgentFloorFraction ?: number;
}

/** The limiter's answer: the stage, and the text to speak, which is empty for `skip`. */
export interface TtsPreview {
  stage : TtsPreviewStage;
  text  : string;       // what to speak; "" for "skip"
}
