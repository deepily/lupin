"""
fetch_similar lists the Python definitions whose body matches the entry's.

The judge sees only a signature and a docstring, so two helpers with one body and two stories were
never put side by side. These tests give a judge that calls everything unrelated, as it did then.
"""
import pytest

from cosa.repo.doc_lint import jev_transport
from lupin_mcp import reuse_tools as rt
from tests.unit.symindex_helpers import make_lupin_repo
from tests.unit.test_reuse_tools import UNREL

SEAMS = '''"""Two seams."""


def _hold_awaiting_or_none( hold_awaiting_fn, sid ):
    """Ask the hold seam what one seat's honoured hold is waiting for."""
    if hold_awaiting_fn is None:
        return None
    try:
        awaiting = hold_awaiting_fn( sid )
    except Exception:
        return None
    return awaiting if isinstance( awaiting, str ) and awaiting else None


def _project_or_none( project_fn, sid ):
    """Ask the project seam for one seat's project name."""
    if project_fn is None:
        return None
    try:
        project = project_fn( sid )
    except Exception:
        return None
    return project if isinstance( project, str ) and project else None


def _undocumented_twin( fn, key ):
    if fn is None:
        return None
    try:
        value = fn( key )
    except Exception:
        return None
    return value if isinstance( value, str ) and value else None


def _near_miss( fn, key ):
    """The same statement types, and one operator differs."""
    if fn is None:
        return None
    try:
        value = fn( key )
    except Exception:
        return None
    return value if isinstance( value, str ) or value else None


def _tiny( a ):
    return a


def _tiny_too( b ):
    return b


class Holder:
    """A class has no body to compare."""
'''


class AllUnrelated:
    """A judge that answers every request with `unrelated`."""

    def post( self, body ): return UNREL


@pytest.fixture
def ctx( tmp_path, monkeypatch ):
    monkeypatch.delenv( jev_transport.KEY_VARIABLE, raising=False )
    root = make_lupin_repo( tmp_path )
    ( root / "src" / "cosa" / "seams.py" ).write_text( SEAMS, encoding="utf-8" )
    ( tmp_path / "data" ).mkdir()
    return rt.ReuseContext( root, tmp_path / "data", out_dir=tmp_path / "out", transport=AllUnrelated() )


def ids( result ): return [ row[ "id" ] for row in result[ "same_body" ] ]


def test_a_twin_the_judge_calls_unrelated_is_still_listed( ctx ):
    r = rt.fetch_similar_impl( "cosa.seams._hold_awaiting_or_none", ctx, language="py" )
    assert r[ "status" ] == "ok" and r[ "shortlist" ] == []
    assert ids( r ) == [ "cosa.seams._project_or_none", "cosa.seams._undocumented_twin" ]
    assert r[ "same_body" ][ 0 ][ "file" ] == "src/cosa/seams.py" and r[ "same_body" ][ 0 ][ "line" ] == 15


def test_a_search_across_languages_lists_the_twins_too( ctx ):
    assert "cosa.seams._project_or_none" in ids( rt.fetch_similar_impl( "cosa.seams._hold_awaiting_or_none", ctx, language="all" ) )


def test_a_checked_body_with_no_twin_answers_an_empty_list( ctx ):
    assert rt.fetch_similar_impl( "cosa.seams._near_miss", ctx, language="py" )[ "same_body" ] == []


def test_a_repeated_name_is_compared_under_the_number_the_index_gave_it( ctx ):
    twin = SEAMS.split( "def _project_or_none" )[ 1 ].split( "def _undocumented_twin" )[ 0 ]
    text = "def pick( a ):\n    return a\n\n\ndef pick" + twin
    ( ctx.root / "src" / "cosa" / "again.py" ).write_text( text, encoding="utf-8" )
    r = rt.fetch_similar_impl( "cosa.again.pick#2", ctx, language="py" )
    assert "cosa.seams._project_or_none" in ids( r )
    back = rt.fetch_similar_impl( "cosa.seams._project_or_none", ctx, language="py" )
    assert [ row[ "line" ] for row in back[ "same_body" ] if row[ "id" ] == "cosa.again.pick#2" ] == [ 5 ]
    assert "cosa.again.pick" not in ids( back )


@pytest.mark.parametrize( "entry,language", [ ( "cosa.seams._tiny", "py" ), ( "cosa.seams.Holder", "py" ), ( "cosa.seams._project_or_none", "ts" ) ] )
def test_a_body_that_was_not_compared_answers_none_and_not_an_empty_list( ctx, entry, language ):
    r = rt.fetch_similar_impl( entry, ctx, language=language )
    assert r[ "status" ] == "ok" and r[ "same_body" ] is None
