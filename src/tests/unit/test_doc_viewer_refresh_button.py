"""
Unit tests for the doc viewer's ↻ Refresh button on a folder listing.

Both clients show a folder listing through `document-viewer.html` in an iframe, so this one
page carries the button for both. Its script is inline, so `wireRefresh` is sliced out of the
served page by its own anchors and run under node against small fakes.

Venue: :7999 (unit, no server).
"""

import json
import re
import shutil
import subprocess
import unittest

import cosa.utils.util as cu

_HTML = cu.get_project_root() + "/src/lupin_app/static/html/document-viewer.html"
_NODE = shutil.which( "node" )

_START = "function wireRefresh("
_END   = "// Ticket 416d4b00 — the Roots panel"

_HARNESS = r"""
const src = process.argv[ 1 ];
const scenario = JSON.parse( process.argv[ 2 ] );

function makeEl( id ) {
    const el = { id, dataset: {}, hidden: true, disabled: false, textContent: "", listeners: [] };
    el.addEventListener = ( ev, fn ) => { el.listeners.push( [ ev, fn ] ); };
    return el;
}
const ids = [ "doc-viewer-toolbar", "doc-refresh-btn", "doc-download-status", "doc-viewer-target" ];
const els = Object.fromEntries( ids.map( ( i ) => [ i, makeEl( i ) ] ) );
global.document = { getElementById: ( id ) => id === scenario.missing ? null : els[ id ] };

const fetches = [];
const rendered = [];
let disabledInFlight = null;
global.window = { __docViewerAuthedFetch: async ( url, init ) => {
    fetches.push( [ url, init ] );
    disabledInFlight = els[ "doc-refresh-btn" ].disabled;
    if ( scenario.fetchThrows ) throw new Error( "network down" );
    return { ok: scenario.status === 200, status: scenario.status, json: async () => scenario.payload };
} };
const render = async ( listing, target ) => { rendered.push( [ listing, target.id ] ); };

const wireRefresh = new Function( "renderDirectoryListing", src + "; return wireRefresh;" )( render );

( async () => {
    wireRefresh( "/api/docs/file?path=lupin%2Fsrc" );
    if ( scenario.twice ) wireRefresh( "/api/docs/file?path=lupin%2Fsrc" );
    const btn = els[ "doc-refresh-btn" ];
    const out = { hidden: btn.hidden, barHidden: els[ "doc-viewer-toolbar" ].hidden,
                  events: btn.listeners.map( ( l ) => l[ 0 ] ) };
    if ( scenario.click ) {
        els[ "doc-download-status" ].textContent = "old message";
        await btn.listeners[ 0 ][ 1 ]();
        Object.assign( out, { fetches, rendered, disabledInFlight, disabledAfter: btn.disabled,
                              status: els[ "doc-download-status" ].textContent } );
    }
    console.log( JSON.stringify( out ) );
} )();
"""

_LISTING = { "scope": "lupin", "path": "src", "entries": [ { "name": "new.md" } ] }


def _slice():
    with open( _HTML, encoding="utf-8" ) as f: text = f.read()
    assert text.count( _START ) == 1, "wireRefresh anchor must match exactly once"
    assert text.count( _END ) == 1, "end anchor must match exactly once"
    return text[ text.index( _START ) : text.index( _END ) ]


def _run( **scenario ):
    base = { "status": 200, "payload": _LISTING }
    base.update( scenario )
    proc = subprocess.run( [ _NODE, "-e", _HARNESS, _slice(), json.dumps( base ) ],
                           capture_output=True, text=True, timeout=30 )
    assert proc.returncode == 0, proc.stderr
    return json.loads( proc.stdout )


@unittest.skipUnless( _NODE, "node is required to run the viewer's inline script" )
class TestDocViewerRefreshButton( unittest.TestCase ):

    def test_wiring_shows_the_button_and_the_bar_and_attaches_one_handler( self ):
        out = _run( twice=True )
        self.assertFalse( out[ "hidden" ] )
        self.assertFalse( out[ "barHidden" ] )
        self.assertEqual( [ "click" ], out[ "events" ] )

    def test_missing_button_is_a_no_op( self ):
        out = _run( missing="doc-refresh-btn" )
        self.assertTrue( out[ "barHidden" ] )

    def test_click_refetches_the_same_listing_past_the_cache_and_redraws_the_pane( self ):
        out = _run( click=True )
        self.assertEqual( [ [ "/api/docs/file?path=lupin%2Fsrc", { "cache": "no-store" } ] ], out[ "fetches" ] )
        self.assertEqual( [ [ _LISTING, "doc-viewer-target" ] ], out[ "rendered" ] )
        self.assertTrue( out[ "disabledInFlight" ] )
        self.assertFalse( out[ "disabledAfter" ] )
        self.assertEqual( "", out[ "status" ] )

    def test_an_http_error_is_said_and_the_old_listing_stays( self ):
        out = _run( click=True, status=404 )
        self.assertEqual( [], out[ "rendered" ] )
        self.assertEqual( "Refresh failed: HTTP 404", out[ "status" ] )
        self.assertFalse( out[ "disabledAfter" ] )

    def test_an_answer_that_is_not_a_listing_is_not_drawn( self ):
        out = _run( click=True, payload={ "detail": "gone" } )
        self.assertEqual( [], out[ "rendered" ] )
        self.assertEqual( "Refresh failed: the folder listing did not come back", out[ "status" ] )

    def test_a_network_failure_is_said_and_the_button_comes_back( self ):
        out = _run( click=True, fetchThrows=True )
        self.assertEqual( "Refresh failed: network down", out[ "status" ] )
        self.assertFalse( out[ "disabledAfter" ] )

    def test_the_button_sits_right_after_upload_and_only_a_listing_wires_it( self ):
        with open( _HTML, encoding="utf-8" ) as f: text = f.read()
        ids = re.findall( r'<button type="button" id="(doc-[a-z]+-btn)"', text )
        self.assertEqual( ids.index( "doc-upload-btn" ) + 1, ids.index( "doc-refresh-btn" ) )
        self.assertRegex( text, r"await renderDirectoryListing\( payload, target \);\s+"
                                r"wireUpload\( payload, fetchUrl \);\s+wireRefresh\( fetchUrl \);" )
        self.assertEqual( 1, text.count( "wireRefresh( fetchUrl );" ) )


if __name__ == "__main__":
    unittest.main()
