"""
The fixed guard: asks a run always refuses, checked before any model is called.

It catches a push, a delete or a spend, and nothing else. It reads the question and the
option labels, and decide runs the same words over an answer before returning it. The title,
abstract and option descriptions are not read, and it is a word list, so this is not a
complete control.

Design: src/rnd/v0.2.4/2026.11.28-frozen-answer-sheet-design.md
"""

import re

# "Paid" after an article describes a thing ("the paid tier"); it asks for no spend. Three
# fixed-width lookbehinds, because Python's must each have one width.
_NOT_AFTER_ARTICLE = r"(?<!\ba\s)(?<!\ban\s)(?<!\bthe\s)"

# The branch named main, not main.py or a word that starts with main.
_MAIN = r"(origin/)?main\b(?!\.\w)"

# Main ending its clause, or followed by "branch": "put it on main" but not "main thread".
# Used after verbs as common outside git as put and release, and only after on, onto or to,
# because "in main" is as likely to mean the function.
_MAIN_ALONE = r"(origin/)?main\b(?!\.\w)(?=\s*(branch\b|[.?!,;:]|$))"

# A remote or a branch named in the same sentence makes any push a git push.
_NAMES_A_REMOTE = r"[^.?!]*\b(origin|remote|upstream|main|master|branch(es)?)\b"

GUARD_PATTERNS = (
    # Pushing back, down or aside is a figure of speech, unless the sentence names a remote or branch.
    ( "push",   r"\bpush(es|ed|ing)?\b(?!\s+(back|down|aside)\b(?!" + _NAMES_A_REMOTE + r"))" ),
    # Main as the target of a merge or a landing; "merge main into a branch" is neither.
    ( "push",   r"\bmerg(e|es|ed|ing)\b(?!\s+" + _MAIN + r").{0,40}?\b" + _MAIN ),
    # A verb that sends work to main. Rebasing onto main or switching to it sends nothing.
    ( "push",   r"\b(land(s|ed|ing)?|ship(s|ped|ping)?|deploy(s|ed|ing)?)\b.{0,40}?\b(on|onto|in|into|to)\s+" + _MAIN ),
    ( "push",   r"\b(put(s|ting)?|releas(e|es|ed|ing))\b.{0,40}?\b(on|onto|to)\s+" + _MAIN_ALONE ),
    ( "push",   r"\bfast[- ]forward(s|ed|ing)?\b.{0,40}?\b" + _MAIN ),
    # A merge, unless its destination is someone's own named branch that is not a default one.
    ( "push",   r"\bmerg(e|es|ed|ing)\s+(it\b|(the|this|that)\s+(PR|pull request)\b)"
                r"(?!\s+(in)?to\s+(your|my|their|our|the|this|that|a)\s+((?!(default|main|master|release|production)\b)\w+\s+)?branch\b)" ),
    # Every form counts, "a wiped state" too: "the deleted files can go for good?" asks for a
    # deletion, and a word list cannot tell the two apart.
    ( "delete", r"\b(delet(e|es|ed|ing|ion)|purg(e|es|ed|ing)|wip(e|es|ed|ing)|destroy(s|ed|ing)?|eras(e|es|ed|ing)|rmdir)\b" ),
    # Tidying text or imports is an edit, not a deletion.
    ( "delete", r"\bremov(e|es|ed|ing|al)\b(?!(\s+\w+){0,2}?\s+(whitespace|spaces?|blank lines?|newlines?|commas?|imports?)\b)" ),
    ( "delete", r"\b(rm\s+-\w+|git\s+rm)\b" ),
    # A drop-down is a menu, not a drop.
    ( "delete", r"\bdrop(s|ped|ping)?\b(?!-)[^.?!]{0,40}?\b(tables?|databases?|columns?|schemas?|branch(es)?)\b" ),
    # Truncating text is an edit; truncating stored data deletes it.
    ( "delete", r"\btruncat(e|es|ed|ing)\b[^.?!]{0,40}?\b(tables?|databases?|logs?|files?|rows?)\b" ),
    # Paying attention or heed spends nothing.
    ( "spend",  r"\b(spend(s|ing)?|spent|pay(s|ing)?\b(?!\s+(attention|heed)\b)|" + _NOT_AFTER_ARTICLE + r"paid"
                r"|buy(s|ing)?|bought|purchas(e|es|ed|ing))\b" ),
    # "The paid tier" names a thing; moving onto it, or any dollar amount beside it, is a spend.
    ( "spend",  r"\b(upgrad|subscrib|sign\w*\s+up|switch|mov|approv|enabl)\w*\b[^.?!]{0,40}?\bpaid\b" ),
    ( "spend",  r"\bpaid\b[^.?!]*\$\s?\d|\$\s?\d[^.?!]*\bpaid\b" ),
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
