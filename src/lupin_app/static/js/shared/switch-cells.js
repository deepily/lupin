// @ts-check
// One scheduled job's switch row, built the same way by both web clients.
//
// The multiplexer imports it; cron-jobs.js, a classic script, reads window.LUPIN_SWITCH_CELLS when it paints.

import { CRON_DRIFT_TEXT, CRON_UNREADABLE_TEXT, cronChangedText, cronInsideText, cronReadsText, cronStateText } from "./job-format.js";

/** @typedef {import( "../multiplexer/jobs/cronFormat" ).CronJobRow} CronJobRow */

/**
 * One job's switch: schedule, state, notes, flip button and error span.
 *
 * Requires:
 *   - options.rows is every job's row, read for the job this one runs inside
 *   - options.formatTime renders the last change's time
 *
 * Ensures:
 *   - the button is disabled when the caller cannot flip, the state is unreadable or nothing reads the switch
 *   - a click calls options.onFlip with the row, the error span (hidden until written) and the button
 *
 * @param {Document} doc
 * @param {CronJobRow} row
 * @param {{ rows: readonly CronJobRow[], canFlip: boolean, formatTime: ( iso: string ) => string,
 *           onFlip: ( row: CronJobRow, note: HTMLElement, button: HTMLButtonElement ) => void }} options
 * @returns {HTMLElement}
 */
export function cronSwitchCells( doc, row, options ) {
  /** @type {( tag: string, name: string, text: string | null, testid?: string ) => HTMLElement} */
  const cell = ( tag, name, text, testid = name ) => {
    const node = doc.createElement( tag );
    node.className = name;
    node.textContent = text;
    node.setAttribute( "data-testid", testid );
    return node;
  };
  const unreadable = row.honoured && row.enabled === null;
  const item = cell( "span", unreadable ? "cron-item cron-unreadable" : "cron-item", null, "cron-item" );
  item.setAttribute( "data-job", row.job );
  const state = cell( "span", "cron-state", cronStateText( row.enabled ) );
  state.classList.add( `cron-state-${ cronStateText( row.enabled ).toLowerCase() }` );
  item.append(
    cell( "span", "cron-schedule", row.schedule ),
    state,
    cell( "span", "cron-changed", cronChangedText( row, options.formatTime ) ),
    cell( "span", "cron-honoured", cronReadsText( row ) ),
  );
  if ( row.drift ) item.appendChild( cell( "span", "cron-drift", CRON_DRIFT_TEXT ) );
  if ( unreadable ) item.appendChild( cell( "span", "cron-unreadable-note", CRON_UNREADABLE_TEXT, "cron-unreadable" ) );
  const inside = cronInsideText( row, options.rows );
  if ( inside !== null ) item.appendChild( cell( "span", "cron-inside", inside ) );
  const button = /** @type {HTMLButtonElement} */ ( cell( "button", "cron-flip", row.enabled === true ? "Turn off" : "Turn on" ) );
  button.type     = "button";
  button.disabled = !options.canFlip || row.enabled === null || !row.honoured;     // no key to flip yet, or nothing reads it
  const note = cell( "span", "cron-error", null );
  note.setAttribute( "role", "alert" );
  note.hidden = true;
  button.addEventListener( "click", () => options.onFlip( row, note, button ) );
  item.append( button, note );
  return item;
}

/**
 * Hang the builder on a window for the classic scripts.
 *
 * @param {Window} win
 */
export function publishOnWindow( win ) {
  win.LUPIN_SWITCH_CELLS = { cronSwitchCells };
}

/* c8 ignore next */ // load-time bridge: a node test has no window, a browser always does.
if ( typeof window !== "undefined" ) publishOnWindow( window );
