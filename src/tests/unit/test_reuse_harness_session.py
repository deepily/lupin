"""
Unit tests of the session port.

The command is faked, never the real `claude`. Most tests use a recording runner.
One group starts a real subprocess: a small script that behaves as the CLI does about deny rules.
It lists a tool in its init event only when no deny rule names it, then declines to call anything.
That group runs the arm proof of the harness through the port, so the switch is shown end to end against the fake.
Named gap: nothing here starts the real CLI; the pilot (plan 3, section 7.4) does.
"""
import json
import os
import re
import stat
import sys

import pytest

import cosa.utils.util as cu
from lupin_mcp.reuse_harness import arms
from lupin_mcp.reuse_harness import errors as err
from lupin_mcp.reuse_harness import session
from lupin_mcp.reuse_harness import worktree

HANDLE = { "url" : "http://127.0.0.1:18267", "container" : "rrun-server-aaaa", "db_name" : "rrun_aaaa" }
WITH    = arms.build_session_config( arms.ARM_WITH, "stub-opus-a" )
WITHOUT = arms.build_session_config( arms.ARM_WITHOUT, "stub-opus-a" )


def tool_use( name, call_id="t1", **input ):
    """Return an assistant event that calls a tool."""
    return { "type" : "assistant", "message" : { "content" : [ { "type" : "tool_use", "id" : call_id, "name" : name, "input" : input } ] } }


def tool_result( call_id="t1", content="ok", is_error=False ):
    """Return a user event carrying a tool result."""
    return { "type" : "user", "message" : { "content" : [ { "type" : "tool_result", "tool_use_id" : call_id, "content" : content, "is_error" : is_error } ] } }


ALL_TOOLS = [ "Bash", "Read", *[ arms.DENY_RULES[ surface ] for surface in arms.SURFACES[ :3 ] ], "Skill" ]


def init( tools=None, skills=None, **extra ):
    """Return the init event of a session offering the given tools and skills (all by default)."""
    return { "type" : "system", "subtype" : "init", "tools" : ALL_TOOLS if tools is None else tools, "skills" : [ "reuse-reviewer" ] if skills is None else skills, **extra }


def stream( *events, first="default" ):
    """Join events into a stream-json output after an init event, with two stray lines."""
    head = [ init() ] if first == "default" else ( [] if first is None else [ first ] )
    return "\n".join( [ "warning: not json", "[1, 2]" ] + [ json.dumps( event ) for event in head + list( events ) ] )


PROBE_OK  = stream()
WORKING   = json.dumps( { "status" : "ok", "cause" : "LOW_CONFIDENCE", "causes" : [ "LOW_CONFIDENCE" ], "stats" : { "attempts_answered" : 2 } } )
NOTHING   = init( tools=[ "Bash", "Read" ], skills=[], slash_commands=[] )


class Runner:
    """A runner that records calls and answers a queue of ( code, output ) pairs."""

    def __init__( self, *answers ):
        """Keep the answers."""
        self.answers = list( answers ) or [ ( 0, PROBE_OK ) ]
        self.calls   = []

    def __call__( self, argv, env=None, cwd=None, timeout=None ):
        """Record the call and answer."""
        self.calls.append( { "argv" : argv, "env" : env, "cwd" : cwd, "timeout" : timeout } )
        return self.answers.pop( 0 ) if len( self.answers ) > 1 else self.answers[ 0 ]


class Clock:
    """A clock that moves a fixed step each time it is read."""

    def __init__( self, step=3600.0 ):
        """Choose the step in seconds."""
        self.now, self.step = 0.0, step

    def __call__( self ):
        """Return the time, then move on."""
        value = self.now
        self.now += self.step
        return value


def make( *answers, step=3600.0, **options ):
    """Return ( Sessions, runner ), bound to a worktree and a server."""
    runner  = Runner( *answers )
    sessions = session.Sessions( "notify-key-value", runner=runner, clock=Clock( step ), environ={ "PATH" : "/bin" }, **options )
    sessions.bind( "/wt/run1", HANDLE )
    return sessions, runner


def code_of( call ):
    """Return the code of the HarnessError a call raises."""
    with pytest.raises( err.HarnessError ) as caught: call()
    return caught.value.code


def test_events_of_keeps_a_unicode_line_separator_inside_one_line():
    assert session.events_of( json.dumps( { "text" : "a\u2028b" }, ensure_ascii=False ) + "\n" ) == [ { "text" : "a\u2028b" } ]


def test_events_of_skips_a_deeply_nested_line_and_takes_none():
    assert session.events_of( "[" * 100000 + "\n" + json.dumps( { "ok" : 1 } ) ) == [ { "ok" : 1 } ]
    assert session.events_of( None ) == []


def test_events_of_keeps_only_json_objects_in_order():
    assert session.events_of( stream( { "type" : "a" }, { "type" : "b" } ) ) == [ init(), { "type" : "a" }, { "type" : "b" } ]


def test_blocks_of_reads_list_content_of_assistant_and_user_messages_only():
    events = [ { "type" : "system", "message" : { "content" : [ { "type" : "tool_use" } ] } }, { "type" : "user", "message" : { "content" : "plain text" } },
               { "type" : "assistant", "message" : { "content" : [ "str", { "type" : "text" }, { "type" : "tool_use", "id" : "x" } ] } }, { "type" : "result" } ]
    assert session.blocks_of( events, "tool_use" ) == [ { "type" : "tool_use", "id" : "x" } ]


def blind( *events ):
    """Return a stream whose init event offers none of the surfaces, so only a call can answer."""
    return stream( *events, first=NOTHING )


@pytest.mark.parametrize( "surface", arms.SURFACES[ :3 ] )
def test_a_tool_surface_the_init_event_offers_is_answered_even_when_the_model_never_called_it( surface ):
    assert session.surface_answered( stream(), surface ) is True


@pytest.mark.parametrize( "surface", arms.SURFACES[ :3 ] )
def test_a_tool_surface_the_init_event_leaves_out_is_not_answered_whatever_the_model_did_or_declined_to_do( surface ):
    assert session.surface_answered( blind(), surface ) is False
    assert session.surface_answered( blind( tool_use( "Bash", command="ls" ), tool_result() ), surface ) is False


@pytest.mark.parametrize( "surface", arms.SURFACES[ :3 ] )
def test_a_tool_surface_missing_from_the_init_event_is_still_answered_when_the_session_called_it_and_was_not_refused( surface ):
    assert session.surface_answered( blind( tool_use( arms.DENY_RULES[ surface ] ), tool_result() ), surface ) is True


def test_a_call_whose_result_is_a_refusal_is_not_answered_but_a_tool_error_about_arguments_is():
    name = arms.DENY_RULES[ arms.SURFACE_FETCH_SIMILAR ]
    assert session.surface_answered( blind( tool_use( name ), tool_result( content="Permission to use this tool has been denied", is_error=True ) ), arms.SURFACE_FETCH_SIMILAR ) is False
    assert session.surface_answered( blind( tool_use( name ), tool_result( content="language is required", is_error=True ) ), arms.SURFACE_FETCH_SIMILAR ) is True


def test_a_call_with_no_result_yet_counts_as_answered_and_an_earlier_refusal_is_not_outweighed_by_a_later_good_call():
    name = arms.DENY_RULES[ arms.SURFACE_READ_CAPABILITY ]
    assert session.surface_answered( blind( tool_use( name ) ), arms.SURFACE_READ_CAPABILITY ) is True
    refused_then_ok = blind( tool_use( name, "a" ), tool_result( "a", "denied", True ), tool_use( name, "b" ), tool_result( "b" ) )
    assert session.surface_answered( refused_then_ok, arms.SURFACE_READ_CAPABILITY ) is False


def test_the_reviewer_is_offered_when_the_skill_or_command_list_names_it_with_or_without_a_prefix_and_a_slash():
    for listing in ( { "skills" : [ "reuse-reviewer" ] }, { "skills" : [ "plugin:reuse-reviewer" ] }, { "slash_commands" : [ "/reuse-reviewer" ] } ):
        assert session.surface_answered( stream( first=init( tools=[ "Skill" ], **{ "skills" : [], "slash_commands" : [], **listing } ) ), arms.SURFACE_REVIEWER ) is True
    for listing in ( { "skills" : [ "simplify", "reuse-reviewer-extra" ] }, {} ):
        assert session.surface_answered( stream( first=init( tools=[ "Skill" ], **{ "skills" : [], "slash_commands" : [], **listing } ) ), arms.SURFACE_REVIEWER ) is False


def test_the_reviewer_call_is_the_skill_tool_naming_the_reviewer_and_no_other_skill():
    assert session.surface_answered( blind( tool_use( "Skill", skill="reuse-reviewer" ), tool_result() ), arms.SURFACE_REVIEWER ) is True
    assert session.surface_answered( blind( tool_use( "Skill", skill="simplify" ), tool_result() ), arms.SURFACE_REVIEWER ) is False
    assert session.surface_answered( blind( tool_use( "Skill" ), tool_result() ), arms.SURFACE_REVIEWER ) is False


@pytest.mark.parametrize( "output", [ "", "not json at all", stream( first=None ), stream( first={ "type" : "system", "subtype" : "other", "tools" : [] } ),
                                      stream( first={ "type" : "system", "subtype" : "init" } ), stream( first={ "type" : "system", "subtype" : "init", "tools" : "Bash" } ) ] )
def test_a_session_output_with_no_usable_init_event_is_refused_because_a_denied_tool_and_a_declined_call_look_alike( output ):
    with pytest.raises( err.HarnessError ) as caught: session.surface_answered( output, arms.SURFACE_CHECK_EXISTS )
    assert caught.value.code == err.PROBE_BLIND


def called( content, is_error=False, surface=arms.SURFACE_CHECK_EXISTS ):
    """Return a session that lists every tool and calls one, with the given result."""
    return stream( tool_use( arms.DENY_RULES[ surface ] ), tool_result( content=content, is_error=is_error ) )


@pytest.mark.parametrize( "content, is_error", [
    ( WORKING, False ),
    ( [ { "type" : "text", "text" : WORKING } ], False ),
    ( json.dumps( { "status" : "ok", "pages" : { "configuration" : "# Configuration" }, "stats" : { "attempts_answered" : 1 } } ), False ),
    ( "MCP tool response (99999 tokens) exceeds maximum allowed tokens. Saved to a file.", True ),
] )
def test_a_tool_that_answered_its_call_works( content, is_error ):
    assert session.surface_worked( called( content, is_error ), arms.SURFACE_CHECK_EXISTS ) is True


@pytest.mark.parametrize( "content, is_error, reason", [
    ( json.dumps( { "status" : "ok", "cause" : "KEY_UNREADABLE", "causes" : [ "KEY_UNREADABLE" ] } ), False, "KEY_UNREADABLE" ),
    ( json.dumps( { "status" : "ok", "causes" : [ "LOW_CONFIDENCE", "CALL_FAILED" ] } ), False, "CALL_FAILED" ),
    ( json.dumps( { "status" : "ok", "cause" : "INDEX_STALE" } ), False, "INDEX_STALE" ),
    ( json.dumps( { "status" : "error", "error" : "DEPENDENCY_MISSING" } ), False, "DEPENDENCY_MISSING" ),
    ( json.dumps( { "status" : "ok", "pages" : { "configuration" : { "error" : "NOT_FOUND" } }, "stats" : { "attempts_answered" : 1 } } ), False, "pages not read: configuration" ),
    ( "[1]", False, "no object" ),
    ( "not json", False, "not JSON" ),
    ( "the server went away", True, "ended in an error" ),
] )
def test_a_tool_that_is_listed_but_fails_its_call_does_not_work( content, is_error, reason, capsys ):
    output = called( content, is_error )
    assert session.surface_answered( output, arms.SURFACE_CHECK_EXISTS ) is True
    assert session.surface_worked( output, arms.SURFACE_CHECK_EXISTS ) is False
    assert reason in capsys.readouterr().err


@pytest.mark.parametrize( "events, reason", [ ( [], "never called it" ), ( [ tool_use( arms.DENY_RULES[ arms.SURFACE_CHECK_EXISTS ] ) ], "no result" ) ] )
def test_a_tool_with_no_answered_call_does_not_work( events, reason, capsys ):
    assert session.surface_worked( stream( *events ), arms.SURFACE_CHECK_EXISTS ) is False
    assert reason in capsys.readouterr().err


def test_the_reviewer_is_still_judged_by_its_listing():
    assert session.surface_worked( stream(), arms.SURFACE_REVIEWER ) is True
    assert session.surface_worked( blind(), arms.SURFACE_REVIEWER ) is False


def test_an_arm_with_the_tools_judges_whether_they_work_and_an_arm_without_whether_they_are_reached():
    assert session.probe_verdict( WITH, PROBE_OK, arms.SURFACE_CHECK_EXISTS ) is False
    assert session.probe_verdict( WITHOUT, PROBE_OK, arms.SURFACE_CHECK_EXISTS ) is True


def test_a_probe_whose_output_has_no_init_event_ends_in_probe_blind_and_not_in_a_denied_verdict():
    sessions, _ = make( ( 0, "no events here" ) )
    assert code_of( lambda: sessions.probe( WITHOUT, arms.SURFACE_CHECK_EXISTS ) ) == err.PROBE_BLIND


def test_bind_derives_one_session_id_per_container_and_resets_the_counts():
    sessions, _ = make( ( 0, PROBE_OK ) )
    first = sessions.session_id
    sessions.slices, sessions.stops = 3, 1
    sessions.bind( "/wt/run1", HANDLE )
    other = session.Sessions( "k", environ={} )
    other.bind( "/wt/run2", dict( HANDLE, container="rrun-server-bbbb" ) )
    assert ( sessions.session_id, sessions.slices, sessions.stops ) == ( first, 0, 0 ) and other.session_id != first and len( first ) == 36


def test_probe_asks_for_the_surface_in_the_bound_tree_without_storing_the_session_and_with_hooks_off():
    sessions, runner = make( ( 0, stream( tool_use( arms.DENY_RULES[ arms.SURFACE_CHECK_EXISTS ] ), tool_result( content=WORKING ) ) ) )
    assert sessions.probe( WITH, arms.SURFACE_CHECK_EXISTS ) is True
    call = runner.calls[ 0 ]
    assert call[ "argv" ][ :2 ] == [ "claude", "-p" ] and re.fullmatch( fresh_need(), call[ "argv" ][ 2 ] ) and "--no-session-persistence" in call[ "argv" ]
    assert call[ "cwd" ] == "/wt/run1" and call[ "timeout" ] == session.PROBE_TIMEOUT
    assert json.loads( call[ "argv" ][ call[ "argv" ].index( "--settings" ) + 1 ] ) == { "disableAllHooks" : True }
    assert call[ "argv" ][ call[ "argv" ].index( "--disallowedTools" ) + 1 ].split( "," ) == list( arms.HELPER_RULES + arms.ASK_RULES ) and "--session-id" not in call[ "argv" ]


def test_the_without_arm_passes_exactly_its_deny_rules_and_the_with_arm_only_the_helpers():
    sessions, runner = make( ( 0, PROBE_OK ) )
    sessions.probe( WITHOUT, arms.SURFACE_REVIEWER )
    sessions.probe( WITH, arms.SURFACE_REVIEWER )
    denied = [ call[ "argv" ][ call[ "argv" ].index( "--disallowedTools" ) + 1 ].split( "," ) for call in runner.calls ]
    assert denied == [ arms.deny_rules_of( arms.ARM_WITHOUT ), list( arms.HELPER_RULES + arms.ASK_RULES ) ]


def test_the_two_arms_start_the_same_command_but_for_the_deny_rules():
    sessions, runner = make( ( 0, PROBE_OK ) )
    sessions.probe( WITH, arms.SURFACE_REVIEWER )
    sessions.probe( WITHOUT, arms.SURFACE_REVIEWER )
    plain, denied = runner.calls[ 0 ][ "argv" ], runner.calls[ 1 ][ "argv" ]
    index = denied.index( "--disallowedTools" )
    assert denied[ :index + 1 ] + denied[ index + 2: ] == plain[ :index + 1 ] + plain[ index + 2: ] and denied[ index + 1 ] != plain[ index + 1 ]


def test_the_mcp_config_is_passed_to_both_arms_alike_and_exclusively_when_given():
    sessions, runner = make( ( 0, PROBE_OK ), mcp_config="/cfg/mcp.json" )
    sessions.probe( WITH, arms.SURFACE_CHECK_EXISTS )
    sessions.probe( WITHOUT, arms.SURFACE_CHECK_EXISTS )
    for call in runner.calls: assert call[ "argv" ][ call[ "argv" ].index( "--mcp-config" ) : call[ "argv" ].index( "--mcp-config" ) + 3 ] == [ "--mcp-config", "/cfg/mcp.json", "--strict-mcp-config" ]


def test_the_key_and_server_url_are_in_the_environment_and_never_in_the_arguments():
    sessions, runner = make( ( 0, PROBE_OK ) )
    sessions.probe( WITH, arms.SURFACE_CHECK_EXISTS )
    call = runner.calls[ 0 ]
    assert ( call[ "env" ][ "EXPERIMENT_SERVER_URL" ], call[ "env" ][ "EXPERIMENT_NOTIFY_API_KEY" ], call[ "env" ][ "PATH" ] ) == ( HANDLE[ "url" ], "notify-key-value", "/bin" )
    assert "notify-key-value" not in " ".join( call[ "argv" ] )


def test_the_session_environment_names_the_run_tree_not_the_tree_the_harness_runs_from():
    runner   = Runner( ( 0, PROBE_OK ), ( 0, PROBE_OK ) )
    sessions = session.Sessions( "k", runner=runner, clock=Clock( 1.0 ), environ={ "LUPIN_ROOT" : "/operator", "PYTHONPATH" : "/operator/src" } )
    sessions.bind( "/wt/run1", HANDLE )
    sessions.probe( WITH, arms.SURFACE_CHECK_EXISTS )
    sessions.work( WITH, "/wt/run1", HANDLE, 5 )
    for call in runner.calls: assert ( call[ "env" ][ "LUPIN_ROOT" ], call[ "env" ][ "PYTHONPATH" ] ) == ( "/wt/run1", "/wt/run1/src" )


def test_a_command_that_cannot_start_is_refused_for_a_probe_and_a_slice():
    sessions, _ = make( ( 127, "FileNotFoundError: claude" ) )
    assert code_of( lambda: sessions.probe( WITH, arms.SURFACE_CHECK_EXISTS ) ) == err.SESSION_START
    assert code_of( lambda: sessions.work( WITH, "/wt/run1", HANDLE, 5 ) ) == err.SESSION_START


def test_the_first_slice_starts_the_session_with_the_brief_and_later_slices_resume_it():
    sessions, runner = make( ( 0, PROBE_OK ) )
    sessions.work( WITH, "/wt/run1", HANDLE, 10 )
    sessions.work( WITH, "/wt/run1", HANDLE, 10 )
    first, second = runner.calls[ 0 ][ "argv" ], runner.calls[ 1 ][ "argv" ]
    assert first[ 2 ] == session.BRIEF and first[ -2: ] == [ "--session-id", sessions.session_id ]
    assert second[ 2 ] == session.RESUME_PROMPT and second[ -2: ] == [ "--resume", sessions.session_id ]


def test_a_slice_is_limited_to_the_slice_length_or_the_hours_left_whichever_is_less_and_runs_in_the_given_tree():
    sessions, runner = make( ( 0, PROBE_OK ), slice_hours=2.0 )
    sessions.work( WITH, "/wt/other", HANDLE, 10 )
    sessions.work( WITH, "/wt/other", HANDLE, 0.5 )
    assert [ call[ "timeout" ] for call in runner.calls ] == [ 7200, 1800 ] and runner.calls[ 0 ][ "cwd" ] == "/wt/other"


def test_seat_hours_are_the_wall_time_times_the_seats():
    sessions, _ = make( ( 0, PROBE_OK ), step=5400.0, seats=2 )
    assert sessions.work( WITH, "/wt/run1", HANDLE, 10 )[ "seat_hours" ] == 3.0


def test_a_session_that_stops_on_its_own_twice_in_a_row_has_finished_and_a_timeout_resets_the_count():
    sessions, _ = make( ( 0, PROBE_OK ), ( 127, "TimeoutExpired: ran out" ), ( 0, PROBE_OK ), ( 0, PROBE_OK ) )
    assert [ sessions.work( WITH, "/wt/run1", HANDLE, 10 )[ "finished" ] for _ in range( 4 ) ] == [ False, False, False, True ]


def test_a_timed_out_slice_is_not_a_failure():
    sessions, _ = make( ( 127, "TimeoutExpired: ran out" ) )
    assert sessions.work( WITH, "/wt/run1", HANDLE, 10 ) == { "seat_hours" : 1.0, "finished" : False, "seats" : 1 }


def agent_calls( *names ):
    """Return an assistant event that makes the named tool calls in one message."""
    return { "type" : "assistant", "message" : { "content" : [ { "type" : "tool_use", "id" : f"a{n}", "name" : name, "input" : {} } for n, name in enumerate( names ) ] } }


def test_seats_are_the_configured_seats_plus_the_most_subagent_calls_made_in_one_message():
    output = stream( agent_calls( "Agent" ), agent_calls( "Agent", "Task", "Bash" ), agent_calls( "Task" ) )
    sessions, _ = make( ( 0, output ), seats=2 )
    assert sessions.work( WITH, "/wt/run1", HANDLE, 10 )[ "seats" ] == 4


def test_a_slice_with_no_subagent_calls_reports_the_configured_seats():
    sessions, _ = make( ( 0, stream( agent_calls( "Bash" ) ) ), seats=3 )
    assert sessions.work( WITH, "/wt/run1", HANDLE, 10 )[ "seats" ] == 3


def test_a_slice_that_ends_with_an_error_before_its_time_is_refused_with_the_output_tail():
    sessions, _ = make( ( 1, "\n".join( f"line {n}" for n in range( 40 ) ) ) )
    with pytest.raises( err.HarnessError ) as caught: sessions.work( WITH, "/wt/run1", HANDLE, 10 )
    assert caught.value.code == err.SESSION_FAILED and "line 39" in caught.value.detail and "line 5 " not in caught.value.detail and sessions.slices == 0


def test_the_defaults_are_the_real_runner_clock_and_environment():
    import time
    from lupin_mcp.reuse_harness import commands
    sessions = session.Sessions( "k" )
    assert ( sessions.runner, sessions.clock, sessions.environ ) == ( commands.run_command, time.monotonic, os.environ )


FAKE_CLAUDE = '''#!{python}
import json, sys
argv = sys.argv
denied = argv[ argv.index( "--disallowedTools" ) + 1 ].split( "," ) if "--disallowedTools" in argv else []
tools = [ "Bash", "Read", "Skill" ] + [ tool for tool in ( "mcp__cosa-voice__check_exists", "mcp__cosa-voice__fetch_similar", "mcp__cosa-voice__read_capability" ) if tool not in denied ]
skills = [] if "Skill(reuse-reviewer)" in denied else [ "reuse-reviewer" ]
print( json.dumps( {{ "type" : "system", "subtype" : "init", "tools" : tools, "skills" : skills }} ) )
for name in [ tool for tool in tools if tool.startswith( "mcp__" ) and tool + " " in argv[ argv.index( "-p" ) + 1 ] ]:
    print( json.dumps( {{ "type" : "assistant", "message" : {{ "content" : [ {{ "type" : "tool_use", "id" : "t1", "name" : name, "input" : {{}} }} ] }} }} ) )
    print( json.dumps( {{ "type" : "user", "message" : {{ "content" : [ {{ "type" : "tool_result", "tool_use_id" : "t1", "content" : json.dumps( {{ "status" : "ok", "stats" : {{ "attempts_answered" : 1 }} }} ) }} ] }} }} ) )
print( json.dumps( {{ "type" : "result", "subtype" : "success", "is_error" : False }} ) )
'''


@pytest.fixture
def fake_claude( tmp_path ):
    """Write a fake CLI that honours deny rules, and return its path."""
    path = tmp_path / "claude"
    path.write_text( FAKE_CLAUDE.format( python=sys.executable ) )
    path.chmod( path.stat().st_mode | stat.S_IXUSR )
    return str( path )


@pytest.mark.parametrize( "arm", [ arms.ARM_WITH, arms.ARM_WITHOUT ] )
def test_the_arm_proof_of_the_harness_passes_through_the_port_against_a_real_subprocess( fake_claude, arm ):
    sessions = session.Sessions( "k", claude=fake_claude, environ=dict( os.environ ) )
    sessions.bind( os.getcwd(), HANDLE )
    config   = arms.build_session_config( arm, "stub-opus-a" )
    answers  = arms.verify_arm( arm, config, sessions )
    assert answers == { surface : arm == arms.ARM_WITH for surface in arms.SURFACES }


def test_a_missing_command_ends_a_real_probe_in_session_start():
    sessions = session.Sessions( "k", claude="/no/such/claude", environ=dict( os.environ ) )
    sessions.bind( os.getcwd(), HANDLE )
    assert code_of( lambda: sessions.probe( WITH, arms.SURFACE_CHECK_EXISTS ) ) == err.SESSION_START


def test_the_probe_and_the_working_session_run_in_the_same_permission_mode_with_the_same_deny_rules():
    sessions, runner = make( ( 0, PROBE_OK ) )
    sessions.probe( WITHOUT, arms.SURFACE_CHECK_EXISTS )
    sessions.work( WITHOUT, "/wt/run1", HANDLE, 5 )
    probe, work = runner.calls[ 0 ][ "argv" ], runner.calls[ 1 ][ "argv" ]
    for argv in ( probe, work ):
        assert argv[ argv.index( "--permission-mode" ) + 1 ] == session.PERMISSION_MODE == "bypassPermissions"
        assert argv[ argv.index( "--disallowedTools" ) + 1 ].split( "," ) == arms.deny_rules_of( arms.ARM_WITHOUT )


def test_a_chosen_permission_mode_reaches_the_probe_and_the_working_session_alike():
    sessions, runner = make( ( 0, PROBE_OK ), permission_mode="acceptEdits" )
    sessions.probe( WITH, arms.SURFACE_CHECK_EXISTS )
    sessions.work( WITH, "/wt/run1", HANDLE, 5 )
    assert [ call[ "argv" ][ call[ "argv" ].index( "--permission-mode" ) + 1 ] for call in runner.calls ] == [ "acceptEdits", "acceptEdits" ]


def test_the_setting_sources_flag_carries_the_configs_sources_and_not_a_fixed_list():
    sessions, runner = make( ( 0, PROBE_OK ) )
    sessions.probe( WITH, arms.SURFACE_CHECK_EXISTS )
    sessions.probe( dict( WITH, setting_sources=[ "project" ] ), arms.SURFACE_CHECK_EXISTS )
    values = [ call[ "argv" ][ call[ "argv" ].index( "--setting-sources" ) + 1 ] for call in runner.calls ]
    assert values == [ "project,local", "project" ] and "user" not in values[ 0 ]


def test_the_first_prompt_tells_the_builder_to_keep_everything_inside_the_client_folder():
    from lupin_mcp.reuse_harness import worktree
    sessions, runner = make( ( 0, PROBE_OK ) )
    sessions.work( WITH, "/wt/run1", HANDLE, 5 )
    prompt = runner.calls[ 0 ][ "argv" ][ 2 ]
    assert worktree.CLIENT_ROOT in prompt and "package.json" in prompt and "A change anywhere else ends the run" in prompt
    assert "experiment_acceptance" in prompt and "$EXPERIMENT_SERVER_URL" in prompt


REAL_INIT = json.load( open( os.path.join( os.path.dirname( __file__ ), "..", "fixtures", "reuse_harness", "real-init-event-claude-2.1.310.json" ) ) )


def test_the_captured_real_init_event_has_the_fields_the_probe_reads_and_shows_a_denied_tool_leaving_the_tool_list():
    """Captured from claude 2.1.310 with --disallowedTools "Bash,Skill(reuse-reviewer)"."""
    assert ( REAL_INIT[ "type" ], REAL_INIT[ "subtype" ] ) == ( "system", "init" ) and isinstance( REAL_INIT[ "tools" ], list )
    assert "Bash" not in REAL_INIT[ "tools" ] and "Read" in REAL_INIT[ "tools" ]
    assert session.init_of( session.events_of( json.dumps( REAL_INIT ) ) ) == REAL_INIT


def test_the_real_init_event_lists_the_reviewer_skill_though_its_deny_rule_was_set_so_the_folder_removal_is_what_hides_it():
    assert "reuse-reviewer" in REAL_INIT[ "skills" ] and "reuse-reviewer" in REAL_INIT[ "slash_commands" ]
    assert session.surface_listed( REAL_INIT, arms.SURFACE_REVIEWER ) is True
    assert session.surface_answered( json.dumps( REAL_INIT ), arms.SURFACE_REVIEWER ) is True


def test_the_real_init_event_offers_no_reuse_tool_because_that_environment_had_no_cosa_voice():
    for surface in arms.SURFACES[ :3 ]:
        assert session.surface_listed( REAL_INIT, surface ) is False
        assert session.surface_answered( json.dumps( REAL_INIT ), surface ) is False


SLOW_CLAUDE = '''#!{python}
import json, sys, time
print( json.dumps( {{ "type" : "system", "subtype" : "init", "tools" : [], "skills" : [] }} ), flush=True )
calls = [ {{ "type" : "tool_use", "id" : f"a{{n}}", "name" : "Agent", "input" : {{}} }} for n in range( 3 ) ]
print( json.dumps( {{ "type" : "assistant", "message" : {{ "content" : calls }} }} ), flush=True )
time.sleep( 30 )
'''


def test_a_slice_cut_off_by_its_time_limit_still_counts_the_subagents_it_started_before_the_cut( tmp_path ):
    """A subprocess prints three parallel Agent calls, then overruns: seats read 1 + 3."""
    script = tmp_path / "claude"
    script.write_text( SLOW_CLAUDE.format( python=sys.executable ) )
    script.chmod( script.stat().st_mode | stat.S_IXUSR )
    sessions = session.Sessions( "k", claude=str( script ), environ=dict( os.environ ), slice_hours=2.0 / 3600 )
    sessions.bind( str( tmp_path ), HANDLE )
    work = sessions.work( WITH, str( tmp_path ), HANDLE, 10 )
    assert work[ "seats" ] == 4 and work[ "finished" ] is False and sessions.stops == 0


def test_a_probe_keeps_its_output_for_the_caller_and_a_probe_that_could_not_start_keeps_nothing():
    sessions, _ = make( ( 0, PROBE_OK ) )
    assert sessions.last_output is None
    sessions.probe( WITH, arms.SURFACE_CHECK_EXISTS )
    assert sessions.last_output == PROBE_OK
    broken, _ = make( ( 127, "FileNotFoundError: claude" ) )
    with pytest.raises( err.HarnessError ): broken.probe( WITH, arms.SURFACE_CHECK_EXISTS )
    assert broken.last_output is None


def test_the_brief_names_a_plan_file_the_tree_holds():
    """The brief names the round-3 plan, so a moved plan reddens this before a run is paid for."""
    import cosa.utils.util as cu
    named = [ word for word in session.BRIEF.split() if word.startswith( "src/rnd/" ) ]
    assert len( named ) == 1 and named[ 0 ].endswith( "-generic-plan-round-1.md" )
    assert os.path.isfile( os.path.join( cu.get_project_root(), named[ 0 ] ) )


def test_the_lockfile_sentence_is_in_every_arms_brief_exactly_once_and_word_for_word():
    sentence = "Commit package-lock.json with your package.json: the client is installed from it alone, and without it the client does not build. "
    assert session.LOCKFILE_LINE == sentence
    assert len( session.BRIEFS ) == 4
    for brief in session.BRIEFS.values(): assert brief.count( sentence ) == 1
    assert session.BRIEF.count( sentence ) == 1 and session.BRIEF_CORE.count( sentence ) == 1


UNKNOWN = "<tool_use_error>Unknown skill: reuse-reviewer</tool_use_error>"


def test_the_skill_tool_saying_the_reviewer_is_unknown_means_not_reached_when_the_init_event_does_not_list_it():
    unlisted = init( tools=[ "Skill" ], skills=[], slash_commands=[] )
    assert session.surface_answered( stream( tool_use( "Skill", skill="reuse-reviewer" ), tool_result( content=UNKNOWN, is_error=True ), first=unlisted ), arms.SURFACE_REVIEWER ) is False


def test_the_same_unknown_skill_result_still_answers_when_the_init_event_lists_the_reviewer_and_other_errors_of_the_skill_do():
    assert session.surface_answered( stream( tool_use( "Skill", skill="reuse-reviewer" ), tool_result( content=UNKNOWN, is_error=True ) ), arms.SURFACE_REVIEWER ) is True
    unlisted = init( tools=[ "Skill" ], skills=[], slash_commands=[] )
    for text in ( "<tool_use_error>The skill failed to start</tool_use_error>", "Unknown skill: simplify" ):
        assert session.surface_answered( stream( tool_use( "Skill", skill="reuse-reviewer" ), tool_result( content=text, is_error=True ), first=unlisted ), arms.SURFACE_REVIEWER ) is True


def test_an_unknown_skill_error_is_a_refusal_for_the_reviewer_only():
    name = arms.DENY_RULES[ arms.SURFACE_CHECK_EXISTS ]
    assert session.surface_answered( blind( tool_use( name ), tool_result( content=UNKNOWN, is_error=True ) ), arms.SURFACE_CHECK_EXISTS ) is True


def test_a_skill_result_that_merely_contains_the_unknown_skill_phrase_but_is_not_an_error_still_answers():
    unlisted = init( tools=[ "Skill" ], skills=[], slash_commands=[] )
    assert session.surface_answered( stream( tool_use( "Skill", skill="reuse-reviewer" ), tool_result( content=UNKNOWN ), first=unlisted ), arms.SURFACE_REVIEWER ) is True


def fresh_need():
    """A pattern for the check_exists prompt, with a random check word after the need."""
    return re.escape( session.PROBE_PROMPTS[ arms.SURFACE_CHECK_EXISTS ] ).replace( re.escape( session.PROBE_NEED ), re.escape( session.PROBE_NEED ) + r" \(check [0-9a-f]{12}\)" )


def test_each_check_exists_probe_asks_a_need_no_stored_answer_fits():
    first, second = ( session.probe_prompt( arms.SURFACE_CHECK_EXISTS ) for _ in range( 2 ) )
    assert first != second and re.fullmatch( fresh_need(), first ) and re.fullmatch( fresh_need(), second )
    assert f'need "{session.PROBE_NEED} (check abc)"' in session.probe_prompt( arms.SURFACE_CHECK_EXISTS, "abc" )
    for surface in ( arms.SURFACE_FETCH_SIMILAR, arms.SURFACE_READ_CAPABILITY, arms.SURFACE_REVIEWER ):
        assert session.probe_prompt( surface ) == session.PROBE_PROMPTS[ surface ]


@pytest.mark.parametrize( "stats", [ None, {}, { "attempts_answered" : 0, "cache_hits" : 40 } ] )
def test_a_check_exists_answer_no_jev_call_backed_fails_the_arm_check( stats, capsys ):
    answer = { "status" : "ok", "cause" : "NO_MATCH", "causes" : [ "NO_MATCH" ] }
    if stats is not None: answer[ "stats" ] = stats
    assert session.surface_worked( called( json.dumps( answer ), False ), arms.SURFACE_CHECK_EXISTS ) is False
    assert "no answer from the Jev server" in capsys.readouterr().err


def test_a_surface_that_asks_jev_nothing_needs_no_jev_attempt():
    output = called( json.dumps( { "status" : "ok", "pages" : { "configuration" : "# Configuration" } } ), False, surface=arms.SURFACE_READ_CAPABILITY )
    assert session.surface_worked( output, arms.SURFACE_READ_CAPABILITY ) is True


def test_the_lookup_probes_ask_about_the_host_pages_the_run_starts_with():
    stem, name = session.PROBE_ENTRY.rsplit( ".", 1 )
    relative   = f"{stem.removeprefix( 'src.lupin_app.static.' ).replace( '.', '/' )}.js"
    assert relative in worktree.HOST_FILES
    with open( os.path.join( cu.get_project_root(), worktree.CLIENT_ROOT, relative ), encoding="utf-8" ) as handle: assert f"function {name}(" in handle.read()
    for surface in ( arms.SURFACE_CHECK_EXISTS, arms.SURFACE_FETCH_SIMILAR ): assert 'language "ts"' in session.PROBE_PROMPTS[ surface ]
