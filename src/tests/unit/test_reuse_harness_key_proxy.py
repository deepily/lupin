"""
The key proxy, between a real client and a stand-in model or Jev server on loopback.

No model or Jev server is called, and every key is made up. Venue: :7999 (unit).
"""
import http.server
import importlib.util
import json
import os
import threading
import urllib.error
import urllib.request
from pathlib import Path

import pytest

from cosa.repo.doc_lint import jev_transport
from lupin_mcp import reuse_tools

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
    call.url = f"http://127.0.0.1:{proxy.server_port}"
    yield call
    for server in ( model, proxy ):
        server.shutdown()
        server.server_close()


def test_a_call_goes_on_with_the_real_key_and_without_the_callers_headers( chain ):
    assert chain( "/embeddings/info?x=1", headers={ "X-API-Key" : "placeholder", "X-Other" : "1" } ) == ( 200, b"{}" )
    assert chain( "/embeddings/batch", data=b'{"texts":[]}', headers={ "Content-Type" : "application/json" } ) == ( 200, b'{"texts":[]}' )
    assert chain.seen == [ ( "GET", "/embeddings/info?x=1", KEY, None, b"" ), ( "POST", "/embeddings/batch", KEY, "application/json", b'{"texts":[]}' ) ]


def test_the_model_answer_states_its_type_and_length( chain ):
    with urllib.request.urlopen( chain.url + "/health", timeout=10 ) as answer:
        assert ( answer.headers[ "Content-Type" ], answer.headers[ "Content-Length" ] ) == ( "application/json", "2" )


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


JEV_KEY = "jev_fake_real_key"
PINNED  = reuse_tools.JEV_MODEL
ANSWER  = { "model" : PINNED, "answers" : { "claim_stated" : { "noul" : 0.75 } } }


@pytest.fixture
def jev():
    """A stand-in Jev server with the jev-mode proxy before it; `plan` holds the next replies."""
    seen, plan = [], []

    class Jev( http.server.BaseHTTPRequestHandler ):
        def do_POST( self ):
            body = self.rfile.read( int( self.headers[ "Content-Length" ] ) )
            seen.append( ( self.path, self.headers.get( "Authorization" ), self.headers.get( "X-Other" ), body ) )
            status, headers, text = plan.pop( 0 ) if plan else ( 200, {}, json.dumps( ANSWER ).encode() )
            self.send_response( status )
            for name, value in headers.items(): self.send_header( name, value )
            if "Content-Length" not in headers: self.send_header( "Content-Length", str( len( text ) ) )
            self.end_headers()
            self.wfile.write( text )

        def log_message( self, *args ): pass

    upstream = http.server.ThreadingHTTPServer( ( "127.0.0.1", 0 ), Jev )
    cap      = key_proxy.CallCap( 3 )
    handler  = key_proxy.jev_handler_for( f"http://127.0.0.1:{upstream.server_port}/", JEV_KEY, PINNED, cap, urllib.request.build_opener( key_proxy.NoRedirect ) )
    proxy    = http.server.ThreadingHTTPServer( ( "127.0.0.1", 0 ), handler )
    for server in ( upstream, proxy ): threading.Thread( target=server.serve_forever, daemon=True ).start()

    def call( data=None, path="/v1/systemone", headers=None ):
        data    = json.dumps( { "model" : PINNED } ).encode() if data is None else data
        request = urllib.request.Request( f"http://127.0.0.1:{proxy.server_port}{path}", data=data, headers=headers or {} )
        try:
            with urllib.request.urlopen( request, timeout=10 ) as answer: return answer.status, answer.read(), dict( answer.headers.items() )
        except urllib.error.HTTPError as error:
            return error.code, error.read(), dict( error.headers.items() )

    call.seen, call.plan, call.cap, call.upstream = seen, plan, cap, upstream
    call.url = f"http://127.0.0.1:{proxy.server_port}/v1/systemone"
    yield call
    for server in ( upstream, proxy ):
        server.shutdown()
        server.server_close()


def test_the_reuse_client_reaches_jev_through_the_proxy_with_a_dummy_word_for_a_key( jev ):
    environ = { jev_transport.URL_VARIABLE : jev.url, jev_transport.KEY_VARIABLE : "held-by-the-proxy" }
    noul, model = jev_transport.ask_noul( PINNED, { "a" : 1 }, "does it", { "true" : "y", "false" : "n" }, environ=environ )
    assert ( noul, model ) == ( 0.75, PINNED )
    path, bearer, _, body = jev.seen[ 0 ]
    assert ( path, bearer ) == ( "/v1/systemone", "Bearer " + JEV_KEY ) and json.loads( body )[ "state" ] == { "a" : 1 }


def test_the_callers_headers_are_dropped_and_the_retry_and_request_id_headers_come_back( jev ):
    jev.plan.append( ( 429, { "retry-after" : "7", "x-request-id" : "r-1", "TypeSafeRequestId" : "r-2", "X-Internal" : "no" }, b"slow" ) )
    status, body, headers = jev( headers={ "Authorization" : "Bearer mine", "X-Other" : "1" } )
    assert ( status, body ) == ( 429, b"slow" )
    assert jev.seen[ 0 ][ 1:3 ] == ( "Bearer " + JEV_KEY, None )
    assert headers[ "Content-Length" ] == "4"
    assert headers[ "retry-after" ] == "7" and jev_transport.request_ids( headers ) == { "x-request-id" : "r-1", "TypeSafeRequestId" : "r-2" }
    assert "X-Internal" not in headers


@pytest.mark.parametrize( "name", [ "request-id", "X-Request-ID", "anthropic-requestid", "requestid", "request-id-x", "date", "set-cookie" ] )
def test_the_proxy_keeps_exactly_the_request_id_headers_the_client_reads( name ):
    assert ( name in key_proxy.answer_headers( { name : "v" } ) ) == ( name in jev_transport.request_ids( { name : "v" } ) )


@pytest.mark.parametrize( "data", [ b'{"model":"jev-9"}', b'{"state":1}', b"[1]", b"not json", b"[" * 100000 ] )
def test_another_model_or_a_body_that_is_not_an_object_is_neither_sent_nor_counted( jev, data ):
    assert jev( data=data )[ 0 ] == 422
    assert jev.seen == [] and jev.cap.used == 0


def test_a_repeated_model_name_cannot_name_one_model_here_and_another_there( jev ):
    assert jev( data=b'{"model":"expensive","model":"%s"}' % PINNED.encode() )[ 0 ] == 200
    assert jev.seen[ 0 ][ 3 ].count( b'"model"' ) == 1 and b"expensive" not in jev.seen[ 0 ][ 3 ]


@pytest.mark.parametrize( "path", [ "/v1/systemone?x=1", "/v1/models", "/v1/systemone/../models", "/" ] )
def test_only_the_one_route_is_forwarded( jev, path ):
    assert jev( path=path )[ 0 ] == 404
    assert jev.seen == []


def test_a_get_is_not_served( jev ):
    with pytest.raises( urllib.error.HTTPError ) as error: urllib.request.urlopen( jev.url, timeout=10 )
    assert error.value.code == 501 and jev.seen == []


def test_a_body_over_the_cap_is_refused_unsent( jev, monkeypatch ):
    monkeypatch.setattr( key_proxy, "JEV_MAX_BODY", 4 )
    assert jev()[ 0 ] == 413
    assert jev.seen == [] and jev.cap.used == 0


def test_calls_past_the_cap_are_refused_and_the_client_stops_on_that_answer( jev ):
    assert [ jev()[ 0 ] for _ in range( 4 ) ] == [ 200, 200, 200, 403 ]
    assert len( jev.seen ) == 3 and jev.cap.used == 3
    with pytest.raises( jev_transport.JevConfigError ) as error:
        jev_transport.ask_noul( PINNED, "s", "i", { "true" : "y", "false" : "n" }, environ={ jev_transport.URL_VARIABLE : jev.url, jev_transport.KEY_VARIABLE : "x" } )
    assert error.value.status == 403


def test_a_server_that_repeats_the_key_does_not_hand_it_to_the_caller( jev ):
    jev.plan.append( ( 401, { "x-request-id" : "id " + JEV_KEY }, ( "bad key " + JEV_KEY ).encode() ) )
    status, body, headers = jev()
    assert status == 401 and body == b"bad key [key]" and headers[ "x-request-id" ] == "id [key]"


def test_a_redirect_is_passed_back_and_not_followed( jev ):
    jev.plan.append( ( 302, { "Location" : "http://127.0.0.1:1/x" }, b"" ) )
    status, _, headers = jev()
    assert status == 302 and "Location" not in headers and len( jev.seen ) == 1


def test_the_served_jev_mode_follows_no_redirect( jev, tmp_path ):
    keyfile = tmp_path / "jev-key"
    keyfile.write_text( JEV_KEY )
    served = []

    class Keep( http.server.ThreadingHTTPServer ):
        def __init__( self, address, handler ):
            super().__init__( ( "127.0.0.1", 0 ), handler )
            served.append( self )

        def serve_forever( self ): threading.Thread( target=super().serve_forever, daemon=True ).start()

    assert key_proxy.main( [ "jev", "1", f"http://127.0.0.1:{jev.upstream.server_port}", str( keyfile ), PINNED, "3" ], Keep ) == 0
    jev.plan.append( ( 302, { "Location" : f"http://127.0.0.1:{jev.upstream.server_port}/elsewhere" }, b"" ) )
    request = urllib.request.Request( f"http://127.0.0.1:{served[ 0 ].server_port}/v1/systemone", data=json.dumps( { "model" : PINNED } ).encode() )
    try:
        with pytest.raises( urllib.error.HTTPError ) as error: urllib.request.urlopen( request, timeout=10 )
        assert error.value.code == 302 and len( jev.seen ) == 1
    finally:
        served[ 0 ].shutdown()
        served[ 0 ].server_close()


@pytest.mark.parametrize( "how", [ "down", "cut short" ] )
def test_a_server_that_is_down_or_cuts_its_answer_is_a_502( jev, how ):
    if how == "down":
        jev.upstream.shutdown()
        jev.upstream.server_close()
    else: jev.plan.append( ( 200, { "Content-Length" : "50" }, b"short" ) )
    assert jev()[ :2 ] == ( 502, b"the Jev server did not answer\n" )


@pytest.mark.parametrize( "argv", [ [], [ "x", "https://j", "k", "m", "1" ], [ "1", "http://elsewhere", "k", "m", "1" ], [ "1", "http://127.0.0.1.example:1", "k", "m", "1" ],
                                    [ "1", "https://j", "k", "", "1" ], [ "1", "https://j", "k", "m", "many" ] ] )
def test_the_jev_mode_will_not_take_a_wrong_argument( argv, capsys ):
    assert key_proxy.main( [ "jev", *argv ] ) == 2
    assert "usage" in capsys.readouterr().err


def test_the_jev_mode_listens_on_this_machine_only_and_needs_a_key( tmp_path, capsys ):
    served = []

    class Server:
        def __init__( self, address, handler ): served.append( address )
        def serve_forever( self ): served.append( "served" )

    argv = [ "jev", "17998", "https://api.example", str( tmp_path / "key" ), PINNED, "5" ]
    assert key_proxy.main( argv, serve=Server ) == 2 and "cannot read the key file" in capsys.readouterr().err
    ( tmp_path / "key" ).write_text( "\n" )
    assert key_proxy.main( argv, serve=Server ) == 2 and "no key in" in capsys.readouterr().err and not served
    ( tmp_path / "key" ).write_text( JEV_KEY + "\n" )
    assert key_proxy.main( argv, serve=Server ) == 0
    assert served == [ ( "127.0.0.1", 17998 ), "served" ]
