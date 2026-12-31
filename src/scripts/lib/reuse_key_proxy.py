"""
Forward a run's calls to the model server, adding the key its container no longer holds.

It runs on the VM as an account the seat cannot read. It uses the standard library only, because an installed copy runs
outside the repo. It has two modes.

The model mode listens on the run network's own address and forwards only the calls the app server makes, with the model key.

The jev mode, chosen by the first argument "jev", listens on this machine only. It forwards one call, the reuse tools'
judging call, with the Jev key. It refuses a request for any model but the pinned one, and a body over the size cap.
It refuses every call after the call cap is spent. The count is kept in memory, so it starts again when the service starts.
"""
import http.client
import http.server
import json
import sys
import threading
import urllib.error
import urllib.request

ROUTES    = ( ( "GET", "/health" ), ( "GET", "/embeddings/info" ), ( "POST", "/embeddings/generate" ),
              ( "POST", "/embeddings/batch" ), ( "POST", "/transcribe" ) )
MAX_BODY  = 32 * 1024 * 1024
TIMEOUT   = 300
JEV_ROUTE    = "/v1/systemone"
JEV_ADDRESS  = "127.0.0.1"
JEV_MAX_BODY = 1024 * 1024
JEV_TIMEOUT  = 60


class NoRedirect( urllib.request.HTTPRedirectHandler ):
    """Follow no redirect, so the key is never sent to another address."""

    def redirect_request( self, *args ):
        """Refuse every redirect."""
        return None


def forward( method, target, body, content_type, upstream, key, opener ):
    """
    Send one allowed call on to the model server.

    Ensures:
        - returns ( status, content type, body )
        - a call that is not in the route list answers 404 and is not sent
        - the caller's own headers are dropped; only its content type goes on, with the proxy's key
        - a model server that cannot be reached answers 502
    """
    if ( method, target.split( "?", 1 )[ 0 ] ) not in ROUTES: return 404, "text/plain", b"not forwarded\n"
    headers = { "X-API-Key" : key }
    if content_type: headers[ "Content-Type" ] = content_type
    request = urllib.request.Request( upstream.rstrip( "/" ) + target, data=body, headers=headers, method=method )
    try:
        with opener.open( request, timeout=TIMEOUT ) as answer:
            return answer.status, answer.headers.get( "Content-Type", "application/json" ), answer.read( MAX_BODY )
    except urllib.error.HTTPError as error:
        return error.code, error.headers.get( "Content-Type", "text/plain" ), error.read( MAX_BODY )
    except OSError:
        return 502, "text/plain", b"the model server did not answer\n"


def handler_for( upstream, key, opener ):
    """Build the request handler of one upstream and key."""

    class Handler( http.server.BaseHTTPRequestHandler ):
        """Answer one call by forwarding it."""

        def do_GET( self ):
            """Forward a GET."""
            self._answer( None )

        def do_POST( self ):
            """Forward a POST whose length is stated and within MAX_BODY."""
            length = self.headers.get( "Content-Length", "" )
            if not length.isdigit() or int( length ) > MAX_BODY:
                self.send_error( 413 )
                return
            self._answer( self.rfile.read( int( length ) ) )

        def _answer( self, body ):
            """Write the model server's answer back."""
            status, kind, answer = forward( self.command, self.path, body, self.headers.get( "Content-Type" ), upstream, key, opener )
            self.send_response( status )
            self.send_header( "Content-Type", kind )
            self.send_header( "Content-Length", str( len( answer ) ) )
            self.end_headers()
            self.wfile.write( answer )

    return Handler


class CallCap:
    """A ceiling on the calls forwarded, shared by every thread of one service."""

    def __init__( self, limit ):
        """Start with none of the limit used."""
        self.limit, self.used, self._lock = limit, 0, threading.Lock()

    def take( self ):
        """Count one call and return True, or False without counting when the limit is reached."""
        with self._lock:
            allowed = self.used < self.limit
            if allowed: self.used += 1
        return allowed


def pinned_body( body, model ):
    """
    Return the request to send on, or None when it may not be sent.

    Ensures:
        - None for a body that is not a JSON object whose model is the pinned one
        - otherwise the object written out again, so a repeated "model" name reads the same at both ends
    """
    try: asked = json.loads( body )
    except ( ValueError, RecursionError ): return None
    if not isinstance( asked, dict ) or asked.get( "model" ) != model: return None
    return json.dumps( asked ).encode( "utf-8" )


def answer_headers( headers ):
    """
    Pick the answer headers the reuse client reads.

    Ensures:
        - keeps Content-Type, retry-after and each request-id header, by the same name rule as jev_transport.request_ids
    """
    def wanted( name ):
        low = name.lower()
        return low in ( "content-type", "retry-after", "request-id" ) or low.endswith( ( "-request-id", "requestid" ) )
    return { name : value for name, value in headers.items() if wanted( name ) }


def forward_jev( body, upstream, key, opener ):
    """
    Send one judging call on with the key.

    Ensures:
        - returns ( status, headers, body ); the headers are answer_headers'
        - the caller's own headers are not sent
        - the key is replaced wherever the answer repeats it, so a server cannot hand it back to the caller
        - a server that cannot be reached, or cuts its answer short, gives 502
    """
    headers = { "Authorization" : "Bearer " + key, "Content-Type" : "application/json" }
    request = urllib.request.Request( upstream.rstrip( "/" ) + JEV_ROUTE, data=body, headers=headers, method="POST" )
    try:
        try:
            with opener.open( request, timeout=JEV_TIMEOUT ) as answer: status, sent, text = answer.status, answer.headers, answer.read()       # no size argument, so a cut answer raises
        except urllib.error.HTTPError as error:
            status, sent, text = error.code, error.headers, error.read()
    except ( OSError, http.client.HTTPException ):
        return 502, { "Content-Type" : "text/plain" }, b"the Jev server did not answer\n"
    kept = { name : value.replace( key, "[key]" ) for name, value in answer_headers( sent ).items() }
    return status, kept, text.replace( key.encode( "utf-8" ), b"[key]" )


def jev_handler_for( upstream, key, model, cap, opener ):
    """Build the request handler of the jev mode."""

    class Handler( http.server.BaseHTTPRequestHandler ):
        """Answer one judging call."""

        def do_POST( self ):
            """
            Forward a judging call that passes every check.

            Ensures:
                - 404 for another path, 413 for a length that is missing or over JEV_MAX_BODY, 422 for another model
                - 403 once the call cap is spent; a call refused for any other reason is not counted
            """
            if self.path != JEV_ROUTE: return self._write( 404, {}, b"not forwarded\n" )
            length = self.headers.get( "Content-Length", "" )
            if not length.isdigit() or int( length ) > JEV_MAX_BODY: return self._write( 413, {}, b"the body is too large\n" )
            body = pinned_body( self.rfile.read( int( length ) ), model )
            if body is None: return self._write( 422, {}, f"only the model {model} is forwarded\n".encode( "utf-8" ) )
            if not cap.take(): return self._write( 403, {}, f"the call cap of {cap.limit} is spent\n".encode( "utf-8" ) )
            self._write( *forward_jev( body, upstream, key, opener ) )

        def _write( self, status, headers, answer ):
            """Write one answer."""
            self.send_response( status )
            for name, value in headers.items(): self.send_header( name, value )
            self.send_header( "Content-Length", str( len( answer ) ) )
            self.end_headers()
            self.wfile.write( answer )

    return Handler


def read_key( path ):
    """Return the key of a file, or "" with a message when it is absent, unreadable or empty."""
    try:
        with open( path, encoding="utf-8" ) as f: key = f.read().strip()
    except OSError as error:
        print( f"cannot read the key file {path}: {error.strerror}", file=sys.stderr )
        return ""
    if not key: print( f"no key in {path}", file=sys.stderr )
    return key


def main_jev( argv, serve=http.server.ThreadingHTTPServer ):
    """
    Serve the jev mode until stopped.

    Requires:
        - argv is <port> <Jev server url> <key file> <model> <call cap>

    Ensures:
        - returns 2 with a message when an argument is missing or wrong, or the key file gives no key
        - listens on this machine only
        - a plain-http server url is taken only for this machine, so the key never crosses a network in the clear
    """
    if ( len( argv ) != 5 or not argv[ 0 ].isdigit() or not argv[ 1 ].startswith( ( "https://", f"http://{JEV_ADDRESS}:" ) )
         or not argv[ 3 ] or not argv[ 4 ].isdigit() ):
        print( "usage: reuse_key_proxy.py jev <port> <Jev server url> <key file> <model> <call cap>", file=sys.stderr )
        return 2
    key = read_key( argv[ 2 ] )
    if not key: return 2
    handler = jev_handler_for( argv[ 1 ], key, argv[ 3 ], CallCap( int( argv[ 4 ] ) ), urllib.request.build_opener( NoRedirect ) )
    serve( ( JEV_ADDRESS, int( argv[ 0 ] ) ), handler ).serve_forever()
    return 0


def main( argv, serve=http.server.ThreadingHTTPServer ):
    """
    Serve until stopped.

    Requires:
        - argv is <listen address> <port> <model server url> <key file>, or "jev" followed by main_jev's arguments

    Ensures:
        - returns 2 with a message when an argument is missing or wrong, or the key file gives no key
        - never listens on every address
    """
    if argv[ :1 ] == [ "jev" ]: return main_jev( argv[ 1: ], serve )
    if len( argv ) != 4 or argv[ 0 ] in ( "", "0.0.0.0", "::" ) or not argv[ 1 ].isdigit() or not argv[ 2 ].startswith( ( "http://", "https://" ) ):
        print( "usage: reuse_key_proxy.py <run network address> <port> <model server url> <key file>", file=sys.stderr )
        return 2
    key = read_key( argv[ 3 ] )
    if not key: return 2
    serve( ( argv[ 0 ], int( argv[ 1 ] ) ), handler_for( argv[ 2 ], key, urllib.request.build_opener( NoRedirect ) ) ).serve_forever()
    return 0


if __name__ == "__main__":
    sys.exit( main( sys.argv[ 1: ] ) )
