"""
Unit tests for cosa.agents.demo_narration.publish.

No Google call is made: the real DrivePublisher runs over the fake service of test_drive_publisher.
Videos and documentation pages live in a temporary project root.
"""

import os

import pytest

from cosa.agents.demo_narration import publish as pv
from cosa.agents.demo_narration import video_folder as folders
from cosa.utils.drive_publisher import DrivePublisher, DrivePublishError
from tests.unit.test_drive_publisher import FakeDriveService

KEY      = "v1/demo-a"
SETTINGS = { "enabled": True, "folder": "Lupin Public Videos", "token_path": "/unused.json", "podcast_folder": "Lupin AF Mobile/Podcasts" }


def _video( root, key=KEY ):
    folder = root / "io" / "demo-videos" / key
    folder.mkdir( parents=True )
    ( folder / folders.NARRATION ).write_text( "words" )
    ( folder / folders.NARRATED_NAME ).write_bytes( b"mp4" )
    os.utime( folder / folders.NARRATION, ( 1000, 1000 ) )
    ( folder / folders.TITLE_NAME ).write_text( "A title\n" )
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


def _run( argv, root, make, settings=SETTINGS ):
    return pv.main( argv, settings=settings, make_publisher=make, project_root=str( root ) )


def _never( config ): raise AssertionError( "a publisher was built" )


class TestSettings:

    def test_reads_the_keys_and_defaults_to_off( self ):
        class Config:
            def get( self, key, default=None, return_type=None ): return default
        assert pv.load_settings( Config() ) == { "enabled": False, "folder": "Lupin Public Videos",
                                                 "token_path": pv.DEFAULT_TOKEN_PATH, "podcast_folder": "Lupin AF Mobile/Podcasts" }

    def test_the_shipped_ini_names_a_safe_folder( self ):
        settings = pv.load_settings()
        assert pv.check_folder_name( settings[ "folder" ], settings[ "podcast_folder" ] ) == "Lupin Public Videos"

    @pytest.mark.parametrize( "folder", [ "", " ", "A/B", "lupin af mobile" ] )
    def test_a_folder_that_could_expose_more_is_refused( self, folder ):
        with pytest.raises( pv.PublishRefused ):
            pv.check_folder_name( folder, "Lupin AF Mobile/Podcasts" )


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
        assert "v1--demo-a.mp4" in out and "src/docs/page.md" in out and "nothing was sent" in out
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
        assert ( stored[ "name" ], stored[ "description" ] ) == ( "v1--demo-a.mp4", "A title" )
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


class TestTakedownAndClose:

    def test_takedown_dry_run_changes_nothing( self, tmp_path ):
        assert _run( [ "takedown", KEY ], tmp_path, _never ) == 0

    def test_takedown_deletes_the_file_and_the_link_even_with_publishing_off( self, tmp_path, drive ):
        service, make = drive
        _video( tmp_path )
        page = _page( tmp_path, f"{pv.marker_for( KEY )}\n" )
        _run( [ "publish", KEY, "--apply" ], tmp_path, make )
        assert _run( [ "takedown", KEY, "--apply" ], tmp_path, make, dict( SETTINGS, enabled=False ) ) == 0
        assert service.uploads == {}
        assert "Watch" not in page.read_text()

    def test_takedown_of_what_was_never_published( self, tmp_path, drive, capsys ):
        _service, make = drive
        assert _run( [ "takedown", KEY, "--apply" ], tmp_path, make ) == 0
        assert "is not on Drive" in capsys.readouterr().out

    def test_close_removes_public_access( self, tmp_path, drive, capsys ):
        service, make = drive
        _video( tmp_path )
        _run( [ "publish", KEY, "--apply" ], tmp_path, make )
        assert _run( [ "close" ], tmp_path, _never ) == 0
        assert _run( [ "close", "--apply" ], tmp_path, make ) == 0
        assert all( permissions == [] for permissions in service.permissions_by_id.values() )
        assert "Removed 1" in capsys.readouterr().out

    def test_close_with_no_folder( self, tmp_path, drive ):
        _service, make = drive
        assert _run( [ "close", "--apply" ], tmp_path, make ) == 0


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
