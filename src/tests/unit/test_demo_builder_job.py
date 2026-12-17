"""Unit tests for the demo builder job and its factory door, model and card faked."""

import dataclasses
import json

import pytest

from cosa.agents.demo_builder import client as client_mod
from cosa.agents.demo_builder import cosa_interface
from cosa.agents.demo_builder import explore as explore_mod
from cosa.agents.demo_builder import folder as folder_mod
from cosa.agents.demo_builder import job as mod
from cosa.agents.demo_builder import script_card
from cosa.agents.demo_builder.config import KEY_MAP, DemoBuilderConfig
from cosa.agents.demo_narration import video_folder as folders
from cosa.agents.test_fix_expediter.state import VoiceGateTimeoutError
from cosa.agents.utils import agent_notification_dispatcher as dispatcher_mod
from cosa.rest import agentic_job_factory as factory
from cosa.rest import task_promotion_gate
from cosa.rest import user_service
from cosa.rest.job_state import JobState
from lupin_cli.notifications.notification_models import NotificationResponse, ResponseType
from lupin_mcp.demo_video import demo_replay

COMMAND = "agent router go to demo builder"
ADMIN   = { "uid": "u1", "email": "rick@example.com", "roles": [ "admin" ] }


@pytest.fixture
def root( tmp_path, monkeypatch ):
    # Only the videos root moves: the project root must stay real, or the INI file cannot be read.
    path = ( tmp_path / "io/demo-videos" ).resolve()
    monkeypatch.setattr( folders, "demo_root", lambda project_root=None: path )
    monkeypatch.setattr( demo_replay, "demo_root", lambda project_root=None: path )
    return path


LINES   = [ { "at": "title", "scene": "Opening card", "say": "Here it is." }, { "at": "1.1 open", "scene": "Scene 1, Open menu", "say": "Open the menu." } ]
SUMMARY = { "target_seconds": 120, "estimated_seconds": 94.6, "lines": LINES, "dropped": [ ], "refused": [ ],
            "scenes": [ { "number": 1, "name": "Open menu", "seconds": 12.2, "steps": [ "1.1 open" ], "stills": [ "stills/scene-1-1.png" ] } ] }


@pytest.fixture( autouse=True )
def tried( monkeypatch ):
    """Stands in for trying the scenes in a browser; the test sets what it returns."""
    tried = type( "Tried", ( ), { "calls": [ ], "summary": SUMMARY, "recorded": [ ], "while_recording": None } )()
    async def build( client, scene_list, directory, user_id, config, cancelled ):
        tried.calls.append( ( scene_list[ "demo_id" ], directory.name, user_id, cancelled() ) )
        if isinstance( tried.summary, Exception ): raise tried.summary
        return tried.summary
    monkeypatch.setattr( explore_mod, "build_script", build )
    async def record( directory, user_id, timeout, cancelled ):
        tried.recorded.append( ( directory.name, user_id, timeout, ( directory / "narration.txt" ).read_text() ) )
        if tried.while_recording: tried.while_recording()
        return not cancelled()
    monkeypatch.setattr( script_card, "record_demo", record )
    return tried


class FakeClient:
    """Answers each understanding call with the next reply."""

    def __init__( self, *replies ):
        self.replies = list( replies )
        self.asked   = [ ]

    async def call_with_json_output( self, system_prompt, user_message ):
        self.asked.append( user_message )
        return self.replies.pop( 0 )


def _reply( *names, extras=( ) ):
    return { "summary": f"Summary of {','.join( names )}",
             "facets": [ { "name": n, "shows": f"shows {n}" } for n in names ],
             "extras": [ { "name": n, "shows": f"shows {n}" } for n in extras ] }


@pytest.fixture
def desk( monkeypatch ):
    """Records every card and every question; the test queues the answers."""
    desk = type( "Desk", ( ), { "cards": [ ], "asked": [ ], "answers": [ ], "scripts": [ ], "edits": [ ] } )()
    async def notify( message, **kwargs ): desk.cards.append( ( message, kwargs, cosa_interface.TARGET_USER, cosa_interface.SENDER_ID ) )
    async def present( questions, **kwargs ):
        desk.asked.append( ( questions, kwargs ) )
        return { "answers": desk.answers.pop( 0 ) }
    async def edit( questions, message, **kwargs ):
        """Sends the boxes back with the next queued edit applied, or raises it."""
        desk.scripts.append( ( questions, message, kwargs ) )
        edit = desk.edits.pop( 0 ) if desk.edits else { }
        if isinstance( edit, Exception ): raise edit
        return { "answers": { **{ q[ "header" ]: q[ "default_value" ] for q in questions }, **edit } }
    monkeypatch.setattr( cosa_interface, "notify_progress", notify )
    monkeypatch.setattr( cosa_interface, "present_choices", present )
    monkeypatch.setattr( cosa_interface, "edit_texts", edit )
    return desk


def _answers( **over ):
    values = { "Keep": [ "Open menu" ], "Audience": "operators", "Length": "2 minutes", "Add": "Nothing to add" }
    values.update( over )
    return values


def _job( client, **over ):
    values = dict( brief="Show the logout button", user_id="u1", user_email="rick@example.com", session_id="s1", release="v1",
                   config=DemoBuilderConfig( model="m" ), client=client )
    values.update( over )
    return mod.DemoBuilderJob( **values )


def _scene_list( root ):
    ( path, ) = list( root.glob( "v1/demo-*/scenes.json" ) )
    return path, json.loads( path.read_text() )


def test_the_job_identifies_itself():
    job = _job( None, brief="x" * 100 )
    assert job.id_hash.startswith( "db-" ) and job.job_type == "demo_builder" and job.cost_summary is None
    assert job.last_question_asked == "[Demo builder] " + "x" * 80


def test_one_card_and_its_answers_make_the_scene_list( root, desk ):
    desk.answers.append( _answers( Keep=[ "Open menu", "Click logout" ], Extras=[ "Shortcut" ] ) )
    client = FakeClient( _reply( "Open menu", "Click logout", extras=[ "Shortcut" ] ) )
    job    = _job( client )
    sentence = job.do_all()
    path, scene_list = _scene_list( root )
    demo_id = path.parent.name
    assert sentence == f"Demo {demo_id} has a script of 1 scenes, about 95 seconds long. The silent video is in the gallery." and job.state == JobState.COMPLETED
    assert [ ( s[ "number" ], s[ "name" ], s[ "kind" ] ) for s in scene_list[ "scenes" ] ] == [ ( 1, "Open menu", "facet" ), ( 2, "Click logout", "facet" ), ( 3, "Shortcut", "extra" ) ]
    assert ( scene_list[ "brief" ], scene_list[ "audience" ], scene_list[ "length_seconds" ], scene_list[ "rounds" ], scene_list[ "notes" ] ) == ( "Show the logout button", "operators", 120, 1, "" )
    assert len( desk.asked ) == 1 and client.asked == [ "Brief: Show the logout button" ]
    questions, kwargs = desk.asked[ 0 ]
    assert [ q[ "header" ] for q in questions ] == [ "Keep", "Extras", "Audience", "Length", "Add" ]
    assert len( questions[ 0 ][ "options" ] ) == 3
    assert kwargs == { "timeout": 600, "abstract": "**Round 1.** Summary of Open menu,Click logout", "job_id": job.id_hash, "priority": "high" }


def _ready( demo_id ):
    """The two links a recorded demo is announced with."""
    return f"[Watch the silent video](/app/docs?path=lupin/io/demo-videos/v1/{demo_id}/video.webm), [Narrate ▶](/app/tasks/narrate?demo={demo_id})"


def test_the_job_tells_the_owner_where_the_scene_list_is( root, desk ):
    desk.answers.append( _answers() )
    job = _job( FakeClient( _reply( "Open menu" ) ) )
    job.do_all()
    path, _ = _scene_list( root )
    def link( name ): return f"[{name}](/app/docs?path=lupin/io/demo-videos/v1/{path.parent.name}/{name})"
    first = f"Scene list for {path.parent.name}: {link( 'scenes.json' )}\n\nFor operators, 2 minutes."
    note  = first + f"\n\nDemo {path.parent.name} has a script of 1 scenes, about 95 seconds long. {link( 'script.json' )}, {link( 'narration.txt' )}, {link( 'exploration.json' )}"
    folder = f"demo-videos/v1/{path.parent.name}"
    assert job.artifacts == { "scenes_path": f"{folder}/scenes.json", "script_path": f"{folder}/script.json", "video_path": f"{folder}/video.webm",
                              "abstract": f"{_ready( path.parent.name )}\n\n1. Open menu\n\n{note}" }
    assert [ ( m, k[ "priority" ], k[ "job_id" ] ) for m, k, _, _ in desk.cards ] == [
        ( "Reading the feature for the demo.", "low", job.id_hash ), ( "The demo scene list is ready, 1 scenes. Trying them out now.", "low", job.id_hash ),
        ( "Recording the demo now.", "low", job.id_hash ), ( "The silent demo video is ready to watch.", "low", job.id_hash ) ]
    assert [ card[ 1 ].get( "abstract" ) for card in desk.cards ] == [ None, first, None, job.artifacts[ "abstract" ] ]
    assert desk.cards[ 0 ][ 2 ] == "rick@example.com" and desk.cards[ 0 ][ 3 ].endswith( f"#{job.base_id}" )


def test_the_note_names_every_scene_left_out_and_every_refused_step( root, desk, tried ):
    desk.answers.append( _answers() )
    tried.summary = { **SUMMARY, "dropped": [ { "number": 2, "name": "Footer", "reason": "it ran long" } ], "refused": [ { "scene": "Footer", "step": "2.1 press", "reason": "may delete" } ] }
    job = _job( FakeClient( _reply( "Open menu" ) ) )
    assert job.do_all().endswith( "has a script of 1 scenes, 1 left out, about 95 seconds long. The silent video is in the gallery." )
    assert job.artifacts[ "abstract" ].endswith( "\n\n- Left out: Footer. Why: it ran long.\n\n- Refused step in Footer: 2.1 press. Why: may delete." )
    path, _ = _scene_list( root )
    assert tried.calls == [ ( path.parent.name, path.parent.name, "u1", False ) ]


def test_a_cancel_while_the_scenes_are_tried_keeps_the_scene_list( root, desk, tried ):
    desk.answers.append( _answers() )
    tried.summary = None
    job  = _job( FakeClient( _reply( "Open menu" ) ) )
    said = job.do_all()
    path, _ = _scene_list( root )
    assert said == f"Demo builder cancelled; only the scene list of {path.parent.name} was saved." and "script_path" not in job.artifacts


def test_a_failed_exploration_fails_the_job_and_keeps_the_scene_list( root, desk, tried ):
    desk.answers.append( _answers() )
    tried.summary = explore_mod.ExploreError( "no scene could be shown" )
    job = _job( FakeClient( _reply( "Open menu" ) ) )
    with pytest.raises( explore_mod.ExploreError, match="no scene" ): job.do_all()
    assert job.state == JobState.FAILED and _scene_list( root )[ 1 ][ "audience" ] == "operators"


def test_something_new_in_the_free_text_sends_a_second_card_built_on_the_first( root, desk ):
    desk.answers += [ _answers( Add="also show the timeout" ), _answers( Keep=[ "Open menu", "Timeout" ] ) ]
    client = FakeClient( _reply( "Open menu", "Click logout" ), _reply( "Open menu", "Timeout" ) )
    _job( client ).do_all()
    _, scene_list = _scene_list( root )
    assert len( desk.asked ) == 2 and desk.asked[ 1 ][ 1 ][ "abstract" ].startswith( "**Round 2.**" )
    assert "Kept: Open menu" in client.asked[ 1 ] and "He added: also show the timeout" in client.asked[ 1 ]
    assert [ s[ "name" ] for s in scene_list[ "scenes" ] ] == [ "Open menu", "Timeout" ] and scene_list[ "rounds" ] == 2


def test_nothing_new_means_one_card_only( root, desk ):
    desk.answers.append( _answers() )
    client = FakeClient( _reply( "Open menu" ) )
    _job( client ).do_all()
    assert len( desk.asked ) == 1 and len( client.asked ) == 1


def test_the_last_round_keeps_its_free_text_as_a_note_and_asks_no_more( root, desk ):
    desk.answers.append( _answers( Add="leave out the footer" ) )
    _job( FakeClient( _reply( "Open menu" ) ), config=DemoBuilderConfig( model="m", max_card_rounds=1 ) ).do_all()
    _, scene_list = _scene_list( root )
    assert len( desk.asked ) == 1 and scene_list[ "notes" ] == "leave out the footer" and scene_list[ "rounds" ] == 1
    assert desk.cards[ 1 ][ 1 ][ "abstract" ].endswith( "\n\nNot acted on: leave out the footer" )


def test_a_facet_he_kept_is_offered_again_when_the_model_forgets_it( root, desk ):
    desk.answers += [ _answers( Extras=[ "Shortcut" ], Add="also the timeout" ), _answers( Keep=[ "Open menu", "Timeout" ], Extras=[ "Shortcut" ] ) ]
    client = FakeClient( _reply( "Open menu", "Click logout", extras=[ "Shortcut" ] ), _reply( "Timeout" ) )
    _job( client ).do_all()
    _, scene_list = _scene_list( root )
    assert "Kept: Open menu; Shortcut" in client.asked[ 1 ]
    questions, kwargs = desk.asked[ 1 ]
    assert [ [ o[ "label" ] for o in q[ "options" ] ] for q in questions[ :2 ] ] == [ [ "Open menu", "Timeout", "None of these" ], [ "Shortcut", "None of these" ] ]
    assert "You kept: Open menu; Shortcut. Tick them again to keep them." in kwargs[ "abstract" ] and "You added: also the timeout" in kwargs[ "abstract" ]
    assert [ s[ "name" ] for s in scene_list[ "scenes" ] ] == [ "Open menu", "Timeout", "Shortcut" ]


@pytest.mark.parametrize( "over, said", [
    ( { "Keep": [ "Open menu", "show the timeout" ] }, "show the timeout" ), ( { "Extras": [ "the dark theme" ] }, "the dark theme" ),
    ( { "Keep": [ "None of these" ], "Add": "show the footer" }, "show the footer" ), ( { "Length": "quick" }, "length: quick" ),
    ( { "Keep": [ "None of these" ], "Add": "Suggest other ideas" }, "suggest different facets and extras" ),
] )
def test_text_written_under_any_question_reaches_the_model_and_sends_a_second_card( root, desk, over, said ):
    desk.answers += [ _answers( **over ), _answers() ]
    client = FakeClient( _reply( "Open menu", extras=[ "Shortcut" ] ), _reply( "Open menu" ) )
    _job( client ).do_all()
    assert len( desk.asked ) == 2 and f"He added: {said}" in client.asked[ 1 ]


def test_a_cancel_reaches_the_exploration_while_it_runs( root, desk, tried, monkeypatch ):
    seen = [ ]
    async def build( client, scene_list, directory, user_id, config, cancelled ):
        seen.append( cancelled() )
        job.request_cancel()
        seen.append( cancelled() )
    monkeypatch.setattr( explore_mod, "build_script", build )
    desk.answers.append( _answers() )
    job = _job( FakeClient( _reply( "Open menu" ) ) )
    job.do_all()
    assert seen == [ False, True ]


@pytest.mark.parametrize( "asks, sent", [ ( 1, 0 ), ( 2, 1 ) ] )
def test_a_cancel_during_a_model_call_sends_no_card_after_it( root, desk, asks, sent ):
    desk.answers.append( _answers( Add="more" ) )
    client = FakeClient( _reply( "Open menu" ), _reply( "Open menu" ) )
    job    = _job( client )
    answer = client.call_with_json_output
    async def call( system_prompt, user_message ):
        reply = await answer( system_prompt, user_message )
        if len( client.asked ) == asks: job.request_cancel()
        return reply
    client.call_with_json_output = call
    assert job.do_all() == "Demo builder cancelled; nothing was saved."
    assert len( desk.asked ) == sent and list( root.glob( "**/*" ) ) == [ ]


def test_a_cancel_while_the_card_waits_saves_nothing( root, desk, monkeypatch ):
    job = _job( FakeClient( _reply( "Open menu" ) ) )
    async def present( questions, **kwargs ):
        job.request_cancel()
        return { "answers": _answers() }
    monkeypatch.setattr( cosa_interface, "present_choices", present )
    assert job.do_all() == "Demo builder cancelled; nothing was saved." and list( root.glob( "**/*" ) ) == [ ]


@pytest.mark.parametrize( "cancel", [ True, False ] )
def test_a_card_nobody_answers_is_a_cancel_only_when_he_cancelled( root, desk, monkeypatch, cancel ):
    job = _job( FakeClient( _reply( "Open menu" ) ) )
    async def present( questions, **kwargs ):
        if cancel: job.request_cancel()
        raise VoiceGateTimeoutError( "nobody answered" )
    monkeypatch.setattr( cosa_interface, "present_choices", present )
    if cancel: assert job.do_all() == "Demo builder cancelled; nothing was saved."
    else:
        with pytest.raises( VoiceGateTimeoutError ): job.do_all()
    assert list( root.glob( "**/*" ) ) == [ ]


def test_a_length_written_in_the_first_round_is_offered_in_the_second( root, desk ):
    desk.answers += [ _answers( Length="95 seconds", Add="more" ), _answers() ]
    _job( FakeClient( _reply( "Open menu" ), _reply( "Open menu" ) ) ).do_all()
    ( lengths, ) = [ q[ "options" ] for q in desk.asked[ 1 ][ 0 ] if q[ "header" ] == "Length" ]
    assert lengths[ 0 ][ "label" ] == "95 seconds"


# ---- the real card door, with only the send replaced ---------------------------------------------------------

@pytest.fixture
def sent( monkeypatch ):
    """Keeps every request the real dispatcher builds; the test sets the response."""
    sent = type( "Sent", ( ), { "requests": [ ], "response": None } )()
    def send( request ):
        sent.requests.append( request )
        if isinstance( sent.response, Exception ): raise sent.response
        if request.response_type != ResponseType.OPEN_ENDED_BATCH: return sent.response
        return _response( response_value=json.dumps( { "answers": { q[ "header" ]: q[ "default_value" ] for q in request.response_options[ "questions" ] } } ) )
    async def quiet( message, **kwargs ): return None
    monkeypatch.setattr( dispatcher_mod, "_notify_user_sync", send )
    monkeypatch.setattr( cosa_interface, "notify_progress", quiet )
    return sent


def _response( **over ):
    values = dict( response_value=json.dumps( { "answers": _answers() } ), exit_code=0, status="responded" )
    values.update( over )
    return NotificationResponse( **values )


@pytest.mark.parametrize( "facets, extras", [ ( 1, 0 ), ( 1, 1 ), ( 8, 3 ) ] )
def test_every_card_the_model_can_cause_passes_the_real_notification_model( root, sent, facets, extras ):
    sent.response = _response()
    names = [ "Open menu" ] + [ f"Facet {n}" for n in range( 1, facets ) ]
    job   = _job( FakeClient( _reply( *names, extras=[ f"Extra {n}" for n in range( extras ) ] ) ) )
    job.do_all()
    request, script = sent.requests
    assert ( script.response_type, script.human_only, script.job_id ) == ( ResponseType.OPEN_ENDED_BATCH, True, job.id_hash )
    assert job.state == JobState.COMPLETED and request.priority.value == "high" and request.job_id == job.id_hash
    assert all( len( q[ "options" ] ) >= 2 for q in request.response_options[ "questions" ] )


@pytest.mark.parametrize( "over, source", [
    ( { "default_used": True }, "default" ), ( { "answered_by": { "user_id": "u9", "account_email": "bot@example.com", "method": "api_key" } }, "not_operator" ),
] )
def test_a_card_the_operator_did_not_answer_builds_nothing( root, sent, over, source ):
    sent.response = _response( **over )
    with pytest.raises( PermissionError, match=source ): _job( FakeClient( _reply( "Open menu" ) ) ).do_all()
    assert list( root.glob( "**/*" ) ) == [ ]


@pytest.mark.parametrize( "response, error, message", [
    ( _response( exit_code=2, response_value=None, is_timeout=True ), VoiceGateTimeoutError, "timeout" ),
    ( RuntimeError( "boom" ), RuntimeError, "could not be read" ), ( _response( response_value="not json" ), RuntimeError, "could not be read" ),
] )
def test_a_card_with_no_readable_answer_fails_without_a_folder( root, sent, response, error, message ):
    sent.response = response
    with pytest.raises( error, match=message ): _job( FakeClient( _reply( "Open menu" ) ) ).do_all()
    assert list( root.glob( "**/*" ) ) == [ ]


@pytest.mark.parametrize( "brief, message", [ ( "  ", "blank" ), ( None, "blank" ), ( "x" * 4001, "limit is 4000" ) ] )
def test_a_bad_brief_is_refused_before_any_model_call( root, desk, brief, message ):
    client = FakeClient()
    job    = _job( client, brief=brief )
    with pytest.raises( ValueError, match=message ): job.do_all()
    assert job.state == JobState.FAILED and client.asked == [ ] and list( root.glob( "**/*" ) ) == [ ]


@pytest.mark.parametrize( "over, message", [
    ( { "release": "../x" }, "folder name" ), ( { "config": DemoBuilderConfig( model="m", audiences="engineers" ) }, "demo builder audiences" ),
    ( { "config": DemoBuilderConfig( model="m", length_targets_seconds="60" ) }, "demo builder length targets seconds" ),
] )
def test_a_bad_release_or_card_setting_is_refused_before_any_model_call( root, desk, over, message ):
    client = FakeClient()
    with pytest.raises( ValueError, match=message ): _job( client, **over ).do_all()
    assert client.asked == [ ]


def test_a_cancelled_job_builds_nothing( root, desk ):
    job = _job( FakeClient() )
    job.request_cancel()
    assert job.do_all() == "Demo builder cancelled; nothing was saved."
    assert list( root.glob( "**/*" ) ) == [ ] and desk.cards == [ ]


def test_a_card_answered_with_nothing_kept_fails_the_job( root, desk ):
    desk.answers.append( _answers( Keep=[ "None of these" ] ) )
    job = _job( FakeClient( _reply( "Open menu" ) ) )
    with pytest.raises( ValueError, match="nothing was kept" ): job.do_all()
    assert job.state == JobState.FAILED and list( root.glob( "**/*" ) ) == [ ]


def test_defaults_come_from_the_ini_and_the_bounded_client( root, desk, monkeypatch ):
    desk.answers.append( _answers() )
    built = [ ]
    class Stand:
        def __init__( self, config, debug=False, verbose=False ): built.append( ( config.model, debug, verbose ) )
        async def call_with_json_output( self, system_prompt, user_message ): return _reply( "Open menu" )
    monkeypatch.setattr( client_mod, "DemoBuilderClient", Stand )
    monkeypatch.setattr( folder_mod, "required_text", lambda key, config_mgr: "v1" )
    job = _job( None, release=None, config=None, debug=True )
    job.do_all()
    assert built[ 0 ][ 0 ].startswith( "claude-" ) and built[ 0 ][ 1: ] == ( True, False )
    assert _scene_list( root )[ 0 ].parent.parent.name == "v1"


# ---- the factory door -----------------------------------------------------------------------------------------

def _build( args ):
    return factory.create_agentic_job( COMMAND, args, "u1", "rick@example.com", "s1" )


def test_the_factory_builds_the_job_for_an_admin( monkeypatch ):
    monkeypatch.setattr( user_service, "get_user_by_email", lambda email: ADMIN )
    monkeypatch.setattr( task_promotion_gate, "approver_persona_for_account", lambda email: "rick" if email == ADMIN[ "email" ] else None )
    job = _build( { "brief": "Show logout", "release": "v9" } )
    assert ( job.brief, job.release, job.routing_command, job.user_email ) == ( "Show logout", "v9", COMMAND, "rick@example.com" )
    assert ( job.user_id, job.session_id ) == ( "u1", "s1" )
    assert _build( { "brief": "Show logout" } ).release is None


@pytest.mark.parametrize( "user", [ None, { "roles": [ "user" ] }, { "roles": [ "admin", "service_account" ] } ] )
def test_the_factory_refuses_everyone_but_an_admin_person( monkeypatch, user ):
    monkeypatch.setattr( user_service, "get_user_by_email", lambda email: user )
    with pytest.raises( factory.SubmitRefused, match="signed-in admin" ): _build( { "brief": "Show logout" } )


@pytest.mark.parametrize( "brief", [ None, "  ", 7 ] )
def test_the_factory_refuses_a_brief_that_is_not_text( monkeypatch, brief ):
    monkeypatch.setattr( user_service, "get_user_by_email", lambda email: ADMIN )
    monkeypatch.setattr( task_promotion_gate, "approver_persona_for_account", lambda email: "rick" if email == ADMIN[ "email" ] else None )
    with pytest.raises( factory.SubmitRefused, match="needs a brief" ): _build( { "brief": brief } )


def test_the_factory_refuses_an_admin_who_cannot_answer_the_cards( monkeypatch ):
    monkeypatch.setattr( user_service, "get_user_by_email", lambda email: ADMIN )
    monkeypatch.setattr( task_promotion_gate, "approver_persona_for_account", lambda email: None )
    with pytest.raises( factory.SubmitRefused, match="only the operator's login" ): _build( { "brief": "Show logout" } )


# ---- the script card and the recording -------------------------------------------------------------------------

def _approve( desk, *edits, **config ):
    """Runs a job whose clarification card is answered, with these script card answers."""
    desk.answers.append( _answers() )
    desk.edits += edits
    return _job( FakeClient( _reply( "Open menu" ) ), config=DemoBuilderConfig( model="m", **config ) )


def test_the_script_card_holds_every_line_and_a_yes_records( root, desk, tried ):
    job = _approve( desk )
    job.do_all()
    ( ( questions, message, kwargs ), ) = desk.scripts
    assert [ ( q[ "header" ], q[ "default_value" ] ) for q in questions ] == [ ( "title", "Here it is." ), ( "1.1 open", "Open the menu." ), ( "Record", "yes" ) ]
    assert kwargs.pop( "abstract" ).startswith( "About 95 seconds long" )
    assert kwargs == { "timeout": 600, "title": "Demo script", "job_id": job.id_hash } and "script is ready" in message
    path, _ = _scene_list( root )
    assert tried.recorded == [ ( path.parent.name, "u1", 300, "[at title] Here it is.\n\n[at 1.1 open] Open the menu.\n" ) ]


def test_his_words_are_what_is_saved_and_a_dash_is_silence( root, desk, tried ):
    _approve( desk, { "title": "-", "1.1 open": "Press [at menu]  now." } ).do_all()
    assert tried.recorded[ 0 ][ 3 ] == "[at 1.1 open] Press at menu now.\n"


def test_a_no_keeps_the_edited_script_and_records_nothing( root, desk, tried ):
    job  = _approve( desk, { "title": "Hello there.", "Record": "No." } )
    said = job.do_all()
    path, _ = _scene_list( root )
    assert said.endswith( "It was not recorded, as you asked." ) and tried.recorded == [ ] and "video_path" not in job.artifacts
    assert ( path.parent / "narration.txt" ).read_text().startswith( "[at title] Hello there." )


def test_an_unclear_answer_sends_the_card_again_with_his_edits( root, desk, tried ):
    _approve( desk, { "title": "Hello there.", "Record": "yes, but later" } ).do_all()
    assert len( desk.scripts ) == 2 and len( tried.recorded ) == 1
    questions, _, kwargs = desk.scripts[ 1 ]
    assert questions[ 0 ][ "default_value" ] == "Hello there." and kwargs[ "abstract" ].startswith( "**The last box needs yes or no" )


def test_a_talk_track_too_long_to_narrate_is_sent_back( root, desk, tried, monkeypatch ):
    monkeypatch.setattr( mod, "required_positive_int", lambda key: 60 if key == "demo narration max characters" else None )
    _approve( desk, { "title": "Far too many words for this. " * 3 }, { "title": "Short." } ).do_all()
    assert desk.scripts[ 1 ][ 0 ][ 0 ][ "default_value" ].startswith( "Far too many words" ), "his edits stay in the boxes"
    assert "the limit is 60" in desk.scripts[ 1 ][ 2 ][ "abstract" ] and tried.recorded[ 0 ][ 3 ].startswith( "[at title] Short." )


@pytest.fixture
def clock( monkeypatch ):
    """A clock that moves only when the job sleeps."""
    clock = type( "Clock", ( ), { "now": 0.0, "slept": [ ], "on_sleep": None } )()
    async def sleep( seconds ):
        clock.now += seconds
        clock.slept.append( seconds )
        if clock.on_sleep: clock.on_sleep()
    monkeypatch.setattr( mod.time, "monotonic", lambda: clock.now )
    monkeypatch.setattr( mod.asyncio, "sleep", sleep )
    return clock


def test_an_unanswered_script_card_is_sent_again_after_its_full_time( root, desk, tried, clock ):
    _approve( desk, VoiceGateTimeoutError( "choices" ), VoiceGateTimeoutError( "choices" ), card_timeout_seconds=12 ).do_all()
    assert len( desk.scripts ) == 3 and clock.slept == [ 5, 5, 2, 5, 5, 2 ] and len( tried.recorded ) == 1


def test_the_wait_is_counted_from_when_the_card_was_sent( root, desk, tried, clock, monkeypatch ):
    sends, send = [ ], cosa_interface.edit_texts
    async def slow( questions, message, **kwargs ):
        sends.append( clock.now )
        if len( sends ) < 3:
            clock.now += 10
            raise VoiceGateTimeoutError( "choices" )
        return await send( questions, message, **kwargs )
    monkeypatch.setattr( cosa_interface, "edit_texts", slow )
    _approve( desk, card_timeout_seconds=12 ).do_all()
    assert sends == [ 0, 12, 24 ] and clock.slept == [ 2, 2 ]


def test_a_cancel_during_the_recording_lands_no_video( root, desk, tried ):
    job = _approve( desk )
    tried.while_recording = job.request_cancel
    assert job.do_all().endswith( "was saved and not recorded." ) and len( tried.recorded ) == 1 and "video_path" not in job.artifacts


def test_every_setting_is_read_from_its_own_ini_key():
    assert list( KEY_MAP ) == [ field.name for field in dataclasses.fields( DemoBuilderConfig ) ] and len( set( KEY_MAP.values() ) ) == len( KEY_MAP )


def test_the_job_gives_up_after_the_last_card_and_keeps_the_script( root, desk, tried, clock ):
    job = _approve( desk, VoiceGateTimeoutError( "choices" ), VoiceGateTimeoutError( "choices" ), card_timeout_seconds=5, script_card_asks=2 )
    with pytest.raises( VoiceGateTimeoutError ): job.do_all()
    assert len( desk.scripts ) == 2 and clock.slept == [ 5 ] and tried.recorded == [ ] and "script_path" in job.artifacts


def test_a_cancel_between_two_cards_stops_the_job( root, desk, tried, clock ):
    job = _approve( desk, VoiceGateTimeoutError( "choices" ) )
    clock.on_sleep = lambda: setattr( job, "_cancel_requested", True )
    assert job.do_all().endswith( "was saved and not recorded." ) and len( desk.scripts ) == 1 and clock.slept == [ 5 ] and tried.recorded == [ ]


def test_a_cancel_while_the_card_is_open_stops_the_job( root, desk, tried, clock, monkeypatch ):
    job = _approve( desk )
    async def cancelled( questions, message, **kwargs ):
        job._cancel_requested = True
        raise VoiceGateTimeoutError( "choices" )
    monkeypatch.setattr( cosa_interface, "edit_texts", cancelled )
    assert job.do_all().endswith( "was saved and not recorded." ) and clock.slept == [ ] and tried.recorded == [ ]


@pytest.mark.parametrize( "source", [ "default", "not_operator" ] )
def test_only_the_operator_may_approve_the_script( root, desk, tried, monkeypatch, source ):
    sources = [ "human", source ]
    monkeypatch.setattr( mod, "take_last_ask_answer_source", lambda: sources.pop( 0 ) )
    with pytest.raises( PermissionError, match=source ): _approve( desk ).do_all()
    assert tried.recorded == [ ]


# ---- the ticket the brief names --------------------------------------------------------------------------------

ROW   = "9cb4f3d7-b075-4cf5-a9c5-5cc2dd657fd6"
OTHER = "11111111-b075-4cf5-a9c5-5cc2dd657fd6"


@pytest.fixture
def amended( monkeypatch ):
    """Keeps what the job writes on tickets."""
    amended = [ ]
    monkeypatch.setattr( mod, "amend_row", lambda row_id, note, actor: amended.append( ( row_id, note, actor ) ) )
    return amended


@pytest.mark.parametrize( "brief, rows", [ ( f"Show row {ROW.upper()}, the logout button", [ ROW ] ), ( "Show row 9cb4f3d7", [ ] ),
                                           ( f"Show {ROW}, then {OTHER}, then {ROW} again", [ ROW, OTHER ] ) ] )
def test_the_video_is_linked_on_the_ticket_the_brief_names_in_full( root, desk, amended, brief, rows ):
    desk.answers.append( _answers() )
    _job( FakeClient( _reply( "Open menu" ) ), brief=brief ).do_all()
    demo_id = _scene_list( root )[ 0 ].parent.name
    assert amended == [ ( row, f"Demo video {demo_id}: {_ready( demo_id )}", "demo builder job" ) for row in rows ]


def test_a_ticket_that_cannot_be_written_is_named_and_the_job_still_ends_well( root, desk, monkeypatch ):
    desk.answers.append( _answers() )
    def refuse( row_id, note, actor ): raise ValueError( f"no task row {row_id}" )
    monkeypatch.setattr( mod, "amend_row", refuse )
    job = _job( FakeClient( _reply( "Open menu" ) ), brief=f"Show {ROW}" )
    assert job.do_all().endswith( "The silent video is in the gallery." )
    assert f"\n\nThe link could not be written on row {ROW}: " in job.artifacts[ "abstract" ] and "no task row" in job.artifacts[ "abstract" ]


def test_a_demo_that_was_not_recorded_is_not_linked_on_the_ticket( root, desk, amended ):
    desk.answers.append( _answers() )
    desk.edits.append( { "Record": "no [comment: wrong feature]" } )
    job = _job( FakeClient( _reply( "Open menu" ) ), brief=f"Show {ROW}" )
    job.do_all()
    assert amended == [ ] and job.artifacts[ "abstract" ].endswith( "\n\nYou wrote: wrong feature" )


def test_an_id_that_is_no_ticket_does_not_keep_the_link_from_the_real_one( root, desk, monkeypatch ):
    desk.answers.append( _answers() )
    amended = [ ]
    def amend( row_id, note, actor ):
        if row_id == OTHER: raise ValueError( f"no task row {row_id}" )
        amended.append( row_id )
    monkeypatch.setattr( mod, "amend_row", amend )
    job = _job( FakeClient( _reply( "Open menu" ) ), brief=f"Show /app/console?seat={OTHER} for ticket {ROW}" )
    job.do_all()
    assert amended == [ ROW ] and f"could not be written on row {OTHER}: " in job.artifacts[ "abstract" ] and f"on row {ROW}" not in job.artifacts[ "abstract" ]
