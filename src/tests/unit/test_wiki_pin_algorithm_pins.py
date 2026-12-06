"""
Every pinned wiki page records the extractor logic the index is built with now.

Wiki lint switches its stale-pin check off for every page when any page records another pin algorithm. So an edit to
an extractor file that leaves the pages alone turns the check off, and lint still runs. This test goes red instead.
It compares the extractor logic version only. The Python and TypeScript versions in the same line depend on the host.
"""
import pathlib
import subprocess

from cosa.repo.symindex.build import EXTRACTOR_LOGIC
from cosa.repo.symindex.wiki_lint import ALGO_RE, FRONT_RE, PIN_RE

REPO_ROOT = pathlib.Path( __file__ ).resolve().parents[ 3 ]


def _pinned_pages():
    """Ensures: returns { path: pin_algorithm or None } for each tracked page that pins."""
    names = subprocess.run( [ "git", "-C", str( REPO_ROOT ), "ls-files", "-z", "src/docs/wiki/capabilities/*.md" ],
                            capture_output=True, text=True, check=True ).stdout.split( "\0" )
    pages = {}
    for name in filter( None, names ):
        front = FRONT_RE.match( ( REPO_ROOT / name ).read_text( encoding="utf-8" ) )
        if front is None or not PIN_RE.search( front.group( 1 ) ): continue
        algo = ALGO_RE.search( front.group( 1 ) )
        pages[ name ] = algo.group( 1 ) if algo else None
    return pages


def test_every_pinned_wiki_page_records_the_current_extractor_logic():
    pages = _pinned_pages()
    assert pages, "no pinned page was found, so nothing was checked"
    behind = sorted( name for name, algo in pages.items() if algo is None or f".x{EXTRACTOR_LOGIC}" not in algo.split( "/" )[ 0 ] )
    assert behind == [], (
        f"{len( behind )} of {len( pages )} pinned pages do not record extractor logic x{EXTRACTOR_LOGIC}, so wiki lint checks no pin on any page. "
        "Build the index, compare each page's pins with it, then update the pin_algorithm line. First: " + ", ".join( behind[ :3 ] )
    )
