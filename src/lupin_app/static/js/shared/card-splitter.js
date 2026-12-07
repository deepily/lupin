/* c8 ignore next */ // tsx phantom-branch artifact on file-header line.

// The drag bar between an action-required card and the content below it, shared by both clients.
//
// With no drag, the stylesheet sizes the card's slot to the whole card. A drag fixes the slot's height.
// A different card clears that height, so a new card is fitted again.
// The notifications page reads the published window.LUPIN_CARD_SPLITTER; the multiplexer imports the module.

/** The least height a drag leaves the card's slot, in pixels. */
export const MIN_CARD = 80;

/** The least height a drag leaves the content below the card, in pixels. */
export const MIN_BODY = 120;

/**
 * Say how tall the card's slot is when the bar is dragged to a pointer position.
 *
 * Requires:
 *   - all four are viewport pixel values from the same frame
 *
 * Ensures:
 *   - the pointer's distance below the slot's top, kept between MIN_CARD and the height
 *     that still leaves the content MIN_BODY
 *   - a pane too small for both gives MIN_CARD
 *
 * @param {number} pointerY
 * @param {number} slotTop
 * @param {number} paneBottom
 * @param {number} barHeight
 * @returns {number}
 */
export function cardHeight( pointerY, slotTop, paneBottom, barHeight ) {
  const most = paneBottom - slotTop - barHeight - MIN_BODY;
  return Math.max( MIN_CARD, Math.min( pointerY - slotTop, most ) );
}

/**
 * Wire the bar inside one reading pane.
 *
 * Requires:
 *   - pane holds `#content-pane-action-slot` and `#content-pane-card-splitter`
 *
 * Ensures:
 *   - dragging the bar sets the slot's flex-basis; releasing ends the drag
 *   - the height is cleared when the active card changes or leaves
 *   - returns a function that removes every listener and clears the height
 *
 * @param {HTMLElement} pane
 * @returns {() => void}
 */
export function initCardSplitter( pane ) {
  const doc  = pane.ownerDocument;
  const slot = /** @type {HTMLElement} */ ( pane.querySelector( "#content-pane-action-slot" ) );
  const bar  = /** @type {HTMLElement} */ ( pane.querySelector( "#content-pane-card-splitter" ) );

  const activeCard = () => {
    const card = /** @type {HTMLElement | null} */ ( slot.querySelector( ".action-required-active-slot > *, #action-required-active-slot > *" ) );
    return card === null ? "" : card.dataset.idHash || card.id;
  };
  let shown = activeCard();

  /** @param {MouseEvent} ev */
  const move = ( ev ) => {
    const height = cardHeight( ev.clientY, slot.getBoundingClientRect().top, pane.getBoundingClientRect().bottom, bar.offsetHeight );
    slot.style.flex = `0 0 ${height}px`;
  };
  const stop = () => {
    bar.classList.remove( "dragging" );
    doc.body.classList.remove( "card-splitter-dragging" );
    doc.removeEventListener( "mousemove", move );
    doc.removeEventListener( "mouseup", stop );
  };
  /** @param {MouseEvent} ev */
  const start = ( ev ) => {
    ev.preventDefault();
    bar.classList.add( "dragging" );
    doc.body.classList.add( "card-splitter-dragging" );
    doc.addEventListener( "mousemove", move );
    doc.addEventListener( "mouseup", stop );
  };
  bar.addEventListener( "mousedown", start );

  const view    = /** @type {Window & typeof globalThis} */ ( doc.defaultView );
  const watcher = new view.MutationObserver( () => {
    const now = activeCard();
    if ( now === shown ) return;
    shown           = now;
    slot.style.flex = "";
  } );
  watcher.observe( slot, { childList: true, subtree: true } );

  return () => {
    watcher.disconnect();
    stop();
    bar.removeEventListener( "mousedown", start );
    slot.style.flex = "";
  };
}

/**
 * Puts the surface on a window object as `LUPIN_CARD_SPLITTER`.
 *
 * @param {any} win
 */
export function publishOnWindow( win ) {
  win.LUPIN_CARD_SPLITTER = { initCardSplitter };
}

// The classic-script bridge: notifications.js reads the global when it is called.
/* c8 ignore next */ // tsx adds an empty never-run range at the file tail; the publish line itself is run and asserted.
publishOnWindow( globalThis );
