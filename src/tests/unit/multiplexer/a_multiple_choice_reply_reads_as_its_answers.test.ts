// A multiple-choice or batch reply reads as its answers on the sender card (row ca7df53d).
//
// The server stores it as a JSON string. Covered: the live response, the history load, and an ask that expired.
// Run: npx tsx --test src/tests/unit/multiplexer/a_multiple_choice_reply_reads_as_its_answers.test.ts

import { test, before } from "node:test";
import assert from "node:assert/strict";

import { GlobalRegistrator } from "@happy-dom/global-registrator";

import { createEventBusForTesting } from "../../../lupin_app/static/js/multiplexer/shared/EventBus";
import { createStorageServiceForTesting, InMemoryStorage } from "../../../lupin_app/static/js/multiplexer/shared/StorageService";
import { createNotificationStore } from "../../../lupin_app/static/js/multiplexer/stores/NotificationStore";
import { renderNotificationItem } from "../../../lupin_app/static/js/multiplexer/render/templates/notificationItem";

before( () => {
  if ( typeof globalThis.document === "undefined" ) GlobalRegistrator.register();
  ( globalThis as { marked?: unknown } ).marked       = { parse : ( s: string ) => `<p>${s}</p>` };
  ( globalThis as { DOMPurify?: unknown } ).DOMPurify = { sanitize : ( s: string ) => s };
} );

const SEAT   = "claude.code@lupin.deepily.ai#aaaaaaaa";
const AT     = "2026-11-30T18:00:00Z";
const STORED = '{"answers": {"Tiers": ["unit", "e2e"], "Venue": "dev"}}';
const SHOWN  = "unit, e2e • dev";

function setup() {
  const bus   = createEventBusForTesting();
  const store = createNotificationStore( { bus, storage : createStorageServiceForTesting( bus, new InMemoryStorage() ), isAdmin : () => false, nowFn : () => Date.parse( AT ) + 1000 } );
  const emit  = ( type: string, payload: object ): void => { bus.emit( { type, payload, source : "test", ts : 1 } as never ); };
  const ask   = ( over: object = {} ): void => emit( "notification_queue_update", { notification : { id_hash : "ask", sender_id : SEAT, message : "which?", timestamp : AT, response_requested : true, timeout_seconds : 60, ...over } } );
  const load  = ( ...rows: object[] ) => store.hydrateHistory(
    { get : async <T>() => ( { "2026-11-30" : rows.map( ( row ) => ( { id : "ask", sender_id : SEAT, message : "which?", timestamp : AT, ...row } ) ) } ) as T },
    { userEmail : "rick@example.com", effectiveHours : null, senders : [ { sender_id : SEAT, last_activity : AT, count : 1, new_count : 0, voice_persona : null } ] },
  );
  const reply = () => store.list().find( ( n ) => n.id_hash === "ask-response" )!;
  return { store, emit, ask, load, reply };
}

const textOf = ( n: Parameters<typeof renderNotificationItem>[0] ): string =>
  renderNotificationItem( n, { appTimezone : "UTC" } ).querySelector( ".message-text" )!.textContent!.trim();

for ( const [ label, payload ] of [ [ "a string", STORED ], [ "a { value } object", { value : STORED } ] ] as const ) {
  test( `live: a response sent as ${label} shows the answers`, () => {
    const ctx = setup();
    ctx.ask();
    ctx.emit( "notification_responded", { id_hash : "ask", response_value : payload } );
    assert.equal( textOf( ctx.reply() ), SHOWN );
  } );
}

test( "reload: a stored response shows the answers", async () => {
  const ctx = setup();
  await ctx.load( { response_value : { value : STORED } } );
  assert.equal( textOf( ctx.reply() ), SHOWN );
} );

test( "reload: a default applied at expiry shows the answers", async () => {
  const ctx = setup();
  await ctx.load( { response_value : { value : STORED, source : "timeout_default" } } );
  assert.equal( ctx.reply().message, `[Default: ${SHOWN}]` );
} );

test( "live: an expired ask shows its default's answers, on the card and in history", () => {
  const ctx = setup();
  ctx.ask( { response_default : STORED } );
  ctx.emit( "notification_expired", { id_hash : "ask" } );
  assert.equal( ctx.reply().message, `[Default: ${SHOWN}]` );
  assert.equal( ctx.store.history()[ 0 ]!.expired_default, SHOWN );
} );

test( "live: a refused typed text leaves the applied default readable", () => {
  const ctx = setup();
  ctx.ask( { response_default : STORED } );
  ctx.emit( "notification_expired", { id_hash : "ask" } );
  ctx.emit( "store_typed_default_refused", { id_hash : "ask", text : "my own words" } );
  assert.equal( ctx.reply().message, `[Default: ${SHOWN}] (typed text not delivered: my own words)` );
  assert.equal( ctx.store.history()[ 0 ]!.expired_default, SHOWN );
} );

test( "a plain reply is unchanged, live and after a reload", async () => {
  const live = setup();
  live.ask();
  live.emit( "notification_responded", { id_hash : "ask", response_value : "yes" } );
  assert.equal( live.reply().message, "yes" );
  const loaded = setup();
  await loaded.load( { response_value : { value : "yes" } } );
  assert.equal( loaded.reply().message, "yes" );
} );

test( "live: a refused typed text on an ask with no default still says none", () => {
  const ctx = setup();
  ctx.ask();
  ctx.emit( "notification_expired", { id_hash : "ask" } );
  ctx.emit( "store_typed_default_refused", { id_hash : "ask", text : "my own words" } );
  assert.equal( ctx.reply().message, "[Default: none] (typed text not delivered: my own words)" );
} );
