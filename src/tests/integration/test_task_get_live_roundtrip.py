"""
Integration test — `task_get` MCP verb, live HTTP round-trip (plan 4288dd53 §7).

Drives the REAL `task_get_impl` transport against the live `get_task` REST route
(routers/tasks.py, already deployed) — the manager-sanctioned integration arm for
the uncommitted MCP verb (a :8000 snapshot with reload=False would not carry the
new verb registration; the underlying route is deployed on both servers).

The 200 arm seeds its own queued row in the test database through `seeded_task_rows`, which
removes it afterwards. The 404 and 422 arms write nothing.

Arms (plan §6 acceptance criteria):
    AC1  valid id      -> 200, FULL item incl `body` (not the terse projection)
    AC2  absent UUID   -> error dict carrying "task {id} not found" verbatim,
                          NEVER an empty success / None
    AC3  malformed id  -> the server's 422 surfaced verbatim, no client raise

The server is LUPIN_TASK_GET_BASE_URL, or the integration server the conftest names. It must
be on the test database, or the seeded row is not there to fetch.
"""

import os
import uuid

import pytest

from lupin_mcp.task_store_tools import task_get_impl

from .conftest import BASE_URL as INTEGRATION_BASE_URL


BASE_URL    = os.environ.get( "LUPIN_TASK_GET_BASE_URL", INTEGRATION_BASE_URL )
SEEDED_BODY = "sample body for the task_get round trip"


def _api_key():
    """Load the same outbound X-API-Key the MCP verb uses; skip if unreadable."""
    try:
        import cosa.utils.util as du
        return du.get_api_key( "notification-api-claude-code-dev" )
    except Exception:
        return None


@pytest.fixture( scope="module" )
def api_key():
    key = _api_key()
    if key is None:
        pytest.skip( "outbound notification-api-claude-code-dev key unreadable" )
    return key


@pytest.fixture
def existing_task_id( seeded_task_rows ):
    """Seed one queued row with a body, for the 200 arm."""
    row = seeded_task_rows.create( f"taskget-{uuid.uuid4().hex[ :10 ]}", "task_get round trip subject", created_by="taskget live", body=SEEDED_BODY )
    return row[ "id" ]


def test_valid_id_returns_full_item_with_body( api_key, existing_task_id ):
    """AC1: valid id -> 200, full serialized item including a non-terse `body`."""
    item = task_get_impl( BASE_URL, api_key, existing_task_id )

    assert isinstance( item, dict ),                     f"expected dict, got {type( item )}"
    assert item.get( "status" ) != "error",              f"unexpected error dict: {item!r}"
    assert item.get( "id" ) == existing_task_id,         f"id mismatch: {item.get( 'id' )!r}"
    # FULL shape, not the terse projection, which has no body.
    assert item.get( "body" ) == SEEDED_BODY,            f"full item missing the seeded body: {item!r}"


def test_absent_uuid_returns_404_error_dict( api_key ):
    """AC2: well-formed but absent UUID -> error dict, http 404, 'not found' verbatim."""
    absent = str( uuid.uuid4() )
    result = task_get_impl( BASE_URL, api_key, absent )

    assert isinstance( result, dict ),                   f"expected error dict, got {type( result )}"
    assert result is not None,                           "absent row must NEVER render as None"
    assert result.get( "status" )      == "error",       f"expected error status: {result!r}"
    assert result.get( "http_status" ) == 404,           f"expected 404: {result!r}"
    assert "not found" in str( result.get( "detail", "" ) ).lower(), f"missing verbatim detail: {result!r}"


def test_malformed_id_returns_422_passthrough( api_key ):
    """AC3: malformed id -> server's 422 surfaced verbatim, no client-side raise."""
    result = task_get_impl( BASE_URL, api_key, "not-a-uuid" )

    assert isinstance( result, dict ),                   f"expected error dict, got {type( result )}"
    assert result.get( "status" )      == "error",       f"expected error status: {result!r}"
    assert result.get( "http_status" ) == 422,           f"expected 422: {result!r}"


if __name__ == "__main__":
    raise SystemExit( pytest.main( [ __file__, "-v" ] ) )
