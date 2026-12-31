"""
The stale reuse vector set row: it mints queued and the job that files it drops it.

Rick ruled on 11 Dec 2026 that this one condition row goes straight onto the board, because it closes
itself. The door tests drive the real HTTP routes with the repository faked.

Venue: :7999-eligible. No database, network or model is touched.
"""
import ast
import datetime
import inspect
import json
import pathlib
import uuid

import pytest

import cosa.utils.util as cu
from cosa.config.configuration_manager import ConfigurationManager
from cosa.repo import code_health_settings as chs
from cosa.repo.symindex import librarian_queue as lq
from cosa.repo.symindex import librarian_tick as lt
from cosa.repo.symindex import vector_refresh as vr
from cosa.repo.symindex import vector_status as vs
from cosa.rest import task_approval_settings as approval
from cosa.rest.task_store_rules import NOT_APPROVED_STATUS, filer_created_by

from test_the_operator_skips_the_ratio_gate_at_the_create_door import (
    _client, _create, _item, repo, settings, manager_bridge,
)
from test_vector_status import NOON, FakeLibrarian, put_set, run_check, utc, world, written, NEW_HEAD

TITLE   = vs.STALE_TITLE
FILER   = "cheech (wiki-librarian tick)"
LISTED  = [ TITLE, "[LUPIN-MOBILE] reuse vector set is stale", "[UHW] reuse vector set is stale" ]


# ── Librarian.close_resolved ────────────────────────────────────────────────


class Store:
    def __init__( self, rows=(), ok=True ):
        self.rows    = list( rows )
        self.ok      = ok
        self.dropped = []

    def query( self, key ):
        return True, 200, { "tasks": self.rows }

    def drop( self, row_id, reason ):
        self.dropped.append( ( row_id, reason ) )
        return self.ok, 200 if self.ok else 403, { }


def librarian( tmp_path, store ):
    lines = [ ]
    return lq.Librarian( store, str( tmp_path / "pending.jsonl" ), lines.append ), lines


def test_an_open_row_is_dropped_with_the_reason( tmp_path ):
    store  = Store( [ { "id": "r1", "title": TITLE, "status": "queued" }, { "id": "r2", "title": "other", "status": "queued" } ] )
    lib, _ = librarian( tmp_path, store )
    assert lib.close_resolved( TITLE, "resolved: x" ) == "closed"
    assert store.dropped == [ ( "r1", "resolved: x" ) ]


def test_no_open_row_answers_absent( tmp_path ):
    store  = Store()
    lib, _ = librarian( tmp_path, store )
    assert lib.close_resolved( TITLE, "resolved: x" ) == "absent" and store.dropped == [ ]


@pytest.mark.parametrize( "status", [ "not_approved", "parked" ] )
def test_a_row_a_person_decides_is_left_alone( tmp_path, status ):
    store      = Store( [ { "id": "r1", "title": TITLE, "status": status } ] )
    lib, lines = librarian( tmp_path, store )
    assert lib.close_resolved( TITLE, "resolved: x" ) == "held" and store.dropped == [ ]
    assert status in lines[ 0 ]


def test_a_refused_drop_is_logged( tmp_path ):
    lib, lines = librarian( tmp_path, Store( [ { "id": "r1", "title": TITLE, "status": "queued" } ], ok=False ) )
    assert lib.close_resolved( TITLE, "resolved: x" ) == "refused"
    assert "close failed" in lines[ 0 ] and "403" in lines[ 0 ]


def test_a_pending_create_for_a_resolved_condition_is_removed_and_others_stay( tmp_path ):
    path = str( tmp_path / "pending.jsonl" )
    lq.write_pending( path, [ { "title": TITLE, "body": "b" }, { "title": "other", "body": "b" } ] )
    lib, _ = librarian( tmp_path, Store() )
    lib.close_resolved( TITLE, "resolved: x" )
    assert [ e[ "title" ] for e in lq.read_pending( path ) ] == [ "other" ]


def test_the_live_store_drops_through_the_transition_route_as_the_tick():
    calls = [ ]

    class Client:
        def transition_task( self, settings, key, row_id, payload ):
            calls.append( ( row_id, payload ) )
            return True, 200, { }

    assert lt.LiveStore( { }, "key", Client() ).drop( "r1", "resolved: x" )[ 0 ] is True
    assert calls == [ ( "r1", { "to_status": "dropped", "reason": "resolved: x", "actor": lt.ACTOR, "authority": "standing" } ) ]


# ── the status check ────────────────────────────────────────────────────────


class Closer:
    def __init__( self, answer="closed", error=None ):
        self.answer = answer
        self.error  = error
        self.calls  = [ ]

    def close_resolved( self, title, reason ):
        if self.error: raise self.error
        self.calls.append( ( title, reason ) )
        return self.answer


def check( world, **kw ):
    from test_vector_refresh import ConfigFor
    return vs.check( world[ "root" ], NOON, stale_hours=36.0, config=ConfigFor(), environ={}, log=world[ "log" ].append, **kw )


def test_a_fresh_set_closes_the_row_with_the_build_time_and_row_count( world, monkeypatch ):
    put_set( world, utc( 5 ) )
    monkeypatch.setattr( vs.fr, "read_manifest", lambda live: { "rows": 7 } )
    closer = Closer()
    status = check( world, closer=closer )
    assert status[ "row" ] == "closed" and written( world ) == status
    title, reason = closer.calls[ 0 ]
    assert title == TITLE
    assert reason.startswith( "resolved: the set is fresh" ) and "built_at 2026.10.15 at 07:00:00" in reason and "rows 7" in reason


def test_another_repos_close_uses_its_prefix_and_an_unreadable_manifest_reads_none( world, monkeypatch ):
    put_set( world, utc( 5 ) )
    monkeypatch.setattr( vs.fr, "read_manifest", lambda live: None )
    closer = Closer()
    check( world, librarian=closer, other_title_prefix="[UHW]" )
    assert closer.calls[ 0 ][ 0 ] == "[UHW] reuse vector set is stale" and "rows None" in closer.calls[ 0 ][ 1 ]


def test_a_fresh_set_with_no_open_row_records_no_row( world ):
    put_set( world, utc( 5 ) )
    assert "row" not in check( world, closer=Closer( "absent" ) )


def test_a_stale_set_closes_nothing( world ):
    closer = Closer()
    check( world, closer=closer )
    assert closer.calls == [ ]


def test_a_set_behind_the_index_with_the_job_still_due_closes_nothing( world ):
    put_set( world, utc( 5 ) )
    world[ "head" ][ "header" ] = NEW_HEAD
    closer = Closer()
    status = check( world, closer=closer )
    assert status[ "stale" ] is False and status[ "index_differs" ] is True and closer.calls == [ ]


def test_a_store_that_cannot_be_read_is_logged( world ):
    put_set( world, utc( 5 ) )
    status = check( world, closer=Closer( error=RuntimeError( "status 500" ) ) )
    assert status[ "row" ] == "unreadable" and "no stale row was closed" in world[ "log" ][ 0 ]


# ── the refresh job ─────────────────────────────────────────────────────────


def test_write_status_closes_through_the_factory( world, monkeypatch ):
    seen = { }
    monkeypatch.setattr( vs, "check", lambda root, now, **kw: seen.update( kw ) )
    closer = Closer()
    vr.write_status( world[ "root" ], NOON, { }, print, lambda root, environ, log: ( closer, "[UHW]" ) )
    assert seen[ "closer" ] is closer and seen[ "other_title_prefix" ] == "[UHW]"


def test_a_closer_that_cannot_be_built_is_logged_and_the_status_is_still_written( world, monkeypatch ):
    seen, lines = { }, [ ]
    monkeypatch.setattr( vs, "check", lambda root, now, **kw: seen.update( kw ) )

    def broken( root, environ, log ): raise ValueError( "not registered" )

    vr.write_status( world[ "root" ], NOON, { }, lines.append, broken )
    assert seen[ "closer" ] is None and "not registered" in lines[ 0 ]


@pytest.mark.parametrize( "name,prefix", [ ( "lupin", None ), ( "lupin-mobile", "[LUPIN-MOBILE]" ) ] )
def test_live_closer_takes_the_repos_librarian_row( monkeypatch, tmp_path, name, prefix ):
    seen = { }
    monkeypatch.setattr( chs, "repo_context", lambda root: { "name": name, "title_prefix": f"[{name.upper()}]" } )
    monkeypatch.setattr( lt, "data_dir", lambda root: tmp_path )
    monkeypatch.setattr( lt, "_live_librarian", lambda environ, pending, log, context, row: seen.update( row=row, pending=pending ) or "lib" )
    assert vr.live_closer( tmp_path, { }, print ) == ( "lib", prefix )
    assert seen[ "row" ][ "job" ] == f"wiki-librarian-{name}"
    assert seen[ "pending" ] == str( tmp_path / lt.PENDING_NAME )


def test_the_command_line_hands_its_closer_factory_to_write_status( world, monkeypatch ):
    seen = [ ]
    monkeypatch.setattr( vr, "write_status", lambda root, now, environ, log, factory=None: seen.append( factory ) )
    marker = object()
    vr.main( [ "--root", str( world[ "root" ] ) ], environ={ }, now=NOON, out=open( "/dev/null", "w" ), enabled_fn=lambda: False,
             counts_fn=lambda: { }, closer_factory=marker )
    assert seen == [ marker ]


def test_the_process_entry_point_passes_the_live_closer():
    tree  = ast.parse( inspect.getsource( vr ) )
    entry = [ node for node in tree.body if isinstance( node, ast.If ) ][ -1 ]
    assert ast.unparse( entry.body[ 0 ] ) == "sys.exit(main(closer_factory=live_closer))"


# ── the create door ─────────────────────────────────────────────────────────


@pytest.fixture
def holding_on( monkeypatch ):
    monkeypatch.setattr( approval, "default_mint_status", lambda: NOT_APPROVED_STATUS )


@pytest.fixture
def listed( monkeypatch ):
    """The key as the committed INI has it, read through a fake reader, never the live file."""
    value = ", ".join( LISTED )
    monkeypatch.setattr( approval, "_ini_value",
                         lambda key, kind, fallback: value if key == approval.INI_KEY_SELF_CLOSING_TITLES else fallback )


def minted( repo, settings, **fields ):
    body = { "status": None, "title": TITLE, "created_by": FILER, "priority": "P5", "owner_persona": "cheech", "accountable_manager": "cheech" }
    body.update( fields )
    response = _create( _client( None ), **body )
    assert response.status_code == 201, response.text
    return repo.create_item.call_args.kwargs[ "status" ]


@pytest.mark.parametrize( "title", LISTED )
def test_a_listed_title_from_the_tick_mints_queued( repo, settings, manager_bridge, holding_on, listed, title ):
    assert minted( repo, settings, title=title ) == "queued"


@pytest.mark.parametrize( "title", [
    "[LUPIN] reuse vector set is stale!",
    "[LUPIN] reuse vector set is Stale",
    "[LUPIN] reuse vector set is stal",
    "[LUPIN]  reuse vector set is stale",
    " [LUPIN] reuse vector set is stale",
    "[LUPIN] reuse vector set is stale ",
    "[LUPIN] wiki-librarian rollup: cosa",
] )
def test_every_other_title_still_lands_held( repo, settings, manager_bridge, holding_on, listed, title ):
    assert minted( repo, settings, title=title ) == NOT_APPROVED_STATUS


@pytest.mark.parametrize( "created_by", [ "cheech 1f8e7ed9", "cheech (vm-propagator)", "cheech (wiki-librarian tick) 1f8e7ed9" ] )
def test_the_listed_title_from_another_creator_still_lands_held( repo, settings, manager_bridge, holding_on, listed, created_by ):
    assert minted( repo, settings, created_by=created_by ) == NOT_APPROVED_STATUS


def test_an_explicit_queued_status_on_the_listed_title_is_still_refused( repo, settings, manager_bridge, holding_on, listed ):
    response = _create( _client( None ), status="queued", title=TITLE, created_by=FILER, priority="P5" )
    assert response.status_code == 403 and repo.create_item.call_count == 0


def test_with_no_list_configured_the_title_lands_held( holding_on, monkeypatch ):
    monkeypatch.setattr( approval, "_ini_value", lambda key, kind, fallback: fallback )
    assert approval.is_self_closing_mint( TITLE, FILER ) is False


def test_the_filer_stamp_the_door_looks_for_is_the_one_the_tick_writes():
    assert approval.SELF_CLOSING_FILER_TOOL == lt.ACTOR
    assert filer_created_by( "cheech", lt.ACTOR ) == FILER


def test_the_committed_list_is_exactly_the_titles_the_librarian_repos_file():
    config = ConfigurationManager( env_var_name="LUPIN_CONFIG_MGR_CLI_ARGS" )
    jobs   = json.loads( ( pathlib.Path( cu.get_project_root() ) / "src/conf/job-registry.json" ).read_text() )[ "jobs" ]
    repos  = [ chs.repo_of( j ) for j in jobs if j[ "job" ].startswith( "wiki-librarian-" ) ]
    filed  = { vs.stale_title( None if r == chs.DEFAULT_REPO else chs.filed_title_prefix( config, r ) ) for r in repos }
    listed = str( config.get( approval.INI_KEY_SELF_CLOSING_TITLES, return_type="string" ) )
    assert repos and { part.strip() for part in listed.split( "," ) } == filed


# ── the transition door ─────────────────────────────────────────────────────


def test_the_tick_may_drop_its_own_queued_row_at_the_real_door( repo, settings, monkeypatch ):
    monkeypatch.setattr( approval, "get_enforcement_active", lambda: True )
    item = _item( title=TITLE, status="queued", priority="P5" )
    repo.get_by_id_for_update.return_value = item
    repo.apply_transition.side_effect      = lambda **kw: ( item, None )
    monkeypatch.setattr( "cosa.rest.routers.tasks._serialize_item",  lambda row: { "id": str( row.id ) } )
    monkeypatch.setattr( "cosa.rest.routers.tasks._serialize_event", lambda event: { } )
    body     = { "to_status": "dropped", "reason": "resolved: the set is fresh", "actor": lt.ACTOR, "authority": "standing" }
    response = _client( None ).post( f"/api/tasks/{uuid.uuid4()}/transition", json=body )
    assert response.status_code == 200, response.text
    assert repo.apply_transition.called
