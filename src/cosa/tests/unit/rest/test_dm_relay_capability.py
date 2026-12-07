"""
`GET /api/dm/relay-capability` tells the relay which host and rule it reached.

The route is driven through a FastAPI app holding the real DM router.
"""

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from cosa.rest import dm_address
from cosa.rest.middleware.api_key_auth import require_api_key_or_jwt
from cosa.rest.routers import dm


def _client( authenticated ):
    """
    A test client over the DM router.

    Ensures:
        - authentication is bypassed only when authenticated is True
    """
    app = FastAPI()
    app.include_router( dm.router )
    if authenticated: app.dependency_overrides[ require_api_key_or_jwt ] = lambda: "user-1"
    return TestClient( app )


@pytest.mark.parametrize( "label", [ "dev", "test-vm", "" ] )
def test_it_reports_this_servers_label_and_the_rule_version( monkeypatch, label ):
    monkeypatch.setattr( dm_address, "read_relay_settings",
                         lambda: { "own_label": label, "remote_labels": set(), "relay_tag": "dmrelay0" } )
    answer = _client( True ).get( "/api/dm/relay-capability" )
    assert answer.status_code == 200
    assert answer.json() == { "host_label": label, "rule_version": 1 }


def test_it_needs_the_same_credentials_as_the_other_dm_reads():
    assert _client( False ).get( "/api/dm/relay-capability" ).status_code == 401
