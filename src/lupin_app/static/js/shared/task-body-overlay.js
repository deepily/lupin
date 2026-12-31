// The task-body overlay, shared by both web clients.
//
// The task list's 📄 and a card's 📋 view link open it.
// The bundle imports it; notifications.js, a classic script, reads window.LUPIN_TASK_BODY_OVERLAY when it is clicked.

import { formatAmendmentStamps } from "./row-stamp.js";

/**
 * The document-level Escape listener for the open overlay; null when none is open.
 *
 * @type {( ( e: KeyboardEvent ) => void ) | null}
 */
let overlayKeyListener = null;

/** Remove the overlay and its Escape listener. Safe to call when none is open. */
export function dismissTaskBodyOverlay() {
  if ( overlayKeyListener !== null ) {
    document.removeEventListener( "keydown", overlayKeyListener );
    overlayKeyListener = null;
  }
  const existing = document.getElementById( "task-body-overlay" );
  if ( existing !== null ) existing.remove();
}

/**
 * Show a small overlay with a task's text, built with createElement and textContent.
 *
 * Requires:
 *   - bodyText is the text to show (set as textContent, never as HTML)
 *   - idLabel is the short id for the header (may be "")
 *
 * Ensures:
 *   - exactly one #task-body-overlay is open, holding the header and the text with its amendment times in the app timezone
 *   - a backdrop click and the Escape key close it; a click inside the panel does not
 *   - a document with no body is a no-op
 *
 * @param {string} bodyText
 * @param {string} idLabel
 * @param {string | null} [appTimezone]  without it, the zone the page configured
 */
export function openTaskBodyOverlay( bodyText, idLabel, appTimezone ) {
  dismissTaskBodyOverlay();
  if ( !document.body ) return;

  const overlay = document.createElement( "div" );
  overlay.id        = "task-body-overlay";
  overlay.className = "task-body-overlay";

  const panel = document.createElement( "div" );
  panel.className = "task-body-overlay-content";

  const header = document.createElement( "div" );
  header.className = "task-body-overlay-header";
  header.textContent = idLabel ? `Task ${ idLabel }` : "Task detail";

  const pre = document.createElement( "pre" );
  pre.className = "task-body-overlay-body";
  pre.textContent = formatAmendmentStamps( bodyText, appTimezone );

  panel.appendChild( header );
  panel.appendChild( pre );
  overlay.appendChild( panel );

  overlay.addEventListener( "click", () => dismissTaskBodyOverlay() );
  panel.addEventListener( "click", ( e ) => e.stopPropagation() );

  overlayKeyListener = ( e ) => {
    if ( e.key === "Escape" ) dismissTaskBodyOverlay();
  };
  document.addEventListener( "keydown", overlayKeyListener );

  document.body.appendChild( overlay );
}

/**
 * Hang the overlay on a window for the classic scripts.
 *
 * @param {Window} win
 */
export function publishOnWindow( win ) {
  win.LUPIN_TASK_BODY_OVERLAY = { openTaskBodyOverlay, dismissTaskBodyOverlay };
}

/* c8 ignore next */ // load-time bridge: a node test has no window, a browser always does.
if ( typeof window !== "undefined" ) publishOnWindow( window );
