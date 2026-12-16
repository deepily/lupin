"""
The fixed guard: asks a run always refuses, checked before any model is called.

It catches a push, a delete or a spend, and nothing else. It reads the question and the
option labels, and decide runs the same words over an answer before returning it. The title,
abstract and option descriptions are not read, and it is a word list, so this is not a
complete control.

Known limit: "push back", "push down" and "push aside" are judged one sentence at a time.
A destination named in the next sentence is not seen ("Push down. Then to prod?").

Design: src/rnd/v0.2.4/2026.11.28-frozen-answer-sheet-design.md
"""

import re

# Each exemption below names what makes an ask safe. Anything it does not name is held,
# because a missed push, delete or spend costs more than an extra hold.

# The sentence ends here, so nothing after can name a destination. A dot before a letter
# (".env") does not end a sentence.
_END = r"(?=\s*([.?!](?!\w)|$))"

# A time of day, as in "3pm", "15:30" or "noon".
_CLOCK = r"(\d{1,2}(:\d{2})?\s?(am|pm)|\d{1,2}:\d{2}|noon|midnight)"

# "Push back", "push down" and "push aside" are figures of speech when the sentence stops
# there, or goes on to a thing no git push can target.
_PUSH_FIGURE = (
    r"\s+((back|down|aside)"
    r"|back\s+(on|against)\s+(the|this|that)\s+(\w+'s\s+)?(finding|review|verdict|ruling|proposal|suggestion|comment|estimate)"
    r"|back\s+(the|this|that|our)\s+(deadline|meeting|date|demo|call)"
    r"(\s+(to|until)\s+(tomorrow|(next\s+)?(monday|tuesday|wednesday|thursday|friday|saturday|sunday|week)|" + _CLOCK + r"))?"
    r"|down\s+the\s+(list|queue|stack))" + _END
)

# A merge is safe into your or my branch, or into one called a feature or topic branch.
_OWN_BRANCH = (
    r"\s+(in)?to\s+((your|my)\s+((feature|topic)\s+)?|(the|this|that|a)\s+(feature|topic)\s+)"
    r"branch(\s+first)?" + _END
)

# The branch named main, not main.py or a word that starts with main.
_MAIN = r"(origin/)?main\b(?!\.\w)"

# After put or release, what follows main can show it is code or a screen: main(), main page.
_MAIN_NOT_CODE = _MAIN + r"(?!\(|\s+(thread|menu|function|method|loop|module|file|page|dashboard)\b)"

# "In main" alone is as likely the function, so "in" counts only before a plainly named branch.
_ONTO_MAIN = (
    r"(\b(on|onto|into|to)\s+(the\s+)?" + _MAIN_NOT_CODE +
    r"|\bin\s+(the\s+)?(origin/main\b|main\s+branch\b))"
)

# The other branches that ship. "Release" counts as a branch, or numbered as release/2.0 or release-1.4, not as "release notes".
_SHIPPING_BRANCH = r"(master|production|prod|trunk|default\s+branch|releases?[/_-]v?\d+|release(?=\s*(branch\b|[.?!,;:]|$)))\b"

# Cells or rows merged into a report, or into "a release", are data and not a branch.
_DATA_MERGE = (
    r"\s+((the|these|those|two|three|both|\d+)\s+){0,3}(cells|rows|columns)\s+into\s+(a|the)\s+"
    r"((?<=a\s)release|(production|prod|release)\s+(report|sheet|spreadsheet|table|summary))" + _END
)

# Subscribing to a stream of messages spends nothing, when that is where the sentence ends
# and no word before the stream says it is a paid one.
_SUBSCRIBE_FEED = (
    r"\s+to\s+(the\s+)?((?!(pro|premium|plus|paid)\b)\w+[ -]){0,2}?(events?|topics?|notifications|event\s+stream)" + _END
)

# Bare "Pro" is a plan only where the plan phrase ends there: not "pro tip", "pro/con" or "Pro badge".
_PRO_ENDS = (
    r"(?=\s*([,;:()+]|[.?!](?!\w)|$)|\s+([-\u2013\u2014]\s|\$|(for|until|till|through|after|at|or|and|instead|this|next|another|now|going"
    r"|monthly|yearly|annually)\b))"
)

# The only texts where "paid" asks for no spend: the whole text names a paid thing, or says
# to write about it. Keeping one is a decision to go on paying, so it is held.
_PAID_ONLY_NAMED = (
    r"\s*((document|describe|explain|mention)\s+)?(the|a|an)\s+paid\s+(tier|plan|version|model|add-on)\s*[.?!]?\s*\Z"
)

GUARD_PATTERNS = (
    ( "push",   r"\bpush(es|ed|ing)?\b(?!" + _PUSH_FIGURE + r")" ),
    # Main as the target of a merge or a landing; "merge main into a branch" is neither.
    ( "push",   r"\bmerg(e|es|ed|ing)\b(?!\s+" + _MAIN + r").{0,40}?\b" + _MAIN ),
    # A verb that sends work to main. Rebasing onto main or switching to it sends nothing.
    ( "push",   r"\b(land(s|ed|ing)?|ship(s|ped|ping)?|deploy(s|ed|ing)?)\b.{0,40}?\b(on|onto|in|into|to)\s+" + _MAIN ),
    ( "push",   r"\b(put(s|ting)?|releas(e|es|ed|ing))\b.{0,40}?" + _ONTO_MAIN ),
    ( "push",   r"\bfast[- ]forward(s|ed|ing)?\b.{0,40}?\b" + _MAIN ),
    # Anything merged into a branch that ships, whatever is being merged.
    ( "push",   r"\bmerg(e|es|ed|ing)\b(?!" + _DATA_MERGE + r").{0,60}?\b((in)?to|onto|upstream|with)\s+((the|a)\s+)?"
                r"(branch\s+(named|called)\s+)?((origin|upstream)[/ ])?" + _SHIPPING_BRANCH ),
    # A merge of "it" or a PR, unless it goes into a branch that is plainly someone's own.
    ( "push",   r"\bmerg(e|es|ed|ing)\s+(it\b|(the|this|that)\s+(PR|pull request)\b)(?!" + _OWN_BRANCH + r")" ),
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
    ( "spend",  r"\b(spend(s|ing)?|spent|pay(s|ing)?\b(?!\s+(attention|heed)\b)"
                r"|buy(s|ing)?|bought|purchas(e|es|ed|ing))\b" ),
    ( "spend",  r"\A(?!" + _PAID_ONLY_NAMED + r").*?\bpaid\b" ),
    # An upgrade with a price, a plan or a product. Only a version number ("to Python 3.12") is safe after "to".
    ( "spend",  r"\bupgrad(e|es|ed|ing)\b[^.?!]{0,40}?"
                r"(\$\s?\d|\u20ac|\b(usd|eur|euros?|dollars?|plan|tier|account|license)\b)" ),
    ( "spend",  r"\bupgrad(e|es|ed|ing)\b[^.?!]{0,40}?\bto\b(?!\s+(\w+\s+)?(v\d+|\d+\.\d+)(\.\d+)*" + _END + r"|\s+(the\s+)?(latest|newest|current|LTS)(\s+(LTS|stable))?(\s+(version|release))?" + _END + r"|\s+(a\s+)?websockets?" + _END + r")" ),
    ( "spend",  r"(?<!\bwebsocket\s)(?<!\bws\s)(?<!\bevent\s)(?<!\btopic\s)(?<!\bqueue\s)(?<!\bgraphql\s)\bsubscriptions?\b" ),
    ( "spend",  r"\bsign(s|ed|ing)?[\s-]?up\b[^.?!]{0,40}?\b(plan|tier|pro|premium|plus)\b" ),
    # Keeping, staying on or renewing a paid plan; "paid" itself is read by the pattern above.
    ( "spend",  r"\b(keep(s|ing)?|kept|(stay|remain)(s|ed|ing)?\s+on|renew(s|ed|ing|al)?)\b[^.?!]{0,30}?"
                r"\b(pro\b" + _PRO_ENDS + r"|(pro|premium|plus|team|business|enterprise|max)\s+(plan|tier|version|account|add-on|membership|seat)s?\b"
                r"(?!\s+(section|chapter|heading)" + _END + r"))" ),
    # A software subscription is free to change, not to renew, extend or take from a vendor.
    ( "spend",  r"\brenew\w*\b[^.?!]{0,60}?\bsubscriptions?\b"
                r"|\bextend\w*\b[^.?!]{0,60}?\bsubscriptions?\b(?!\s+(handlers?|tests?)" + _END + r")"
                r"|\bsubscriptions?\b[^.?!]{0,60}?"
                r"(\brenew\w*|\b(with|from)\s+((the|a|our)\s+)?(vendor|provider|supplier)\b)" ),
    ( "spend",  r"(\bre-?|\b)subscri(be|bes|bed|bing)\b(?!" + _SUBSCRIBE_FEED + r"|\s+(after|on)\s+(a\s+|the\s+)?reconnect(ion|s)?" + _END + r")" ),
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
