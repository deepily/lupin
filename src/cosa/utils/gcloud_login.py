"""
Recognise a lapsed gcloud login from what gcloud printed on standard error.

Both the login check job and the daily test promotion ask this one question, so they cannot disagree.
A network failure while gcloud refreshes its credentials is not a lapsed login: logging in again would not fix it.
"""

LAPSED_MARKS  = ( "cannot prompt during non-interactive execution", "there was a problem refreshing your current auth tokens",
                  "do not currently have an active account", "invalid_grant" )
NETWORK_MARKS = ( "failed to establish a new connection", "name resolution", "failed to resolve", "network is unreachable",
                  "connection refused", "connection reset", "timed out", "max retries exceeded" )
FIX_COMMAND   = "gcloud auth login"


def login_expired( stderr ):
    """
    Say whether gcloud's error text means a person has to log in again.

    Requires:
        - stderr is the text a gcloud call, or a script that ran one, wrote to standard error

    Ensures:
        - returns True when the text holds a LAPSED_MARKS phrase and no NETWORK_MARKS phrase, ignoring case
        - returns False for empty text and for every other failure
    """
    text = stderr.lower()
    return any( mark in text for mark in LAPSED_MARKS ) and not any( mark in text for mark in NETWORK_MARKS )
