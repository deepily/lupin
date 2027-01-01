"""
The crew arm's copy of planning-is-prompting, without what it says about the reuse tools.

The review workflow files tell a seat to run the reuse tools, which that arm denies. The seat reads them through
PLANNING_IS_PROMPTING_ROOT, so the arm gets a copy in its own run folder and the other arms read the originals.
A markdown block scrub would also take the role charters, which are one long paragraph each. So only the sentences
that name a tool go, and inside a code block or a table only the lines that name one.
"""
import re
import shutil
from pathlib import Path

from lupin_mcp.reuse_harness import arms, start_tree

# The tools' names, and the phrases that only make sense with them.
WORDS    = arms.TOOL_SCRUB + ( "reuse tool", "outcome line", "receipt id", "search id", "REUSE NOT CHECKED", "`replay`", "`RULING`" )
# Put where sentences were taken out of a paragraph that stays, so the instruction to look first is not lost with them.
INSTEAD  = "Look for an existing function that does the same job before writing a new one, and merge duplicates."
FENCE    = "```"
MARKER   = re.compile( r"\s*(?:(?:[-*+>]|#+|\d+[.)])\s+)?" )
SENTENCE = re.compile( r"[.!?][\"')*]*\s+(?=[A-Z*`\"(\[])" )
SKIPPED  = ( ".git", ".venv", "node_modules", "io" )    # repository data, installed packages and scratch, which no seat is sent to

PLAN_CHECK = """## 4. Pre-pass: REUSE Detection

Run this before Pass 1. For each new thing the plan proposes (helper, route, schema, fixture or anything else), search
the code for something that already does the job, and read what you find. Do not skip the search: missing an existing
helper is the most common silent failure of a plan. Then write one row for each new thing:

| New thing | Code read (file:line) | Verdict |

The verdict is reuse-as-is, extend-existing or genuinely-new. Rule genuinely-new only after reading, and name the difference.

"""
REVIEWER_CHECK = """### Usability/Reuse Rubric (maps to `/plan-review` REUSE pre-pass)

For each new thing your section proposes, search the code for something that already does the job, read what you find,
and check the author's verdict as in `/plan-review` section 4. Write one row for each new thing:

| New thing | Code read (file:line) | Verdict: reuse-as-is, extend-existing or genuinely-new | What to change in the plan |

A new thing with no code read is not reviewed.

"""
# Sections built around the lookup, which taking sentences out would leave unreadable: ( first heading, next heading, text instead ).
SECTIONS = {
    "workflow/plan-review.md"                  : [ ( "## 4. Pre-pass", "## 5.", PLAN_CHECK ) ],
    "workflow/plan-review-cascaded-personas.md" : [ ( "### Usability/Reuse Rubric", "## Persona 4", REVIEWER_CHECK ) ],
    "workflow/plan-review-cascaded.md"         : [ ( "### 6.6 Reuse could not", "## Step 7", "" ) ],
    "workflow/swe-team-roles.md"               : [ ( "## Counter-reviewer", "## Version history", "" ) ]
}


def sentences( text ):
    """
    Split one paragraph at its sentence ends.

    Ensures:
        - joining the parts gives the text back exactly
        - no split falls inside parentheses or a backquoted span
    """
    found, last = [ ], 0
    for end in SENTENCE.finditer( text ):
        head = text[ :end.end() ]
        if head.count( "(" ) > head.count( ")" ) or head.count( "`" ) % 2: continue
        found.append( text[ last:end.end() ] )
        last = end.end()
    return found + [ text[ last: ] ]


def without_sentences( block ):
    """
    Return one markdown block without the sentences that name a tool.

    Ensures:
        - a block that names none is returned unchanged
        - a table row that names one is dropped whole, as is a block with no other sentence
        - otherwise the block keeps its list marker and its other sentences, with the plain instruction where the first one went
    """
    if not start_tree.names_any( block, WORDS ): return block
    if block.lstrip().startswith( "|" ): return ""
    marker = MARKER.match( block ).group()
    parts  = sentences( block[ len( marker ): ] )
    kept   = [ part for part in parts if not start_tree.names_any( part, WORDS ) ]
    if not kept: return ""
    first = next( i for i, part in enumerate( parts ) if start_tree.names_any( part, WORDS ) )
    kept.insert( first, INSTEAD + " " )
    return marker + "".join( kept ).rstrip() + "\n"


def without_tools( text ):
    """
    Return a markdown file's text with nothing in it that names a reuse tool.

    Ensures:
        - inside a code block only the naming lines are dropped, so every fence stays paired
        - outside one, each block goes through without_sentences
    """
    out, prose, fenced = [ ], [ ], False
    for line in text.splitlines( keepends=True ):
        opens = line.lstrip().startswith( FENCE )
        if fenced or opens:
            out += [ without_sentences( block ) for block in start_tree.blocks( "".join( prose ) ) ]
            prose  = [ ]
            if not start_tree.names_any( line, WORDS ): out.append( line )
            fenced = fenced != opens
        else:
            prose.append( line )
    return "".join( out + [ without_sentences( block ) for block in start_tree.blocks( "".join( prose ) ) ] )


def copy( source, target ):
    """
    Write the crew arm's copy of source at target, replacing whatever was there.

    Requires:
        - source is the planning-is-prompting folder

    Ensures:
        - markdown files have their listed sections replaced, and are then rewritten by without_tools
        - a Python file is copied as it is, as the start tree keeps code; any other file that names a tool is left out
        - links and anything under one of the skipped folders are left out

    Raises:
        - ValueError if a file with a listed section no longer has both of its headings
    """
    source, target = Path( source ), Path( target )
    if target.exists(): shutil.rmtree( target )
    for path in sorted( source.rglob( "*" ) ):
        relative = path.relative_to( source )
        if set( SKIPPED ) & set( relative.parts ) or path.is_symlink() or not path.is_file(): continue
        data = path.read_bytes()
        if path.suffix == start_tree.MARKDOWN:
            text = data.decode( "utf-8", "replace" )
            for first, following, instead in SECTIONS.get( relative.as_posix(), [ ] ):
                found = re.compile( rf"^{re.escape( first )}.*?(?=^{re.escape( following )})", re.MULTILINE | re.DOTALL )
                text, count = found.subn( lambda _ : instead, text )
                if count != 1: raise ValueError( f"{relative.as_posix()} no longer has one section from {first!r} to {following!r}" )
            data = without_tools( text ).encode( "utf-8" )
        elif path.suffix != ".py" and start_tree.names_any( data.decode( "utf-8", "replace" ), WORDS ): continue
        made = target / relative
        made.parent.mkdir( parents=True, exist_ok=True )
        made.write_bytes( data )
        shutil.copymode( path, made )
