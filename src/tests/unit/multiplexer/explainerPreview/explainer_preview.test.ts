// The process explainer's preview viewer, at /app/explainers/preview.
//
// Every case drives the real module over a real DOM (happy-dom). The server is a scripted ApiClient, and the window's
// timer is a stand-in that records what was scheduled, so polling is read rather than waited for. The assertions name
// what Rick sees: which sentence is lit, what is written beside a box, what was sent and when the page looks again.
//
// Run: npx tsx --test src/tests/unit/multiplexer/explainerPreview/explainer_preview.test.ts

import { test, before, beforeEach } from "node:test";
import assert from "node:assert/strict";

import { GlobalRegistrator } from "@happy-dom/global-registrator";
import { ApiError } from "../../../../lupin_app/static/js/multiplexer/api/ApiClient";
import type { ApiClient } from "../../../../lupin_app/static/js/multiplexer/api/ApiClient";
import {
  VIEW_URL, SUBMIT_URL, FRAMES_URL, ACCEPT_URL, NARRATE_URL, RELISTEN_URL, VIEWER_URL, POLL_MS, IDS,
  notesText, narrateWords, FOR_CLAUDE_WORDS, FOR_NOTES_WORDS, TOLD_WORDS, UNTOLD_WORDS, isLive, progressSteps, durationWords, countDoubts, outcome, stageText, verdictText, canAccept, lineAt, videoChoice, playingWords, spanOf, refusalOf, videoLoader, bindExplainerPreview, loadTimeFormatter,
} from "../../../../lupin_app/static/js/multiplexer/explainerPreview/explainerPreview";
import type { LineView, Progress, RunView, PreviewWindowLike } from "../../../../lupin_app/static/js/multiplexer/explainerPreview/explainerPreview";
import { createStorageServiceForTesting, InMemoryStorage } from "../../../../lupin_app/static/js/multiplexer/shared/StorageService";
import type { StorageService } from "../../../../lupin_app/static/js/multiplexer/shared/StorageService";
import { createTypedWords, typedKey } from "../../../../lupin_app/static/js/multiplexer/explainerPreview/typedWords";
import { createSceneTabs } from "../../../../lupin_app/static/js/multiplexer/explainerPreview/sceneTabs";

before( () => { if ( typeof globalThis.document === "undefined" ) GlobalRegistrator.register(); } );

const RUN = "demo-20261217T170000Z-a1b2";
const SHA = "a".repeat( 64 );

test( "the page calls the explainer doors, written out", () => {
  // The other cases compare against the imported constants, so this one pins the literals.
  assert.deepEqual( [ VIEW_URL, SUBMIT_URL, ACCEPT_URL, POLL_MS ], [ "/api/explainers/preview", "/api/explainers/submit", "/api/explainers/accept", 3000 ] );
} );

function line( over: Partial<LineView> = {} ): LineView {
  return { number: 1, text: "The phone asks the server to wait.", on: [], result: "pass", fault: null, reason: "ok", acceptance: null, accepted: false, written_by: null,
           rests_on: "r1", start: 4, end: 6, narrated_start: null, narrated_end: null, ...over };
}

// A scene's settings when its file says none.
const SETTINGS = { pause: null, key_point: "", key_point_page: false };

function runView( over: Partial<RunView> = {} ): RunView {
  return {
    run_id: RUN, answers: null, title: "How a snooze works", stage: "ready", stopped_because: null, busy: false,
    checks: { result: "refused", cause: null, detail: null, quotes: [] }, default_pause: 1, key_point_limit: 60, target_seconds: 20, seconds: 12.4,
    video: "/api/docs/file?path=preview.mp4", notes: null, may_narrate: true, why_not: null, narrator_note: null, narrated: false, narrated_video: null, claim_lost: null, scenes_sha256: SHA,
    scenes: [
      { name: "a-tap", quote: "The phone asks the server to wait.", ...SETTINGS, lines: [
        line(),
        line( { number: 2, text: "The server keeps the reminder.", result: "refused", fault: "adds", reason: "The page says nothing of keeping.", rests_on: "r2", start: 6, end: 8 } ),
      ] },
      { name: "a-restart", quote: "nothing is lost on the way", ...SETTINGS, lines: [ line( { text: "A restart loses nothing.", rests_on: "r3", start: 8, end: 10 } ) ] },
    ],
    ...over,
  };
}

// ---- the helpers ----

test( "stageText says where the run stands in plain words", () => {
  assert.equal( stageText( runView() ), "The preview is ready." );
  assert.equal( stageText( runView( { stage: "checking", busy: true } ) ), "Checking the quotes and the narration." );
  assert.equal( stageText( runView( { stage: "ready", busy: true } ) ), "Another job is working on this run now, so the words cannot change." );
  assert.equal( stageText( runView( { stage: "failed", stopped_because: "the drawing broke" } ) ), "This run failed: the drawing broke." );
  assert.equal( stageText( runView( { stage: "failed" } ) ), "This run failed: no reason was recorded." );
  assert.equal( stageText( runView( { stage: "something new" } ) ), "something new" );
  assert.equal( stageText( runView( { stage: "narrating", busy: true } ) ), "Buying the speech, drawing the narrated video and joining it." );
  const lost = { job_id: "px-1", at: "2026-12-17T22:00:00+00:00", because: "Run x is not held for this redraw any more." };
  assert.equal( stageText( runView( { stage: "interrupted", claim_lost: lost } ) ), "This run lost its hold on the folder and stopped. Run x is not held for this redraw any more." );
  assert.equal( stageText( runView( { stage: "checking", busy: true, claim_lost: lost } ) ), "Checking the quotes and the narration." );
} );

test( "verdictText names the fault, the reason and an acceptance", () => {
  const at = ( iso: string ): string => `[${iso}]`;
  assert.equal( verdictText( line(), at ), "Passed the checks." );
  assert.equal( verdictText( line( { result: null } ), at ), "" );
  assert.equal( verdictText( line( { result: "refused", fault: "adds", reason: "Not in the page." } ), at ),
                "The judge refused this sentence: it says something the explainer does not say. Not in the page." );
  assert.equal( verdictText( line( { result: "refused", fault: "misleads", reason: null } ), at ), "The judge refused this sentence: it invites a misreading the video must avoid." );
  assert.equal( verdictText( line( { result: "refused", fault: null, reason: null } ), at ), "The judge refused this sentence: ." );
  assert.equal( verdictText( line( { result: "refused", fault: "odd", reason: "Why." } ), at ), "The judge refused this sentence: odd. Why." );
  assert.equal( verdictText( line( { result: "could not check", reason: null } ), at ), "The judge could not check this sentence." );
  assert.equal( verdictText( line( { result: "could not check", reason: "Not signed in." } ), at ), "The judge could not check this sentence. Not signed in." );
  const given = { by: "rick@example.com", at: "2026-12-17T22:00:00+00:00", rests_on: "r1", fault: "adds" };
  assert.equal( verdictText( line( { result: "refused", accepted: true, acceptance: given } ), at ), "Accepted by rick@example.com at [2026-12-17T22:00:00+00:00]." );
  assert.match( verdictText( line( { result: "refused", fault: "adds", accepted: false, acceptance: given } ), at ), /^The judge refused/ );
  assert.match( verdictText( line( { result: "refused", fault: "adds", accepted: true, acceptance: null } ), at ), /^The judge refused/ );
} );

test( "Accept is offered only for a refused or unchecked line that no acceptance counts for", () => {
  assert.equal( canAccept( line( { result: "refused" } ) ), true );
  assert.equal( canAccept( line( { result: "could not check" } ) ), true );
  assert.equal( canAccept( line( { result: "refused", accepted: true } ) ), false );
  assert.equal( canAccept( line() ), false );
  assert.equal( canAccept( line( { result: null } ) ), false );
} );

test( "lineAt finds the sentence being shown, and nothing between or outside the sentences", () => {
  const scenes = runView().scenes;
  assert.equal( lineAt( scenes, 4 ), "a-tap/1" );
  assert.equal( lineAt( scenes, 7.9 ), "a-tap/2" );
  assert.equal( lineAt( scenes, 8 ), "a-restart/1" );
  assert.equal( lineAt( scenes, 3 ), null );
  assert.equal( lineAt( scenes, 10 ), null );
  assert.equal( lineAt( [ { name: "s", quote: "q", ...SETTINGS, lines: [ line( { start: null, end: null } ), line( { start: 1, end: null } ) ] } ], 1 ), null );
} );

test( "refusalOf reads the server's refusal, its box refusals, and every other kind of failure", () => {
  const refusal = ( status: number, body: string ): ApiError => new ApiError( status, `${SUBMIT_URL}?id=x`, body );
  const boxes   = [ { scene: "a-tap", box: 2, message: "Too long." } ];
  assert.deepEqual( refusalOf( refusal( 422, JSON.stringify( { detail: { code: "words_refused", message: "Some words.", refusals: boxes } } ) ) ),
                    { status: 422, code: "words_refused", message: "Some words.", refusals: boxes } );
  assert.deepEqual( refusalOf( refusal( 409, JSON.stringify( { detail: { message: "Busy." } } ) ) ), { status: 409, code: null, message: "Busy.", refusals: [] } );
  assert.deepEqual( refusalOf( refusal( 403, JSON.stringify( { detail: "Insufficient permissions" } ) ) ), { status: 403, code: null, message: "Insufficient permissions", refusals: [] } );
  assert.equal( refusalOf( refusal( 500, "Internal Server Error" ) ).message, "The server answered 500." );
  assert.equal( refusalOf( refusal( 422, JSON.stringify( { detail: [ { msg: "x" } ] } ) ) ).message, "The server answered 422." );
  assert.equal( refusalOf( refusal( 500, "null" ) ).message, "The server answered 500." );
  assert.equal( refusalOf( new ApiError( 401, "/x", "unauthorized" ) ).message, "Your sign-in has run out. Sign in again, then reload this page." );
  assert.equal( refusalOf( new Error( "timed out" ) ).message, "The server could not be reached: timed out" );
  assert.equal( refusalOf( "lost" ).message, "The server could not be reached: lost" );
} );

test( "the video loader sends the token and gives a blob address, and refuses a failed answer", async () => {
  const seen: Array<[ string, RequestInit | undefined ]> = [];
  const blob    = new Blob( [ "mp4" ] );
  const fetcher = ( async ( url: string, init?: RequestInit ) => {
    seen.push( [ url, init ] );
    return url.endsWith( "gone" ) ? { ok: false, status: 404 } : { ok: true, status: 200, blob: async () => blob };
  } ) as unknown as typeof fetch;
  const load = videoLoader( async () => ( { accessToken: "t0k" } ), fetcher, { createObjectURL: ( made: Blob ) => ( made === blob ? "blob:1" : "wrong" ) } );
  assert.equal( await load( "/api/docs/file?path=p.mp4" ), "blob:1" );
  assert.deepEqual( seen[ 0 ], [ "/api/docs/file?path=p.mp4", { headers: { Authorization: "Bearer t0k" } } ] );
  await assert.rejects( load( "/gone" ), /The preview video could not be loaded: the server answered 404\./ );
} );

// ---- the page ----

function buildPage(): void {
  document.body.innerHTML = `
    <h1 id="${IDS.title}"></h1><p id="${IDS.stage}"></p>
    <p id="${IDS.message}" hidden></p><p id="${IDS.checks}" hidden></p>
    <div id="${IDS.progress}" hidden></div><p id="${IDS.playing}" hidden></p><video id="${IDS.video}" hidden></video><button id="${IDS.switch}" hidden></button><p id="${IDS.length}"></p>
    <div id="${IDS.leftOver}"></div><div id="${IDS.tabs}" role="tablist"></div><div id="${IDS.opening}"></div><div id="${IDS.scenes}"></div><div id="${IDS.notePlace}"></div>
    <div id="${IDS.doubts}" hidden></div><div id="${IDS.narrate}" hidden></div>
    <p id="${IDS.submitNote}" hidden></p><button id="${IDS.submit}" disabled>Submit</button><button id="${IDS.relisten}" hidden></button><p id="${IDS.notesState}" hidden></p>`;
}
beforeEach( buildPage );

// The browser store the page keeps unsent words in: empty before each case, and kept across a reload within one.
let backend: InMemoryStorage;
let store: StorageService;
beforeEach( () => {
  backend = new InMemoryStorage();
  store   = createStorageServiceForTesting( undefined, backend );
} );

const $      = ( id: string ): HTMLElement => document.getElementById( id ) as HTMLElement;
const all    = ( testid: string ): HTMLElement[] => Array.from( document.querySelectorAll<HTMLElement>( `[data-testid='${testid}']` ) );
const flush  = async (): Promise<void> => { for ( let i = 0; i < 5; i++ ) await new Promise( ( r ) => setTimeout( r, 0 ) ); };
const answer = ( status: number, url: string, detail: unknown ): ApiError => new ApiError( status, url, JSON.stringify( { detail } ) );

interface Call { method: string; path: string; body?: unknown }

function fakeApi( ...replies: Array<unknown> ) {
  const calls: Call[] = [];
  const next = async ( call: Call ): Promise<never> => {
    calls.push( call );
    const reply = replies.shift();
    if ( reply === undefined ) throw new Error( `unscripted ${call.method} ${call.path}` );
    if ( reply instanceof Error ) throw reply;
    return structuredClone( reply ) as never;
  };
  const api = {
    get  : ( path: string ) => next( { method: "GET", path } ),
    post : ( path: string, body: unknown ) => next( { method: "POST", path, body } ),
  } as unknown as ApiClient;
  return { calls, api, replies };
}

function fakeWindow( search = `?id=${RUN}` ) {
  const timers: Array<{ callback: () => void; ms: number }> = [];
  const cleared: unknown[] = [];
  let unload: ( ( event: BeforeUnloadEvent ) => void ) | null = null;
  const win: PreviewWindowLike = {
    location         : { search },
    setTimeout       : ( callback, ms ) => timers.push( { callback, ms } ),
    clearTimeout     : ( handle ) => { cleared.push( handle ); },
    addEventListener : ( _type, listener ) => { unload = listener; },
  };
  const leave = (): { prevented: boolean; returnValue: unknown } => {
    const event = { prevented: false, returnValue: undefined as unknown, preventDefault() { this.prevented = true; } };
    ( unload as ( event: BeforeUnloadEvent ) => void )( event as unknown as BeforeUnloadEvent );
    return event;
  };
  return { win, timers, cleared, leave };
}

function open( api: ApiClient, win: PreviewWindowLike, loadVideo = async ( address: string ) => `blob:${address}` ) {
  const loaded: string[] = [];
  const revoked: string[] = [];
  const page = bindExplainerPreview( {
    win, doc: document, api,
    loadVideo   : async ( address ) => { loaded.push( address ); return loadVideo( address ); },
    revokeVideo : ( address ) => { revoked.push( address ); },
    formatTime  : ( iso ) => `at-${iso}`,
    store,
  } );
  return { page, loaded, revoked };
}

for ( const search of [ "", "?id=" ] ) {
  test( `with no run id (${JSON.stringify( search )}) the page says so and asks the server nothing`, async () => {
    buildPage();
    const net = fakeApi();
    const { win } = fakeWindow( search );
    open( net.api, win );
    $( IDS.video ).dispatchEvent( new Event( "timeupdate" ) );   // nothing to light, and nothing breaks
    await flush();
    assert.equal( net.calls.length, 0 );
    assert.equal( $( IDS.message ).hidden, false );
    assert.match( $( IDS.message ).textContent ?? "", /needs a run id/ );
    assert.equal( ( $( IDS.submit ) as HTMLButtonElement ).disabled, true );
  } );
}

test( "a run with no check yet shows its words with nothing beside them", async () => {
  const net = fakeApi( runView( { checks: null, scenes: [ { name: "s", quote: "q", ...SETTINGS, lines: [ line( { result: null, reason: null } ) ] } ] } ) );
  open( net.api, fakeWindow().win );
  await flush();
  assert.equal( $( IDS.checks ).hidden, true );
  assert.equal( all( "explainer-verdict" )[ 0 ]!.textContent, "" );
  assert.equal( all( "explainer-quote-fault" ).length, 0 );
} );

test( "a ready run shows its words in boxes, the verdicts beside them, the length and the video", async () => {
  const net = fakeApi( runView() );
  const { win, timers } = fakeWindow();
  const { loaded } = open( net.api, win );
  await flush();
  assert.deepEqual( net.calls, [ { method: "GET", path: `${VIEW_URL}?id=${RUN}` } ] );
  assert.equal( $( IDS.title ).textContent, "How a snooze works" );
  assert.equal( $( IDS.stage ).textContent, "The preview is ready." );
  assert.equal( $( IDS.length ).textContent, "The preview runs 12 seconds; the target is 20." );
  assert.equal( $( IDS.checks ).hidden, true );
  assert.deepEqual( all( "explainer-box" ).map( ( box ) => ( box as HTMLTextAreaElement ).value ),
                    [ "The phone asks the server to wait.", "The server keeps the reminder.", "A restart loses nothing." ] );
  assert.deepEqual( all( "explainer-scene-name" ).map( ( h ) => h.textContent ), [ "Scene 1: a-tap", "Scene 2: a-restart" ] );
  const verdicts = all( "explainer-verdict" );
  assert.equal( verdicts[ 1 ]!.textContent, "The judge refused this sentence: it says something the explainer does not say. The page says nothing of keeping." );
  assert.deepEqual( verdicts.map( ( v ) => v.dataset.result ), [ "pass", "refused", "pass" ] );
  assert.equal( all( "explainer-accept" ).length, 1 );
  assert.equal( all( "explainer-accept" )[ 0 ]!.closest( "[data-testid='explainer-line']" )!.getAttribute( "data-key" ), "a-tap/2" );
  assert.equal( all( "explainer-note" ).length, 2 );
  assert.deepEqual( loaded, [ "/api/docs/file?path=preview.mp4" ] );
  assert.equal( ( $( IDS.video ) as HTMLVideoElement ).getAttribute( "src" ), "blob:/api/docs/file?path=preview.mp4" );
  assert.equal( $( IDS.video ).hidden, false );
  assert.equal( ( $( IDS.submit ) as HTMLButtonElement ).disabled, false );
  assert.equal( timers.length, 0, "a run that is not working is not looked at again" );
} );

test( "the sentence being shown is lit, and only that one", async () => {
  const net = fakeApi( runView() );
  open( net.api, fakeWindow().win );
  await flush();
  const video = $( IDS.video ) as HTMLVideoElement;
  video.currentTime = 6.5;
  video.dispatchEvent( new Event( "timeupdate" ) );
  const lit = all( "explainer-line" ).filter( ( row ) => row.classList.contains( "is-shown" ) );
  assert.deepEqual( lit.map( ( row ) => row.dataset.key ), [ "a-tap/2" ] );
  assert.equal( lit[ 0 ]!.getAttribute( "aria-current" ), "true" );
  video.currentTime = 11;
  video.dispatchEvent( new Event( "timeupdate" ) );
  assert.equal( all( "explainer-line" ).filter( ( row ) => row.classList.contains( "is-shown" ) || row.hasAttribute( "aria-current" ) ).length, 0 );
} );

test( "a box's play button plays from its sentence, and a refused play is left to the video's own button", async () => {
  const net = fakeApi( runView( { scenes: [ { name: "s", quote: "q", ...SETTINGS, lines: [ line( { start: 6.25, end: 7 } ), line( { number: 2, start: null, end: null } ) ] } ] } ) );
  open( net.api, fakeWindow().win );
  await flush();
  const video = $( IDS.video ) as HTMLVideoElement;
  let plays   = 0;
  video.play  = () => { plays += 1; return plays === 1 ? Promise.resolve() : Promise.reject( new Error( "not allowed" ) ); };
  const [ first, second ] = all( "explainer-play" ) as HTMLButtonElement[];
  first!.click();
  assert.equal( video.currentTime, 6.25 );
  first!.click();
  await flush();
  assert.equal( plays, 2 );
  assert.equal( second!.disabled, true, "a sentence not drawn yet has nothing to play from" );
} );

test( "a working run is read-only and is looked at again every three seconds, until it stops working", async () => {
  const working = runView( { stage: "checking", busy: true, video: null, seconds: null } );
  const net = fakeApi( working, { ...working, stage: "drawing" }, runView() );
  const { win, timers, cleared } = fakeWindow();
  const { loaded } = open( net.api, win );
  await flush();
  assert.equal( $( IDS.stage ).textContent, "Checking the quotes and the narration." );
  assert.equal( $( IDS.length ).textContent, "No preview has been drawn for these words yet. The target is 20 seconds." );
  assert.equal( $( IDS.video ).hidden, true );
  assert.equal( all( "explainer-box" ).every( ( box ) => ( box as HTMLTextAreaElement ).readOnly ), true );
  assert.equal( ( $( IDS.submit ) as HTMLButtonElement ).disabled, true );
  assert.equal( ( all( "explainer-accept" )[ 0 ] as HTMLButtonElement ).disabled, true );
  assert.deepEqual( timers.map( ( t ) => t.ms ), [ POLL_MS ] );
  timers[ 0 ]!.callback();
  await flush();
  assert.equal( $( IDS.stage ).textContent, "The checks passed. Drawing the preview." );
  assert.equal( timers.length, 2 );
  timers[ 1 ]!.callback();
  await flush();
  assert.equal( timers.length, 2, "a finished run schedules no further look" );
  assert.equal( cleared.length, 3 );
  assert.equal( all( "explainer-box" ).some( ( box ) => ( box as HTMLTextAreaElement ).readOnly ), false );
  assert.deepEqual( loaded, [ "/api/docs/file?path=preview.mp4" ] );
} );

test( "the video is fetched again only when the preview changed, and the old address is let go", async () => {
  const net = fakeApi( runView(), runView(), runView( { seconds: 14 } ), runView( { video: null } ) );
  const { page, loaded, revoked } = open( net.api, fakeWindow().win );
  await flush();
  await page.load();
  assert.deepEqual( loaded.length, 1 );
  await page.load();
  assert.equal( loaded.length, 2 );
  assert.deepEqual( revoked, [ "blob:/api/docs/file?path=preview.mp4" ] );
  await page.load();
  assert.equal( revoked.length, 2 );
  assert.equal( $( IDS.video ).hidden, true );
  assert.equal( ( $( IDS.video ) as HTMLVideoElement ).hasAttribute( "src" ), false );
} );

test( "a video that cannot be fetched is said, and is tried again on the next look", async () => {
  const net = fakeApi( runView(), runView() );
  let fail  = true;
  const { page, loaded } = open( net.api, fakeWindow().win, async ( address ) => {
    if ( fail ) throw new Error( "The preview video could not be loaded: the server answered 404." );
    return `blob:${address}`;
  } );
  await flush();
  assert.equal( $( IDS.message ).textContent, "The preview video could not be loaded: the server answered 404." );
  fail = false;
  await page.load();
  assert.equal( loaded.length, 2 );
} );

test( "a view that cannot be read is said", async () => {
  const net = fakeApi( answer( 404, `${VIEW_URL}?id=${RUN}`, { code: "not_found", message: "There is no process explainer run with that id." } ) );
  open( net.api, fakeWindow().win );
  await flush();
  assert.equal( $( IDS.message ).textContent, "There is no process explainer run with that id." );
  assert.equal( all( "explainer-box" ).length, 0 );
} );

test( "a check that could not run, and a false quote, are shown, and a false quote has no Accept", async () => {
  const quotes = [ { scene: "a-restart", quote: "nothing lost", fault: "is not in the explainer", nearest: "When the server restarts." } ];
  const net = fakeApi( runView( { checks: { result: "could not check", cause: "not signed in", detail: "Sign AGY in.", quotes: [] } } ),
                       runView( { checks: { result: "could not check", cause: "unavailable", detail: null, quotes: [] } } ),
                       runView( { checks: { result: "refused", cause: null, detail: null, quotes },
                                  scenes: runView().scenes.map( ( scene ) => ( { ...scene, lines: scene.lines.map( ( one ) => ( { ...one, result: null, fault: null, reason: null } ) ) } ) ) } ) );
  const { page } = open( net.api, fakeWindow().win );
  await flush();
  assert.equal( $( IDS.checks ).textContent, "The judge could not check the narration: not signed in. Sign AGY in." );
  assert.equal( $( IDS.checks ).hidden, false );
  await page.load();
  assert.equal( $( IDS.checks ).textContent, "The judge could not check the narration: unavailable." );
  await page.load();
  const faults = all( "explainer-quote-fault" );
  assert.equal( faults.length, 1 );
  assert.equal( faults[ 0 ]!.closest( "[data-testid='explainer-scene']" )!.getAttribute( "data-scene" ), "a-restart" );
  assert.match( faults[ 0 ]!.textContent ?? "", /"nothing lost" is not in the explainer\. The nearest text in the explainer is: When the server restarts\. A quote has to be fixed in the scene file; it cannot be accepted\./ );
  assert.equal( all( "explainer-accept" ).length, 0 );
  assert.deepEqual( all( "explainer-verdict" ).map( ( v ) => v.dataset.result ), [ "none", "none", "none" ] );
} );

test( "an edit makes the page warn on leaving and turns Accept off; the saved words do not", async () => {
  const net = fakeApi( runView() );
  const { win, leave } = fakeWindow();
  const { page } = open( net.api, win );
  await flush();
  const left = leave();
  assert.equal( left.prevented, false );
  const box = all( "explainer-box" )[ 0 ] as HTMLTextAreaElement;
  box.value = "The phone asks.";
  box.dispatchEvent( new Event( "input" ) );
  assert.equal( page.isDirty(), true );
  assert.equal( ( all( "explainer-accept" )[ 0 ] as HTMLButtonElement ).disabled, true );
  const warned = leave();
  assert.equal( warned.prevented, true );
  assert.equal( warned.returnValue, "" );
} );

test( "Submit sends every scene's sentences, settings and note with the hash it read, then follows the new run", async () => {
  const queued = runView( { stage: "queued", busy: true, seconds: null } );
  const net    = fakeApi( runView(), { job_id: "px-1", status: "waiting" }, queued );
  const { win, timers } = fakeWindow();
  const { page } = open( net.api, win );
  await flush();
  const boxes = all( "explainer-box" ) as HTMLTextAreaElement[];
  boxes[ 1 ]!.value = "The server keeps it. It waits.";
  boxes[ 2 ]!.value = "";
  ( $( IDS.submit ) as HTMLButtonElement ).click();
  await flush();
  assert.deepEqual( net.calls[ 1 ], { method: "POST", path: `${SUBMIT_URL}?id=${RUN}`, body: {
    scenes_sha256: SHA,
    scenes: [ { name: "a-tap", boxes: [ "The phone asks the server to wait.", "The server keeps it. It waits." ], ...SETTINGS, note: "" },
              { name: "a-restart", boxes: [ "" ], ...SETTINGS, note: "" } ],
    dropped: [], add_to_document: [] } } );
  assert.deepEqual( net.calls[ 2 ], { method: "GET", path: `${VIEW_URL}?id=${RUN}` } );
  assert.equal( $( IDS.message ).hidden, true, "no message is left behind: the panel says what runs" );
  assert.equal( $( IDS.stage ).textContent, "Your words are saved. The new preview is waiting for its turn." );
  assert.equal( page.isDirty(), false );
  assert.equal( timers.length, 1 );
  await page.submit();
  assert.equal( net.calls.length, 3, "a working run takes no Submit" );
} );

test( "a refused Redraw shows each reason beside its box, and the others on the page", async () => {
  const refusals = [ { scene: "a-tap", box: 2, message: "This sentence is 150 characters long, and the most is 140." },
                     { scene: "a-restart", box: 1, message: "A scene needs at least one sentence." },
                     { scene: null, box: null, message: "The scene file has a fault." } ];
  const net = fakeApi( runView(), answer( 422, `${SUBMIT_URL}?id=${RUN}`, { code: "words_refused", message: "Some words could not be saved.", refusals } ),
                       answer( 409, `${SUBMIT_URL}?id=${RUN}`, { code: "busy", message: "Job dn-1234 is working on this run now.", holder: "dn-1234" } ) );
  const { page } = open( net.api, fakeWindow().win );
  await flush();
  ( all( "explainer-box" )[ 2 ] as HTMLTextAreaElement ).value = "";
  await page.submit();
  const shown = all( "explainer-box-refusal" ).map( ( el ) => [ el.closest( "[data-testid='explainer-line']" )!.getAttribute( "data-key" ), el.hidden, el.textContent ] );
  assert.deepEqual( shown, [ [ "a-tap/1", true, "" ], [ "a-tap/2", false, refusals[ 0 ]!.message ], [ "a-restart/1", false, refusals[ 1 ]!.message ] ] );
  assert.equal( $( IDS.message ).textContent, "Some words could not be saved. The scene file has a fault." );
  assert.equal( ( $( IDS.submit ) as HTMLButtonElement ).disabled, false );
  assert.equal( page.isDirty(), true, "the edits stay in their boxes" );
  await page.submit();
  assert.equal( $( IDS.message ).textContent, "Job dn-1234 is working on this run now." );
  assert.equal( all( "explainer-box-refusal" ).every( ( el ) => el.hidden ), true, "the old reasons are cleared at the next Redraw" );
} );

test( "Accept sends exactly what the page shows and shows the acceptance after", async () => {
  const given    = { by: "rick@example.com", at: "2026-12-17T22:00:00+00:00", rests_on: "r2", fault: "adds" };
  const accepted = runView();
  accepted.scenes[ 0 ]!.lines[ 1 ] = { ...accepted.scenes[ 0 ]!.lines[ 1 ]!, acceptance: given, accepted: true };
  const net = fakeApi( runView(), { scene: "a-tap", line: 2, acceptance: given }, accepted );
  open( net.api, fakeWindow().win );
  await flush();
  ( all( "explainer-accept" )[ 0 ] as HTMLButtonElement ).click();
  await flush();
  assert.deepEqual( net.calls[ 1 ], { method: "POST", path: `${ACCEPT_URL}?id=${RUN}`,
                                       body: { scene: "a-tap", line: 2, rests_on: "r2", fault: "adds", reason: "The page says nothing of keeping." } } );
  assert.equal( all( "explainer-verdict" )[ 1 ]!.textContent, "Accepted by rick@example.com at at-2026-12-17T22:00:00+00:00." );
  assert.equal( all( "explainer-verdict" )[ 1 ]!.dataset.result, "accepted" );
  assert.equal( all( "explainer-accept" ).length, 0 );
} );

test( "a refused Accept says why beside its sentence", async () => {
  const net = fakeApi( runView(), answer( 409, `${ACCEPT_URL}?id=${RUN}`, { code: "not_accepted", message: "Line 2 of scene 'a-tap' is not as it was shown, so show it again." } ) );
  open( net.api, fakeWindow().win );
  await flush();
  ( all( "explainer-accept" )[ 0 ] as HTMLButtonElement ).click();
  await flush();
  const refusal = all( "explainer-box-refusal" )[ 1 ]!;
  assert.equal( refusal.hidden, false );
  assert.equal( refusal.textContent, "Line 2 of scene 'a-tap' is not as it was shown, so show it again." );
  assert.equal( ( all( "explainer-accept" )[ 0 ] as HTMLButtonElement ).disabled, false );
} );

// ---- the review's findings

test( "a look that fails while a run works is tried again, so the page does not freeze", async () => {
  const working = runView( { stage: "checking", busy: true } );
  const net = fakeApi( working, new Error( "socket hang up" ), runView() );
  const { win, timers } = fakeWindow();
  open( net.api, win );
  await flush();
  timers[ 0 ]!.callback();
  await flush();
  assert.equal( $( IDS.message ).textContent, "The server could not be reached: socket hang up" );
  assert.deepEqual( timers.map( ( t ) => t.ms ), [ POLL_MS, POLL_MS ], "the failed look schedules the next one" );
  timers[ 1 ]!.callback();
  await flush();
  assert.equal( $( IDS.stage ).textContent, "The preview is ready." );
  assert.equal( timers.length, 2 );
} );

test( "a look that fails when no run was working schedules nothing", async () => {
  const net = fakeApi( runView(), new Error( "down" ) );
  const { win, timers } = fakeWindow();
  const { page } = open( net.api, win );
  await flush();
  await page.load();
  assert.equal( timers.length, 0 );
} );

test( "after a Redraw that saved the words but was not queued, the page reads the run again, so the next Redraw sends the new hash", async () => {
  const saved = runView( { stage: "failed", stopped_because: "the redraw could not be queued", scenes_sha256: "b".repeat( 64 ) } );
  saved.scenes[ 0 ]!.lines[ 0 ] = { ...saved.scenes[ 0 ]!.lines[ 0 ]!, text: "The phone asks." };
  const net = fakeApi( runView(), answer( 502, `${SUBMIT_URL}?id=${RUN}`, { code: "queue_failed", message: "Your words were saved, but the redraw could not be queued. Press Redraw again." } ),
                       saved, { job_id: "px-2", status: "waiting" }, runView( { stage: "queued", busy: true } ) );
  const { page } = open( net.api, fakeWindow().win );
  await flush();
  ( all( "explainer-box" )[ 0 ] as HTMLTextAreaElement ).value = "The phone asks.";
  await page.submit();
  assert.deepEqual( net.calls[ 2 ], { method: "GET", path: `${VIEW_URL}?id=${RUN}` } );
  assert.equal( $( IDS.message ).textContent, "Your words were saved, but the redraw could not be queued. Press Redraw again." );
  assert.equal( page.isDirty(), false, "the boxes hold the saved words" );
  await page.submit();
  assert.equal( ( net.calls[ 3 ]!.body as { scenes_sha256: string } ).scenes_sha256, "b".repeat( 64 ) );
} );

test( "every refusal about the whole file is shown, not only the last", async () => {
  const refusals = [ { scene: null, box: null, message: "First fault." }, { scene: null, box: null, message: "Second fault." } ];
  const net = fakeApi( runView(), answer( 422, `${SUBMIT_URL}?id=${RUN}`, { code: "words_refused", message: "Some words could not be saved.", refusals } ) );
  const { page } = open( net.api, fakeWindow().win );
  await flush();
  ( all( "explainer-box" )[ 0 ] as HTMLTextAreaElement ).value = "Changed.";
  await page.submit();
  assert.equal( $( IDS.message ).textContent, "Some words could not be saved. First fault. Second fault." );
} );

test( "text from the scene file is shown as text, never as markup", async () => {
  const html = "<img src=x onerror=alert(1)><b>bold</b>";
  const net  = fakeApi( runView( {
    title  : html,
    checks : { result: "refused", cause: null, detail: null, quotes: [ { scene: html, quote: html, fault: html, nearest: html } ] },
    scenes : [ { name: html, quote: html, lines: [ line( { text: html, result: "refused", fault: html, reason: html } ) ] } ],
  } ) );
  open( net.api, fakeWindow().win );
  await flush();
  assert.equal( document.querySelectorAll( "img, b" ).length, 0, "no element was made from the scene file's text" );
  assert.equal( $( IDS.title ).textContent, html );
  assert.equal( ( all( "explainer-box" )[ 0 ] as HTMLTextAreaElement ).value, html );
  assert.match( all( "explainer-verdict" )[ 0 ]!.textContent ?? "", /<b>bold<\/b>/ );
  assert.match( all( "explainer-quote-fault" )[ 0 ]!.textContent ?? "", /<img/ );
} );

test( "an id with characters a query needs encoded is sent encoded", async () => {
  const net = fakeApi( runView() );
  open( net.api, fakeWindow( "?id=a%20b%26c%3Dd%2F..%23" ).win );
  await flush();
  assert.equal( net.calls[ 0 ]!.path, `${VIEW_URL}?id=a%20b%26c%3Dd%2F..%23` );
} );

test( "a Redraw that never reached the server says so and reads nothing again", async () => {
  const net = fakeApi( runView(), new Error( "offline" ) );
  const { page } = open( net.api, fakeWindow().win );
  await flush();
  ( all( "explainer-box" )[ 0 ] as HTMLTextAreaElement ).value = "Changed.";
  await page.submit();
  assert.equal( $( IDS.message ).textContent, "The server could not be reached: offline" );
  assert.equal( net.calls.length, 2 );
  assert.equal( page.isDirty(), true );
} );

// ---- chart notes (step 5.3)

const sentNotes = ( over: Partial<NonNullable<RunView[ "notes" ]>> = {} ): NonNullable<RunView[ "notes" ]> =>
  ( { sent_at: "2026-12-21T15:00:00+00:00", texts: { "a-tap": "The arrow points the wrong way.", "a-restart": "" }, answered_by: null, claude_working: false, ...over } );
const noteBox = ( index: number ): HTMLTextAreaElement => all( "explainer-note" )[ index ] as HTMLTextAreaElement;
const sendButton = (): HTMLButtonElement => $( IDS.submit ) as HTMLButtonElement;

test( "the viewer's address is written out", () => {
  assert.equal( VIEWER_URL, "/app/explainers/preview" );
} );

test( "notesText says nothing before notes are sent, and the right thing after", () => {
  assert.equal( notesText( runView() ), "" );
  assert.equal( notesText( runView( { notes: sentNotes( { claude_working: true } ) } ) ), "Your notes are sent. Claude is working on your notes." );
  assert.equal( notesText( runView( { notes: sentNotes() } ) ), "Your words and notes are saved. The new preview follows when Claude has worked on them." );
  assert.equal( notesText( runView( { notes: sentNotes( { answered_by: "demo-2" } ) } ) ), "Your notes were answered by a new preview:" );
} );

test( "each scene has an empty notes box, and Submit is on with or without a note", async () => {
  const net = fakeApi( runView() );
  open( net.api, fakeWindow().win );
  await flush();
  assert.deepEqual( all( "explainer-note" ).map( ( box ) => [ ( box as HTMLTextAreaElement ).value, ( box as HTMLTextAreaElement ).readOnly ] ), [ [ "", false ], [ "", false ] ] );
  assert.equal( sendButton().disabled, false, "the server says whether there is anything to send" );
  assert.equal( $( IDS.notesState ).hidden, true );
} );

test( "Submit sends edits and notes together, then shows the notes kept and the run read-only", async () => {
  const kept = runView( { notes: sentNotes( { texts: { "a-tap": "The arrow points the wrong way.", "a-restart": "Wrong colours." } } ) } );
  const net = fakeApi( runView(), { job_id: null, status: "notes_sent", queue_position: null }, kept );
  const { win, timers } = fakeWindow();
  const { page } = open( net.api, win );
  await flush();
  ( all( "explainer-box" )[ 0 ] as HTMLTextAreaElement ).value = "Edited too.";
  noteBox( 0 ).value = "The arrow points the wrong way.";
  noteBox( 1 ).value = "Wrong colours.";
  sendButton().dispatchEvent( new Event( "click" ) );
  await flush();
  const sent = net.calls[ 1 ]!.body as { scenes: Array<{ boxes: string[]; note: string }> };
  assert.deepEqual( [ sent.scenes[ 0 ]!.boxes[ 0 ], sent.scenes.map( ( scene ) => scene.note ) ], [ "Edited too.", [ "The arrow points the wrong way.", "Wrong colours." ] ] );
  assert.equal( net.calls.length, 3 );
  assert.deepEqual( all( "explainer-note" ).map( ( box ) => [ ( box as HTMLTextAreaElement ).value, ( box as HTMLTextAreaElement ).readOnly ] ),
                    [ [ "The arrow points the wrong way.", true ], [ "Wrong colours.", true ] ] );
  assert.equal( all( "explainer-box" ).every( ( box ) => ( box as HTMLTextAreaElement ).readOnly ), true );
  assert.equal( sendButton().disabled, true );
  assert.equal( $( IDS.message ).textContent, "Your words and notes are saved." );
  assert.match( $( IDS.notesState ).textContent ?? "", /The new preview follows when Claude has worked on them/ );
  assert.equal( page.isDirty(), false );
  assert.equal( timers.length, 1, "unanswered notes are looked at again" );
  assert.equal( timers[ 0 ]!.ms, POLL_MS );
} );

test( "a page whose notes Claude is working on says so", async () => {
  const net = fakeApi( runView( { notes: sentNotes( { claude_working: true } ) } ) );
  open( net.api, fakeWindow().win );
  await flush();
  assert.equal( $( IDS.notesState ).textContent, "Your notes are sent. Claude is working on your notes." );
  assert.equal( all( "explainer-notes-answer" ).length, 0 );
} );

test( "answered notes link the new preview, and the old page stops looking again", async () => {
  const net = fakeApi( runView( { notes: sentNotes( { answered_by: "demo-20261221T180000Z-beef" } ) } ) );
  const { win, timers } = fakeWindow();
  open( net.api, win );
  await flush();
  const link = all( "explainer-notes-answer" )[ 0 ] as HTMLAnchorElement;
  assert.equal( link.getAttribute( "href" ), "/app/explainers/preview?id=demo-20261221T180000Z-beef" );
  assert.equal( $( IDS.notesState ).textContent, "Your notes were answered by a new preview: demo-20261221T180000Z-beef" );
  assert.equal( timers.length, 0 );
  assert.equal( sendButton().disabled, true );
} );

test( "a refused note shows the reason, keeps the words, and lets the person send again", async () => {
  const refused = answer( 409, SUBMIT_URL, { code: "notes_refused", message: "A new preview run has already answered the notes on this run, so they cannot be changed." } );
  const net = fakeApi( runView(), refused );
  const { page } = open( net.api, fakeWindow().win );
  await flush();
  noteBox( 0 ).value = "Wrong arrow.";
  noteBox( 0 ).dispatchEvent( new Event( "input" ) );
  await page.submit();
  assert.match( $( IDS.message ).textContent ?? "", /already answered the notes/ );
  assert.equal( noteBox( 0 ).value, "Wrong arrow." );
  assert.equal( sendButton().disabled, false );
  assert.equal( net.calls.length, 2 );
} );

test( "Submit with no view yet, or once notes were sent, asks the server nothing", async () => {
  const net = fakeApi( runView() );
  const { page } = open( net.api, fakeWindow().win );
  await page.submit();   // no view yet: the page is still loading
  await flush();
  assert.equal( net.calls.length, 1 );
  const sent = fakeApi( runView( { notes: sentNotes() } ) );
  const second = open( sent.api, fakeWindow().win );
  await flush();
  await second.page.submit();
  assert.equal( sent.calls.length, 1 );
} );

test( "leaving the page with unsent notes asks the browser to warn, and not after they are sent", async () => {
  const net = fakeApi( runView(), { status: "notes_sent" }, runView( { notes: sentNotes() } ) );
  const { win, leave } = fakeWindow();
  const { page } = open( net.api, win );
  await flush();
  assert.equal( leave().prevented, false );
  noteBox( 0 ).value = "Wrong arrow.";
  noteBox( 0 ).dispatchEvent( new Event( "input" ) );
  assert.equal( leave().prevented, true );
  await page.submit();
  assert.equal( leave().prevented, false );
} );


// ---- Narrate (step 5.4)

const narrateButton = (): HTMLButtonElement => all( "explainer-narrate-start" )[ 0 ] as HTMLButtonElement;

test( "the Narrate door is written out", () => {
  assert.equal( NARRATE_URL, "/api/explainers/narrate" );
} );

test( "narrateWords offers Narrate only for a checked run that nobody works on and nothing blocks", () => {
  assert.equal( narrateWords( runView() ), null );
  assert.equal( narrateWords( runView( { narrated: true } ) ), "This video is narrated." );
  assert.equal( narrateWords( runView( { notes: sentNotes() } ) ), "" );
  assert.equal( narrateWords( runView( { busy: true, stage: "drawing" } ) ), "" );
  assert.equal( narrateWords( runView( { may_narrate: false, why_not: "This run was a dry run." } ) ), "This run was a dry run." );
  assert.equal( narrateWords( runView( { may_narrate: false, why_not: null } ) ), "" );
} );

test( "a checked run offers Narrate; No sends nothing and Yes sends one request, then Narrate is gone", async () => {
  const waiting = runView( { working: true, progress: { job: "narration", step: "waiting", words: "Waiting in the queue.", n: null, of: null, early: false } } );
  const net = fakeApi( runView(), { job_id: "dn-1", status: "waiting" }, waiting );
  const { page } = open( net.api, fakeWindow().win );
  await flush();
  assert.equal( $( IDS.narrate ).hidden, false );
  assert.equal( narrateButton().disabled, false );
  narrateButton().dispatchEvent( new Event( "click" ) );
  assert.match( all( "explainer-narrate-ask" )[ 0 ]!.textContent ?? "", /buys speech and cannot be undone/ );
  all( "explainer-narrate-no" )[ 0 ]!.dispatchEvent( new Event( "click" ) );
  await flush();
  assert.equal( net.calls.length, 1, "No sends nothing" );
  assert.equal( all( "explainer-narrate-ask" ).length, 0 );
  await page.narrate();   // nobody asked, so nothing is sent
  assert.equal( net.calls.length, 1 );
  narrateButton().dispatchEvent( new Event( "click" ) );
  all( "explainer-narrate-yes" )[ 0 ]!.dispatchEvent( new Event( "click" ) );
  await flush();
  assert.deepEqual( net.calls[ 1 ], { method: "POST", path: `${NARRATE_URL}?id=${RUN}`, body: { } } );
  assert.equal( net.calls.length, 3, "the run is read again, so the panel follows the wait" );
  assert.equal( all( "explainer-narrate-start" ).length, 0 );
  assert.equal( all( "explainer-progress-head" )[ 0 ]!.textContent, "Waiting in the queue." );
  await page.narrate();   // a second request cannot follow
  assert.equal( net.calls.length, 3 );
} );

test( "a narrated run, a run with notes and a run that may not be narrated show their sentence and no button", async () => {
  const net = fakeApi( runView( { narrated: true } ) );
  open( net.api, fakeWindow().win );
  await flush();
  assert.equal( all( "explainer-narrate-start" ).length, 0 );
  assert.equal( all( "explainer-narrate-words" )[ 0 ]!.textContent, "This video is narrated." );
  const refused = fakeApi( runView( { may_narrate: false, why_not: "The narration has not passed its checks as it stands now, so it cannot be narrated." } ) );
  buildPage();
  open( refused.api, fakeWindow().win );
  await flush();
  assert.match( all( "explainer-narrate-words" )[ 0 ]!.textContent ?? "", /has not passed its checks/ );
  const noted = fakeApi( runView( { notes: sentNotes() } ) );
  buildPage();
  open( noted.api, fakeWindow().win );
  await flush();
  assert.equal( $( IDS.narrate ).hidden, true );
} );

test( "a preview whose narrator was not recorded says so on the page", async () => {
  const net = fakeApi( runView( { narrator_note: "The narrator of this preview was not recorded." } ) );
  buildPage();
  open( net.api, fakeWindow().win );
  await flush();
  assert.equal( $( IDS.checks ).textContent, "The narrator of this preview was not recorded." );
  assert.equal( $( IDS.checks ).hidden, false );
} );

test( "boxes that differ from the checked words switch Narrate and Yes off", async () => {
  const net = fakeApi( runView() );
  open( net.api, fakeWindow().win );
  await flush();
  narrateButton().dispatchEvent( new Event( "click" ) );
  const box = all( "explainer-box" )[ 0 ] as HTMLTextAreaElement;
  box.value = "Changed.";
  box.dispatchEvent( new Event( "input" ) );
  assert.equal( ( all( "explainer-narrate-yes" )[ 0 ] as HTMLButtonElement ).disabled, true );
  all( "explainer-narrate-yes" )[ 0 ]!.dispatchEvent( new Event( "click" ) );
  await flush();
  assert.equal( net.calls.length, 1 );
} );

test( "a refused Narrate reads the run again and shows the reason", async () => {
  const refused = answer( 409, NARRATE_URL, { code: "not_narratable", message: "The narration has not passed its checks as it stands now, so it cannot be narrated." } );
  const net = fakeApi( runView(), refused, runView( { may_narrate: false, why_not: "The narration has not passed its checks as it stands now, so it cannot be narrated." } ) );
  open( net.api, fakeWindow().win );
  await flush();
  narrateButton().dispatchEvent( new Event( "click" ) );
  all( "explainer-narrate-yes" )[ 0 ]!.dispatchEvent( new Event( "click" ) );
  await flush();
  assert.equal( net.calls.length, 3 );
  assert.match( $( IDS.message ).textContent ?? "", /cannot be narrated/ );
  assert.equal( all( "explainer-narrate-start" ).length, 0 );
} );


// ---- the two ends of an answered note (rows 5.3 and 5.4)

test( "the run that answers notes offers Narrate, and the old run whose notes were answered does not", async () => {
  const fresh = fakeApi( runView( { answers: "demo-20261221T150000Z-0ld0" } ) );
  open( fresh.api, fakeWindow().win );
  await flush();
  assert.equal( narrateButton().textContent, "Narrate", "the new run offers Narrate" );
  const older = fakeApi( runView( { notes: sentNotes( { answered_by: "demo-20261221T180000Z-beef" } ) } ) );
  buildPage();
  open( older.api, fakeWindow().win );
  await flush();
  assert.equal( all( "explainer-narrate-start" ).length, 0, "the old run, whose notes were answered, offers none" );
  assert.equal( all( "explainer-notes-answer" ).length, 1 );
} );

test( "a second Submit while the first is in flight sends once", async () => {
  const posts: unknown[] = [];
  let finish: ( value: unknown ) => void = () => { /* set when the first post starts */ };
  const api = {
    get  : async () => structuredClone( runView() ),
    post : ( path: string, body: unknown ) => { posts.push( [ path, body ] ); return new Promise( ( resolve ) => { finish = resolve; } ); },
  } as unknown as ApiClient;
  const { page } = open( api, fakeWindow().win );
  await flush();
  noteBox( 0 ).value = "Wrong arrow.";
  noteBox( 0 ).dispatchEvent( new Event( "input" ) );
  const first  = page.submit();
  const second = page.submit();
  sendButton().dispatchEvent( new Event( "click" ) );
  assert.equal( posts.length, 1, "one request while the first is in flight" );
  assert.equal( sendButton().disabled, true );
  finish( { status: "notes_sent" } );
  await Promise.all( [ first, second ] );
} );

test( "a second Narrate request while the first is in flight sends nothing", async () => {
  const posts: unknown[] = [];
  let finish: ( value: unknown ) => void = () => { /* set when the post starts */ };
  const api = {
    get  : async () => structuredClone( runView() ),
    post : ( path: string, body: unknown ) => { posts.push( [ path, body ] ); return new Promise( ( resolve ) => { finish = resolve; } ); },
  } as unknown as ApiClient;
  const { page } = open( api, fakeWindow().win );
  await flush();
  narrateButton().dispatchEvent( new Event( "click" ) );
  const first  = page.narrate();
  const second = page.narrate();
  assert.equal( posts.length, 1, "the page is locked while the request is out" );
  await second;
  finish( { job_id: "dn-1" } );
  await first;
  assert.equal( posts.length, 1 );
} );

// ---- which video plays ----

const NARRATED = "/api/docs/file?path=narrated.mp4";
const PREVIEW  = "/api/docs/file?path=preview.mp4";

function voiced( over: Partial<RunView> = {} ): RunView {
  const view = runView( { narrated: true, narrated_video: NARRATED, ...over } );
  view.scenes[ 0 ]!.lines[ 0 ]!.narrated_start = 4;   view.scenes[ 0 ]!.lines[ 0 ]!.narrated_end = 7;
  view.scenes[ 0 ]!.lines[ 1 ]!.narrated_start = 7;   view.scenes[ 0 ]!.lines[ 1 ]!.narrated_end = 9;
  view.scenes[ 1 ]!.lines[ 0 ]!.narrated_start = 9;   view.scenes[ 1 ]!.lines[ 0 ]!.narrated_end = 11;
  return view;
}

test( "a current narrated video is played, the preview on request, and an out-of-date one never", () => {
  assert.deepEqual( videoChoice( voiced(), false ), { playing: "narrated", address: NARRATED } );
  assert.deepEqual( videoChoice( voiced(), true ), { playing: "preview", address: PREVIEW } );
  assert.deepEqual( videoChoice( voiced( { video: null } ), true ), { playing: "narrated", address: NARRATED } );
  assert.deepEqual( videoChoice( voiced( { narrated: false } ), false ), { playing: "preview", address: PREVIEW } );
  assert.deepEqual( videoChoice( runView( { narrated: true } ), false ), { playing: "preview", address: PREVIEW } );
  assert.equal( videoChoice( runView( { video: null } ), false ), null );
} );

test( "the page says which video is playing, and whether its sentence times are only rough", () => {
  assert.equal( playingWords( voiced(), "narrated" ), "Playing the narrated video, with sound." );
  assert.equal( playingWords( runView( { narrated: true, narrated_video: NARRATED } ), "narrated" ),
                "Playing the narrated video, with sound. Its sentence times were not recorded, so the lit sentence can be about a second out." );
  assert.equal( playingWords( voiced(), "preview" ), "Playing the silent preview. It has no sound." );
  assert.equal( playingWords( runView(), "preview" ), "Playing the silent preview. It has no sound." );
  assert.equal( playingWords( voiced( { narrated: false } ), "preview" ), "Playing the silent preview. The narrated video is out of date, so it is not played." );
} );

test( "a sentence's times are those of the video playing", () => {
  const view = voiced();
  const two  = view.scenes[ 0 ]!.lines[ 1 ]!;
  assert.deepEqual( spanOf( two, "narrated" ), { start: 7, end: 9 } );
  assert.deepEqual( spanOf( two, "preview" ), { start: 6, end: 8 } );
  assert.deepEqual( spanOf( line(), "narrated" ), { start: 4, end: 6 } );   // none recorded: the preview's
  assert.equal( lineAt( view.scenes, 6.5, "narrated" ), "a-tap/1" );
  assert.equal( lineAt( view.scenes, 6.5, "preview" ), "a-tap/2" );
} );

test( "a narrated run plays the narrated video, and the button changes to the preview and back", async () => {
  const net = fakeApi( voiced() );
  const { loaded, revoked } = open( net.api, fakeWindow().win );
  await flush();
  const video  = $( IDS.video ) as HTMLVideoElement;
  const button = $( IDS.switch ) as HTMLButtonElement;
  assert.deepEqual( loaded, [ NARRATED ] );
  assert.equal( video.getAttribute( "src" ), `blob:${NARRATED}` );
  assert.equal( $( IDS.playing ).textContent, "Playing the narrated video, with sound." );
  assert.equal( $( IDS.playing ).hidden, false );
  assert.equal( button.hidden, false );
  assert.equal( button.textContent, "Play the silent preview" );

  video.currentTime = 6.5;
  video.dispatchEvent( new Event( "timeupdate" ) );
  assert.equal( document.querySelector<HTMLElement>( ".explainer-line.is-shown" )!.dataset.key, "a-tap/1" );
  video.play = async () => {};
  all( "explainer-play" )[ 1 ]!.click();
  assert.equal( video.currentTime, 7 );

  button.click();
  await flush();
  assert.deepEqual( loaded, [ NARRATED, PREVIEW ] );
  assert.deepEqual( revoked, [ `blob:${NARRATED}` ] );
  assert.equal( $( IDS.playing ).textContent, "Playing the silent preview. It has no sound." );
  assert.equal( button.textContent, "Play the narrated video" );
  all( "explainer-play" )[ 1 ]!.click();
  assert.equal( video.currentTime, 6 );

  button.click();
  await flush();
  assert.deepEqual( loaded, [ NARRATED, PREVIEW, NARRATED ] );
  assert.equal( video.getAttribute( "src" ), `blob:${NARRATED}` );
} );

test( "a run with only the preview offers no button", async () => {
  open( fakeApi( runView() ).api, fakeWindow().win );
  await flush();
  assert.equal( $( IDS.switch ).hidden, true );
  assert.equal( $( IDS.playing ).textContent, "Playing the silent preview. It has no sound." );
} );

test( "a video that arrives after the other was asked for is dropped, and so is its failure", async () => {
  for ( const fails of [ false, true ] ) {
    buildPage();
    let finish: () => void = () => {};
    const slow = ( address: string ): Promise<string> => address !== NARRATED ? Promise.resolve( `blob:${address}` )
      : new Promise( ( resolve, reject ) => { finish = () => ( fails ? reject( new Error( "gone" ) ) : resolve( `blob:${address}` ) ); } );
    const { revoked } = open( fakeApi( voiced() ).api, fakeWindow().win, slow );
    await flush();
    ( $( IDS.switch ) as HTMLButtonElement ).click();
    await flush();
    finish();
    await flush();
    assert.equal( ( $( IDS.video ) as HTMLVideoElement ).getAttribute( "src" ), `blob:${PREVIEW}` );
    assert.deepEqual( revoked, fails ? [] : [ `blob:${NARRATED}` ] );
    assert.equal( $( IDS.message ).textContent, "" );
  }
} );

/** Run `body` with console.error recorded, and give back what was logged. */
async function logged( body: () => Promise<void> ): Promise<string[]> {
  const real = console.error;
  const said: string[] = [];
  console.error = ( text: unknown ) => { said.push( String( text ) ); };
  try { await body(); } finally { console.error = real; }
  return said;
}

test( "times are shown in the server's zone, asked for once", async () => {
  const net  = fakeApi( { app_timezone: "America/New_York" } );
  const said = await logged( async () => {
    const format = await loadTimeFormatter( net.api );
    assert.equal( format( "2001-01-02T15:04:00Z" ), "2001.01.02 at 10:04:00" );
    assert.equal( format( "2001-07-02T15:04:00Z" ), "2001.07.02 at 11:04:00" );
  } );
  assert.deepEqual( net.calls, [ { method: "GET", path: "/api/config/client" } ] );
  assert.deepEqual( said, [] );
} );

for ( const [ name, reply, says ] of [
  [ "a config with no zone", {}, /carries no app_timezone/ ],
  [ "a failed config request", new Error( "down" ), /fetch failed/ ],
] as const ) {
  test( `with ${name} times show in labelled UTC and the reason is logged`, async () => {
    const said = await logged( async () => {
      const format = await loadTimeFormatter( fakeApi( reply ).api );
      assert.equal( format( "2001-01-02T15:04:00Z" ), "2001.01.02 at 15:04:00 UTC" );
    } );
    assert.equal( said.length, 1 );
    assert.match( said[ 0 ]!, says );
  } );
}

test( "a stage or fault named like a built-in property is shown as it is", () => {
  assert.equal( stageText( runView( { stage: "toString", busy: false, claim_lost: null } ) as unknown as RunView ), "toString" );
  assert.equal( verdictText( line( { result: "refused", fault: "constructor", reason: null } ) as unknown as LineView, ( iso ) => iso ),
                "The judge refused this sentence: constructor." );
} );

test( "a scene named like a built-in property gets an empty note box", async () => {
  const view = runView( { scenes: [ { name: "toString", quote: "q", ...SETTINGS, lines: [ line() ] } ] } );
  open( fakeApi( view ).api, fakeWindow().win );
  await flush();
  assert.equal( ( all( "explainer-note" )[ 0 ] as HTMLTextAreaElement ).value, "" );
} );

// ---- one tab per scene ----

const tabs    = (): HTMLButtonElement[] => all( "explainer-tab" ) as HTMLButtonElement[];
const chosen  = (): string[] => tabs().filter( ( tab ) => tab.getAttribute( "aria-selected" ) === "true" ).map( ( tab ) => tab.dataset.scene as string );
const showing = (): string[] => all( "explainer-scene" ).filter( ( panel ) => !panel.hidden ).map( ( panel ) => panel.dataset.scene as string );
const press   = ( tab: HTMLElement, key: string ): boolean => {
  const event = new KeyboardEvent( "keydown", { key, cancelable: true } );
  tab.dispatchEvent( event );
  return event.defaultPrevented;
};
const play = ( seconds: number ): void => {
  const video = $( IDS.video ) as HTMLVideoElement;
  video.currentTime = seconds;
  video.dispatchEvent( new Event( "timeupdate" ) );
};

test( "there is one tab per scene, the first scene shows, and a click shows another", async () => {
  open( fakeApi( runView() ).api, fakeWindow().win );
  await flush();
  assert.deepEqual( tabs().map( ( tab ) => [ tab.textContent, tab.title, tab.getAttribute( "role" ) ] ), [ [ "1", "a-tap", "tab" ], [ "2", "a-restart", "tab" ] ] );
  assert.deepEqual( [ chosen(), showing() ], [ [ "a-tap" ], [ "a-tap" ] ] );
  assert.deepEqual( tabs().map( ( tab ) => tab.tabIndex ), [ 0, -1 ] );
  const panel = all( "explainer-scene" )[ 1 ]!;
  assert.deepEqual( [ tabs()[ 1 ]!.getAttribute( "aria-controls" ), panel.getAttribute( "aria-labelledby" ), panel.getAttribute( "role" ) ],
                    [ panel.id, tabs()[ 1 ]!.id, "tabpanel" ] );
  tabs()[ 1 ]!.click();
  assert.deepEqual( [ chosen(), showing() ], [ [ "a-restart" ], [ "a-restart" ] ] );
  assert.equal( all( "explainer-box" ).length, 3, "the hidden scene's boxes stay in the page, so Redraw reads them" );
} );

test( "the arrow keys, Home and End move between tabs and wrap at both ends", async () => {
  open( fakeApi( runView() ).api, fakeWindow().win );
  await flush();
  const strip = (): HTMLButtonElement[] => Array.from( $( IDS.tabs ).children ) as HTMLButtonElement[];
  const went: string[] = [];
  for ( const key of [ "ArrowRight", "ArrowRight", "ArrowRight", "ArrowLeft", "Home", "End" ] ) {
    assert.equal( press( strip().find( ( tab ) => tab.tabIndex === 0 )!, key ), true );
    const held = document.activeElement as HTMLElement;
    assert.equal( held.getAttribute( "aria-selected" ), "true" );
    went.push( held.dataset.scene! );   // the opening's tab names no scene
  }
  assert.deepEqual( went, [ "a-restart", "", "a-tap", "", "", "a-restart" ] );
  assert.equal( press( tabs()[ 1 ]!, "Enter" ), false, "any other key is left alone" );
  assert.deepEqual( chosen(), [ "a-restart" ] );
} );

test( "the playing scene's tab is marked and chosen, unless a box has the focus", async () => {
  open( fakeApi( runView() ).api, fakeWindow().win );
  await flush();
  const playing = (): boolean[] => tabs().map( ( tab ) => tab.classList.contains( "is-playing" ) );
  play( 8.5 );
  assert.deepEqual( [ chosen(), playing() ], [ [ "a-restart" ], [ false, true ] ] );
  tabs()[ 0 ]!.click();
  play( 9 );
  assert.deepEqual( chosen(), [ "a-tap" ], "the same scene still playing does not take back a tab chosen by hand" );
  ( all( "explainer-box" )[ 0 ] as HTMLTextAreaElement ).focus();
  play( 20 );
  play( 8.5 );
  assert.deepEqual( [ chosen(), playing() ], [ [ "a-tap" ], [ false, true ] ], "typing is not interrupted" );
  ( document.activeElement as HTMLElement ).blur();
  play( 4.5 );
  assert.deepEqual( [ chosen(), playing() ], [ [ "a-tap" ], [ true, false ] ] );
  play( 20 );
  assert.deepEqual( playing(), [ false, false ] );
} );

test( "the chosen scene's note box shows outside the list of words, and the others are hidden", async () => {
  open( fakeApi( runView() ).api, fakeWindow().win );
  await flush();
  const notes = (): unknown[] => Array.from( $( IDS.notePlace ).children ).map( ( place ) => [ ( place as HTMLElement ).hidden, place.querySelector( "textarea" )!.dataset.scene ] );
  assert.deepEqual( notes(), [ [ false, "a-tap" ], [ true, "a-restart" ] ] );
  tabs()[ 1 ]!.click();
  assert.deepEqual( notes(), [ [ true, "a-tap" ], [ false, "a-restart" ] ] );
  ( all( "explainer-note" )[ 1 ] as HTMLTextAreaElement ).focus();
  play( 4.5 );
  assert.deepEqual( chosen(), [ "a-restart" ], "typing a note is not interrupted" );
} );

test( "a sentence's play button and verdict are said in words to a reader who cannot see the icons", async () => {
  open( fakeApi( runView() ).api, fakeWindow().win );
  await flush();
  const button = all( "explainer-play" )[ 0 ]!;
  assert.deepEqual( [ button.title, button.getAttribute( "aria-label" ) ], [ "Play from here", "Play from here" ] );
  assert.equal( all( "explainer-verdict" )[ 0 ]!.title, "Passed the checks." );
} );

test( "a tab says in its marks that its scene has unsent words or a refused check", async () => {
  const quotes = [ { scene: "a-restart", quote: "nothing is lost", fault: "is not in the explainer", nearest: "x" } ];
  open( fakeApi( runView( { checks: { result: "refused", cause: null, detail: null, quotes } } ) ).api, fakeWindow().win );
  await flush();
  const marks = (): unknown[] => tabs().map( ( tab ) => [ tab.dataset.unsent, tab.dataset.refused, tab.getAttribute( "aria-label" ) ] );
  assert.deepEqual( marks(), [ [ "false", "true", "Scene 1: a-tap, a check refused something" ], [ "false", "true", "Scene 2: a-restart, a check refused something" ] ] );
  const note = all( "explainer-note" )[ 1 ] as HTMLTextAreaElement;
  note.value = "the arrow is backwards";
  note.dispatchEvent( new Event( "input" ) );
  assert.deepEqual( marks()[ 1 ], [ "true", "true", "Scene 2: a-restart, unsent changes, a check refused something" ] );
  assert.equal( tabs()[ 0 ]!.dataset.unsent, "false" );
} );

test( "the chosen tab is kept through a reload, and gives way when its scene is gone", async () => {
  const one = runView().scenes;
  const { page } = open( fakeApi( runView(), runView(), runView( { scenes: [ one[ 0 ]! ] } ), runView( { scenes: [] } ) ).api, fakeWindow().win );
  await flush();
  tabs()[ 1 ]!.click();
  await page.load();
  assert.deepEqual( [ chosen(), showing() ], [ [ "a-restart" ], [ "a-restart" ] ] );
  await page.load();
  assert.deepEqual( [ chosen(), showing() ], [ [ "a-tap" ], [ "a-tap" ] ] );
  await page.load();
  assert.equal( tabs().length, 0 );
} );

test( "a refused Redraw shows the tab of the first box it names, and marks it", async () => {
  const detail = { code: "words_refused", message: "Some words could not be saved.", refusals: [ { scene: null, box: null, message: "Too long a file." }, { scene: "a-restart", box: 1, message: "Too long." } ] };
  open( fakeApi( runView( { scenes: [ { name: "a-tap", quote: "q", ...SETTINGS, lines: [ line() ] }, runView().scenes[ 1 ]! ] } ), answer( 422, SUBMIT_URL, detail ),
                 ).api, fakeWindow().win );
  await flush();
  assert.equal( tabs()[ 1 ]!.dataset.refused, "false" );
  ( $( IDS.submit ) as HTMLButtonElement ).click();
  await flush();
  assert.deepEqual( [ chosen(), showing() ], [ [ "a-restart" ], [ "a-restart" ] ] );
  assert.equal( tabs()[ 1 ]!.dataset.refused, "true" );
} );

test( "a look at a working run leaves the focus on the tab that had it", async () => {
  const working = runView( { stage: "checking", busy: true } );
  const { page } = open( fakeApi( working, working, runView( { scenes: [ runView().scenes[ 0 ]! ] } ) ).api, fakeWindow().win );
  await flush();
  tabs()[ 1 ]!.click();
  tabs()[ 1 ]!.focus();
  await page.load();
  assert.ok( document.activeElement === tabs()[ 1 ], "the second tab has the focus again" );
  await page.load();
  assert.equal( tabs().includes( document.activeElement as HTMLButtonElement ), false, "its scene is gone" );
} );

test( "a refusal beside a sentence and a quote fault carry the class that lets them show", async () => {
  const quotes = [ { scene: "a-tap", quote: "q", fault: "is not in the explainer", nearest: "x" } ];
  open( fakeApi( runView( { checks: { result: "refused", cause: null, detail: null, quotes } } ) ).api, fakeWindow().win );
  await flush();
  for ( const testid of [ "explainer-box-refusal", "explainer-quote-fault" ] ) assert.equal( all( testid )[ 0 ]!.classList.contains( "shown-by-hidden" ), true, testid );
} );

test( "the tabs ignore a scene they do not have", async () => {
  const strip = document.createElement( "div" );
  document.body.append( strip );
  const panel = document.createElement( "section" );
  document.body.append( panel );
  const note = document.createElement( "div" );
  const made = createSceneTabs( document, strip );
  made.render( [ { name: "only", panel, note } ] );
  made.select( "gone" );
  made.mark( "gone", { unsent: true, refused: true } );
  assert.equal( panel.hidden, false );
  assert.equal( strip.firstElementChild!.getAttribute( "aria-label" ), "Scene 1: only" );
} );

// ---- nothing typed is lost ----

const box    = ( at: number ): HTMLTextAreaElement => all( "explainer-box" )[ at ] as HTMLTextAreaElement;
const note   = ( at: number ): HTMLTextAreaElement => all( "explainer-note" )[ at ] as HTMLTextAreaElement;
const type   = ( field: HTMLTextAreaElement, words: string ): void => { field.value = words; field.dispatchEvent( new Event( "input" ) ); };
const held   = (): { live: Record<string, unknown>; offers: Array<{ typed: string }> } => store.getJSON( typedKey( RUN ), 1 ) ?? { live: {}, offers: [] };
const kept   = (): string[] => Object.keys( held().live ).sort();
const offered = (): string[] => all( "explainer-typed-words" ).map( ( one ) => one.textContent as string );
// The run with the first two sentences changed by someone else.
const changed = (): RunView[ "scenes" ] => {
  const scenes = structuredClone( runView().scenes );
  scenes[ 0 ]!.lines[ 0 ]!.text = "Claude's new one.";
  scenes[ 0 ]!.lines[ 1 ]!.text = "Claude's new two.";
  return scenes;
};
const reload = async ( ...replies: unknown[] ) => {
  buildPage();
  const net  = fakeApi( ...replies );
  const made = open( net.api, fakeWindow().win );
  await flush();
  return { ...made, net };
};

test( "unsent words and notes come back after a reload, and words typed back to the saved ones are let go", async () => {
  await reload( runView() );
  type( box( 0 ), "My own first sentence." );
  type( note( 1 ), "The arrow is backwards." );
  assert.deepEqual( kept(), [ "box/a-tap/1", "note/a-restart/" ] );
  const { page } = await reload( runView() );
  assert.deepEqual( [ box( 0 ).value, note( 1 ).value, page.isDirty() ], [ "My own first sentence.", "The arrow is backwards.", true ] );
  assert.equal( tabs()[ 0 ]!.dataset.unsent, "true" );
  assert.equal( ( $( IDS.submit ) as HTMLButtonElement ).disabled, false );
  type( box( 0 ), "The phone asks the server to wait." );
  type( note( 1 ), "" );
  assert.deepEqual( [ kept(), backend.length ], [ [], 0 ] );
} );

test( "words typed over words that have since changed are offered, and Put it back or Discard settles them", async () => {
  await reload( runView() );
  type( box( 0 ), "Mine one." );
  type( box( 1 ), "Mine two." );
  const scenes = structuredClone( runView().scenes );
  scenes[ 0 ]!.lines[ 0 ]!.text = "Claude's new one.";
  scenes[ 0 ]!.lines[ 1 ]!.text = "Claude's new two.";
  await reload( runView( { scenes } ) );
  assert.deepEqual( [ box( 0 ).value, box( 1 ).value ], [ "Claude's new one.", "Claude's new two." ] );
  assert.deepEqual( all( "explainer-typed-words" ).map( ( one ) => one.textContent ),
                    [ "You had typed this before the words changed: Mine one.", "You had typed this before the words changed: Mine two." ] );
  all( "explainer-typed-back" )[ 0 ]!.click();
  all( "explainer-typed-drop" )[ 0 ]!.click();   // the first offer is gone by now
  assert.deepEqual( [ box( 0 ).value, box( 1 ).value, all( "explainer-typed" ).length ], [ "Mine one.", "Claude's new two.", 0 ] );
  assert.deepEqual( [ kept(), held().offers ], [ [ "box/a-tap/1" ], [] ] );
} );

test( "Put it back does nothing while the boxes are read-only", async () => {
  await reload( runView() );
  type( box( 0 ), "Mine." );
  const scenes = structuredClone( runView().scenes );
  scenes[ 0 ]!.lines[ 0 ]!.text = "New.";
  await reload( runView( { scenes, busy: true, stage: "checking" } ) );
  all( "explainer-typed-back" )[ 0 ]!.click();
  assert.deepEqual( [ box( 0 ).value, all( "explainer-typed" ).length ], [ "New.", 1 ] );
} );

test( "words the server now holds are let go without an offer", async () => {
  await reload( runView() );
  type( box( 0 ), "Saved elsewhere." );
  const scenes = structuredClone( runView().scenes );
  scenes[ 0 ]!.lines[ 0 ]!.text = "Saved elsewhere.";
  await reload( runView( { scenes } ) );
  assert.deepEqual( [ all( "explainer-typed" ).length, backend.length ], [ 0, 0 ] );
} );

test( "a refused Submit keeps the words and the note, and one that queues a preview lets the words go", async () => {
  const refused = answer( 422, SUBMIT_URL, { code: "words_refused", message: "No.", refusals: [] } );
  const { page } = await reload( runView(), refused, { job_id: "j", status: "waiting" }, runView() );
  type( box( 0 ), "Mine." );
  type( note( 0 ), "A note." );
  await page.submit();
  assert.deepEqual( kept(), [ "box/a-tap/1", "note/a-tap/" ] );
  await page.submit();
  assert.deepEqual( kept(), [ "note/a-tap/" ], "a queued preview took no note" );
} );

test( "a Submit that saved the words and could not queue lets them go", async () => {
  const failed = answer( 502, SUBMIT_URL, { code: "queue_failed", message: "Saved, not queued." } );
  const scenes = structuredClone( runView().scenes );
  scenes[ 0 ]!.lines[ 0 ]!.text = "Mine.";
  const { page } = await reload( runView(), failed, runView( { scenes } ) );
  type( box( 0 ), "Mine." );
  await page.submit();
  assert.deepEqual( [ backend.length, all( "explainer-typed" ).length ], [ 0, 0 ] );
} );

test( "a Submit with a note lets the words and the note go", async () => {
  const sent = { sent_at: "x", texts: { "a-tap": "A note." }, answered_by: null, claude_working: false };
  const scenes = structuredClone( runView().scenes );
  scenes[ 0 ]!.lines[ 0 ]!.text = "Mine.";
  const { page } = await reload( runView(), { status: "notes_sent" }, runView( { notes: sent, scenes } ) );
  type( box( 0 ), "Mine." );
  type( note( 0 ), "A note." );
  await page.submit();
  assert.deepEqual( [ backend.length, all( "explainer-typed" ).length ], [ 0, 0 ] );
} );

test( "a run that answers another takes over its unsent words", async () => {
  await reload( runView( { run_id: "old" } ) );
  type( box( 0 ), "Carried over." );
  await reload( runView( { answers: "old" } ) );
  assert.equal( box( 0 ).value, "Carried over." );
  assert.deepEqual( [ kept(), store.getJSON( typedKey( "old" ), 1 ) ], [ [ "box/a-tap/1" ], null ] );
} );

test( "a look while notes wait leaves the focus and the caret in the box being typed in", async () => {
  const sent = { sent_at: "x", texts: {}, answered_by: null, claude_working: true };
  const { page } = await reload( runView( { notes: sent } ), runView( { notes: sent } ), runView( { notes: sent, scenes: [ runView().scenes[ 1 ]! ] } ) );
  box( 0 ).focus();
  type( box( 0 ), "Half typed" );
  box( 0 ).setSelectionRange( 2, 4 );
  await page.load();
  assert.ok( document.activeElement === box( 0 ), "the first box has the focus again" );
  assert.deepEqual( [ box( 0 ).value, box( 0 ).selectionStart, box( 0 ).selectionEnd ], [ "Half typed", 2, 4 ] );
  await page.load();
  assert.equal( ( document.activeElement as HTMLElement ).dataset.testid === "explainer-box", false, "its scene is gone" );
} );

test( "the keeper reads a run's words once", () => {
  const words = createTypedWords( store );
  words.open( "r", null );
  store.setJSON( typedKey( "r" ), { live: { "box/s/1": { saved: "a", typed: "b" } }, offers: [] }, 1 );
  words.open( "r", null );
  const field = document.createElement( "textarea" );
  Object.assign( field.dataset, { scene: "s", number: "1", saved: "a" } );
  field.value = "a";
  words.restore( "box", field );
  assert.equal( field.value, "a" );
} );

test( "an unanswered offer outlives two Submits, new typing and a reload", async () => {
  await reload( runView() );
  type( box( 0 ), "Mine one." );
  const sent = { sent_at: "x", texts: {}, answered_by: null, claude_working: false };
  const { page } = await reload( runView( { scenes: changed() } ), { job_id: "j", status: "waiting" }, runView( { scenes: changed() } ),
                                 {}, runView( { scenes: changed(), notes: sent } ) );
  const want = [ "You had typed this before the words changed: Mine one." ];
  type( box( 0 ), "Typed after the offer." );
  assert.deepEqual( offered(), want );
  await page.submit();
  assert.deepEqual( offered(), want );
  type( note( 0 ), "A note." );
  await page.submit();
  assert.deepEqual( offered(), want );
  await reload( runView( { scenes: changed() } ) );
  assert.deepEqual( offered(), want );
} );

test( "Put it back over newer typing offers that typing instead of losing it, and one field's words are offered once", async () => {
  await reload( runView() );
  type( box( 0 ), "Mine one." );
  await reload( runView( { scenes: changed() } ) );
  type( box( 0 ), "Newer." );
  all( "explainer-typed-back" )[ 0 ]!.click();
  assert.deepEqual( [ box( 0 ).value, offered() ], [ "Mine one.", [ "You had typed this before the words changed: Newer." ] ] );
  type( box( 0 ), "Newer." );
  assert.deepEqual( offered().length, 1 );
  await reload( runView( { scenes: changed() } ) );
  assert.deepEqual( [ box( 0 ).value, held().offers.length ], [ "Newer.", 0 ], "the field holds the words, so there is nothing to offer" );
  type( box( 0 ), "Third." );
  const other = structuredClone( changed() );
  other[ 0 ]!.lines[ 0 ]!.text = "Changed again.";
  store.setJSON( typedKey( RUN ), { live: held().live, offers: [ { kind: "box", scene: "a-tap", number: "1", typed: "Third." } ] }, 1 );
  await reload( runView( { scenes: other } ) );
  assert.equal( held().offers.length, 1 );
} );

test( "words for a sentence or a scene that is gone are listed above the tabs until discarded", async () => {
  await reload( runView() );
  type( box( 1 ), "Second." );
  type( box( 2 ), "Restart words." );
  type( note( 1 ), "Restart note." );
  const scenes = [ { name: "a-tap", quote: "q", ...SETTINGS, lines: [ line() ] } ];
  await reload( runView( { scenes } ) );
  assert.deepEqual( offered(), [
    "You had typed this for sentence 2 of the scene a-tap, which is no longer there: Second.",
    "You had typed this for sentence 1 of the scene a-restart, which is no longer there: Restart words.",
    "You had typed this for the note of the scene a-restart, which is no longer there: Restart note.",
  ] );
  assert.equal( $( IDS.leftOver ).children.length, 3 );
  assert.equal( all( "explainer-typed-back" ).length, 0 );
  assert.equal( tabs()[ 0 ]!.dataset.unsent, "true" );
  for ( let i = 0; i < 3; i++ ) all( "explainer-typed-drop" )[ 0 ]!.click();
  assert.deepEqual( [ offered(), backend.length, tabs()[ 0 ]!.dataset.unsent ], [ [], 0, "false" ] );
} );

// ---- the speaker switch (Rick, 1 January 2027: two voices)

const SPEAKERS = [ "Maria", "Mr. Radio" ];
const spoken = ( ...lines: Array<Partial<LineView>> ): RunView => runView( { speakers: SPEAKERS, scenes: [ { name: "s", quote: "q", ...SETTINGS,
  lines: lines.map( ( over, index ) => line( { number: index + 1, speaker: "Mr. Radio", ...over } ) ) } ] } );
const voice  = ( index: number ): HTMLSelectElement => all( "explainer-speaker" )[ index ] as HTMLSelectElement;
const choose = ( index: number, name: string ): void => {
  voice( index ).value = name;
  voice( index ).dispatchEvent( new Event( "change" ) );
};

test( "each sentence has a switch for who says it, and Submit sends one speaker for each box", async () => {
  const view = spoken( { text: "Why wait?", speaker: "Maria" }, { text: "To be polite." } );
  const net  = fakeApi( view, { job_id: "j", status: "waiting" }, view );
  const { page } = open( net.api, fakeWindow().win );
  await flush();
  assert.deepEqual( [ voice( 0 ).value, voice( 1 ).value ], [ "Maria", "Mr. Radio" ] );
  assert.deepEqual( Array.from( voice( 0 ).options ).map( ( one ) => one.textContent ), SPEAKERS );
  assert.equal( voice( 1 ).getAttribute( "aria-label" ), "Who says sentence 2 of the scene s" );
  choose( 1, "Maria" );
  assert.deepEqual( [ page.isDirty(), tabs()[ 0 ]!.dataset.unsent, kept().length ], [ true, "true", 1 ] );
  await page.submit();
  assert.deepEqual( ( net.calls[ 1 ]!.body as { scenes: Array<{ speakers: string[] }> } ).scenes[ 0 ]!.speakers, [ "Maria", "Maria" ] );
  assert.deepEqual( kept(), [] );
} );

test( "a run with no choice of speakers has no switch and sends no speakers", async () => {
  const net = fakeApi( runView( { speakers: [ "Mr. Radio" ] } ), { status: "waiting" }, runView() );
  const { page } = open( net.api, fakeWindow().win );
  await flush();
  assert.equal( all( "explainer-speaker" ).length, 0 );
  await page.submit();
  assert.equal( "speakers" in ( net.calls[ 1 ]!.body as { scenes: object[] } ).scenes[ 0 ]!, false );
} );

test( "a voice the scene file names itself is shown on its sentence, not blanked", async () => {
  open( fakeApi( spoken( { speaker: "Nova" } ) ).api, fakeWindow().win );
  await flush();
  assert.equal( voice( 0 ).value, "Nova" );
} );

test( "a chosen speaker stays with its sentence through a reload, and is offered when that sentence is gone", async () => {
  await reload( spoken( { text: "One/two." }, { text: "Second." } ) );
  choose( 0, "Maria" );
  await reload( spoken( { text: "Added first." }, { text: "One/two." } ) );
  assert.deepEqual( [ voice( 0 ).value, voice( 1 ).value ], [ "Mr. Radio", "Maria" ] );
  await reload( spoken( { text: "Second." } ) );
  assert.equal( voice( 0 ).value, "Mr. Radio" );
  assert.deepEqual( offered(), [ "You had chosen a speaker for a sentence of the scene s (\"One/two.\"): Maria" ] );
  await reload( spoken( { text: "One/two." } ) );
  all( "explainer-typed-back" )[ 0 ]!.click();
  assert.deepEqual( [ voice( 0 ).value, offered() ], [ "Maria", [] ] );
} );

test( "the switch is off while a job works, and a look leaves the focus on it without changing the tab", async () => {
  const working = { ...spoken( {} ), busy: true, stage: "checking" };
  await reload( working );
  assert.equal( voice( 0 ).disabled, true );
  const two = spoken( {} );
  two.scenes.push( { ...two.scenes[ 0 ]!, name: "t", lines: [ line( { speaker: "Maria", start: 8, end: 10 } ) ] } );
  const { page } = await reload( two, two );
  voice( 0 ).focus();
  ( $( IDS.video ) as HTMLVideoElement ).currentTime = 9;
  $( IDS.video ).dispatchEvent( new Event( "timeupdate" ) );
  assert.equal( tabs()[ 0 ]!.getAttribute( "aria-selected" ), "true" );
  await page.load();
  assert.ok( document.activeElement === voice( 0 ), "the switch has the focus again" );
} );

test( "two sentences with the same words keep their own speaker choices", async () => {
  await reload( spoken( { text: "Why?" }, { text: "Why?" } ) );
  choose( 1, "Maria" );
  await reload( spoken( { text: "Why?" }, { text: "Why?" } ) );
  assert.deepEqual( [ voice( 0 ).value, voice( 1 ).value ], [ "Mr. Radio", "Maria" ] );
} );

// ---- adding, removing and moving sentences

const two = ( over: Partial<RunView> = {} ): RunView => runView( { speakers: SPEAKERS, scenes: [
  { name: "s", quote: "q", ...SETTINGS, lines: [ line( { text: "One.", speaker: "Maria" } ), line( { number: 2, text: "Two.", speaker: "Mr. Radio", start: 6, end: 8 } ) ] } ], ...over } );
const shown  = (): string[] => all( "explainer-box" ).filter( ( one ) => one.closest( "[data-removed]" ) === null ).map( ( one ) => ( one as HTMLTextAreaElement ).value );
const tap    = ( testid: string, index: number ): void => { ( all( testid )[ index ] as HTMLButtonElement ).click(); };
const sentOf = ( call: Call ): { boxes: string[]; speakers: string[]; sources?: Array<number | null> } => ( call.body as { scenes: [ never ] } ).scenes[ 0 ];

test( "a sentence is added under another with its speaker, moved and removed with undo, and Submit sends the order", async () => {
  const net = fakeApi( two(), { job_id: "j", status: "waiting" }, two() );
  const { page } = open( net.api, fakeWindow().win );
  await flush();
  assert.deepEqual( [ ( all( "explainer-up" )[ 0 ] as HTMLButtonElement ).disabled, ( all( "explainer-down" )[ 1 ] as HTMLButtonElement ).disabled ], [ true, true ] );
  tap( "explainer-add", 0 );
  assert.deepEqual( shown(), [ "One.", "", "Two." ] );
  assert.ok( document.activeElement === box( 1 ), "the new box is ready to type in" );
  assert.equal( voice( 1 ).value, "Maria" );
  type( box( 1 ), "Between." );
  choose( 1, "Mr. Radio" );
  tap( "explainer-down", 0 );
  assert.deepEqual( shown(), [ "Between.", "One.", "Two." ] );
  tap( "explainer-up", 2 );
  tap( "explainer-remove", 2 );
  assert.deepEqual( [ shown(), page.isDirty(), tabs()[ 0 ]!.dataset.unsent ], [ [ "Between.", "Two." ], true, "true" ] );
  await page.submit();
  const sent = sentOf( net.calls[ 1 ]! );
  assert.deepEqual( [ sent.boxes, sent.speakers, sent.sources ], [ [ "Between.", "Two." ], [ "Mr. Radio", "Mr. Radio" ], [ null, 2 ] ] );
  assert.deepEqual( [ kept(), backend.length ], [ [], 0 ] );
} );

test( "undoing every change leaves the scene as it was, and no sources are sent", async () => {
  const net = fakeApi( two(), { job_id: "j", status: "waiting" }, two() );
  const { page } = open( net.api, fakeWindow().win );
  await flush();
  tap( "explainer-remove", 0 );
  tap( "explainer-undo", 0 );
  tap( "explainer-add", 1 );
  tap( "explainer-remove", 2 );
  assert.deepEqual( [ shown(), page.isDirty(), backend.length ], [ [ "One.", "Two." ], false, 0 ] );
  await page.submit();
  assert.equal( "sources" in sentOf( net.calls[ 1 ]! ), false );
} );

test( "an added, moved or removed sentence comes back after a reload", async () => {
  await reload( two() );
  tap( "explainer-add", 1 );
  type( box( 2 ), "Last." );
  tap( "explainer-up", 2 );
  tap( "explainer-remove", 0 );
  await reload( two() );
  assert.deepEqual( [ shown(), voice( 1 ).value, all( "explainer-box" ).length ], [ [ "Last.", "Two." ], "Mr. Radio", 3 ] );
} );

test( "when the sentences changed or the scene is gone, an added one is offered instead of placed", async () => {
  for ( const scenes of [ two().scenes.map( ( one ) => ( { ...one, lines: [ line( { text: "Other.", speaker: "Maria" } ) ] } ) ), [ { name: "t", quote: "q", ...SETTINGS, lines: [ line() ] } ] ] ) {
    backend = new InMemoryStorage();
    store   = createStorageServiceForTesting( undefined, backend );
    await reload( two() );
    tap( "explainer-add", 0 );
    type( box( 1 ), "Mine." );
    tap( "explainer-add", 1 );                 // an empty one is let go without an offer
    await reload( two( { scenes } ) );
    assert.equal( shown().includes( "Mine." ), false );
    assert.equal( offered().length, 1 );
    assert.match( offered()[ 0 ]!, /which is no longer there: Mine\./ );
  }
} );

test( "a refusal is shown beside the box the server counted, in the new order, and the buttons are off while frozen", async () => {
  const refused = answer( 422, SUBMIT_URL, { code: "words_refused", message: "No.", refusals: [ { scene: "s", box: 1, message: "Too long." }, { scene: "s", box: 9, message: "Lost." } ] } );
  const net = fakeApi( two( { speakers: undefined } ), refused );
  const { page } = open( net.api, fakeWindow().win );
  await flush();
  tap( "explainer-down", 0 );
  tap( "explainer-add", 1 );
  await page.submit();
  const beside = all( "explainer-box-refusal" ).filter( ( el ) => !el.hidden );
  assert.deepEqual( beside.map( ( el ) => ( el.closest( "[data-testid='explainer-line']" )!.querySelector( "textarea" ) as HTMLTextAreaElement ).value ), [ "Two." ] );
  assert.equal( $( IDS.message ).textContent, "No. Lost." );
  buildPage();
  open( fakeApi( two( { busy: true, stage: "checking" } ) ).api, fakeWindow().win );
  await flush();
  assert.equal( all( "explainer-add" ).every( ( one ) => ( one as HTMLButtonElement ).disabled ), true );
} );

test( "a Submit that saved and could not queue lets the order go", async () => {
  const failed = answer( 502, SUBMIT_URL, { code: "queue_failed", message: "Saved, not queued." } );
  const { page } = await reload( two(), failed, two() );
  tap( "explainer-remove", 0 );
  await page.submit();
  assert.deepEqual( [ backend.length, shown() ], [ 0, [ "One.", "Two." ] ] );
} );

const renamed = (): RunView[ "scenes" ] => two().scenes.map( ( one ) => ( { ...one, lines: one.lines.map( ( held ) => ( { ...held, text: `New ${held.text}` } ) ) } ) );

test( "an added sentence that no longer fits is named as one the person added", async () => {
  await reload( two() );
  tap( "explainer-add", 0 );
  type( box( 1 ), "Mine." );
  await reload( two( { scenes: renamed() } ) );
  assert.deepEqual( offered(), [ "You had typed this for a sentence you added to the scene s, which is no longer there: Mine." ] );
} );

test( "lost removals and moves are said once, and Discard settles them", async () => {
  for ( const change of [ "explainer-remove", "explainer-down" ] ) {
    backend = new InMemoryStorage();
    store   = createStorageServiceForTesting( undefined, backend );
    await reload( two() );
    tap( change, 0 );
    await reload( two( { scenes: renamed() } ) );
    assert.deepEqual( offered(), [ "Your moves and removals in the scene s were not kept, because its sentences changed." ] );
    tap( "explainer-typed-drop", 0 );
    assert.deepEqual( [ offered(), backend.length ], [ [], 0 ] );
  }
} );

// ---- a scene's pause and key point

const setting = ( kind: string, index = 0 ): HTMLInputElement => all( `explainer-${kind}` )[ index ] as HTMLInputElement;
const set     = ( kind: string, value: string ): void => {
  setting( kind ).value = value;
  setting( kind ).dispatchEvent( new Event( "input" ) );
};
const settled = ( over: Record<string, unknown> = {} ): RunView => runView( { scenes: [ { name: "s", quote: "q", ...SETTINGS, ...over, lines: [ line() ] } ] } );
const settingsOf = ( call: Call ): unknown[] => {
  const scene = ( call.body as { scenes: Array<{ pause: unknown; key_point: unknown; key_point_page: unknown }> } ).scenes[ 0 ]!;
  return [ scene.pause, scene.key_point, scene.key_point_page ];
};

test( "a scene shows its pause, key point and place, with the default pause said in the empty box, and Submit sends changes", async () => {
  const net = fakeApi( settled(), { job_id: "j", status: "waiting" }, settled( { pause: 0, key_point: "Wait.", key_point_page: true } ), { job_id: "k", status: "waiting" }, settled() );
  const { page } = open( net.api, fakeWindow().win );
  await flush();
  assert.deepEqual( [ setting( "pause" ).value, setting( "pause" ).placeholder, setting( "point" ).maxLength, setting( "page" ).value ], [ "", "1", 60, "chart" ] );
  set( "pause", "0" );
  set( "point", "Wait." );
  set( "page", "page" );
  assert.deepEqual( [ page.isDirty(), tabs()[ 0 ]!.dataset.unsent, kept() ], [ true, "true", [ "page/s/", "pause/s/", "point/s/" ] ] );
  await page.submit();
  assert.deepEqual( settingsOf( net.calls[ 1 ]! ), [ 0, "Wait.", true ] );
  assert.deepEqual( [ setting( "pause" ).value, setting( "point" ).value, setting( "page" ).value, backend.length ], [ "0", "Wait.", "page", 0 ] );
  await page.submit();
  assert.deepEqual( settingsOf( net.calls[ 3 ]! ), [ 0, "Wait.", true ] );
} );

test( "unsent settings come back after a reload, and one whose scene's setting changed is offered", async () => {
  await reload( settled() );
  set( "pause", "3" );
  set( "point", "Mine." );
  await reload( settled() );
  assert.deepEqual( [ setting( "pause" ).value, setting( "point" ).value ], [ "3", "Mine." ] );
  await reload( settled( { pause: 5 } ) );
  assert.deepEqual( [ setting( "pause" ).value, offered() ], [ "5", [ "You had set the pause of the scene s to: 3" ] ] );
  await reload( runView() );
  assert.match( offered().join( " " ), /the key point of the scene s, which is no longer there, to: Mine\./ );
} );

test( "the settings are off while a job works, and a look leaves the focus and caret in the key point", async () => {
  await reload( { ...settled(), busy: true, stage: "checking" } );
  assert.deepEqual( [ setting( "pause" ).disabled, setting( "point" ).disabled, setting( "page" ).disabled ], [ true, true, true ] );
  const { page } = await reload( settled(), settled(), settled() );
  set( "point", "Half typed" );
  setting( "point" ).focus();
  setting( "point" ).setSelectionRange( 2, 4 );
  await page.load();
  assert.ok( document.activeElement === setting( "point" ) );
  assert.deepEqual( [ setting( "point" ).selectionStart, setting( "point" ).selectionEnd ], [ 2, 4 ] );
  setting( "pause" ).focus();
  await page.load();
  assert.ok( document.activeElement === setting( "pause" ) );
} );

test( "a pause box the browser cannot read holds Submit back and keeps nothing", async () => {
  const net = fakeApi( settled( { pause: 2 } ) );
  const { page } = open( net.api, fakeWindow().win );
  await flush();
  Object.defineProperty( setting( "pause" ), "validity", { value: { badInput: true } } );
  set( "pause", "" );
  assert.equal( backend.length, 0 );
  await page.submit();
  assert.equal( net.calls.length, 1 );
  assert.equal( $( IDS.message ).textContent, "The pause of the scene s is not a number. Type a number from 0 to 10, or empty the box for the default." );
} );

test( "an offer for an emptied pause, an emptied key point or a place names the setting and its value", async () => {
  await reload( settled( { pause: 2, key_point: "Old." } ) );
  set( "pause", "" );
  set( "point", "" );
  set( "page", "page" );
  await reload( settled( { pause: 5, key_point: "Newer.", key_point_page: true } ) );
  await reload( runView() );
  assert.deepEqual( offered().slice( 0, 2 ), [ "You had set the pause of the scene s, which is no longer there, to: the default",
                                             "You had set the key point of the scene s, which is no longer there, to: none" ] );
  await reload( settled( { pause: 2, key_point: "Old." } ) );
  set( "page", "page" );
  await reload( runView() );
  assert.equal( offered().includes( "You had set the key point's place of the scene s, which is no longer there, to: Full page" ), true );
} );

test( "saved settings are forgotten, so a later change by someone else brings no offer", async () => {
  const { page } = await reload( settled(), { job_id: "j", status: "waiting" }, settled( { pause: 9, key_point: "Theirs.", key_point_page: true } ) );
  set( "pause", "3" );
  set( "point", "Mine." );
  set( "page", "page" );
  await page.submit();
  assert.deepEqual( [ backend.length, offered(), setting( "pause" ).value, setting( "point" ).value ], [ 0, [], "9", "Theirs." ] );
} );

// ---- the judge only advises on words a person typed, and it checks key points too

const checked = ( over: Partial<LineView> = {} ) => {
  const { number, written_by, result, fault, reason, acceptance, rests_on, accepted } = line( { number: 2, result: "refused", fault: "adds", reason: "Not there.", rests_on: "k1", ...over } );
  return { number, written_by, result, fault, reason, acceptance, rests_on, accepted };
};
const keyed = ( over: Partial<LineView> = {} ): RunView => settled( { key_point: "Wait.", key_point_check: checked( over ) } );
const keyButtons = (): HTMLButtonElement[] => Array.from( document.querySelectorAll<HTMLButtonElement>( "[data-testid='explainer-key-check'] [data-testid='explainer-accept']" ) );

test( "a doubt about words a person typed offers Keep mine, and Claude's keep Accept this sentence", async () => {
  const at = ( iso: string ): string => iso;
  assert.equal( verdictText( line( { result: "refused", fault: "adds", reason: "Not there.", written_by: "r@x" } ), at ),
                "The checker doubts your words: it says something the explainer does not say. Not there." );
  assert.equal( verdictText( line( { result: "could not check", reason: null, written_by: "r@x" } ), at ), "Not checked." );
  open( fakeApi( runView( { scenes: [ { name: "s", quote: "q", ...SETTINGS, lines: [
    line( { result: "refused", fault: "adds", written_by: "r@x" } ), line( { number: 2, result: "refused", fault: "adds" } ) ] } ] } ) ).api, fakeWindow().win );
  await flush();
  assert.deepEqual( all( "explainer-accept" ).map( ( one ) => one.textContent ), [ "Keep mine", "Accept this sentence" ] );
  assert.deepEqual( all( "explainer-verdict" ).map( ( one ) => one.dataset.result ), [ "doubt", "refused" ] );
  buildPage();
  open( fakeApi( runView( { scenes: [ { name: "s", quote: "q", ...SETTINGS, lines: [ line( { result: "could not check", written_by: "r@x" } ) ] } ] } ) ).api, fakeWindow().win );
  await flush();
  assert.deepEqual( [ all( "explainer-verdict" )[ 0 ]!.dataset.result, all( "explainer-accept" ).length, tabs()[ 0 ]!.dataset.refused ], [ "not checked", 0, "false" ] );
} );

test( "a doubted key point says so under the key point, marks the tab, and Keep mine records it through the Accept door", async () => {
  const net = fakeApi( keyed( { written_by: "r@x" } ), {}, keyed( { written_by: "r@x", accepted: true, acceptance: { by: "r@x", at: "T", rests_on: "k1", fault: "adds" } } ) );
  open( net.api, fakeWindow().win );
  await flush();
  assert.equal( tabs()[ 0 ]!.dataset.refused, "true" );
  assert.equal( keyButtons()[ 0 ]!.textContent, "Keep mine" );
  keyButtons()[ 0 ]!.click();
  await flush();
  assert.deepEqual( net.calls[ 1 ], { method: "POST", path: `${ACCEPT_URL}?id=${RUN}`, body: { scene: "s", line: 2, rests_on: "k1", fault: "adds", reason: "Not there." } } );
  assert.deepEqual( [ keyButtons().length, tabs()[ 0 ]!.dataset.refused ], [ 0, "false" ] );
  assert.match( all( "explainer-key-check" )[ 0 ]!.textContent ?? "", /Accepted by r@x/ );
} );

test( "a key point of Claude's that passed shows a tick and no button, and unsent words turn Keep mine off", async () => {
  open( fakeApi( keyed( { result: "pass", fault: null } ) ).api, fakeWindow().win );
  await flush();
  assert.deepEqual( [ keyButtons().length, all( "explainer-verdict" )[ 1 ]!.dataset.result ], [ 0, "pass" ] );
  buildPage();
  open( fakeApi( keyed( { written_by: "r@x" } ) ).api, fakeWindow().win );
  await flush();
  set( "point", "Changed." );
  assert.equal( keyButtons()[ 0 ]!.disabled, true );
} );

// ---- scenes can be moved and dropped

const three = ( over: Partial<RunView> = {} ): RunView => runView( { scenes: [ "a", "b", "c" ].map( ( name ) => ( { name, quote: "q", ...SETTINGS, lines: [ line( { text: name } ) ] } ) ), ...over } );
const panelsShown = (): string[] => all( "explainer-scene" ).map( ( one ) => one.dataset.scene as string );
const onScene = ( testid: string, scene: string ): void => { ( all( "explainer-scene" ).find( ( one ) => one.dataset.scene === scene )!.querySelector( `[data-testid='${testid}']` ) as HTMLButtonElement ).click(); };
const drag = ( type: string, from: number ): void => { tabs()[ from ]!.dispatchEvent( new Event( type, { bubbles: true, cancelable: true } ) ); };
const sentBody = ( net: ReturnType<typeof fakeApi> ): { scenes: { name: string }[]; dropped: string[] } => net.calls.find( ( one ) => one.method === "POST" )!.body as never;

test( "a scene moves by its buttons or by dragging its tab, and Submit sends the order shown", async () => {
  const net = fakeApi( three(), { job_id: "j", status: "waiting" }, three() );
  const { page } = open( net.api, fakeWindow().win );
  await flush();
  onScene( "explainer-scene-right", "a" );
  assert.deepEqual( panelsShown(), [ "b", "a", "c" ] );
  onScene( "explainer-scene-left", "c" );
  assert.deepEqual( panelsShown(), [ "b", "c", "a" ] );
  drag( "dragover", 0 );
  drag( "drop", 0 );                          // nothing is being dragged
  drag( "dragstart", 2 );
  drag( "dragover", 0 );
  drag( "drop", 0 );
  assert.deepEqual( panelsShown(), [ "a", "b", "c" ] );
  assert.equal( $( IDS.scenes ).dataset.rearranged, undefined );
  drag( "dragstart", 0 );
  drag( "drop", 0 );                          // onto itself
  drag( "dragend", 0 );
  drag( "dragstart", 2 );
  drag( "drop", 0 );
  assert.deepEqual( tabs().map( ( one ) => one.dataset.scene ), [ "c", "a", "b" ] );
  await page.submit();
  assert.deepEqual( [ sentBody( net ).scenes.map( ( one ) => one.name ), sentBody( net ).dropped ], [ [ "c", "a", "b" ], [] ] );
  assert.equal( backend.length, 0 );
} );

test( "a dropped scene can be brought back, the last one cannot be dropped, and Submit names the dropped ones", async () => {
  const net = fakeApi( three(), { job_id: "j", status: "waiting" }, three() );
  const { page } = open( net.api, fakeWindow().win );
  await flush();
  onScene( "explainer-scene-drop", "b" );
  assert.deepEqual( [ tabs()[ 1 ]!.dataset.dropped, tabs()[ 1 ]!.getAttribute( "aria-label" ) ], [ "true", "Scene 2: b, dropped, unsent changes" ] );
  onScene( "explainer-scene-undo", "b" );
  assert.equal( tabs()[ 1 ]!.dataset.dropped, "false" );
  onScene( "explainer-scene-drop", "a" );
  onScene( "explainer-scene-drop", "b" );
  assert.equal( ( all( "explainer-scene" )[ 2 ]!.querySelector( "[data-testid='explainer-scene-drop']" ) as HTMLButtonElement ).disabled, true );
  await page.submit();
  assert.deepEqual( [ sentBody( net ).scenes.map( ( one ) => one.name ), sentBody( net ).dropped ], [ [ "c" ], [ "a", "b" ] ] );
} );

test( "the order and the drops come back after a reload, and changed scenes lose them with a notice", async () => {
  await reload( three() );
  onScene( "explainer-scene-right", "a" );
  onScene( "explainer-scene-drop", "c" );
  await reload( three() );
  assert.deepEqual( [ panelsShown(), all( "explainer-scene" )[ 2 ]!.dataset.dropped ], [ [ "b", "a", "c" ], "true" ] );
  await reload( settled() );
  assert.equal( offered()[ 0 ], "Your moves and drops of scenes no longer fit, because the scenes changed." );
} );

test( "a run that takes no more words neither moves a scene nor drops one", async () => {
  const net = fakeApi( three( { busy: true } ) );
  open( net.api, fakeWindow().win );
  await flush();
  drag( "dragstart", 2 );
  drag( "drop", 0 );
  assert.deepEqual( panelsShown(), [ "a", "b", "c" ] );
  assert.equal( ( all( "explainer-scene" )[ 0 ]!.querySelector( "[data-testid='explainer-scene-drop']" ) as HTMLButtonElement ).disabled, true );
} );

test( "a dragged tab gives the browser the scene's name, without which Firefox starts no drag", async () => {
  open( fakeApi( three() ).api, fakeWindow().win );
  await flush();
  const given: string[][] = [];
  const start = new Event( "dragstart", { bubbles: true } );
  Object.defineProperty( start, "dataTransfer", { value: { setData: ( ...args: string[] ) => { given.push( args ); } } } );
  tabs()[ 1 ]!.dispatchEvent( start );
  assert.deepEqual( given, [ [ "text/plain", "b" ] ] );
} );

test( "a dropped scene's note does not go with the others: it is offered, and the sent ones are forgotten", async () => {
  const left = three( { scenes: three().scenes.slice( 1 ), notes: { texts: { b: "About B." }, answered_by: null } as never } );
  const net = fakeApi( three(), { job_id: null, status: "notes_sent" }, left );
  const { page } = open( net.api, fakeWindow().win );
  await flush();
  [ "About A.", "About B." ].forEach( ( words, at ) => {
    const box = all( "explainer-note" )[ at ] as HTMLTextAreaElement;
    box.value = words;
    box.dispatchEvent( new Event( "input" ) );
  } );
  onScene( "explainer-scene-drop", "a" );
  await page.submit();
  assert.deepEqual( offered().length, 1 );
  assert.match( offered()[ 0 ]!, /scene a, which is no longer there.*About A\./ );
} );

test( "a moved scene is unsent: Narrate waits for it and leaving the page warns", async () => {
  const fake = fakeWindow();
  open( fakeApi( three( { may_narrate: true, why_not: null } ) ).api, fake.win );
  await flush();
  const start = (): HTMLButtonElement => all( "explainer-narrate-start" )[ 0 ] as HTMLButtonElement;
  assert.deepEqual( [ start().disabled, fake.leave().prevented ], [ false, false ] );
  onScene( "explainer-scene-right", "a" );
  assert.deepEqual( [ start().disabled, fake.leave().prevented ], [ true, true ] );
} );

// ---- one scene played from the unsent changes

const DRAWING = { fps: 25, end: 2, font: "<desc>f</desc>", frames: [ { at: 0, svg: '<svg viewBox="0 0 4 4"><text>one</text></svg>' }, { at: 1, svg: '<svg viewBox="0 0 4 4"><text>two</text></svg>' } ],
                  captions: [ { start: 0, end: 0.9, text: "Hello.", speaker: "Maria" } ] };
const playMine = ( at = 0 ): void => { ( all( "explainer-instant-play" )[ at ] as HTMLButtonElement ).click(); };
const stageHtml = (): string => all( "explainer-instant-stage" )[ 0 ]!.innerHTML;
const player = (): HTMLElement => all( "explainer-instant" )[ 0 ]!;

test( "Play my changes sends Submit's body with the scene and plays the drawing by the clock", async ( t ) => {
  let now = 1000;
  t.mock.method( Date, "now", () => now );
  const net = fakeApi( three(), DRAWING );
  const fake = fakeWindow();
  open( net.api, fake.win );
  await flush();
  assert.equal( player().hidden, true );
  type( box( 0 ), "Changed." );
  playMine( 1 );
  await flush();
  const sent = net.calls[ 1 ] as unknown as { path: string; body: { scene: string; scenes: { boxes: string[] }[] } };
  assert.deepEqual( [ sent.path, sent.body.scene, sent.body.scenes[ 0 ]!.boxes ], [ `${FRAMES_URL}?id=${RUN}`, "b", [ "Changed." ] ] );
  assert.deepEqual( [ player().hidden, all( "explainer-instant-caption" )[ 0 ]!.textContent ], [ false, "Maria: Hello." ] );
  assert.match( stageHtml(), /^<svg viewBox="0 0 4 4"><desc>f<\/desc><text>one/ );
  const tick = (): void => { const next = fake.timers.pop()!; assert.equal( next.ms, 40 ); next.callback(); };
  const first = all( "explainer-instant-stage" )[ 0 ]!.firstElementChild;
  now = 1500; tick();
  assert.ok( all( "explainer-instant-stage" )[ 0 ]!.firstElementChild === first, "an unchanged drawing is left alone" );
  now = 2100; tick();
  assert.match( stageHtml(), /two/ );
  assert.equal( all( "explainer-instant-caption" )[ 0 ]!.textContent, "" );
  now = 3100; tick();
  assert.equal( fake.timers.length, 0 );
  ( all( "explainer-instant-again" )[ 0 ] as HTMLButtonElement ).click();
  assert.match( stageHtml(), /one/ );
  ( all( "explainer-instant-close" )[ 0 ] as HTMLButtonElement ).click();
  assert.deepEqual( [ player().hidden, stageHtml() ], [ true, "" ] );
} );

test( "a refused drawing is said beside its sentence, and an unreadable pause asks for none", async () => {
  const refused = answer( 422, FRAMES_URL, { code: "words_refused", message: "The scene cannot be drawn with these changes.", refusals: [ { scene: "a", box: 1, message: "Too long." } ] } );
  const net = fakeApi( three(), refused );
  open( net.api, fakeWindow().win );
  await flush();
  playMine();
  await flush();
  assert.equal( player().hidden, true );
  assert.equal( all( "explainer-box-refusal" )[ 0 ]!.textContent, "Too long." );
  assert.equal( $( IDS.message ).textContent, "The scene cannot be drawn with these changes." );
  Object.defineProperty( setting( "pause" ), "validity", { value: { badInput: true } } );
  playMine();
  await flush();
  assert.equal( net.calls.length, 2 );
} );

test( "only the last drawing asked for is shown, and a run that takes no words draws none", async () => {
  const held: Array<( value: unknown ) => void> = [];
  const failed: Array<( error: unknown ) => void> = [];
  const net = fakeApi( three() );
  net.api.post = ( () => new Promise( ( done, fail ) => { held.push( done ); failed.push( fail ); } ) ) as typeof net.api.post;
  open( net.api, fakeWindow().win );
  await flush();
  playMine(); playMine(); playMine();
  failed[ 0 ]!( new Error( "late" ) );
  held[ 1 ]!( DRAWING );
  await flush();
  assert.deepEqual( [ player().hidden, $( IDS.message ).hidden ], [ true, true ] );
  held[ 2 ]!( DRAWING );
  await flush();
  assert.equal( player().hidden, false );
  buildPage();
  open( fakeApi( three( { busy: true } ) ).api, fakeWindow().win );
  await flush();
  assert.equal( ( all( "explainer-instant-play" )[ 0 ] as HTMLButtonElement ).disabled, true );
} );

// ---- add to the document, and the one list before Narrate

const mixed = ( over: Partial<RunView> = {} ): RunView => runView( { scenes: [
  { name: "a", quote: "q", ...SETTINGS, key_point: "Wait.", key_point_check: checked( { written_by: "r@x" } ), lines: [
    line( { result: "refused", fault: "adds", written_by: "r@x", text: "Mine." } ), line( { number: 2, result: "refused", fault: "adds", reason: null, text: "Claude's." } ) ] } ], ...over } );
const ticks = (): HTMLInputElement[] => all( "explainer-add-doc" ) as HTMLInputElement[];
const tickIt = ( on: boolean ): void => { ticks()[ 0 ]!.checked = on; ticks()[ 0 ]!.dispatchEvent( new Event( "change" ) ); };
const keepAll = (): HTMLButtonElement => all( "explainer-keep-all" )[ 0 ] as HTMLButtonElement;

test( "only a doubted typed sentence can be ticked for the document, the tick survives a reload, and Submit sends it", async () => {
  const net = fakeApi( mixed(), { job_id: null, status: "notes_sent" }, mixed() );
  const first = fakeApi( mixed() );
  open( first.api, fakeWindow().win );
  await flush();
  assert.equal( ticks().length, 1 );
  tickIt( true );
  assert.equal( keepAll().disabled, true );
  tickIt( false );
  assert.equal( keepAll().disabled, false );
  tickIt( true );
  buildPage();
  const { page } = open( net.api, fakeWindow().win );
  await flush();
  assert.equal( ticks()[ 0 ]!.checked, true );
  await page.submit();
  assert.deepEqual( ( net.calls[ 1 ]!.body as { add_to_document: unknown } ).add_to_document, [ { scene: "a", box: 1 } ] );
  assert.equal( ticks()[ 0 ]!.checked, false );
} );

test( "the list holds doubts and Claude's stops, goes to the scene, and Keep all accepts only the typed ones", async () => {
  const net = fakeApi( mixed(), {}, {}, mixed( { scenes: [] } ) );
  open( net.api, fakeWindow().win );
  await flush();
  assert.deepEqual( all( "explainer-doubt-go" ).map( ( one ) => one.textContent ), [ "Scene 1: Mine.", "Scene 1: Claude's.", "Scene 1: Key point: Wait." ] );
  assert.equal( all( "explainer-doubt-accept" ).length, 1 );
  assert.deepEqual( all( "explainer-doubt-why" ).map( ( one ) => one.textContent ), [ "Doubt: ok", "Stops the run: not checked", "Doubt: Not there." ] );
  ( all( "explainer-doubt-go" )[ 0 ] as HTMLButtonElement ).click();
  keepAll().click();
  await flush();
  assert.deepEqual( net.calls.slice( 1, 3 ).map( ( one ) => ( one.body as { line: number } ).line ), [ 1, 2 ] );
  assert.equal( net.calls.filter( ( one ) => one.method === "POST" ).length, 2 );
  assert.equal( $( IDS.doubts ).hidden, true );
} );

test( "a stop is accepted from the list, and a refused Keep all stops and says why", async () => {
  const net = fakeApi( mixed(), {}, mixed(), answer( 409, ACCEPT_URL, { code: "changed", message: "The words changed." } ), mixed() );
  open( net.api, fakeWindow().win );
  await flush();
  ( all( "explainer-doubt-accept" )[ 0 ] as HTMLButtonElement ).click();
  await flush();
  assert.equal( ( net.calls[ 1 ]!.body as { line: number } ).line, 2 );
  keepAll().click();
  await flush();
  assert.equal( net.calls.filter( ( one ) => one.method === "POST" ).length, 2 );
  assert.equal( $( IDS.message ).textContent, "The words changed." );
} );

test( "while the checks run the list says so, is never hidden and the page keeps looking; Keep all waits for unsent words", async () => {
  const fake = fakeWindow();
  open( fakeApi( settled( {} ) , {} ).api, fakeWindow().win );
  await flush();
  assert.equal( $( IDS.doubts ).hidden, true );
  buildPage();
  open( fakeApi( { ...settled(), checks_pending: true } ).api, fake.win );
  await flush();
  assert.deepEqual( [ $( IDS.doubts ).hidden, $( IDS.doubts ).textContent, fake.timers.length ], [ false, "The checks are still running, so more may be listed here.", 1 ] );
  buildPage();
  const net = fakeApi( mixed() );
  open( net.api, fakeWindow().win );
  await flush();
  const held = keepAll();
  type( box( 0 ), "Changed." );
  held.disabled = false;
  held.click();
  await flush();
  assert.equal( net.calls.length, 1 );
} );

// ---- the opening tab

const GREETINGS = [ { speaker: "Maria", text: "Welcome." }, { speaker: "Mr. Radio", text: "Hello." } ];
const carded    = ( over: Partial<RunView> = {} ): RunView => three( { title_card: { heading: "Snooze", lines: [ "Two taps", "One wait" ], topic: "Why two taps." }, greetings: GREETINGS, ...over } );
const openingTab = (): HTMLButtonElement => all( "explainer-tab-opening" )[ 0 ] as HTMLButtonElement;
const field      = ( kind: string ): HTMLTextAreaElement => all( `explainer-${kind}` )[ 0 ] as HTMLTextAreaElement;
const opening    = (): string[] => [ field( "heading" ).value, field( "lines" ).value, field( "topic" ).value ];
const titleSent  = ( net: ReturnType<typeof fakeApi> ): unknown => ( net.calls.find( ( one ) => one.method === "POST" )!.body as { title_card?: unknown } ).title_card;

test( "the opening tab comes before tab 1, shows the card and the greetings, and the first scene is still the one chosen", async () => {
  open( fakeApi( carded() ).api, fakeWindow().win );
  await flush();
  assert.ok( $( IDS.tabs ).firstElementChild === openingTab(), "the opening tab is the first tab" );
  assert.deepEqual( [ openingTab().textContent, openingTab().draggable === true, openingTab().getAttribute( "aria-selected" ), tabs()[ 0 ]!.textContent, chosen() ],
                    [ "Opening", false, "false", "1", [ "a" ] ] );
  assert.deepEqual( opening(), [ "Snooze", "Two taps\nOne wait", "Why two taps." ] );
  assert.deepEqual( all( "explainer-greeting" ).map( ( one ) => one.textContent ), [ "Maria: Welcome.", "Mr. Radio: Hello." ] );
  assert.match( all( "explainer-opening-hint" )[ 0 ]!.textContent!, /no spoken introduction/ );
  openingTab().click();
  assert.deepEqual( [ openingTab().getAttribute( "aria-selected" ), all( "explainer-opening" )[ 0 ]!.hidden, showing() ], [ "true", false, [] ] );
  assert.equal( openingTab().getAttribute( "aria-label" ), "Opening" );
  press( openingTab(), "ArrowRight" );
  assert.deepEqual( chosen(), [ "a" ] );
  // A scene's tab dragged onto the opening's goes nowhere.
  drag( "dragstart", 1 );
  openingTab().dispatchEvent( new Event( "drop", { bubbles: true, cancelable: true } ) );
  assert.deepEqual( panelsShown(), [ "a", "b", "c" ] );
} );

test( "Submit sends the opening only when it was changed, one line under the title per row", async () => {
  const net = fakeApi( carded(), { job_id: "j", status: "waiting" }, carded() );
  const { page } = open( net.api, fakeWindow().win );
  await flush();
  await page.submit();
  assert.equal( titleSent( net ), undefined );

  const changedNet = await reload( carded(), { job_id: "j", status: "waiting" }, carded() );
  type( field( "lines" ), "Three taps\n\nNo wait" );
  type( field( "topic" ), "" );
  assert.deepEqual( [ changedNet.page.isDirty(), openingTab().dataset.unsent, openingTab().getAttribute( "aria-label" ) ], [ true, "true", "Opening, unsent changes" ] );
  await changedNet.page.submit();
  assert.deepEqual( titleSent( changedNet.net ), { heading: "Snooze", lines: [ "Three taps", "No wait" ], topic: "" } );
  assert.equal( backend.length, 0 );
} );

test( "a file with no title card needs a title before anything typed on the opening is sent", async () => {
  const { page, net } = await reload( carded( { title_card: null } ) );
  assert.deepEqual( opening(), [ "", "", "" ] );
  type( field( "topic" ), "Why two taps." );
  await page.submit();
  assert.match( $( IDS.message ).textContent!, /opening needs a title/ );
  assert.deepEqual( [ net.calls.filter( ( one ) => one.method === "POST" ).length, openingTab().getAttribute( "aria-selected" ) ], [ 0, "true" ] );
} );

test( "unsent opening words stay through a refusal and a reload, and become an offer when a new preview changed them", async () => {
  const refused = answer( 422, SUBMIT_URL, { code: "words_refused", message: "Not saved.", refusals: [ { scene: null, box: null, message: "The title is too long." } ] } );
  const { page } = await reload( carded(), refused );
  type( field( "heading" ), "My title" );
  type( field( "topic" ), "My topic." );
  await page.submit();
  assert.deepEqual( [ field( "heading" ).value, field( "topic" ).value ], [ "My title", "My topic." ] );
  await reload( carded() );
  assert.deepEqual( [ field( "heading" ).value, field( "topic" ).value, openingTab().dataset.unsent ], [ "My title", "My topic.", "true" ] );

  await reload( carded( { title_card: { heading: "Claude's title", lines: [], topic: null } } ) );
  assert.deepEqual( opening(), [ "Claude's title", "", "" ] );
  assert.deepEqual( offered(), [ "You had typed this before the words changed: My title", "You had typed this before the words changed: My topic." ] );
  assert.equal( openingTab().dataset.unsent, "true" );
  ( all( "explainer-typed-back" )[ 0 ] as HTMLButtonElement ).click();
  assert.equal( field( "heading" ).value, "My title" );
} );

test( "a run that takes no more words holds the opening's fields read-only", async () => {
  await reload( carded( { busy: true } ) );
  assert.deepEqual( [ "heading", "lines", "topic" ].map( ( kind ) => field( kind ).readOnly ), [ true, true, true ] );
} );

test( "the tabs choose the opening only when there is no scene", () => {
  const strip = document.createElement( "div" );
  document.body.append( strip );
  const tabSet = createSceneTabs( document, strip, () => {} );
  const panel  = document.createElement( "section" );
  document.body.append( panel );
  tabSet.render( [ { name: "", panel, note: panel } ] );
  assert.equal( strip.firstElementChild!.getAttribute( "aria-selected" ), "true" );
  tabSet.render( [] );
  assert.equal( strip.childElementCount, 0 );
} );

// ---- stop to listen: a changed pause on a narrated video

const relistenable = ( over: Partial<RunView> = {} ): RunView => carded( { can_relisten: true, narrated: true, may_narrate: false, ...over } );
const hear         = (): HTMLButtonElement => $( IDS.relisten ) as HTMLButtonElement;
const pauseOf      = ( scene: string ): HTMLInputElement => all( "explainer-pause" ).find( ( one ) => one.dataset.scene === scene ) as HTMLInputElement;
const setPause     = ( scene: string, seconds: string ): void => { pauseOf( scene ).value = seconds; pauseOf( scene ).dispatchEvent( new Event( "input" ) ); };
const posts        = ( net: ReturnType<typeof fakeApi> ): Call[] => net.calls.filter( ( one ) => one.method === "POST" );

test( "Hear the new pause is offered only on a run that can relisten, and only when nothing but pauses is unsent", async () => {
  const without = await reload( carded( { narrated: true } ) );
  setPause( "a", "3" );
  assert.equal( hear().hidden, true );
  await without.page.relisten();
  assert.equal( posts( without.net ).length, 0 );

  await reload( relistenable() );
  assert.equal( hear().hidden, false, "a pause typed before a reload is still unsent" );
  setPause( "a", "" );
  assert.equal( hear().hidden, true );
  setPause( "a", "3" );
  assert.deepEqual( [ hear().hidden, hear().disabled ], [ false, false ] );
  for ( const [ other, back ] of [ [ box( 0 ), box( 0 ).value ], [ note( 0 ), "" ], [ field( "topic" ), "Why two taps." ] ] as Array<[ HTMLTextAreaElement, string ]> ) {
    type( other, "Changed." );
    assert.equal( hear().hidden, true, other.dataset.testid );
    type( other, back );
    assert.equal( hear().hidden, false, other.dataset.testid );
  }
  ( all( "explainer-scene-right" )[ 0 ] as HTMLButtonElement ).click();
  assert.equal( hear().hidden, true );
} );

test( "Hear the new pause sends only the changed pauses, an emptied one as null, and never touches the words", async () => {
  const withPause = relistenable();
  withPause.scenes[ 1 ]!.pause = 2;
  const { page, net } = await reload( withPause, { job_id: "j", status: "waiting", queue_position: 1 }, relistenable( { stage: "relistening", busy: true } ) );
  setPause( "a", "2.5" );
  setPause( "b", "" );
  hear().click();
  await flush();
  assert.deepEqual( posts( net ).map( ( one ) => [ one.path.split( "?" )[ 0 ], one.body ] ), [ [ RELISTEN_URL, { scenes_sha256: SHA, pauses: { a: 2.5, b: null } } ] ] );
  assert.equal( $( IDS.message ).hidden, true );
  assert.equal( $( IDS.stage ).textContent, "Drawing the narrated video again with your new pause. No speech is bought." );
  assert.equal( held().live[ "pause/a/" ], undefined );
  await page.relisten();   // nothing is unsent now, so nothing more leaves the page
  assert.equal( posts( net ).length, 1 );
} );

test( "a relisten the queue did not take can be pressed again, and stays offered after a reload", async () => {
  const words  = "The pauses were saved, but the narration could not be queued. Press Hear the new pause again.";
  const saved  = relistenable( { narrated: false, stage: "failed" } );
  saved.scenes[ 0 ]!.pause = 4;
  const { net } = await reload( relistenable(), answer( 502, RELISTEN_URL, { code: "queue_failed", message: words } ), saved,
                               { job_id: "j", status: "waiting", queue_position: 1 }, saved );
  setPause( "a", "4" );
  hear().click();
  await flush();
  assert.deepEqual( [ $( IDS.message ).textContent, pauseOf( "a" ).value, hear().hidden, hear().disabled ], [ words, "4", false, false ] );
  hear().click();
  await flush();
  assert.deepEqual( posts( net )[ 1 ]!.body, { scenes_sha256: SHA, pauses: {} } );
  await reload( saved );
  assert.equal( hear().hidden, false );
  type( box( 0 ), "Changed." );
  assert.equal( hear().hidden, true );
} );

test( "a refused relisten says the server's sentence and keeps the typed pause", async () => {
  const refused = answer( 409, RELISTEN_URL, { code: "would_buy", message: "Some speech would have to be bought, so nothing was changed." } );
  const { net } = await reload( relistenable(), refused );
  setPause( "a", "4" );
  hear().click();
  await flush();
  assert.equal( $( IDS.message ).textContent, "Some speech would have to be bought, so nothing was changed." );
  assert.deepEqual( [ pauseOf( "a" ).value, hear().hidden, hear().disabled, posts( net ).length ], [ "4", false, false, 1 ] );
} );

test( "a half-typed pause beside a changed one holds the relisten back", async () => {
  const { net } = await reload( relistenable() );
  setPause( "a", "4" );
  Object.defineProperty( pauseOf( "b" ), "validity", { value: { badInput: true }, configurable: true } );
  hear().click();
  await flush();
  assert.match( $( IDS.message ).textContent!, /The pause of the scene b is not a number/ );
  assert.equal( posts( net ).length, 0 );
} );

// ---- the live progress of a run ----

const step = ( over: Partial<Progress> = {} ): Progress => ( { job: "preview", step: "drawing", words: "Drawing scene 12 of 14.", n: 12, of: 14, early: false, ...over } );
const live = ( progress: Progress | null, over: Partial<RunView> = {} ): RunView =>
  runView( { stage: "drawing", busy: true, working: true, progress, elapsed_seconds: 125, work_started: true, seconds: null, video: null, ...over } );
const panel = (): HTMLElement => $( IDS.progress );
const texts = ( testid: string ): string[] => all( testid ).map( ( one ) => one.textContent ?? "" );

test( "durationWords gives seconds, and minutes from a minute on", () => {
  assert.deepEqual( [ durationWords( 0 ), durationWords( 59.4 ), durationWords( 60 ), durationWords( 215.2 ) ], [ "0 s", "59 s", "1 min 0 s", "3 min 35 s" ] );
} );

test( "progressSteps lists a preview's steps, puts the checks last for an early drawing, and knows the narration's", () => {
  assert.deepEqual( progressSteps( step() ).map( ( one ) => one.step ), [ "waiting", "checking", "timing", "drawing", "joining" ] );
  const early = progressSteps( step( { early: true } ) );
  assert.deepEqual( [ early.map( ( one ) => one.step ), early.at( -1 )!.name ], [ [ "waiting", "timing", "drawing", "joining", "checking" ], "Finishing the checks" ] );
  for ( const job of [ "narration", "relisten" ] ) assert.deepEqual( progressSteps( step( { job } ) ).map( ( one ) => one.step ), [ "waiting", "speech", "drawing", "joining" ] );
} );

test( "isLive is true while a job holds the run, a narration waits, or the checks still run", () => {
  assert.deepEqual( [ runView(), runView( { busy: true } ), runView( { working: true } ), runView( { checks_pending: true } ) ].map( isLive ), [ false, true, true, true ] );
} );

test( "while a run draws, the panel shows the step, the bar, the time so far and what is still to come", async () => {
  open( fakeApi( live( step() ) ).api, fakeWindow().win );
  await flush();
  assert.equal( panel().hidden, false );
  assert.equal( panel().dataset.state, "working" );
  assert.deepEqual( texts( "explainer-progress-head" ), [ "Drawing scene 12 of 14." ] );
  const bar = all( "explainer-progress-bar" )[ 0 ] as HTMLProgressElement;
  assert.deepEqual( [ bar.value, bar.max ], [ 12, 14 ] );
  assert.deepEqual( texts( "explainer-progress-time" ), [ "Elapsed 2 min 5 s." ] );
  assert.deepEqual( all( "explainer-progress-step" ).map( ( one ) => one.dataset.state ), [ "done", "done", "done", "now", "todo" ] );
  assert.deepEqual( texts( "explainer-progress-left" ), [ "Still to come: joining the video." ] );
  assert.equal( all( "explainer-progress-picture" ).length, 0 );
} );

test( "a step with no count has a bar with no value, and the last step has nothing still to come", async () => {
  open( fakeApi( live( step( { step: "joining", words: "Joining the video.", n: null, of: null } ), { elapsed_seconds: null } ) ).api, fakeWindow().win );
  await flush();
  assert.equal( ( all( "explainer-progress-bar" )[ 0 ] as HTMLProgressElement ).hasAttribute( "value" ), false );
  assert.equal( all( "explainer-progress-time" ).length, 0 );
  assert.equal( all( "explainer-progress-left" ).length, 0 );
  buildPage();
  open( fakeApi( live( step( { of: null } ) ) ).api, fakeWindow().win );
  await flush();
  assert.equal( ( all( "explainer-progress-bar" )[ 0 ] as HTMLProgressElement ).hasAttribute( "value" ), false );
} );

test( "a working run that records no step says where it stands, with no list of steps", async () => {
  open( fakeApi( runView( { stage: "checking", busy: true } ) ).api, fakeWindow().win );
  await flush();
  assert.deepEqual( texts( "explainer-progress-head" ), [ "Checking the quotes and the narration." ] );
  assert.equal( all( "explainer-progress-steps" ).length, 0 );
} );

test( "a picture that is ready while the checks run is said", async () => {
  open( fakeApi( live( step( { step: "checking", words: "The preview can be watched. The checks are still running.", n: null, of: null, early: true } ), { stage: "ready", checks_pending: true } ) ).api, fakeWindow().win );
  await flush();
  assert.deepEqual( texts( "explainer-progress-picture" ), [ "The picture is ready to watch below. The checks are still running." ] );
} );

test( "a timed look that moves only the step redraws the panel and leaves the boxes alone", async () => {
  const net = fakeApi( live( step() ), live( step( { words: "Drawing scene 13 of 14.", n: 13 } ), { elapsed_seconds: 128 } ), live( null, { title: "Another title" } ) );
  const { win, timers } = fakeWindow();
  open( net.api, win );
  await flush();
  const box = all( "explainer-box" )[ 0 ];
  timers[ 0 ]!.callback();
  await flush();
  assert.equal( all( "explainer-box" )[ 0 ], box, "the same box, so a person keeps their place in it" );
  assert.deepEqual( texts( "explainer-progress-head" ), [ "Drawing scene 13 of 14." ] );
  timers[ 1 ]!.callback();
  await flush();
  assert.notEqual( all( "explainer-box" )[ 0 ], box, "a change of anything else draws the page again" );
} );

const done = ( over: Partial<RunView> = {} ): RunView => runView( { work_started: true, changed_sentences: 12, seconds: 215, ...over } );

test( "outcome says the length, the changed sentences and the doubts of a ready preview", () => {
  assert.deepEqual( outcome( done() ), { state: "ready", lines: [ "Your new preview is ready.", "It runs 3 min 35 s.", "12 of your sentences changed.", "The checker has 1 doubt." ] } );
  assert.deepEqual( outcome( done( { changed_sentences: 0, scenes: [] } ) )!.lines.slice( 2 ), [ "None of your sentences changed.", "The checker has no doubts." ] );
  assert.deepEqual( outcome( done( { changed_sentences: null } ) )!.lines, [ "The preview is ready.", "It runs 3 min 35 s.", "The checker has 1 doubt." ] );
  const point = { number: 3, written_by: null, result: "refused", fault: "adds", reason: "r", acceptance: null, rests_on: "r9", accepted: false };
  const two   = done();
  two.scenes[ 0 ]!.key_point_check = point;
  assert.equal( countDoubts( two ), 2 );
  assert.equal( outcome( two )!.lines.at( -1 ), "The checker has 2 doubts." );
} );

test( "outcome of a narrated video gives its length when the sentences are timed", () => {
  const narrated = done( { narrated: true } );
  assert.deepEqual( outcome( narrated )!.lines, [ "Your narrated video is ready.", "The checker has 1 doubt." ] );
  narrated.scenes[ 1 ]!.lines[ 0 ]!.narrated_end = 200;
  assert.deepEqual( outcome( narrated )!.lines.slice( 0, 2 ), [ "Your narrated video is ready.", "It runs about 3 min 20 s." ] );
} );

test( "outcome says a failure with its cause, and is silent where there is nothing to say", () => {
  assert.deepEqual( outcome( done( { stage: "failed", stopped_because: "the drawing broke" } ) ), { state: "failed", lines: [ "This run failed: the drawing broke." ] } );
  assert.deepEqual( outcome( done( { stopped_because: "the narration failed: no voice" } ) ), { state: "failed", lines: [ "It failed: the narration failed: no voice." ] } );
  assert.deepEqual( outcome( done( { checks_unfinished: true } ) ), { state: "stopped", lines: [ "The preview is drawn, but its checks did not finish. Press Submit to run them again." ] } );
  assert.equal( outcome( done( { stage: "refused", stopped_because: "scene a-tap line 2" } ) )!.lines[ 1 ], "scene a-tap line 2" );
  assert.equal( outcome( done( { stage: "refused" } ) )!.lines[ 1 ], "" );
  assert.equal( outcome( done( { stage: "cancelled" } ) )!.state, "stopped" );
  assert.equal( outcome( done( { work_started: false } ) ), null );
  assert.equal( outcome( runView() ), null, "a run made before these fields" );
  assert.equal( outcome( done( { notes: sentNotes() } ) ), null );
  assert.equal( outcome( done( { seconds: null } ) ), null, "saved words with no preview yet" );
} );

test( "the finished panel leads to the doubts, and a run with none offers no way there", async () => {
  open( fakeApi( done() ).api, fakeWindow().win );
  await flush();
  assert.equal( panel().dataset.state, "ready" );
  assert.deepEqual( texts( "explainer-progress-head" ), [ "Your new preview is ready." ] );
  assert.deepEqual( texts( "explainer-progress-line" ), [ "It runs 3 min 35 s.", "12 of your sentences changed.", "The checker has 1 doubt." ] );
  let scrolled = 0;
  $( IDS.doubts ).scrollIntoView = () => { scrolled += 1; };
  all( "explainer-progress-go" )[ 0 ]!.dispatchEvent( new Event( "click" ) );
  assert.equal( scrolled, 1 );
  assert.ok( document.activeElement === $( IDS.doubts ).querySelector( "button" ), "the press takes the person to the first doubt" );
  buildPage();
  open( fakeApi( done( { scenes: [] } ) ).api, fakeWindow().win );
  await flush();
  assert.equal( all( "explainer-progress-go" ).length, 0 );
} );

test( "a failure is shown in the panel as a failure, and an old run shows no panel", async () => {
  open( fakeApi( done( { stage: "failed", stopped_because: "the drawing broke" } ) ).api, fakeWindow().win );
  await flush();
  assert.equal( panel().dataset.state, "failed" );
  assert.equal( all( "explainer-progress-go" ).length, 0 );
  buildPage();
  open( fakeApi( runView() ).api, fakeWindow().win );
  await flush();
  assert.equal( panel().hidden, true );
  assert.equal( panel().dataset.state, undefined );
} );

test( "the panel goes from working to finished as the timed look sees the run end", async () => {
  const net = fakeApi( live( step() ), done() );
  const { win, timers } = fakeWindow();
  open( net.api, win );
  await flush();
  assert.equal( panel().dataset.state, "working" );
  timers[ 0 ]!.callback();
  await flush();
  assert.equal( panel().dataset.state, "ready" );
  assert.equal( timers.length, 1, "nothing left to follow" );
} );

const noteOn  = ( words: string ): void => { const box = all( "explainer-note" )[ 0 ] as HTMLTextAreaElement; box.value = words; box.dispatchEvent( new Event( "input" ) ); };
const tickFirst = ( on: boolean ): void => { const tick = all( "explainer-add-doc" )[ 0 ] as HTMLInputElement; tick.checked = on; tick.dispatchEvent( new Event( "change" ) ); };
const doubted = (): RunView => { const view = runView(); view.scenes[ 0 ]!.lines[ 1 ]!.written_by = "rick@example.com"; return view; };

test( "before the press, Submit says whether a ticked line goes beside the preview or a note holds it back", async () => {
  open( fakeApi( doubted() ).api, fakeWindow().win );
  await flush();
  const note = (): [ boolean, string ] => [ $( IDS.submitNote ).hidden, $( IDS.submitNote ).textContent ?? "" ];
  assert.deepEqual( note(), [ true, "" ] );
  tickFirst( true );
  assert.deepEqual( note(), [ false, FOR_CLAUDE_WORDS ] );
  assert.equal( all( "explainer-add-said" )[ 0 ]!.hidden, false );
  noteOn( "Move the arrow." );
  assert.deepEqual( note(), [ false, FOR_NOTES_WORDS ] );
  noteOn( "  " );
  tickFirst( false );
  assert.deepEqual( note(), [ true, "" ] );
  assert.equal( all( "explainer-add-said" )[ 0 ]!.hidden, true );
} );

for ( const [ told, words ] of [ [ true, TOLD_WORDS ], [ false, UNTOLD_WORDS ] ] as const ) {
  test( `after a Submit with lines for Claude the page says whether the message went (${told})`, async () => {
    const net = fakeApi( doubted(), { job_id: "px-1", status: "waiting", told_claude: told }, runView( { stage: "queued", busy: true } ) );
    open( net.api, fakeWindow().win );
    await flush();
    tickFirst( true );
    ( $( IDS.submit ) as HTMLButtonElement ).click();
    await flush();
    assert.equal( $( IDS.message ).textContent, words );
  } );
}

test( "notes that were sent but not announced say both", async () => {
  const net = fakeApi( runView(), { job_id: null, status: "notes_sent", told_claude: false }, runView( { notes: sentNotes() } ) );
  open( net.api, fakeWindow().win );
  await flush();
  noteOn( "Move the arrow." );
  ( $( IDS.submit ) as HTMLButtonElement ).click();
  await flush();
  assert.equal( $( IDS.message ).textContent, `Your words and notes are saved. ${UNTOLD_WORDS}` );
} );
