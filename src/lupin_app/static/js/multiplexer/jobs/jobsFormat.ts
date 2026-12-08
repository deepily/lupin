/* c8 ignore next */ // tsx phantom-branch artifact on file-header line.
// Text rules for the jobs page.
//
// Nothing here touches the DOM or the clock. Times are read straight off the ISO text the reader
// sent ("2026-11-07T19:31:02-05:00" prints as 19:31), so a page opened in another time zone shows
// the same wall time as the log it points at, and a test needs no fake clock.

// The formatters live once, in shared/job-format.js, which the legacy list also reads through
// window.LUPIN_JOB_FORMAT (row d9058afa). This file re-exports them and keeps the sort orders.

import type { JobEntry, JobState } from "./types";

export {
  STATE_ORDER, NOT_REPORTED, formatWhen, formatCount, trendArrow, headerLine, badgeText, lastRunText, lastFinishedText,
  scanText, freshnessText, fixText, clearsText, notReportedNames, graceText, notifyIntervalText, isSafeHref,
} from "../../shared/job-format.js";

/** Which way a sort order runs. "asc" is the order's own direction; "desc" reverses it. */
export type SortDirection = "asc" | "desc";

/** The reader's pick: a SORT_ORDERS id, or null for the default active-first order. */
export interface JobSort {
  id        : string | null;
  direction : SortDirection;
}

/** One sort order a reader can pick from a column header. */
export interface SortOrder {
  id      : string;
  /** The column heading that carries it. */
  label   : string;
  /** Runs in the ascending direction; ties fall back to the default order. */
  compare : ( a: JobEntry, b: JobEntry ) => number;
}

/** No header picked: service name A to Z. */
export const DEFAULT_SORT: JobSort = { id: null, direction: "asc" };

// Failing is the most urgent state (Rick, 11 Nov, row 4b807ffd).
/**
 * The states by urgency, least urgent first.
 *
 * It is not STATE_ORDER, which orders the header line.
 */
export const HEALTH_URGENCY: readonly JobState[] = [ "healthy", "behind", "silent", "unknown", "failing" ];

/**
 * When the job's last attempt began, in milliseconds.
 *
 * A job with no attempt, or an unreadable time, counts as -1, the oldest.
 */
function attemptTime( j: JobEntry ): number {
  return j.last_attempt === null ? -1 : ( Date.parse( j.last_attempt.started_at ) || -1 );
}

// Row 4b807ffd: the three orders Rick asked for. A fourth order is one more entry.
/**
 * The sort orders a reader can pick from the column headers.
 *
 * One entry each. Another order is one more entry here and nothing else. Health runs by
 * HEALTH_URGENCY, healthy at one end and failing at the other. Last run runs oldest first when
 * ascending, a job that never ran first.
 */
export const SORT_ORDERS: readonly SortOrder[] = [
  { id: "name",   label: "Service", compare: defaultCompare },
  { id: "health", label: "Status",  compare: ( a, b ) => HEALTH_URGENCY.indexOf( a.state ) - HEALTH_URGENCY.indexOf( b.state ) },
  { id: "last-run", label: "Last run", compare: ( a, b ) => attemptTime( a ) - attemptTime( b ) },
];

// Rick, 11 Nov, row 1ac04991: the default order is service name A to Z, not active first.
function defaultCompare( a: JobEntry, b: JobEntry ): number {
  return a.title.localeCompare( b.title ) || ( a.target ?? "" ).localeCompare( b.target ?? "" );
}

/**
 * Sort the jobs, by service name A to Z when no sort is picked.
 *
 * The default order is title, then target. A picked order uses its
 * own comparator, reversed for "desc", with ties in the default order. The input is kept.
 *
 * Raises:
 *   - Error when sort.id names no entry of SORT_ORDERS
 */
export function sortJobs( jobs: readonly JobEntry[], sort: JobSort = DEFAULT_SORT ): JobEntry[] {
  if ( sort.id === null ) return [ ...jobs ].sort( defaultCompare );
  const order = SORT_ORDERS.find( ( o ) => o.id === sort.id );
  if ( order === undefined ) throw new Error( `unknown sort order: ${ sort.id }` );
  const sign = sort.direction === "desc" ? -1 : 1;
  return [ ...jobs ].sort( ( a, b ) => sign * order.compare( a, b ) || defaultCompare( a, b ) );
}

/**
 * The sort a click on a sortable header gives.
 *
 * A new column sorts ascending, a second click descending, a third returns to the default order.
 */
/* c8 ignore next */ // tsx phantom-branch artifact on function declaration line: the never-run CJS export annotation maps onto the last function.
export function nextSort( sort: JobSort, id: string ): JobSort {
  if ( sort.id !== id ) return { id, direction: "asc" };
  return sort.direction === "asc" ? { id, direction: "desc" } : DEFAULT_SORT;
}
