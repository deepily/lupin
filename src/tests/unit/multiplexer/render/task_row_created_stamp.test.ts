// A task row's top line shows when it was created, and its class is disclosed.
import { test, before } from "node:test";
import assert from "node:assert/strict";
import { GlobalRegistrator } from "@happy-dom/global-registrator";
import { formatShortStamp } from "../../../../lupin_app/static/js/multiplexer/render/time";

before( () => { if ( !GlobalRegistrator.isRegistered ) GlobalRegistrator.register(); } );

const NY      = "America/New_York";
const NOW     = Date.parse( "2026-12-08T18:00:00+00:00" );
const CREATED = "2026-12-08T15:48:43.347185+00:00";

test( "a row created this year reads as month, day and 24-hour time", () => {
  assert.equal( formatShortStamp( CREATED, NY, NOW ), "Dec 8 10:48" );
} );

test( "midnight reads 00:05, never 24:05", () => {
  assert.equal( formatShortStamp( "2026-03-02T05:05:00+00:00", NY, NOW ), "Mar 2 00:05" );
} );

test( "another year is named, judged in the display zone", () => {
  assert.equal( formatShortStamp( "2025-07-04T16:30:00+00:00", NY, NOW ), "Jul 4 2025 12:30" );
  // 03:00 UTC on 1 January is still 31 December in New York.
  assert.equal( formatShortStamp( "2026-01-01T03:00:00+00:00", NY, NOW ), "Dec 31 2025 22:00" );
} );

test( "without a server zone the time is UTC and says so", () => {
  assert.equal( formatShortStamp( CREATED, undefined, NOW ), "Dec 8 15:48 UTC" );
} );

test( "a missing or unreadable timestamp is a dash", () => {
  for ( const iso of [ undefined, null, "", "not a date" ] ) assert.equal( formatShortStamp( iso, NY, NOW ), "—" );
} );

test( "the three tables put the stamp on the top line in the zone they are given", async () => {
  const list    = await import( "../../../../lupin_app/static/js/multiplexer/render/templates/taskListTable" );
  const holding = await import( "../../../../lupin_app/static/js/multiplexer/render/templates/holdingAreaTable" );
  const epic    = await import( "../../../../lupin_app/static/js/multiplexer/render/templates/epicBoardTable" );
  const model   = await import( "../../../../lupin_app/static/js/multiplexer/render/taskListModel" );
  const held    = await import( "../../../../lupin_app/static/js/multiplexer/render/holdingAreaModel" );
  const boards  = await import( "../../../../lupin_app/static/js/multiplexer/render/epicBoardModel" );
  const task    = { id: "t1", title: "T", item_class: "bug", status: "queued", priority: "P1", created_ts: CREATED, created_by: "mr radio 1b054b95" };
  const year    = new Date().getUTCFullYear() === 2026 ? "" : " 2026";
  const painted = [
    list.renderTaskListTable( model.groupTasksByOwner( [ task ] ), undefined, new Set(), [], NY ),
    holding.renderHoldingAreaGroups( held.groupHeldRowsByFiler( [ task ] ), undefined, [], new Set(), new Set(), NY ),
    epic.renderEpicBoardTable( boards.groupTasksByEpic( [ task ] ), undefined, {}, undefined, [], NY ),
  ];
  for ( const node of painted ) {
    assert.equal( node.querySelector( "td.task-col-created" )!.textContent, `Dec 8${ year } 10:48` );
    assert.equal( node.querySelectorAll( "tr.task-row td.task-col-class" ).length, 0 );
    assert.equal( node.querySelector( ".task-controls-row .task-col-class .task-class-badge" )!.textContent, "bug" );
  }
} );

// The renderers: the zone comes from `appTimezoneFn`, and `repaint` applies a zone that arrives after the rows.
for ( const [ label, modulePath, factory ] of [
  [ "task list",    "TaskListRenderer",    "createTaskListRenderer" ],
  [ "holding area", "HoldingAreaRenderer", "createHoldingAreaRenderer" ],
] as const ) {
  test( `${ label }: repaint puts held rows into the zone that arrived late, and does nothing before data or mount`, async () => {
    const { createEventBusForTesting } = await import( "../../../../lupin_app/static/js/multiplexer/shared/EventBus" );
    const mod      = await import( `../../../../lupin_app/static/js/multiplexer/render/${ modulePath }` );
    const task     = { id: "t1", title: "T", status: "queued", priority: "P1", created_ts: CREATED, created_by: "mr radio" };
    let composite : unknown = null;
    let zone      : string | undefined;
    const store    = { composite: () => composite, refresh: async () => {}, start: () => {}, stop: () => {} };
    const renderer = mod[ factory ]( {
      eventBus : createEventBusForTesting(), store, stores: { taskList: store }, appTimezoneFn: () => zone,
    } );
    const root = document.createElement( "div" );

    renderer.repaint();                      // not mounted: nothing to paint
    assert.equal( root.childElementCount, 0 );
    renderer.mount( root );
    const before = root.innerHTML;
    renderer.repaint();                      // no answer yet: the pane must not change
    assert.equal( root.innerHTML, before );

    composite = { status: "ok", tasks: [ task ] };
    renderer.forceRenderForTesting();
    const stamp = (): string => root.querySelector( "td.task-col-created" )!.textContent!;
    assert.match( stamp(), /15:48 UTC$/ );
    zone = NY;
    renderer.repaint();
    assert.match( stamp(), /10:48$/ );
    renderer.unmount();
  } );
}

test( "boot hands all three row panes the app zone and repaints them when the client config lands", async () => {
  const { readFileSync } = await import( "node:fs" );
  const boot = readFileSync( new URL( "../../../../lupin_app/static/js/multiplexer/boot.ts", import.meta.url ), "utf8" );
  for ( const factory of [ "createTaskListRenderer", "createHoldingAreaRenderer", "createEpicBoardRenderer" ] ) {
    assert.match( boot, new RegExp( `${ factory }\\(\\{\\s*eventBus,\\s*appTimezoneFn,` ), factory );
  }
  const repaint = /clientConfigApplied\.then\( \(\) => \{([^}]*)\}/.exec( boot )![ 1 ]!;
  for ( const name of [ "taskList", "holdingArea", "epicBoard" ] ) assert.ok( repaint.includes( `${ name }Renderer.repaint();` ), name );
} );

test( "the old notifications page formats the same stamp and uses its app zone on the row", async () => {
  const { readFileSync } = await import( "node:fs" );
  const vm     = ( await import( "node:vm" ) ).default;
  const path   = new URL( "../../../../lupin_app/static/js/notifications.js", import.meta.url );
  const source = readFileSync( path, "utf8" );
  vm.runInThisContext(
    source.slice( 0, source.indexOf( "// Initialize when DOM is ready" ) ) + "\n;globalThis.NotificationsUI = NotificationsUI;",
    { filename: path.pathname },
  );
  const ui = Object.create( ( globalThis as any ).NotificationsUI.prototype );
  ui.log = () => {};
  ui.appTimezone = null;
  assert.equal( ui._formatTaskCreated( CREATED, NOW ), "Dec 8 15:48 UTC" );
  ui.appTimezone = NY;
  assert.equal( ui._formatTaskCreated( CREATED, NOW ), "Dec 8 10:48" );
  assert.equal( ui._formatTaskCreated( "2025-07-04T16:30:00+00:00", NOW ), "Jul 4 2025 12:30" );
  for ( const iso of [ undefined, "", "nope" ] ) assert.equal( ui._formatTaskCreated( iso, NOW ), "—" );
  assert.match( ui._formatTaskCreated( CREATED ), /^Dec 8( 2026)? 10:48$/ );

  const host = document.createElement( "table" );
  host.innerHTML = ui._renderTaskRow( { id: "t1", title: "T", item_class: "bug", status: "queued", created_ts: CREATED }, undefined );
  assert.match( host.querySelector( "td.task-col-created" )!.textContent!, /10:48$/ );
  assert.equal( host.querySelector( ".task-controls-row .task-col-class .task-class-badge" )!.textContent, "bug" );
} );
