"""
Tests of lupin_mcp.vm_ticket_copier, which copies open test-VM tickets into the dev store.

No test opens a real tunnel, calls gcloud or reaches a server. The client fake stands in for the shared
task-store client's two HTTP calls and records every request; the shared pager runs for real over it.
It answers by the offset and body it was sent. A wrong parameter or body changes what the copier sees.
"""
import fcntl
import io
import json
import os
import signal
import socket
import subprocess
import types
from datetime import datetime, timezone

import pytest

from cosa.rest import task_store_rules as rules
from cosa.utils import atomic_json
from cosa.utils import process_group
from lupin_cli.claude_code.hooks.lib import task_store_client as tsc
from lupin_mcp import vm_ticket_copier as vc

NOW = datetime( 2026, 12, 5, 19, 0, tzinfo=timezone.utc )


def vm_row( n, **extra ):
    """Ensures: returns a full serialized VM row numbered n, open, in project lupin."""
    row = { "id": f"00000000-0000-4000-8000-{n:012d}", "item_class": "bug", "title": f"bug {n}", "project": "lupin",
            "body": f"body {n}", "priority": "P2", "urgency": "normal", "status": "queued",
            "correlation_key": "epic:kernel", "origin_ref": None }
    row.update( extra )
    return row


class FakeClient:
    """
    The shared task-store client, faked at its HTTP calls, recording each request.

    The VM side serves `pages` by offset. The dev side answers each create by its origin_ref from `answers`,
    201 by default. So a create that names the wrong row gets the wrong answer. query_all_pages is the real
    shared pager, run over this fake's query_tasks.
    """

    def __init__( self, pages=None, answers=None, raise_on=None, by_project=None, copies=None, events=None, closes=None ):
        """Ensures: holds the VM pages, answers, the failing call, dev copies and events."""
        self.pages, self.answers, self.raise_on, self.calls = pages or {}, answers or {}, raise_on, []
        self.by_project = by_project
        self.copies, self.events, self.closes = copies or {}, events or {}, closes or {}

    def task_events( self, settings, api_key, item_id ):
        """Ensures: records the request and returns the events held for that dev row."""
        self.calls.append( ( "GET", settings[ "api_base_url" ] + f"/api/tasks/{item_id}/events", {}, api_key ) )
        if self.raise_on == "events": return False, 500, { "detail": "no events" }
        return True, 200, { "events": self.events.get( item_id, [] ) }

    def transition_task( self, settings, api_key, item_id, payload ):
        """Ensures: records the request and answers 200, or the status held for that VM row."""
        self.calls.append( ( "POST", settings[ "api_base_url" ] + f"/api/tasks/{item_id}/transition", payload, api_key ) )
        if self.raise_on == "transition": return False, None, { "error": "refused" }
        status = self.closes.get( item_id, 200 )
        return ( True, 200, {} ) if status == 200 else ( False, status, { "detail": "the VM says no" } )

    def query_tasks( self, settings, api_key, params ):
        """Ensures: records the request and returns ( ok, status, body ) for its offset."""
        self.calls.append( ( "GET", settings[ "api_base_url" ] + "/api/tasks", dict( params ), api_key ) )
        if self.raise_on == "get": return False, None, { "error": "refused" }
        if "origin_ref" in params:
            if self.raise_on == "lookup": return False, 500, { "detail": "lookup broke" }
            copy = self.copies.get( params[ "origin_ref" ] )
            if copy and copy[ "status" ] in rules.TERMINAL_STATUSES and params.get( "include_terminal" ) != "true": copy = None
            return True, 200, page( [ copy ] if copy else [] )
        book = self.pages if self.by_project is None else self.by_project.get( params[ "project" ], {} )
        found = book.get( params[ "offset" ] )
        return ( True, 200, found ) if found is not None else ( False, 500, { "detail": "no such page" } )

    def create_task( self, settings, api_key, payload ):
        """Ensures: records the request and returns ( ok, status, body ) for its origin_ref."""
        self.calls.append( ( "POST", settings[ "api_base_url" ] + "/api/tasks", payload, api_key ) )
        if self.raise_on == "post": return False, None, { "error": "refused" }
        status = self.answers.get( payload[ "origin_ref" ], 201 )
        return ( True, status, { "id": "new" } ) if status == 201 else ( False, status, { "detail": "server says no" } )

    def query_all_pages( self, settings, api_key, params, page_size ):
        """Ensures: runs the real shared pager over this fake's query_tasks."""
        return tsc.query_all_pages( settings, api_key, params, query=self.query_tasks, page_size=page_size )


def store( base, key ):
    """Ensures: returns the ( settings, key ) pair the copier hands the client for one server."""
    return { "api_base_url": base, "timeout_seconds": vc.HTTP_TIMEOUT }, key


def page( rows, has_more=False ):
    """Ensures: returns a GET /api/tasks answer holding rows."""
    return { "tasks": rows, "count": len( rows ), "has_more": has_more }


SETTINGS = { "enabled": True, "filer": "mr radio", "projects": [ "lupin" ], "port": 18799, "key_file": "/k" }
BUILDER  = "unified-headless-wrapper-builder"
NO_DEV   = "vm ticket copier (dry run): close-back not listed, because there is no dev key\n"


# ── settings and selection ──────────────────────────────────────────────────

def test_data_dir_is_the_ticket_copier_folder_under_the_fleet_data_root( tmp_path ):
    assert vc.data_dir( str( tmp_path ) ).endswith( os.path.join( "", "ticket-copier" ) )


def test_settings_default_when_absent_and_read_each_key_when_set():
    assert vc.read_settings( lambda key: None ) == { "enabled": False, "filer": "mr radio", "projects": [ "lupin" ],
                                                      "port": 18799, "key_file": vc.DEFAULT_KEY_FILE }
    values = { vc.ENABLED_KEY: "true", vc.FILER_KEY: " maria ", vc.PROJECT_KEY: "cosa", vc.PORT_KEY: "18800", vc.KEY_FILE_KEY: "/k" }
    assert vc.read_settings( values.get ) == { "enabled": True, "filer": "maria", "projects": [ "cosa" ], "port": 18800, "key_file": "/k" }


def test_the_default_project_is_lupin_only():
    assert vc.DEFAULT_PROJECTS == ( "lupin", )


@pytest.mark.parametrize( "raw, expected", [
    ( "lupin, unified-headless-wrapper-builder", [ "lupin", BUILDER ] ),
    ( " cosa ,lupin,, cosa ",                    [ "cosa", "lupin" ] ),
    ( "lupin",                                   [ "lupin" ] ),
    ( "",                                        [ "lupin" ] ),
    ( " , ,",                                    [ "lupin" ] ),
] )
def test_the_project_key_is_a_comma_separated_list_stripped_and_without_repeats( raw, expected ):
    assert vc.parse_projects( raw ) == expected
    assert vc.read_settings( { vc.PROJECT_KEY: raw }.get )[ "projects" ] == expected


def test_the_shipped_ini_copies_lupin_only():
    import cosa.utils.util as cu
    from lupin_mcp import fleet_cap_ini_io
    shipped = fleet_cap_ini_io.read_value_from_disk( cu.get_project_root() + "/src/conf/lupin-app.ini", vc.PROJECT_KEY )
    assert shipped.strip() == "lupin"


@pytest.mark.parametrize( "raw", [ "0", "abc", "-3", "  " ] )
def test_a_port_that_is_not_a_positive_integer_takes_the_default( raw ):
    assert vc.read_settings( { vc.PORT_KEY: raw }.get )[ "port" ] == vc.DEFAULT_PORT


@pytest.mark.parametrize( "row, expected", [
    ( vm_row( 1 ),                         True ),
    ( vm_row( 1, status="parked" ),        True ),
    ( vm_row( 1, project="cosa" ),         False ),
    ( vm_row( 1, status="done" ),          False ),
    ( vm_row( 1, status="dropped" ),       False ),
    ( vm_row( 1, origin_ref="vm:other" ),  False ),
] )
def test_only_open_rows_of_the_project_made_on_the_vm_are_copyable( row, expected ):
    assert vc.is_copyable( row, "lupin" ) is expected


# ── the create ──────────────────────────────────────────────────────────────

def test_the_create_copies_the_priority_exactly_and_names_its_source():
    row    = vm_row( 7, priority="P0", urgency="urgent" )
    create = vc.to_create( row, "Mr Radio", NOW )
    assert create[ "priority" ] == "P0" and create[ "urgency" ] == "urgent"
    assert create[ "origin_ref" ] == f"vm:{row[ 'id' ]}"
    assert create[ "created_by" ] == "mr radio (vm-propagator)"
    assert rules.is_vm_propagation( create[ "created_by" ], create[ "origin_ref" ], create[ "status" ] ), "the door must grant this create its exemption"
    assert create[ "status" ] == "not_approved"
    assert ( create[ "title" ], create[ "project" ], create[ "item_class" ] ) == ( "bug 7", "lupin", "bug" )
    assert create[ "body" ].startswith( f"Copied from test VM row {row[ 'id' ]} by vm-propagator at 2026-12-05T19:00:00+00:00. VM status queued, VM priority P0." )
    assert create[ "body" ].endswith( "\n\nbody 7" )
    assert create[ "correlation_key" ] == "epic:kernel"
    assert "owner_persona" not in create and "accountable_manager" not in create


@pytest.mark.parametrize( "key", [ None, "", "cc-task:9", "story-x" ] )
def test_a_row_without_an_epic_key_is_filed_under_epic_unassigned( key ):
    assert vc.to_create( vm_row( 1, correlation_key=key ), "mr radio", NOW )[ "correlation_key" ] == "epic:unassigned"


def test_a_row_with_no_body_or_urgency_gets_the_header_alone_and_normal_urgency():
    create = vc.to_create( vm_row( 1, body=None, urgency=None ), "mr radio", NOW )
    assert "\n" not in create[ "body" ] and create[ "urgency" ] == "normal"


# ── the task-store client ───────────────────────────────────────────────────

def test_every_task_store_call_goes_through_the_shared_client_by_default():
    import inspect
    for fn in ( vc.fetch_vm_rows, vc.copy_rows, vc.run, vc.preview, vc.main ):
        assert inspect.signature( fn ).parameters[ "client" ].default is tsc, fn.__name__
    assert not hasattr( vc, "Api" ), "the copier's own HTTP client is gone; the shared client replaced it"


# ── reading the VM ──────────────────────────────────────────────────────────

def test_fetch_pages_by_offset_until_has_more_is_false_and_asks_for_parked_rows():
    rows = [ vm_row( n ) for n in range( 3 ) ]
    http = FakeClient( pages={ 0: page( rows[ :2 ], has_more=True ), 2: page( rows[ 2: ] ) } )
    assert vc.fetch_vm_rows( store( "http://vm", "k" ), "lupin", "2026-12-05T10:00:00+00:00", http ) == rows
    assert { ( c[ 1 ], c[ 3 ] ) for c in http.calls } == { ( "http://vm/api/tasks", "k" ) }
    params = [ c[ 2 ] for c in http.calls ]
    assert [ p[ "offset" ] for p in params ] == [ 0, 2 ]
    assert all( p[ "project" ] == "lupin" and p[ "include_terminal" ] == "true" and p[ "hide_parked" ] == "false" and p[ "limit" ] == vc.PAGE_LIMIT for p in params )
    assert all( p[ "updated_since" ] == "2026-12-05T10:00:00+00:00" for p in params )


class HidingClient( FakeClient ):
    """
    A VM store that hides rows as the real one does on a list read with no status filter.

    Held (not_approved) and closed rows are left out unless the request says include_terminal=true.
    """

    def __init__( self, rows ):
        """Ensures: holds the store's rows."""
        super().__init__()
        self.rows = rows

    def query_tasks( self, settings, api_key, params ):
        """Ensures: returns one page of the rows this request is allowed to see."""
        hidden = () if params.get( "include_terminal" ) == "true" else ( "not_approved", "done", "dropped", "wont_fix" )
        return True, 200, page( [ r for r in self.rows if r[ "status" ] not in hidden ] )


def test_a_vm_ticket_still_awaiting_approval_is_read_and_copied( tmp_path ):
    rows   = [ vm_row( 1, status="not_approved" ), vm_row( 2, status="queued" ), vm_row( 3, status="done" ),
               vm_row( 4, status="dropped" ), vm_row( 5, status="wont_fix" ) ]
    client = HidingClient( rows )
    copied = [ ]
    client.create_task = lambda settings, key, payload: ( copied.append( payload[ "origin_ref" ] ) or ( True, 201, { "id": "new" } ) )

    assert vc.run( SETTINGS, store( "http://vm", "k" ), store( "http://dev", "d" ), str( tmp_path / "state.json" ), NOW, io.StringIO(), client ) == vc.EXIT_OK

    assert copied == [ vc.origin_ref_for( rows[ 0 ] ), vc.origin_ref_for( rows[ 1 ] ) ]


def test_fetch_with_no_cursor_reads_every_row():
    http = FakeClient( pages={ 0: page( [ vm_row( 1 ) ] ) } )
    vc.fetch_vm_rows( store( "http://vm", "k" ), "lupin", None, http )
    assert "updated_since" not in http.calls[ 0 ][ 2 ]


def test_a_page_that_says_has_more_but_holds_nothing_is_refused_rather_than_looped():
    http = FakeClient( pages={ 0: page( [], has_more=True ) } )
    with pytest.raises( vc.CopierError, match="has_more at offset 0" ): vc.fetch_vm_rows( store( "http://vm", "k" ), "lupin", None, http )
    assert len( http.calls ) == 1


def test_a_vm_page_that_fails_or_never_answers_is_refused():
    with pytest.raises( vc.CopierError, match="GET /api/tasks answered 500: .*no such page" ):
        vc.fetch_vm_rows( store( "http://vm", "k" ), "lupin", None, FakeClient() )
    with pytest.raises( vc.CopierError, match="GET /api/tasks failed: refused" ):
        vc.fetch_vm_rows( store( "http://vm", "k" ), "lupin", None, FakeClient( raise_on="get" ) )


# ── copying, state and one run ──────────────────────────────────────────────

def test_copy_counts_each_answer_and_prints_copied_and_refused_rows():
    rows = [ vm_row( 1 ), vm_row( 2 ), vm_row( 3 ) ]
    http = FakeClient( answers={ f"vm:{rows[ 1 ][ 'id' ]}": 409, f"vm:{rows[ 2 ][ 'id' ]}": 422 } )
    out  = io.StringIO()
    assert vc.copy_rows( rows, store( "http://dev", "k" ), "mr radio", NOW, out, http ) == { "copied": 1, "already": 1, "refused": 1 }
    text = out.getvalue()
    assert f"copied vm:{rows[ 0 ][ 'id' ]} (P2) bug 1" in text
    assert f"REFUSED vm:{rows[ 2 ][ 'id' ]}: 422 server says no" in text
    assert rows[ 1 ][ "id" ] not in text
    assert [ c[ 2 ][ "origin_ref" ] for c in http.calls ] == [ f"vm:{r[ 'id' ]}" for r in rows ]
    assert { ( c[ 1 ], c[ 3 ] ) for c in http.calls } == { ( "http://dev/api/tasks", "k" ) }


def test_a_create_that_never_reaches_the_dev_store_stops_the_copy():
    with pytest.raises( vc.CopierError, match="POST /api/tasks failed: refused" ):
        vc.copy_rows( [ vm_row( 1 ) ], store( "http://dev", "k" ), "mr radio", NOW, io.StringIO(), FakeClient( raise_on="post" ) )


def test_the_state_file_is_read_and_written_by_the_shared_atomic_json_helpers():
    assert vc.load_json_dict is atomic_json.load_json_dict and vc.write_json_atomic is atomic_json.write_json_atomic


def test_a_clean_run_copies_the_copyable_rows_and_moves_the_cursor_to_its_start_less_the_margin( tmp_path ):
    state = str( tmp_path / vc.STATE_NAME )
    atomic_json.write_json_atomic( state, { "cursors": { "lupin": "2026-12-05T10:00:00+00:00" } } )
    rows  = [ vm_row( 1 ), vm_row( 2, origin_ref="vm:elsewhere" ), vm_row( 3, project="cosa" ) ]
    http  = FakeClient( pages={ 0: page( rows ) } )
    out   = io.StringIO()
    assert vc.run( SETTINGS, store( "http://vm", "vk" ), store( "http://dev", "dk" ), state, NOW, out, http ) == vc.EXIT_OK
    vm    = [ c for c in http.calls if c[ 0 ] == "GET" and "project" in c[ 2 ] ]
    dev   = [ c for c in http.calls if c[ 0 ] == "POST" ]
    assert vm[ 0 ][ 2 ][ "updated_since" ] == "2026-12-05T10:00:00+00:00"
    assert [ c[ 2 ][ "origin_ref" ] for c in dev ] == [ f"vm:{rows[ 0 ][ 'id' ]}" ]
    assert { ( c[ 1 ], c[ 3 ] ) for c in vm } == { ( "http://vm/api/tasks", "vk" ) }
    assert { ( c[ 1 ], c[ 3 ] ) for c in dev } == { ( "http://dev/api/tasks", "dk" ) }
    assert atomic_json.load_json_dict( state ) == { "cursors": { "lupin": "2026-12-05T18:55:00+00:00" }, "last_clean_run": NOW.isoformat() }
    assert "vm ticket copier: read 3, copied 1, already 0, refused 0\n" in out.getvalue()


def test_a_run_with_a_refused_row_keeps_the_cursor_so_the_row_is_read_again( tmp_path ):
    state = str( tmp_path / vc.STATE_NAME )
    atomic_json.write_json_atomic( state, { "cursors": { "lupin": "old" } } )
    row   = vm_row( 1 )
    http  = FakeClient( pages={ 0: page( [ row ] ) }, answers={ f"vm:{row[ 'id' ]}": 422 } )
    code  = vc.run( SETTINGS, store( "http://vm", "k" ), store( "http://dev", "k" ), state, NOW, io.StringIO(), http )
    assert code == vc.EXIT_REFUSALS
    assert atomic_json.load_json_dict( state ) == { "cursors": { "lupin": "old" } }


def test_each_project_is_read_with_its_own_cursor_and_each_copy_keeps_its_vm_project( tmp_path ):
    state  = str( tmp_path / vc.STATE_NAME )
    atomic_json.write_json_atomic( state, { "cursors": { "lupin": "c-lupin" } } )
    mine   = vm_row( 1 )
    theirs = vm_row( 2, project=BUILDER, priority="P0" )
    http   = FakeClient( by_project={ "lupin": { 0: page( [ mine ] ) }, BUILDER: { 0: page( [ theirs ] ) } } )
    both   = dict( SETTINGS, projects=[ "lupin", BUILDER ] )
    out    = io.StringIO()
    assert vc.run( both, store( "http://vm", "k" ), store( "http://dev", "k" ), state, NOW, out, http ) == vc.EXIT_OK
    gets   = [ c[ 2 ] for c in http.calls if c[ 0 ] == "GET" and "project" in c[ 2 ] ][ :2 ]   # the copy reads; close-back reads after
    assert [ ( g[ "project" ], g.get( "updated_since" ) ) for g in gets ] == [ ( "lupin", "c-lupin" ), ( BUILDER, None ) ]
    posts  = [ c[ 2 ] for c in http.calls if c[ 0 ] == "POST" ]
    assert [ ( p[ "origin_ref" ], p[ "project" ], p[ "priority" ] ) for p in posts ] == [
        ( f"vm:{mine[ 'id' ]}", "lupin", "P2" ), ( f"vm:{theirs[ 'id' ]}", BUILDER, "P0" ) ]
    moved = "2026-12-05T18:55:00+00:00"
    assert atomic_json.load_json_dict( state ) == { "cursors": { "lupin": moved, BUILDER: moved }, "last_clean_run": NOW.isoformat() }
    assert "vm ticket copier: read 2, copied 2, already 0, refused 0\n" in out.getvalue()


def test_a_refused_row_holds_only_its_own_projects_cursor( tmp_path ):
    state  = str( tmp_path / vc.STATE_NAME )
    atomic_json.write_json_atomic( state, { "cursors": { "lupin": "c-lupin", BUILDER: "c-builder" }, "last_clean_run": "earlier" } )
    bad    = vm_row( 2, project=BUILDER )
    http   = FakeClient( by_project={ "lupin": { 0: page( [ vm_row( 1 ) ] ) }, BUILDER: { 0: page( [ bad ] ) } }, answers={ f"vm:{bad[ 'id' ]}": 422 } )
    both   = dict( SETTINGS, projects=[ "lupin", BUILDER ] )
    assert vc.run( both, store( "http://vm", "k" ), store( "http://dev", "k" ), state, NOW, io.StringIO(), http ) == vc.EXIT_REFUSALS
    assert atomic_json.load_json_dict( state ) == { "cursors": { "lupin": "2026-12-05T18:55:00+00:00", BUILDER: "c-builder" }, "last_clean_run": "earlier" }


def test_a_failed_read_of_any_project_copies_nothing_and_writes_no_state( tmp_path ):
    state = str( tmp_path / vc.STATE_NAME )
    atomic_json.write_json_atomic( state, { "cursors": { "lupin": "c-lupin" } } )
    http  = FakeClient( by_project={ "lupin": { 0: page( [ vm_row( 1 ) ] ) } } )
    both  = dict( SETTINGS, projects=[ "lupin", BUILDER ] )
    with pytest.raises( vc.CopierError, match="answered 500" ):
        vc.run( both, store( "http://vm", "k" ), store( "http://dev", "k" ), state, NOW, io.StringIO(), http )
    assert [ c[ 0 ] for c in http.calls ] == [ "GET", "GET" ], "no create is sent until every project was read"
    assert atomic_json.load_json_dict( state ) == { "cursors": { "lupin": "c-lupin" } }


def test_the_single_cursor_of_earlier_versions_is_dropped_and_its_project_read_from_the_start( tmp_path ):
    state = str( tmp_path / vc.STATE_NAME )
    atomic_json.write_json_atomic( state, { "cursor": "legacy", "last_clean_run": "earlier" } )
    http  = FakeClient( pages={ 0: page( [ vm_row( 1 ) ] ) }, answers={ f"vm:{vm_row( 1 )[ 'id' ]}": 409 } )
    out   = io.StringIO()
    assert vc.run( SETTINGS, store( "http://vm", "k" ), store( "http://dev", "k" ), state, NOW, out, http ) == vc.EXIT_OK
    assert "updated_since" not in http.calls[ 0 ][ 2 ]
    assert atomic_json.load_json_dict( state ) == { "cursors": { "lupin": "2026-12-05T18:55:00+00:00" }, "last_clean_run": NOW.isoformat() }
    assert "read 1, copied 0, already 1, refused 0\n" in out.getvalue()


# ── the VM key ──────────────────────────────────────────────────────────────

def runner_answering( returncode=0, stdout="", stderr="", raises=None ):
    """Ensures: a subprocess.run stand-in that records its argv and answers as given."""
    seen = []
    def run( argv, **kwargs ):
        """Ensures: records argv and answers, or raises."""
        seen.append( argv )
        if raises: raise raises
        return types.SimpleNamespace( returncode=returncode, stdout=stdout, stderr=stderr )
    run.seen = seen
    return run


def marked( value ):
    """Ensures: the stdout of `lupin-vm.sh run` printing the key line after the mark."""
    return f"[lupin-vm] + gcloud compute ssh lupin-vm --command ...\n{vc.KEY_MARK}{value}\n"


def test_the_vm_key_is_the_marked_first_line_of_the_vms_own_key_file_read_over_iap():
    runner = runner_answering( stdout=marked( "ck_live_vm" ) )
    assert vc.vm_key( "/mnt/k file", "/r/src/scripts/lupin-vm.sh", { "LUPIN_GCP_PROJECT_ID": "p" }, runner ) == "ck_live_vm"
    assert runner.seen == [ [ "/r/src/scripts/lupin-vm.sh", "run", f"sed -n '1s/^/{vc.KEY_MARK}/p' '/mnt/k file'" ] ]


@pytest.mark.parametrize( "runner, message", [
    ( runner_answering( returncode=1, stdout=marked( "ck_live_vm" ), stderr="Permission denied" ), "Permission denied" ),
    ( runner_answering( stdout="[lupin-vm] + gcloud ...\n" ),                                     "no value" ),
    ( runner_answering( stdout=marked( "  " ) ),                                                    "no value" ),
    ( runner_answering( raises=FileNotFoundError( "lupin-vm.sh" ) ),                                "lupin-vm.sh" ),
    ( runner_answering( raises=subprocess.TimeoutExpired( "lupin-vm.sh", 60 ) ),                    "timed out" ),
] )
def test_a_key_file_that_cannot_be_read_is_refused_naming_the_file_and_never_quoting_stdout( runner, message ):
    with pytest.raises( vc.CopierError, match=f"VM key file /k: .*{message}" ) as caught: vc.vm_key( "/k", "s", {}, runner )
    assert "ck_live_vm" not in str( caught.value )


# ── the tunnel ──────────────────────────────────────────────────────────────

def test_port_open_tells_a_listening_port_from_a_closed_one():
    server = socket.socket()
    server.bind( ( "127.0.0.1", 0 ) )
    server.listen( 1 )
    port = server.getsockname()[ 1 ]
    assert vc.port_open( port ) is True
    server.close()
    assert vc.port_open( port ) is False


class FakeProc:
    """A tunnel process: alive until told otherwise, with a pid and a stderr."""

    def __init__( self, exits_with=None, stderr="", wait_times_out=False ):
        """Ensures: holds how the process behaves."""
        self.pid, self.returncode, self.stderr = 4242, exits_with, io.StringIO( stderr )
        self.wait_times_out = wait_times_out

    def poll( self ):
        """Ensures: returns the exit code, or None while alive."""
        return self.returncode

    def wait( self, timeout ):
        """Ensures: returns at once, or times out when told to."""
        if self.wait_times_out: raise subprocess.TimeoutExpired( "tunnel", timeout )
        return 0

    def terminate( self ):
        """Ensures: nothing; the group stop calls this only when the group cannot be signalled."""

    def kill( self ):
        """Ensures: nothing; the group stop calls this only when the group cannot be signalled."""


def own_group( pid ):
    """Ensures: a getpgid stand-in: the tunnel leads its own group, so the group id is its pid."""
    return pid


def tunnel_parts( proc, ready_after=1, busy=False ):
    """Ensures: returns ( popen, ready, kills, started ); the port opens after ready_after polls."""
    started, kills, polls = [], [], { "n": 0 }
    def popen( argv, **kwargs ):
        """Ensures: records the argv and keyword arguments and returns proc."""
        started.append( ( argv, kwargs ) )
        return proc
    def ready( port ):
        """Ensures: reports busy before the start, then open after ready_after polls."""
        if not started: return busy
        polls[ "n" ] += 1
        return ready_after is not None and polls[ "n" ] > ready_after
    def killpg( pid, sig ):
        """Ensures: records the signal sent to the group."""
        kills.append( ( pid, sig ) )
    return popen, ready, kills, started


def test_the_tunnel_starts_the_script_in_its_own_group_waits_for_the_port_and_stops_the_group():
    proc = FakeProc()
    popen, ready, kills, started = tunnel_parts( proc, ready_after=2 )
    with vc.open_tunnel( 18799, "/r/src/scripts/lupin-vm.sh", popen=popen, ready=ready, sleep=lambda s: None, killpg=killpg_of( kills ), getpgid=own_group ):
        assert kills == [], "the group must still be alive inside the block"
    argv, kwargs = started[ 0 ]
    assert argv == [ "/r/src/scripts/lupin-vm.sh", "tunnel", "18799", "7999" ]
    assert kwargs[ "start_new_session" ] is True and kwargs[ "env" ] is None
    assert kills == [ ( 4242, signal.SIGTERM ) ]


def killpg_of( kills ):
    """Ensures: a killpg stand-in that records into kills."""
    return lambda pid, sig: kills.append( ( pid, sig ) )


def test_a_port_already_in_use_is_refused_before_anything_starts():
    popen, ready, kills, started = tunnel_parts( FakeProc(), busy=True )
    with pytest.raises( vc.CopierError, match="already in use" ):
        with vc.open_tunnel( 18799, "s", popen=popen, ready=ready, sleep=lambda s: None, killpg=killpg_of( kills ), getpgid=own_group ): pass
    assert started == [] and kills == []


def test_a_tunnel_that_exits_is_refused_with_its_message_and_the_group_is_still_stopped():
    proc = FakeProc( exits_with=1, stderr="ERROR: 4003 failed to connect to backend\n" )
    popen, ready, kills, _ = tunnel_parts( proc, ready_after=None )
    with pytest.raises( vc.CopierError, match="exited with 1: ERROR: 4003" ):
        with vc.open_tunnel( 18799, "s", popen=popen, ready=ready, sleep=lambda s: None, killpg=killpg_of( kills ), getpgid=own_group ): pass
    assert kills == [ ( 4242, signal.SIGTERM ) ]


def test_a_tunnel_that_never_opens_is_refused_after_the_timeout():
    popen, ready, kills, _ = tunnel_parts( FakeProc(), ready_after=None )
    slept = []
    with pytest.raises( vc.CopierError, match="within 3s" ):
        with vc.open_tunnel( 18799, "s", popen=popen, ready=ready, sleep=slept.append, timeout=3, killpg=killpg_of( kills ), getpgid=own_group ): pass
    assert slept == [ 1, 1, 1 ] and kills == [ ( 4242, signal.SIGTERM ) ]


def test_an_error_inside_the_block_still_stops_the_group():
    popen, ready, kills, _ = tunnel_parts( FakeProc() )
    with pytest.raises( RuntimeError, match="boom" ):
        with vc.open_tunnel( 18799, "s", popen=popen, ready=ready, sleep=lambda s: None, killpg=killpg_of( kills ), getpgid=own_group ): raise RuntimeError( "boom" )
    assert kills == [ ( 4242, signal.SIGTERM ) ]


def test_the_tunnel_stops_its_group_through_the_shared_helper_with_the_os_defaults():
    import inspect
    assert vc.stop_process_group is process_group.stop_process_group and not hasattr( vc, "stop_group" )
    parameters = inspect.signature( vc.open_tunnel ).parameters
    assert parameters[ "killpg" ].default is os.killpg and parameters[ "getpgid" ].default is os.getpgid


def test_port_open_is_the_negation_of_the_shared_port_probe( monkeypatch ):
    asked = []
    monkeypatch.setattr( vc, "port_is_free", lambda port: asked.append( port ) or False )
    assert vc.port_open( 18799 ) is True and asked == [ 18799 ]


# ── the command line ────────────────────────────────────────────────────────

ON = { vc.ENABLED_KEY: "true" }


def null_tunnel( calls ):
    """Ensures: a tunnel stand-in that records the port and script it was asked for."""
    import contextlib
    @contextlib.contextmanager
    def tunnel( port, script, env ):
        """Ensures: records the request and yields."""
        calls.append( ( port, script, env[ "LUPIN_GCP_PROJECT_ID" ] ) )
        yield
    return tunnel


def run_main( tmp_path, reader=ON.get, environ=None, **kwargs ):
    """Ensures: runs main with everything faked and returns ( code, printed text )."""
    out      = io.StringIO()
    environ  = { "LUPIN_GCP_PROJECT_ID": "proj", "LUPIN_ROOT": "/r" } if environ is None else environ
    defaults = dict( client=FakeClient( pages={ 0: page( [ vm_row( 1 ) ] ) } ), runner=runner_answering( stdout=marked( "vk" ) ),
                     tunnel=null_tunnel( [] ), dev_key="dk", clock=lambda: NOW )
    defaults.update( kwargs )
    code = vc.main( [], out=out, environ=environ, reader=reader, root=str( tmp_path ), **defaults )
    return code, out.getvalue()


def test_main_copies_through_the_tunnel_with_both_keys( tmp_path ):
    http, tunnels = FakeClient( by_project={ "lupin": { 0: page( [ vm_row( 1 ) ] ) }, BUILDER: { 0: page( [] ) } } ), []
    code, text = run_main( tmp_path, client=http, tunnel=null_tunnel( tunnels ) )
    assert code == vc.EXIT_OK, text
    assert tunnels == [ ( 18799, "/r/src/scripts/lupin-vm.sh", "proj" ) ]
    assert [ ( c[ 0 ], c[ 1 ].split( "/api" )[ 0 ], c[ 3 ] ) for c in http.calls ] == [
        ( "GET", "http://127.0.0.1:18799", "vk" ), ( "POST", "http://localhost:7999", "dk" ),
        ( "GET", "http://127.0.0.1:18799", "vk" ), ( "GET", "http://localhost:7999", "dk" ) ]
    assert { c[ 2 ][ "project" ] for c in http.calls if c[ 0 ] == "GET" and "project" in c[ 2 ] } == { "lupin" }, "with the key unset, only lupin is read"
    assert os.path.exists( os.path.join( vc.data_dir( str( tmp_path ) ), vc.STATE_NAME ) )


def test_main_switched_off_reads_nothing_and_returns_its_own_code( tmp_path ):
    def must_not_run( *a, **k ): raise AssertionError( "the copier was off, so this must not run" )
    code, text = run_main( tmp_path, reader=lambda key: None, runner=must_not_run, tunnel=must_not_run )
    assert code == vc.EXIT_DISABLED == 3 and "switched off" in text


def test_main_returns_locked_when_another_run_holds_the_lock( tmp_path ):
    folder = vc.data_dir( str( tmp_path ) )
    os.makedirs( folder, exist_ok=True )
    with open( os.path.join( folder, vc.LOCK_NAME ), "w" ) as held:
        fcntl.flock( held, fcntl.LOCK_EX )
        code, text = run_main( tmp_path )
    assert code == vc.EXIT_LOCKED == 4 and "holds the lock" in text


@pytest.mark.parametrize( "kwargs, environ, message", [
    ( { "runner": runner_answering( returncode=1, stderr="denied" ) }, None,                     "VM key file " + vc.DEFAULT_KEY_FILE ),
    ( {},                                                               { "LUPIN_ROOT": "/r" },  "LUPIN_GCP_PROJECT_ID is not set and could not be read from /r/src/scripts/cloud-run.env" ),
] )
def test_main_reports_what_it_could_not_reach_and_returns_unreachable( tmp_path, kwargs, environ, message ):
    code, text = run_main( tmp_path, environ=environ, **kwargs )
    assert code == vc.EXIT_UNREACHABLE == 1 and message in text


def test_main_with_a_tunnel_that_fails_returns_unreachable( tmp_path ):
    def broken( port, script, env ): raise vc.CopierError( "the tunnel exited with 1" )
    code, text = run_main( tmp_path, tunnel=broken )
    assert code == vc.EXIT_UNREACHABLE and "the tunnel exited with 1" in text


def test_main_loads_the_dev_key_from_the_outbound_key_file_and_refuses_without_it( tmp_path, monkeypatch ):
    from lupin_mcp import outbound_api_key
    monkeypatch.setattr( outbound_api_key, "load_outbound_api_key", lambda: "from-file" )
    http = FakeClient( pages={ 0: page( [ vm_row( 1 ) ] ) } )
    assert run_main( tmp_path, client=http, dev_key=None )[ 0 ] == vc.EXIT_OK
    assert http.calls[ -1 ][ 3 ] == "from-file"
    monkeypatch.setattr( outbound_api_key, "load_outbound_api_key", lambda: None )
    monkeypatch.setattr( outbound_api_key, "outbound_key_failure_detail", lambda endpoint: f"no key for {endpoint}" )
    code, text = run_main( tmp_path, dev_key=None )
    assert code == vc.EXIT_UNREACHABLE and "no key for http://localhost:7999" in text


def test_main_uses_the_real_clock_and_the_root_for_the_script_when_lupin_root_is_unset( tmp_path ):
    tunnels = []
    code, _ = run_main( tmp_path, environ={ "LUPIN_GCP_PROJECT_ID": "proj" }, tunnel=null_tunnel( tunnels ), clock=None )
    assert code == vc.EXIT_OK
    assert tunnels == [ ( 18799, os.path.join( str( tmp_path ), "src", "scripts", "lupin-vm.sh" ), "proj" ) ]
    cursors = atomic_json.load_json_dict( os.path.join( vc.data_dir( str( tmp_path ) ), vc.STATE_NAME ) )[ "cursors" ]
    assert sorted( cursors ) == [ "lupin" ]
    assert all( c.startswith( str( datetime.now( timezone.utc ).year ) ) for c in cursors.values() )


def test_main_refuses_an_unknown_argument():
    with pytest.raises( SystemExit ): vc.main( [ "--bogus" ] )


def test_the_vm_key_never_reaches_the_copiers_folder_or_its_output( tmp_path ):
    code, text = run_main( tmp_path, runner=runner_answering( stdout=marked( "vm-key-sentinel-7f3a" ) ) )
    assert code == vc.EXIT_OK, text
    assert "vm-key-sentinel-7f3a" not in text
    folder = vc.data_dir( str( tmp_path ) )
    names  = os.listdir( folder )
    assert vc.STATE_NAME in names, "the run wrote nothing, so the search below would prove nothing"
    for name in names:
        with open( os.path.join( folder, name ), encoding="utf-8" ) as f: assert "vm-key-sentinel-7f3a" not in f.read(), name


def test_under_cron_the_gcp_project_is_read_from_cloud_run_env_and_handed_to_the_tunnel( tmp_path ):
    scripts = tmp_path / "src" / "scripts"
    scripts.mkdir( parents=True )
    ( scripts / "cloud-run.env" ).write_text( 'LUPIN_GCP_PROJECT_ID="from-file"\n' )
    runner, tunnels = runner_answering( stdout=marked( "vk" ) ), []
    code, text = run_main( tmp_path, environ={ "LUPIN_ROOT": str( tmp_path ) }, runner=runner, tunnel=null_tunnel( tunnels ) )
    assert code == vc.EXIT_OK, text
    assert runner.seen[ 0 ][ 1 ] == "run"
    assert tunnels[ 0 ][ 2 ] == "from-file"


def test_the_tunnel_hands_its_environment_to_the_script():
    popen, ready, kills, started = tunnel_parts( FakeProc() )
    with vc.open_tunnel( 18799, "s", { "LUPIN_GCP_PROJECT_ID": "p" }, popen=popen, ready=ready, sleep=lambda s: None, killpg=killpg_of( kills ), getpgid=own_group ): pass
    assert started[ 0 ][ 1 ][ "env" ] == { "LUPIN_GCP_PROJECT_ID": "p" }


def test_the_switch_is_the_jobs_cron_switch_so_run_now_and_cron_read_the_same_line():
    assert vc.ENABLED_KEY == "cron job vm-ticket-copier enabled"


# ── the job: hourly cron and Run now ────────────────────────────────────────

def test_the_registry_runs_this_module_hourly_in_powered_hours_and_run_now_builds_the_same_command( tmp_path ):
    import pathlib
    from cosa.rest import job_registry as jr
    from cosa.rest import job_service as js
    root     = str( pathlib.Path( vc.__file__ ).resolve().parents[ 2 ] )
    registry = jr.load_registry( root )
    entry    = next( j for j in registry[ "jobs" ] if j[ "job" ] == "vm-ticket-copier" )
    assert entry[ "enabled_key" ] == vc.ENABLED_KEY and entry[ "cron_managed" ] is True
    assert entry[ "schedule" ][ 0 ] == { "cron": "7 10-22 * * *" }
    assert entry[ "lock_path" ] == "{data}/ticket-copier/" + vc.LOCK_NAME
    assert set( entry[ "clean_exit_codes" ] ) == { vc.EXIT_OK, vc.EXIT_DISABLED, vc.EXIT_LOCKED }
    argv, env = js.run_command( registry, entry, root, str( tmp_path ), "hand", base_env={} )
    assert argv[ 1: ] == [ "-m", "lupin_mcp.vm_ticket_copier" ]
    assert env[ "LUPIN_ROOT" ] == root and env[ "LUPIN_JOB_NAME" ] == "vm-ticket-copier"



# ── the dry run ─────────────────────────────────────────────────────────────

def test_a_dry_run_lists_the_rows_a_run_would_copy_and_writes_nothing( tmp_path ):
    state = str( tmp_path / vc.STATE_NAME )
    atomic_json.write_json_atomic( state, { "cursors": { "lupin": "c0" } } )
    before = open( state ).read()
    rows   = [ vm_row( 1, priority="P0" ), vm_row( 2, status="done" ), vm_row( 3, origin_ref="vm:x" ) ]
    vm     = FakeClient( pages={ 0: page( rows ) } )
    out    = io.StringIO()
    assert vc.preview( SETTINGS, store( "http://vm", "k" ), state, out, vm ) == vc.EXIT_OK
    assert vm.calls[ 0 ][ 2 ][ "updated_since" ] == "c0"
    assert out.getvalue() == f"would copy vm:{rows[ 0 ][ 'id' ]} (lupin, P0) bug 1\nvm ticket copier (dry run): read 3, would copy 1; nothing was written\n" + NO_DEV
    assert open( state ).read() == before


def test_a_dry_run_reads_and_lists_every_project( tmp_path ):
    rows = [ vm_row( 1 ), vm_row( 2, project=BUILDER ) ]
    vm   = FakeClient( by_project={ "lupin": { 0: page( rows[ :1 ] ) }, BUILDER: { 0: page( rows[ 1: ] ) } } )
    out  = io.StringIO()
    assert vc.preview( dict( SETTINGS, projects=[ "lupin", BUILDER ] ), store( "http://vm", "k" ), str( tmp_path / "none.json" ), out, vm ) == vc.EXIT_OK
    assert [ c[ 2 ][ "project" ] for c in vm.calls ] == [ "lupin", BUILDER ]
    assert out.getvalue() == ( f"would copy vm:{rows[ 0 ][ 'id' ]} (lupin, P2) bug 1\nwould copy vm:{rows[ 1 ][ 'id' ]} ({BUILDER}, P2) bug 2\n"
                               "vm ticket copier (dry run): read 2, would copy 2; nothing was written\n" + NO_DEV )


def test_main_dry_run_runs_with_the_switch_off_and_without_a_dev_key_leaves_close_back_out( tmp_path, monkeypatch ):
    import lupin_mcp.outbound_api_key as oak
    monkeypatch.setattr( oak, "load_outbound_api_key", lambda: None )
    http = FakeClient( pages={ 0: page( [ vm_row( 1 ) ] ) } )
    out  = io.StringIO()
    code = vc.main( [ "--dry-run" ], out=out, environ={ "LUPIN_GCP_PROJECT_ID": "proj", "LUPIN_ROOT": "/r" }, reader=lambda key: None,
                    root=str( tmp_path ), client=http, runner=runner_answering( stdout=marked( "vk" ) ), tunnel=null_tunnel( [] ), dev_key=None, clock=lambda: NOW )
    assert code == vc.EXIT_OK, out.getvalue()
    assert [ c[ 0 ] for c in http.calls ] == [ "GET" ], "a dry run reads the one default project and sends no POST"
    assert "would copy 1; nothing was written" in out.getvalue() and "close-back not listed" in out.getvalue()
    assert not os.path.exists( os.path.join( vc.data_dir( str( tmp_path ) ), vc.STATE_NAME ) )


def test_a_refusal_in_the_first_project_still_lets_a_later_clean_project_move_its_cursor( tmp_path ):
    state = str( tmp_path / vc.STATE_NAME )
    atomic_json.write_json_atomic( state, { "cursors": { "lupin": "c-lupin", BUILDER: "c-builder" } } )
    bad   = vm_row( 1 )
    http  = FakeClient( by_project={ "lupin": { 0: page( [ bad ] ) }, BUILDER: { 0: page( [ vm_row( 2, project=BUILDER ) ] ) } }, answers={ f"vm:{bad[ 'id' ]}": 422 } )
    both  = dict( SETTINGS, projects=[ "lupin", BUILDER ] )
    assert vc.run( both, store( "http://vm", "k" ), store( "http://dev", "k" ), state, NOW, io.StringIO(), http ) == vc.EXIT_REFUSALS
    assert atomic_json.load_json_dict( state ) == { "cursors": { "lupin": "c-lupin", BUILDER: "2026-12-05T18:55:00+00:00" } }, "each cursor follows its own project's refusals, not the run's"


# ── close-back (row 311aac51) ────────────────────────────────────────────────

REAL    = json.load( open( os.path.join( os.path.dirname( __file__ ), "fixtures", "vm-copier-dev-store.json" ) ) )
DEV_ID  = "11111111-2222-4333-8444-555555555555"
VM, DEV = store( "http://vm", "k" ), store( "http://dev", "d" )


def dev_copy( row, status="done", **extra ):
    """Ensures: returns a hand-built dev copy of a VM row; dev held no real copy."""
    return { "id": DEV_ID, "origin_ref": vc.origin_ref_for( row ), "status": status, **extra }


def closing_client( rows, status="done", **kwargs ):
    """Ensures: a client whose VM holds rows and whose dev holds a closed copy of the first."""
    return FakeClient( pages={ 0: page( rows ) }, copies={ vc.origin_ref_for( rows[ 0 ] ): dev_copy( rows[ 0 ], status ) }, **kwargs )


def posts( client ):
    """Ensures: returns the transition requests the client was sent."""
    return [ c for c in client.calls if c[ 0 ] == "POST" and c[ 1 ].endswith( "/transition" ) ]


def close( client, tmp_path ):
    """Ensures: runs the close-back pass and returns ( counts, printed text, ledger )."""
    out, path = io.StringIO(), str( tmp_path / vc.LEDGER_NAME )
    pairs     = vc.find_closes( SETTINGS, VM, DEV, atomic_json.load_json_dict( path ), client )
    counts    = vc.close_rows( pairs, VM, DEV, "mr radio", path, NOW, out, client )
    return counts, out.getvalue(), atomic_json.load_json_dict( path )


@pytest.mark.parametrize( "status", [ "done", "dropped", "wont_fix" ] )
@pytest.mark.parametrize( "vm_status", [ "not_approved", "queued", "parked" ] )
def test_a_closed_dev_copy_closes_its_vm_original_once( tmp_path, status, vm_status ):
    row    = vm_row( 1, status=vm_status )
    client = closing_client( [ row ], status, events={ DEV_ID: [ { "transition": f"queued->{status}", "receipt_refs": { "commit": "abc1234" }, "reason": "fixed" } ] } )
    counts, text, ledger = close( client, tmp_path )
    assert counts == { "closed": 1, "already": 0, "refused": 0 }
    ( _, url, payload, key ), = posts( client )
    assert ( url, key ) == ( f"http://vm/api/tasks/{row[ 'id' ]}/transition", "k" )
    assert payload == { "to_status": status, "actor": "mr radio (vm-propagator)", "authority": "standing", "receipt_refs": { "dev_row": DEV_ID },
                        "reason": f'Closed on dev: row {DEV_ID} is {status}. Dev receipts: {{"commit": "abc1234"}}. Dev reason: fixed' }
    assert rules.is_vm_propagator_close( payload[ "actor" ], status, payload[ "receipt_refs" ], row[ "origin_ref" ], payload[ "reason" ] )
    assert ledger == { row[ "id" ]: { "dev_id": DEV_ID, "status": status, "outcome": "closed", "at": NOW.isoformat() } }
    assert f"closed vm:{row[ 'id' ]} as {status}" in text
    assert close( client, tmp_path )[ 0 ] == { "closed": 0, "already": 0, "refused": 0 } and len( posts( client ) ) == 1


@pytest.mark.parametrize( "vm_status", [ "done", "dropped", "wont_fix" ] )
def test_a_vm_row_already_closed_is_recorded_and_not_sent( tmp_path, vm_status ):
    row    = vm_row( 1, status=vm_status )
    client = closing_client( [ row ] )
    counts, text, ledger = close( client, tmp_path )
    assert counts[ "already" ] == 1 and not posts( client ) and text == ""
    assert ledger[ row[ "id" ] ][ "outcome" ] == "already"


def test_a_refused_close_is_printed_left_out_of_the_ledger_and_asked_again( tmp_path ):
    row    = vm_row( 1 )
    client = closing_client( [ row ], closes={ row[ "id" ]: 422 } )
    counts, text, ledger = close( client, tmp_path )
    assert counts[ "refused" ] == 1 and ledger == {}
    assert text == f"REFUSED close of vm:{row[ 'id' ]}: 422 the VM says no\n"
    close( client, tmp_path )
    assert len( posts( client ) ) == 2


@pytest.mark.parametrize( "rows, copy_status", [
    ( [ vm_row( 1 ) ],                      "in_progress" ),
    ( [ vm_row( 1, origin_ref="vm:else" ) ], "done" ),
] )
def test_an_open_dev_copy_or_a_vm_row_that_is_itself_a_copy_closes_nothing( rows, copy_status ):
    assert vc.find_closes( SETTINGS, VM, DEV, {}, closing_client( rows, copy_status ) ) == []


def test_only_the_dev_row_naming_exactly_this_origin_counts_as_its_copy():
    row    = vm_row( 1 )
    client = FakeClient( pages={ 0: page( [ row ] ) }, copies={ vc.origin_ref_for( row ): dict( dev_copy( row ), origin_ref="vm:another" ) } )
    assert vc.find_closes( SETTINGS, VM, DEV, {}, client ) == []


def test_the_real_empty_origin_ref_page_from_dev_means_no_copy():
    client = FakeClient( pages={ 0: page( [ vm_row( 1 ) ] ) } )
    client.query_tasks = lambda settings, key, params: ( True, 200, REAL[ "origin_ref_page" ] if "origin_ref" in params else page( [ vm_row( 1 ) ] ) )
    assert REAL[ "origin_ref_page" ][ "tasks" ] == [] and vc.find_closes( SETTINGS, VM, DEV, {}, client ) == []


def test_the_reason_quotes_the_closing_event_of_a_real_dev_event_list():
    events = REAL[ "events" ][ "events" ]
    reason = vc.close_reason( { "id": DEV_ID, "status": "done" }, events )
    assert 'Dev receipts: {"commit": "9e6a2b632"}' in reason and "Merged by Mr. Radio" in reason


def test_the_reason_says_none_without_a_closing_event_and_is_cut_at_the_stores_limit():
    copy = { "id": DEV_ID, "status": "dropped" }
    assert vc.close_reason( copy, [] ).endswith( "Dev receipts: none. Dev reason: none" )
    assert len( vc.close_reason( copy, [ { "transition": "queued->dropped", "reason": "x" * 9000 } ] ) ) == vc.REASON_LIMIT


@pytest.mark.parametrize( "raise_on, message", [ ( "lookup", "on dev failed" ), ( "events", "/events failed" ), ( "transition", "/transition failed" ) ] )
def test_a_store_that_cannot_be_used_stops_the_close_back( tmp_path, raise_on, message ):
    with pytest.raises( vc.CopierError, match=message ):
        close( closing_client( [ vm_row( 1 ) ], raise_on=raise_on ), tmp_path )


@pytest.mark.parametrize( "answer, code", [ ( 200, vc.EXIT_OK ), ( 403, vc.EXIT_REFUSALS ) ] )
def test_a_run_closes_back_and_a_refused_close_is_a_refusal( tmp_path, answer, code ):
    row, out, state = vm_row( 1 ), io.StringIO(), str( tmp_path / vc.STATE_NAME )
    client = closing_client( [ row ], answers={ vc.origin_ref_for( row ): 409 }, closes={ row[ "id" ]: answer } )
    assert vc.run( SETTINGS, VM, DEV, state, NOW, out, client ) == code
    assert f"close-back: closed {int( answer == 200 )}, already closed 0, refused {int( answer != 200 )}" in out.getvalue()
    saved = atomic_json.load_json_dict( state )
    assert "lupin" in saved[ "cursors" ] and ( "last_clean_run" in saved ) is ( answer == 200 )


def test_a_dry_run_lists_only_open_rows_it_would_close_and_writes_nothing( tmp_path ):
    rows   = [ vm_row( 1 ), vm_row( 2, status="done" ) ]
    client = FakeClient( pages={ 0: page( rows ) }, copies={ vc.origin_ref_for( r ): dev_copy( r ) for r in rows } )
    out    = io.StringIO()
    assert vc.preview( SETTINGS, VM, str( tmp_path / vc.STATE_NAME ), out, client, DEV ) == vc.EXIT_OK
    assert [ l for l in out.getvalue().splitlines() if l.startswith( "would close" ) ] == [ f"would close vm:{rows[ 0 ][ 'id' ]} as done (dev row {DEV_ID})" ]
    assert not [ c for c in client.calls if c[ 0 ] == "POST" ] and list( tmp_path.iterdir() ) == []


def test_the_events_call_reads_the_rows_event_list( monkeypatch ):
    seen = [ ]
    monkeypatch.setattr( tsc, "_request", lambda *a, **k: seen.append( a ) or ( True, 200, { "events": [] } ) )
    assert tsc.task_events( DEV[ 0 ], "d", DEV_ID )[ 0 ] is True
    assert seen == [ ( "GET", f"http://dev/api/tasks/{DEV_ID}/events", "d", vc.HTTP_TIMEOUT ) ]
