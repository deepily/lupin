"""
The approved-job door's timed start pass, `run_start_pass`, and the query that feeds it.

The pass is the door's second trigger. It starts a card whose default of yes fell due. It also starts a
login yes that landed just before a bounce. These tests reuse the world in `test_approved_job_start.py`.
That world has a fake notification table and the real spent-card repository on a SQLite file. It runs the
real file check on a scratch scope and records each job it queues. The pass gets the world's cards as its
candidates, so the judge decides here as it does on the server. The narrowing SQL is read as rendered
Postgres text below. It is run against a real Postgres in
`src/tests/smoke/test_approved_job_start_pass_query_real_postgres.py`.
"""

from datetime import timedelta

import pytest
from sqlalchemy.dialects import postgresql
from sqlalchemy.orm import Query, Session

from cosa.rest import approved_jobs as aj
from tests.unit.test_approved_job_start import ( EMAIL, MADE_AT, MAX_AGE, NOW, PERSON, RECIPIENT, SERVICE,   # noqa: F401  (world is a fixture)
                                                 _card, _login_yes, _spent, world )

DUE = MADE_AT + timedelta( seconds=61 )


def _pass( world, now=NOW, lookup=lambda user_id: PERSON, start=None ):
    """Run one pass over every card in the world, with the real start function."""
    def real_start( card_id, now, lookup ):
        return aj.start_approved_card( card_id, now=now, lookup=lookup, flow_getter=lambda: world[ "flow" ] )
    return aj.run_start_pass( now=now, lookup=lookup, start=start or real_start,
                              find=lambda session, now, max_age: list( world[ "cards" ].rows.values() ) )


class _Spy:
    """A start that records each card it is handed and answers as a started job."""
    def __init__( self ): self.ids = [ ]
    def __call__( self, card_id, now, lookup ):
        self.ids.append( card_id )
        return { "card_id": str( card_id ), "started": True, "code": None, "job_id": "pg-spy" }


# ---- what the pass starts ----

def test_the_pass_starts_a_card_whose_default_fell_due_as_its_recipient( world ):
    card   = _card( world )
    result = _pass( world, now=DUE )
    assert ( result[ "scanned" ], result[ "ready" ], result[ "started" ] ) == ( 1, 1, 1 )
    [ call ] = world[ "flow" ].calls
    assert call[ "user_id" ] == str( RECIPIENT ) and call[ "user_email" ] == EMAIL
    [ row ] = _spent( world )
    assert row.card_id == card.id and row.started_by == f"timeout:{RECIPIENT}"


def test_the_pass_starts_a_login_yes_that_has_no_spent_row_the_bounce_case( world ):
    card   = _card( world, answer=_login_yes() )
    result = _pass( world )
    assert result[ "started" ] == 1
    [ row ] = _spent( world )
    assert row.card_id == card.id and row.started_by == f"answer:{RECIPIENT}"


# ---- what the pass leaves alone, without calling the start ----

def test_the_pass_hands_the_start_only_the_cards_the_judge_would_start( world ):
    due      = _card( world )
    _card( world, created_at=NOW - timedelta( seconds=10 ) )                                     # still inside its minute
    _card( world, answer=( "no", str( RECIPIENT ), EMAIL, None ) )                               # declined
    _card( world, answer=( "yes", str( RECIPIENT ), EMAIL, "key-123" ) )                          # a key yes stored before the door check
    _card( world, created_at=NOW - timedelta( seconds=MAX_AGE + 61 ) )                           # due, but older than the max age
    spy    = _Spy()
    result = _pass( world, now=DUE, start=spy )
    assert spy.ids == [ due.id ]
    assert ( result[ "scanned" ], result[ "ready" ], result[ "started" ] ) == ( 5, 1, 1 )


def test_the_pass_leaves_a_due_card_to_a_service_account_alone( world ):
    _card( world )
    spy    = _Spy()
    result = _pass( world, now=DUE, lookup=lambda user_id: SERVICE, start=spy )
    assert spy.ids == [ ] and result[ "ready" ] == 0
    assert world[ "flow" ].calls == [ ] and _spent( world ) == [ ]


def test_a_spent_card_starts_no_second_job_on_the_next_pass( world ):
    _card( world )
    assert _pass( world, now=DUE )[ "started" ] == 1
    second = _pass( world, now=DUE + timedelta( seconds=10 ) )
    assert second[ "started" ] == 0 and second[ "outcomes" ][ 0 ][ "code" ] == "spent"
    assert len( world[ "flow" ].calls ) == 1 and len( _spent( world ) ) == 1


def test_a_lookup_that_fails_once_starts_the_card_on_the_next_pass( world ):
    _card( world )
    assert _pass( world, now=DUE, lookup=lambda user_id: None )[ "ready" ] == 0
    assert _spent( world ) == [ ]
    assert _pass( world, now=DUE + timedelta( seconds=10 ) )[ "started" ] == 1


# ---- the order a person really hits it in ----

def test_a_no_that_lands_after_the_timeout_but_before_the_pass_declines( world ):
    card = _card( world )
    card.response_value = { "value": "no", "answered_by": { "user_id": str( RECIPIENT ), "account_email": EMAIL, "method": "jwt" } }
    card.state, card.responded_at = "responded", DUE + timedelta( seconds=4 )
    result = _pass( world, now=DUE + timedelta( seconds=9 ) )
    assert result[ "ready" ] == 0 and world[ "flow" ].calls == [ ] and _spent( world ) == [ ]


def test_a_no_that_lands_after_the_pass_started_the_job_leaves_it_started( world ):
    card = _card( world )
    assert _pass( world, now=DUE )[ "started" ] == 1
    card.response_value = { "value": "no", "answered_by": { "user_id": str( RECIPIENT ), "account_email": EMAIL, "method": "jwt" } }
    card.state, card.responded_at = "responded", DUE + timedelta( seconds=4 )
    assert _pass( world, now=DUE + timedelta( seconds=10 ) )[ "ready" ] == 0
    [ row ] = _spent( world )
    assert aj.approved_card_state( card, DUE + timedelta( seconds=10 ), spent=row, max_age=MAX_AGE ) == ( "started", None )


# ---- failures and defaults ----

def test_a_start_that_raises_is_printed_and_the_pass_goes_on( world, capsys ):
    first, second = _card( world ), _card( world )
    calls = [ ]
    def flaky( card_id, now, lookup ):
        calls.append( card_id )
        if card_id == first.id: raise RuntimeError( "the database blinked" )
        return { "card_id": str( card_id ), "started": True, "code": None, "job_id": "pg-2" }
    result = _pass( world, now=DUE, start=flaky )
    assert calls == [ first.id, second.id ] and result[ "started" ] == 1
    assert result[ "outcomes" ][ 0 ] == { "card_id": str( first.id ), "started": False, "code": "start_raised", "job_id": None }
    lines = [ line for line in capsys.readouterr().out.splitlines() if str( first.id ) in line ]
    assert len( lines ) == 1 and "the database blinked" in lines[ 0 ]


def test_the_defaults_are_the_clock_the_query_and_the_start_function( world, monkeypatch ):
    card, seen = _card( world, created_at=aj.datetime.now( aj.timezone.utc ) - timedelta( seconds=61 ) ), { }
    def find( session, now, max_age ):
        seen[ "now" ], seen[ "max_age" ] = now, max_age
        return [ card ]
    def start( card_id, now, lookup ):
        seen[ "card_id" ] = card_id
        return { "card_id": str( card_id ), "started": True, "code": None, "job_id": "pg-3" }
    monkeypatch.setattr( aj, "startable_cards", find )
    monkeypatch.setattr( aj, "start_approved_card", start )
    before = aj.datetime.now( aj.timezone.utc )
    result = aj.run_start_pass( lookup=lambda user_id: PERSON )
    assert result[ "started" ] == 1 and seen[ "card_id" ] == card.id
    assert seen[ "max_age" ] == MAX_AGE and before <= seen[ "now" ] <= aj.datetime.now( aj.timezone.utc )


# ---- the query ----

class _StatementOnly( Query ):
    """A query whose `all()` hands back its statement, so the SQL can be read without a database."""
    def all( self ): return self.statement


def _sql( limit=None ):
    """The query's Postgres text, on one line, and its bound values."""
    session   = Session( query_cls=_StatementOnly )
    statement = aj.startable_cards( session, NOW, MAX_AGE ) if limit is None else aj.startable_cards( session, NOW, MAX_AGE, limit )
    compiled  = statement.compile( dialect=postgresql.dialect() )
    return " ".join( str( compiled ).split() ), compiled.params


def test_the_query_filters_on_the_indexed_creation_time_and_the_cards_kind():
    sql, params = _sql()
    assert "WHERE notifications.created_at > %(created_at_1)s AND (notifications.payload ->> %(payload_1)s) = %(param_1)s" in sql
    assert params[ "created_at_1" ] == NOW - timedelta( seconds=MAX_AGE )
    assert ( params[ "payload_1" ], params[ "param_1" ] ) == ( "kind", "approved_job" )


def test_the_query_skips_spent_cards_and_service_accounts_through_their_indexes():
    sql, params = _sql()
    assert "FROM notifications JOIN users ON users.id = notifications.recipient_id" in sql
    assert "LEFT OUTER JOIN podcast_proxy_spent_cards ON podcast_proxy_spent_cards.card_id = notifications.id" in sql
    assert "AND podcast_proxy_spent_cards.card_id IS NULL AND (users.roles IS NULL OR NOT ((users.roles @> %(roles_1)s::JSONB)))" in sql
    assert params[ "roles_1" ] == [ "service_account" ]


def test_the_query_reads_only_answered_or_expired_cards_oldest_first_up_to_its_limit():
    sql, params = _sql()
    assert "(notifications.state IN (__[POSTCOMPILE_state_1]) OR notifications.expires_at <= %(expires_at_1)s)" in sql
    assert params[ "state_1" ] == [ "responded", "expired" ] and params[ "expires_at_1" ] == NOW
    assert sql.endswith( "ORDER BY notifications.created_at LIMIT %(param_2)s" ) and params[ "param_2" ] == 100
    assert _sql( limit=7 )[ 1 ][ "param_2" ] == 7
