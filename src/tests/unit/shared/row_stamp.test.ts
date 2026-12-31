// The task row date and time lives once, in shared/row-stamp.js, for both clients.
import { test } from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";

import { formatDateTime, formatDay, formatShortStamp, formatTimeOfDay, publishOnWindow, reportRejectedZone } from "../../../lupin_app/static/js/shared/row-stamp.js";

const read = ( path: string ): string => readFileSync( new URL( `../../../lupin_app/static/${ path }`, import.meta.url ), "utf8" );

const NY      = "America/New_York";
const CREATED = "2026-12-08T15:48:43.347185+00:00";

test( "a row's time reads as the full date and 24-hour time", () => {
  assert.equal( formatShortStamp( CREATED, NY ), "2026.12.08 at 10:48:43" );
} );

test( "midnight reads 00:05:00, never 24:05:00", () => {
  assert.equal( formatShortStamp( "2026-03-02T05:05:00+00:00", NY ), "2026.03.02 at 00:05:00" );
} );

test( "the year is judged in the display zone", () => {
  assert.equal( formatShortStamp( "2025-07-04T16:30:00+00:00", NY ), "2025.07.04 at 12:30:00" );
  // 03:00 UTC on 1 January is still 31 December in New York.
  assert.equal( formatShortStamp( "2026-01-01T03:00:00+00:00", NY ), "2025.12.31 at 22:00:00" );
} );

test( "without a server zone the time is UTC and says so", () => {
  for ( const zone of [ undefined, null, "" ] ) assert.equal( formatShortStamp( CREATED, zone ), "2026.12.08 at 15:48:43 UTC" );
} );

test( "a missing or unreadable timestamp is a dash", () => {
  for ( const iso of [ undefined, null, "", "not a date" ] ) assert.equal( formatShortStamp( iso, NY ), "—" );
} );

test( "a zone name the browser rejects shows labelled UTC and is reported once", () => {
  const rejected: string[] = [];
  assert.equal( formatShortStamp( CREATED, "Not/AZone", ( zone ) => rejected.push( zone ) ), "2026.12.08 at 15:48:43 UTC" );
  assert.deepEqual( rejected, [ "Not/AZone" ] );
  assert.equal( formatShortStamp( CREATED, "Not/AZone" ), "2026.12.08 at 15:48:43 UTC" );
} );

test( "a time with no offset is read as UTC, whatever zone the browser is in", () => {
  const saved = process.env.TZ;
  process.env.TZ = "Asia/Tokyo";
  try {
    assert.equal( formatShortStamp( "2026-12-08T15:48:43", NY ), "2026.12.08 at 10:48:43" );
  } finally {
    if ( saved === undefined ) delete process.env.TZ; else process.env.TZ = saved;
  }
} );

test( "an offset written without a colon is not given a second one", () => {
  assert.equal( formatShortStamp( "2026-12-08T15:48:00+0000", NY ), "2026.12.08 at 10:48:00" );
} );

test( "the classic page gets the same function on its window", () => {
  const win: { LUPIN_ROW_STAMP?: { formatShortStamp: unknown } } = {};
  publishOnWindow( win );
  assert.equal( win.LUPIN_ROW_STAMP!.formatShortStamp, formatShortStamp );
  assert.equal( ( win.LUPIN_ROW_STAMP as { formatDateTime?: unknown } ).formatDateTime, formatDateTime );
} );

test( "a full time reads as year.month.day at clock, in the app zone", () => {
  assert.equal( formatDateTime( "2026-12-31T16:20:36.123456+00:00", NY ), "2026.12.31 at 11:20:36" );
  assert.equal( formatDateTime( Date.UTC( 2026, 11, 31, 16, 20, 36 ), NY ), "2026.12.31 at 11:20:36" );
  assert.equal( formatDateTime( new Date( "2026-12-31T16:20:36Z" ), NY ), "2026.12.31 at 11:20:36" );
  assert.equal( formatDateTime( "2026-12-31T05:00:00Z", NY ), "2026.12.31 at 00:00:00" );
} );

test( "a full time with no usable zone is UTC and says so", () => {
  assert.equal( formatDateTime( "2026-12-31T16:20:36", undefined ), "2026.12.31 at 16:20:36 UTC" );
  assert.equal( formatDateTime( "2026-12-31 16:20:36", "Not/AZone" ), "2026.12.31 at 16:20:36 UTC" );
} );

test( "a value that is missing or not a time is never thrown on or invented", () => {
  for ( const none of [ null, undefined, "" ] ) assert.equal( formatDateTime( none, NY ), "" );
  for ( const as_is of [ "yesterday", "2026-12-31", "2026-99-99T99:99:99", "2026-01-14 @ 10:30:45 EST" ] ) assert.equal( formatDateTime( as_is, NY ), as_is );
  assert.equal( formatDateTime( Number.NaN, NY ), "NaN" );
} );

test( "a clock time is 24-hour hours and minutes, labelled only without a zone", () => {
  assert.equal( formatTimeOfDay( "2026-12-31T16:20:36Z", NY ), "11:20" );
  assert.equal( formatTimeOfDay( "2026-12-31T16:20:36Z", null ), "16:20 UTC" );
  assert.equal( formatTimeOfDay( "yesterday", NY ), "yesterday" );
} );

test( "a calendar date is year.month.day in the zone, labelled only without one", () => {
  assert.equal( formatDay( "2026-01-01T03:00:00Z", NY ), "2025.12.31" );
  assert.equal( formatDay( "2026-01-01T03:00:00Z", undefined ), "2026.01.01 UTC" );
  assert.equal( formatDay( "", NY ), "" );
} );

test( "only a zone name the browser rejects is reported", () => {
  const rejected: string[] = [];
  const note = ( zone: string ): void => { rejected.push( zone ); };
  for ( const zone of [ NY, "", null, undefined, "Not/AZone" ] ) reportRejectedZone( zone, note );
  reportRejectedZone( "Not/AZone" );
  assert.deepEqual( rejected, [ "Not/AZone" ] );
} );

test( "neither client keeps its own copy", () => {
  assert.match( read( "js/multiplexer/render/templates/taskRowDisclosed.ts" ), /import \{ formatShortStamp \} from "\.\.\/\.\.\/\.\.\/shared\/row-stamp\.js";/ );
  assert.doesNotMatch( read( "js/multiplexer/render/time.ts" ), /formatShortStamp/ );
  assert.match( read( "js/notifications.js" ), /window\.LUPIN_ROW_STAMP\.formatShortStamp\(/ );
} );

// A module script runs before DOMContentLoaded. notifications.js reads the formatter only when it
// paints a row, and builds its UI no earlier than that event while the page is still loading.
test( "the classic page loads row-stamp before notifications.js can use it", () => {
  const html  = read( "html/notifications.html" );
  const stamp = html.search( /<script type="module" src="\/static\/js\/shared\/row-stamp\.js\?v=/ );
  const page  = html.search( /<script src="\/static\/js\/notifications\.js\?v=/ );
  assert.ok( stamp > 0 && page > stamp, "row-stamp.js must be a module script placed before notifications.js" );
  assert.match(
    read( "js/notifications.js" ),
    /if \( document\.readyState === 'loading' \) \{\s*document\.addEventListener\( 'DOMContentLoaded', \(\) => \{\s*window\.notificationsUI = new NotificationsUI\(\);/,
  );
} );
