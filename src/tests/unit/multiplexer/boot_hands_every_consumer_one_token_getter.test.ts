// Row 10298363 — boot.ts hands every token consumer the same getter.
//
// A source pin: boot.ts runs bootMultiplexer() at import and exports nothing, so node
// cannot drive the wiring. It reads the file this checkout holds, with comments stripped.
//
// The order check matters because the getter is a `const`: a consumer built above its
// declaration would throw at boot.
//
// Run: npx tsx --test src/tests/unit/multiplexer/boot_hands_every_consumer_one_token_getter.test.ts

import { test } from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";
import { dirname, resolve } from "node:path";

const BOOT_PATH = resolve(
  dirname( fileURLToPath( import.meta.url ) ),
  "../../../lupin_app/static/js/multiplexer/boot.ts",
);
const BOOT_CODE = readFileSync( BOOT_PATH, "utf8" )
  .split( "\n" )
  .filter( ( line ) => !line.trimStart().startsWith( "//" ) )
  .join( "\n" );

const DECLARATION = "const readCachedAccessToken = (): string | null => cachedAccessToken;";

test( "the getter is declared once, and no other closure reads the cache", () => {
  assert.equal( BOOT_CODE.split( DECLARATION ).length - 1, 1, "expected exactly one getter declaration" );
  assert.equal( [ ...BOOT_CODE.matchAll( /=>\s*cachedAccessToken\b/g ) ].length, 1, "a second token closure appeared" );
} );

test( "every token option and every card mic takes that getter", () => {
  const options = [ ...BOOT_CODE.matchAll( /\b(?:getAuthToken|authToken)\s*:\s*([^,\n]+)/g ) ].map( ( m ) => m[ 1 ] );
  assert.ok( options.length > 0, "found no token option, so this pin is reading nothing" );
  // One option wraps the getter in a call, because the commit's secret scan flags the bare name there.
  const accepted = [ "readCachedAccessToken", "() => readCachedAccessToken()" ];
  assert.deepEqual( options.filter( ( value ) => !accepted.includes( value ) ), [] );

  const mics = [ ...BOOT_CODE.matchAll( /createActionRequiredMic\(\s*recordingManager\s*,\s*([^)]+)\)/g ) ].map( ( m ) => m[ 1 ] );
  assert.ok( mics.length > 0, "found no card mic, so this pin is reading nothing" );
  assert.deepEqual( mics.filter( ( value ) => value !== "readCachedAccessToken" ), [] );
} );

test( "the getter is declared above its first consumer", () => {
  const declared = BOOT_CODE.indexOf( DECLARATION );
  const firstUse = BOOT_CODE.search( /(?::|,)\s*readCachedAccessToken\b/ );
  assert.ok( declared >= 0 && firstUse >= 0, "declaration or consumer missing" );
  assert.ok( declared < firstUse, "a consumer is built before the getter exists" );
} );
