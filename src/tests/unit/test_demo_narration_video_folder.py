"""Unit tests for the demo video folder module, over real files in a temporary root."""

import os
import threading
from pathlib import Path

import pytest

from cosa.agents.demo_narration import video_folder as folders
from lupin_mcp.demo_video.demo_replay import make_demo_id

ROW = "9cb4f3d7-b075-4cf5-a9c5-5cc2dd657fd6"


def _folder( root, name="v1/9cb4f3d7", files=( "video.webm", "narration.txt" ), mtime=1000 ):
    directory = root / "io/demo-videos" / name
    directory.mkdir( parents=True, exist_ok=True )
    for file in files:
        ( directory / file ).write_text( "x" )
        os.utime( directory / file, ( mtime, mtime ) )
    return directory


def test_demo_root_defaults_to_the_project_root( tmp_path, monkeypatch ):
    monkeypatch.setattr( folders.cu, "get_project_root", lambda: str( tmp_path ) )
    assert folders.demo_root() == tmp_path.resolve() / "io/demo-videos"


def test_resolve_folder_returns_a_directory_under_the_root( tmp_path ):
    directory = _folder( tmp_path )
    assert folders.resolve_folder( "v1/9cb4f3d7", tmp_path ) == directory.resolve()


@pytest.mark.parametrize( "bad", [ None, 5, "", "  " ] )
def test_resolve_folder_refuses_a_missing_name( tmp_path, bad ):
    with pytest.raises( ValueError, match="must name a directory" ):
        folders.resolve_folder( bad, tmp_path )


@pytest.mark.parametrize( "bad", [ ".", "..", "../x", "/etc", "v1/../../.." ] )
def test_resolve_folder_refuses_a_path_outside_the_root( tmp_path, bad ):
    _folder( tmp_path )
    with pytest.raises( ValueError, match="must be under" ):
        folders.resolve_folder( bad, tmp_path )


def test_resolve_folder_refuses_a_folder_that_is_not_there( tmp_path ):
    with pytest.raises( ValueError, match="no demo video folder" ):
        folders.resolve_folder( "v9/nothing", tmp_path )


def test_find_video_folder_takes_the_newest_recording_across_releases( tmp_path ):
    _folder( tmp_path, "v1/9cb4f3d7", mtime=1000 )
    newest = _folder( tmp_path, "v2/9cb4f3d7", mtime=2000 )
    _folder( tmp_path, "v3/aaaaaaaa", mtime=3000 )
    assert folders.find_video_folder( ROW, tmp_path ) == newest.resolve()


def test_find_video_folder_is_none_without_a_recording( tmp_path ):
    _folder( tmp_path, files=( "narration.txt", ) )
    assert folders.find_video_folder( ROW, tmp_path ) is None


@pytest.mark.parametrize( "bad", [ "9cb4f3d7", "*", ROW.upper(), ROW + "/.." ] )
def test_find_video_folder_refuses_anything_but_a_full_row_id( tmp_path, bad ):
    with pytest.raises( ValueError, match="not a full row id" ):
        folders.find_video_folder( bad, tmp_path )


def test_is_narrated_needs_an_output_no_older_than_its_inputs( tmp_path ):
    directory = _folder( tmp_path )
    assert folders.is_narrated( directory ) is False
    ( directory / "narrated.mp4" ).write_text( "x" )
    os.utime( directory / "narrated.mp4", ( 1000, 1000 ) )
    assert folders.is_narrated( directory ) is True
    os.utime( directory / "narration.txt", ( 1001, 1001 ) )
    assert folders.is_narrated( directory ) is False


def test_a_newer_cards_file_makes_the_narrated_video_stale( tmp_path ):
    directory = _folder( tmp_path )
    ( directory / "narrated.mp4" ).write_text( "x" )
    os.utime( directory / "narrated.mp4", ( 1000, 1000 ) )
    ( directory / "cards.json" ).write_text( "{}" )
    os.utime( directory / "cards.json", ( 999, 999 ) )
    assert folders.is_narrated( directory ) is True
    os.utime( directory / "cards.json", ( 1001, 1001 ) )
    assert folders.is_narrated( directory ) is False


def test_a_claim_holds_until_released_or_stale( tmp_path ):
    directory = _folder( tmp_path )
    assert folders.is_narrating( directory ) is False
    assert folders.claim_narration( directory, "dn-1" ) is True
    assert folders.claim_narration( directory, "dn-1" ) is False
    made = ( directory / ".narrating" ).stat().st_mtime
    assert folders.is_narrating( directory, now=made + folders.MARKER_STALE_SECONDS - 1 ) is True
    assert folders.is_narrating( directory, now=made + folders.MARKER_STALE_SECONDS ) is False
    os.utime( directory / ".narrating", ( 1, 1 ) )
    assert folders.claim_narration( directory, "dn-1" ) is True
    folders.release_narration( directory, "dn-1" )
    folders.release_narration( directory, "dn-1" )
    assert not ( directory / ".narrating" ).exists()


def test_the_marker_holds_its_owner_and_only_the_owner_renews_or_releases_it( tmp_path ):
    directory = _folder( tmp_path )
    marker    = directory / ".narrating"
    assert folders.renew_narration( directory, "px-1" ) is False and not marker.exists()
    assert folders.claim_narration( directory, "px-1" ) is True
    assert marker.read_text() == "px-1"
    os.utime( marker, ( 1, 1 ) )
    assert ( folders.renew_narration( directory, "px-2" ), marker.stat().st_mtime ) == ( False, 1 )
    folders.release_narration( directory, "px-2" )
    assert marker.exists()
    assert folders.renew_narration( directory, "px-1" ) is True and folders.is_narrating( directory ) is True
    folders.release_narration( directory, "px-1" )
    assert not marker.exists()


def test_an_empty_marker_counts_as_another_runs( tmp_path ):
    directory = _folder( tmp_path )
    ( directory / ".narrating" ).write_text( "" )
    assert folders.renew_narration( directory, "px-1" ) is False
    folders.release_narration( directory, "px-1" )
    assert ( directory / ".narrating" ).exists()


def test_a_marker_that_is_a_folder_or_a_link_is_never_the_owners( tmp_path ):
    directory = _folder( tmp_path )
    ( directory / ".narrating" ).mkdir()
    assert folders.renew_narration( directory, "px-1" ) is False
    ( directory / ".narrating" ).rmdir()
    target = tmp_path / "elsewhere"
    target.write_text( "px-1" )
    ( directory / ".narrating" ).symlink_to( target )
    assert folders.renew_narration( directory, "px-1" ) is False
    folders.release_narration( directory, "px-1" )
    assert target.exists() and ( directory / ".narrating" ).is_symlink()


@pytest.mark.parametrize( "owner", [ "", "  ", None, 7, "a\nb", "x" * 1001 ] )
def test_a_claim_needs_a_real_owner( tmp_path, owner ):
    with pytest.raises( ValueError ):
        folders.claim_narration( _folder( tmp_path ), owner )


def test_view_link_quotes_the_path_under_the_lupin_scope( tmp_path ):
    directory = _folder( tmp_path, "v 1/demo" )
    assert folders.view_link( directory, "video.webm", "Silent video", tmp_path ) == "[Silent video](/app/docs?path=lupin/io/demo-videos/v%201/demo/video.webm)"


def test_narrate_link_names_the_page_and_the_row():
    assert folders.narrate_link( ROW ) == f"[Narrate ▶](/app/tasks/narrate?row={ROW})"


def test_describe_video_without_a_recording( tmp_path ):
    state = folders.describe_video( ROW, tmp_path )
    assert state == { "found": False, "folder": None, "has_narration": False, "narrated": False, "narrating": False,
                      "video_link": None, "narrated_link": None }


def test_describe_video_follows_the_files( tmp_path ):
    directory = _folder( tmp_path, files=( "video.webm", ) )
    state     = folders.describe_video( ROW, tmp_path )
    assert ( state[ "found" ], state[ "folder" ], state[ "has_narration" ], state[ "narrated_link" ] ) == ( True, "v1/9cb4f3d7", False, None )
    ( directory / "narration.txt" ).write_text( "Hi." )
    os.utime( directory / "narration.txt", ( 1000, 1000 ) )
    ( directory / "narrated.mp4" ).write_text( "x" )
    state = folders.describe_video( ROW, tmp_path )
    assert state[ "has_narration" ] is True and state[ "narrated" ] is True
    assert state[ "narrated_link" ].endswith( "v1/9cb4f3d7/narrated.mp4)" )
    assert state[ "video_link" ].endswith( "v1/9cb4f3d7/video.webm)" )


def test_of_many_simultaneous_claims_exactly_one_wins( tmp_path ):
    barrier, won = threading.Barrier( 16 ), []

    def claim():
        barrier.wait()
        won.append( folders.claim_narration( tmp_path, "dn-1" ) )

    for _ in range( 20 ):
        folders.release_narration( tmp_path, "dn-1" )
        won.clear()
        threads = [ threading.Thread( target=claim ) for _ in range( 16 ) ]
        for thread in threads: thread.start()
        for thread in threads: thread.join()
        assert won.count( True ) == 1


def test_a_timeline_newer_than_the_narrated_video_makes_it_stale( tmp_path ):
    directory = _folder( tmp_path, files=( "video.webm", "narration.txt", "narrated.mp4" ) )
    assert folders.is_narrated( directory ) is True
    ( directory / "timeline.json" ).write_text( "{}" )
    os.utime( directory / "timeline.json", ( 2000, 2000 ) )
    assert folders.is_narrated( directory ) is False


@pytest.mark.parametrize( "link", [ Path.symlink_to, Path.hardlink_to ] )
@pytest.mark.parametrize( "age", [ 1, None ] )
def test_claiming_never_writes_through_a_linked_marker( tmp_path, link, age ):
    directory = _folder( tmp_path )
    outside   = tmp_path / "outside"
    outside.write_text( "keep me" )
    if age: os.utime( outside, ( age, age ) )
    link( directory / ".narrating", outside )
    claimed = folders.claim_narration( directory, "dn-1" )
    assert outside.read_text() == "keep me"
    assert claimed is ( age is not None or link is Path.symlink_to )


def test_claiming_refuses_a_linked_lock_file_and_creates_nothing_outside( tmp_path ):
    directory = _folder( tmp_path )
    outside   = tmp_path / "planted"
    ( directory / ".narrating.lock" ).symlink_to( outside )
    with pytest.raises( OSError ):
        folders.claim_narration( directory, "dn-1" )
    assert not outside.exists()
    assert not ( directory / ".narrating" ).exists()


@pytest.mark.parametrize( "full, short", [
    ( "[LUPIN] Fix the gallery", "Fix the gallery" ),
    ( "[A] [B]  Two   tags and spaces", "Two tags and spaces" ),
    ( "No tag", "No tag" ),
    ( "[LUPIN]", "" ),
    ( "x" * 70, "x" * 70 ),
    ( "word " * 30, " ".join( [ "word" ] * 13 ) + "…" ),
    ( "y" * 100, "y" * 69 + "…" ),
] )
def test_short_title_drops_tags_and_cuts_at_a_word( full, short ):
    assert folders.short_title( full ) == short
    assert len( folders.short_title( full ) ) <= folders.TITLE_MAX


def test_write_title_saves_the_short_form_and_reads_back( tmp_path ):
    assert folders.write_title( tmp_path, "[LUPIN] Fix the gallery" ) == "Fix the gallery"
    assert ( tmp_path / "title.txt" ).read_text() == "Fix the gallery\n"
    assert folders.read_title( tmp_path ) == "Fix the gallery"


def test_write_title_writes_nothing_for_an_empty_title( tmp_path ):
    assert folders.write_title( tmp_path, "[LUPIN]" ) == "" and not ( tmp_path / "title.txt" ).exists()


def test_read_title_without_a_saved_title_uses_the_folder_name( tmp_path ):
    assert folders.read_title( tmp_path / "gone" ) == "gone"
    assert folders.read_title( tmp_path, ROW ) == tmp_path.name, "no fetcher"
    ( tmp_path / "title.txt" ).write_text( "  \n" )
    assert folders.read_title( tmp_path, None, lambda row: "x" ) == tmp_path.name, "no row id"


def test_read_title_fetches_and_saves_the_stores_title( tmp_path ):
    assert folders.read_title( tmp_path, ROW, lambda row: f"[L] From {row[ :4 ]}" ) == "From 9cb4"
    assert ( tmp_path / "title.txt" ).read_text() == "From 9cb4\n"


@pytest.mark.parametrize( "fetched", [ None, 7, "[L]" ] )
def test_read_title_falls_through_when_the_store_gives_nothing_usable( tmp_path, fetched ):
    assert folders.read_title( tmp_path, ROW, lambda row: fetched ) == tmp_path.name


def test_read_title_falls_through_when_the_fetch_raises( tmp_path ):
    def down( row ): raise ConnectionError( "store down" )
    assert folders.read_title( tmp_path, ROW, down ) == tmp_path.name


def test_read_title_still_answers_when_the_folder_cannot_be_written( tmp_path, monkeypatch ):
    monkeypatch.setattr( folders, "write_title", lambda directory, title: ( _ for _ in () ).throw( PermissionError( "read-only" ) ) )
    assert folders.read_title( tmp_path, ROW, lambda row: "Kept" ) == "Kept"


def test_read_title_treats_a_title_that_is_not_utf8_as_absent( tmp_path ):
    ( tmp_path / "title.txt" ).write_bytes( b"\xff\xfe" )
    assert folders.read_title( tmp_path ) == tmp_path.name


def test_read_title_cuts_a_saved_title_to_the_short_form( tmp_path ):
    ( tmp_path / "title.txt" ).write_text( "[X] " + "word " * 40000 )
    assert folders.read_title( tmp_path ) == folders.short_title( "word " * 40000 ) and len( folders.read_title( tmp_path ) ) <= folders.TITLE_MAX


def test_read_title_ignores_a_title_that_is_a_link( tmp_path ):
    target = tmp_path / "elsewhere.txt"
    target.write_text( "From a link" )
    folder = tmp_path / "v1"
    folder.mkdir()
    ( folder / "title.txt" ).symlink_to( target )
    assert folders.read_title( folder ) == "v1"


def test_write_title_never_writes_through_a_link( tmp_path ):
    target = tmp_path / "elsewhere.txt"
    folder = tmp_path / "v1"
    folder.mkdir()
    ( folder / "title.txt" ).symlink_to( target )
    with pytest.raises( OSError ):
        folders.write_title( folder, "Anything" )
    assert not target.exists()


@pytest.mark.parametrize( "name", [ "video.webm", "narrated.mp4" ] )
def test_a_saved_title_carries_the_videos_modification_time( tmp_path, name ):
    ( tmp_path / name ).write_text( "x" )
    os.utime( tmp_path / name, ( 1000, 1000 ) )
    folders.write_title( tmp_path, "Fix it" )
    assert ( tmp_path / "title.txt" ).stat().st_mtime == 1000


def test_a_saved_title_with_no_video_keeps_its_own_time( tmp_path ):
    folders.write_title( tmp_path, "Fix it" )
    assert ( tmp_path / "title.txt" ).stat().st_mtime > 1_000_000


def test_read_title_does_not_open_a_named_pipe( tmp_path ):
    os.mkfifo( tmp_path / "title.txt" )
    assert folders.read_title( tmp_path ) == tmp_path.name


DEMO = "demo-20261217T170000Z-a1b2"


def test_a_feature_demo_is_found_by_its_own_id( tmp_path ):
    directory = _folder( tmp_path, f"v1/{DEMO}" )
    assert folders.find_video_folder( DEMO, tmp_path ) == directory.resolve()
    assert folders.describe_video( DEMO, tmp_path )[ "folder" ] == f"v1/{DEMO}"
    assert folders.narrate_link( DEMO ) == f"[Narrate ▶](/app/tasks/narrate?demo={DEMO})"


@pytest.mark.parametrize( "name", [ "demo-1", "demo-20261217T170000Z-A1B2", f"{DEMO}/..", f"x{DEMO}", f"{DEMO}\n", ROW, "9cb4f3d7" ] )
def test_only_an_id_the_runner_makes_is_a_feature_demo( name ):
    assert folders.is_feature_demo( name ) is False


def test_the_runners_own_ids_are_feature_demos():
    assert folders.is_feature_demo( make_demo_id() )


def test_the_marker_reader_returns_raw_bytes_unstripped_and_none_for_a_link_a_directory_or_a_missing_file( tmp_path ):
    """_holds_claim compares these bytes exactly; _read_live_marker strips and decodes them."""
    from cosa.agents.demo_narration import video_folder as vf
    marker = tmp_path / "marker"
    marker.write_bytes( b" job-1\n" )
    assert vf._read_marker_bytes( marker ) == b" job-1\n"
    assert vf._read_live_marker( marker ) == "job-1"
    ( tmp_path / "link" ).symlink_to( marker )
    assert vf._read_marker_bytes( tmp_path / "link" ) is None
    assert vf._read_marker_bytes( tmp_path ) is None
    assert vf._read_marker_bytes( tmp_path / "missing" ) is None
