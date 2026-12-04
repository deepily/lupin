"""
The seat tools `request_job` and `job_request_status` against the real approved-job doors.

The doors are the real handlers in the assembled app, from `test_approved_jobs_doors.py`'s world. The tools
use their real transport, `task_store_request`, with only its HTTP call routed into that app. The file is
a real git checkout registered as a scope, so the real path translation runs too. Each state word and
each refusal code is produced from stored rows and read back through the tool.
"""
import subprocess
import uuid
from datetime import timedelta
from types import SimpleNamespace

import pytest

from cosa.rest import podcast_proxy as pp
from cosa.rest import user_service
from cosa.rest.routers import docs_files
from cosa.rest.routers._scope_registry import ScopeConfig
from lupin_mcp import approved_job_tools as ajt
from lupin_mcp import task_store_tools as tst
from tests.unit.test_approved_jobs_doors import ( ACTOR, NOW, PERSON, RECIPIENT, Spent, _answer,   # noqa: F401  (world is a fixture)
                                                  _status, world )

MAX_AGE = pp.max_age_seconds()
OTHER   = uuid.UUID( "dddddddd-dddd-4ddd-8ddd-dddddddddddd" )


@pytest.fixture
def seat( world, monkeypatch ):
    """The world's scope as a git checkout, with the tools' transport routed into the app."""
    subprocess.run( [ "git", "-C", str( world.root ), "init", "-q" ], check=True )
    scope = ScopeConfig( name=world.root.name, root=str( world.root ), allowed_prefixes=( "io/", ) )
    monkeypatch.setattr( docs_files, "_get_scope_registry", lambda: { world.root.name: scope } )
    monkeypatch.setattr( tst.requests, "request", lambda method, url, headers=None, json=None, params=None, timeout=None:
                         world.client.request( method, url.replace( "http://s", "" ), json=json ) )
    people = { str( RECIPIENT ): dict( PERSON ) }
    monkeypatch.setattr( user_service, "get_user_by_id", lambda user_id: people.get( user_id ) )
    world.people = people
    return world


def _request( world, **override ):
    """Ask through the tool, as a seat on this machine would."""
    args = { "kind": "podcast", "host_path": str( world.root / "io" / "tmp" / "summary.md" ), "recipient_fn": lambda: "person@example.com" }
    args.update( override )
    return ajt.request_job_impl( "http://s", "key", ACTOR, **args )


def _read( card_id ): return ajt.job_request_status_impl( "http://s", "key", card_id )


def _card( world, card_id ): return world.cards.rows[ uuid.UUID( card_id ) ]


def _due( world, card_id, age=120 ):
    """Make the card's 60-second default of yes fall due, the card being `age` seconds old."""
    card = _card( world, card_id )
    card.created_at, card.expires_at = NOW - timedelta( seconds=age ), NOW - timedelta( seconds=age - 60 )


# ---- request_job through the real ask door (AC 3-1) ----

def test_the_tool_asks_once_and_the_door_stores_a_card_for_the_recipient( seat ):
    asked = _request( seat )
    assert asked[ "status" ] == "asked" and set( asked ) == { "status", "card_id", "expires_at" }
    card = _card( seat, asked[ "card_id" ] )
    assert str( card.recipient_id ) == str( RECIPIENT ) and card.payload[ "scope_path" ] == f"{seat.root.name}/io/tmp/summary.md"
    assert seat.lookups == [ "person@example.com" ] and len( seat.queue.pushed ) == 1


def test_options_reach_the_card_and_a_bad_option_is_the_doors_code( seat ):
    asked = _request( seat, options={ "script_type": "status_report" } )
    assert _card( seat, asked[ "card_id" ] ).payload[ "script_type" ] == "status_report"
    refused = _request( seat, options={ "colour": "blue" }, kind="podcast" )
    assert ( refused[ "reason" ], refused[ "stage" ] ) == ( "unknown_option", "ask" )


def test_an_unknown_recipient_is_the_doors_no_recipient_and_no_card( seat ):
    refused = _request( seat, recipient_fn=lambda: "nobody@example.com" )
    assert ( refused[ "http_status" ], refused[ "reason" ] ) == ( 404, "no_recipient" ) and seat.cards.rows == { }


def test_a_second_ask_names_the_waiting_card( seat ):
    first  = _request( seat )[ "card_id" ]
    second = _request( seat )
    assert ( second[ "reason" ], second[ "card_id" ] ) == ( "waiting_card", first )


# ---- job_request_status: every word and code, from stored rows (AC 3-2) ----

def test_the_tool_returns_the_card_doors_body_unchanged( seat ):
    card_id = _request( seat )[ "card_id" ]
    assert _read( card_id ) == _status( seat, card_id ).json()


def test_an_open_card_reads_waiting( seat ):
    body = _read( _request( seat )[ "card_id" ] )
    assert ( body[ "state" ], body[ "code" ], body[ "spent" ] ) == ( "waiting", None, False )


def test_a_recorded_job_reads_started_with_its_id( seat ):
    card_id = _request( seat )[ "card_id" ]
    Spent.rows[ uuid.UUID( card_id ) ] = SimpleNamespace( job_id="pg-12345678", spent_at=NOW )
    body = _read( card_id )
    assert ( body[ "state" ], body[ "job_id" ], body[ "spent" ] ) == ( "started", "pg-12345678", True )


@pytest.mark.parametrize( "word", [ "no", "neither" ] )
def test_a_no_or_a_neither_reads_declined( seat, word ):
    card_id = _request( seat )[ "card_id" ]
    _answer( seat, card_id, word )
    assert _read( card_id )[ "state" ] == "declined"


def test_an_unanswered_card_past_its_expiry_with_no_yes_default_reads_expired( seat ):
    card_id = _request( seat )[ "card_id" ]
    card    = _card( seat, card_id )
    card.response_default, card.expires_at = None, NOW - timedelta( seconds=1 )
    assert _read( card_id )[ "state" ] == "expired"


@pytest.mark.parametrize( "code, setup", [
    ( "api_key_yes",          lambda w, c: _answer( w, c, "yes", method="api_key" ) ),
    ( "not_recipient",        lambda w, c: _answer( w, c, "yes", user_id=OTHER ) ),
    ( "timeout_needs_person", lambda w, c: ( _due( w, c ), w.people[ str( RECIPIENT ) ].update( roles=[ "service_account" ] ) ) ),
    ( "recipient_inactive",   lambda w, c: ( _due( w, c ), w.people[ str( RECIPIENT ) ].update( is_active=False ) ) ),
    ( "no_recipient",         lambda w, c: ( _due( w, c, age=MAX_AGE + 61 ), w.people.clear() ) ),
    ( "too_old",              lambda w, c: ( _answer( w, c, "yes" ), setattr( _card( w, c ), "created_at", NOW - timedelta( seconds=MAX_AGE + 1 ) ) ) ),
    ( "start_lost",           lambda w, c: Spent.rows.__setitem__( uuid.UUID( c ), SimpleNamespace( job_id=None, spent_at=NOW - timedelta( seconds=MAX_AGE + 1 ) ) ) ),
] )
def test_each_judged_refusal_reads_refused_with_its_code( seat, code, setup ):
    card_id = _request( seat )[ "card_id" ]
    setup( seat, card_id )
    body = _read( card_id )
    assert ( body[ "state" ], body[ "code" ] ) == ( "refused", code )


@pytest.mark.parametrize( "code", [ "hash_mismatch", "not_found", "unreadable", "wrong_kind", "credential", "bad_path", "queue_failed" ] )
def test_each_recorded_start_refusal_reads_refused_with_its_code( seat, code ):
    card_id = _request( seat )[ "card_id" ]
    Spent.rows[ uuid.UUID( card_id ) ] = SimpleNamespace( job_id=f"refused:{code}", spent_at=NOW )
    body = _read( card_id )
    assert ( body[ "state" ], body[ "code" ], body[ "job_id" ] ) == ( "refused", code, f"refused:{code}" )


def test_the_control_a_due_default_to_an_active_person_reads_waiting( seat ):
    card_id = _request( seat )[ "card_id" ]
    _due( seat, card_id )
    assert ( _read( card_id )[ "state" ], _read( card_id )[ "code" ] ) == ( "waiting", None )


def test_an_unknown_card_is_the_doors_404_no_card( seat ):
    body = _read( str( uuid.uuid4() ) )
    assert ( body[ "status" ], body[ "http_status" ], body[ "detail" ][ "code" ] ) == ( "error", 404, "no_card" )
