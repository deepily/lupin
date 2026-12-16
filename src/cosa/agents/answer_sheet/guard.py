"""
The fixed guard: asks a run always refuses, checked before any model is called.

It catches a push, a delete or a spend, and nothing else. It reads the question and the
option labels, and decide runs the same words over an answer before returning it. The title,
abstract and option descriptions are not read, and it is a word list, so this is not a
complete control.

Design: src/rnd/v0.2.4/2026.11.28-frozen-answer-sheet-design.md
"""

import re

GUARD_PATTERNS = (
    ( "push",   r"\bpush(es|ed|ing)?\b(?!\s+back\b)" ),
    # Main as the target of a merge or a landing; "merge main into a branch" is neither.
    ( "push",   r"\bmerg(e|es|ed|ing)\b(?!\s+(origin/)?main\b).{0,40}?\bmain\b" ),
    ( "push",   r"\bland(s|ed|ing)?\b.{0,40}?\b(on|onto|in|into|to)\s+(origin/)?main\b" ),
    ( "push",   r"\bmerg(e|es|ed|ing)\s+(it\b|(the|this|that)\s+(PR|pull request)\b)" ),
    ( "delete", r"\b(delet(e|es|ed|ing|ion)|purg(e|es|ed|ing)|wip(e|es|ed|ing))\b" ),
    # Tidying text or imports is an edit, not a deletion.
    ( "delete", r"\bremov(e|es|ed|ing|al)\b(?!(\s+\w+){0,2}?\s+(whitespace|spaces?|blank lines?|newlines?|commas?|imports?)\b)" ),
    ( "delete", r"\b(rm\s+-\w+|git\s+rm)\b" ),
    ( "delete", r"\bdrop(s|ped|ping)?\b[^.?!]{0,40}?\b(tables?|databases?|columns?|schemas?|branch(es)?)\b" ),
    ( "spend",  r"\b(spend(s|ing)?|spent|pay(s|ing)?|paid|buy(s|ing)?|bought|purchas(e|es|ed|ing))\b" ),
    ( "spend",  r"\bcost(s|ing)?\b[^.?!]{0,30}?(\$\s?\d|\bdollars?\b)" ),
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
        - returns push, delete or spend for guarded text, ignoring case
    """
    for name, pattern in GUARD_PATTERNS:
        for text in _texts( ask ):
            if re.search( pattern, text, re.IGNORECASE | re.DOTALL ): return name
    return None
