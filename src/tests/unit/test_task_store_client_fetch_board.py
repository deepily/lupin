#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Pins `task_store_client.fetch_board`, the board pager behind three scan scripts.

The pager asks for no more than the caller has room for and raises on a non-ok page.
It reports truncation. It takes its transport as a parameter, so each script keeps its patch seam.
"""

import os
import sys

lupin_root = os.environ.get( "LUPIN_ROOT" )
if lupin_root is None:
    raise RuntimeError( "LUPIN_ROOT not set — export LUPIN_ROOT=/path/to/project" )
src_path = os.path.join( lupin_root, "src" )
if src_path not in sys.path: sys.path.insert( 0, src_path )

import pytest

from lupin_cli.claude_code.hooks.lib import task_store_client as tsc

SETTINGS = { "api_base_url": "http://store.test", "timeout_seconds": 3 }


def _pager( pages ):
    """Return ( request, calls ): a transport that answers the queued pages in order."""
    calls = [ ]
    queue = list( pages )
    def request( method, url, api_key, timeout, body=None ):
        calls.append( ( method, url, api_key, timeout ) )
        return queue.pop( 0 )
    return request, calls


def _page( ids, has_more=False ):
    return True, 200, { "tasks": [ { "id": i } for i in ids ], "has_more": has_more }


def test_one_page_returns_its_rows_and_no_truncation():
    request, calls = _pager( [ _page( [ "a", "b" ] ) ] )
    rows, truncated = tsc.fetch_board( SETTINGS, "key", 100, request=request )
    assert [ r[ "id" ] for r in rows ] == [ "a", "b" ] and truncated is False
    assert calls[ 0 ] == ( "GET", "http://store.test/api/tasks?include_terminal=true&unscoped_audit=true"
                                  "&hide_parked=false&limit=100&offset=0", "key", 3 )


def test_include_terminal_false_says_false_in_the_query():
    request, calls = _pager( [ _page( [ ] ) ] )
    assert tsc.fetch_board( SETTINGS, "key", 5, include_terminal=False, request=request ) == ( [ ], False )
    assert "include_terminal=false" in calls[ 0 ][ 1 ]


def test_later_pages_ask_for_the_room_left_and_advance_the_offset():
    request, calls = _pager( [ _page( [ "a", "b" ], has_more=True ), _page( [ "c" ] ) ] )
    rows, truncated = tsc.fetch_board( SETTINGS, "key", 3, request=request )
    assert [ r[ "id" ] for r in rows ] == [ "a", "b", "c" ] and truncated is False
    assert "limit=3&offset=0" in calls[ 0 ][ 1 ] and "limit=1&offset=2" in calls[ 1 ][ 1 ]


def test_a_cap_above_one_page_still_asks_for_only_a_page():
    request, calls = _pager( [ _page( [ "a" ] ) ] )
    tsc.fetch_board( SETTINGS, "key", 5000, request=request )
    assert f"limit={tsc.FETCH_BOARD_PAGE_SIZE}&" in calls[ 0 ][ 1 ] and tsc.FETCH_BOARD_PAGE_SIZE == 500


def test_hitting_max_rows_with_more_available_reports_truncation():
    request, calls = _pager( [ _page( [ "a", "b" ], has_more=True ) ] )
    rows, truncated = tsc.fetch_board( SETTINGS, "key", 2, request=request )
    assert len( rows ) == 2 and truncated is True and len( calls ) == 1


def test_an_empty_batch_stops_the_loop_even_when_has_more_is_set():
    request, calls = _pager( [ _page( [ ], has_more=True ) ] )
    assert tsc.fetch_board( SETTINGS, "key", 10, request=request ) == ( [ ], False )
    assert len( calls ) == 1


def test_a_non_positive_cap_still_asks_for_one_row():
    request, calls = _pager( [ _page( [ "a" ] ) ] )
    tsc.fetch_board( SETTINGS, "key", 0, request=request )
    assert "limit=1&" in calls[ 0 ][ 1 ]


@pytest.mark.parametrize( "page,expected", [
    ( ( False, 401, { "detail": "bad key" } ),   "HTTP 401: bad key" ),
    ( ( False, None, { "error": "refused" } ),   "HTTP None: refused" ),
    ( ( False, 500, { "other": 1 } ),            "HTTP 500: {'other': 1}" ),
] )
def test_a_non_ok_page_raises_rather_than_returning_an_empty_board( page, expected ):
    request, _calls = _pager( [ page ] )
    with pytest.raises( RuntimeError, match = "^" + expected.replace( "{", r"\{" ).replace( "}", r"\}" ) ):
        tsc.fetch_board( SETTINGS, "key", 10, request=request )


def test_without_a_request_argument_it_uses_the_module_request_looked_up_at_call_time( monkeypatch ):
    request, calls = _pager( [ _page( [ "a" ] ) ] )
    monkeypatch.setattr( tsc, "_request", request )
    assert tsc.fetch_board( SETTINGS, "key", 10 )[ 0 ] == [ { "id": "a" } ]
    assert len( calls ) == 1


def test_a_page_size_argument_caps_the_limit_of_the_first_request():
    request, calls = _pager( [ _page( [ "a" ] ) ] )
    tsc.fetch_board( SETTINGS, "key", 1000, request=request, page_size=100 )
    assert "limit=100&" in calls[ 0 ][ 1 ]


# ── query_all_pages: the filtered pager shared by the VM copier and the librarian ──

def _filtered( pages ):
    """
    Return ( query, sent ): a query_tasks stand-in answering by offset and recording params.

    It refuses an offset asked for twice, so a pager that stops advancing fails at once rather than hanging.
    """
    sent = [ ]
    def query( settings, api_key, params ):
        if any( p[ "offset" ] == params[ "offset" ] for _, _, p in sent ): raise AssertionError( f"offset {params[ 'offset' ]} asked twice: the pager is looping" )
        sent.append( ( settings, api_key, dict( params ) ) )
        return pages[ params[ "offset" ] ]
    return query, sent


def test_query_all_pages_follows_offsets_until_has_more_is_false_and_leaves_the_filters_alone():
    params      = { "project": "lupin" }
    query, sent = _filtered( { 0: ( True, 200, { "tasks": [ 1, 2 ], "has_more": True } ), 2: ( True, 200, { "tasks": [ 3 ], "has_more": False } ) } )
    assert tsc.query_all_pages( SETTINGS, "k", params, query=query, page_size=2 ) == ( True, 200, { "tasks": [ 1, 2, 3 ], "stalled_at": None } )
    assert [ p for _, _, p in sent ] == [ { "project": "lupin", "limit": 2, "offset": 0 }, { "project": "lupin", "limit": 2, "offset": 2 } ]
    assert { ( s[ "api_base_url" ], k ) for s, k, _ in sent } == { ( "http://store.test", "k" ) }
    assert params == { "project": "lupin" }, "the caller's filters must not gain limit or offset"


def test_query_all_pages_reports_where_an_empty_has_more_page_stalled_rather_than_looping():
    query, sent = _filtered( { 0: ( True, 200, { "tasks": [ 1 ], "has_more": True } ), 1: ( True, 200, { "tasks": [ ], "has_more": True } ) } )
    assert tsc.query_all_pages( SETTINGS, "k", { }, query=query, page_size=5 ) == ( True, 200, { "tasks": [ 1 ], "stalled_at": 1 } )
    assert len( sent ) == 2


def test_query_all_pages_returns_the_first_failed_page_as_it_came():
    query, sent = _filtered( { 0: ( True, 200, { "tasks": [ 1 ], "has_more": True } ), 1: ( False, None, { "error": "refused" } ) } )
    assert tsc.query_all_pages( SETTINGS, "k", { }, query=query ) == ( False, None, { "error": "refused" } )
    assert sent[ 0 ][ 2 ][ "limit" ] == tsc.FETCH_BOARD_PAGE_SIZE


def test_query_all_pages_defaults_to_the_real_query_tasks( monkeypatch ):
    seen = [ ]
    monkeypatch.setattr( tsc, "query_tasks", lambda s, k, p: seen.append( p ) or ( True, 200, { "tasks": [ ] } ) )
    assert tsc.query_all_pages( SETTINGS, "k", { "a": 1 } ) == ( True, 200, { "tasks": [ ], "stalled_at": None } )
    assert seen == [ { "a": 1, "limit": tsc.FETCH_BOARD_PAGE_SIZE, "offset": 0 } ]
