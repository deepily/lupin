"""The filing of duplicate rows, with every store write faked."""
import datetime
import hashlib
import json
import pathlib
import re

import pytest

from cosa.rest import task_store_rules as rules
from cosa.utils import secret_drift
from lupin_mcp import duplicate_check_filing as ff

# Lupin's repo context, the three fields the filing reads.
CONTEXT = { "task_project": "lupin", "title_prefix": "[LUPIN]", "accountable_manager": "cheech" }

WINDOW = { "start": "aaa", "end": "bbb", "commits": 1 }


def finding( ident="d-1", name="a1", text="def a1(): pass", session="s-1", others=None ):
    """Ensures: returns one finding in the shape file_findings takes."""
    return { "id": ident, "name": name, "file": f"client/{name}.py", "line": 3, "text": text, "session_id": session, "window": WINDOW,
             "others": others if others is not None else [ { "id": "d-9", "name": "twin", "file": "server/twin.py" } ] }


class Store:
    """A store that keeps rows in memory and can fail the way the real one does."""

    def __init__( self, create=None, query=None ):
        self.rows, self.created, self.probes = {}, [], []
        self.on_create, self.on_query = create, query

    def query( self, key ):
        self.probes.append( key )
        if self.on_query is not None: return self.on_query
        hit = key in self.rows
        return True, 200, { "tasks": [ self.rows[ key ] ] if hit else [], "count": 1 if hit else 0 }

    def create( self, payload ):
        self.created.append( payload )
        if self.on_create is not None: return self.on_create
        self.rows[ payload[ "correlation_key" ] ] = payload
        return True, 201, payload


DAY = datetime.date( 2026, 11, 7 )


def run_once( tmp_path, findings, store, declared="Cheech", roster=( "Cheech", "Tiberius" ) ):
    """Ensures: files the findings in the folder and returns the summary."""
    return ff.file_findings( findings, tmp_path, store, declared, list( roster ), DAY, context=CONTEXT )



def test_the_key_is_the_definition_id_and_text_hash_never_the_day_and_matches_the_epic_pattern():
    key = ff.correlation_key( "d-1", "def a(): pass" )
    assert re.fullmatch( r"epic:[a-z0-9._-]+", key ) and key.startswith( "epic:dupcheck-" ) and len( key ) == len( "epic:dupcheck-" ) + 16
    assert key == ff.correlation_key( "d-1", "def a(): pass" ) and key != ff.correlation_key( "d-2", "def a(): pass" ) and key != ff.correlation_key( "d-1", "def a(): pass  " )
    assert secret_drift.sha256_of( "x" ) == "2d711642b726b04401627ca9fbac32f5c8530fb1903cc4db02258717921a4881"


def test_the_owner_is_the_roster_persona_that_matches_the_configured_manager_whatever_the_case_or_accent():
    got = ff.triage_owner( "María", [ "Tiberius", "maria" ], "lupin" )
    assert got[ "owner" ] == "maria" and "is on the roster" in got[ "note" ]


def test_a_role_label_that_is_not_on_the_roster_is_refused_and_never_falls_to_the_first_roster_persona():
    with pytest.raises( ff.NoTriageOwner, match="not a persona on the lupin manager roster" ): ff.triage_owner( "manager-on-duty", [ "Tiberius", "Cheech" ], "lupin" )


def test_a_run_whose_owner_is_not_on_the_roster_sends_nothing_so_no_row_lands_on_a_seat_of_another_project( tmp_path ):
    store = Store()
    with pytest.raises( ff.NoTriageOwner ): run_once( tmp_path, [ finding() ], store, declared="manager-on-duty", roster=( "Tiberius", "Cheech" ) )
    assert store.created == []


def test_an_empty_roster_fails_loudly_and_a_blank_entry_is_not_a_persona():
    with pytest.raises( ff.NoTriageOwner, match="no manager on the roster" ): ff.triage_owner( "manager-on-duty", [], "lupin" )
    with pytest.raises( ff.NoTriageOwner ): ff.triage_owner( "Cheech", [ "", None ], "lupin" )


def test_the_run_key_is_the_sorted_finding_keys_hashed_so_the_same_set_has_the_same_row_key():
    assert ff.run_key( [ "b", "a" ] ) == ff.run_key( [ "a", "b" ] ) != ff.run_key( [ "a" ] )
    assert re.fullmatch( r"epic:dupcheck-run-[0-9a-f]{16}", ff.run_key( [ "a" ] ) )
    assert ff.run_key( [ "a", "b" ] ) == "epic:dupcheck-run-" + hashlib.sha256( b"a\nb" ).hexdigest()[ :16 ]


def test_the_row_is_p5_with_no_status_filed_by_the_owner_persona_with_no_session_and_the_persona_as_owner_and_accountable():
    f   = finding()
    row = ff.triage_payload( [ f ], { "owner": "cheech", "note": "n" }, DAY, CONTEXT )
    assert row[ "priority" ] == "P5" and "status" not in row and row[ "created_by" ] == "cheech (duplicate-check-daily)" and row[ "item_class" ] == "task"
    assert not re.search( r"[0-9a-f]{8}-[0-9a-f]{4}", row[ "created_by" ] ), "no session id: the store must read the caller as a worker"
    assert row[ "owner_persona" ] == row[ "accountable_manager" ] == "cheech" and row[ "finding_keys" ] == [ ff.correlation_key( "d-1", f[ "text" ] ) ]
    assert row[ "correlation_key" ] == ff.run_key( row[ "finding_keys" ] )


def test_the_title_starts_with_lupin_and_says_the_job_the_day_and_the_question_and_the_body_says_why_and_what_to_do():
    row = ff.triage_payload( [ finding(), finding( "d-2", "b2", "def b2(): pass" ) ], { "owner": "cheech", "note": "n" }, DAY, CONTEXT )
    assert row[ "title" ] == "[LUPIN] Duplicate check 7 Nov: decide whether 2 new function(s) should reuse existing ones" and len( row[ "title" ] ) <= 120
    assert "Why this row exists" in row[ "body" ] and "What to do" in row[ "body" ] and "DUPCHECK-VERDICT" in row[ "body" ] and "Owner: cheech (n)" in row[ "body" ]
    assert "a1 (client/a1.py:3, d-1) repeats: twin in server/twin.py" in row[ "body" ] and "b2 (client/b2.py:3, d-2)" in row[ "body" ] and "aaa..bbb" in row[ "body"]


def test_a_finding_from_a_result_file_carries_its_key_and_needs_no_text():
    f = ff.for_record( finding() )
    assert ff.triage_payload( [ f ], { "owner": "cheech", "note": "n" }, DAY, CONTEXT )[ "finding_keys" ] == [ f[ "correlation_key" ] ]



def test_a_run_with_many_findings_files_one_row_and_a_second_run_and_the_next_days_run_file_none( tmp_path ):
    store = Store()
    many  = [ finding( "d-1", "a1", "def a1(): pass" ), finding( "d-2", "a2", "def a2(): pass" ), finding( "d-3", "a3", "def a3(): pass" ) ]
    first = run_once( tmp_path, many, store )
    assert len( first[ "filed" ] ) == 1 and len( store.created ) == 1, "three findings, one row"
    assert "finding_keys" not in store.created[ 0 ], "the store is sent the payload without the filer's own bookkeeping"
    for _ in range(2):                                                                     # the same day, then the next
        again = run_once( tmp_path, many, store )
        assert again == { "filed": [], "already_filed": [], "queued_for_retry": [], "refused": [], "retired_shape": [], "oversize_body": [] }, "every finding is already on the first row: no row, no probe"
    assert len( store.created ) == 1 and len( store.probes ) == 1
    assert len( ( tmp_path / ff.TRIAGED_FILE ).read_text().splitlines() ) == 3


def test_a_run_with_no_findings_files_no_row_and_asks_for_no_owner( tmp_path ):
    got = ff.file_findings( [], tmp_path, Store(), "x", [], DAY, context=CONTEXT )
    assert got == { "filed": [], "already_filed": [], "queued_for_retry": [], "refused": [], "retired_shape": [], "oversize_body": [] } and not ( tmp_path / ff.TRIAGED_FILE ).exists()


def test_a_run_with_findings_and_an_empty_roster_raises_before_anything_is_sent( tmp_path ):
    store = Store()
    with pytest.raises( ff.NoTriageOwner ): run_once( tmp_path, [ finding() ], store, roster=() )
    assert store.created == [] and store.probes == [] and not ( tmp_path / ff.TRIAGED_FILE ).exists()


def test_the_day_comes_from_the_findings_when_none_is_given_and_a_given_day_wins( tmp_path ):
    store = Store()
    ff.file_findings( [ { **finding(), "day": "2026-09-30" } ], tmp_path, store, "Cheech", [ "Cheech" ], context=CONTEXT )
    assert store.created[ 0 ][ "title" ].startswith( "[LUPIN] Duplicate check 30 Sep:" )
    other = Store()
    ff.file_findings( [ { **finding( "d-2", "b2", "def b2(): pass" ), "day": "2026-09-30" } ], tmp_path, other, "Cheech", [ "Cheech" ], datetime.date( 2026, 1, 2 ), context=CONTEXT )
    assert other.created[ 0 ][ "title" ].startswith( "[LUPIN] Duplicate check 2 Jan:" )


def test_the_default_day_is_today_and_the_row_is_owned_by_the_roster_persona( tmp_path ):
    store = Store()
    ff.file_findings( [ finding() ], tmp_path, store, "Cheech", [ "Cheech" ], context=CONTEXT )
    row = store.created[ 0 ]
    assert row[ "owner_persona" ] == "cheech" and f"{datetime.date.today().day} {datetime.date.today().strftime( '%b' )}" in row[ "title" ]


def test_only_the_findings_not_yet_on_a_row_go_on_the_next_runs_row( tmp_path ):
    store = Store()
    run_once( tmp_path, [ finding() ], store )
    got = run_once( tmp_path, [ finding(), finding( "d-2", "b2", "def b2(): pass" ) ], store )
    assert len( got[ "filed" ] ) == 1 and len( store.created ) == 2 and store.created[ 1 ][ "title" ].count( "1 new function" ) == 1 and "b2" in store.created[ 1 ][ "body" ] and "a1" not in store.created[ 1 ][ "body" ].split( "\n\n", 1 )[ 1 ]


def test_a_changed_text_is_a_new_finding_and_goes_on_a_new_row( tmp_path ):
    store = Store()
    run_once( tmp_path, [ finding() ], store )
    run_once( tmp_path, [ finding( text="def a1(): return 2" ) ], store )
    assert len( store.created ) == 2


def test_a_row_the_store_already_holds_is_recorded_as_triaged_so_its_findings_are_not_listed_again( tmp_path ):
    store = Store()
    run_once( tmp_path, [ finding() ], store )
    ( tmp_path / ff.TRIAGED_FILE ).unlink()                                                # a lost triaged file: the row is still in the store
    got = run_once( tmp_path, [ finding() ], store )
    assert len( got[ "already_filed" ] ) == 1 and len( store.created ) == 1 and len( ( tmp_path / ff.TRIAGED_FILE ).read_text().splitlines() ) == 1


def test_a_transport_failure_is_spooled_and_the_next_run_files_it_first_and_clears_the_spool( tmp_path ):
    down  = Store( create=( False, None, { "error": "refused" } ) )
    first = run_once( tmp_path, [ finding() ], down )
    assert len( first[ "queued_for_retry" ] ) == 1 and len( ff.read_pending( tmp_path ) ) == 1
    up    = Store()
    later = run_once( tmp_path, [ finding( "d-2", "b2", "def b2(): pass" ) ], up )
    first_key = ff.run_key( [ ff.correlation_key( "d-1", "def a1(): pass" ) ] )
    assert [ k[ "key" ] for k in later[ "filed" ] ] == [ first_key, ff.run_key( [ ff.correlation_key( "d-2", "def b2(): pass" ) ] ) ], "the spooled row goes first"
    assert not ( tmp_path / ff.PENDING_FILE ).exists() and len( ( tmp_path / ff.TRIAGED_FILE ).read_text().splitlines() ) == 2, "both rows' findings are triaged once filed"


def test_a_failed_probe_queues_the_row_without_creating_one_so_a_row_is_never_filed_twice( tmp_path ):
    store = Store( query=( False, None, { "error": "refused" } ) )
    got   = run_once( tmp_path, [ finding() ], store )
    assert len( got[ "queued_for_retry" ] ) == 1 and store.created == [ ]


def store_422( detail ):
    """
    Ensures: returns the body of a real 422 raised as the task router raises it.

    A minimal FastAPI app raises HTTPException( 422, detail ) exactly as routers/tasks.py does, and FastAPI
    serialises it. The body is read back from the response, never written by hand.
    """
    from fastapi import FastAPI, HTTPException
    from fastapi.testclient import TestClient
    app = FastAPI()

    @app.post( "/create" )
    def create():
        """Ensures: raises the 422 the router raises."""
        raise HTTPException( status_code=422, detail=detail )

    reply = TestClient( app ).post( "/create" )
    assert reply.status_code == 422
    return reply.json()


def gated_text():
    """Ensures: returns the refusal text the store's ratio gate gives."""
    return rules.ratio_gate_advisory( 377, 314, allow_below=1.20 )


def test_the_real_gated_422_body_carries_the_phrase_under_detail_as_the_live_result_file_shows():
    body = store_422( gated_text() )
    assert list( body ) == [ "detail" ] and str( body ).startswith( "{'detail': 'New tickets are gated: in the last window THE FLEET created 377 and closed 314" )


def test_a_gated_422_in_the_real_body_shape_keeps_the_row_for_the_next_run( tmp_path ):
    gated = Store( create=( False, 422, store_422( gated_text() ) ) )
    got   = run_once( tmp_path, [ finding() ], gated )
    assert len( got[ "queued_for_retry" ] ) == 1 and got[ "queued_for_retry" ][ 0 ][ "status" ] == 422 and got[ "refused" ] == [ ] and len( ff.read_pending( tmp_path ) ) == 1
    again = run_once( tmp_path, [ finding() ], Store() )
    assert len( again[ "filed" ] ) == 1 and not ( tmp_path / ff.PENDING_FILE ).exists()


def test_a_gated_422_the_client_wrapped_under_error_keeps_the_row_for_the_next_run( tmp_path ):
    gated = Store( create=( False, 422, { "error": f"{ff.GATED_PHRASE}: in the last window the fleet created 9 and closed 0." } ) )
    got   = run_once( tmp_path, [ finding() ], gated )
    assert len( got[ "queued_for_retry" ] ) == 1 and got[ "refused" ] == [ ] and len( ff.read_pending( tmp_path ) ) == 1


@pytest.mark.parametrize( "detail", [ { "errors": [ "owner_persona is not a persona" ] }, "a title is required", "Rows are gated by something else" ] )
def test_any_other_422_in_the_real_body_shape_is_refused_and_not_retried( tmp_path, detail ):
    got = run_once( tmp_path, [ finding() ], Store( create=( False, 422, store_422( detail ) ) ) )
    assert len( got[ "refused" ] ) == 1 and got[ "queued_for_retry" ] == [ ] and not ( tmp_path / ff.PENDING_FILE ).exists()


@pytest.mark.parametrize( "body, expected", [ ( { "detail": f"{ff.GATED_PHRASE}: x" }, True ), ( { "error": f"{ff.GATED_PHRASE}: x" }, True ), ( { "detail": [ f"{ff.GATED_PHRASE}: x" ] }, True ),
                                              ( { "detail": { "errors": [ "other" ] } }, False ), ( { "detail": [ "other" ] }, False ), ( { }, False ) ] )
def test_gated_reads_the_text_of_detail_or_error_whatever_its_shape( body, expected ):
    assert ff.gated( body ) is expected


def test_the_phrase_under_any_other_status_is_refused_not_queued( tmp_path ):
    got = run_once( tmp_path, [ finding() ], Store( create=( False, 403, { "detail": f"{ff.GATED_PHRASE}: a worker may not." } ) ) )
    assert len( got[ "refused" ] ) == 1 and got[ "queued_for_retry" ] == [ ]


def test_the_store_ratio_gate_still_opens_its_refusal_with_the_phrase_the_filing_looks_for():
    assert rules.ratio_gate_advisory( 9, 0, allow_below=1.0 ).startswith( ff.GATED_PHRASE )
    assert rules.ratio_gate_advisory( 20, 2, allow_below=1.0 ).startswith( ff.GATED_PHRASE )


@pytest.mark.parametrize( "status, body", [ ( 403, { "error": "a worker files P5" } ), ( 500, { "error": "boom" } ), ( 422, { "error": "some other rule" } ) ] )
def test_any_other_verdict_is_recorded_as_refused_and_not_retried( tmp_path, status, body ):
    got = run_once( tmp_path, [ finding() ], Store( create=( False, status, body ) ) )
    assert got[ "refused" ][ 0 ][ "status" ] == status and body[ "error" ] in got[ "refused" ][ 0 ][ "detail" ] and not ( tmp_path / ff.PENDING_FILE ).exists()


def test_a_finding_already_in_the_spool_is_not_spooled_twice( tmp_path ):
    down = Store( create=( False, None, { "error": "x" } ) )
    run_once( tmp_path, [ finding() ], down )
    run_once( tmp_path, [ finding() ], down )
    assert len( ff.read_pending( tmp_path ) ) == 1 and len( down.created ) == 2, "one retry of the spooled row each run, the finding is not added again"
    assert not ( tmp_path / ff.TRIAGED_FILE ).exists(), "a queued row triages nothing"


def test_a_spooled_row_in_the_retired_one_row_per_definition_shape_is_never_sent_and_stays_in_the_spool( tmp_path ):
    old = { "item_class": "task", "title": "Duplicate: a in b repeats 1 existing definition(s)", "project": "lupin", "correlation_key": "epic:dupcheck-0123456789abcdef", "priority": "P5",
            "owner_persona": "manager-on-duty" }
    ff.write_pending( tmp_path, [ old ] )
    store = Store()
    got   = run_once( tmp_path, [], store )
    assert got[ ff.RETIRED ] == [ { "key": old[ "correlation_key" ], "owner": "manager-on-duty" } ] and store.created == [] and store.probes == []
    assert got[ ff.FILED ] == [] and ff.read_pending( tmp_path ) == [ old ] and ff.read_triaged( tmp_path ) == set()


def test_a_retired_shape_row_does_not_stop_the_current_shape_row_beside_it_from_filing( tmp_path ):
    old  = { "item_class": "task", "title": "t", "project": "lupin", "correlation_key": "epic:dupcheck-0123456789abcdef", "priority": "P5", "owner_persona": "manager-on-duty" }
    good = { "item_class": "task", "title": "t", "project": "lupin", "correlation_key": "epic:dupcheck-run-1", "priority": "P5", "owner_persona": "cheech", "body": "b", "finding_keys": [ "k1" ] }
    ff.write_pending( tmp_path, [ old, good ] )
    store = Store()
    got   = run_once( tmp_path, [], store )
    assert [ k[ "key" ] for k in got[ ff.FILED ] ] == [ "epic:dupcheck-run-1" ] and [ k[ "key" ] for k in got[ ff.RETIRED ] ] == [ old[ "correlation_key" ] ]
    assert [ p[ "correlation_key" ] for p in store.created ] == [ "epic:dupcheck-run-1" ] and ff.read_pending( tmp_path ) == [ old ] and ff.read_triaged( tmp_path ) == { "k1" }


def test_a_spool_with_nothing_retired_reports_an_empty_retired_list( tmp_path ):
    assert run_once( tmp_path, [ finding() ], Store() )[ ff.RETIRED ] == []


def test_the_spool_helpers_write_one_line_a_payload_and_remove_the_file_when_empty( tmp_path ):
    ff.write_pending( tmp_path / "sub", [ { "a": 1 }, { "b": 2 } ] )
    assert ff.read_pending( tmp_path / "sub" ) == [ { "a": 1 }, { "b": 2 } ]
    ff.write_pending( tmp_path / "sub", [ ] )
    assert ff.read_pending( tmp_path / "sub" ) == [ ] and not ( tmp_path / "sub" / ff.PENDING_FILE ).exists()
    ff.write_pending( tmp_path / "none", [ ] )


def test_the_live_store_calls_the_hooks_client_with_the_settings_and_key_it_was_given_or_reads( monkeypatch ):
    from lupin_cli.claude_code.hooks.lib import task_store_client as client, task_store_settings
    seen = []
    monkeypatch.setattr( task_store_settings, "load_task_store_settings", lambda: { "api_base_url": "http://x" } )
    monkeypatch.setattr( client, "read_api_key", lambda: "key-read" )
    monkeypatch.setattr( client, "query_by_correlation_key", lambda s, k, key, every_state=False: seen.append( ( "query", s, k, key, every_state ) ) or ( True, 200, { "count": 0 } ) )
    monkeypatch.setattr( client, "create_task", lambda s, k, p: seen.append( ( "create", s, k, p ) ) or ( True, 201, { } ) )
    live = ff.LiveStore()
    live.query( "epic:dupcheck-x" )
    live.create( { "title": "t" } )
    assert seen == [ ( "query", { "api_base_url": "http://x" }, "key-read", "epic:dupcheck-x", True ), ( "create", { "api_base_url": "http://x" }, "key-read", { "title": "t" } ) ]
    given = ff.LiveStore( settings={ "api_base_url": "http://y" }, api_key="given" )
    assert given.settings == { "api_base_url": "http://y" } and given.api_key == "given"


class HeldRowClient:
    """
    A task-store client whose creates are held rows, as the real store's are.

    Like the store, a plain read withholds a held row and a read for every state returns it.
    """

    def __init__( self ):
        self.held = { }

    def query_by_correlation_key( self, settings, api_key, key, every_state=False ):
        rows = [ self.held[ key ] ] if every_state and key in self.held else [ ]
        return True, 200, { "tasks": rows, "count": len( rows ) }

    def create_task( self, settings, api_key, payload ):
        self.held[ payload[ "correlation_key" ] ] = { **payload, "status": "not_approved" }
        return True, 201, self.held[ payload[ "correlation_key" ] ]


def test_a_second_run_over_a_held_row_files_none_and_a_lost_triaged_file_reads_the_held_row_as_already_filed( tmp_path ):
    live = ff.LiveStore( settings={ "api_base_url": "http://x" }, api_key="k" )
    live.client = HeldRowClient()
    two    = [ finding( "d-1", "a1", "def a1(): pass" ), finding( "d-2", "a2", "def a2(): pass" ) ]
    first  = run_once( tmp_path, two, live )
    second = run_once( tmp_path, two, live )
    assert len( first[ "filed" ] ) == 1 and second[ "filed" ] == [] and second[ "already_filed" ] == [] and len( live.client.held ) == 1
    ( tmp_path / ff.TRIAGED_FILE ).unlink()
    third  = run_once( tmp_path, two, live )
    assert third[ "filed" ] == [] and len( third[ "already_filed" ] ) == 1 and len( live.client.held ) == 1, "the every-state read sees the held row"


def test_a_plain_read_of_held_rows_sees_nothing_which_is_the_defect_the_every_state_read_removes():
    client = HeldRowClient()
    client.create_task( None, None, { "correlation_key": "epic:dupcheck-x" } )
    assert client.query_by_correlation_key( None, None, "epic:dupcheck-x" )[ 2 ][ "count" ] == 0
    assert client.query_by_correlation_key( None, None, "epic:dupcheck-x", every_state=True )[ 2 ][ "count" ] == 1


@pytest.mark.parametrize( "answer", [ ( False, None, { "error": "refused" } ), ( False, 500, { "detail": "boom" } ), ( False, 401, { "detail": "no key" } ) ] )
def test_a_probe_that_did_not_answer_ok_queues_the_row_and_creates_nothing( tmp_path, answer ):
    store = Store( query=answer )
    got   = run_once( tmp_path, [ finding() ], store )
    assert len( got[ "queued_for_retry" ] ) == 1 and got[ "queued_for_retry" ][ 0 ][ "status" ] == answer[ 1 ] and store.created == [ ]


def test_the_key_is_pinned_to_a_literal_so_a_change_of_its_recipe_cannot_slip_by():
    assert ff.correlation_key( "abc123", "def f(): pass" ) == "epic:dupcheck-c58ddd83a49e5bba", "sha256 of id, a colon and the text's sha256, first 16 hex digits"


def test_the_live_store_amends_a_row_with_the_line_as_the_note_through_the_hooks_client():
    seen = [ ]

    class Client:
        def amend_task( self, settings, api_key, item_id, payload ):
            seen.append( ( settings, api_key, item_id, payload ) )
            return True, 200, { "item": { } }

    live        = ff.LiveStore( settings={ "api_base_url": "http://x" }, api_key="k" )
    live.client = Client()
    assert live.amend( "row-1", "a note" ) == ( True, 200, { "item": { } } )
    assert seen == [ ( { "api_base_url": "http://x" }, "k", "row-1", { "note": "a note", "reason": ff.AMEND_REASON, "authority": "standing" } ) ]


def many_findings( n ):
    """Ensures: returns n findings with distinct ids, names and keys."""
    return [ finding( f"d-{i}", f"f{i}", f"def f{i}(): pass" ) for i in range( n ) ]


def test_a_row_names_the_first_two_hundred_findings_counts_the_rest_and_keeps_every_key():
    found = [ { **f, "run_file": "2026-11-06-190659-hand.json" } for f in many_findings( ff.LIST_LIMIT + 7 ) ]
    row   = ff.triage_payload( found, { "owner": "cheech", "note": "n" }, DAY, CONTEXT )
    listed = [ l for l in row[ "body" ].splitlines() if l.startswith( "- f" ) ]
    assert len( listed ) == ff.LIST_LIMIT and listed[ -1 ].startswith( f"- f{ff.LIST_LIMIT - 1} (" ) and f"f{ff.LIST_LIMIT} (" not in row[ "body" ]
    assert row[ "body" ].splitlines()[ -1 ] == "- and 7 more in 2026-11-06-190659-hand.json" and f"decide whether {ff.LIST_LIMIT + 7} new function(s)" in row[ "title" ]
    assert len( row[ "finding_keys" ] ) == ff.LIST_LIMIT + 7 and row[ "correlation_key" ] == ff.run_key( row[ "finding_keys" ] )


def test_exactly_the_limit_lists_every_finding_and_names_no_more_and_a_missing_file_name_reads_the_result_file():
    exact = ff.triage_payload( many_findings( ff.LIST_LIMIT ), { "owner": "cheech", "note": "n" }, DAY, CONTEXT )
    assert "more in" not in exact[ "body" ] and len( [ l for l in exact[ "body" ].splitlines() if l.startswith( "- f" ) ] ) == ff.LIST_LIMIT
    over = ff.triage_payload( many_findings( ff.LIST_LIMIT + 1 ), { "owner": "cheech", "note": "n" }, DAY, CONTEXT )
    assert over[ "body" ].splitlines()[ -1 ] == "- and 1 more in the result file"


def test_every_key_of_a_long_row_is_triaged_once_it_is_filed_so_the_unlisted_ones_are_not_filed_again( tmp_path ):
    store = Store()
    found = many_findings( ff.LIST_LIMIT + 3 )
    run_once( tmp_path, found, store )
    assert len( ( tmp_path / ff.TRIAGED_FILE ).read_text().splitlines() ) == ff.LIST_LIMIT + 3
    assert run_once( tmp_path, found, store ) == { "filed": [], "already_filed": [], "queued_for_retry": [], "refused": [], "retired_shape": [], "oversize_body": [] }


def test_one_finding_past_the_limit_lists_the_limit_and_counts_exactly_one_more():
    found = [ { **f, "run_file": "r.json" } for f in many_findings( ff.LIST_LIMIT + 1 ) ]
    row   = ff.triage_payload( found, { "owner": "cheech", "note": "n" }, DAY, CONTEXT )
    listed = [ l for l in row[ "body" ].splitlines() if l.startswith( "- f" ) ]
    assert len( listed ) == 200 and ff.LIST_LIMIT == 200 and row[ "body" ].splitlines()[ -1 ] == "- and 1 more in r.json" and f"f{ff.LIST_LIMIT} (" not in row[ "body" ]
    assert len( row[ "finding_keys" ] ) == 201


def test_the_spool_is_written_by_temporary_file_and_rename_so_a_reader_never_sees_half( tmp_path, monkeypatch ):
    seen = [ ]
    real = ff.lq.os.replace
    monkeypatch.setattr( ff.lq.os, "replace", lambda src, dst: seen.append( ( src, dst, pathlib.Path( src ).read_text( encoding="utf-8" ) ) ) or real( src, dst ) )
    ff.write_pending( tmp_path, [ { "a": 1 } ] )
    target = str( tmp_path / ff.PENDING_FILE )
    assert seen == [ ( target + ".tmp", target, '{"a": 1}\n' ) ]
    assert not ( tmp_path / ( ff.PENDING_FILE + ".tmp" ) ).exists() and ff.read_pending( tmp_path ) == [ { "a": 1 } ]


def test_a_body_within_the_limit_is_unchanged_and_one_over_it_is_cut_at_a_line_and_says_how_much_went():
    assert ff.fit_body( "a\nb", 3 ) == "a\nb" and ff.fit_body( "", 3 ) == ""
    body = "\n".join( f"- line {i:03d}" for i in range( 50 ) )
    cut  = ff.fit_body( body, 300 )
    assert len( cut ) <= 300 and cut.startswith( "- line 000\n" ) and "characters left out" in cut.splitlines()[ -1 ]
    kept = cut.splitlines()[ :-1 ]
    assert kept == body.splitlines()[ :len( kept ) ] and f"- body cut: {len( body ) - len( chr( 10 ).join( kept ) )} characters left out" in cut


def test_a_body_with_no_line_break_in_the_room_is_cut_by_characters():
    cut = ff.fit_body( "x" * 500, 200 )
    assert len( cut ) <= 200 and cut.startswith( "xxx" ) and "characters left out" in cut


def test_a_row_listing_two_hundred_findings_with_forty_twins_each_fits_the_limit_and_keeps_every_key():
    twins = [ { "id": f"d-t{i}", "name": f"twin_{i}", "file": f"server/area/twin_{i}.py" } for i in range( 40 ) ]
    found = [ finding( f"d-{i}", f"f{i}", f"def f{i}(): pass", others=twins ) for i in range( 936 ) ]
    row   = ff.triage_payload( found, { "owner": "cheech", "note": "n" }, DAY, CONTEXT )
    line  = [ l for l in row[ "body" ].splitlines() if l.startswith( "- f0 (" ) ][ 0 ]
    assert line.count( " in server/" ) == ff.OTHERS_LIMIT and line.endswith( f"; and {40 - ff.OTHERS_LIMIT} more" )
    sent  = ff.fit_body( row[ "body" ] )
    assert len( row[ "body" ] ) > ff.BODY_LIMIT >= len( sent ) and len( row[ "finding_keys" ] ) == 936


def test_a_row_without_a_body_is_sent_as_it_is():
    store = Store()
    ff.send_row( { "correlation_key": "epic:dupcheck-x", "body": None }, store )
    ff.send_row( { "correlation_key": "epic:dupcheck-y" }, store )
    assert [ p.get( "body", "absent" ) for p in store.created ] == [ None, "absent" ]


def test_a_queued_outcome_keeps_the_stores_answer_as_detail_so_the_cause_is_on_record():
    gated_body = store_422( gated_text() )
    got = ff.send_row( { "correlation_key": "epic:dupcheck-x", "body": "b" }, Store( create=( False, 422, gated_body ) ) )
    assert got[ "outcome" ] == ff.QUEUED and ff.GATED_PHRASE in got[ "detail" ] and len( got[ "detail" ] ) <= ff.DETAIL_LIMIT
    probe = ff.send_row( { "correlation_key": "epic:dupcheck-x", "body": "b" }, Store( query=( False, 503, { "error": "down" } ) ) )
    assert probe == { "outcome": ff.QUEUED, "status": 503, "detail": "{'error': 'down'}" }


def wide_findings( n ):
    """Ensures: returns n findings that each repeat five twins, with long lines."""
    twins = [ { "id": f"d-t{i}", "name": f"twin_{i}", "file": f"server/area/twin_{i}.py" } for i in range( 5 ) ]
    return [ finding( f"d-{i:04d}", f"function_number_{i}", f"def function_number_{i}(): pass", others=twins ) for i in range( n ) ]


def test_320_findings_go_in_several_rows_each_under_the_cap_and_every_finding_is_in_exactly_one( tmp_path ):
    found = wide_findings( 320 )
    store = Store()
    got   = run_once( tmp_path, found, store )
    assert len( store.created ) == len( got[ ff.FILED ] ) and len( store.created ) > 1
    assert all( len( p[ "body" ] ) <= ff.BODY_LIMIT and "body cut" not in p[ "body" ] for p in store.created ), "no row was cut"
    for f in found: assert sum( 1 for p in store.created if f"({f['file']}:{f['line']}, {f['id']})" in p[ "body" ] ) == 1, f"{f['id']} is in exactly one row"
    assert [ p[ "title" ].rsplit( " (part ", 1 )[ 1 ] for p in store.created ] == [ f"{n} of {len( store.created )})" for n in range( 1, len( store.created ) + 1 ) ]
    assert len( { p[ "correlation_key" ] for p in store.created } ) == len( store.created )
    triaged = ff.read_triaged( tmp_path )
    assert triaged == { ff.correlation_key( f[ "id" ], f[ "text" ] ) for f in found }, "all marked, because all are named in a filed row"


def test_a_row_the_gate_refused_leaves_its_findings_unmarked_and_in_the_spool_while_the_filed_rows_findings_are_marked( tmp_path ):
    class GateOpensOnce( Store ):
        """Ensures: takes the first create and answers the next ones with the real gated 422."""
        def create( self, payload ):
            if self.created: return False, 422, store_422( gated_text() )
            return super().create( payload )

    found = wide_findings( 320 )
    store = GateOpensOnce()
    got   = run_once( tmp_path, found, store )
    first = ff.correlation_key( found[ 0 ][ "id" ], found[ 0 ][ "text" ] )
    last  = ff.correlation_key( found[ -1 ][ "id" ], found[ -1 ][ "text" ] )
    rows  = len( ff.triage_payloads( found, { "owner": "cheech", "note": "n" }, DAY, CONTEXT ) )
    assert rows > 1 and len( got[ ff.FILED ] ) == 1 and len( got[ ff.QUEUED ] ) == rows - 1 and len( ff.read_pending( tmp_path ) ) == rows - 1
    spooled = ff.read_pending( tmp_path )
    kept    = ff.read_triaged( tmp_path )
    assert first in kept and last not in kept, "a finding is marked only when a filed row names it"
    assert last in { k for p in spooled for k in p[ "finding_keys" ] } and not ( kept & { k for p in spooled for k in p[ "finding_keys" ] } )


def test_one_finding_whose_line_alone_passes_the_cap_has_its_own_row_and_is_cut_there( tmp_path ):
    huge  = finding( "d-huge", "h", "def h(): pass", others=[ { "id": f"d-t{i}", "name": "n" * 400, "file": "f" * 400 } for i in range( ff.OTHERS_LIMIT ) ] )
    huge[ "name" ] = "x" * ( ff.BODY_LIMIT + 10 )
    store = Store()
    run_once( tmp_path, [ finding( "d-a", "a", "def a(): pass" ), huge, finding( "d-b", "b", "def b(): pass" ) ], store )
    assert len( store.created ) == 3 and all( len( p[ "body" ] ) <= ff.BODY_LIMIT for p in store.created ) and "body cut" in store.created[ 1 ][ "body" ]


def test_a_single_row_has_no_part_suffix_and_the_split_keeps_the_findings_order():
    rows = ff.triage_payloads( wide_findings( 3 ), { "owner": "cheech", "note": "n" }, DAY, CONTEXT )
    assert len( rows ) == 1 and "(part" not in rows[ 0 ][ "title" ]
    many = ff.triage_payloads( wide_findings( 320 ), { "owner": "cheech", "note": "n" }, DAY, CONTEXT )
    keys = [ k for r in many for k in r[ "finding_keys" ] ]
    assert keys == [ ff.correlation_key( f[ "id" ], f[ "text" ] ) for f in wide_findings( 320 ) ]


def test_201_short_findings_make_two_rows_of_200_and_1_so_the_per_row_limit_is_watched( tmp_path ):
    found = [ finding( f"d-{i:04d}", f"f{i}", f"def f{i}(): pass", others=[ { "id": "d-t", "name": "t", "file": "t.py" } ] ) for i in range( ff.LIST_LIMIT + 1 ) ]
    store = Store()
    run_once( tmp_path, found, store )
    sizes = [ len( [ l for l in p[ "body" ].splitlines() if l.startswith( "- f" ) ] ) for p in store.created ]
    assert all( len( p[ "body" ] ) < ff.BODY_LIMIT for p in store.created ), "the body cap was not what split them"
    assert sizes == [ ff.LIST_LIMIT, 1 ] and not any( "more in" in p[ "body" ] for p in store.created ) and len( ff.read_triaged( tmp_path ) ) == ff.LIST_LIMIT + 1


def test_a_spooled_row_over_the_cap_is_not_sent_and_marks_nothing_and_a_run_given_its_findings_files_them_in_rows_under_it( tmp_path ):
    found = wide_findings( 320 )
    keys  = [ ff.correlation_key( f[ "id" ], f[ "text" ] ) for f in found ]
    big   = { "item_class": "task", "title": "t", "project": "lupin", "created_by": "cheech (duplicate-check-daily)", "owner_persona": "cheech", "accountable_manager": "cheech",
              "priority": "P5", "correlation_key": "epic:dupcheck-run-old", "body": "x" * ( ff.BODY_LIMIT + 1 ), "finding_keys": keys }
    ff.write_pending( tmp_path, [ big ] )
    store = Store()
    got   = run_once( tmp_path, [], store )
    assert got[ ff.OVERSIZE ] == [ { "key": "epic:dupcheck-run-old", "characters": ff.BODY_LIMIT + 1, "findings": 320 } ] and store.created == [] and ff.read_triaged( tmp_path ) == set()
    assert ff.read_pending( tmp_path ) == [ big ], "kept for a person to remove"
    again = run_once( tmp_path, found, store )
    assert len( again[ ff.FILED ] ) > 1 and all( len( p[ "body" ] ) <= ff.BODY_LIMIT and "body cut" not in p[ "body" ] for p in store.created )
    assert ff.read_triaged( tmp_path ) == set( keys ) and ff.read_pending( tmp_path ) == [ big ]
    exact = { **big, "correlation_key": "epic:dupcheck-run-exact", "body": "y" * ff.BODY_LIMIT }
    ff.write_pending( tmp_path, [ exact ] )
    assert run_once( tmp_path, [], Store() )[ ff.OVERSIZE ] == [], "a body exactly at the limit is sent"


def test_the_configured_triage_owner_is_on_the_rosters_the_cron_jobs_and_the_servers_read():
    import configparser
    root = pathlib.Path( __file__ ).resolve().parents[ 3 ]
    ini  = configparser.RawConfigParser( inline_comment_prefixes=None )
    ini.read( root / "src/conf/lupin-app.ini", encoding="utf-8" )
    owners = [ v for s in ini.sections() for k, v in ini.items( s ) if k == "external repo lupin triage owner" ]
    assert len( owners ) == 1 and owners[ 0 ].strip(), "the INI names exactly one triage owner for Lupin"
    registry = json.loads( ( root / "src/conf/job-registry.json" ).read_text( encoding="utf-8" ) )[ "defaults" ][ "run_env" ][ "COSA_VOICE_MANAGERS__LUPIN" ]
    roster   = [ n.strip() for n in registry.split( "," ) ]
    assert ff.triage_owner( owners[ 0 ].strip(), roster, "lupin" )[ "owner" ] == "cheech", f"the registry roster {roster!r} must hold the INI's triage owner or every cron run refuses"
    assert "Tiberius" not in roster, "Tiberius is a lupin-mobile seat, not a lupin manager"


def test_a_row_carries_one_judge_line_for_each_model_that_ruled_on_its_findings_and_none_when_no_finding_names_one():
    owner = { "owner": "cheech", "note": "n" }
    one   = ff.triage_payload( [ { **finding(), "judge_model": "claude-opus-5-5" }, { **finding( "d-2", "b2", "def b2(): pass" ), "judge_model": "claude-opus-5-5" } ], owner, DAY, CONTEXT )[ "body" ]
    assert one.count( "judge: claude-opus-5-5\n" ) == 1 and one.index( "judge: claude-opus-5-5" ) < one.index( "- a1 (" ) and one.index( "judge:" ) > one.index( "Correlation:" )
    mixed = ff.triage_payload( [ { **finding(), "judge_model": "claude-opus-5-5" }, { **finding( "d-2", "b2", "def b2(): pass" ), "judge_model": "claude-fable-5-1" } ], owner, DAY, CONTEXT )[ "body" ]
    assert mixed.index( "judge: claude-fable-5-1" ) < mixed.index( "judge: claude-opus-5-5" )
    assert "judge:" not in ff.triage_payload( [ finding() ], owner, DAY, CONTEXT )[ "body" ]


SCRATCH = { "task_project": "scratch-app", "title_prefix": "[SCRATCH]", "accountable_manager": "Sam" }


def test_another_repos_row_takes_its_project_title_manager_and_key_prefix_from_the_context( tmp_path ):
    store = Store()
    out   = ff.file_findings( [ finding() ], tmp_path, store, "Sam", [ "Sam" ], DAY, context=SCRATCH, prefix="epic:dupcheck-scratch-app-" )
    row   = store.created[ 0 ]
    assert ( row[ "project" ], row[ "owner_persona" ], row[ "accountable_manager" ] ) == ( "scratch-app", "sam", "sam" )
    assert row[ "title" ].startswith( "[SCRATCH] Duplicate check 7 Nov:" )
    assert row[ "correlation_key" ].startswith( "epic:dupcheck-scratch-app-run-" ) and out[ ff.FILED ][ 0 ][ "key" ] == row[ "correlation_key" ]
    assert ff.read_triaged( tmp_path ) == { ff.correlation_key( "d-1", "def a1(): pass", "epic:dupcheck-scratch-app-" ) }


def test_a_finding_kept_in_a_result_file_carries_the_rows_key_prefix():
    assert ff.for_record( finding(), "epic:dupcheck-x-" )[ "correlation_key" ].startswith( "epic:dupcheck-x-" )
    assert ff.for_record( finding() )[ "correlation_key" ].startswith( ff.KEY_PREFIX )


def test_a_refused_owner_names_the_repos_own_roster_and_key():
    with pytest.raises( ff.NoTriageOwner, match="scratch-app manager roster.*'external repo scratch-app triage owner'" ):
        ff.triage_owner( "cheech", [ "Sam" ], "scratch-app" )


def test_the_accountable_manager_is_the_contexts_and_not_the_triage_owner():
    row = ff.triage_payload( [ finding() ], { "owner": "sam", "note": "n" }, DAY, { **CONTEXT, "accountable_manager": "Robin" } )
    assert ( row[ "owner_persona" ], row[ "accountable_manager" ] ) == ( "sam", "robin" )
