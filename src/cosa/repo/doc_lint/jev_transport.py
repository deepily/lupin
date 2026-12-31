"""
The one door the judge harness uses to reach Jev, TypeSafe's yes/no model.

One POST to /v1/systemone asks one noul question and gets back the probability of yes. The
key is read from the environment variable JEV_API_TOASTER and goes nowhere else: it is not
printed, logged, stored, or placed in an error message. Standard library HTTP only.

LUPIN_JEV_URL names another address to post to. A seat uses it to reach Jev through a key proxy
on its own machine. The seat's key variable then holds a dummy word, and the proxy adds the key.
"""

import json
import math
import os
import random
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

from cosa.utils.http_json import send_json

URL            = "https://api.typesafe.ai/v1/systemone"
KEY_VARIABLE   = "JEV_API_TOASTER"
URL_VARIABLE   = "LUPIN_JEV_URL"
LOOPBACK_HOSTS = ( "127.0.0.1", "localhost", "::1" )   # the hosts a plain-http address may name
QUESTION_ID    = "claim_stated"
RETRY_STATUSES = ( 429, 529 )
TRANSIENT_STATUSES = ( 500, 502, 503, 504, 408 )     # also retried when the caller asks for transient retries
MAX_ATTEMPTS   = 4
BACKOFF_SECONDS = 1.0
JITTER          = 0.25      # each backoff wait is scaled by a factor between 1 - JITTER and 1 + JITTER
RETRY_AFTER_CAP = 60.0      # the longest wait a retry-after header can ask for; a larger value is still recorded
TIMEOUT_SECONDS = 60
CLIENT_VERSION  = "jev_transport/py%d.%d.%d" % sys.version_info[ :3 ]     # recorded with a run; not sent to Jev
CHARGE_HOOK     = None


class _JevError( Exception ):
    """Shared shape of the two Jev call errors: a message, the HTTP status, and the attempt log."""

    def __init__( self, message, status=None, attempt_log=None ):
        """
        Build the error from a message, an HTTP status and the attempt log.

        Ensures:
            - status is None when no request was made or no response came
            - attempt_log is an empty list when none is given, one entry per attempt as send_with_meta logs them
        """
        super().__init__( message )
        self.status      = status
        self.attempt_log = [] if attempt_log is None else attempt_log


class JevConfigError( _JevError ):
    """
    Jev cannot be called as configured.

    The cause is no key, an unpaid account, or a server that refused the key or the request. The
    status is the refusal (401, 402, 403 or 422), or None when no request was made.
    """


class JevCallError( _JevError ):
    """
    A Jev call gave no usable answer.

    Retries ran out, the server failed, or the body is bad. The status is the last HTTP status
    seen, or None when no response came (a timeout or a reset).
    """


class JevBudgetSpent( Exception ):
    """The call budget is used up: no further HTTP attempt may be made."""

    def __init__( self, message, attempt_log=None ):
        """
        Build the error from a message and the attempts made before the budget ran out.

        Ensures:
            - attempt_log is an empty list when none is given
        """
        super().__init__( message )
        self.attempt_log = [] if attempt_log is None else attempt_log      # the attempts made before the budget ran out, as send_with_meta logs them


class _Tally( threading.local ):
    """One thread's running count of the attempts it took, or None when it is not counting."""
    count = None


class CallBudget:
    """
    A ceiling on HTTP attempts to Jev, shared by every thread of one sweep.

    Requires:
        - limit is a positive integer

    Ensures:
        - take() counts one attempt and returns, or raises JevBudgetSpent without counting when the limit is reached
        - used never exceeds limit, whatever the number of threads
        - between begin_tally() and end_tally() on one thread, the attempts that thread took are also counted
          separately, so one entry's attempts can be told from another's
    """

    def __init__( self, limit ):
        """
        Set the attempt ceiling and start with none used.

        Requires:
            - limit is a positive integer, and not a bool

        Ensures:
            - used is 0, and no thread is counting a tally

        Raises:
            - ValueError when limit is not a positive integer
        """
        if type( limit ) is not int or limit < 1: raise ValueError( f"call budget must be a positive integer, got {limit!r}" )
        self.limit, self.used, self._lock, self._tally = limit, 0, threading.Lock(), _Tally()

    def take( self ):
        """Count one attempt, or raise JevBudgetSpent when the limit is already reached."""
        with self._lock:
            refused = self.used >= self.limit
            if not refused: self.used += 1
        if refused: raise JevBudgetSpent( f"call budget of {self.limit} attempts is spent" )
        if self._tally.count is not None: self._tally.count += 1

    def begin_tally( self ):
        """Start counting this thread's attempts from zero."""
        self._tally.count = 0

    def end_tally( self ):
        """Stop counting on this thread and return how many attempts it took since begin_tally()."""
        taken, self._tally.count = self._tally.count, None
        return taken

    @property
    def spent( self ):
        """True when no attempt is left."""
        with self._lock: return self.used >= self.limit


def _post( url, headers, body, timeout ):
    """Send one POST with urllib; return ( status, text, headers ), an error status included."""
    return send_json( url, body, headers=headers, timeout=timeout )


def request_ids( headers ):
    """
    Pick the request-id headers out of a response's headers.

    Ensures:
        - returns { name: value } for each header whose lower-case name is request-id, ends with -request-id
          or ends with requestid, the name kept as the response spelled it
        - returns {} when headers is not a dict
    """
    if not isinstance( headers, dict ): return {}
    return { k: v for k, v in headers.items() if isinstance( k, str ) and ( k.lower() == "request-id" or k.lower().endswith( ( "-request-id", "requestid" ) ) ) }


def failure_kind( error ):
    """Ensures: returns "timeout" for a timeout, bare or inside a URLError, else "connection"."""
    reason = error.reason if isinstance( error, urllib.error.URLError ) else error
    return "timeout" if isinstance( reason, TimeoutError ) else "connection"


def retry_after_seconds( headers ):
    """
    Read a retry-after header as a number of seconds.

    Ensures:
        - returns the seconds as a float when the header is present, any letter case, and a finite number of at least zero
        - returns None when it is absent, a date, negative, not finite or not a number
    """
    if not isinstance( headers, dict ): return None
    value = next( ( v for k, v in headers.items() if isinstance( k, str ) and k.lower() == "retry-after" ), None )
    try:
        seconds = float( value )
    except ( TypeError, ValueError ):
        return None
    return seconds if math.isfinite( seconds ) and seconds >= 0 else None


def build_body( model, state, instructions, criteria ):
    """
    Build the request body for one noul question.

    Requires:
        - model is a pinned model id; state is any JSON-serialisable value
        - instructions is a str; criteria is a dict with "true" and "false"

    Ensures:
        - returns the JSON bytes of one request holding one noul question under QUESTION_ID
    """
    question = { "type": "noul", "instructions": instructions, "criteria": { "true": criteria[ "true" ], "false": criteria[ "false" ] } }
    return json.dumps( { "state": state, "model": model, "questions": { QUESTION_ID: question } } ).encode( "utf-8" )


def parse_answer( text, model ):
    """
    Read the noul probability and the model string out of a response body.

    Requires:
        - text is the response body; model is the id the request asked for

    Ensures:
        - returns ( noul, response_model ) where noul is a float from 0 to 1 and response_model
          equals the requested model, so a silently changed model cannot enter a ledger under a
          pinned id

    Raises:
        - JevCallError for invalid JSON, a missing answer, a noul that is not a number from 0 to 1,
          or a response model other than the one requested
    """
    try:
        data = json.loads( text )
        noul = data[ "answers" ][ QUESTION_ID ][ "noul" ]
        got  = data[ "model" ]
    except ( ValueError, KeyError, TypeError ) as e:
        raise JevCallError( f"response is not the expected shape: {type( e ).__name__}" ) from e
    if type( noul ) not in ( int, float ) or not 0 <= noul <= 1:
        raise JevCallError( f"noul must be a number from 0 to 1, got {noul!r}" )
    if got != model:
        raise JevCallError( f"asked for model {model!r} but the response names {got!r}" )
    return float( noul ), got


def has_key( environ=None ):
    """
    Report whether the key variable is set to a non-empty value.

    Ensures:
        - returns True when it is set; the value is never returned
    """
    return bool( ( os.environ if environ is None else environ ).get( KEY_VARIABLE ) )


def jev_url( environ=None ):
    """
    Say which address a request goes to.

    Ensures:
        - returns URL when URL_VARIABLE is absent or empty, else its value
        - a set value is https, or http to this machine, so the key never crosses a network in the clear

    Raises:
        - JevConfigError for any other value
    """
    asked = ( os.environ if environ is None else environ ).get( URL_VARIABLE )
    if not asked: return URL
    parts = urllib.parse.urlsplit( asked )
    if parts.scheme == "https" and parts.hostname: return asked
    if parts.scheme == "http" and parts.hostname in LOOPBACK_HOSTS: return asked
    raise JevConfigError( f"{URL_VARIABLE} must be an https address, or an http address on this machine" )


def set_charge_hook( hook ):
    """
    Name a function that sees every HTTP attempt to Jev before it is made.

    Requires:
        - hook is None or a function taking the model id of the request; it may raise to refuse the attempt

    Ensures:
        - each attempt of send_with_meta, retries included, calls the hook first, before the call budget is read
        - a hook that raises refuses the attempt, so no HTTP is made for it
        - set_charge_hook( None ) removes the hook
    """
    global CHARGE_HOOK
    CHARGE_HOOK = hook


def _charged( body ):
    """Ensures: calls the charge hook, if set, with the request's model id, or "jev" for none."""
    if CHARGE_HOOK is None: return
    try: model = json.loads( body )[ "model" ]
    except ( ValueError, KeyError, TypeError ): model = "jev"
    CHARGE_HOOK( model )


def send_with_meta( body, post_fn=None, sleep_fn=None, environ=None, budget=None, random_fn=None, clock_fn=None, transient=False ):
    """
    Send one request body to Jev and return the response text with what the transport saw.

    Requires:
        - body is the JSON bytes of one request
        - post_fn, when given, has _post's signature, and may return ( status, text ) with no headers; sleep_fn
          has time.sleep's; random_fn returns a float from 0 up to 1; clock_fn has time.monotonic's; all are test stand-ins
        - environ, when given, replaces os.environ
        - budget, when given, is a CallBudget; each HTTP attempt, retries included, takes one from it first
        - transient chooses the retry policy; False (the default) retries only a 429 or 529, True also retries the
          statuses in TRANSIENT_STATUSES, a timeout and a reset

    Ensures:
        - returns ( text, meta ) for a 200 response; meta is { status, attempts, retry_after, latency_ms, attempt_log,
          client_version }, where attempt_log holds { status, request_ids } for every attempt in order, the status
          being "timeout" or "connection" when no response came
        - attempts counts the HTTP attempts this call took, latency_ms is the final attempt's own time in whole
          milliseconds, and retry_after is the largest retry-after (seconds) any attempt saw, or None
        - a retryable status is retried up to MAX_ATTEMPTS calls in all, whatever the mix of causes (with transient,
          a timeout or a reset counts as one); each wait is the larger of the retry-after
          (at most RETRY_AFTER_CAP) and BACKOFF_SECONDS doubled each time and scaled by a jitter factor
          between 1 - JITTER and 1 + JITTER, so a retry never comes sooner than the server asked
        - the key appears only in the Authorization header of the request
        - the request goes to jev_url( environ )

        - every error this raises after an attempt carries the same attempt_log

    Raises:
        - JevConfigError if the key variable is absent or empty (status None), or the server answers 401, 402, 403 or 422 (status set);
          a 402 is an unpaid account, never retried, and its message says so
        - JevConfigError (status None) if URL_VARIABLE names an address jev_url refuses; no HTTP is made
        - JevBudgetSpent before any attempt the budget has no room for; no HTTP is made for it
        - whatever the charge hook raises, before the attempt it refuses; no HTTP is made for it
        - JevCallError if retries run out or any other status is not 200; its status is the last HTTP status seen,
          None when the last attempt got no response
    """
    key = ( os.environ if environ is None else environ ).get( KEY_VARIABLE )
    if not key: raise JevConfigError( f"{KEY_VARIABLE} is not set; the Jev judge refuses to run without it" )
    url       = jev_url( environ )
    post_fn   = _post if post_fn is None else post_fn
    sleep_fn  = time.sleep if sleep_fn is None else sleep_fn
    random_fn = random.random if random_fn is None else random_fn
    clock_fn  = time.monotonic if clock_fn is None else clock_fn
    headers   = { "Authorization": "Bearer " + key, "Content-Type": "application/json" }
    seen      = None
    failure   = None
    last_status = None
    log       = []
    for attempt in range( MAX_ATTEMPTS ):
        _charged( body )
        if budget is not None:
            try:
                budget.take()
            except JevBudgetSpent as e:
                e.attempt_log = log
                raise
        started = clock_fn()
        try:
            reply = post_fn( url, headers, body, TIMEOUT_SECONDS )
        except OSError as e:
            log.append( { "status": failure_kind( e ), "request_ids": {} } )
            if not transient: raise JevCallError( f"call to Jev failed: {type( e ).__name__}", None, log ) from e
            last_status, failure = None, e
            if attempt < MAX_ATTEMPTS - 1: sleep_fn( max( 0.0, BACKOFF_SECONDS * 2 ** attempt * ( 1 - JITTER + 2 * JITTER * random_fn() ) ) )
            continue
        latency_ms = int( round( ( clock_fn() - started ) * 1000 ) )
        status, text, reply_headers = reply if len( reply ) == 3 else ( reply[ 0 ], reply[ 1 ], None )
        last_status, failure = status, None
        log.append( { "status": status, "request_ids": request_ids( reply_headers ) } )
        if status == 200: return text, { "status": 200, "attempts": attempt + 1, "retry_after": seen, "latency_ms": latency_ms, "attempt_log": log, "client_version": CLIENT_VERSION }
        if status in RETRY_STATUSES or ( transient and status in TRANSIENT_STATUSES ):
            asked = retry_after_seconds( reply_headers )
            if asked is not None and ( seen is None or asked > seen ): seen = asked
            if attempt < MAX_ATTEMPTS - 1:
                jitter = 1 - JITTER + 2 * JITTER * random_fn()
                sleep_fn( max( min( asked, RETRY_AFTER_CAP ) if asked is not None else 0.0, BACKOFF_SECONDS * 2 ** attempt * jitter ) )
            continue
        if status == 402: raise JevConfigError( "Jev answered 402 Payment Required: the TypeSafe account needs paying before any call can succeed", status, log )
        if status in ( 401, 403, 422 ): raise JevConfigError( f"Jev refused the request with status {status}", status, log )
        raise JevCallError( f"Jev answered status {status}", status, log )
    if failure is not None: raise JevCallError( f"call to Jev failed after {MAX_ATTEMPTS} sends: {type( failure ).__name__}", None, log ) from failure
    raise JevCallError( f"Jev still answered a retry status after {MAX_ATTEMPTS} calls (last status {last_status})", last_status, log )


def send( body, post_fn=None, sleep_fn=None, environ=None, budget=None, random_fn=None ):
    """
    Send one request body to Jev and return the response text. The only HTTP path to Jev.

    Requires:
        - the arguments are send_with_meta's

    Ensures:
        - returns the text of a 200 response, and behaves as send_with_meta does otherwise
    """
    return send_with_meta( body, post_fn, sleep_fn, environ, budget, random_fn )[ 0 ]


def ask_noul( model, state, instructions, criteria, post_fn=None, sleep_fn=None, environ=None, random_fn=None ):
    """
    Ask Jev one yes/no question about a state and return the probability of yes.

    Requires:
        - model is a non-empty pinned id such as jev-1.13.0; there is no default
        - post_fn, sleep_fn, environ and random_fn are send's test stand-ins

    Ensures:
        - returns ( noul, response_model ) as parse_answer does

    Raises:
        - ValueError if model is empty
        - JevConfigError and JevCallError as send does, and JevCallError for an unusable body
    """
    if not model: raise ValueError( "model id is required: the harness has no default Jev model" )
    body = build_body( model, state, instructions, criteria )
    return parse_answer( send( body, post_fn, sleep_fn, environ, None, random_fn ), model )
