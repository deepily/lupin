// A card that ran out while it waited must not come back as live.
//
// A podcast's Script Review card expired behind another card. The expiry event was ignored,
// because a queued card has no full card on the page. Answering the front card then activated
// the dead one with a fresh countdown, and a Cancel on it looked like it counted.

import { test, before, beforeEach, afterEach } from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";
import { dirname, resolve } from "node:path";
import vm from "node:vm";

import { publishOnWindow } from "../../../lupin_app/static/js/shared/row-stamp.js";
import { GlobalRegistrator } from "@happy-dom/global-registrator";

const HERE = dirname( fileURLToPath( import.meta.url ) );
const NOTIFICATIONS_JS = resolve( HERE, "../../../lupin_app/static/js/notifications.js" );

before( () => {
  if ( typeof globalThis.document === "undefined" ) GlobalRegistrator.register();
  publishOnWindow( window );
  const source  = readFileSync( NOTIFICATIONS_JS, "utf8" );
  const initIdx = source.indexOf( "// Initialize when DOM is ready" );
  assert.ok( initIdx > 0, "bottom-of-file init marker must be found" );
  vm.runInThisContext( source.slice( 0, initIdx ) + "\n;globalThis.NotificationsUI = NotificationsUI;", { filename: NOTIFICATIONS_JS } );
} );

const T0 = 1_800_000_000_000;
let now: number;
let realNow: () => number;
let ui: any;

beforeEach( () => {
  now      = T0;
  realNow  = Date.now;
  Date.now = () => now;
  document.body.innerHTML = "";

  const Ctor = ( globalThis as any ).NotificationsUI;
  ui = Object.create( Ctor.prototype );
  Object.assign( ui, {
    actionRequiredNotifications : new Map(),
    actionRequiredQueue         : [],
    activeActionRequiredId      : null,
    activeTTSItem               : null,
    focusModeNotificationId     : null,
    keyboardListenerActive      : true,
    countdownTimers             : new Map(),
    activated                   : [],
    routed                      : [],
  } );
  for ( const name of [ "log", "error", "ensureActionRequiredExpanded", "updateActionRequiredCount", "saveActionRequiredState",
                        "startCountdownTimer", "playActivatedNotificationTTS", "recalculateQueuePositions", "exitTTSFocusMode" ] ) ui[ name ] = () => {};
  ui.renderActionRequiredNotification = ( n: any ) => { ui.activated.push( n.id ); };
  ui.renderMinimizedNotificationDOM   = ( n: any ) => {
    const el = document.createElement( "div" );
    el.id = `action-required-minimized-${n.id}`;
    document.body.appendChild( el );
  };
  ui.routeCompletedNotification = ( n: any, value: any, expired: boolean ) => { ui.routed.push( [ n.id, value, expired ] ); };
} );

afterEach( () => { Date.now = realNow; } );

const card = ( id: string, timeout_seconds: number, extra: object = {} ) => ( { id, timeout_seconds, ...extra } );

/** A in front with ten minutes, B behind it with one. */
function twoCards(): void {
  ui.addActionRequiredNotification( card( "A", 600 ) );
  ui.addActionRequiredNotification( card( "B", 60, { response_default: "Approve" } ) );
}

/** Finish the front card the way the response path does: drop it and promote the next. */
function answerFront(): void {
  ui.actionRequiredNotifications.delete( "A" );
  ui.activeActionRequiredId = null;
  ui.activateNextNotification();
}

test( "a queued card past its expiry is not activated when the card in front is answered", () => {
  twoCards();
  now = T0 + 300_000;
  answerFront();

  assert.deepEqual( ui.activated, [ "A" ], "the expired card was drawn as live" );
  assert.equal( ui.activeActionRequiredId, null );
  assert.equal( ui.actionRequiredNotifications.has( "B" ), false );
  assert.deepEqual( ui.routed, [ [ "B", "Approve", true ] ], "it was not filed as expired with its default" );
  assert.equal( document.querySelectorAll( "#action-required-minimized-B" ).length, 0 );
} );

test( "a queued card's countdown ends at its own expiry, not a full timeout after activation", () => {
  twoCards();
  now = T0 + 45_000;
  answerFront();

  assert.deepEqual( ui.activated, [ "A", "B" ] );
  assert.equal( ui.actionRequiredNotifications.get( "B" ).expiresAt, T0 + 60_000 );
} );

test( "the server's expiry event removes a queued card at once", () => {
  twoCards();
  ui.handleNotificationExpired( { notification_id: "B" } );

  assert.equal( ui.actionRequiredNotifications.has( "B" ), false );
  assert.deepEqual( ui.actionRequiredQueue, [] );
  assert.equal( document.querySelectorAll( "#action-required-minimized-B" ).length, 0 );
  assert.deepEqual( ui.routed, [ [ "B", "Approve", true ] ] );
  assert.equal( ui.activeActionRequiredId, "A", "the card in front was disturbed" );
} );

test( "a queued card with no default is filed as none", () => {
  ui.addActionRequiredNotification( card( "A", 600 ) );
  ui.addActionRequiredNotification( card( "B", 60 ) );
  ui.handleNotificationExpired( { notification_id: "B" } );

  assert.deepEqual( ui.routed, [ [ "B", "none", true ] ] );
} );

test( "a queued card already answered is dropped without being filed again", () => {
  twoCards();
  ui.actionRequiredNotifications.get( "B" ).isResponded = true;
  answerFront();

  assert.deepEqual( ui.activated, [ "A" ] );
  assert.equal( ui.actionRequiredNotifications.has( "B" ), false );
  assert.deepEqual( ui.routed, [] );
} );

test( "a card waiting behind speech is removed by the expiry event, and the queue is not promoted over the speech", () => {
  ui.activeTTSItem = { id: "speaking" };
  ui.addActionRequiredNotification( card( "A", 60 ) );
  ui.addActionRequiredNotification( card( "B", 600 ) );
  ui.handleNotificationExpired( { notification_id: "A" } );

  assert.deepEqual( ui.activated, [], "the next card was drawn while speech was still playing" );
  assert.deepEqual( ui.actionRequiredQueue, [ "B" ] );
} );

test( "with nothing playing, removing the waiting card promotes the next one", () => {
  ui.activeTTSItem = { id: "speaking" };
  ui.addActionRequiredNotification( card( "A", 60 ) );
  ui.addActionRequiredNotification( card( "B", 600 ) );
  ui.activeTTSItem = null;
  ui.handleNotificationExpired( { notification_id: "A" } );

  assert.deepEqual( ui.activated, [ "B" ] );
} );

test( "a refusal of a late answer closes the card as a closed window, with no alert", async () => {
  const closed: string[] = [];
  const alerts: string[] = [];
  ( globalThis as any ).alert = ( m: string ) => alerts.push( m );
  ui.handleGracePeriodExceeded = ( id: string ) => closed.push( id );
  ui.authedFetch = async () => ( { ok: false, status: 400, json: async () => ( {
    detail: "Notification expired and was already decided by its default (Approve); nothing is waiting for a late answer" } ) } );
  ui.actionRequiredNotifications.set( "B", { notification: card( "B", 60 ), isResponded: false } );

  await ui.submitResponse( "B", "Cancel" );

  assert.deepEqual( closed, [ "B" ] );
  assert.deepEqual( alerts, [] );
} );
