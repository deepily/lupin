"""
Forward a run's calls to the model server, adding the key its container no longer holds.

It runs on the VM as an account the seat cannot read, and listens on the run network's own address. It forwards only the
calls the app server makes. It uses the standard library only, because an installed copy runs outside the repo.
"""
import http.server
import sys
import urllib.error
import urllib.request

ROUTES    = ( ( "GET", "/health" ), ( "GET", "/embeddings/info" ), ( "POST", "/embeddings/generate" ),
              ( "POST", "/embeddings/batch" ), ( "POST", "/transcribe" ) )
MAX_BODY  = 32 * 1024 * 1024
TIMEOUT   = 300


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


def main( argv, serve=http.server.ThreadingHTTPServer ):
    """
    Serve until stopped.

    Requires:
        - argv is <listen address> <port> <model server url> <key file>

    Ensures:
        - returns 2 with a message when an argument is missing or wrong, or the key file is empty
        - never listens on every address
    """
    if len( argv ) != 4 or argv[ 0 ] in ( "", "0.0.0.0", "::" ) or not argv[ 1 ].isdigit() or not argv[ 2 ].startswith( ( "http://", "https://" ) ):
        print( "usage: reuse_key_proxy.py <run network address> <port> <model server url> <key file>", file=sys.stderr )
        return 2
    with open( argv[ 3 ], encoding="utf-8" ) as f: key = f.read().strip()
    if not key:
        print( f"no key in {argv[ 3 ]}", file=sys.stderr )
        return 2
    serve( ( argv[ 0 ], int( argv[ 1 ] ) ), handler_for( argv[ 2 ], key, urllib.request.build_opener( NoRedirect ) ) ).serve_forever()
    return 0


if __name__ == "__main__":
    sys.exit( main( sys.argv[ 1: ] ) )
