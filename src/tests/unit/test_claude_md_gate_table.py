"""
CLAUDE.md's numbered gate table names every suite the code runs.

A run's arm without the reuse tools leaves this file out.
That arm's tree has no row for the reuse gate.
"""
from pathlib import Path

import cosa.utils.util as cu
from cosa.agents.test_suite.job import ALL_SUITE_COMPONENTS


# Rows of that table that are not suites. Each is named with its reason, so a new unexplained row fails.
_NON_SUITE_GATE_ROWS = {
    "serial bridge guard": (
        "a whole-directory contact check, not a submittable suite: it has no SUITE_SCRIPTS "
        "entry, cannot be submitted to :7999 as a test type, and the concurrent unit run "
        "deselects it on purpose. It is a merge gate without being a suite."
    ),
}


def test_claude_md_numbered_gate_table_carries_every_suite():
    """
    CLAUDE.md's numbered gate table names every suite the code runs.

    The merge pyramid is also a marker comment, and another test checks the marker.
    This table is a second list, and a suite can be missing from it while the marker is right.
    The expectation comes from ALL_SUITE_COMPONENTS, so this test keeps no second list of its own.

    Requires:
        - CLAUDE.md carries a `| # | gate | venue |` table under its PR merge requirements

    Ensures:
        - the table's numbering runs from 1 with no gap or repeat
        - every suite of ALL_SUITE_COMPONENTS is named in a row
        - the row count is the suites plus the named rows that are not suites
    """
    claude_md = ( Path( cu.get_project_root() ) / "CLAUDE.md" ).read_text( encoding="utf-8" )

    header = claude_md.find( "| # | gate | venue |" )
    assert header != -1, (
        "CLAUDE.md carries no `| # | gate | venue |` table — the numbered merge pyramid "
        "became unparseable, so this drift check cannot run. It lives under "
        "§ PR merge requirements, beneath the merge-pyramid-suites marker."
    )

    rows = []
    for line in claude_md[ header : ].splitlines()[ 2 : ]:   # skip header + |---| separator
        if not line.startswith( "|" ): break
        cells = [ c.strip() for c in line.strip( "|" ).split( "|" ) ]
        if len( cells ) < 2 or not cells[ 0 ].isdigit(): break
        rows.append( ( int( cells[ 0 ] ), cells[ 1 ].lower() ) )

    assert rows, "the numbered gate table parsed to zero rows — check its formatting"

    # 1. Contiguous numbering. Catches a renumber that skipped or repeated an index.
    assert [ n for n, _ in rows ] == list( range( 1, len( rows ) + 1 ) ), (
        f"the gate table's numbering is {[ n for n, _ in rows ]}, which is not 1..{len( rows )}. "
        f"Renumber the rows — a reader following a gap will skip a gate."
    )

    # 2. Membership, DERIVED from the code's own list. This is the assertion that would
    #    have caught 2026-09-09: typecheck was in ALL_SUITE_COMPONENTS and in no row.
    table_text = " ".join( text for _, text in rows )
    missing    = [ s for s in ALL_SUITE_COMPONENTS if s.lower() not in table_text ]
    assert missing == [ ], (
        f"these suites run in the merge pyramid but appear in NO row of CLAUDE.md's numbered "
        f"gate table: {missing}. A gate absent from the table a human reads is a gate nobody "
        f"runs, which is indistinguishable from a gate that passed. Add a row and renumber."
    )

    # 3. Width, so an unexplained EXTRA row fails too. Anything in the table that is not a
    #    suite must be named in _NON_SUITE_GATE_ROWS with the reason it belongs.
    expected_rows = len( ALL_SUITE_COMPONENTS ) + len( _NON_SUITE_GATE_ROWS )
    assert len( rows ) == expected_rows, (
        f"the gate table has {len( rows )} rows; {len( ALL_SUITE_COMPONENTS )} suites plus "
        f"{len( _NON_SUITE_GATE_ROWS )} named non-suite rows makes {expected_rows}.\n"
        f"  · a row SHORT means a suite is undocumented — add it and renumber.\n"
        f"  · a row LONG means a gate was added that is not a submittable suite. Name it in "
        f"_NON_SUITE_GATE_ROWS with WHY it is a gate without being a suite, rather than "
        f"loosening this count."
    )

    for name, why in _NON_SUITE_GATE_ROWS.items():
        assert name in table_text, (
            f"'{name}' is listed in _NON_SUITE_GATE_ROWS as a non-suite merge gate ({why}), "
            f"but no longer appears in the table. If it was retired, drop it from that dict "
            f"in the same commit — a stale exemption inflates the expected row count and "
            f"would then hide a genuinely missing suite."
        )
