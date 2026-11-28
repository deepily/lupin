"""
Keep the prediction integration tests off the dev server.

Three integration files post to the reset route with drop_table, which empties the decision rows.
They read their server from LUPIN_TEST_BASE_URL, default :8000. Pointed at the dev server they would
empty the dev database. So each file passes its base url through this guard when it is imported.

Inside the test container the test server itself listens on :7999, and the suite reaches it there.
"""

from urllib.parse import urlparse

from cosa.utils.testing_server import in_testing_server

DEV_SERVER_PORT = 7999
LOOPBACK_HOSTS  = ( "localhost", "127.0.0.1" )


def refuse_dev_server( base_url, environ=None, container_marker="/.dockerenv" ):
    """
    Return the base url, or refuse it when it names the dev server.

    Requires:
        - base_url is an http or https url string
        - environ and container_marker are what in_testing_server takes

    Ensures:
        - returns base_url unchanged when its port is not the dev server's
        - on port 7999, returns it only for the test container's own server: the host is loopback and
          in_testing_server says this process runs in that container
        - every other url on port 7999 is refused, whatever the host name

    Raises:
        - RuntimeError naming the url when the port is 7999 and it is not the test container's own server
    """
    parsed = urlparse( base_url )
    if parsed.port != DEV_SERVER_PORT: return base_url

    if parsed.hostname in LOOPBACK_HOSTS and in_testing_server( environ=environ, container_marker=container_marker ): return base_url

    raise RuntimeError( f"LUPIN_TEST_BASE_URL {base_url!r} is the dev server (:{DEV_SERVER_PORT}); these tests empty the prediction decision rows and run only against the :8000 test server" )
