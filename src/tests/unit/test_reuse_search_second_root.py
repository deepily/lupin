"""
The resident search over more than one repository: extra roots and the two held limits.

The router is mounted on a small app and makes its own resident search from the two variables.
A folder that passes confinement holds no vector set here, so it answers 503 and a refused one 403.
"""
import json
import os

import pytest
from fastapi.testclient import TestClient

from cosa.repo.symindex.candidates import errors as ce
from cosa.repo.symindex.candidates import resident, storage_paths
from cosa.repo.symindex.candidates.errors import CandidateError
from cosa.rest.routers import job_summary
from cosa.rest.routers import reuse_candidates as rc
from lupin_mcp import host_snapshot as hs
from tests.unit.test_candidates_resident import ENTRIES, QUERY
from tests.unit.test_host_snapshot import NOW, runner
from tests.unit.test_reuse_candidates_router import app_with


class Settings:
    """The INI keys the count reads, from a dict."""

    def __init__( self, values ): self.values = values

    def get( self, key, default=None, silent=False, return_type=None ):
        value = self.values.get( key, default )
        return [ part.strip() for part in value.split( "," ) ] if return_type == "list-string" and isinstance( value, str ) else value


@pytest.fixture
def repos( tmp_path, monkeypatch ):
    """A lupin tree, repos with and without a published index, and one with no path."""
    monkeypatch.setenv( "DEEPILY_DATA_DIR", str( tmp_path / "projects-data" ) )
    monkeypatch.setenv( "LUPIN_REUSE_REVIEW_DATA_SUBDIR", "reuse-review" )
    ( tmp_path / "lupin" / "src" / "cosa" ).mkdir( parents=True )
    ( tmp_path / "lupin" / "src" / "lupin_mcp" ).mkdir()
    for name in ( "mobile", "bare" ): ( tmp_path / name ).mkdir()
    published = tmp_path / "projects-data" / "mobile" / "reuse-review" / "index" / "mobile"
    ( published / "gen-1" ).mkdir( parents=True )
    ( published / "current" ).symlink_to( published / "gen-1" )
    values = { "external repos": "lupin, mobile, bare, pathless",
               "external repo lupin path": str( tmp_path / "lupin" ),
               "external repo mobile path": str( tmp_path / "mobile" ),
               "external repo bare path": str( tmp_path / "bare" ) }
    settings = Settings( values )
    monkeypatch.setattr( storage_paths, "build_config", lambda: settings )
    return tmp_path, values


@pytest.fixture
def served( repos, monkeypatch ):
    """The router with its own resident search: two roots and two published repos."""
    tmp_path, _ = repos
    for name in ( "first", "second", "outside", "second-evil" ):
        ( tmp_path / name / "vectors" ).mkdir( parents=True )
    monkeypatch.setenv( rc.ROOT_VARIABLE, str( tmp_path / "first" ) )
    monkeypatch.setenv( rc.EXTRA_ROOTS_VARIABLE, str( tmp_path / "second" ) )
    monkeypatch.setitem( rc._held, "search", None )
    return TestClient( app_with() ), tmp_path


def upload( client, key ): return client.put( "/api/reuse-candidates/stage", json={ "key": key, "entries": ENTRIES } )


def ask( client, folder, key="k0" ):
    return client.post( "/api/reuse-candidates/search", json={ "stage_key": key, "need": "profile", "K": 3, "vectors_dir": str( folder ), "query_vectors": QUERY } )


def test_a_folder_under_either_root_is_read_and_a_folder_under_none_is_refused( served ):
    client, tmp_path = served
    upload( client, "k0" )
    for inside in ( "first", "second" ):
        answer = ask( client, tmp_path / inside / "vectors" )
        assert ( answer.status_code, answer.json()[ "error" ] ) == ( 503, ce.VECTOR_SET_UNAVAILABLE ), inside
    for outside in ( "outside", "second-evil" ):
        answer = ask( client, tmp_path / outside / "vectors" )
        assert ( answer.status_code, answer.json()[ "error" ] ) == ( 403, ce.PATH_REFUSED ), outside


def test_two_published_repos_hold_twice_the_stages_of_one( served ):
    client, tmp_path = served
    held = [ f"k{n}" for n in range( 2 * resident.MAX_STAGES + 1 ) ]
    for key in held: upload( client, key )
    codes = [ ask( client, tmp_path / "first" / "vectors", key ).status_code for key in held ]
    assert codes == [ 409 ] + [ 503 ] * ( 2 * resident.MAX_STAGES )
    assert rc.resident()._max_v == 2 * resident.MAX_VECTOR_SETS


def test_the_count_takes_the_lupin_tree_and_each_registered_repo_with_a_published_index( repos ):
    assert rc.published_repo_count() == 2


def test_the_count_is_one_when_no_repo_has_a_path( repos ):
    assert rc.published_repo_count( Settings( { "external repos": "pathless" } ) ) == 1


def test_the_extra_roots_are_the_variables_absolute_folders_and_none_by_default():
    assert rc.extra_roots( {} ) == () and rc.extra_roots( { rc.EXTRA_ROOTS_VARIABLE: "  " } ) == ()
    assert rc.extra_roots( { rc.EXTRA_ROOTS_VARIABLE: " /a/one : :/b/two:" } ) == ( "/a/one", "/b/two" )


def test_a_relative_extra_root_is_refused_by_name_and_answers_403( served, monkeypatch ):
    client, _ = served
    monkeypatch.setenv( rc.EXTRA_ROOTS_VARIABLE, "relative/folder" )
    with pytest.raises( CandidateError ) as refused: rc.extra_roots()
    assert refused.value.code == ce.PATH_REFUSED and "relative/folder" in refused.value.detail
    answer = upload( client, "k0" )
    assert ( answer.status_code, answer.json()[ "error" ] ) == ( 403, ce.PATH_REFUSED )


def test_a_relative_second_extra_root_is_refused_after_an_absolute_first():
    with pytest.raises( CandidateError ) as refused: rc.extra_roots( { rc.EXTRA_ROOTS_VARIABLE: os.pathsep.join( ( "/a/one", "relative/two" ) ) } )
    assert refused.value.code == ce.PATH_REFUSED and "relative/two" in refused.value.detail


def test_with_an_extra_root_the_jobs_page_and_the_host_snapshot_read_the_first_root( tmp_path, monkeypatch ):
    import cosa.rest.job_registry as jr
    first, second = tmp_path / "first", tmp_path / "second"
    monkeypatch.setenv( rc.ROOT_VARIABLE, str( first ) )
    monkeypatch.setenv( rc.EXTRA_ROOTS_VARIABLE, str( second ) )
    assert job_summary.live_deps()[ 1 ] == str( first )
    registry = tmp_path / jr.REGISTRY_FILE
    registry.parent.mkdir( parents=True )
    registry.write_text( json.dumps( { "schema": "job-registry/1", "defaults": {}, "jobs": [] } ), encoding="utf-8" )
    environ = { "LUPIN_ROOT": str( tmp_path ), rc.ROOT_VARIABLE: str( first ), rc.EXTRA_ROOTS_VARIABLE: str( second ) }
    assert hs.main( [], environ, NOW, runner() ) == 0
    assert ( first / hs.SNAPSHOT_FILE ).exists() and not second.exists()


def refused( answer ): return ( answer.status_code, answer.json()[ "error" ] ) == ( 403, ce.PATH_REFUSED )


def passed_confinement( answer ): return ( answer.status_code, answer.json()[ "error" ] ) == ( 503, ce.VECTOR_SET_UNAVAILABLE )


def test_every_extra_root_is_read_not_only_the_first( served, monkeypatch ):
    client, tmp_path = served
    ( tmp_path / "third" / "vectors" ).mkdir( parents=True )
    monkeypatch.setenv( rc.EXTRA_ROOTS_VARIABLE, os.pathsep.join( str( tmp_path / n ) for n in ( "second", "third" ) ) )
    upload( client, "k0" )
    for inside in ( "first", "second", "third" ):
        assert passed_confinement( ask( client, tmp_path / inside / "vectors" ) ), inside
    assert refused( ask( client, tmp_path / "outside" / "vectors" ) )


def test_an_extra_root_that_is_a_link_allows_what_it_resolves_to_and_nothing_a_link_leads_out_to( served, monkeypatch ):
    client, tmp_path = served
    ( tmp_path / "linked" ).symlink_to( tmp_path / "second" )
    ( tmp_path / "second" / "escape" ).symlink_to( tmp_path / "outside" )
    monkeypatch.setenv( rc.EXTRA_ROOTS_VARIABLE, str( tmp_path / "linked" ) )
    upload( client, "k0" )
    for inside in ( tmp_path / "linked" / "vectors", tmp_path / "second" / "vectors" ):
        assert passed_confinement( ask( client, inside ) ), inside
    for outside in ( tmp_path / "linked" / "escape" / "vectors", tmp_path / "second" / "escape" / "vectors", tmp_path / "outside" / "vectors",
                     tmp_path / "linked" / ".." / "outside" / "vectors" ):
        assert refused( ask( client, outside ) ), outside
