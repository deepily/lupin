/**
 * Every call that shows a time gives a zone, or gets the server's.
 */
import { test } from "node:test";
import assert from "node:assert/strict";
import { readdirSync, readFileSync } from "node:fs";
import { join } from "node:path";
import ts from "typescript";
import { expectConfiguredZone, formatDateTime, formatDay, formatTimeOfDay, setConfiguredZone } from "../../../lupin_app/static/js/shared/row-stamp.js";

const ROOT = join( process.env.LUPIN_ROOT ?? process.cwd(), "src/lupin_app/static/js" );

// Every function that draws a time and takes the zone as its second argument.
const ZONE_CALLS = new Set( [ "formatDateTime", "formatTimeOfDay", "formatDay", "formatClock", "formatShortStamp", "formatFleetTimestamp", "_formatFleetTimestamp" ] );

/** Return the calls in `source` that give no zone, and how many calls there are. */
function scan( name: string, source: string ): { calls: number; bare: string[] } {
  const file  = ts.createSourceFile( name, source, ts.ScriptTarget.Latest, true );
  const bare  : string[] = [];
  let   calls = 0;
  const visit = ( node: ts.Node ): void => {
    if ( ts.isCallExpression( node ) ) {
      const callee = node.expression;
      const called = ts.isIdentifier( callee ) ? callee.text : ts.isPropertyAccessExpression( callee ) ? callee.name.text : "";
      if ( ZONE_CALLS.has( called ) ) {
        calls += 1;
        const zone = node.arguments[ 1 ]?.getText( file );
        if ( zone === undefined || zone === "undefined" || zone === "null" || zone.startsWith( "void " ) ) {
          bare.push( `${ name }:${ file.getLineAndCharacterOfPosition( node.getStart( file ) ).line + 1 } ${ node.getText( file ) }` );
        }
      }
    }
    ts.forEachChild( node, visit );
  };
  visit( file );
  return { calls, bare };
}

/** List the page scripts, leaving out built bundles, vendor code and type declarations. */
function pageScripts( dir: string ): string[] {
  return readdirSync( dir, { withFileTypes: true } ).flatMap( ( entry ) => {
    if ( entry.isDirectory() ) return [ "dist", "vendor", "node_modules" ].includes( entry.name ) ? [] : pageScripts( join( dir, entry.name ) );
    return /\.(ts|js)$/.test( entry.name ) && !entry.name.endsWith( ".d.ts" ) ? [ join( dir, entry.name ) ] : [];
  } );
}

test( "the scan finds a left-out zone, a literal undefined and a literal null", () => {
  const found = scan( "sample.ts", "formatDateTime( a ); x.formatClock( a, undefined ); this._formatFleetTimestamp( a, null ); formatDay( a, zone );" );
  assert.equal( found.calls, 4 );
  assert.equal( found.bare.length, 3 );
} );

test( "no page script draws a time without giving a zone", () => {
  const results = pageScripts( ROOT ).map( ( path ) => scan( path.slice( ROOT.length + 1 ), readFileSync( path, "utf8" ) ) );
  assert.ok( results.reduce( ( sum, r ) => sum + r.calls, 0 ) > 20, "the scan must have found the calls it guards" );
  assert.deepEqual( results.flatMap( ( r ) => r.bare ), [] );
} );

test( "a caller with no zone shows the server's zone once it is kept, and labelled UTC before", () => {
  const instant = "2026-01-14T10:30:45Z";
  setConfiguredZone( null );
  assert.equal( formatDateTime( instant, undefined ), "2026.01.14 at 10:30:45 UTC" );
  setConfiguredZone( "Asia/Tokyo" );
  try {
    assert.equal( formatDateTime( instant, undefined ), "2026.01.14 at 19:30:45" );
    assert.equal( formatTimeOfDay( new Date( instant ), null ), "19:30" );
    assert.equal( formatDateTime( instant, "America/Los_Angeles" ), "2026.01.14 at 02:30:45" );
  } finally {
    setConfiguredZone( "" );
  }
  assert.equal( formatTimeOfDay( new Date( instant ), undefined ), "10:30 UTC" );
} );

test( "every script that reads the server's zone also keeps it for callers that have none", () => {
  const readers = pageScripts( ROOT ).filter( ( path ) => {
    const source = readFileSync( path, "utf8" );
    // The preview passes the zone it fetched to its own formatter, so it has no caller without one.
    return /\/api\/config\/client/.test( source ) && /\.app_timezone\b/.test( source ) && !path.endsWith( "explainerPreview.ts" );
  } );
  assert.equal( readers.length, 3, readers.join( ", " ) );
  for ( const path of readers ) assert.match( readFileSync( path, "utf8" ), /setConfiguredZone\(/, path );
} );

test( "while the server's zone is still awaited no clock is drawn, and the answer ends the wait either way", () => {
  const instant = "2026-01-14T10:30:45Z";
  expectConfiguredZone();
  assert.equal( formatDateTime( instant, undefined ), "" );
  assert.equal( formatTimeOfDay( new Date( instant ), null ), "" );
  assert.equal( formatDay( instant, undefined ), "" );
  assert.equal( formatDateTime( instant, "Asia/Tokyo" ), "2026.01.14 at 19:30:45", "a caller that knows its zone is not held back" );
  setConfiguredZone( "Asia/Tokyo" );
  assert.equal( formatTimeOfDay( new Date( instant ), undefined ), "19:30" );
  expectConfiguredZone();
  setConfiguredZone( null );
  assert.equal( formatTimeOfDay( new Date( instant ), undefined ), "10:30 UTC", "a failed answer shows labelled UTC" );
} );

test( "boot waits for the zone before it builds a renderer, and ends the wait on every answer", () => {
  const boot = readFileSync( join( ROOT, "multiplexer/boot.ts" ), "utf8" );
  const wait = boot.indexOf( "expectConfiguredZone();" );
  assert.ok( wait > 0 && wait < boot.search( /= create\w+Renderer\(/ ) );
  assert.equal( boot.match( /setConfiguredZone\(null\);/g )?.length, 2 );
} );
