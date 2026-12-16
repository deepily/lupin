// Row 7e02303e — a reloaded page says an ask expired and which default applied.
//
// The real store loads the server's rows and the real list renderer draws them.
// Run: npx tsx --test src/tests/unit/multiplexer/render/an_expired_ask_is_drawn_as_expired_after_a_reload.test.ts

import { test, before } from "node:test";
import assert from "node:assert/strict";

import { GlobalRegistrator } from "@happy-dom/global-registrator";

import { createEventBusForTesting } from "../../../../lupin_app/static/js/multiplexer/shared/EventBus";
import { createStorageServiceForTesting, InMemoryStorage } from "../../../../lupin_app/static/js/multiplexer/shared/StorageService";
import { createNotificationStore } from "../../../../lupin_app/static/js/multiplexer/stores/NotificationStore";
import { createNotificationsListRenderer } from "../../../../lupin_app/static/js/multiplexer/render";
import type { SenderRecord } from "../../../../lupin_app/static/js/multiplexer/shared/types";

before( () => {
  if ( typeof globalThis.document === "undefined" ) GlobalRegistrator.register();
  ( globalThis as { marked?: unknown } ).marked       = { parse : ( s: string ) => `<p>${s}</p>` };
  ( globalThis as { DOMPurify?: unknown } ).DOMPurify = { sanitize : ( s: string ) => s };
} );

const SEAT = "claude.code@lupin.deepily.ai#aaaaaaaa";
const AT   = "2026-11-30T18:00:00Z";

for ( const [ label, stored, shown ] of [
  [ "with a default",    { value : "no", source : "timeout_default" }, "[Default: no]" ],
  [ "with no default",   null,                                         "[Default: none]" ],
] as const ) {
  test( `an ask that expired ${label} is drawn with an EXPIRED badge and ${shown}`, async () => {
    const bus   = createEventBusForTesting();
    const store = createNotificationStore( { bus, storage : createStorageServiceForTesting( bus, new InMemoryStorage() ), isAdmin : () => false, nowFn : () => Date.parse( AT ) + 1000 } );
    const sender: SenderRecord = { sender_id : SEAT, last_activity : AT, count : 1, new_count : 0, voice_persona : null };
    const row = { id : "ask-1", sender_id : SEAT, timestamp : AT, message : "proceed?", state : "expired", response_requested : true, response_value : stored };
    await store.hydrateHistory(
      { get : async <T>() => ( { "2026-11-30" : [ row ] } ) as T },
      { userEmail : "rick@example.com", effectiveHours : null, senders : [ sender ] },
    );
    const root  = document.createElement( "section" );
    const cards = document.createElement( "div" );
    cards.id    = "sender-cards-container";
    root.appendChild( cards );
    createNotificationsListRenderer( { eventBus : bus, stores : { notifications : store, senders : { list : () => [ sender ] } }, appTimezone : "UTC" } ).mount( root );

    const reply = root.querySelector( '.sender-message[data-id-hash="ask-1-response"]' );
    assert.ok( reply !== null, "the reply bubble was not drawn" );
    assert.ok( reply.classList.contains( "expired-response" ) );
    assert.equal( reply.querySelector( ".expired-badge" )?.textContent, "EXPIRED" );
    assert.ok( reply.querySelector( ".message-text" )!.textContent!.includes( shown ) );
  } );
}
