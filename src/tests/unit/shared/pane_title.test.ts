// The reading pane's title rule, which both clients use (row 22318a0c).
//
// Run via:
//   npx tsx --test src/tests/unit/shared/pane_title.test.ts

import { test } from "node:test";
import assert from "node:assert/strict";

import { CARD_TITLE, paneTitle, publishOnWindow } from "../../../lupin_app/static/js/shared/pane-title.js";

test( "with no card the title is the entry's, or empty", () => {
  assert.equal( paneTitle( false, "Notes" ), "Notes" );
  assert.equal( paneTitle( false, null ), "" );
  assert.equal( paneTitle( false, undefined ), "" );
} );

test( "with a card the title always says an action is required", () => {
  assert.equal( paneTitle( true, "Notes" ), "Action Required · Notes" );
  assert.equal( paneTitle( true, "" ), "Action Required" );
  assert.equal( paneTitle( true, null ), "Action Required" );
} );

test( "the classic page gets the same function on its window", () => {
  const win: Record<string, unknown> = {};
  publishOnWindow( win );
  assert.deepEqual( win.LUPIN_PANE_TITLE, { CARD_TITLE, paneTitle } );
} );
