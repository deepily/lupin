/* c8 ignore next */ // tsx phantom-branch artifact on file-header line.

// The drag bar between an action-required card and the content below it, shared by both clients.
//
// With no drag, the stylesheet sizes the card's slot to the whole card. A drag fixes the slot's height.
// The slot never gets shorter than the card's answer row needs, as measured on the card now showing.
// A different card clears that height, so a new card is fitted again.
// The notifications page reads the published window.LUPIN_CARD_SPLITTER; the multiplexer imports the module.

/** The least height a drag leaves the card's slot, in pixels. */
export const MIN_CARD = 80;

/** The least height a drag leaves the content below the card, in pixels. */
export const MIN_BODY = 120;

// The rows the two stylesheets hold at the bottom of a scrolling card (`position: sticky`).
const ANSWER_ROWS = ".response-buttons, .response-input-container, .mc-actions, .batch-submit-actions, .action-required-controls";

/**
 * Measure the least height the card's slot can have with the answer row wholly in view.
 *
 * Requires:
 *   - slot is the card's scrolling slot, laid out
 *
 * Ensures:
 *   - a sticky row cannot rise above the content top of the box around it, so the result is
 *     that top's distance into the slot, plus the row, plus the slot's own borders
 *   - an ancestor with `display: contents` makes no box and is passed over
 *   - the tallest need among the showing rows; 0 when no row is showing
 *
 * @param {HTMLElement} slot
 * @returns {number}
 */
export function answerFloor( slot ) {
  const view    = /** @type {Window & typeof globalThis} */ ( slot.ownerDocument.defaultView );
  const px      = ( /** @type {string} */ value ) => parseFloat( value ) || 0;
  const borders = slot.offsetHeight - slot.clientHeight;
  const top     = slot.getBoundingClientRect().top + slot.clientTop - slot.scrollTop;
  let floor     = 0;
  for ( const row of /** @type {NodeListOf<HTMLElement>} */ ( slot.querySelectorAll( ANSWER_ROWS ) ) ) {
    if ( row.offsetHeight === 0 ) continue;
    let box = /** @type {HTMLElement} */ ( row.parentElement );
    while ( box !== slot && view.getComputedStyle( box ).display === "contents" ) box = /** @type {HTMLElement} */ ( box.parentElement );
    const style = view.getComputedStyle( box );
    const start = box.getBoundingClientRect().top + px( style.borderTopWidth ) + px( style.paddingTop ) - top;
    floor       = Math.max( floor, Math.ceil( start + px( view.getComputedStyle( row ).marginTop ) + row.offsetHeight + borders ) );
  }
  return floor;
}

/**
 * Say how tall the card's slot is when the bar is dragged to a pointer position.
 *
 * Requires:
 *   - the first four are viewport pixel values from the same frame
 *   - floor is what answerFloor gave for the card showing
 *
 * Ensures:
 *   - the pointer's distance below the slot's top, kept between the least card height and
 *     the height that still leaves the content MIN_BODY
 *   - the least card height is the larger of MIN_CARD and floor
 *   - a pane too small for both gives the least card height: the answer row wins
 *
 * @param {number} pointerY
 * @param {number} slotTop
 * @param {number} paneBottom
 * @param {number} barHeight
 * @param {number} [floor]
 * @returns {number}
 */
export function cardHeight( pointerY, slotTop, paneBottom, barHeight, floor = 0 ) {
  const most = paneBottom - slotTop - barHeight - MIN_BODY;
  return Math.max( MIN_CARD, floor, Math.min( pointerY - slotTop, most ) );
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
 *   - the slot's min-height follows answerFloor as the card is drawn, redrawn or resized,
 *     so neither a drag nor a short window hides the answer row
 *   - returns a function that removes every listener and clears both heights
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

  const view = /** @type {Window & typeof globalThis} */ ( doc.defaultView );
  const fit  = () => {
    const floor          = answerFloor( slot );
    slot.style.minHeight = floor > MIN_CARD ? `${floor}px` : "";
    return floor;
  };
  const sizes = new view.ResizeObserver( () => { fit(); } );
  const watch = () => {
    sizes.disconnect();
    for ( const el of [ slot, ...slot.querySelectorAll( "*" ) ] ) sizes.observe( el );
  };
  watch();

  /** @param {MouseEvent} ev */
  const move = ( ev ) => {
    const height = cardHeight( ev.clientY, slot.getBoundingClientRect().top, pane.getBoundingClientRect().bottom, bar.offsetHeight, fit() );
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

  const watcher = new view.MutationObserver( () => {
    watch();
    fit();
    const now = activeCard();
    if ( now === shown ) return;
    shown           = now;
    slot.style.flex = "";
  } );
  watcher.observe( slot, { childList: true, subtree: true } );

  return () => {
    watcher.disconnect();
    sizes.disconnect();
    stop();
    bar.removeEventListener( "mousedown", start );
    slot.style.flex      = "";
    slot.style.minHeight = "";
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
