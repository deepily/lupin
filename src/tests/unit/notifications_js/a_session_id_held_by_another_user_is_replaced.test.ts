// The legacy page takes a new session id when another user holds the one it has.
//
// The server closes such a socket with 4005 and no auth_error, because the token is good. The page
// keeps the user signed in, forgets the refused id, asks for another one and connects with the
// normal backoff. A server that refuses every id ends in the banner, never in a loop.
//
// These tests drive the page's own socket code (connectWebSockets, ws-channel.js and the banner)
// against a fake server that holds some ids for somebody else.
//
// Run: npx tsx --test src/tests/unit/notifications_js/a_session_id_held_by_another_user_is_replaced.test.ts

import { test, before, beforeEach, afterEach, mock } from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";
import { dirname, resolve } from "node:path";
import vm from "node:vm";

import { GlobalRegistrator } from "@happy-dom/global-registrator";

const HERE      = dirname( fileURLToPath( import.meta.url ) );
const JS_FOLDER = resolve( HERE, "../../../lupin_app/static/js" );
const QUEUE_KEY = "notifications_queue_session_id";
const AUDIO_KEY = "notifications_audio_session_id";

type Listener = ( event: unknown ) => void;

interface Channel { state: string; manualRetry: () => void; revive: () => void; destroy: () => void }

type PageUI = Record<string, unknown> & {
  queueChannel      : Channel;
  audioChannel      : Channel;
  queueSessionId    : string;
  audioSessionId    : string;
  connectWebSockets : () => Promise<void>;
};

let sockets       : FakeSocket[] = [];
let held          : ( id: string ) => boolean = () => false;
let issued        = 0;
let issue         : () => Promise<unknown>;
let refreshes     = 0;
let loginVisits   = 0;
let banners       : unknown[] = [];
let createChannel : unknown;
let page          : PageUI;

class FakeSocket {
  readyState = 0;
  onopen    : Listener | null = null;
  onmessage : Listener | null = null;
  onclose   : Listener | null = null;
  onerror   : Listener | null = null;
  constructor( readonly url: string ) { sockets.push( this ); }
  get kind(): string { return this.url.split( "/" ).at( -2 )!; }
  get id(): string   { return this.url.split( "/" ).at( -1 )!; }
  send(): void {}
  close(): void { this.readyState = 3; }

  /** Open, take the sign-in and answer it as the server does for this id. */
  serve(): void {
    this.readyState = 1;
    this.onopen?.( {} );
    if ( held( this.id ) ) {
      this.readyState = 3;
      this.onclose?.( { code: 4005, reason: "session_id_in_use" } );
    } else {
      this.onmessage?.( { data: JSON.stringify( { type: "auth_success", user_id: "u1" } ) } );
    }
  }
}

before( async () => {
  if ( typeof globalThis.document === "undefined" ) GlobalRegistrator.register();
  const source  = readFileSync( resolve( JS_FOLDER, "notifications.js" ), "utf8" );
  const initIdx = source.indexOf( "// Initialize when DOM is ready" );
  assert.ok( initIdx > 0, "bottom-of-file init marker must be found" );
  vm.runInThisContext( source.slice( 0, initIdx ) + "\n;globalThis.NotificationsUI = NotificationsUI;", { filename: "notifications.js" } );
  createChannel = ( await import( resolve( JS_FOLDER, "ws-channel.js" ) ) ).createChannel;
} );

beforeEach( async () => {
  mock.timers.enable( { apis: [ "setTimeout" ] } );
  sockets     = [];
  banners     = [];
  issued      = 0;
  refreshes   = 0;
  loginVisits = 0;
  issue       = async () => ( { ok: true, status: 200, json: async () => ( { session_id: `new id ${ ++issued }` } ) } );
  ( globalThis as Record<string, unknown> ).fetch = ( url: string ): Promise<unknown> => {
    assert.equal( url, "/api/get-session-id" );
    return issue();
  };
  localStorage.setItem( QUEUE_KEY, "their queue" );
  localStorage.setItem( AUDIO_KEY, "my audio" );
  held = ( id ) => id === "their queue";

  const Ctor = ( globalThis as Record<string, unknown> ).NotificationsUI as { prototype: object };
  page       = Object.create( Ctor.prototype ) as PageUI;
  for ( const name of [ "log", "error", "wsDiag", "updateStatus", "updateElement", "loadInitialData", "_surfaceMissedNotifications" ] ) {
    page[ name ] = (): void => {};
  }
  page.notificationState    = {};
  page.QUEUE_SESSION_KEY    = QUEUE_KEY;
  page.AUDIO_SESSION_KEY    = AUDIO_KEY;
  page.FALLBACK_ORIGIN      = {};
  page.ensureValidToken     = async (): Promise<void> => {};
  page.getAuthHeader        = (): string => "Bearer t";
  page.refreshAccessToken   = async (): Promise<boolean> => { refreshes += 1; return true; };
  page.handleAuthFailure    = (): void => { loginVisits += 1; };
  page._renderCircuitBanner = ( reason: string, code: number | null ): void => { banners.push( [ reason, code ] ); };
  page._createChannel       = ( opts: object ): unknown =>
    ( createChannel as ( o: object ) => unknown )( { ...opts, WebSocketCtor: FakeSocket } );
  ( page._wireCircuitBanner as () => void )();
  await page.connectWebSockets();
} );

afterEach( () => {
  page.queueChannel.destroy();
  page.audioChannel.destroy();
  page._showCircuitBanner = (): void => {};   // the page's window listener outlives the test
  mock.timers.reset();
  localStorage.clear();
} );

/** Let pending promises run without moving the clock. */
async function settle(): Promise<void> { for ( let i = 0; i < 30; i++ ) await Promise.resolve(); }

/** Serve every socket the page opens while the clock runs for a number of seconds. */
async function run( seconds: number ): Promise<void> {
  for ( let tick = 0; tick <= seconds; tick++ ) {
    for ( const socket of sockets ) if ( socket.readyState === 0 ) socket.serve();
    await settle();
    mock.timers.tick( 1_000 );
  }
}

const opened = ( kind: string ): string[] => sockets.filter( ( s ) => s.kind === kind ).map( ( s ) => s.id );

test("the page connects again under a new id, and the user stays signed in", async () => {
  await run( 10 );

  assert.deepEqual( opened( "queue" ), [ "their queue", "new id 1" ] );
  assert.deepEqual( opened( "audio" ), [ "my audio" ], "the other socket is left alone" );
  assert.equal( page.queueChannel.state, "CONNECTED" );
  assert.deepEqual( [ page.queueSessionId, localStorage.getItem( QUEUE_KEY ) ], [ "new id 1", "new id 1" ] );
  assert.deepEqual( [ refreshes, loginVisits, banners ], [ 0, 0, [] ] );
});

test("the audio socket gets a new id of its own", async () => {
  held = ( id ) => id === "my audio";
  await run( 10 );

  assert.deepEqual( opened( "audio" ), [ "my audio", "new id 1" ] );
  assert.deepEqual( [ page.audioSessionId, localStorage.getItem( AUDIO_KEY ) ], [ "new id 1", "new id 1" ] );
  assert.deepEqual( opened( "queue" ), [ "their queue" ] );
});

test("an id another tab has stored meanwhile is used instead of asking for one more", async () => {
  localStorage.setItem( QUEUE_KEY, "the other tab's" );
  await run( 10 );

  assert.deepEqual( opened( "queue" ), [ "their queue", "the other tab's" ] );
  assert.equal( issued, 0 );
});

test("no answer to the request for an id: the page tries again with the backoff", async () => {
  const answer = issue;
  issue = async () => { issue = answer; throw new TypeError( "Failed to fetch" ); };
  await run( 20 );

  assert.deepEqual( opened( "queue" ), [ "their queue", "their queue", "new id 1" ] );
  assert.equal( page.queueChannel.state, "CONNECTED" );
  assert.deepEqual( [ loginVisits, banners ], [ 0, [] ] );
});

test("a server that refuses every id ends in the banner, at the pace of the backoff", async () => {
  held = ( id ) => id !== "my audio";
  await run( 3 );
  assert.ok( opened( "queue" ).length <= 4, `${ opened( "queue" ).length } sockets in three seconds` );
  await run( 1_200 );

  assert.equal( page.queueChannel.state, "OPEN_CIRCUIT" );
  assert.deepEqual( banners, [ [ "budget-exhausted", null ] ] );
  assert.equal( opened( "queue" ).length, 20 );
  assert.deepEqual( [ refreshes, loginVisits ], [ 0, 0 ] );

  held = () => false;
  page.queueChannel.manualRetry();
  await run( 5 );
  assert.equal( page.queueChannel.state, "CONNECTED", "Retry now still works" );
});

/** Refuse the queue's id and hold its new one back until the returned function is called. */
async function refuseQueueAndHoldTheNewId(): Promise<() => Promise<void>> {
  let deliver: () => void = () => {};
  const answer = issue;
  issue = () => new Promise( ( done ) => { deliver = () => done( answer() ); } );
  sockets[ 0 ]!.serve();
  await settle();
  return async () => { deliver(); await settle(); };
}

test("the other socket signing in meanwhile does not send the refused id again", async () => {
  const deliver = await refuseQueueAndHoldTheNewId();
  sockets[ 1 ]!.serve();                       // audio signs in, which revives a queue that gave up
  assert.deepEqual( opened( "queue" ), [ "their queue" ] );
  await deliver();
  await run( 5 );

  assert.deepEqual( opened( "queue" ), [ "their queue", "new id 1" ] );
  assert.equal( page.queueChannel.state, "CONNECTED" );
});

test("a retry on the old id that succeeds meanwhile gives way to the new id", async () => {
  const deliver = await refuseQueueAndHoldTheNewId();
  held = () => false;                          // the other user has left
  page.queueChannel.manualRetry();
  sockets.at( -1 )!.serve();
  assert.equal( page.queueChannel.state, "CONNECTED" );
  await deliver();
  await run( 5 );

  assert.deepEqual( opened( "queue" ), [ "their queue", "their queue", "new id 1" ] );
  assert.equal( page.queueSessionId, sockets.at( -1 )!.id, "the page and its socket name the same id" );
  assert.equal( page.queueChannel.state, "CONNECTED" );
});

test("a page that closed its socket while the id was on its way opens nothing", async () => {
  let deliver: () => void = () => {};
  const answer = issue;
  issue = () => new Promise( ( done ) => { deliver = () => done( answer() ); } );
  sockets[ 0 ]!.serve();
  await settle();
  page.queueChannel.destroy();
  const channel = page.queueChannel;
  ( page as Record<string, unknown> ).queueChannel = null;
  deliver();
  await settle();
  mock.timers.tick( 60_000 );

  assert.deepEqual( opened( "queue" ), [ "their queue" ] );
  page.queueChannel = channel;
});
