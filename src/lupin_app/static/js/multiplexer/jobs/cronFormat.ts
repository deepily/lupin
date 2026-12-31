/* c8 ignore next */ // tsx phantom-branch artifact on file-header line.
// Text rules for a job's switch.
//
// Row c80ef763 merged the Scheduled Jobs pane into the jobs list. Nothing here touches the DOM, the network or the clock. They were the text rules of the Scheduled
// Jobs pane (rows 063fc1a8, c38a49bd); the jobs list now draws a job's switch on its second line.
// The words live in shared/job-format.js, which the legacy client reads too. The two clients share no renderer, store, model or
// template (row 87812328); pure helpers may be shared (Rick, 7 December 2026: TODO.md Decisions Log, row 87812328).

import { cronChangedText as sharedChangedText } from "../../shared/job-format.js";
import { formatDateTime } from "../../shared/row-stamp.js";
import { ApiError, apiErrorDetail } from "../api/ApiClient";

/** The list door, and the root of each job's flip door. */
export const CRON_JOBS_PATH   = "/api/cron-jobs";
/** What a row says when no flip has ever been recorded for it. */
export const CRON_NOT_REPORTED = "not reported";
export { CRON_DRIFT_TEXT, CRON_READS_TEXT, CRON_UNREADABLE_TEXT, cronInsideText, cronReadsText, cronStateText } from "../../shared/job-format.js";
/** What an alarm job's first turn-off click says; a second click confirms. */
export const CRON_CONFIRM_TEXT = "Turning this off also silences what would report it. Click again to confirm.";

/** One job's switch row, as GET /api/cron-jobs and the socket frame carry it. */
export interface CronJobRow {
  job             : string;
  title           : string;
  /** The job's plain-English description, the same text the registry gives the summary entry. */
  description     : string;
  schedule        : string;
  key             : string;
  enabled         : boolean | null;
  honoured        : boolean;
  drift           : boolean;
  last_changed_by : string | null;
  last_changed_at : string | null;
  /** "run" for a wrapper-started job, "tick" for a loop that checks every tick, else none. */
  reads?          : string | null;
  /** True for one of the alarm jobs: turning it off silences what would report it. */
  alarm?          : boolean;
  /** The job whose tick this one runs inside, or null. */
  inside?         : string | null;
}

/** The list door's answer. */
export interface CronJobsSummary {
  jobs            : CronJobRow[];
  caller_is_admin : boolean;
}

/** The path of the flip door for one job. */
export function cronFlipPath( job: string ): string {
  return `${ CRON_JOBS_PATH }/${ encodeURIComponent( job ) }/enabled`;
}

/** "who, 2026.11.13 at 21:05:44" in the app zone, else the not-reported text. */
export function cronChangedText( row: CronJobRow, appTimezone?: string ): string {
  return sharedChangedText( row, ( at ) => formatDateTime( at, appTimezone ) );
}

/** The `detail` sentence of a refusal body, or null. */
export function refusalDetail( err: ApiError ): string | null {
  return apiErrorDetail( err.message.slice( Math.max( err.message.indexOf( "{" ), 0 ) ), null );
}

/**
 * Turn the answer to a refused flip into one sentence for the row.
 *
 * Ensures:
 *   - 403, 404, 409 and 422 each get their own plain-words line; anything else shows its status
 *   - a 409 or 422 whose body carries a `detail` shows that detail instead of the generic line
 */
/* c8 ignore next */ // tsx phantom-branch artifact on function declaration line: the never-run CJS export annotation maps onto the last function.
export function cronFlipFailureText( err: unknown ): string {
  if ( !( err instanceof ApiError ) ) return `Flip failed: ${ String( err ) }`;
  if ( err.status === 403 ) return "Only an administrator can flip a job's switch.";
  if ( err.status === 404 ) return "The server does not know this job.";
  if ( err.status === 409 ) return refusalDetail( err ) ?? "The configuration file does not carry this job's switch yet.";
  if ( err.status === 422 ) return refusalDetail( err ) ?? "The server refused this flip.";
  return `Flip failed (HTTP ${ err.status }).`;
}
