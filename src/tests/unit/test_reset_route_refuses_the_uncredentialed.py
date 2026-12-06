"""
The reset route needs a credentialed POST and keeps the table by default.

The route once answered a bare GET with no credential.
"""
import inspect

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from cosa.rest.routers.system import reset_prediction_engine
from cosa.rest.routers.system import router as system_router


RESET_PATH = "/api/prediction-engine/reset"


def _app( router ):
    """
    Mount `router` on a bare app and return a client with no credential.

    Requires:
        - router is a FastAPI APIRouter

    Ensures:
        - the real credential dependency stays in place, so a refusal is the route's own
    """
    app = FastAPI()
    app.include_router( router )
    return TestClient( app, raise_server_exceptions=False )


def test_reset_no_longer_answers_a_bare_get():
    """
    Ensures: the destructive verb is not reachable by a URL.

    A link or a prefetch can fire a GET without the caller intending it.
    """
    assert _app( system_router ).get( RESET_PATH ).status_code == 405


def test_reset_refuses_a_post_without_a_credential():
    """Ensures: a POST with no credential answers 401."""
    assert _app( system_router ).post( RESET_PATH ).status_code == 401


def test_reset_does_not_drop_the_table_by_default():
    """Ensures: the parameter that drops the table defaults to off."""
    assert inspect.signature( reset_prediction_engine ).parameters[ "drop_table" ].default is False


@pytest.mark.parametrize( "code", [ "401" ] )
def test_the_schema_declares_the_refusal( code ):
    """
    Ensures: the generated API schema lists the refusal this route can return.

    The credential dependency adds no security scheme, so the route declares the code itself.
    """
    app = FastAPI()
    app.include_router( system_router )
    assert code in app.openapi()[ "paths" ][ RESET_PATH ][ "post" ][ "responses" ]
