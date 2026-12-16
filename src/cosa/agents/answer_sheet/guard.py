"""
The fixed guard: asks a run always refuses, checked before any model is called.

It catches a human-only ask, and a push, a delete or a spend named in the question or in an
option label. The title, abstract and option descriptions are not read, so this is not a
complete control.

Design: src/rnd/v0.2.4/2026.11.28-frozen-answer-sheet-design.md
"""

import re

GUARD_PATTERNS = (
    ( "push",   r"\b(push(es|ed|ing)?|merg(e|es|ed|ing)\b.{0,40}?\bmain)\b" ),
    ( "delete", r"\b(delet(e|es|ed|ing|ion)|remov(e|es|ed|ing|al)|rm -rf)\b" ),
    ( "spend",  r"\b(spend(s|ing)?|spent)\b" ),
)


def _texts( ask ):
    """Yield each question's text and option labels, which is all the guard reads."""
    for question in ask[ "questions" ]:
        yield question[ "question" ]
        for option in question[ "options" ]: yield option[ "label" ]


def guard_reason( ask ):
    """
    Say why the guard holds this ask, or None when it does not.

    Requires:
        - ask was built by build_ask

    Ensures:
        - returns "human_only" for an ask so marked
        - returns push, delete or spend for guarded text, ignoring case
    """
    if ask[ "human_only" ]: return "human_only"
    for name, pattern in GUARD_PATTERNS:
        for text in _texts( ask ):
            if re.search( pattern, text, re.IGNORECASE | re.DOTALL ): return name
    return None
