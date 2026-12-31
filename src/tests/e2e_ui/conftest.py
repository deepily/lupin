"""
Pytest configuration and fixtures for Playwright E2E UI tests.

Provides browser fixtures, authentication helpers, and page navigation
utilities for end-to-end browser testing against the live FastAPI server.

IMPORTANT: Tests require live server running with Testing config block.
Use the automated runner:
    ./src/scripts/run-e2e-ui-tests.sh -v

Or manually:
    Terminal 1: ./src/scripts/run-fastapi-lupin.sh
    Terminal 2: ./src/tests/run-integration-tests.sh  (to hot-swap to Testing)
    Terminal 3: pytest src/tests/e2e_ui/ -v
"""

import os

# CRITICAL: Set config environment variable BEFORE any other imports
# This ensures config_mgr singleton initializes with Testing block
os.environ[ "LUPIN_CONFIG_MGR_CLI_ARGS" ] = "config_path=/src/conf/lupin-app.ini splainer_path=/src/conf/lupin-app-splainer.ini config_block_id=Lupin:+Testing"

import pytest
import requests

# Test server configuration — defaults to the dedicated test container (port 8000).
# Override via LUPIN_TEST_BASE_URL env var for custom setups or Docker-internal routing.
BASE_URL = os.environ.get( "LUPIN_TEST_BASE_URL", "http://localhost:8000" )

# Height-tolerant snapshot comparison core (bug 660d02b4). Imported via a
# path-guard so the pure helper resolves regardless of pytest import mode.
import sys as _sys_vt
_THIS_DIR = os.path.dirname( os.path.abspath( __file__ ) )
if _THIS_DIR not in _sys_vt.path:
    _sys_vt.path.insert( 0, _THIS_DIR )
from visual_height_tolerance import (
    PIXEL_THRESHOLD,
    forgiven_line,
    compare_pngs_height_tolerant,
    compare_pngs_structure_only,
    compare_pngs_content_shift_tolerant,
    compare_pngs_aa_scatter_tolerant,
)
# Visual-baseline render-env constants (row f0e00f01) — shared with the pin guard
# `test_visual_timezone_pin.py`, resolved via the same `_THIS_DIR` path guard.
from visual_baseline_env import VISUAL_BASELINE_TIMEZONE
# Cached browser login for logged_in_page / admin_page (row 63b1a75a).
from cached_login import LoginCache, apply_state_to_page, capture_user_row, restore_user_row
# Action timing for demo video recordings; inert unless the test-suite job turns it on.
from lupin_mcp.demo_video.timeline import record_demo_timeline


# ---------------------------------------------------------------------------
# Demo video action timeline (row 4aa1c6a2)
# ---------------------------------------------------------------------------

@pytest.fixture( autouse=True )
def demo_action_timeline( request ):
    """
    Time this test's browser actions when the test-suite job is recording a demo video.

    Ensures:
        - does nothing on an ordinary run (see lupin_mcp.demo_video.timeline)
    """
    yield from record_demo_timeline( request )


# ---------------------------------------------------------------------------
# Deterministic Font Rendering for Visual Regression
# ---------------------------------------------------------------------------

@pytest.fixture( scope="session" )
def browser_type_launch_args( browser_type_launch_args ):
    """
    Override Chromium launch args to stabilize font rendering across runs.

    Headless Chromium's default font rendering uses LCD subpixel anti-aliasing
    and platform-dependent font hinting, producing slightly different pixel
    values depending on session context, cache state, and fontconfig config.
    These flags disable the non-deterministic rendering paths so visual
    regression baselines remain stable across cold/warm, isolated/full-suite,
    and host/container execution modes.

    Requires:
        - browser_type_launch_args is the default pytest-playwright fixture

    Ensures:
        - Font hinting disabled (no rasterization variation between sessions)
        - LCD subpixel rendering disabled (eliminates text ghosting in diffs)
        - Color profile locked to sRGB (standardizes color pipeline)
        - Device scale factor locked to 1 (prevents DPI-dependent rendering)

    See src/rnd/v0.1.6/2026.04.10-visual-regression-cold-warm-drift.md
    """
    return {
        **browser_type_launch_args,
        "args": [
            *browser_type_launch_args.get( "args", [] ),
            "--font-render-hinting=none",
            "--disable-lcd-text",
            "--force-color-profile=srgb",
            "--force-device-scale-factor=1",
        ],
    }


# ---------------------------------------------------------------------------
# Deterministic Viewport + Timezone for Visual Regression  (bug 99326963, row f0e00f01)
# ---------------------------------------------------------------------------


@pytest.fixture( scope="session" )
def browser_context_args( browser_context_args ):
    """
    Pin the Playwright viewport to a FIXED size for every e2e_ui context.

    Root cause of bug 99326963 (mux visual-e2e render non-determinism):
    pytest-playwright leaves `viewport` UNSET on `browser.new_context()`, so
    Playwright falls back to Chromium's built-in default. That fallback is an
    ENVIRONMENT-dependent value — it can differ between pytest-playwright
    versions, host vs container, and headless vs headed — so a visual baseline
    captured in one environment can render at a DIFFERENT width than a COMPARE
    run in another. Element screenshots inherit the context width, so the whole
    image dimension flips (observed: 1280-wide baselines vs 960-wide recaptures)
    and pixelmatch fails on a size mismatch that NO rebaseline can reconcile.

    Pinning the viewport here makes EVERY capture and EVERY compare use
    byte-identical context dimensions, so `--update-snapshots` and a plain
    COMPARE run can never diverge on size. The width (1280) matches the
    multiplexer's intended layout target (the horizontal-mode toggle hint reads
    "Best at viewports >= 1200px wide"); height (720) is the standard 16:9 pair.
    Element screenshots taller than 720 still capture in full (Playwright scrolls
    the element), so the height pin does not clip tall panes — only the WIDTH is
    load-bearing for the size-mismatch class this fixes.

    ALSO pins the context TIMEZONE (row f0e00f01, 2026-09-15). Lupin's timestamp
    formatters fall back to the BROWSER's local zone, so an unpinned context renders
    every `HH:MM` and every date-accordion key in whatever zone the machine running
    Chromium happens to sit in. Measured on the host that day: an unpinned context
    resolved to `America/New_York` and rendered a fixed epoch as `20:00`, while the
    same epoch in a `UTC` context rendered `00:00` — a four-hour, four-character
    delta on every timestamp-bearing baseline. The two venues disagree by exactly
    that much: the host dev box runs EDT, while `docker/lupin/Dockerfile` sets
    `ENV TZ=UTC` so both `lupin-rest-test` and `lupin-rest-dev` run UTC.

    UTC is the pinned value because the baselines are CONTAINER-CANONICAL: the :8000
    merge gate runs `run-e2e-ui-tests.sh` as a `TestSuiteJob` subprocess INSIDE
    `lupin-rest-test`, so the git-tracked snapshots were captured at TZ=UTC. Pinning
    to UTC therefore leaves the gate byte-identical and brings HOST-side runs into
    line with it, rather than the other way round. (Same Option-2 container-canonical
    resolution the font/FreeType fingerprint guard records — see
    `test_render_env_fingerprint.py`.)

    The pin lives HERE, in the capture harness, rather than in the `app timezone` INI
    key, because that key CANNOT reach the render path — see the two wiring defects
    named in `test_visual_timezone_pin.py`. A fix by INI agreement would also be a fix
    by two files agreeing, which drifts; a context arg cannot be defeated by a config
    section somebody forgets to update.

    Requires:
        - browser_context_args is the default pytest-playwright fixture

    Ensures:
        - Every browser context is created with viewport 1280x720
        - Every browser context resolves its timezone to UTC, whatever the host zone
        - Capture and compare runs share identical context dimensions AND wall-clock zone

    See bug 99326963 + src/rnd/v0.1.6/2026.04.10-visual-regression-cold-warm-drift.md
    (sibling determinism fixture `browser_type_launch_args` above); timezone pin per
    row f0e00f01, guarded by `test_visual_timezone_pin.py`.
    """
    return {
        **browser_context_args,
        "viewport"    : { "width": 1280, "height": 720 },
        "timezone_id" : VISUAL_BASELINE_TIMEZONE,
    }


# ---------------------------------------------------------------------------
# Snap a captured element to an integer y  (rows 807a03bf, f0e00f01)
# ---------------------------------------------------------------------------
#
# An element's top lands on whatever fraction the content above it adds up to,
# and that sub-pixel offset changes how its text is anti-aliased. Content above
# moves between runs, so the same element captures differently with identical
# content: 1 px text-band flaps no comparator tolerance can hold.
#
# THE NUDGE IS A SPACER, NOT A MARGIN AND NOT A TRANSFORM. Measured in headless
# Chromium on the fleet-status container (Chloé 🗼, 2026-09-18), starting it at
# two fractions, .09375 and .5:
#   - a margin-top nudge did not move it at all: its previous sibling
#     (#fleet-size-cap-controls, margin-bottom 12px) absorbed the 0.5 px margin
#     by margin collapsing. That is what the jobs pane's margin nudge hit on :8000.
#   - translateY landed it on an integer, but the two captures still differed:
#     a transform moves the painted box, not the layout position the text is
#     rasterised at.
#   - a spacer div of height = nudge, inserted before the element, landed both on
#     an integer and the two captures were byte-identical.
#
# OPT-IN, NOT DEFAULT. A spacer moves an element only if it is in normal block
# flow. Measured on synthetic pages, each starting at y = 10.5: a block child
# landed on 11; a top-layer popover (position: fixed, like the persona popovers)
# stayed at 10.5; a child of a flex row stayed at 10.5 and moved 8 px sideways,
# by the row's gap. The landing assert would fail those tests, which are fine
# today, so a test asks for the snap with `snap_y=True`.
_SNAP_TO_INTEGER_Y_JS = """
( box, fraction ) => {
    const before = box.getBoundingClientRect().top;
    const nudge  = ( ( fraction - before ) % 1 + 1 ) % 1;
    if ( nudge > 0 ) {
        const spacer = document.createElement( "div" );
        spacer.setAttribute( "data-snapshot-snap-spacer", "" );
        spacer.style.cssText = `display:block;height:${ nudge }px;margin:0;padding:0;border:0`;
        box.parentElement.insertBefore( spacer, box );
    }
    return {
        before         : before,
        nudge          : nudge,
        after          : box.getBoundingClientRect().top,
        position       : getComputedStyle( box ).position,
        parent_display : getComputedStyle( box.parentElement ).display,
    };
}
"""


def snap_to_integer_y( locator, fraction=0.0 ):
    """
    Move an in-flow element down to the next integer y with a spacer, and prove it landed.

    With `fraction`, it lands that far past an integer instead, where a baseline was approved.

    Requires:
        - locator is a Playwright Locator matching exactly one element
        - the element is in normal block flow (see the OPT-IN note above)
        - fraction is in [0, 1) and is a multiple of 1/64, the browser's layout step

    Ensures:
        - when its top is not already `fraction` past an integer, a spacer of the missing
          height sits directly before it
        - two animation frames have run, so the capture sees the moved layout
        - returns the measurement dict (before, nudge, after, position, parent_display)

    Raises:
        - TypeError if given something other than a Locator
        - AssertionError, naming the measurement, if the element did not land there
    """
    from playwright.sync_api import Locator as _Locator

    if not isinstance( locator, _Locator ):
        raise TypeError( f"snap_y needs a Locator to move, got {type( locator ).__name__}" )
    snapped = locator.evaluate( _SNAP_TO_INTEGER_Y_JS, fraction )
    locator.page.evaluate( "() => new Promise( resolve => requestAnimationFrame( () => requestAnimationFrame( resolve ) ) )" )
    print( f"[snap_y] {snapped}" )
    assert float( snapped[ "after" ] ) % 1 == fraction, f"the element did not land {fraction} past an integer y: {snapped}"
    return snapped


@pytest.fixture
def assert_snapshot( assert_snapshot ):
    """
    The plugin's assert_snapshot, plus an opt-in `snap_y` keyword.

    Requires:
        - the pytest-playwright-visual-snapshot plugin provides assert_snapshot

    Ensures:
        - snap_y=False (the default) is a pure pass-through to the plugin fixture
        - snap_y=True runs snap_to_integer_y on the locator before the capture
    """
    def _assert( img_or_page, *args, snap_y=False, **kwargs ):
        if snap_y: snap_to_integer_y( img_or_page )
        return assert_snapshot( img_or_page, *args, **kwargs )

    return _assert


# ---------------------------------------------------------------------------
# Height-tolerant snapshot assertion  (bug 660d02b4)
# ---------------------------------------------------------------------------

@pytest.fixture
def assert_snapshot_height_tolerant( pytestconfig, request, record_property ):
    """
    A snapshot assertion that tolerates a bounded HEIGHT-only delta.

    Straggler bug 660d02b4: `test_task_editing_controls_visual` renders the
    task-list card at 960x169 on `--update-snapshots` but 960x170 on a plain
    COMPARE — a benign sub-pixel row-height rounding that flips run-to-run in the
    SAME container. The stock `assert_snapshot` is zero-tolerance on dimensions
    (it raises `ValueError` the instant the sizes differ), so no rebaseline can
    reconcile the flap. This fixture forgives ONLY a benign bottom-edge ±N px
    (default 1) via `compare_pngs_height_tolerant`, while staying strict on
    width, on pixels within the overlapping region, and on the size of the delta
    — it can never green a genuine regression (a content SHIFT still fails).

    Requires:
        - the pytest-playwright-visual-snapshot ini keys are set
          (`playwright_visual_snapshots_path`, `..._failures_path`; the pixel threshold
          is PIXEL_THRESHOLD, not the ini key — row 4f5301ad) — the same config the stock fixture reads
        - the passed object is a Playwright Locator/Page (screenshotted here) or
          raw PNG bytes

    Ensures:
        - `--update-snapshots` writes the capture as the baseline (then fails the
          test with a "review" note, mirroring the stock fixture)
        - a missing baseline is created (then flagged for review)
        - otherwise the capture is compared height-tolerantly; a mismatch calls
          `pytest.fail` and saves actual/expected artifacts under the failures dir
    """
    from pathlib import Path as _Path
    from playwright.sync_api import Locator as _Locator, Page as _Page
    from pytest_playwright_visual_snapshot.plugin import SnapshotPaths

    root_dir       = _Path( pytestconfig.rootdir )
    snapshots_path = root_dir / pytestconfig.getini( "playwright_visual_snapshots_path" )
    failures_path  = _Path( SnapshotPaths.failures_path )   # the run-scoped dir (row d51ffc36)
    update         = bool( request.config.getoption( "--update-snapshots" ) )

    test_file_stem = _Path( request.node.fspath ).stem
    test_name      = request.node.name.split( "[", 1 )[ 0 ]

    def _assert( locator_or_bytes, *, name, max_height_delta=1, snap_y=False, y_fraction=0.0 ):
        if snap_y: snap_to_integer_y( locator_or_bytes, y_fraction )
        if isinstance( locator_or_bytes, ( _Locator, _Page ) ):
            img = locator_or_bytes.screenshot( animations="disabled", type="png" )
        else:
            img = locator_or_bytes

        snapshot_dir  = snapshots_path / test_file_stem / test_name
        snapshot_dir.mkdir( parents=True, exist_ok=True )
        baseline_file = snapshot_dir / name

        if update or not baseline_file.exists():
            baseline_file.write_bytes( img )
            verb = "updated" if update else "created (new)"
            pytest.fail( f"[height-tolerant-snapshot] Snapshot {verb}; please review. {baseline_file}" )

        result = compare_pngs_height_tolerant(
            img, baseline_file.read_bytes(),
            max_height_delta=max_height_delta,
        )
        if result.matched:
            line = forgiven_line( name, result, PIXEL_THRESHOLD )
            if line is not None:
                print( line )
                record_property( "tolerance_forgiven", line )
            return

        # Save artifacts for triage (parity with the stock fixture's layout).
        fail_dir = failures_path / test_file_stem / test_name
        fail_dir.mkdir( parents=True, exist_ok=True )
        ( fail_dir / f"actual_{name}" ).write_bytes( img )
        ( fail_dir / f"expected_{name}" ).write_bytes( baseline_file.read_bytes() )
        where = ""
        if isinstance( locator_or_bytes, _Locator ):
            top   = locator_or_bytes.evaluate( "( box ) => box.getBoundingClientRect().top + window.scrollY" )
            where = f" (element top at {top} on the page)"
        pytest.fail( f"[height-tolerant-snapshot] Snapshots DO NOT match! {name} — {result.reason}{where}" )

    return _assert


# ---------------------------------------------------------------------------
# Render-nondeterminism-tolerant snapshot assertion  (bug c0bbd2af)
# ---------------------------------------------------------------------------

@pytest.fixture
def assert_snapshot_content_shift_tolerant( pytestconfig, request ):
    """
    A snapshot assertion that forgives SUB-PERCEPTUAL render nondeterminism of two
    proven-benign classes surfaced by re-proof ts-5012699a — while never greening a
    genuine regression:

      (1) a UNIFORM <=1px content shift inside a same-size frame
          (`multiplexer_phase6b_tts_chrome`: a ~64px green section-header band that
          rounds to y11 or y12 run-to-run). Handled by
          `compare_pngs_content_shift_tolerant`: forgives ONLY when some offset
          within +/-1px drives the overlap to ZERO mismatch. A >=2px shift can't
          re-align within +/-1px and ANY hue change never zeroes at any offset, so
          both hard-fail — the anti-masking line is STRUCTURAL, not a threshold.

      (2) small-region isolated glyph/AA scatter
          (`multiplexer_phase6c_section_a_popover_borrowed`: an 8x8-corner speckle
          with the persona modal + CSS untouched). Handled as a FALLBACK by
          `compare_pngs_aa_scatter_tolerant`: forgives ONLY spatially-isolated
          sub-floor clusters that leave NO erosion survivor, and fails the instant a
          diff forms a contiguous block.

    Composition safety: the two comparators are tried in order and the snapshot
    passes iff EITHER forgives. This preserves never-false-green because EACH
    comparator independently can only forgive its own proven-benign class — a real
    regression (a >=2px/contiguous content move, a recolor, a width/height break)
    fails BOTH, so it fails the OR. Distinct from
    `assert_snapshot_height_tolerant`, which forgives a TOTAL-HEIGHT delta (the
    frame grew) but NOT internal band position; this fixture is its intra-image
    sibling.

    Requires:
        - the pytest-playwright-visual-snapshot ini keys are set
          (`playwright_visual_snapshots_path`, `..._failures_path`; the pixel threshold is PIXEL_THRESHOLD, not the ini key — row 4f5301ad)
        - the passed object is a Playwright Locator/Page (screenshotted here) or
          raw PNG bytes

    Ensures:
        - `--update-snapshots` writes the capture as the baseline (then fails the
          test with a "review" note, mirroring the stock fixture)
        - a missing baseline is created (then flagged for review)
        - otherwise the capture is compared content-shift-tolerantly, then (only if
          that refuses) aa-scatter-tolerantly; a match under EITHER passes, else
          `pytest.fail` fires and actual/expected artifacts are saved under the
          failures dir with BOTH refusal reasons
    """
    from pathlib import Path as _Path
    from playwright.sync_api import Locator as _Locator, Page as _Page
    from pytest_playwright_visual_snapshot.plugin import SnapshotPaths

    root_dir       = _Path( pytestconfig.rootdir )
    snapshots_path = root_dir / pytestconfig.getini( "playwright_visual_snapshots_path" )
    failures_path  = _Path( SnapshotPaths.failures_path )   # the run-scoped dir (row d51ffc36)
    update         = bool( request.config.getoption( "--update-snapshots" ) )

    test_file_stem = _Path( request.node.fspath ).stem
    test_name      = request.node.name.split( "[", 1 )[ 0 ]

    def _assert( locator_or_bytes, *, name, max_shift=1, max_height_delta=1,
                 max_isolated_cluster=2, snap_y=False ):
        if snap_y: snap_to_integer_y( locator_or_bytes )
        if isinstance( locator_or_bytes, ( _Locator, _Page ) ):
            img = locator_or_bytes.screenshot( animations="disabled", type="png" )
        else:
            img = locator_or_bytes

        snapshot_dir  = snapshots_path / test_file_stem / test_name
        snapshot_dir.mkdir( parents=True, exist_ok=True )
        baseline_file = snapshot_dir / name

        if update or not baseline_file.exists():
            baseline_file.write_bytes( img )
            verb = "updated" if update else "created (new)"
            pytest.fail( f"[content-shift-snapshot] Snapshot {verb}; please review. {baseline_file}" )

        baseline = baseline_file.read_bytes()

        shift = compare_pngs_content_shift_tolerant(
            img, baseline,
            max_shift=max_shift, max_height_delta=max_height_delta,
        )
        if shift.matched:
            return

        scatter = compare_pngs_aa_scatter_tolerant(
            img, baseline,
            max_height_delta=max_height_delta,
            max_isolated_cluster=max_isolated_cluster,
        )
        if scatter.matched:
            return

        # Save artifacts for triage (parity with the stock fixture's layout).
        fail_dir = failures_path / test_file_stem / test_name
        fail_dir.mkdir( parents=True, exist_ok=True )
        ( fail_dir / f"actual_{name}" ).write_bytes( img )
        ( fail_dir / f"expected_{name}" ).write_bytes( baseline )
        pytest.fail(
            f"[content-shift-snapshot] Snapshots DO NOT match! {name} — "
            f"content-shift: {shift.reason}; aa-scatter: {scatter.reason}"
        )

    return _assert


# ---------------------------------------------------------------------------
# Structure-only snapshot assertion  (bug 660d02b4, resolution D)
# ---------------------------------------------------------------------------

@pytest.fixture
def assert_snapshot_structure_only( pytestconfig, request ):
    """
    A snapshot assertion that verifies WIDTH + HEIGHT-tolerance ONLY — it is
    PIXEL-BLIND BY DESIGN (bug 660d02b4, resolution D, ratified 2026-07-01).

    LOUD NOTE FOR FUTURE MAINTAINERS: dropping the per-pixel compare here is
    INTENTIONAL, not an oversight. `test_task_editing_controls_visual` is the
    most glyph-dense of the 37 mux visual snapshots; even with the suite-wide
    deterministic-font launch args already applied (see
    `browser_type_launch_args`) its per-pixel glyph anti-aliasing is
    non-deterministic run-to-run, HIGH-VARIANCE up to ~3800 scattered px — a
    magnitude no safe pixel/count budget can forgive without risking a
    false-green on a real <2000px regression. Its FUNCTIONAL behaviour is covered
    by the sibling E2E tests in the same file. This retained gate is
    DETERMINISTIC (the control-height pin + settle-fix stabilise the card size)
    and still fails a genuine STRUCTURAL regression (wrong width, or height
    outside the ±delta tolerance). Do NOT re-arm a pixel assertion here — restore
    pixel coverage via the P3 (C) deterministic-font/sub-pixel harness instead.

    Requires:
        - the pytest-playwright-visual-snapshot ini keys are set (same config the
          height-tolerant + stock fixtures read)
        - the passed object is a Playwright Locator/Page (screenshotted here) or
          raw PNG bytes

    Ensures:
        - `--update-snapshots` writes the capture as the baseline (then fails the
          test with a "review" note, mirroring the stock fixture)
        - a missing baseline is created (then flagged for review)
        - otherwise the capture is compared STRUCTURE-ONLY (width exact + height
          within max_height_delta, NO pixel compare); a structural mismatch calls
          `pytest.fail` and saves actual/expected artifacts under the failures dir
    """
    from pathlib import Path as _Path
    from playwright.sync_api import Locator as _Locator, Page as _Page
    from pytest_playwright_visual_snapshot.plugin import SnapshotPaths

    root_dir       = _Path( pytestconfig.rootdir )
    snapshots_path = root_dir / pytestconfig.getini( "playwright_visual_snapshots_path" )
    failures_path  = _Path( SnapshotPaths.failures_path )   # the run-scoped dir (row d51ffc36)
    update         = bool( request.config.getoption( "--update-snapshots" ) )

    test_file_stem = _Path( request.node.fspath ).stem
    test_name      = request.node.name.split( "[", 1 )[ 0 ]

    def _assert( locator_or_bytes, *, name, max_height_delta=1, snap_y=False ):
        if snap_y: snap_to_integer_y( locator_or_bytes )
        if isinstance( locator_or_bytes, ( _Locator, _Page ) ):
            img = locator_or_bytes.screenshot( animations="disabled", type="png" )
        else:
            img = locator_or_bytes

        snapshot_dir  = snapshots_path / test_file_stem / test_name
        snapshot_dir.mkdir( parents=True, exist_ok=True )
        baseline_file = snapshot_dir / name

        if update or not baseline_file.exists():
            baseline_file.write_bytes( img )
            verb = "updated" if update else "created (new)"
            pytest.fail( f"[structure-only-snapshot] Snapshot {verb}; please review. {baseline_file}" )

        result = compare_pngs_structure_only(
            img, baseline_file.read_bytes(), max_height_delta=max_height_delta,
        )
        if result.matched:
            return

        fail_dir = failures_path / test_file_stem / test_name
        fail_dir.mkdir( parents=True, exist_ok=True )
        ( fail_dir / f"actual_{name}" ).write_bytes( img )
        ( fail_dir / f"expected_{name}" ).write_bytes( baseline_file.read_bytes() )
        pytest.fail( f"[structure-only-snapshot] Structural mismatch! {name} — {result.reason}" )

    return _assert


# ---------------------------------------------------------------------------
# Test ordering — force visual regression to run FIRST
# ---------------------------------------------------------------------------

def pytest_collection_modifyitems( config, items ):
    """
    Reorder collected tests so visual regression runs before everything else.

    Visual regression tests compare screenshots against pixel baselines captured
    by pytest-playwright-visual-snapshot. Chromium's font/render cache warms up
    over the course of test execution, and anti-aliased text renders with
    slightly different subpixel values in cold vs warm Chromium state. Baselines
    are captured in the cold state (during isolated -k visual runs), so running
    visual tests LAST in the suite produces subpixel drift failures even when
    no real regression exists.

    Forcing visual regression to run FIRST keeps the cache state consistent
    with baseline capture — matching the pixel-identical conditions of a cold
    Chromium start.

    See src/rnd/v0.1.6/2026.04.10-visual-regression-cold-warm-drift.md for
    the full analysis.
    """
    visual = [ i for i in items if "test_visual_regression" in str( i.fspath ) ]
    other  = [ i for i in items if "test_visual_regression" not in str( i.fspath ) ]
    items[ : ] = visual + other


# ---------------------------------------------------------------------------
# Environment Validation
# ---------------------------------------------------------------------------

@pytest.fixture( scope="session", autouse=True )
def verify_test_environment():
    """
    One-time validation that server is running with Testing configuration.

    Runs once at start of entire test session (scope="session").
    Checks /api/server-info to confirm the hot-swap to Testing config
    has taken effect (database points to lupin_db_test).

    Requires:
        - The server at BASE_URL — port 8000 by default (line 28), NOT :7999.
          This line said 7999 and was wrong: the fixture validates whatever
          BASE_URL points at, and a reader who trusted it would look for the
          Testing hot-swap on the dev server, where it has never been done.
        - Server hot-swapped to [Lupin: Testing] via /api/init

    Ensures:
        - Server is accessible and responsive
        - Config block is [Lupin: Testing]
        - Database URL contains lupin_db_test
        - Aborts entire test suite if environment invalid

    Raises:
        - RuntimeError: Server not accessible or misconfigured
    """
    print( "\n" + "=" * 60 )
    print( "E2E UI TEST ENVIRONMENT VALIDATION" )
    print( "=" * 60 )

    try:
        health_response = requests.get( f"{BASE_URL}/health", timeout=5 )
        if health_response.status_code != 200:
            raise RuntimeError( f"Server health check failed: {health_response.status_code}" )

        print( f"✓ Server accessible at {BASE_URL}" )

        info_response = requests.get( f"{BASE_URL}/api/server-info", timeout=5 )
        if info_response.status_code == 200:
            info         = info_response.json()
            config_block = info.get( "config_block_id", "unknown" )
            db_url       = info.get( "database_url", "unknown" )

            print( f"✓ Config block: {config_block}" )
            print( f"✓ Database URL: {db_url}" )

            if "lupin_db_test" not in db_url:
                raise RuntimeError(
                    f"Server database is NOT lupin_db_test!\n"
                    f"  Current: {db_url}\n\n"
                    f"Run E2E UI tests via:\n"
                    f"  ./src/scripts/run-e2e-ui-tests.sh -v"
                )
        else:
            print( f"⚠ /api/server-info returned {info_response.status_code} — skipping config validation" )

        print( "=" * 60 + "\n" )

    except requests.exceptions.ConnectionError:
        raise RuntimeError(
            f"\n{'=' * 60}\n"
            f"ERROR: Cannot connect to test server at {BASE_URL}\n\n"
            f"Run E2E UI tests via:\n"
            f"  ./src/scripts/run-e2e-ui-tests.sh -v\n"
            f"{'=' * 60}\n"
        )


# ---------------------------------------------------------------------------
# Database Cleanup
# ---------------------------------------------------------------------------

@pytest.fixture( scope="function" )
def clean_test_db():
    """
    Clean PostgreSQL test database before each test.

    Reuses the same pattern as integration tests: delete the unprotected
    users, truncate the history tables, verify the companions remain.
    No table is dropped, so the grants on the test database survive.

    Requires:
        - Server hot-swapped to Testing config (lupin_db_test)

    Ensures:
        - Empty application tables before each test; the schema and its grants stay.
          The one exception is job_history: pending jobs scheduled in the future are kept
        - Complete isolation between tests
        - Tests never affect development database
    """
    from cosa.rest.db import database as db_module
    from cosa.rest.postgres_models import Base
    from sqlalchemy import text

    engine = db_module.engine
    db_url = str( engine.url )
    assert "lupin_db_test" in db_url, \
        f"SAFETY: clean_test_db must only run against lupin_db_test, got: {db_url}"

    import sys as _sys, pathlib as _pathlib, cosa.utils.util as _cu
    _scripts = _pathlib.Path( _cu.get_project_root() ) / "src" / "scripts"
    if str( _scripts ) not in _sys.path:
        _sys.path.insert( 0, str( _scripts ) )
    from seed_test_companions import COMPANION_EMAILS

    # Row-level DELETE: wipe test-generated rows, companions survive via is_protected
    from tests.helpers.job_history_cleanup import clean_job_history
    with engine.begin() as conn:
        conn.execute( text( "DELETE FROM users WHERE NOT is_protected" ) )
        conn.execute( text(
            "TRUNCATE TABLE auth_audit_log, failed_login_attempts, "
            "task_items, task_events, task_promotion_tickets, fcm_tokens, refresh_tokens"
        ) )
        clean_job_history( conn )   # keeps pending jobs scheduled in the future (row a80630a4)

    with engine.connect() as conn:
        # Every companion must be present and protected. A protected ADMIN beyond the
        # companions is allowed: it is the smoke admin made by create_admin_test_account.py,
        # which marks itself protected so this cleanup stops deleting it (row 77718bf0).
        # The shared tester login is allowed too: create_test_mock_user.py protects it, because
        # on the VM no seeded companion carries it. Any other protected row is a leftover from a
        # prior test or a seed regression.
        count    = conn.execute(
            text( "SELECT count(*) FROM users WHERE is_protected AND email = ANY( :emails )" ),
            { "emails": list( COMPANION_EMAILS ) }
        ).scalar()
        expected = len( COMPANION_EMAILS )
        assert count == expected, (
            f"SAFETY: expected {expected} protected companions after teardown, got {count}"
        )
        strays = conn.execute(
            text( "SELECT email FROM users WHERE is_protected AND NOT ( email = ANY( :emails ) ) "
                  "AND NOT ( roles @> CAST( '[\"admin\"]' AS jsonb ) )" ),
            { "emails": list( COMPANION_EMAILS ) + [ e for e in [ os.environ.get( "LUPIN_TEST_INTERACTIVE_MOCK_JOBS_EMAIL" ) ] if e ] }
        ).fetchall()
        assert not strays, f"SAFETY: unexpected protected non-admin users after teardown: {strays}"

    yield


@pytest.fixture( scope="session", autouse=True )
def restore_companions_after_suite():
    """
    Belt-and-suspenders: ensure companions are present after the E2E suite exits.

    With is_protected teardown, companions survive every clean_test_db call so
    this fixture is now a lightweight safety net rather than a full DROP+RECREATE.
    seed_if_missing() is idempotent — it's a no-op if all 5 are already present.
    """
    yield

    import os as _os
    _os.environ.setdefault( "DB_HOST", "localhost" )

    import sys as _sys, pathlib as _pathlib, cosa.utils.util as _cu
    _scripts = _pathlib.Path( _cu.get_project_root() ) / "src" / "scripts"
    if str( _scripts ) not in _sys.path:
        _sys.path.insert( 0, str( _scripts ) )

    from seed_test_companions import seed_if_missing
    seed_if_missing()


# ---------------------------------------------------------------------------
# Test Credentials
# ---------------------------------------------------------------------------

@pytest.fixture( scope="function" )
def test_user_credentials():
    """
    Provide test user credentials for E2E browser tests.

    Returns:
        dict: Test user email, password, and roles
    """
    return {
        "email"    : "e2e_test@example.com",
        "password" : "TestPassword123!",
        "roles"    : [ "user" ]
    }


@pytest.fixture( scope="function" )
def test_admin_credentials():
    """
    Provide test admin user credentials for E2E browser tests.

    Returns:
        dict: Test admin email, password, and roles
    """
    return {
        "email"    : "e2e_admin@example.com",
        "password" : "AdminPassword123!",
        "roles"    : [ "user", "admin" ]
    }


# ---------------------------------------------------------------------------
# Page URL Registry
# ---------------------------------------------------------------------------

PAGE_URLS = {
    "login"           : "/app/auth/login",
    "register"        : "/app/auth/register",
    "change-password" : "/app/auth/change-password",
    "profile"         : "/app/auth/profile",
    "landing"         : "/app",
    "notifications"   : "/app/notifications",
    "admin-dashboard" : "/app/admin",
    "admin-snapshots" : "/app/admin/snapshots",
    "admin-users"     : "/app/admin/users",
    "dev-tools"       : "/app/admin/dev-tools",
}

# Pages accessible without authentication
PUBLIC_PAGES = [ "login", "register" ]

# Pages requiring a logged-in user
AUTH_PAGES = [ "change-password", "profile", "notifications" ]

# Pages that show different content when logged in but don't require auth
HYBRID_PAGES = [ "landing" ]

# Pages requiring admin role
ADMIN_PAGES = [ "admin-dashboard", "admin-snapshots", "admin-users", "dev-tools" ]


# ---------------------------------------------------------------------------
# Browser Auth Helpers
# ---------------------------------------------------------------------------

def _left_the_auth_pages( url ):
    """
    Say whether a URL is past the login page.

    Ensures:
        - returns True when the URL has no "/auth/" in it
        - so the login page's own URL, which "**/app**" matches, never ends the wait early
    """
    return "/auth/" not in url


def wait_for_login_redirect( page, timeout=10000 ):
    """
    Wait until the page has left the auth pages after a login submit.

    Requires:
        - the login form was just submitted on page

    Ensures:
        - returns once the URL has no "/auth/" in it, after the page's own redirect
        - raises the Playwright timeout error when it does not within timeout milliseconds
    """
    page.wait_for_url( _left_the_auth_pages, timeout=timeout )


def fill_login_form( page, email, password ):
    """
    Fill and submit the login form via browser.

    Requires:
        - page is navigated to /app/auth/login
        - email and password are non-empty strings

    Ensures:
        - Login form fields are filled and submitted
    """
    page.get_by_test_id( "login-email-input" ).fill( email )
    page.get_by_test_id( "login-password-input" ).fill( password )
    page.get_by_test_id( "login-submit-btn" ).click()


def fill_register_form( page, email, password ):
    """
    Fill and submit the registration form via browser.

    Requires:
        - page is navigated to /app/auth/register
        - email and password are non-empty strings

    Ensures:
        - Registration form fields are filled and submitted
    """
    page.get_by_test_id( "register-email-input" ).fill( email )
    page.get_by_test_id( "register-password-input" ).fill( password )
    page.get_by_test_id( "register-confirm-password-input" ).fill( password )
    page.get_by_test_id( "register-submit-btn" ).click()


def assert_error_message( page, expected_text ):
    """
    Assert that an error message is visible and contains expected text.

    Requires:
        - page has a visible element with data-testid ending in '-error-message'
        - expected_text is a non-empty string

    Ensures:
        - Error message element is visible
        - Error message contains expected_text (case-insensitive)
    """
    error = page.locator( "[data-testid$='-error-message']" ).first
    error.wait_for( state="visible", timeout=5000 )
    assert expected_text.lower() in error.text_content().lower()


def assert_success_message( page, expected_text ):
    """
    Assert that a success message is visible and contains expected text.

    Requires:
        - page has a visible element with data-testid ending in '-success-message'
        - expected_text is a non-empty string

    Ensures:
        - Success message element is visible
        - Success message contains expected_text (case-insensitive)
    """
    success = page.locator( "[data-testid$='-success-message']" ).first
    success.wait_for( state="visible", timeout=5000 )
    assert expected_text.lower() in success.text_content().lower()


# ---------------------------------------------------------------------------
# Authenticated Page Fixtures
# ---------------------------------------------------------------------------

# One saved login per role for the whole pytest process (row 63b1a75a). See cached_login.py
# for why the user row is saved with the tokens.
_LOGIN_CACHE = LoginCache( BASE_URL )


def _real_login( page, email, password, make_admin ):
    """
    Register and log in through the browser forms, the way a person does.

    Requires:
        - page is a fresh Playwright page; the test database holds no user for email
        - make_admin is True to give the new user the admin role through the database

    Ensures:
        - returns with the access token in localStorage and the page past the auth pages
    """
    page.goto( f"{BASE_URL}/app/auth/register" )
    fill_register_form( page, email, password )
    page.wait_for_url( "**/login**", timeout=10000 )

    if make_admin:
        # Assign admin role via DB (no API for this)
        from cosa.rest.db.database import get_db
        from cosa.rest.db.repositories import UserRepository
        from sqlalchemy.orm.attributes import flag_modified

        with get_db() as session:
            user_repo = UserRepository( session )
            user      = user_repo.get_by_email( email )
            if user:
                user.roles = [ "user", "admin" ]
                flag_modified( user, "roles" )

    page.goto( f"{BASE_URL}/app/auth/login" )
    fill_login_form( page, email, password )
    wait_for_login_redirect( page )

    # Wait for localStorage tokens to be populated
    page.wait_for_function(
        'localStorage.getItem( "lupin_access_token" ) !== null',
        timeout=5000
    )


def _authenticated_page( page, request, role, email, password, make_admin ):
    """
    Return a logged-in page, from the cached login when one is usable.

    Requires:
        - clean_test_db has already run for this test, so no unprotected user exists
        - role is "user" or "admin", the cache key

    Ensures:
        - a test marked real_login always gets a real form login and leaves the cache alone
        - otherwise the first call per role does a real login and saves its tokens and user row
        - later calls put the same user row back, load the saved tokens, and wait for the
          login page's own "already authenticated" redirect, so the page lands where a real
          login lands
        - an entry within five minutes of token expiry is dropped and rebuilt by a real login
    """
    from cosa.rest.db import database as db_module

    if request.node.get_closest_marker( "real_login" ) is not None:
        _real_login( page, email, password, make_admin )
        return page

    entry = _LOGIN_CACHE.get( role )
    if entry is None:
        _real_login( page, email, password, make_admin )
        with db_module.engine.connect() as conn:
            user_row = capture_user_row( conn, email )
        _LOGIN_CACHE.put( role, page.context.storage_state(), user_row )
        return page

    with db_module.engine.begin() as conn:
        restore_user_row( conn, entry[ "user_row" ] )
    apply_state_to_page( page, entry[ "state" ], BASE_URL, f"{BASE_URL}/health" )
    page.goto( f"{BASE_URL}/app/auth/login" )
    wait_for_login_redirect( page )

    return page


@pytest.fixture( scope="function" )
def logged_in_page( page, request, clean_test_db, test_user_credentials ):
    """
    Provide a Playwright page logged in as a regular user.

    Requires:
        - Server running with Testing config
        - Clean test database

    Ensures:
        - Returns a Playwright page with an authenticated session
        - User tokens stored in browser localStorage
        - The login is real for the first test and for any test marked real_login,
          and a cached copy of it for the rest (see _authenticated_page)
    """
    return _authenticated_page(
        page, request, "user",
        test_user_credentials[ "email" ], test_user_credentials[ "password" ], False
    )


@pytest.fixture( scope="function" )
def admin_page( page, request, clean_test_db, test_admin_credentials ):
    """
    Provide a Playwright page logged in as an admin user.

    Requires:
        - Server running with Testing config
        - Clean test database

    Ensures:
        - Returns a Playwright page with an admin-authenticated session
        - User has both 'user' and 'admin' roles
        - Cached the same way as logged_in_page, under its own role key
    """
    return _authenticated_page(
        page, request, "admin",
        test_admin_credentials[ "email" ], test_admin_credentials[ "password" ], True
    )


# ---------------------------------------------------------------------------
# Notifications Page Fixture (Phase 7)
# ---------------------------------------------------------------------------

@pytest.fixture( scope="function" )
def notifications_page( logged_in_page ):
    """
    Provide a Playwright page on the notifications page with WebSocket connections established.

    Requires:
        - logged_in_page fixture (authenticated session)

    Ensures:
        - Page navigated to /app/notifications
        - Queue WebSocket shows 'Connected' status
    """
    logged_in_page.goto( f"{BASE_URL}/app/notifications?classic=1" )
    logged_in_page.wait_for_load_state( "networkidle" )

    # Wait for queue WS to connect
    wait_for_ws_connected( logged_in_page )

    return logged_in_page


# ---------------------------------------------------------------------------
# WebSocket Helpers (Phase 7)
# ---------------------------------------------------------------------------

# ---------------------------------------------------------------------------
# Job History Seed Helpers (Phase 6 — Session 372)
# ---------------------------------------------------------------------------

def get_user_id_from_page( page ):
    """
    Extract user_id (uid) from JWT access token in browser localStorage.

    Requires:
        - page has lupin_access_token in localStorage (logged-in session)

    Ensures:
        - Returns the uid string from the JWT payload

    Returns:
        str: User ID (UUID string from users table)
    """
    import json
    import base64

    token   = page.evaluate( 'localStorage.getItem( "lupin_access_token" )' )
    # JWT is header.payload.signature — decode the payload
    payload = token.split( "." )[ 1 ]
    # Add padding for base64 decoding
    padding = 4 - len( payload ) % 4
    if padding != 4:
        payload += "=" * padding
    decoded = json.loads( base64.b64decode( payload ) )
    # JWT uses "sub" claim for user ID; the API's get_current_user maps it to "uid"
    return decoded[ "sub" ]


@pytest.fixture( scope="function" )
def seeded_history_page( logged_in_page ):
    """
    Seed 5 standard job_history rows for the logged-in user, navigate to notifications.

    Requires:
        - logged_in_page fixture (authenticated browser session)

    Ensures:
        - 5 job_history rows inserted for the current user
        - Page navigated to /app/notifications
        - Returns (page, records) tuple

    Returns:
        tuple: (Playwright page, list of seeded record dicts)
    """
    from tests.helpers.job_history_seed import seed_standard_job_set

    user_id    = get_user_id_from_page( logged_in_page )
    user_email = "e2e_test@example.com"
    records    = seed_standard_job_set( user_id, user_email )

    logged_in_page.goto( f"{BASE_URL}/app/notifications?classic=1" )
    logged_in_page.wait_for_load_state( "networkidle" )

    return logged_in_page, records


@pytest.fixture( scope="function" )
def seeded_time_window_page( logged_in_page ):
    """
    Seed 3 jobs at 3d/10d/40d ago for time-window filter testing.

    Requires:
        - logged_in_page fixture

    Ensures:
        - 3 job_history rows with varied ages
        - Page navigated to /app/notifications
        - Returns (page, records) tuple
    """
    from tests.helpers.job_history_seed import seed_time_window_jobs

    user_id    = get_user_id_from_page( logged_in_page )
    user_email = "e2e_test@example.com"
    records    = seed_time_window_jobs( user_id, user_email )

    logged_in_page.goto( f"{BASE_URL}/app/notifications?classic=1" )
    logged_in_page.wait_for_load_state( "networkidle" )

    return logged_in_page, records


@pytest.fixture( scope="function" )
def seeded_pagination_page( logged_in_page ):
    """
    Seed 25 jobs for pagination testing (API limit=20 per page).

    Requires:
        - logged_in_page fixture

    Ensures:
        - 25 job_history rows inserted
        - Page navigated to /app/notifications
        - Returns (page, records) tuple
    """
    from tests.helpers.job_history_seed import seed_pagination_jobs

    user_id    = get_user_id_from_page( logged_in_page )
    user_email = "e2e_test@example.com"
    records    = seed_pagination_jobs( user_id, user_email, count=25 )

    logged_in_page.goto( f"{BASE_URL}/app/notifications?classic=1" )
    logged_in_page.wait_for_load_state( "networkidle" )

    return logged_in_page, records


# ---------------------------------------------------------------------------
# WebSocket Helpers (Phase 7)
# ---------------------------------------------------------------------------

def capture_websockets( page ):
    """
    Register WebSocket listener before navigation. Returns list that fills as WS connections open.

    Requires:
        - page is a Playwright page object
        - Must be called BEFORE page.goto() so listener catches WS opens

    Ensures:
        - Returns a list that accumulates WebSocket objects as they open
    """
    websockets = []
    page.on( "websocket", lambda ws: websockets.append( ws ) )
    return websockets


def wait_for_ws_connected( page, timeout=10000 ):
    """
    Wait for queue WS status indicator to show 'Connected'.

    Requires:
        - page is on the notifications page
        - WebSocket connections are being established

    Ensures:
        - Returns when queue-ws-status element contains 'Connected'

    Raises:
        - TimeoutError if status doesn't update within timeout
    """
    page.wait_for_function(
        """() => {
            const el = document.getElementById( 'queue-ws-status' );
            return el && el.textContent.includes( 'Connected' );
        }""",
        timeout=timeout
    )


def get_ws_status( page, ws_type="queue" ):
    """
    Read current WS status indicator text and CSS class.

    Requires:
        - page is on the notifications page
        - ws_type is 'queue', 'audio', or 'auth'

    Ensures:
        - Returns dict with 'text' and 'class_name' keys
    """
    element_id = {
        "queue" : "queue-ws-status",
        "audio" : "audio-ws-status",
        "auth"  : "auth-status",
    }[ ws_type ]

    return page.evaluate(
        """( eid ) => {
            const el = document.getElementById( eid );
            if ( !el ) return { text: null, class_name: null };
            return { text: el.textContent, class_name: el.className };
        }""",
        element_id
    )


# ==========================================================================================
# THE PAGE-DEPENDENT HALVES OF THE SELECTOR GUARD — row `485442ea`
# ==========================================================================================
#
# The STATIC half does not live here. It is a unit test
# (`src/tests/unit/test_no_probe_names_a_dead_selector.py`) that preflights every selector at
# a page-driving locator call site in the whole tree, because a fixture here could only ever
# guard the selectors of the tests ACTUALLY SELECTED — a `-k` filter or a half-split would
# silently narrow it and then report green over the smaller corpus, which is precisely the
# defect this epic exists to end.
#
# What genuinely needs a page lives here, offered as an explicit fixture rather than an
# autouse one: every test names different selectors, so an autouse guard would either assert
# nothing or assert the wrong set.
#
#   guard_live_dom( selectors )      — BUILD DRIFT: the source names it, the running page
#                                      does not. A stale bundle, a missed rebuild.
#   guard_section_altitude( sels )   — WRONG LEVEL: it resolves, but to an inner element
#                                      instead of its .collapsible-section wrapper. It
#                                      screenshots cleanly and returns a confident, invented
#                                      size difference.
#
# A failure in each has a different owner, which is why they are different exceptions and not
# one "selector problem".

@pytest.fixture
def guard_live_dom( ):
    """
    Assert every named selector RESOLVED in the running page.

    Requires:
        - the caller passes an already-navigated page and a non-empty selector list
    Ensures:
        - returns a callable ( page, selectors, settle_ms=0 ) -> { selector: count }
    Raises:
        - LiveDomDrift naming every selector the running page did not produce
    """
    from .live_dom_check import assert_live_dom
    return assert_live_dom


@pytest.fixture
def guard_section_altitude( ):
    """
    Assert every named section selector IS its section wrapper, not something inside one.

    Requires:
        - the caller passes an already-navigated page and section-level selectors
    Ensures:
        - returns a callable ( page, selectors, wrapper_class=... ) -> { selector: verdict }
    Raises:
        - WrongAltitude naming every descendant AND the wrapper each should have used
    """
    from .selector_altitude import assert_section_altitude
    return assert_section_altitude
