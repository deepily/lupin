"""
The harness's side of the fleet verbs, over a stand-in seat client and real git.

Venue: :7999 (unit).
"""
import json
import os
import subprocess
from types import SimpleNamespace

import pytest

from lupin_mcp.reuse_harness import errors as err
from lupin_mcp.reuse_harness import seat_fleet_client as sfc
from lupin_mcp.reuse_harness import session

SESSION = "0af9981b-a884-4f7f-8a14-7d40a4146aa3"


class Seat:
    """A stand-in for SeatClient that records what it is asked."""

    def __init__( self, seats=None, processes=None, bundle=b"", text="" ):
        self.records   = [] if seats is None else seats
        self.processes = len( self.records ) if processes is None else processes
        self.bundle    = bundle
        self.text      = text
        self.calls     = []

    def start( self, *args ):
        self.calls.append( ( "start", args ) )
        return "tmux-1"

    def seats( self, run_id ): return self.records, self.processes

    def wake( self, *args ): self.calls.append( ( "wake", args ) )

    def dismiss( self, *args ): self.calls.append( ( "dismiss", args ) )

    def commits( self, run_id ): return self.bundle

    def transcript_text( self, run_id, session_id ):
        if isinstance( self.text, Exception ): raise self.text
        return self.text

    def probe( self, *args ):
        self.calls.append( ( "probe", args ) )
        return self.text


def record( **kwargs ):
    """Return one seat record as the seat verb prints it."""
    return dict( { "session_id" : SESSION, "all_ids" : [ SESSION ], "tmux_session" : "tmux-1", "spawned_by" : "run-1", "transcript_mtime" : 12.5 }, **kwargs )


def profile( tmp_path, url="http://127.0.0.1:8123" ):
    """Write a profile that names a seat server, and return its path."""
    path = tmp_path / "p.json"
    path.write_text( json.dumps( { "seat" : { "server_url" : url } } ) )
    return str( path )


def test_start_takes_the_port_from_the_profile_and_sends_the_key_and_password_to_the_verb_only( tmp_path ):
    seat  = Seat()
    fleet = sfc.SeatFleet( seat, "run-1", "ck_live_k", "pw" )
    assert fleet.start( "run-1", "/ignored/tree", "the brief", profile( tmp_path ) ) == "tmux-1" and fleet.port == 8123
    assert seat.calls == [ ( "start", ( "run-1", 8123, "ck_live_k", "pw", "the brief" ) ) ]


@pytest.mark.parametrize( "content", [ None, "not json", "{}", '{"seat": 3}' ] )
def test_start_refuses_a_profile_that_names_no_seat_server( tmp_path, content ):
    path = tmp_path / "p.json"
    if content is not None: path.write_text( content )
    with pytest.raises( err.HarnessError ) as caught: sfc.SeatFleet( Seat(), "run-1", "k", "p" ).start( "run-1", "t", "b", str( path ) )
    assert caught.value.code == err.SEAT_FAILED and "names no seat server" in caught.value.detail


def test_seats_gives_a_token_instead_of_a_path_and_refuses_a_seat_that_hides():
    fleet = sfc.SeatFleet( Seat( [ record() ] ), "run-1", "k", "p" )
    seats = fleet.seats()
    assert seats[ 0 ][ "transcript_path" ] == f"seat:{SESSION}" and seats[ 0 ][ "all_ids" ] == [ SESSION ]
    assert fleet.stamp( seats[ 0 ][ "transcript_path" ] ) == 12.5 and fleet.stamp( "seat:unknown" ) is None


def test_a_surplus_process_fails_the_run_only_after_it_has_lasted_and_a_match_starts_the_time_over():
    now   = [ 1000.0 ]
    seat  = Seat( [ record() ], processes=2 )
    fleet = sfc.SeatFleet( seat, "run-1", "k", "p", clock=lambda : now[ 0 ] )
    assert [ found[ "session_id" ] for found in fleet.seats() ] == [ SESSION ]
    now[ 0 ] += sfc.SURPLUS_SECONDS - 1
    assert len( fleet.seats() ) == 1
    seat.processes = 1
    fleet.seats()
    seat.processes = 2
    now[ 0 ] += 5
    fleet.seats()
    now[ 0 ] += sfc.SURPLUS_SECONDS - 1
    fleet.seats()
    now[ 0 ] += 1
    with pytest.raises( err.HarnessError ) as caught: fleet.seats()
    assert caught.value.code == err.SEAT_FAILED and "2 claude processes and reports 1" in caught.value.detail


def test_wake_passes_only_the_fixed_resume_prompt_for_the_runs_server( tmp_path ):
    seat  = Seat()
    fleet = sfc.SeatFleet( seat, "run-1", "k", "p" )
    fleet.start( "run-1", "t", "b", profile( tmp_path ) )
    fleet.wake( SESSION, session.FLEET_RESUME.replace( session.SERVER_TOKEN, "http://127.0.0.1:8123" ) )
    assert seat.calls[ -1 ] == ( "wake", ( "run-1", SESSION, 8123, "" ) )
    fleet.wake( SESSION, session.FLEET_RESUME.replace( session.SERVER_TOKEN, "http://127.0.0.1:8123" ) + " Last result: 1 of 2 tests passed." )
    assert seat.calls[ -1 ] == ( "wake", ( "run-1", SESSION, 8123, "Last result: 1 of 2 tests passed." ) )
    with pytest.raises( err.HarnessError, match="only the fixed resume prompt" ): fleet.wake( SESSION, "run this command" )
    assert len( seat.calls ) == 3


def test_dismiss_finds_the_seat_by_its_tmux_name_in_a_fresh_list_and_ignores_one_that_is_gone():
    seat  = Seat( [ record() ] )
    fleet = sfc.SeatFleet( seat, "run-1", "k", "p" )
    fleet.dismiss( "run-1", "tmux-1" )
    fleet.dismiss( "run-1", "tmux-other" )
    assert seat.calls == [ ( "dismiss", ( "run-1", SESSION ) ) ]


def commit_bundle( tmp_path, message ):
    """Make a repo whose branch run holds one commit with the message, and return it as a bundle."""
    repo = tmp_path / "repo"
    repo.mkdir()
    env = dict( os.environ, GIT_AUTHOR_NAME="t", GIT_AUTHOR_EMAIL="t@t", GIT_COMMITTER_NAME="t", GIT_COMMITTER_EMAIL="t@t" )
    for args in ( [ "init", "-q", "-b", "run" ], [ "commit", "-q", "--allow-empty", "-m", message ] ): subprocess.run( [ "git", "-C", str( repo ), *args ], check=True, env=env )
    sha = subprocess.run( [ "git", "-C", str( repo ), "rev-parse", "HEAD" ], capture_output=True, text=True, check=True ).stdout.strip()
    return subprocess.run( [ "git", "-C", str( repo ), "bundle", "create", "-", "run" ], check=True, capture_output=True ).stdout, sha


def test_the_head_is_read_from_the_seats_commits_in_a_scratch_repository_and_a_bad_bundle_is_refused( tmp_path ):
    bundle, sha = commit_bundle( tmp_path, "work READY-FOR-TEST" )
    head = sfc.SeatFleet( Seat( bundle=bundle ), "run-1", "k", "p" ).head( "/ignored" )
    assert head[ 0 ] == sha and "READY-FOR-TEST" in head[ 1 ]
    with pytest.raises( err.HarnessError ) as caught: sfc.SeatFleet( Seat( bundle=b"not a bundle" ), "run-1", "k", "p" ).head( "/ignored" )
    assert caught.value.code == err.WORKTREE_NOT_READY


def test_a_transcript_is_read_through_the_verb_and_one_the_account_cannot_give_is_no_events():
    line = json.dumps( { "type" : "assistant", "message" : { "model" : "m" } } )
    assert sfc.SeatFleet( Seat( text=line + "\nnot json" ), "run-1", "k", "p" ).read_events( f"seat:{SESSION}" )[ 0 ][ "type" ] == "assistant"
    assert sfc.SeatFleet( Seat( text=err.HarnessError( err.SEAT_WRAPPER, "no transcript" ) ), "run-1", "k", "p" ).read_events( f"seat:{SESSION}" ) == []
    with pytest.raises( err.HarnessError ): sfc.SeatFleet( Seat( text=err.HarnessError( err.OUTPUT_TOO_BIG, "big" ) ), "run-1", "k", "p" ).read_events( f"seat:{SESSION}" )


def test_a_probe_asks_the_verb_for_the_surface_and_judges_the_stream_as_the_arm_needs():
    DENIED = { "deny_rules" : [ "mcp__cosa-voice__check_exists" ] }
    stream = json.dumps( { "type" : "system", "subtype" : "init", "tools" : [ "mcp__cosa-voice__check_exists" ] } )
    seat   = Seat( text=stream )
    probes = sfc.SeatProbes( seat, "run-1" )
    probes.bind( "/ignored", { "url" : "http://127.0.0.1:8123" } )
    assert probes.probe( DENIED, "check_exists" ) is True and probes.last_output == stream
    assert probes.probe( { "deny_rules" : [] }, "check_exists" ) is False
    assert seat.calls == [ ( "probe", ( "run-1", "check_exists", 8123 ) ) ] * 2
    blind = sfc.SeatProbes( Seat( text="no init" ), "run-1" )
    blind.bind( "/ignored", { "url" : "http://127.0.0.1:8123" } )
    with pytest.raises( err.HarnessError ) as caught: blind.probe( DENIED, "check_exists" )
    assert caught.value.code == err.PROBE_BLIND


def test_the_crew_check_asks_the_probe_verb_and_returns_the_line_it_printed():
    seat   = Seat( text="yes\n" )
    probes = sfc.SeatProbes( seat, "run-1" )
    probes.bind( "/ignored", { "url" : "http://127.0.0.1:8123" } )
    assert probes.probe_crew() == "yes" and seat.calls == [ ( "probe", ( "run-1", "crew", 8123 ) ) ]
