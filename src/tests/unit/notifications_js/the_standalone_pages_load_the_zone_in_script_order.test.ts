// Each standalone page gets its zone with its scripts run in browser order.
//
// A browser runs a page's classic scripts while it parses, then its modules, then fires DOMContentLoaded.
// app-zone.js is classic and its helper, row-stamp.js, is a module: a page may ask for the zone too early.
//
// Run via:
//   npx tsx --test src/tests/unit/notifications_js/the_standalone_pages_load_the_zone_in_script_order.test.ts

import { test } from "node:test";
import assert from "node:assert/strict";
import { readFileSync, readdirSync } from "node:fs";
import { fileURLToPath } from "node:url";
import { dirname, join, resolve } from "node:path";
import vm from "node:vm";
import { publishOnWindow, setConfiguredZone } from "../../../lupin_app/static/js/shared/row-stamp.js";

const STATIC = resolve( dirname( fileURLToPath( import.meta.url ) ), "../../../lupin_app/static" );
const SCRIPT_TAG = /<script\b([^>]*)>([\s\S]*?)<\/script>/g;

type Script = { src: string; module: boolean; body: string };

/** The page's script tags, in document order. */
function scriptsOf( page: string ): Script[] {
  const html = readFileSync( page, "utf8" ).replace( /<!--[\s\S]*?-->/g, "" );
  return [ ...html.matchAll( SCRIPT_TAG ) ].map( ( [ , attrs, body ] ) => ( {
    src    : /\bsrc="([^"?]*)/.exec( attrs! )?.[ 1 ] ?? "",
    module : /type="module"/.test( attrs! ),
    body   : body!,
  } ) );
}

const PAGES = readdirSync( STATIC, { recursive: true, encoding: "utf8" } )
  .filter( ( name ) => name.endsWith( ".html" ) )
  .map( ( name ) => join( STATIC, name ) )
  .filter( ( page ) => scriptsOf( page ).some( ( s ) => s.src === "/static/js/app-zone.js" ) );

test( "every page that loads app-zone.js also loads row-stamp.js as a module", () => {
  assert.ok( PAGES.length >= 7, `expected the standalone pages, found ${PAGES.length}` );
  for ( const page of PAGES ) {
    assert.ok( scriptsOf( page ).some( ( s ) => s.module && s.src === "/static/js/shared/row-stamp.js" ), page );
  }
} );

for ( const page of PAGES ) {
  test( `a load() during parsing gets the server zone: ${page.slice( STATIC.length + 1 )}`, async () => {
    const listeners: Array<() => void> = [];
    const window: Record<string, unknown> = {};
    const document = { readyState: "loading", addEventListener: ( _name: string, run: () => void ) => listeners.push( run ) };
    const errors: unknown[] = [];
    const sandbox = { window, document, apiCall: async () => ( { app_timezone: "Asia/Tokyo" } ), console: { log: () => {}, error: ( ...said: unknown[] ) => errors.push( said ) } };
    vm.createContext( sandbox );
    const zone = vm.runInContext( readFileSync( join( STATIC, "js/app-zone.js" ), "utf8" ) + "\n;LupinAppZone", sandbox ) as { load: () => Promise<void>; zone: () => string };

    const loading = zone.load();           // as early as a page can ask
    publishOnWindow( window );             // the module runs after the classic scripts
    document.readyState = "interactive";
    listeners.forEach( ( run ) => run() );
    await loading;

    assert.equal( zone.zone(), "Asia/Tokyo" );
    assert.deepEqual( errors, [] );
    setConfiguredZone( null );
  } );
}

test( "the user admin page's own script loads users after the zone, in script order", async () => {
  const inline = scriptsOf( join( STATIC, "html/auth/admin/users.html" ) ).filter( ( s ) => !s.src && s.body.includes( "LupinAppZone" ) );
  assert.equal( inline.length, 1 );
  const listeners: Array<() => void> = [];
  const window: Record<string, unknown> = {};
  const document = { readyState: "loading", addEventListener: ( _name: string, run: () => void ) => listeners.push( run ) };
  let loaded: ( zone: string ) => void = () => {};
  const users = new Promise<string>( ( done ) => { loaded = done; } );
  const sandbox: Record<string, unknown> = { window, document, requireAuth: () => {}, apiCall: async () => ( { app_timezone: "Asia/Tokyo" } ), console: { log: () => {}, error: () => {} } };
  sandbox.loadUsers = () => loaded( vm.runInContext( "LupinAppZone.zone()", sandbox as vm.Context ) as string );
  vm.createContext( sandbox );

  vm.runInContext( readFileSync( join( STATIC, "js/app-zone.js" ), "utf8" ), sandbox as vm.Context );
  vm.runInContext( inline[ 0 ]!.body, sandbox as vm.Context );
  publishOnWindow( window );
  document.readyState = "interactive";
  listeners.forEach( ( run ) => run() );

  assert.equal( await users, "Asia/Tokyo" );
  setConfiguredZone( null );
} );
