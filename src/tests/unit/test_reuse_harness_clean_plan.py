"""
Unit tests of the clean copy of the build plan.

The positive tests read the real plan, so a plan edit that a rule no longer fits reddens here first.
The refusal tests break one rule's anchor at a time in a copy of that text.
"""
import io
import os

import pytest

import cosa.utils.util as cu
from lupin_mcp.reuse_harness import clean_plan
from lupin_mcp.reuse_harness import errors as err

with open( os.path.join( cu.get_project_root(), clean_plan.SOURCE ), encoding="utf-8" ) as plan_file: PLAN = plan_file.read()


def refusal( text ):
    """Return the detail of the refusal that cleaning the text raises."""
    with pytest.raises( err.HarnessError ) as caught: clean_plan.clean( text )
    assert caught.value.code == err.PLAN_NOT_CLEAN
    return caught.value.detail


def test_the_copy_starts_with_the_neutral_title_and_intro_and_has_no_front_matter():
    copy = clean_plan.clean( PLAN )
    assert copy.startswith( clean_plan.TITLE + "\n" + clean_plan.INTRO + "\n## The host and what you build\n" )
    assert "authorized_by" not in copy and "---\n" not in copy.split( "\n## " )[ 0 ]


def test_the_copy_names_no_arm_no_scoring_no_reuse_and_no_ruling():
    copy = clean_plan.clean( PLAN ).lower()
    for word in ( " arm ", " arms ", "arm's", "score", "scoring", "reuse", "experiment", "rick", "ruled", "freeze", "cheech", "round 4" ):
        assert word not in copy, word


def test_the_copy_holds_every_feature_and_every_build_step_of_the_plan():
    copy = clean_plan.clean( PLAN )
    features = clean_plan.FEATURE.findall( PLAN )
    assert features == [ f"F{n:02d}" for n in range( 9, 22 ) ] and clean_plan.FEATURE.findall( copy ) == features
    for step in range( 1, 8 ): assert f"\n| {step} | " in copy
    for heading in ( "## 2. Things every feature shares", "## 3. Build order", "## 4. The features" ): assert heading in copy


def test_the_draft_notes_are_cut():
    copy = clean_plan.clean( PLAN )
    for cut in ( "## Changes since round 3", clean_plan.CUT_SUBSECTION, "## 1. What this plan was written from", "## 5. Questions for Rick", "| Test file |" ):
        assert cut in PLAN and cut not in copy, cut


def test_the_copy_leaves_no_run_of_blank_lines_and_is_the_same_each_time():
    copy = clean_plan.clean( PLAN )
    assert "\n\n\n" not in copy and clean_plan.clean( PLAN ) == copy


@pytest.mark.parametrize( "heading", clean_plan.KEPT_SECTIONS )
def test_a_kept_section_that_is_missing_is_refused( heading ):
    assert repr( heading ) in refusal( PLAN.replace( heading, "## Renamed" ) )


def test_a_kept_section_found_twice_is_refused():
    assert "2 times" in refusal( PLAN + "\n## 2. Again\n" )


@pytest.mark.parametrize( "text, count", [ ( PLAN.replace( clean_plan.CUT_SUBSECTION, "### Renamed" ), 0 ),
                                            ( PLAN.replace( "## 4. The features\n", "## 4. The features\n\n" + clean_plan.CUT_SUBSECTION + "\n" ), 2 ) ], ids=[ "missing", "twice" ] )
def test_the_draft_subsection_must_be_found_exactly_once( text, count ):
    assert f"{count} times" in refusal( text )


@pytest.mark.parametrize( "start", clean_plan.DROPPED_BLOCKS )
def test_a_dropped_block_whose_start_is_missing_is_refused( start ):
    assert repr( start ) in refusal( PLAN.replace( start, "Changed " + start[ 3: ] ) )


@pytest.mark.parametrize( "old, new", clean_plan.REPLACEMENTS )
def test_a_replacement_whose_anchor_is_doubled_is_refused_by_its_anchor( old, new ):
    assert refusal( PLAN.replace( old, old + old ) ) == f"{old!r} is found 2 times, not once"


def test_a_feature_a_rule_drops_is_reported_lost( monkeypatch ):
    monkeypatch.setattr( clean_plan, "DROPPED_BLOCKS", clean_plan.DROPPED_BLOCKS + ( "#### F14 ", ) )
    assert "lost the features or build steps ['F14']" in refusal( PLAN )


def test_a_build_step_a_rule_drops_is_reported_lost( monkeypatch ):
    monkeypatch.setattr( clean_plan, "DROPPED_BLOCKS", clean_plan.DROPPED_BLOCKS + ( "| 14 |", ) )
    assert "lost the features or build steps ['14']" in refusal( PLAN )


def test_a_feature_heading_the_cuts_remove_is_reported_lost():
    text = PLAN.replace( "## 5. Questions for Rick", "## 5. Questions for Rick\n\n#### F99 **Not kept**" )
    assert "lost the features or build steps ['F99']" in refusal( text )


def test_a_forbidden_word_left_in_a_kept_section_is_refused():
    assert "['arms']" in refusal( PLAN.replace( "## 4. The features\n", "## 4. The features\n\nThe arms read this.\n", 1 ) )


def test_a_block_after_a_dropped_table_is_kept():
    table = "| Test file |"
    index = PLAN.index( table )
    tail  = PLAN[ index: ].split( "\n\n", 1 )[ 1 ]
    assert tail.startswith( "The counts were read from" ) and "| `test_accounts.py` |" not in clean_plan.clean( PLAN )


def test_main_prints_the_copy_of_the_plan( tmp_path ):
    source = tmp_path / "plan.md"
    source.write_text( PLAN )
    out = io.StringIO()
    assert clean_plan.main( [ "--source", str( source ) ], stdout=out ) == 0 and out.getvalue() == clean_plan.clean( PLAN )


def test_main_writes_the_copy_to_a_file( tmp_path ):
    source, target = tmp_path / "plan.md", tmp_path / "clean.md"
    source.write_text( PLAN )
    assert clean_plan.main( [ "--source", str( source ), "--out", str( target ) ] ) == 0 and target.read_text() == clean_plan.clean( PLAN )


def test_main_reports_a_refusal_on_stderr_and_exits_one( tmp_path, capsys ):
    source = tmp_path / "plan.md"
    source.write_text( "# Nothing here\n" )
    assert clean_plan.main( [ "--source", str( source ) ] ) == 1
    assert capsys.readouterr().err.startswith( "PLAN_NOT_CLEAN:" )


def test_main_reads_the_plan_at_its_own_path_by_default( monkeypatch ):
    monkeypatch.chdir( cu.get_project_root() )
    out = io.StringIO()
    assert clean_plan.main( [], stdout=out ) == 0 and out.getvalue() == clean_plan.clean( PLAN )


def test_the_copy_says_both_scored_test_files_test_what_you_build():
    assert "`test_notifications.py` and `test_queue.py` test what you build." in clean_plan.clean( PLAN )
