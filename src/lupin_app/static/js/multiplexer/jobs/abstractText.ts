/* c8 ignore next */ // tsx phantom-branch artifact on file-header line.
// The 📋 abstract of a job.
//
// Row c80ef763: it is what the expanded accordion panel used to show: reasons, last attempts, scan debt, fix debt,
// schedule, evidence, people and what was not reported. The text leaves the list and goes behind the
// 📋, the way a notification's abstract does. Every writer-supplied string is escaped, and a link is
// drawn only for a path on this server (isSafeHref), because the reader passes through strings that
// job writers produced. Nothing here touches the DOM or the clock.

import { abstractMarkdown as sharedAbstract } from "../../shared/job-format.js";
import { formatDateTime } from "../../shared/row-stamp.js";
import type { CronJobRow } from "./cronFormat";
import type { JobEntry } from "./types";

export { mdLink, mdText } from "../../shared/job-format.js";

/** The markdown abstract for one job, its switch times in the app zone. */
/* c8 ignore next */ // tsx phantom-branch artifact on function declaration line: the never-run CJS export annotation maps onto the last function.
export function abstractMarkdown( job: JobEntry, todayIso: string, cronRows: readonly CronJobRow[] = [], appTimezone?: string ): string {
  return sharedAbstract( job, todayIso, cronRows, ( at ) => formatDateTime( at, appTimezone ) );
}
