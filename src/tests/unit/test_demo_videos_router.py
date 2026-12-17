"""Unit tests for the demo video doors, the builder's admin check and the Narrate page."""

from pathlib import Path

import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient

from cosa.agents.demo_narration import video_folder as folders
from cosa.rest import agentic_job_factory as factory
from cosa.rest import user_service
from cosa.rest.auth_middleware import require_admin
from cosa.rest.middleware.api_key_auth import require_api_key_or_jwt
from cosa.rest.routers import demo_videos, pages
from cosa.rest.routers.v2_ask import get_ask_flow

ROW     = "9cb4f3d7-b075-4cf5-a9c5-5cc2dd657fd6"
COMMAND = "agent router go to demo narration"
ADMIN   = { "uid": "u1", "email": "rick@example.com", "roles": [ "admin" ] }


class _Flow:
    def __init__( self, result=None ):
        self.result = result or { "status": "waiting", "job_id": "dn-1", "queue_position": 1 }
        self.calls  = [ ]

    def submit( self, **kwargs ):
        self.calls.append( kwargs )
        return self.result


def _client( flow, admin=True ):
    app = FastAPI()
    app.include_router( demo_videos.router )
    app.dependency_overrides[ require_api_key_or_jwt ] = lambda: "u1"
    app.dependency_overrides[ get_ask_flow ]           = lambda: flow
    def person():
        if not admin: raise HTTPException( status_code=403, detail="Insufficient permissions" )
        return ADMIN
    app.dependency_overrides[ require_admin ] = person
    return TestClient( app )


@pytest.fixture
def folder( tmp_path, monkeypatch ):
    root = ( tmp_path / "io/demo-videos" ).resolve()
    monkeypatch.setattr( folders, "demo_root", lambda project_root=None: root )
    directory = tmp_path / "io/demo-videos/v1/9cb4f3d7"
    directory.mkdir( parents=True )
    ( directory / "video.webm" ).write_text( "x" )
    ( directory / "narration.txt" ).write_text( "Hello." )
    return directory


def test_status_describes_the_row( folder ):
    body = _client( _Flow() ).get( f"/api/demo-videos/{ROW}" ).json()
    assert body[ "found" ] is True and body[ "folder" ] == "v1/9cb4f3d7"


def test_status_refuses_an_id_that_is_not_a_row_id( folder ):
    assert _client( _Flow() ).get( "/api/demo-videos/abc" ).status_code == 422


def test_an_admins_click_queues_the_job( folder ):
    flow = _Flow()
    resp = _client( flow ).post( f"/api/demo-videos/{ROW}/narrate" )
    assert resp.json() == { "job_id": "dn-1", "status": "waiting", "queue_position": 1 }
    assert flow.calls == [ { "command": COMMAND, "args": { "folder": "v1/9cb4f3d7", "row_id": ROW }, "user_id": "u1",
                             "user_email": "rick@example.com", "session_id": "demo-narration-9cb4f3d7",
                             "websocket_id": "demo-narration-9cb4f3d7", "speak": False, "parent_id_hash": None } ]


def test_a_click_from_anyone_but_an_admin_queues_nothing( folder ):
    flow = _Flow()
    assert _client( flow, admin=False ).post( f"/api/demo-videos/{ROW}/narrate" ).status_code == 403
    assert flow.calls == [ ]


@pytest.mark.parametrize( "setup, status, code", [
    ( lambda d: ( d / "video.webm" ).unlink(),                 404, "no_video" ),
    ( lambda d: ( d / "narration.txt" ).unlink(),              409, "no_narration" ),
    ( lambda d: ( d / "narrated.mp4" ).write_text( "x" ),      409, "already_narrated" ),
    ( lambda d: folders.claim_narration( d, "dn-0" ),          409, "narrating" ),
] )
def test_a_click_with_nothing_to_buy_is_refused( folder, setup, status, code ):
    setup( folder )
    flow = _Flow()
    resp = _client( flow ).post( f"/api/demo-videos/{ROW}/narrate" )
    assert ( resp.status_code, resp.json()[ "detail" ][ "code" ] ) == ( status, code )
    assert flow.calls == [ ]


@pytest.mark.parametrize( "result", [ { "status": "failed", "error": "no" }, { "status": "waiting" } ] )
def test_a_queue_that_refuses_answers_502( folder, result ):
    resp = _client( _Flow( result ) ).post( f"/api/demo-videos/{ROW}/narrate" )
    assert ( resp.status_code, resp.json()[ "detail" ][ "code" ] ) == ( 502, "queue_failed" )


def _build( args ):
    return factory.create_agentic_job( COMMAND, args, "u1", "rick@example.com", "s1" )


def test_the_factory_builds_the_job_for_an_admin( folder, monkeypatch ):
    monkeypatch.setattr( user_service, "get_user_by_email", lambda email: ADMIN )
    job = _build( { "folder": "v1/9cb4f3d7", "row_id": ROW } )
    assert ( job.folder, job.row_id, job.routing_command ) == ( "v1/9cb4f3d7", ROW, COMMAND )
    assert _build( { "folder": "v1/9cb4f3d7" } ).row_id is None


@pytest.mark.parametrize( "user", [ None, { "roles": None }, { "roles": [ "user" ] }, { "roles": [ "admin", "service_account" ] } ] )
def test_the_factory_refuses_everyone_else( folder, monkeypatch, user ):
    monkeypatch.setattr( user_service, "get_user_by_email", lambda email: user )
    with pytest.raises( factory.SubmitRefused, match="signed-in admin" ):
        _build( { "folder": "v1/9cb4f3d7" } )


def test_the_factory_refuses_a_folder_outside_the_demo_videos( folder, monkeypatch ):
    monkeypatch.setattr( user_service, "get_user_by_email", lambda email: ADMIN )
    with pytest.raises( factory.SubmitRefused, match="must be under" ):
        _build( { "folder": "../.." } )


def test_the_narrate_page_is_served_and_buys_nothing_on_load():
    app = FastAPI()
    app.include_router( pages.router )
    pages_dir = Path( __file__ ).resolve().parents[ 2 ] / "lupin_app/static"
    resp = TestClient( app ).get( "/app/tasks/narrate" )
    assert resp.status_code == 200 and resp.headers[ "cache-control" ] == "no-cache"
    html = ( pages_dir / "html/task-narrate.html" ).read_text()
    assert html.count( '"POST" )' ) == 1 and 'button.addEventListener( "click"' in html


@pytest.mark.parametrize( "row", [ "11111111-b075-4cf5-a9c5-5cc2dd657fd6", "9cb4f3d7", "9cb4f3d7-not-a-row" ] )
def test_the_factory_refuses_a_row_id_that_is_not_the_folders( folder, monkeypatch, row ):
    monkeypatch.setattr( user_service, "get_user_by_email", lambda email: { "roles": [ "admin" ] } )
    with pytest.raises( factory.SubmitRefused, match="does not belong" ):
        _build( { "folder": "v1/9cb4f3d7", "row_id": row } )


@pytest.mark.parametrize( "body,parent", [ ( None, None ), ( { }, None ), ( { "parent_id_hash": "ts-1" }, "ts-1" ) ] )
def test_narrate_passes_a_suite_lineage_to_the_job( folder, body, parent ):
    flow     = _Flow()
    response = _client( flow ).post( f"/api/demo-videos/{ROW}/narrate", **( { } if body is None else { "json": body } ) )
    assert response.status_code == 200, response.text
    assert flow.calls[ 0 ][ "parent_id_hash" ] == parent


DEMO = "demo-20261217T170000Z-a1b2"


def test_a_feature_demo_is_described_and_narrated_by_its_own_id( folder ):
    folder.rename( folder.parent / DEMO )
    flow   = _Flow()
    client = _client( flow )
    assert client.get( f"/api/demo-videos/{DEMO}" ).json()[ "folder" ] == f"v1/{DEMO}"
    assert client.post( f"/api/demo-videos/{DEMO}/narrate" ).status_code == 200
    ( call, ) = flow.calls
    assert call[ "args" ] == { "folder": f"v1/{DEMO}", "row_id": None } and call[ "session_id" ] == f"demo-narration-{DEMO}"


@pytest.mark.parametrize( "bad", [ "demo-1", DEMO.upper(), DEMO + "x", "x" + DEMO, DEMO + "%0A", "9cb4f3d7", ROW + "0", "x" + ROW ] )
def test_both_doors_refuse_anything_that_is_neither_kind_of_id( folder, bad ):
    flow = _Flow()
    assert _client( flow ).get( f"/api/demo-videos/{bad}" ).status_code == 422
    assert _client( flow ).post( f"/api/demo-videos/{bad}/narrate" ).status_code == 422 and flow.calls == [ ]
