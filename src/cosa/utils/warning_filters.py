#!/usr/bin/env python3
"""
Scoped warning filters for third-party code we cannot edit.

Each filter names one module, so it never hides a warning from our own code.
"""

import warnings


def ignore_pydub_invalid_escape() -> None:
    r"""
    Silence pydub's invalid-escape SyntaxWarning under Python 3.13.

    pydub 0.25.1 is its latest release, so no upgrade fixes its unescaped `\(` regex strings. The container venv is read-only, so `pydub/utils.py` recompiles on every start and the warning prints four times. The warning is harmless, and the filter names one module so nothing else is hidden.

    Requires:
        - call before `import pydub`, because the warning fires while the module compiles

    Ensures:
        - ignores SyntaxWarning only for a module whose path ends in `pydub/utils`
        - leaves every other module's SyntaxWarning visible
        - may be called repeatedly; Python de-duplicates identical filters
    """
    warnings.filterwarnings( "ignore", category=SyntaxWarning, module=r".*pydub[/\\.]utils$" )
