"""
Unit tests for cosa.agents.demo_narration.publish.

No Google call is made: the real DrivePublisher runs over the fake service of test_drive_publisher.
Videos and documentation pages live in a temporary project root.
"""

import json
import os
from datetime import datetime
from zoneinfo import ZoneInfo

import pytest

from cosa.agents.demo_narration import publish as pv
from cosa.agents.demo_narration import video_folder as folders
from cosa.utils.drive_publisher import DrivePublisher, DrivePublishError
from tests.unit.test_drive_publisher import FakeDriveService

KEY      = "v1/demo-a"
ZONE     = ZoneInfo( "America/New_York" )
NARRATED = int( datetime( 2027, 1, 1, 18, 26, tzinfo=ZONE ).timestamp() )
NAME     = "2027.01.01-at-6.26pm-a-title-take-1.mp4"
SETTINGS = { "enabled": True, "folder": "Lupin Public Videos", "token_path": "/unused.json", "podcast_folder": "Lupin AF Mobile/Podcasts", "zone": ZONE }


def _video( root, key=KEY, narrated=NARRATED, title="A title", explainer=None ):
    folder = root / "io" / "demo-videos" / key
    folder.mkdir( parents=True )
    ( folder / folders.NARRATION ).write_text( "words" )
    ( folder / folders.NARRATED_NAME ).write_bytes( b"mp4" )
    os.utime( folder / folders.NARRATION, ( 1000, 1000 ) )
    ( folder / folders.TITLE_NAME ).write_text( title + "\n" )
    os.utime( folder / folders.NARRATED_NAME, ( narrated, narrated ) )
    if explainer:
        scenes = folder / folders.SCENES_NAME
        scenes.write_text( json.dumps( { "explainer": explainer } ) )
        os.utime( scenes, ( 1000, 1000 ) )
    return folder


def _page( root, text, name="page.md" ):
    page = root / "src" / "docs" / name
    page.parent.mkdir( parents=True, exist_ok=True )
    page.write_text( text, encoding="utf-8" )
    return page


@pytest.fixture
def drive( tmp_path ):
    service = FakeDriveService()
    def make( config ):
        return DrivePublisher( "/unused.json", config.drive_folder_name, service=service, folder_cache_path=str( tmp_path / "cache.json" ) )
    return service, make


def _run( argv, root, make, settings=None ):
    return pv.main( argv, settings=SETTINGS if settings is None else settings, make_publisher=make, project_root=str( root ) )


def _never( config ): raise AssertionError( "a publisher was built" )


class TestSettings:

    def test_reads_the_keys_and_defaults_to_off( self ):
        class Config:
            def get( self, key, default=None, return_type=None ): return default
            def get_required( self, key ): return "America/New_York"
        assert pv.load_settings( Config() ) == { "enabled": False, "folder": "Lupin Public Videos",
                                                 "token_path": pv.DEFAULT_TOKEN_PATH, "podcast_folder": "Lupin AF Mobile/Podcasts", "zone": ZONE }

    def test_the_shipped_ini_names_a_safe_folder( self ):
        settings = pv.load_settings()
        assert pv.check_folder_name( settings[ "folder" ], settings[ "podcast_folder" ] ) == "Lupin Public Videos"

    @pytest.mark.parametrize( "folder", [ "", " ", "A/B", "lupin af mobile" ] )
    @pytest.mark.parametrize( "podcasts", [ "Lupin AF Mobile/Podcasts", "/Lupin AF Mobile/Podcasts", " / Lupin AF Mobile " ] )
    def test_a_folder_that_could_expose_more_is_refused( self, folder, podcasts ):
        with pytest.raises( pv.PublishRefused ):
            pv.check_folder_name( folder, podcasts )


class TestWhatMayBePublished:

    def test_a_current_narrated_video( self, tmp_path ):
        _video( tmp_path )
        entry = pv.video_entry( KEY, str( tmp_path ) )
        assert ( entry[ "key" ], entry[ "size" ], entry[ "title" ] ) == ( KEY, 3, "A title" )

    @pytest.mark.parametrize( "key", [ "demo-a", "v1/../x", "../v1", "v1/a/b", "v1/.hidden" ] )
    def test_a_bad_key_is_refused( self, key ):
        with pytest.raises( pv.PublishRefused, match="release" ):
            pv.check_key( key )

    def test_a_missing_folder_is_refused( self, tmp_path ):
        with pytest.raises( pv.PublishRefused, match="no demo video folder" ):
            pv.video_entry( KEY, str( tmp_path ) )

    def test_a_silent_or_out_of_date_video_is_refused( self, tmp_path ):
        folder = _video( tmp_path )
        os.utime( folder / folders.NARRATED_NAME, ( 500, 500 ) )
        with pytest.raises( pv.PublishRefused, match="no current narrated.mp4" ):
            pv.video_entry( KEY, str( tmp_path ) )

    def test_a_linked_video_is_refused( self, tmp_path ):
        folder = _video( tmp_path )
        target = folder / "other.mp4"
        ( folder / folders.NARRATED_NAME ).rename( target )
        ( folder / folders.NARRATED_NAME ).symlink_to( target )
        with pytest.raises( pv.PublishRefused, match="no current" ):
            pv.video_entry( KEY, str( tmp_path ) )

    def test_a_video_being_narrated_is_refused( self, tmp_path ):
        folder = _video( tmp_path )
        ( folder / folders.MARKER_NAME ).write_text( "job" )
        with pytest.raises( pv.PublishRefused, match="running" ):
            pv.video_entry( KEY, str( tmp_path ) )


class TestLinksInPages:

    def test_link_is_written_replaced_and_removed( self ):
        text  = f"a\n{pv.marker_for( KEY )}\nb"
        first = pv.set_video_link( text, KEY, "http://one" )
        assert first == f"a\n{pv.marker_for( KEY )}\n▶ [Watch the video](http://one)\nb"
        assert pv.set_video_link( first, KEY, "http://two" ) == first.replace( "one", "two" )
        assert pv.set_video_link( first, KEY, None ) == text

    def test_a_marker_at_the_end_of_the_file_and_one_quoted_in_a_sentence( self ):
        assert pv.set_video_link( pv.marker_for( KEY ), KEY, "u" ).endswith( "(u)" )
        quoted = f"write `{pv.marker_for( KEY )}` here"
        assert pv.set_video_link( quoted, KEY, "u" ) == quoted

    def test_only_pages_with_the_marker_line_are_rewritten( self, tmp_path ):
        asked = _page( tmp_path, f"{pv.marker_for( KEY )}\n" )
        other = _page( tmp_path, f"see `{pv.marker_for( KEY )}`\n", "other.md" )
        assert pv.write_links( KEY, "u", str( tmp_path ) ) == [ asked ]
        assert pv.write_links( KEY, "u", str( tmp_path ) ) == []
        assert "Watch" not in other.read_text()


class TestPublishCommand:

    def test_dry_run_lists_what_would_go_public_and_builds_nothing( self, tmp_path, capsys ):
        _video( tmp_path )
        page = _page( tmp_path, f"{pv.marker_for( KEY )}\n" )
        assert _run( [ "publish", KEY ], tmp_path, _never ) == 0
        out = capsys.readouterr().out
        assert NAME in out and "src/docs/page.md" in out and "nothing was sent" in out
        assert "Watch" not in page.read_text()

    def test_apply_shares_the_folder_uploads_and_writes_the_link( self, tmp_path, drive ):
        service, make = drive
        _video( tmp_path )
        page = _page( tmp_path, f"{pv.marker_for( KEY )}\n" )
        assert _run( [ "publish", KEY, "--apply" ], tmp_path, make ) == 0
        [ ( file_id, stored ) ] = service.uploads.items()
        folder_id = stored[ "parent" ]
        assert service.folders[ folder_id ] == { "name": "Lupin Public Videos", "parent": "root", "trashed": False }
        assert list( service.permissions_by_id ) == [ folder_id ]
        assert ( stored[ "name" ], stored[ "description" ] ) == ( NAME, "A title" )
        assert stored[ "appProperties" ] == { "video_key": KEY }
        assert f"(https://drive.example/file/{file_id})" in page.read_text()

    def test_a_second_publish_keeps_the_link( self, tmp_path, drive, capsys ):
        service, make = drive
        _video( tmp_path )
        _video( tmp_path, "v1/demo-b" )
        _run( [ "publish", KEY, "--apply" ], tmp_path, make )
        assert _run( [ "publish", "v1/demo-b", "--as", KEY, "--apply" ], tmp_path, make ) == 0
        [ stored ] = service.uploads.values()
        assert stored[ "versions" ] == 2
        assert "Replaced v1/demo-b" in capsys.readouterr().out

    def test_one_bad_video_stops_all_of_them( self, tmp_path ):
        _video( tmp_path )
        assert _run( [ "publish", KEY, "v1/gone", "--apply" ], tmp_path, _never ) == 2

    def test_as_takes_one_video( self, tmp_path ):
        assert _run( [ "publish", KEY, "v1/b", "--as", KEY ], tmp_path, _never ) == 2

    def test_apply_is_refused_while_publishing_is_off( self, tmp_path, capsys ):
        _video( tmp_path )
        assert _run( [ "publish", KEY, "--apply" ], tmp_path, _never, dict( SETTINGS, enabled=False ) ) == 2
        assert "publishing is off" in capsys.readouterr().out

    def test_a_drive_failure_exits_one( self, tmp_path, drive ):
        service, make = drive
        service.fail_create = { "Lupin Public Videos" }
        _video( tmp_path )
        assert _run( [ "publish", KEY, "--apply" ], tmp_path, make ) == 1


def _published( tmp_path, make ):
    _video( tmp_path )
    page = _page( tmp_path, f"{pv.marker_for( KEY )}\n" )
    assert _run( [ "publish", KEY, "--apply" ], tmp_path, make ) == 0
    return page


def _saved( root ): return pv.read_record( str( root ) )


class TestSavedIds:

    def test_publish_saves_the_folder_and_file_ids( self, tmp_path, drive ):
        service, make = drive
        _published( tmp_path, make )
        [ file_id ] = service.uploads
        record = _saved( tmp_path )
        folder_id = service.uploads[ file_id ][ "parent" ]
        assert record[ "folders" ] == [ folder_id ]
        assert record[ "videos" ] == { KEY: { "file_id": file_id, "folder_id": folder_id, "link": f"https://drive.example/file/{file_id}", "name": NAME,
                                              "title": "A title", "narrated_at": NARRATED, "explainer": None, "take": 1 } }
        assert record[ "takes" ] == { "title:a-title": [ f"{KEY}@{NARRATED}" ] }

    def test_a_renamed_folder_keeps_the_link( self, tmp_path, drive ):
        service, make = drive
        _published( tmp_path, make )
        [ file_id ] = service.uploads
        service.folders[ service.uploads[ file_id ][ "parent" ] ][ "name" ] = "Renamed by hand"
        assert _run( [ "publish", KEY, "--apply" ], tmp_path, make ) == 0
        assert list( service.uploads ) == [ file_id ] and len( service.folders ) == 1

    def test_an_unreadable_record_is_never_overwritten( self, tmp_path, drive ):
        _service, make = drive
        _video( tmp_path )
        path = tmp_path / pv.RECORD_REL_PATH.lstrip( "/" )
        path.parent.mkdir( parents=True )
        path.write_text( "not json" )
        assert _run( [ "publish", KEY, "--apply" ], tmp_path, make ) == 2
        assert path.read_text() == "not json"


class TestTakedown:

    def test_dry_run_changes_nothing( self, tmp_path ):
        assert _run( [ "takedown", KEY ], tmp_path, _never ) == 0

    def test_deletes_the_file_and_the_link_even_with_publishing_off( self, tmp_path, drive ):
        service, make = drive
        page = _published( tmp_path, make )
        assert _run( [ "takedown", KEY, "--apply" ], tmp_path, make, dict( SETTINGS, enabled=False ) ) == 0
        assert service.uploads == {} and _saved( tmp_path )[ "videos" ] == {}
        assert "Watch" not in page.read_text()

    def test_finds_a_trashed_file_in_a_renamed_trashed_folder_by_its_saved_id( self, tmp_path, drive ):
        service, make = drive
        _published( tmp_path, make )
        [ file_id ] = service.uploads
        service.folders[ service.uploads[ file_id ][ "parent" ] ].update( name="Old", trashed=True )
        service.uploads[ file_id ].update( name="other.mp4", trashed=True )
        assert _run( [ "takedown", KEY, "--apply" ], tmp_path, make, dict( SETTINGS, folder="New name" ) ) == 0
        assert service.uploads == {}

    def test_without_a_record_the_file_is_found_by_name( self, tmp_path, drive ):
        service, make = drive
        _published( tmp_path, make )
        ( tmp_path / pv.RECORD_REL_PATH.lstrip( "/" ) ).unlink()
        assert _run( [ "takedown", KEY, "--apply" ], tmp_path, make ) == 0
        assert service.uploads == {}

    def test_nothing_found_is_a_failure_and_changes_nothing( self, tmp_path, drive, capsys ):
        _service, make = drive
        page = _page( tmp_path, f"{pv.marker_for( KEY )}\n▶ [Watch the video](u)\n" )
        assert _run( [ "takedown", KEY, "--apply" ], tmp_path, make ) == 1
        assert "NOT PROVEN" in capsys.readouterr().out and "Watch" in page.read_text()

    @pytest.mark.parametrize( "how", [ "kept", "invisible" ] )
    def test_an_unproven_delete_fails_with_the_link_and_keeps_it( self, tmp_path, drive, capsys, how ):
        service, make = drive
        page = _published( tmp_path, make )
        [ file_id ] = service.uploads
        if how == "kept": service.undeletable.add( file_id )
        else: del service.uploads[ file_id ]
        assert _run( [ "takedown", KEY, "--apply" ], tmp_path, make ) == 1
        assert f"https://drive.google.com/file/d/{file_id}/view" in capsys.readouterr().out
        assert "Watch" in page.read_text() and _saved( tmp_path )[ "videos" ]


class TestClose:

    def test_dry_run( self, tmp_path ):
        assert _run( [ "close" ], tmp_path, _never ) == 0

    def test_removes_public_access_from_a_renamed_trashed_folder_and_reads_it_back( self, tmp_path, drive, capsys ):
        service, make = drive
        _published( tmp_path, make )
        [ folder_id ] = service.folders
        service.folders[ folder_id ].update( name="Old", trashed=True )
        assert _run( [ "close", "--apply" ], tmp_path, make ) == 0
        assert service.permissions_by_id[ folder_id ] == []
        out = capsys.readouterr().out
        assert "Removed 1" in out and "nothing this command published is public" in out

    def test_nothing_found_is_a_failure( self, tmp_path, drive ):
        _service, make = drive
        assert _run( [ "close", "--apply" ], tmp_path, make ) == 1

    def test_a_folder_still_public_after_the_delete_fails_with_the_link( self, tmp_path, drive, capsys ):
        service, make = drive
        _published( tmp_path, make )
        [ folder_id ] = service.folders
        service.sticky.add( folder_id )
        assert _run( [ "close", "--apply" ], tmp_path, make ) == 1
        out = capsys.readouterr().out
        assert f"folders/{folder_id}" in out and f"{NAME} is still public" in out

    def test_a_video_shared_on_its_own_is_reported( self, tmp_path, drive, capsys ):
        service, make = drive
        _published( tmp_path, make )
        [ file_id ] = service.uploads
        service.permissions_by_id[ file_id ] = [ { "id": "own", "type": "anyone", "role": "reader" } ]
        assert _run( [ "close", "--apply" ], tmp_path, make ) == 1
        assert "is still public" in capsys.readouterr().out

    def test_a_drive_error_on_the_folder_or_a_video_fails_with_the_link( self, tmp_path, drive, monkeypatch, capsys ):
        service, make = drive
        _published( tmp_path, make )
        def boom( self, *args ): raise DrivePublishError( "boom" )
        monkeypatch.setattr( DrivePublisher, "unshare_anyone", boom )
        monkeypatch.setattr( DrivePublisher, "file_state", boom )
        assert _run( [ "close", "--apply" ], tmp_path, make ) == 1
        out = capsys.readouterr().out
        assert "Check the folder" in out and "Check the video" in out

    def test_a_drive_error_on_delete_fails( self, tmp_path, drive, monkeypatch ):
        _service, make = drive
        _published( tmp_path, make )
        def boom( self, file_id ): raise DrivePublishError( "boom" )
        monkeypatch.setattr( DrivePublisher, "delete_file", boom )
        assert _run( [ "takedown", KEY, "--apply" ], tmp_path, make ) == 1


def _old_record( tmp_path, drive, *keys ):
    """Videos published before names were descriptive: keyed and named by the old Drive name."""
    service, make = drive
    assert _run( [ "publish", *keys, "--apply" ], tmp_path, make ) == 0
    record = _saved( tmp_path )
    old    = {}
    for key in keys:
        held = record[ "videos" ][ key ]
        service.uploads[ held[ "file_id" ] ].update( name=pv.drive_name( key ), appProperties={} )
        old[ pv.drive_name( key ) ] = { field: held[ field ] for field in ( "file_id", "folder_id", "link" ) }
    pv.write_record( str( tmp_path ), { "folders": record[ "folders" ], "videos": old } )
    return old


class TestNames:

    @pytest.mark.parametrize( "hour, minute, shown", [ ( 0, 5, "12.05am" ), ( 9, 0, "9.00am" ), ( 12, 0, "12.00pm" ), ( 23, 59, "11.59pm" ) ] )
    def test_the_time_is_on_a_twelve_hour_clock_in_the_app_zone( self, hour, minute, shown ):
        at = datetime( 2027, 1, 1, hour, minute, tzinfo=ZONE ).timestamp()
        assert pv.published_name( "Your PR is a postmortem!", at, 2, ZONE ) == f"2027.01.01-at-{shown}-your-pr-is-a-postmortem-take-2.mp4"

    def test_a_title_with_no_letters_still_makes_a_name( self ):
        assert pv.published_name( "!!!", NARRATED, 1, ZONE ) == "2027.01.01-at-6.26pm-video-take-1.mp4"

    def test_a_key_too_long_for_drive_to_remember_is_refused( self ):
        assert pv.check_key( "v1/" + "a" * 112 )
        with pytest.raises( pv.PublishRefused, match="at most 115" ):
            pv.check_key( "v1/" + "a" * 113 )

    def test_takes_count_the_versions_of_one_explainer_whatever_their_titles( self, tmp_path, drive ):
        service, make = drive
        _video( tmp_path, "v1/a", title="First",  explainer="repo/doc.md" )
        _video( tmp_path, "v1/b", title="Second", explainer="repo/doc.md", narrated=NARRATED + 60 )
        _video( tmp_path, "v1/c", title="Other",  explainer="repo/other.md" )
        assert _run( [ "publish", "v1/a", "v1/b", "v1/c", "--apply" ], tmp_path, make ) == 0
        assert [ held[ "take" ] for held in _saved( tmp_path )[ "videos" ].values() ] == [ 1, 2, 1 ]

    def test_publishing_the_same_video_again_keeps_its_take_and_makes_no_duplicate( self, tmp_path, drive ):
        service, make = drive
        _published( tmp_path, make )
        assert _run( [ "publish", KEY, "--apply" ], tmp_path, make ) == 0
        [ stored ] = service.uploads.values()
        assert stored[ "name" ] == NAME

    def test_publishing_over_an_old_video_keeps_the_link_and_renames_to_the_next_take( self, tmp_path, drive, capsys ):
        service, make = drive
        _published( tmp_path, make )
        [ file_id ] = service.uploads
        _video( tmp_path, "v1/demo-b", narrated=NARRATED + 3600 )
        capsys.readouterr()
        assert _run( [ "publish", "v1/demo-b", "--as", KEY ], tmp_path, _never ) == 0
        wanted = "2027.01.01-at-7.26pm-a-title-take-2.mp4"
        assert wanted in capsys.readouterr().out
        assert _saved( tmp_path )[ "takes" ] == { "title:a-title": [ f"{KEY}@{NARRATED}" ] }
        assert _run( [ "publish", "v1/demo-b", "--as", KEY, "--apply" ], tmp_path, make ) == 0
        assert list( service.uploads ) == [ file_id ] and service.uploads[ file_id ][ "name" ] == wanted

    def test_a_take_number_is_not_given_again_after_a_takedown( self, tmp_path, drive ):
        service, make = drive
        _published( tmp_path, make )
        assert _run( [ "takedown", KEY, "--apply" ], tmp_path, make ) == 0
        _video( tmp_path, "v1/demo-b" )
        assert _run( [ "publish", "v1/demo-b", "--apply" ], tmp_path, make ) == 0
        assert _saved( tmp_path )[ "videos" ][ "v1/demo-b" ][ "take" ] == 2

    def test_a_lost_record_still_finds_the_renamed_file_by_its_tag( self, tmp_path, drive ):
        service, make = drive
        _published( tmp_path, make )
        ( tmp_path / pv.RECORD_REL_PATH.lstrip( "/" ) ).unlink()
        assert _run( [ "publish", KEY, "--apply" ], tmp_path, make ) == 0
        assert len( service.uploads ) == 1

    def test_an_old_file_is_found_by_its_old_name_when_the_record_is_lost( self, tmp_path, drive ):
        service, make = drive
        _video( tmp_path )
        _old_record( tmp_path, drive, KEY )
        ( tmp_path / pv.RECORD_REL_PATH.lstrip( "/" ) ).unlink()
        assert _run( [ "publish", KEY, "--apply" ], tmp_path, make ) == 0
        assert len( service.uploads ) == 1
        assert _run( [ "takedown", KEY, "--apply" ], tmp_path, make ) == 0
        assert service.uploads == {}


class TestOldRecords:

    def test_an_old_record_is_read_by_video_key_and_keeps_its_drive_name( self, tmp_path, drive ):
        _video( tmp_path )
        _old_record( tmp_path, drive, KEY )
        assert _saved( tmp_path )[ "videos" ][ KEY ][ "name" ] == "v1--demo-a.mp4"

    def test_takedown_of_an_old_record( self, tmp_path, drive, capsys ):
        service, make = drive
        _video( tmp_path )
        _old_record( tmp_path, drive, KEY )
        assert _run( [ "takedown", KEY ], tmp_path, _never ) == 0
        assert "v1--demo-a.mp4" in capsys.readouterr().out
        assert _run( [ "takedown", KEY, "--apply" ], tmp_path, make ) == 0
        assert service.uploads == {} and _saved( tmp_path )[ "videos" ] == {}

    def test_takedown_dry_run_of_a_video_the_record_does_not_hold( self, tmp_path, capsys ):
        assert _run( [ "takedown", KEY ], tmp_path, _never ) == 0
        assert "no saved name" in capsys.readouterr().out


class TestRename:

    def test_dry_run_numbers_by_narration_time_and_changes_nothing( self, tmp_path, drive, capsys ):
        _video( tmp_path, "v1/late",  narrated=NARRATED + 60, explainer="repo/doc.md" )
        _video( tmp_path, "v1/early", narrated=NARRATED, explainer="repo/doc.md" )
        _old_record( tmp_path, drive, "v1/late", "v1/early" )
        before = ( tmp_path / pv.RECORD_REL_PATH.lstrip( "/" ) ).read_text()
        capsys.readouterr()
        assert _run( [ "rename" ], tmp_path, _never ) == 0
        out = capsys.readouterr().out
        assert "v1/early: v1--early.mp4 -> 2027.01.01-at-6.26pm-a-title-take-1.mp4" in out
        assert "v1/late: v1--late.mp4 -> 2027.01.01-at-6.27pm-a-title-take-2.mp4" in out
        assert "nothing was changed" in out
        assert ( tmp_path / pv.RECORD_REL_PATH.lstrip( "/" ) ).read_text() == before

    def test_apply_renames_in_place_keeps_the_link_and_runs_once( self, tmp_path, drive, capsys ):
        service, make = drive
        _video( tmp_path )
        page = _page( tmp_path, f"{pv.marker_for( KEY )}\n" )
        old  = _old_record( tmp_path, drive, KEY )[ "v1--demo-a.mp4" ]
        linked = page.read_text()
        assert _run( [ "rename", "--apply" ], tmp_path, make, dict( SETTINGS, enabled=False ) ) == 0
        [ ( file_id, stored ) ] = service.uploads.items()
        assert ( file_id, stored[ "name" ], stored[ "versions" ], stored[ "appProperties" ] ) == ( old[ "file_id" ], NAME, 1, { "video_key": KEY } )
        assert _saved( tmp_path )[ "videos" ][ KEY ][ "link" ] == old[ "link" ] and page.read_text() == linked
        capsys.readouterr()
        assert _run( [ "rename", "--apply" ], tmp_path, _never ) == 0
        assert f"Already named: {KEY}" in capsys.readouterr().out

    def test_a_video_whose_folder_is_gone_is_reported_and_left( self, tmp_path, drive, capsys ):
        service, make = drive
        folder = _video( tmp_path )
        _old_record( tmp_path, drive, KEY )
        ( folder / folders.NARRATED_NAME ).unlink()
        assert _run( [ "rename" ], tmp_path, _never ) == 1
        assert _run( [ "rename", "--apply" ], tmp_path, _never ) == 1
        assert f"CANNOT NAME {KEY}" in capsys.readouterr().out
        assert [ f[ "name" ] for f in service.uploads.values() ] == [ "v1--demo-a.mp4" ]

    @pytest.mark.parametrize( "how, said", [ ( "gone", "is gone" ), ( "trashed", "is trashed" ), ( "error", "boom" ) ] )
    def test_a_file_drive_will_not_rename_keeps_its_saved_name( self, tmp_path, drive, monkeypatch, capsys, how, said ):
        service, make = drive
        _video( tmp_path )
        _old_record( tmp_path, drive, KEY )
        [ file_id ] = service.uploads
        if how == "gone":    del service.uploads[ file_id ]
        if how == "trashed": service.uploads[ file_id ][ "trashed" ] = True
        def boom( self, *args ): raise DrivePublishError( "boom" )
        if how == "error":   monkeypatch.setattr( DrivePublisher, "rename_file", boom )
        assert _run( [ "rename", "--apply" ], tmp_path, make ) == 1
        assert f"NOT RENAMED {KEY}" in ( out := capsys.readouterr().out ) and said in out
        assert _saved( tmp_path )[ "videos" ][ KEY ][ "name" ] == "v1--demo-a.mp4"


class TestRenameMatchesTheFile:

    @pytest.mark.parametrize( "how, said", [ ( "narrated again", "is not the local narrated.mp4" ), ( "no checksum", "Drive gives no checksum" ) ] )
    def test_a_file_that_cannot_be_matched_is_left_and_the_others_are_renamed( self, tmp_path, drive, capsys, how, said ):
        service, make = drive
        changed = _video( tmp_path, "v1/changed", explainer="repo/doc.md" )
        _video( tmp_path, "v1/same", narrated=NARRATED + 60, explainer="repo/doc.md" )
        old = _old_record( tmp_path, drive, "v1/changed", "v1/same" )
        held = service.uploads[ old[ "v1--changed.mp4" ][ "file_id" ] ]
        if how == "no checksum": del held[ "sha256Checksum" ]
        else:
            video = changed / folders.NARRATED_NAME
            when  = video.stat().st_mtime
            video.write_bytes( b"another narration" )
            os.utime( video, ( when, when ) )
        capsys.readouterr()
        assert _run( [ "rename", "--apply" ], tmp_path, make ) == 1
        assert "NOT RENAMED v1/changed" in ( out := capsys.readouterr().out ) and said in out
        assert held[ "name" ] == "v1--changed.mp4" and _saved( tmp_path )[ "videos" ][ "v1/changed" ][ "name" ] == "v1--changed.mp4"
        assert service.uploads[ old[ "v1--same.mp4" ][ "file_id" ] ][ "name" ].endswith( "-take-2.mp4" )

    def test_a_video_whose_folder_went_after_it_was_published_is_not_renamed( self, tmp_path, drive, capsys ):
        service, make = drive
        folder = _video( tmp_path )
        assert _run( [ "publish", KEY, "--apply" ], tmp_path, make ) == 0
        ( folder / folders.NARRATED_NAME ).unlink()
        assert _run( [ "rename", "--apply" ], tmp_path, make, dict( SETTINGS, zone=ZoneInfo( "UTC" ) ) ) == 1
        assert f"NOT RENAMED {KEY}" in capsys.readouterr().out
        assert [ f[ "name" ] for f in service.uploads.values() ] == [ NAME ]


class TestTheRealPublisher:

    def test_the_default_is_the_podcasts_factory_with_the_video_folder( self, tmp_path, monkeypatch ):
        built = []
        def build( self ):
            built.append( ( self.token_path, self.folder_name ) )
            raise DrivePublishError( "stop here" )
        monkeypatch.setattr( DrivePublisher, "_build_service", build )
        monkeypatch.setattr( pv.cu, "get_project_root", lambda: "/root" )
        assert _run( [ "close", "--apply" ], tmp_path, None ) == 1
        assert built == [ ( "/root/unused.json", "Lupin Public Videos" ) ]
