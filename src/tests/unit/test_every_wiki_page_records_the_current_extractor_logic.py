"""
Every pinned wiki page records the pin algorithm a symbol index build would record now.

The wiki lint switches its stale check off for every page when one page records another
algorithm. So an extractor edit, or a new Python or TypeScript version, that leaves the
pages alone turns the check off without reddening anything. This guard compares the whole
string, as the lint does, and turns red in the commit that makes the change.
"""
import pathlib

import pytest

import cosa.utils.util as cu
from cosa.repo.symindex import build as bd
from cosa.repo.symindex.spec import repo_keys, spec_for
from cosa.repo.symindex.wiki_lint import ALGO_RE, FRONT_RE, PIN_RE


def pinned_pages():
    """
    Read the algorithm line of every capability page that pins a symbol.

    Requires:
        - the wiki capabilities folder exists under the project root

    Ensures:
        - returns { page name: the recorded pin_algorithm, or None }
        - a page that pins nothing is left out
    """
    folder, found = cu.get_project_root() + "/src/docs/wiki/capabilities", {}
    for page in sorted( pathlib.Path( folder ).glob( "*.md" ) ):
        match = FRONT_RE.match( page.read_text( encoding="utf-8" ) )
        front = match.group( 1 ) if match else ""
        if not PIN_RE.findall( front ): continue
        algo = ALGO_RE.search( front )
        found[ page.stem ] = algo.group( 1 ) if algo else None
    return found


def current_algorithm():
    """
    Name the pin algorithm a build of this tree would record.

    Requires:
        - node and the typescript package are available

    Ensures:
        - returns the string the lint compares every page with
        - fails, naming the tool, when one is missing, because the string would be short
    """
    root = cu.get_project_root()
    algorithm, missing = bd.environment( spec_for( root, *repo_keys( root ) ) )
    assert not missing, f"cannot name the pin algorithm, these tools are missing: {missing}"
    return algorithm


def pages_behind( pages, algorithm ):
    """Return the pages of { name: recorded } whose recorded string is not `algorithm`."""
    return { name: recorded for name, recorded in pages.items() if recorded != algorithm }


def test_the_wiki_has_pinned_pages_to_check():
    """A scan that finds no page would pass the check below on nothing."""
    assert len( pinned_pages() ) > 500


@pytest.mark.parametrize( "part", [ ".x", "/ts" ] )
def test_a_page_differing_in_any_part_of_the_label_is_behind( part ):
    """An older extractor logic and an older TypeScript version each switch the stale check off."""
    current = current_algorithm()
    assert part in current
    older = current.replace( part, part + "0" )
    assert pages_behind( { "same": current, "older": older, "none": None }, current ) == { "older": older, "none": None }


def test_every_pinned_wiki_page_records_the_current_pin_algorithm():
    current = current_algorithm()
    behind  = pages_behind( pinned_pages(), current )
    assert not behind, (
        f"{len( behind )} pages do not record {current}, so the wiki stale check is off for every page. "
        "If the change leaves existing pins unchanged, rewrite only the pin_algorithm line of each page; "
        f"otherwise re-pin them. First ten: {sorted( behind.items(), key=lambda item: item[ 0 ] )[ :10 ]}"
    )
