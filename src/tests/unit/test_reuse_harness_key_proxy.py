"""
The key proxy, between a real client and a stand-in model server on loopback.

No model server is called. Venue: :7999 (unit).
"""
import http.server
import importlib.util
import os
import threading
import urllib.error
import urllib.request
from pathlib import Path

import pytest

# The proxy is a program installed on the VM, not a service of the repo, so it lives with the scripts.
SPEC      = importlib.util.spec_from_file_location( "reuse_key_proxy", Path( os.environ.get( "LUPIN_ROOT", os.getcwd() ) ) / "src/scripts/lib/reuse_key_proxy.py" )
key_proxy = importlib.util.module_from_spec( SPEC )
SPEC.loader.exec_module( key_proxy )

KEY = "ck_live_real"


@pytest.fixture
def chain():
    """A stand-in model server, and a proxy in front of it."""
    seen = []

    class Model( http.server.BaseHTTPRequestHandler ):
        def do_GET( self ):
            seen.append( ( self.command, self.path, self.headers.get( "X-API-Key" ), self.headers.get( "X-Other" ), b"" ) )
            code = 302 if "redirect" in self.path else 503 if "busy" in self.path else 200
            self.send_response( code )
            if code == 302: self.send_header( "Location", "http://127.0.0.1:1/elsewhere" )
            self.send_header( "Content-Type", "application/json" )
            self.send_header( "Content-Length", "2" )
            self.end_headers()
            self.wfile.write( b"{}" )

        def do_POST( self ):
            body = self.rfile.read( int( self.headers[ "Content-Length" ] ) )
            seen.append( ( self.command, self.path, self.headers.get( "X-API-Key" ), self.headers.get( "Content-Type" ), body ) )
            self.send_response( 200 )
            self.send_header( "Content-Length", str( len( body ) ) )
            self.end_headers()
            self.wfile.write( body )

    model = http.server.ThreadingHTTPServer( ( "127.0.0.1", 0 ), Model )
    opener = urllib.request.build_opener( key_proxy.NoRedirect )
    proxy = http.server.ThreadingHTTPServer( ( "127.0.0.1", 0 ), key_proxy.handler_for( f"http://127.0.0.1:{model.server_port}/", KEY, opener ) )
    for server in ( model, proxy ): threading.Thread( target=server.serve_forever, daemon=True ).start()

    def call( path, data=None, headers=None ):
        request = urllib.request.Request( f"http://127.0.0.1:{proxy.server_port}{path}", data=data, headers=headers or {} )
        try:
            with urllib.request.urlopen( request, timeout=10 ) as answer: return answer.status, answer.read()
        except urllib.error.HTTPError as error:
            return error.code, error.read()

    call.seen, call.model = seen, model
    yield call
    for server in ( model, proxy ):
        server.shutdown()
        server.server_close()


def test_a_call_goes_on_with_the_real_key_and_without_the_callers_headers( chain ):
    assert chain( "/embeddings/info?x=1", headers={ "X-API-Key" : "placeholder", "X-Other" : "1" } ) == ( 200, b"{}" )
    assert chain( "/embeddings/batch", data=b'{"texts":[]}', headers={ "Content-Type" : "application/json" } ) == ( 200, b'{"texts":[]}' )
    assert chain.seen == [ ( "GET", "/embeddings/info?x=1", KEY, None, b"" ), ( "POST", "/embeddings/batch", KEY, "application/json", b'{"texts":[]}' ) ]


@pytest.mark.parametrize( "path", [ "/admin/metrics", "/embeddings/info/../admin/metrics", "/", "/transcribe" ] )
def test_a_call_the_app_server_does_not_make_is_not_sent( chain, path ):
    assert chain( path )[ 0 ] == 404
    assert chain.seen == []


def test_the_model_servers_errors_and_redirects_come_back_as_they_are( chain, monkeypatch ):
    monkeypatch.setattr( key_proxy, "ROUTES", ( ( "GET", "/redirect" ), ( "GET", "/busy" ) ) )
    assert chain( "/redirect" )[ 0 ] == 302
    assert chain( "/busy" )[ 0 ] == 503
    assert len( chain.seen ) == 2


def test_a_model_server_that_is_down_is_a_502( chain ):
    chain.model.shutdown()
    chain.model.server_close()
    assert chain( "/health" )[ 0 ] == 502


def test_a_body_over_the_limit_is_refused_unsent( chain, monkeypatch ):
    monkeypatch.setattr( key_proxy, "MAX_BODY", 4 )
    assert chain( "/transcribe", data=b"12345" )[ 0 ] == 413
    assert chain.seen == []


@pytest.mark.parametrize( "argv", [ [], [ "0.0.0.0", "1", "http://x", "k" ], [ "", "1", "http://x", "k" ],
                                    [ "10.0.0.1", "x", "http://x", "k" ], [ "10.0.0.1", "1", "file:///x", "k" ] ] )
def test_it_will_not_listen_everywhere_or_take_a_wrong_argument( argv, capsys ):
    assert key_proxy.main( argv ) == 2
    assert "usage" in capsys.readouterr().err


def test_it_serves_with_the_key_of_its_file( tmp_path, capsys ):
    served = []

    class Server:
        def __init__( self, address, handler ): served.append( address )
        def serve_forever( self ): served.append( "served" )

    ( tmp_path / "key" ).write_text( "\n" )
    argv = [ "10.0.0.1", "8700", "https://model.example", str( tmp_path / "key" ) ]
    assert key_proxy.main( argv, serve=Server ) == 2 and not served
    ( tmp_path / "key" ).write_text( KEY + "\n" )
    assert key_proxy.main( argv, serve=Server ) == 0
    assert served == [ ( "10.0.0.1", 8700 ), "served" ]
