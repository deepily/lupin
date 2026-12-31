// The page takes its time zone from /api/config/client and from nowhere else (row 43286adc).
//
// Pins three behaviours of notifications.js:
//   · a failed config fetch leaves appTimezone null, not a literal zone;

//   · every time display shows UTC, labelled, when no zone is configured, and honours a configured zone;
//
// Harness as in fleet_status_panel.test.ts: vm.runInThisContext the class, Object.create the prototype.
// Run via:
//   npx tsx --test src/tests/unit/notifications_js/the_page_zone_comes_from_the_server_only.test.ts

import { test, before } from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";
import { dirname, resolve } from "node:path";
import vm from "node:vm";
import { publishOnWindow as publishRowStamp } from "../../../lupin_app/static/js/shared/row-stamp.js";

import { GlobalRegistrator } from "@happy-dom/global-registrator";

const HERE = dirname( fileURLToPath( import.meta.url ) );
const NOTIFICATIONS_JS = resolve( HERE, "../../../lupin_app/static/js/notifications.js" );

before( () => {
  if ( typeof globalThis.document === "undefined" ) {
    GlobalRegistrator.register();
  }
  const fullSource = readFileSync( NOTIFICATIONS_JS, "utf8" );
  const initIdx    = fullSource.indexOf( "// Initialize when DOM is ready" );
  assert.ok( initIdx > 0, "bottom-of-file init marker must be found" );
  vm.runInThisContext(
    fullSource.slice( 0, initIdx ) + "\n;globalThis.NotificationsUI = NotificationsUI;",
    { filename: NOTIFICATIONS_JS }
  );
  publishRowStamp( window );
} );

type ZoneUI = Record<string, unknown> & {
  appTimezone: string | null | undefined;
  fetchClientConfig: () => Promise<void>;
  formatJobTimestamp: ( timestamp: string ) => string;
  extractDateFromTimestamp: ( iso: string | null ) => string;
  getLocalTimeDisplay: () => string;
  getLocalDateDisplay: () => string;
  getDateString: ( date: Date ) => string;
  _zonedTime: ( date: Date, locale?: unknown, options?: object ) => string;
  _hoursSinceZoneMidnight: () => number;
  getEffectiveHoursForQuery: () => number | null;
  historyWindowHours: unknown;
  _renderCommonsEntry: ( entry: Record<string, unknown> ) => HTMLElement;
  renderJobCard: ( job: Record<string, unknown>, queueName: string ) => string;
};

function makeUI( appTimezone: string | null | undefined ): ZoneUI {
  const proto = ( globalThis as unknown as { NotificationsUI: { prototype: object } } ).NotificationsUI.prototype;
  const ui    = Object.create( proto ) as ZoneUI;
  const noop  = (): void => {};
  Object.assign( ui, {
    debug: false, log: noop, warn: noop, error: noop,
    isAdmin: false, queueFilterMode: "own", appTimezone,
    truncateText: ( text: string ) => text,
    escapeHtml:   ( text: string ) => text,
  } );
  return ui;
}

const SERVER_STAMP = "2026-01-14 @ 10:30:45 EST";
const NIGHT_UTC    = "2026-01-14T23:30:00Z";
const SCHEDULED_AT = "2026-01-14T15:30:00+00:00";

test( "a failed config fetch leaves the zone null, not a literal zone", async () => {
  const ui = makeUI( "Asia/Tokyo" );
  ui.authedFetch = async () => { throw new Error( "network down" ); };
  await ui.fetchClientConfig();
  assert.equal( ui.appTimezone, null );
} );

test( "a config answer carrying app_timezone sets the zone", async () => {
  const ui = makeUI( null );
  ui.authedFetch = async () => ( { ok: true, json: async () => ( { app_timezone: "America/Los_Angeles" } ) } );
  await ui.fetchClientConfig();
  assert.equal( ui.appTimezone, "America/Los_Angeles" );
} );

test( "a config answer without app_timezone leaves the zone null and logs one console error", async () => {
  const ui     = makeUI( "Asia/Tokyo" );
  const errors: unknown[][] = [];
  ui.error     = ( ...args: unknown[] ) => { errors.push( args ); };
  ui.authedFetch = async () => ( { ok: true, json: async () => ( { env_label: "TEST" } ) } );
  await ui.fetchClientConfig();
  assert.equal( ui.appTimezone, null );
  assert.equal( errors.length, 1 );
  assert.match( String( errors[ 0 ][ 0 ] ), /app_timezone/ );
} );

test( "a config answer with an empty app_timezone is treated as missing", async () => {
  const ui = makeUI( "Asia/Tokyo" );
  ui.authedFetch = async () => ( { ok: true, json: async () => ( { app_timezone: "" } ) } );
  await ui.fetchClientConfig();
  assert.equal( ui.appTimezone, null );
} );

test( "formatJobTimestamp shows the server's own text when no zone is configured and the text carries no offset", () => {
  assert.equal( makeUI( null ).formatJobTimestamp( SERVER_STAMP ), SERVER_STAMP );
} );

test( "formatJobTimestamp renders a no-zone instant in UTC, labelled", () => {
  const out = makeUI( null ).formatJobTimestamp( "2026-01-14T10:30:45Z" );
  assert.equal( out, "2026.01.14 at 10:30:45 UTC" );
} );

test( "formatJobTimestamp renders in the configured zone, with no UTC label", () => {
  const tokyo = makeUI( "Asia/Tokyo" ).formatJobTimestamp( "2026-01-14T10:30:45Z" );
  const la    = makeUI( "America/Los_Angeles" ).formatJobTimestamp( "2026-01-14T10:30:45Z" );
  assert.equal( tokyo, "2026.01.14 at 19:30:45" );
  assert.equal( la,    "2026.01.14 at 02:30:45" );
} );

test( "formatJobTimestamp keeps its empty and unparseable answers", () => {
  const ui = makeUI( "Asia/Tokyo" );
  assert.equal( ui.formatJobTimestamp( "" ), "" );
  assert.equal( ui.formatJobTimestamp( "not a date" ), "not a date" );
} );

test( "formatJobTimestamp shows labelled UTC when the browser rejects the configured zone", () => {
  assert.equal( makeUI( "Not/AZone" ).formatJobTimestamp( "2026-01-14T10:30:45Z" ), "2026.01.14 at 10:30:45 UTC" );
} );

test( "the scheduled badge shows a UTC time labelled UTC when no zone is configured", () => {
  const html = makeUI( null ).renderJobCard( { job_id: "j1", question_text: "q", scheduled_at: SCHEDULED_AT }, "todo" );
  assert.match( html, /🕐 2026\.01\.14 at 15:30:00 UTC</ );
} );

test( "the scheduled badge honours the configured zone", () => {
  const html = makeUI( "Asia/Tokyo" ).renderJobCard( { job_id: "j1", question_text: "q", scheduled_at: SCHEDULED_AT }, "todo" );
  assert.match( html, /🕐 2026\.01\.15 at 00:30:00</ );
} );

test( "the date helpers use the configured zone, and UTC when none is configured", () => {
  const when = new Date( NIGHT_UTC );
  const tokyo = makeUI( "Asia/Tokyo" );
  const none  = makeUI( null );
  assert.equal( tokyo.extractDateFromTimestamp( NIGHT_UTC ), "2026-01-15" );
  assert.equal( none.extractDateFromTimestamp( NIGHT_UTC ), "2026-01-14" );
  assert.equal( tokyo.getDateString( when ), "2026-01-15" );
  assert.equal( none.getDateString( when ), "2026-01-14" );
  assert.match( none.getLocalDateDisplay(), /^\d{4}-\d\d-\d\d$/ );
  assert.match( none.getLocalTimeDisplay(), /^\d\d:\d\d UTC$/ );
  assert.doesNotMatch( tokyo.getLocalTimeDisplay(), /UTC$/ );
  assert.equal( none.extractDateFromTimestamp( null ), none.getLocalDateDisplay() );
} );

test( "a browser set to Tokyo does not leak its zone into a no-zone display", () => {
  const saved = process.env.TZ;
  process.env.TZ = "Asia/Tokyo";
  try {
    const none = makeUI( null );
    assert.equal( none.getDateString( new Date( NIGHT_UTC ) ), "2026-01-14" );
    assert.equal( none.formatJobTimestamp( "2026-01-14T10:30:45Z" ), "2026.01.14 at 10:30:45 UTC" );
    assert.match( none.renderJobCard( { job_id: "j1", question_text: "q", scheduled_at: SCHEDULED_AT }, "todo" ), /15:30:00 UTC/ );
  } finally {
    if ( saved === undefined ) delete process.env.TZ; else process.env.TZ = saved;
  }
} );

test( "an HTTP 500 from the config fetch logs an error that names app_timezone", async () => {
  const ui     = makeUI( "Asia/Tokyo" );
  const errors: unknown[][] = [];
  ui.error     = ( ...args: unknown[] ) => { errors.push( args ); };
  ui.authedFetch = async () => ( { ok: false, status: 500 } );
  await ui.fetchClientConfig();
  assert.equal( ui.appTimezone, null );
  assert.ok( errors.some( e => /app_timezone/.test( String( e[ 0 ] ) ) ), "an error line must name app_timezone" );
} );

test( "_zonedTime shows the configured zone unlabelled and no-zone UTC labelled", () => {
  const when = new Date( "2026-01-14T10:30:45Z" );
  assert.equal( makeUI( "Asia/Tokyo" )._zonedTime( when ), "19:30" );
  assert.equal( makeUI( null )._zonedTime( when ), "10:30 UTC" );
  assert.match( makeUI( null )._zonedTime( when ), / UTC$/ );
} );

test( "hours since midnight are counted in the display zone, whatever the browser zone is", () => {
  const savedTZ = process.env.TZ;
  const RealDate = globalThis.Date;
  // Freeze the clock at 23:30 UTC: 23.5 h into the UTC day, 8.5 h into the Tokyo day.
  class FrozenDate extends RealDate {
    constructor( ...args: unknown[] ) { super( ...( args.length ? args as [] : [ "2026-01-14T23:30:00Z" ] ) ); }
  }
  globalThis.Date = FrozenDate as unknown as DateConstructor;
  process.env.TZ = "America/Los_Angeles";
  try {
    assert.equal( makeUI( null )._hoursSinceZoneMidnight(), 24 );
    assert.equal( makeUI( "Asia/Tokyo" )._hoursSinceZoneMidnight(), 9 );
    const day = makeUI( "Asia/Tokyo" );
    day.historyWindowHours = "today";
    assert.equal( day.getEffectiveHoursForQuery(), 9 );
    const midnightSharp = makeUI( "UTC" );
    globalThis.Date = class extends RealDate { constructor( ...a: unknown[] ) { super( ...( a.length ? a as [] : [ "2026-01-14T00:00:00Z" ] ) ); } } as unknown as DateConstructor;
    assert.equal( midnightSharp._hoursSinceZoneMidnight(), 1 );
  } finally {
    globalThis.Date = RealDate;
    if ( savedTZ === undefined ) delete process.env.TZ; else process.env.TZ = savedTZ;
  }
} );

test( "a commons entry time is shown in the display zone", () => {
  const entry = { ts: "2026-01-14T10:30:45Z", topic: "t", sender: "s", body: "b", id: "1" };
  const tokyo = makeUI( "Asia/Tokyo" );
  const none  = makeUI( null );
  for ( const ui of [ tokyo, none ] ) Object.assign( ui, { escapeHtml: ( t: string ) => t, formatPersonaName: ( t: string ) => t } );
  const timeOf = ( ui: ZoneUI ) => { try { return ui._renderCommonsEntry( entry ).querySelector( ".commons-activity-entry-time" )?.textContent; } catch { return "THREW"; } };
  assert.equal( timeOf( tokyo ), "19:30" );
  assert.equal( timeOf( none ), "10:30 UTC" );
} );

test( "formatJobTimestamp reads the zone letters of a server stamp as its offset", () => {
  const tokyo = makeUI( "Asia/Tokyo" );
  assert.equal( tokyo.formatJobTimestamp( "2026-01-14 @ 10:30:45 EST" ), "2026.01.15 at 00:30:45" );
  assert.equal( tokyo.formatJobTimestamp( "2026-07-14 @ 10:30:45 EDT" ), "2026.07.14 at 23:30:45" );
} );

test( "the zone the page fetched also serves a caller that has none of its own", async () => {
  const ui = makeUI( null );
  ui.authedFetch = async () => ( { ok: true, json: async () => ( { app_timezone: "Asia/Tokyo" } ) } );
  await ui.fetchClientConfig();
  const stamp = ( window as unknown as { LUPIN_ROW_STAMP: { formatDateTime: ( v: string, z?: string ) => string; setConfiguredZone: ( z: null ) => void } } ).LUPIN_ROW_STAMP;
  try {
    assert.equal( stamp.formatDateTime( "2026-01-14T10:30:45Z" ), "2026.01.14 at 19:30:45" );
  } finally {
    stamp.setConfiguredZone( null );
  }
} );
