"""
The old podcast doors are gone from the assembled app; the viewer's two doors stay.

A seat now asks for a job through the approved-job door. The old ask, start and card URLs answer 404 or 405.
The viewer's check and start keep their URLs, because the doc viewer and the phone app call them.

Venue: :7999-eligible. TestClient on the assembled app, no server, no database: an unmatched URL is refused
by routing before any handler or dependency runs.
"""
import pytest
from fastapi.testclient import TestClient

OLD_DOORS    = [ ( "POST", "/api/podcast-proxy/ask" ), ( "POST", "/api/podcast-proxy/start" ),
                 ( "GET", "/api/podcast-proxy/card/4288dd53-6779-460a-88bd-a7365fb734b2" ) ]
VIEWER_DOORS = { ( "GET", "/api/podcast-proxy/from-viewer/check" ), ( "POST", "/api/podcast-proxy/from-viewer" ) }


@pytest.fixture( scope="module" )
def app():
    from lupin_app.main import app
    return app


def _podcast_routes( app ):
    """Every ( method, path ) the app serves under /api/podcast-proxy/."""
    found = set()
    for route in app.routes:
        path = getattr( route, "path", "" )
        if path.startswith( "/api/podcast-proxy/" ):
            found |= { ( method, path ) for method in route.methods - { "HEAD", "OPTIONS" } }
    return found


def test_the_app_serves_only_the_viewers_two_podcast_proxy_doors( app ):
    assert _podcast_routes( app ) == VIEWER_DOORS


@pytest.mark.parametrize( "method, url", OLD_DOORS )
def test_each_old_podcast_door_answers_404_or_405( app, method, url ):
    answer = TestClient( app ).request( method, url, json={ } )
    assert answer.status_code in ( 404, 405 ), ( answer.status_code, answer.text[ :200 ] )


def test_a_viewer_door_is_still_routed_so_the_404s_are_not_a_dead_prefix( app ):
    answer = TestClient( app ).get( "/api/podcast-proxy/from-viewer/check", params={ "path": "lupin/README.md" } )
    assert answer.status_code not in ( 404, 405 ), answer.status_code
