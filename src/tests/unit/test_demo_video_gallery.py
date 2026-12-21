"""Unit tests for the demo video gallery: the list, its door, its page and the PR command."""

import datetime
import json
import os
from pathlib import Path

import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient

from cosa.agents.demo_narration import gallery
from cosa.agents.demo_narration import video_folder as folders
from cosa.rest.middleware.api_key_auth import require_api_key_or_jwt
from cosa.rest.routers import demo_videos, pages

NOW = datetime.datetime( 2026, 12, 16, 18, 0, tzinfo=datetime.timezone.utc )


def _video( root, release, name, files, when ):
    """Write one demo video folder whose files all carry the mtime `when`."""
    directory = root / "io/demo-videos" / release / name
    directory.mkdir( parents=True )
    for file in files:
        ( directory / file ).write_text( "x" )
        os.utime( directory / file, ( when, when ) )
    return directory


@pytest.fixture
def root( tmp_path ):
    """Three videos across two releases, a folder with no video, and a stray file at each level."""
    _video( tmp_path, "v1", "aaaaaaaa", [ "video.webm" ], 1000 )
    _video( tmp_path, "v1", "bbbbbbbb", [ "video.webm", "narrated.mp4" ], 3000 )
    _video( tmp_path, "v2", "feature demo", [ "narrated.mp4" ], 2000 )
    _video( tmp_path, "v2", "cccccccc", [ "narration.txt" ], 4000 )
    ( tmp_path / "io/demo-videos/stray.txt" ).write_text( "x" )
    ( tmp_path / "io/demo-videos/v1/stray.txt" ).write_text( "x" )
    return tmp_path


def test_the_list_is_newest_first_with_release_name_and_status( root ):
    videos = gallery.list_videos( root )
    assert [ ( v[ "release" ], v[ "name" ], v[ "narrated" ] ) for v in videos ] == [ ( "v1", "bbbbbbbb", True ), ( "v2", "feature demo", True ), ( "v1", "aaaaaaaa", False ) ]
    assert videos[ 0 ][ "recorded_at" ] == datetime.datetime.fromtimestamp( 3000, datetime.timezone.utc ).isoformat()
    assert videos[ 0 ][ "video_link" ] == "[Silent](/app/docs?path=lupin/io/demo-videos/v1/bbbbbbbb/video.webm)"
    assert videos[ 0 ][ "narrated_link" ] == "[Narrated](/app/docs?path=lupin/io/demo-videos/v1/bbbbbbbb/narrated.mp4)"
    assert videos[ 1 ][ "video_link" ] is None and videos[ 2 ][ "narrated_link" ] is None


def test_the_list_is_empty_with_no_demo_folder( tmp_path ):
    assert gallery.list_videos( tmp_path ) == []


def test_a_folder_that_links_outside_the_demo_videos_is_not_listed( root, tmp_path_factory ):
    outside = tmp_path_factory.mktemp( "outside" )
    ( outside / "video.webm" ).write_text( "x" )
    ( root / "io/demo-videos/v1/dddddddd" ).symlink_to( outside )
    assert "dddddddd" not in [ v[ "name" ] for v in gallery.list_videos( root ) ]


def test_the_pr_list_names_the_releases_videos_with_links_and_says_they_are_dead( root ):
    text = gallery.pr_list( "v1", "http://localhost:7999/", root, NOW )
    assert text.startswith( "## Demo videos\n" ) and "do not work outside the dev host" in text
    assert "- `bbbbbbbb` (narrated): [Narrated](http://localhost:7999/app/docs?path=lupin/io/demo-videos/v1/bbbbbbbb/narrated.mp4)" in text
    assert "- `aaaaaaaa` (silent): [Silent](http://localhost:7999/app/docs?path=lupin/io/demo-videos/v1/aaaaaaaa/video.webm)" in text
    assert "feature demo" not in text and text.index( "bbbbbbbb" ) < text.index( "aaaaaaaa" )


def test_the_pr_list_marks_each_listed_folder_once_and_no_other( root ):
    base = root / "io/demo-videos"
    gallery.pr_list( "v1", "http://h", root, NOW )
    assert ( base / "v1/aaaaaaaa/pr-listed" ).read_text() == f"{NOW.isoformat()}\n"
    assert ( base / "v1/bbbbbbbb/pr-listed" ).is_file() and not ( base / "v2/feature demo/pr-listed" ).exists()
    gallery.pr_list( "v1", "http://h", root, NOW + datetime.timedelta( days=1 ) )
    assert ( base / "v1/aaaaaaaa/pr-listed" ).read_text() == f"{NOW.isoformat()}\n"


def test_a_dry_run_writes_no_marker( root ):
    gallery.pr_list( "v1", "http://h", root, NOW, mark=False )
    assert not ( root / "io/demo-videos/v1/aaaaaaaa/pr-listed" ).exists()


def test_a_release_with_no_videos_says_so_and_names_the_ones_that_exist( root ):
    text = gallery.pr_list( "v9", "http://h", root, NOW )
    assert text == "## Demo videos\n\nNo demo videos for release v9. Releases with videos: v1, v2.\n"
    assert gallery.pr_list( "v9", "http://h", root / "empty", NOW ).endswith( "Releases with videos: none.\n" )


@pytest.mark.parametrize( "extra, marked", [ ( [], True ), ( [ "--dry-run" ], False ) ] )
def test_the_command_prints_the_list_for_the_project_root( root, monkeypatch, capsys, extra, marked ):
    monkeypatch.setattr( gallery.cu, "get_project_root", lambda: str( root ) )
    assert gallery.main( [ "--release", "v1", *extra ] ) == 0
    assert "http://localhost:7999/app/docs?path=lupin/io/demo-videos/v1/aaaaaaaa/video.webm" in capsys.readouterr().out
    assert ( root / "io/demo-videos/v1/aaaaaaaa/pr-listed" ).exists() is marked


def test_the_door_lists_the_videos_to_a_caller_and_refuses_no_credentials( root, monkeypatch ):
    monkeypatch.setattr( folders, "demo_root", lambda project_root=None: ( root / "io/demo-videos" ).resolve() )
    app = FastAPI()
    app.include_router( demo_videos.router )
    def refused(): raise HTTPException( status_code=401, detail="no" )
    app.dependency_overrides[ require_api_key_or_jwt ] = refused
    assert TestClient( app ).get( "/api/demo-videos" ).status_code == 401
    app.dependency_overrides[ require_api_key_or_jwt ] = lambda: "u1"
    body = TestClient( app ).get( "/api/demo-videos" ).json()
    assert [ v[ "name" ] for v in body[ "videos" ] ] == [ "bbbbbbbb", "feature demo", "aaaaaaaa" ]


def test_the_gallery_page_is_served_and_reads_the_list_door():
    app = FastAPI()
    app.include_router( pages.router )
    resp = TestClient( app ).get( "/app/demo-videos" )
    assert resp.status_code == 200 and resp.headers[ "cache-control" ] == "no-cache"
    assert '"/api/demo-videos"' in resp.text
    landing = ( Path( pages._static_dir ) / "html/landing.html" ).read_text()
    assert 'href="/app/demo-videos"' in landing


def test_a_pr_listed_link_to_a_missing_file_is_not_written_through( root, tmp_path_factory ):
    target = tmp_path_factory.mktemp( "outside" ) / "created"
    ( root / "io/demo-videos/v1/aaaaaaaa/pr-listed" ).symlink_to( target )
    text = gallery.pr_list( "v1", "http://h", root, NOW )
    assert "aaaaaaaa" in text and not target.exists()
    assert ( root / "io/demo-videos/v1/bbbbbbbb/pr-listed" ).is_file()


FULL = "bbbbbbbb-1111-4222-8333-444444444444"


def _no_store( row_id ):
    """A store that knows no row."""
    return None


def test_each_video_links_its_ticket_from_the_timelines_row_id( root ):
    ( root / "io/demo-videos/v1/bbbbbbbb/timeline.json" ).write_text( json.dumps( { "row_id" : FULL } ) )
    links = { v[ "name" ] : v[ "row_link" ] for v in gallery.list_videos( root, fetch_title=_no_store ) }
    assert links[ "bbbbbbbb" ] == f"[bbbbbbbb](/app/tasks/view?row={FULL})" and links[ "aaaaaaaa" ] is None
    narrate = { v[ "name" ] : v[ "narrate_link" ] for v in gallery.list_videos( root, fetch_title=_no_store ) }
    assert narrate[ "bbbbbbbb" ] == f"[Narrate ▶](/app/tasks/narrate?row={FULL})" and narrate[ "aaaaaaaa" ] is None
    text = gallery.pr_list( "v1", "http://h", root, NOW )
    assert f"[ticket](http://h/app/tasks/view?row={FULL})" in text
    assert text.count( "[ticket]" ) == 1, "a video with no full row id gets no ticket link"


@pytest.mark.parametrize( "content", [ "not json", "[]", "{}", json.dumps( { "row_id" : 7 } ), json.dumps( { "row_id" : "bbbbbbbb" } ),
                                       json.dumps( { "row_id" : "cccccccc-1111-4222-8333-444444444444" } ) ] )
def test_a_timeline_that_names_no_row_of_this_folder_gives_no_ticket_link( root, content ):
    ( root / "io/demo-videos/v1/bbbbbbbb/timeline.json" ).write_text( content )
    assert { v[ "name" ] : v[ "row_link" ] for v in gallery.list_videos( root, fetch_title=_no_store ) }[ "bbbbbbbb" ] is None


def test_each_video_carries_its_saved_title_else_the_stores_else_the_folder_name( root ):
    ( root / "io/demo-videos/v1/aaaaaaaa/title.txt" ).write_text( "Saved title\n" )
    ( root / "io/demo-videos/v1/bbbbbbbb/timeline.json" ).write_text( json.dumps( { "row_id" : FULL } ) )
    asked  = []
    titles = { v[ "name" ] : v[ "title" ] for v in gallery.list_videos( root, fetch_title=lambda row_id: asked.append( row_id ) or "[LUPIN] Fix the gallery" ) }
    assert titles == { "aaaaaaaa": "Saved title", "bbbbbbbb": "Fix the gallery", "feature demo": "feature demo" }
    assert asked == [ FULL ], "only a video with a row id and no saved title asks the store"
    asked.clear()
    gallery.list_videos( root, fetch_title=lambda row_id: asked.append( row_id ) )
    assert asked == [], "the store title was saved, so the second listing makes no store call"


def test_an_unreachable_store_leaves_the_folder_name_as_the_title( root, monkeypatch ):
    ( root / "io/demo-videos/v1/bbbbbbbb/timeline.json" ).write_text( json.dumps( { "row_id" : FULL } ) )
    monkeypatch.setattr( gallery, "store_title", lambda row_id, project_root=None: None )
    assert { v[ "name" ] : v[ "title" ] for v in gallery.list_videos( root ) }[ "bbbbbbbb" ] == "bbbbbbbb"


class _Config:
    def __init__( self, env_var_name=None ): pass
    def get( self, key, default="" ): return "http://store"


def test_store_title_reads_the_row_title( monkeypatch, tmp_path ):
    import cosa.config.configuration_manager as cm
    monkeypatch.setattr( cm, "ConfigurationManager", _Config )
    monkeypatch.setattr( gallery.task_store_client, "read_api_key", lambda env: "key" )
    seen = {}
    def get_task( settings, key, row_id ):
        seen.update( settings=settings, key=key, row=row_id )
        return True, 200, { "title": "A title" }
    monkeypatch.setattr( gallery.task_store_client, "get_task", get_task )
    assert gallery.store_title( FULL, tmp_path ) == "A title"
    assert seen == { "settings": { "api_base_url": "http://store", "timeout_seconds": 5.0 }, "key": "key", "row": FULL }


def test_store_title_is_none_when_the_store_refuses( monkeypatch, tmp_path ):
    import cosa.config.configuration_manager as cm
    monkeypatch.setattr( cm, "ConfigurationManager", _Config )
    monkeypatch.setattr( gallery.task_store_client, "read_api_key", lambda env: "key" )
    monkeypatch.setattr( gallery.task_store_client, "get_task", lambda *a: ( False, 404, {} ) )
    assert gallery.store_title( FULL, tmp_path ) is None


def test_store_title_is_none_when_anything_raises( monkeypatch ):
    import cosa.config.configuration_manager as cm
    monkeypatch.setattr( cm, "ConfigurationManager", _Config )
    monkeypatch.setattr( gallery.cu, "get_project_root", lambda: "/nowhere" )
    monkeypatch.setattr( gallery.task_store_client, "read_api_key", lambda env: ( _ for _ in () ).throw( ValueError( "no key" ) ) )
    assert gallery.store_title( FULL ) is None


def test_the_default_fetcher_is_store_title_for_this_project_root( root, monkeypatch ):
    ( root / "io/demo-videos/v1/bbbbbbbb/timeline.json" ).write_text( json.dumps( { "row_id" : FULL } ) )
    monkeypatch.setattr( gallery, "store_title", lambda row_id, project_root=None: f"Title of {row_id[ :4 ]} in {project_root.name}" )
    assert { v[ "name" ] : v[ "title" ] for v in gallery.list_videos( root ) }[ "bbbbbbbb" ] == f"Title of bbbb in {root.name}"


def test_one_page_load_reads_the_store_for_a_limited_time_in_all( root ):
    for name in ( "aaaaaaaa", "bbbbbbbb" ):
        ( root / "io/demo-videos/v1" / name / "timeline.json" ).write_text( json.dumps( { "row_id" : f"{name}-1111-4222-8333-444444444444" } ) )
    ticks = iter( [ 0.0, 1.0, gallery.STORE_BUDGET + 1 ] )
    asked = []
    titles = { v[ "name" ] : v[ "title" ] for v in gallery.list_videos( root, fetch_title=lambda row_id: asked.append( row_id ) or "Store title", clock=lambda: next( ticks ) ) }
    assert len( asked ) == 1, "the second untitled video found the budget spent"
    assert sorted( [ titles[ "aaaaaaaa" ], titles[ "bbbbbbbb" ] ] ) == sorted( [ "Store title", "aaaaaaaa" if titles[ "bbbbbbbb" ] == "Store title" else "bbbbbbbb" ] )


def test_the_pr_list_asks_the_store_for_nothing( root, monkeypatch ):
    ( root / "io/demo-videos/v1/bbbbbbbb/timeline.json" ).write_text( json.dumps( { "row_id" : FULL } ) )
    monkeypatch.setattr( gallery, "store_title", lambda *a, **k: pytest.fail( "the PR list must not read the store" ) )
    gallery.pr_list( "v1", "http://h", root, NOW, mark=False )
    assert not ( root / "io/demo-videos/v1/bbbbbbbb/title.txt" ).exists()


def test_a_feature_demo_is_tagged_and_has_a_narrate_link_without_a_ticket( root ):
    demo = "demo-20261217T170000Z-a1b2"
    ( _video( root, "v2", demo, [ "video.webm" ], 5000 ) / "title.txt" ).write_text( "Logging out" )
    first, *others = gallery.list_videos( root, fetch_title=_no_store )
    assert ( first[ "name" ], first[ "feature_demo" ], first[ "title" ], first[ "row_link" ] ) == ( demo, True, "Logging out", None )
    assert first[ "narrate_link" ] == f"[Narrate ▶](/app/tasks/narrate?demo={demo})"
    assert len( others ) == 3 and not any( video[ "feature_demo" ] for video in others )


# ---- a process explainer's folder in the gallery (row 5.5)

def _explainer( root, release, name, files, when ):
    """One explainer run folder: its scene copy and `files`, all stamped `when`."""
    return _video( root, release, name, [ "explainer.scenes.json", *files ], when )


def test_a_narrated_explainer_is_tagged_linked_to_its_viewer_and_has_no_microphone( tmp_path ):
    _explainer( tmp_path, "v3", "demo-20261221T150000Z-aaaa", [ "narrated.mp4" ], 5000 )
    [ entry ] = gallery.list_videos( tmp_path, fetch_title=lambda row_id: None )
    assert ( entry[ "explainer" ], entry[ "narrated" ], entry[ "out_of_date" ] ) == ( True, True, False )
    assert entry[ "viewer_link" ] == "[Viewer](/app/explainers/preview?id=demo-20261221T150000Z-aaaa)"
    assert entry[ "narrate_link" ] is None
    assert entry[ "narrated_link" ].startswith( "[Narrated](" )


def test_an_explainer_edited_after_it_was_narrated_is_out_of_date_and_not_current( tmp_path ):
    folder = _explainer( tmp_path, "v3", "demo-20261221T150000Z-bbbb", [ "narrated.mp4" ], 5000 )
    os.utime( folder / "explainer.scenes.json", ( 6000, 6000 ) )
    [ entry ] = gallery.list_videos( tmp_path, fetch_title=lambda row_id: None )
    assert ( entry[ "narrated" ], entry[ "out_of_date" ], entry[ "narrated_link" ] ) == ( False, True, None )
    assert folders.is_narrated( folder ) is False


def test_a_folder_holding_only_a_preview_is_not_listed( tmp_path ):
    _explainer( tmp_path, "v3", "demo-20261221T150000Z-cccc", [ "preview.mp4", "run.json" ], 5000 )
    assert gallery.list_videos( tmp_path, fetch_title=lambda row_id: None ) == []


def test_an_ordinary_video_is_not_an_explainer_and_keeps_its_microphone( root ):
    entry = next( v for v in gallery.list_videos( root, fetch_title=lambda row_id: None ) if v[ "name" ] == "aaaaaaaa" )
    assert ( entry[ "explainer" ], entry[ "viewer_link" ], entry[ "out_of_date" ] ) == ( False, None, False )


def test_the_pr_list_links_the_viewer_of_an_explainer_with_no_other_link( tmp_path ):
    _explainer( tmp_path, "v3", "demo-20261221T150000Z-dddd", [ "narrated.mp4" ], 5000 )
    folder = tmp_path / "io/demo-videos/v3/demo-20261221T150000Z-dddd"
    os.utime( folder / "explainer.scenes.json", ( 6000, 6000 ) )
    text = gallery.pr_list( "v3", "http://h", tmp_path, NOW, mark=False )
    assert "(http://h/app/explainers/preview?id=demo-20261221T150000Z-dddd)" in text
