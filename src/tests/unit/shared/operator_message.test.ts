// The one notify request behind the three operator senders (rows dffdb225, 2483b310).
//
// Run: npx tsx --test src/tests/unit/shared/operator_message.test.ts

import { test } from "node:test";
import assert from "node:assert/strict";

import { readFileSync } from "node:fs";

import { operatorMessagePath, operatorMessageReceipt, publishOnWindow } from "../../../lupin_app/static/js/shared/operator-message.js";

test( "the request carries the message, the addressee and direction=human_to_ai", () => {
  const url = new URL( operatorMessagePath( { text : "stuck & why?", targetUser : "a@x", from : "me@x", jobId : "abc12345" } ), "http://x" );
  assert.equal( url.pathname, "/api/notify" );
  assert.deepEqual( Object.fromEntries( url.searchParams ), {
    message : "stuck & why?", type : "user_initiated_message", direction : "human_to_ai", priority : "medium",
    target_user : "a@x", sender_id : "me@x", job_id : "abc12345",
  } );
} );

test( "publishOnWindow puts the builder and the receipt reader where the classic script reads it", () => {
  const win: Record<string, unknown> = {};
  publishOnWindow( win );
  assert.deepEqual( win.LUPIN_OPERATOR_MESSAGE, { operatorMessagePath, operatorMessageReceipt } );
} );

test( "a reply with an id is a receipt, not a failure", () => {
  assert.deepEqual( operatorMessageReceipt( { delivered : true, notification_id : "row-1" } ), { receipt : { notification_id : "row-1" }, failure : null } );
  assert.deepEqual( operatorMessageReceipt( { delivered : false, notification_id : "row-1", message : "x" } ), { receipt : { notification_id : "row-1", delivered : false }, failure : null } );
} );

test( "delivered false with no id and a server message fails with that message", () => {
  assert.deepEqual( operatorMessageReceipt( { delivered : false, message : "User is not connected" } ), { receipt : { delivered : false }, failure : "User is not connected" } );
} );

test( "delivered false with no id and no message fails with nobody received it.", () => {
  assert.equal( operatorMessageReceipt( { delivered : false } ).failure, "nobody received it." );
  assert.equal( operatorMessageReceipt( { delivered : false, message : "" } ).failure, "nobody received it." );
} );

test( "a body that cannot be read, or says nothing, is accepted", () => {
  for ( const body of [ null, undefined, "text", 3, {}, { notification_id : 7, delivered : true } ] ) {
    assert.deepEqual( operatorMessageReceipt( body ), { receipt : {}, failure : null }, String( body ) );
  }
} );

for ( const file of [
  "lupin_app/static/js/notifications.js",
  "lupin_app/static/js/shared/fleet-map.js",
  "lupin_app/static/js/multiplexer/render/SenderCardRecorderRenderer.ts",
  "lupin_app/static/js/multiplexer/shared/types.ts",
] ) test( `${file} reads the reply through the shared rule and keeps no copy`, () => {
  const text = readFileSync( new URL( `../../../${file}`, import.meta.url ), "utf8" );
  assert.match( text, /operatorMessageReceipt/ );
  assert.doesNotMatch( text, /nobody received it\.["']/ );
  assert.doesNotMatch( text, /delivered === false\s*&&/ );
} );
