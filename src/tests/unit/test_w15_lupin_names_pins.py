"""
Lupin's values pinned as literals before the written-in names were removed.

The second-repo plan takes each name from the repo context instead. These pins were
written and run against the code before that edit, so a Lupin value that moves shows up here.

Venue: :7999-eligible. Every file is written under the test's temporary folder.
"""
import datetime

import pytest

import cosa.utils.util as cu
from cosa.repo import code_health_settings as chs
from cosa.repo.symindex import librarian_tick as lt
from cosa.rest import job_registry as jr
from cosa.rest import job_service
from cosa.rest.routers import duplicate_check_status as router_mod
from lupin_mcp import duplicate_check_daily as dd
from lupin_mcp import duplicate_check_filing as filing
from tests.unit.test_duplicate_check_filing import DAY, Store, finding


@pytest.fixture
def lupin_env( monkeypatch, tmp_path ):
    """Ensures: Lupin's roster is declared and the data folder is a temporary one."""
    monkeypatch.setenv( "COSA_VOICE_MANAGERS__LUPIN", "Cheech,Tiberius" )
    monkeypatch.setenv( "DEEPILY_DATA_DIR", str( tmp_path / "data" ) )


def test_lupins_filed_row_has_this_project_title_and_key_prefix( tmp_path ):
    store   = Store()
    context = chs.repo_context( cu.get_project_root(), environ={} )          # Lupin's own settings, from the shipped INI
    filing.file_findings( [ finding() ], tmp_path, store, "Cheech", [ "Cheech" ], DAY, context=context )
    row = store.created[ 0 ]
    assert row[ "project" ] == "lupin"
    assert row[ "title" ] == "[LUPIN] Duplicate check 2026.11.07: decide whether 1 new function(s) should reuse existing ones"
    assert row[ "correlation_key" ].startswith( "epic:dupcheck-run-" )
    assert ( row[ "owner_persona" ], row[ "accountable_manager" ], row[ "priority" ] ) == ( "cheech", "cheech", "P5" )
    assert filing.correlation_key( "d-1", "def a(): pass" ).startswith( "epic:dupcheck-" )


def test_lupins_filer_reads_lupins_roster_and_triage_owner( lupin_env, monkeypatch, tmp_path ):
    seen = {}
    monkeypatch.setattr( filing, "LiveStore", lambda: "store" )
    monkeypatch.setattr( filing, "file_findings", lambda findings, folder, store, declared, roster, **kw: seen.update( declared=declared, roster=roster ) or {} )
    dd.live_filer( [], tmp_path )
    assert seen == { "declared": "Cheech", "roster": [ "Cheech", "Tiberius" ] }


def test_lupins_librarian_notice_is_sent_as_project_lupin():
    sent = []
    lt.notify_owner( "cheech", "hello", {}, post=lambda base, key, path, payload: sent.append( payload ) or ( 201, "" ), api_key=lambda: "k" )
    assert sent[ 0 ][ "sender_project" ] == "lupin"


def test_the_jobs_page_counts_lupins_marked_rows_under_project_lupin( monkeypatch, tmp_path ):
    asked = []

    class Repository:
        """Ensures: records what the jobs page asks the store for."""
        def __init__( self, session ): pass
        def query_tasks( self, **kwargs ):
            asked.append( kwargs )
            return []

    class Session:
        """Ensures: stands in for the database session context."""
        def __enter__( self ): return self
        def __exit__( self, *exc ): return False

    monkeypatch.setattr( "cosa.rest.db.database.get_db", lambda: Session() )
    monkeypatch.setattr( "cosa.rest.db.repositories.task_repository.TaskRepository", Repository )
    job_service.LiveDeps( tmp_path, tmp_path ).store_counts( "prefix:epic:dupcheck-", datetime.datetime.now().astimezone(), 7 )
    assert [ a[ "project" ] for a in asked ] == [ "lupin" ]


def test_the_status_page_with_no_repo_reads_lupins_folder( lupin_env, tmp_path ):
    assert str( router_mod.runs_folder() ) == str( tmp_path / "data" / "lupin" / "code-health" / "duplicate-check-daily" )


def test_lupins_librarian_rows_carry_its_key_prefix_owner_and_manager( monkeypatch, tmp_path ):
    monkeypatch.setattr( lt, "_live_store", lambda: "store" )
    context   = chs.repo_context( cu.get_project_root(), environ={} )
    row       = jr.row_of_run( jr.load_registry( cu.get_project_root() ), "wiki-librarian-lupin", None, None )
    librarian = lt._live_librarian( {}, str( tmp_path / "pending.jsonl" ), lambda line: None, context, row )
    assert ( librarian.project, librarian.owner, librarian.manager ) == ( "lupin", "cheech", "cheech" )
    assert ( librarian.correlation_key, librarian.rollup_prefix ) == ( "epic:wiki-librarian", "[LUPIN] wiki-librarian rollup: " )
