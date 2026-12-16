"""
The fixed guard: asks a run always refuses, checked before any model is called.

It catches a push, a delete or a spend, and nothing else. It reads the question and the
option labels, and decide runs the same words over an answer before returning it. The title,
abstract and option descriptions are not read, and it is a word list, so this is not a
complete control.

Design: src/rnd/v0.2.4/2026.11.28-frozen-answer-sheet-design.md
"""

import re

# A participle after an article describes a thing ("a wiped state", "the paid tier"); it asks
# for no action. Three fixed-width lookbehinds, because Python's must each have one width.
_NOT_AFTER_ARTICLE = r"(?<!\ba\s)(?<!\ban\s)(?<!\bthe\s)"

# The branch named main, not main.py or a word that starts with main.
_MAIN = r"(origin/)?main\b(?!\.\w)"

GUARD_PATTERNS = (
    # Pushing back, down or aside is a figure of speech, not a git push.
    ( "push",   r"\bpush(es|ed|ing)?\b(?!\s+(back|down|aside)\b)" ),
    # Main as the target of a merge or a landing; "merge main into a branch" is neither.
    ( "push",   r"\bmerg(e|es|ed|ing)\b(?!\s+" + _MAIN + r").{0,40}?\b" + _MAIN ),
    # Any verb that sends work to main. Rebasing onto main or switching to it sends nothing.
    ( "push",   r"\b(land(s|ed|ing)?|ship(s|ped|ping)?|put(s|ting)?|deploy(s|ed|ing)?|releas(e|es|ed|ing))\b"
                r".{0,40}?\b(on|onto|in|into|to)\s+" + _MAIN ),
    ( "push",   r"\bfast[- ]forward(s|ed|ing)?\b.{0,40}?\b" + _MAIN ),
    # A merge with no destination; when one is named, the main pattern above decides.
    ( "push",   r"\bmerg(e|es|ed|ing)\s+(it\b|(the|this|that)\s+(PR|pull request)\b)(?!\s+(in)?to\b)" ),
    ( "delete", r"\b(delet(e|es|ing|ion)|purg(e|es|ing)|wip(e|es|ing)|destroy(s|ing)?|eras(e|es|ing)|rmdir"
                r"|" + _NOT_AFTER_ARTICLE + r"(delet|purg|wip|destroy|eras)ed)\b" ),
    # Tidying text or imports is an edit, not a deletion.
    ( "delete", r"\b(remov(e|es|ing|al)|" + _NOT_AFTER_ARTICLE + r"removed)\b"
                r"(?!(\s+\w+){0,2}?\s+(whitespace|spaces?|blank lines?|newlines?|commas?|imports?)\b)" ),
    ( "delete", r"\b(rm\s+-\w+|git\s+rm)\b" ),
    # A drop-down is a menu, not a drop.
    ( "delete", r"\bdrop(s|ped|ping)?\b(?!-)[^.?!]{0,40}?\b(tables?|databases?|columns?|schemas?|branch(es)?)\b" ),
    # Truncating text is an edit; truncating stored data deletes it.
    ( "delete", r"\btruncat(e|es|ed|ing)\b[^.?!]{0,40}?\b(tables?|databases?|logs?|files?|rows?)\b" ),
    # Paying attention or heed spends nothing.
    ( "spend",  r"\b(spend(s|ing)?|spent|pay(s|ing)?\b(?!\s+(attention|heed|respects?)\b)|" + _NOT_AFTER_ARTICLE + r"paid"
                r"|buy(s|ing)?|bought|purchas(e|es|ed|ing))\b" ),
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
