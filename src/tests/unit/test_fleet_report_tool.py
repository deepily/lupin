"""The publish_fleet_report MCP tool, its transport and its bridge flag."""

import asyncio
import json

import pytest

from lupin_cli.claude_code.hooks.lib import session_bridge
from lupin_mcp import cosa_voice_mcp as mcp_module
from lupin_mcp import fleet_report_tools as tools


STABLE  = "11111111-aaaa-bbbb-cccc-000000000001"
CURRENT = "22222222-aaaa-bbbb-cccc-000000000002"


@pytest.fixture
def sent( monkeypatch ):
    calls = [ ]

    def fake_request( method, path, api_base_url, api_key, json_body=None ):
        calls.append( ( method, path, api_base_url, api_key, json_body ) )
        return { "as_of": "now" }

    monkeypatch.setattr( tools, "task_store_request", fake_request )
    return calls


def test_omitted_parts_stay_out_of_the_body( sent ):
    got = tools.publish_fleet_report_impl( "http://x", "k", CURRENT, STABLE, "john", "lupin", "h", "idle", up_next=[ ] )
    assert got == { "as_of": "now" }
    assert sent == [ ( "POST", "/api/fleet/reports", "http://x", "k", {
        "session_id": CURRENT, "stable_session_id": STABLE, "persona": "john", "project": "lupin",
        "report": { "headline": "h", "work_state": "idle", "up_next": [ ] } } ) ]


def test_every_part_given_is_sent_under_its_own_name( sent ):
    parts = { "now": { "summary": "n" }, "just_finished": [ { "summary": "j" } ], "up_next": [ { "summary": "u" } ],
              "blocked_on": [ { "kind": "user", "id": "rick" } ], "depends_on": [ { "row": "r", "why": "w" } ] }
    tools.publish_fleet_report_impl( "http://x", "k", CURRENT, STABLE, "john", "lupin", "h", "working", **parts )
    assert sent[ 0 ][ 4 ][ "report" ] == { "headline": "h", "work_state": "working", **parts }


def _call_tool( **kwargs ):
    tool = mcp_module.publish_fleet_report
    fn   = getattr( tool, "fn", tool )
    result = fn( **kwargs )
    return asyncio.run( result ) if asyncio.iscoroutine( result ) else result


@pytest.fixture
def seat( monkeypatch ):
    meta = { "session_id": CURRENT, "stable_session_id": STABLE, "voice_persona": { "name": "john" } }
    monkeypatch.setattr( mcp_module, "_get_cc_metadata", lambda: meta )
    monkeypatch.setattr( mcp_module, "_refuse_borrowed_identity", lambda verb: None )
    monkeypatch.setattr( mcp_module, "_get_server_url", lambda: "http://x" )
    monkeypatch.setattr( mcp_module, "_mcp_outbound_api_key", lambda: "k" )
    return meta


def test_the_tool_reads_the_identity_from_the_bridge( seat, sent ):
    _call_tool( headline="h", work_state="working", now={ "summary": "n" } )
    body = sent[ 0 ][ 4 ]
    assert ( body[ "session_id" ], body[ "stable_session_id" ], body[ "persona" ] ) == ( CURRENT, STABLE, "john" )
    assert body[ "project" ] == mcp_module.CANONICAL_PROJECT
    assert body[ "report" ] == { "headline": "h", "work_state": "working", "now": { "summary": "n" } }


def test_the_tool_takes_no_identity_argument():
    import inspect
    tool = mcp_module.publish_fleet_report
    names = set( inspect.signature( getattr( tool, "fn", tool ) ).parameters )
    assert names == { "headline", "work_state", "now", "just_finished", "up_next", "blocked_on", "depends_on" }


@pytest.mark.parametrize( "persona", [ None, { }, { "name": "" } ] )
def test_a_seat_with_no_persona_sends_nothing( seat, sent, persona ):
    seat[ "voice_persona" ] = persona
    assert _call_tool( headline="h", work_state="idle" )[ "reason" ] == "no_persona"
    assert sent == [ ]


def test_a_guessed_identity_sends_nothing( seat, sent, monkeypatch ):
    monkeypatch.setattr( mcp_module, "_refuse_borrowed_identity", lambda verb: { "status": "error", "verb": verb } )
    assert _call_tool( headline="h", work_state="idle" ) == { "status": "error", "verb": "publish_fleet_report" }
    assert sent == [ ]


@pytest.fixture
def bridge( tmp_path, monkeypatch ):
    path = tmp_path / "cc-1.json"
    path.write_text( json.dumps( { "session_id": CURRENT, "keep": 1 } ) )
    monkeypatch.setattr( session_bridge, "find_session_path_by_id", lambda sid: path if sid == CURRENT else None )
    return path


def test_the_flag_is_a_boolean_beside_what_the_bridge_already_holds( bridge ):
    assert tools.mark_fleet_report_tool( CURRENT ) is True
    assert json.loads( bridge.read_text() ) == { "session_id": CURRENT, "keep": 1, "fleet_report_tool": True }
    assert json.loads( bridge.read_text() )[ "fleet_report_tool" ] is True    # the readers test `is True`, and 1 == True


def test_a_marked_bridge_is_not_written_again( bridge, monkeypatch ):
    tools.mark_fleet_report_tool( CURRENT )
    monkeypatch.setattr( session_bridge, "atomic_write_json", lambda *a: pytest.fail( "wrote again" ) )
    assert tools.mark_fleet_report_tool( CURRENT ) is True


def test_no_bridge_means_no_file_is_made( bridge, tmp_path ):
    assert tools.mark_fleet_report_tool( "other" ) is False
    assert [ p.name for p in tmp_path.iterdir() ] == [ "cc-1.json" ]


def test_an_unreadable_bridge_answers_false( bridge ):
    bridge.write_text( "[ 1 ]" )
    assert tools.mark_fleet_report_tool( CURRENT ) is False


@pytest.mark.parametrize( "source, expected", [ ( "ppid", [ CURRENT ] ), ( mcp_module.SOURCE_CWD_FALLBACK, [ ] ) ] )
def test_the_watcher_marks_its_own_bridge_and_never_a_guessed_one( tmp_path, monkeypatch, source, expected ):
    path = tmp_path / "cc-1.json"
    path.write_text( "{}" )
    marked = [ ]
    monkeypatch.setattr( mcp_module, "clear_cached_session_id", lambda: None )
    monkeypatch.setattr( mcp_module, "_find_session_file", lambda: ( path, source ) )
    monkeypatch.setattr( mcp_module, "_read_session_file", lambda p: CURRENT )
    monkeypatch.setattr( mcp_module, "mark_fleet_report_tool", marked.append )
    monkeypatch.setattr( mcp_module.time, "sleep", lambda s: None )
    for name in ( "SESSION_ID", "SENDER_ID", "SESSION_ID_SOURCE" ):
        monkeypatch.setattr( mcp_module, name, getattr( mcp_module, name ) )
    mcp_module._watch_bridge_for_changes( max_iterations=1 )
    assert marked == expected
