"""
The token ceiling of one live run, checked before every attempt to Jev.

TokenBudget is a CallBudget, so jev_transport asks it before each HTTP attempt, retries included.
It also counts tokens: input and output together, as one number. Nothing here sends anything.
"""
import math
import threading

from cosa.repo.doc_lint import jev_transport as jt
from lupin_mcp import reuse_ledger as rl
from lupin_mcp import reuse_tools as rt

INPUT_FACTOR           = 1.5                                  # the share of the length-based estimate held back as input
OUTPUT_TOKENS_PER_ENTRY = 60                                  # 1.4 times the 42 measured in 7,705 cached single-entry answers


def input_reserve( body ):
    """Ensures: returns 1.5 times the body's canonical length over four, rounded up."""
    return math.ceil( INPUT_FACTOR * len( rt.canonical( body ) ) / 4 )


def reserve_tokens( body, entries ):
    """
    Price one request before it is sent.

    Requires:
        - entries is the number of entries the request asks about
    Ensures:
        - returns the input reserve plus OUTPUT_TOKENS_PER_ENTRY for each entry
    """
    return input_reserve( body ) + OUTPUT_TOKENS_PER_ENTRY * entries


class _Open( threading.local ):
    """The request this thread has open: its two reserves and the reserve now held."""

    input_estimate = None
    output_reserve = 0
    held           = 0
    halted         = None


class TokenCeilingRefused( jt.JevBudgetSpent ):
    """The token ceiling refused an attempt; other budget refusals raise JevBudgetSpent."""


class TokenBudget( jt.CallBudget ):
    """
    An attempt ceiling and a token ceiling in one budget.

    Requires:
        - attempt_limit and ceiling_tokens are positive integers
        - the caller opens a request before posting it, and closes or fails it after
    Ensures:
        - take() waits, with no HTTP, while this attempt's reserve fits beside what is spent but not beside the
          reserves still in flight; it wakes when one of them settles, so requests sent together are not refused
          for holding more at once than they spend
        - take() refuses with TokenCeilingRefused, and makes no HTTP, when spent plus this attempt's reserve alone
          would pass the ceiling; the check and the reserve are one step under one lock
        - an attempt that drew no answer is charged the input part of its reserve when the next attempt
          starts or when the request fails; the retry reserves again because it sends the body again
        - close_request() replaces the held reserve with the reported input plus output tokens, or keeps
          the whole reserve as spent when the response had no usage
        - a refusal for the ceiling is counted in ceiling_refusals, apart from any failure
        - the attempt limit still applies; an attempt it refuses releases the reserve it took
        - the ceiling bounds reserves; a response that reports more than its reserve is charged in full, so read
          the canary's output tokens against 60 per entry before the ceiling is trusted
        - with a ledger, the run is admitted when the budget is built, every settled charge is appended to the
          ledger, and the ledger is read again before each attempt: an unreadable ledger or a total past the
          account limit refuses the attempt with no HTTP and sets stop_reason
    Raises:
        - AccountLimitReached or LedgerUnreadable from the ledger when the run is not admitted
        - ValueError for a ceiling or attempt limit that is not a positive integer
        - RuntimeError when take() is called with no open request
    """

    def __init__( self, attempt_limit, ceiling_tokens, ledger=None, run=None ):
        super().__init__( attempt_limit )
        if type( ceiling_tokens ) is not int or ceiling_tokens < 1: raise ValueError( f"token ceiling must be a positive integer, got {ceiling_tokens!r}" )
        if ledger is not None and not run: raise ValueError( "a ledger needs the name of the run" )
        if ledger is not None: ledger.begin_run( run, ceiling_tokens )
        self.ledger, self.run, self.stop_reason = ledger, run, None
        self.ceiling_tokens   = ceiling_tokens
        self.spent_tokens     = 0
        self.reserved_tokens  = 0
        self.ceiling_refusals = 0
        self._token_lock      = threading.Lock()
        self._settled         = threading.Condition( self._token_lock )     # notified each time a reserve is released
        self._open            = _Open()

    def open_request( self, body, entries, halted=None ):
        """
        Price this thread's next attempts.

        Requires:
            - halted is None, or a function that returns True once the caller wants nothing more sent
        Ensures:
            - this thread's next attempts are priced from body and entries
            - an attempt that had to wait is refused with JevBudgetSpent when halted() is then true
        """
        self._open.input_estimate = input_reserve( body )
        self._open.output_reserve = OUTPUT_TOKENS_PER_ENTRY * entries
        self._open.held           = 0
        self._open.halted         = halted

    def take( self ):
        """Ensures: reserves the attempt's tokens, then counts it; JevBudgetSpent for either limit."""
        o = self._open
        if o.input_estimate is None: raise RuntimeError( "take() needs open_request() first" )
        self._read_ledger()
        self._charge_unanswered()
        while not self._reserve():
            if o.halted is not None and o.halted(): raise jt.JevBudgetSpent( "stopped while waiting for room" )
            self._read_ledger()
        try:
            super().take()
        except jt.JevBudgetSpent:
            self._release()
            raise

    def _charge_unanswered( self ):
        """Ensures: an attempt of this request that drew no answer is charged its input estimate."""
        o, charged = self._open, 0
        with self._token_lock:
            if o.held:
                self.reserved_tokens -= o.held
                self.spent_tokens    += o.input_estimate
                charged               = o.input_estimate
                o.held                = 0
                self._settled.notify_all()
        self._record( charged )

    def _reserve( self ):
        """
        Hold the attempt's tokens, or wait once for a reserve in flight to be released.

        Ensures:
            - returns True with the tokens held
            - returns False after a wait, so the caller reads the ledger again before the next try
        Raises:
            - TokenCeilingRefused when the attempt would not fit even with nothing in flight
        """
        o = self._open
        with self._token_lock:
            need = o.input_estimate + o.output_reserve
            if self.spent_tokens + self.reserved_tokens + need <= self.ceiling_tokens:
                self.reserved_tokens += need
                o.held                = need
                return True
            if self.spent_tokens + need > self.ceiling_tokens:
                self.ceiling_refusals += 1
                raise TokenCeilingRefused( f"token ceiling of {self.ceiling_tokens} is reached" )
            self._settled.wait()
            return False

    def _release( self ):
        """Ensures: gives back the held reserve uncharged and wakes the waiters."""
        o = self._open
        with self._token_lock:
            self.reserved_tokens -= o.held
            o.held                = 0
            self._settled.notify_all()

    def _read_ledger( self ):
        """Ensures: returns if the ledger reads and fits the limit; else sets stop_reason, refuses."""
        if self.ledger is None: return
        if self.stop_reason is not None: raise jt.JevBudgetSpent( f"stopped: {self.stop_reason}" )
        try: limit, total = self.ledger.snapshot()
        except rl.LedgerUnreadable as e:
            self.stop_reason = f"ledger unreadable: {e}"
            raise jt.JevBudgetSpent( f"stopped: {self.stop_reason}" ) from e
        if total > limit:
            self.stop_reason = f"ledger total {total} passes the account limit of {limit}"
            raise jt.JevBudgetSpent( f"stopped: {self.stop_reason}" )

    def _record( self, tokens ):
        """Ensures: appends a settled charge; a failing ledger stops the run but keeps the response."""
        if self.ledger is None or not tokens: return
        try: self.ledger.spend( self.run, tokens )
        except ( rl.LedgerUnreadable, ValueError ) as e: self.stop_reason = f"ledger unreadable: {e}"

    def end( self ):
        """Ensures: closes the run in the ledger at its spend, with the ceiling's refusals."""
        if self.ledger is not None: self.ledger.end_run( self.run, self.ceiling_refusals )

    def close_request( self, usage, failed=False ):
        """
        Settle the open request that was answered, or that failed.

        Requires:
            - usage is ( input_tokens, output_tokens ), or None when the response reported none
            - failed is True to charge the request's last attempt at its input reserve and ignore usage

        Ensures:
            - releases the held reserve, adds the charge to spent_tokens and records it in the ledger
        """
        o, charged = self._open, 0
        with self._token_lock:
            if o.held:
                charged               = o.input_estimate if failed else sum( usage ) if usage is not None else o.held
                self.reserved_tokens -= o.held
                self.spent_tokens    += charged
                self._settled.notify_all()
        o.input_estimate, o.output_reserve, o.held = None, 0, 0
        self._record( charged )

    def fail_request( self ):
        """Ensures: charges the open request's last attempt at its input reserve; releases the rest."""
        self.close_request( None, failed=True )
