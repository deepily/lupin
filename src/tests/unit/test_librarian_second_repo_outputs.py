"""
A second repo's librarian tick writes its miss export and runs its vector check.

The scratch repo, its data folders and every outside service are the second-repo test's stand-ins.
"""
import io
import json

from cosa.repo import code_health_settings as chs
from cosa.repo.symindex import librarian_tick as lt
from cosa.repo.symindex import vector_refresh as vr
from cosa.repo.symindex import vector_status
from tests.unit import second_repo_helpers as sr
from tests.unit.test_duplicate_check_daily import repo                    # noqa: F401  (fixture)
from tests.unit.test_second_repo_added_by_configuration import scratch    # noqa: F401  (fixture)

MISS = { "receipt_id": "r1", "symbol": "pkg.a1.read", "caught_by": "review", "repaired": False }


def run_librarian( scratch, monkeypatch ):
    """Run one forced tick on the second repo, as its job row would; give the printed summary."""
    sr.require_tools( scratch[ "root" ] )
    monkeypatch.setenv( "LUPIN_JOB_NAME", sr.LIBRARIAN_JOB )
    monkeypatch.setattr( lt, "wait_for_server", lambda: ( True, 0 ), raising=False )   # a tick that waits for the server must not poll one here
    out = io.StringIO()
    assert lt.main( [ "--root", str( scratch[ "root" ] ), "--force" ], enabled_fn=lambda: True, out=out ) == 0
    return json.loads( out.getvalue().splitlines()[ -1 ] )


def test_the_second_repos_librarian_writes_its_miss_export( scratch, monkeypatch ):   # noqa: F811
    asked = []
    row   = { "title": "a reviewed row", "body": f"```json\n{json.dumps( MISS )}\n```", "updated_ts": "2026-11-29T10:00:00Z" }
    scratch[ "store" ].query_all = lambda key: asked.append( key ) or ( True, 200, { "tasks": [ row ] } )
    summary = run_librarian( scratch, monkeypatch )
    path    = chs.data_dir( scratch[ "root" ] ).parent / "reuse-review" / "librarian" / lt.MISSES_NAME
    assert scratch[ "data" ] in path.parents and summary[ "misses" ] == 1
    assert [ json.loads( line ) for line in path.read_text( encoding="utf-8" ).splitlines() ] == [ MISS ]
    assert sr.LIBRARIAN_KEY in asked
    assert sr.folder_snapshot( scratch[ "lupin" ] ) == scratch[ "before" ]


def test_the_second_repos_librarian_runs_its_vector_check( scratch, monkeypatch ):   # noqa: F811
    summary = run_librarian( scratch, monkeypatch )
    assert summary[ "vector_status" ] == { "stale": True, "reasons": [ "the set has no build info" ] }
    status = vr.refresh_dir( str( scratch[ "root" ] ) ) / vector_status.STATUS_NAME
    assert scratch[ "data" ] in status.parents and json.loads( status.read_text( encoding="utf-8" ) )[ "stale" ] is True
    filed = [ r for r in scratch[ "store" ].created if r[ "title" ] == f"{sr.TITLE_PREFIX} reuse vector set is stale" ]
    assert len( filed ) == 1 and ( filed[ 0 ][ "project" ], filed[ 0 ][ "correlation_key" ] ) == ( sr.NAME, sr.LIBRARIAN_KEY )
    assert f"Rebuild: python -m cosa.repo.symindex.vector_refresh --force --root {scratch[ 'root' ]}\n" in filed[ 0 ][ "body" ]
    assert sr.folder_snapshot( scratch[ "lupin" ] ) == scratch[ "before" ]


def test_lupins_stale_row_keeps_its_title_and_a_rebuild_command_with_no_root():
    status = { "reasons": [ "old" ], **{ k: None for k in ( "built_at", "age_hours", "index_differs", "missing_purpose_lines", "last_outcome", "last_error", "last_attempt_at", "checked_at" ) } }
    title, body = vector_status.stale_row( status, "/a/lupin/checkout" )
    assert title == "[LUPIN] reuse vector set is stale"
    assert "Rebuild: python -m cosa.repo.symindex.vector_refresh --force\n" in body and "--root" not in body
