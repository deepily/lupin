"""
Start a test from an empty sender set for the E2E test user.

A page draws a card for every sender of a notification addressed to the user. It also draws one for every
session the user has sent to, named `<receiving account>#<job id>`. The per-test database clean removes only
unprotected users and their rows. So a message stored by an earlier step between protected accounts survives
into later tests as a card. Six stored fleet-map sends broke 18 strip and screenshot tests that way.

Venue: the scheduled :8000 E2E UI suite.
"""

import pytest
from sqlalchemy import text

# The user the logged-in page signs in as; see test_user_credentials in conftest.py.
TEST_USER_EMAIL = "e2e_test@example.com"


def clear_sender_set( email=TEST_USER_EMAIL ):
    """
    Remove the stored notifications that give a user's page any sender card.

    Requires:
        - the test process engine points at lupin_db_test

    Ensures:
        - no notification addressed to the user, or sent by the user, is left
        - returns the number of rows removed
        - touches no other user's rows and no other table

    Raises:
        - AssertionError, before any write, when the engine names any other database
    """
    from cosa.rest.db import database as db_module

    assert "lupin_db_test" in str( db_module.engine.url ), f"SAFETY: not the test database: {db_module.engine.url}"
    with db_module.engine.begin() as conn:
        gone = conn.execute(
            text( "DELETE FROM notifications WHERE sender_id = :email "
                  "OR recipient_id = ( SELECT id FROM users WHERE email = :email )" ),
            { "email": email },
        )
    return gone.rowcount


@pytest.fixture( autouse=True )
def clean_sender_set():
    """
    Empty the test user's sender set before a test, whatever an earlier step left.

    A module turns it on by importing it; autouse fixtures run before the page fixtures a test names.
    """
    clear_sender_set()
    yield
