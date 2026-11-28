// Guard — the Action Required card's ✕.
//
// The ✕ dismisses the prompt without answering it, on every card type. It posts `dismissed: true`
// and no response value, so the server settles the card with no answer and no default.
// Until 27 Nov 2026 it answered with the card's default, which approved a default-"yes" approval card.

import { test, before } from "node:test";
import assert from "node:assert/strict";
import { GlobalRegistrator } from "@happy-dom/global-registrator";

import { createEventBusForTesting } from "../../../../lupin_app/static/js/multiplexer/shared/EventBus";
import {
  createActionRequiredStore,
} from "../../../../lupin_app/static/js/multiplexer/stores/ActionRequiredStore";
import {
  createActionRequiredRenderer,
  AR_CANCEL_TITLE,
} from "../../../../lupin_app/static/js/multiplexer/render/ActionRequiredRenderer";
import type { ActionRequiredItem } from "../../../../lupin_app/static/js/multiplexer/shared/types";

before( () => {
  if ( typeof globalThis.document === "undefined" ) GlobalRegistrator.register();
} );

function item( over: Partial<ActionRequiredItem> ): ActionRequiredItem {
  return { id_hash: "a1", prompt: "p", response_type: "open_ended", questions: [], expires_at: 1,
           timeout_seconds: 30, state: "pending", ...over };
}

// ---------------------------------------------------------------------------
// The button, over the real store and a recording api
// ---------------------------------------------------------------------------

function mounted( notification: Record<string, unknown>, reject = false ) {
  const bus   = createEventBusForTesting();
  const posts: Array<{ path: string; body: Record<string, unknown> }> = [];
  const store = createActionRequiredStore( {
    bus,
    api: { post: async ( path, body ) => {
      posts.push( { path, body: body as Record<string, unknown> } );
      if ( reject ) throw new Error( "refused" );
      return {} as never;
    } },
    setIntervalFn : () => 0, clearIntervalFn : () => {},
    setTimeoutFn  : () => 0, clearTimeoutFn  : () => {},
    nowFn         : () => 1_700_000_000_000,
  } );
  const renderer = createActionRequiredRenderer( { eventBus: bus, stores: { actionRequired: store } } );
  const root = document.createElement( "div" );
  document.body.appendChild( root );
  renderer.mount( root );
  bus.emit( { type: "notification_queue_update", source: "test", ts: 0,
              payload: { notification: { id_hash: "a1", message: "Proceed?", response_requested: true,
                                         timeout_seconds: 60, ...notification } } } as never );
  return { root, store, posts, renderer, bus };
}

const flush = (): Promise<void> => new Promise( ( r ) => setTimeout( r, 0 ) );

function cancelButton( root: ParentNode ): HTMLButtonElement {
  const btn = root.querySelector<HTMLButtonElement>( ".action-required-header .action-required-cancel-btn" );
  assert.ok( btn, "the card header carries no ✕" );
  return btn;
}

test( "🔴 the ✕ leads the card header, titled as legacy's", () => {
  const m = mounted( { response_type: "yes_no" } );
  const btn = cancelButton( m.root );
  assert.equal( btn.textContent, "✕" );
  assert.equal( btn.title, AR_CANCEL_TITLE );
  assert.equal( btn.type, "button" );
  assert.equal( btn.parentElement!.firstElementChild === btn, true, "the ✕ must open the header, as legacy's does" );
  m.renderer.unmount();
} );

for ( const type of [ "yes_no", "open_ended", "multiple_choice", "open_ended_batch" ] ) {
  test( `🔴 clicking ✕ on a ${type} card with a default sends no answer`, async () => {
    const m = mounted( { response_type: type, response_default: "yes" } );
    cancelButton( m.root ).click();
    await flush();
    assert.equal( m.posts.length, 1 );
    assert.equal( m.posts[ 0 ]!.path, "/api/notify/response" );
    assert.deepEqual( m.posts[ 0 ]!.body, { notification_id: "a1", dismissed: true } );
    assert.equal( m.store.getById( "a1" )!.state, "expired" );
    assert.equal( m.store.getById( "a1" )!.response, undefined, "a dismissed card shows no default as its answer" );
    m.renderer.unmount();
  } );
}

test( "a refused dismissal leaves the card retryable, with its ✕ still there", async () => {
  const m = mounted( { response_type: "open_ended" }, true );
  cancelButton( m.root ).click();
  await flush();
  assert.equal( m.store.getById( "a1" )!.state, "failed" );
  assert.ok( m.root.querySelector( ".action-required-error-stripe" ) );
  cancelButton( m.root ).click();
  await flush();
  assert.equal( m.posts.length, 2, "a failed card can be dismissed again" );
  m.renderer.unmount();
} );

test( "dismissing an unknown id, or a card already finishing, is refused and posts nothing", async () => {
  const m = mounted( { response_type: "yes_no" } );
  await assert.rejects( () => m.store.dismissAndAwait( "nope" ), /Unknown action_required id/ );
  await m.store.dismissAndAwait( "a1" );
  await assert.rejects( () => m.store.dismissAndAwait( "a1" ), /Cannot dismissAndAwait in state expired/ );
  assert.equal( m.posts.length, 1 );
  m.renderer.unmount();
} );

for ( const dismissed of [ true, false ] ) {
  test( `a server expiry with dismissed=${dismissed} ${dismissed ? "takes no" : "takes the"} default`, () => {
    const m = mounted( { response_type: "yes_no", response_default: "yes" } );
    m.bus.emit( { type: "notification_expired", source: "test", ts: 0, payload: { id_hash: "a1", dismissed } } as never );
    assert.equal( m.store.getById( "a1" )!.response, dismissed ? undefined : "yes" );
    m.renderer.unmount();
  } );
}

for ( const reject of [ false, true ] ) {
  test( `the server's expiry arriving while the dismissal is ${reject ? "refused" : "posting"} finishes the card once`, async () => {
    const m = mounted( { response_type: "yes_no", response_default: "yes" }, reject );
    const pending = m.store.dismissAndAwait( "a1" );
    m.bus.emit( { type: "notification_expired", source: "test", ts: 0, payload: { id_hash: "a1", dismissed: true } } as never );
    if ( reject ) await assert.rejects( () => pending, /refused/ ); else await pending;
    assert.equal( m.store.getById( "a1" )!.state, "expired" );
    m.renderer.unmount();
  } );
}
