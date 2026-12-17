"""Unit tests for the demo builder job and its factory door, model and card faked."""

import json

import pytest

from cosa.agents.demo_builder import client as client_mod
from cosa.agents.demo_builder import cosa_interface
from cosa.agents.demo_builder import folder as folder_mod
from cosa.agents.demo_builder import job as mod
from cosa.agents.demo_builder.config import DemoBuilderConfig
from cosa.agents.demo_narration import video_folder as folders
from cosa.rest import agentic_job_factory as factory
from cosa.rest import user_service
from cosa.rest.job_state import JobState

COMMAND = "agent router go to demo builder"
ADMIN   = { "uid": "u1", "email": "rick@example.com", "roles": [ "admin" ] }


@pytest.fixture
def root( tmp_path, monkeypatch ):
    # Only the videos root moves: the project root must stay real, or the INI file cannot be read.
    path = ( tmp_path / "io/demo-videos" ).resolve()
    monkeypatch.setattr( folders, "demo_root", lambda project_root=None: path )
    return path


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
    assert sentence == f"Demo {demo_id} has 3 scenes, saved in scenes.json." and job.state == JobState.COMPLETED
    assert [ ( s[ "number" ], s[ "name" ], s[ "kind" ] ) for s in scene_list[ "scenes" ] ] == [ ( 1, "Open menu", "facet" ), ( 2, "Click logout", "facet" ), ( 3, "Shortcut", "extra" ) ]
    assert ( scene_list[ "brief" ], scene_list[ "audience" ], scene_list[ "length_seconds" ], scene_list[ "rounds" ], scene_list[ "notes" ] ) == ( "Show the logout button", "operators", 120, 1, "" )
    assert len( desk.asked ) == 1 and client.asked == [ "Brief: Show the logout button" ]
    questions, kwargs = desk.asked[ 0 ]
    assert [ q[ "header" ] for q in questions ] == [ "Keep", "Extras", "Audience", "Length", "Add" ]
    assert kwargs == { "timeout": 600, "abstract": "**Round 1.** Summary of Open menu,Click logout", "job_id": job.id_hash, "priority": "high" }


def test_the_job_tells_the_owner_where_the_scene_list_is( root, desk ):
    desk.answers.append( _answers() )
    job = _job( FakeClient( _reply( "Open menu" ) ) )
    job.do_all()
    path, _ = _scene_list( root )
    link = f"[scenes.json](/app/docs?path=lupin/io/demo-videos/v1/{path.parent.name}/scenes.json)"
    note = f"Scene list for {path.parent.name}: {link}"
    assert job.artifacts == { "scenes_path": f"demo-videos/v1/{path.parent.name}/scenes.json", "abstract": note }
    assert [ ( m, k[ "priority" ], k[ "job_id" ] ) for m, k, _, _ in desk.cards ] == [
        ( "Reading the feature for the demo.", "low", job.id_hash ), ( "The demo scene list is ready, 1 scenes.", "low", job.id_hash ) ]
    assert desk.cards[ -1 ][ 1 ][ "abstract" ] == note
    assert desk.cards[ 0 ][ 2 ] == "rick@example.com" and desk.cards[ 0 ][ 3 ].endswith( f"#{job.base_id}" )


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


@pytest.mark.parametrize( "brief, message", [ ( "  ", "blank" ), ( None, "blank" ), ( "x" * 4001, "limit is 4000" ) ] )
def test_a_bad_brief_is_refused_before_any_model_call( root, desk, brief, message ):
    client = FakeClient()
    job    = _job( client, brief=brief )
    with pytest.raises( ValueError, match=message ): job.do_all()
    assert job.state == JobState.FAILED and client.asked == [ ] and list( root.glob( "**/*" ) ) == [ ]


def test_a_cancelled_job_builds_nothing( root, desk ):
    job = _job( FakeClient() )
    job.request_cancel()
    assert job.do_all() == "Demo builder cancelled before any model call."
    assert list( root.glob( "**/*" ) ) == [ ] and desk.cards == [ ]


def test_a_card_answered_with_nothing_kept_fails_the_job( root, desk ):
    desk.answers.append( _answers( Keep=[ ] ) )
    job = _job( FakeClient( _reply( "Open menu" ) ) )
    with pytest.raises( ValueError, match="nothing was kept" ): job.do_all()
    assert job.state == JobState.FAILED


def test_defaults_come_from_the_ini_and_the_bounded_client( root, desk, monkeypatch ):
    desk.answers.append( _answers() )
    built = [ ]
    class Stand:
        def __init__( self, config, debug=False, verbose=False ): built.append( ( config.model, debug, verbose ) )
        async def call_with_json_output( self, system_prompt, user_message ): return _reply( "Open menu" )
    monkeypatch.setattr( client_mod, "DemoBuilderClient", Stand )
    monkeypatch.setattr( folder_mod, "configured_release", lambda: "v1" )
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
    assert _build( { "brief": "Show logout" } ).release is None


@pytest.mark.parametrize( "user", [ None, { "roles": [ "user" ] }, { "roles": [ "admin", "service_account" ] } ] )
def test_the_factory_refuses_everyone_but_an_admin_person( monkeypatch, user ):
    monkeypatch.setattr( user_service, "get_user_by_email", lambda email: user )
    with pytest.raises( factory.SubmitRefused, match="signed-in admin" ): _build( { "brief": "Show logout" } )


@pytest.mark.parametrize( "brief", [ None, "  ", 7 ] )
def test_the_factory_refuses_a_brief_that_is_not_text( monkeypatch, brief ):
    monkeypatch.setattr( user_service, "get_user_by_email", lambda email: ADMIN )
    with pytest.raises( factory.SubmitRefused, match="needs a brief" ): _build( { "brief": brief } )
