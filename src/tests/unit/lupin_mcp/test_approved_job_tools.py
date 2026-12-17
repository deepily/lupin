"""
Tests for the seat-side approved-job tools, `request_job` and `job_request_status`.

Path translation runs against real git repositories. The doors are a scripted request function that
records every call. So a test can assert one request, its body, and that nothing slept or polled.
Nothing here reaches a network. The same tools against the real doors are in
`src/tests/unit/test_approved_job_tools_against_the_real_doors.py`.
"""
import inspect
import os
import subprocess

import pytest

import lupin_mcp.cosa_voice_mcp as cv
from lupin_cli.claude_code.hooks.lib import session_bridge as sb
from lupin_mcp import approved_job_tools as ajt

ACTOR     = "rachel 03ee1e4b"
RECIPIENT = "person@example.com"


def _git( cwd, *args ):
    subprocess.run( [ "git", "-C", str( cwd ), *args ], check=True, capture_output=True,
                    env={ **os.environ, "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@e", "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@e" } )


@pytest.fixture
def repos( tmp_path ):
    """A main checkout named lupin, plus a linked worktree with its own io/tmp file."""
    main = tmp_path / "lupin"
    ( main / "io" / "tmp" ).mkdir( parents=True )
    ( main / "io" / "tmp" / "x.md" ).write_text( "summary" )
    _git( main, "init", "-q" )
    _git( main, "commit", "-q", "--allow-empty", "-m", "first" )
    tree = main / ".claude" / "worktrees" / "seat-a"
    _git( main, "worktree", "add", "-q", "--detach", str( tree ) )
    ( tree / "io" / "tmp" ).mkdir( parents=True )
    ( tree / "io" / "tmp" / "y.md" ).write_text( "in a worktree" )
    return { "main": main, "tree": tree }


# ── path translation ────────────────────────────────────────────────────────

def test_a_file_in_a_main_checkout_becomes_scope_slash_relative( repos ):
    out = ajt.translate_host_path( str( repos[ "main" ] / "io" / "tmp" / "x.md" ) )
    assert out == { "status": "ok", "path": "lupin/io/tmp/x.md" }


def test_a_symlink_to_a_main_checkout_file_is_resolved_first( repos, tmp_path ):
    link = tmp_path / "link.md"
    link.symlink_to( repos[ "main" ] / "io" / "tmp" / "x.md" )
    assert ajt.translate_host_path( str( link ) )[ "path" ] == "lupin/io/tmp/x.md"


def test_a_relative_path_is_refused( repos ):
    assert ajt.translate_host_path( "io/tmp/x.md" )[ "reason" ] == "path_not_absolute"


def test_a_non_string_path_is_refused():
    assert ajt.translate_host_path( None )[ "reason" ] == "path_not_absolute"


def test_a_missing_file_is_refused_and_named( repos ):
    missing = str( repos[ "main" ] / "io" / "tmp" / "nope.md" )
    out = ajt.translate_host_path( missing )
    assert out[ "reason" ] == "file_not_found" and missing in out[ "detail" ]


def test_a_file_under_no_git_repository_is_refused( tmp_path ):
    loose = tmp_path / "loose.md"
    loose.write_text( "x" )
    assert ajt.translate_host_path( str( loose ), run_fn=lambda argv, cwd: None )[ "reason" ] == "outside_any_repo"


def test_a_file_inside_a_linked_worktree_is_refused_with_the_advice( repos ):
    out = ajt.translate_host_path( str( repos[ "tree" ] / "io" / "tmp" / "y.md" ) )
    assert out[ "reason" ] == "inside_a_worktree"
    assert "write it to the main checkout's io/tmp" in out[ "detail" ]


# ── request_job, against a scripted door ────────────────────────────────────

class Door:
    """One scripted answer; every call is recorded."""
    def __init__( self, answer ): self.answer, self.calls = answer, [ ]
    def request( self, method, path, base, key, json_body=None, **rest ):
        self.calls.append( ( method, path, base, key, json_body, rest ) )
        return self.answer


ASKED = { "card_id": "c1", "expires_at": "2026-12-04T20:01:00+00:00" }


def _ask( repos, door, options=None, recipient_fn=lambda: RECIPIENT, host_path=None ):
    host = host_path if host_path is not None else str( repos[ "main" ] / "io" / "tmp" / "x.md" )
    return ajt.request_job_impl( "http://s", "key", ACTOR, "podcast", host, options=options,
                                 request_fn=door.request, recipient_fn=recipient_fn )


def test_one_post_carries_kind_path_recipient_and_actor_and_returns_the_card( repos ):
    door = Door( ASKED )
    assert _ask( repos, door ) == { "status": "asked", "card_id": "c1", "expires_at": "2026-12-04T20:01:00+00:00" }
    assert door.calls == [ ( "POST", "/api/approved-jobs/ask", "http://s", "key",
                             { "kind": "podcast", "path": "lupin/io/tmp/x.md", "recipient": RECIPIENT, "actor": ACTOR }, { } ) ]


def test_options_ride_in_the_body_only_when_given( repos ):
    door = Door( ASKED )
    _ask( repos, door, options={ "script_type": "status_report" } )
    assert door.calls[ 0 ][ 4 ][ "options" ] == { "script_type": "status_report" }
    for empty in ( None, { } ):
        door = Door( ASKED )
        _ask( repos, door, options=empty )
        assert "options" not in door.calls[ 0 ][ 4 ]


def test_a_refused_path_makes_no_request( repos ):
    door = Door( ASKED )
    out  = _ask( repos, door, host_path=str( repos[ "tree" ] / "io" / "tmp" / "y.md" ) )
    assert out[ "reason" ] == "inside_a_worktree" and door.calls == [ ]


def test_a_scene_file_in_a_worktree_is_refused_for_the_explainer_kind_with_the_advice( repos ):
    scene = repos[ "tree" ] / "io" / "tmp" / "snooze.scenes.json"
    scene.write_text( "{}" )
    door = Door( ASKED )
    out  = ajt.request_job_impl( "http://s", "key", ACTOR, "process_explainer", str( scene ), request_fn=door.request, recipient_fn=lambda: RECIPIENT )
    assert ( out[ "reason" ], door.calls ) == ( "inside_a_worktree", [ ] )
    assert "write it to the main checkout's io/tmp" in out[ "detail" ]


def test_an_unset_recipient_is_no_recipient_and_makes_no_request( repos ):
    def unset(): raise ValueError( "No email: set LUPIN_DEV_EMAIL" )
    door = Door( ASKED )
    out  = _ask( repos, door, recipient_fn=unset )
    assert out[ "status" ] == "error" and out[ "reason" ] == "no_recipient" and "LUPIN_DEV_EMAIL" in out[ "detail" ]
    assert door.calls == [ ]


def test_the_default_recipient_is_resolve_target_user( repos, monkeypatch ):
    monkeypatch.setenv( "LUPIN_DEV_EMAIL", "dev@example.com" )
    door = Door( ASKED )
    ajt.request_job_impl( "http://s", "key", ACTOR, "podcast", str( repos[ "main" ] / "io" / "tmp" / "x.md" ), request_fn=door.request )
    assert door.calls[ 0 ][ 4 ][ "recipient" ] == "dev@example.com"


def test_a_refused_ask_reports_the_servers_code_and_its_stage( repos ):
    refused = { "status": "error", "http_status": 400, "detail": { "code": "unknown_kind", "message": "m" } }
    out     = _ask( repos, Door( refused ) )
    assert out == { **refused, "reason": "unknown_kind", "stage": "ask" }


def test_a_waiting_card_is_named_beside_the_code( repos ):
    refused = { "status": "error", "http_status": 409, "detail": { "code": "waiting_card", "message": "m", "card_id": "c0" } }
    out     = _ask( repos, Door( refused ) )
    assert ( out[ "reason" ], out[ "card_id" ], out[ "stage" ] ) == ( "waiting_card", "c0", "ask" )


def test_a_refusal_without_a_code_keeps_the_transports_reason( repos ):
    down = { "status": "error", "reason": "server_unreachable", "detail": "connection refused" }
    out  = _ask( repos, Door( down ) )
    assert out == { **down, "stage": "ask" } and "card_id" not in out


@pytest.mark.parametrize( "answer", [ { }, { "card_id": "c1" }, { "expires_at": "2026-12-04T20:01:00+00:00" }, { "card_id": "", "expires_at": "x" } ] )
def test_an_answer_without_a_card_and_an_expiry_is_malformed( repos, answer ):
    out = _ask( repos, Door( answer ) )
    assert ( out[ "reason" ], out[ "stage" ], out[ "answer" ] ) == ( "ask_answer_malformed", "ask", answer )


def test_the_ask_never_sleeps_and_makes_exactly_one_request( repos, monkeypatch ):
    def no_sleep( seconds ): raise AssertionError( f"request_job slept {seconds}s" )
    monkeypatch.setattr( "time.sleep", no_sleep )
    door = Door( ASKED )
    assert _ask( repos, door )[ "status" ] == "asked" and len( door.calls ) == 1


# ── job_request_status ──────────────────────────────────────────────────────

def test_the_status_is_one_get_returned_as_the_server_sent_it():
    body = { "card_id": "c1", "state": "refused", "code": "too_old", "extra": [ 1 ] }
    door = Door( body )
    assert ajt.job_request_status_impl( "http://s", "key", "c1", request_fn=door.request ) is body
    assert door.calls == [ ( "GET", "/api/approved-jobs/card/c1", "http://s", "key", None, { } ) ]


def test_the_card_id_stays_one_path_segment():
    door = Door( { } )
    ajt.job_request_status_impl( "http://s", "key", "../../tasks/x", request_fn=door.request )
    assert door.calls[ 0 ][ 1 ] == "/api/approved-jobs/card/..%2F..%2Ftasks%2Fx"


# ── the registered tools ────────────────────────────────────────────────────


@pytest.fixture
def stamped( monkeypatch ):
    """This process stamped as an honest seat, with the server address and key stubbed."""
    monkeypatch.setattr( cv, "_commons_persona_fields", lambda: { "persona_name": "rachel", "persona_icon": "x", "persona_color": "#0F0" } )
    monkeypatch.setattr( cv, "SESSION_ID", "03ee1e4b" )
    monkeypatch.setattr( cv, "_get_server_url", lambda: "http://stub:7999" )
    monkeypatch.setattr( cv, "_mcp_outbound_api_key", lambda: "ck_live_stub" )
    monkeypatch.setattr( cv, "SESSION_ID_SOURCE", sb.SOURCE_PPID )
    monkeypatch.setattr( cv, "_get_cc_metadata", lambda: { "stable_session_id": "" } )


def test_request_job_stamps_the_actor_and_passes_kind_path_and_options_through( stamped, monkeypatch ):
    captured, sentinel = { }, { "status": "asked" }
    monkeypatch.setattr( cv, "request_job_impl", lambda **kwargs: captured.update( kwargs ) or sentinel )
    assert cv.request_job.fn( kind="podcast", path="/abs/x.md", options={ "length": "short" } ) is sentinel
    assert captured == { "api_base_url": "http://stub:7999", "api_key": "ck_live_stub", "actor": "rachel 03ee1e4b",
                         "kind": "podcast", "host_path": "/abs/x.md", "options": { "length": "short" } }


def test_request_job_refuses_a_borrowed_identity_before_the_impl( stamped, monkeypatch ):
    monkeypatch.setattr( cv, "SESSION_ID_SOURCE", sb.SOURCE_CWD_FALLBACK )
    def sentinel( **kwargs ): raise AssertionError( "reached the impl while wearing a borrowed identity" )
    monkeypatch.setattr( cv, "request_job_impl", sentinel )
    assert cv.request_job.fn( kind="podcast", path="/abs/x.md" )[ "status" ] == "error"


def test_job_request_status_passes_the_card_id_and_returns_the_answer( stamped, monkeypatch ):
    captured, sentinel = { }, { "state": "waiting" }
    monkeypatch.setattr( cv, "job_request_status_impl", lambda **kwargs: captured.update( kwargs ) or sentinel )
    assert cv.job_request_status.fn( card_id="c1" ) is sentinel
    assert captured == { "api_base_url": "http://stub:7999", "api_key": "ck_live_stub", "card_id": "c1" }


def test_neither_tool_takes_an_actor_or_a_recipient():
    assert list( inspect.signature( cv.request_job.fn ).parameters ) == [ "kind", "path", "options" ]
    assert list( inspect.signature( cv.job_request_status.fn ).parameters ) == [ "card_id" ]


# ── the actor request_job stamps (moved here with the old podcast tool's deletion) ──


def test_the_actor_binds_to_the_stable_session_id_not_the_current_one( stamped, monkeypatch ):
    monkeypatch.setattr( cv, "_get_cc_metadata", lambda: { "stable_session_id": "03ee1e4b-8b4c-4349-b241-9560e294a2ce", "session_id": "ffffffff-0000" } )
    monkeypatch.setattr( cv, "SESSION_ID", "ffffffff" )   # the id after a clear
    captured = { }
    monkeypatch.setattr( cv, "request_job_impl", lambda **kwargs: captured.update( kwargs ) or { } )
    cv.request_job.fn( kind="podcast", path="/abs/x.md" )
    assert captured[ "actor" ] == "rachel 03ee1e4b"


def test_the_actor_is_the_same_before_and_after_a_clear( stamped, monkeypatch ):
    monkeypatch.setattr( cv, "_get_cc_metadata", lambda: { "stable_session_id": "03ee1e4b-8b4c-4349-b241-9560e294a2ce" } )
    before = cv._podcast_actor()
    monkeypatch.setattr( cv, "SESSION_ID", "c0ffee01" )   # a /clear gives the seat a new current id
    assert cv._podcast_actor() == before == "rachel 03ee1e4b"


def test_without_a_stable_id_the_actor_falls_back_to_the_current_session( stamped ):
    assert cv._podcast_actor() == "rachel 03ee1e4b"


def test_a_bridge_failure_falls_back_to_the_current_session( stamped, monkeypatch ):
    def broken(): raise RuntimeError( "no bridge" )
    monkeypatch.setattr( cv, "_get_cc_metadata", broken )
    monkeypatch.setattr( cv, "SESSION_ID", "c0ffee01" )
    assert cv._podcast_actor() == "rachel c0ffee01"
