"""
The code check on Lupin itself, whose index ids carry no repo name.

Venue: :7999-eligible. It builds the index of this checkout, which takes some seconds, and writes only under the
test's temporary folder.
"""
import json

import pytest

import cosa.utils.util as cu
from cosa.agents.process_explainer import architecture_check as ac
from cosa.agents.process_explainer import checks, code_check
from cosa.repo.symindex import build
from cosa.rest.routers._scope_registry import ScopeConfig
from tests.unit.test_process_explainer_checks import Site, StandIn, scene_data
from tests.unit.test_process_explainer_code_check import config, drawing  # noqa: F401 -- config is a fixture

REAL    = "lupin:cosa.agents.process_explainer.code_check.read_code_sources"
MADE_UP = "lupin:cosa.agents.process_explainer.code_check.make_believe"


def lupin():
    """The repos entry for the checkout under test."""
    return { "lupin": ScopeConfig( name="lupin", root=cu.get_project_root(), allowed_prefixes=() ) }


@pytest.fixture( scope="module" )
def collected():
    """One real index of this checkout for the module, since building it is slow."""
    held = {}
    real = build.collect
    def once( spec ):
        if spec.name not in held: held[ spec.name ] = real( spec )
        return held[ spec.name ]
    patch = pytest.MonkeyPatch()
    patch.setattr( build, "collect", once )
    yield held
    patch.undo()


def test_every_row_of_the_real_lupin_index_is_keyed_under_the_repo_name( collected, config ):
    symbols, _, _, why = code_check.read_repo_index( "lupin", lupin(), config )
    rows = collected[ "lupin" ][ "all_symbols" ]
    assert why is None and rows
    assert not any( row[ "id" ].startswith( "lupin:" ) for row in rows )
    assert symbols == { f"lupin:{row[ 'id' ]}": row[ "pin" ] for row in rows }


def test_a_real_lupin_function_passes_and_a_made_up_one_is_refused( collected, config ):
    report = code_check.check_code( drawing( REAL, MADE_UP ), lupin(), config=config )
    assert list( report[ "pins" ] ) == [ REAL ]
    assert report[ "refused" ] == [ f"arrow 1 in state 'now': the code '{MADE_UP}' is not in the index of the repo 'lupin'" ]
    assert report[ "could_not_check" ] == []


def test_a_scene_file_that_draws_a_lupin_function_passes_the_assembled_check( collected, config, tmp_path ):
    site = Site( tmp_path )
    data = scene_data()
    data[ "elements" ][ "server" ][ "now" ][ "source" ] = { "code": REAL }
    site.write( data )
    repos = { **site.repos, **lupin() }
    checks.check_explainer( site.scene, repos, site.folder, config=site.config, agy_bin=str( site.agy ), runner=StandIn(), sleep=site.waits.append )
    result = ac.check_architecture( site.scene, repos, str( site.folder ), config )
    assert result[ "architecture" ][ "result" ] == checks.PASS
    assert list( result[ "architecture" ][ "code" ][ "pins" ] ) == [ REAL ]
    assert json.loads( ( site.folder / "checks.json" ).read_text() )[ "architecture" ] == result[ "architecture" ]
