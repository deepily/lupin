// Day headings read with dots, and pages load the shared formatter.
//
// Row 5cce96c2: "2026.09.09" is shown while the key and the address keep "2026-09-09".
import { test, before } from "node:test";
import assert from "node:assert/strict";
import { execFileSync } from "node:child_process";
import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";
import { dirname, resolve } from "node:path";
import vm from "node:vm";

import { GlobalRegistrator } from "@happy-dom/global-registrator";

const HERE             = dirname( fileURLToPath( import.meta.url ) );
const ROOT             = resolve( HERE, "../../../.." );
const NOTIFICATIONS_JS = resolve( HERE, "../../../lupin_app/static/js/notifications.js" );

before( () => {
  if ( typeof globalThis.document === "undefined" ) GlobalRegistrator.register();
  const source  = readFileSync( NOTIFICATIONS_JS, "utf8" );
  const initIdx = source.indexOf( "// Initialize when DOM is ready" );
  assert.ok( initIdx > 0, "bottom-of-file init marker must be found" );
  vm.runInThisContext( source.slice( 0, initIdx ) + "\n;globalThis.NotificationsUI = NotificationsUI;", { filename: NOTIFICATIONS_JS } );
} );

function makeUI(): any {   // eslint-disable-line @typescript-eslint/no-explicit-any
  const ui = Object.create( ( globalThis as any ).NotificationsUI.prototype );   // eslint-disable-line @typescript-eslint/no-explicit-any
  Object.assign( ui, { log: () => {}, error: () => {} } );
  return ui;
}

test( "a day heading reads with dots and keeps the dashed key", () => {
  document.body.innerHTML = '<div id="sender-dates-s"></div>';
  makeUI().createDateAccordion( "s", "2026-09-09" );
  assert.equal( document.querySelector( ".date-text" )!.textContent, "2026.09.09" );
  assert.ok( document.getElementById( "date-accordion-s-2026-09-09" ) );
} );

test( "the question before hiding a day names it with dots", async () => {
  const asked: string[] = [];
  const saved = globalThis.confirm;
  globalThis.confirm = ( text?: string ): boolean => { asked.push( String( text ) ); return false; };
  try {
    await makeUI().softDeleteByDate( "s", "2026-09-09" );
  } finally {
    globalThis.confirm = saved;
  }
  assert.deepEqual( asked, [ "Hide all notifications from 2026.09.09?" ] );
} );

test( "every page that loads app-zone.js loads the shared formatter too", () => {
  const pages = execFileSync( "git", [ "ls-files", "--", "src/lupin_app/static/*.html" ], { cwd: ROOT, encoding: "utf8" } )
    .split( "\n" ).filter( Boolean )
    .filter( ( page ) => readFileSync( resolve( ROOT, page ), "utf8" ).includes( '<script src="/static/js/app-zone.js"></script>' ) );
  assert.ok( pages.length >= 7, `only ${ pages.length } pages load app-zone.js` );
  for ( const page of pages ) {
    assert.match( readFileSync( resolve( ROOT, page ), "utf8" ), /<script type="module" src="\/static\/js\/shared\/row-stamp\.js"><\/script>/, page );
  }
} );
