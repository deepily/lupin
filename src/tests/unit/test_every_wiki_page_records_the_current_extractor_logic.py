"""
Every pinned wiki page records the extractor logic the symbol index computes now.

The wiki lint switches its stale check off for every page when one page records another
algorithm. So an extractor edit that leaves the pages alone turns the check off without
reddening anything. This guard turns red in the commit that makes the edit.
"""
import pathlib
import re

import cosa.utils.util as cu
from cosa.repo.symindex import build as bd
from cosa.repo.symindex.wiki_lint import ALGO_RE, FRONT_RE, PIN_RE

LOGIC_RE = re.compile( r"\.x([0-9a-f]{6})(?:/|$)" )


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


def test_the_wiki_has_pinned_pages_to_check():
    """A scan that finds no page would pass the check below on nothing."""
    assert len( pinned_pages() ) > 500


def test_every_pinned_wiki_page_records_the_current_extractor_logic():
    behind = { name: algo for name, algo in pinned_pages().items()
               if not algo or not LOGIC_RE.search( algo ) or LOGIC_RE.search( algo ).group( 1 ) != bd.EXTRACTOR_LOGIC }
    assert not behind, (
        f"{len( behind )} pages do not record extractor logic x{bd.EXTRACTOR_LOGIC}, so the wiki stale check is off for every page. "
        "If your extractor edit leaves existing pins unchanged, rewrite only the pin_algorithm line of each page; "
        f"otherwise re-pin them. First ten: {sorted( behind.items() )[ :10 ]}"
    )
