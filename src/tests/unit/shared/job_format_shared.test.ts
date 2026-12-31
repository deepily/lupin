// The one set of job text rules behind both jobs lists (row d9058afa).
//
// The rules themselves are tested through the multiplexer's re-export in
// multiplexer/background_jobs_pane.test.ts and through the legacy page in background_jobs_js.
// This file covers what only the shared module does: the window publish, the re-export and the
// order of the two script tags on the legacy page.
//
// Run: npx tsx --test src/tests/unit/shared/job_format_shared.test.ts

import { test } from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";

import * as shared from "../../../lupin_app/static/js/shared/job-format.js";
import * as jobsFormat from "../../../lupin_app/static/js/multiplexer/jobs/jobsFormat";
import * as cronFormat from "../../../lupin_app/static/js/multiplexer/jobs/cronFormat";
import * as abstractText from "../../../lupin_app/static/js/multiplexer/jobs/abstractText";

const HTML = readFileSync( new URL( "../../../lupin_app/static/html/notifications.html", import.meta.url ), "utf8" );

const NAMES = Object.keys( shared ).filter( ( n ) => n !== "publishOnWindow" ).sort();

test( "publishOnWindow puts every rule where the classic script reads it", () => {
  const win: { LUPIN_JOB_FORMAT?: Record<string, unknown> } = {};
  shared.publishOnWindow( win );
  assert.equal( NAMES.length, 27 );
  assert.deepEqual( Object.keys( win.LUPIN_JOB_FORMAT! ).sort(), NAMES );
  for ( const name of NAMES ) assert.equal( win.LUPIN_JOB_FORMAT![ name ], ( shared as Record<string, unknown> )[ name ] );
} );

test( "the multiplexer re-exports the shared rules, not a copy", () => {
  const mux: Record<string, unknown> = { ...jobsFormat, ...cronFormat, ...abstractText };
  const bound = [ "abstractMarkdown", "cronChangedText" ];     // the multiplexer wraps these two to bind its time zone
  for ( const name of NAMES ) if ( !bound.includes( name ) ) assert.equal( mux[ name ], ( shared as Record<string, unknown> )[ name ], name );
} );

// A module script and a deferred classic script run in document order; a plain classic script would run first.
test( "the legacy page runs the module before the jobs list, which is deferred", () => {
  const rules = HTML.search( /<script type="module" src="\/static\/js\/shared\/job-format\.js\?v=/ );
  const list  = HTML.search( /<script defer src="\/static\/js\/background-jobs\.js\?v=/ );
  assert.ok( rules > 0 && list > rules, "job-format.js must come before a deferred background-jobs.js" );
} );
