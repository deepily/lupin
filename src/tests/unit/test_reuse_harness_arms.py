"""
Unit tests of the four arms: shapes, deny rules, spawning and what their trees leave out.

The older tests of the first pair stay in test_reuse_harness.py. These cover what the four arms add.
"""
import os

import pytest

import cosa.utils.util as cu
from lupin_mcp.reuse_harness import arms
from lupin_mcp.reuse_harness import errors as err
from lupin_mcp.reuse_harness import start_tree


class Probe:
    """A session port that answers a surface unless a deny rule names it, as the CLI does."""

    def probe( self, config, surface ):
        """Answer the call unless the configuration denies it."""
        return arms.DENY_RULES[ surface ] not in config[ "deny_rules" ]


def code_of( call ):
    """Return the code of the HarnessError a call raises."""
    with pytest.raises( err.HarnessError ) as caught: call()
    return caught.value.code


def test_the_four_arms_are_rick_s_with_their_harness_names_and_the_first_pair_is_arms_one_and_two():
    assert arms.ARMS == ( "everything", "nothing", "planning", "team" )
    assert arms.FIRST_PAIR == ( arms.ARM_WITH, arms.ARM_WITHOUT ) == ( "everything", "nothing" )


def test_the_shapes_are_the_table_of_section_13_1_and_the_tools_travel_with_review_or_team():
    table = { arm : ( shape[ "review" ], shape[ "team" ], shape[ "tools" ] ) for arm, shape in arms.SHAPES.items() }
    assert table == { "everything" : ( True, True, True ), "nothing" : ( False, False, False ), "planning" : ( True, False, True ), "team" : ( False, True, True ) }
    assert all( shape[ "tools" ] == ( shape[ "review" ] or shape[ "team" ] ) for shape in arms.SHAPES.values() )


@pytest.mark.parametrize( "arm", arms.ARMS )
def test_every_arm_denies_the_three_helpers_by_name_and_keeps_task_create( arm ):
    rules = arms.deny_rules_of( arm )
    assert rules[ :3 ] == [ "Agent", "Task", "Workflow" ] and "TaskCreate" not in rules


@pytest.mark.parametrize( "arm", [ arms.ARM_EVERYTHING, arms.ARM_PLANNING, arms.ARM_TEAM ] )
def test_an_arm_with_the_tools_denies_only_the_helpers( arm ):
    assert arms.deny_rules_of( arm ) == list( arms.HELPER_RULES + arms.ASK_RULES )


def test_the_arm_without_the_tools_denies_the_surfaces_the_fifth_tool_replay_spawning_and_the_review_and_team_skills():
    rules = arms.deny_rules_of( arms.ARM_NOTHING )
    for rule in ( "mcp__cosa-voice__check_exists", "mcp__cosa-voice__fetch_similar", "mcp__cosa-voice__read_capability", "Skill(reuse-reviewer)",
                  "mcp__cosa-voice__record_search", "mcp__cosa-voice__replay", "mcp__cosa-voice__spawn_sessions",
                  "Skill(plan-review-cascaded)", "Skill(plan-authoring-cascaded)", "Skill(spin-up-swe-team)" ):
        assert rule in rules, rule
    assert len( rules ) == len( set( rules ) ) == 3 + 2 + 4 + 6


def test_only_the_arm_without_the_tools_may_not_spawn():
    configs = { arm : arms.build_session_config( arm, "m" ) for arm in arms.FIRST_PAIR }
    assert ( configs[ arms.ARM_EVERYTHING ][ "may_spawn" ], configs[ arms.ARM_NOTHING ][ "may_spawn" ] ) == ( True, False )


@pytest.mark.parametrize( "arm", [ arms.ARM_PLANNING, arms.ARM_TEAM ] )
def test_arms_three_and_four_have_no_label_yet_so_a_session_config_is_refused_by_name( arm ):
    with pytest.raises( err.HarnessError ) as caught: arms.build_session_config( arm, "m" )
    assert caught.value.code == err.BAD_ARM and repr( arm ) in caught.value.detail and "no label" in caught.value.detail


def test_every_arm_removes_the_records_and_the_experiment_paths_and_spares_the_runner():
    for arm in arms.ARMS:
        start = arms.start_of( arm )
        assert start[ "remove_paths" ][ :len( start_tree.RECORD_PATHS + start_tree.EXPERIMENT_PATHS ) ] == list( start_tree.RECORD_PATHS + start_tree.EXPERIMENT_PATHS )
        assert start[ "start" ][ "spared" ] == list( start_tree.SPARED_PATHS )
        assert start[ "start" ][ "checks" ][ 0 ] == { "search" : list( start_tree.EXPERIMENT_WORDS ), "keep" : list( start_tree.EXPERIMENT_KEEP ) }


def test_the_arms_with_the_tools_leave_out_the_same_and_the_arm_without_them_leaves_out_more():
    everything, nothing = arms.start_of( arms.ARM_EVERYTHING ), arms.start_of( arms.ARM_NOTHING )
    assert arms.start_of( arms.ARM_PLANNING ) == arms.start_of( arms.ARM_TEAM ) == everything
    assert nothing[ "remove_paths" ] == everything[ "remove_paths" ] + list( arms.NO_TOOLS_PATHS )
    assert nothing[ "start" ][ "scrub" ] == everything[ "start" ][ "scrub" ] + list( arms.TOOL_SCRUB )
    assert nothing[ "start" ][ "checks" ][ 1: ] == [ { "search" : list( arms.TOOL_WORDS ), "keep" : list( arms.TOOL_KEEP ) } ] and len( everything[ "start" ][ "checks" ] ) == 1


def test_the_tool_words_are_the_four_tools_the_skill_and_the_outcome_marker():
    assert arms.TOOL_WORDS == ( "check_exists", "fetch_similar", "read_capability", "record_search", "reuse-reviewer", "REUSE-OUTCOME" )
    assert arms.SKILL_PATH in arms.NO_TOOLS_PATHS


def test_only_the_arm_without_the_tools_removes_the_tests_of_the_skill_and_the_plugin():
    names = ( "test_docs_handover_to_reuse_reviewer.py", "test_lupin_reuse_plugin_manifest.py", "test_reuse_reviewer_skill.py",
              "test_claude_md_gate_table.py" )
    paths = [ f"src/tests/unit/{name}" for name in names ]
    tracked = paths + [ "src/tests/unit/test_reuse_outcome.py" ]
    for arm in arms.ARMS:
        start   = arms.start_of( arm )
        removed = start_tree.removed_paths( tracked, start[ "remove_paths" ], start[ "start" ][ "spared" ] )
        assert removed == ( sorted( paths ) if arm == arms.ARM_NOTHING else [] ), arm
    for path in paths: assert os.path.isfile( os.path.join( cu.get_project_root(), path ) ), path


def test_every_arm_removes_the_test_that_reads_a_record():
    path = "src/tests/unit/test_reuse_reviewer_skill_plan_table.py"
    for arm in arms.ARMS:
        start = arms.start_of( arm )
        assert start_tree.removed_paths( [ path ], start[ "remove_paths" ], start[ "start" ][ "spared" ] ) == [ path ], arm
    assert os.path.isfile( os.path.join( cu.get_project_root(), path ) )


def test_start_of_shares_nothing_between_calls():
    first = arms.start_of( arms.ARM_NOTHING )
    first[ "remove_paths" ].append( "x" )
    first[ "start" ][ "checks" ][ 0 ][ "keep" ].append( "x" )
    second = arms.start_of( arms.ARM_NOTHING )
    assert "x" not in second[ "remove_paths" ] and "x" not in second[ "start" ][ "checks" ][ 0 ][ "keep" ]


@pytest.mark.parametrize( "call", [ lambda: arms.start_of( "with" ), lambda: arms.deny_rules_of( "with" ), lambda: arms.check_arm( "both" ) ] )
def test_an_unknown_arm_is_refused_everywhere( call ):
    assert code_of( call ) == err.BAD_ARM


@pytest.mark.parametrize( "arm", [ arms.ARM_PLANNING, arms.ARM_TEAM ] )
def test_verify_arm_expects_every_surface_in_arms_three_and_four( arm ):
    config = { "deny_rules" : arms.deny_rules_of( arm ) }
    assert arms.verify_arm( arm, config, Probe() ) == { surface : True for surface in arms.SURFACES }
    config[ "deny_rules" ].append( arms.DENY_RULES[ arms.SURFACE_CHECK_EXISTS ] )
    with pytest.raises( err.HarnessError ) as caught: arms.verify_arm( arm, config, Probe() )
    assert caught.value.code == err.SURFACE_MISSING and repr( arm ) in caught.value.detail and "check_exists" in caught.value.detail


@pytest.mark.parametrize( "arm", arms.ARMS )
def test_every_arm_denies_the_two_ask_paths_the_answer_sheet_cannot_answer( arm ):
    rules = arms.deny_rules_of( arm )
    assert "mcp__cosa-voice__ask_open_ended_batch" in rules and "AskUserQuestion" in rules
    assert "mcp__cosa-voice__ask_yes_no" not in rules and "mcp__cosa-voice__converse" not in rules
