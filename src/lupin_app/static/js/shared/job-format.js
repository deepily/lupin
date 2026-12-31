/* c8 ignore next */ // tsx phantom-branch artifact on the file-header line, same as tts-preview.js.
/**
 * The text rules of the background-jobs lists, shared by both clients.
 *
 * They cover the row text, a job's switch in words and the 📋 abstract.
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

// ─── The job's switch, in words ──────────────────────────────────────

/** @typedef {import( "../multiplexer/jobs/cronFormat" ).CronJobRow} CronJobRow */
/** @typedef {( iso: string ) => string} FormatTime each client binds its own time zone */

/** What a switch says when the file disagrees with the last recorded flip. */
export const CRON_DRIFT_TEXT      = "changed outside the endpoint";
/** What an unreadable switch says. */
export const CRON_UNREADABLE_TEXT = "switch unreadable: the key is missing from the configuration file or holds neither true nor false";

/**
 * How a row says when its job reads the switch, by the server's `reads` field.
 *
 * @type {Readonly<Record<string, string>>}
 */
export const CRON_READS_TEXT = { run : "reads its switch at each run", tick : "reads its switch every tick" };

/**
 * The capitalised word a row shows for its switch: on, off or unknown.
 *
 * @param {boolean | null} enabled
 * @returns {string}
 */
export function cronStateText( enabled ) {
  if ( enabled === null ) return "UNKNOWN";
  return enabled ? "ON" : "OFF";
}

/**
 * How a row says its job reads the switch, from `reads` when sent, else from honoured.
 *
 * @param {CronJobRow} row
 * @returns {string}
 */
export function cronReadsText( row ) {
  const said = typeof row.reads === "string" ? CRON_READS_TEXT[ row.reads ] : undefined;
  if ( said !== undefined ) return said;
  return row.honoured ? "reads its switch" : "does not read its switch yet";
}

/**
 * A line for a job inside another job's tick, when that host job is off; else null.
 *
 * @param {CronJobRow} row
 * @param {readonly CronJobRow[]} jobs
 * @returns {string | null}
 */
export function cronInsideText( row, jobs ) {
  if ( typeof row.inside !== "string" ) return null;
  const host = jobs.find( ( j ) => j.job === row.inside );
  return host !== undefined && host.enabled === false ? `off while ${ row.inside } is off` : null;
}

/**
 * "who, when" for the last flip, else the not-reported text.
 *
 * @param {CronJobRow} row
 * @param {FormatTime} formatTime
 * @returns {string}
 */
export function cronChangedText( row, formatTime ) {
  if ( row.last_changed_by === null || row.last_changed_at === null ) return NOT_REPORTED;
  return `${ row.last_changed_by }, ${ formatTime( row.last_changed_at ) }`;
}

// ─── The 📋 abstract of a job (markdown) ─────────────────────────────

/**
 * Backslash-escape the characters markdown would act on, so job text reads as written.
 *
 * @param {string} text
 * @returns {string}
 */
export function mdText( text ) {
  return text.replace( /[\\`*_{}[\]<>#|~]/g, ( c ) => `\\${ c }` );
}

/**
 * A markdown link for a safe on-server path; plain escaped text for anything else.
 *
 * @param {string | null} href
 * @param {string} label
 * @returns {string}
 */
export function mdLink( href, label ) {
  if ( !isSafeHref( href ) ) return mdText( label );
  return `[${ mdText( label ) }](${ /** @type {string} */ ( href ).replace( /[() ]/g, ( c ) => `%${ c.charCodeAt( 0 ).toString( 16 ).toUpperCase() }` ) })`;
}

/** @param {string} title @param {string[]} lines @param {number} [level] */
function section( title, lines, level = 2 ) {
  return `${ "#".repeat( level ) } ${ title }\n\n${ lines.join( "\n" ) }\n`;
}

/**
 * A series as text; nothing under two points.
 *
 * @param {string} label
 * @param {readonly JobPoint[]} points
 */
function trendLine( label, points ) {
  return points.length < 2 ? [] : [ `- Trend (${ label }): ${ points.map( ( p ) => p.value ).join( ", " ) }` ];
}

/** @param {JobEntry} job */
function nameOf( job ) {
  return `${ mdText( job.title ) }${ job.target === null ? "" : ` (${ mdText( job.target ) })` }`;
}

/**
 * The entry's own description, else the switch row's; no text gives no paragraph.
 *
 * @param {JobEntry} job
 */
function descriptionBlock( job ) {
  const text = job.description || ( job.cron?.description ?? "" );
  return text === "" ? [] : [ `${ mdText( text ) }\n` ];
}

/** @param {JobEntry} job */
function reasonLines( job ) {
  if ( job.reasons.length === 0 && job.unknown_reason === null ) return [ "No rule is true: nothing to report." ];
  const lines = job.reasons.map( ( r ) => `- ${ mdText( r.text ) }` );
  if ( job.unknown_reason !== null ) lines.push( `- ${ mdText( job.unknown_reason ) }` );
  if ( job.machine_was_off ) lines.push( "- Missed while the machine was off." );
  return lines;
}

/** @param {JobEntry} job @param {string} todayIso */
function stripLines( job, todayIso ) {
  if ( job.strip.length === 0 ) return [ NOT_REPORTED ];
  return job.strip.map( ( e, i ) => `${ i + 1 }. ${ formatWhen( e.at, todayIso ) } ${ e.outcome === "missed" ? "MISSED (due, no run)" : mdText( e.outcome ) }` );
}

/** @param {JobEntry} job @param {string} todayIso */
function scanLines( job, todayIso ) {
  const debt = job.scan_debt;
  if ( debt === null ) return [ NOT_REPORTED ];
  const count = debt.count === null ? NOT_REPORTED : `${ formatCount( debt.count ) } ${ debt.unit ?? "" }`.trim();
  const trend = trendArrow( debt.points );
  return [
    `- Count: ${ mdText( count ) }${ trend === "" ? "" : ` ${ trend }` }`,
    `- As of: ${ formatWhen( debt.as_of, todayIso ) }`,
    `- Drained last run: ${ formatCount( debt.drained_last_run ) }`,
    `- Arrived last interval: ${ formatCount( debt.arrived_last_interval ) }`,
    `- Never checked: ${ formatCount( debt.never_checked ) }`,
    `- Clears in: ${ clearsText( job ) || NOT_REPORTED }`,
    ...trendLine( "scan debt", debt.points ),
  ];
}

/** @param {JobEntry} job */
function fixLines( job ) {
  const debt = job.fix_debt;
  if ( debt === null ) return [ NOT_REPORTED ];
  if ( debt.kind === "reported" ) return [ `- Named, not acted on: ${ formatCount( debt.open_reported ) }`, ...trendLine( "rows opened", debt.points ) ];
  const trend = trendArrow( debt.points );
  const lines = [
    `- Unfiled: ${ formatCount( debt.unfiled ) }${ trend === "" ? "" : ` ${ trend }` }`,
    `- Filed in total: ${ formatCount( debt.filed_total ) }`,
    `- Open now: ${ formatCount( debt.open_now ) }`,
    `- Closed in window: ${ formatCount( debt.closed_in_window ) }`,
    `- Own mark: ${ mdText( debt.own_mark ?? NOT_REPORTED ) }`,
  ];
  lines.push( ...trendLine( "rows opened", debt.points ) );
  if ( isSafeHref( debt.store_href ) ) lines.push( `- ${ mdLink( debt.store_href, "Rows in the task store" ) }` );
  return lines;
}

/** @param {JobEntry} job @param {string} todayIso */
function scheduleLines( job, todayIso ) {
  const s     = job.schedule;
  const lines = [];
  if ( job.liveness !== null ) lines.push( `- Liveness: ${ mdText( job.liveness.kind ) } unit ${ mdText( job.liveness.unit ) }` );
  if ( job.schedule_unverified ) lines.push( "- Check: schedule unverified: the installed schedule could not be read" );
  lines.push( `- Runs: ${ s === null || s.entries.length === 0 ? "unscheduled" : mdText( s.entries.join( "; " ) ) }` );
  lines.push( `- Last due: ${ s === null ? NOT_REPORTED : formatWhen( s.last_due, todayIso ) }` );
  lines.push( `- Next due: ${ s === null ? NOT_REPORTED : formatWhen( s.next_due, todayIso ) }` );
  lines.push( `- Grace: ${ graceText( job ) }` );
  lines.push( `- Tells Rick: ${ notifyIntervalText( job ) }` );
  return lines;
}

/**
 * The lines of one switch, warnings included.
 *
 * @param {CronJobRow} row
 * @param {readonly CronJobRow[]} cronRows
 * @param {FormatTime} formatTime
 */
function switchLines( row, cronRows, formatTime ) {
  const lines = [
    `- State: ${ cronStateText( row.enabled ) }`,
    `- Cron schedule: ${ mdText( row.schedule ) }`,
    `- Last changed: ${ mdText( cronChangedText( row, formatTime ) ) }`,
    `- Reads: ${ cronReadsText( row ) }`,
  ];
  if ( row.drift ) lines.push( `- Check: ${ CRON_DRIFT_TEXT }` );
  if ( row.honoured && row.enabled === null ) lines.push( `- Check: ${ CRON_UNREADABLE_TEXT }` );
  const inside = cronInsideText( row, cronRows );
  if ( inside !== null ) lines.push( `- Check: ${ mdText( inside ) }` );
  return lines;
}

/** @param {JobEntry} job */
function peopleLines( job ) {
  const lines = [
    `- Owner: ${ mdText( job.owner ) }`,
    `- Told: ${ job.audience.length === 0 ? "the owner" : mdText( job.audience.join( ", " ) ) }`,
  ];
  for ( const row of job.rows ) lines.push( `- ${ mdLink( row.href, row.title ) }` );
  if ( isSafeHref( job.detail_link ) ) lines.push( `- ${ mdLink( job.detail_link, "Open the detail page" ) }` );
  return lines;
}

/** The sections every job has, at one heading level.
 *
 *  `switchPart` goes after Schedule.
 *  @param {JobEntry} job @param {string} todayIso @param {number} level @param {string | null} switchPart */
function jobSections( job, todayIso, level, switchPart ) {
  const parts = [ section( "Reasons", reasonLines( job ), level ) ];
  if ( job.liveness === null ) parts.push( section( "Last attempts", stripLines( job, todayIso ), level ) );
  if ( job.applies.scan_debt && job.liveness === null ) parts.push( section( "Scan debt", scanLines( job, todayIso ), level ) );
  if ( job.applies.fix_debt ) parts.push( section( "Fix debt", fixLines( job ), level ) );
  parts.push( section( "Schedule", scheduleLines( job, todayIso ), level ) );
  if ( switchPart !== null ) parts.push( switchPart );
  parts.push( section( "Evidence", job.evidence.length === 0
    ? [ NOT_REPORTED ]
    : job.evidence.map( ( e ) => `- ${ mdLink( e.href, `${ e.label }: ${ e.path }` ) }` ), level ) );
  parts.push( section( "People", peopleLines( job ), level ) );
  const names = notReportedNames( job );
  parts.push( section( "Not reported", [ names.length === 0 ? "Every figure was reported." : mdText( names.join( ", " ) ) ], level ) );
  return parts;
}

/**
 * The markdown abstract for one job.
 *
 * Requires:
 *   - `todayIso` starts with YYYY-MM-DDTHH:MM
 *   - `cronRows` are the rows of the switch list, so a job inside another's tick can say so
 *
 * Ensures:
 *   - the headings are Reasons, Last attempts (not for a liveness job), Scan debt, Fix debt (each only when it applies),
 *     Schedule, Switch (only for a job with one), Evidence, People and Not reported, in that order
 *   - a debt of two or more points carries its trend as text, named "scan debt" or "rows opened"
 *   - each target of the job follows as its own "Target:" block with the same sections
 *   - a switch-only job (`cron_only`) carries its title, its Switch and one line saying why nothing else is reported
 *   - job-writer text is escaped, and only an on-server path becomes a link
 *
 * @param {JobEntry} job
 * @param {string} todayIso
 * @param {readonly CronJobRow[]} cronRows
 * @param {FormatTime} formatTime
 * @returns {string}
 */
export function abstractMarkdown( job, todayIso, cronRows, formatTime ) {
  const row   = job.cron ?? null;
  const own   = row === null ? null : section( "Switch", switchLines( row, cronRows, formatTime ) );
  const title = `# ${ nameOf( job ) }\n`;
  if ( job.cron_only === true && own !== null ) return [ title, ...descriptionBlock( job ), own, "No run reports for this job: reporting is switched off.\n" ].join( "\n" );
  const parts = [ title, ...descriptionBlock( job ), ...jobSections( job, todayIso, 2, own ) ];
  for ( const target of job.targets ) {
    parts.push( section( `Target: ${ nameOf( target ) }`, [] ).trimEnd() + "\n" );
    parts.push( ...jobSections( target, todayIso, 3, null ) );
  }
  return parts.join( "\n" );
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
    CRON_DRIFT_TEXT, CRON_UNREADABLE_TEXT, CRON_READS_TEXT, cronStateText, cronReadsText, cronInsideText, cronChangedText, mdText, mdLink, abstractMarkdown,
  };
}

/* c8 ignore next */ // load-time bridge: a node test has no window, a browser always does.
if ( typeof window !== "undefined" ) publishOnWindow( window );
