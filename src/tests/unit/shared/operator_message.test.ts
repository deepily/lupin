// The one notify request behind the three operator senders (rows dffdb225, 2483b310).
//
// Run: npx tsx --test src/tests/unit/shared/operator_message.test.ts

import { test } from "node:test";
import assert from "node:assert/strict";

import { operatorMessagePath, publishOnWindow } from "../../../lupin_app/static/js/shared/operator-message.js";

test( "the request carries the message, the addressee and direction=human_to_ai", () => {
  const url = new URL( operatorMessagePath( { text : "stuck & why?", targetUser : "a@x", from : "me@x", jobId : "abc12345" } ), "http://x" );
  assert.equal( url.pathname, "/api/notify" );
  assert.deepEqual( Object.fromEntries( url.searchParams ), {
    message : "stuck & why?", type : "user_initiated_message", direction : "human_to_ai", priority : "medium",
    target_user : "a@x", sender_id : "me@x", job_id : "abc12345",
  } );
} );

test( "publishOnWindow puts the builder where the classic script reads it", () => {
  const win: Record<string, unknown> = {};
  publishOnWindow( win );
  assert.deepEqual( win.LUPIN_OPERATOR_MESSAGE, { operatorMessagePath } );
} );
