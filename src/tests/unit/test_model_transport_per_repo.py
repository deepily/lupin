"""
The per-repo `model transport` setting and the routes it picks.

The routes are the duplicate-check judge's backend and the purpose-line writer.

Isolation contract:
    - No real agy and no model: an agy call goes through FakeAgy, a stand-in for subprocess.run that records
      every call, and a Claude call through a stand-in query_fn that records every call. Each route test
      asserts that the stand-in it expects was called and that the other one was not.
    - The agy binary that is fingerprinted is a file under tmp_path, never the installed agy.
    - Every test ends with the transport back on Claude and an empty agy token tally.
    - No test touches a GPU, the network or a server.
"""
import asyncio
import json
import pathlib
import subprocess

import pytest

from cosa.config.configuration_manager import ConfigurationManager
from cosa.repo import code_health_settings as chs
from cosa.repo.doc_lint import model_transport as mt
from cosa.repo.duplicate_check import judge
from cosa.repo.duplicate_check.proof import proof_cli
from cosa.repo.symindex import candidate_build as cb
from cosa.repo.symindex.candidates import purpose_lines as pl
from cosa.repo.symindex.candidates.errors import CandidateError, DEPENDENCY_MISSING

ARGS = ( "config_path=/src/conf/lupin-app.ini splainer_path=/src/conf/lupin-app-splainer.ini "
         "config_block_id=Lupin:+Development" )
REPO = "scratch-agy-repo"


class Done:
    """Stand-in for subprocess.CompletedProcess."""

    def __init__( self, stdout="" ):
        self.returncode = 0
        self.stdout     = stdout
        self.stderr     = ""


# Captured on the test VM on 8 December 2026 with `agy models` (agy 1.5.26); its "Fetching" line goes to stderr.
AGY_MODELS = ( pathlib.Path( __file__ ).parent / "fixtures" / "agy-models-1-5-26.stdout.txt" ).read_text( encoding="utf-8" )


class Failed( Done ):
    """A finished call that exited 1."""

    def __init__( self ):
        super().__init__()
        self.returncode = 1


class FakeAgy:
    """Stand-in for subprocess.run that answers as agy does and records every model call."""

    def __init__( self, answer="ok" ):
        self.answer = answer
        self.calls  = []

    def __call__( self, argv, **kwargs ):
        if argv[ 1: ] == [ "--version" ]: return Done( stdout="1.5.25\n" )
        if argv[ 1: ] == [ "models" ]: return Done( stdout=AGY_MODELS )
        self.calls.append( { "model": argv[ argv.index( "--model" ) + 1 ], "prompt": json.loads( kwargs[ "input" ] )[ "message" ][ "content" ] } )
        result = { "conversation_id": "c-1", "status": "SUCCESS", "response": self.answer, "duration_seconds": 1.0, "num_turns": 1,
                   "usage": { "input_tokens": 1, "output_tokens": 1, "total_tokens": 2 } }
        return Done( stdout='{"event":"init","init":{"permission_mode":"strict"}}\n' + json.dumps( { "event": "result", "result": result } ) + "\n" )


def claude_query( calls, text="claude said" ):
    """Return a stand-in for the SDK query that records its prompt and answers with text."""
    async def query_fn( prompt, options ):
        calls.append( { "model": options.model, "prompt": prompt } )
        yield mt.AssistantMessage( content=[ mt.TextBlock( text=text ) ], model=options.model )
    return query_fn


@pytest.fixture( autouse=True )
def claude_again_afterwards( tmp_path, monkeypatch ):
    parent = tmp_path / "agy-run-scratch"
    parent.mkdir()
    monkeypatch.setattr( mt, "AGY_SCRATCH_PARENT", str( parent ) )
    yield
    mt.configure_claude()
    mt.AGY_USAGE.clear()


@pytest.fixture
def config( monkeypatch ):
    """The real manager over the real INI; a fresh singleton before and after."""
    monkeypatch.setenv( "LUPIN_CONFIG_MGR_CLI_ARGS", ARGS )
    mgr = ConfigurationManager( env_var_name="LUPIN_CONFIG_MGR_CLI_ARGS", _reset_singleton=True )
    yield mgr
    ConfigurationManager( env_var_name="LUPIN_CONFIG_MGR_CLI_ARGS", _reset_singleton=True )


@pytest.fixture
def agy_bin( tmp_path ):
    path = tmp_path / "agy"
    path.write_bytes( b"#!/bin/sh\n" )
    path.chmod( 0o755 )
    return str( path )


@pytest.fixture
def checkout( tmp_path ):
    root = tmp_path / REPO
    root.mkdir()
    return root


def put_transport( config, value, name=REPO ):
    config.set_config( chs.repo_key( name, chs.MODEL_TRANSPORT_KIND ), value )


# ---- the setting ------------------------------------------------------------------------------------------------

def test_the_settings_words_are_model_transports_own():
    assert chs.MODEL_TRANSPORTS == mt.TRANSPORTS and chs.DEFAULT_MODEL_TRANSPORT == "claude"
    assert chs.MODEL_TRANSPORT_KIND in chs.PER_REPO_KINDS


@pytest.mark.parametrize( "value, expected", [ ( "", "claude" ), ( "claude", "claude" ), ( "agy", "agy" ), ( "  agy ", "agy" ) ] )
def test_the_setting_reads_claude_agy_and_blank_as_claude( config, value, expected ):
    put_transport( config, value )
    assert chs.repo_model_transport( config, REPO ) == expected


def test_an_absent_setting_reads_as_claude( config ):
    assert chs.repo_model_transport( config, "no-such-repo-anywhere" ) == "claude"


@pytest.mark.parametrize( "value", [ "gemini", "AGY", "claude,agy" ] )
def test_an_unknown_setting_is_refused_naming_the_key_never_read_as_claude( config, value ):
    put_transport( config, value )
    with pytest.raises( chs.CodeHealthSettingError, match=f"external repo {REPO} model transport: '{value}' is not one of claude, agy" ):
        chs.repo_model_transport( config, REPO )


BUILDER = "unified-headless-wrapper-builder"


def test_the_committed_ini_routes_the_kernel_builder_to_agy_and_never_to_claude( config, tmp_path ):
    """The kernel builder's model calls go to agy, never to the VM's claude."""
    clone = tmp_path / BUILDER
    clone.mkdir()
    assert chs.repo_model_transport( config, BUILDER ) == "agy"
    assert chs.checkout_model_transport( clone, config ) == "agy"
    assert chs.repo_model_transport( config, "lupin" ) == "claude", "the control: the same reader still answers claude for Lupin"
    model = chs.model_id( chs.PURPOSE_AGY_MODEL_KEY, config )
    assert model == "gemini-flash-next"
    assert not model.startswith( ( "claude", "fable", "opus", "sonnet", "haiku" ) ), "the agy writer must name a Gemini model, not a Claude one through agy"


def test_a_checkout_reads_the_setting_of_its_own_folder_name( config, checkout ):
    put_transport( config, "agy" )
    assert chs.checkout_model_transport( checkout, config ) == "agy"
    assert chs.checkout_model_transport( checkout ) == "agy"          # with no config, the process's own manager, the same singleton
    put_transport( config, "claude" )
    assert chs.checkout_model_transport( checkout ) == "claude"


# ---- the judge's backend ----------------------------------------------------------------------------------------

def test_claude_builds_the_max_plan_backend_and_its_call_goes_to_claude_not_agy( agy_bin ):
    claude, fake = [], FakeAgy()
    backend = judge.backend_for( "claude", query_fn=claude_query( claude ), agy_bin=agy_bin, agy_runner=fake )
    assert isinstance( backend, judge.MaxPlanBackend ) and mt.TRANSPORT == "claude"
    assert asyncio.run( backend.complete( "stub-opus-a", "sys", "user" ) ) == "claude said"
    assert claude == [ { "model": "stub-opus-a", "prompt": "user" } ] and fake.calls == []


def test_agy_builds_the_agy_backend_and_its_call_goes_to_agy_not_claude( agy_bin ):
    claude, fake = [], FakeAgy( answer="agy said" )
    backend = judge.backend_for( "agy", query_fn=claude_query( claude ), agy_bin=agy_bin, agy_runner=fake )
    assert isinstance( backend, judge.AgyBackend ) and mt.TRANSPORT == "agy"
    assert ( backend.name, backend.server_label, backend.temperature_record ) == ( "agy", "agy:1.5.25", "unsettable:agy" )
    assert backend.binding.startswith( f"agy={agy_bin}|" )
    assert asyncio.run( backend.complete( "gemini-3.5-flash", "the system", "the user" ) ) == "agy said"
    assert fake.calls == [ { "model": "gemini-3.5-flash", "prompt": "the system" + mt.AGY_PROMPT_JOIN + "the user" } ] and claude == []
    assert judge.ledger_binding( "2.1 (Claude Code)", backend ) == "2.1 (Claude Code)|agy|agy:1.5.25"


def test_the_agy_backend_refuses_once_the_transport_was_switched_back_to_claude( agy_bin ):
    fake    = FakeAgy()
    backend = judge.AgyBackend( agy_bin, runner=fake )
    mt.configure_claude()
    with pytest.raises( RuntimeError, match="the agy judge backend found the model transport set to 'claude'" ):
        asyncio.run( backend.complete( "gemini-3.5-flash", "s", "u" ) )
    assert fake.calls == []


def test_the_agy_backend_answers_from_synchronous_code_and_refuses_the_same_way( agy_bin ):
    fake    = FakeAgy( "agy said" )
    backend = judge.AgyBackend( agy_bin, runner=fake, who="a named caller" )
    assert backend.complete_sync( "gemini-3.5-flash", "the system", "the user" ) == "agy said"
    assert fake.calls == [ { "model": "gemini-3.5-flash", "prompt": "the system" + mt.AGY_PROMPT_JOIN + "the user" } ]
    mt.configure_claude()
    with pytest.raises( RuntimeError, match="a named caller found the model transport set to 'claude'" ):
        backend.complete_sync( "gemini-3.5-flash", "s", "u" )
    assert len( fake.calls ) == 1


def test_an_unusable_agy_binary_is_refused_and_the_transport_stays_claude( tmp_path ):
    with pytest.raises( ValueError, match="is not usable" ):
        judge.backend_for( "agy", agy_bin=str( tmp_path / "absent" ), agy_runner=FakeAgy() )
    assert mt.TRANSPORT == "claude"


def test_an_unknown_transport_has_no_backend():
    with pytest.raises( ValueError, match="no judge backend for the model transport 'gemini'" ):
        judge.backend_for( "gemini" )


# ---- the shared wiring picks the backend from the checked repo's setting -----------------------------------------

@pytest.mark.parametrize( "value, expected", [ ( "", "claude" ), ( "agy", "agy" ) ] )
def test_the_wiring_hands_the_checked_repos_transport_to_the_backend_builder( config, checkout, monkeypatch, value, expected ):
    put_transport( config, value )
    seen = []
    monkeypatch.setattr( proof_cli.judge, "backend_for", lambda transport, models=None: seen.append( transport ) or f"BACKEND-{transport}" )
    wiring = proof_cli.base_wiring( ".", lambda defs: [], 1, object(), root=checkout )
    assert seen == [ expected ] and wiring[ "backend" ] == f"BACKEND-{expected}"


def test_the_wiring_with_an_agy_repo_routes_the_judge_call_to_agy( config, checkout, monkeypatch, agy_bin ):
    put_transport( config, "agy" )
    fake = FakeAgy( answer="agy ruled" )
    real = judge.backend_for
    monkeypatch.setattr( proof_cli.judge, "backend_for", lambda transport, models=None: real( transport, agy_bin=agy_bin, agy_runner=fake, models=models ) )
    backend = proof_cli.base_wiring( ".", lambda defs: [], 1, object(), root=checkout )[ "backend" ]
    assert asyncio.run( backend.complete( "gemini-3.5-flash", "s", "u" ) ) == "agy ruled" and len( fake.calls ) == 1


def _agy_wiring( config, checkout, monkeypatch, agy_bin, fake ):
    put_transport( config, "agy" )
    real = judge.backend_for
    monkeypatch.setattr( proof_cli.judge, "backend_for", lambda transport, models=None: real( transport, agy_bin=agy_bin, agy_runner=fake, models=models ) )
    return proof_cli.base_wiring( ".", lambda defs: [], 1, object(), root=checkout )[ "backend" ]


def test_the_committed_agy_judge_model_is_the_claude_judges_model_at_medium_effort( config ):
    assert ( chs.model_id( chs.JUDGE_MODEL_KEY, config ), chs.model_id( chs.AGY_JUDGE_MODEL_KEY, config ) ) == ( "claude-opus-5-5", "opus-5.5-medium" )     # model-literal: pins the committed pair


def test_the_agy_wiring_sends_the_judge_model_under_agys_own_name( config, checkout, monkeypatch, agy_bin ):
    fake    = FakeAgy( answer="ruled" )
    backend = _agy_wiring( config, checkout, monkeypatch, agy_bin, fake )
    asked   = chs.model_id( chs.JUDGE_MODEL_KEY, config )
    assert asyncio.run( backend.complete( asked, "s", "u" ) ) == "ruled"
    assert backend.complete_sync( asked, "s", "u" ) == "ruled"
    assert [ c[ "model" ] for c in fake.calls ] == [ "opus-5.5-medium", "opus-5.5-medium" ]
    assert backend.server_label == "agy:1.5.25:opus-5.5-medium"


def test_an_agy_judge_model_agy_does_not_list_fails_at_start_with_no_model_call( config, checkout, monkeypatch, agy_bin ):
    config.set_config( chs.AGY_JUDGE_MODEL_KEY, "opus-9-typo" )
    fake = FakeAgy()
    with pytest.raises( ValueError, match="agy does not know the model 'opus-9-typo'.*duplicate check agy judge model.*opus-5.5-medium" ):
        _agy_wiring( config, checkout, monkeypatch, agy_bin, fake )
    assert fake.calls == [] and mt.TRANSPORT == "claude"


def test_a_blank_agy_judge_model_is_refused_naming_the_key( config, checkout, monkeypatch, agy_bin ):
    config.set_config( chs.AGY_JUDGE_MODEL_KEY, "" )
    with pytest.raises( chs.CodeHealthSettingError, match="duplicate check agy judge model" ):
        _agy_wiring( config, checkout, monkeypatch, agy_bin, FakeAgy() )


@pytest.mark.parametrize( "answer, words", [
    ( Done( stdout="" ),            "named no model" ),
    ( Done( stdout="Sign in first\n" ), "named no model" ),
    ( Failed(),                     "agy models failed: exit=1" ),
    ( subprocess.TimeoutExpired( "agy", 60 ), "agy models timed out" ),
    ( OSError( "no such file" ),    "agy models could not be started" ),
] )
def test_a_model_list_that_cannot_be_read_fails_at_start( agy_bin, answer, words ):
    def runner( argv, **kwargs ):
        if isinstance( answer, BaseException ): raise answer
        return answer
    with pytest.raises( ValueError, match=words ):
        judge.AgyBackend( agy_bin, runner=runner, models={ "stub-judge": "opus-5.5-medium" } )
    assert mt.TRANSPORT == "claude"


def test_the_wiring_refuses_an_unknown_transport( config, checkout ):
    put_transport( config, "gemini" )
    with pytest.raises( chs.CodeHealthSettingError, match="model transport" ):
        proof_cli.base_wiring( ".", lambda defs: [], 1, object(), root=checkout )


# ---- the agy purpose-line writer --------------------------------------------------------------------------------

PY_SOURCE = '''import os


def first( a ):
    """Doc."""
    return a + 1


class Second:
    def method( self ):
        return 2


def broken_neighbour():
    return 3
'''


def entry( ident, file, line, pin=None ):
    return { "id": ident, "file": file, "line": line, "pin": pin or ident + "-pin", "sig": "", "doc": "", "scope": "public" }


@pytest.fixture
def tree( checkout ):
    ( checkout / "pkg" ).mkdir()
    ( checkout / "pkg" / "mod.py" ).write_text( PY_SOURCE, encoding="utf-8" )
    ( checkout / "pkg" / "bad.py" ).write_text( "def oops(:\n" + "\n".join( f"x{n} = {n}" for n in range( 200 ) ) + "\n", encoding="utf-8" )
    ( checkout / "web.ts" ).write_text( "\n".join( f"line {n}" for n in range( 1, 201 ) ) + "\n", encoding="utf-8" )
    ( checkout / "latin.py" ).write_bytes( b"def f():\n    return '\xff'\n" )
    return checkout


def answer_for( user ):
    """Answer every entry id named in the prompt, the way a model would."""
    ids = [ line[ len( "id: " ): ] for line in user.splitlines() if line.startswith( "id: " ) ]
    return json.dumps( [ { "id": i, "purpose": f"Does the work of {i}." } for i in ids ] )


class Asker:
    """Stand-in for the writer's ask: records each prompt and answers it."""

    def __init__( self, replies=None ):
        self.replies = list( replies ) if replies is not None else None
        self.calls   = []

    def __call__( self, system, user ):
        self.calls.append( ( system, user ) )
        return answer_for( user ) if self.replies is None else self.replies.pop( 0 )


def bodies( user ):
    """Return { id: source } from one writer prompt."""
    found = {}
    for block in user.split( "\n\n<entry_" )[ 0: ]:
        lines = block.splitlines()
        ident = next( l for l in lines if l.startswith( "id: " ) )[ 4: ]
        found[ ident ] = "\n".join( lines[ lines.index( "source:" ) + 1:-1 ] )
    return found


def test_the_writer_sends_a_python_definitions_whole_body_and_no_more( tree ):
    ask    = Asker()
    writer = cb.AgyPurposeWriter( tree, [ entry( "first", "pkg/mod.py", 4 ), entry( "method", "pkg/mod.py", 10 ) ], ask )
    got    = writer( [ "first", "method" ] )
    assert got == { "first": "Does the work of first.", "method": "Does the work of method." }
    system, user = ask.calls[ 0 ]
    assert system == cb.AGY_PROMPT_TEXT and len( ask.calls ) == 1
    sent = bodies( user )
    assert sent[ "first" ] == 'def first( a ):\n    """Doc."""\n    return a + 1'
    assert sent[ "method" ] == "    def method( self ):\n        return 2"
    assert "file: pkg/mod.py" in user


def test_a_line_that_opens_no_definition_or_a_file_that_does_not_parse_or_is_not_python_sends_a_window( tree ):
    ask    = Asker()
    writer = cb.AgyPurposeWriter( tree, [ entry( "imp", "pkg/mod.py", 1 ), entry( "oops", "pkg/bad.py", 1 ), entry( "ts", "web.ts", 5 ) ], ask )
    writer( [ "imp", "oops", "ts" ] )
    sent = bodies( ask.calls[ 0 ][ 1 ] )
    assert sent[ "imp" ] == "\n".join( PY_SOURCE.splitlines()[ 0:cb.AGY_SOURCE_LINES ] )
    assert len( sent[ "oops" ].splitlines() ) == cb.AGY_SOURCE_LINES and sent[ "oops" ].startswith( "def oops(:" )
    assert sent[ "ts" ].splitlines() == [ f"line {n}" for n in range( 5, 5 + cb.AGY_SOURCE_LINES ) ]


def test_a_long_definition_is_cut_to_the_character_cap( checkout, monkeypatch ):
    ( checkout / "long.py" ).write_text( "def big():\n" + "\n".join( "    x = 1" for _ in range( 50 ) ) + "\n", encoding="utf-8" )
    monkeypatch.setattr( cb, "AGY_SOURCE_CHARS", 30 )
    ask = Asker()
    cb.AgyPurposeWriter( checkout, [ entry( "big", "long.py", 1 ) ], ask )( [ "big" ] )
    assert bodies( ask.calls[ 0 ][ 1 ] )[ "big" ] == ( "def big():\n" + "\n".join( "    x = 1" for _ in range( 3 ) ) )[ :30 ]


def test_an_id_with_no_readable_source_is_not_sent_and_with_none_left_nothing_is_called( tree ):
    ask     = Asker()
    entries = [ entry( "gone", "pkg/missing.py", 1 ), entry( "past", "pkg/mod.py", 999 ), entry( "zero", "pkg/mod.py", 0 ), entry( "latin", "latin.py", 1 ),
                entry( "first", "pkg/mod.py", 4 ) ]
    writer  = cb.AgyPurposeWriter( tree, entries, ask )
    assert writer( [ "gone", "past", "zero", "latin" ] ) == {} and ask.calls == []
    assert writer( [ "gone", "first" ] ) == { "first": "Does the work of first." }
    assert list( bodies( ask.calls[ 0 ][ 1 ] ) ) == [ "first" ]


def test_each_file_is_read_once( tree, monkeypatch ):
    reads = []
    real  = pathlib.Path.read_text
    monkeypatch.setattr( pathlib.Path, "read_text", lambda self, **kw: reads.append( self.name ) or real( self, **kw ) )
    cb.AgyPurposeWriter( tree, [ entry( "first", "pkg/mod.py", 4 ), entry( "method", "pkg/mod.py", 10 ) ], Asker() )( [ "first", "method" ] )
    assert reads == [ "mod.py" ]


def test_the_entries_are_wrapped_in_tags_a_source_cannot_close( tree ):
    ask = Asker()
    cb.AgyPurposeWriter( tree, [ entry( "first", "pkg/mod.py", 4 ) ], ask )( [ "first" ] )
    user = ask.calls[ 0 ][ 1 ]
    assert user.startswith( "<entry_" ) and user.rstrip().endswith( ">" ) and "</entry_" in user


def test_a_fenced_reply_is_read_and_an_invented_id_is_ignored( tree ):
    reply = "```json\n" + json.dumps( [ { "id": "first", "purpose": "Adds one." }, { "id": "invented", "purpose": "Nothing." } ] ) + "\n```"
    got   = cb.AgyPurposeWriter( tree, [ entry( "first", "pkg/mod.py", 4 ) ], Asker( [ reply ] ) )( [ "first" ] )
    assert got == { "first": "Adds one." }


def test_a_bad_reply_is_saved_and_asked_once_more( tree, monkeypatch ):
    saved = []
    monkeypatch.setattr( cb.jor, "save_raw_response", lambda text, label: saved.append( text ) or "/saved/1" )
    ask   = Asker( [ "not json", json.dumps( [ { "id": "first", "purpose": "Adds one." } ] ) ] )
    assert cb.AgyPurposeWriter( tree, [ entry( "first", "pkg/mod.py", 4 ) ], ask )( [ "first" ] ) == { "first": "Adds one." }
    assert saved == [ "not json" ] and len( ask.calls ) == 2 and ask.calls[ 0 ] == ask.calls[ 1 ]


def test_two_bad_replies_raise_naming_the_saved_file( tree, monkeypatch ):
    monkeypatch.setattr( cb.jor, "save_raw_response", lambda text, label: "/saved/2" )
    with pytest.raises( ValueError, match="not valid JSON after a retry .*/saved/2" ):
        cb.AgyPurposeWriter( tree, [ entry( "first", "pkg/mod.py", 4 ) ], Asker( [ "no", "still no" ] ) )( [ "first" ] )


@pytest.mark.parametrize( "reply", [ json.dumps( { "id": "first" } ), json.dumps( [ { "id": "first" } ] ), json.dumps( [ "first" ] ) ] )
def test_a_reply_that_is_not_a_list_of_id_and_purpose_is_refused( tree, reply ):
    with pytest.raises( ValueError, match="not a list of" ):
        cb.AgyPurposeWriter( tree, [ entry( "first", "pkg/mod.py", 4 ) ], Asker( [ reply ] ) )( [ "first" ] )


def test_the_version_names_the_writer_that_wrote_the_line():
    assert cb.writer_version_of( cb.AgyPurposeWriter( ".", [], Asker() ) ) == cb.AGY_WRITER_VERSION == "agy-1"
    assert cb.writer_version_of( lambda ids: {} ) == cb.WRITER_VERSION == "bounded-cc-1"


def write_index( folder, entries ):
    """Write a generation folder holding symbols-all.jsonl; returns its symbols.jsonl path."""
    folder.mkdir( parents=True )
    ( folder / "symbols-all.jsonl" ).write_text( "".join( json.dumps( e ) + "\n" for e in entries ), encoding="utf-8" )
    return folder / "symbols.jsonl"


def test_a_line_the_agy_writer_wrote_is_stored_under_the_agy_version( tree, tmp_path ):
    index  = write_index( tmp_path / "gen", [ entry( "first", "pkg/mod.py", 4 ) ] )
    screen = pl.Screen( lambda entries: ( entries, [] ), lambda record: [] )
    store  = tmp_path / "store" / "purpose.jsonl"
    cb.sample_purposes( tree, cb.AgyPurposeWriter( tree, [ entry( "first", "pkg/mod.py", 4 ) ], Asker() ), store, 1, screen=screen, index=index )
    rows = [ json.loads( line ) for line in store.read_text( encoding="utf-8" ).splitlines() ]
    assert [ ( r[ "pin" ], r[ "writer_version" ] ) for r in rows ] == [ ( "first-pin", "agy-1" ) ]


# ---- building the agy writer, and choosing between the two writers -----------------------------------------------

def test_the_agy_writer_built_from_settings_sends_its_call_to_agy_with_the_configured_model( config, tree, tmp_path, agy_bin ):
    config.set_config( chs.PURPOSE_AGY_MODEL_KEY, "gemini-3.5-flash" )
    index  = write_index( tmp_path / "gen", [ entry( "first", "pkg/mod.py", 4 ), { **entry( "nested", "pkg/mod.py", 4 ), "scope": "nested" } ] )
    fake   = FakeAgy( answer=json.dumps( [ { "id": "first", "purpose": "Adds one to a number." } ] ) )
    writer = cb.make_agy_writer( tree, index=str( index ), runner=fake, config=config, agy_bin=agy_bin )
    assert isinstance( writer, cb.AgyPurposeWriter ) and mt.TRANSPORT == "agy" and list( writer.by_id ) == [ "first" ]
    assert writer( [ "first" ] ) == { "first": "Adds one to a number." }
    assert len( fake.calls ) == 1 and fake.calls[ 0 ][ "model" ] == "gemini-3.5-flash"
    assert fake.calls[ 0 ][ "prompt" ].startswith( cb.AGY_PROMPT_TEXT + mt.AGY_PROMPT_JOIN ) and "return a + 1" in fake.calls[ 0 ][ "prompt" ]


def test_the_agy_writer_reads_the_ensured_index_and_the_storage_config_by_default( config, tree, tmp_path, agy_bin, monkeypatch ):
    config.set_config( chs.PURPOSE_AGY_MODEL_KEY, "gemini-3.5-flash" )
    index = write_index( tmp_path / "gen", [ entry( "first", "pkg/mod.py", 4 ) ] )
    seen  = []
    monkeypatch.setattr( cb.sx_build, "ensure", lambda root: seen.append( root ) or index.parent )
    monkeypatch.setattr( cb.sp, "build_config", lambda: config )
    writer = cb.make_agy_writer( tree, runner=FakeAgy(), agy_bin=agy_bin )
    assert seen == [ tree ] and list( writer.by_id ) == [ "first" ]


def test_the_agy_writer_refuses_a_blank_model_key_before_touching_agy( config, tree, agy_bin ):
    config.set_config( chs.PURPOSE_AGY_MODEL_KEY, "" )
    with pytest.raises( CandidateError ) as caught:
        cb.make_agy_writer( tree, index="unused", runner=FakeAgy(), config=config, agy_bin=agy_bin )
    assert caught.value.code == DEPENDENCY_MISSING and chs.PURPOSE_AGY_MODEL_KEY in caught.value.detail and mt.TRANSPORT == "claude"


def test_the_agy_writer_refuses_an_unusable_binary( config, tree, tmp_path ):
    config.set_config( chs.PURPOSE_AGY_MODEL_KEY, "gemini-3.5-flash" )
    with pytest.raises( CandidateError ) as caught:
        cb.make_agy_writer( tree, index="unused", runner=FakeAgy(), config=config, agy_bin=str( tmp_path / "absent" ) )
    assert caught.value.code == DEPENDENCY_MISSING and "is not usable" in caught.value.detail


def test_the_agy_writer_refuses_to_call_once_the_transport_was_switched_back_to_claude( config, tree, tmp_path, agy_bin ):
    config.set_config( chs.PURPOSE_AGY_MODEL_KEY, "gemini-3.5-flash" )
    fake   = FakeAgy()
    writer = cb.make_agy_writer( tree, index=str( write_index( tmp_path / "gen", [ entry( "first", "pkg/mod.py", 4 ) ] ) ), runner=fake, config=config, agy_bin=agy_bin )
    mt.configure_claude()
    with pytest.raises( RuntimeError, match="the agy purpose-line writer found the model transport set to 'claude'" ):
        writer( [ "first" ] )
    assert fake.calls == []


@pytest.mark.parametrize( "value, expected", [ ( "", "job" ), ( "claude", "job" ), ( "agy", "agy" ) ] )
def test_the_writer_follows_the_repos_setting( config, checkout, monkeypatch, value, expected ):
    put_transport( config, value )
    seen = []
    monkeypatch.setattr( cb, "make_job_writer", lambda *a, **k: seen.append( ( "job", a, k ) ) or "JOB" )
    monkeypatch.setattr( cb, "make_agy_writer", lambda *a, **k: seen.append( ( "agy", a, k ) ) or "AGY" )
    got = cb.make_writer( checkout, "http://s", { "E": "1" }, index="i", out_dir="o", agy_runner="R", config=config, agy_bin="B" )
    assert got == expected.upper() if expected == "agy" else got == "JOB"
    assert seen == ( [ ( "agy", ( checkout, ), { "index": "i", "runner": "R", "config": config, "agy_bin": "B" } ) ] if expected == "agy"
                     else [ ( "job", ( checkout, "http://s", { "E": "1" } ), { "index": "i", "out_dir": "o" } ) ] )


def test_the_writer_reads_the_storage_config_by_default( config, checkout, monkeypatch ):
    put_transport( config, "agy" )
    monkeypatch.setattr( cb.sp, "build_config", lambda: config )
    monkeypatch.setattr( cb, "make_agy_writer", lambda *a, **k: "AGY" )
    assert cb.make_writer( checkout, "http://s", {} ) == "AGY"


def test_an_unknown_setting_stops_the_writer_with_a_named_error( config, checkout ):
    put_transport( config, "gemini" )
    with pytest.raises( CandidateError ) as caught:
        cb.make_writer( checkout, "http://s", {}, config=config )
    assert caught.value.code == DEPENDENCY_MISSING and f"external repo {REPO} model transport" in caught.value.detail


def test_the_command_line_builds_its_writer_through_the_setting( monkeypatch, tmp_path ):
    seen = []
    monkeypatch.setattr( cb, "make_writer", lambda root, url, environ, index=None, out_dir=None: seen.append( root ) or ( lambda ids: {} ) )
    monkeypatch.setattr( cb, "sample_purposes", lambda root, writer, store, count, batch_size, index: { "ids": [] } )
    assert cb.main( [ "--root", str( tmp_path ), "--sample", "1", "--store", str( tmp_path / "s.jsonl" ) ], environ={} ) == 0
    assert seen == [ str( tmp_path ) ]
