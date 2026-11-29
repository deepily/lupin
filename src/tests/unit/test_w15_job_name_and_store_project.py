"""
A run is told its job row, and the jobs page counts under that row's repo.

Venue: :7999-eligible. No process is started and no store is reached.
"""
from cosa.rest import job_service as svc
from tests.unit.test_job_registry_and_service import NOW, Deps, Spawner, job, write_registry


def test_run_now_tells_the_child_the_name_of_the_row_it_runs( tmp_path, monkeypatch ):
    monkeypatch.setenv( "LUPIN_JOB_NAME", "someone-elses-row" )
    root  = write_registry( tmp_path, [ job( "second-row", run={ "argv": [ "x" ] } ) ] )
    spawn = Spawner()
    assert svc.run_now( root, tmp_path, "second-row", None, Deps(), NOW, spawn )[ 0 ] == 200
    assert spawn.calls[ 0 ][ 1 ][ "env" ][ "LUPIN_JOB_NAME" ] == "second-row"


def test_the_jobs_pages_store_query_asks_for_the_rows_repo( monkeypatch, tmp_path ):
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
    counts = svc.LiveDeps( tmp_path, tmp_path ).store_counts( "prefix:epic:dupcheck-app-", NOW, 7, project="scratch-app" )
    assert counts is not None, "the stand-in store was not read"
    assert [ ( a[ "project" ], a[ "correlation_key_prefix" ] ) for a in asked ] == [ ( "scratch-app", "epic:dupcheck-app-" ) ]
