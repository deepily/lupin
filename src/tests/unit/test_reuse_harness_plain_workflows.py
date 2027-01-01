"""Tests for the crew arm's copy of the workflow files."""
import os
import re
from pathlib import Path

import pytest

from lupin_mcp.reuse_harness import arms, plain_workflows, session, start_tree
from lupin_mcp.reuse_harness import seat_fleet

CHARTER = ( "3. **Gates** — Build to spec. Before writing, run `check_exists( need, language )` and then `record_search`. "
            "Your work is not done until it is green.\n" )


def test_a_charter_keeps_its_other_sentences_and_gains_the_plain_instruction():
    out = plain_workflows.without_tools( CHARTER )
    assert out == f"3. **Gates** — Build to spec. {plain_workflows.INSTEAD} Your work is not done until it is green.\n"


def test_a_block_that_only_names_the_tools_and_a_naming_table_row_are_dropped():
    text = "# Reuse\n\n- Run `check_exists` first.\n\n| a | `fetch_similar` |\n| b | c |\n"
    assert plain_workflows.without_tools( text ) == "# Reuse\n\n\n| b | c |\n"


def test_inside_a_code_block_only_the_naming_lines_go_and_the_fence_stays_paired():
    text = "Before.\n```text\nREUSE-OUTCOME <id>\nplain\n```\nAfter.\n"
    assert plain_workflows.without_tools( text ) == "Before.\n```text\nplain\n```\nAfter.\n"


def test_a_sentence_end_inside_parentheses_or_backquotes_does_not_split():
    text = "Use it (see a. B) and `x. Y` here. Then stop."
    assert plain_workflows.sentences( text ) == [ "Use it (see a. B) and `x. Y` here. ", "Then stop." ]


def made( root ):
    """A small stand-in for planning-is-prompting, with one of each kind of file."""
    for name, text in { "workflow/roles.md" : CHARTER, "workflow/lock.py" : "TOOL = 'check_exists'\n", "workflow/scene.json" : '"check_exists"',
                        "workflow/ok.json" : "{}", "io/old.md" : "x\n", ".git/HEAD" : "ref\n" }.items():
        path = root / name
        path.parent.mkdir( parents=True, exist_ok=True )
        path.write_text( text )
    ( root / "link.md" ).symlink_to( root / "workflow" / "roles.md" )
    return root


def test_the_copy_cleans_markdown_keeps_code_and_leaves_out_the_rest( tmp_path ):
    source, target = made( tmp_path / "pip" ), tmp_path / "copy"
    ( target / "stale.md" ).parent.mkdir()
    ( target / "stale.md" ).write_text( "check_exists\n" )
    plain_workflows.copy( source, target )
    assert sorted( p.relative_to( target ).as_posix() for p in target.rglob( "*" ) if p.is_file() ) == [ "workflow/lock.py", "workflow/ok.json", "workflow/roles.md" ]
    assert not start_tree.names_any( ( target / "workflow/roles.md" ).read_text(), plain_workflows.WORDS )
    assert ( source / "workflow/roles.md" ).read_text() == CHARTER


def test_a_listed_section_is_replaced_whole_and_a_missing_heading_stops_the_copy( tmp_path ):
    page = tmp_path / "pip" / "workflow" / "plan-review.md"
    page.parent.mkdir( parents=True )
    page.write_text( "# P\n\n## 4. Pre-pass: REUSE\n\nRun `check_exists`, then cite the lookup.\n\n## 5. Pass 1\n\nKept.\n" )
    plain_workflows.copy( tmp_path / "pip", tmp_path / "copy" )
    assert ( tmp_path / "copy" / "workflow" / "plan-review.md" ).read_text() == f"# P\n\n{plain_workflows.PLAN_CHECK}## 5. Pass 1\n\nKept.\n"
    page.write_text( "# P\n\n## 4. Pre-pass: REUSE\n\nNo end.\n" )
    with pytest.raises( ValueError, match="no longer has one section" ): plain_workflows.copy( tmp_path / "pip", tmp_path / "copy" )


def profile( arm ):
    return { "deny_rules" : arms.deny_rules_of( arm ), "may_spawn" : arms.SHAPES[ arm ][ "team" ] }


@pytest.mark.parametrize( "arm", arms.ARMS )
def test_only_the_crew_arm_is_pointed_at_the_copy( tmp_path, monkeypatch, arm ):
    monkeypatch.setattr( seat_fleet, "PIP_ROOT", str( made( tmp_path / "pip" ) ) )
    monkeypatch.setitem( seat_fleet.ENVIRONMENT, "PLANNING_IS_PROMPTING_ROOT", seat_fleet.PIP_ROOT )
    found = seat_fleet.seat_environment( profile( arm ), tmp_path / "run" / "tree" )
    wanted = str( tmp_path / "run" / "planning-is-prompting" ) if arm == arms.ARM_CREW else seat_fleet.PIP_ROOT
    assert found == { "PATH" : seat_fleet.ENVIRONMENT[ "PATH" ], "PLANNING_IS_PROMPTING_ROOT" : wanted }


def test_no_text_a_crew_seat_is_pointed_to_names_a_reuse_tool( tmp_path ):
    """The brief and final review, then every markdown file of the workflow folder the crew gets."""
    assert not start_tree.names_any( session.BRIEFS[ arms.ARM_CREW ] + session.FINAL_REVIEWS[ arms.ARM_CREW ], arms.TOOL_WORDS )
    source = os.environ.get( "PLANNING_IS_PROMPTING_ROOT" )
    if not source or not Path( source, "workflow" ).is_dir(): pytest.skip( "no planning-is-prompting folder here" )
    plain_workflows.copy( source, tmp_path / "copy" )
    found = list( ( tmp_path / "copy" ).rglob( "*.md" ) )
    assert found
    assert [ p.name for p in found if start_tree.names_any( p.read_text(), arms.TOOL_WORDS ) ] == [ ]
    asks   = re.compile( r"lookup|receipt id|RULING |SEARCHED |shortlist|WROTE_NEW|unindexed|[Cc]ounter-reviewer brief" )
    read   = [ *( tmp_path / "copy" / "workflow" ).glob( "plan-*.md" ), tmp_path / "copy" / "workflow" / "swe-team-roles.md" ]
    assert [ ( p.name, hit.group() ) for p in read for hit in [ asks.search( p.read_text() ) ] if hit ] == [ ]
