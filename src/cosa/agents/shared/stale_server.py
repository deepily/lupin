"""
Say in plain words that a running server is older than the code on disk.

A server loads a module once, but a job may import a helper late, inside a function. After a merge, that new code can
ask an old loaded module for a name it does not have. Python then reports only "cannot import name".
"""

import re
from pathlib import Path

CANNOT_IMPORT_RE = re.compile( r"cannot import name '(\w+)' from '([\w.]+)' \((.+)\)" )


def describe_failure( error ):
    """
    Put an exception in words a person can act on.

    Requires:
        - error is an exception

    Ensures:
        - returns the restart advice when error is a failed import of a name the module's file on disk does define,
          because then the loaded module is older than the file
        - returns str( error ) for every other exception, also when the file cannot be read
        - puts the advice first, because the spoken alert is cut after 100 characters
        - raises nothing of its own
    """
    found = CANNOT_IMPORT_RE.search( str( error ) ) if isinstance( error, ImportError ) else None
    if found is None: return str( error )
    name, module, path = found.groups()
    try:
        source = Path( path ).read_text( encoding="utf-8" )
    except ( OSError, ValueError ):   # ValueError covers bad text in the file and a path that cannot be one
        return str( error )
    if not re.search( rf"^(?:(?:async +)?def|class) +{name}\b|^{name} *[:=]", source, re.MULTILINE ): return str( error )
    return f"Restart the server, then try again: it is running older code than the files on disk. {module} now has {name}."
