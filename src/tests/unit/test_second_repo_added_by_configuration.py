"""
A repo is added by configuration only: one leg per code-health service.

This comes from the plan "Code health in a second repo". Each leg drives a service's own entry point against a throwaway second repo.
Each leg is a strict expected failure until the step its mark names lands.
Stand-ins answer for the judge, the embedder and the task store, so no model is called.
A leg that stops for anything but an assertion, such as a missing tool, fails.

Venue: :7999-eligible. Every file is written under the test's temporary folder.
"""
import json

import pytest

import cosa.rest.job_registry as jr
import cosa.utils.util as cu
from cosa.config.configuration_manager import ConfigurationManager
from cosa.repo import code_health_settings as chs
from cosa.repo.duplicate_check import config as cf
from cosa.repo.duplicate_check import judge as jd
from cosa.repo.symindex import __main__ as symindex_main
from cosa.repo.symindex import build as build_mod
from cosa.repo.symindex import librarian_tick as lt
from cosa.repo.symindex import paths
from cosa.repo.symindex.candidates import vector_build
from cosa.rest import job_service
from lupin_mcp import cron_generate
from lupin_mcp import duplicate_check_daily as dd
from lupin_mcp import duplicate_check_filing as filing
from lupin_mcp import host_snapshot
from lupin_mcp import job_summary as js
from tests.unit import second_repo_helpers as sr
from tests.unit.test_duplicate_check_daily import NOW, commit, repo   # noqa: F401  (repo is a fixture)
from tests.unit.test_duplicate_check_score_run import JSCPD, SCRUB, FakeBackend, FakeClient, function
from tests.unit.test_librarian_queue import FakeStore

SENTINEL = "sentinel.txt"


def turns_green_with( step ):
    """Ensures: returns a strict expected-failure mark naming the step that turns a leg green."""
    return pytest.mark.xfail( strict=True, raises=AssertionError, reason=f"turns green with {step}" )


@pytest.fixture
def scratch( repo, tmp_path, monkeypatch ):   # noqa: F811
    """
    Register the second repo and stand in for every outside service.

    Ensures:
        - the second repo is registered with settings and job rows only, and DEEPILY_DATA_DIR is a temporary folder
        - the judge, embedder, store, notices and host snapshot are stand-ins
        - returns the checkout, both data folders, a snapshot of Lupin's data folder and the stand-in store
    """
    root = repo.rename( tmp_path / sr.NAME )
    sr.make_scratch_repo( root )
    data = tmp_path / "data"
    monkeypatch.setenv( "DEEPILY_DATA_DIR", str( data ) )
    monkeypatch.setenv( "COSA_VOICE_MANAGERS__SCRATCH_APP", sr.OWNER )
    monkeypatch.setenv( "COSA_VOICE_MANAGERS__LUPIN", "Cheech" )
    monkeypatch.delenv( js.TRIGGER_ENV, raising=False )
    ( data / "lupin" ).mkdir( parents=True )
    ( data / "lupin" / SENTINEL ).write_text( "Lupin's data\n", encoding="utf-8" )

    cfg      = cf.build_config( "max-plan", "unsettable:bounded-cc", "stub", *jd.prompt_parts(), SCRUB, 4000, JSCPD, min_nodes=10 )
    real     = ConfigurationManager( env_var_name="LUPIN_CONFIG_MGR_CLI_ARGS" )
    settings = sr.LayeredSettings( sr.scratch_values( root, real.get( "external repos" ), cfg[ "model_id" ] ), real )
    monkeypatch.setattr( "cosa.config.configuration_manager.ConfigurationManager", lambda *a, **k: settings )

    home, load = sr.scratch_job_registry( tmp_path / "home", root ), jr.load_registry
    monkeypatch.setattr( jr, "load_registry", lambda _root: load( home ) )

    store           = FakeStore()
    store.query_all = lambda key: ( True, 200, { "tasks": [] } )
    monkeypatch.setattr( filing, "LiveStore", lambda: store )
    monkeypatch.setattr( lt, "_live_store", lambda: store )
    monkeypatch.setattr( lt, "notify_owner", lambda *a, **k: True )
    monkeypatch.setattr( lt, "read_value", lambda key, reader=None, errors=None: settings.get( key ) )
    monkeypatch.setattr( lt, "read_mobile_corpus", lambda *a, **k: None )
    monkeypatch.setattr( dd, "live_notifier", lambda *a, **k: True )
    monkeypatch.setattr( dd, "live_auditor", lambda findings, folder, root=None: {} )
    monkeypatch.setattr( dd, "live_rows_by_mark", lambda: None )
    monkeypatch.setattr( dd.cfg_mod, "verify_frozen", lambda *a, **k: cfg )
    monkeypatch.setattr( dd.model_transport, "configure", lambda path: None )
    monkeypatch.setattr( jd, "MaxPlanBackend", FakeBackend )
    monkeypatch.setattr( vector_build, "EndpointClient", FakeClient )
    monkeypatch.setattr( host_snapshot, "refresh_best_effort", lambda environ=None: None )

    return { "root": root, "data": data / sr.NAME, "lupin": data / "lupin", "before": sr.folder_snapshot( data / "lupin" ), "store": store }


def run_check( scratch, monkeypatch, files ):
    """
    Commit files and run the daily check on the second repo, as its job row would.

    Requires:
        - files maps repo-relative paths to text; they are committed two hours before the test clock

    Ensures:
        - returns the check's data folder under the second repo
    """
    commit( scratch[ "root" ], files, "new work", 2 )
    monkeypatch.setattr( dd, "wait_for_server", lambda: ( True, 0 ) )       # no server to poll in a unit test
    monkeypatch.setenv( "LUPIN_JOB_NAME", sr.CHECK_JOB )
    dd.main( [ "--root", str( scratch[ "root" ] ), "--cap", "20", "--claude-cli-path", "/bin/claude", "--trigger", "hand" ], now=NOW, out=lambda text: None )
    return chs.data_dir( scratch[ "root" ] ) / dd.FOLDER[ 0 ]


def assert_check_files( scratch, folder ):
    """
    Check what one run of the daily check leaves behind.

    Ensures:
        - the lock, run history, progress mark, judge ledger, rulings and summary sit under the second repo
        - the summary carries the second repo's job name
        - the run's audit step ran without an error
        - Lupin's data folder is unchanged
    """
    assert scratch[ "data" ] in folder.parents
    for name in ( dd.RUN_LOCK, "runs.jsonl", dd.LAST_SUCCESS, "judge-ledger.jsonl", dd.MANIFEST, "job-summary.json" ):
        assert ( folder / name ).exists(), f"{name} is not under the scratch folder"
    assert js.read_summary( folder / "job-summary.json" )[ "job" ] == sr.CHECK_JOB
    results = [ json.loads( p.read_text( encoding="utf-8" ) ) for p in folder.glob( "*-hand.json" ) ]
    assert len( results ) == 1 and results[ 0 ][ "audit" ] == {}, "the audit step failed"
    assert sr.folder_snapshot( scratch[ "lupin" ] ) == scratch[ "before" ]


def new_python():
    """Ensures: returns two new Python files in a source dir whose functions repeat each other."""
    return { "pkg/a1.py": function( "a1", [ "MARKA" ], 2 ), "pkg/a2.py": function( "a2", [ "MARKA" ], 4 ) }


def test_indexing_reads_the_second_repos_own_settings( scratch ):
    sr.require_tools( scratch[ "root" ] )
    symindex_main.main( [ "build", "--root", str( scratch[ "root" ] ) ] )
    gen = build_mod.current_generation( paths.default_out_dir( scratch[ "root" ] ) )
    assert gen is not None and scratch[ "data" ] in gen.parents
    files = { r[ "file" ] for r in build_mod.read_symbols( gen, all_symbols=True ) }
    assert files, "the index holds no record"
    assert build_mod.read_header( gen )[ "repo" ] == sr.NAME
    assert "lib/totals.dart" in files, "the configured language dart was not indexed"
    assert all( f.startswith( ( "pkg/", "lib/" ) ) and "generated" not in f for f in files ), f"outside the configured dirs: {sorted( files )}"
    assert sr.folder_snapshot( scratch[ "lupin" ] ) == scratch[ "before" ]


def test_the_duplicate_check_judges_python_into_the_second_repos_folder( scratch, monkeypatch ):
    sr.require_tools( scratch[ "root" ], dart=False )
    folder = run_check( scratch, monkeypatch, new_python() )
    assert_check_files( scratch, folder )
    assert ".py" in ( folder / dd.MANIFEST ).read_text( encoding="utf-8" )


@turns_green_with( "W1-7" )
def test_the_duplicate_check_judges_dart_into_the_second_repos_folder( scratch, monkeypatch ):
    sr.require_tools( scratch[ "root" ] )
    folder = run_check( scratch, monkeypatch, { "lib/totals_again.dart": sr.DART_FILE.replace( "totalMarked", "totalAgain" ) } )
    assert_check_files( scratch, folder )
    assert "lib/totals_again.dart" in ( folder / dd.MANIFEST ).read_text( encoding="utf-8" ), "no Dart definition was judged"


def test_filing_files_the_second_repos_row( scratch, monkeypatch ):
    sr.require_tools( scratch[ "root" ], dart=False )
    run_check( scratch, monkeypatch, new_python() )
    rows = scratch[ "store" ].created
    assert rows, "no row was filed"
    for row in rows:
        assert row[ "project" ] == sr.NAME
        assert row[ "title" ].startswith( sr.TITLE_PREFIX )
        assert ( row[ "owner_persona" ], row[ "accountable_manager" ] ) == ( sr.OWNER, sr.OWNER )
        assert row[ "correlation_key" ].startswith( sr.CHECK_KEY )
    assert sr.folder_snapshot( scratch[ "lupin" ] ) == scratch[ "before" ]


def test_the_librarian_files_the_second_repos_rows( scratch, monkeypatch ):
    sr.require_tools( scratch[ "root" ] )
    monkeypatch.setenv( "LUPIN_JOB_NAME", sr.LIBRARIAN_JOB )
    lt.main( [ "--root", str( scratch[ "root" ] ), "--force" ], enabled_fn=lambda: True, wait_fn=lambda: ( True, 0 ) )
    rows = scratch[ "store" ].created
    assert rows, "the librarian filed no row"
    folder = chs.data_dir( scratch[ "root" ] ).parent / "reuse-review" / "librarian"
    assert scratch[ "data" ] in folder.parents and ( folder / "job-summary.json" ).exists()
    assert js.read_summary( folder / "job-summary.json" )[ "job" ] == sr.LIBRARIAN_JOB
    assert any( row[ "title" ].startswith( sr.ROLLUP_PREFIX ) for row in rows ), "no rollup carries the row's own prefix"
    for row in rows:
        assert row[ "project" ] == sr.NAME
        assert row[ "title" ].startswith( sr.TITLE_PREFIX )
        assert ( row[ "owner_persona" ], row[ "accountable_manager" ], row[ "correlation_key" ] ) == ( sr.OWNER, sr.OWNER, sr.LIBRARIAN_KEY )
    assert sr.folder_snapshot( scratch[ "lupin" ] ) == scratch[ "before" ]


def test_the_scheduled_command_of_each_scratch_row_names_its_repo_and_its_row( scratch ):
    code     = cu.get_project_root()
    registry = jr.load_registry( code )
    data     = paths.data_dir( code )
    assert [ j[ "job" ] for j in registry[ "jobs" ] ] == [ sr.CHECK_JOB, sr.LIBRARIAN_JOB ]
    for job in registry[ "jobs" ]:
        lines = cron_generate.lines_for_job( job, code, data, {}, { "run_env": { "LUPIN_CONFIG_MGR_CLI_ARGS": "x" } } )
        assert lines, "no schedule line"
        assert all( str( scratch[ "data" ] ) in line for line in lines ), "a line logs outside the scratch folder"
        argv, env = job_service.run_command( registry, job, code, data, "cron", base_env={} )
        assert env.get( "LUPIN_JOB_NAME" ) == job[ "job" ]
        assert argv[ -2: ] == [ "--root", str( scratch[ "root" ] ) ]
    assert sr.folder_snapshot( scratch[ "lupin" ] ) == scratch[ "before" ]


def test_the_scratch_repo_holds_python_script_and_dart_files_and_a_wiki_page( scratch ):
    root = scratch[ "root" ]
    for name in ( "pkg/util.py", "web/app.ts", "lib/totals.dart", "lib/generated/gen.dart", f"{sr.WIKI_DIR}/capabilities/a.md" ):
        assert ( root / name ).is_file(), name
    assert root.name == sr.NAME


def test_the_second_repos_settings_sit_over_lupins_own( scratch ):
    from cosa.config import configuration_manager
    settings = configuration_manager.ConfigurationManager( env_var_name="LUPIN_CONFIG_MGR_CLI_ARGS" )
    assert settings.get_required( f"external repo {sr.NAME} triage owner", silent=True ) == sr.OWNER
    assert settings.get_required( chs.DATA_SUBDIR_KEY, silent=True ) == "code-health"
    assert settings.get( f"external repo {sr.NAME} wiki dir" ) == sr.WIKI_DIR
    assert settings.get( chs.DATA_SUBDIR_KEY, default="" ) == "code-health", "a key the scratch values lack comes from Lupin's INI"
    assert sr.NAME in settings.get( "external repos" ) and "lupin" in settings.get( "external repos" )
    assert settings.get( "external repos", return_type="list-string" )[ -1 ] == sr.NAME


def test_the_snapshot_sees_a_changed_and_an_added_file_in_lupins_folder( scratch ):
    assert list( scratch[ "before" ] ) == [ SENTINEL ] and sr.folder_snapshot( scratch[ "lupin" ] ) == scratch[ "before" ]
    ( scratch[ "lupin" ] / SENTINEL ).write_text( "changed\n", encoding="utf-8" )
    assert sr.folder_snapshot( scratch[ "lupin" ] ) != scratch[ "before" ]
    ( scratch[ "lupin" ] / "added.txt" ).write_text( "x", encoding="utf-8" )
    assert sorted( sr.folder_snapshot( scratch[ "lupin" ] ) ) == [ "added.txt", SENTINEL ]
    assert sr.folder_snapshot( scratch[ "lupin" ] / "missing" ) == {}


def test_a_missing_dart_sdk_or_node_is_not_the_expected_failure( scratch, monkeypatch ):
    assert sr.require_tools( scratch[ "root" ] ) is None
    monkeypatch.setattr( sr.dart_extractor, "find_dart", lambda root: None )
    assert sr.require_tools( scratch[ "root" ], dart=False ) is None
    with pytest.raises( sr.dart_extractor.DependencyMissing ) as caught: sr.require_tools( scratch[ "root" ] )
    assert caught.value.what == "dart" and not isinstance( caught.value, AssertionError )
    monkeypatch.setattr( sr.shutil, "which", lambda name: None )
    with pytest.raises( RuntimeError, match="node is missing" ): sr.require_tools( scratch[ "root" ] )


def test_a_missing_analyzer_package_is_not_the_expected_failure( scratch, monkeypatch, tmp_path ):
    monkeypatch.setenv( "PUB_CACHE", str( tmp_path / "empty-pub-cache" ) )
    assert sr.require_tools( scratch[ "root" ], dart=False ) is None
    with pytest.raises( sr.dart_extractor.DependencyMissing ) as caught: sr.require_tools( scratch[ "root" ] )
    assert caught.value.what == "analyzer" and not isinstance( caught.value, AssertionError )


def test_a_missing_jscpd_is_not_the_expected_failure( scratch, monkeypatch, tmp_path ):
    monkeypatch.setattr( sr.structural.cu, "get_project_root", lambda: str( tmp_path / "no-node-modules" ) )
    with pytest.raises( sr.structural.err.DuplicateCheckError, match="jscpd is missing" ): sr.require_tools( scratch[ "root" ], dart=False )
