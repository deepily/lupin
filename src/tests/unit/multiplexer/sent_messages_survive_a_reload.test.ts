// Stored sent messages in the multiplexer.
//
// A stored send loads as the user's own, once. An undelivered one is marked, live and after a reload.
// Run: npx tsx --test src/tests/unit/multiplexer/sent_messages_survive_a_reload.test.ts

import { test, before } from "node:test";
import assert from "node:assert/strict";

import { GlobalRegistrator } from "@happy-dom/global-registrator";

import { createEventBusForTesting } from "../../../lupin_app/static/js/multiplexer/shared/EventBus";
import { createStorageServiceForTesting, InMemoryStorage } from "../../../lupin_app/static/js/multiplexer/shared/StorageService";
import { createNotificationStore } from "../../../lupin_app/static/js/multiplexer/stores/NotificationStore";
import { renderNotificationItem } from "../../../lupin_app/static/js/multiplexer/render/templates/notificationItem";
import { sentReceipt } from "../../../lupin_app/static/js/multiplexer/shared/types";

before( () => {
  if ( typeof globalThis.document === "undefined" ) GlobalRegistrator.register();
  ( globalThis as { marked?: unknown } ).marked       = { parse : ( s: string ) => `<p>${s}</p>` };
  ( globalThis as { DOMPurify?: unknown } ).DOMPurify = { sanitize : ( s: string ) => s };
} );

const SEAT = "claude.code@lupin.deepily.ai#aaaaaaaa";
const AT   = "2026-11-30T18:00:00Z";

function setup() {
  const bus   = createEventBusForTesting();
  const store = createNotificationStore( { bus, storage : createStorageServiceForTesting( bus, new InMemoryStorage() ), isAdmin : () => false, nowFn : () => Date.parse( AT ) + 1000 } );
  const sent  = ( payload: object ): void => { bus.emit( { type : "operator_message_sent", payload : { sender_ids : [ SEAT ], message : "hello seat", ...payload }, source : "test", ts : 1 } ); };
  const load  = ( ...rows: object[] ) => store.hydrateHistory(
    { get : async <T>() => ( { "2026-11-30" : rows.map( ( row ) => ( { sender_id : SEAT, timestamp : AT, ...row } ) ) } ) as T },
    { userEmail : "rick@example.com", effectiveHours : null, senders : [ { sender_id : SEAT, last_activity : AT, count : 1, new_count : 0, voice_persona : null } ] },
  );
  return { store, sent, load };
}

const STORED = { id : "row-1", message : "hello seat", operator_sent : true, not_delivered : false };

test( "a stored sent message loads as the user's own, and the seat's row does not", async () => {
  const { store, load } = setup();
  await load( STORED, { id : "row-2", message : "from the seat" } );
  assert.deepEqual( store.list().map( ( n ) => [ n.id_hash, n.direction, n.not_delivered ] ), [ [ "row-1", "outgoing", undefined ], [ "row-2", undefined, undefined ] ] );
} );

test( "a stored message nobody received loads marked", async () => {
  const { store, load } = setup();
  await load( { ...STORED, not_delivered : true } );
  assert.equal( store.list()[ 0 ]!.not_delivered, true );
} );

test( "the live entry takes the stored row's id, so the history load adds no second one", async () => {
  const { store, sent, load } = setup();
  sent( { notification_id : "row-1" } );
  await load( STORED );
  assert.deepEqual( store.list().map( ( n ) => n.id_hash ), [ "row-1" ] );
} );

test( "a send announced after the history already holds its row adds nothing", async () => {
  const { store, sent, load } = setup();
  await load( STORED );
  sent( { notification_id : "row-1" } );
  assert.deepEqual( store.list().map( ( n ) => n.id_hash ), [ "row-1" ] );
} );

test( "a live send nobody received is marked", () => {
  const { store, sent } = setup();
  sent( { notification_id : "row-1", delivered : false } );
  assert.equal( store.list()[ 0 ]!.not_delivered, true );
} );

test( "only an undelivered message carries the badge", () => {
  const base = { id_hash : "x", ts : 1, sender_id : SEAT, message : "m", action_required : false, direction : "outgoing" as const };
  for ( const extra of [ {}, { progress_group_id : "pg-00000000" } ] ) {
    assert.equal( renderNotificationItem( { ...base, ...extra, not_delivered : true }, { appTimezone : "UTC" } ).querySelector( ".not-delivered-badge" )?.textContent, "not delivered" );
    assert.ok( renderNotificationItem( { ...base, ...extra }, { appTimezone : "UTC" } ).querySelector( ".not-delivered-badge" ) === null );
  }
} );

test( "the receipt takes only a string id and a false verdict", () => {
  assert.deepEqual( sentReceipt( { notification_id : "n", delivered : false } ), { notification_id : "n", delivered : false } );
  assert.deepEqual( sentReceipt( { notification_id : null, delivered : true } ), {} );
  assert.deepEqual( sentReceipt( null ), {} );
} );
