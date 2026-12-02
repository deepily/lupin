// Row cca07fd3 — an urgent notification speaks at a low floor when the slider is at 0.
//
// Rick's ruling: "Yes, at a low floor". The legacy page's two gates both had to open:
// `_computeTTSPreview` (stage "skip" at 0) and `playTTS` (its own 0% gate, which a queued
// item passes through without `userInitiated`). Entered at addToTTSQueue's gate and at
// playTTS, the two places that decide.
//
// Run: npx tsx --test src/tests/unit/notifications_js/urgent_speaks_at_a_floor_when_the_slider_is_at_zero.test.ts

import { test, before, beforeEach } from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";
import { dirname, resolve } from "node:path";
import vm from "node:vm";

import { GlobalRegistrator } from "@happy-dom/global-registrator";

const HERE             = dirname( fileURLToPath( import.meta.url ) );
const NOTIFICATIONS_JS = resolve( HERE, "../../../lupin_app/static/js/notifications.js" );

before( async () => {
  if ( typeof globalThis.document === "undefined" ) GlobalRegistrator.register();
  // Imported after the window exists, so the limiter publishes itself as it does on the page.
  await import( "../../../lupin_app/static/js/shared/tts-preview.js" );
  const fullSource = readFileSync( NOTIFICATIONS_JS, "utf8" );
  const initIdx    = fullSource.indexOf( "// Initialize when DOM is ready" );
  assert.ok( initIdx > 0, "bottom-of-file init marker must be found" );
  vm.runInThisContext(
    fullSource.slice( 0, initIdx ) + "\n;globalThis.NotificationsUI = NotificationsUI;",
    { filename: NOTIFICATIONS_JS }
  );
} );

const TEXT = "First sentence ends here. Second sentence follows on after it. Third sentence goes on further still. "
           + "Fourth sentence closes it out now.";

interface Item { id: string; type: string; notification: { priority: string }; ttsText: string; addedAt: number;
                 stage?: string; previewText?: string; urgentFloor?: boolean }

type TtsUI = Record<string, unknown> & {
  ttsPreviewFraction     : number;
  ttsUrgentFloorFraction : number;
  addToTTSQueue          : ( item: Item ) => void;
  activateNextTTS        : () => void;
  playTTS                : ( text: string, mode: string, voiceId?: string | null, userInitiated?: boolean, urgentFloor?: boolean ) => Promise<void>;
  ttsQueue               : Item[];
};

let spoken: string[] = [];

function newUI( fraction: number, floor: number ): TtsUI {
  const Ctor = ( globalThis as Record<string, unknown> ).NotificationsUI as { prototype: object };
  const ui = Object.create( Ctor.prototype ) as TtsUI;
  ui.log   = (): void => {};
  ui.error = (): void => {};
  ui.ttsPreviewFraction     = fraction;
  ui.ttsUrgentFloorFraction = floor;
  ui.ttsPreviewEnabled      = true;
  ui.ttsPreviewMinChars     = 50;
  ui.ttsQueue               = [];
  ui.audioCacheInitialized  = false;
  ui.TTS_MODE_INSTANT       = "instant";
  ui.playInstantTTS  = async ( text: string ): Promise<void> => { spoken.push( text ); };
  ui.playReliableTTS = async ( text: string ): Promise<void> => { spoken.push( text ); };
  // addToTTSQueue's own tail: record the item, do not start playback here.
  ui.activateNextTTS = (): void => {};
  ui.isTTSActive     = false;
  return ui;
}

function item( priority: string ): Item {
  return { id: priority, type: "fire-and-forget", notification: { priority }, ttsText: TEXT, addedAt: 0 };
}

/** Queue an item, then speak it as activateNextTTS does. */
async function queueAndSpeak( ui: TtsUI, priority: string ): Promise<Item> {
  ui.addToTTSQueue( item( priority ) );
  const queued = ui.ttsQueue[ 0 ]!;
  if ( queued.stage !== "skip" ) {
    const text = queued.stage === "preview" ? ( queued.previewText || queued.ttsText ) : queued.ttsText;
    await ui.playTTS( text, "instant", null, false, queued.urgentFloor === true );
  }
  return queued;
}

beforeEach( () => { spoken = []; } );

test( "at slider 0, an urgent notification is cut at the floor and spoken", async () => {
  const queued = await queueAndSpeak( newUI( 0, 0.1 ), "urgent" );
  assert.equal( queued.stage, "preview" );
  assert.deepEqual( spoken, [ "First sentence ends here." ] );
} );

test( "at slider 0, high, medium and low stay silent", async () => {
  for ( const priority of [ "high", "medium", "low" ] ) {
    const queued = await queueAndSpeak( newUI( 0, 0.1 ), priority );
    assert.equal( queued.stage, "skip", priority );
  }
  assert.deepEqual( spoken, [] );
} );

test( "at slider 0, urgent stays silent when the floor is 0", async () => {
  const queued = await queueAndSpeak( newUI( 0, 0 ), "urgent" );
  assert.equal( queued.stage, "skip" );
  assert.deepEqual( spoken, [] );
} );

test( "playTTS at slider 0 still refuses an automatic utterance that is not an urgent floor one", async () => {
  await newUI( 0, 0.1 ).playTTS( "hello", "instant" );
  assert.deepEqual( spoken, [] );
} );

test( "above 0 the floor changes nothing for any priority", async () => {
  for ( const priority of [ "urgent", "high", "medium", "low" ] ) {
    spoken = [];
    const queued = await queueAndSpeak( newUI( 1, 0.1 ), priority );
    assert.equal( queued.stage, "full", priority );
    assert.equal( queued.urgentFloor, undefined, priority );
    assert.deepEqual( spoken, [ TEXT ], priority );
  }
} );
