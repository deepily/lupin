/* c8 ignore next */ // tsx phantom-branch artifact on the file-header line, same as job-format.js.
/**
 * The short date and time of a task row, shared by both clients.
 *
 * The multiplexer imports it. notifications.js is a classic script, so it reads it through
 * `window.LUPIN_ROW_STAMP`. Pure helpers may be shared between the two clients (Rick, 7 December 2026).
 */

/**
 * Format a task row's ISO timestamp as "2026.12.08 at 10:48:00" in the app timezone.
 *
 * Requires:
 *   - `iso` is an ISO-8601 string, or empty / null / undefined
 *
 * Ensures:
 *   - the text is what `formatDateTime` gives; a missing or unparseable `iso` → "—"
 *   - a zone name the browser rejects shows labelled UTC and is reported to `onRejectedZone`
 *
 * @param {string | null | undefined} iso
 * @param {string | null | undefined} appTimezone
 * @param {( zone: string, error: unknown ) => void} [onRejectedZone]
 * @returns {string}
 */
export function formatShortStamp( iso, appTimezone, onRejectedZone ) {
  const text = iso || "";
  const date = new Date( /[zZ]$|[+-]\d{2}:?\d{2}$/.test( text ) ? text : `${text}Z` );
  if ( Number.isNaN( date.getTime() ) ) return "—";
  reportRejectedZone( appTimezone, onRejectedZone );
  return formatDateTime( date, appTimezone );
}

/**
 * Tell the caller about a zone name the browser rejects.
 *
 * Ensures:
 *   - `onRejectedZone` is called once for a rejected name, and never for an accepted or missing one
 *
 * @param {string | null | undefined} zone
 * @param {( zone: string, error: unknown ) => void} [onRejectedZone]
 */
export function reportRejectedZone( zone, onRejectedZone ) {
  if ( !zone ) return;
  try {
    new Intl.DateTimeFormat( "en-US", { timeZone: zone } );
  } catch ( error ) {
    onRejectedZone?.( zone, error );
  }
}

/**
 * Format the time of day a person reads as "11:20", 24-hour, in the app timezone.
 *
 * Requires:
 *   - `value` is as for `formatDateTime`
 *
 * Ensures:
 *   - without a usable `appTimezone` the time is UTC and says so
 *   - a value `formatDateTime` cannot read comes back as it gives it
 *
 * @param {string | number | Date | null | undefined} value
 * @param {string | null | undefined} appTimezone
 * @returns {string}
 */
export function formatTimeOfDay( value, appTimezone ) {
  const text = formatDateTime( value, appTimezone );
  return / at \d{2}:/.test( text ) ? text.slice( 14, 19 ) + text.slice( 22 ) : text;
}

/**
 * Format the calendar date a person reads as "2026.12.31" in the app timezone.
 *
 * Requires:
 *   - `value` is as for `formatDateTime`
 *
 * Ensures:
 *   - without a usable `appTimezone` the date is the UTC date and says so
 *   - a value `formatDateTime` cannot read comes back as it gives it
 *
 * @param {string | number | Date | null | undefined} value
 * @param {string | null | undefined} appTimezone
 * @returns {string}
 */
export function formatDay( value, appTimezone ) {
  const text = formatDateTime( value, appTimezone );
  return / at \d{2}:/.test( text ) ? text.slice( 0, 10 ) + text.slice( 22 ) : text;
}

/**
 * Format a time a person reads as "2026.12.31 at 11:20:36" in the app timezone.
 *
 * Requires:
 *   - `value` is an ISO-8601 string, a ms epoch, a Date, or empty / null / undefined
 *
 * Ensures:
 *   - without `appTimezone`, or with a zone the browser rejects, the time is UTC and says so
 *   - a string with no offset is read as UTC, never as browser-local
 *   - a missing value → "", an unreadable one or a date with no time → its own text, and nothing is thrown
 *
 * @param {string | number | Date | null | undefined} value
 * @param {string | null | undefined} appTimezone
 * @returns {string}
 */
export function formatDateTime( value, appTimezone ) {
  const zone = appTimezone || configuredZone;
  const text = value ?? "";
  if ( text === "" || ( zonePending && !zone ) ) return "";
  if ( typeof text === "string" && !/\d[T ]\d{2}:/.test( text ) ) return text;
  const naive = typeof text === "string" && !/[zZ]$|[+-]\d{2}:?\d{2}$/.test( text );
  const date  = new Date( naive ? `${text}Z` : text );
  if ( Number.isNaN( date.getTime() ) ) return String( text );
  /** @param {string} timeZone */
  const formatIn = ( timeZone ) => new Intl.DateTimeFormat( "en-US", {
    timeZone, hourCycle: "h23", year: "numeric", month: "2-digit", day: "2-digit", hour: "2-digit", minute: "2-digit", second: "2-digit",
  } );
  let format;
  let label = " UTC";
  if ( zone ) {
    try {
      format = formatIn( zone );
      label  = "";
    } catch {
      format = undefined;
    }
  }
  const at = Object.fromEntries( ( format ?? formatIn( "UTC" ) ).formatToParts( date ).map( ( p ) => [ p.type, p.value ] ) );
  return `${at.year}.${at.month}.${at.day} at ${at.hour}:${at.minute}:${at.second}${label}`;
}

// The two dividers the task store writes above an amendment note; each is a whole line.
const AMENDMENT_STAMP = /^(\[amendment · [^\n\]]+? · )(\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d+)?[+-]\d{2}:\d{2})(\])$/gm;
const ADDENDUM_STAMP  = /^(\[post-terminal addendum · [^\n\]]+? · )(\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d+)?[+-]\d{2}:\d{2})( · row was '[a-z_]+' at write — added after close, not a reopening\])$/gm;

/**
 * Show a ticket body with the times in its amendment dividers as a person reads them.
 *
 * Requires:
 *   - `body` is the stored ticket text; the caller shows the result and never writes it back
 *
 * Ensures:
 *   - only a whole divider line in one of the store's two exact forms changes, and only its time
 *   - every other character, including any other ISO time, is returned as it was
 *   - without a usable zone the time is UTC and says so; while the zone is still pending it stays as stored
 *
 * @param {string} body
 * @param {string | null | undefined} appTimezone
 * @returns {string}
 */
export function formatAmendmentStamps( body, appTimezone ) {
  /** @type {( line: string, head: string, iso: string, tail: string ) => string} */
  const shown = ( line, head, iso, tail ) => head + ( formatDateTime( iso, appTimezone ) || iso ) + tail;
  return body.replace( AMENDMENT_STAMP, shown ).replace( ADDENDUM_STAMP, shown );
}

/** @type {string | null} */
let configuredZone = null;
let zonePending = false;

/**
 * Say that this page has asked the server for its zone and has no answer yet.
 *
 * Ensures:
 *   - until `setConfiguredZone` is called, a caller with no zone of its own gets no time at all
 */
export function expectConfiguredZone() {
  zonePending = true;
}

/**
 * Keep the server's zone, for a caller that passes none.
 *
 * Ensures:
 *   - every formatter here uses it when its own zone argument is missing or empty
 *   - a missing or empty name forgets it, and such callers show labelled UTC
 *
 * @param {string | null | undefined} name
 */
export function setConfiguredZone( name ) {
  configuredZone = name || null;
  zonePending    = false;
}

/**
 * Read the app's zone from the client config, reporting why when there is none.
 *
 * @param {() => Promise<{ app_timezone?: string } | null | undefined>} fetchConfig  gets `/api/config/client`
 * @param {( ...parts: unknown[] ) => void} report  where a missing zone is said, such as the page's console.error
 * @returns {Promise<string | null>} the zone's name, or null after any failure; never the browser's zone
 */
export async function readAppTimezone( fetchConfig, report ) {
  try {
    const name = ( await fetchConfig() )?.app_timezone;
    if ( name ) return name;
    report( "the client config carries no app_timezone, so times show in UTC" );
  } catch ( error ) {
    report( "the client config fetch failed, so app_timezone is unset and times show in UTC:", error );
  }
  return null;
}

/**
 * Publish the formatter for the classic-script page.
 *
 * @param {any} win
 */
export function publishOnWindow( win ) {
  win.LUPIN_ROW_STAMP = { formatShortStamp, formatDateTime, formatTimeOfDay, formatDay, formatAmendmentStamps, reportRejectedZone, setConfiguredZone, readAppTimezone };
}

/* c8 ignore next */ // load-time bridge: a node test has no window, a browser always does.
if ( typeof window !== "undefined" ) publishOnWindow( window );
