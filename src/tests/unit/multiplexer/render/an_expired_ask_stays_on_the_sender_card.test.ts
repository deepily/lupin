// Row 431fa814 — an expired ask stays on its sender card, with unsent text as its default.
//
// The real stores and both real renderers, so the typed text travels the way it does in the page.
// Run: npx tsx --test src/tests/unit/multiplexer/render/an_expired_ask_stays_on_the_sender_card.test.ts

import { test, before } from "node:test";
import assert from "node:assert/strict";

import { GlobalRegistrator } from "@happy-dom/global-registrator";

import { createEventBusForTesting } from "../../../../lupin_app/static/js/multiplexer/shared/EventBus";
import { createStorageServiceForTesting, InMemoryStorage } from "../../../../lupin_app/static/js/multiplexer/shared/StorageService";
import { createStores } from "../../../../lupin_app/static/js/multiplexer/stores";
import { createActionRequiredRenderer } from "../../../../lupin_app/static/js/multiplexer/render/ActionRequiredRenderer";
import { createNotificationsListRenderer } from "../../../../lupin_app/static/js/multiplexer/render";

before( () => {
  if ( typeof globalThis.document === "undefined" ) GlobalRegistrator.register();
  ( globalThis as { marked?: unknown } ).marked       = { parse : ( s: string ) => `<p>${s}</p>` };
  ( globalThis as { DOMPurify?: unknown } ).DOMPurify = { sanitize : ( s: string ) => s };
} );

const SEAT = "claude.code@lupin.deepily.ai#aaaaaaaa";
const tick = (): Promise<void> => new Promise( ( resolve ) => setTimeout( resolve, 0 ) );

function assemble( refuse: boolean | Promise<never> = false ) {
  const bus   = createEventBusForTesting();
  const posts : Array<{ path: string; body: unknown }> = [];
  const stores = createStores( {
    eventBus : bus,
    storage  : createStorageServiceForTesting( bus, new InMemoryStorage() ),
    api      : { post : async ( path: string, body: unknown ) => { posts.push( { path, body } ); if ( refuse === true ) throw new Error( "grace period exceeded" ); if ( refuse ) await refuse; return { ok : true }; }, get : async <T,>() => ( {} as T ) },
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
  const ask = ( fields: Record<string, unknown> ) => bus.emit( { type : "notification_queue_update", source : "test", ts : 1, payload : { notification : {
    id_hash : "ask-1", sender_id : SEAT, message : "proceed?", response_requested : true, timeout_seconds : 600, timestamp : new Date().toISOString(), ...fields } } } );
  const expire = ( more: Record<string, unknown> = {} ) => bus.emit( { type : "notification_expired", source : "test", ts : 2, payload : { notification_id : "ask-1", ...more } } );
  const bubble = ( id: string ) => root.querySelector( `.sender-message[data-id-hash="${id}"]` );
  return { bus, stores, posts, root, pane, ask, expire, bubble };
}

test( "an expired ask keeps its prompt on the sender card with the default that applied", async () => {
  const ui = assemble();
  ui.ask( { response_type : "yes_no", response_default : "no" } );
  ui.expire();
  await tick();
  assert.ok( ui.bubble( "ask-1" )?.textContent?.includes( "proceed?" ), "the prompt is not on the card" );
  const reply = ui.bubble( "ask-1-response" );
  assert.ok( reply?.classList.contains( "expired-response" ) );
  assert.ok( reply.textContent!.includes( "[Default: no]" ) );
  assert.equal( ui.stores.notifications.history()[ 0 ]?.expired_default, "no", "the history row still says which default applied" );
  assert.deepEqual( ui.posts, [] );
  ui.expire();
  assert.equal( ui.stores.notifications.list().length, 2, "a second expiry adds nothing" );
  assert.equal( ui.stores.notifications.history().length, 1 );
} );

test( "text typed into an open-ended ask and not sent is submitted as the default at expiry", async () => {
  const ui = assemble();
  ui.ask( { response_type : "open_ended", response_default : "red" } );
  const input = ui.pane.querySelector<HTMLInputElement>( "[data-draft='response']" )!;
  input.value = "  blue  ";
  input.dispatchEvent( new Event( "input", { bubbles : true } ) );
  ui.expire();
  await tick();
  assert.deepEqual( ui.posts, [ { path : "/api/notify/response", body : { notification_id : "ask-1", response_value : "blue" } } ] );
  assert.ok( ui.bubble( "ask-1-response" )!.textContent!.includes( "[Default: blue]" ) );
} );

test( "the default prefilled in the box is submitted, as the legacy page does", async () => {
  const ui = assemble();
  ui.ask( { response_type : "open_ended", response_default : "red" } );
  ui.expire();
  await tick();
  assert.deepEqual( ui.posts.map( ( p ) => ( p.body as { response_value: string } ).response_value ), [ "red" ] );
} );

test( "a dismissed ask is not filed on the card and nothing is submitted", async () => {
  const ui = assemble();
  ui.ask( { response_type : "open_ended", response_default : "red" } );
  ui.expire( { dismissed : true } );
  await tick();
  assert.ok( ui.bubble( "ask-1-response" ) === null, "a dismissed ask drew a reply" );
  assert.deepEqual( ui.posts, [] );
} );

async function typeAndExpire( ui: ReturnType<typeof assemble>, value: string | null ) {
  ui.ask( { response_type : "open_ended", response_default : "red" } );
  if ( value !== null ) {
    const input = ui.pane.querySelector<HTMLInputElement>( "[data-draft='response']" )!;
    input.value = value;
    input.dispatchEvent( new Event( "input", { bubbles : true } ) );
  }
  ui.expire();
  await tick();
  await tick();
}

// The reply's words without the expired badge that sits in the same span.
const replyText = ( ui: ReturnType<typeof assemble> ) => {
  const text = ui.bubble( "ask-1-response" )!.querySelector( ".message-text" )!.cloneNode( true ) as Element;
  text.querySelector( ".expired-badge" )!.remove();
  return text.textContent!.trim();
};

test( "a refused submit of the untouched default shows that default as applied", async ( t ) => {
  t.mock.method( console, "warn", () => {} );
  const ui = assemble( true );
  await typeAndExpire( ui, null );
  assert.equal( replyText( ui ), "[Default: red]" );
  assert.ok( ui.bubble( "ask-1-response" )!.querySelector( ".not-delivered-badge" ) === null );
  assert.equal( ui.stores.notifications.history()[ 0 ]?.expired_default, "red" );
} );

test( "refused typed text shows the default the server applied, and names the text", async ( t ) => {
  t.mock.method( console, "warn", () => {} );
  const ui = assemble( true );
  await typeAndExpire( ui, "blue" );
  assert.equal( replyText( ui ), "[Default: red] (typed text not delivered: blue)" );
  assert.equal( ui.stores.notifications.history()[ 0 ]?.expired_default, "red" );
  assert.equal( ui.stores.notifications.list().length, 2 );
} );

test( "a refusal that lands before the card is filed still names the text", async () => {
  const ui = assemble();
  ui.ask( { response_type : "open_ended" } );
  ui.bus.emit( { type : "store_typed_default_refused", source : "test", ts : 2, payload : { id_hash : "ask-1", text : "blue" } } );
  ui.expire();
  await tick();
  assert.equal( replyText( ui ), "[Default: none] (typed text not delivered: blue)" );
} );

test( "refused typed text on an ask with no default says none applied", async ( t ) => {
  t.mock.method( console, "warn", () => {} );
  const ui = assemble( true );
  ui.ask( { response_type : "open_ended" } );
  const input = ui.pane.querySelector<HTMLInputElement>( "[data-draft='response']" )!;
  input.value = "blue";
  input.dispatchEvent( new Event( "input", { bubbles : true } ) );
  ui.expire();
  await tick();
  await tick();
  assert.equal( replyText( ui ), "[Default: none] (typed text not delivered: blue)" );
} );

test( "a Send still in flight at expiry and then refused shows the default the server applied", async () => {
  let reject!: ( err: Error ) => void;
  const ui = assemble( new Promise<never>( ( _resolve, fail ) => { reject = fail; } ) );
  ui.ask( { response_type : "open_ended", response_default : "red" } );
  const input = ui.pane.querySelector<HTMLInputElement>( "[data-draft='response']" )!;
  input.value = "blue";
  input.dispatchEvent( new Event( "input", { bubbles : true } ) );
  ui.pane.querySelector<HTMLButtonElement>( ".action-required-btn-submit" )!.click();
  ui.expire();
  await tick();
  assert.equal( replyText( ui ), "[Default: blue]", "the answer is still in flight" );
  reject( new Error( "grace period exceeded" ) );
  await tick();
  await tick();
  assert.equal( replyText( ui ), "[Default: red] (typed text not delivered: blue)" );
  assert.equal( ui.stores.notifications.history()[ 0 ]?.expired_default, "red" );
  assert.equal( ui.posts.length, 1, "the in-flight answer is not sent twice" );
} );
