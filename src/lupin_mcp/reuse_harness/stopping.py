"""
The stop signals of a harness run.

Python ends at once on the default SIGTERM and runs no cleanup. Here the first stop signal raises KeyboardInterrupt, so
every cleanup of the run is reached. Later signals are ignored, so none cuts that cleanup short.
"""
import contextlib
import signal

STOP_SIGNALS = ( signal.SIGINT, signal.SIGTERM )


@contextlib.contextmanager
def stops_once( signals=STOP_SIGNALS ):
    """
    Turn the first stop signal into KeyboardInterrupt and ignore the ones after it.

    Requires:
        - the caller is the main thread, because only that thread may set a signal handler

    Ensures:
        - the first of signals raises KeyboardInterrupt in the block
        - every later one does nothing until the block ends, so a cleanup in the block runs to its end
        - programs the block starts keep their own default for these signals
        - the handlers from before the block are back when it ends
    """
    def ignore( number, frame ):
        """Do nothing; a handler and not SIG_IGN, which a started program would inherit."""

    def stop( number, frame ):
        """Ignore every further stop signal and raise KeyboardInterrupt."""
        for one in signals: signal.signal( one, ignore )
        raise KeyboardInterrupt( signal.Signals( number ).name )

    before = { one : signal.signal( one, stop ) for one in signals }
    try:
        yield
    finally:
        for one, handler in before.items(): signal.signal( one, handler )
