// The shared fleet map overlay, driven against a fixture in the server's card shape.
//
// shared/*.js is not in the c8 denominator of run-typescript-tests.sh, so measure it directly:
//   npx c8 --all=false --include=src/lupin_app/static/js/shared/fleet-map.js npx tsx --test src/tests/unit/shared/fleet_map.test.ts

import { test, before, beforeEach } from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { GlobalRegistrator } from "@happy-dom/global-registrator";

import {
  FLEET_MAP_PATH,
  FLEET_MAP_REFRESH_PATH,
  FLEET_REPORTS_PATH,
  DEFAULT_MESSAGE,
  applySeatUpdate,
  isManager,
  messagePath,
  createFleetMap,
  headerState,
  orderSeats,
  publishOnWindow,
  seatSenderIds,
  snapshotFromReports,
} from "../../../lupin_app/static/js/shared/fleet-map.js";
import * as approveLinks from "../../../lupin_app/static/js/shared/approve-link.js";

const FIXTURE = JSON.parse( readFileSync( new URL( "./fixtures/fleet_map_snapshot.json", import.meta.url ), "utf8" ) );
const CHEECH   = "11111111-1111-4111-8111-111111111111";
const TIBERIUS = "22222222-2222-4222-8222-222222222222";
const POCHOLO  = "33333333-3333-4333-8333-333333333333";

before( () => {
  if ( typeof globalThis.document === "undefined" ) GlobalRegistrator.register();
} );
// A map left open keeps its key listeners on the document, so each test closes the last one's.
const live: Array<{ close: () => void }> = [];
beforeEach( () => {
  for ( const map of live.splice( 0 ) ) map.close();
  document.body.replaceChildren();
} );

const snapshot = (): any => structuredClone( FIXTURE );
const settle   = (): Promise<void> => new Promise( ( resolve ) => setImmediate( resolve ) );
const $        = ( testid: string ): HTMLElement => document.querySelector<HTMLElement>( `[data-testid="${testid}"]` )!;
const all      = ( testid: string ): HTMLElement[] => [ ...document.querySelectorAll<HTMLElement>( `[data-testid="${testid}"]` ) ];
const cardOf   = ( id: string ): HTMLElement => document.querySelector<HTMLElement>( `.fleet-map-card[data-session-id="${id}"]` )!;
const clip     = ( id: string ): HTMLElement => cardOf( id ).querySelector<HTMLElement>( '[data-testid="fleet-map-clipboard-btn"]' )!;
const escape   = (): void => { document.dispatchEvent( new KeyboardEvent( "keydown", { key : "Escape" } ) ); };

interface Harness {
  map      : ReturnType<typeof createFleetMap>;
  calls    : string[];
  answers  : Array<unknown>;
  timers   : Array<{ fn: () => void; ms: number; cancelled: boolean }>;
  sent     : Array<[ string, string ]>;
}

// `answers` is consumed one per request: a value resolves, an Error rejects, a promise is awaited.
function harness( answers: Array<unknown>, lib: any = approveLinks ): Harness {
  const h = { calls : [] as string[], answers, timers : [] as Harness[ "timers" ], sent : [] as Harness[ "sent" ] } as Harness;
  h.map = createFleetMap( {
    doc     : document,
    request : async ( method, path ) => {
      h.calls.push( `${method} ${path}` );
      const next = await h.answers.shift();
      if ( next instanceof Error ) throw next;
      return next;
    },
    approveLinks : () => lib,
    sender  : { transitionTask : async ( id, toStatus ) => { h.sent.push( [ id, toStatus ] ); return { ok : true }; } },
    reader  : async ( id ) => ( { title : `Row ${id.slice( 0, 4 )}`, status : "queued", body : "the body" } ),
    setTimeout   : ( fn, ms ) => { const t = { fn, ms, cancelled : false }; h.timers.push( t ); return t; },
    clearTimeout : ( t ) => { ( t as { cancelled: boolean } ).cancelled = true; },
  } );
  live.push( h.map );
  return h;
}

async function opened( first: unknown = snapshot(), ...rest: unknown[] ): Promise<Harness> {
  const h = harness( [ first, ...rest ] );
  h.map.open();
  await settle();
  return h;
}

// ── Pure functions ─────────────────────────────────────────────────────────

test( "seats are listed each root first with its reports under it", () => {
  const order = orderSeats( [
    { session_id : "w", manager_session_id : "m" },
    { session_id : "m", manager_session_id : null },
    { session_id : "x", manager_session_id : "gone" },
    { session_id : "s", manager_session_id : "s" },
  ] ).map( ( r ) => `${r.seat.session_id}:${r.depth}` );
  assert.deepEqual( order, [ "m:0", "w:1", "x:0", "s:0" ] );
} );

test( "seats that report to each other in a ring are still listed once each", () => {
  const order = orderSeats( [ { session_id : "a", manager_session_id : "b" }, { session_id : "b", manager_session_id : "a" } ] );
  assert.deepEqual( order.map( ( r ) => `${r.seat.session_id}:${r.depth}` ), [ "a:0", "b:1" ] );
  assert.deepEqual( orderSeats( undefined ), [] );
} );

test( "a pushed seat replaces its card, a new one is added, and the old snapshot is untouched", () => {
  const before_ = { seats : [ { session_id : "a", n : 1 } ], refresh : { asked : 1 } };
  const replaced = applySeatUpdate( before_, { seat : { session_id : "a", n : 2 }, refresh : { asked : 2 } } );
  assert.deepEqual( replaced, { seats : [ { session_id : "a", n : 2 } ], refresh : { asked : 2 } } );
  assert.equal( before_.seats[ 0 ]!.n, 1 );
  assert.equal( applySeatUpdate( before_, { seat : { session_id : "b" } } ).seats.length, 2 );
  assert.deepEqual( applySeatUpdate( before_, null ), before_ );
  assert.deepEqual( applySeatUpdate( {}, { seat : {} } ).seats, [] );
} );

test( "the header counts answers while a refresh runs and says so when stopped", () => {
  const running = { refresh : { in_progress : true, asked : 11, answered : 7 }, seats : [ { waiting_on_user : true }, {} ] };
  assert.deepEqual( headerState( running, false ), { refreshing : true, text : "Refreshing… 7 of 11 seats answered", waiting : 1 } );
  assert.deepEqual( headerState( running, true ), { refreshing : false, text : "Stopped. 7 of 11 seats answered", waiting : 1 } );
  assert.equal( headerState( { refresh : { in_progress : false, asked : 2 } }, false ).text, "0 of 2 seats answered" );
  assert.deepEqual( headerState( null, false ), { refreshing : false, text : "", waiting : 0 } );
  const claimed = { seats : [ { questions : [ { expired : false } ] }, { questions : [ { expired : true } ] }, {} ] };
  assert.equal( headerState( claimed, false ).waiting, 1 );
} );

test( "the module publishes its factory on a window object", () => {
  const win: any = {};
  publishOnWindow( win );
  assert.equal( win.LUPIN_FLEET_MAP.createFleetMap, createFleetMap );
  assert.equal( win.LUPIN_FLEET_MAP.FLEET_MAP_EVENT, "fleet_report_update" );
} );

// ── Opening and closing ────────────────────────────────────────────────────

test( "open mounts the overlay on the body, reads the snapshot once and draws the cards in tree order", async () => {
  const h = harness( [ snapshot() ] );
  h.map.open();
  assert.ok( $( "fleet-map-overlay" ).parentElement === document.body, "$ is not document.body" );
  assert.match( $( "fleet-map-overlay" ).textContent!, /Loading/ );
  assert.equal( ( $( "fleet-map-refresh-btn" ) as HTMLButtonElement ).disabled, true );
  h.map.open();
  await settle();
  assert.deepEqual( h.calls, [ `GET ${FLEET_MAP_PATH}` ] );
  assert.equal( all( "fleet-map-overlay" ).length, 1 );
  assert.deepEqual( all( "fleet-map-card" ).map( ( c ) => c.dataset[ "sessionId" ] ), [ CHEECH, TIBERIUS, POCHOLO ] );
  assert.equal( $( "fleet-map-snapshot-age" ).textContent, "Last snapshot: 4 min ago" );
  assert.equal( $( "fleet-map-waiting-count" ).getAttribute( "data-count" ), "1" );
  assert.equal( ( $( "fleet-map-refresh-btn" ) as HTMLButtonElement ).disabled, false );
  assert.equal( $( "fleet-map-stop-btn" ).hidden, true );
  assert.equal( h.map.isOpen(), true );
} );

test( "a card shows its refresh state, work state, labelled claim and flags", async () => {
  await opened();
  const worker = cardOf( TIBERIUS );
  assert.equal( worker.getAttribute( "data-waiting-on-user" ), "true" );
  assert.equal( worker.getAttribute( "data-work-state" ), "waiting_on_user" );
  assert.equal( worker.style.getPropertyValue( "--fleet-depth" ), "1" );
  assert.equal( worker.querySelector( '[data-testid="fleet-map-card-refresh"]' )!.textContent, "⟳ asking…" );
  assert.equal( worker.querySelector( '[data-testid="fleet-map-card-headline"]' )!.textContent, "self-reported Writing tests for 1.6. (22 min old)" );
  assert.equal( worker.querySelector( '[data-testid="fleet-map-card-flag"]' )!.getAttribute( "data-flag-code" ), "blocked_on_finished_work" );
  const silent = cardOf( POCHOLO );
  assert.equal( silent.querySelector( '[data-testid="fleet-map-card-refresh"]' )!.textContent, "✗ no reply" );
  assert.equal( silent.querySelector( '[data-testid="fleet-map-card-headline"]' )!.textContent, "no report: needs a restart" );
  assert.match( silent.textContent!, /○ no report/ );
  assert.equal( silent.getAttribute( "data-work-state" ), "none" );
} );

test( "bare states fall back to plain words", async () => {
  const data = snapshot();
  Object.assign( data.seats[ 0 ], { waiting_on_user : true, refresh_state : "answered", report_age : null, icon : null } );
  Object.assign( data.seats[ 2 ], { no_report_text : null, refresh_text : null, refresh_state : "answered" } );
  Object.assign( data.seats[ 1 ], { refresh_state : "no_reply" } );
  await opened( data );
  assert.match( cardOf( CHEECH ).textContent!, /✓ answered/ );
  assert.match( cardOf( POCHOLO ).textContent!, /✓ answered.*no report/ );
  assert.match( cardOf( TIBERIUS ).textContent!, /✗ no reply/ );
} );

test( "an empty fleet says so", async () => {
  await opened( { seats : [] } );
  assert.match( $( "fleet-map-overlay" ).textContent!, /No live seats\./ );
  assert.equal( $( "fleet-map-snapshot-age" ).textContent, "" );
} );

test( "a failed or malformed read shows an error and leaves refresh off", async () => {
  for ( const answer of [ new Error( "down" ), { nope : true } ] ) {
    document.body.replaceChildren();
    await opened( answer );
    assert.equal( $( "fleet-map-error" ).hidden, false );
    assert.equal( $( "fleet-map-error" ).textContent, "The fleet map could not be read." );
    assert.equal( ( $( "fleet-map-refresh-btn" ) as HTMLButtonElement ).disabled, true );
  }
} );

test( "the close button, the backdrop and Escape each close it; the panel does not", async () => {
  const h = await opened( snapshot(), snapshot(), snapshot() );
  $( "fleet-map-overlay" ).querySelector<HTMLElement>( ".fleet-map-panel" )!.click();
  assert.equal( h.map.isOpen(), true );
  $( "fleet-map-close-btn" ).click();
  assert.equal( h.map.isOpen(), false );
  assert.equal( all( "fleet-map-overlay" ).length, 0 );
  h.map.open();
  await settle();
  $( "fleet-map-overlay" ).click();
  assert.equal( h.map.isOpen(), false );
  h.map.open();
  await settle();
  document.dispatchEvent( new KeyboardEvent( "keydown", { key : "a" } ) );
  assert.equal( h.map.isOpen(), true );
  escape();
  assert.equal( h.map.isOpen(), false );
  h.map.close();
} );

test( "an answer that arrives after close is ignored", async () => {
  let release!: ( v: unknown ) => void;
  const h = harness( [ new Promise( ( r ) => { release = r; } ) ] );
  h.map.open();
  h.map.close();
  release( snapshot() );
  await settle();
  assert.equal( all( "fleet-map-card" ).length, 0 );
} );

// ── Drawer ─────────────────────────────────────────────────────────────────

test( "the clipboard opens the drawer on a click and not on hover", async () => {
  await opened();
  clip( TIBERIUS ).dispatchEvent( new MouseEvent( "mouseover", { bubbles : true } ) );
  assert.equal( $( "fleet-map-drawer" ).hidden, true );
  clip( TIBERIUS ).click();
  const drawer = $( "fleet-map-drawer" );
  assert.equal( drawer.hidden, false );
  assert.equal( drawer.getAttribute( "data-session-id" ), TIBERIUS );
  const text = drawer.textContent!;
  for ( const words of [ "reports to cheech", "spawned 2 h ago", "liveness: live", "project: lupin", "report 22 min old",
    "Unit tests for section 1.6 (40 min · about 40 min left, medium confidence)", "Schema drafted (10 min ago)", "Ready file",
    "needs 1.2", "persona rio: waiting for the route", "shares the schema", "Waiting on you: approve “the migration row”",
    "expired question: Which port?", "⚠ says blocked on 1.2, but 1.2 is done", "changed by cheech since this report" ] ) {
    assert.ok( text.includes( words ), words );
  }
  const hrefs = [ ...drawer.querySelectorAll( "a" ) ].map( ( a ) => a.getAttribute( "href" ) );
  assert.deepEqual( hrefs, [
    "/app/tasks/approve?row=dddddddd-dddd-4ddd-8ddd-dddddddddddd",
    "/app/tasks/view?row=dddddddd-dddd-4ddd-8ddd-dddddddddddd",
    "/app/tasks/view?row=aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa",
    "/app/tasks/view?row=bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb",
    "/app/tasks/view?row=cccccccc-cccc-4ccc-8ccc-cccccccccccc",
  ] );
} );

test( "the timeline lane sizes segments by the server's minutes and lists them in words", async () => {
  const data = snapshot();
  data.seats[ 1 ].timeline.push( { label : "gap", minutes : 0, text : "under a minute", kind : "done" } );
  await opened( data );
  clip( TIBERIUS ).click();
  const bars = [ ...$( "fleet-map-timeline" ).children ] as HTMLElement[];
  assert.deepEqual( bars.map( ( b ) => b.dataset[ "kind" ] ), [ "done", "current", "estimate", "done" ] );
  assert.deepEqual( bars.map( ( b ) => b.style.flexGrow ), [ "35", "22", "40", "1" ] );
  assert.match( $( "fleet-map-drawer" ).textContent!, /Writing tests: 22 min so far/ );
} );

test( "a seat with no report and no manager draws only its facts", async () => {
  const data = snapshot();
  data.seats = [ { session_id : "z", persona : "zed" } ];
  await opened( data );
  clip( "z" ).click();
  const text = $( "fleet-map-drawer" ).textContent!;
  assert.match( text, /reports to no one on record.*spawn time unknown.*no report/ );
  assert.doesNotMatch( text, /liveness|Waiting on you|Timeline/ );
} );

test( "the drawer closes by its button, and Escape closes the drawer before the overlay", async () => {
  const h = await opened();
  clip( TIBERIUS ).click();
  $( "fleet-map-drawer-close-btn" ).click();
  assert.equal( $( "fleet-map-drawer" ).hidden, true );
  assert.equal( $( "fleet-map-drawer" ).hasAttribute( "data-session-id" ), false );
  clip( CHEECH ).click();
  escape();
  assert.equal( $( "fleet-map-drawer" ).hidden, true );
  assert.equal( h.map.isOpen(), true );
} );

test( "a row link shows the row's text in the drawer and does not reach a page-wide listener", async () => {
  await opened();
  let reachedDocument = 0;
  const listener = (): void => { reachedDocument += 1; };
  document.addEventListener( "click", listener );
  clip( TIBERIUS ).click();
  reachedDocument = 0;
  $( "fleet-map-drawer" ).querySelector<HTMLElement>( 'a[href^="/app/tasks/view"]' )!.click();
  await settle();
  assert.match( $( "fleet-map-drawer" ).querySelector( ".fleet-map-row-text" )!.textContent!, /the body/ );
  assert.equal( reachedDocument, 0 );
  document.removeEventListener( "click", listener );
} );

test( "a row that is no longer held gets a view link and no approve link", async () => {
  const data = snapshot();
  data.seats[ 1 ].questions = [ { text : "Blocked on your answer", expired : false, row : "eeeeeeee-eeee-4eee-8eee-eeeeeeeeeeee", approvable : false } ];
  await opened( data );
  clip( TIBERIUS ).click();
  const drawer = $( "fleet-map-drawer" );
  assert.ok( drawer.querySelector( 'a[href^="/app/tasks/approve"]' ) === null, "no approve link on a row that is not held" );
  assert.ok( drawer.querySelector( 'a[href="/app/tasks/view?row=eeeeeeee-eeee-4eee-8eee-eeeeeeeeeeee"]' ) !== null );
} );

test( "the drawer's links use the prefixes the approve-link module claims", async () => {
  await opened();
  clip( TIBERIUS ).click();
  const hrefs = [ ...$( "fleet-map-drawer" ).querySelectorAll( "a" ) ].map( ( a ) => a.getAttribute( "href" )! );
  assert.equal( hrefs.filter( ( h ) => h.startsWith( approveLinks.APPROVE_LINK_PREFIX ) ).length, 1 );
  assert.equal( hrefs.filter( ( h ) => h.startsWith( approveLinks.VIEW_LINK_PREFIX ) ).length, 4 );
} );

test( "the approve link sends the approve move through the page's sender", async () => {
  const h = await opened();
  clip( TIBERIUS ).click();
  $( "fleet-map-drawer" ).querySelector<HTMLElement>( 'a[href^="/app/tasks/approve"]' )!.click();
  await settle();
  assert.deepEqual( h.sent, [ [ "dddddddd-dddd-4ddd-8ddd-dddddddddddd", "queued" ] ] );
} );

test( "without the approve-link module the overlay still works and links are left alone", async () => {
  const h = harness( [ snapshot() ], null );
  h.map.open();
  await settle();
  clip( TIBERIUS ).click();
  assert.equal( $( "fleet-map-drawer" ).hidden, false );
} );

// ── Refresh, stop, cooldown, push ──────────────────────────────────────────

test( "refresh posts, shows the running count, and stop ends it on screen only", async () => {
  const running = snapshot();
  running.refresh = { in_progress : true, asked : 1, answered : 0, cooldown_remaining_s : 0 };
  const h = await opened( snapshot(), running );
  $( "fleet-map-refresh-btn" ).click();
  await settle();
  assert.deepEqual( h.calls, [ `GET ${FLEET_MAP_PATH}`, `POST ${FLEET_MAP_REFRESH_PATH}` ] );
  assert.equal( $( "fleet-map-refresh-summary" ).textContent, "Refreshing… 0 of 1 seats answered" );
  assert.equal( ( $( "fleet-map-refresh-btn" ) as HTMLButtonElement ).disabled, true );
  assert.equal( $( "fleet-map-stop-btn" ).hidden, false );
  $( "fleet-map-stop-btn" ).click();
  assert.equal( $( "fleet-map-refresh-summary" ).textContent, "Stopped. 0 of 1 seats answered" );
  assert.equal( $( "fleet-map-stop-btn" ).hidden, true );
  assert.equal( cardOf( TIBERIUS ).querySelector( '[data-testid="fleet-map-card-refresh"]' )!.textContent, "" );
  assert.equal( h.calls.length, 2 );
} );

test( "a failed refresh says so and keeps the last cards", async () => {
  await opened( snapshot(), new Error( "down" ) );
  $( "fleet-map-refresh-btn" ).click();
  await settle();
  assert.match( $( "fleet-map-error" ).textContent!, /did not go through/ );
  assert.equal( all( "fleet-map-card" ).length, 3 );
} );

test( "the server's cooldown disables refresh until it runs out", async () => {
  const cooling = snapshot();
  cooling.refresh = { cooldown_remaining_s : 180 };
  const h = await opened( cooling );
  const button = $( "fleet-map-refresh-btn" ) as HTMLButtonElement;
  assert.equal( button.disabled, true );
  assert.equal( button.title, "Refresh is cooling down. Try again in a few minutes." );
  assert.equal( h.timers[ 0 ]!.ms, 180_000 );
  h.timers[ 0 ]!.fn();
  assert.equal( button.disabled, false );
  assert.equal( button.title, "Ask the seats whose report is old" );
} );

test( "a new answer or a close cancels the running cooldown timer", async () => {
  const cooling = (): any => ( { ...snapshot(), refresh : { cooldown_remaining_s : 60 } } );
  const h = await opened( cooling(), cooling() );
  assert.match( ( $( "fleet-map-refresh-btn" ) as HTMLButtonElement ).title, /cooling down/ );
  h.map.close();
  const cooldowns = ( x: Harness ): Harness[ "timers" ] => x.timers.filter( ( t ) => t.ms === 60_000 );
  assert.equal( cooldowns( h )[ 0 ]!.cancelled, true );
  cooldowns( h )[ 0 ]!.fn();
  const second = harness( [ cooling(), cooling() ] );
  second.map.open();
  await settle();
  const button = $( "fleet-map-refresh-btn" ) as HTMLButtonElement;
  button.disabled = false;
  button.click();
  await settle();
  assert.equal( cooldowns( second )[ 0 ]!.cancelled, true );
  assert.equal( cooldowns( second ).length, 2 );
} );

test( "a pushed answer repaints that card, the counts and an open drawer", async () => {
  const h = await opened();
  clip( POCHOLO ).click();
  const seat = { ...snapshot().seats[ 2 ], refresh_state : "answered", refresh_text : "answered 3 s ago", waiting_on_user : true, headline : "Back now." };
  h.map.handleEvent( { seat, refresh : { in_progress : true, asked : 2, answered : 1 } } );
  assert.match( cardOf( POCHOLO ).textContent!, /✓ answered 3 s ago.*Back now\./ );
  assert.equal( $( "fleet-map-waiting-count" ).getAttribute( "data-count" ), "2" );
  assert.equal( $( "fleet-map-refresh-summary" ).textContent, "Refreshing… 1 of 2 seats answered" );
  assert.match( $( "fleet-map-drawer" ).textContent!, /Back now\./ );
} );

test( "an answer pushed while the refresh request is in flight is not overwritten by its reply", async () => {
  let release!: ( v: unknown ) => void;
  const h = await opened( snapshot(), new Promise( ( r ) => { release = r; } ) );
  $( "fleet-map-refresh-btn" ).click();
  h.map.handleEvent( { seat : { ...snapshot().seats[ 2 ], headline : "Early answer." } } );
  release( snapshot() );
  await settle();
  assert.match( cardOf( POCHOLO ).textContent!, /Early answer\./ );
} );

test( "an update pushed during the first read is applied after it; a closed overlay ignores updates", async () => {
  let release!: ( v: unknown ) => void;
  const h = harness( [ new Promise( ( r ) => { release = r; } ) ] );
  h.map.handleEvent( { seat : { session_id : "ghost", persona : "ghost" } } );
  h.map.open();
  h.map.handleEvent( { seat : { session_id : "late", persona : "late" } } );
  release( snapshot() );
  await settle();
  assert.deepEqual( all( "fleet-map-card" ).map( ( c ) => c.dataset[ "sessionId" ] ), [ CHEECH, TIBERIUS, POCHOLO, "late" ] );
} );

test( "the default timers are the page's own", async () => {
  const map = createFleetMap( {
    doc : document, approveLinks : () => null,
    request : async () => ( { seats : [], refresh : { cooldown_remaining_s : 600 } } ),
    sender : { transitionTask : async () => ( { ok : true } ) }, reader : async () => null,
  } );
  live.push( map );
  map.open();
  await settle();
  assert.equal( ( $( "fleet-map-refresh-btn" ) as HTMLButtonElement ).disabled, true );
  map.close();
} );

// ── Reports only: a server that has the step 1 read route and no map route ──

// Built by the server's own schema and serializer at commit 280a502df.
const REPORTS = JSON.parse( readFileSync( new URL( "./fixtures/fleet_reports_response.json", import.meta.url ), "utf8" ) );
const httpError = ( status: number ): Error => Object.assign( new Error( `HTTP ${status}` ), { status } );

test( "a 404 from the map route reads the stored reports and shows them as claims only", async () => {
  const h = await opened( httpError( 404 ), structuredClone( REPORTS ) );
  assert.deepEqual( h.calls, [ `GET ${FLEET_MAP_PATH}`, `GET ${FLEET_REPORTS_PATH}` ] );
  assert.equal( $( "fleet-map-error" ).hidden, true );
  assert.match( $( "fleet-map-snapshot-age" ).textContent!, /^Reports only: .*may have ended\.$/ );
  assert.equal( $( "fleet-map-waiting-count" ).hidden, true );
  assert.deepEqual( all( "fleet-map-card" ).map( ( c ) => c.dataset[ "sessionId" ] ), [ TIBERIUS, POCHOLO ] );
  assert.equal( cardOf( TIBERIUS ).getAttribute( "data-waiting-on-user" ), "false" );
  assert.equal( cardOf( TIBERIUS ).querySelector( '[data-testid="fleet-map-card-headline"]' )!.textContent, "self-reported Writing tests for 1.6." );
  assert.equal( cardOf( TIBERIUS ).querySelector( '[data-testid="fleet-map-card-identity"]' )!.textContent, "" );
  assert.equal( cardOf( POCHOLO ).querySelector( '[data-testid="fleet-map-card-identity"]' )!.textContent, "identity not yet confirmed" );
  assert.equal( ( $( "fleet-map-refresh-btn" ) as HTMLButtonElement ).title, "Read the stored reports again" );
} );

test( "the reports-only drawer shows the report and its stamp, and no fact it was not given", async () => {
  await opened( httpError( 404 ), structuredClone( REPORTS ) );
  clip( TIBERIUS ).click();
  const text = $( "fleet-map-drawer" ).textContent!;
  for ( const words of [ "reported at 2026-11-29T23:35:00+00:00", "Unit tests", "Schema drafted", "Ready file",
    "needs row bbbbbbbb", "persona rio", "user rick: needs a ruling", "shares the schema" ] ) {
    assert.ok( text.includes( words ), words );
  }
  assert.doesNotMatch( text, /null|undefined|Facts|spawn time|reports to|about 40|Timeline|Waiting on you \(/ );
} );

test( "refresh in reports-only mode reads the reports again", async () => {
  const h = await opened( httpError( 404 ), structuredClone( REPORTS ), httpError( 404 ), { count : 0, reports : [] } );
  $( "fleet-map-refresh-btn" ).click();
  await settle();
  assert.deepEqual( h.calls.slice( 2 ), [ `POST ${FLEET_MAP_REFRESH_PATH}`, `GET ${FLEET_REPORTS_PATH}` ] );
  assert.match( $( "fleet-map-overlay" ).textContent!, /No reports yet\./ );
} );

test( "a map on screen is never swapped for the thinner reports", async () => {
  const h = await opened( snapshot(), httpError( 404 ) );
  $( "fleet-map-refresh-btn" ).click();
  await settle();
  assert.equal( h.calls.length, 2 );
  assert.match( $( "fleet-map-error" ).textContent!, /did not go through/ );
  assert.equal( all( "fleet-map-card" ).length, 3 );
} );

test( "only a 404 falls back; any other failure or a malformed list is an error", async () => {
  const h = await opened( httpError( 500 ) );
  assert.deepEqual( h.calls, [ `GET ${FLEET_MAP_PATH}` ] );
  assert.equal( $( "fleet-map-error" ).hidden, false );
  document.body.replaceChildren();
  await opened( httpError( 404 ), { nope : true } );
  assert.equal( $( "fleet-map-error" ).hidden, false );
  assert.equal( snapshotFromReports( null ), null );
} );

// ── A row read that answers late, and seat text that looks like markup ─────

// A harness whose row read waits until the test releases it.
async function openedWithSlowReader(): Promise<{ h: ReturnType<typeof createFleetMap>; release: () => void }> {
  let release!: () => void;
  const gate = new Promise<void>( ( r ) => { release = r; } );
  const data = snapshot();
  data.seats[ 2 ].now = { summary : "Other work", row : "ffffffff-ffff-4fff-8fff-ffffffffffff" };
  const h = createFleetMap( {
    doc : document, approveLinks : () => approveLinks,
    request : async () => data,
    sender  : { transitionTask : async () => ( { ok : true } ) },
    reader  : async () => { await gate; return { title : "Ticket of seat A", status : "queued", body : "A's body" }; },
    setTimeout : () => 0, clearTimeout : () => {},
  } );
  live.push( h );
  h.open();
  await settle();
  clip( TIBERIUS ).click();
  $( "fleet-map-drawer" ).querySelector<HTMLElement>( 'a[href^="/app/tasks/view"]' )!.click();
  return { h, release };
}

test( "a row read that answers after another seat's drawer is opened does not land in it", async () => {
  const { release } = await openedWithSlowReader();
  clip( POCHOLO ).click();
  release();
  await settle();
  assert.equal( $( "fleet-map-drawer" ).getAttribute( "data-session-id" ), POCHOLO );
  assert.doesNotMatch( $( "fleet-map-drawer" ).textContent!, /seat A|A's body/ );
} );

test( "a row read that answers after the overlay is closed is dropped without an error", async () => {
  const errors: unknown[] = [];
  const onError = ( reason: unknown ): void => { errors.push( reason ); };
  process.on( "unhandledRejection", onError );
  const { h, release } = await openedWithSlowReader();
  h.close();
  release();
  await settle();
  await settle();
  process.off( "unhandledRejection", onError );
  assert.deepEqual( errors.map( String ), [] );
  assert.equal( all( "fleet-map-overlay" ).length, 0 );
} );

test( "a row read that answers after close and reopen is not shown in the new overlay", async () => {
  const { h, release } = await openedWithSlowReader();
  h.close();
  live.push( h );
  h.open();
  await settle();
  clip( TIBERIUS ).click();
  release();
  await settle();
  assert.doesNotMatch( $( "fleet-map-drawer" ).textContent!, /seat A|A's body/ );
} );

test( "markup in what a seat wrote is shown as text and creates no element", async () => {
  const data = snapshot();
  const markup = '<img src=x onerror="window.pwned=1"><b>bold</b>';
  Object.assign( data.seats[ 1 ], { headline : markup, now : { summary : markup, row : null }, up_next : [ { summary : markup, row : null } ],
    blocked_on : [ { kind : "persona", id : markup, why : markup } ] } );
  await opened( data );
  clip( TIBERIUS ).click();
  assert.ok( cardOf( TIBERIUS ).textContent!.includes( markup ), "headline shows as text" );
  assert.ok( $( "fleet-map-drawer" ).textContent!.includes( markup ), "summary shows as text" );
  assert.equal( $( "fleet-map-overlay" ).querySelectorAll( "img, b" ).length, 0 );
} );

test( "identity text the server sends is drawn on the card and in the drawer", async () => {
  const data = snapshot();
  data.seats[ 1 ].identity_text = "identity not yet confirmed";
  await opened( data );
  assert.equal( cardOf( TIBERIUS ).querySelector( '[data-testid="fleet-map-card-identity"]' )!.textContent, "identity not yet confirmed" );
  assert.equal( cardOf( CHEECH ).querySelector( '[data-testid="fleet-map-card-identity"]' )!.textContent, "" );
  clip( TIBERIUS ).click();
  assert.match( $( "fleet-map-drawer" ).textContent!, /identity not yet confirmed/ );
} );

// A text check only: that the rules are in the sheet. That the globe is then visible needs a browser.
// The rules for an empty focus bar, as ( selector, body ) pairs.
const emptyBarRules = (): Array<[ string, string ]> => {
  const css = readFileSync( new URL( "../../../lupin_app/static/css/shared/fleet-map.css", import.meta.url ), "utf8" ).replace( /\/\*[\s\S]*?\*\//g, "" );
  return [ ...css.matchAll( /(?<=^|\})\s*(#cc-session-strip[^{}]*)\{([^}]*)\}/g ) ]
    .flatMap( ( m ) => m[ 1 ]!.split( "," ).map( ( sel ) => [ sel.trim(), m[ 2 ]! ] as [ string, string ] ) );
};
const emptyBar = ( page: string ): HTMLElement => {
  const html = readFileSync( new URL( `../../../lupin_app/static/html/${page}`, import.meta.url ), "utf8" );
  const strip = new DOMParser().parseFromString( html, "text/html" ).querySelector<HTMLElement>( "#cc-session-strip" )!;
  strip.setAttribute( "hidden", "" );
  document.body.append( document.importNode( strip, true ) );
  return document.querySelector<HTMLElement>( "#cc-session-strip" )!;
};
// happy-dom has no :has(), so that clause is dropped before matching.
const matching = ( bar: HTMLElement ): string[] => emptyBarRules().map( ( [ sel ] ) => sel )
  .filter( ( sel ) => { const plain = sel.replace( /:has\([^)]*\)/, "" ); return bar.matches( plain ) || bar.querySelector( plain ) !== null; } );

test( "an empty multiplexer bar keeps only the globe, in the page flow", () => {
  const rules = emptyBarRules();
  assert.equal( rules.length, 3 );
  assert.equal( matching( emptyBar( "multiplexer.html" ) ).length, 3 );
  const body = ( end: RegExp ): string => rules.find( ( [ sel ] ) => end.test( sel ) )![ 1 ];
  assert.match( body( /:has\(\.fleet-map-globe\)$/ ), /position   : static;[\s\S]*margin     : 0;[\s\S]*padding    : 0;/ );
  assert.match( body( /:not\(\.fleet-map-globe\)$/ ), /display : none;/ );
  // Out of flow or with no height, the globe sits on top of whatever is next to the bar.
  for ( const [ sel, rule ] of rules ) assert.doesNotMatch( rule, /absolute|fixed|sticky|block-size|height/, sel );
} );

test( "the legacy bar, which is never hidden, is left exactly as it was", () => {
  assert.ok( emptyBarRules().length > 0, "no rules were read" );
  assert.deepEqual( matching( emptyBar( "notifications.html" ) ), [] );
} );

// ── The refresh, as the server's own code answers and pushes it ───────────

// Produced by the step 3 routes and refresher at commit ff8defb07, over this file's fixture seats.
const STEP3 = JSON.parse( readFileSync( new URL( "./fixtures/fleet_map_refresh_step3.json", import.meta.url ), "utf8" ) );
const refreshOf = ( id: string ): string => cardOf( id ).querySelector( '[data-testid="fleet-map-card-refresh"]' )!.textContent!;
const refreshBtn = (): HTMLButtonElement => $( "fleet-map-refresh-btn" ) as HTMLButtonElement;

async function refreshed( reply: unknown ): Promise<Harness> {
  const h = await opened( snapshot(), structuredClone( reply ) );
  refreshBtn().click();
  await settle();
  return h;
}

test( "a refresh reply marks the asked cards, counts them and starts the cooldown", async () => {
  const h = await refreshed( STEP3.refresh_reply );
  assert.deepEqual( [ refreshOf( CHEECH ), refreshOf( TIBERIUS ), refreshOf( POCHOLO ) ], [ "⟳ asking…", "⟳ asking…", "✗ request not sent" ] );
  assert.equal( $( "fleet-map-refresh-summary" ).textContent, "Refreshing… 0 of 3 seats answered" );
  assert.equal( refreshBtn().disabled, true );
  assert.equal( h.timers.filter( ( t ) => t.ms === 180_000 ).length, 1 );
} );

test( "the server's pushes move each card and end the refresh", async () => {
  const h = await refreshed( STEP3.refresh_reply );
  h.map.handleEvent( structuredClone( STEP3.push_answered ) );
  assert.equal( refreshOf( CHEECH ), "✓ answered 0s ago" );
  assert.equal( $( "fleet-map-refresh-summary" ).textContent, "Refreshing… 1 of 3 seats answered" );
  h.map.handleEvent( structuredClone( STEP3.push_no_reply ) );
  assert.equal( refreshOf( TIBERIUS ), "✗ no reply after 90s" );
  assert.equal( $( "fleet-map-refresh-summary" ).textContent, "1 of 3 seats answered" );
  assert.equal( $( "fleet-map-stop-btn" ).hidden, true );
  assert.equal( refreshBtn().disabled, true );
  h.timers.filter( ( t ) => t.ms === 180_000 ).at( -1 )!.fn();
  assert.equal( refreshBtn().disabled, false );
} );

test( "a map opened during the cooldown keeps refresh off for the time left", async () => {
  const h = await opened( structuredClone( STEP3.refused_in_cooldown ) );
  assert.equal( refreshBtn().disabled, true );
  assert.equal( h.timers[ 0 ]!.ms, 78_000 );
  assert.equal( refreshOf( CHEECH ), "✓ answered 1m ago" );
} );

test( "a refresh that asks nobody says so, and the note goes at the next read", async () => {
  const h = await refreshed( STEP3.nothing_due );
  assert.equal( $( "fleet-map-refresh-summary" ).textContent, "No seat needed asking." );
  assert.equal( refreshBtn().disabled, false );
  h.map.close();
  h.answers.push( structuredClone( STEP3.nothing_due ) );
  h.map.open();
  await settle();
  assert.equal( $( "fleet-map-refresh-summary" ).textContent, "" );
} );

test( "a push for a seat whose request was not sent says so on its card", async () => {
  const h = await opened();
  h.map.handleEvent( structuredClone( STEP3.push_send_failed ) );
  assert.equal( refreshOf( POCHOLO ), "✗ request not sent" );
} );

test( "a refresh pushed from elsewhere replaces the nobody-asked note", async () => {
  const h = await refreshed( STEP3.nothing_due );
  h.map.handleEvent( structuredClone( STEP3.push_answered ) );
  assert.equal( $( "fleet-map-refresh-summary" ).textContent, "Refreshing… 1 of 3 seats answered" );
  assert.equal( $( "fleet-map-stop-btn" ).hidden, false );
} );

test( "a failed refresh after the nobody-asked note takes the note down", async () => {
  const h = await refreshed( STEP3.nothing_due );
  h.answers.push( new Error( "down" ) );
  refreshBtn().click();
  await settle();
  assert.equal( $( "fleet-map-refresh-summary" ).textContent, "" );
  assert.equal( $( "fleet-map-error" ).hidden, false );
} );

// ── Pushes that never arrive ───────────────────────────────────────────────

const REPLY_MS     = 95_000;
const replyTimers  = ( h: Harness ): Harness[ "timers" ] => h.timers.filter( ( t ) => t.ms === REPLY_MS && !t.cancelled );
const allReplies   = ( h: Harness ): Harness[ "timers" ] => h.timers.filter( ( t ) => t.ms === REPLY_MS );
const expired      = (): any => {
  const map = structuredClone( STEP3.refresh_reply );
  for ( const seat of map.seats ) if ( seat.refresh_state === "asking" ) Object.assign( seat, { refresh_state : "no_reply", refresh_text : "no reply after 90s" } );
  map.refresh.in_progress = false;
  return map;
};

test( "with every push lost, the map is read again after the reply time and the cards say no reply", async () => {
  const h = await refreshed( STEP3.refresh_reply );
  assert.equal( replyTimers( h ).length, 1 );
  assert.equal( allReplies( h ).length, 2 );
  h.answers.push( expired() );
  replyTimers( h ).at( -1 )!.fn();
  await settle();
  assert.equal( h.calls.at( -1 ), `GET ${FLEET_MAP_PATH}` );
  assert.equal( refreshOf( CHEECH ), "✗ no reply after 90s" );
  assert.equal( $( "fleet-map-stop-btn" ).hidden, true );
  assert.equal( replyTimers( h ).length, 1 );
} );

test( "if that read fails too, the asking cards say no reply and the refresh is over", async () => {
  const h = await refreshed( STEP3.refresh_reply );
  h.answers.push( new Error( "down" ) );
  replyTimers( h ).at( -1 )!.fn();
  await settle();
  assert.deepEqual( [ refreshOf( CHEECH ), refreshOf( TIBERIUS ), refreshOf( POCHOLO ) ], [ "✗ no reply", "✗ no reply", "✗ request not sent" ] );
  assert.equal( $( "fleet-map-stop-btn" ).hidden, true );
  assert.match( $( "fleet-map-error" ).textContent!, /could not be read again/ );
} );

test( "an answer pushed while that failing read is in flight still lands", async () => {
  const h = await refreshed( STEP3.refresh_reply );
  let fail: ( e: Error ) => void = () => {};
  h.answers.push( new Promise( ( _ok, no ) => { fail = no; } ) );
  replyTimers( h ).at( -1 )!.fn();
  h.map.handleEvent( structuredClone( STEP3.push_answered ) );
  fail( new Error( "down" ) );
  await settle();
  const pushed = STEP3.push_answered.seat.session_id;
  assert.match( refreshOf( pushed )!, /^✓ / );
  // The push says the refresh is running; the failed read still ends it.
  assert.doesNotMatch( $( "fleet-map-refresh-summary" ).textContent!, /Refreshing/ );
  assert.equal( $( "fleet-map-stop-btn" ).hidden, true );
  assert.equal( refreshBtn().disabled, h.timers.some( ( t ) => t.ms !== REPLY_MS && !t.cancelled ) );
} );

test( "a map that still says asking is believed, and read again later", async () => {
  const h = await refreshed( STEP3.refresh_reply );
  h.answers.push( structuredClone( STEP3.refresh_reply ) );
  replyTimers( h ).at( -1 )!.fn();
  await settle();
  assert.equal( refreshOf( CHEECH ), "⟳ asking…" );
  assert.equal( replyTimers( h ).length, 2 );
  assert.equal( allReplies( h ).length, 3 );
} );

test( "a reply timer that fires during another request waits again", async () => {
  const h = await opened( snapshot(), new Promise( () => {} ) );
  $( "fleet-map-stop-btn" ).click();
  refreshBtn().click();
  assert.equal( replyTimers( h ).length, 0 );
  h.map.handleEvent( structuredClone( STEP3.push_answered ) );
  const calls = h.calls.length;
  replyTimers( h )[ 0 ]!.fn();
  assert.equal( h.calls.length, calls );
  assert.equal( allReplies( h ).length, 3 );
  h.map.close();
} );

test( "the reply timer is cancelled when no card is asking, on close and on a new refresh", async () => {
  const answered = await refreshed( STEP3.refresh_reply );
  answered.answers.push( expired() );
  replyTimers( answered )[ 0 ]!.fn();
  await settle();
  const done = await refreshed( STEP3.refresh_reply );
  for ( const seat of expired().seats ) done.map.handleEvent( { seat } );
  assert.equal( replyTimers( done ).length, 0 );
  done.map.close();
  answered.map.close();
  document.body.replaceChildren();
  const closed = await refreshed( STEP3.refresh_reply );
  closed.map.close();
  assert.equal( replyTimers( closed ).length, 0 );
  const again = await opened( snapshot(), structuredClone( STEP3.refresh_reply ) );
  const first = replyTimers( again )[ 0 ]!;
  refreshBtn().disabled = false;
  refreshBtn().click();
  assert.equal( first.cancelled, true );
  await settle();
  assert.equal( replyTimers( again ).length, 1 );
  again.map.close();
} );

// ── Where a question is answered ───────────────────────────────────────────

async function questionLine( answer_link: string | null, source?: string, row: string | null = null ): Promise<HTMLElement> {
  const data = snapshot();
  data.seats[ 1 ].questions = [ { text : "Which one?", expired : false, row, approvable : answer_link !== null, answer_link, source } ];
  await opened( data );
  clip( TIBERIUS ).click();
  return [ ...$( "fleet-map-drawer" ).querySelectorAll<HTMLElement>( "li" ) ].find( ( li ) => li.textContent!.startsWith( "🙋 Which one?" ) )!;
}

test( "a question with an answer link draws that link and no notification-card sentence", async () => {
  const link = "/app/tasks/approve?row=eeeeeeee-eeee-4eee-8eee-eeeeeeeeeeee";
  const line = await questionLine( link );
  assert.equal( line.querySelector( "a" )!.getAttribute( "href" ), link );
  assert.doesNotMatch( line.textContent!, /notification card|no answer link/ );
} );

test( "a notification question with no answer link says to answer it in its notification card", async () => {
  const line = await questionLine( null, "notification" );
  assert.equal( line.querySelectorAll( "a" ).length, 0 );
  assert.match( line.textContent!, /answer it in its notification card$/ );
} );

for ( const source of [ "hold", "operator_block" ] ) {
  test( `a ${source} question says there is no notification card and links its row`, async () => {
    const row  = "eeeeeeee-eeee-4eee-8eee-eeeeeeeeeeee";
    const line = await questionLine( null, source, row );
    assert.match( line.textContent!, /no card to click: send a message or change the row row eeeeeeee/ );
    assert.equal( line.querySelector( "a" )!.getAttribute( "href" ), `/app/tasks/view?row=${row}` );
  } );
}

test( "a source this client does not know claims neither a card nor none", async () => {
  const line = await questionLine( null, "something_new" );
  assert.equal( line.textContent, "🙋 Which one? no answer link" );
} );

test( "a question whose source is not sent says only that it has no answer link", async () => {
  const line = await questionLine( null );
  assert.equal( line.textContent, "🙋 Which one? no answer link" );
} );

test( "an answer link that is not an approve link is not drawn", async () => {
  const line = await questionLine( "https://example.invalid/" );
  assert.equal( line.querySelectorAll( "a" ).length, 0 );
  assert.match( line.textContent!, /no answer link$/ );
} );

// ── Keyboard ───────────────────────────────────────────────────────────────

const key = ( name: string, init: KeyboardEventInit = {}, type = "keydown" ): KeyboardEvent => {
  const ev = new KeyboardEvent( type, { key : name, bubbles : true, cancelable : true, ...init } );
  ( document.activeElement || document.body ).dispatchEvent( ev );
  return ev;
};
const focused  = (): Element | null => document.activeElement;
const isOn     = ( el: Element | null ): void => assert.ok( focused() === el, `focus is on ${( focused() as HTMLElement )?.outerHTML.slice( 0, 120 )}` );
const controls = (): HTMLElement[] => [ ...$( "fleet-map-overlay" ).querySelectorAll<HTMLElement>( "button, a[href]" ) ]
  .filter( ( n ) => !( n as HTMLButtonElement ).disabled && !n.closest( "[hidden]" ) );
const panel    = (): HTMLElement => document.querySelector<HTMLElement>( ".fleet-map-panel" )!;
const openDrawerOf = ( id: string ): void => { clip( id ).focus(); clip( id ).click(); };

test( "opening moves focus into the dialog, and closing gives it back to what had it", async () => {
  const globe = document.body.appendChild( document.createElement( "button" ) );
  globe.focus();
  const h = await opened();
  isOn( $( "fleet-map-close-btn" ) );
  key( "Escape" );
  assert.equal( h.map.isOpen(), false );
  isOn( globe );
} );

test( "closing leaves focus alone when what had it is gone", async () => {
  const globe = document.body.appendChild( document.createElement( "button" ) );
  globe.focus();
  const h = await opened();
  globe.remove();
  h.map.close();
  assert.equal( h.map.isOpen(), false );
} );

test( "Tab wraps at both ends of the dialog and comes back in from outside", async () => {
  await opened();
  const list = controls();
  list.at( -1 )!.focus();
  assert.equal( key( "Tab" ).defaultPrevented, true );
  isOn( list[ 0 ]! );
  assert.equal( key( "Tab", { shiftKey : true } ).defaultPrevented, true );
  isOn( list.at( -1 )! );
  list[ 1 ]!.focus();
  assert.equal( key( "Tab" ).defaultPrevented, false );
  assert.equal( key( "Tab", { shiftKey : true } ).defaultPrevented, false );
  panel().focus();
  key( "Tab" );
  isOn( list[ 0 ]! );
  panel().focus();
  key( "Tab", { shiftKey : true } );
  isOn( list.at( -1 )! );
  list[ 1 ]!.blur();
  ( focused() as HTMLElement ).blur();
  key( "Tab" );
  isOn( list[ 0 ]! );
} );

test( "the page's own shortcuts do not hear keys while the map is open, and do again after", async () => {
  const heard: string[] = [];
  const listen = ( ev: Event ): void => { heard.push( `${ev.type} ${( ev as KeyboardEvent ).key}` ); };
  document.addEventListener( "keydown", listen );
  document.addEventListener( "keypress", listen );
  const h = await opened();
  key( "y" );
  key( "y", {}, "keypress" );
  openDrawerOf( CHEECH );
  key( "Escape" );
  assert.deepEqual( heard, [] );
  h.map.close();
  key( "n" );
  key( "n", {}, "keypress" );
  assert.deepEqual( heard, [ "keydown n", "keypress n" ] );
  document.removeEventListener( "keydown", listen );
  document.removeEventListener( "keypress", listen );
} );

test( "the clipboard moves focus into the drawer, and closing the drawer returns it to that card", async () => {
  const h = await opened();
  openDrawerOf( TIBERIUS );
  isOn( $( "fleet-map-drawer-close-btn" ) );
  key( "Escape" );
  assert.equal( $( "fleet-map-drawer" ).hidden, true );
  assert.equal( h.map.isOpen(), true );
  isOn( clip( TIBERIUS ) );
  openDrawerOf( CHEECH );
  $( "fleet-map-drawer-close-btn" ).click();
  isOn( clip( CHEECH ) );
} );

test( "a push repaints without losing the focused card button or drawer link", async () => {
  const h = await opened();
  clip( TIBERIUS ).focus();
  const old = clip( TIBERIUS );
  h.map.handleEvent( { seat : snapshot().seats[ 1 ] } );
  assert.ok( clip( TIBERIUS ) !== old, "the card was not repainted" );
  isOn( clip( TIBERIUS ) );
  openDrawerOf( TIBERIUS );
  const links = (): HTMLElement[] => [ ...$( "fleet-map-drawer" ).querySelectorAll<HTMLElement>( "a[href]" ) ];
  const twice = links().findIndex( ( a, i ) => links().findIndex( ( b ) => b.getAttribute( "href" ) === a.getAttribute( "href" ) ) < i );
  const at = twice < 0 ? links().length - 1 : twice;
  links()[ at ]!.focus();
  h.map.handleEvent( { seat : snapshot().seats[ 1 ] } );
  isOn( links()[ at ]! );
} );

test( "a push that reorders the cards keeps focus on the same seat's button", async () => {
  const h = await opened();
  const order = (): string[] => all( "fleet-map-card" ).map( ( c ) => c.dataset[ "sessionId" ]! );
  const before_ = order();
  clip( TIBERIUS ).focus();
  h.map.handleEvent( { seat : { ...snapshot().seats[ 1 ], manager_session_id : POCHOLO } } );
  assert.notDeepEqual( order(), before_ );
  assert.ok( order().indexOf( TIBERIUS ) !== before_.indexOf( TIBERIUS ), "the card did not move" );
  isOn( clip( TIBERIUS ) );
} );

test( "with two links to one row, a push keeps focus on the one that had it", async () => {
  const row  = "ffffffff-ffff-4fff-8fff-ffffffffffff";
  const data = snapshot();
  data.seats[ 1 ].depends_on = [ { row, why : "first reason" }, { row, why : "second reason" } ];
  const h = await opened( data );
  openDrawerOf( TIBERIUS );
  const twins = (): HTMLElement[] => [ ...$( "fleet-map-drawer" ).querySelectorAll<HTMLElement>( `a[href$="${row}"]` ) ];
  assert.equal( twins().length, 2 );
  twins()[ 1 ]!.focus();
  h.map.handleEvent( { seat : data.seats[ 1 ] } );
  isOn( twins()[ 1 ]! );
} );

test( "a push leaves focus alone when it is not in the dialog", async () => {
  const h = await opened();
  ( focused() as HTMLElement ).blur();
  h.map.handleEvent( { seat : snapshot().seats[ 1 ] } );
  assert.ok( focused() === document.body, "the push moved focus" );
} );

test( "a row link keeps focus when its row text is drawn above it", async () => {
  await opened();
  openDrawerOf( TIBERIUS );
  const link = (): HTMLElement => $( "fleet-map-drawer" ).querySelector<HTMLElement>( ".fleet-map-row-link" )!;
  link().focus();
  link().click();
  await settle();
  assert.ok( $( "fleet-map-drawer" ).querySelector( ".fleet-map-row-text" ), "no row text" );
  isOn( link() );
} );

test( "a focused control that a repaint takes away or disables leaves focus on the panel", async () => {
  const h = await opened( snapshot(), new Promise( () => {} ) );
  refreshBtn().disabled = false;
  refreshBtn().focus();
  refreshBtn().click();
  assert.equal( refreshBtn().disabled, true );
  isOn( panel() );
  h.map.handleEvent( structuredClone( STEP3.push_answered ) );
  h.map.close();
  const again = await opened( structuredClone( STEP3.refresh_reply ) );
  $( "fleet-map-stop-btn" ).focus();
  $( "fleet-map-stop-btn" ).click();
  assert.equal( $( "fleet-map-stop-btn" ).hidden, true );
  isOn( panel() );
  again.map.close();
} );

test( "closing the drawer of a seat that left the map leaves focus on the panel", async () => {
  const without = snapshot();
  without.seats = without.seats.filter( ( s: any ) => s.session_id !== TIBERIUS );
  await opened( snapshot(), without );
  openDrawerOf( TIBERIUS );
  refreshBtn().click();
  await settle();
  assert.equal( $( "fleet-map-drawer" ).hidden, true );
  key( "Escape" );
  isOn( panel() );
} );

test( "the sheet shows focus, and on a narrow screen hides the cards the drawer covers", () => {
  const css = readFileSync( new URL( "../../../lupin_app/static/css/shared/fleet-map.css", import.meta.url ), "utf8" );
  assert.match( css, /\.fleet-map-overlay :focus-visible,\s*\.fleet-map-globe:focus-visible \{\s*outline/ );
  assert.match( css, /@media \(max-width: 700px\)[\s\S]*:has\(\.fleet-map-drawer:not\(\[hidden\]\)\) \.fleet-map-cards \{\s*visibility : hidden/ );
} );

test( "the globe is sized like the toggle pills in both clients, so the row keeps its height", () => {
  const read = ( path: string ): string => readFileSync( new URL( `../../../lupin_app/static/css/${path}`, import.meta.url ), "utf8" );
  const rule = ( css: string, selector: string ): string => css.match( new RegExp( `(?:^|\\n)\\s*\\${selector} \\{([^}]*)\\}` ) )![ 1 ]!;
  const sized = ( body: string ): string[] => [ "padding", "font-size", "line-height" ]
    .map( ( name ) => body.match( new RegExp( `(?:^|[;\\n])\\s*${name}\\s*:\\s*([^;]+);` ) )![ 1 ]!.replace( /\s+/g, "" ) );
  const globe = sized( rule( read( "shared/fleet-map.css" ), ".fleet-map-globe" ) );
  for ( const pills of [ "notifications.css", "multiplexer/session-strip.css" ] ) {
    assert.deepEqual( globe, sized( rule( read( pills ), ".cc-strip-toggle" ) ), pills );
  }
} );

// ── The 🙋 sits on the waiting topic ───────────────────────────────────────

const ROW_A = "eeeeeeee-eeee-4eee-8eee-eeeeeeeeeeee";
const ROW_B = "ffffffff-ffff-4fff-8fff-ffffffffffff";
const topic = ( changes: object = {} ): any => ( { text : "t", expired : false, row : null, approvable : false, answer_link : null,
  source : "operator_block", ask : "Waiting on you: act on “Merge the schema”, which is blocked until you do", title : null, ...changes } );
const topicsOf = ( id: string ): HTMLElement[] => [ ...cardOf( id ).querySelectorAll<HTMLElement>( '[data-testid="fleet-map-topic"]' ) ];

test( "the 🙋 is on each waiting topic and never on a card's headline or state", async () => {
  const data = snapshot();
  Object.assign( data.seats[ 0 ], { waiting_on_user : true, work_state : "waiting_on_user", questions : [] } );
  await opened( data );
  const cards = all( "fleet-map-card" );
  assert.equal( cards.length, 3 );
  assert.doesNotMatch( cardOf( CHEECH ).textContent!, /🙋/, "a card with no waiting topic carries the emoji" );
  assert.match( cardOf( CHEECH ).textContent!, /◐ waiting/ );
  for ( const card of cards ) {
    const copy = card.cloneNode( true ) as HTMLElement;
    for ( const list of copy.querySelectorAll( ".fleet-map-topics" ) ) list.remove();
    assert.doesNotMatch( copy.textContent!, /🙋/, `emoji outside the topics of ${card.dataset[ "sessionId" ]}` );
  }
  assert.equal( ( cardOf( TIBERIUS ).textContent!.match( /🙋/g ) || [] ).length, 1 );
} );

test( "a topic says what is asked, offers the approve link, and leaves out expired questions", async () => {
  await opened();
  const lines = topicsOf( TIBERIUS );
  assert.equal( lines.length, 1 );
  assert.equal( lines[ 0 ]!.textContent, "🙋 Waiting on you: approve “the migration row” approve ☐" );
  assert.equal( lines[ 0 ]!.querySelector( "a" )!.getAttribute( "href" ), "/app/tasks/approve?row=dddddddd-dddd-4ddd-8ddd-dddddddddddd" );
  assert.equal( topicsOf( CHEECH ).length, 0 );
  assert.ok( cardOf( CHEECH ).querySelector( ".fleet-map-topics" ) === null, "a card with no topic drew the list" );
} );

test( "the approve link on a card sends the approve move without opening the drawer", async () => {
  const h = await opened();
  topicsOf( TIBERIUS )[ 0 ]!.querySelector<HTMLElement>( "a" )!.click();
  await settle();
  assert.equal( h.sent.length, 1 );
  assert.equal( $( "fleet-map-drawer" ).hidden, true );
} );

test( "a topic says how to answer when there is no approve link", async () => {
  const data = snapshot();
  data.seats[ 1 ].questions = [ topic(), topic( { source : "notification", ask : "Waiting on you: answer this question: which?" } ),
    topic( { source : "report_claim", ask : "Its report says it is waiting on you: a ruling" } ) ];
  await opened( data );
  assert.deepEqual( topicsOf( TIBERIUS ).map( ( l ) => [ l.dataset[ "source" ], l.querySelector( ".fleet-map-answer-where" )!.textContent ] ), [
    [ "operator_block", "no card to click: send a message or change the row" ],
    [ "notification", "answer it in its notification card" ],
    [ "report_claim", "no card to click: send a message or change the row" ],
  ] );
} );

test( "a worker's topic mark is not a button", async () => {
  await talking( snapshot() );
  const line = topicsOf( TIBERIUS )[ 0 ]!;
  assert.ok( line.querySelector( "button" ) === null, "a worker's topic drew a button" );
  assert.equal( line.querySelector( '[data-testid="fleet-map-topic-mark"]' )!.textContent, "🙋" );
} );

test( "each topic's 🙋 opens a pop-up that names that topic, and closing returns to it", async () => {
  await talking( blocked( { waiting_on_user : true, questions : [
    topic( { row : ROW_A, title : "Merge the schema" } ), topic( { row : ROW_B, title : "Pick a port" } ), topic( { source : "hold" } ) ] } ) );
  const buttons = (): HTMLElement[] => all( "fleet-map-message-btn" );
  assert.equal( buttons().length, 3 );
  buttons()[ 1 ]!.click();
  assert.equal( box().value, `About “Pick a port” (row ffffffff): ${DEFAULT_MESSAGE}` );
  $( "fleet-map-message-close-btn" ).click();
  assert.ok( document.activeElement === buttons()[ 1 ], "focus did not return to the topic that opened it" );
  buttons()[ 0 ]!.click();
  assert.equal( box().value, `About “Merge the schema” (row eeeeeeee): ${DEFAULT_MESSAGE}` );
  $( "fleet-map-message-close-btn" ).click();
  buttons()[ 2 ]!.click();
  assert.equal( box().value, DEFAULT_MESSAGE );
} );

test( "the drawer's 🙋 of a manager's topic opens the same pop-up", async () => {
  await talking( blocked( { waiting_on_user : true, questions : [ topic( { row : ROW_A, title : "Merge the schema" } ) ] } ) );
  clip( CHEECH ).click();
  $( "fleet-map-drawer" ).querySelector<HTMLElement>( '[data-testid="fleet-map-message-btn"]' )!.click();
  assert.equal( box().value, `About “Merge the schema” (row eeeeeeee): ${DEFAULT_MESSAGE}` );
} );

test( "the drawer marks each listed row that is waiting, and no other", async () => {
  const data = snapshot();
  const seat = data.seats[ 1 ];
  const waits = [ seat.now.row, seat.blocked_on[ 0 ].id ];
  seat.up_next = [ { summary : "Ready file", row : seat.depends_on[ 0 ].row } ];
  seat.just_finished = [ { summary : "Schema drafted", row : null, age : "10 min ago" } ];
  seat.questions = [ topic( { row : waits[ 0 ] } ), topic( { row : waits[ 1 ] } ), topic( { row : seat.depends_on[ 0 ].row, expired : true, ask : null } ) ];
  await opened( data );
  clip( TIBERIUS ).click();
  const marked = [ ...$( "fleet-map-drawer" ).querySelectorAll( ".fleet-map-block" ) ]
    .filter( ( b ) => b.querySelector( "h4" )!.textContent !== "Waiting on you" )
    .flatMap( ( b ) => [ ...b.querySelectorAll( "li" ) ] ).filter( ( li ) => li.textContent!.startsWith( "🙋" ) )
    .map( ( li ) => li.querySelector( "a" )!.getAttribute( "href" ) );
  assert.deepEqual( marked, waits.map( ( row: string ) => `/app/tasks/view?row=${row}` ) );
} );

test( "a worker waiting on its manager says so", async () => {
  const data = snapshot();
  Object.assign( data.seats[ 1 ], { work_state : "waiting_on_manager", waiting_on_user : false, questions : [] } );
  await opened( data );
  assert.match( cardOf( TIBERIUS ).textContent!, /◐ waiting on its manager/ );
  assert.doesNotMatch( cardOf( TIBERIUS ).textContent!, /🙋/ );
} );

// ── Messaging a blocked manager ────────────────────────────────────────────

const ME = "rick@example.test";

interface Talk extends Harness { sentReplies?: unknown[]; filed: Array<[ string[], string ]>; dictated: Array<[ HTMLButtonElement, HTMLTextAreaElement ]>; recording: boolean; cancels: number; from: string | null }

// Cheech manages the other two and has one waiting topic unless `changes` says otherwise.
function blocked( changes: object = { waiting_on_user : true } ): any {
  const body = snapshot();
  Object.assign( body.seats[ 0 ], { questions : [ topic() ] }, changes );
  return body;
}

async function talking( first: any = blocked(), ...rest: unknown[] ): Promise<Talk> {
  const h = { calls : [], answers : [ first, ...rest ], timers : [], sent : [], filed : [], dictated : [], recording : false, cancels : 0, from : ME } as unknown as Talk;
  h.map = createFleetMap( {
    doc          : document,
    request      : async ( method, path ) => {
      h.calls.push( `${method} ${path}` );
      const next = await h.answers.shift();
      if ( next instanceof Error ) throw next;
      return next;
    },
    approveLinks : () => approveLinks,
    sender       : { transitionTask : async () => ( { ok : true } ) },
    reader       : async () => null,
    messaging    : {
      from            : () => h.from,
      sent            : ( ids, text, reply ) => { h.filed.push( [ ids, text ] ); h.sentReplies?.push( reply ); },
      dictate         : ( button, textarea ) => { h.dictated.push( [ button, textarea ] ); },
      cancelDictation : () => { h.cancels += 1; const was = h.recording; h.recording = false; return was; },
    },
  } );
  live.push( h.map );
  h.map.open();
  await settle();
  return h;
}

const asks  = (): string[] => all( "fleet-map-message-btn" ).map( ( b ) => b.getAttribute( "data-session-id" )! );
const popup = (): HTMLElement | null => document.querySelector<HTMLElement>( '[data-testid="fleet-map-message-popup"]' );
const box   = (): HTMLTextAreaElement => $( "fleet-map-message-text" ) as HTMLTextAreaElement;
const openAsk = (): void => { $( "fleet-map-message-btn" ).click(); };
const send    = async (): Promise<void> => { $( "fleet-map-message-send-btn" ).click(); await settle(); };

test( "a manager is a seat the server marks as one, whoever reports to whom", () => {
  assert.equal( isManager( { manager_figure : true } ), true );
  assert.equal( isManager( { manager_figure : false, manager_session_id : null } ), false );
  assert.equal( isManager( { manager_session_id : null } ), false );
} );

test( "a card without the button gains no stray text", async () => {
  await talking( snapshot() );
  assert.doesNotMatch( $( "fleet-map-overlay" ).textContent!, /null|undefined|false/ );
} );

test( "an answer with no body counts as sent", async () => {
  await talking( blocked(), null );
  openAsk();
  await send();
  assert.equal( $( "fleet-map-notice" ).textContent, "Sent to cheech." );
} );

test( "only a manager's waiting topic has a message button", async () => {
  // Tiberius waits on the operator in the fixture too, but reports to Cheech and manages nobody.
  await talking();
  assert.deepEqual( asks(), [ CHEECH ] );
  assert.equal( $( "fleet-map-message-btn" ).getAttribute( "aria-label" ), "Message cheech" );
} );

test( "a lone blocked worker, with no manager listed, has no message button", async () => {
  const body = blocked();
  body.seats = [ { ...body.seats[ 0 ], manager_figure : false, manager_session_id : null } ];
  await talking( body );
  assert.equal( all( "fleet-map-card" ).length, 1 );
  assert.deepEqual( asks(), [] );
} );

for ( const state of [ "recording", "processing" ] ) test( `Send waits while the mic is ${state}, then sends the dictated text`, async () => {
  const h = await talking( blocked(), { delivered : true } );
  openAsk();
  const mic = $( "fleet-map-message-mic-btn" );
  mic.classList.add( state );
  await send();
  assert.equal( h.calls.length, 1, "a message went out before the dictation landed" );
  assert.match( popup()!.textContent!, /Not sent: the dictation is not in the box yet/ );
  box().value = "the dictated words";
  mic.classList.remove( state );
  await send();
  assert.equal( new URL( h.calls[ 1 ]!.split( " " )[ 1 ]!, "http://x" ).searchParams.get( "message" ), "the dictated words" );
} );

test( "a manager that is not blocked has no message button", async () => {
  await talking( snapshot() );
  assert.deepEqual( asks(), [] );
} );

test( "a page that lends no messaging draws no message button", async () => {
  await opened( blocked() );
  assert.deepEqual( asks(), [] );
} );

test( "the button opens a pop-up over the map with the prefilled text focused", async () => {
  await talking();
  openAsk();
  assert.ok( popup()!.parentElement === document.querySelector( ".fleet-map-panel" ), "the pop-up is not in the panel" );
  assert.equal( box().value, "Want to walk me through your blockers?" );
  assert.equal( box().value, DEFAULT_MESSAGE );
  assert.ok( document.activeElement === box(), "the text box does not have focus" );
  assert.match( popup()!.textContent!, /cheech/ );
} );

test( "Send posts the edited text to that seat's listener, closes the pop-up and says so", async () => {
  const h = await talking( blocked( { waiting_on_user : true, message_job_id : "abcd1234" } ), { status : "delivered_via_listener", delivered : true } );
  openAsk();
  box().value = "  What is stuck & why?  ";
  await send();
  const [ method, path ] = h.calls[ 1 ]!.split( " " );
  const url = new URL( path!, "http://x" );
  assert.equal( method, "POST" );
  assert.equal( url.pathname, "/api/notify" );
  assert.deepEqual( Object.fromEntries( url.searchParams ), {
    message : "What is stuck & why?", type : "user_initiated_message", direction : "human_to_ai", priority : "medium",
    target_user : "claude.code@lupin.deepily.ai", sender_id : ME, job_id : "abcd1234",
  } );
  assert.ok( popup() === null, "the pop-up is still open" );
  assert.equal( $( "fleet-map-notice" ).hidden, false );
  assert.equal( $( "fleet-map-notice" ).textContent, "Sent to cheech." );
  assert.equal( document.activeElement!.getAttribute( "data-testid" ), "fleet-map-message-btn" );
  openAsk();
  assert.equal( $( "fleet-map-notice" ).hidden, true );
} );

test( "without a message_job_id the message goes to the first 8 characters of the session id", () => {
  const url = new URL( messagePath( { session_id : CHEECH, project : "plan" }, "hi", ME ), "http://x" );
  assert.equal( url.searchParams.get( "job_id" ), "11111111" );
  assert.equal( url.searchParams.get( "target_user" ), "claude.code@plan.deepily.ai" );
} );

for ( const [ name, answer, why ] of [
  [ "a refused request", new Error( "HTTP 404" ), "HTTP 404" ],
  [ "a 200 nobody received", { delivered : false, message : "User is not connected" }, "User is not connected" ],
  [ "a 200 nobody received with no reason", { delivered : false }, "nobody received it." ],
] as const ) test( `${name} keeps the pop-up and the text, and shows why`, async () => {
  await talking( blocked(), answer );
  openAsk();
  box().value = "keep me";
  await send();
  assert.equal( box().value, "keep me" );
  assert.equal( $( "fleet-map-message-error" ).hidden, false );
  assert.equal( $( "fleet-map-message-error" ).textContent, `Not sent: ${why}` );
  assert.equal( ( $( "fleet-map-message-send-btn" ) as HTMLButtonElement ).disabled, false );
  assert.equal( $( "fleet-map-notice" ).hidden, true );
} );

test( "an empty message, a signed-out page and an unknown project send nothing", async () => {
  const h = await talking();
  openAsk();
  box().value = "   ";
  await send();
  assert.match( $( "fleet-map-message-error" ).textContent!, /empty/ );
  box().value = "hello";
  h.from = null;
  await send();
  assert.match( $( "fleet-map-message-error" ).textContent!, /not signed in/ );
  h.map.close();
  const nameless = await talking( blocked( { waiting_on_user : true, project : null } ) );
  openAsk();
  await send();
  assert.match( $( "fleet-map-message-error" ).textContent!, /project/ );
  assert.equal( h.calls.length, 1 );
  assert.equal( nameless.calls.length, 1 );
} );

test( "Send is off while a message is on its way, and a pop-up closed meanwhile stays closed", async () => {
  let answer: ( v: unknown ) => void = () => {};
  let refuse: ( e: Error ) => void = () => {};
  const h = await talking( blocked(), new Promise( ( ok ) => { answer = ok; } ), new Promise( ( _ok, no ) => { refuse = no; } ) );
  openAsk();
  await send();
  assert.equal( ( $( "fleet-map-message-send-btn" ) as HTMLButtonElement ).disabled, true );
  $( "fleet-map-message-close-btn" ).click();
  answer( { delivered : true } );
  await settle();
  assert.equal( $( "fleet-map-notice" ).hidden, true );
  openAsk();
  await send();
  h.map.close();
  refuse( new Error( "late" ) );
  await settle();
  assert.ok( popup() === null, "a late failure reopened the pop-up" );
} );

test( "a pushed update repaints the cards and leaves the pop-up and its text alone", async () => {
  const h = await talking();
  openAsk();
  box().value = "half written";
  h.map.handleEvent( { seat : { ...blocked().seats[ 0 ], headline : "Changed.", waiting_on_user : false, questions : [] } } );
  assert.equal( box().value, "half written" );
  assert.ok( document.activeElement === box(), "a repaint took the focus" );
  assert.deepEqual( asks(), [] );
  $( "fleet-map-message-close-btn" ).click();
  assert.ok( document.activeElement === document.querySelector( ".fleet-map-panel" ), "focus did not fall back to the panel" );
} );

test( "the mic hands the page the button and the text box", async () => {
  const h = await talking();
  openAsk();
  $( "fleet-map-message-mic-btn" ).click();
  assert.equal( h.dictated.length, 1 );
  assert.ok( h.dictated[ 0 ]![ 0 ] === $( "fleet-map-message-mic-btn" ), "not the mic button" );
  assert.ok( h.dictated[ 0 ]![ 1 ] === box(), "not the text box" );
} );

test( "Escape cancels a recording first, then closes the pop-up, then the map", async () => {
  const h = await talking();
  openAsk();
  h.recording = true;
  escape();
  assert.ok( popup() !== null, "the first Escape closed the pop-up" );
  escape();
  assert.ok( popup() === null, "the second Escape left the pop-up" );
  assert.ok( $( "fleet-map-overlay" ) !== null, "the second Escape closed the map" );
  escape();
  assert.ok( document.querySelector( '[data-testid="fleet-map-overlay"]' ) === null, "the map is still open" );
} );

test( "the backdrop does not throw away a message, and closing the map cancels its dictation", async () => {
  const h = await talking();
  openAsk();
  $( "fleet-map-overlay" ).click();
  assert.ok( popup() !== null, "a backdrop click closed the pop-up" );
  openAsk();
  assert.equal( all( "fleet-map-message-popup" ).length, 1 );
  const before_ = h.cancels;
  $( "fleet-map-close-btn" ).click();
  assert.equal( h.cancels, before_ + 1 );
  h.map.open();
  assert.ok( popup() === null, "the old pop-up came back" );
} );

test( "Tab stays inside the pop-up", async () => {
  await talking();
  openAsk();
  const tab = ( shiftKey = false ): void => { document.activeElement!.dispatchEvent( new KeyboardEvent( "keydown", { key : "Tab", shiftKey, bubbles : true } ) ); };
  $( "fleet-map-message-send-btn" ).focus();
  tab();
  assert.ok( document.activeElement === $( "fleet-map-message-close-btn" ), "Tab left the pop-up from its end" );
  tab( true );
  assert.ok( document.activeElement === $( "fleet-map-message-send-btn" ), "Shift Tab left the pop-up from its start" );
} );

// ── The sent message's history entry, and a pop-up that moves and grows (row 1b006469) ──

const CHEECH_IDS = [ "claude.code@lupin.deepily.ai#abcd1234" ];

test( "the history card id is the job id the message is sent with, and only that one", () => {
  for ( const seat of [
    { session_id : CHEECH, project : "lupin", message_job_id : "abcd1234" },
    { session_id : CHEECH, project : "plan" },
  ] ) {
    const jobId = new URL( messagePath( seat, "hi", ME ), "http://x" ).searchParams.get( "job_id" );
    assert.deepEqual( seatSenderIds( seat ), [ `claude.code@${seat.project}.deepily.ai#${jobId}` ] );
  }
} );

test( "a delivered message is handed to the page's history once, trimmed", async () => {
  const h = await talking( blocked( { waiting_on_user : true, message_job_id : "abcd1234" } ), { delivered : true } );
  openAsk();
  box().value = "  for the history  ";
  await send();
  assert.deepEqual( h.filed, [ [ CHEECH_IDS, "for the history" ] ] );
} );

test( "a message nobody received adds no history entry", async () => {
  const h = await talking( blocked(), { delivered : false }, new Error( "HTTP 500" ) );
  openAsk();
  await send();
  await send();
  assert.equal( h.calls.length, 3, "both sends must have gone out" );
  assert.deepEqual( h.filed, [] );
} );

test( "a message delivered after the pop-up was closed is still filed", async () => {
  let release!: ( value: unknown ) => void;
  const h = await talking( blocked(), new Promise( ( r ) => { release = r; } ) );
  openAsk();
  $( "fleet-map-message-send-btn" ).click();
  $( "fleet-map-message-close-btn" ).click();
  release( { delivered : true } );
  await settle();
  assert.equal( h.filed.length, 1 );
} );

// happy-dom lays nothing out, so the drawn box is supplied: it follows the inline position once set.
async function floating( width = 320, height = 240 ): Promise<{ root: HTMLElement; head: HTMLElement; restore: () => void }> {
  const original = HTMLElement.prototype.getBoundingClientRect;
  HTMLElement.prototype.getBoundingClientRect = function ( this: HTMLElement ) {
    if ( !this.classList.contains( "fleet-map-popup" ) ) return original.call( this );
    const left = this.style.left ? parseFloat( this.style.left ) : 300;
    const top  = this.style.top ? parseFloat( this.style.top ) : 200;
    return { left, top, width, height, right : left + width, bottom : top + height, x : left, y : top } as DOMRect;
  };
  Object.assign( window, { innerWidth : 1000, innerHeight : 700 } );
  await talking();
  openAsk();
  const root = popup()!;
  return { root, head : root.querySelector( "header" )!, restore : () => { HTMLElement.prototype.getBoundingClientRect = original; } };
}

const pointer = ( type: string, target: EventTarget, x: number, y: number, button = 0 ): Event => {
  const ev = new MouseEvent( type, { clientX : x, clientY : y, button, bubbles : true, cancelable : true } );
  target.dispatchEvent( ev );
  return ev;
};
const at = ( root: HTMLElement ): [ string, string ] => [ root.style.left, root.style.top ];

test( "the size the pop-up opens at is its minimum, and it may grow to the window", async () => {
  const p = await floating();
  assert.equal( p.root.style.width, "320px", "a percent width would change when the pop-up is fixed to the window" );
  assert.deepEqual( [ p.root.style.minWidth, p.root.style.minHeight ], [ "320px", "240px" ] );
  assert.deepEqual( [ p.root.style.maxWidth, p.root.style.maxHeight ], [ "100vw", "100vh" ] );
  assert.deepEqual( at( p.root ), [ "300px", "200px" ] );
  assert.deepEqual( [ p.root.style.position, p.root.style.transform ], [ "fixed", "none" ] );
  p.restore();
} );

test( "the stylesheet gives the pop-up a resize handle measured on its border box", () => {
  const css  = readFileSync( new URL( "../../../lupin_app/static/css/shared/fleet-map.css", import.meta.url ), "utf8" );
  const rule = /^\.fleet-map-popup \{([^}]*)\}/m.exec( css )![ 1 ]!;
  assert.match( rule, /resize\s*:\s*both;/ );
  assert.match( rule, /box-sizing\s*:\s*border-box;/ );
  // 0.75rem padding and 1px border on each side, added back so the opening width is the approved one.
  assert.match( rule, /\binline-size\s*:\s*calc\(25% \+ 1\.5rem \+ 2px\);/ );
  assert.match( rule, /min-inline-size\s*:\s*calc\(17\.5rem \+ 2px\);/ );
  assert.match( rule, /overflow\s*:\s*auto;/ );
} );

test( "dragging the header moves the pop-up and keeps it inside the window; release ends the drag", async () => {
  const p = await floating();
  const down = pointer( "pointerdown", p.head.querySelector( "h3" )!, 310, 215 );
  assert.equal( down.defaultPrevented, true, "the drag would select text" );
  pointer( "pointermove", document, 110, 65 );
  assert.deepEqual( at( p.root ), [ "100px", "50px" ] );
  pointer( "pointermove", document, -500, -500 );
  assert.deepEqual( at( p.root ), [ "0px", "0px" ] );
  pointer( "pointermove", document, 5000, 5000 );
  assert.deepEqual( at( p.root ), [ "680px", "460px" ] );
  pointer( "pointerup", document, 5000, 5000 );
  pointer( "pointermove", document, 400, 400 );
  assert.deepEqual( at( p.root ), [ "680px", "460px" ] );
  p.restore();
} );

test( "a pop-up larger than the window can be dragged to show either side of it", async () => {
  const p = await floating( 1200, 900 );
  pointer( "pointerdown", p.head, 300, 200 );
  pointer( "pointermove", document, -500, -500 );
  assert.deepEqual( at( p.root ), [ "-200px", "-200px" ] );
  pointer( "pointermove", document, 900, 900 );
  assert.deepEqual( at( p.root ), [ "0px", "0px" ] );
  pointer( "pointercancel", document, 900, 900 );
  pointer( "pointermove", document, 100, 100 );
  assert.deepEqual( at( p.root ), [ "0px", "0px" ] );
  p.restore();
} );

test( "the close button, another mouse button and the text box do not start a drag", async () => {
  const p = await floating();
  pointer( "pointerdown", $( "fleet-map-message-close-btn" ), 310, 215 );
  pointer( "pointerdown", p.head, 310, 215, 2 );
  pointer( "pointerdown", box(), 310, 215 );
  pointer( "pointermove", document, 10, 10 );
  assert.deepEqual( at( p.root ), [ "300px", "200px" ] );
  p.restore();
} );

test( "closing the pop-up in the middle of a drag ends the drag", async () => {
  const p = await floating();
  pointer( "pointerdown", p.head, 310, 215 );
  $( "fleet-map-message-close-btn" ).click();
  pointer( "pointermove", document, 10, 10 );
  assert.deepEqual( at( p.root ), [ "300px", "200px" ] );
  p.restore();
} );

test( "a history that throws is reported, and the delivered message still reads as sent", async () => {
  const logged: unknown[] = [];
  const real = console.error;
  console.error = ( ...args: unknown[] ): void => { logged.push( args[ 0 ] ); };
  try {
    const h = await talking( blocked(), { delivered : true } );
    h.filed = null as never;   // the stub's push now throws
    openAsk();
    await send();
  } finally { console.error = real; }
  assert.ok( popup() === null, "the pop-up is still open" );
  assert.equal( $( "fleet-map-notice" ).textContent, "Sent to cheech." );
  assert.deepEqual( logged, [ "fleet map: the sent message was not added to the history" ] );
} );

test( "a stored message nobody received closes the pop-up, as the other two senders treat it", async () => {
  const h = await talking( blocked(), { delivered : false, notification_id : "row-1" } );
  openAsk();
  box().value = "kept";
  await send();
  assert.equal( h.filed.length, 1 );
  assert.equal( $( "fleet-map-notice" ).textContent, "Sent to cheech." );
  assert.ok( popup() === null );
} );

for ( const [ name, answer, filed ] of [
  [ "a delivered message", { delivered : true, notification_id : "row-1" }, 1 ],
  [ "a stored message nobody received", { delivered : false, notification_id : "row-1" }, 1 ],
  [ "a message nobody received and nothing stored", { delivered : false }, 0 ],
] as const ) test( `${name} is handed to the history ${filed} time(s), with the response`, async () => {
  const h = await talking( blocked(), answer );
  const replies: unknown[] = [];
  h.sentReplies = replies;
  openAsk();
  box().value = "for the history";
  await send();
  assert.equal( h.filed.length, filed );
  assert.deepEqual( replies, filed ? [ answer ] : [] );
} );
