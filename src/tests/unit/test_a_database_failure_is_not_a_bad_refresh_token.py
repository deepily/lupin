"""
A refresh stopped by the database answers 503, and a bad refresh token answers 401.

Every web client clears its tokens and goes to the login page on a 401. With the database down the
refresh route answered 401 as well, so an outage of a few seconds signed people out.

The requests go through the assembled app. The token and user tables are held in memory, behind the
real services, and one database session of the request is made to fail.

Venue: :7999 (in-process TestClient, no server and no database).
"""

import sys
from contextlib import contextmanager
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.exc import OperationalError, TimeoutError as PoolTimeoutError

from cosa.rest import jwt_service, refresh_token_service, user_service
import lupin_app
from lupin_app import main

USER_ID = "6f1c2a52-4c1b-4a3e-9d52-0b6f5a2f7c11"
EMAIL   = "alice@example.com"

# The database sessions of one good refresh, in the order the request opens them.
SESSIONS_OF_A_REFRESH = [ "read the user", "check the token", "read the user again", "store the new token", "revoke the old token" ]


class Tables:
    """
    The token and user tables, and the point at which the database stops answering.

    Ensures:
        - opened counts the sessions asked for
        - session number fails_from and every later one raise error; None means none fail
    """

    def __init__( self ):
        self.tokens     = { }
        self.opened     = 0
        self.fails_from = None
        self.error      = OperationalError( "SELECT 1", { "token_hash": "a-hash-nobody-should-log" }, Exception( "server closed the connection" ) )

    @contextmanager
    def get_db( self ):
        self.opened += 1
        if self.fails_from is not None and self.opened >= self.fails_from: raise self.error
        yield self

    def issue( self ):
        token   = jwt_service.create_refresh_token( USER_ID, EMAIL )
        success = refresh_token_service.store_refresh_token( USER_ID, token, jwt_service.decode_and_validate_token( token, expected_type="refresh" )[ "jti" ] )
        assert success[ 0 ], success
        self.opened = 0
        return token

    def live( self ):
        return [ row.token_hash for row in self.tokens.values() if not row.revoked ]


class TokenRepository:
    """
    The calls the token service makes, over the in-memory table.

    Ensures:
        - a missing token id gives None, as the real repository does
    """

    def __init__( self, tables ): self.tokens = tables.tokens

    def create_token( self, jti, user_id, token_hash, expires_at, user_agent, ip_address ):
        self.tokens[ jti ] = SimpleNamespace( jti=jti, user_id=user_id, token_hash=token_hash, expires_at=expires_at, created_at=None, revoked=False )

    def get_by_jti( self, jti ): return self.tokens.get( jti )

    def update_last_used( self, jti ): pass

    def revoke( self, jti ):
        self.tokens[ jti ].revoked = True
        return self.tokens[ jti ]


class UserRepository:
    """
    The one call the user lookup makes.

    Ensures:
        - every id gives the same active user
    """

    def __init__( self, tables ): pass

    def get_by_id( self, user_id ):
        return SimpleNamespace( id=user_id, email=EMAIL, roles=[ "user" ], email_verified=True, is_active=True, created_at=None, last_login_at=None )


@pytest.fixture
def tables( monkeypatch ):
    """
    Put the in-memory tables behind the real services.

    Ensures:
        - no request of the test reaches a database
    """
    made = Tables()
    # The suite's conftest takes the main module out of reach for each test, and the routes import it by name.
    monkeypatch.setitem( sys.modules, "lupin_app.main", main )
    monkeypatch.setattr( lupin_app, "main", main, raising=False )
    monkeypatch.setattr( refresh_token_service, "get_db", made.get_db )
    monkeypatch.setattr( refresh_token_service, "RefreshTokenRepository", TokenRepository )
    monkeypatch.setattr( user_service, "get_db", made.get_db )
    monkeypatch.setattr( user_service, "UserRepository", UserRepository )
    return made


def refresh( token ):
    return TestClient( main.app ).post( "/auth/refresh", json={ "refresh_token": token } )


def test_a_good_token_is_rotated_in_the_listed_sessions( tables ):
    old      = tables.issue()
    response = refresh( old )

    assert response.status_code == 200
    new = response.json()[ "tokens" ][ "refresh_token" ]
    assert tables.live() == [ refresh_token_service._hash_token( new ) ]
    assert tables.opened == len( SESSIONS_OF_A_REFRESH )


@pytest.mark.parametrize( "fails_from", range( 1, len( SESSIONS_OF_A_REFRESH ) + 1 ), ids=SESSIONS_OF_A_REFRESH )
def test_a_database_failure_answers_503_and_leaves_the_token_usable( tables, capsys, fails_from ):
    token             = tables.issue()
    tables.fails_from = fails_from

    response = refresh( token )

    assert response.status_code == 503, response.text
    assert response.headers[ "retry-after" ] == "5"
    assert "server closed" not in response.text
    log = capsys.readouterr().out
    assert "server closed the connection" in log
    assert "a-hash-nobody-should-log" not in log

    tables.fails_from = None
    assert refresh( token ).status_code == 200, "the token the client still holds works once the database is back"


def test_a_failed_revoke_takes_the_new_token_back_when_the_database_answers_again( tables, monkeypatch ):
    token  = tables.issue()
    revoke = TokenRepository.revoke
    calls  = [ ]

    def fails_once( repository, jti ):
        calls.append( jti )
        if len( calls ) == 1: raise tables.error
        return revoke( repository, jti )

    monkeypatch.setattr( TokenRepository, "revoke", fails_once )

    assert refresh( token ).status_code == 503
    assert tables.live() == [ refresh_token_service._hash_token( token ) ], "the client is left with the old token only"


def test_a_full_connection_pool_is_a_database_failure_too( tables ):
    token             = tables.issue()
    tables.fails_from = 1
    tables.error      = PoolTimeoutError( "QueuePool limit reached" )

    assert refresh( token ).status_code == 503


def test_a_bad_token_still_answers_401( tables ):
    revoked = tables.issue()
    assert refresh( revoked ).status_code == 200
    unknown = jwt_service.create_refresh_token( USER_ID, EMAIL )
    access  = jwt_service.create_access_token( USER_ID, EMAIL, [ "user" ] )

    for token in ( revoked, unknown, access, "not a token" ):
        assert refresh( token ).status_code == 401, token


def test_a_bad_token_answers_401_with_the_database_down( tables ):
    tables.fails_from = 1

    assert refresh( "not a token" ).status_code == 401


@pytest.mark.parametrize( "call, refusal", [
    ( lambda token, jti, **flag: refresh_token_service.validate_refresh_token( token, **flag ),                 ( False, "Validation error: ", None ) ),
    ( lambda token, jti, **flag: refresh_token_service.store_refresh_token( USER_ID, token, jti, **flag ),      ( False, "Database error: " ) ),
    ( lambda token, jti, **flag: refresh_token_service.revoke_refresh_token( jti, **flag ),                     ( False, "Revocation failed: " ) ),
    ( lambda token, jti, **flag: user_service.get_user_by_id( USER_ID, **flag ),                                None ),
], ids=[ "validate", "store", "revoke", "user lookup" ] )
def test_login_and_logout_still_get_an_answer_and_only_the_rotation_asks_for_the_error( tables, call, refusal ):
    token             = tables.issue()
    jti               = jwt_service.decode_and_validate_token( token, expected_type="refresh" )[ "jti" ]
    tables.fails_from = 1

    answer = call( token, jti )
    if refusal is None: assert answer is None
    else:               assert ( answer[ 0 ], answer[ 1 ].startswith( refusal[ 1 ] ), answer[ 2: ] ) == ( False, True, refusal[ 2: ] )

    with pytest.raises( OperationalError ): call( token, jti, raise_on_db_error=True )
