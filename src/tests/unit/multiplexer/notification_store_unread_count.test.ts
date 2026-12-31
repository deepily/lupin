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

function build( backend : InMemoryStorage = new InMemoryStorage() ) {
  const bus     = createEventBusForTesting();
  const storage = createStorageServiceForTesting( bus, backend );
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

test( "a row counted before a page load can still be marked read, and the count drops", async () => {
  const backend = new InMemoryStorage();
  const before  = build( backend );
  before.arrive( "in-1" );
  before.arrive( "in-2" );
  before.store.flushPersistenceForTesting();

  const after = build( backend );
  assert.equal( after.store.unreadCount(), 2 );
  await after.load( "in-1" );
  after.store.markRead( "in-1" );

  assert.equal( after.store.unreadCount(), 1 );
} );

test( "a saved row that arrives again after a page load is counted once", () => {
  const backend = new InMemoryStorage();
  const before  = build( backend );
  before.arrive( "in-1" );
  before.store.flushPersistenceForTesting();

  const after = build( backend );
  after.arrive( "in-1" );

  assert.equal( after.store.unreadCount(), 1 );
} );

test( "a saved count with no ids, or an unreadable id list, starts at zero", () => {
  for ( const [ payload, version ] of [ [ { count : 4, lastSeenTs : 1 }, 1 ], [ { ids : "in-1", lastSeenTs : 1 }, 2 ] ] as const ) {
    const backend = new InMemoryStorage();
    createStorageServiceForTesting( createEventBusForTesting(), backend ).setJSON( "notifications:unread-count", payload, version );

    assert.equal( build( backend ).store.unreadCount(), 0 );
  }
} );

test( "the saved ids stop at 500, and the oldest is dropped first", () => {
  const backend = new InMemoryStorage();
  const { store, arrive } = build( backend );
  for ( let i = 1; i <= 501; i++ ) arrive( `in-${i}` );
  store.flushPersistenceForTesting();

  const saved = JSON.parse( backend.getItem( "lupin:notifications:unread-count" ) as string ).payload.ids as string[];

  assert.equal( store.unreadCount(), 500 );
  assert.equal( saved.length, 500 );
  assert.deepEqual( [ saved[ 0 ], saved[ 499 ] ], [ "in-2", "in-501" ] );
} );
