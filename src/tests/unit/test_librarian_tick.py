"""
Unit tests for the wiki-librarian tick: due rule, run, cron lines, locked install.

Venue: :7999-eligible. The crontab is a fake script writing to a temporary file, the lock module is
a temporary file, and the store is a stand-in. The real crontab is never touched.
"""
import datetime
import io
import json
import os
import pathlib
import sys
import types

import pytest

from cosa.repo.symindex import librarian_queue as lq
from cosa.repo.symindex import librarian_tick as lt

NOON    = datetime.datetime( 2026, 10, 14, 12, 0, 0 )
EARLY   = datetime.datetime( 2026, 10, 14, 3, 0, 0 )
TOMORROW = datetime.datetime( 2026, 10, 15, 10, 30, 0 )

FAKE_CRONTAB = '''
import os, sys
store = os.environ["FAKE_CRON_FILE"]
log   = os.environ.get( "FAKE_CRON_LOG" )
mode  = sys.argv[ 1 ]
if log:
    with open( log, "a" ) as h: h.write( mode + "\\n" )
if os.environ.get( "FAKE_CRON_FAIL" ) == mode:
    sys.stderr.write( "forced failure" ); sys.exit( 2 )
if mode == "-l":
    if not os.path.exists( store ):
        sys.stderr.write( "no crontab for user" ); sys.exit( 1 )
    sys.stdout.write( open( store ).read() ); sys.exit( 0 )
open( store, "w" ).write( sys.stdin.read() )
'''

FAKE_LOCK = '''
import contextlib, os

@contextlib.contextmanager
def crontab_lock( timeout=None, path=None, owner="" ):
    log = os.environ.get( "FAKE_CRON_LOG" )
    if log:
        with open( log, "a" ) as h: h.write( "lock-enter " + owner + "\\n" )
    try:
        yield None
    finally:
        if log:
            with open( log, "a" ) as h: h.write( "lock-exit\\n" )
'''


@pytest.fixture
def cron( tmp_path, monkeypatch ):
    """A fake crontab command, a fake lock module and the environment that points at them."""
    script = tmp_path / "fake_crontab.py"
    script.write_text( FAKE_CRONTAB )
    scripts = tmp_path / "pip" / "workflow" / "scripts"
    scripts.mkdir( parents=True )
    ( scripts / "crontab_lock.py" ).write_text( FAKE_LOCK )
    monkeypatch.setenv( "FAKE_CRON_FILE", str( tmp_path / "crontab.txt" ) )
    monkeypatch.setenv( "FAKE_CRON_LOG", str( tmp_path / "calls.log" ) )
    monkeypatch.delenv( "FAKE_CRON_FAIL", raising=False )
    return { "cmd": [ sys.executable, str( script ) ], "env": { "PLANNING_IS_PROMPTING_ROOT": str( tmp_path / "pip" ) },
             "file": tmp_path / "crontab.txt", "log": tmp_path / "calls.log", "backups": tmp_path / "backups" }


def test_data_dir_sits_under_the_fleet_data_root( tmp_path, monkeypatch ):
    monkeypatch.setenv( "DEEPILY_DATA_DIR", str( tmp_path / "data" ) )
    assert lt.data_dir( str( tmp_path / "repo" ) ).endswith( os.path.join( "reuse-review", "librarian" ) )
    assert str( tmp_path / "data" ) in lt.data_dir( str( tmp_path / "repo" ) )


def test_due_is_false_before_ten_true_after_and_false_once_a_run_finished_today():
    assert lt.due( EARLY, {} ) is False
    assert lt.due( NOON, {} ) is True
    assert lt.due( NOON, { "last_run_date": "2026-10-14" } ) is False
    assert lt.due( TOMORROW, { "last_run_date": "2026-10-14" } ) is True


def test_state_reads_empty_for_absent_bad_and_non_dict_files_and_round_trips( tmp_path ):
    path = str( tmp_path / "s" / "state.json" )
    assert lt.read_state( path ) == {}
    lt.write_state( path, { "last_run_date": "2026-10-14" } )
    assert lt.read_state( path ) == { "last_run_date": "2026-10-14" }
    pathlib.Path( path ).write_text( "{not json" )
    assert lt.read_state( path ) == {}
    pathlib.Path( path ).write_text( "[1]" )
    assert lt.read_state( path ) == {}


def test_the_logger_appends_stamped_lines_and_drops_a_line_it_cannot_write( tmp_path ):
    path = tmp_path / "logs" / "librarian.log"
    lt.make_logger( str( path ) )( "hello" )
    assert path.read_text().rstrip().endswith( " hello" )
    blocker = tmp_path / "blocker"
    blocker.write_text( "a file where a folder should be" )
    lt.make_logger( str( blocker / "librarian.log" ) )( "dropped" )


class Client:
    """Stand-in for the task_store_client module; query_tasks answers from a script of pages."""

    def __init__( self, pages=None ):
        self.calls = []
        self.pages = pages if pages is not None else {}

    def query_tasks( self, s, k, params ):
        self.calls.append( ( "query_tasks", dict( params ) ) )
        key = ( params.get( "status" ), params.get( "include_terminal" ), params[ "offset" ] )
        return self.pages.get( key, ( True, 200, { "tasks": [], "has_more": False } ) )

    def create_task( self, s, k, payload ): self.calls.append( ( "create", payload ) ); return True, 201, {}
    def amend_task( self, s, k, item_id, payload ): self.calls.append( ( "amend", item_id, payload ) ); return True, 200, {}


def report( written=0, skipped=None ):
    """Stand-in for miss_record.Export."""
    return types.SimpleNamespace( written=written, skipped=skipped or [] )


def row( n ): return { "id": f"id-{n}", "title": f"t{n}", "body": "" }


def test_the_live_store_stamps_the_actor_and_maps_create_and_amend_to_the_client():
    client = Client()
    store  = lt.LiveStore( { "api_base_url": "x" }, "key", client )
    store.create( { "title": "t", "accountable_manager": "cheech" } )
    store.amend( "id-1", "note" )
    assert client.calls[ 0 ][ 1 ] == { "title": "t", "accountable_manager": "cheech", "created_by": "cheech (wiki-librarian tick)", "authority": "standing" }
    assert client.calls[ 1 ] == ( "amend", "id-1", { "note": "note", "actor": lt.ACTOR, "authority": "standing" } )
    assert not hasattr( store, "close" )


def test_the_live_store_follows_has_more_across_pages_and_merges_the_held_pass_by_id():
    first  = ( True, 200, { "tasks": [ row( 1 ), row( 2 ) ], "has_more": True } )
    second = ( True, 200, { "tasks": [ row( 3 ) ], "has_more": False } )
    held   = ( True, 200, { "tasks": [ row( 3 ), row( 4 ) ], "has_more": False } )
    client = Client( { ( None, None, 0 ): first, ( None, None, 2 ): second, ( "not_approved", None, 0 ): held } )
    ok, status, body = lt.LiveStore( {}, "k", client ).query( "epic:wiki-librarian" )
    assert ok is True and sorted( r[ "id" ] for r in body[ "tasks" ] ) == [ "id-1", "id-2", "id-3", "id-4" ]
    sent = [ c[ 1 ] for c in client.calls ]
    assert { p[ "limit" ] for p in sent } == { lt.PAGE_LIMIT } and [ p[ "offset" ] for p in sent ] == [ 0, 2, 0 ]
    assert all( p[ "correlation_key" ] == "epic:wiki-librarian" for p in sent )


def test_154_rows_in_two_pages_are_all_seen_so_none_is_created_twice():
    page1  = ( True, 200, { "tasks": [ row( n ) for n in range( 100 ) ], "has_more": True } )
    page2  = ( True, 200, { "tasks": [ row( n ) for n in range( 100, 154 ) ], "has_more": False } )
    client = Client( { ( None, None, 0 ): page1, ( None, None, 100 ): page2 } )
    ok, _, body = lt.LiveStore( {}, "k", client ).query( "k" )
    assert ok and len( body[ "tasks" ] ) == 154


def test_query_all_asks_for_terminal_rows_so_a_closed_miss_is_still_exported():
    client = Client( { ( None, "true", 0 ): ( True, 200, { "tasks": [ dict( row( 9 ), status="done" ) ], "has_more": False } ) } )
    ok, _, body = lt.LiveStore( {}, "k", client ).query_all( "k" )
    assert ok and body[ "tasks" ][ 0 ][ "status" ] == "done"
    assert client.calls[ 0 ][ 1 ][ "include_terminal" ] == "true"


def test_a_byte_budget_truncated_page_is_followed_to_the_next_offset_not_treated_as_a_failure():
    page1  = ( True, 200, { "tasks": [ row( n ) for n in range( 3 ) ], "has_more": True, "truncated": True } )
    page2  = ( True, 200, { "tasks": [ row( 3 ) ], "has_more": False, "truncated": False } )
    client = Client( { ( None, "true", 0 ): page1, ( None, "true", 3 ): page2 } )
    ok, status, body = lt.LiveStore( {}, "k", client ).query_all( "k" )
    assert ok is True and status == 200 and len( body[ "tasks" ] ) == 4


def test_a_failed_page_and_an_empty_page_with_has_more_each_end_the_read_safely():
    failing = Client( { ( None, None, 0 ): ( False, 500, { "error": "down" } ) } )
    assert lt.LiveStore( {}, "k", failing ).query( "k" ) == ( False, 500, { "error": "down" } )
    loop = Client( { ( None, None, 0 ): ( True, 200, { "tasks": [], "has_more": True } ) } )
    assert lt.LiveStore( {}, "k", loop ).query( "k" )[ 0 ] is True


def test_notify_owner_is_true_only_on_201_and_never_raises():
    seen = []
    def post( base, key, path, payload ): seen.append( ( base, key, path, payload ) ); return 201, ""
    assert lt.notify_owner( "cheech", "hi", { "LUPIN_API_BASE": "http://h:1/" }, post=post, api_key=lambda: "k" ) is True
    assert seen[ 0 ][ 0 ] == "http://h:1" and seen[ 0 ][ 2 ] == "/api/dm/send" and seen[ 0 ][ 3 ][ "recipient_persona" ] == "cheech"
    assert lt.notify_owner( "cheech", "hi", {}, post=lambda *a: ( 500, "" ), api_key=lambda: "k" ) is False
    def broken(): raise OSError( "no key" )
    assert lt.notify_owner( "cheech", "hi", {}, post=post, api_key=broken ) is False


def test_notify_owner_falls_back_to_the_live_post_and_key( monkeypatch ):
    from cosa.utils import hook_link_tick as hlt
    monkeypatch.setattr( hlt, "post_json", lambda base, key, path, payload: ( 201, key ) )
    monkeypatch.setattr( hlt, "_api_key", lambda: "live-key" )
    assert lt.notify_owner( "cheech", "hi", {} ) is True


class FakeLibrarian:
    def __init__( self, counts=None, error=None, query=( True, 200, { "tasks": [ { "title": "t", "body": "b" } ] } ) ):
        self.counts = counts or { "created": 1, "amended": 0, "unchanged": 0, "closed": 0, "pending": 0 }
        self.error  = error
        self.store  = type( "S", (), { "query_all": lambda s, key: query } )()
        self.seen   = None
        self.project = "lupin"
        self.correlation_key = lq.CORRELATION_KEY

    def hold_or_create( self, title, body ):
        return "created"

    def sync( self, findings, index_sha ):
        self.seen = findings
        self.index_sha = index_sha
        if self.error: raise self.error
        return self.counts


@pytest.fixture
def pipeline( monkeypatch, tmp_path ):
    for wiki in ( tmp_path, tmp_path / "lupin" / "src" / "docs" / "wiki" ):
        ( wiki / "capabilities" ).mkdir( parents=True, exist_ok=True )
        ( wiki / "capabilities" / "a.md" ).write_text( "# a\n" )
    monkeypatch.setattr( lt.build_mod, "ensure", lambda root, out, spec=None: "gen-dir" )
    monkeypatch.setattr( lt.build_mod, "read_header", lambda gen: { "symbols_sha": "idx-sha", "counts": { "symbols": 5 } } )
    monkeypatch.setattr( lt, "queue", lambda wiki, gen: [ { "kind": "stale" }, { "kind": "orphan" } ] )


def test_a_run_that_is_not_due_does_nothing( tmp_path, pipeline ):
    state = str( tmp_path / "state.json" )
    code, summary = lt.run_tick( "r", str( tmp_path ), None, FakeLibrarian(), lambda rows, path: report(), "m", state, EARLY )
    assert code == 0 and summary == { "ran": False, "reason": "not due" }
    assert not os.path.exists( state )


def test_a_due_run_syncs_exports_and_records_the_day( tmp_path, pipeline ):
    state, lib, exported = str( tmp_path / "state.json" ), FakeLibrarian(), []
    code, summary = lt.run_tick( "r", str( tmp_path ), None, lib, lambda rows, path: exported.append( ( rows, path ) ) or report( 3 ), "m.jsonl", state, NOON )
    assert lib.index_sha == "idx-sha"
    assert code == 0 and summary[ "ran" ] is True and summary[ "findings" ] == 2 and summary[ "misses" ] == 3
    assert summary[ "repo" ] == "lupin"
    assert lib.seen == [ { "kind": "stale" }, { "kind": "orphan" } ]
    assert exported == [ ( [ { "title": "t", "body": "b" } ], "m.jsonl" ) ]
    assert lt.read_state( state )[ "last_run_date" ] == "2026-10-14"
    assert lt.due( NOON, lt.read_state( state ) ) is False


def test_pending_rows_make_the_exit_code_two( tmp_path, pipeline ):
    lib = FakeLibrarian( counts={ "created": 0, "amended": 0, "unchanged": 0, "closed": 0, "pending": 2 } )
    assert lt.run_tick( "r", str( tmp_path ), None, lib, lambda r, p: report(), "m", str( tmp_path / "s.json" ), NOON )[ 0 ] == 2


def test_force_runs_a_tick_that_is_not_due( tmp_path, pipeline ):
    code, summary = lt.run_tick( "r", str( tmp_path ), None, FakeLibrarian(), lambda r, p: report(), "m", str( tmp_path / "s.json" ), EARLY, force=True )
    assert code == 0 and summary[ "ran" ] is True


def test_an_unreadable_store_ends_the_run_with_one_and_records_nothing( tmp_path, pipeline ):
    state, lines = str( tmp_path / "state.json" ), []
    code, summary = lt.run_tick( "r", str( tmp_path ), None, FakeLibrarian( error=RuntimeError( "down" ) ), lambda r, p: report(), "m", state, NOON, log=lines.append )
    assert code == 1 and summary[ "ran" ] is False and "down" in summary[ "reason" ]
    assert not os.path.exists( state ) and any( "could not finish" in line for line in lines )


def test_a_failed_export_query_ends_the_run_with_one( tmp_path, pipeline ):
    lib = FakeLibrarian( query=( False, 500, {} ) )
    code, summary = lt.run_tick( "r", str( tmp_path ), None, lib, lambda r, p: report(), "m", str( tmp_path / "s.json" ), NOON, log=lambda line: None )
    assert code == 1 and "export query failed" in summary[ "reason" ]


def test_cron_lines_carry_the_tag_the_schedule_and_the_reboot_catch_up():
    daily, reboot = lt.cron_lines( "/main", "/py", "/log" )
    assert daily.startswith( "17 10 * * * cd /main && LUPIN_ROOT=/main PYTHONPATH=/main/src /py -m cosa.repo.symindex.librarian_tick >> /log 2>&1" )
    assert reboot.startswith( "@reboot sleep 120 && cd /main" )
    assert daily.endswith( lt.CRON_TAG ) and reboot.endswith( lt.CRON_TAG )


def test_cron_lines_for_pairs_the_daily_line_with_a_reboot_line_that_sleeps_first():
    assert lt.cron_lines_for( "run-it # tag", "5 4 * * *", 90 ) == [ "5 4 * * * run-it # tag", "@reboot sleep 90 && run-it # tag" ]


def test_merge_lines_keeps_other_lines_replaces_ours_and_is_idempotent_and_removes_on_empty():
    lines = lt.cron_lines( "/main", "/py", "/log" )
    other = "0 3 * * * /usr/bin/other-job\n# a comment line\n"
    once  = lt.merge_lines( other, lines )
    assert once.splitlines()[ :2 ] == [ "0 3 * * * /usr/bin/other-job", "# a comment line" ]
    assert lt.merge_lines( once, lines ) == once
    assert lt.merge_lines( once, [] ) == other


def test_load_crontab_lock_refuses_when_the_variable_or_the_file_is_missing( tmp_path ):
    with pytest.raises( lt.InstallRefused, match="not set" ): lt.load_crontab_lock( {} )
    with pytest.raises( lt.InstallRefused, match="does not exist" ): lt.load_crontab_lock( { "PLANNING_IS_PROMPTING_ROOT": str( tmp_path ) } )


def test_the_real_shared_lock_module_loads_when_it_is_present():
    home = os.environ.get( "PLANNING_IS_PROMPTING_ROOT" )
    if not home or not os.path.isfile( os.path.join( home, "workflow", "scripts", "crontab_lock.py" ) ):
        pytest.skip( "planning-is-prompting is not on this host" )
    assert callable( lt.load_crontab_lock( { "PLANNING_IS_PROMPTING_ROOT": home } ) )


def test_install_writes_inside_the_lock_backs_up_first_and_keeps_other_lines( cron ):
    cron[ "file" ].write_text( "0 3 * * * /usr/bin/other-job\n" )
    new = lt.edit_crontab( lt.cron_lines( "/main", "/py", "/log" ), cron[ "env" ], cron[ "cmd" ], str( cron[ "backups" ] ), NOON )
    assert cron[ "file" ].read_text() == new
    assert new.startswith( "0 3 * * * /usr/bin/other-job\n" ) and new.count( lt.CRON_TAG ) == 2
    assert cron[ "log" ].read_text().split( "\n" )[ :5 ] == [ "lock-enter wiki-librarian-tick", "-l", "-", "lock-exit", "" ]
    backups = list( cron[ "backups" ].iterdir() )
    assert len( backups ) == 1 and backups[ 0 ].read_text() == "0 3 * * * /usr/bin/other-job\n"


def test_install_twice_is_idempotent_and_uninstall_removes_only_our_lines( cron ):
    cron[ "file" ].write_text( "0 3 * * * /usr/bin/other-job\n" )
    lines = lt.cron_lines( "/main", "/py", "/log" )
    first = lt.edit_crontab( lines, cron[ "env" ], cron[ "cmd" ], str( cron[ "backups" ] ), NOON )
    again = lt.edit_crontab( lines, cron[ "env" ], cron[ "cmd" ], str( cron[ "backups" ] ), NOON )
    assert first == again
    gone  = lt.edit_crontab( [], cron[ "env" ], cron[ "cmd" ], str( cron[ "backups" ] ), NOON )
    assert gone == "0 3 * * * /usr/bin/other-job\n"


def test_backups_taken_at_the_same_instant_get_new_names_and_none_is_overwritten( cron ):
    cron[ "file" ].write_text( "0 3 * * * /usr/bin/other-job\n" )
    seen = []
    for line in ( "1 1 * * * a # t", "2 2 * * * b # t", "3 3 * * * c # t" ):
        lt.edit_crontab( [ line ], cron[ "env" ], cron[ "cmd" ], str( cron[ "backups" ] ), NOON, tag="# t", on_backup=seen.append )
    assert [ os.path.basename( p ) for p in seen ] == [ f"crontab-{NOON.strftime( '%Y%m%d-%H%M%S' )}{suffix}.txt" for suffix in ( "", "_2", "_3" ) ]
    assert [ open( p, encoding="utf-8" ).read().splitlines()[ -1 ] for p in seen ] == [ "0 3 * * * /usr/bin/other-job", "1 1 * * * a # t", "2 2 * * * b # t" ]


def test_install_into_a_user_with_no_crontab_starts_from_empty( cron ):
    new = lt.edit_crontab( lt.cron_lines( "/main", "/py", "/log" ), cron[ "env" ], cron[ "cmd" ], str( cron[ "backups" ] ), NOON )
    assert new.count( "\n" ) == 2


def test_install_refuses_without_the_lock_and_writes_nothing( cron ):
    with pytest.raises( lt.InstallRefused ):
        lt.edit_crontab( lt.cron_lines( "/m", "/p", "/l" ), {}, cron[ "cmd" ], str( cron[ "backups" ] ), NOON )
    assert not cron[ "file" ].exists() and not cron[ "log" ].exists()


def test_a_failed_read_a_failed_backup_and_a_failed_write_each_raise_and_write_nothing( cron, monkeypatch ):
    lines = lt.cron_lines( "/m", "/p", "/l" )
    monkeypatch.setenv( "FAKE_CRON_FAIL", "-l" )
    with pytest.raises( RuntimeError, match="crontab -l failed" ):
        lt.edit_crontab( lines, cron[ "env" ], cron[ "cmd" ], str( cron[ "backups" ] ), NOON )
    monkeypatch.delenv( "FAKE_CRON_FAIL" )
    blocker = cron[ "backups" ].parent / "blocker"
    blocker.write_text( "file" )
    with pytest.raises( RuntimeError, match="no backup, so no write" ):
        lt.edit_crontab( lines, cron[ "env" ], cron[ "cmd" ], str( blocker / "sub" ), NOON )
    assert not cron[ "file" ].exists()
    monkeypatch.setenv( "FAKE_CRON_FAIL", "-" )
    with pytest.raises( RuntimeError, match="crontab write failed" ):
        lt.edit_crontab( lines, cron[ "env" ], cron[ "cmd" ], str( cron[ "backups" ] ), NOON )


def test_status_text_names_none_one_and_two_lines():
    two = "\n".join( lt.cron_lines( "/m", "/p", "/l" ) )
    assert lt.status_text( "" ) == "not installed"
    assert lt.status_text( two.splitlines()[ 0 ] ) == "partly installed: 1 lines"
    assert lt.status_text( two ) == "installed: 2 lines"


def context( name="lupin", **over ):
    """Ensures: returns the fields of a repo context the librarian reads, Lupin's by default."""
    return { "name": name, "task_project": name, "triage_owner": "Cheech", "accountable_manager": "cheech", "settings": { "wiki_dir": None }, "title_prefix": f"[{name.upper()}]", **over }


def run_main( args, cron, tmp_path, monkeypatch, **seams ):
    monkeypatch.setenv( "DEEPILY_DATA_DIR", str( tmp_path / "data" ) )
    monkeypatch.setenv( "LUPIN_CRON_SWITCH_INI", str( tmp_path / "switches.ini" ) )   # hermetic: never read the live job switches
    seams.setdefault( "mobile_corpus_fn", lambda: None )                      # hermetic: never read the live INI for the mobile corpus
    seams.setdefault( "wait_fn", lambda: ( True, 0 ) )                          # hermetic: never poll the live server
    out, err = io.StringIO(), io.StringIO()
    code = lt.main( [ *args, "--root", str( tmp_path / "lupin" ), "--python", "/py" ], environ=cron[ "env" ], now=NOON, out=out, err=err,
                    crontab_cmd=cron[ "cmd" ], **seams )
    return code, out.getvalue(), err.getvalue()


def test_main_print_install_prints_the_lines_and_touches_no_crontab( cron, tmp_path, monkeypatch ):
    code, out, _ = run_main( [ "--print-install" ], cron, tmp_path, monkeypatch )
    assert code == 0 and out.count( lt.CRON_TAG ) == 2
    assert not cron[ "file" ].exists() and not cron[ "log" ].exists()


def test_main_install_is_retired_and_writes_nothing( cron, tmp_path, monkeypatch ):
    code, out, err = run_main( [ "--install" ], cron, tmp_path, monkeypatch )
    assert code == 1 and "lupin_mcp.cron_generate --install" in err and not cron[ "file" ].exists()


def test_main_status_and_uninstall_walk_through_the_fake_crontab( cron, tmp_path, monkeypatch ):
    assert run_main( [ "--status" ], cron, tmp_path, monkeypatch )[ 1 ].strip() == "not installed"
    cron[ "file" ].write_text( f"0 10 * * * a {lt.CRON_TAG}\n@reboot b {lt.CRON_TAG}\n" )
    assert run_main( [ "--status" ], cron, tmp_path, monkeypatch )[ 1 ].strip() == "installed: 2 lines"
    assert run_main( [ "--uninstall" ], cron, tmp_path, monkeypatch )[ 1 ].strip() == "uninstalled"
    assert run_main( [ "--status" ], cron, tmp_path, monkeypatch )[ 1 ].strip() == "not installed"


def test_main_uninstall_without_the_lock_prints_one_line_and_returns_one( cron, tmp_path, monkeypatch ):
    monkeypatch.setenv( "DEEPILY_DATA_DIR", str( tmp_path / "data" ) )
    out, err = io.StringIO(), io.StringIO()
    code = lt.main( [ "--uninstall", "--root", str( tmp_path ) ], environ={}, now=NOON, out=out, err=err, crontab_cmd=cron[ "cmd" ] )
    assert code == 1 and "shared crontab lock" in err.getvalue() and not cron[ "file" ].exists()


def test_main_default_run_uses_the_injected_librarian_and_exporter( cron, tmp_path, monkeypatch, pipeline ):
    lib  = FakeLibrarian()
    made = []
    code, out, _ = run_main( [], cron, tmp_path, monkeypatch, make_librarian=lambda env, pending, log: made.append( pending ) or lib,
                             export_fn=lambda rows, path: report(), enabled_fn=lambda: True )
    assert code == 0 and json.loads( out )[ "ran" ] is True
    assert made[ 0 ].endswith( lt.PENDING_NAME )


def test_live_builders_wire_the_client_the_store_the_settings_and_the_exporter( monkeypatch, tmp_path ):
    from lupin_cli.claude_code.hooks.lib import task_store_client, task_store_settings
    monkeypatch.setattr( task_store_settings, "load_task_store_settings", lambda: { "api_base_url": "http://x", "timeout_seconds": 1.0 } )
    monkeypatch.setattr( task_store_client, "read_api_key", lambda: "k" )
    values = { lt.CAP_KEY: "4" }
    monkeypatch.setattr( lt, "read_value", lambda key, reader=None: values.get( key ) )
    lib = lt._live_librarian( {}, str( tmp_path / "p.jsonl" ), lambda line: None, context( triage_owner="Tiffany", accountable_manager="Rio" ), { "job": "wiki-librarian-lupin" } )
    assert isinstance( lib, lq.Librarian ) and lib.owner == "tiffany" and lib.manager == "rio" and lib.max_creates == 4
    assert isinstance( lib.store, lt.LiveStore )
    sent = []
    monkeypatch.setattr( lt, "notify_owner", lambda persona, text, environ, project: sent.append( ( persona, text, project ) ) or True )
    lib.notify( "held" )
    assert sent == [ ( "rio", "held", "lupin" ) ]


def test_the_live_exporter_is_the_real_export_report_not_a_stand_in():
    """Imports the real module with nothing stubbed, so a missing name fails here."""
    from cosa.repo.symindex import miss_record
    assert lt._live_export() is miss_record.export_report
    assert miss_record.__file__.endswith( "miss_record.py" )


def test_the_shell_wrapper_prints_the_install_lines_and_changes_nothing( tmp_path ):
    import subprocess
    script = pathlib.Path( __file__ ).resolve().parents[ 2 ] / "scripts" / "wiki-librarian-tick.sh"
    env    = { **os.environ, "DEEPILY_DATA_DIR": str( tmp_path / "data" ), "LUPIN_ROOT": str( script.parents[ 2 ] ) }
    done   = subprocess.run( [ str( script ), "--print-install" ], capture_output=True, text=True, env=env )
    assert done.returncode == 0, done.stderr
    assert done.stdout.count( lt.CRON_TAG ) == 2 and "librarian_tick" in done.stdout
    assert not ( tmp_path / "data" ).exists()


def test_read_create_cap_prefers_the_environment_then_the_file_then_the_default():
    assert lt.read_create_cap( { lt.CAP_ENV: " 7 " }, reader=lambda k: "3" ) == 7
    assert lt.read_create_cap( { lt.CAP_ENV: "x" }, reader=lambda k: "3" ) == 3
    assert lt.read_create_cap( {}, reader=lambda k: None ) == lt.DEFAULT_CAP
    assert lt.read_create_cap( {}, reader=lambda k: "0" ) == lt.DEFAULT_CAP
    assert lt.read_create_cap( { lt.CAP_ENV: "0" }, reader=lambda k: "4" ) == 4
    assert lt.read_create_cap( {}, reader=lambda k: "ten" ) == lt.DEFAULT_CAP


def test_read_enabled_is_true_only_for_a_true_word_and_false_otherwise():
    for word in ( "true", "True", " 1 ", "yes", "ON" ): assert lt.read_enabled( reader=lambda k, w=word: w ) is True
    for word in ( "false", "0", "", "maybe", None ): assert lt.read_enabled( reader=lambda k, w=word: w ) is False


def test_read_persona_strips_and_falls_back_to_the_default():
    assert lt.read_persona( "k", "d", reader=lambda k: " tiffany " ) == "tiffany"
    assert lt.read_persona( "k", "d", reader=lambda k: "  " ) == "d"
    assert lt.read_persona( "k", "d", reader=lambda k: None ) == "d"


def test_a_reader_that_raises_reads_as_absent():
    def broken( key ): raise OSError( "unreadable" )
    assert lt.read_value( lt.CAP_KEY, reader=broken ) is None
    assert lt.read_enabled( reader=broken ) is False


def test_the_live_disk_reader_reads_the_configuration_file_fresh( tmp_path, monkeypatch ):
    from lupin_mcp import fleet_size_cap
    ini = tmp_path / "lupin-app.ini"
    ini.write_text( "[Lupin: Development]\nwiki librarian tick enabled = true\nwiki librarian mobile owner persona = rio\n" )
    monkeypatch.setattr( fleet_size_cap, "config_file_path", lambda: str( ini ) )
    assert lt.read_enabled() is True and lt.read_persona( lt.MOBILE_OWNER_KEY, "d" ) == "rio"
    ini.write_text( "[Lupin: Development]\nwiki librarian tick enabled = false\n" )
    assert lt.read_enabled() is False and lt.read_persona( lt.MOBILE_OWNER_KEY, "d" ) == "d"


def test_a_switched_off_tick_builds_nothing_reads_nothing_and_returns_its_own_code( cron, tmp_path, monkeypatch ):
    def must_not_run( *a, **k ): raise AssertionError( "the tick was off, so this must not run" )
    monkeypatch.setattr( lt.build_mod, "ensure", must_not_run )
    code, out, _ = run_main( [ "--force" ], cron, tmp_path, monkeypatch, make_librarian=must_not_run, export_fn=must_not_run, enabled_fn=lambda: False )
    assert code == lt.EXIT_DISABLED == 3 and json.loads( out ) == { "ran": False, "reason": "switched off" }
    assert not ( tmp_path / "data" / "lupin" / "reuse-review" / "librarian" / lt.STATE_NAME ).exists()
    log = ( tmp_path / "data" / "lupin" / "reuse-review" / "librarian" / lt.LOG_NAME ).read_text()
    assert "switched off" in log


def test_main_writes_the_misses_file_to_the_data_folder_unless_told_otherwise( cron, tmp_path, monkeypatch, pipeline ):
    written = []
    run_main( [ "--force" ], cron, tmp_path, monkeypatch, make_librarian=lambda env, pending, log: FakeLibrarian(),
              export_fn=lambda rows, path: written.append( path ) or report(), enabled_fn=lambda: True )
    run_main( [ "--force", "--misses-out", str( tmp_path / "elsewhere.jsonl" ) ], cron, tmp_path, monkeypatch, make_librarian=lambda env, pending, log: FakeLibrarian(),
              export_fn=lambda rows, path: written.append( path ) or report(), enabled_fn=lambda: True )
    assert written[ 0 ].endswith( os.path.join( "librarian", lt.MISSES_NAME ) ) and "wiki" not in written[ 0 ]
    assert written[ 1 ] == str( tmp_path / "elsewhere.jsonl" )


def test_skipped_blocks_are_logged_with_title_and_reason( tmp_path, pipeline ):
    lines = []
    skipped = [ { "title": "[LUPIN] wiki-librarian miss: a.b", "reason": "not JSON: bad" } ]
    code, summary = lt.run_tick( "r", str( tmp_path ), None, FakeLibrarian(), lambda rows, path: report( 2, skipped ), str( tmp_path / "out" / "m.jsonl" ),
                                 str( tmp_path / "s.json" ), NOON, log=lines.append )
    assert code == 0 and summary[ "misses" ] == 2
    assert any( "miss block skipped: [LUPIN] wiki-librarian miss: a.b: not JSON: bad" in line for line in lines )
    assert ( tmp_path / "out" ).is_dir()


def test_a_refused_empty_export_or_an_unwritable_folder_ends_the_run_with_one_and_records_nothing( tmp_path, pipeline ):
    state = str( tmp_path / "s.json" )
    def refuse( rows, path ): raise ValueError( "refusing to replace a populated file with an empty export" )
    code, summary = lt.run_tick( "r", str( tmp_path ), None, FakeLibrarian(), refuse, str( tmp_path / "m.jsonl" ), state, NOON, log=lambda line: None )
    assert code == 1 and "refusing" in summary[ "reason" ] and not os.path.exists( state )
    blocker = tmp_path / "blocker"
    blocker.write_text( "a file" )
    code, summary = lt.run_tick( "r", str( tmp_path ), None, FakeLibrarian(), lambda r, p: report(), str( blocker / "sub" / "m.jsonl" ), state, NOON, log=lambda line: None )
    assert code == 1 and summary[ "ran" ] is False and not os.path.exists( state )


def test_a_missing_wiki_folder_refuses_before_sync_and_touches_nothing( tmp_path, pipeline ):
    state, lines, lib = str( tmp_path / "state.json" ), [], FakeLibrarian()
    code, summary = lt.run_tick( "r", str( tmp_path / "no-wiki" ), None, lib, lambda r, p: report(), "m", state, NOON, log=lines.append )
    assert code == 1 and summary[ "ran" ] is False and "no capability page" in summary[ "reason" ]
    assert lib.seen is None and not os.path.exists( state )
    assert any( "no capability page" in line for line in lines )


def test_an_index_with_no_symbols_refuses_before_sync_and_touches_nothing( tmp_path, pipeline, monkeypatch ):
    monkeypatch.setattr( lt.build_mod, "read_header", lambda gen: { "symbols_sha": "idx-sha", "counts": { "symbols": 0 } } )
    state, lines, lib = str( tmp_path / "state.json" ), [], FakeLibrarian()
    code, summary = lt.run_tick( "r", str( tmp_path ), None, lib, lambda r, p: report(), "m", state, NOON, log=lines.append )
    assert code == 1 and "no symbols" in summary[ "reason" ]
    assert lib.seen is None and not os.path.exists( state )


def test_both_reads_ask_for_parked_rows_with_the_routes_own_parameter_names():
    import inspect
    from cosa.rest.routers.tasks import query_tasks as route
    parked = ( True, 200, { "tasks": [ dict( row( 7 ), status="parked" ) ], "has_more": False } )
    client = Client( { ( None, None, 0 ): parked, ( None, "true", 0 ): parked } )
    store  = lt.LiveStore( {}, "k", client )
    ok, _, body = store.query( "k" )
    assert ok and [ r[ "id" ] for r in body[ "tasks" ] ] == [ "id-7" ]
    assert client.calls[ 0 ][ 1 ][ "hide_parked" ] == "false"
    sent = { key for _, params in client.calls for key in params }
    client.calls.clear()
    assert store.query_all( "k" )[ 0 ]
    assert client.calls[ 0 ][ 1 ][ "hide_parked" ] == "false" and client.calls[ 0 ][ 1 ][ "include_terminal" ] == "true"
    sent |= { key for _, params in client.calls for key in params }
    assert sent <= set( inspect.signature( route ).parameters ), sent - set( inspect.signature( route ).parameters )


def test_the_shell_wrapper_header_lists_every_exit_code_the_tick_returns():
    header = ( pathlib.Path( __file__ ).resolve().parents[ 2 ] / "scripts" / "wiki-librarian-tick.sh" ).read_text().split( "set -uo" )[ 0 ]
    assert "3 switched off" in header


def test_an_unreadable_configuration_file_is_logged_as_a_read_failure_not_as_a_false_switch( cron, tmp_path, monkeypatch ):
    from lupin_mcp import fleet_cap_ini_io
    def denied( path, key ): raise OSError( "permission denied" )
    monkeypatch.setattr( fleet_cap_ini_io, "read_value_from_disk", denied )
    code, _, _ = run_main( [ "--force" ], cron, tmp_path, monkeypatch )
    assert code == lt.EXIT_DISABLED
    log = ( tmp_path / "data" / "lupin" / "reuse-review" / "librarian" / lt.LOG_NAME ).read_text()
    assert "could not read" in log and "permission denied" in log and "is not true" not in log
    def denied_key( key ): raise OSError( "permission denied" )
    errors = []
    assert lt.read_enabled( reader=denied_key, errors=errors ) is False and errors == [ "permission denied" ]


def test_a_refused_empty_export_log_line_says_how_to_clear_it( tmp_path, pipeline ):
    lines = []
    def refuse( rows, path ): raise ValueError( "refusing to replace a populated file with an empty export" )
    path = str( tmp_path / "m.jsonl" )
    lt.run_tick( "r", str( tmp_path ), None, FakeLibrarian(), refuse, path, str( tmp_path / "s.json" ), NOON, log=lines.append )
    line = [ l for l in lines if "could not write the misses file" in l ][ 0 ]
    assert "move " + path + " aside" in line


# ── the tag, owner and key parameters another job reuses ────────────────────


def test_merge_lines_and_status_text_work_on_the_tag_they_are_given():
    other = "0 * * * * keep\n17 10 * * * lib " + lt.CRON_TAG + "\n"
    mine  = [ "47 10 * * * x # other-tool", "@reboot y # other-tool" ]
    merged = lt.merge_lines( other, mine, "# other-tool" )
    assert merged == other + "\n".join( mine ) + "\n"
    assert lt.merge_lines( merged, [], "# other-tool" ) == other
    assert lt.status_text( merged, "# other-tool" ) == "installed: 2 lines"
    assert lt.status_text( merged ) == "partly installed: 1 lines"


def test_edit_crontab_records_the_owner_it_is_given_and_only_touches_its_tag( cron ):
    lt.edit_crontab( [ "1 1 * * * a # t" ], cron[ "env" ], cron[ "cmd" ], str( cron[ "backups" ] ), NOON, tag="# t", owner="some-job" )
    assert "lock-enter some-job" in cron[ "log" ].read_text()
    lt.edit_crontab( lt.cron_lines( "/m", "/p", "/l" ), cron[ "env" ], cron[ "cmd" ], str( cron[ "backups" ] ), NOON )
    text = cron[ "file" ].read_text()
    assert "# t" in text and lt.CRON_TAG in text and "lock-enter wiki-librarian-tick" in cron[ "log" ].read_text()


def test_read_enabled_reads_the_key_it_is_given():
    seen = []
    assert lt.read_enabled( reader=lambda k: seen.append( k ) or "on", key="some other key" ) is True
    assert seen == [ "some other key" ]


def test_a_vector_check_puts_its_verdict_on_the_report_and_the_tick_still_records_its_day( tmp_path, pipeline ):
    state = str( tmp_path / "state.json" )
    code, summary = lt.run_tick( "r", str( tmp_path ), None, FakeLibrarian(), lambda r, p: report(), "m", state, NOON,
                                 vector_check=lambda: { "stale": True, "reasons": [ "old" ], "age_hours": 50 } )
    assert code == 0 and summary[ "vector_status" ] == { "stale": True, "reasons": [ "old" ] }
    assert lt.read_state( state )[ "last_run_date" ] == "2026-10-14"


def test_a_tick_with_no_vector_check_has_no_vector_status( tmp_path, pipeline ):
    code, summary = lt.run_tick( "r", str( tmp_path ), None, FakeLibrarian(), lambda r, p: report(), "m", str( tmp_path / "s.json" ), NOON )
    assert "vector_status" not in summary


@pytest.mark.parametrize( "error", [ OSError( "disk full" ), ValueError( "bad header" ) ] )
def test_a_vector_check_that_fails_is_logged_and_does_not_fail_the_tick( tmp_path, pipeline, error ):
    def broken(): raise error
    lines = []
    code, summary = lt.run_tick( "r", str( tmp_path ), None, FakeLibrarian(), lambda r, p: report(), "m", str( tmp_path / "s.json" ), NOON,
                                 log=lines.append, vector_check=broken )
    assert code == 0 and "vector_status" not in summary
    assert any( "vector status check failed" in line and str( error ) in line for line in lines )


@pytest.mark.parametrize( "switch", [ True, False ] )
def test_main_runs_the_vector_check_whether_or_not_the_vector_refresh_switch_is_on( cron, tmp_path, monkeypatch, pipeline, switch ):
    from cosa.repo.symindex import vector_refresh, vector_status
    keys, seen = [], []
    def reader( reader=None, errors=None, key=lt.ENABLED_KEY ): keys.append( key ); return switch
    monkeypatch.setattr( lt, "read_enabled", reader )
    monkeypatch.setattr( vector_status, "check", lambda root, now, **kw: seen.append( kw[ "librarian" ] ) or { "stale": True, "reasons": [ "old" ] } )
    lib = FakeLibrarian()
    code, out, _ = run_main( [ "--force" ], cron, tmp_path, monkeypatch, make_librarian=lambda env, pending, log: lib,
                             export_fn=lambda rows, path: report(), enabled_fn=lambda: True )
    assert vector_refresh.ENABLED_KEY not in keys
    assert seen == [ lib ] and json.loads( out )[ "vector_status" ] == { "stale": True, "reasons": [ "old" ] }


def test_read_value_is_the_public_reader_and_gives_the_raw_text_the_reader_returns_or_none():
    seen = []
    assert lt.read_value( "some key", reader=lambda k: seen.append( k ) or " raw text " ) == " raw text "
    assert seen == [ "some key" ]
    errors = []
    def broken( key ): raise OSError( "ini gone" )
    assert lt.read_value( "some key", reader=broken, errors=errors ) is None and errors == [ "ini gone" ]


# ---- the lupin-mobile corpus ----

MOBILE_ROOT = "/m/lupin-mobile"


def mobile_corpus( **over ):
    return { "root": MOBILE_ROOT, "wiki_dir": MOBILE_ROOT + "/src/docs/wiki", "index_dir": "/idx/lupin-mobile", "owner": "tiffany", "manager": "tiffany", **over }


def test_read_mobile_corpus_is_off_when_the_root_is_blank_and_no_sibling_folder_exists( tmp_path ):
    ( tmp_path / "lupin" ).mkdir()
    assert lt.read_mobile_corpus( reader=lambda k: None, lupin_root=str( tmp_path / "lupin" ) ) is None
    assert lt.read_mobile_corpus( reader=lambda k: "  ", lupin_root=str( tmp_path / "lupin" ) ) is None


def test_a_blank_root_defaults_to_the_lupin_mobile_sibling_of_the_lupin_checkout( tmp_path ):
    ( tmp_path / "lupin" ).mkdir()
    ( tmp_path / "lupin-mobile" ).mkdir()
    corpus = lt.read_mobile_corpus( reader=lambda k: None, lupin_root=str( tmp_path / "lupin" ) )
    assert corpus[ "root" ] == str( tmp_path / "lupin-mobile" ) and corpus[ "wiki_dir" ] == str( tmp_path / "lupin-mobile" / "src" / "docs" / "wiki" )
    assert corpus[ "owner" ] == "tiffany" and corpus[ "index_dir" ] is None


def test_a_blank_root_without_lupin_root_derives_the_sibling_from_the_project_root( tmp_path, monkeypatch ):
    import cosa.utils.util as cu
    ( tmp_path / "lupin" ).mkdir()
    ( tmp_path / "lupin-mobile" ).mkdir()
    monkeypatch.setattr( cu, "get_project_root", lambda: str( tmp_path / "lupin" ) )
    assert lt.read_mobile_corpus( reader=lambda k: None )[ "root" ] == str( tmp_path / "lupin-mobile" )


def test_a_configured_root_wins_over_the_sibling_default( tmp_path ):
    ( tmp_path / "lupin" ).mkdir()
    ( tmp_path / "lupin-mobile" ).mkdir()
    assert lt.read_mobile_corpus( reader={ lt.MOBILE_ROOT_KEY: "/elsewhere" }.get, lupin_root=str( tmp_path / "lupin" ) )[ "root" ] == "/elsewhere"


def test_read_mobile_corpus_defaults_the_owner_to_tiffany_the_manager_to_the_owner_and_the_index_to_none():
    corpus = lt.read_mobile_corpus( reader={ lt.MOBILE_ROOT_KEY: MOBILE_ROOT }.get )
    assert corpus == { "root": MOBILE_ROOT, "wiki_dir": os.path.join( MOBILE_ROOT, "src", "docs", "wiki" ), "index_dir": None,
                       "owner": "tiffany", "manager": "tiffany" }
    other = lt.read_mobile_corpus( reader={ lt.MOBILE_ROOT_KEY: MOBILE_ROOT, lt.MOBILE_INDEX_KEY: " /idx ", lt.MOBILE_OWNER_KEY: "rio",
                                            lt.MOBILE_MANAGER_KEY: "cheech" }.get )
    assert other[ "index_dir" ] == "/idx" and other[ "owner" ] == "rio" and other[ "manager" ] == "cheech"


def test_read_mobile_corpus_reads_the_ini_file_fresh( tmp_path, monkeypatch ):
    import cosa.utils.util as cu
    from lupin_mcp import fleet_size_cap
    ( tmp_path / "lupin" ).mkdir()
    monkeypatch.setattr( cu, "get_project_root", lambda: str( tmp_path / "lupin" ) )  # no lupin-mobile sibling, whatever the host has
    ini = tmp_path / "lupin-app.ini"
    ini.write_text( f"[Lupin: Development]\n{lt.MOBILE_ROOT_KEY} = {MOBILE_ROOT}\n{lt.MOBILE_OWNER_KEY} = rio\n" )
    monkeypatch.setattr( fleet_size_cap, "config_file_path", lambda: str( ini ) )
    assert lt.read_mobile_corpus()[ "owner" ] == "rio"
    ini.write_text( "[Lupin: Development]\n" )
    assert lt.read_mobile_corpus() is None


@pytest.fixture
def mobile_wiki( tmp_path, monkeypatch ):
    wiki = tmp_path / "mobile" / "src" / "docs" / "wiki"
    ( wiki / "capabilities" ).mkdir( parents=True )
    ( wiki / "capabilities" / "a.md" ).write_text( "# a\n" )
    seen = {}
    monkeypatch.setattr( lt.build_mod, "ensure", lambda root, out, spec=None: seen.update( root=root, out=out ) or "mobile-gen" )
    monkeypatch.setattr( lt.build_mod, "read_header", lambda gen: { "symbols_sha": "dart-sha", "counts": { "symbols": 9 } } )
    monkeypatch.setattr( lt, "queue", lambda wiki_dir, gen: seen.update( wiki=str( wiki_dir ), gen=gen ) or [ { "kind": "orphan" } ] * 16 )
    return types.SimpleNamespace( corpus=mobile_corpus( root=str( tmp_path / "mobile" ), wiki_dir=str( wiki ) ), seen=seen )


def test_run_mobile_builds_the_dart_index_lints_its_wiki_and_syncs_with_the_dart_sha( mobile_wiki ):
    lib = FakeLibrarian()
    ok, summary = lt.run_mobile( mobile_wiki.corpus, lib, lambda line: None )
    assert ok is True and summary[ "findings" ] == 16 and summary[ "created" ] == 1
    assert mobile_wiki.seen[ "root" ] == mobile_wiki.corpus[ "root" ] and mobile_wiki.seen[ "out" ] == "/idx/lupin-mobile"
    assert mobile_wiki.seen[ "wiki" ] == mobile_wiki.corpus[ "wiki_dir" ] and mobile_wiki.seen[ "gen" ] == "mobile-gen"
    assert lib.index_sha == "dart-sha" and len( lib.seen ) == 16


def test_run_mobile_without_an_index_dir_uses_the_default_folder_for_that_repo( mobile_wiki, monkeypatch ):
    monkeypatch.setattr( lt.paths, "default_out_dir", lambda root: "default-for-" + str( root ) )
    lt.run_mobile( { **mobile_wiki.corpus, "index_dir": None }, FakeLibrarian(), lambda line: None )
    assert mobile_wiki.seen[ "out" ] == "default-for-" + mobile_wiki.corpus[ "root" ]


def test_run_mobile_refuses_a_wiki_with_no_capability_page_before_building_anything( tmp_path, monkeypatch ):
    def must_not_run( *a, **k ): raise AssertionError( "refused first" )
    monkeypatch.setattr( lt.build_mod, "ensure", must_not_run )
    lines = []
    ok, summary = lt.run_mobile( mobile_corpus( wiki_dir=str( tmp_path / "none" ) ), FakeLibrarian(), lines.append )
    assert ok is False and summary == { "reason": "no capability page" } and "lupin-mobile corpus refused" in lines[ 0 ]


def test_run_mobile_refuses_an_index_with_no_symbols_before_the_sync( mobile_wiki, monkeypatch ):
    monkeypatch.setattr( lt.build_mod, "read_header", lambda gen: { "symbols_sha": "x", "counts": { "symbols": 0 } } )
    lib, lines = FakeLibrarian(), []
    ok, summary = lt.run_mobile( mobile_wiki.corpus, lib, lines.append )
    assert ok is False and summary[ "reason" ] == "no symbols in the index" and lib.seen is None and "no symbols" in lines[ 0 ]


def test_run_mobile_reports_an_unreadable_store_as_not_ok( mobile_wiki ):
    lines = []
    ok, summary = lt.run_mobile( mobile_wiki.corpus, FakeLibrarian( error=RuntimeError( "down" ) ), lines.append )
    assert ok is False and summary == { "reason": "down" } and "could not finish: down" in lines[ 0 ]


def test_a_tick_shows_both_corpora_in_one_summary( tmp_path, pipeline ):
    code, summary = lt.run_tick( "r", str( tmp_path ), None, FakeLibrarian(), lambda r, p: report(), "m", str( tmp_path / "s.json" ), NOON,
                                 mobile=lambda: ( True, { "findings": 16, "pending": 0 } ) )
    assert code == 0 and summary[ "findings" ] == 2 and summary[ "lupin_mobile" ] == { "findings": 16, "pending": 0 }
    assert lt.read_state( str( tmp_path / "s.json" ) )[ "last_run_date" ] == "2026-10-14"


def test_a_tick_without_a_mobile_corpus_has_no_lupin_mobile_key( tmp_path, pipeline ):
    code, summary = lt.run_tick( "r", str( tmp_path ), None, FakeLibrarian(), lambda r, p: report(), "m", str( tmp_path / "s.json" ), NOON )
    assert code == 0 and "lupin_mobile" not in summary


def test_held_mobile_rows_make_the_exit_code_two( tmp_path, pipeline ):
    code, summary = lt.run_tick( "r", str( tmp_path ), None, FakeLibrarian(), lambda r, p: report(), "m", str( tmp_path / "s.json" ), NOON,
                                 mobile=lambda: ( True, { "findings": 16, "pending": 3 } ) )
    assert code == 2 and summary[ "lupin_mobile" ][ "pending" ] == 3


def test_a_failed_mobile_corpus_returns_one_and_leaves_the_state_so_the_next_tick_retries( tmp_path, pipeline ):
    state = str( tmp_path / "s.json" )
    code, summary = lt.run_tick( "r", str( tmp_path ), None, FakeLibrarian(), lambda r, p: report(), "m", state, NOON,
                                 mobile=lambda: ( False, { "reason": "no symbols in the index" } ) )
    assert code == 1 and summary == { "ran": False, "reason": "lupin-mobile: no symbols in the index" }
    assert lt.read_state( state ) == {}


def test_live_mobile_librarian_routes_rows_to_the_mobile_owner_key_and_title_prefix( monkeypatch, tmp_path ):
    from lupin_cli.claude_code.hooks.lib import task_store_client, task_store_settings
    monkeypatch.setattr( task_store_settings, "load_task_store_settings", lambda: { "api_base_url": "http://x", "timeout_seconds": 1.0 } )
    monkeypatch.setattr( task_store_client, "read_api_key", lambda: "k" )
    monkeypatch.setattr( lt, "read_value", lambda key, reader=None: { lt.CAP_KEY: "4" }.get( key ) )
    sent = []
    monkeypatch.setattr( lt, "notify_owner", lambda persona, text, environ, project: sent.append( ( persona, text, project ) ) or True )
    lib = lt._live_mobile_librarian( mobile_corpus( owner="tiffany", manager="rio" ), {}, str( tmp_path / "p.jsonl" ), lambda line: None )
    assert lib.owner == "tiffany" and lib.manager == "rio" and lib.max_creates == 4
    assert lib.correlation_key == lq.MOBILE_CORRELATION_KEY and lib.rollup_prefix == lq.MOBILE_ROLLUP_PREFIX
    assert isinstance( lib.store, lt.LiveStore )
    lib.notify( "held" )
    assert sent == [ ( "rio", "held", "lupin-mobile" ) ] and lib.project == "lupin-mobile"
    lupin = lt._live_librarian( {}, str( tmp_path / "q.jsonl" ), lambda line: None, context(), { "job": "wiki-librarian-lupin" } )
    assert lupin.owner == "cheech" and lupin.correlation_key == lq.CORRELATION_KEY and lupin.rollup_prefix == lq.ROLLUP_PREFIX


def test_live_mobile_librarian_turns_configured_display_names_into_persona_keys( monkeypatch, tmp_path ):
    monkeypatch.setattr( lt, "_live_store", lambda: "store" )
    sent = []
    monkeypatch.setattr( lt, "notify_owner", lambda persona, text, environ, project: sent.append( persona ) or True )
    lib = lt._live_mobile_librarian( mobile_corpus( owner="María", manager="Mr. Radio" ), {}, str( tmp_path / "p.jsonl" ), lambda line: None )
    lib.notify( "held" )
    assert ( lib.owner, lib.manager, sent ) == ( "maria", "mr radio", [ "mr radio" ] )


def test_main_runs_the_mobile_corpus_with_its_own_pending_file_and_reports_it( cron, tmp_path, monkeypatch, pipeline ):
    ( tmp_path / "mobile-wiki" / "capabilities" ).mkdir( parents=True )
    ( tmp_path / "mobile-wiki" / "capabilities" / "m.md" ).write_text( "# m\n" )
    pending = []
    mobile  = FakeLibrarian( counts={ "created": 2, "amended": 0, "unchanged": 0, "cleared": 0, "waiting": 0, "deferred": 0, "pending": 0 } )
    code, out, _ = run_main( [ "--force" ], cron, tmp_path, monkeypatch, make_librarian=lambda env, p, log: FakeLibrarian(),
                             export_fn=lambda rows, path: report(), enabled_fn=lambda: True,
                             mobile_corpus_fn=lambda: mobile_corpus( wiki_dir=str( tmp_path / "mobile-wiki" ) ),
                             make_mobile_librarian=lambda corpus, env, p, log: pending.append( ( corpus[ "owner" ], p ) ) or mobile )
    assert code == 0 and json.loads( out )[ "lupin_mobile" ][ "created" ] == 2
    assert pending[ 0 ][ 0 ] == "tiffany" and pending[ 0 ][ 1 ].endswith( lt.MOBILE_PENDING_NAME ) and lt.PENDING_NAME not in pending[ 0 ][ 1 ]


def test_main_logs_that_the_mobile_corpus_is_skipped_when_its_root_is_not_set( cron, tmp_path, monkeypatch, pipeline ):
    monkeypatch.setattr( lt, "read_value", lambda key, reader=None, errors=None: None )
    code, out, _ = run_main( [ "--force" ], cron, tmp_path, monkeypatch, make_librarian=lambda env, p, log: FakeLibrarian(),
                             export_fn=lambda rows, path: report(), enabled_fn=lambda: True, mobile_corpus_fn=None )
    assert code == 0 and "lupin_mobile" not in json.loads( out )
    log = ( tmp_path / "data" / "lupin" / "reuse-review" / "librarian" / lt.LOG_NAME ).read_text()
    assert f"lupin-mobile corpus skipped: {lt.MOBILE_ROOT_KEY} is not set and no lupin-mobile folder sits beside {tmp_path / 'lupin'}" in log


def test_main_runs_the_sibling_lupin_mobile_when_the_root_key_is_blank( cron, tmp_path, monkeypatch, pipeline ):
    ( tmp_path / "lupin-mobile" / "src" / "docs" / "wiki" / "capabilities" ).mkdir( parents=True )
    ( tmp_path / "lupin-mobile" / "src" / "docs" / "wiki" / "capabilities" / "m.md" ).write_text( "# m\n" )
    monkeypatch.setattr( lt, "read_value", lambda key, reader=None, errors=None: None )
    monkeypatch.setenv( "DEEPILY_DATA_DIR", str( tmp_path / "data" ) )
    monkeypatch.setenv( "LUPIN_CRON_SWITCH_INI", str( tmp_path / "switches.ini" ) )
    seen = []
    out, err = io.StringIO(), io.StringIO()
    code = lt.main( [ "--force", "--root", str( tmp_path / "lupin" ), "--python", "/py" ], environ=cron[ "env" ], now=NOON, out=out, err=err,
                    crontab_cmd=cron[ "cmd" ], make_librarian=lambda env, p, log: FakeLibrarian(), export_fn=lambda r, p: report(),
                    enabled_fn=lambda: True, wait_fn=lambda: ( True, 0 ),
                    make_mobile_librarian=lambda corpus, env, p, log: seen.append( corpus[ "root" ] ) or FakeLibrarian() )
    assert code == 0 and seen == [ str( tmp_path / "lupin-mobile" ) ] and "lupin_mobile" in json.loads( out.getvalue() )


def test_status_text_takes_the_number_or_numbers_of_lines_that_count_as_a_full_install():
    three = "\n".join( f"{n} {lt.CRON_TAG}" for n in range( 3 ) )
    assert lt.status_text( three, lt.CRON_TAG, 3 ) == "installed: 3 lines" and lt.status_text( three ) == "partly installed: 3 lines"
    assert lt.status_text( three, lt.CRON_TAG, ( 3, 4 ) ) == "installed: 3 lines" and lt.status_text( three, lt.CRON_TAG, ( 4, 5 ) ) == "partly installed: 3 lines"


def _summaries( tmp_path ):
    """Ensures: returns every job-summary.json the run left under the test data folder, parsed."""
    return [ json.loads( p.read_text() ) for p in ( tmp_path / "data" ).rglob( "job-summary.json" ) ]


def test_main_leaves_a_job_summary_of_a_finished_tick_and_of_a_switched_off_one( cron, tmp_path, monkeypatch, pipeline ):
    run_main( [], cron, tmp_path, monkeypatch, make_librarian=lambda env, pending, log: FakeLibrarian(), export_fn=lambda rows, path: report(), enabled_fn=lambda: True )
    got = _summaries( tmp_path )[ 0 ]
    assert got[ "job" ] == "wiki-librarian-lupin" and got[ "last_attempt" ][ "outcome" ] == "clean" and got[ "scan_debt" ][ "unit" ] == "findings"
    run_main( [], cron, tmp_path, monkeypatch, enabled_fn=lambda: False )
    assert _summaries( tmp_path )[ 0 ][ "last_attempt" ][ "outcome" ] == "skipped" and _summaries( tmp_path )[ 0 ][ "last_attempt" ][ "failure" ] == "switched off"


def test_main_records_a_crashed_tick_as_failed_and_still_raises( cron, tmp_path, monkeypatch ):
    def crash( *a, **k ): raise RuntimeError( "boom" )
    monkeypatch.setattr( lt, "run_tick", crash )
    with pytest.raises( RuntimeError, match="boom" ):
        run_main( [], cron, tmp_path, monkeypatch, make_librarian=lambda env, pending, log: FakeLibrarian(), export_fn=lambda rows, path: report(), enabled_fn=lambda: True )
    last = _summaries( tmp_path )[ 0 ][ "last_attempt" ]
    assert last[ "outcome" ] == "failed" and last[ "failure" ] == "RuntimeError: boom" and last[ "stage" ] == "tick"


def test_the_retired_install_text_is_pinned_to_a_literal():
    assert lt.install_moved_text( "/m" ) == (
        "--install is retired: one tool writes every Lupin cron line from src/conf/job-registry.json. From the main checkout, with PLANNING_IS_PROMPTING_ROOT set, run:\n"
        "  cd /m && LUPIN_ROOT=/m PYTHONPATH=/m/src .venv/bin/python -m lupin_mcp.cron_generate --install" )


def test_manage_cron_runs_the_four_verbs_for_any_job( monkeypatch ):
    import types
    said, edits = [], []
    def verbs( **kw ): return types.SimpleNamespace( **{ "install": False, "status": False, "uninstall": False, **kw } )
    def run( args, cmd, text=None ):
        return lt.manage_cron( args, "/r", {}, "now", said.append, said.append, cmd, "/b", "# t", "own", 2, "job-x", lambda: text )
    shell = [ sys.executable, "-c", "print('a # t'); print('b # t')", "--" ]
    assert run( verbs( install=True ), None ) == 1 and "cron_generate --install" in said[ -1 ]
    assert run( verbs( status=True ), shell[ :3 ] ) == 0 and said[ -1 ] == "installed: 2 lines"
    assert run( verbs( status=True ), [ sys.executable, "-c", "import sys; sys.exit(1)" ] ) == 0 and said[ -1 ] == "not installed"
    monkeypatch.setattr( lt, "edit_crontab", lambda lines, env, cmd, backup, now, tag, owner: edits.append( ( lines, backup, tag, owner ) ) )
    assert run( verbs( uninstall=True ), shell ) == 0 and edits == [ ( [], "/b", "# t", "own" ) ] and said[ -1 ] == "uninstalled"
    assert run( verbs(), shell, "the lines" ) == 0 and said[ -1 ] == "the lines"
    def refuse( *a, **k ): raise lt.InstallRefused( "no lock" )
    monkeypatch.setattr( lt, "edit_crontab", refuse )
    assert run( verbs( uninstall=True ), shell ) == 1 and said[ -1 ] == "job-x: no lock"


@pytest.mark.parametrize( "trigger, forced", [ ( "hand", True ), ( "cron", False ), ( "boot", False ), ( None, False ) ] )
def test_a_run_now_press_forces_the_tick_and_a_scheduled_run_does_not( cron, tmp_path, monkeypatch, pipeline, trigger, forced ):
    seen = []
    monkeypatch.setattr( lt, "run_tick", lambda *a, **k: seen.append( k[ "force" ] ) or ( 0, { "ran": False, "reason": "not due" } ) )
    if trigger is not None: monkeypatch.setitem( cron[ "env" ], "LUPIN_JOB_TRIGGER", trigger )
    run_main( [], cron, tmp_path, monkeypatch, make_librarian=lambda env, pending, log: FakeLibrarian(), export_fn=lambda rows, path: report(), enabled_fn=lambda: True )
    assert seen == [ forced ]


# ---- a second repo's own run ----

SCRATCH_ROW = { "job": "wiki-librarian-scratch-app", "repo": "scratch-app", "correlation_key": lq.MOBILE_CORRELATION_KEY, "rollup_prefix": lq.MOBILE_ROLLUP_PREFIX }
NAMED       = { "LUPIN_JOB_NAME": SCRATCH_ROW[ "job" ] }


def finding_of( package ): return { "kind": "orphan", "symbol": f"{package}.f", "package": package }


@pytest.fixture
def second_repo( cron, tmp_path, monkeypatch, pipeline ):
    """
    Run a real tick and librarian on a registered second repo, with a store holding old rows.

    Ensures:
        - the store holds one rollup under the old mobile title and key, and one of Lupin's rollups
        - the vector check is a stand-in that keeps the title prefix it was given; the store answers the miss export with no rows
    """
    from cosa.repo.symindex import vector_status
    from test_librarian_queue import FakeStore
    root = tmp_path / "scratch-app"
    ( root / "docs" / "wiki" / "capabilities" ).mkdir( parents=True )
    ( root / "docs" / "wiki" / "capabilities" / "a.md" ).write_text( "# a\n" )
    ( root / "docs" / "wiki" / "capabilities" / "b.md" ).write_text( "# b\n" )
    monkeypatch.setenv( "DEEPILY_DATA_DIR", str( tmp_path / "data" ) )
    monkeypatch.setattr( lt.chs, "repo_context", lambda given: context( "scratch-app", triage_owner="Sam", accountable_manager="Sam", settings={ "wiki_dir": "docs/wiki" } ) )
    monkeypatch.setattr( lt.jr, "load_registry", lambda given: { "jobs": [ SCRATCH_ROW ] } )
    from cosa.repo.symindex.candidates import storage_paths
    wiki_key = lt.chs.repo_key( "scratch-app", lt.chs.WIKI_DIR_KIND )
    monkeypatch.setattr( storage_paths, "build_config", lambda: types.SimpleNamespace( get=lambda key, default=None, **k: "docs/wiki" if key == wiki_key else default ) )
    monkeypatch.setattr( lt, "queue", lambda wiki, gen: seen.update( wiki=str( wiki ) ) or [ finding_of( "old.pkg" ), finding_of( "new.pkg" ) ] )
    monkeypatch.setattr( vector_status, "check", lambda root, now, **kw: seen.update( prefix=kw[ "other_title_prefix" ] ) or { "stale": False, "reasons": [] } )
    old_title, old_body = lq.render_rollup( "old.pkg", [ finding_of( "old.pkg" ) ], lq.MOBILE_ROLLUP_PREFIX )
    lupin_title, lupin_body = lq.render_rollup( "cosa.gone", [ finding_of( "cosa.gone" ) ] )
    seen  = {}
    store = FakeStore( rows=[ { "id": "old", "title": old_title, "body": old_body }, { "id": "lupin", "title": lupin_title, "body": lupin_body } ] )
    store.query_all = lambda key: seen.update( exported_key=key ) or ( True, 200, { "tasks": [] } )
    monkeypatch.setattr( lt, "_live_store", lambda: store )
    out, err = io.StringIO(), io.StringIO()
    def must_not_run( *a, **k ): raise AssertionError( "another repo's run reads no second corpus" )
    def tick( environ=None, argv=( "--force", ) ):
        return lt.main( [ *argv, "--root", str( root ) ], environ={ **cron[ "env" ], **( NAMED if environ is None else environ ) }, now=NOON, out=out, err=err, crontab_cmd=cron[ "cmd" ],
                        enabled_fn=lambda: True, mobile_corpus_fn=must_not_run, wait_fn=lambda: ( True, 0 ) )
    return types.SimpleNamespace( root=root, store=store, tick=tick, out=out, err=err, seen=seen, folder=tmp_path / "data" / "scratch-app" / "reuse-review" / "librarian" )


def test_a_second_repos_tick_files_under_its_own_project_owner_wiki_and_key( second_repo ):
    assert second_repo.tick() == 0
    summary = json.loads( second_repo.out.getvalue() )
    assert ( summary[ "pages" ], summary[ "misses" ], summary[ "vector_status" ], "lupin_mobile" in summary ) == ( 2, 0, { "stale": False, "reasons": [] }, False )
    assert second_repo.seen[ "exported_key" ] == lq.MOBILE_CORRELATION_KEY and second_repo.seen[ "prefix" ] == context( "scratch-app" )[ "title_prefix" ]
    assert second_repo.seen[ "wiki" ] == str( second_repo.root / "docs" / "wiki" ) and second_repo.store.queried == lq.MOBILE_CORRELATION_KEY
    assert [ ( r[ "project" ], r[ "owner_persona" ], r[ "accountable_manager" ], r[ "correlation_key" ] ) for r in second_repo.store.created ] == [ ( "scratch-app", "sam", "sam", lq.MOBILE_CORRELATION_KEY ) ]


def test_an_old_row_under_the_same_title_and_key_gets_no_second_row_and_lupins_rows_are_untouched( second_repo ):
    second_repo.tick()
    assert [ r[ "title" ] for r in second_repo.store.created ] == [ lq.MOBILE_ROLLUP_PREFIX + "new.pkg" ], "old.pkg already has its row"
    assert [ item for item, _ in second_repo.store.amended ] == [], "Lupin's rollup is neither amended nor marked cleared"


def test_a_typed_run_on_another_repo_with_no_job_name_is_refused_before_the_store_is_read( second_repo ):
    assert second_repo.tick( environ={} ) == 1
    assert "no LUPIN_JOB_NAME" in second_repo.err.getvalue() and not hasattr( second_repo.store, "queried" ) and second_repo.store.created == []
    assert "no LUPIN_JOB_NAME" in ( second_repo.folder / lt.LOG_NAME ).read_text()


@pytest.mark.parametrize( "missing", [ "correlation_key", "rollup_prefix" ] )
def test_another_repos_row_without_its_own_key_or_prefix_is_refused( second_repo, monkeypatch, missing ):
    monkeypatch.setattr( lt.jr, "load_registry", lambda given: { "jobs": [ { k: v for k, v in SCRATCH_ROW.items() if k != missing } ] } )
    assert second_repo.tick() == 1 and "needs correlation_key and rollup_prefix" in second_repo.err.getvalue() and second_repo.store.created == []


def test_the_live_store_builder_makes_a_plain_store_unless_given_a_class( monkeypatch ):
    from lupin_cli.claude_code.hooks.lib import task_store_client, task_store_settings
    monkeypatch.setattr( task_store_client, "read_api_key", lambda: "k" )
    monkeypatch.setattr( task_store_settings, "load_task_store_settings", lambda: { "api_base_url": "u" } )
    class Mine( lt.LiveStore ): pass
    plain, mine = lt._live_store(), lt._live_store( Mine )
    assert ( type( plain ), type( mine ) ) == ( lt.LiveStore, Mine )
    assert ( plain.settings, plain.api_key, plain.client ) == ( { "api_base_url": "u" }, "k", task_store_client )


def test_a_second_tick_started_while_one_runs_is_refused_and_touches_nothing( cron, tmp_path, monkeypatch, pipeline ):
    """Two Run now presses start two forced ticks; only one may read and write the store."""
    first, second_lib, second = FakeLibrarian(), FakeLibrarian(), []
    seams = { "enabled_fn": lambda: True }
    records = []
    monkeypatch.setattr( lt.jsa, "record_librarian", lambda folder, summary, code, now, environ=None: records.append( summary ) )

    def export_while_the_first_still_runs( rows, path ):
        second.append( run_main( [ "--force" ], cron, tmp_path, monkeypatch, make_librarian=lambda env, pending, log: second_lib,
                                 export_fn=lambda r, p: report(), **seams ) )
        return report()

    code, out, _ = run_main( [ "--force" ], cron, tmp_path, monkeypatch, make_librarian=lambda env, pending, log: first,
                             export_fn=export_while_the_first_still_runs, **seams )

    assert code == 0 and json.loads( out )[ "ran" ] is True
    second_code, second_out, _ = second[ 0 ]
    assert second_code == 0
    assert json.loads( second_out ) == { "ran": False, "reason": "another tick is already running" }
    assert second_lib.seen is None, "the second tick synced the store while the first was running"
    assert [ r[ "ran" ] for r in records ] == [ True ], "the refused tick wrote a job record over the running one's"


def test_a_finished_or_crashed_tick_frees_the_lock_for_the_next( cron, tmp_path, monkeypatch, pipeline ):
    def run( lib ):
        return run_main( [ "--force" ], cron, tmp_path, monkeypatch, make_librarian=lambda env, pending, log: lib,
                         export_fn=lambda r, p: report(), enabled_fn=lambda: True )

    with pytest.raises( KeyError ):
        run( FakeLibrarian( error=KeyError( "boom" ) ) )
    for _ in range( 2 ):
        lib = FakeLibrarian()
        assert run( lib )[ 0 ] == 0 and lib.seen is not None
