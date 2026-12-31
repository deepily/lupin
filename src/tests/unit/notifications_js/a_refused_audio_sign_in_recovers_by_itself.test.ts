// The legacy page signs its audio socket in again when the server refuses its token.
//
// The audio socket stays open after `auth_error` and has no owner, so the server refuses
// speech for it. These tests drive the page's own socket code (connectWebSockets,
// ws-channel.js and the two message handlers) against a fake server that refuses the
// expired token. The audio server leaves a refused socket open; the queue server closes it
// with code 4001, as websocket.py does.
//
// A refresh that gets no verdict on the refresh token (a 5xx, a timeout, no connection) keeps the
// user signed in, and the sockets try again with the normal backoff. Only a 401 signs the user out.
//
// Run: npx tsx --test src/tests/unit/notifications_js/a_refused_audio_sign_in_recovers_by_itself.test.ts

import { test, before, beforeEach, afterEach, mock } from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";
import { dirname, resolve } from "node:path";
import vm from "node:vm";

import { GlobalRegistrator } from "@happy-dom/global-registrator";

const HERE         = dirname( fileURLToPath( import.meta.url ) );
const JS_FOLDER    = resolve( HERE, "../../../lupin_app/static/js" );
const expiredToken = "expired-token";
const freshToken   = "fresh-token";

type Listener = ( event: unknown ) => void;

interface Channel { state: string; attempts: number; connect: () => void; close: () => void; destroy: () => void }

type PageUI = Record<string, unknown> & {
  queueChannel         : Channel;
  audioChannel         : Channel;
  connectWebSockets    : () => Promise<void>;
  setupAuthentication  : () => Promise<void>;
  ensureValidToken     : () => Promise<void>;
  refreshAccessToken   : () => Promise<boolean | null>;
};

interface Answer { ok: boolean; status: number; json: () => Promise<unknown> }

const refreshed : Answer = {
  ok: true, status: 200, json: async () => ( { tokens: { access_token: freshToken, refresh_token: "r2" } } ),
};
const refusal = ( status: number ): Answer => ( { ok: false, status, json: async () => ( {} ) } );

// What the page can get instead of a verdict on the refresh token.
const NO_VERDICT: Record<string, () => Promise<Answer>> = {
  "a 503"         : async () => refusal( 503 ),
  "a 500"         : async () => refusal( 500 ),
  "a timeout"     : async () => { throw new DOMException( "The operation timed out.", "TimeoutError" ); },
  "no connection" : async () => { throw new TypeError( "Failed to fetch" ); },
};

let sockets       : FakeSocket[] = [];
let refreshes     = 0;
let loginVisits   = 0;
let answerRefresh : ( answer?: Promise<Answer> ) => void = () => {};
let banners       : unknown[] = [];
let signedIn      : Set<FakeSocket> = new Set();
let createChannel : unknown;
let pages         : PageUI[] = [];

class FakeSocket {
  readyState = 0;
  onopen    : Listener | null = null;
  onmessage : Listener | null = null;
  onclose   : Listener | null = null;
  onerror   : Listener | null = null;
  token     : string | null = null;

  constructor( readonly url: string ) { sockets.push( this ); }

  get isAudio(): boolean { return this.url.includes( "/ws/audio/" ); }
  open(): void { this.readyState = 1; this.onopen?.( {} ); }
  send( data: string ): void { this.token = ( JSON.parse( data ) as { token: string } ).token; }
  close(): void { this.readyState = 3; }

  /** Answer the sign-in as the server does for this socket and token. */
  answer(): void {
    if ( this.token === freshToken ) {
      this.onmessage?.( { data: JSON.stringify( { type: "auth_success", user_id: "u1" } ) } );
      return;
    }
    this.onmessage?.( { data: JSON.stringify( { type: "auth_error", message: "Token has expired" } ) } );
    if ( !this.isAudio && this.readyState === 1 ) {
      this.readyState = 3;
      this.onclose?.( { code: 4001 } );
    }
  }
}

before( async () => {
  if ( typeof globalThis.document === "undefined" ) GlobalRegistrator.register();
  const source  = readFileSync( resolve( JS_FOLDER, "notifications.js" ), "utf8" );
  const initIdx = source.indexOf( "// Initialize when DOM is ready" );
  assert.ok( initIdx > 0, "bottom-of-file init marker must be found" );
  vm.runInThisContext(
    source.slice( 0, initIdx ) + "\n;globalThis.NotificationsUI = NotificationsUI;",
    { filename: "notifications.js" }
  );
  createChannel = ( await import( resolve( JS_FOLDER, "ws-channel.js" ) ) ).createChannel;
} );

beforeEach( () => {
  sockets     = [];
  refreshes   = 0;
  loginVisits = 0;
  banners     = [];
  signedIn    = new Set();
  mock.method( AbortSignal, "timeout", ( ms: number ) => Object.assign( new AbortController().signal, { ms } ) );
  ( globalThis as Record<string, unknown> ).fetch = ( url: string ): Promise<unknown> => {
    assert.equal( url, "/auth/refresh" );
    refreshes += 1;
    return new Promise( ( done ) => {
      answerRefresh = ( answer = Promise.resolve( refreshed ) ): void => done( answer );
    } );
  };
  localStorage.setItem( "lupin_refresh_token", "r1" );
} );

afterEach( () => {
  mock.timers.reset();
  mock.restoreAll();
  for ( const page of pages.splice( 0 ) ) {
    page.queueChannel.destroy();
    page.audioChannel.destroy();
    page._showCircuitBanner = (): void => {};   // the page's window listener outlives the test
  }
} );

/** A page whose token expired, with both sockets open and their sign-ins sent. */
async function pageWithBothSocketsOpen(): Promise<{ ui: PageUI; queue: FakeSocket; audio: FakeSocket }> {
  const Ctor = ( globalThis as Record<string, unknown> ).NotificationsUI as { prototype: object };
  const ui   = Object.create( Ctor.prototype ) as PageUI;
  for ( const name of [ "log", "error", "wsDiag", "updateStatus", "updateElement", "loadInitialData", "_surfaceMissedNotifications" ] ) {
    ui[ name ] = (): void => {};
  }
  ui.notificationState    = {};
  ui.authRefreshAttempted = false;
  ui.authToken            = expiredToken;
  ui.getOrCreateSessionId = async ( kind: string ): Promise<string> => `${ kind } session`;
  ui.handleAuthFailure    = (): void => { loginVisits += 1; };
  ui._renderCircuitBanner = ( reason: string, code: number | null ): void => { banners.push( [ reason, code ] ); };
  ui._hideCircuitBanner   = (): void => { banners = []; };
  ( ui._wireCircuitBanner as () => void )();
  ui._createChannel       = ( opts: object ): unknown =>
    ( createChannel as ( o: object ) => unknown )( { ...opts, WebSocketCtor: FakeSocket } );
  await ui.connectWebSockets();
  pages.push( ui );
  for ( const socket of sockets ) socket.open();
  const audio = sockets.find( ( s ) => s.isAudio )!;
  const queue = sockets.find( ( s ) => !s.isAudio )!;
  assert.equal( audio.token, expiredToken );
  return { ui, queue, audio };
}

/** Let the refresh answer arrive, then open and answer every socket the page opened for it. */
async function finishRefresh(): Promise<void> {
  const before = sockets.length;
  answerRefresh();
  await new Promise( ( r ) => setTimeout( r, 0 ) );
  for ( const socket of sockets.slice( before ) ) { socket.open(); socket.answer(); }
}

test("a refused audio socket is replaced and signed in as soon as the token refresh answers", async () => {
  const { ui, queue, audio } = await pageWithBothSocketsOpen();
  queue.token = freshToken;
  queue.answer();
  audio.answer();
  assert.equal( refreshes, 1 );
  assert.equal( ui.audioChannel.state, "AUTHENTICATING" );

  await finishRefresh();

  const opened = sockets.filter( ( s ) => s.isAudio );
  assert.deepEqual( opened.map( ( s ) => s.token ), [ expiredToken, freshToken ] );
  assert.equal( audio.readyState, 3, "the refused socket is closed" );
  assert.equal( ui.audioChannel.state, "CONNECTED" );
  assert.equal( ui.audioWsConnected, true );
  assert.equal( sockets.filter( ( s ) => !s.isAudio ).length, 1, "the signed-in queue socket is left alone" );
  assert.equal( loginVisits, 0 );
});

for ( const first of [ "queue", "audio" ] as const ) {
  test(`both sockets refused, the ${ first } one first: one refresh signs both in, with no login page`, async () => {
    const { ui, queue, audio } = await pageWithBothSocketsOpen();
    const order = first === "queue" ? [ queue, audio ] : [ audio, queue ];
    for ( const socket of order ) socket.answer();

    await finishRefresh();

    assert.equal( loginVisits, 0, "the refresh token is good, so nobody is sent to log in" );
    assert.equal( refreshes, 1 );
    assert.equal( ui.audioChannel.state, "CONNECTED" );
    assert.equal( ui.queueChannel.state, "CONNECTED" );
  });
}

/** Let pending promises run without moving the clock. */
async function settle(): Promise<void> {
  for ( let i = 0; i < 20; i++ ) await Promise.resolve();
}

for ( const [ name, answer ] of Object.entries( NO_VERDICT ) ) {
  test(`${ name } to the refresh keeps the user signed in, and both sockets come back after a backoff`, async () => {
    mock.timers.enable( { apis: [ "setTimeout" ] } );
    const { ui, queue, audio } = await pageWithBothSocketsOpen();
    queue.answer();
    audio.answer();
    answerRefresh( answer() );
    await settle();

    assert.equal( loginVisits, 0 );
    assert.equal( localStorage.getItem( "lupin_refresh_token" ), "r1" );
    assert.deepEqual( [ ui.queueChannel.state, ui.audioChannel.state ], [ "BACKOFF", "BACKOFF" ] );
    assert.equal( sockets.length, 2, "nothing reconnects before the backoff has passed" );
    assert.deepEqual( banners, [], "nobody is told to log in again" );

    mock.timers.tick( 30_000 );
    const opened = sockets.slice( 2 );
    assert.deepEqual( opened.map( ( s ) => s.isAudio ).sort(), [ false, true ] );
    for ( const socket of opened ) { socket.open(); socket.answer(); }
    assert.equal( refreshes, 2, "the new sockets are refused, so the page asks again, once" );
    answerRefresh();
    await settle();
    for ( const socket of sockets.slice( 4 ) ) { socket.open(); socket.answer(); }

    assert.deepEqual( [ ui.queueChannel.state, ui.audioChannel.state ], [ "CONNECTED", "CONNECTED" ] );
    assert.equal( loginVisits, 0 );
  });
}

test("a refresh with no verdict leaves alone a socket closed on purpose and one that is signed in", async () => {
  mock.timers.enable( { apis: [ "setTimeout" ] } );
  for ( const left of [ "DISCONNECTED", "CONNECTED" ] ) {
    const { ui, queue, audio } = await pageWithBothSocketsOpen();
    if ( left === "CONNECTED" ) { queue.token = freshToken; queue.answer(); }
    audio.answer();
    if ( left === "DISCONNECTED" ) ui.queueChannel.close();
    answerRefresh( Promise.resolve( refusal( 503 ) ) );
    await settle();

    assert.deepEqual( [ ui.queueChannel.state, ui.audioChannel.state ], [ left, "BACKOFF" ] );
    sockets = [];
  }
});

test("a 401 to the refresh goes to the login page", async () => {
  const { queue } = await pageWithBothSocketsOpen();
  queue.answer();
  answerRefresh( Promise.resolve( refusal( 401 ) ) );
  await settle();

  assert.equal( loginVisits, 1 );
  assert.equal( sockets.length, 2 );
});

test("a page with no refresh token goes to the login page without asking the server", async () => {
  const { queue } = await pageWithBothSocketsOpen();
  localStorage.removeItem( "lupin_refresh_token" );
  queue.answer();
  await settle();

  assert.deepEqual( [ loginVisits, refreshes ], [ 1, 0 ] );
});

for ( const [ name, answer, shown ] of [
  [ "a 401", async () => refusal( 401 ), [ [ "auth-permanent", 4001 ] ] ],
  [ "a 503", async () => refusal( 503 ), [] ],
] as const ) {
  test(`the queue socket closed with 4001 and nothing said before it: ${ name } shows ${ shown.length } banner`, async () => {
    const { ui, queue } = await pageWithBothSocketsOpen();
    queue.readyState = 3;
    queue.onclose?.( { code: 4001 } );
    answerRefresh( answer() );
    await settle();

    assert.deepEqual( banners, shown );
    assert.equal( ui.queueChannel.state, shown.length ? "OPEN_CIRCUIT" : "BACKOFF" );
    assert.equal( loginVisits, 0 );
  });
}

test("a sign-in refused after every good refresh: one refresh per opened socket, at the pace of the backoff", async () => {
  mock.timers.enable( { apis: [ "setTimeout" ] } );
  const { ui } = await pageWithBothSocketsOpen();
  const serve = async (): Promise<void> => {
    for ( let i = 0; i < sockets.length; i++ ) {       // the list grows while a fast server answers it
      const socket = sockets[ i ]!;
      if ( socket.readyState === 0 ) socket.open();
      if ( socket.readyState !== 1 || socket.token === null ) continue;
      socket.token = "refused";
      socket.answer();
      socket.token = null;
      answerRefresh();
      await settle();
      if ( sockets.length > 200 ) return;
    }
  };
  await serve();
  for ( let ms = 0; ms < 2_000; ms += 100 ) { mock.timers.tick( 100 ); await serve(); }

  assert.ok( refreshes >= 2, "it does try again" );
  assert.ok( refreshes <= 5, `${ refreshes } refreshes in two seconds` );
  assert.ok( refreshes <= sockets.length, `${ refreshes } refreshes for ${ sockets.length } sockets` );

  for ( let i = 0; i < 60; i++ ) { mock.timers.tick( 30_000 ); await serve(); }
  assert.deepEqual( [ ui.queueChannel.state, ui.audioChannel.state ], [ "OPEN_CIRCUIT", "OPEN_CIRCUIT" ], "it gives up in the end" );
  assert.ok( refreshes <= sockets.length );
  const spent = refreshes;
  mock.timers.tick( 600_000 );
  assert.equal( refreshes, spent );
  assert.equal( loginVisits, 0 );
});

for ( const refused of [ "queue", "audio" ] as const ) {
  test(`after a good sign-in the next refusal of the ${ refused } socket is answered at once again`, async () => {
    mock.timers.enable( { apis: [ "setTimeout" ] } );
    const { ui, queue, audio } = await pageWithBothSocketsOpen();
    const [ good, bad ] = refused === "queue" ? [ audio, queue ] : [ queue, audio ];
    const channel       = refused === "queue" ? ui.queueChannel : ui.audioChannel;
    const refuseNext    = async ( socket: FakeSocket ): Promise<FakeSocket> => {
      const before = sockets.length;
      socket.answer();
      answerRefresh();
      await settle();
      assert.equal( sockets.length, before + 1, "the socket is replaced with no backoff" );
      const next = sockets.at( -1 )!;
      next.open();
      next.answer();
      assert.equal( channel.state, "CONNECTED" );
      return next;
    };
    good.token = freshToken;
    good.answer();
    const second = await refuseNext( bad );

    second.readyState = 3;
    second.onclose?.( { code: 1006 } );
    assert.equal( channel.state, "BACKOFF" );
    ui.authToken = expiredToken;
    mock.timers.tick( 2_000 );
    const third = sockets.at( -1 )!;
    third.open();
    await refuseNext( third );

    assert.equal( refreshes, 2 );
  });
}

/** A token that is past its expiry, with the claims the page reads. */
function pastToken(): string {
  return `h.${ btoa( JSON.stringify( { exp: 1, email: "a@b.c", roles: [ "user" ] } ) ) }.s`;
}

for ( const [ name, answer ] of Object.entries( { ...NO_VERDICT, "a 401": async () => refusal( 401 ) } ) ) {
  const visits = name === "a 401" ? 1 : 0;

  test(`an expired token when the page opens: ${ name } to the refresh makes ${ visits } login visits`, async () => {
    const { ui } = await pageWithBothSocketsOpen();
    localStorage.setItem( "lupin_access_token", pastToken() );
    for ( const later of [ "fetchClientConfig", "startTokenRefreshMonitor", "startWebSocketHealthMonitor", "startCcConsoleButtonObserver",
                           "refreshCcConsoleRoster", "refreshPokeMute", "loadAgentSelect", "loadCurrentMode" ] ) {
      ui[ later ] = async (): Promise<void> => {};
    }
    const started = ui.setupAuthentication();
    answerRefresh( answer() );
    await started;

    assert.equal( loginVisits, visits );
    if ( visits === 0 ) {
      assert.equal( ui.authToken, pastToken(), "the page starts with the token it has" );
      assert.equal( ui.currentUserEmail, "a@b.c" );
    }
  });

  test(`an expired token before an API call: ${ name } to the refresh makes ${ visits } login visits`, async () => {
    const { ui } = await pageWithBothSocketsOpen();
    ui.authToken = pastToken();
    const call = ui.ensureValidToken();
    answerRefresh( answer() );

    await assert.rejects( call, /Token refresh failed/ );
    assert.equal( loginVisits, visits );
  });
}

test("the refresh request gives up after 30 seconds, so a silent server cannot hold the sockets", async () => {
  const { ui } = await pageWithBothSocketsOpen();
  let signal: { ms?: number } = {};
  ( globalThis as Record<string, unknown> ).fetch = async ( _url: string, init: { signal: { ms?: number } } ) => {
    signal = init.signal;
    return refreshed;
  };

  assert.equal( await ui.refreshAccessToken(), true );
  assert.equal( signal.ms, 30_000 );
});

/** The newest socket of one kind. */
function latest( kind: "queue" | "audio" ): FakeSocket {
  return sockets.filter( ( s ) => s.isAudio === ( kind === "audio" ) ).at( -1 )!;
}

/** Drop one socket after another until the channel has used up its tries. */
function useUpTheTries( ui: PageUI, kind: "queue" | "audio" ): void {
  const channel = kind === "queue" ? ui.queueChannel : ui.audioChannel;
  for ( let i = 0; i < 30 && channel.state !== "OPEN_CIRCUIT"; i++ ) {
    const socket = latest( kind );
    if ( socket.readyState === 0 ) socket.open();
    socket.readyState = 3;
    socket.onclose?.( { code: 1006 } );
    mock.timers.tick( 30_000 );
  }
  assert.equal( channel.state, "OPEN_CIRCUIT" );
}

for ( const [ back, stopped ] of [ [ "queue", "audio" ], [ "audio", "queue" ] ] as const ) {
  test(`the ${ back } socket signs in after the ${ stopped } one gave up: it brings the ${ stopped } one back`, async () => {
    mock.timers.enable( { apis: [ "setTimeout" ] } );
    const { ui } = await pageWithBothSocketsOpen();
    useUpTheTries( ui, stopped );
    assert.deepEqual( banners, [ [ "budget-exhausted", null ] ] );
    ui.authToken = freshToken;
    const before = sockets.length;

    latest( back ).token = freshToken;
    latest( back ).answer();
    assert.equal( sockets.length, before + 1 );
    latest( stopped ).open();
    latest( stopped ).answer();

    assert.deepEqual( [ ui.queueChannel.state, ui.audioChannel.state ], [ "CONNECTED", "CONNECTED" ] );
    assert.equal( sockets.length, before + 1, "the socket that was signed in is left alone" );
    assert.deepEqual( banners, [] );
  });
}

test("both sockets gave up: the banner stays and nothing reconnects", async () => {
  mock.timers.enable( { apis: [ "setTimeout" ] } );
  const { ui } = await pageWithBothSocketsOpen();
  useUpTheTries( ui, "queue" );
  useUpTheTries( ui, "audio" );
  const before = sockets.length;
  mock.timers.tick( 3_600_000 );

  assert.equal( sockets.length, before );
  assert.equal( banners.length, 2 );
});

test("a socket that is refused every time is brought back once per sign-in of the other, not without end", async () => {
  mock.timers.enable( { apis: [ "setTimeout" ] } );
  const { ui, queue } = await pageWithBothSocketsOpen();
  useUpTheTries( ui, "audio" );
  const before = sockets.length;
  queue.token = freshToken;
  queue.answer();
  for ( let second = 0; second < 1_200; second++ ) {
    const audio = latest( "audio" );
    if ( audio.readyState === 0 ) {
      audio.open();
      audio.token = "refused";
      audio.answer();
      answerRefresh();
      await settle();
    }
    mock.timers.tick( 1_000 );
  }

  assert.ok( sockets.length > before, "it was brought back" );
  assert.ok( sockets.length - before <= 21, `${ sockets.length - before } sockets` );
  assert.deepEqual( [ ui.queueChannel.state, ui.audioChannel.state ], [ "CONNECTED", "OPEN_CIRCUIT" ] );
  assert.equal( latest( "queue" ), queue, "the queue socket is left alone" );
  assert.equal( banners.length, 1, "the banner comes back when the audio gives up again" );
});

test("a server that allows one session per user closes the other socket at each sign-in: the two do not chase each other", async () => {
  mock.timers.enable( { apis: [ "setTimeout" ] } );
  const { ui } = await pageWithBothSocketsOpen();
  ui.authToken = freshToken;
  latest( "queue" ).token = latest( "audio" ).token = freshToken;
  for ( let i = 0; i < 20; i++ ) {
    const signingIn = sockets.find( ( s ) => s.readyState === 0 || ( s.readyState === 1 && s.onmessage !== null && !signedIn.has( s ) ) );
    if ( !signingIn ) break;
    if ( signingIn.readyState === 0 ) signingIn.open();
    signedIn.add( signingIn );
    const other = latest( signingIn.isAudio ? "queue" : "audio" );
    if ( other.readyState === 1 ) { other.readyState = 3; other.onclose?.( { code: 4002 } ); }
    signingIn.answer();
  }

  assert.equal( sockets.length, 2, "a socket the server closed with 4002 stays closed" );
});
