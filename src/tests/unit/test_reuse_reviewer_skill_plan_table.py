"""
Pins the reuse-reviewer skill's verdict table to the plan it came from.

The plan is a record. A run's start tree leaves records out, so this test has a file of its own that every arm removes.
"""
import pathlib

import cosa.utils.util as cu

ROOT  = pathlib.Path( cu.get_project_root() )
SKILL = ROOT / ".claude" / "skills" / "reuse-reviewer" / "SKILL.md"
PLAN  = ROOT / "src/rnd/v0.2.2/2026.09.30-wiki-and-jev-for-code-reuse-review/2026.09.30-reuse-review-implementation-plan.md"


def _table( text ):
    """Ensures: returns the lines of the verdict-vocabulary table, header row to the last row."""
    lines = text.splitlines()
    start = next( i for i, l in enumerate( lines ) if l.startswith( "| `check_exists` verdict" ) )
    out   = []
    for l in lines[ start: ]:
        if not l.startswith( "|" ): break
        out.append( l )
    return out




def _cells( line ):
    """Return the cells of a table line, stripped of backticks and spaces."""
    return [ c.replace( "`", "" ).strip() for c in line.strip().strip( "|" ).split( "|" ) ]


def test_skill_carries_the_plan_table_without_the_retired_new_row():
    plan_rows = [ _cells( l ) for l in _table( PLAN.read_text( encoding="utf-8" ) ) ]
    skill     = [ _cells( l ) for l in SKILL.read_text( encoding="utf-8" ).splitlines() if l.startswith( "|" ) ]
    assert len( plan_rows ) == 6                                   # header, rule, four verdicts
    third = plan_rows[ 4 ]                                         # the old plan's NEW row: Rick's ruling D1 retired it from the checker's verdicts
    assert third[ 0 ] == "NEW" and third[ 1 ] == "genuinely-new"
    for row in plan_rows[ :4 ] + plan_rows[ 5: ]: assert row in skill
    assert not [ row for row in skill if row[ 0 ] == "NEW" ]       # the skill no longer lists NEW as a verdict
    text = SKILL.read_text( encoding="utf-8" ).splitlines()
    head = next( i for i, l in enumerate( text ) if l.startswith( "| `check_exists` verdict" ) )
    assert sum( 1 for l in text[ :head ] if l.startswith( "```" ) ) % 2 == 0     # an even number of fences above it: the table is outside every code block
    body = SKILL.read_text( encoding="utf-8" )
    assert "genuinely-new" not in body and "&#" not in body
    assert "`NO_MATCH`" in body and "no longer returns `NEW`" in body
