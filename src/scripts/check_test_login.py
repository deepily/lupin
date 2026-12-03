#!/usr/bin/env python3
"""
Say whether the test server's tester login would pass sign-in, without signing in.

The VM's post-deploy check runs this inside lupin-rest-test after sourcing the container's
test-env.sh, which exports LUPIN_TEST_INTERACTIVE_MOCK_JOBS_EMAIL and _PASSWORD. It asks
`cosa.rest.user_service.check_credentials`, the same three checks sign-in makes, so it writes no
audit row, no refresh token and no failed attempt. A real sign-in that failed after every deploy
would lock the account.

It prints one line and never the address or the password. The words are the tokens the preflight matches.

- `SIGNS_IN` exits 0.
- `REFUSED <sign-in's message>` exits 1.
- `UNKNOWN <why>` exits 2.
"""

import os
import sys

lupin_root = os.environ.get( "LUPIN_ROOT" )
if lupin_root is None:
    raise RuntimeError( "LUPIN_ROOT not set — export LUPIN_ROOT=/path/to/project" )
src_path = os.path.join( lupin_root, "src" )
if src_path not in sys.path: sys.path.insert( 0, src_path )

EMAIL_VAR    = "LUPIN_TEST_INTERACTIVE_MOCK_JOBS_EMAIL"
PASSWORD_VAR = "LUPIN_TEST_INTERACTIVE_MOCK_JOBS_PASSWORD"


def check_with_database( email, password ):
    """
    Run the sign-in checks against the connected database.

    Requires:
        - cosa is importable and the environment names a reachable database

    Ensures:
        - asks check_account_lockout first, as sign-in does, and returns
          ( False, "Account locked until <time>" ) when it says locked
        - otherwise returns ( ok, message ) from check_credentials, opening and closing one session
        - writes nothing; both checks only read
    """
    from cosa.rest.db.database import get_db
    from cosa.rest.db.repositories import UserRepository
    from cosa.rest.rate_limiter import check_account_lockout
    from cosa.rest.user_service import check_credentials

    is_locked, unlock_time = check_account_lockout( email )
    if is_locked:
        return False, f"Account locked until {unlock_time}"
    with get_db() as session:
        ok, message, _ = check_credentials( UserRepository( session ), email, password )
    return ok, message


def main( environ=None, out=print, check=check_with_database ):
    """
    Print the verdict line and return its exit code.

    Requires:
        - environ is None or a mapping of environment variables

    Ensures:
        - returns 2 with "UNKNOWN <variable> is not set" when the email or password is missing or blank
        - returns 2 with "UNKNOWN the check failed: <error type>" when the check raises
        - returns 0 with "SIGNS_IN" when the check accepts the pair
        - returns 1 with "REFUSED <message>" when it refuses
        - never prints the email, the password or an error's text, which could quote either
    """
    environ = os.environ if environ is None else environ
    for name in ( EMAIL_VAR, PASSWORD_VAR ):
        if not environ.get( name, "" ).strip():
            out( f"UNKNOWN {name} is not set" )
            return 2
    try:
        ok, message = check( environ[ EMAIL_VAR ], environ[ PASSWORD_VAR ] )   # unstripped, as sign-in receives them
    except Exception as e:
        out( f"UNKNOWN the check failed: {type( e ).__name__}" )
        return 2
    if ok:
        out( "SIGNS_IN" )
        return 0
    out( f"REFUSED {message}" )
    return 1


if __name__ == "__main__":  # pragma: no cover - process entry point
    sys.exit( main() )
