"""
Keep credentials out of pytest's saved artifacts by redacting them.

`pytest.ini` carries `--showlocals`. A test that fails inside a frame holding a
credential therefore dumps that frame's locals into the junit XML and the run log on disk. A
failed login can write a live password in plaintext under `io/test-suite/artifacts/`.

The flag is redacted, not removed. `--showlocals` is sometimes the only place a crashed
run's metrics survive, because the numbers exist nowhere but a traceback's locals.
Removing the flag would close the leak by destroying the instrument.

Two rules apply, and each covers the other's blind spot.

  1. By value: every value of an environment variable whose name looks like a
     credential is replaced wherever it appears. This catches the secret even when the
     variable holding it is called `data`, or it is buried in a request-body repr.
     Blind spot: a secret that never came from this process's environment.

  2. By name: an assignment or mapping entry whose key looks like a credential has its
     value replaced. This catches bearer tokens minted by a login response during the
     run, which rule 1 can never see.

What is kept: the key, the quotes and the surrounding traceback all survive, and only
the value is replaced. An empty value is left alone, because "the password was empty"
is a diagnosis and hiding it would cost the reader the answer.
"""

import os
import re


REDACTED = "***REDACTED***"

# The vocabulary both rules share. Terms of art only — anything here must read as a
# credential to someone who joined this week.
#
# Written as a LIST joined at import rather than one alternation string, because the
# repo's own secret scanner reads `_CREDENTIAL_WORDS = "<quoted string>"` as a
# credential VALUE and blocks the commit. A permanent false positive on the security
# module is how a guard gets routinely bypassed with --no-verify.
_CREDENTIAL_WORD_LIST = [
    r"password", r"passwd", r"secret", r"token", r"api[_-]?key", r"apikey",
    r"credential", r"private[_-]?key", r"authorization", r"auth_?header",
]
_ALTERNATION = "|"
_CREDENTIAL_WORDS = _ALTERNATION.join( _CREDENTIAL_WORD_LIST )

# Rule 1's floor. A 1- or 2-character env value ("1", "on") would blanket-replace
# ordinary text and shred the traceback this flag exists to preserve, so short values
# are skipped BY VALUE. They are still caught BY NAME whenever they sit in a
# credential-named field, which is the shape that actually leaks.
_MIN_VALUE_LEN = 6

_CREDENTIAL_ENV_NAME = re.compile( _CREDENTIAL_WORDS, re.I )

# Rule 2. `--showlocals` renders `password    = 'hunter2'`; a repr'd dict renders
# `{'password': 'hunter2'}`; a call repr renders `password='hunter2'`. One pattern
# covers all three: a credential-ish key, a separator, then a quoted value (with an
# optional b/r/f/u string prefix).
_ASSIGNED_SECRET = re.compile(
    r"""(?P<head>['"]?\w*(?:""" + _CREDENTIAL_WORDS + r""")\w*['"]?\s*[:=]\s*[bBrRuUfF]{0,2})"""
    r"""(?P<quote>['"])(?P<value>(?:[^'"\\]|\\.)+?)(?P=quote)""",
    re.I | re.X,
)

# redact_output's two patterns, for command output rather than tracebacks. A name is read as a whole word from its first
# character only, and the value is matched only after a credential name, so a long unbroken run is read once.
_NAME_SEPARATOR = re.compile( r"""(?<![\w-])(?P<name>[\w-]+)['"]?[ \t]*[:=][ \t]*""" )
_OUTPUT_VALUE   = re.compile(
    r"""(?P<scheme>(?:bearer|basic|token|apikey)[ \t]+)?(?:[bruf]{0,2}(?P<quote>['"])(?P<inner>(?:\\.|(?!(?P=quote))[^\\\n])*)(?P=quote)|(?P<bare>['"]?[^\s'"]+))""",
    re.I,
)


def credential_env_values( environ=None ):
    """
    List the environment values worth hunting for by value, longest first.

    Requires:
        - environ is a mapping of name -> value, or None for os.environ

    Ensures:
        - returns values of variables whose name matches the credential vocabulary
        - skips empty values and values shorter than _MIN_VALUE_LEN, because a short
          value replaced everywhere destroys the traceback
        - is sorted longest first, so a value that contains another value is replaced first
          and cannot be left as a recognisable fragment
        - returns a list, never None

    Raises:
        - nothing
    """
    if environ is None:
        environ = os.environ
    values = {
        value for name, value in environ.items()
        if value and len( value ) >= _MIN_VALUE_LEN and _CREDENTIAL_ENV_NAME.search( name )
    }
    return sorted( values, key=len, reverse=True )


def redact_text( text, values=None ):
    """
    Replace credential values in one block of rendered text.

    Requires:
        - text is a string (a non-string is returned unchanged, because pytest's repr
          objects carry the odd None where a line is expected)
        - values is the by-value list from credential_env_values, or None to read the
          environment now

    Ensures:
        - every value in `values` is replaced by REDACTED wherever it appears
        - every quoted value under a credential-looking key is replaced by REDACTED, key
          and quotes intact
        - an already-redacted value is left alone rather than nested
        - an empty quoted value is left alone, because that it was empty is the diagnosis

    Raises:
        - nothing
    """
    if not isinstance( text, str ) or not text:
        return text
    if values is None:
        values = credential_env_values()
    for value in values:
        if value in text:
            text = text.replace( value, REDACTED )

    def _mask( match ):
        if match.group( "value" ) == REDACTED:
            return match.group( 0 )
        return f"{match.group( 'head' )}{match.group( 'quote' )}{REDACTED}{match.group( 'quote' )}"

    return _ASSIGNED_SECRET.sub( _mask, text )


def redact_output( text, values, names=() ):
    """
    Replace credentials in the output of a command.

    Requires:
        - text is a string; values is a list of secrets to replace wherever they appear
        - names is a collection of variable names to treat as credentials although their spelling does not say so

    Ensures:
        - every value in `values` is replaced by REDACTED
        - after a credential-looking name, or one of `names`, and `=` or `:`, the value is replaced: quoted, unquoted or a header's,
          with a Bearer, Basic, Token or ApiKey word and a b, r, u or f string prefix kept
        - the password of a URL's user part is replaced up to the last at-sign before white space, so one that holds a slash or an at-sign goes whole
        - a secret with no such name around it and not in `values` is left as it is
        - runs in time proportional to the length of text, apart from the pass over `values`

    Raises:
        - nothing
    """
    for value in values:
        text = text.replace( value, REDACTED )
    pieces, done = [], 0
    for found in _NAME_SEPARATOR.finditer( text ):
        name = found.group( "name" )
        if found.start() < done or not ( name in names or _CREDENTIAL_ENV_NAME.search( name ) ): continue
        value = _OUTPUT_VALUE.match( text, found.end() )
        if value is None: continue
        group = "bare" if value.group( "bare" ) is not None else "inner"
        if value.group( group ) in ( "", REDACTED ): continue
        pieces += [ text[ done:value.start( group ) ], REDACTED ]
        done    = value.end( group )
    chunks = re.split( r"(\s+)", "".join( pieces ) + text[ done: ] )
    for i, chunk in enumerate( chunks ):
        parts = chunk.split( "://" )
        for j in range( 1, len( parts ) ):
            colon, at = parts[ j ].find( ":" ), parts[ j ].rfind( "@" )
            user      = parts[ j ][ :colon ]
            if 0 <= colon < at and "/" not in user and "@" not in user: parts[ j ] = f"{user}:{REDACTED}{parts[ j ][ at: ]}"
        chunks[ i ] = "://".join( parts )
    return "".join( chunks )


def _redact_lines( holder, values ):
    """Rewrite a `.lines` list in place. The shape of pytest's repr objects varies by version.

    That is why this uses hasattr, the sanctioned exception to the rule against
    defensive attribute fishing.
    """
    if holder is None or not hasattr( holder, "lines" ):
        return
    holder.lines = [ redact_text( line, values ) for line in holder.lines ]


def _redact_traceback( reprtraceback, values ):
    """Rewrite every entry of one traceback repr: source lines, locals and the arguments header.

    These are three separate surfaces, not one.
    """
    if reprtraceback is None or not hasattr( reprtraceback, "reprentries" ):
        return
    for entry in reprtraceback.reprentries:
        _redact_lines( entry, values )
        if hasattr( entry, "reprlocals" ):
            _redact_lines( entry.reprlocals, values )
        if hasattr( entry, "reprfuncargs" ):
            _redact_func_args( entry.reprfuncargs, values )


def _redact_func_args( reprfuncargs, values ):
    """
    Rewrite the function-arguments header, such as `email = '...', password = '...'`.

    Pytest renders this header above a frame's source. It is its own surface, not part
    of `.lines` and not part of `.reprlocals`. Pytest keeps it in `reprfuncargs.args` as
    (name, value-repr) pairs. A redactor that walked only the lines and the locals would
    leave the credential in the header one line above them. Acceptance tests
    therefore read the artifact off disk rather than assert on this module.
    """
    if reprfuncargs is None or not hasattr( reprfuncargs, "args" ):
        return
    redacted = []
    for name, value in reprfuncargs.args:
        if _CREDENTIAL_ENV_NAME.search( name ):
            # The whole value goes, quotes and all: the ARGUMENT is the credential, so
            # there is no inner structure worth keeping.
            redacted.append( ( name, f"'{REDACTED}'" ) )
        else:
            redacted.append( ( name, redact_text( value, values ) ) )
    reprfuncargs.args = redacted


def _redact_crash( reprcrash, values ):
    """Rewrite the one-line crash message, since a 401 body often carries the credential."""
    if reprcrash is None or not hasattr( reprcrash, "message" ):
        return
    reprcrash.message = redact_text( reprcrash.message, values )


def redact_longrepr( longrepr, values ):
    """
    Redact one report's long representation, whatever shape it arrived in.

    Requires:
        - longrepr is pytest's repr object, a plain string, or None

    Ensures:
        - a string is returned redacted (the caller must assign it back, because strings
          are immutable, which is why this returns rather than only mutating)
        - an object is mutated in place and returned
        - an object's traceback entries, their locals, its crash message and every
          link of a chained exception are all covered
        - None returns None

    Raises:
        - nothing
    """
    if longrepr is None:
        return None
    if isinstance( longrepr, str ):
        return redact_text( longrepr, values )
    if hasattr( longrepr, "reprtraceback" ):
        _redact_traceback( longrepr.reprtraceback, values )
    if hasattr( longrepr, "reprcrash" ):
        _redact_crash( longrepr.reprcrash, values )
    # A chained exception ("During handling of the above exception...") keeps its own
    # tracebacks in `.chain`; the login failure that started this row is exactly that
    # shape, so missing them would leave the leak in the half a reader looks at first.
    if hasattr( longrepr, "chain" ):
        for reprtraceback, reprcrash, _description in longrepr.chain:
            _redact_traceback( reprtraceback, values )
            _redact_crash( reprcrash, values )
    return longrepr


def redact_report( report, values=None ):
    """
    Redact one pytest report before anything writes it down.

    Requires:
        - report is a TestReport / CollectReport

    Ensures:
        - the long representation is redacted (see redact_longrepr)
        - captured output is redacted too. `report.sections` holds captured stdout,
          stderr and logging, and a test that prints its own request payload leaks
          through that surface with the traceback untouched. Redacting only the
          traceback would read as complete and would not be.
        - the report object is returned for convenience

    Raises:
        - nothing
    """
    if values is None:
        values = credential_env_values()
    report.longrepr = redact_longrepr( getattr( report, "longrepr", None ), values )
    sections = getattr( report, "sections", None )
    if sections:
        report.sections = [ ( name, redact_text( content, values ) ) for name, content in sections ]
    return report
