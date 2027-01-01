"""The closed agy call: what it sends, what its folder may hold, and what it refuses."""

import json
import os
import tempfile

import pytest

from cosa.orchestration.agy import closed_call, runtime
from cosa.repo.doc_lint import model_transport as mt

AGENT_FILE = ".agents/agents/a-reader.md"
HOLDS      = [ ".agents", ".agents/agents", AGENT_FILE ]
AGENT_TEXT = "---\nname: a-reader\ntools: []\n---\nRead.\n"


class Done:
    """Stand-in for subprocess.CompletedProcess."""

    def __init__( self, stdout="", returncode=0, stderr="" ):
        self.stdout     = stdout
        self.returncode = returncode
        self.stderr     = stderr


class StandIn:
    """Stand-in for subprocess.run that records each model call and what its folder holds."""

    def __init__( self, act=None, returncode=0, stderr="", **over ):
        self.act, self.returncode, self.stderr, self.over = act, returncode, stderr, over
        self.calls = []

    def __call__( self, argv, **options ):
        if argv[ 1: ] == [ "--version" ]: return Done( "1.6.0\n" )
        cwd   = options.pop( "cwd" )
        holds = sorted( os.path.relpath( os.path.join( where, name ), cwd ) for where, folders, files in os.walk( cwd ) for name in folders + files )
        agent = open( os.path.join( cwd, holds[ -1 ] ), encoding="utf-8" ).read()
        self.calls.append( { "argv": argv, "options": options, "cwd": cwd, "holds": holds, "agent": agent } )
        if self.act is not None: self.act( cwd )
        result = { "conversation_id": "c", "status": "SUCCESS", "response": " yes \n", "duration_seconds": 1, "num_turns": 1, "usage": {}, **self.over }
        return Done( '{"event":"init","init":{"permission_mode":"strict"}}\n' + json.dumps( { "event": "result", "result": result } ), self.returncode, self.stderr )


@pytest.fixture
def agy_bin( tmp_path ):
    path = tmp_path / "agy"
    path.write_bytes( b"#!/bin/sh\n" )
    path.chmod( 0o755 )
    return str( path )


@pytest.fixture
def parent( tmp_path ):
    folder = tmp_path / "parent"
    folder.mkdir()
    return folder


def run( runner, agy_bin, parent, **over ):
    wanted = { "model": "m", "agent": "a-reader", "agent_text": AGENT_TEXT, "may_hold": HOLDS, "timeout_seconds": 5, "agy_bin": agy_bin,
               "pinned_fingerprint": runtime.binary_fingerprint( agy_bin ), "runner": runner, "parent": parent, **over }
    return closed_call.run_closed_agy( "a prompt", **wanted )


def test_the_folder_holds_the_callers_agent_and_is_gone_afterwards( agy_bin, parent ):
    agy    = StandIn()
    result = run( agy, agy_bin, parent )
    call   = agy.calls[ 0 ]
    assert result.response == " yes \n"
    assert call[ "holds" ] == HOLDS
    assert call[ "agent" ] == AGENT_TEXT
    assert call[ "argv" ][ -2: ] == [ "--agent", "a-reader" ]
    assert os.path.dirname( call[ "cwd" ] ) == str( parent )
    assert os.listdir( parent ) == []


def test_with_no_parent_the_folder_is_made_in_the_systems_temporary_folder( agy_bin, parent, monkeypatch ):
    monkeypatch.setattr( tempfile, "tempdir", str( parent ) )
    agy = StandIn()
    run( agy, agy_bin, None )
    assert os.path.dirname( agy.calls[ 0 ][ "cwd" ] ) == str( parent )


def test_a_file_the_caller_allows_is_not_a_change( agy_bin, parent ):
    agy = StandIn( act=lambda cwd: open( os.path.join( cwd, "note.txt" ), "w" ).close() )
    assert run( agy, agy_bin, parent, may_hold=HOLDS + [ "note.txt" ] ).response == " yes \n"


def replace_agent( cwd ): open( os.path.join( cwd, AGENT_FILE ), "a" ).write( "more" )


def link_agent( cwd ):
    path = os.path.join( cwd, AGENT_FILE )
    os.rename( path, cwd + "-moved" )
    os.symlink( cwd + "-moved", path )


@pytest.mark.parametrize( "act, words", [
    ( lambda cwd: open( os.path.join( cwd, "note.txt" ), "w" ).close(), r"^changed its scratch directory, which now holds: .*'note.txt'" ),
    ( lambda cwd: os.mkdir( os.path.join( cwd, "empty" ) ), r"^changed its scratch directory, which now holds: .*'empty'" ),
    ( lambda cwd: os.remove( os.path.join( cwd, AGENT_FILE ) ), r"^changed its scratch directory, which now holds: \['.agents', '.agents/agents'\]" ),
    ( replace_agent, "^changed its scratch directory" ),
    ( link_agent, "^changed its scratch directory" ),
    ( lambda cwd: open( os.path.join( cwd, AGENT_FILE ), "wb" ).write( b"\xff" ), "^left an agent definition that cannot be read back: " ),
], ids=[ "a file", "an empty folder", "no agent", "other agent text", "a linked agent", "an unreadable agent" ] )
def test_a_changed_folder_refuses_the_answer( agy_bin, parent, act, words ):
    with pytest.raises( closed_call.FolderChanged, match=words ): run( StandIn( act ), agy_bin, parent )


def test_a_folder_that_cannot_be_listed_refuses_the_answer( agy_bin, parent, monkeypatch ):
    def walk( top, onerror ):
        onerror( PermissionError( "no listing" ) )
        yield
    agy = StandIn( act=lambda cwd: monkeypatch.setattr( closed_call.os, "walk", walk ) )
    with pytest.raises( closed_call.FolderChanged, match="^left a scratch directory that cannot be listed: no listing$" ): run( agy, agy_bin, parent )
    assert os.listdir( parent ) == []


def test_a_refused_tool_action_refuses_the_answer_before_the_folder_is_judged( agy_bin, parent ):
    agy = StandIn( act=lambda cwd: os.mkdir( os.path.join( cwd, "empty" ) ), denied_actions=[ { "action": "write_file" } ] )
    with pytest.raises( closed_call.ActionDenied, match=r"^tried tool actions and was refused them: \[\{'action': 'write_file'\}\]$" ): run( agy, agy_bin, parent )


def test_a_folder_that_cannot_be_made_stops_the_call( agy_bin, parent ):
    agy = StandIn()
    with pytest.raises( closed_call.ClosedCallError, match="^could not make its scratch directory: " ): run( agy, agy_bin, parent / "absent" )
    assert agy.calls == []


def test_an_agent_definition_that_cannot_be_written_stops_the_call( agy_bin, parent ):
    agy = StandIn()
    with pytest.raises( closed_call.ClosedCallError, match="^could not write its agent definition: " ): run( agy, agy_bin, parent, agent="a" * 300 )
    assert agy.calls == []
    assert os.listdir( parent ) == []


@pytest.mark.parametrize( "stderr, error", [ ( "UNAVAILABLE (code 503)", runtime.AgyUnavailable ), ( "quota", runtime.AgyCallError ) ] )
def test_agys_own_failure_comes_through_and_the_folder_is_removed( agy_bin, parent, stderr, error ):
    with pytest.raises( error ) as caught: run( StandIn( returncode=1, stderr=stderr ), agy_bin, parent )
    assert type( caught.value ) is error
    assert os.listdir( parent ) == []


def test_a_changed_program_comes_through( agy_bin, parent ):
    with pytest.raises( runtime.AgyBinaryChanged ): run( StandIn(), agy_bin, parent, pinned_fingerprint={ "path": agy_bin } )


def test_the_documentation_check_sends_the_same_call_as_before_the_move( agy_bin, parent, monkeypatch ):
    """The command line, input, options, folder and agent text, written out in full."""
    monkeypatch.setattr( mt, "AGY_SCRATCH_PARENT", str( parent ) )
    agy = StandIn()
    try:
        mt.configure_agy( agy_bin, runner=agy )
        assert mt._agy_call_once( "gemini-x", "SYSTEM\n\nuser \"q\"\n", 120 ) == "yes"
    finally:
        mt.configure_claude()
        mt.AGY_USAGE.clear()
    call = agy.calls[ 0 ]
    assert call[ "argv" ] == [
        os.path.realpath( agy_bin ), "-p=", "--model", "gemini-x", "--print-timeout", "120s", "--new-project", "--disable-slash-commands",
        "--input-format", "stream-json", "--output-format", "stream-json", "--settings", '{"agentMode": "", "toolPermission": "strict"}',
        "--agent", "lupin-text-only" ]
    assert call[ "options" ] == {
        "input"          : '{"event": "user", "message": {"role": "user", "content": "SYSTEM\\n\\nuser \\"q\\"\\n"}}\n',
        "capture_output" : True,
        "text"           : True,
        "encoding"       : "utf-8",
        "timeout"        : 180,
        "env"            : { "AGY_CLI_FORCE_FILE_TOKEN_STORAGE" : "1", **os.environ, "AGY_CLI_DISABLE_AUTO_UPDATE" : "true" }
    }
    assert call[ "holds" ] == [ ".agents", ".agents/agents", ".agents/agents/lupin-text-only.md" ]
    assert call[ "agent" ].endswith( "---\nYou answer from the text you are given and nothing else. You have no tools.\n" )
    assert os.path.basename( call[ "cwd" ] ).startswith( "agy-call-" )


def test_the_documentation_checks_error_keeps_the_cause_it_had_before_the_move( agy_bin, parent, monkeypatch ):
    monkeypatch.setattr( mt, "AGY_SCRATCH_PARENT", str( parent ) )
    def spoil( cwd ): open( os.path.join( cwd, ".agents/agents/lupin-text-only.md" ), "wb" ).write( b"\xff" )
    try:
        mt.configure_agy( agy_bin, runner=StandIn( spoil ) )
        with pytest.raises( mt.ModelCallError, match="^model call to gemini-x left an agent definition that cannot be read back: " ) as caught: mt._agy_call_once( "gemini-x", "q", 120 )
    finally:
        mt.configure_claude()
        mt.AGY_USAGE.clear()
    assert type( caught.value.__cause__ ) is UnicodeDecodeError
