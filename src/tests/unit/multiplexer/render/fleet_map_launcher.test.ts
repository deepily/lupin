// The multiplexer's fleet map wiring: the globe, the API calls and the push event.
//
// What is real: the strip markup cut from multiplexer.html, SessionStripRenderer with zero sessions,
// the event bus and the launcher. What is stubbed: the API client. Whether the CSS shows the globe on
// an empty bar needs a real browser.
//
// Run via: npx tsx --test src/tests/unit/multiplexer/render/fleet_map_launcher.test.ts

import { test, before, beforeEach } from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";

import { GlobalRegistrator } from "@happy-dom/global-registrator";
import { createEventBusForTesting } from "../../../../lupin_app/static/js/multiplexer/shared/EventBus";
import { createSessionStripRenderer } from "../../../../lupin_app/static/js/multiplexer/render/SessionStripRenderer";
import { mountFleetMap } from "../../../../lupin_app/static/js/multiplexer/render/fleetMapLauncher";
import { handleApproveLinkClick, handleViewLinkClick } from "../../../../lupin_app/static/js/multiplexer/render/approveLink";
import { ApiError } from "../../../../lupin_app/static/js/multiplexer/api/ApiClient";

const PAGE    = new URL( "../../../../lupin_app/static/html/multiplexer.html", import.meta.url );
const FIXTURE = JSON.parse( readFileSync( new URL( "../../shared/fixtures/fleet_map_snapshot.json", import.meta.url ), "utf8" ) );

before( () => {
  if ( typeof globalThis.document === "undefined" ) GlobalRegistrator.register();
} );

beforeEach( () => {
  const page = new DOMParser().parseFromString( readFileSync( PAGE, "utf8" ), "text/html" );
  document.body.innerHTML = page.querySelector( "#cc-session-strip" )!.outerHTML;
  globalThis.localStorage?.clear();
} );

// The three things the message pop-up borrows from the page, with a recorder that only keeps notes.
function lent( notes: string[] = [] ) {
  let active: string | null = null;
  let cancelled: ( () => void ) | undefined;
  return {
    userEmail : () => "rick@example.test",
    authToken : () => "token",
    recorder  : {
      startRecording     : async ( o: { contextId: string; authToken?: string | null; onCancel?: () => void } ) => { active = o.contextId; cancelled = o.onCancel; notes.push( `start ${o.contextId} ${o.authToken}` ); },
      stopRecording      : async ( id: string ) => { active = null; notes.push( `stop ${id}` ); },
      getActiveContextId : () => active,
      // The real manager tells the mic about a cancel, which puts the button back to idle.
      cancelRecording    : ( id: string ) => { active = null; notes.push( `cancel ${id}` ); cancelled?.(); },
    },
  };
}

function wired(): { calls: string[]; bus: ReturnType<typeof createEventBusForTesting>; map: ReturnType<typeof mountFleetMap> } {
  const calls: string[] = [];
  const bus = createEventBusForTesting();
  const map = mountFleetMap( {
    doc          : document,
    api          : {
      get  : async <T>( path: string ) => { calls.push( `GET ${path}` ); return structuredClone( FIXTURE ) as T; },
      post : async <T>( path: string ) => { calls.push( `POST ${path}` ); return structuredClone( FIXTURE ) as T; },
    },
    eventBus     : bus,
    sender       : { transitionTask : async () => ( { ok : true } as never ) },
    reader       : async () => null,
    approveLinks : { handleApproveLinkClick, handleViewLinkClick },
    ...lent(),
  } );
  return { calls, bus, map };
}

const settle = (): Promise<void> => new Promise( ( r ) => setImmediate( r ) );

test( "with no sessions the strip is hidden and the globe is still on it", () => {
  const strip = createSessionStripRenderer( {
    eventBus : createEventBusForTesting(),
    stores   : { strip : { list : () => [], get : () => undefined } },
  } );
  strip.mount( document.body );
  const bar = document.querySelector( "#cc-session-strip" )!;
  assert.equal( bar.hasAttribute( "hidden" ), true );
  const globe = bar.querySelector( "#cc-strip-toggles > #fleet-map-globe-btn" )!;
  assert.equal( globe.getAttribute( "data-testid" ), "fleet-map-globe-btn" );
  assert.equal( globe.classList.contains( "fleet-map-globe" ), true );
  strip.unmount();
} );

test( "the globe opens the overlay on the body; refresh posts through the API client", async () => {
  const { calls, map } = wired();
  document.querySelector<HTMLElement>( "#fleet-map-globe-btn" )!.click();
  await settle();
  assert.ok( document.querySelector( '[data-testid="fleet-map-overlay"]' )!.parentElement === document.body, "document.querySelector is not document.body" );
  document.querySelector<HTMLElement>( '[data-testid="fleet-map-refresh-btn"]' )!.click();
  await settle();
  assert.deepEqual( calls, [ "GET /api/fleet/map", "POST /api/fleet/refresh" ] );
  document.querySelector<HTMLElement>( '[data-testid="fleet-map-clipboard-btn"]' )!.click();
  map.close();
} );

test( "the page ships the globe disabled, and wiring it enables it", async () => {
  const globe = (): HTMLButtonElement => document.querySelector<HTMLButtonElement>( "#fleet-map-globe-btn" )!;
  assert.equal( globe().disabled, true );
  globe().click();
  await settle();
  assert.equal( document.querySelectorAll( '[data-testid="fleet-map-overlay"]' ).length, 0 );
  const { map } = wired();
  assert.equal( globe().disabled, false );
  globe().click();
  await settle();
  assert.equal( document.querySelectorAll( '[data-testid="fleet-map-overlay"]' ).length, 1 );
  map.close();
} );

test( "a fleet_report_update event repaints a card of the open overlay", async () => {
  const { bus, map } = wired();
  map.open();
  await settle();
  bus.emit( { type : "fleet_report_update", payload : { seat : { ...FIXTURE.seats[ 2 ], headline : "Back now." } }, timestamp : 0 } as never );
  assert.match( document.querySelector( '[data-testid="fleet-map-overlay"]' )!.textContent!, /Back now\./ );
  map.close();
} );

test( "a page without the globe fails at boot", () => {
  document.body.replaceChildren();
  assert.throws( wired, /#fleet-map-globe-btn not found/ );
} );

test( "the API client's 404 for the map route leads to the stored reports", async () => {
  const calls: string[] = [];
  const map = mountFleetMap( {
    doc          : document,
    api          : {
      get  : async <T>( path: string ) => {
        calls.push( path );
        if ( path === "/api/fleet/map" ) throw new ApiError( 404, path, "Not Found" );
        return { count : 0, reports : [] } as T;
      },
      post : async <T>() => ( {} as T ),
    },
    eventBus     : createEventBusForTesting(),
    sender       : { transitionTask : async () => ( { ok : true } as never ) },
    reader       : async () => null,
    approveLinks : { handleApproveLinkClick, handleViewLinkClick },
    ...lent(),
  } );
  map.open();
  await settle();
  await settle();
  assert.deepEqual( calls, [ "/api/fleet/map", "/api/fleet/reports" ] );
  assert.match( document.querySelector( '[data-testid="fleet-map-overlay"]' )!.textContent!, /No reports yet\./ );
  map.close();
} );

test( "the message pop-up dictates with the page's recorder and sends through the API client as the signed-in user", async () => {
  const blocked = structuredClone( FIXTURE );
  blocked.seats[ 0 ].waiting_on_user = true;
  blocked.seats[ 0 ].questions       = [ { text : "t", expired : false, row : null, source : "hold", ask : "Waiting on you: cheech has paused until you answer", title : null } ];
  const posts: string[] = [];
  const notes: string[] = [];
  const bus   = createEventBusForTesting();
  const filed: any[] = [];
  bus.on( "operator_message_sent", ( e ) => filed.push( e.payload ) );
  const map = mountFleetMap( {
    doc          : document,
    api          : {
      get  : async <T>() => structuredClone( blocked ) as T,
      post : async <T>( path: string ) => { posts.push( path ); return { delivered : true } as T; },
    },
    eventBus     : bus,
    sender       : { transitionTask : async () => ( { ok : true } as never ) },
    reader       : async () => null,
    approveLinks : { handleApproveLinkClick, handleViewLinkClick },
    ...lent( notes ),
  } );
  const $ = ( id: string ): HTMLElement => document.querySelector<HTMLElement>( `[data-testid="${id}"]` )!;
  map.open();
  await settle();
  $( "fleet-map-message-btn" ).click();
  const escape = (): void => { document.dispatchEvent( new KeyboardEvent( "keydown", { key : "Escape" } ) ); };
  $( "fleet-map-message-mic-btn" ).click();
  escape();
  assert.deepEqual( notes, [ "start fleet-map-message token", "cancel fleet-map-message" ] );
  assert.ok( $( "fleet-map-message-popup" ) !== null, "cancelling the dictation closed the pop-up" );
  $( "fleet-map-message-send-btn" ).click();
  await settle();
  assert.equal( posts.length, 1 );
  assert.equal( new URL( posts[ 0 ]!, "http://x" ).searchParams.get( "sender_id" ), "rick@example.test" );
  map.close();
  assert.equal( filed.length, 1, "the delivered message was not announced" );
  assert.equal( filed[ 0 ].message, "Want to walk me through your blockers?" );
  assert.match( filed[ 0 ].sender_ids[ 0 ], /^claude\.code@.+\.deepily\.ai#.{8}$/ );
} );
