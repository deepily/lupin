// The one TTS preview limiter behind both clients (row 49c239e2).
//
// The rule's stages and the boundary cut are tested through the multiplexer's re-export in
// multiplexer/tts_preview.test.ts and through the legacy page in notifications_js. This file
// covers what only the shared module does: the window publish and the two guards the legacy
// copy carried.
//
// Run: npx tsx --test src/tests/unit/shared/tts_preview_shared.test.ts

import { test } from "node:test";
import assert from "node:assert/strict";

import { computeTtsPreview, publishOnWindow, truncateAtBoundary } from "../../../lupin_app/static/js/shared/tts-preview.js";
import * as mux from "../../../lupin_app/static/js/multiplexer/shared/ttsPreview";

const LONG = "First sentence ends here. Second sentence follows on after it. Third sentence goes on further still.";

test( "publishOnWindow puts the limiter where the classic script reads it", () => {
  const win: Record<string, unknown> = {};
  publishOnWindow( win );
  assert.deepEqual( win.LUPIN_TTS_PREVIEW, { computeTtsPreview, truncateAtBoundary } );
} );

test( "the multiplexer re-exports the shared functions, not a copy", () => {
  assert.equal( mux.computeTtsPreview, computeTtsPreview );
  assert.equal( mux.truncateAtBoundary, truncateAtBoundary );
} );

test( "a text that is not a string cuts to empty", () => {
  assert.equal( truncateAtBoundary( undefined as never, 0.5 ), "" );
  assert.equal( truncateAtBoundary( 42 as never, 0.5 ), "" );
} );

test( "an urgent item at 0 with no floor setting is skipped", () => {
  assert.deepEqual( computeTtsPreview( LONG, { fraction : 0, enabled : true, minChars : 10 }, "urgent" ), { stage : "skip", text : "" } );
} );

test( "an urgent item at 0 with a floor is cut at the floor", () => {
  const got = computeTtsPreview( LONG, { fraction : 0, enabled : true, minChars : 10, urgentFloorFraction : 0.1 }, "urgent" );
  assert.deepEqual( got, { stage : "preview", text : "First sentence ends here." } );
} );
