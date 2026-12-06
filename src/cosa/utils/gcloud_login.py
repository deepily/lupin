"""
Recognise a lapsed gcloud login from what gcloud printed on standard error.

Both the login check job and the daily test promotion ask this one question, so they cannot disagree.
Only a phrase that means a person has to log in counts. The "problem refreshing" words alone say nothing.
gcloud also opens a network, server or certificate failure with them. Logging in again would not fix that.
"""

LAPSED_MARKS  = ( "cannot prompt during non-interactive execution", "reauthentication", "invalid_grant", "do not currently have an active account" )
FIX_COMMAND   = "gcloud auth login"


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
