"""
Named errors of the run harness.

Each failure carries a code, so a caller reports the cause and never guesses it.
"""

BAD_ARM            = "BAD_ARM"
BAD_SPEC           = "BAD_SPEC"
SURFACE_REACHABLE  = "SURFACE_REACHABLE"
SURFACE_MISSING    = "SURFACE_MISSING"
CLIENT_NOT_HOST    = "CLIENT_NOT_HOST"
DB_NOT_FRESH       = "DB_NOT_FRESH"
DB_NOT_OWN         = "DB_NOT_OWN"
NO_PROGRESS        = "NO_PROGRESS"
NOT_FROZEN         = "NOT_FROZEN"
FEATURE_MAP        = "FEATURE_MAP"
WORKTREE_EXISTS    = "WORKTREE_EXISTS"
WORKTREE_NOT_READY = "WORKTREE_NOT_READY"
DB_UNAVAILABLE     = "DB_UNAVAILABLE"
SERVER_START       = "SERVER_START"
SERVER_STOP        = "SERVER_STOP"
TESTS_NOT_RUN      = "TESTS_NOT_RUN"
TESTS_TAMPERED     = "TESTS_TAMPERED"
SESSION_START      = "SESSION_START"
SESSION_FAILED     = "SESSION_FAILED"
PROBE_BLIND        = "PROBE_BLIND"
REDIRECT_ON        = "REDIRECT_ON"
PLAN_NOT_CLEAN     = "PLAN_NOT_CLEAN"
START_LEAKS        = "START_LEAKS"
MODEL_MISMATCH     = "MODEL_MISMATCH"
SEAT_FAILED        = "SEAT_FAILED"
NO_START_REDS      = "NO_START_REDS"
HOLD_FAILED        = "HOLD_FAILED"
METADATA_OPEN      = "METADATA_OPEN"
SEAT_WRAPPER       = "SEAT_WRAPPER"
OUTPUT_TOO_BIG     = "OUTPUT_TOO_BIG"
SEATS_NOT_STOPPED  = "SEATS_NOT_STOPPED"


class HarnessError( Exception ):
    """
    A run-harness failure with a stable code.

    Requires:
        - code is one of the constants of this module

    Ensures:
        - str( exc ) is the code, followed by ": <detail>" when a detail is given
        - code and detail are kept as attributes
    """

    def __init__( self, code, detail="" ):
        """
        Build the error from a code and an optional detail.

        Ensures:
            - the message starts with the code
        """
        super().__init__( f"{code}: {detail}" if detail else code )
        self.code   = code
        self.detail = detail
