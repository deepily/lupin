"""
The seat side of the fleet verbs, over real files and modes, with stand-in programs.

Nothing is started and no account is used. Venue: :7999 (unit).
"""
import io
import json
import os
import re
import subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest

from lupin_mcp import run_profile
from lupin_mcp.reuse_harness import arms
from lupin_mcp.reuse_harness import errors as err
from lupin_mcp.reuse_harness import seat_fleet as fleet
from lupin_mcp.reuse_harness import seat_fleet_client
from lupin_mcp.reuse_harness import session

SESSION = "0af9981b-a884-4f7f-8a14-7d40a4146aa3"
CHILD   = "1bf9981b-a884-4f7f-8a14-7d40a4146aa3"
KEY     = "ck_live_" + "k" * 40
SIGNIN = "p" * 30
ME      = os.getuid()


@pytest.fixture
def world( tmp_path, monkeypatch ):
    """A profile folder, run tree, seat files and profile, all owned by this user as the admin."""
    monkeypatch.setattr( fleet, "ROOT_UID", ME )
    monkeypatch.setattr( fleet.check_fixed_file, "__defaults__", ( ME + 1, ) )
    root = tmp_path / "profiles"
    root.mkdir( mode=0o755 )
    home = tmp_path / "home"
    tree = home / "runs" / "run-1" / "tree"
    tree.mkdir( parents=True )
    settings = tmp_path / "seat-settings.json"
    mcp      = tmp_path / "seat-mcp.json"
    settings.write_text( json.dumps( { "hooks" : { "SessionStart" : [ { "hooks" : [ { "type" : "command", "command" : "true" } ] } ] } } ) )
    mcp.write_text( json.dumps( { "mcpServers" : { "cosa-voice" : { "env" : { "LUPIN_CONFIG_MGR_CLI_ARGS" : "config_block_id=Seat" } } } } ) )
    run_profile.write_run_profile( str( root / "run-1.json" ), "run-1", str( tree ), "model-x", [ "mcp__cosa-voice__check_exists" ], True,
                                   seat={ "settings_file" : str( settings ), "mcp_file" : str( mcp ), "setting_sources" : [ "project", "local" ], "server_url" : "http://127.0.0.1:8123" } )
    for path in ( root, settings, mcp, tmp_path, root / "run-1.json" ): os.chmod( path, 0o755 if path.is_dir() else 0o644 )
    return SimpleNamespace( root=root, home=home, tree=tree, settings=settings, mcp=mcp, tmp=tmp_path )


def spawned( status="spawned" ):
    """Return a spawner stand-in that records its call and answers with one seat."""
    calls = []

    def spawn( *args, **kwargs ):
        calls.append( ( args, kwargs ) )
        return { "spawned" : [ { "status" : status, "session_name" : "tmux-run-1", "reason" : "boom\x01" } ] }

    spawn.calls = calls
    return spawn


def start_in( world, text, **kwargs ):
    """Call start with the stand-ins and return the bytes it wrote."""
    sink = io.BytesIO()
    kwargs.setdefault( "spawn", spawned() )
    kwargs.setdefault( "check", lambda : None )
    kwargs.setdefault( "in_slice", lambda name, runner : None )
    kwargs.setdefault( "manager", lambda : None )
    kwargs.setdefault( "free", lambda path : SimpleNamespace( free=fleet.MIN_FREE_BYTES ) )
    fleet.start( "run-1", "8123", io.BytesIO( text.encode() ), sink, home=world.home, root=world.root, **kwargs )
    return sink.getvalue()


def test_start_writes_the_key_and_the_credentials_privately_and_spawns_the_first_seat_under_the_profile( world, monkeypatch ):
    monkeypatch.setenv( "LUPIN_ROOT", "/checkout" )
    monkeypatch.delenv( "LUPIN_CONFIG_FILE", raising=False )       # a seat's shell carries it as an empty string
    spawn = spawned()
    assert start_in( world, f"{KEY}\n{SIGNIN}\nthe brief\n", spawn=spawn ) == b"tmux-run-1\n"
    folder = world.home / "runs" / "run-1"
    assert ( folder / "key" ).read_text() == KEY and oct( ( folder / "key" ).stat().st_mode & 0o777 ) == "0o600"
    config = ( folder / "config" ).read_text()
    assert oct( ( folder / "config" ).stat().st_mode & 0o777 ) == "0o600" and f"password = {SIGNIN}" in config and "api_url = http://127.0.0.1:8123" in config
    assert [ line for line in config.splitlines() if line.startswith( "[" ) ] == [ "[lupin]", "[tree]", "[owner]", "[environments]", "[local]" ]
    assert "LUPIN_CONFIG_FILE" not in os.environ
    args, kwargs = spawn.calls[ 0 ]
    assert args == ( 1, "the brief\n", "run-1" ) and kwargs[ "role" ] == "manager" and kwargs[ "run_profile" ] == str( world.root / "run-1.json" )
    assert kwargs[ "seat_tree" ] == str( world.tree ) and kwargs[ "script_path" ] == f"/checkout/{fleet.LAUNCHER}"
    assert KEY not in repr( spawn.calls ) and SIGNIN not in repr( spawn.calls )
    assert callable( kwargs[ "runner" ] )


@pytest.mark.parametrize( "text", [
    "bad-key\n" + SIGNIN + "\nbrief", KEY + "\nshort\nbrief", KEY + "\n" + SIGNIN + "\n", KEY + "\n" + SIGNIN + "\n   \n",
    KEY + "\n" + SIGNIN + "\nbr\0ief", KEY + "\n" + SIGNIN + "\n" + "x" * ( fleet.BRIEF_BYTES + 1 ) ] )
def test_start_refuses_a_key_a_password_or_a_brief_of_the_wrong_shape( world, text ):
    with pytest.raises( fleet.Refused, match="not in the shape" ): start_in( world, text )
    assert not ( world.home / "runs" / "run-1" / "key" ).exists()


def test_start_refuses_a_port_that_is_not_the_profiles_a_full_disk_a_missing_tree_a_second_seat_and_a_second_start( world ):
    good = f"{KEY}\n{SIGNIN}\nbrief"
    with pytest.raises( fleet.Refused, match="not the profile's server" ): fleet.start( "run-1", "9", io.BytesIO( good.encode() ), io.BytesIO(), home=world.home, root=world.root, check=lambda : None )
    with pytest.raises( fleet.Refused, match="too little room" ): start_in( world, good, free=lambda path : SimpleNamespace( free=1 ) )
    with pytest.raises( fleet.Refused, match="no tree, or already has a seat" ): start_in( world, good, spawn=spawned() ) if False else fleet.start(
        "run-1", "8123", io.BytesIO( good.encode() ), io.BytesIO(), home=world.home / "elsewhere", root=world.root, check=lambda : None, free=lambda p : SimpleNamespace( free=fleet.MIN_FREE_BYTES ) )
    start_in( world, good )
    with pytest.raises( FileExistsError ): start_in( world, good )


def test_start_refuses_a_run_that_already_has_a_live_seat( world, monkeypatch ):
    monkeypatch.setattr( fleet, "seat_records", lambda run_id : [ { "x" : 1 } ] )
    with pytest.raises( fleet.Refused, match="already has a seat" ): start_in( world, f"{KEY}\n{SIGNIN}\nbrief" )


def test_start_reports_a_spawner_that_refuses_or_a_seat_that_did_not_launch( world, monkeypatch ):
    def refuse( *args, **kwargs ): raise ValueError( "cap" )

    with pytest.raises( fleet.Refused, match="the spawner refused: cap" ): start_in( world, f"{KEY}\n{SIGNIN}\nbrief", spawn=refuse )
    ( world.home / "runs" / "run-1" / "key" ).unlink()
    ( world.home / "runs" / "run-1" / "config" ).unlink()
    with pytest.raises( fleet.Refused, match="did not launch: boom\\?" ): start_in( world, f"{KEY}\n{SIGNIN}\nbrief", spawn=spawned( "failed" ) )


def test_start_trusts_its_own_tree_and_no_other_before_it_spawns( world ):
    config = world.home / ".claude.json"
    config.write_text( json.dumps( { "userID" : "u", "projects" : { "/other" : { "allowedTools" : [ "x" ] }, str( world.tree ) : { "allowedTools" : [ "y" ] } } } ) )
    os.chmod( config, 0o640 )
    seen = []

    def spawn( *args, **kwargs ):
        seen.append( json.loads( config.read_text() ) )
        return spawned()( *args, **kwargs )

    start_in( world, f"{KEY}\n{SIGNIN}\nbrief", spawn=spawn )
    assert seen == [ { "userID" : "u", "projects" : { "/other" : { "allowedTools" : [ "x" ] }, str( world.tree ) : { "allowedTools" : [ "y" ], "hasTrustDialogAccepted" : True } } } ]
    assert oct( config.stat().st_mode & 0o777 ) == "0o640"


def test_the_trust_mark_makes_a_private_file_when_there_is_none( tmp_path ):
    fleet.trust_tree( tmp_path, tmp_path / "tree" )
    config = tmp_path / ".claude.json"
    assert json.loads( config.read_text() ) == { "projects" : { str( tmp_path / "tree" ) : { "hasTrustDialogAccepted" : True } } }
    assert oct( config.stat().st_mode & 0o777 ) == "0o600"


@pytest.mark.parametrize( "old", [ None, 0o600 ] )
def test_the_trust_mark_is_never_written_to_a_file_others_can_read( tmp_path, monkeypatch, old ):
    config = tmp_path / ".claude.json"
    if old is not None:
        config.write_text( "{}" )
        os.chmod( config, old )
    moved = []
    real  = Path.replace

    def replace( source, target ):
        moved.append( source.stat().st_mode & 0o777 )
        return real( source, target )

    monkeypatch.setattr( Path, "replace", replace )
    mask = os.umask( 0 )
    try: fleet.trust_tree( tmp_path, tmp_path / "tree" )
    finally: os.umask( mask )
    assert moved == [ 0o600 ] and config.stat().st_mode & 0o777 == 0o600


@pytest.mark.parametrize( "content", [ "not json", "[]", '{"projects": []}', '{"projects": {"TREE": 3}}' ] )
def test_the_trust_mark_refuses_a_file_it_cannot_read_and_leaves_it( world, content ):
    config = world.home / ".claude.json"
    config.write_text( content.replace( "TREE", str( world.tree ) ) )
    before = config.read_text()
    with pytest.raises( fleet.Refused, match="was not trusted" ): start_in( world, f"{KEY}\n{SIGNIN}\nbrief" )
    assert config.read_text() == before and not ( world.home / "runs" / "run-1" / "key" ).exists()


# ---- the files nobody the seat controls may change ----

def test_a_fixed_file_is_a_plain_file_in_a_chain_the_seat_cannot_write( tmp_path, monkeypatch ):
    monkeypatch.setattr( fleet.check_fixed_file, "__defaults__", ( ME + 1, ) )
    folder = tmp_path / "f"
    folder.mkdir( mode=0o755 )
    plain = folder / "a"
    plain.write_text( "x" )
    os.chmod( plain, 0o644 )
    assert fleet.check_fixed_file( plain, None ) == plain
    assert fleet.check_fixed_file( plain, ME ) == plain
    with pytest.raises( fleet.Refused, match="not owned by uid" ): fleet.check_fixed_file( plain, ME + 5 )
    os.chmod( folder, 0o775 )
    with pytest.raises( fleet.Refused, match="can be changed by the seat" ): fleet.check_fixed_file( plain, None )
    os.chmod( folder, 0o755 )
    os.chmod( plain, 0o666 )
    with pytest.raises( fleet.Refused, match="can be changed by the seat" ): fleet.check_fixed_file( plain, None )
    link = folder / "link"
    link.symlink_to( plain )
    with pytest.raises( fleet.Refused, match="without links" ): fleet.check_fixed_file( link, None )
    with pytest.raises( fleet.Refused, match="can be changed by the seat" ): fleet.check_fixed_file( plain, None, own_uid=ME )
    os.chmod( plain, 0o644 )
    with pytest.raises( fleet.Refused, match="can be changed by the seat" ): fleet.check_fixed_file( plain, None, own_uid=ME )
    with pytest.raises( fleet.Refused, match="not a regular file" ): fleet.check_fixed_file( folder, None )


def test_the_claude_program_must_match_the_recorded_hash( tmp_path, monkeypatch ):
    import hashlib
    monkeypatch.setattr( fleet.check_fixed_file, "__defaults__", ( ME + 1, ) )
    monkeypatch.setattr( fleet, "ROOT_UID", ME )
    program = tmp_path / "claude"
    program.write_bytes( b"binary" )
    record = tmp_path / "claude.sha256"
    record.write_text( hashlib.sha256( b"binary" ).hexdigest() + "  claude\n" )
    for path in ( program, record ): os.chmod( path, 0o644 )
    os.chmod( tmp_path, 0o755 )
    assert fleet.check_claude( program, record ) == program
    record.write_text( "0" * 64 )
    with pytest.raises( fleet.Refused, match="not the one that was installed" ): fleet.check_claude( program, record )


# ---- the profile ----

def test_the_profile_is_read_from_the_folder_the_seat_cannot_write( world, monkeypatch ):
    profile = fleet.read_profile( "run-1", world.root )
    assert profile[ "run_id" ] == "run-1" and profile[ "seat" ][ "server_url" ] == "http://127.0.0.1:8123"
    ( world.root / "run-2.json" ).write_text( ( world.root / "run-1.json" ).read_text() )
    os.chmod( world.root / "run-2.json", 0o644 )
    with pytest.raises( fleet.Refused, match="is not the profile of run run-2" ): fleet.read_profile( "run-2", world.root )
    ( world.root / "run-3.json" ).write_text( "{}" )
    os.chmod( world.root / "run-3.json", 0o644 )
    with pytest.raises( fleet.Refused, match="cannot be honoured" ): fleet.read_profile( "run-3", world.root )
    with pytest.raises( OSError ): fleet.read_profile( "run-9", world.root )
    monkeypatch.setattr( fleet, "ROOT_UID", ME + 7 )
    with pytest.raises( fleet.Refused, match="not owned by uid" ): fleet.read_profile( "run-1", world.root )


def test_a_profile_with_no_seat_object_is_refused( world ):
    run_profile.write_run_profile( str( world.root / "run-4.json" ), "run-4", str( world.tree ), "m", [], True )
    os.chmod( world.root / "run-4.json", 0o644 )
    with pytest.raises( fleet.Refused, match="with a seat" ): fleet.read_profile( "run-4", world.root )


# ---- what the seat reports is a claim ----

def bridge( name, **data ):
    """Make one bridge index entry as session_bridge gives it."""
    ids = data.pop( "ids", [ SESSION ] )
    return ( Path( name ), data, ids )


def test_a_seat_counts_only_with_a_living_process_of_the_seat_uid_and_its_text_is_cut( tmp_path ):
    transcript = tmp_path / "t.jsonl"
    transcript.write_text( "x" )
    index = [
        bridge( "cc-11.json", tmux_session="tmux-run-1", spawned_by="run-1", role="manager", voice_persona={ "name" : "Rio\x1b[31m" + "x" * 100 }, transcript_path=str( transcript ) ),
        bridge( "cc-12.json", tmux_session="tmux-child", spawned_by=SESSION, role="implementer", ids=[ CHILD, "not-an-id", 7 ], transcript_path="/gone" ),
        bridge( "cc-13.json", tmux_session="hidden", spawned_by="run-1", ids=[ "bad" ] ),
        bridge( "cc-14.json", tmux_session="bad name!", spawned_by="run-1" ),
        bridge( "cc-15.json", tmux_session=7, spawned_by="run-1" ),
        bridge( "cc-16.json", tmux_session="dead-one", spawned_by="run-1" ),
        bridge( "listener-17.json", tmux_session="not-a-bridge", spawned_by="run-1" ),
        bridge( "cc-18.json", tmux_session="other-run", spawned_by="run-77" ) ]
    seats = fleet.seat_records( "run-1", bridges=lambda : index, alive=lambda pid : pid != "16", stamp=os.stat )
    assert [ seat[ "tmux_session" ] for seat in seats ] == [ "tmux-run-1", "tmux-child" ]
    first, second = seats
    assert first[ "persona" ] == "Rio?[31m" + "x" * 56 and len( first[ "persona" ] ) == fleet.TEXT_LIMIT and "transcript_path" not in first
    assert first[ "transcript_mtime" ] == transcript.stat().st_mtime and second[ "transcript_mtime" ] is None and second[ "all_ids" ] == [ CHILD ]
    assert fleet.seat_records( "run-1", bridges=lambda : [ bridge( "cc-1.json", tmux_session="t", spawned_by="run-1", transcript_path=None ) ], alive=lambda pid : True )[ 0 ][ "transcript_mtime" ] is None


def test_the_process_table_not_the_record_says_who_is_alive_and_how_many_claude_processes_there_are( tmp_path ):
    def proc( pid, uid, state, comm ):
        folder = tmp_path / str( pid )
        folder.mkdir()
        ( folder / "status" ).write_text( f"Name:\t{comm}\nState:\t{state}\nUid:\t{uid}\t{uid}\t{uid}\t{uid}\n" )
        if comm: ( folder / "comm" ).write_text( comm + "\n" )

    proc( 5, 2001, "S (sleeping)", "claude" )
    proc( 6, 2001, "Z (zombie)", "claude" )
    proc( 7, 1000, "S (sleeping)", "claude" )
    proc( 8, 2001, "S (sleeping)", "bash" )
    proc( 9, 2001, "S (sleeping)", "" )
    ( tmp_path / "self" ).mkdir()
    assert [ fleet.process_alive( pid, 2001, tmp_path ) for pid in ( 5, 6, 7, 99 ) ] == [ True, False, False, False ]
    assert fleet.claude_processes( 2001, tmp_path ) == 1


def test_a_seats_search_tool_is_left_out_and_an_extra_seat_calling_itself_ugrep_still_fails( tmp_path ):
    def proc( pid, ppid, argv0, comm="claude" ):
        folder = tmp_path / str( pid )
        folder.mkdir()
        ( folder / "status" ).write_text( f"State:\tS (sleeping)\nPPid:\t{ppid}\nUid:\t2001\t2001\t2001\t2001\n" )
        ( folder / "comm" ).write_text( comm + "\n" )
        ( folder / "cmdline" ).write_bytes( argv0.encode() + b"\0-v\0x\0" )

    proc( 5, 1, "/usr/local/lib/reuse-seat/bin/claude" )
    proc( 20, 5, "/bin/bash", comm="bash" )
    for pid, argv0 in ( ( 10, "ugrep" ), ( 11, "bfs" ), ( 12, "rg" ) ): proc( pid, 20, argv0 )
    count = lambda : fleet.claude_processes( 2001, tmp_path, seat_pids={ 5 } )
    assert count() == 1
    proc( 30, 20, "claude" )                                       # under a seat, but not a search tool
    assert count() == 2
    proc( 40, 1, "ugrep" )                                         # a search tool's name, but under no recorded seat
    assert count() == 3
    ticks = iter( ( 0.0, seat_fleet_client.SURPLUS_SECONDS ) )
    seat  = type( "Seat", (), { "seats" : lambda self, run_id : ( [ { "session_id" : SESSION } ], count() ) } )()
    port  = seat_fleet_client.SeatFleet( seat, "run-1", "k", "p", clock=lambda : next( ticks ) )
    port.seats()
    with pytest.raises( err.HarnessError, match="reports 1 seats" ): port.seats()


def test_a_seat_is_found_only_among_the_runs_live_seats():
    index = [ bridge( "cc-1.json", tmux_session="t", spawned_by="run-1" ) ]
    assert fleet.seat_of( "run-1", SESSION, bridges=lambda : index, alive=lambda pid : True )[ "tmux_session" ] == "t"
    with pytest.raises( fleet.Refused, match="no live seat" ): fleet.seat_of( "run-1", CHILD, bridges=lambda : index, alive=lambda pid : True )
    with pytest.raises( fleet.Refused, match="no live seat" ): fleet.seat_of( "run-1", SESSION, bridges=lambda : index, alive=lambda pid : False )


# ---- seats, wake, dismiss ----

def test_seats_prints_the_records_and_the_process_count( monkeypatch ):
    asked = []
    monkeypatch.setattr( fleet, "claude_processes", lambda seat_pids : asked.append( seat_pids ) or 3 )
    sink = io.BytesIO()
    fleet.list_seats( "run-1", io.BytesIO(), sink, bridges=lambda : [ bridge( "cc-1.json", tmux_session="t", spawned_by="run-1" ) ], alive=lambda pid : True )
    answer = json.loads( sink.getvalue() )
    assert answer[ "claude_processes" ] == 3 and answer[ "seats" ][ 0 ][ "session_id" ] == SESSION
    assert asked == [ { 1 } ]


def test_wake_types_the_fixed_prompt_for_this_runs_server_with_the_result_as_plain_text_after_it():
    typed = []
    index = [ bridge( "cc-1.json", tmux_session="t", spawned_by="run-1" ) ]
    fleet.wake( "run-1", SESSION, "8123", io.BytesIO( b"Last result:\n1 of 2\x03\x1b[A passed." ), io.BytesIO(), inject=lambda *args, **kwargs : typed.append( ( args, kwargs ) ), bridges=lambda : index, alive=lambda pid : True )
    assert typed == [ ( ( SESSION, session.FLEET_RESUME.replace( session.SERVER_TOKEN, "http://127.0.0.1:8123" ) + " Last result: 1 of 2[A passed." ), { "wrap" : False } ) ]
    fleet.wake( "run-1", SESSION, "8123", io.BytesIO(), io.BytesIO(), inject=lambda *args, **kwargs : typed.append( ( args, kwargs ) ), bridges=lambda : index, alive=lambda pid : True )
    assert typed[ 1 ][ 0 ][ 1 ] == session.FLEET_RESUME.replace( session.SERVER_TOKEN, "http://127.0.0.1:8123" )
    with pytest.raises( fleet.Refused ): fleet.wake( "run-1", CHILD, "8123", io.BytesIO(), io.BytesIO(), inject=typed.append, bridges=lambda : index, alive=lambda pid : True )
    assert len( typed ) == 2


@pytest.mark.parametrize( "status, ok", [ ( "killed", True ), ( "already_gone", True ), ( "failed", False ) ] )
def test_dismiss_goes_through_the_spawners_manifest_and_wants_the_seat_killed_or_gone( status, ok ):
    seen = []

    def reap( parent, **kwargs ):
        seen.append( ( parent, kwargs ) )
        return { "dismissed" : [ { "session_name" : "t", "status" : status }, { "session_name" : "other", "status" : "killed" } ] }

    index = [ bridge( "cc-1.json", tmux_session="t", spawned_by="run-1" ) ]
    call = lambda : fleet.dismiss( "run-1", SESSION, io.BytesIO(), io.BytesIO(), reap=reap, bridges=lambda : index, alive=lambda pid : True )
    if ok: call()
    else:
        with pytest.raises( fleet.Refused, match="was not dismissed" ): call()
    assert seen[ 0 ][ 0 ] == "run-1" and seen[ 0 ][ 1 ][ "session_names" ] == [ "t" ] and seen[ 0 ][ 1 ][ "force_kill" ] is True and seen[ 0 ][ 1 ][ "write_memento" ] is False


def test_dismiss_refuses_a_reap_that_names_no_such_seat():
    index = [ bridge( "cc-1.json", tmux_session="t", spawned_by="run-1" ) ]
    with pytest.raises( fleet.Refused, match="was not dismissed" ):
        fleet.dismiss( "run-1", SESSION, io.BytesIO(), io.BytesIO(), reap=lambda parent, **kwargs : { "dismissed" : [] }, bridges=lambda : index, alive=lambda pid : True )


# ---- probe ----

def test_probe_runs_the_fixed_prompt_under_the_profiles_rules_with_hooks_off_and_no_key( world, tmp_path ):
    seen = []

    def run( argv, **kwargs ):
        seen.append( ( argv, kwargs ) )
        return SimpleNamespace( stdout=b"stream" )

    sink = io.BytesIO()
    fleet.probe( "run-1", "check_exists", "8123", io.BytesIO(), sink, run=run, check=lambda : Path( "/root-owned/claude" ), root=world.root, home="/h" )
    argv, kwargs = seen[ 0 ]
    assert sink.getvalue() == b"stream" and argv[ :2 ] == [ "/root-owned/claude", "-p" ]
    assert argv[ 2 ].startswith( f'{session.PROBE_PROMPTS[ "check_exists" ].split( session.PROBE_NEED )[ 0 ]}{session.PROBE_NEED} (check ' )
    settings = json.loads( argv[ argv.index( "--settings" ) + 1 ] )
    assert settings[ "disableAllHooks" ] is True and "mcp__cosa-voice__check_exists" in settings[ "permissions" ][ "deny" ] and "Agent" in settings[ "permissions" ][ "deny" ]
    assert argv[ argv.index( "--setting-sources" ) + 1 ] == "project,local" and argv[ argv.index( "--mcp-config" ) + 1 ] == str( world.mcp ) and "--strict-mcp-config" in argv
    assert argv[ argv.index( "--model" ) + 1 ] == "model-x" and "--no-session-persistence" in argv
    assert kwargs[ "env" ][ "HOME" ] == "/h" and kwargs[ "env" ][ run_profile.RUN_PROFILE_ENV ] == str( world.root / "run-1.json" ) and kwargs[ "cwd" ] == str( world.tree )
    assert "ck_live" not in repr( kwargs ) and kwargs[ "env" ][ "PATH" ].startswith( str( fleet.FOLDER ) )
    assert kwargs[ "env" ][ "PLANNING_IS_PROMPTING_ROOT" ] == "/mnt/lupin-data/planning-is-prompting"


def test_probe_refuses_an_unknown_surface_a_session_that_runs_too_long_and_too_much_output( world ):
    with pytest.raises( fleet.Refused, match="not a surface" ): fleet.probe( "run-1", "rm -rf", "1", io.BytesIO(), io.BytesIO() )

    def slow( argv, **kwargs ): raise subprocess.TimeoutExpired( argv, 1 )

    with pytest.raises( fleet.Refused, match="ran past" ): fleet.probe( "run-1", "check_exists", "1", io.BytesIO(), io.BytesIO(), run=slow, check=lambda : Path( "/c" ), root=world.root, home="/h" )
    big = lambda argv, **kwargs : SimpleNamespace( stdout=b"x" * ( fleet.PROBE_BYTES + 1 ) )
    with pytest.raises( fleet.Refused, match="wrote too much" ): fleet.probe( "run-1", "check_exists", "1", io.BytesIO(), io.BytesIO(), run=big, check=lambda : Path( "/c" ), root=world.root, home="/h" )


def test_probe_reads_the_home_from_the_account_by_default( world, monkeypatch ):
    seen = []
    monkeypatch.setattr( fleet, "read_profile", lambda run_id, root=None : fleet.run_profile.read_run_profile( str( world.root / "run-1.json" ) ) )
    fleet.probe( "run-1", "reuse-reviewer", "1", io.BytesIO(), io.BytesIO(), run=lambda argv, **kwargs : seen.append( kwargs ) or SimpleNamespace( stdout=b"" ), check=lambda : Path( "/c" ) )
    assert seen[ 0 ][ "env" ][ "HOME" ] == os.path.expanduser( "~" )


def test_the_default_profile_folder_is_read_when_no_root_is_given( monkeypatch ):
    with pytest.raises( OSError ): fleet.read_profile( "run-none" )
    with pytest.raises( OSError ): fleet.start( "run-none", "1", io.BytesIO(), io.BytesIO() )


# ---- main ----

@pytest.mark.parametrize( "argv", [ [], [ "shell" ], [ "seats" ], [ "seats", "a", "b" ], [ "start", "run-1" ] ] )
def test_an_unknown_verb_or_a_wrong_count_is_refused_before_anything_is_read( argv, capsys ):
    assert fleet.main( argv, source=io.BytesIO(), sink=io.BytesIO() ) == 2
    assert "the verbs are" in capsys.readouterr().err


def test_main_runs_a_verb_and_turns_a_refusal_into_an_answer_of_two( capsys ):
    sink = io.BytesIO()
    assert fleet.main( [ "x", "a" ], source=io.BytesIO( b"in" ), sink=sink, verbs={ "x" : ( lambda a, source, sink : sink.write( source.read() + a.encode() ), 1 ) } ) == 0
    assert sink.getvalue() == b"ina"

    def refuse( source, sink ): raise fleet.Refused( "no" )

    assert fleet.main( [ "y" ], source=io.BytesIO(), sink=io.BytesIO(), verbs={ "y" : ( refuse, 0 ) } ) == 2
    assert "REFUSED: no" in capsys.readouterr().err


def test_main_reads_the_real_streams_by_default( monkeypatch, capsys ):
    monkeypatch.setattr( fleet.sys, "stdin", SimpleNamespace( buffer=io.BytesIO() ) )
    monkeypatch.setattr( fleet.sys, "stdout", SimpleNamespace( buffer=io.BytesIO() ) )
    assert fleet.main( [ "nope" ] ) == 2


def test_the_module_runs_as_a_program( tmp_path ):
    done = subprocess.run( [ __import__( "sys" ).executable, "-m", "lupin_mcp.reuse_harness.seat_fleet", "nope" ], capture_output=True, text=True,
                           env=dict( os.environ, PYTHONPATH=os.environ.get( "PYTHONPATH", "" ) ) )
    assert done.returncode == 2 and "the verbs are" in done.stderr


def test_the_credentials_file_names_every_section_a_hook_may_ask_for():
    text = fleet.credentials_text( "8123", SIGNIN )
    assert text.count( f"password = {SIGNIN}" ) == 3 and "[environments]\ndefault = local" in text


def answers( out="", code=0 ):
    """Return a runner stand-in that records its argv and env and answers with one output."""
    calls = []

    def run( argv, env=None ):
        calls.append( ( argv, env ) )
        return SimpleNamespace( stdout=out, stderr="", returncode=code )

    run.calls = calls
    return run


def test_every_program_of_a_seat_starts_in_the_accounts_own_user_scope_with_its_runtime_folder_named():
    inner  = answers()
    scoped = fleet.scoped_runner( inner, uid=2001 )
    scoped( [ "tmux", "new-session" ], env={ "A" : "1" } )
    scoped( [ "tmux", "list-sessions" ] )
    ( argv, env ), ( argv2, env2 ) = inner.calls
    assert argv == [ *fleet.SCOPE, "tmux", "new-session" ] and argv2[ : len( fleet.SCOPE ) ] == list( fleet.SCOPE )
    assert env[ "XDG_RUNTIME_DIR" ] == "/run/user/2001" and env[ "DBUS_SESSION_BUS_ADDRESS" ] == "unix:path=/run/user/2001/bus" and env[ "A" ] == "1"
    assert env2[ "XDG_RUNTIME_DIR" ] == "/run/user/2001" and "PATH" in env2
    assert fleet.SCOPE[ :3 ] == ( "systemd-run", "--user", "--scope" ) and fleet.scoped_runner( inner ) is not None


def pane_groups( tmp_path, groups ):
    """Make a stand-in process table with one control-group file per pid."""
    for pid, text in groups.items():
        ( tmp_path / pid ).mkdir()
        if text is not None: ( tmp_path / pid / "cgroup" ).write_text( text )
    return str( tmp_path )


def test_a_seat_under_the_limited_slice_passes_and_one_outside_it_is_stopped_and_refused( tmp_path ):
    inside  = "0::/user.slice/user-2001.slice/user@2001.service/app.slice/run-1.scope\n"
    runner  = answers( "11\n12\n" )
    fleet.check_slice( "tmux-run-1", runner, uid=2001, proc=pane_groups( tmp_path, { "11" : inside, "12" : inside } ) )
    assert runner.calls == [ ( [ "tmux", "list-panes", "-t", "tmux-run-1", "-F", "#{pane_pid}" ], None ) ]
    outside = tmp_path / "out"
    outside.mkdir()
    runner  = answers( "21\n" )
    with pytest.raises( fleet.Refused, match="does not run under the limited slice" ): fleet.check_slice( "tmux-run-1", runner, uid=2001, proc=pane_groups( outside, { "21" : "0::/user.slice/user-1721846087.slice/session-9086.scope\n" } ) )
    assert [ "tmux", "kill-session", "-t", "tmux-run-1" ] == runner.calls[ -1 ][ 0 ]


def test_a_seat_with_no_pane_or_no_readable_group_is_refused_and_the_real_uid_is_the_default( tmp_path ):
    with pytest.raises( fleet.Refused, match="no pane" ): fleet.check_slice( "tmux-run-1", answers( "" ), uid=2001, proc=str( tmp_path ) )
    runner = answers( "31\nx\n" )
    with pytest.raises( fleet.Refused, match="limited slice" ): fleet.check_slice( "tmux-run-1", runner, proc=pane_groups( tmp_path, { "31" : None } ) )
    assert runner.calls[ -1 ][ 0 ][ :2 ] == [ "tmux", "kill-session" ]
    with pytest.raises( fleet.Refused, match="no pane" ): fleet.check_slice( "t", answers( None ), uid=1, proc=str( tmp_path ) )


def test_start_asks_for_the_slice_check_of_the_seat_it_launched( world ):
    seen = []
    start_in( world, f"{KEY}\n{SIGNIN}\nthe brief\n", in_slice=lambda name, runner : seen.append( name ) )
    assert seen == [ "tmux-run-1" ]
    def refuse( name, runner ): raise fleet.Refused( "outside" )
    ( world.home / "runs" / "run-1" / "key" ).unlink()
    ( world.home / "runs" / "run-1" / "config" ).unlink()
    with pytest.raises( fleet.Refused, match="outside" ): start_in( world, f"{KEY}\n{SIGNIN}\nthe brief\n", in_slice=refuse, spawn=spawned() )


def test_the_config_file_reaches_the_seats_program_through_its_runner_and_not_through_this_process( world, monkeypatch ):
    monkeypatch.delenv( "LUPIN_CONFIG_FILE", raising=False )       # a seat's shell carries it as an empty string
    inner = answers()

    def spawn( *args, **kwargs ):
        kwargs[ "runner" ]( [ "tmux", "new-session" ], env={ "A" : "1" } )
        return { "spawned" : [ { "status" : "spawned", "session_name" : "tmux-run-1" } ] }

    start_in( world, f"{KEY}\n{SIGNIN}\nthe brief\n", spawn=spawn, runner=inner )
    argv, env = inner.calls[ 0 ]
    assert env[ "LUPIN_CONFIG_FILE" ] == str( world.home / "runs" / "run-1" / "config" ) and env[ "A" ] == "1" and argv[ -2: ] == [ "tmux", "new-session" ]
    assert "LUPIN_CONFIG_FILE" not in os.environ


def test_start_refuses_without_the_accounts_manager_and_the_check_reads_its_bus():
    with pytest.raises( fleet.Refused, match="manager is not running" ): fleet.check_manager( 2001, exists=lambda path : False )
    seen = []
    fleet.check_manager( 2001, exists=lambda path : seen.append( path ) or True )
    assert seen == [ "/run/user/2001/bus" ] and fleet.check_manager.__defaults__[ 0 ] is None
    fleet.check_manager( exists=lambda path : str( os.getuid() ) in path )


def test_a_start_with_no_manager_writes_nothing( world ):
    def none(): raise fleet.Refused( "the account's systemd manager is not running" )
    with pytest.raises( fleet.Refused ): start_in( world, f"{KEY}\n{SIGNIN}\nthe brief\n", manager=none )
    assert not ( world.home / "runs" / "run-1" / "key" ).exists()


def test_the_environment_start_builds_names_no_folder_the_seat_can_change( world ):
    inner = answers()

    def spawn( *args, **kwargs ):
        kwargs[ "runner" ]( [ "tmux", "new-session" ], env={ "PATH" : "/home/lupin-seat/.local/bin:/home/lupin-seat/.venvs/x/bin" } )
        return { "spawned" : [ { "status" : "spawned", "session_name" : "tmux-run-1" } ] }

    start_in( world, f"{KEY}\n{SIGNIN}\nthe brief\n", spawn=spawn, runner=inner )
    entries = inner.calls[ 0 ][ 1 ][ "PATH" ].split( ":" )
    assert entries == [ f"{fleet.FOLDER}/bin", "/usr/bin", "/bin" ]
    assert inner.calls[ 0 ][ 1 ][ "PLANNING_IS_PROMPTING_ROOT" ] == fleet.PIP_ROOT
    for entry in entries: assert ".local" not in entry and ".venvs" not in entry and not entry.startswith( "/home" )


def transcript_of( world, tree, result, name="mcp__cosa-voice__check_exists", file="a.jsonl" ):
    """Write a crew member's transcript of one tool call, where the account keeps it."""
    folder = world.home / ".claude" / "projects" / re.sub( r"[^A-Za-z0-9]", "-", tree )
    folder.mkdir( parents=True, exist_ok=True )
    lines = [ { "type" : "assistant", "message" : { "content" : [ { "type" : "tool_use", "id" : "c1", "name" : name, "input" : {} } ] } } ]
    if result is not None: lines.append( { "type" : "user", "message" : { "content" : [ { "type" : "tool_result", "tool_use_id" : "c1", "content" : result } ] } } )
    ( folder / file ).write_text( "".join( json.dumps( line ) + "\n" for line in lines ) )
    return folder


WORKED = json.dumps( { "status" : "ok", "stats" : { "attempts_answered" : 1 } } )


def crew_in( world, answers=None, status="spawned", work_dir=None, states="killed", posts=True, saw=None, **kwargs ):
    """Run crew_probe with stand-ins, each sleep writing the next answer, and return both."""
    crew_tree = work_dir or str( world.tree / ".claude" / "worktrees" / "crew-1" )
    pending, now, seen = list( answers or [] ), [ 0 ], { "reaped" : [] }

    def spawn( *args, **more ):
        seen.update( spawn=( args, more ) )
        if posts:
            shared = world.home / "runs" / "run-1" / "io" / "commons"
            shared.mkdir( parents=True, exist_ok=True )
            body = re.search( r'body "([^"]+)"', args[ 1 ] ).group( 1 )
            if "echo" in args[ 1 ]: body += str( world.tree.parent / "planning-is-prompting" ) if saw is None else saw
            ( shared / "crew-check.md" ).write_text( body + "\n" )
        return { "spawned" : [ { "status" : status, "session_name" : "tmux-crew", "work_dir" : crew_tree, "reason" : "boom\x01" } ] }

    def sleep( seconds ):
        now[ 0 ] += seconds
        if pending: transcript_of( world, crew_tree, pending.pop( 0 ) )

    def reap( parent, **more ):
        seen[ "reaped" ].append( ( parent, more[ "session_names" ] ) )
        return { "dismissed" : [ { "session_name" : "tmux-crew", "status" : states } ] if states else [] }

    for name, value in ( ( "spawn", spawn ), ( "check", lambda : None ), ( "in_slice", lambda name, runner : None ), ( "manager", lambda : None ),
                         ( "reap", reap ), ( "sleep", sleep ), ( "clock", lambda : now[ 0 ] ) ): kwargs.setdefault( name, value )
    sink = io.BytesIO()
    fleet.crew_probe( "run-1", "8123", io.BytesIO(), sink, home=world.home, root=world.root, **kwargs )
    return sink.getvalue().decode(), seen


def test_one_crew_member_is_spawned_into_its_own_tree_answers_yes_and_is_dismissed( world, monkeypatch ):
    monkeypatch.setenv( "LUPIN_ROOT", "/checkout" )
    text, seen = crew_in( world, answers=[ None, WORKED ] )
    args, more = seen[ "spawn" ]
    assert text == "yes\n" and args[ 0 ] == 1 and args[ 2 ] == "run-1" and seen[ "reaped" ] == [ ( "run-1", [ "tmux-crew" ] ) ]
    assert "check_exists" in args[ 1 ] and 'language "ts"' in args[ 1 ] and re.search( r"\(check [0-9a-f]{12}\)", args[ 1 ] ) and "{" not in args[ 1 ]
    assert more[ "role" ] == "implementer" and more[ "run_profile" ] == str( world.root / "run-1.json" ) and "seat_tree" not in more


@pytest.mark.parametrize( "answers, said", [
    ( [ json.dumps( { "status" : "ok", "stats" : { "attempts_answered" : 0 } } ) ], "no: the lookup got no answer from the Jev server" ),
    ( [ json.dumps( { "status" : "error", "error" : "INDEX_STALE" } ) ], "no: the tool answered INDEX_STALE" ),
    ( [], f"no: it made no lookup within {fleet.CREW_SECONDS} seconds" ),
    ( [ None ], f"no: it made no lookup within {fleet.CREW_SECONDS} seconds" ) ] )
def test_a_crew_member_whose_lookup_did_not_work_or_never_came_is_a_no_and_is_still_dismissed( world, monkeypatch, answers, said ):
    monkeypatch.setenv( "LUPIN_ROOT", "/checkout" )
    text, seen = crew_in( world, answers=answers )
    assert text == said + "\n" and len( seen[ "reaped" ] ) == 1


def test_a_crew_member_with_a_working_lookup_and_no_commons_line_is_a_no( world, monkeypatch ):
    monkeypatch.setenv( "LUPIN_ROOT", "/checkout" )
    text, seen = crew_in( world, answers=[ WORKED ], posts=False )
    assert text == f"no: it wrote no line in the shared commons within {fleet.CREW_SECONDS} seconds\n" and len( seen[ "reaped" ] ) == 1
    assert "commons_post" in seen[ "spawn" ][ 0 ][ 1 ]


def test_a_commons_line_that_arrives_after_the_lookup_is_waited_for( world, monkeypatch ):
    monkeypatch.setenv( "LUPIN_ROOT", "/checkout" )
    shared, briefs = world.home / "runs" / "run-1" / "io" / "commons", []

    def spawn( count, brief, *args, **kwargs ):
        briefs.append( brief )
        return { "spawned" : [ { "status" : "spawned", "session_name" : "tmux-crew", "work_dir" : "/crew", "reason" : None } ] }

    def sleep( seconds ):
        if not ( world.home / ".claude" / "projects" / "-crew" ).exists(): return transcript_of( world, "/crew", WORKED )
        shared.mkdir( parents=True, exist_ok=True )
        ( shared / "crew-check.md" ).write_text( re.search( r'body "([^"]+)"', briefs[ 0 ] ).group( 1 ) )

    assert crew_in( world, spawn=spawn, sleep=sleep )[ 0 ] == "yes\n"


def test_another_tools_result_and_a_linked_transcript_are_not_the_answer( world, tmp_path ):
    folder = transcript_of( world, "/t", WORKED, name="Bash" )
    assert fleet.crew_lookup_answer( "/t", world.home ) is None
    ( folder / "a.jsonl" ).unlink()
    other = transcript_of( world, "/other", WORKED )
    ( folder / "linked.jsonl" ).symlink_to( other / "a.jsonl" )
    assert fleet.crew_lookup_answer( "/t", world.home ) is None


@pytest.mark.parametrize( "options, said", [ ( { "status" : "failed" }, "no: the crew member did not launch: boom?\n" ),
                                             ( { "work_dir" : "RUN_TREE" }, "no: it was not given a folder of its own\n" ) ] )
def test_a_member_that_did_not_launch_or_got_no_folder_of_its_own_is_a_no( world, monkeypatch, options, said ):
    monkeypatch.setenv( "LUPIN_ROOT", "/checkout" )
    if options.get( "work_dir" ): options[ "work_dir" ] = str( world.tree )
    assert crew_in( world, **options )[ 0 ] == said


def test_the_crew_spawn_runs_with_the_seats_tool_server_variables_and_leaves_none_behind( world, monkeypatch ):
    monkeypatch.setenv( "LUPIN_ROOT", "/checkout" )
    monkeypatch.delenv( "LUPIN_CONFIG_MGR_CLI_ARGS", raising=False )
    seen = []

    def spawn( *args, **kwargs ):
        seen.append( os.environ.get( "LUPIN_CONFIG_MGR_CLI_ARGS" ) )
        raise ValueError( "enough" )

    assert crew_in( world, spawn=spawn )[ 0 ] == "no: the spawner refused: enough\n"
    assert seen == [ "config_block_id=Seat" ] and "LUPIN_CONFIG_MGR_CLI_ARGS" not in os.environ


@pytest.mark.parametrize( "text", [ None, "x", "{}", '{ "mcpServers" : [] }', '{ "mcpServers" : { "cosa-voice" : { "env" : 3 } } }' ] )
def test_an_mcp_file_that_gives_no_variables_refuses_before_any_spawn( tmp_path, text ):
    path = tmp_path / "mcp.json"
    if text is not None: path.write_text( text )
    with pytest.raises( fleet.Refused, match="gives the server no variables" ):
        with fleet.seat_settings( str( path ) ): raise AssertionError( "entered" )


def test_a_refused_spawn_is_a_no_and_a_member_outside_the_slice_is_a_no_after_its_dismissal( world, monkeypatch ):
    monkeypatch.setenv( "LUPIN_ROOT", "/checkout" )

    def refuses( *args, **kwargs ): raise ValueError( "cap reached" )

    def outside( name, runner ): raise fleet.Refused( "not under the slice" )

    assert crew_in( world, spawn=refuses )[ 0 ] == "no: the spawner refused: cap reached\n"
    text, seen = crew_in( world, in_slice=outside )
    assert text == "no: not under the slice\n" and len( seen[ "reaped" ] ) == 1


@pytest.mark.parametrize( "states", [ "failed", None ] )
def test_a_crew_member_that_cannot_be_dismissed_refuses_the_whole_verb( world, monkeypatch, states ):
    monkeypatch.setenv( "LUPIN_ROOT", "/checkout" )
    with pytest.raises( fleet.Refused, match="was not dismissed" ): crew_in( world, answers=[ WORKED ], states=states )


def test_the_crew_check_starts_nothing_on_the_wrong_port_without_a_tree_or_beside_a_live_seat( world, monkeypatch ):
    started = []
    with pytest.raises( fleet.Refused, match="not the profile" ):
        fleet.crew_probe( "run-1", "9", io.BytesIO(), io.BytesIO(), home=world.home, root=world.root, check=lambda : None, manager=lambda : None, spawn=started.append )
    monkeypatch.setattr( fleet, "seat_records", lambda run_id : [ {} ] )
    with pytest.raises( fleet.Refused, match="already has a seat" ): crew_in( world )
    monkeypatch.setattr( fleet, "seat_records", lambda run_id : [] )
    world.home = world.tmp / "elsewhere"
    with pytest.raises( fleet.Refused, match="has no tree" ): crew_in( world )
    assert started == []


def test_the_probe_verb_runs_the_crew_check_for_the_crew_surface( world ):
    given = []
    fleet.probe( "run-1", "crew", "8123", "in", "out", root=world.root, home=str( world.home ), crew=lambda *args, **kwargs : given.append( ( args, kwargs[ "home" ] ) ) )
    assert given == [ ( ( "run-1", "8123", "in", "out" ), world.home ) ]


def deny_every_surface( world, monkeypatch ):
    """Rewrite the run's profile as an arm without the tools has it."""
    profile = json.loads( ( world.root / "run-1.json" ).read_text() )
    profile[ "deny_rules" ] = [ arms.DENY_RULES[ surface ] for surface in arms.SURFACES ]
    ( world.root / "run-1.json" ).write_text( json.dumps( profile ) )
    originals = world.tmp / "pip" / "workflow"
    originals.mkdir( parents=True, exist_ok=True )
    ( originals / "roles.md" ).write_text( "Build to spec.\n" )
    monkeypatch.setattr( fleet, "PIP_ROOT", str( originals.parent ) )


REFUSED_CALL = json.dumps( { "status" : "error", "error" : "no such tool" } )


@pytest.mark.parametrize( "saw", [ "/mnt/lupin-data/planning-is-prompting", "" ] )
def test_the_crew_check_says_no_when_the_member_was_not_given_the_copy( world, monkeypatch, saw ):
    monkeypatch.setenv( "LUPIN_ROOT", "/checkout" )
    deny_every_surface( world, monkeypatch )
    text, _ = crew_in( world, saw=saw )
    assert text == f"no: it saw the workflow folder {saw!r}, not the crew's copy\n"


def test_the_first_seat_and_the_trial_member_start_with_the_variable_at_the_copy( world, monkeypatch ):
    monkeypatch.setenv( "LUPIN_ROOT", "/checkout" )
    deny_every_surface( world, monkeypatch )
    copy, inner, spawn = str( world.tree.parent / "planning-is-prompting" ), answers(), spawned()
    start_in( world, f"{KEY}\n{SIGNIN}\nbrief\n", spawn=spawn, runner=inner )
    _, seen = crew_in( world, runner=inner )
    for runner in ( spawn.calls[ 0 ][ 1 ][ "runner" ], seen[ "spawn" ][ 1 ][ "runner" ] ): runner( [ "true" ] )
    assert [ call[ 1 ][ "PLANNING_IS_PROMPTING_ROOT" ] for call in inner.calls[ -2: ] ] == [ copy, copy ]
    assert ( world.tree.parent / "planning-is-prompting" / "workflow" / "roles.md" ).is_file()


def test_a_crew_run_with_no_workflow_folder_to_copy_is_refused( world, monkeypatch ):
    deny_every_surface( world, monkeypatch )
    monkeypatch.setattr( fleet, "PIP_ROOT", str( world.tmp / "absent" ) )
    with pytest.raises( fleet.Refused, match="no workflow folder" ): start_in( world, f"{KEY}\n{SIGNIN}\nbrief\n" )


def test_a_crew_run_whose_workflow_files_moved_a_section_is_refused( world, monkeypatch ):
    deny_every_surface( world, monkeypatch )
    ( world.tmp / "pip" / "workflow" / "plan-review.md" ).write_text( "# no section four\n" )
    with pytest.raises( fleet.Refused, match="could not be made" ): start_in( world, f"{KEY}\n{SIGNIN}\nbrief\n" )


@pytest.mark.parametrize( "answers, posts, said", [
    ( [ REFUSED_CALL ], True,  "yes" ),
    ( [],               True,  "yes" ),
    ( [ WORKED ],       True,  "no: its lookup answered although the arm denies it" ),
    ( [],               False, f"no: it wrote no line in the shared commons within {fleet.CREW_SECONDS} seconds" ) ] )
def test_where_the_arm_denies_the_tools_yes_means_a_line_written_and_no_lookup_answered( world, monkeypatch, answers, posts, said ):
    monkeypatch.setenv( "LUPIN_ROOT", "/checkout" )
    deny_every_surface( world, monkeypatch )
    for answer in answers: transcript_of( world, str( world.tree / ".claude" / "worktrees" / "crew-1" ), answer )
    text, seen = crew_in( world, posts=posts )
    assert text == said + "\n" and len( seen[ "reaped" ] ) == 1
