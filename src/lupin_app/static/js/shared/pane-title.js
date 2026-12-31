/* c8 ignore next */ // tsx phantom-branch artifact on file-header line.

// The reading pane's title: the one rule both clients use, so it cannot differ between them.
//
// The notifications page reads the published window.LUPIN_PANE_TITLE; the multiplexer imports the module.

/** The title while an action-required card is in the pane. */
export const CARD_TITLE = "Action Required";

/**
 * Say what the reading pane's header reads.
 *
 * Requires:
 *   - cardInPane is true while an action-required card sits in the pane
 *   - entryTitle is the title of the abstract or document in the pane body, or null when there is none
 *
 * Ensures:
 *   - with no card: the entry's title, or "" when there is none
 *   - with a card: "Action Required", followed by " · <entry title>" when there is a title
 *
 * @param {boolean} cardInPane
 * @param {string | null | undefined} entryTitle
 * @returns {string}
 */
export function paneTitle( cardInPane, entryTitle ) {
  const title = entryTitle || "";
  if ( !cardInPane ) return title;
  return title === "" ? CARD_TITLE : CARD_TITLE + " · " + title;
}

/**
 * Puts the surface on a window object as `LUPIN_PANE_TITLE`.
 *
 * @param {any} win
 */
export function publishOnWindow( win ) {
  win.LUPIN_PANE_TITLE = { CARD_TITLE, paneTitle };
}

// The classic-script bridge: notifications.js reads the global when it is called.
/* c8 ignore next */ // tsx adds an empty never-run range at the file tail; the publish line itself is run and asserted.
publishOnWindow( globalThis );
