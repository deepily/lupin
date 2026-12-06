// Action-required-in-reading-pane mode (Rick 2026-06-08).
//
// In HORIZONTAL layout, _enterActionRequiredPaneMode LIFTS-AND-MOVES the live
// #action-required-content element into the reader pane at a forced 0.5 split,
// stashing the prior pane content + divider position. _exitActionRequiredPaneMode
// moves it back home and restores BOTH the prior content AND the divider (split
// ratio) — or closes the pane if nothing was stashed. happy-dom asserts the DOM
// moves + stash/restore arithmetic; visual confirmation is the Playwright E2E.
//
// Run via:
//   npx tsx --test src/tests/unit/notifications_js/action_required_pane.test.ts

import { test, before, beforeEach } from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";
import { dirname, resolve } from "node:path";
import vm from "node:vm";

import { GlobalRegistrator } from "@happy-dom/global-registrator";

const HERE = dirname( fileURLToPath( import.meta.url ) );
const NOTIFICATIONS_JS = resolve( HERE, "../../../lupin_app/static/js/notifications.js" );

before( () => {
  if ( typeof globalThis.document === "undefined" ) {
    GlobalRegistrator.register();
  }
  const fullSource = readFileSync( NOTIFICATIONS_JS, "utf8" );
  const initIdx    = fullSource.indexOf( "// Initialize when DOM is ready" );
  assert.ok( initIdx > 0, "bottom-of-file init marker must be found" );
  vm.runInThisContext( fullSource.slice( 0, initIdx ) + "\n;globalThis.NotificationsUI = NotificationsUI;" );
} );

function newUI(): Record<string, unknown> {
  const Ctor = ( globalThis as Record<string, unknown> ).NotificationsUI as { prototype: object };
  const ui = Object.create( Ctor.prototype ) as Record<string, unknown>;
  ui.debug                       = false;
  ui.log                         = (): void => {};
  ui._layoutMode                 = "horizontal";
  ui._contentPaneHistory         = [];
  ui._paneSplitRatio             = 0.667;
  ui._actionRequiredInPane       = false;
  ui._arPaneStash                = null;
  ui.actionRequiredNotifications = new Map();
  // Stubs for the pane plumbing the mode methods call.
  ui._applyPaneSplitRatio   = (): void => {};
  ui._updateToolbarPosition = (): void => {};
  ui._renderContentPaneEntry = function ( entry: unknown ): void { ( this as Record<string, unknown> )._renderedEntry = entry; };
  ui._closeContentPane = function (): void { const t = this as Record<string, number>; t._closeCalled = ( t._closeCalled || 0 ) + 1; };
  return ui;
}

function buildDOM(): { section: HTMLElement; content: HTMLElement; shell: HTMLElement; pane: HTMLElement; body: HTMLElement; slot: HTMLElement } {
  document.body.replaceChildren();
  const section = document.createElement( "div" ); section.id = "action-required-section";
  const content = document.createElement( "div" ); content.id = "action-required-content"; content.className = "section-content";
  content.innerHTML = "<div class='ar-card'>card</div>";
  section.appendChild( content );
  const shell = document.createElement( "div" ); shell.className = "content-shell";
  const pane  = document.createElement( "div" ); pane.id = "content-pane"; pane.hidden = true;
  const title = document.createElement( "div" ); title.id = "content-pane-title";
  const slot  = document.createElement( "div" ); slot.id = "content-pane-action-slot"; slot.hidden = true;
  const body  = document.createElement( "div" ); body.id = "content-pane-body";
  pane.appendChild( title ); pane.appendChild( slot ); pane.appendChild( body );
  shell.appendChild( pane );
  document.body.appendChild( section );
  document.body.appendChild( shell );
  return { section, content, shell, pane, body, slot };
}

beforeEach( () => { document.body.replaceChildren(); } );

test( "enter: lifts content into the slot above the body, hides home, forces 0.5, stashes prior ratio", () => {
  const ui = newUI();
  const { section, content, shell, pane, body, slot } = buildDOM();

  ( ui._enterActionRequiredPaneMode as () => void ).call( ui );

  assert.equal( ui._actionRequiredInPane, true );
  assert.ok( content.parentNode === slot, "content moved into the slot at the top of the pane" );
  assert.equal( slot.hidden, false );
  assert.equal( body.hidden, true, "an empty body is hidden so the card takes the pane" );
  assert.ok( content.classList.contains( "in-reading-pane" ) );
  assert.equal( section.style.display, "none", "home section hidden" );
  assert.ok( shell.classList.contains( "pane-open" ) );
  assert.equal( pane.hidden, false );
  assert.equal( ui._paneSplitRatio, 0.5, "split forced to 0.5" );
  assert.equal( ( ui._arPaneStash as Record<string, unknown> ).priorRatio, 0.667, "prior ratio stashed" );
} );

test( "enter over an open abstract: the body keeps it, visible below the card (row 0c23fb54)", () => {
  const ui = newUI();
  ui._contentPaneHistory = [ { type: "abstract", payload: "**hi**", title: "Prior" } ];
  const { content, body, slot } = buildDOM();
  body.innerHTML = "<p>ABSTRACT-KEPT</p>";
  const kept = body.firstChild;

  ( ui._enterActionRequiredPaneMode as () => void ).call( ui );

  assert.ok( content.parentNode === slot );
  assert.equal( body.hidden, false );
  assert.ok( body.firstChild === kept, "the body was not cleared or repainted" );
  assert.equal( ui._renderedEntry, undefined );
  assert.equal( slot.compareDocumentPosition( body ) & 4, 4, "the slot comes before the body" );
} );

test( "enter: no-op in vertical mode", () => {
  const ui = newUI(); ui._layoutMode = "vertical";
  const { content, body } = buildDOM();
  ( ui._enterActionRequiredPaneMode as () => void ).call( ui );
  assert.equal( ui._actionRequiredInPane, false );
  assert.ok( content.parentNode !== body, "content NOT moved in vertical mode" );
} );

test( "enter: idempotent when already in pane mode", () => {
  const ui = newUI();
  buildDOM();
  ( ui._enterActionRequiredPaneMode as () => void ).call( ui );
  const stash1 = ui._arPaneStash;
  ( ui._enterActionRequiredPaneMode as () => void ).call( ui );
  assert.equal( ui._arPaneStash, stash1, "second enter is a no-op (stash object unchanged)" );
} );

test( "exit (nothing below the card): content home, section shown, pane closed, ratio restored", () => {
  const ui = newUI();
  const { section, content, slot } = buildDOM();
  ( ui._enterActionRequiredPaneMode as () => void ).call( ui );   // priorEntry = null
  ( ui._exitActionRequiredPaneMode as () => void ).call( ui );

  assert.equal( ui._actionRequiredInPane, false );
  assert.ok( content.parentNode === section, "content moved back to its home section" );
  assert.ok( !content.classList.contains( "in-reading-pane" ) );
  assert.equal( section.style.display, "", "home section shown again" );
  assert.equal( ui._paneSplitRatio, 0.667, "divider/ratio restored" );
  assert.equal( ui._closeCalled, 1, "pane closed (nothing prior to restore)" );
  assert.equal( slot.hidden, true );
} );

test( "exit: the abstract below the card takes the whole pane, unrepainted, at the restored divider", () => {
  const ui = newUI();
  ui._paneSplitRatio     = 0.72;
  ui._contentPaneHistory = [ { type: "abstract", payload: "**hi**", title: "Prior" } ];
  const { section, content, body, slot } = buildDOM();
  body.innerHTML = "<p>ABSTRACT-KEPT</p>";
  const kept = body.firstChild;

  ( ui._enterActionRequiredPaneMode as () => void ).call( ui );    // stashes 0.72
  assert.equal( ui._paneSplitRatio, 0.5, "forced to 0.5 while up" );

  ( ui._exitActionRequiredPaneMode as () => void ).call( ui );
  assert.ok( content.parentNode === section, "content back home" );
  assert.equal( slot.hidden, true );
  assert.equal( body.hidden, false );
  assert.ok( body.firstChild === kept, "the entry was not repainted" );
  assert.equal( ( document.getElementById( "content-pane-title" ) as HTMLElement ).textContent, "Prior" );
  assert.equal( ui._paneSplitRatio, 0.72, "divider/ratio restored EXACTLY" );
  assert.equal( ui._closeCalled, undefined, "pane NOT closed (prior content restored instead)" );
} );

test( "exit: no-op when not in pane mode", () => {
  const ui = newUI();
  buildDOM();
  ( ui._exitActionRequiredPaneMode as () => void ).call( ui );
  assert.equal( ui._actionRequiredInPane, false );
  assert.equal( ui._closeCalled, undefined );
} );

test( "enter: no-op when the slot is missing from the page", () => {
  const ui = newUI();
  const { content, section } = buildDOM();
  ( document.getElementById( "content-pane-action-slot" ) as HTMLElement ).remove();
  ( ui._enterActionRequiredPaneMode as () => void ).call( ui );
  assert.equal( ui._actionRequiredInPane, false );
  assert.ok( content.parentNode === section );
} );

test( "real _closeContentPane with the card in the pane clears only the content below; the pane stays open", () => {
  const ui = newUI();
  const { content, shell, pane, body, slot } = buildDOM();
  ui._contentPaneHistory = [ { type: "abstract", payload: "**hi**", title: "Prior" } ];
  ( ui._enterActionRequiredPaneMode as () => void ).call( ui );
  body.innerHTML = "<p>ABSTRACT-BELOW</p>";
  body.hidden    = false;

  const Ctor = ( globalThis as Record<string, unknown> ).NotificationsUI as { prototype: Record<string, unknown> };
  ( Ctor.prototype._closeContentPane as () => void ).call( ui );

  assert.equal( pane.hidden, false, "the pane must stay open: the blocking card is in it" );
  assert.ok( shell.classList.contains( "pane-open" ), "the split stays on" );
  assert.ok( content.parentNode === slot, "the card stays in its slot" );
  assert.equal( slot.hidden, false );
  assert.equal( body.innerHTML, "", "the content below the card is cleared" );
  assert.equal( body.hidden, true );
  assert.equal( ( ui._contentPaneHistory as unknown[] ).length, 0 );
  assert.equal( ( document.getElementById( "content-pane-title" ) as HTMLElement ).textContent, "Action Required" );
  assert.equal( ui._actionRequiredInPane, true );
} );

test( "real exit with nothing below the card closes the pane through the real _closeContentPane", () => {
  const ui = newUI();
  const Ctor = ( globalThis as Record<string, unknown> ).NotificationsUI as { prototype: Record<string, unknown> };
  ui._closeContentPane = Ctor.prototype._closeContentPane;   // the real method, not the stub
  const { section, content, shell, pane, slot } = buildDOM();
  ( ui._enterActionRequiredPaneMode as () => void ).call( ui );
  assert.equal( pane.hidden, false );

  ( ui._exitActionRequiredPaneMode as () => void ).call( ui );

  assert.ok( content.parentNode === section, "the card is back home" );
  assert.equal( slot.hidden, true );
  assert.equal( pane.hidden, true, "no empty Action Required pane is left behind" );
  assert.equal( shell.classList.contains( "pane-open" ), false );
  assert.equal( ui._actionRequiredInPane, false );
} );
