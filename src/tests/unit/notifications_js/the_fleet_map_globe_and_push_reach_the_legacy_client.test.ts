// Legacy notifications.js — the fleet map's globe button and its push frame.
//
// What is real: the strip markup cut from notifications.html, the class loaded from notifications.js,
// `handleQueueMessage`, the globe click handler, `_fleetMap`, `_fleetMapRequest` and shared/fleet-map.js.
// What is stubbed: `authedFetch`. Whether the CSS shows the globe on an empty bar needs a real browser.
//
// Run via:
//   npx tsx --test src/tests/unit/notifications_js/the_fleet_map_globe_and_push_reach_the_legacy_client.test.ts

import { test, before, beforeEach } from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";
import { dirname, resolve } from "node:path";
import vm from "node:vm";

import { GlobalRegistrator } from "@happy-dom/global-registrator";

import * as fleetMapModule from "../../../lupin_app/static/js/shared/fleet-map.js";

const HERE             = dirname( fileURLToPath( import.meta.url ) );
const STATIC           = resolve( HERE, "../../../lupin_app/static" );
const NOTIFICATIONS_JS = resolve( STATIC, "js/notifications.js" );
const FIXTURE          = JSON.parse( readFileSync( resolve( HERE, "../shared/fixtures/fleet_map_snapshot.json" ), "utf8" ) );

before( () => {
  if ( typeof globalThis.document === "undefined" ) GlobalRegistrator.register();
  const fullSource = readFileSync( NOTIFICATIONS_JS, "utf8" );
  const initIdx    = fullSource.indexOf( "// Initialize when DOM is ready" );
  assert.ok( initIdx > 0, "bottom-of-file init marker must be found" );
  vm.runInThisContext(
    fullSource.slice( 0, initIdx ) + "\n;globalThis.NotificationsUI = NotificationsUI;",
    { filename: NOTIFICATIONS_JS }
  );
} );

// The page's own strip, with zero senders: `hidden` is as the page ships it.
function pageStrip(): Element {
  const page = new DOMParser().parseFromString( readFileSync( resolve( STATIC, "html/notifications.html" ), "utf8" ), "text/html" );
  return page.querySelector( "#cc-session-strip" )!;
}

beforeEach( () => {
  document.body.innerHTML = pageStrip().outerHTML;
  fleetMapModule.publishOnWindow( window );
} );

function makeUI( answer: { ok: boolean; status: number } = { ok : true, status : 200 } ): any {
  const Ctor = ( globalThis as Record<string, unknown> ).NotificationsUI as { prototype: object };
  const ui   = Object.create( Ctor.prototype ) as any;
  ui.log      = (): void => {};
  ui.error    = (): void => {};
  ui.wsDiag   = (): void => {};
  ui.authToken      = "";
  ui.queueSessionId = "q";
  ui.audioSessionId = "a";
  ui.fetched  = [] as string[];
  ui.authedFetch = async ( url: string, options: { method: string } ) => {
    ui.fetched.push( `${options.method} ${url}` );
    return { ...answer, json : async () => structuredClone( FIXTURE ) };
  };
  return ui;
}

const settle = (): Promise<void> => new Promise( ( r ) => setImmediate( r ) );
const frame  = ( seat: object ): { data: string } => ( { data : JSON.stringify( { type : "fleet_report_update", timestamp : "t", seat } ) } );

test( "the globe is on the focus bar while the bar has no sender icons", () => {
  const strip = document.querySelector( "#cc-session-strip" )!;
  assert.equal( strip.hasAttribute( "hidden" ), true );
  assert.equal( strip.querySelector( "#cc-strip-icons" )!.children.length, 0 );
  const globe = strip.querySelector( "#cc-strip-toggles > #fleet-map-globe-btn" )!;
  assert.equal( globe.getAttribute( "data-testid" ), "fleet-map-globe-btn" );
  assert.equal( globe.classList.contains( "fleet-map-globe" ), true );
} );

test( "a click on the globe opens the overlay on the body and reads the map with this client's fetch", async () => {
  const ui = makeUI();
  document.addEventListener( "click", ( ev ) => ui._handleFleetMapGlobeClick( ev ), { once : true } );
  document.querySelector<HTMLButtonElement>( "#fleet-map-globe-btn" )!.disabled = false;
  document.querySelector<HTMLElement>( "#fleet-map-globe-btn" )!.click();
  await settle();
  assert.deepEqual( ui.fetched, [ "GET /api/fleet/map" ] );
  const overlay = document.querySelector( '[data-testid="fleet-map-overlay"]' )!;
  assert.ok( overlay.parentElement === document.body, "overlay.parentElement is not document.body" );
  assert.equal( overlay.querySelectorAll( '[data-testid="fleet-map-card"]' ).length, 3 );
  ui._fleetMapInstance.close();
} );

for ( const fails of [ false, true ] ) test( `the globe answers a click during start-up, and reads the map once sign-in ${fails ? "has thrown" : "is done"}`, async () => {
  const proto = ( globalThis as any ).NotificationsUI.prototype;
  const real  = { setupAuthentication : proto.setupAuthentication, authedFetch : proto.authedFetch };
  const fetched: string[] = [];
  const added: Array<[ string, EventListener ]> = [];
  let signIn: () => void = () => {};
  let failSignIn: ( e: Error ) => void = () => {};
  // The constructor builds two caches that other scripts on the page define.
  const g = globalThis as any;
  g.TTSAudioCache      = class {};
  g.JobCompletionCache = class {};
  // Start-up stops at authentication, so every later step is still to come.
  proto.setupAuthentication = () => new Promise<void>( ( resolve, reject ) => { signIn = resolve; failSignIn = reject; } );
  proto.authedFetch = async ( url: string ) => { fetched.push( url ); return { ok : true, status : 200, json : async () => structuredClone( FIXTURE ) }; };
  try {
    assert.equal( document.querySelector<HTMLButtonElement>( "#fleet-map-globe-btn" )!.disabled, true, "the page ships it disabled" );
    // The constructor's document listeners would outlive this test, so they are recorded and removed.
    const add = document.addEventListener.bind( document );
    document.addEventListener = ( ( type: string, fn: EventListener, opts?: boolean ) => { added.push( [ type, fn ] ); add( type, fn, opts ); } ) as typeof document.addEventListener;
    const ui = new ( globalThis as any ).NotificationsUI();
    document.addEventListener = add;
    const globe = document.querySelector<HTMLButtonElement>( "#fleet-map-globe-btn" )!;
    assert.equal( globe.disabled, false );
    globe.click();
    await settle();
    assert.equal( document.querySelectorAll( '[data-testid="fleet-map-overlay"]' ).length, 1 );
    assert.deepEqual( fetched, [] );
    // Stall start-up after authentication, so only the success path can release the map.
    ui.initializeFilterUI = () => {};
    ui.createAudioContext = () => new Promise( () => {} );
    ui.error = () => {};
    ui.updateStatus = () => {};
    if ( fails ) failSignIn( new Error( "client config" ) );
    else signIn();
    await settle();
    await settle();
    assert.deepEqual( fetched, [ "/api/fleet/map" ] );
    assert.equal( document.querySelectorAll( '[data-testid="fleet-map-card"]' ).length, 3 );
    ui._fleetMapInstance.close();
  } finally {
    Object.assign( proto, real );
    for ( const [ type, fn ] of added ) document.removeEventListener( type, fn );
    delete g.TTSAudioCache;
    delete g.JobCompletionCache;
  }
} );

test( "a click anywhere else opens nothing", () => {
  const ui = makeUI();
  ui._handleFleetMapGlobeClick( { target : document.body } );
  assert.ok( document.querySelector( '[data-testid="fleet-map-overlay"]' ) === null, "document.querySelector is not null" );
} );

test( "a fleet_report_update frame repaints a card of the open overlay", async () => {
  const ui = makeUI();
  ui.handleQueueMessage( frame( { session_id : "early", persona : "early" } ) );
  ui._handleFleetMapGlobeClick( { target : document.querySelector( "#fleet-map-globe-btn" ) } );
  await settle();
  ui.handleQueueMessage( frame( { ...FIXTURE.seats[ 2 ], headline : "Back now." } ) );
  assert.match( document.querySelector( '[data-testid="fleet-map-overlay"]' )!.textContent!, /Back now\./ );
  assert.ok( document.querySelector( '.fleet-map-card[data-session-id="early"]' ) === null, "document.querySelector is not null" );
  assert.ok( ui._fleetMap() === ui._fleetMapInstance, "ui._fleetMap is not ui._fleetMapInstance" );
  ui._fleetMapInstance.close();
} );

test( "a refused read rejects, so the overlay shows its error", async () => {
  const ui = makeUI( { ok : false, status : 500 } );
  await assert.rejects( ui._fleetMapRequest( "GET", "/api/fleet/map" ), { message : "HTTP 500", status : 500 } );
} );

test( "a read the server never answers is given up after ten seconds", async () => {
  const real  = AbortSignal.timeout;
  const abort = new AbortController();
  let waited  = 0;
  AbortSignal.timeout = ( ms: number ) => { waited = ms; return abort.signal; };
  try {
    const ui = makeUI();
    ui.authedFetch = ( _url: string, options: { signal: AbortSignal } ) => new Promise( ( _ok, no ) => {
      options.signal.addEventListener( "abort", () => no( new Error( "aborted" ) ) );
    } );
    const request = ui._fleetMapRequest( "GET", "/api/fleet/map" );
    await settle();
    abort.abort();
    await assert.rejects( request, /aborted/ );
    assert.equal( waited, 10_000 );
  } finally {
    AbortSignal.timeout = real;
  }
} );

test( "a missing module is reported and opens nothing", () => {
  delete ( window as any ).LUPIN_FLEET_MAP;
  const ui     = makeUI();
  const logged: unknown[] = [];
  const real   = console.error;
  console.error = ( ...args: unknown[] ): void => { logged.push( args[ 0 ] ); };
  try {
    ui._handleFleetMapGlobeClick( { target : document.querySelector( "#fleet-map-globe-btn" ) } );
  } finally {
    console.error = real;
  }
  assert.match( String( logged[ 0 ] ), /fleet-map\.js did not load/ );
  assert.ok( document.querySelector( '[data-testid="fleet-map-overlay"]' ) === null, "document.querySelector is not null" );
} );

test( "the queue socket subscribes to the push and the audio socket does not", () => {
  const ui = makeUI();
  assert.ok( ui._buildQueueAuthMessage().subscribed_events.includes( "fleet_report_update" ) );
  assert.ok( !ui._buildAudioAuthMessage().subscribed_events.includes( "fleet_report_update" ) );
} );

test( "the message pop-up sends with this client's fetch as the signed-in user, and dictates with its mic", async () => {
  const blocked = structuredClone( FIXTURE );
  blocked.seats[ 0 ].waiting_on_user = true;
  blocked.seats[ 0 ].questions       = [ { text : "t", expired : false, row : null, source : "hold", ask : "Waiting on you: cheech has paused until you answer", title : null } ];
  const ui = makeUI();
  ui.currentUserEmail = "rick@example.test";
  const filed: any[] = [];
  ui.senderGroups                 = new Map();
  ui.getLocalTimeDisplay          = () => "12:00";
  ui.addNotificationToSenderGroup = ( n: unknown, isResponse: boolean ) => { filed.push( [ n, isResponse ] ); };
  ui.authedFetch = async ( url: string, options: { method: string } ) => {
    ui.fetched.push( `${options.method} ${url}` );
    return { ok : true, status : 200, json : async () => url === "/api/fleet/map" ? structuredClone( blocked ) : { delivered : true } };
  };
  const notes: string[] = [];
  ui.recordingManager = {
    activeRecording : null as null | { contextId: string },
    isRecording     : () => false,
    isProcessing    : () => false,
    startRecording  : async ( contextId: string, _button: Element, input: Element ) => {
      ui.recordingManager.activeRecording = { contextId };
      notes.push( `start ${contextId} ${input.tagName}` );
    },
    cancelRecording : () => { ui.recordingManager.activeRecording = null; notes.push( "cancel" ); },
  };
  const $ = ( id: string ): HTMLElement => document.querySelector<HTMLElement>( `[data-testid="${id}"]` )!;
  ui._handleFleetMapGlobeClick( { target : document.querySelector( "#fleet-map-globe-btn" ) } );
  await settle();
  $( "fleet-map-message-btn" ).click();
  $( "fleet-map-message-mic-btn" ).click();
  await settle();
  document.dispatchEvent( new KeyboardEvent( "keydown", { key : "Escape" } ) );
  assert.deepEqual( notes, [ "start fleet-map-message-text TEXTAREA", "cancel" ] );
  ui.recordingManager.activeRecording = { contextId : "somebody-else" };
  assert.equal( ui._fleetMapMessaging().cancelDictation(), false );
  ui.recordingManager.activeRecording = null;
  assert.equal( ui._fleetMapMessaging().cancelDictation(), false );
  $( "fleet-map-message-send-btn" ).click();
  await settle();
  const sent = new URL( ui.fetched[ 1 ].replace( "POST ", "" ), "http://x" );
  assert.equal( sent.pathname, "/api/notify" );
  assert.equal( sent.searchParams.get( "sender_id" ), "rick@example.test" );
  ui._fleetMapInstance.close();
  assert.equal( filed.length, 1, "the delivered message was not added to the history" );
  assert.equal( filed[ 0 ][ 1 ], true );
  assert.match( filed[ 0 ][ 0 ].sender_id, /^claude\.code@.+\.deepily\.ai#.{8}$/ );
} );
