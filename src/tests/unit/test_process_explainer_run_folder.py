"""A run folder and its view door: one answer for every bad id, and admins only."""

import json
import os

import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient

from cosa.agents.demo_narration import video_folder as folders
from cosa.agents.process_explainer import checks
from cosa.agents.process_explainer import notes
from cosa.agents.process_explainer import run_folder as runs
from cosa.agents.process_explainer.timing import times_for
from cosa.rest.auth_middleware import require_admin
from cosa.rest.routers import explainers
from tests.unit.test_process_explainer_checks import REPO, Site, StandIn, rulings, said

RUN_ID = "demo-20261217T170000Z-a1b2"
ADMIN  = { "uid": "u1", "email": "rick@example.com", "roles": [ "admin" ] }


@pytest.fixture
def site( tmp_path, monkeypatch ):
    """A served repo with a scene file, and a demo video root in tmp_path holding one run of it."""
    found = Site( tmp_path )
    root  = ( tmp_path / "io/demo-videos" ).resolve()
    monkeypatch.setattr( folders, "demo_root", lambda project_root=None: root )
    monkeypatch.setattr( runs, "served_repos", lambda: found.repos )
    found.root_of_videos = root
    found.run            = root / "v1" / RUN_ID
    found.run.mkdir( parents=True )
    runs.start_run( found.run, "px-1", f"{REPO}/docs/snooze.scenes.json", found.scene.read_bytes(), None, False )
    return found


def client( admin=True ):
    app = FastAPI()
    app.include_router( explainers.router )
    def person():
        if not admin: raise HTTPException( status_code=403, detail="Insufficient permissions" )
        return ADMIN
    app.dependency_overrides[ require_admin ] = person
    return TestClient( app )


def snapshot( root ):
    """Every file under root with its bytes and its time, to show that nothing changed."""
    return { str( path ): ( path.read_bytes(), path.stat().st_mtime_ns ) for path in root.rglob( "*" ) if path.is_file() }


# ---- the files

def test_start_run_writes_run_json_and_an_exact_copy( site ):
    run = json.loads( ( site.run / runs.RUN_NAME ).read_text() )
    assert { key: run[ key ] for key in ( "run_id", "job_id", "dry_run", "source", "answers", "stage", "stopped_because", "copied_back_sha256" ) } == {
        "run_id": RUN_ID, "job_id": "px-1", "dry_run": False, "source": f"{REPO}/docs/snooze.scenes.json", "answers": None, "stage": runs.CHECKING,
        "stopped_because": None, "copied_back_sha256": None }
    assert ( site.run / runs.SCENES_NAME ).read_bytes() == site.scene.read_bytes()
    with pytest.raises( FileExistsError ):
        runs.start_run( site.run, "px-2", "x/y.scenes.json", b"{}", None, False )


def test_update_run_changes_only_the_fields_named( site ):
    assert runs.update_run( site.run, stage=runs.READY, seconds=9 )[ "job_id" ] == "px-1"
    assert json.loads( ( site.run / runs.RUN_NAME ).read_text() )[ "stage" ] == runs.READY
    ( site.run / runs.RUN_NAME ).write_text( "[]" )
    with pytest.raises( ValueError, match="not a JSON object" ):
        runs.update_run( site.run, stage=runs.FAILED )


def test_a_lost_claim_is_noted_only_for_the_job_that_run_json_names( site ):
    before = ( site.run / runs.RUN_NAME ).read_text()
    assert runs.record_claim_lost( site.run, "px-2", "gone" ) is False
    assert ( site.run / runs.RUN_NAME ).read_text() == before
    assert runs.record_claim_lost( site.run, "px-1", "gone" ) is True
    run = json.loads( ( site.run / runs.RUN_NAME ).read_text() )
    assert ( run[ "stage" ], run[ "claim_lost" ][ "job_id" ], run[ "claim_lost" ][ "because" ] ) == ( runs.CHECKING, "px-1", "gone" )
    ( site.run / runs.RUN_NAME ).unlink()
    assert runs.record_claim_lost( site.run, "px-1", "gone" ) is False and not ( site.run / runs.RUN_NAME ).exists()


def test_find_run_folder_returns_the_folder_its_run_and_its_scenes( site ):
    directory, run, scenes = runs.find_run_folder( RUN_ID, site.repos )
    assert ( directory, run[ "run_id" ], scenes[ "title" ] ) == ( site.run, RUN_ID, "How a snooze works" )


def test_the_newer_of_two_releases_is_found( site ):
    newer = site.root_of_videos / "v2" / RUN_ID
    newer.mkdir( parents=True )
    runs.start_run( newer, "px-2", "a/b.scenes.json", site.scene.read_bytes(), None, False )
    os.utime( site.run, ( 1, 1 ) )
    assert runs.find_run_folder( RUN_ID, site.repos )[ 0 ] == newer


def test_served_repos_is_the_doc_viewers_registry( monkeypatch ):
    from cosa.rest.routers import docs_files
    monkeypatch.setattr( docs_files, "_get_scope_registry", lambda: { "lupin": "scope" } )
    assert runs.served_repos() == { "lupin": "scope" }


# ---- the five bad ids, and some more, at the function and at the door

def ordinary_video( site ):
    other = site.root_of_videos / "v1" / "demo-20261217T170000Z-ffff"
    other.mkdir()
    ( other / "video.webm" ).write_text( "x" )
    return other.name


def only_a_preview( site ):
    other = site.root_of_videos / "v1" / "demo-20261217T170000Z-eeee"
    other.mkdir()
    ( other / "preview.mp4" ).write_text( "x" )
    return other.name


def unreadable_scenes( site ):
    ( site.run / runs.SCENES_NAME ).write_text( "{ not json" )
    return RUN_ID


def unreadable_run( site ):
    ( site.run / runs.RUN_NAME ).write_text( json.dumps( { "run_id": "demo-20261217T170000Z-0000" } ) )
    return RUN_ID


def no_run_file( site ):
    ( site.run / runs.RUN_NAME ).unlink()
    return RUN_ID


def a_run_elsewhere( site, where, run_id ):
    """Make a whole run of run_id in where, which only its place keeps from being found."""
    where.mkdir( parents=True )
    runs.start_run( where, "px-9", f"{REPO}/docs/snooze.scenes.json", site.scene.read_bytes(), None, False )
    runs.update_run( where, run_id=run_id )
    return where


def linked_folder( site ):
    run_id = "demo-20261217T170000Z-dddd"
    ( site.root_of_videos / "v1" / run_id ).symlink_to( a_run_elsewhere( site, site.root_of_videos.parent / "elsewhere" / run_id, run_id ) )
    return run_id


def linked_release( site ):
    run_id = "demo-20261217T170000Z-cccc"
    a_run_elsewhere( site, site.root_of_videos.parent / "outside" / run_id, run_id )
    ( site.root_of_videos / "v2" ).symlink_to( site.root_of_videos.parent / "outside" )
    return run_id


def not_a_demo_id( site ):
    a_run_elsewhere( site, site.root_of_videos / "v1" / "not-a-demo-id", "not-a-demo-id" )
    return "not-a-demo-id"


BAD_IDS = {
    "an ordinary demo video's id"      : ordinary_video,
    "an ordinary video's row id"       : lambda site: "9cb4f3d7-b075-4cf5-a9c5-5cc2dd657fd6",
    "an id that does not exist"        : lambda site: "demo-20261217T170000Z-9999",
    "an id with ../ in it"             : lambda site: f"../v1/{RUN_ID}",
    "a folder that holds only a preview" : only_a_preview,
    "a scene file that cannot be read" : unreadable_scenes,
    "a run.json naming another run"    : unreadable_run,
    "a folder with no run.json"        : no_run_file,
    "a folder that is a link"          : linked_folder,
    "a release that is a link"         : linked_release,
    "a whole run under a name that is no demo id" : not_a_demo_id,
    "not a string"                     : lambda site: 7,
}


@pytest.mark.parametrize( "make", BAD_IDS.values(), ids=BAD_IDS.keys() )
def test_every_bad_id_gets_the_same_refusal_and_changes_no_file( site, make ):
    run_id = make( site )
    before = snapshot( site.root_of_videos )
    with pytest.raises( runs.RunNotFound, match=f"^{runs.NOT_A_RUN}$" ):
        runs.find_run_folder( run_id, site.repos )
    if isinstance( run_id, str ):
        answer = client().get( "/api/explainers/preview", params={ "id": run_id } )
        assert ( answer.status_code, answer.json() ) == ( 404, { "detail": { "code": "not_found", "message": runs.NOT_A_RUN } } )
    assert snapshot( site.root_of_videos ) == before


def test_the_view_refuses_anyone_but_an_admin_before_reading_a_file( site, monkeypatch ):
    monkeypatch.setattr( runs, "find_run_folder", lambda *args: pytest.fail( "a file was read" ) )
    assert client( admin=False ).get( "/api/explainers/preview", params={ "id": RUN_ID } ).status_code == 403


# ---- what the view says

def test_the_view_before_any_check_or_drawing( site ):
    folders.claim_narration( site.run, "px-1" )
    body = client().get( "/api/explainers/preview", params={ "id": RUN_ID } ).json()
    assert { key: body[ key ] for key in ( "run_id", "folder", "title", "stage", "busy", "checks", "may_narrate", "video", "seconds", "target_seconds" ) } == {
        "run_id": RUN_ID, "folder": f"v1/{RUN_ID}", "title": "How a snooze works", "stage": runs.CHECKING, "busy": True, "checks": None,
        "may_narrate": False, "video": None, "seconds": None, "target_seconds": 20 }
    first = body[ "scenes" ][ 0 ]
    assert ( first[ "name" ], first[ "still" ], first[ "lines" ][ 0 ][ "on" ], first[ "lines" ][ 1 ][ "on" ] ) == ( "a-tap", None, [ "phone", "server" ], [] )
    assert first[ "lines" ][ 0 ] | { "on": None } == { "number": 1, "text": "The phone asks the server to wait.", "on": None, "speaker": "Mr. Radio", "written_by": None, "result": None, "fault": None,
                                                        "reason": None, "acceptance": None, "accepted": False, "rests_on": None, "start": None, "end": None,
                                                        "narrated_start": None, "narrated_end": None }
    assert body[ "why_not" ].startswith( "The narration has not passed its checks" )
    assert body[ "speakers" ] == [ "Maria", "Mr. Radio" ]


def test_a_running_stage_with_no_live_claim_reads_as_interrupted( site ):
    body = client().get( "/api/explainers/preview", params={ "id": RUN_ID } ).json()
    assert ( body[ "stage" ], body[ "busy" ] ) == ( runs.INTERRUPTED, False )


def test_the_view_of_a_drawn_run_has_verdicts_times_stills_and_the_video( site ):
    agy  = StandIn( said( json.dumps( rulings( "ok", "adds", "ok" ) ) ) )
    with pytest.raises( checks.ChecksFailed ):
        checks.check_explainer( site.run / runs.SCENES_NAME, site.repos, site.run, config=site.config, agy_bin=str( site.agy ), runner=agy )
    scenes = json.loads( site.scene.read_text() )
    runs.update_run( site.run, stage=runs.READY, times=times_for( scenes, [ 1.0, 2.0, 1.5 ] ), title_seconds=4.0, seconds=12.5 )
    ( site.run / "preview.mp4" ).write_bytes( b"mp4" )
    ( site.run / "scene-1.svg" ).write_text( "<svg/>" )
    body = client().get( "/api/explainers/preview", params={ "id": RUN_ID } ).json()
    assert ( body[ "stage" ], body[ "seconds" ], body[ "checks" ][ "result" ] ) == ( runs.READY, 12.5, "refused" )
    assert body[ "video" ] == f"/api/docs/file?path=lupin/io/demo-videos/v1/{RUN_ID}/preview.mp4"
    assert body[ "scenes" ][ 0 ][ "still" ] == f"/api/docs/file?path=lupin/io/demo-videos/v1/{RUN_ID}/scene-1.svg"
    assert body[ "scenes" ][ 1 ][ "still" ] is None
    second = body[ "scenes" ][ 0 ][ "lines" ][ 1 ]
    assert ( second[ "result" ], second[ "fault" ], second[ "reason" ], second[ "start" ], second[ "end" ] ) == ( "refused", "adds", "reason 2", 5.0, 7.0 )
    assert len( second[ "rests_on" ] ) == 64 and body[ "may_narrate" ] is False


def test_narration_is_refused_to_a_dry_run_and_allowed_after_a_pass( site ):
    checks.check_explainer( site.run / runs.SCENES_NAME, site.repos, site.run, config=site.config, agy_bin=str( site.agy ), runner=StandIn() )
    run = json.loads( ( site.run / runs.RUN_NAME ).read_text() )
    assert runs.narration_refusal( site.run, run, site.repos ) is None
    line = { "scene": "a-tap", "text": "One line." }
    notes.save_additions( site.run, [ line ] )
    ( site.run / notes.NOTES_NAME ).write_text( json.dumps( { "sent_at": "2027-01-01T00:00:00+00:00", "notes": { "a-tap": "" }, "answered_by": None, "add_to_document": [ line ] } ) )
    assert runs.narration_refusal( site.run, run, site.repos ) is None, "a sentence for the document never holds narration"
    assert runs.narration_refusal( site.run, { **run, "dry_run": True }, site.repos ).startswith( "This run was a dry run" )
    assert runs.narration_refusal( site.run, { **run, "dry_run": None }, site.repos ).startswith( "This run was a dry run" )
    ( site.run / runs.SCENES_NAME ).write_text( "{}" )
    assert runs.narration_refusal( site.run, run, site.repos ).startswith( "The narration has not passed" )


def test_the_ordinary_narrate_door_finds_no_recording_in_a_run_folder( site ):
    assert folders.find_video_folder( RUN_ID ) is None


def test_a_path_that_vanished_after_the_glob_is_not_plain( tmp_path ):
    import stat
    assert runs._is_plain( tmp_path / "gone", stat.S_ISREG ) is False


def test_the_view_shows_how_each_key_point_was_ruled_on( site ):
    data = json.loads( site.scene.read_text() )
    data[ "scenes" ][ 0 ][ "key_point" ] = "Nothing is lost"
    ( site.run / runs.SCENES_NAME ).write_text( json.dumps( data ) )
    unchecked = client().get( "/api/explainers/preview", params={ "id": RUN_ID } ).json()[ "scenes" ]
    assert unchecked[ 0 ][ "key_point_check" ] == { "number": 3, "written_by": None, "result": None, "fault": None, "reason": None, "acceptance": None, "rests_on": None, "accepted": False }
    assert unchecked[ 1 ][ "key_point_check" ] is None
    agy = StandIn( said( json.dumps( rulings( "ok", "ok", "adds", "ok" ) ) ) )
    with pytest.raises( checks.ChecksFailed ):
        checks.check_explainer( site.run / runs.SCENES_NAME, site.repos, site.run, config=site.config, agy_bin=str( site.agy ), runner=agy )
    point = client().get( "/api/explainers/preview", params={ "id": RUN_ID } ).json()[ "scenes" ][ 0 ][ "key_point_check" ]
    assert ( point[ "number" ], point[ "result" ], point[ "fault" ], len( point[ "rests_on" ] ) ) == ( 3, "refused", "adds", 64 )
