"""Unit tests for the demo narration job and its row amend, with speech and ffmpeg faked."""

import asyncio
import contextlib
import uuid
from pathlib import Path

import pytest

from cosa.agents.demo_narration import cosa_interface
from cosa.agents.demo_narration import job as mod
from cosa.agents.demo_narration import video_folder as folders
from cosa.agents.shared.config_loader import required_non_negative_float
from cosa.rest.job_state import JobState

ROW = "9cb4f3d7-b075-4cf5-a9c5-5cc2dd657fd6"


@pytest.fixture
def folder( tmp_path, monkeypatch ):
    # Only the videos root moves: the project root must stay real, or the INI file cannot be read.
    root = ( tmp_path / "io/demo-videos" ).resolve()
    monkeypatch.setattr( folders, "demo_root", lambda project_root=None: root )
    directory = tmp_path / "io/demo-videos/v1/9cb4f3d7"
    directory.mkdir( parents=True )
    ( directory / "video.webm" ).write_text( "x" )
    ( directory / "narration.txt" ).write_text( "Hello." )
    return directory


@pytest.fixture
def cards( monkeypatch ):
    sent = [ ]
    async def record( message, **kwargs ):
        sent.append( ( message, kwargs, cosa_interface.TARGET_USER, cosa_interface.SENDER_ID ) )
    monkeypatch.setattr( cosa_interface, "notify_progress", record )
    return sent


def _compose( calls ):
    def compose( video, narration, output, **options ):
        calls.append( ( video.name, narration.name, output.name, options ) )
        output.write_text( "mp4" )
    return compose


def _job( **over ):
    values = dict( folder="v1/9cb4f3d7", user_id="u1", user_email="rick@example.com", session_id="s1" )
    values.update( over )
    return mod.DemoNarrationJob( **values )


def test_the_job_identifies_itself():
    job = _job()
    assert job.id_hash.startswith( "dn-" )
    assert job.job_type == "demo_narration"
    assert job.cost_summary is None
    assert job.last_question_asked == "[Narrate demo video] v1/9cb4f3d7"


def test_a_run_writes_the_video_cards_it_and_amends_the_row( folder, cards ):
    calls, notes = [ ], [ ]
    job = _job( row_id=ROW, compose_fn=_compose( calls ), amend_fn=lambda row, note: notes.append( ( row, note ) ) )
    assert job.do_all() == "Narrated demo video written for v1/9cb4f3d7."
    assert job.state == JobState.COMPLETED
    assert calls == [ ( "video.webm", "narration.txt", "narrated.mp4", { } ) ]
    relative = "demo-videos/v1/9cb4f3d7/narrated.mp4"
    link = "[Narrated video](/app/docs?path=lupin/io/demo-videos/v1/9cb4f3d7/narrated.mp4)"
    assert notes == [ ( ROW, f"Narrated demo video: {link}" ) ]
    assert job.artifacts == { "video_path": relative, "report_path": relative, "abstract": f"Narrated demo video: {link}" }
    assert [ ( message, kwargs[ "priority" ], kwargs[ "job_id" ] ) for message, kwargs, _, _ in cards ] == [
        ( "Narrating the demo video.", "low", job.id_hash ), ( "The narrated demo video is ready.", "low", job.id_hash ) ]
    assert cards[ -1 ][ 1 ][ "abstract" ] == f"Narrated demo video: {link}"
    assert cards[ 0 ][ 2 ] == "rick@example.com"
    assert cards[ 0 ][ 3 ].endswith( f"#{job.base_id}" )
    assert not ( folder / ".narrating" ).exists()


def test_a_timeline_is_passed_to_the_composer( folder, cards ):
    ( folder / "timeline.json" ).write_text( "{}" )
    calls = [ ]
    _job( compose_fn=_compose( calls ) ).do_all()
    assert calls[ 0 ][ 3 ] == { "timeline_path": folder.resolve() / "timeline.json" }


def test_a_cards_file_sends_the_card_lengths_from_the_ini_to_the_composer( folder, cards ):
    ( folder / "cards.json" ).write_text( "{}" )
    calls = [ ]
    _job( compose_fn=_compose( calls ) ).do_all()
    assert calls[ 0 ][ 3 ] == { "cards_path": folder.resolve() / "cards.json", "title_seconds": 4.0, "closing_seconds": 4.0 }


def test_the_card_lengths_are_ini_keys_with_a_line_in_the_splainer():
    from cosa.config.configuration_manager import ConfigurationManager
    manager = ConfigurationManager( env_var_name="LUPIN_CONFIG_MGR_CLI_ARGS" )
    for key in ( mod.TITLE_KEY, mod.CLOSING_KEY, "demo video click pause seconds" ):
        assert required_non_negative_float( key, manager ) >= 0
    assert required_non_negative_float( "demo video click pause seconds", manager ) == 1.0


class FakeConfig:
    def __init__( self, value ): self.value = value

    def get_required( self, key, return_type=None ):
        assert return_type == "float"
        return self.value


@pytest.mark.parametrize( "value, ok", [ ( 0.0, True ), ( 2.5, True ), ( -1.0, False ), ( float( "inf" ) , False ), ( float( "nan" ), False ) ] )
def test_a_card_length_must_be_a_finite_number_of_at_least_zero( value, ok ):
    if ok:
        assert required_non_negative_float( "k", FakeConfig( value ) ) == value
    else:
        with pytest.raises( ValueError, match="'k' must be a number of seconds" ):
            required_non_negative_float( "k", FakeConfig( value ) )


def test_the_card_length_reader_builds_its_own_manager_when_given_none( monkeypatch ):
    import cosa.config.configuration_manager as cm
    monkeypatch.setattr( cm, "ConfigurationManager", lambda env_var_name: FakeConfig( 3.0 ) )
    assert required_non_negative_float( "k" ) == 3.0


def test_the_composer_is_the_demo_video_composer_by_default( folder, cards, monkeypatch ):
    calls = [ ]
    monkeypatch.setattr( mod, "compose", _compose( calls ) )
    _job().do_all()
    assert len( calls ) == 1


def test_a_video_with_no_row_is_not_amended( folder, cards, monkeypatch ):
    monkeypatch.setattr( mod, "amend_row", lambda *args: pytest.fail( "no row to amend" ) )
    _job( compose_fn=_compose( [ ] ) ).do_all()
    assert len( cards ) == 2


def test_a_failed_amend_is_said_on_the_card_and_the_job_still_completes( folder, cards ):
    def broken( row, note ): raise RuntimeError( "store is down" )
    job = _job( row_id=ROW, compose_fn=_compose( [ ] ), amend_fn=broken )
    job.do_all()
    assert job.state == JobState.COMPLETED
    assert cards[ -1 ][ 1 ][ "abstract" ].endswith( f"The video is ready. Only its link on row {ROW} could not be written: store is down" )
    assert job.artifacts[ "abstract" ] == cards[ -1 ][ 1 ][ "abstract" ]


def test_a_server_older_than_the_code_is_named_on_the_card( folder, cards, monkeypatch ):
    from cosa.rest.db.repositories import task_repository
    monkeypatch.delattr( task_repository, "amend_in_own_session" )   # the module as loaded before the merge that added it
    job = _job( row_id=ROW, compose_fn=_compose( [ ] ) )
    job.do_all()
    assert job.state == JobState.COMPLETED
    assert job.artifacts[ "abstract" ].endswith( "could not be written: Restart the server, then try again: it is running older code than the files on disk. "
                                                  "cosa.rest.db.repositories.task_repository now has amend_in_own_session." )


def test_any_job_that_meets_newer_code_says_so_in_its_error( folder, cards ):
    def stale( *args, **kwargs ): raise ImportError( f"cannot import name 'DemoNarrationJob' from 'demo.job' ({mod.__file__})" )
    job = _job( compose_fn=stale )
    with pytest.raises( ImportError ): job.do_all()
    assert job.error.startswith( "Restart the server, then try again" ) and job.error in job.answer_conversational
    assert cards[ -1 ][ 1 ][ "abstract" ] == job.error


def test_a_failed_compose_sends_a_high_card_releases_and_raises( folder, cards ):
    def broken( *args, **kwargs ): raise RuntimeError( "ffmpeg exited 1" )
    job = _job( compose_fn=broken )
    with pytest.raises( RuntimeError, match="ffmpeg exited 1" ):
        job.do_all()
    assert job.state == JobState.FAILED
    assert cards[ -1 ][ 1 ] == { "priority": "high", "abstract": "ffmpeg exited 1", "job_id": job.id_hash }
    assert not ( folder / ".narrating" ).exists()


@pytest.mark.parametrize( "missing", [ "video.webm", "narration.txt" ] )
def test_a_folder_missing_an_input_fails_before_any_speech( folder, cards, missing ):
    ( folder / missing ).unlink()
    with pytest.raises( ValueError, match=missing ):
        _job( compose_fn=lambda *a, **k: pytest.fail( "spoke" ) ).do_all()


@pytest.mark.parametrize( "setup, said", [
    ( lambda job, folder: job.request_cancel(),                        "cancelled" ),
    ( lambda job, folder: ( folder / "narrated.mp4" ).write_text( "x" ), "already narrated" ),
    ( lambda job, folder: folders.claim_narration( folder, "dn-0" ),   "already being narrated" ),
] )
def test_nothing_is_bought_when_there_is_no_reason_to( folder, cards, setup, said ):
    job = _job( compose_fn=lambda *a, **k: pytest.fail( "spoke" ) )
    setup( job, folder )
    assert said in job.do_all()
    assert cards == [ ]


class _Repo:
    item  = object()
    calls = [ ]

    def __init__( self, session ): pass
    def get_by_id_for_update( self, row ): return self.item if row == uuid.UUID( ROW ) else None
    def apply_amendment( self, **kwargs ): self.calls.append( kwargs )


@pytest.fixture
def store( monkeypatch ):
    from cosa.rest.db import database
    from cosa.rest.db.repositories import task_repository
    _Repo.calls = [ ]
    monkeypatch.setattr( database, "get_db", lambda: contextlib.nullcontext( "session" ) )
    monkeypatch.setattr( task_repository, "TaskRepository", _Repo )
    return _Repo


def test_amend_row_appends_the_note( store ):
    mod.amend_row( ROW, "a note" )
    call = store.calls[ 0 ]
    assert ( call[ "item" ], call[ "note" ], call[ "actor" ], call[ "authority" ] ) == ( store.item, "a note", "demo narration job", "standing" )
    assert call[ "now" ].tzinfo is not None
    mod.amend_row( ROW, "a note", "demo builder job" )
    assert store.calls[ 1 ][ "actor" ] == "demo builder job"


def test_amend_row_refuses_an_unknown_row( store ):
    with pytest.raises( ValueError, match="no task row" ):
        mod.amend_row( "00000000-0000-0000-0000-000000000000", "a note" )
    assert store.calls == [ ]


def test_the_notification_binding_sends_as_the_demo_narration_job():
    assert cosa_interface.SENDER_ID.startswith( "demo.narration.job@" )
    assert cosa_interface.TARGET_USER is None or isinstance( cosa_interface.TARGET_USER, str )


@pytest.mark.parametrize( "name", [ "video.webm", "narration.txt", "timeline.json", "narrated.mp4" ] )
def test_a_file_linking_outside_the_folder_is_refused_before_speech( folder, cards, tmp_path, name ):
    outside = tmp_path / "secret"
    outside.write_text( "do not read this aloud" )
    ( folder / name ).unlink( missing_ok=True )
    ( folder / name ).symlink_to( outside )
    calls = [ ]
    with pytest.raises( ValueError, match="resolves outside" ):
        _job( compose_fn=_compose( calls ) ).do_all()
    assert calls == [ ] and cards == [ ]


def test_narration_over_the_limit_is_refused_before_speech( folder, cards, monkeypatch ):
    monkeypatch.setattr( mod, "required_positive_int", lambda key: 5 )
    calls = [ ]
    with pytest.raises( ValueError, match="6 characters of narration; the limit is 5" ):
        _job( compose_fn=_compose( calls ) ).do_all()
    assert calls == [ ] and not ( folder / ".narrating" ).exists()
    assert [ ( message, kwargs[ "priority" ] ) for message, kwargs, _, _ in cards ] == [ ( "The demo video narration is too long.", "high" ) ]


def test_narration_at_the_limit_is_voiced( folder, cards, monkeypatch ):
    monkeypatch.setattr( mod, "required_positive_int", lambda key: 6 )
    calls = [ ]
    _job( compose_fn=_compose( calls ) ).do_all()
    assert len( calls ) == 1


def test_the_narration_limit_is_the_ini_key():
    assert mod.required_positive_int( "demo narration max characters" ) == 5000


def test_a_run_finishing_just_before_the_claim_is_not_bought_again( folder, cards, monkeypatch ):
    claim = folders.claim_narration

    def finished_first( directory, owner ):
        ( directory / "narrated.mp4" ).write_text( "theirs" )
        return claim( directory, owner )

    monkeypatch.setattr( folders, "claim_narration", finished_first )
    calls = [ ]
    assert "already narrated" in _job( compose_fn=_compose( calls ) ).do_all()
    assert calls == [ ] and cards == [ ] and not ( folder / ".narrating" ).exists()


def test_a_progress_group_id_reaches_the_card_and_none_adds_no_keyword( cards ):
    job = _job()
    asyncio.run( job._notify( "one", "low", progress_group_id="pg-abc" ) )
    asyncio.run( job._notify( "two", "low" ) )
    assert cards[ 0 ][ 1 ][ "progress_group_id" ] == "pg-abc" and "progress_group_id" not in cards[ 1 ][ 1 ]


def test_the_demo_narration_interface_forwards_a_progress_group_id( monkeypatch ):
    seen = { }
    class Dispatcher:
        async def notify_progress( self, message, **kwargs ): seen.update( kwargs )
    monkeypatch.setattr( cosa_interface, "_dispatcher", Dispatcher() )
    asyncio.run( cosa_interface.notify_progress( "m", progress_group_id="pg-1" ) )
    assert seen[ "progress_group_id" ] == "pg-1"
