// How a stored reply to an ask reads on screen, which both clients use (row ca7df53d).
//
// Run via:
//   npx tsx --test src/tests/unit/shared/reply_format.test.ts

import { test } from "node:test";
import assert from "node:assert/strict";

import { formatMultipleChoiceResponse, formatReplyText, publishOnWindow } from "../../../lupin_app/static/js/shared/reply-format.js";

test( "answers read as their values, multi-select by comma, separate answers by bullet", () => {
  assert.equal( formatReplyText( '{"answers": {"Scope": "All of it"}}' ), "All of it" );
  assert.equal( formatReplyText( '{"answers":{"Tiers":["unit","e2e"],"Venue":"dev"}}' ), "unit, e2e • dev" );
  assert.equal( formatMultipleChoiceResponse( { answers : { A : "one" } } ), "one" );
} );

test( "anything else comes back unchanged", () => {
  for ( const text of [ "yes", "5", "null", "", '{"value":"x"}', '{"answers": {}}', '{"answers": broken' ] ) {
    assert.equal( formatReplyText( text ), text );
  }
  assert.equal( formatMultipleChoiceResponse( "null" ), "null" );
  assert.equal( formatMultipleChoiceResponse( "{}" ), "{}" );
} );

test( "the classic page gets the same functions on its window", () => {
  const win: Record<string, unknown> = {};
  publishOnWindow( win );
  assert.deepEqual( win.LUPIN_REPLY_FORMAT, { formatMultipleChoiceResponse, formatReplyText } );
} );
