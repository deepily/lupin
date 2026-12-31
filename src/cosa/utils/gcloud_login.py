"""
Recognise a lapsed gcloud login from what gcloud printed on standard error.

Both the login check job and the daily test promotion ask this one question, so they cannot disagree. Both also
run the one check, `check_login`, before anything else needs the login.
Only a phrase that means a person has to log in counts. The "problem refreshing" words alone say nothing.
gcloud also opens a network, server or certificate failure with them. Logging in again would not fix that.
"""

LAPSED_MARKS  = ( "cannot prompt during non-interactive execution", "reauthentication", "invalid_grant", "do not currently have an active account" )
FIX_COMMAND   = "gcloud auth login"
CHECK_ARGV    = ( "gcloud", "auth", "print-access-token" )
CHECK_TIMEOUT = 60

WORKS, LAPSED, UNKNOWN = "works", "lapsed", "unknown"


def login_expired( stderr ):
    """
    Say whether gcloud's error text means a person has to log in again.

    Requires:
        - stderr is the text a gcloud call, or a script that ran one, wrote to standard error

    Ensures:
        - returns True when the text holds a LAPSED_MARKS phrase, ignoring case
        - returns False for empty text and for every other failure
    """
    text = stderr.lower()
    return any( mark in text for mark in LAPSED_MARKS )


def check_login( runner ):
    """
    Ask gcloud for a credential and read only whether it came.

    Requires:
        - runner takes ( argv, timeout ) and returns ( exit code, stdout, stderr )

    Ensures:
        - returns ( works, lapsed or unknown, a one-line detail )
        - standard output holds the credential, so it is never returned, printed or stored
    """
    code, _credential, err = runner( list( CHECK_ARGV ), CHECK_TIMEOUT )
    if code == 0: return WORKS, "the login works"
    if login_expired( err ): return LAPSED, "gcloud login expired"
    lines = err.strip().splitlines()
    return UNKNOWN, f"gcloud exited {code}: {lines[ 0 ] if lines else 'no error text'}"
