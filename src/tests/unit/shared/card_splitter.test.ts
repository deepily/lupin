// The drag bar between an action-required card and the content below it, in both clients.
//
// Run via:
//   npx tsx --test src/tests/unit/shared/card_splitter.test.ts

import { test, before, after, beforeEach } from "node:test";
import assert from "node:assert/strict";
import { GlobalRegistrator } from "@happy-dom/global-registrator";

import { MIN_BODY, MIN_CARD, answerFloor, cardHeight, initCardSplitter, publishOnWindow } from "../../../lupin_app/static/js/shared/card-splitter.js";

before( () => { GlobalRegistrator.register(); } );
after( async () => { await GlobalRegistrator.unregister(); } );
beforeEach( () => { document.body.innerHTML = ""; } );

const tick = () => new Promise( ( resolve ) => setTimeout( resolve, 0 ) );

/** A pane with its slot, bar and body; the slot starts at y=100 and the pane ends at y=900. */
function pane( cardMarkup: string ) {
  document.body.innerHTML = `<aside id="content-pane"><div class="content-pane-action-slot" id="content-pane-action-slot">${cardMarkup}</div>`
    + `<div class="content-pane-card-splitter" id="content-pane-card-splitter"></div><div class="content-pane-body"></div></aside>`;
  const root = document.getElementById( "content-pane" ) as HTMLElement;
  const slot = root.querySelector( ".content-pane-action-slot" ) as HTMLElement;
  const bar  = root.querySelector( ".content-pane-card-splitter" ) as HTMLElement;
  slot.getBoundingClientRect = () => ( { top: 100 } ) as DOMRect;
  root.getBoundingClientRect = () => ( { bottom: 900 } ) as DOMRect;
  Object.defineProperty( bar, "offsetHeight", { value: 6 } );
  return { root, slot, bar };
}

const move = ( y: number ) => document.dispatchEvent( new MouseEvent( "mousemove", { clientY: y } ) );
const press = ( bar: HTMLElement ) => bar.dispatchEvent( new MouseEvent( "mousedown", { cancelable: true } ) );
const release = () => document.dispatchEvent( new MouseEvent( "mouseup" ) );

const LEGACY = `<div id="action-required-active-slot"><div id="action-required-one">card</div></div>`;
const MUX    = `<div class="action-required-active-slot"><div data-id-hash="one">card</div></div>`;

test( "the height follows the pointer, within what both halves need", () => {
  assert.equal( cardHeight( 400, 100, 900, 6 ), 300 );
  assert.equal( cardHeight( 110, 100, 900, 6 ), MIN_CARD );
  assert.equal( cardHeight( 899, 100, 900, 6 ), 900 - 100 - 6 - MIN_BODY );
  assert.equal( cardHeight( 400, 100, 200, 6 ), MIN_CARD );
} );

test( "dragging sets the slot's height and releasing ends the drag", () => {
  const { root, slot, bar } = pane( LEGACY );
  initCardSplitter( root );
  move( 400 );
  assert.equal( slot.style.flex, "", "a move with no press does nothing" );
  press( bar );
  assert.ok( bar.classList.contains( "dragging" ) && document.body.classList.contains( "card-splitter-dragging" ) );
  move( 400 );
  assert.equal( slot.style.flex, "0 0 300px" );
  release();
  move( 700 );
  assert.equal( slot.style.flex, "0 0 300px" );
  assert.ok( !bar.classList.contains( "dragging" ) && !document.body.classList.contains( "card-splitter-dragging" ) );
} );

for ( const [ client, markup, selector, rename ] of [
  [ "notifications", LEGACY, "#action-required-active-slot", ( el: HTMLElement ) => { el.id = "action-required-two"; } ],
  [ "multiplexer",   MUX,    ".action-required-active-slot", ( el: HTMLElement ) => { el.dataset.idHash = "two"; } ],
] as const ) {
  test( `${client}: a different card is fitted again, a redraw of the same card is not`, async () => {
    const { root, slot, bar } = pane( markup );
    initCardSplitter( root );
    press( bar ); move( 400 ); release();

    const active = slot.querySelector( selector ) as HTMLElement;
    const redraw = active.firstElementChild!.cloneNode( true ) as HTMLElement;
    active.replaceChildren( redraw );
    await tick();
    assert.equal( slot.style.flex, "0 0 300px" );

    const next = redraw.cloneNode( true ) as HTMLElement;
    rename( next );
    active.replaceChildren( next );
    await tick();
    assert.equal( slot.style.flex, "" );
  } );
}

test( "the height is cleared when the card leaves", async () => {
  const { root, slot, bar } = pane( LEGACY );
  initCardSplitter( root );
  press( bar ); move( 400 ); release();
  slot.replaceChildren();
  await tick();
  assert.equal( slot.style.flex, "" );
} );

test( "unwiring mid-drag removes the listeners and the height", () => {
  const { root, slot, bar } = pane( LEGACY );
  const unwire = initCardSplitter( root );
  press( bar ); move( 400 );
  unwire();
  move( 500 );
  press( bar ); move( 500 );
  assert.equal( slot.style.flex, "" );
  assert.ok( !document.body.classList.contains( "card-splitter-dragging" ) );
} );

test( "the classic page gets the same function on its window", () => {
  const win: Record<string, unknown> = {};
  publishOnWindow( win );
  assert.deepEqual( win.LUPIN_CARD_SPLITTER, { initCardSplitter } );
} );

/** Give an element the box a browser would: its top, and a height for offsetHeight. */
function box( el: Element, top: number, height: number ) {
  el.getBoundingClientRect = () => ( { top } ) as DOMRect;
  Object.defineProperty( el, "offsetHeight", { value: height, configurable: true } );
}

/** A slot at y=100 and a card at y=183 whose answer row is inside a boxless wrapper. */
function cardWithRow( rowHeight: number ) {
  const made = pane( `<div id="widget" style="padding-top: 4px; border-top: 1px solid red">`
    + `<div style="display: contents"><div class="action-required-controls" style="margin-top: 6px"></div></div>`
    + `<div class="mc-actions"></div></div>` );
  box( made.slot, 100, 202 );
  Object.defineProperty( made.slot, "clientHeight", { value: 200, configurable: true } );
  box( made.slot.querySelector( "#widget" )!, 183, 500 );
  box( made.slot.querySelector( ".action-required-controls" )!, 600, rowHeight );
  box( made.slot.querySelector( ".mc-actions" )!, 600, 0 );
  return made;
}

test( "the floor is the card's content top, the row's margin and height, and the slot's border", () => {
  const { slot } = cardWithRow( 30 );
  assert.equal( answerFloor( slot ), ( 183 - 100 + 1 + 4 ) + 6 + 30 + 2 );
  Object.defineProperty( slot, "scrollTop", { value: 50 } );
  assert.equal( answerFloor( slot ), ( 183 - 100 + 50 + 1 + 4 ) + 6 + 30 + 2, "a scrolled slot measures the same card" );
} );

test( "with no row showing there is no floor", () => {
  assert.equal( answerFloor( cardWithRow( 0 ).slot ), 0 );
} );

test( "a row directly in the slot is measured from the slot", () => {
  const { slot } = pane( `<div class="response-buttons"></div>` );
  box( slot, 100, 90 );
  Object.defineProperty( slot, "clientHeight", { value: 90 } );
  box( slot.firstElementChild!, 100, 44 );
  assert.equal( answerFloor( slot ), 44 );
} );

test( "a drag to the top stops at the floor, and a pane too small for both keeps the floor", () => {
  assert.equal( cardHeight( 110, 100, 900, 6, 126 ), 126 );
  assert.equal( cardHeight( 400, 100, 200, 6, 126 ), 126 );
  assert.equal( cardHeight( 400, 100, 900, 6, 126 ), 300 );
  const { root, slot, bar } = cardWithRow( 30 );
  initCardSplitter( root );
  press( bar ); move( 0 ); release();
  assert.equal( slot.style.flex, "0 0 126px" );
  assert.equal( slot.style.minHeight, "126px" );
} );

test( "the floor follows the card as it resizes, and is lifted on unwiring", async () => {
  let resized = () => {};
  const watched = new Set<Element>();
  const real = window.ResizeObserver;
  window.ResizeObserver = class {
    constructor( callback: () => void ) { resized = callback; }
    observe( el: Element ) { watched.add( el ); }
    unobserve() {}
    disconnect() { watched.clear(); }
  } as unknown as typeof ResizeObserver;
  try {
    const { root, slot } = cardWithRow( 30 );
    const unwire = initCardSplitter( root );
    const row = slot.querySelector( ".action-required-controls" )!;
    assert.ok( watched.has( slot ) && watched.has( row ) );
    assert.equal( slot.style.minHeight, "", "nothing is set until a size arrives" );
    resized();
    assert.equal( slot.style.minHeight, "126px" );
    box( row, 600, 70 );
    resized();
    assert.equal( slot.style.minHeight, "166px" );
    const added = document.createElement( "p" );
    slot.append( added );
    await tick();
    assert.ok( watched.has( added ), "a newly drawn element is watched" );
    box( row, 600, 0 );
    resized();
    assert.equal( slot.style.minHeight, "", "no row, so the stylesheet's own minimum applies" );
    box( row, 600, 30 );
    resized();
    unwire();
    assert.equal( slot.style.minHeight, "" );
    assert.equal( watched.size, 0 );
  } finally {
    window.ResizeObserver = real;
  }
} );
