// Row 9c47e766 — the console page takes a new id when another user holds its own.
//
// The queue transport asks `replaceSessionId` for the next id after a 4005 close. Without it the
// page retries the refused id until it gives up, and a seat's console stays blank.
//
// What this test is: a source pin. console/boot.ts runs at import and exports nothing, so node
// cannot drive it, and the coverage gate leaves it out. This reads the file and pins the option to a
// literal. What the generator returns is tested behaviourally in console_page.test.ts.
//
// Each anchor must match exactly once. Zero means boot was restructured and this pin needs
// re-deriving; two means a second call site nobody pinned.
//
// Run: npx tsx --test src/tests/unit/multiplexer/the_console_page_replaces_a_refused_session_id.test.ts

import { test } from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";
import { dirname, resolve } from "node:path";

// Resolved from this file, never from LUPIN_ROOT, so a worktree reads its own boot.ts.
const BOOT_CODE = readFileSync(
  resolve( dirname( fileURLToPath( import.meta.url ) ), "../../../lupin_app/static/js/multiplexer/console/boot.ts" ), "utf8",
).split( "\n" ).filter( ( line ) => !line.trimStart().startsWith( "//" ) ).join( "\n" );

function onlyMatch( pattern: RegExp ): RegExpMatchArray {
  const matches = [ ...BOOT_CODE.matchAll( new RegExp( pattern.source, "gs" ) ) ];
  assert.equal( matches.length, 1, `expected exactly one match for ${ pattern }, found ${ matches.length }` );
  return matches[ 0 ] as RegExpMatchArray;
}

// Both places name one function, so this pins the function and then each place that must use it.
const DRAWS_FROM_MATH_RANDOM = /const newConsoleSessionId = \(\) => generateConsoleSessionId\( Math\.random \);/;

test( "the queue transport is given a replacement id", () => {
  onlyMatch( DRAWS_FROM_MATH_RANDOM );
  const call = onlyMatch( /createQueueTransport\( \{(.*?)\} \)/ );
  assert.match( call[ 1 ] ?? "", /replaceSessionId : newConsoleSessionId,/ );
} );

test( "the replacement is drawn the way the page's first id is", () => {
  onlyMatch( DRAWS_FROM_MATH_RANDOM );
  onlyMatch( /newSessionId : newConsoleSessionId,/ );
  onlyMatch( /replaceSessionId : newConsoleSessionId,/ );
} );
