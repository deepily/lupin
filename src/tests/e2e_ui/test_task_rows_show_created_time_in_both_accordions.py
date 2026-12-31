#!/usr/bin/env python3
"""
E2E: a task row's created and next-chase times use the app zone; class is in the pop-up.

Rick asked for this in two accordions, the holding area and the task list. Each is read by name,
on the multiplexer and on the classic notifications page.

The expected stamp is computed from the zone the real server hands the browser. So a page that
falls back to UTC or to the browser's zone fails.

The task rows are route-seeded: nothing is written to the database.

Venue: :8000 (scheduled). Select with `-k created_time`.
"""

import json
import os
from datetime import datetime, timezone
from zoneinfo import ZoneInfo

import pytest
import requests
from playwright.sync_api import expect

from .conftest import BASE_URL
from .task_panes import disclose_row, open_holding_groups, tasks_route_handler

TIMEOUT_MS = 20_000

HELD_ID     = "00000000-0000-0000-0000-0000000c4e01"
LISTED_ID   = "00000000-0000-0000-0000-0000000c4e02"
CREATED_UTC = datetime( 2026, 12, 8, 15, 48, tzinfo=timezone.utc )
CHASE_UTC   = datetime( 2026, 12, 9, 20, 5, tzinfo=timezone.utc )

PANES = {
    "legacy" : { "holding area": "#holding-area-container",
                 "task list"   : "#task-list-container" },
    "mux"    : { "holding area": '[data-testid="multiplexer-holding-area-container"]',
                 "task list"   : '[data-testid="multiplexer-task-list-container"]' },
}


def _row( task_id, status, item_class ):
    return {
        "id": task_id, "title": f"created time row {item_class}", "body": "", "owner_persona": "rachel",
        "status": status, "item_class": item_class, "blocked_by": [ ], "next_chase_ts": CHASE_UTC.isoformat(),
        "accountable_manager": "maria", "created_by": "rachel 4f98d12f", "priority": "P2",
        "project": "lupin", "correlation_key": None, "created_ts": CREATED_UTC.isoformat(),
    }


def _route_rows( page ):
    held   = _row( HELD_ID, "not_approved", "decision" )
    listed = _row( LISTED_ID, "queued", "bug" )
    page.route( "**/api/tasks*", tasks_route_handler(
        { "tasks": [ listed ], "count": 1 }, { "tasks": [ held ], "count": 1 } ) )


def _app_zone():
    """The zone the server hands the browser."""
    resp = requests.get( f"{BASE_URL}/api/config/client", timeout=10,
                         headers={ "Authorization": f"Bearer {_tokens()[ 'access_token' ]}" } )
    assert resp.status_code == 200, f"client config failed: {resp.status_code} {resp.text}"
    zone = resp.json()[ "app_timezone" ]
    assert zone, "the server names no app_timezone, so this test cannot tell the app zone from UTC"
    return ZoneInfo( zone )


def _stamp( when, zone ):
    """The stamp both pages should paint for `when`."""
    local = when.astimezone( zone )
    year  = "" if local.year == datetime.now( zone ).year else f" {local.year}"
    return f"{local:%b} {local.day}{year} {local:%H:%M}"


def _tokens():
    """Log the shared tester account in and return its tokens."""
    email    = os.environ.get( "LUPIN_TEST_INTERACTIVE_MOCK_JOBS_EMAIL" )
    password = os.environ.get( "LUPIN_TEST_INTERACTIVE_MOCK_JOBS_PASSWORD" )
    if not email or not password:
        raise ValueError( "Set LUPIN_TEST_INTERACTIVE_MOCK_JOBS_EMAIL and LUPIN_TEST_INTERACTIVE_MOCK_JOBS_PASSWORD" )
    resp = requests.post( f"{BASE_URL}/auth/login", json={ "email": email, "password": password }, timeout=10 )
    assert resp.status_code == 200, f"login failed: {resp.status_code} {resp.text}"
    return resp.json()[ "tokens" ]


def _mux_login( page ):
    tokens = _tokens()
    page.context.add_init_script(
        f"window.localStorage.setItem('lupin_access_token', {json.dumps( tokens[ 'access_token' ] )});"
        f"window.localStorage.setItem('lupin_refresh_token', {json.dumps( tokens[ 'refresh_token' ] )});"
    )


def _check_accordion( page, name, pane_selector, task_id, item_class, stamp, chase ):
    pane = page.locator( pane_selector )
    row  = pane.locator( "tr.task-row" ).filter(
        has=page.locator( f'.task-disclose-button[data-task-id="{task_id}"]' ) )

    expect( row ).to_be_visible( timeout=TIMEOUT_MS )
    expect( row.locator( "td.task-col-created" ), f"{name}: created stamp" ).to_have_text( stamp, timeout=TIMEOUT_MS )
    expect( row.locator( "td.task-col-class" ), f"{name}: class left on the top line" ).to_have_count( 0 )
    expect( row.locator( ".task-class-badge" ), f"{name}: badge left on the top line" ).to_have_count( 0 )
    expect( pane.locator( "thead th.task-col-created" ).first ).to_have_text( "Created", ignore_case=True )

    # The stamp must fit its column: a clipped or wrapped time is not on the top line.
    fits = row.locator( "td.task-col-created" ).evaluate( """cell => {
        const range = document.createRange();
        range.selectNodeContents( cell );
        return { lines: range.getClientRects().length, over: cell.scrollWidth - cell.clientWidth };
    }""" )
    assert fits == { "lines": 1, "over": 0 }, f"{name}: the stamp wraps or overflows its column: {fits}"

    controls = disclose_row( pane, task_id )
    expect( controls.locator( ".task-col-class .task-disclosed-value" ), f"{name}: class in the pop-up" ).to_have_text( item_class )
    expect( controls.locator( ".task-col-chase .task-disclosed-value" ), f"{name}: next chase" ).to_have_text( chase )


def _check_both_accordions( page, panes ):
    zone  = _app_zone()
    stamp = _stamp( CREATED_UTC, zone )
    chase = _stamp( CHASE_UTC, zone )
    open_holding_groups( page, panes[ "holding area" ] )
    _check_accordion( page, "holding area", panes[ "holding area" ], HELD_ID, "decision", stamp, chase )
    _check_accordion( page, "task list", panes[ "task list" ], LISTED_ID, "bug", stamp, chase )


def test_created_time_on_the_multiplexer_holding_area_and_task_list( page ):
    _mux_login( page )
    _route_rows( page )
    page.goto( f"{BASE_URL}/app/multiplexer", wait_until="networkidle", timeout=15_000 )
    _check_both_accordions( page, PANES[ "mux" ] )


def test_created_time_on_the_classic_page_holding_area_and_task_list( logged_in_page ):
    _route_rows( logged_in_page )
    logged_in_page.goto( f"{BASE_URL}/app/notifications?classic=1" )
    logged_in_page.wait_for_load_state( "networkidle" )
    _check_both_accordions( logged_in_page, PANES[ "legacy" ] )
