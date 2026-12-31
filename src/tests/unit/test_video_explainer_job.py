"""The video explainer job: what its session is told, and what happens with what it leaves."""

import asyncio
import json
import types

import pytest

from cosa.agents.video_explainer import cosa_interface, job as job_mod
from cosa.rest import agentic_job_factory as factory
from cosa.rest.agentic_job_factory import SubmitRefused

ID = dict( user_id="u1", user_email="rick@example.com", session_id="s1" )


@pytest.fixture
def said( monkeypatch ):
    """Record the job's progress notes instead of sending them."""
    notes = []

    async def _notify( message, **kwargs ):
        notes.append( message )

    monkeypatch.setattr( cosa_interface, "notify_progress", _notify )
    return notes


@pytest.fixture
def root( tmp_path, monkeypatch ):
    """A project root and INI limits for one run."""
    monkeypatch.setattr( job_mod, "cu", types.SimpleNamespace( get_project_root=lambda: str( tmp_path ) ) )
    monkeypatch.setattr( job_mod, "required_positive_int", lambda key: { "video explainer max turns": 7, "video explainer timeout seconds": 9 }[ key ] )
    import cosa.rest.routers.docs_files as docs
    monkeypatch.setattr( docs, "_get_scope_registry", lambda: { "lupin": types.SimpleNamespace( root="/var/lupin" ) } )
    return tmp_path


def _job( result=None, success=True, **kw ):
    """A job whose stand-in session writes `result` where the prompt says to."""
    tasks, queued = [], []

    async def _session( task ):
        tasks.append( task )
        path = task.prompt.split( "Your last step is to write " )[ 1 ].split( " holding" )[ 0 ]
        if result is not None:
            with open( path, "w" ) as handle: handle.write( result if isinstance( result, str ) else json.dumps( result ) )
        return types.SimpleNamespace( success=success, error="boom" )

    def _queue( scene_file ):
        queued.append( scene_file )
        return "px-1"

    job = job_mod.VideoExplainerJob( "the queue", run_session=_session, queue_preview=_queue, **ID, **kw )
    return job, tasks, queued


def test_a_named_scene_file_is_queued_for_preview( root, said ):
    job, tasks, queued = _job( { "scene_file": " lupin/src/docs/explainers/x.scenes.json " } )
    answer = asyncio.run( job._execute() )
    assert queued == [ "lupin/src/docs/explainers/x.scenes.json" ]
    assert answer == "The explainer draft is ready and its preview is queued."
    assert job.artifacts[ "scene_file" ] == queued[ 0 ] and "px-1" in job.artifacts[ "abstract" ]
    assert len( said ) == 1


def test_the_task_carries_the_topic_limits_and_refusals( root, said ):
    job, tasks, _ = _job( { "stopped": "no answer" } )
    asyncio.run( job._execute() )
    task = tasks[ 0 ]
    assert ( task.max_turns, task.timeout_seconds, task.project ) == ( 7, 9, "lupin" )
    assert task.disallowed_tools[ :4 ] == job_mod.NO_COMMIT_TOOLS and "Bash(git commit:*)" in task.disallowed_tools
    for part in ( "<topic>\nthe queue\n</topic>", job_mod.SKILL_PATH, job.id_hash, "    lupin: /var/lupin", "Never run git commit" ):
        assert part in task.prompt, part


def test_a_stopped_session_queues_nothing( root, said ):
    job, _, queued = _job( { "stopped": "Nobody answered; the explainer is saved." } )
    assert asyncio.run( job._execute() ) == "No explainer preview was queued. Nobody answered; the explainer is saved."
    assert queued == [] and job.artifacts[ "abstract" ] == "Nobody answered; the explainer is saved."


@pytest.mark.parametrize( "result", [ None, "not json", [ 1 ], {}, { "scene_file": "  " }, { "stopped": 3 } ] )
def test_an_unusable_result_fails( root, said, result ):
    job, _, queued = _job( result )
    with pytest.raises( RuntimeError ):
        asyncio.run( job._execute() )
    assert queued == []


def test_a_failed_session_fails_the_job( root, said ):
    job, _, queued = _job( { "scene_file": "lupin/x.scenes.json" }, success=False )
    with pytest.raises( RuntimeError, match="the Claude session failed: boom" ):
        asyncio.run( job._execute() )
    assert queued == []


def test_cancel_before_the_session_runs_nothing( root, said ):
    job, tasks, _ = _job()
    job._cancel_requested = True
    assert asyncio.run( job._execute() ) == job_mod.CANCELLED
    assert tasks == []


def test_cancel_during_the_session_queues_nothing( root, said ):
    job, _, queued = _job( { "scene_file": "lupin/x.scenes.json" } )
    inner = job.run_session

    async def _cancels( task ):
        job._cancel_requested = True
        return await inner( task )

    job.run_session = _cancels
    assert asyncio.run( job._execute() ) == job_mod.CANCELLED
    assert queued == []


def test_the_display_strings_and_do_all( root, said ):
    job, _, _ = _job( { "stopped": "x" } )
    assert job.last_question_asked == "[Video explainer] the queue"
    assert job.id_hash.startswith( "vx" ) and job.cost_summary is None
    assert job.do_all().startswith( "No explainer preview was queued." )
    assert cosa_interface._get_sender_id( "abc" ).endswith( "#abc" )


def test_without_a_stand_in_the_dispatcher_runs_the_task( monkeypatch ):
    import cosa.orchestration.claude_code as orchestration

    class _Dispatcher:
        def __init__( self, on_message ): on_message( "t", {} )
        async def dispatch( self, task ): return f"ran {task}"

    monkeypatch.setattr( orchestration, "ClaudeCodeDispatcher", _Dispatcher )
    job = job_mod.VideoExplainerJob( "t", **ID )
    assert asyncio.run( job._dispatch( "T" ) ) == "ran T"


def _real_queue( monkeypatch, ask_flow ):
    """A job with no queue stand-in, over a fake app and factory."""
    import sys
    built, submitted = [], []
    app = types.ModuleType( "lupin_app.main" )
    app.ask_flow = None if ask_flow is None else types.SimpleNamespace( submit=lambda **kw: submitted.append( kw ) )
    import lupin_app
    monkeypatch.setitem( sys.modules, "lupin_app.main", app )
    monkeypatch.setattr( lupin_app, "main", app, raising=False )

    def _create( command, args, *rest, **kw ):
        built.append( ( command, args ) )
        return types.SimpleNamespace( id_hash="px-9" )

    monkeypatch.setattr( factory, "create_agentic_job", _create )
    return job_mod.VideoExplainerJob( "t", **ID ), built, submitted


def test_the_real_queue_submits_the_ordinary_preview( monkeypatch ):
    job, built, submitted = _real_queue( monkeypatch, object() )
    assert job._queue( "lupin/x.scenes.json" ) == "px-9"
    assert built == [ ( "agent router go to process explainer", { "scene_file": "lupin/x.scenes.json" } ) ]
    assert submitted[ 0 ][ "user_email" ] == "rick@example.com"


def test_the_real_queue_without_an_ask_flow_fails( monkeypatch ):
    job, built, _ = _real_queue( monkeypatch, None )
    with pytest.raises( RuntimeError, match="not queued" ):
        job._queue( "lupin/x.scenes.json" )
    assert built == []


def _build( args, monkeypatch, admin=True ):
    def _require( email, reason="" ):
        if not admin: raise ValueError( reason )

    monkeypatch.setattr( factory, "_require_admin_person", _require )
    return factory.create_agentic_job( "agent router go to video process explainer", args, "u1", "rick@example.com", "s1" )


def test_the_factory_builds_the_job( monkeypatch ):
    job = _build( { "topic": "  holds  " }, monkeypatch )
    assert isinstance( job, job_mod.VideoExplainerJob ) and job.topic == "holds"
    assert job.routing_command == "agent router go to video process explainer"


@pytest.mark.parametrize( "args,admin", [ ( {}, True ), ( { "topic": " " }, True ), ( { "topic": "holds" }, False ) ] )
def test_the_factory_refuses( monkeypatch, args, admin ):
    with pytest.raises( SubmitRefused ):
        _build( args, monkeypatch, admin=admin )


def test_the_session_is_held_to_the_skills_files_and_program( root, said ):
    job, tasks, _ = _job( { "stopped": "x" } )
    asyncio.run( job._execute() )
    task = tasks[ 0 ]
    run  = f"{root}/io/video-explainer/{job.id_hash}"
    assert task.permission_mode == "dontAsk" and task.working_dir == run
    assert task.allowed_tools == (
        job_mod.HOST_COMMAND,
        "Read(//var/lupin/**/docs/**)", "Read(//var/lupin/*.md)",
        f"Read(/{root}/.claude/skills/**)", f"Read(/{root}/io/process-explainer/**)", f"Read(/{run}/**)",
        "Edit(//var/lupin/**/docs/explainer*/**)", f"Edit(/{run}/result.json)",
    )
    assert task.cli_flags == ( "--tools", job_mod.BUILT_IN_TOOLS, "--setting-sources", "", "--strict-mcp-config" )
    assert set( job_mod.NO_SECRET_READS ) < set( task.disallowed_tools )


def test_the_session_is_told_where_the_program_and_the_repos_are( root, said ):
    job, tasks, _ = _job( { "stopped": "x" } )
    asyncio.run( job._execute() )
    assert dict( tasks[ 0 ].env_vars ) == { "LUPIN_ROOT": str( root ), "PYTHONPATH": f"{root}/src", "LUPIN_EXTERNAL_PROJECTS": "/var" }


def test_only_one_session_runs_at_a_time( root, said ):
    first, _, queued = _job( { "scene_file": "lupin/x.scenes.json" } )
    second, tasks, _ = _job( { "stopped": "x" } )
    inner = first.run_session

    async def _while_held( task ):
        assert job_mod.session_running()
        with pytest.raises( RuntimeError, match=job_mod.BUSY ):
            await second._execute()
        return await inner( task )

    first.run_session = _while_held
    asyncio.run( first._execute() )
    assert queued == [ "lupin/x.scenes.json" ] and tasks == [] and not job_mod.session_running()


def test_a_failed_session_frees_the_slot( root, said ):
    job, _, _ = _job( success=False )
    with pytest.raises( RuntimeError ):
        asyncio.run( job._execute() )
    assert not job_mod.session_running()
