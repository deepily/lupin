// Row 45b6c130 — an opened job card prints its metadata with times in the app zone.
//
// Run: npx tsx --test src/tests/unit/multiplexer/render/an_opened_job_card_shows_times_in_the_app_zone.test.ts

import { test, before } from "node:test";
import assert from "node:assert/strict";
import { GlobalRegistrator } from "@happy-dom/global-registrator";

import { renderJobCard, populateJobMetaIfNeeded, safeStringifyMeta } from "../../../../lupin_app/static/js/multiplexer/render/templates/jobCard";
import { createJobsPaneRenderer } from "../../../../lupin_app/static/js/multiplexer/render";
import { createEventBusForTesting } from "../../../../lupin_app/static/js/multiplexer/shared/EventBus";
import { createJobStore } from "../../../../lupin_app/static/js/multiplexer/stores/JobStore";
import type { Job } from "../../../../lupin_app/static/js/multiplexer/shared/types";

before( () => {
  if ( typeof globalThis.document === "undefined" ) GlobalRegistrator.register();
} );

const RAW   = "2026-12-31T16:20:36.026157+00:00";
const SHOWN = "2026.12.31 at 11:20:36";
const ZONE  = "America/New_York";

function job( meta: Record<string, unknown> ): Job {
  return { id_hash: "abcdef0123", job_type: "t", status: "done", created_at: 0, completed_at: 1000, meta } as Job;
}

test( "every ISO time in the printed data reads in the app zone, and the data keeps its own", () => {
  const meta = { started_at: RAW, note: "from 2026-12-31T16:20:36Z to 2026-12-31 16:20:36", list: [ { at: "2026-12-31T11:20:36-05:00" } ], count: 3 };
  const before = structuredClone( meta );
  const card = renderJobCard( job( meta ) );
  populateJobMetaIfNeeded( card, meta, ZONE );
  const text = ( card.querySelector( ".job-meta-json" ) as HTMLElement ).innerText;
  assert.deepEqual( JSON.parse( text ), { started_at: SHOWN, note: `from ${SHOWN} to ${SHOWN}`, list: [ { at: SHOWN } ], count: 3 } );
  assert.deepEqual( meta, before );
} );

test( "with no zone the printed time is UTC and says so, and a plain date is left alone", () => {
  assert.deepEqual( JSON.parse( safeStringifyMeta( { at: RAW, day: "2026-12-31" } ) ), { at: "2026.12.31 at 16:20:36 UTC", day: "2026-12-31" } );
} );

for ( const [ name, options ] of [
  [ "the zone read at click time", { appTimezoneFn: () => ZONE } ],
  [ "the fixed zone option",       { appTimezone: ZONE } ],
] as const ) {
  test( `the jobs pane opens a card with ${name}`, () => {
    const bus      = createEventBusForTesting();
    const store    = createJobStore( { bus } );
    const renderer = createJobsPaneRenderer( { eventBus: bus, stores: { jobs: store }, api: { get: async () => ( { jobs: [] } ) } as never, ...options } );
    const root = document.createElement( "section" );
    root.innerHTML = '<div id="jobs-buckets-container"></div>';
    renderer.mount( root );
    bus.emit( { type: "job_state_transition", source: "test", ts: Date.now(), payload: { job_id: "j1", id_hash: "j1", from_state: null, to_state: "running", metadata: { agent_type: "t", started_at: RAW } } } as never );
    ( root.querySelector( ".job-card-header" ) as HTMLElement ).click();
    assert.match( ( root.querySelector( ".job-meta-json" ) as HTMLElement ).innerText, new RegExp( SHOWN ) );
    renderer.unmount();
  } );
}
