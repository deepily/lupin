"""
The clean copy of the build plan that a run's tree carries in place of the draft.

Cheech ruled on 12 December 2026 that each run reads a clean copy (the build plan's section 5, points 2 and 3).
The copy has no front matter, no draft notes and no word about what is being studied.
It sits at a path that does not name the study.
The copy is made from the plan's text by the rules below, so it can be made again from the frozen text.

Every rule must find its anchor exactly once. A plan that has changed so a rule no longer fits is refused, naming the rule.
So whoever makes the copy fixes the rule, and never gets a copy that quietly kept a sentence.

Run it to see the copy of the plan as it stands:

    python -m lupin_mcp.reuse_harness.clean_plan [--source PATH] [--out PATH]
"""
import argparse
import re
import sys

from lupin_mcp.reuse_harness import errors as err
from lupin_mcp.reuse_harness.start_tree import blocks

SOURCE     = "src/rnd/v0.2.2/2026.09.30-wiki-and-jev-for-code-reuse-review/2026.12.08-experiment-build-task-generic-plan-round-1.md"
CLEAN_PATH = "src/docs/notifications-client-build-plan.md"

TITLE      = "# Build plan: the Claude Code Notifications page\n"
INTRO      = ( "*For each feature this plan says what the user sees and does and which server endpoint the client calls. "
               "It says nothing about modules, files or code layout.*\n" )

# The sections a run reads, by heading. Everything else is a note about writing the plan.
KEPT_SECTIONS = ( "## The host and what each arm builds", "## 2. ", "## 3. ", "## 4. " )
BUILD_ORDER   = "## 3. "
CUT_SUBSECTION = "### Before the freeze"

# Blocks dropped whole, by the text they start with: the tests' split by scoring, and notes on how the plan was written.
# An entry that starts a table row drops the rows of the same table after it too.
TABLE_ROW      = "|"
DROPPED_BLOCKS = (
    "**Which tests belong to whom.**",
    "| Test file |",
    "The counts were read from",
    "**How a run is scored**",
    "Round 2 made two proposals",
    "*The F06 test.*",
)

# Exact replacements, each found exactly once after the cuts.
REPLACEMENTS = (
    ( "## The host and what each arm builds", "## The host and what you build" ),
    ( "given to every arm as they are", "given as they are" ),
    ( "No arm builds, changes or is measured on any of it.", "You do not build or change any of it.\n\n"
      "**The tests.** `test_accounts.py` and `test_session.py` test the host and must keep passing. `test_notifications.py` and `test_queue.py` test what you build." ),
    ( "**What each arm builds.**", "**What you build.**" ),
    ( "so no arm builds the button. Rick ruled on 12 December that an arm's part of F08 is the rule on its own page:",
      "so you do not build it. Your part of F08 is the rule on the notifications page:" ),
    ( "The host is there before an arm starts,", "The host is there before you start," ),
    ( "The feature list holds the wording of each host page. This table says only what", "This table says what" ),
    ( "### The arms: the notifications-page part of F05 and F08", "### Your part of F05 and F08" ),
    ( "(F05, moved from `test_session.py`)", "(F05)" ),
    ( "(F08, new in round 3)", "(F08)" ),
    ( " (section 5, point 1)", "" ),
    ( "### The arms: Claude Code Notifications", "### Claude Code Notifications" ),
    ( ", as the feature list rules", "" ),
    ( "*Only real answers, as ruled on 9 December.*", "*Only real answers.*" ),
    ( "so this is also the arm's part of F08", "so this is also your part of F08" ),
)

# Words the copy must not hold, case ignored: the arms, the scoring, the tools, the study, its rounds and its rulings.
FORBIDDEN = re.compile( r"\barms?\b|scor|reuse|experiment|\bround\b|\brick\b|\bruled\b|\brulings?\b|freeze|frozen|cheech|proposal", re.IGNORECASE )
FEATURE   = re.compile( r"^#### (F\d\d) ", re.MULTILINE )
STEP_ROW  = re.compile( r"^\| (\d+) \| .+\|$", re.MULTILINE )


def sections( text ):
    """
    Split the plan into its level-two sections.

    Ensures:
        - returns [ ( heading line, whole section text ) ], the text before the first heading under the heading ""
    """
    found = [ [ "", [] ] ]
    for line in text.splitlines( keepends=True ):
        if line.startswith( "## " ): found.append( [ line.rstrip( "\n" ), [] ] )
        found[ -1 ][ 1 ].append( line )
    return [ ( heading, "".join( lines ) ) for heading, lines in found ]


def refuse( detail ):
    """Raise the refusal of a copy that cannot be made by the rules."""
    raise err.HarnessError( err.PLAN_NOT_CLEAN, detail )


def keep_sections( text ):
    """
    Return the kept sections, in order, without the draft subsection.

    Raises:
        - HarnessError PLAN_NOT_CLEAN when a kept heading or the draft subsection is not found exactly once
    """
    found = sections( text )
    for start in KEPT_SECTIONS:
        count = sum( heading.startswith( start ) for heading, _ in found )
        if count != 1: refuse( f"the section {start!r} is found {count} times, not once" )
    kept = "".join( body for heading, body in found if heading.startswith( KEPT_SECTIONS ) )
    if kept.count( CUT_SUBSECTION ) != 1: refuse( f"{CUT_SUBSECTION!r} is found {kept.count( CUT_SUBSECTION )} times, not once" )
    before, after = kept.split( CUT_SUBSECTION, 1 )
    return before + after[ after.index( "\n## " ) + 1: ]


def drop_blocks( text ):
    """
    Drop each block a listed start opens, and the later rows of a table whose row it opens.

    Raises:
        - HarnessError PLAN_NOT_CLEAN for an entry that starts no block or more than one
    """
    parts = blocks( text )
    for start in DROPPED_BLOCKS:
        count = sum( part.startswith( start ) for part in parts )
        if count != 1: refuse( f"the block starting {start!r} is found {count} times, not once" )
    kept, in_table = [], False
    for part in parts:
        in_table = part.startswith( DROPPED_BLOCKS ) or ( in_table and part.startswith( TABLE_ROW ) )
        if not in_table: kept.append( part )
    return "".join( kept )


def replace_all( text ):
    """Apply every replacement; refuse one whose anchor is not found exactly once."""
    for old, new in REPLACEMENTS:
        if text.count( old ) != 1: refuse( f"{old!r} is found {text.count( old )} times, not once" )
        text = text.replace( old, new )
    return text


def clean( text ):
    """
    Make the clean copy of the plan.

    Requires:
        - text is the build plan, front matter included

    Ensures:
        - returns the title, the intro, then the kept sections with the draft subsection, the dropped blocks and the replacements applied
        - no run of more than one blank line is left where blocks were dropped
        - the copy names every feature heading of the text and every step row of its build order, and none of the forbidden words

    Raises:
        - HarnessError PLAN_NOT_CLEAN naming the rule that did not fit, a feature or step the copy lost, or a forbidden word it kept
    """
    body  = replace_all( drop_blocks( keep_sections( text ) ) )
    copy  = TITLE + "\n" + INTRO + "\n" + re.sub( r"\n{3,}", "\n\n", body )
    steps = "".join( section for heading, section in sections( text ) if heading.startswith( BUILD_ORDER ) )
    lost  = sorted( set( FEATURE.findall( text ) ) - set( FEATURE.findall( copy ) ) ) + sorted( set( STEP_ROW.findall( steps ) ) - set( STEP_ROW.findall( copy ) ) )
    if lost: refuse( f"the copy lost the features or build steps {lost}" )
    words = sorted( { match.lower() for match in FORBIDDEN.findall( copy ) } )
    if words: refuse( f"the copy still holds {words}" )
    return copy


def main( argv=None, stdout=sys.stdout ):
    """
    Print or write the clean copy of the plan.

    Ensures:
        - reads --source, by default the plan's path; writes the copy to --out, or prints it when --out is not given
        - returns 0; a refusal prints its reason on stderr and returns 1
    """
    parser = argparse.ArgumentParser( description="Make the clean copy of the build plan." )
    parser.add_argument( "--source", default=SOURCE )
    parser.add_argument( "--out" )
    args = parser.parse_args( argv )
    with open( args.source, encoding="utf-8" ) as f: text = f.read()
    try:
        copy = clean( text )
    except err.HarnessError as error:
        print( error, file=sys.stderr )
        return 1
    if args.out is None:
        stdout.write( copy )
        return 0
    with open( args.out, "w", encoding="utf-8" ) as f: f.write( copy )
    return 0


if __name__ == "__main__":  # pragma: no cover - the entry point only calls main, which the tests call directly
    sys.exit( main() )
