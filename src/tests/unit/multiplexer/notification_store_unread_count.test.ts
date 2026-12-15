// Only a live arrival may lower the unread count (row 550855ec).
//
// The operator's own sends and history-loaded rows never raised it.
import { test } from "node:test";
import assert from "node:assert/strict";

import { createEventBusForTesting } from "../../../lupin_app/static/js/multiplexer/shared/EventBus";
import { createStorageServiceForTesting, InMemoryStorage } from "../../../lupin_app/static/js/multiplexer/shared/StorageService";
import { createNotificationStore } from "../../../lupin_app/static/js/multiplexer/stores/NotificationStore";

const SEAT = "claude.code@lupin.deepily.ai#aaaaaaaa";
const AT   = "2026-12-14T12:00:00Z";

function build() {
  const bus     = createEventBusForTesting();
  const storage = createStorageServiceForTesting( bus, new InMemoryStorage() );
  const store   = createNotificationStore( { bus, storage, nowFn : () => Date.parse( "2026-12-14T12:00:01Z" ), isAdmin : () => false } );
  const arrive  = ( id : string ) => bus.emit( { type : "notification_queue_update", payload : { notification : { id_hash : id, message : "from the seat", sender_id : SEAT } }, source : "test", ts : 1 } );
  const send    = ( id : string ) => bus.emit( { type : "operator_message_sent", payload : { sender_ids : [ SEAT ], message : "mine", notification_id : id }, source : "test", ts : 2 } );
  const load    = ( id : string ) => store.hydrateHistory(
    { get : async <T>() => ( { "2026-12-14" : [ { id, message : "from before", sender_id : SEAT, timestamp : AT } ] } ) as T },
    { userEmail : "op@example.com", effectiveHours : null, senders : [ { sender_id : SEAT, last_activity : AT, count : 1, new_count : 0, voice_persona : null } ] },
  );
  const ids = () => store.list().map( ( n ) => n.id_hash );
  return { bus, store, arrive, send, load, ids };
}

test( "removing my own sent message leaves the unread message counted", () => {
  const { store, arrive, send, ids } = build();
  arrive( "in-1" );
  send( "out-1" );
  assert.equal( store.unreadCount(), 1, "one unread arrival; my own send adds none" );

  store.removeByIdHashes( [ "out-1" ] );

  assert.deepEqual( ids(), [ "in-1" ] );
  assert.equal( store.unreadCount(), 1, "the seat's message is still unread" );
} );

test( "removing a row loaded from history leaves the unread message counted", async () => {
  const { store, arrive, load, ids } = build();
  await load( "old-1" );
  arrive( "in-1" );
  assert.equal( store.unreadCount(), 1 );

  store.removeByIdHashes( [ "old-1" ] );

  assert.deepEqual( ids(), [ "in-1" ] );
  assert.equal( store.unreadCount(), 1, "the new message is still unread" );
} );

test( "marking a history row or my own send as read leaves the unread message counted", async () => {
  const { store, arrive, send, load } = build();
  await load( "old-1" );
  arrive( "in-1" );
  send( "out-1" );

  store.markRead( "old-1" );
  store.markRead( "out-1" );

  assert.equal( store.unreadCount(), 1 );
} );

test( "expiring a history row leaves the unread message counted", async () => {
  const { bus, store, arrive, load, ids } = build();
  await load( "old-1" );
  arrive( "in-1" );

  bus.emit( { type : "notification_expired", payload : { id_hash : "old-1" }, source : "test", ts : 3 } );

  assert.deepEqual( ids(), [ "in-1" ] );
  assert.equal( store.unreadCount(), 1 );
} );

test( "an unread arrival reloaded from history after a reset still stops counting when removed", async () => {
  const { store, arrive, load } = build();
  arrive( "in-1" );
  store.resetHistoryHydration();
  await load( "in-1" );
  assert.equal( store.unreadCount(), 1 );

  store.removeByIdHashes( [ "in-1" ] );

  assert.equal( store.unreadCount(), 0 );
} );
