"""
The timed start pass asks Postgres for the cards it should judge, and no others.

`startable_cards` narrows before the judge decides. It keeps an approved-job card created inside the max
age, with no spent row and no service-account recipient, that is answered or past its expiry. The unit
tier reads the rendered SQL. Only a real Postgres can say the operators, the outer join and the time
filters select the rows they claim to. So this file plants one row for each reason a card is left out.
It adds the cards that must come back, and asks the real query.

It also plants a person whose `users.roles` is NULL. The column is nullable, and `user_service` reads
NULL as ["user"], so the judge would start that card. `NOT (roles @> ...)` alone is NULL for that row, and
the first draft of the query silently skipped it; this file caught that.

Venue: `:7999`. It creates and drops its own throwaway database, and writes nothing that outlives it.
It needs no monopoly, runs in seconds, and skips when Postgres is unreachable.
"""

import os
import uuid
from datetime import datetime, timedelta, timezone

import pytest
from alembic import command
from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import sessionmaker

import tests.helpers.template_database as td
from cosa.rest import approved_jobs as aj
from cosa.rest.db.auto_migrate import build_alembic_config
from cosa.rest.postgres_models import Notification, PodcastProxySpentCard, User

_THROWAWAY_DB = f"approved_job_start_pass_{os.getpid()}"
NOW           = datetime.now( timezone.utc ).replace( microsecond=0 )
MAX_AGE       = 900


@pytest.fixture( scope="module" )
def sessions():
    """
    A throwaway database at alembic head; yields a sessionmaker, then drops the database.

    Ensures:
        - skips the module when Postgres is unreachable
    """
    server_url = make_url( td.clone_server_url() )
    server     = server_url.render_as_string( hide_password=False )
    try:
        td.drop_database( server, _THROWAWAY_DB )
        td.create_from_template( server, _THROWAWAY_DB )
    except OperationalError as error:
        pytest.skip( f"Postgres unreachable, skipping the start pass query check: {error}" )
    url = server_url.set( database=_THROWAWAY_DB ).render_as_string( hide_password=False )
    try:
        command.upgrade( build_alembic_config( database_url=url ), "head" )
    except BaseException:
        td.drop_database( server, _THROWAWAY_DB )
        raise
    engine = create_engine( url )
    try:
        yield sessionmaker( bind=engine )
    finally:
        engine.dispose()
        maintenance = create_engine( server_url, isolation_level="AUTOCOMMIT" )
        with maintenance.connect() as connection:
            connection.execute( text( td.terminate_sessions_sql( td.uses_template() ) ), { "n": _THROWAWAY_DB } )
            connection.execute( text( f'DROP DATABASE IF EXISTS "{_THROWAWAY_DB}"' ) )
        maintenance.dispose()


def _user( session, roles ):
    user = User( id=uuid.uuid4(), email=f"pass-{uuid.uuid4().hex[ :8 ]}@example.com", password_hash="x", email_verified=True,
                 is_active=True, is_protected=False, roles=roles, created_at=NOW )
    session.add( user )
    return user.id


def _card( session, recipient, label, created_ago=120, expires_in=-60, state="delivered", kind=aj.APPROVED_CARD_KIND ):
    card = Notification( id=uuid.uuid4(), sender_id="claude.code@lupin.deepily.ai#pass0000", recipient_id=recipient, message=label,
                         type="custom", priority="high", response_requested=True, response_default="yes", state=state,
                         created_at=NOW - timedelta( seconds=created_ago ), expires_at=NOW + timedelta( seconds=expires_in ),
                         payload={ "kind": kind, "job_kind": "podcast" } )
    session.add( card )
    return card.id


@pytest.fixture( scope="module" )
def planted( sessions ):
    """One card for each reason the query must leave a card out, and two it must return."""
    with sessions() as session:
        person  = _user( session, [ "user" ] )
        service = _user( session, [ "service_account" ] )
        no_role = _user( session, None )
        session.flush()
        session.execute( text( "UPDATE users SET roles = NULL WHERE id = :id" ), { "id": no_role } )
        cards = {
            "due"           : _card( session, person, "due", created_ago=120, expires_in=-60 ),
            "no_role"       : _card( session, no_role, "no_role", created_ago=90, expires_in=-30 ),
            "answered"      : _card( session, person, "answered", created_ago=30, expires_in=30, state="responded" ),
            "open"          : _card( session, person, "open", created_ago=30, expires_in=30 ),
            "too_old"       : _card( session, person, "too_old", created_ago=MAX_AGE + 5, expires_in=-( MAX_AGE - 55 ) ),
            "spent"         : _card( session, person, "spent", created_ago=120, expires_in=-60 ),
            "service"       : _card( session, service, "service", created_ago=120, expires_in=-60 ),
            "other_kind"    : _card( session, person, "other_kind", created_ago=120, expires_in=-60, kind="podcast_proxy_start" ),
        }
        session.flush()
        session.add( PodcastProxySpentCard( card_id=cards[ "spent" ], started_by=f"timeout:{person}", scope_path="demo/x.md", sha256="0" * 64 ) )
        session.commit()
    return cards


def test_the_query_returns_exactly_the_due_the_null_role_and_the_answered_card_oldest_first( sessions, planted ):
    with sessions() as session:
        found = [ card.id for card in aj.startable_cards( session, NOW, MAX_AGE ) ]
    assert found == [ planted[ "due" ], planted[ "no_role" ], planted[ "answered" ] ]


def test_the_limit_caps_the_rows_and_keeps_the_oldest( sessions, planted ):
    with sessions() as session:
        assert [ card.id for card in aj.startable_cards( session, NOW, MAX_AGE, limit=1 ) ] == [ planted[ "due" ] ]



def test_the_null_role_row_really_holds_sql_null( sessions, planted ):
    with sessions() as session:
        roles = session.execute( text( "SELECT roles IS NULL FROM users u JOIN notifications n ON n.recipient_id = u.id WHERE n.id = :id" ), { "id": planted[ "no_role" ] } ).scalar_one()
    assert roles is True
