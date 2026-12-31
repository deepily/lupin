// Row d0fbb53e — an answered ask shows its prompt and reply on the card with no reload.
//
// The real stores and both real renderers. The server's `notification_responded` broadcast is emitted by hand.
// Run: npx tsx --test src/tests/unit/multiplexer/render/an_answered_ask_shows_the_reply_on_the_sender_card.test.ts

import { test, before } from "node:test";
import assert from "node:assert/strict";

import { GlobalRegistrator } from "@happy-dom/global-registrator";

import { createEventBusForTesting } from "../../../../lupin_app/static/js/multiplexer/shared/EventBus";
import { createStorageServiceForTesting, InMemoryStorage } from "../../../../lupin_app/static/js/multiplexer/shared/StorageService";
import { createStores } from "../../../../lupin_app/static/js/multiplexer/stores";
import { createNotificationStore } from "../../../../lupin_app/static/js/multiplexer/stores/NotificationStore";
import { createActionRequiredRenderer } from "../../../../lupin_app/static/js/multiplexer/render/ActionRequiredRenderer";
import { createNotificationsListRenderer } from "../../../../lupin_app/static/js/multiplexer/render";

before( () => {
  if ( typeof globalThis.document === "undefined" ) GlobalRegistrator.register();
  ( globalThis as { marked?: unknown } ).marked       = { parse : ( s: string ) => `<p>${s}</p>` };
  ( globalThis as { DOMPurify?: unknown } ).DOMPurify = { sanitize : ( s: string ) => s };
} );

const SEAT = "claude.code@lupin.deepily.ai#aaaaaaaa";
const tick = (): Promise<void> => new Promise( ( resolve ) => setTimeout( resolve, 0 ) );

function assemble( hold: Promise<void> = Promise.resolve() ) {
  const bus   = createEventBusForTesting();
  const posts : unknown[] = [];
  const stores = createStores( {
    eventBus : bus,
    storage  : createStorageServiceForTesting( bus, new InMemoryStorage() ),
    api      : { post : async ( _path: string, body: unknown ) => { posts.push( body ); await hold; return { ok : true }; }, get : async <T,>() => ( {} as T ) },
    audioContextFactory : () => { throw new Error( "no audio in this test" ); },
  } as unknown as Parameters<typeof createStores>[0] );
  const root  = document.createElement( "section" );
  const cards = document.createElement( "div" );
  cards.id    = "sender-cards-container";
  root.appendChild( cards );
  const pane  = document.createElement( "div" );
  document.body.append( root, pane );
  createNotificationsListRenderer( { eventBus : bus, stores : { notifications : stores.notifications, senders : stores.senders }, appTimezone : "UTC" } ).mount( root );
  createActionRequiredRenderer( { eventBus : bus, stores : { actionRequired : stores.actionRequired } } ).mount( pane );
  const ask = ( fields: Record<string, unknown> = {} ) => bus.emit( { type : "notification_queue_update", source : "test", ts : 1, payload : { notification : {
    id_hash : "ask-1", sender_id : SEAT, message : "proceed?", response_requested : true, response_type : "open_ended", response_default : "red",
    timeout_seconds : 600, timestamp : new Date().toISOString(), ...fields } } } );
  const answered = ( response_value: unknown, more: Record<string, unknown> = {} ) => bus.emit( { type : "notification_responded", source : "test", ts : 2,
    payload : { notification_id : "ask-1", response_value, ...more } } );
  const expire = ( more: Record<string, unknown> = {} ) => bus.emit( { type : "notification_expired", source : "test", ts : 3, payload : { notification_id : "ask-1", ...more } } );
  const bubble = ( id: string ) => root.querySelector( `.sender-message[data-id-hash="${id}"]` );
  const type   = ( value: string ) => {
    const input = pane.querySelector<HTMLInputElement>( "[data-draft='response']" )!;
    input.value = value;
    input.dispatchEvent( new Event( "input", { bubbles : true } ) );
  };
  const list = () => stores.notifications.list().map( ( n ) => [ n.id_hash, n.message, n.direction, n.action_required, n.was_expired ] );
  return { bus, stores, posts, root, pane, ask, answered, expire, bubble, type, list };
}

const ANSWERED = [ [ "ask-1", "proceed?", undefined, false, undefined ], [ "ask-1-response", "blue", "outgoing", false, undefined ] ];

test( "an ask answered here shows the prompt and the reply as soon as the broadcast lands", async () => {
  let release!: () => void;
  const ui = assemble( new Promise<void>( ( resolve ) => { release = resolve; } ) );
  ui.ask();
  assert.ok( ui.bubble( "ask-1" ) === null, "a waiting ask is not on the card" );
  ui.type( "blue" );
  ui.pane.querySelector<HTMLButtonElement>( ".action-required-btn-submit" )!.click();
  ui.answered( "blue" );   // the server broadcasts before it answers the POST
  await tick();
  assert.ok( ui.bubble( "ask-1" )?.textContent?.includes( "proceed?" ), "the prompt is not on the card" );
  const reply = ui.bubble( "ask-1-response" );
  assert.ok( reply?.textContent?.includes( "blue" ), "the reply is not on the card" );
  assert.ok( reply.classList.contains( "outgoing" ) );
  assert.ok( !reply.classList.contains( "expired-response" ) );
  release();
  await tick();
  assert.deepEqual( ui.list(), ANSWERED );
  assert.equal( ui.stores.notifications.unreadCount(), 0, "an answered ask still counts as unread" );
} );

test( "an ask answered on another device is filed from the wrapped value and its time", () => {
  const ui = assemble();
  ui.ask();
  ui.answered( { value : "blue", source : "voice" }, { responded_at : "2026-12-16T10:00:00Z", timestamp : "2026-12-16T11:00:00Z" } );
  assert.deepEqual( ui.list(), ANSWERED );
  assert.equal( ui.stores.notifications.list()[ 1 ]!.ts, Date.parse( "2026-12-16T10:00:00Z" ) );
  assert.equal( ui.stores.notifications.list()[ 0 ]!.expires_at, undefined );
  assert.equal( ui.stores.notifications.history().length, 0 );
} );

test( "the frame's timestamp dates the reply when it carries no responded_at", () => {
  const ui = assemble();
  ui.ask();
  ui.answered( "blue", { timestamp : "2026-12-16T11:00:00Z" } );
  assert.equal( ui.stores.notifications.list()[ 1 ]!.ts, Date.parse( "2026-12-16T11:00:00Z" ) );
} );

test( "a later expiry leaves the answered prompt and reply on the card", async () => {
  const ui = assemble();
  ui.ask();
  ui.answered( "blue" );
  ui.expire();
  ui.bus.emit( { type : "sys_time_update", source : "test", ts : 4, payload : {} } );
  await tick();
  assert.deepEqual( ui.list(), ANSWERED );
  assert.ok( ui.bubble( "ask-1" ) !== null );
} );

for ( const [ name, value ] of [ [ "no value", undefined ], [ "a null value", null ], [ "an empty string", "" ], [ "an object with no value", { source : "ui" } ] ] as const ) {
  test( `a broadcast with ${name} files no reply, as a reload draws none`, () => {
    const ui = assemble();
    ui.ask();
    ui.answered( value );
    assert.equal( ui.stores.notifications.list().length, 1 );
    assert.equal( ui.stores.notifications.list()[ 0 ]!.responded, true );
    assert.ok( ui.bubble( "ask-1-response" ) === null );
  } );
}

test( "the echo of text an expiry submitted is still filed as the default that applied", async () => {
  const ui = assemble();
  ui.ask();
  ui.type( "blue" );
  ui.expire();
  assert.equal( ui.stores.actionRequired.submittedAtExpiry( "ask-1" ), true );
  await tick();
  assert.equal( ui.stores.notifications.list()[ 1 ]!.message, "[Default: blue]" );
  ui.answered( "blue" );
  assert.equal( ui.stores.notifications.list()[ 1 ]!.message, "[Default: blue]" );
  assert.equal( ui.stores.notifications.list().length, 2 );
} );

test( "the echo that arrives before this page files the expiry waits for the expiry", () => {
  const ui = assemble();
  ui.ask();
  ui.type( "blue" );
  // The card expires and posts the typed text; the notification store has not heard of the expiry yet.
  ui.stores.actionRequired.submittedAtExpiry = () => true;
  ui.answered( "blue" );
  assert.equal( ui.stores.notifications.list().length, 1 );
} );

test( "an answer for an ask already moved to history files nothing", () => {
  const ui = assemble();
  ui.ask();
  ui.expire( { dismissed : true } );
  ui.answered( "blue" );
  assert.equal( ui.stores.notifications.list().length, 0 );
  assert.equal( ui.stores.notifications.history()[ 0 ]!.id_hash, "ask-1" );
} );

test( "an ask loaded from history and answered later shows its reply", async () => {
  const ui = assemble();
  await ui.stores.notifications.hydrateHistory(
    { get : async <T,>() => ( { "2026-12-16" : [ { id : "ask-1", sender_id : SEAT, message : "proceed?", timestamp : "2026-12-16T09:00:00Z", response_requested : true } ] } ) as T },
    { userEmail : "rick@example.com", effectiveHours : null, senders : [ { sender_id : SEAT, last_activity : "2026-12-16T09:00:00Z", count : 1, new_count : 0, voice_persona : null } ] },
  );
  ui.answered( "blue" );
  assert.deepEqual( ui.list(), ANSWERED );
} );

test( "the live prompt and reply carry what a reload draws", async () => {
  const live = assemble();
  live.ask( { timestamp : "2026-12-16T09:00:00Z" } );
  live.answered( "blue", { responded_at : "2026-12-16T10:00:00Z" } );
  const reload = assemble();
  await reload.stores.notifications.hydrateHistory(
    { get : async <T,>() => ( { "2026-12-16" : [ { id : "ask-1", sender_id : SEAT, message : "proceed?", timestamp : "2026-12-16T09:00:00Z", response_requested : true,
      state : "responded", responded_at : "2026-12-16T10:00:00Z", response_value : { value : "blue", source : "ui" } } ] } ) as T },
    { userEmail : "rick@example.com", effectiveHours : null, senders : [ { sender_id : SEAT, last_activity : "2026-12-16T09:00:00Z", count : 1, new_count : 0, voice_persona : null } ] },
  );
  const drawn = ( ui: ReturnType<typeof assemble> ) => ui.stores.notifications.list().map( ( n ) => [ n.id_hash, n.ts, n.sender_id, n.message, n.direction, n.action_required ] );
  assert.deepEqual( drawn( live ), drawn( reload ) );
} );

test( "a notification store built with no expiry hooks files the reply", () => {
  const bus   = createEventBusForTesting();
  const store = createNotificationStore( { bus, storage : createStorageServiceForTesting( bus, new InMemoryStorage() ), isAdmin : () => false, sharedStorage : null } as unknown as Parameters<typeof createNotificationStore>[0] );
  bus.emit( { type : "notification_queue_update", source : "test", ts : 1, payload : { notification : { id_hash : "ask-1", sender_id : SEAT, message : "proceed?", response_requested : true } } } );
  bus.emit( { type : "notification_responded", source : "test", ts : 2, payload : { notification_id : "ask-1", response_value : "blue" } } );
  assert.deepEqual( store.list().map( ( n ) => n.message ), [ "proceed?", "blue" ] );
  store.disposeForTesting();
} );
