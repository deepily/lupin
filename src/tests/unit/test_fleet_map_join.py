"""
Unit tests for the fleet map join, over a real in-memory database.

Two seats are present in every flag test, so a card cannot pass by borrowing the other seat's
records. The store is read through the real repository.
"""

import os
import uuid
from datetime import datetime, timedelta, timezone
from unittest.mock import patch

import pytest
from sqlalchemy import CheckConstraint, Column, MetaData, Table, Uuid, create_engine
from sqlalchemy.orm import Session

from cosa.research.preference_replay import scratch_db  # noqa: F401  registers the SQLite hooks for JSONB and Vector
from cosa.rest import fleet_map_join as join
from cosa.rest.postgres_models import Notification, TaskEvent, TaskItem

NOW   = datetime( 2026, 11, 29, 23, 0, tzinfo=timezone.utc )
ANN   = "aaaaaaaa-1111-4111-8111-111111111111"
BOB   = "bbbbbbbb-2222-4222-8222-222222222222"
ANN_X = "aaaaaaaa ann actor"


def ago( minutes ):
    return NOW - timedelta( minutes=minutes )


def uid( name ):
    return uuid.uuid5( uuid.NAMESPACE_URL, f"fleet-map-join/{name}" )


@pytest.fixture
def db():
    engine = create_engine( "sqlite://" )
    copies = MetaData()
    Table( "users", copies, Column( "id", Uuid, primary_key=True ) )   # notifications point at it
    for model in ( TaskItem, TaskEvent, Notification ):
        table = model.__table__.to_metadata( copies )
        # The CHECK constraints are Postgres syntax; the join only reads.
        table.constraints = { c for c in table.constraints if not isinstance( c, CheckConstraint ) }
    for table in copies.tables.values(): table.create( engine )
    with Session( engine ) as session:
        yield session
    engine.dispose()


def row( db, name, owner="ann", status="queued", project="lupin", blocked_by=None, gate_class="none" ):
    item = TaskItem( id=uid( name ), item_class="task", title=f"title {name}", project=project, owner_persona=owner,
                     status=status, blocked_by=blocked_by or [], gate_class=gate_class, created_by=f"{owner} x",
                     next_chase_ts=NOW if status == "blocked" else None,
                     park_reason="r" if status == "parked" else None,
                     created_ts=ago( 500 ), updated_ts=ago( 500 ) )
    db.add( item )
    db.commit()
    return str( item.id )


def event( db, row_name, actor, transition, minutes ):
    db.add( TaskEvent( id=db.query( TaskEvent ).count() + 1, item_id=uid( row_name ), actor=actor,
                       transition=transition, authority="standing", ts=ago( minutes ) ) )
    db.commit()


def ask( db, name, session=ANN, state="delivered", expires_in=5, minutes=2, requested=True,
         direction="ai_to_human", task_id=None, sender=None ):
    db.add( Notification( id=uid( name ), recipient_id=uid( "rick" ), sender_id=sender or f"claude.code@lupin.deepily.ai#{session[ :8 ]}",
                          message=f"question {name}", type="custom", priority="high", direction=direction,
                          response_requested=requested, state=state, created_at=ago( minutes ),
                          expires_at=None if expires_in is None else NOW + timedelta( minutes=expires_in ),
                          payload=None if task_id is None else { "task_id": task_id } ) )
    db.commit()


def seat( sid=ANN, persona="Ann", project="lupin", **extra ):
    return { "session_id": sid, "persona": persona, "project": project, "liveness": { "verdict": "LIVE" }, "spawned_at": None, **extra }


def stored( sid=ANN, minutes=22, verified=True, **report ):
    return { "session_id": sid, "stable_session_id": sid, "persona": "ann", "project": "lupin",
             "as_of": ago( minutes ).isoformat(), "identity_verified": verified,
             "report": { "headline": "Writing tests.", "work_state": "working", **report } }


def build( db, seats=None, reports=(), bridges=None ):
    seats   = seats if seats is not None else [ seat(), seat( BOB, "Bob" ) ]
    bridges = bridges or {}
    return join.build_fleet_map( db, seats, list( reports ), NOW, bridge_fn=lambda sid: bridges.get( sid ) )


def cards( db, **kwargs ):
    return { c[ "session_id" ]: c for c in build( db, **kwargs )[ "seats" ] }


def codes( card ):
    return [ f[ "code" ] for f in card[ "flags" ] ]


class TestBlockedOnFinishedWork:

    @pytest.mark.parametrize( "status", [ "done", "dropped", "wont_fix" ] )
    def test_the_report_side_looks_the_status_up_itself( self, db, status ):
        closed = row( db, "x", owner="zed", status=status )
        live   = row( db, "y", owner="zed", status="queued" )
        got    = cards( db, reports=[ stored( blocked_on=[ { "kind": "item", "id": closed } ] ),
                                      stored( BOB, blocked_on=[ { "kind": "item", "id": live } ] ) ] )
        assert got[ ANN ][ "flags" ] == [ { "code": "blocked_on_finished_work", "text": f"says blocked on title x, but it is {status}" } ]
        assert codes( got[ BOB ] ) == []

    def test_the_store_side_flags_a_stranded_row_with_no_report( self, db ):
        closed = row( db, "x", owner="zed", status="wont_fix" )
        live   = row( db, "y", owner="zed" )
        row( db, "mine", status="blocked", blocked_by=[ { "kind": "item", "id": closed } ] )
        row( db, "theirs", owner="bob", status="blocked", blocked_by=[ { "kind": "item", "id": live } ] )
        got = cards( db )
        assert got[ ANN ][ "flags" ] == [ { "code": "blocked_on_finished_work", "text": "is blocked on finished work: title mine" } ]
        assert codes( got[ BOB ] ) == []

    def test_a_persona_blocker_and_an_unknown_item_are_not_flagged( self, db ):
        got = cards( db, reports=[ stored( blocked_on=[ { "kind": "persona", "id": "john" }, { "kind": "item", "id": str( uid( "gone" ) ) } ] ) ] )
        assert codes( got[ ANN ] ) == []


class TestWorkingOnAClosedRow:

    def test_only_the_seat_that_claims_the_closed_row_is_flagged( self, db ):
        closed = row( db, "x", status="done" )
        live   = row( db, "y", owner="bob", status="in_progress" )
        got    = cards( db, reports=[ stored( now={ "summary": "s", "row": closed } ), stored( BOB, now={ "summary": "s", "row": live } ) ] )
        assert codes( got[ ANN ] ) == [ "working_on_closed_row" ]
        assert codes( got[ BOB ] ) == []

    def test_a_row_id_that_is_not_a_uuid_is_ignored( self, db ):
        assert codes( cards( db, reports=[ stored( now={ "summary": "s", "row": "nonsense" } ) ] )[ ANN ] ) == []


class TestWaitingOnYou:

    def test_a_hold_is_an_open_question_and_an_unreporting_seat_is_flagged( self, db ):
        got = cards( db, seats=[ seat( hold_awaiting="user:Rick" ), seat( BOB, "Bob", hold_awaiting="peer:ann" ) ],
                     reports=[ stored(), stored( BOB ) ] )
        assert got[ ANN ][ "waiting_on_user" ] is True
        assert codes( got[ ANN ] ) == [ "waiting_unreported" ]
        assert got[ ANN ][ "questions" ] == [ { "text": "is holding for your answer", "expired": False, "row": None, "approvable": False, "answer_link": None, "source": "hold",
                                                "ask": "Waiting on you: Ann has paused until you answer", "title": None } ]
        assert got[ BOB ][ "waiting_on_user" ] is False and codes( got[ BOB ] ) == []

    @pytest.mark.parametrize( "report", [ { "work_state": "waiting_on_user" }, { "blocked_on": [ { "kind": "user", "id": "rick" } ] } ] )
    def test_a_claim_with_no_record_is_unrecorded( self, db, report ):
        got = cards( db, reports=[ stored( **report ), stored( BOB ) ] )
        assert codes( got[ ANN ] ) == [ "waiting_unrecorded" ]
        assert got[ ANN ][ "waiting_on_user" ] is False
        assert codes( got[ BOB ] ) == []

    def test_a_claim_that_matches_the_record_has_no_flag( self, db ):
        got = cards( db, seats=[ seat( hold_awaiting="user:rick" ) ], reports=[ stored( work_state="waiting_on_user" ) ] )
        assert codes( got[ ANN ] ) == []

    @pytest.mark.parametrize( "kwargs, counts", [
        ( { "status": "blocked", "blocked_by": [ { "kind": "user", "id": "rick" } ] }, True ),
        ( { "status": "blocked", "blocked_by": [ { "kind": "persona", "id": "x" } ], "gate_class": "operator" }, True ),
        ( { "status": "blocked", "blocked_by": [ { "kind": "persona", "id": "x" } ] }, False ),
        ( { "status": "parked", "gate_class": "operator" }, False ),
        ( { "status": "blocked", "blocked_by": [ { "kind": "user", "id": "rick" } ], "project": "other" }, True ),
    ] )
    def test_which_rows_count_for_a_seat_by_persona_alone( self, db, kwargs, counts ):
        row( db, "x", **kwargs )
        got = cards( db )
        assert got[ ANN ][ "waiting_on_user" ] is counts
        assert [ q[ "answer_link" ] for q in got[ ANN ][ "questions" ] ] == ( [ None ] if counts else [] )
        assert [ q[ "source" ] for q in got[ ANN ][ "questions" ] ] == ( [ "operator_block" ] if counts else [] )
        assert got[ BOB ][ "waiting_on_user" ] is False

    def test_a_persona_held_by_one_seat_is_never_marked_shared( self, db ):
        row( db, "x", status="blocked", project="other", blocked_by=[ { "kind": "user", "id": "rick" } ] )
        assert [ q[ "text" ] for q in cards( db )[ ANN ][ "questions" ] ] == [ "title x" ]

    def test_two_seats_sharing_a_persona_split_rows_by_project_and_both_show_strays( self, db ):
        closed = row( db, "x", owner="zed", status="done" )
        for name, project in ( ( "mine", "lupin" ), ( "theirs", "plan" ), ( "stray", "other" ) ):
            row( db, name, status="blocked", project=project,
                 blocked_by=[ { "kind": "user", "id": "rick" }, { "kind": "item", "id": closed } ] )
            event( db, name, f"{name}-actor 1a2b3c4d", "amended", 5 )
        got = cards( db, seats=[ seat(), seat( BOB, "Ann", "plan" ) ], reports=[ stored( minutes=22 ), stored( BOB, minutes=22 ) ] )
        for sid, own in ( ( ANN, "mine" ), ( BOB, "theirs" ) ):
            want = { f"title {own}", "title stray (shared persona)" }
            assert { q[ "text" ] for q in got[ sid ][ "questions" ] } == want
            assert { f[ "text" ] for f in got[ sid ][ "flags" ] if f[ "code" ] == "blocked_on_finished_work" } == {
                f"is blocked on finished work: {t}" for t in want }
            assert set( got[ sid ][ "changes_since_report" ] ) == {
                f"changed by {own}-actor since this report", "changed by stray-actor since this report (shared persona)" }

    def test_an_expired_ask_for_a_held_row_is_not_approvable( self, db ):
        held = row( db, "held", owner="zed", status="not_approved" )
        ask( db, "old", state="expired", task_id=held )
        assert cards( db )[ ANN ][ "questions" ] == [ { "text": "question old", "expired": True, "row": held, "approvable": False, "answer_link": None, "source": "notification",
                                                        "ask": None, "title": "title held" } ]

    def test_a_live_ask_is_open_and_goes_to_the_sender_only( self, db ):
        held = row( db, "held", owner="zed", status="not_approved" )
        ask( db, "live", task_id=held )
        got = cards( db )
        assert got[ ANN ][ "questions" ] == [ { "text": "question live", "expired": False, "row": held, "approvable": True,
                                          "answer_link": f"/app/tasks/approve?row={held}", "source": "notification",
                                          "ask": "Waiting on you: approve “title held”", "title": "title held" } ]
        assert got[ ANN ][ "waiting_on_user" ] is True
        assert got[ BOB ][ "questions" ] == []

    def test_an_ask_about_an_admitted_row_is_not_approvable( self, db ):
        held = row( db, "held", owner="zed", status="queued" )
        ask( db, "live", task_id=held )
        question = cards( db )[ ANN ][ "questions" ][ 0 ]
        assert question[ "approvable" ] is False and question[ "answer_link" ] is None

    @pytest.mark.parametrize( "kwargs", [
        { "state": "expired", "expires_in": 5 },
        { "state": "delivered", "expires_in": -1 },
        { "state": "created", "expires_in": -1 },
    ] )
    def test_an_expired_question_is_listed_but_is_not_waiting( self, db, kwargs ):
        ask( db, "old", **kwargs )
        got = cards( db, reports=[ stored(), stored( BOB ) ] )
        assert got[ ANN ][ "questions" ] == [ { "text": "question old", "expired": True, "row": None, "approvable": False, "answer_link": None, "source": "notification",
                                                "ask": None, "title": None } ]
        assert got[ ANN ][ "waiting_on_user" ] is False and codes( got[ ANN ] ) == []
        assert got[ BOB ][ "questions" ] == []

    @pytest.mark.parametrize( "kwargs", [
        { "state": "responded" },
        { "requested": False },
        { "direction": "ai_to_ai" },
        { "minutes": 60 * 30 },
        { "state": "delivered", "expires_in": None },
        { "sender": "claude.code@lupin.deepily.ai#aaaaaaaa-other" },
        { "sender": "claude.code@lupin.deepily.ai#aaaaaaaa#x" },
    ] )
    def test_what_is_not_a_question( self, db, kwargs ):
        ask( db, "n", **kwargs )
        assert cards( db )[ ANN ][ "questions" ] == []


def asks_of( card ):
    return [ q[ "ask" ] for q in card[ "questions" ] ]


class TestWhatYouAreAsked:

    def test_a_blocked_row_names_its_title_and_a_decision_says_to_rule( self, db ):
        row( db, "x", status="blocked", blocked_by=[ { "kind": "user", "id": "rick" } ] )
        row( db, "y", owner="bob", status="blocked", gate_class="operator" )
        db.get( TaskItem, uid( "y" ) ).item_class = "decision"
        db.commit()
        got = cards( db )
        assert asks_of( got[ ANN ] ) == [ "Waiting on you: act on “title x”, which is blocked until you do" ]
        assert asks_of( got[ BOB ] ) == [ "Waiting on you: rule on the decision “title y”" ]

    def test_an_ask_that_is_not_an_approval_quotes_its_own_words( self, db ):
        admitted = row( db, "x", owner="zed" )
        ask( db, "about", task_id=admitted )
        ask( db, "bare", session=BOB )
        got = cards( db )
        assert asks_of( got[ ANN ] ) == [ "Waiting on you: answer this question about “title x”: question about" ]
        assert asks_of( got[ BOB ] ) == [ "Waiting on you: answer this question: question bare" ]

    def test_a_blocked_row_that_an_ask_also_names_is_listed_once( self, db ):
        both  = row( db, "x", status="blocked", blocked_by=[ { "kind": "user", "id": "rick" } ] )
        other = row( db, "y", status="blocked", blocked_by=[ { "kind": "user", "id": "rick" } ] )
        ask( db, "n", task_id=both )
        got = cards( db )[ ANN ][ "questions" ]
        assert [ ( q[ "row" ], q[ "source" ] ) for q in got ] == [ ( other, "operator_block" ), ( both, "notification" ) ]

    def test_the_unreported_flag_is_a_plain_sentence( self, db ):
        got = cards( db, seats=[ seat( hold_awaiting="user:rick" ) ], reports=[ stored() ] )[ ANN ]
        assert [ f[ "text" ] for f in got[ "flags" ] ] == [ "is waiting on you, but its latest report does not say so; its waiting line says what you are asked" ]


MARIA = "cccccccc-3333-4333-8333-333333333333"


def crew( manager_persona="Maria", worker=None, **bridge ):
    """Ann is a worker Bob spawned; Maria also manages. Returns `build`'s keyword arguments."""
    return { "seats"   : [ seat( **( worker or { } ) ), seat( BOB, "Bob" ), seat( MARIA, manager_persona ) ],
             "bridges" : { ANN: { "role": "worker", "spawned_by": BOB, **bridge }, BOB: { "role": "manager" }, MARIA: { "role": "manager" } } }


def blocked_row( db, name, manager=None, owner="ann" ):
    row_id = row( db, name, owner=owner, status="blocked", blocked_by=[ { "kind": "user", "id": "rick" } ] )
    db.get( TaskItem, uid( name ) ).accountable_manager = manager
    db.commit()
    return row_id


class TestAWorkersWaitShowsOnItsManager:

    def test_it_goes_to_the_rows_accountable_manager_not_the_spawner( self, db ):
        wanted = blocked_row( db, "x", manager="maria" )
        got    = cards( db, **crew() )
        assert got[ ANN ][ "questions" ] == [] and got[ ANN ][ "waiting_on_user" ] is False
        assert got[ BOB ][ "questions" ] == [] and got[ BOB ][ "waiting_on_user" ] is False
        assert [ q[ "row" ] for q in got[ MARIA ][ "questions" ] ] == [ wanted ]
        assert got[ MARIA ][ "waiting_on_user" ] is True
        assert asks_of( got[ MARIA ] ) == [ "Waiting on you: act on “title x”, which is blocked until you do (Ann is waiting on this)" ]
        assert "manager" not in got[ MARIA ][ "questions" ][ 0 ]

    @pytest.mark.parametrize( "manager", [ None, "nobody", "ann" ] )
    def test_with_no_listed_accountable_manager_it_goes_to_the_spawner( self, db, manager ):
        blocked_row( db, "x", manager=manager )
        got = cards( db, **crew() )
        assert len( got[ BOB ][ "questions" ] ) == 1 and got[ ANN ][ "questions" ] == [] and got[ MARIA ][ "questions" ] == []

    def test_of_two_seats_with_the_managers_persona_the_spawner_wins( self, db ):
        blocked_row( db, "x", manager="bob" )
        got = cards( db, **crew( manager_persona="Bob" ) )
        assert len( got[ BOB ][ "questions" ] ) == 1 and got[ MARIA ][ "questions" ] == []

    def test_a_hold_moves_too( self, db ):
        got = cards( db, **crew( worker={ "hold_awaiting": "user:rick" } ) )
        assert asks_of( got[ BOB ] ) == [ "Waiting on you: Ann has paused until you answer (Ann is waiting on this)" ]
        assert got[ ANN ][ "waiting_on_user" ] is False

    def test_an_expired_question_moves_without_making_the_manager_wait( self, db ):
        ask( db, "old", state="expired" )
        got = cards( db, **crew() )
        assert [ q[ "text" ] for q in got[ BOB ][ "questions" ] ] == [ "question old" ] and got[ BOB ][ "waiting_on_user" ] is False
        assert got[ ANN ][ "questions" ] == [] and asks_of( got[ BOB ] ) == [ None ]

    @pytest.mark.parametrize( "recorded", [ True, False ] )
    def test_the_worker_reads_waiting_on_its_manager_and_carries_no_waiting_flag( self, db, recorded ):
        if recorded:
            blocked_row( db, "x", manager="bob" )
        got = cards( db, reports=[ stored( work_state="waiting_on_user", blocked_on=[ { "kind": "user", "id": "rick", "why": "a ruling" } ] ),
                                   stored( BOB, work_state="waiting_on_user" ) ], **crew() )
        assert got[ ANN ][ "work_state" ] == "waiting_on_manager" and got[ ANN ][ "questions" ] == [] and codes( got[ ANN ] ) == []
        assert ( "waiting_unrecorded" in codes( got[ BOB ] ) ) is not recorded

    def test_a_working_worker_keeps_its_state( self, db ):
        blocked_row( db, "x", manager="bob" )
        got = cards( db, reports=[ stored() ], **crew() )
        assert got[ ANN ][ "work_state" ] == "working" and codes( got[ ANN ] ) == []

    def test_with_no_manager_anywhere_the_wait_stays_on_the_worker( self, db ):
        blocked_row( db, "x" )
        got = cards( db, seats=[ seat() ], reports=[ stored( work_state="waiting_on_user" ) ] )[ ANN ]
        assert got[ "waiting_on_user" ] is True and len( got[ "questions" ] ) == 1 and got[ "work_state" ] == "waiting_on_user"

    def test_a_manager_keeps_its_own_wait( self, db ):
        blocked_row( db, "x", manager="maria", owner="bob" )
        got = cards( db, **crew() )
        assert len( got[ BOB ][ "questions" ] ) == 1 and got[ MARIA ][ "questions" ] == []


class TestAHeldRowTheReportNames:

    @pytest.mark.parametrize( "names", [
        lambda r: { "now": { "summary": "s", "row": r } },
        lambda r: { "just_finished": [ { "summary": "s", "row": r } ] },
        lambda r: { "up_next": [ { "summary": "s", "row": r } ] },
        lambda r: { "blocked_on": [ { "kind": "item", "id": r } ] },
        lambda r: { "depends_on": [ { "row": r, "why": "w" } ] },
    ] )
    def test_it_waits_with_an_approve_link_wherever_the_report_names_it( self, db, names ):
        held = row( db, "held", owner="zed", status="not_approved" )
        row( db, "unlisted", status="not_approved" )
        got = cards( db, reports=[ stored( **names( held ) ) ] )[ ANN ]
        assert [ ( q[ "source" ], q[ "row" ], q[ "answer_link" ], q[ "ask" ] ) for q in got[ "questions" ] ] == [
            ( "held_row", held, f"/app/tasks/approve?row={held}", "Waiting on you: approve “title held”" ) ]
        assert got[ "waiting_on_user" ] is True and codes( got ) == []

    def test_a_row_named_twice_or_asked_about_is_listed_once( self, db ):
        held  = row( db, "held", status="not_approved" )
        asked = row( db, "asked", status="not_approved" )
        ask( db, "n", task_id=asked )
        got = cards( db, reports=[ stored( now={ "summary": "s", "row": held }, up_next=[ { "summary": "s", "row": held }, { "summary": "s", "row": asked },
                                           { "summary": "s", "row": "nonsense" }, { "summary": "s", "row": str( uid( "gone" ) ) } ] ) ] )[ ANN ]
        assert [ ( q[ "source" ], q[ "row" ] ) for q in got[ "questions" ] ] == [ ( "held_row", held ), ( "notification", asked ) ]

    def test_an_expired_ask_does_not_hide_the_held_row( self, db ):
        held = row( db, "held", status="not_approved" )
        ask( db, "old", state="expired", task_id=held )
        got = cards( db, reports=[ stored( up_next=[ { "summary": "s", "row": held } ] ) ] )[ ANN ]
        assert [ ( q[ "source" ], q[ "expired" ] ) for q in got[ "questions" ] ] == [ ( "held_row", False ), ( "notification", True ) ]

    def test_an_admitted_row_the_report_names_is_no_wait( self, db ):
        admitted = row( db, "x", status="queued" )
        got = cards( db, reports=[ stored( up_next=[ { "summary": "s", "row": admitted } ] ) ] )[ ANN ]
        assert got[ "questions" ] == [] and got[ "waiting_on_user" ] is False

    def test_a_workers_held_row_shows_on_its_accountable_manager( self, db ):
        held = row( db, "held", status="not_approved" )
        db.get( TaskItem, uid( "held" ) ).accountable_manager = "maria"
        db.commit()
        got = cards( db, reports=[ stored( up_next=[ { "summary": "s", "row": held } ] ) ], **crew() )
        assert got[ ANN ][ "questions" ] == [] and got[ ANN ][ "waiting_on_user" ] is False
        assert asks_of( got[ MARIA ] ) == [ "Waiting on you: approve “title held” (Ann is waiting on this)" ]
        assert got[ MARIA ][ "waiting_on_user" ] is True


class TestOneLinePerRow:

    def _held( self, db, manager="bob" ):
        held = row( db, "held", owner="zed", status="not_approved" )
        db.get( TaskItem, uid( "held" ) ).accountable_manager = manager
        db.commit()
        return held

    def test_a_row_the_manager_and_its_worker_both_name_is_listed_once( self, db ):
        held  = self._held( db )
        names = { "up_next": [ { "summary": "s", "row": held } ] }
        got   = cards( db, reports=[ stored( **names ), stored( BOB, **names ) ], **crew() )
        assert asks_of( got[ BOB ] ) == [ "Waiting on you: approve “title held” (Ann is waiting on this)" ]
        assert got[ ANN ][ "questions" ] == [ ] and "waiter" not in got[ BOB ][ "questions" ][ 0 ]

    def test_two_workers_naming_one_row_are_both_named_on_one_line( self, db ):
        held  = self._held( db )
        names = { "up_next": [ { "summary": "s", "row": held } ] }
        seats = [ seat(), seat( BOB, "Bob" ), seat( MARIA, "Cy" ) ]
        worker = { "role": "worker", "spawned_by": BOB }
        got = cards( db, seats=seats, reports=[ stored( **names ), stored( MARIA, **names ) ],
                     bridges={ ANN: worker, BOB: { "role": "manager" }, MARIA: worker } )
        assert asks_of( got[ BOB ] ) == [ "Waiting on you: approve “title held” (Ann and Cy are waiting on this)" ]

    def test_the_line_with_the_approve_link_is_the_one_kept( self, db ):
        held = row( db, "held", owner="bob", status="not_approved" )
        ask( db, "n", session=BOB, task_id=held )
        got = cards( db, reports=[ stored( up_next=[ { "summary": "s", "row": held } ] ) ], **crew() )
        assert [ ( q[ "approvable" ], q[ "row" ] ) for q in got[ BOB ][ "questions" ] ] == [ ( True, held ) ]

    @pytest.mark.parametrize( "flip", [ False, True ] )
    def test_an_accountable_manager_that_is_no_manager_is_passed_over_in_any_order( self, db, flip ):
        blocked_row( db, "x", manager="maria" )
        kwargs = crew()
        kwargs[ "bridges" ][ MARIA ] = { "role": "worker", "spawned_by": BOB }
        if flip: kwargs[ "seats" ].reverse()
        got = cards( db, **kwargs )
        assert asks_of( got[ BOB ] ) == [ "Waiting on you: act on “title x”, which is blocked until you do (Ann is waiting on this)" ]
        assert got[ MARIA ][ "questions" ] == [ ] and got[ MARIA ][ "waiting_on_user" ] is False


class TestAClaimWithNoRecordIsListed:

    def test_a_managers_claim_gets_one_line_and_does_not_count_as_waiting( self, db ):
        got = cards( db, reports=[ stored( blocked_on=[ { "kind": "user", "id": "rick", "why": "a ruling" } ] ), stored( BOB, work_state="waiting_on_user" ) ] )
        assert asks_of( got[ ANN ] ) == [ "Its report says it is waiting on you: a ruling" ]
        assert asks_of( got[ BOB ] ) == [ "Its report says it is waiting on you: Writing tests." ]
        assert got[ ANN ][ "questions" ][ 0 ][ "source" ] == "report_claim"
        assert got[ ANN ][ "waiting_on_user" ] is False

    def test_a_recorded_wait_adds_no_claim_line( self, db ):
        got = cards( db, seats=[ seat( hold_awaiting="user:rick" ) ], reports=[ stored( work_state="waiting_on_user" ) ] )[ ANN ]
        assert [ q[ "source" ] for q in got[ "questions" ] ] == [ "hold" ]


class TestReportStale:

    def test_only_the_seats_own_later_change_flags_it( self, db ):
        row( db, "x" )
        row( db, "y", owner="bob" )
        event( db, "x", "ann aaaaaaaa", "queued->in_progress", 5 )
        event( db, "y", "bob bbbbbbbb", "queued->in_progress", 40 )
        got = cards( db, reports=[ stored( minutes=22 ), stored( BOB, minutes=22 ) ] )
        assert codes( got[ ANN ] ) == [ "report_stale" ]
        assert codes( got[ BOB ] ) == []

    @pytest.mark.parametrize( "minutes, flagged", [ ( 5, True ), ( 22, False ), ( 40, False ) ] )
    def test_the_pure_comparison_wants_a_change_after_the_report( self, minutes, flagged ):
        flags = join.mismatch_flags( { "work_state": "working" }, ago( 22 ), {}, [], False, ago( minutes ) )
        assert [ f[ "code" ] for f in flags ] == ( [ "report_stale" ] if flagged else [] )

    def test_the_seats_own_change_is_not_listed_as_somebody_elses( self, db ):
        row( db, "x" )
        event( db, "x", "ann aaaaaaaa", "amended", 6 )
        event( db, "x", "maria 1a2b3c4d", "amended", 5 )
        got = cards( db, reports=[ stored( minutes=22 ) ] )
        assert got[ ANN ][ "changes_since_report" ] == [ "changed by maria since this report" ]
        assert codes( got[ ANN ] ) == [ "report_stale" ]

    def test_a_managers_change_is_shown_and_not_flagged( self, db ):
        row( db, "x" )
        row( db, "y", owner="bob" )
        event( db, "x", "maria 1a2b3c4d", "queued->blocked", 5 )
        event( db, "x", "maria 1a2b3c4d", "amended", 4 )
        event( db, "x", "operator foolish goat", "amended", 3 )
        event( db, "y", "maria 1a2b3c4d", "amended", 40 )
        got = cards( db, reports=[ stored( minutes=22 ), stored( BOB, minutes=22 ) ] )
        assert got[ ANN ][ "changes_since_report" ] == [ "changed by maria since this report", "changed by operator foolish goat since this report" ]
        assert codes( got[ ANN ] ) == []
        assert got[ BOB ][ "changes_since_report" ] == []

    @pytest.mark.parametrize( "status", [ "done", "dropped", "wont_fix" ] )
    def test_a_row_closed_after_the_report_is_listed( self, db, status ):
        row( db, "x", status=status )
        event( db, "x", "maria 1a2b3c4d", f"queued->{status}", 5 )
        got = cards( db, reports=[ stored( minutes=22 ), stored( BOB, minutes=22 ) ] )
        assert got[ ANN ][ "changes_since_report" ] == [ "changed by maria since this report" ]
        assert got[ BOB ][ "changes_since_report" ] == []

    @pytest.mark.parametrize( "actor, mine", [
        ( "ann aaaaaaaa", True ),
        ( "extra 1 aaaaaaaa", True ),
        ( "ann aaaaaaa", False ),
        ( "ann 0aaaaaaaa", False ),
        ( "operator aaaaaaaa (declared)", False ),
        ( "reap-reconcile ann", False ),
        ( None, False ),
    ] )
    def test_the_actor_match_takes_exactly_eight_hex_characters( self, actor, mine ):
        assert join.is_seat_actor( actor, ANN ) is mine


class TestCard:

    def test_a_seat_with_no_report_says_why( self, db ):
        got = cards( db, bridges={ ANN: { "fleet_report_tool": True, "voice_persona": { "icon": "A" } }, BOB: { "cwd": "/x" } } )
        assert got[ ANN ][ "no_report_text" ] == "no report yet" and got[ ANN ][ "icon" ] == "A"
        assert got[ BOB ][ "no_report_text" ] == "no report: needs a restart" and got[ BOB ][ "icon" ] is None
        for key in ( "work_state", "headline", "report_age", "as_of", "identity_text", "now" ):
            assert got[ BOB ][ key ] is None

    def test_a_reported_card_carries_every_field_of_the_shared_shape( self, db ):
        card = cards( db, seats=[ seat( spawned_at=ago( 130 ).isoformat() ) ], reports=[ stored(
            verified=False,
            now={ "summary": "Join", "row": None, "started": ago( 40 ).isoformat(), "estimate_remaining_min": 40, "confidence": "medium" },
            just_finished=[ { "summary": "Doc", "finished": ago( 10 ).isoformat() }, { "summary": "Undated" } ],
            up_next=[ { "summary": "Review" } ],
            depends_on=[ { "row": ANN, "why": "w" } ] ) ] )[ ANN ]
        assert set( card ) == { "session_id", "persona", "icon", "project", "manager_session_id", "liveness", "spawned_at", "spawned_text",
                                "as_of", "work_state", "headline", "report_age", "no_report_text", "identity_text", "refresh_state",
                                "refresh_text", "waiting_on_user", "flags", "now", "just_finished", "up_next", "blocked_on", "depends_on",
                                "questions", "changes_since_report", "timeline", "message_job_id", "manager_figure" }
        assert card[ "spawned_text" ] == "spawned 2 h ago" and card[ "report_age" ] == "22 min old" and card[ "liveness" ] == "LIVE"
        assert card[ "identity_text" ] == "identity not yet confirmed" and card[ "no_report_text" ] is None
        assert card[ "refresh_state" ] == "idle" and card[ "refresh_text" ] == ""
        assert card[ "now" ] == { "summary": "Join", "row": None, "age": "40 min", "estimate_text": "about 40 min left, medium confidence" }
        assert card[ "just_finished" ] == [ { "summary": "Doc", "row": None, "age": "10 min ago" }, { "summary": "Undated", "row": None, "age": None } ]
        assert card[ "up_next" ] == [ { "summary": "Review", "row": None } ]
        assert card[ "depends_on" ] == [ { "row": ANN, "why": "w" } ] and card[ "blocked_on" ] == []

    def test_a_bare_now_claim_has_no_age_estimate_or_lane( self, db ):
        card = cards( db, seats=[ seat() ], reports=[ stored( now={ "summary": "Join" } ) ] )[ ANN ]
        assert card[ "now" ] == { "summary": "Join", "row": None, "age": None, "estimate_text": None }
        assert card[ "timeline" ] == [] and card[ "spawned_text" ] == "spawn time unknown"

    def test_a_seat_with_no_persona_or_project_reads_no_rows( self, db ):
        row( db, "x", status="blocked", blocked_by=[ { "kind": "user", "id": "rick" } ] )
        got = cards( db, seats=[ seat( persona=None, project=None, liveness="quiet 3m" ) ] )[ ANN ]
        assert got[ "questions" ] == [] and got[ "liveness" ] == "quiet 3m" and got[ "project" ] is None

    def test_the_manager_is_the_listed_seat_the_bridge_names( self, db ):
        got = cards( db, bridges={ ANN: { "spawned_by": "bbbbbbbb-after-clear" }, BOB: { "session_ids": [ "bbbbbbbb-after-clear" ] } } )
        assert got[ ANN ][ "manager_session_id" ] == BOB
        assert got[ BOB ][ "manager_session_id" ] is None
        assert cards( db, bridges={ ANN: { "spawned_by": "gone", "session_id": "now" } } )[ ANN ][ "manager_session_id" ] is None

    @pytest.mark.parametrize( "bridge, expected", [
        ( { "role": "manager" }, True ),
        ( { "manager_figure_implicit": True }, True ),
        ( { "role": "worker", "manager_figure_implicit": False }, False ),
        ( { "role": "worker" }, False ),
        ( { }, False ),
    ] )
    def test_the_manager_flag_is_the_bridges_not_the_trees( self, db, bridge, expected ):
        assert cards( db, seats=[ seat() ], bridges={ ANN: bridge } )[ ANN ][ "manager_figure" ] is expected

    def test_the_default_reader_indexes_once_and_the_newest_bridge_wins( self, db, tmp_path ):
        old, new = tmp_path / "old.json", tmp_path / "new.json"
        for path, mtime in ( ( old, 100 ), ( new, 200 ) ):
            path.write_text( "{}" )
            os.utime( path, ( mtime, mtime ) )
        index = [ ( old, { "voice_persona": { "icon": "O" } }, [ ANN ] ), ( new, { "voice_persona": { "icon": "N" } }, [ ANN ] ) ]
        with patch.object( join, "build_live_bridge_index", return_value=index ) as read:
            got = join.build_fleet_map( db, [ seat(), seat( BOB, "Bob" ) ], [], NOW )
        read.assert_called_once_with()
        assert [ c[ "icon" ] for c in got[ "seats" ] ] == [ "N", None ]


class TestTimeline:

    def test_finished_stretches_then_the_current_claim_and_estimate( self, db ):
        row( db, "x" )
        row( db, "open", status="in_progress" )
        event( db, "x", "ann aaaaaaaa", "queued->in_progress", 100 )
        event( db, "x", "maria 1a2b3c4d", "in_progress->done", 65 )
        event( db, "open", "ann aaaaaaaa", "queued->in_progress", 30 )
        lane = cards( db, reports=[ stored( now={ "summary": "Join", "started": ago( 30 ).isoformat(), "estimate_remaining_min": 90 } ) ] )[ ANN ][ "timeline" ]
        assert lane == [
            { "label": "title x",  "minutes": 35, "text": "35 min",        "kind": "done" },
            { "label": "Join",     "minutes": 30, "text": "30 min so far", "kind": "current" },
            { "label": "estimate", "minutes": 90, "text": "about 1 h left", "kind": "estimate" },
        ]

    def test_stretches_before_the_spawn_are_left_out_and_the_lane_is_capped( self, db ):
        for i in range( join.MAX_DONE_STRETCH + 2 ):
            row( db, f"r{i}" )
            event( db, f"r{i}", "ann aaaaaaaa", "queued->in_progress", 200 - i * 10 )
            event( db, f"r{i}", "ann aaaaaaaa", "in_progress->done", 199 - i * 10 )
        row( db, "early" )
        event( db, "early", "ann aaaaaaaa", "queued->in_progress", 900 )
        event( db, "early", "ann aaaaaaaa", "in_progress->done", 890 )
        lane = cards( db, seats=[ seat( spawned_at=ago( 300 ).isoformat() ) ] )[ ANN ][ "timeline" ]
        assert [ s[ "label" ] for s in lane ] == [ f"title r{i}" for i in range( 2, join.MAX_DONE_STRETCH + 2 ) ]


class TestWholeMap:

    def test_snapshot_age_is_the_newest_reports_and_seats_keep_their_order( self, db ):
        got = build( db, reports=[ stored( minutes=90 ), stored( BOB, minutes=4 ) ] )
        assert got[ "snapshot_age" ] == "4 min ago" and got[ "as_of" ] == ago( 4 ).isoformat()
        assert got[ "refresh" ] == { "in_progress": False, "asked": 0, "answered": 0, "cooldown_remaining_s": 0 }
        assert [ s[ "session_id" ] for s in got[ "seats" ] ] == [ ANN, BOB ]

    def test_no_report_has_no_snapshot( self, db ):
        got = build( db, seats=[] )
        assert got[ "snapshot_age" ] is None and got[ "as_of" ] is None and got[ "seats" ] == []

    @pytest.mark.parametrize( "seconds, text", [ ( -5, "0 s" ), ( 59, "59 s" ), ( 60, "1 min" ), ( 3600, "1 h" ), ( 90000, "1 d" ) ] )
    def test_age_words( self, seconds, text ):
        assert join._age_text( seconds ) == text


# ── the message address ──────────────────────────────────────────────────────

def test_after_a_clear_the_card_still_addresses_the_id_the_seats_listener_accepts( db, monkeypatch ):
    import asyncio
    from lupin_cli.claude_code.hooks.lib.cc_notification_listener import CCNotificationListener

    before_clear = "stab1111-2222-4333-8444-555566667777"
    after_clear  = "new22222-3333-4444-8555-666677778888"
    card = cards( db, seats=[ seat( after_clear ) ],
                  bridges={ after_clear: { "session_id": after_clear, "stable_session_id": before_clear } } )[ after_clear ]
    assert card[ "message_job_id" ] == "stab1111"

    # A listener that was already running is reused across a clear, so it may know only its first id.
    listener = CCNotificationListener( email="a@b.test", password="x", session_id_hash=before_clear[ :8 ] )
    typed    = [ ]
    monkeypatch.setattr( listener, "_inject_via_tmux", typed.append )
    monkeypatch.setattr( listener, "_send_gist_response", lambda notification: None )
    monkeypatch.setattr( listener, "_log", lambda message: None )
    for job_id, text in ( ( after_clear[ :8 ], "to the transient id" ), ( card[ "message_job_id" ], "to the card's id" ) ):
        asyncio.run( listener._handle_event( "notification_queue_update", { "notification": {
            "type": "user_initiated_message", "job_id": job_id, "message": text, "direction": "human_to_ai" } } ) )
    assert typed == [ "to the card's id" ]


def test_a_seat_with_no_bridge_is_addressed_by_its_session_id( db ):
    assert cards( db, seats=[ seat() ] )[ ANN ][ "message_job_id" ] == ANN[ :8 ]
