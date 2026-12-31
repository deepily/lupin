/* c8 ignore next */ // tsx phantom-branch artifact on the file-header line, same as tts-preview.js.
/**
 * The text rules of the background-jobs lists, shared by both clients.
 *
 * Nothing here touches the DOM or the clock. Times are read off the ISO text the reader sent.
 * So a page opened in another time zone shows the same wall time as the log it points at.
 *
 * The multiplexer imports it through multiplexer/jobs/jobsFormat.ts. background-jobs.js is a classic
 * script, so it reads it through `window.LUPIN_JOB_FORMAT`.
 * Pure helpers may be shared between the two clients (Rick, 7 December 2026).
 */

/** @typedef {import( "../multiplexer/jobs/types" ).JobEntry} JobEntry */
/** @typedef {import( "../multiplexer/jobs/types" ).JobPoint} JobPoint */
/** @typedef {import( "../multiplexer/jobs/types" ).JobScanDebt} JobScanDebt */
/** @typedef {import( "../multiplexer/jobs/types" ).JobState} JobState */

/**
 * The states in the order the header line counts them.
 *
 * @type {readonly JobState[]}
 */
export const STATE_ORDER = [ "healthy", "behind", "failing", "silent", "unknown" ];

/** @type {Record<JobState, string>} */
const STATE_LABEL = {
  unknown : "UNKNOWN",
  silent  : "SILENT",
  failing : "FAILING",
  behind  : "BEHIND",
  healthy : "healthy",
};

/** Printed wherever a figure is null, so a missing figure never reads as zero. */
export const NOT_REPORTED = "not reported";

/**
 * The time part of an ISO text as HH:MM, or MM-DD HH:MM when it is not on `todayIso`'s day.
 *
 * Requires:
 *   - iso and todayIso start with YYYY-MM-DDTHH:MM
 *
 * Ensures:
 *   - null in gives "not reported"; text that is not an ISO time comes back unchanged
 *
 * @param {string | null} iso
 * @param {string} todayIso
 * @returns {string}
 */
export function formatWhen( iso, todayIso ) {
  if ( iso === null ) return NOT_REPORTED;
  const match = /^(\d{4})-(\d{2})-(\d{2})T(\d{2}:\d{2})(:\d{2})?/.exec( iso );
  if ( match === null ) return iso;
  const day = `${ match[ 1 ] }-${ match[ 2 ] }-${ match[ 3 ] }`;
  if ( todayIso.startsWith( day ) ) return /** @type {string} */ ( match[ 4 ] );
  return `${ match[ 1 ] }.${ match[ 2 ] }.${ match[ 3 ] } at ${ match[ 4 ] }${ match[ 5 ] ?? ":00" }`;
}

/**
 * A count with thousands separators, or "not reported".
 *
 * @param {number | null} n
 * @returns {string}
 */
export function formatCount( n ) {
  return n === null ? NOT_REPORTED : String( n ).replace( /\B(?=(\d{3})+(?!\d))/g, "," );   // thousands commas without the locale API: a count carries no time zone
}

/**
 * ▲ when the series grew, ▼ when it shrank, = when it held.
 *
 * It compares the first and last point, and returns an empty string with fewer than two.
 *
 * @param {readonly JobPoint[]} points
 * @returns {string}
 */
export function trendArrow( points ) {
  if ( points.length < 2 ) return "";
  const first = /** @type {JobPoint} */ ( points[ 0 ] ).value;
  const last  = /** @type {JobPoint} */ ( points[ points.length - 1 ] ).value;
  if ( last > first ) return "▲";
  return last < first ? "▼" : "=";
}

/**
 * The header line, such as "5 jobs: 1 healthy, 3 failing". Empty states are left out.
 *
 * @param {readonly JobEntry[]} jobs
 * @returns {string}
 */
export function headerLine( jobs ) {
  /** @type {string[]} */
  const parts = [];
  for ( const state of STATE_ORDER ) {
    const n = jobs.filter( ( j ) => j.state === state ).length;
    if ( n > 0 ) parts.push( `${ n } ${ state }` );
  }
  const noun = jobs.length === 1 ? "job" : "jobs";
  return parts.length === 0 ? `${ jobs.length } ${ noun }` : `${ jobs.length } ${ noun }: ${ parts.join( ", " ) }`;
}

/**
 * The badge text: the first true state, then any other state a reason names.
 *
 * An unscheduled job also carries an unscheduled label. It is a badge and not a state.
 * A switch with no reporting entry (`cron_only`) says "NOT REPORTING".
 *
 * @param {JobEntry} job
 * @returns {string}
 */
export function badgeText( job ) {
  if ( job.cron_only === true ) return "NOT REPORTING";      // a switch whose job the summary leaves out (reporting switched off)
  const states = [ job.state ];
  for ( const reason of job.reasons ) {
    if ( !states.includes( reason.state ) && reason.state !== "healthy" ) states.push( reason.state );
  }
  const labels = states.map( ( s ) => STATE_LABEL[ s ] );
  if ( job.unscheduled ) labels.push( "UNSCHEDULED" );
  if ( job.schedule_unverified ) labels.push( "schedule unverified" );
  return labels.join( " · " );
}

/**
 * What the last attempt reads as on the collapsed line.
 *
 * @param {JobEntry} job
 * @param {string} todayIso
 * @returns {string}
 */
export function lastRunText( job, todayIso ) {
  if ( job.cron_only === true ) return NOT_REPORTED;
  if ( job.liveness !== null ) {
    if ( job.liveness.up === null ) return `unit ${ job.liveness.unit } is not loaded`;
    return job.liveness.up ? `up (${ job.liveness.unit })` : `down (${ job.liveness.unit })`;
  }
  if ( job.state === "silent" ) {
    const due = job.schedule === null ? null : job.schedule.last_due;
    return `SILENT, due ${ formatWhen( due, todayIso ) }, nothing since`;
  }
  const attempt = job.last_attempt;
  if ( attempt === null ) return job.state === "unknown" ? "never reported" : "no run recorded";
  const at = formatWhen( attempt.started_at, todayIso );
  if ( attempt.outcome === "failed" ) {
    return attempt.failure === null ? `${ at } failed` : `${ at } failed (${ attempt.failure })`;
  }
  if ( attempt.outcome === "auth_failed" ) {      // the model service refused the login; only a new login fixes it
    return attempt.failure === null ? `${ at } login refused, log in again` : `${ at } login refused (${ attempt.failure }), log in again`;
  }
  if ( attempt.outcome === "skipped" ) return `${ at } skipped`;
  if ( attempt.outcome === "clean" && job.work_found_last_run === 0 ) return `ran ${ at }, found nothing`;
  return `${ at } ${ attempt.outcome }`;
}

/**
 * "11-06 19:06", or "not reported". The column heading says "Last finished".
 *
 * @param {JobEntry} job
 * @param {string} todayIso
 * @returns {string}
 */
export function lastFinishedText( job, todayIso ) {
  if ( job.last_finished === null ) return NOT_REPORTED;
  return formatWhen( job.last_finished.started_at, todayIso );
}

/**
 * The scan column text, or an empty string when scan debt does not apply.
 *
 * @param {JobEntry} job
 * @returns {string}
 */
export function scanText( job ) {
  if ( !job.applies.scan_debt ) return "";
  const debt = job.scan_debt;
  if ( debt === null ) return NOT_REPORTED;
  if ( debt.freshness !== null ) return freshnessText( debt );
  if ( debt.count === null ) return NOT_REPORTED;
  return `${ formatCount( debt.count ) } ${ trendArrow( debt.points ) }`.trimEnd();
}

/**
 * "age 2 h of 36" for a refresh job, or "age: not reported".
 *
 * @param {JobScanDebt} debt
 * @returns {string}
 */
export function freshnessText( debt ) {
  const f = debt.freshness;
  if ( f === null || f.age_hours === null ) return `age: ${ NOT_REPORTED }`;
  const age = Math.round( f.age_hours );
  return f.stale_after_hours === null ? `age ${ age } h` : `age ${ age } h of ${ f.stale_after_hours }`;
}

/**
 * The fix column text, or an empty string when fix debt does not apply.
 *
 * @param {JobEntry} job
 * @returns {string}
 */
export function fixText( job ) {
  if ( !job.applies.fix_debt ) return "";
  const debt = job.fix_debt;
  if ( debt === null ) return `rows: ${ NOT_REPORTED }`;
  if ( debt.kind === "reported" ) {
    return debt.open_reported === null ? `named: ${ NOT_REPORTED }` : `named ${ formatCount( debt.open_reported ) }, not acted on`;
  }
  if ( debt.unfiled === null ) return `rows: ${ NOT_REPORTED }`;
  return `unfiled ${ formatCount( debt.unfiled ) } ${ trendArrow( debt.points ) }`.trimEnd();
}

/**
 * The clears-in column text, or an empty string with no scan debt.
 *
 * @param {JobEntry} job
 * @returns {string}
 */
export function clearsText( job ) {
  const clears = job.scan_debt === null ? null : job.scan_debt.clears_in;
  if ( !job.applies.scan_debt || clears === null ) return "";
  if ( clears.kind === "never_at_this_rate" ) return "never at this rate";
  if ( clears.kind === "not_enough_runs" ) return "not enough runs";
  if ( clears.days === null ) return NOT_REPORTED;
  return clears.days === 1 ? "1 day" : `${ clears.days } days`;
}

/**
 * Every null the panel must name, so a missing figure is never read as zero.
 *
 * A debt that does not apply is skipped altogether: it is absent, not unreported.
 *
 * @param {JobEntry} job
 * @returns {string[]}
 */
export function notReportedNames( job ) {
  /** @type {string[]} */
  const names = [];
  if ( job.last_finished === null ) names.push( "last finished run" );
  if ( job.liveness === null && job.applies.scan_debt ) {
    const debt = job.scan_debt;
    if ( debt === null ) names.push( "scan debt" );
    else {
      if ( debt.count === null && debt.freshness === null ) names.push( "scan debt count" );
      if ( debt.never_checked === null && debt.freshness === null ) names.push( "never checked" );
      if ( debt.drained_last_run === null && debt.freshness === null ) names.push( "drained last run" );
      if ( debt.arrived_last_interval === null && debt.freshness === null ) names.push( "arrived last interval" );
    }
  }
  if ( job.applies.fix_debt ) {
    const debt = job.fix_debt;
    if ( debt === null ) names.push( "fix debt" );
    else if ( debt.kind === "rows" ) {
      if ( debt.unfiled === null ) names.push( "unfiled rows" );
      if ( debt.open_now === null ) names.push( "open rows" );
      if ( debt.closed_in_window === null ) names.push( "rows closed in window" );
    } else if ( debt.open_reported === null ) names.push( "named pile" );
  }
  return names;
}

/**
 * Grace in words, such as "30 minutes". Seconds win when both are set.
 *
 * @param {JobEntry} job
 * @returns {string}
 */
export function graceText( job ) {
  const s = job.schedule;
  if ( s === null ) return NOT_REPORTED;
  if ( s.grace_seconds !== null ) return `${ s.grace_seconds } seconds`;
  return s.grace_minutes === null ? NOT_REPORTED : `${ s.grace_minutes } minutes`;
}

/**
 * How often Rick hears about this job, such as "every 1 h" or "every 10 min".
 *
 * @param {JobEntry} job
 * @returns {string}
 */
export function notifyIntervalText( job ) {
  const secs = job.notify_interval_seconds;
  if ( secs === null ) return NOT_REPORTED;
  if ( secs % 3600 === 0 ) return `every ${ secs / 3600 } h`;
  if ( secs % 60 === 0 ) return `every ${ secs / 60 } min`;
  return `every ${ secs } s`;
}

/**
 * True for an href the page may link to: a path on this server and never a URL scheme.
 *
 * @param {string | null} href
 * @returns {href is string}
 */
export function isSafeHref( href ) {
  return href !== null && href.startsWith( "/" ) && !href.startsWith( "//" ) && !href.includes( "\\" );
}

/**
 * Publish the text rules for the classic-script page.
 *
 * @param {any} win
 */
export function publishOnWindow( win ) {
  win.LUPIN_JOB_FORMAT = {
    STATE_ORDER, NOT_REPORTED, formatWhen, formatCount, trendArrow, headerLine, badgeText, lastRunText, lastFinishedText,
    scanText, freshnessText, fixText, clearsText, notReportedNames, graceText, notifyIntervalText, isSafeHref,
  };
}

/* c8 ignore next */ // load-time bridge: a node test has no window, a browser always does.
if ( typeof window !== "undefined" ) publishOnWindow( window );
