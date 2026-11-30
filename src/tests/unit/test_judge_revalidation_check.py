"""
Tests for src/scripts/judge_revalidation_check.py.

The cards and forecasts sit in a real scratch database and go through the real pair builder and
the draw's filters. Only the task-store client and the database session are replaced.
"""

import contextlib
import datetime
import fcntl
import json
import os
import sys
import uuid

import pytest

import cosa.utils.util as cu
from cosa.research.preference_replay.scratch_db import scratch_session
from cosa.rest import task_priority_firewall, task_store_rules
from cosa.rest.postgres_models import Notification, PredictionArmForecast

sys.path.insert( 0, cu.get_project_root() + "/src/scripts" )
import judge_revalidation_check as jrc   # noqa: E402

OWNER  = "owner@example.com"
UTC    = datetime.timezone.utc
CUTOFF = datetime.datetime( 2026, 11, 28, 3, 0, tzinfo=UTC )
AFTER  = datetime.datetime( 2026, 11, 29, 12, 0, tzinfo=UTC )
NOW    = datetime.datetime( 2026, 12, 12, 3, 0, tzinfo=UTC )     # two weeks after the cutoff
CHOICE = { "questions": [ { "header": "Plan", "question": "Which plan?", "options": [ { "label": "Fast" }, { "label": "Safe" } ] } ] }
# the key set of a live full-answer yes/no forecast, read from prediction_arm_forecast on 28 Nov 2026; the words are made up
FULL_NO = { "acts": {}, "gist": "Likely no.", "value": "no", "qualifier": "Only if it stays bounded.", "confidence": 0.5,
            "probabilities": {}, "qualification": { "probability": 0.3, "conditions": [] }, "whole_card_probability": 0.5 }


def uid( number ):
    """Give a fixed card id; the letters keep SQLite from reading the hex as a number."""
    return str( uuid.UUID( int=( 0xabc << 116 ) + number ) )


def card( number, response_type, value, options=None, source="ui", email=OWNER, when=AFTER ):
    """Make one answered notification."""
    return Notification( id=uuid.UUID( uid( number ) ), sender_id="s@x", recipient_id=uuid.UUID( uid( 999 ) ), message="Go?", type="custom", priority="medium",
                         state="responded", response_requested=True, response_type=response_type, response_options=options, created_at=when, responded_at=when,
                         response_value={ "value": value, "source": source, "answered_by": { "account_email": email } } )


def forecast( number, record, arm="C0" ):
    """Make one stored forecast row."""
    return PredictionArmForecast( notification_id=uuid.UUID( uid( number ) ), arm=arm, forecast=record )


@pytest.fixture
def session( tmp_path ):
    """A scratch database holding one card of each case."""
    with scratch_session( str( tmp_path / "scratch.sqlite" ) ) as held:
        held.add_all( [
            card( 1, "yes_no", "no [comment: not today]" ),
            card( 2, "yes_no", "neither [comment: ask later]" ),
            card( 3, "multiple_choice", json.dumps( { "answers": { "Plan": "Safe" } } ), options=CHOICE ),
            card( 4, "open_ended", "Tomorrow." ),
            card( 5, "open_ended_batch", json.dumps( { "answers": { "len": "Short" } } ) ),
            card( 6, "yes_no", "yes" ),
            card( 7, "yes_no", "no", source="timeout" ),
            card( 8, "yes_no", "no", email="tester@example.com" ),
            card( 9, "yes_no", "[cancelled]" ),
            card( 10, "yes_no", "  " ),
            card( 11, "yes_no", "no", when=CUTOFF - datetime.timedelta( hours=1 ) ),
            forecast( 1, FULL_NO ),
            forecast( 2, { "value": "neither" } ),                  # a short reply, not a full one
            forecast( 4, FULL_NO ),                                 # an open card's live forecast is not counted
            forecast( 6, FULL_NO, arm="B1" ),                       # another arm
        ] )
        held.commit()
        yield held


def read( held ):
    """Read the scratch database as the check does."""
    return jrc.read_cards( held, CUTOFF, OWNER )


# ---- the committed constants -------------------------------------------------

def test_the_committed_constants_give_todays_labelled_counts():
    config = jrc.load_config( cu.get_project_root() )
    empty  = jrc.count_classes( config[ "classes" ], {}, [] )
    assert { name: result[ "estimates" ] for name, result in empty.items() } == {
        "yes_no:no": { "wrong": 2.0, "right": 1.0 }, "yes_no:neither": { "wrong": 0.0, "right": 0.0 },
        "multiple_choice:wrong": { "wrong": 2.0 }, "open_ended:right": { "right": 9.0 }, "open_ended_batch:right": { "right": 9.0 } }
    assert not any( result[ "fires" ] for result in empty.values() )
    assert config[ "cutoff" ] == CUTOFF


def test_a_cutoff_without_an_offset_is_refused( tmp_path ):
    ( tmp_path / "src/conf" ).mkdir( parents=True )
    ( tmp_path / jrc.CONFIG_PATH.lstrip( "/" ) ).write_text( json.dumps( { "cutoff": "2026-11-28T03:00:00", "classes": {} } ) )
    with pytest.raises( ValueError, match="offset" ): jrc.load_config( str( tmp_path ) )


# ---- reading -----------------------------------------------------------------

def test_only_the_owners_own_answers_after_the_cutoff_are_read( session ):
    assert sorted( read( session ) ) == sorted( uid( n ) for n in ( 1, 2, 3, 4, 5, 6 ) )


def test_only_full_baseline_forecasts_of_choice_cards_are_read( session ):
    assert jrc.read_forecasts( session, read( session ) ) == [ ( uid( 1 ), jrc.FULL_ARM, FULL_NO ) ]


def test_a_pair_is_built_and_kept_by_the_draws_own_filters( session ):
    cards = read( session )
    pairs = jrc.eligible_pairs( cards, jrc.read_forecasts( session, cards ) )
    assert [ ( pair[ "notification_id" ], pair[ "stance" ] ) for pair in pairs ] == [ ( uid( 1 ), "no" ) ]


def test_a_forecast_that_says_what_the_answer_said_is_not_a_pair():
    cards = { uid( 1 ): { "response_type": "yes_no", "actual_value": "no", "options": None } }
    assert jrc.eligible_pairs( cards, [ ( uid( 1 ), jrc.FULL_ARM, dict( FULL_NO, qualifier=None ) ) ] ) == []


# ---- estimating --------------------------------------------------------------

def test_a_stance_class_fires_on_its_smaller_estimate():
    spec = jrc.load_config( cu.get_project_root() )[ "classes" ][ "yes_no:no" ]
    assert jrc.class_estimate( spec, 104 )[ "fires" ] is False          # 2 + 104 * 32/120 = 29.7
    fired = jrc.class_estimate( spec, 105 )                             # exactly 30.0
    assert fired == { "counted": 105, "unit": "eligible pairs", "estimates": { "wrong": 30.0, "right": 72.8 }, "fires": True }


def test_a_card_class_multiplies_by_the_pairs_of_a_card():
    spec = jrc.load_config( cu.get_project_root() )[ "classes" ][ "open_ended_batch:right" ]
    assert jrc.class_estimate( spec, 58 )[ "fires" ] is False
    assert jrc.class_estimate( spec, 59 ) == { "counted": 59, "unit": "answered cards", "estimates": { "right": 30.2 }, "fires": True }


def test_each_class_counts_its_own_type_and_stance():
    classes = jrc.load_config( cu.get_project_root() )[ "classes" ]
    cards   = { "a": { "response_type": "open_ended" }, "b": { "response_type": "open_ended" }, "c": { "response_type": "open_ended_batch" } }
    pairs   = [ { "response_type": "yes_no", "stance": "no" } ] * 3 + [ { "response_type": "yes_no", "stance": "neither" } ] * 2 \
              + [ { "response_type": "yes_no", "stance": "yes" } ] + [ { "response_type": "multiple_choice" } ] * 5
    counted = { name: result[ "counted" ] for name, result in jrc.count_classes( classes, cards, pairs ).items() }
    assert counted == { "yes_no:no": 3, "yes_no:neither": 2, "multiple_choice:wrong": 5, "open_ended:right": 2, "open_ended_batch:right": 1 }


# ---- arrivals ----------------------------------------------------------------

def test_new_cards_are_reported_since_the_last_run_and_per_week( session ):
    buckets = jrc.arrival_buckets( read( session ) )
    assert { name: len( ids ) for name, ids in buckets.items() } == { name: 1 for name in jrc.ARRIVALS }
    first = jrc.arrivals( buckets, {}, CUTOFF, NOW )
    assert first[ "since" ] == CUTOFF.isoformat() and set( first[ "new" ].values() ) == { 1 } and set( first[ "per_week" ].values() ) == { 0.5 }
    later = jrc.arrivals( buckets, { "last_run": "L", "seen": [ uid( 1 ), uid( 5 ) ] }, CUTOFF, NOW )
    assert later[ "since" ] == "L" and later[ "new" ] == { "no": 0, "neither": 1, "multiple_choice": 1, "open_ended": 1, "open_ended_batch": 0 }


def test_no_weekly_rate_is_given_on_the_first_day():
    assert set( jrc.arrivals( jrc.arrival_buckets( {} ), {}, CUTOFF, CUTOFF + datetime.timedelta( hours=5 ) )[ "per_week" ].values() ) == { None }


# ---- filing ------------------------------------------------------------------

class Client:
    """A task-store client that keeps what it was sent."""

    def __init__( self, existing=(), query_ok=True, create_ok=True ):
        self.existing, self.query_ok, self.create_ok, self.created = list( existing ), query_ok, create_ok, []

    def query_tasks( self, settings, api_key, params ):
        rows = [ { "id": "old" } ] if params[ "correlation_key" ] in self.existing and "include_terminal" in params else []
        return self.query_ok, 200 if self.query_ok else 500, { "tasks": rows, "has_more": False }

    def create_task( self, settings, api_key, payload ):
        self.created.append( payload )
        return self.create_ok, 201 if self.create_ok else 422, { "id": "new" }


def store_of( client ):
    """Build the real store adapter over a fake client."""
    return jrc.RevalidationStore( {}, "key", client )


def report_with( firing ):
    """A report in which the named classes fire."""
    config = jrc.load_config( cu.get_project_root() )
    report = jrc.build_report( config, {}, [], {}, NOW )
    for name in firing: report[ "classes" ][ name ][ "fires" ] = True
    return report


def test_a_firing_class_is_filed_once_under_the_checks_own_name():
    client = Client()
    assert jrc.file_rows( store_of( client ), report_with( [ "yes_no:no" ] ) ) == [ "yes_no:no" ]
    ( row, )   = client.created
    assert row[ "correlation_key" ] == "epic:answer-signal-revalidate-yes-no-no"
    assert row[ "created_by" ] == "cheech (judge-revalidation check)" and row[ "authority" ] == "standing" and "status" not in row
    assert row[ "title" ].endswith( "Re-run the judge validation for yes_no: no reached 30 pairs (estimated)" )
    for words in ( "An estimate is not a label", "0.90 raw-rate line", "30-pair floor", "fixed before the draw", "Cards new since" ): assert words in row[ "body" ]


def test_the_row_as_sent_passes_the_stores_own_create_rules_for_a_job_with_no_session():
    client = Client()
    jrc.file_rows( store_of( client ), report_with( [ "yes_no:no" ] ) )
    ( row, ) = client.created
    # the arguments the create route passes: the payload's priority and stamp, and no login account for a key caller
    refusal  = lambda priority: task_priority_firewall.refusal_for_priority_create( requested=priority, actor=row[ "created_by" ], account_email=None )
    assert refusal( row[ "priority" ] ) is None
    assert "requires the operator or a manager" in refusal( "P2" )             # the control: the same stamp is refused above the floor
    assert task_store_rules.validate_create( row[ "item_class" ], "none", row[ "priority" ], row[ "authority" ] ) == []
    assert task_store_rules.epic_key_advisory( row[ "correlation_key" ] ) is None


def test_a_class_that_already_has_a_row_in_any_state_is_not_filed_again():
    client = Client( existing=[ "epic:answer-signal-revalidate-open-ended-right" ] )
    assert jrc.file_rows( store_of( client ), report_with( [ "open_ended:right" ] ) ) == []
    assert client.created == []


@pytest.mark.parametrize( "client, words", [ ( Client( query_ok=False ), "look for" ), ( Client( create_ok=False ), "file the row" ) ] )
def test_a_store_that_fails_stops_the_run( client, words ):
    with pytest.raises( RuntimeError, match=words ): jrc.file_rows( store_of( client ), report_with( [ "yes_no:neither" ] ) )


# ---- the run -----------------------------------------------------------------

@pytest.fixture
def root( tmp_path, monkeypatch ):
    """A project root with the committed constants, one class set so that one pair crosses."""
    config = json.loads( open( cu.get_project_root() + jrc.CONFIG_PATH, encoding="utf-8" ).read() )
    config[ "classes" ][ "yes_no:no" ][ "labelled" ] = { "wrong": 30, "right": 30 }
    ( tmp_path / "src/conf" ).mkdir( parents=True )
    ( tmp_path / jrc.CONFIG_PATH.lstrip( "/" ) ).write_text( json.dumps( config ) )
    monkeypatch.setattr( jrc.cu, "get_project_root", lambda: str( tmp_path ) )
    monkeypatch.setattr( jrc.jsa.hs, "refresh_best_effort", lambda environ=None: None )      # it would read this box's crontab
    return tmp_path


def run( session, client, argv=(), environ=None ):
    """Run main on the scratch database and a fake store; give the code and printed lines."""
    lines = []
    code  = jrc.main( list( argv ), sessions=lambda: contextlib.nullcontext( session ), make_store=lambda: store_of( client ),
                      environ={ "LUPIN_DEV_EMAIL": OWNER } if environ is None else environ, now=NOW, out=lines.append )
    return code, lines


def test_a_run_files_the_row_and_the_next_run_reports_nothing_new( session, root ):
    client      = Client()
    code, lines = run( session, client )
    assert code == 0 and [ row[ "correlation_key" ] for row in client.created ] == [ "epic:answer-signal-revalidate-yes-no-no" ]
    assert lines[ -1 ] == "judge-revalidation: filed 1 row(s): yes_no:no"
    state = json.loads( ( root / jrc.STATE_PATH.lstrip( "/" ) ).read_text() )
    assert state[ "filed" ] == [ "yes_no:no" ] and len( state[ "seen" ] ) == 5
    client.existing = [ "epic:answer-signal-revalidate-yes-no-no" ]
    code, lines = run( session, client )
    assert code == 0 and len( client.created ) == 1 and lines[ -1 ] == "judge-revalidation: filed 0 row(s): none"
    assert set( json.loads( lines[ 0 ] )[ "arrivals" ][ "new" ].values() ) == { 0 }


def test_a_dry_run_files_and_writes_nothing( session, root ):
    client = Client()
    code, _ = run( session, client, argv=[ "--dry-run" ] )
    assert code == 0 and client.created == [] and not ( root / jrc.STATE_PATH.lstrip( "/" ) ).parent.exists()


def summary_of( root ):
    """Read the job summary the run wrote."""
    return json.loads( ( root / "io/jobs/judge-revalidation/job-summary.json" ).read_text() )


def test_the_job_summary_carries_the_arrivals( session, root ):
    run( session, Client() )
    record = summary_of( root )
    assert record[ "job" ] == "judge-revalidation" and record[ "last_attempt" ][ "outcome" ] == "clean"
    assert record[ "last_attempt" ][ "evidence" ] == ( f"new cards since {CUTOFF.isoformat()}: no 1 (0.5 a week), neither 1 (0.5 a week), multiple_choice 1 (0.5 a week), "
                                                       "open_ended 1 (0.5 a week), open_ended_batch 1 (0.5 a week); rows filed: yes_no:no" )


def test_a_first_day_summary_gives_no_weekly_rate( session, root ):
    jrc.main( [], sessions=lambda: contextlib.nullcontext( session ), make_store=lambda: store_of( Client( existing=[ "epic:answer-signal-revalidate-yes-no-no" ] ) ),
              environ={ "LUPIN_DEV_EMAIL": OWNER }, now=CUTOFF + datetime.timedelta( hours=1 ), out=lambda line: None )
    evidence = summary_of( root )[ "last_attempt" ][ "evidence" ]
    assert "neither 1 (no weekly rate yet)" in evidence and evidence.endswith( "rows filed: none" )


def test_the_registry_names_the_summary_the_check_writes():
    from cosa.rest import job_registry
    ( entry, ) = [ job for job in job_registry.load_registry( cu.get_project_root() )[ "jobs" ] if job[ "job" ] == jrc.JOB ]
    assert entry[ "summary_path" ] == "{root}" + os.path.dirname( jrc.STATE_PATH ) + "/" + jrc.jsa.FILE_NAME and entry[ "own_summary" ] is True


def test_a_second_run_files_nothing_while_the_first_holds_the_lock( session, root ):
    client = Client()
    folder = ( root / jrc.STATE_PATH.lstrip( "/" ) ).parent
    inner  = []

    class Overlapping( Client ):
        """Starts a second run in the middle of the first run's look for an existing row."""

        def query_tasks( self, settings, api_key, params ):
            if not inner: inner.append( run( session, client ) )
            return super().query_tasks( settings, api_key, params )

    first = Overlapping()
    code, _ = run( session, first )
    assert code == 0 and len( first.created ) == 1
    ( second_code, lines ), = inner
    assert second_code == 0 and client.created == [] and lines == [ "judge-revalidation: another run holds the lock, so this one exits" ]
    with open( folder / jrc.LOCK_NAME, "a" ) as handle: fcntl.flock( handle, fcntl.LOCK_EX | fcntl.LOCK_NB )   # released at the end


def test_a_failed_filing_exits_1_and_leaves_no_state( session, root ):
    code, lines = run( session, Client( create_ok=False ) )
    assert code == jrc.EXIT_FAILED and "could not file" in lines[ -1 ] and not ( root / jrc.STATE_PATH.lstrip( "/" ) ).exists()
    assert not ( root / "io/jobs/judge-revalidation/job-summary.json" ).exists()          # job_run then records the failure


def test_without_an_owner_account_nothing_is_counted( session, root, monkeypatch ):
    monkeypatch.setattr( jrc.hook_link_tick, "_notify_target", lambda environ: None )
    code, lines = run( session, Client(), environ={} )
    assert code == jrc.EXIT_FAILED and "no owner account" in lines[ 0 ]


# ---- the live collaborators --------------------------------------------------

def test_the_live_session_is_read_only_and_rolled_back( monkeypatch ):
    calls = []

    class Fake:
        def execute( self, statement ): calls.append( str( statement ) )
        def rollback( self ): calls.append( "rollback" )

    from cosa.rest.db import database
    monkeypatch.setattr( database, "get_db", lambda: contextlib.nullcontext( Fake() ) )
    with pytest.raises( KeyError ):
        with jrc.live_sessions(): raise KeyError( "inside" )
    assert calls == [ "SET TRANSACTION READ ONLY", "rollback" ]


def test_the_live_store_is_built_on_the_hooks_client( monkeypatch ):
    from lupin_cli.claude_code.hooks.lib import task_store_client, task_store_settings
    monkeypatch.setattr( task_store_client, "read_api_key", lambda: "k" )
    monkeypatch.setattr( task_store_settings, "load_task_store_settings", lambda: { "api_base_url": "u" } )
    store = jrc.live_store()
    assert type( store ) is jrc.RevalidationStore
    assert ( store.settings, store.api_key, store.client, store.filer_tool ) == ( { "api_base_url": "u" }, "k", task_store_client, jrc.FILER_TOOL )
