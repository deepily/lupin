"""
Waiting for something that is not ready yet.

`poll_until` calls a probe until it answers or the time runs out. `answers_health` asks a server's
health address once. `wait_for_server` is the loop aimed at it, and it also says how long it waited.
"""
import time
import urllib.error
import urllib.request

SERVER_URL      = "http://localhost:7999"
SERVER_TIMEOUT  = 300                        # seconds a host job waits for the server before it gives up
SERVER_INTERVAL = 10


def poll_until( probe, timeout_s, interval_s, sleep=time.sleep, clock=time.monotonic ):
    """
    Call probe() until it answers truthy or the budget runs out.

    Requires:
        - probe is a zero-argument callable; timeout_s / interval_s are seconds
        - sleep / clock are injection seams (tests pass a fake clock; nothing sleeps)

    Ensures:
        - probe() is called at least once, even with timeout_s == 0
        - returns the first truthy result, or None when the budget expired
        - never sleeps after the last attempt
    """
    deadline = clock() + timeout_s
    while True:
        result = probe()
        if result: return result
        if clock() >= deadline: return None
        sleep( interval_s )


def answers_health( url, path="/health", timeout=5, opener=urllib.request.urlopen ):
    """
    Say whether GET <url><path> answers 200.

    Requires:
        - url is a base address, or the whole address when path is ""
        - opener takes ( address, timeout=seconds ) and returns a context manager holding status
    Ensures:
        - returns True for an HTTP 200; False for any other status, a refused connection or no answer within timeout seconds
    """
    try:
        with opener( f"{url}{path}", timeout=timeout ) as response: return response.status == 200
    except ( urllib.error.URLError, OSError ): return False


def wait_for_server( url=SERVER_URL, timeout_s=SERVER_TIMEOUT, interval_s=SERVER_INTERVAL, probe=None, sleep=time.sleep, clock=time.monotonic ):
    """
    Wait for a server to answer its health check.

    Requires:
        - url is the server's base address
        - probe is a callable ( url ) answering truthy for a healthy server, or None for a GET of <url>/health

    Ensures:
        - returns ( answered, waited ): answered is True when the probe answered in time, and waited is the whole seconds spent
        - the probe is called at least once, and every interval_s after that until timeout_s has passed
    """
    if probe is None: probe = answers_health
    started = clock()
    got     = poll_until( lambda: probe( url ), timeout_s, interval_s, sleep=sleep, clock=clock )
    return bool( got ), int( clock() - started )
