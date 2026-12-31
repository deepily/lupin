/* c8 ignore next */ // tsx phantom-branch artifact on the file-header line, same as job-format.js.
/**
 * The short date and time of a task row, shared by both clients.
 *
 * The multiplexer imports it. notifications.js is a classic script, so it reads it through
 * `window.LUPIN_ROW_STAMP`. Pure helpers may be shared between the two clients (Rick, 7 December 2026).
 */

/**
 * Format an ISO timestamp as the shortest readable date and time, such as "Dec 8 10:48".
 *
 * Requires:
 *   - `iso` is an ISO-8601 string, or empty / null / undefined
 *   - `nowMs` is the current time as a ms epoch
 *
 * Ensures:
 *   - `appTimezone` decides both the clock and the year; without one the time is UTC and says so
 *   - the year appears only when it differs from the year of `nowMs`
 *   - a missing or unparseable `iso` → "—"
 *   - an `iso` with no offset is read as UTC, never as browser-local
 *   - a zone name the browser rejects shows labelled UTC, never throws, and is reported to `onRejectedZone`
 *
 * @param {string | null | undefined} iso
 * @param {string | null | undefined} appTimezone
 * @param {number} nowMs
 * @param {( zone: string, error: unknown ) => void} [onRejectedZone]
 * @returns {string}
 */
export function formatShortStamp( iso, appTimezone, nowMs, onRejectedZone ) {
  const text = iso || "";
  const date = new Date( /[zZ]$|[+-]\d{2}:?\d{2}$/.test( text ) ? text : `${text}Z` );
  if ( Number.isNaN( date.getTime() ) ) return "—";
  let zone = appTimezone;
  if ( zone ) {
    try {
      new Intl.DateTimeFormat( "en-US", { timeZone: zone } );
    } catch ( error ) {
      onRejectedZone?.( zone, error );
      zone = undefined;
    }
  }
  const format = new Intl.DateTimeFormat( "en-US", {
    timeZone  : zone || "UTC",
    hourCycle : "h23",
    year      : "numeric",
    month     : "short",
    day       : "numeric",
    hour      : "2-digit",
    minute    : "2-digit",
  } );
  /** @param {Date} at */
  const partsOf = ( at ) => Object.fromEntries( format.formatToParts( at ).map( ( p ) => [ p.type, p.value ] ) );
  const stamp   = partsOf( date );
  const year    = stamp.year === partsOf( new Date( nowMs ) ).year ? "" : ` ${stamp.year}`;
  return `${stamp.month} ${stamp.day}${year} ${stamp.hour}:${stamp.minute}${zone ? "" : " UTC"}`;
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
  const text = value ?? "";
  if ( text === "" ) return "";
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
  if ( appTimezone ) {
    try {
      format = formatIn( appTimezone );
      label  = "";
    } catch {
      format = undefined;
    }
  }
  const at = Object.fromEntries( ( format ?? formatIn( "UTC" ) ).formatToParts( date ).map( ( p ) => [ p.type, p.value ] ) );
  return `${at.year}.${at.month}.${at.day} at ${at.hour}:${at.minute}:${at.second}${label}`;
}

/**
 * Publish the formatter for the classic-script page.
 *
 * @param {any} win
 */
export function publishOnWindow( win ) {
  win.LUPIN_ROW_STAMP = { formatShortStamp, formatDateTime };
}

/* c8 ignore next */ // load-time bridge: a node test has no window, a browser always does.
if ( typeof window !== "undefined" ) publishOnWindow( window );
