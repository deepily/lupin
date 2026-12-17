"""Unit tests for the demo builder job and its factory door, model and card faked."""

import json

import pytest

from cosa.agents.demo_builder import client as client_mod
from cosa.agents.demo_builder import cosa_interface
from cosa.agents.demo_builder import explore as explore_mod
from cosa.agents.demo_builder import folder as folder_mod
from cosa.agents.demo_builder import job as mod
from cosa.agents.demo_builder.config import DemoBuilderConfig
from cosa.agents.demo_narration import video_folder as folders
from cosa.agents.test_fix_expediter.state import VoiceGateTimeoutError
from cosa.agents.utils import agent_notification_dispatcher as dispatcher_mod
from cosa.rest import agentic_job_factory as factory
from cosa.rest import user_service
from cosa.rest.job_state import JobState
from lupin_cli.notifications.notification_models import NotificationResponse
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


SUMMARY = { "target_seconds": 120, "estimated_seconds": 94.6, "scenes": [ { "name": "Open menu" } ], "dropped": [ ], "refused": [ ] }


@pytest.fixture( autouse=True )
def tried( monkeypatch ):
    """Stands in for trying the scenes in a browser; the test sets what it returns."""
    tried = type( "Tried", ( ), { "calls": [ ], "summary": SUMMARY } )()
    async def build( client, scene_list, directory, user_id, config, cancelled ):
        tried.calls.append( ( scene_list[ "demo_id" ], directory.name, user_id, cancelled() ) )
        if isinstance( tried.summary, Exception ): raise tried.summary
        return tried.summary
    monkeypatch.setattr( explore_mod, "build_script", build )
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
    desk = type( "Desk", ( ), { "cards": [ ], "asked": [ ], "answers": [ ] } )()
    async def notify( message, **kwargs ): desk.cards.append( ( message, kwargs, cosa_interface.TARGET_USER, cosa_interface.SENDER_ID ) )
    async def present( questions, **kwargs ):
        desk.asked.append( ( questions, kwargs ) )
        return { "answers": desk.answers.pop( 0 ) }
    monkeypatch.setattr( cosa_interface, "notify_progress", notify )
    monkeypatch.setattr( cosa_interface, "present_choices", present )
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
    assert sentence == f"Demo {demo_id} has a script of 1 scenes, about 95 seconds long." and job.state == JobState.COMPLETED
    assert [ ( s[ "number" ], s[ "name" ], s[ "kind" ] ) for s in scene_list[ "scenes" ] ] == [ ( 1, "Open menu", "facet" ), ( 2, "Click logout", "facet" ), ( 3, "Shortcut", "extra" ) ]
    assert ( scene_list[ "brief" ], scene_list[ "audience" ], scene_list[ "length_seconds" ], scene_list[ "rounds" ], scene_list[ "notes" ] ) == ( "Show the logout button", "operators", 120, 1, "" )
    assert len( desk.asked ) == 1 and client.asked == [ "Brief: Show the logout button" ]
    questions, kwargs = desk.asked[ 0 ]
    assert [ q[ "header" ] for q in questions ] == [ "Keep", "Extras", "Audience", "Length", "Add" ]
    assert len( questions[ 0 ][ "options" ] ) == 3
    assert kwargs == { "timeout": 600, "abstract": "**Round 1.** Summary of Open menu,Click logout", "job_id": job.id_hash, "priority": "high" }


def test_the_job_tells_the_owner_where_the_scene_list_is( root, desk ):
    desk.answers.append( _answers() )
    job = _job( FakeClient( _reply( "Open menu" ) ) )
    job.do_all()
    path, _ = _scene_list( root )
    def link( name ): return f"[{name}](/app/docs?path=lupin/io/demo-videos/v1/{path.parent.name}/{name})"
    first = f"Scene list for {path.parent.name}: {link( 'scenes.json' )}\n\nFor operators, 2 minutes."
    note  = first + f"\n\nDemo {path.parent.name} has a script of 1 scenes, about 95 seconds long. {link( 'script.json' )}, {link( 'narration.txt' )}, {link( 'exploration.json' )}"
    assert job.artifacts == { "scenes_path": f"demo-videos/v1/{path.parent.name}/scenes.json", "script_path": f"demo-videos/v1/{path.parent.name}/script.json", "abstract": note }
    assert [ ( m, k[ "priority" ], k[ "job_id" ] ) for m, k, _, _ in desk.cards ] == [
        ( "Reading the feature for the demo.", "low", job.id_hash ), ( "The demo scene list is ready, 1 scenes. Trying them out now.", "low", job.id_hash ),
        ( "The demo script is ready.", "low", job.id_hash ) ]
    assert [ card[ 1 ].get( "abstract" ) for card in desk.cards ] == [ None, first, note ]
    assert desk.cards[ 0 ][ 2 ] == "rick@example.com" and desk.cards[ 0 ][ 3 ].endswith( f"#{job.base_id}" )


def test_the_note_names_every_scene_left_out_and_every_refused_step( root, desk, tried ):
    desk.answers.append( _answers() )
    tried.summary = { **SUMMARY, "dropped": [ { "number": 2, "name": "Footer", "reason": "it ran long" } ], "refused": [ { "scene": "Footer", "step": "2.1 press", "reason": "may delete" } ] }
    job = _job( FakeClient( _reply( "Open menu" ) ) )
    assert job.do_all().endswith( "has a script of 1 scenes, 1 left out, about 95 seconds long." )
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
        return sent.response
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
    ( request, ) = sent.requests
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
    with pytest.raises( factory.SubmitRefused, match="needs a brief" ): _build( { "brief": brief } )
