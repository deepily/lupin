"""
The fixed guard: asks the sheet must never answer, checked before any model is called.

It refuses a human-only ask and any ask whose words name a push, a merge to main, a removal,
a reset or a spend. A word list misses rewordings, so this is not a complete control.

Design: src/rnd/v0.2.4/2026.11.28-frozen-answer-sheet-design.md
"""

import re

GUARD_PATTERNS = (
    ( "push",          r"\bpush(es|ed|ing)?\b" ),
    ( "merge to main", r"\bmerg(e|es|ed|ing)\b.{0,40}?\bmain\b" ),
    ( "delete",        r"\b(delet(e|es|ed|ing|ion)|remov(e|es|ed|ing|al)|rm -rf)\b" ),
    ( "drop",          r"\bdrop(s|ped|ping)?\b" ),
    ( "force",         r"\bforc(e|es|ed|ing)\b" ),
    ( "reset",         r"\breset(s|ting)?\b" ),
    ( "spend",         r"\b(spend(s|ing)?|spent)\b" ),
    ( "destroy",       r"\b(destroy(s|ed|ing)?|destructive)\b" ),
    ( "revoke",        r"\brevok(e|es|ed|ing)\b" ),
)


def _texts( ask ):
    """Yield every piece of text the ask shows its reader."""
    yield ask[ "title" ]
    yield ask[ "abstract" ]
    for question in ask[ "questions" ]:
        yield question[ "question" ]
        for option in question[ "options" ]:
            yield option[ "label" ]
            yield option[ "description" ]


def guard_reason( ask ):
    """
    Say why the guard holds this ask, or None when it does not.

    Requires:
        - ask was built by build_ask

    Ensures:
        - returns "human_only" for an ask so marked
        - returns the first matching word's name for guarded text, ignoring case
    """
    if ask[ "human_only" ]: return "human_only"
    for name, pattern in GUARD_PATTERNS:
        for text in _texts( ask ):
            if re.search( pattern, text, re.IGNORECASE | re.DOTALL ): return name
    return None
