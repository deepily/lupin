"""
The daily vector refresh on a throwaway second repository.

The repo is a real folder with a real index. The judge, the embedder and the settings are
stand-ins, so no model is called. Its data folder is under a temporary folder.
"""
import datetime
import io
import json

import pytest

from cosa.repo.symindex import build as sx_build
from cosa.repo.symindex import candidate_build as cb
from cosa.repo.symindex import vector_refresh as vr
from cosa.repo.symindex.candidates import purpose_lines as pl
from cosa.repo.symindex.candidates import storage_paths as sp
from cosa.repo.symindex.candidates import vector_store as vs
from cosa.repo.symindex.paths import data_dir, default_out_dir
from tests.unit import test_candidates_vector_build as tvb
from tests.unit.test_candidates_storage_paths import FULL, FakeConfig

SOURCE = '''def read_settings( path ):
    """Read the settings of an app."""
    return path


def save_settings( path, values ):
    """Save the settings of an app."""
    return values
'''


@pytest.fixture
def mobile( tmp_path, monkeypatch ):
    """A second repo with two functions, its settings and its own data folder."""
    monkeypatch.setenv( "DEEPILY_DATA_DIR", str( tmp_path / "projects-data" ) )
    monkeypatch.setenv( "LUPIN_ROOT", str( tmp_path / "code-home" ) )
    values = { **FULL, "reuse review data subdir": "reuse-review", "external repo mobile path": "/var/external-projects/mobile" }
    monkeypatch.setattr( sp, "build_config", lambda: FakeConfig( values ) )
    root = tmp_path / "mobile"
    ( root / "app" ).mkdir( parents=True )
    ( root / "app" / "settings.py" ).write_text( SOURCE, encoding="utf-8" )
    return root


def refresh( root, written ):
    """One switched-on run of the refresh, with a stand-in writer and embedder."""
    def writer_factory( args ):
        def write( ids ):
            written.append( list( ids ) )
            return { i: f"purpose of {i}" for i in ids }
        return write

    out = io.StringIO()
    code = vr.main( [ "--root", str( root ), "--force" ], environ={}, now=datetime.datetime( 2026, 11, 29, 11, 0 ), out=out,
                    enabled_fn=lambda: True, writer_factory=writer_factory, client=tvb.FakeClient() )
    return code, json.loads( out.getvalue() )


def test_the_set_is_built_in_the_second_repos_folder_with_a_row_for_each_index_entry( mobile, tmp_path ):
    written = []
    code, summary = refresh( mobile, written )
    assert ( code, summary[ "outcome" ] ) == ( 0, "built" )
    live    = sp.candidate_dir( "vectors", data_dir( mobile ) )
    loaded  = vs.load_vectors( live )
    entries = sx_build.read_searchable( sx_build.current_generation( default_out_dir( mobile ) ) )
    assert live.parent == tmp_path / "projects-data" / "mobile" / "reuse-review"
    assert len( loaded.ids ) > 0 and sorted( loaded.ids ) == sorted( e[ "id" ] for e in entries ) and summary[ "rows" ] == len( entries )
    assert written and not ( mobile / "src" ).exists()


def test_a_second_run_is_clean_says_fresh_and_asks_for_no_purpose_line( mobile ):
    written = []
    refresh( mobile, written )
    written.clear()
    code, summary = refresh( mobile, written )
    assert ( code, summary[ "outcome" ], summary[ "reason" ], written ) == ( 0, "fresh", "fresh", [] )
    record = json.loads( ( vr.refresh_dir( mobile ) / "job-summary.json" ).read_text( encoding="utf-8" ) )
    assert record[ "last_attempt" ][ "outcome" ] == "clean"


def test_the_job_writes_the_lines_of_a_set_that_was_first_built_without_them( mobile ):
    # A seat's first lookup built the mobile set with no purpose lines: the first job run must not call that fresh.
    cb.run( mobile, None, tvb.FakeClient(), environ={}, purposes="skip" )
    written = []
    code, summary = refresh( mobile, written )
    assert ( code, summary[ "outcome" ], summary[ "reason" ] ) == ( 0, "built", "2 pins have no purpose line" )
    assert sum( len( batch ) for batch in written ) == 2
