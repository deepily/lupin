"""
The doc viewer's buttons sit in the black fixed header, never over content.

Floating buttons hid a page title, and in the side panel a file's size. The side panel is
this same page in an iframe, so a narrow viewport is its layout.

The real viewer page, nav script and CSS are served from this tree into a headless
chromium, with the API stubbed. Geometry is measured, not class names. Needs no server.

Venue: :7999 (unit tier).
"""

import base64
import json
import os
import time

import pytest
from playwright.sync_api import sync_playwright

import cosa.utils.util as cu

STATIC = cu.get_project_root() + "/src/lupin_app/static"
ORIGIN = "http://viewer.test"
WIDTHS = [ 320, 500, 769, 1280, 1920 ]

_CLAIMS = base64.urlsafe_b64encode( json.dumps( { "exp": int( time.time() ) + 86_400, "roles": [ "admin" ] } ).encode() ).decode().rstrip( "=" )
_SIGN_IN = (
    f"localStorage.setItem( 'lupin_access_token', 'x.{_CLAIMS}.y' );"
    "localStorage.setItem( 'user_data', JSON.stringify( { email: 'someone@example.com', role: 'admin', roles: [ 'admin' ] } ) );"
)

MARKDOWN = "# A title long enough to reach the right edge of the reading column, twice over\n\n" + "para\n\n" * 200
LISTING  = { "kind": "directory", "scope": "lupin", "path": "src/rnd", "entries": [
    { "name": f"a-long-file-name-number-{n}-that-reaches-the-size-column.md", "kind": "file", "size": 20_000,
      "view_url": f"/app/docs?path=lupin%2Fsrc%2Frnd%2F{n}.md" } for n in range( 60 ) ] }

FILE_PATH, FOLDER_PATH = "lupin/src/rnd/notes.md", "lupin/src/rnd"
FILE_BUTTONS    = [ "doc-folder-btn", "doc-copy-btn", "doc-download-btn", "doc-podcast-btn" ]
LISTING_BUTTONS = [ "doc-upload-btn", "doc-refresh-btn" ]

# Every visible button's box, the header's box, and where the content starts.
_GEOMETRY = """ids => {
    const box = el => { const r = el.getBoundingClientRect(); return { top: r.top, bottom: r.bottom, left: r.left, right: r.right }; };
    const nav = document.getElementById( 'lupin-nav' );
    return {
        nav        : box( nav ),
        contentTop : document.getElementById( 'doc-viewer-target' ).getBoundingClientRect().top + window.scrollY,
        buttons    : ids.map( id => {
            const el = document.getElementById( id ), b = box( el );
            const hit = document.elementFromPoint( ( b.left + b.right ) / 2, ( b.top + b.bottom ) / 2 );
            return { id, inNav: nav.contains( el ), onTop: hit === el, ...b };
        } ),
        width      : document.documentElement.clientWidth,
    };
}"""


@pytest.fixture( scope="module" )
def browser():
    with sync_playwright() as pw:
        b = pw.chromium.launch()
        yield b
        b.close()


def _serve( route, with_nav ):
    url  = route.request.url[ len( ORIGIN ): ]
    path = url.split( "?" )[ 0 ]
    if path == "/app/docs":
        return route.fulfill( path=STATIC + "/html/document-viewer.html", content_type="text/html" )
    if path == "/static/js/lupin-nav.js" and not with_nav:
        return route.fulfill( status=404, body="" )
    if path.startswith( "/static/" ):
        # The podcast bundle under dist/ is a build product; the tests un-hide its button themselves.
        local = STATIC + path[ len( "/static" ): ]
        if "/dist/" not in path and os.path.isfile( local ): return route.fulfill( path=local )
        return route.fulfill( status=404, body="" )
    if path == "/api/docs/scopes":
        return route.fulfill( json={ "scopes": [ { "name": "lupin", "allowed_prefixes": [] } ] } )
    if path == "/api/docs/file":
        if url.endswith( "notes.md" ):
            return route.fulfill( headers={ "content-type": "text/markdown; charset=utf-8" }, body=MARKDOWN )
        return route.fulfill( json=LISTING )
    return route.fulfill( status=404, body="" )


@pytest.fixture
def open_viewer( browser ):
    pages = []

    def _open( target, width, with_nav=True ):
        page = browser.new_page( viewport={ "width": width, "height": 600 } )
        pages.append( page )
        page.add_init_script( _SIGN_IN )
        page.route( ORIGIN + "/**", lambda route: _serve( route, with_nav ) )
        page.goto( f"{ORIGIN}/app/docs?path={target}" )
        if target == FILE_PATH:
            page.locator( "#doc-viewer-target h1" ).wait_for( timeout=5_000 )
            page.evaluate( "() => { document.getElementById( 'doc-podcast-btn' ).hidden = false; }" )
        else:
            page.locator( ".doc-dir-listing" ).wait_for( timeout=5_000 )
            page.locator( "#doc-upload-btn" ).wait_for( state="visible", timeout=5_000 )
        _settle( page )
        return page

    yield _open
    for page in pages: page.close()


def _settle( page ):
    """Two frames: the ResizeObserver that pads the body runs between them."""
    page.evaluate( "() => new Promise( done => requestAnimationFrame( () => requestAnimationFrame( done ) ) )" )


def _assert_buttons_in_header_and_content_below( page, ids ):
    g = page.evaluate( _GEOMETRY, ids )
    assert [ b[ "id" ] for b in g[ "buttons" ] ] == ids
    for b in g[ "buttons" ]:
        assert b[ "inNav" ], f"{b[ 'id' ]} is not inside the header"
        assert b[ "onTop" ], f"{b[ 'id' ]} is covered by something else: {b}"
        assert b[ "top" ] >= g[ "nav" ][ "top" ] and b[ "bottom" ] <= g[ "nav" ][ "bottom" ], f"{b[ 'id' ]} leaves the header: {b} {g[ 'nav' ]}"
        assert b[ "left" ] >= 0 and b[ "right" ] <= g[ "width" ], f"{b[ 'id' ]} is off the screen: {b} width={g[ 'width' ]}"
    assert g[ "contentTop" ] >= g[ "nav" ][ "bottom" ], f"the header covers the content: starts at {g[ 'contentTop' ]}, header ends at {g[ 'nav' ][ 'bottom' ]}"
    return g


@pytest.mark.parametrize( "width", WIDTHS )
@pytest.mark.parametrize( "target,ids", [ ( FILE_PATH, FILE_BUTTONS ), ( FOLDER_PATH, LISTING_BUTTONS ) ], ids=[ "file", "folder" ] )
def test_buttons_are_in_the_header_at_the_top_and_after_scrolling( open_viewer, target, ids, width ):
    page   = open_viewer( target, width )
    before = _assert_buttons_in_header_and_content_below( page, ids )

    page.evaluate( "() => window.scrollTo( 0, 1500 )" )
    _settle( page )
    assert page.evaluate( "() => window.scrollY" ) > 500, "the page did not scroll, so this proves nothing"
    after = page.evaluate( _GEOMETRY, ids )
    assert after[ "buttons" ] == before[ "buttons" ], "the buttons moved or were covered while scrolling"


@pytest.mark.parametrize( "width", [ 320, 1280 ] )
def test_the_podcast_question_grows_the_header_instead_of_covering_the_title( open_viewer, width ):
    page  = open_viewer( FILE_PATH, width )
    short = page.evaluate( _GEOMETRY, FILE_BUTTONS )
    page.evaluate( """() => {
        document.getElementById( 'doc-podcast-text' ).textContent = 'Make a podcast of notes.md (1.2 KB)? The whole file is read out to a voice model.';
        document.getElementById( 'doc-podcast-confirm' ).hidden = false;
    }""" )
    _settle( page )
    tall = _assert_buttons_in_header_and_content_below( page, FILE_BUTTONS + [ "doc-podcast-yes", "doc-podcast-cancel" ] )
    assert tall[ "nav" ][ "bottom" ] > short[ "nav" ][ "bottom" ]

    page.evaluate( "() => { document.getElementById( 'doc-podcast-confirm' ).hidden = true; }" )
    _settle( page )
    back = _assert_buttons_in_header_and_content_below( page, FILE_BUTTONS )
    assert back[ "contentTop" ] == short[ "contentTop" ], "closing the question left the page padded"


def test_the_open_hamburger_menu_paints_above_the_buttons( open_viewer ):
    page = open_viewer( FILE_PATH, 500 )
    page.locator( ".lupin-nav-toggle" ).click()
    covered = page.evaluate( """() => [ ...document.querySelectorAll( '.lupin-nav-link' ) ].map( a => {
        const r = a.getBoundingClientRect();
        // A grid over the whole link: the buttons overlap only part of the first row's height.
        const hits = [ 0.1, 0.3, 0.5, 0.7, 0.9 ].flatMap( x => [ 0.1, 0.3, 0.5, 0.9 ].map( y =>
            document.elementFromPoint( r.left + r.width * x, r.top + r.height * y ) ) );
        return hits.every( h => a.contains( h ) ) ? null : a.textContent;
    } ).filter( Boolean )""" )
    assert page.locator( ".lupin-nav-link" ).count() > 0
    assert covered == [], f"menu links covered by the buttons: {covered}"


def test_a_narrow_header_wraps_whole_buttons_onto_more_rows( open_viewer ):
    """Without wrapping, the row squeezes each button until its label breaks over two lines."""
    wide   = open_viewer( FILE_PATH, 1280 ).evaluate( _GEOMETRY, FILE_BUTTONS )[ "buttons" ]
    narrow = open_viewer( FILE_PATH, 320 ).evaluate( _GEOMETRY, FILE_BUTTONS )[ "buttons" ]
    one_line = wide[ 0 ][ "bottom" ] - wide[ 0 ][ "top" ]
    assert len( { b[ "top" ] for b in wide } ) == 1
    assert len( { b[ "top" ] for b in narrow } ) > 1, "four buttons cannot fit one 320px row, so they should wrap"
    for b in narrow:
        assert b[ "bottom" ] - b[ "top" ] == pytest.approx( one_line, abs=1 ), f"{b[ 'id' ]} is squeezed onto two lines"


def test_a_page_with_no_header_still_covers_nothing( open_viewer ):
    page = open_viewer( FILE_PATH, 500, with_nav=False )
    assert page.locator( "#lupin-nav" ).count() == 0
    bar_bottom = page.evaluate( "() => document.getElementById( 'doc-download-btn' ).getBoundingClientRect().bottom" )
    title_top  = page.evaluate( "() => document.querySelector( '#doc-viewer-target h1' ).getBoundingClientRect().top" )
    assert 0 < bar_bottom <= title_top, f"the buttons overlap the title: {bar_bottom} > {title_top}"
