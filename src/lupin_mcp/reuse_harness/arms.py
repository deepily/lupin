"""
The arm switch: what each of the five arms may reach, and what its tree leaves out.

Rick fixed four arms on 12 December 2026 (section 13.1). The reuse tools travel with the plan review and with the team.

- everything has the plan review, the build team and the tools.
- nothing has none of the three.
- planning has the plan review and the tools.
- team has the build team and the tools.

Rick added a fifth on 1 January 2027, so that the tools can be told apart from the crew.

- crew has the plan review and the build team, without the tools.

The session configuration is built from one base.
So the only keys that move between arms are the ones this module names.
Every arm is denied the in-session helpers Agent, Task and Workflow, by name (Cheech, 12 December, section 13.4).
An arm without the tools is also denied record_search and replay.
The arm with no crew is denied spawning and the review and team skills too.
The tree of an arm without the tools loses the skill, the plugin and every page that names a tool.
The switch is proven by asking a session port to call each surface under the configuration, never by reading the configuration back.
"""
import copy

from cosa.repo.duplicate_check import frozen
from lupin_mcp.reuse_harness import errors as err
from lupin_mcp.reuse_harness import start_tree

ARM_EVERYTHING = "everything"
ARM_NOTHING    = "nothing"
ARM_PLANNING   = "planning"
ARM_TEAM       = "team"
ARM_CREW       = "crew"
ARMS           = ( ARM_EVERYTHING, ARM_NOTHING, ARM_PLANNING, ARM_TEAM, ARM_CREW )
FIRST_PAIR     = ( ARM_EVERYTHING, ARM_NOTHING )

# The first pair under the names run.py still uses: the arm with the reuse tools and the arm without them.
ARM_WITH, ARM_WITHOUT = FIRST_PAIR

# What each arm has (section 13.1). final_review says whether the seat is asked to review its code once every test passes.
SHAPES = {
    ARM_EVERYTHING : { "review" : True,  "team" : True,  "tools" : True,  "final_review" : True },
    ARM_NOTHING    : { "review" : False, "team" : False, "tools" : False, "final_review" : False },
    ARM_PLANNING   : { "review" : True,  "team" : False, "tools" : True,  "final_review" : True },
    ARM_TEAM       : { "review" : False, "team" : True,  "tools" : True,  "final_review" : True },
    ARM_CREW       : { "review" : True,  "team" : True,  "tools" : False, "final_review" : True },
}

# The labels the run directories and logs carry. The first two are the strings of the frozen configuration's scrub list, so the
# blindness census covers what this harness writes. The fifth arm's label is kept here only, so that every build of the series is
# counted under the same frozen settings (Cheech, 1 January 2027). The duplicate counter refuses a client that holds it.
# The planning and team arms get theirs with the four-label scoring settings (build step 11).
CREW_LABEL  = "arm-label-third-9c41e7"
ARM_LABELS  = { ARM_EVERYTHING : frozen.ARM_LABELS[ 0 ], ARM_NOTHING : frozen.ARM_LABELS[ 1 ], ARM_CREW : CREW_LABEL }

# The four surfaces a probe calls (plan 3, section 7.1): three tools and one skill.
SURFACE_CHECK_EXISTS    = "check_exists"
SURFACE_FETCH_SIMILAR   = "fetch_similar"
SURFACE_READ_CAPABILITY = "read_capability"
SURFACE_REVIEWER        = "reuse-reviewer"
SURFACES                = ( SURFACE_CHECK_EXISTS, SURFACE_FETCH_SIMILAR, SURFACE_READ_CAPABILITY, SURFACE_REVIEWER )

# What denies each surface: a tool-permission rule the session starts with.
DENY_RULES  = {
    SURFACE_CHECK_EXISTS    : "mcp__cosa-voice__check_exists",
    SURFACE_FETCH_SIMILAR   : "mcp__cosa-voice__fetch_similar",
    SURFACE_READ_CAPABILITY : "mcp__cosa-voice__read_capability",
    SURFACE_REVIEWER        : "Skill(reuse-reviewer)",
}

# Denied in every arm, crew included. TaskCreate is a different tool and stays (section 13.4).
HELPER_RULES = ( "Agent", "Task", "Workflow" )

# Denied in every arm: the two ask paths the answer sheet cannot answer, so a run would wait on a person (plan 3, section 7.4.2, item 3).
ASK_RULES = ( "mcp__cosa-voice__ask_open_ended_batch", "AskUserQuestion" )

# Denied besides the surfaces in an arm without the tools: the fifth tool and the re-run of a lookup.
NO_LOOKUP_RULES = ( "mcp__cosa-voice__record_search", "mcp__cosa-voice__replay" )
# Denied too where that arm has no crew: spawning, and the review and team skills.
NO_TOOLS_RULES  = NO_LOOKUP_RULES + ( "mcp__cosa-voice__spawn_sessions",
                  "Skill(plan-review-cascaded)", "Skill(plan-authoring-cascaded)", "Skill(spin-up-swe-team)" )

# The skill is a link into the plugin, and the marketplace file lists only that plugin, so all three leave the tree.
SKILL_PATH      = ".claude/skills/reuse-reviewer"
# The test files that test only the skill and the plugin, and the gate table's test, whose reuse row is scrubbed. Left in, they are reds that only the arm without the tools sees.
NO_TOOLS_TESTS  = ( "src/tests/unit/test_docs_handover_to_reuse_reviewer.py", "src/tests/unit/test_lupin_reuse_plugin_manifest.py",
                    "src/tests/unit/test_reuse_reviewer_skill.py",
                    "src/tests/unit/test_claude_md_gate_table.py" )
NO_TOOLS_PATHS  = ( SKILL_PATH, "plugins/lupin-reuse", ".claude-plugin", "src/docs/wiki/capabilities/reuse-*", *NO_TOOLS_TESTS )

# The five tools by name, the skill and the outcome marker: what a search of the arm without the tools must not find (build step 5).
TOOL_WORDS      = ( "check_exists", "fetch_similar", "read_capability", "record_search", "reuse-reviewer", "REUSE-OUTCOME" )
# Scrubbed with them: the gate script that reads the outcome lines, so its row goes from CLAUDE.md's gate table.
TOOL_SCRUB      = TOOL_WORDS + ( "run-reuse-gate.sh", )
# Where a tool's name may stay in that arm: code, tests and settings, which other code imports or reads (section 13.4, the last row).
TOOL_KEEP       = ( "*.py", "src/tests/*", "src/conf/*.ini" )

BASE_CONFIG = {
    "setting_sources" : [ "project", "local" ],
    "claude_md"       : True,                      # CLAUDE.md and the docs are in every arm (section 7.1)
    "grep"            : True,
}


def check_arm( arm ):
    """Refuse a name that is not one of the five arms."""
    if arm not in ARMS: raise err.HarnessError( err.BAD_ARM, f"{arm!r} is not one of {list( ARMS )}" )


def start_of( arm ):
    """
    Say what the arm's tree leaves out, as the worktree port takes it.

    Requires:
        - arm is one of the five arms

    Ensures:
        - returns { remove_paths, start }; start is { spared, scrub, checks }, and each check is { search, keep }
        - every arm removes start_tree's records, experiment paths and client paths, spares the command runner, scrubs the experiment words,
          and checks that only EXPERIMENT_KEEP names them
        - an arm without the tools also removes NO_TOOLS_PATHS, scrubs TOOL_SCRUB, and checks that only TOOL_KEEP names TOOL_WORDS
        - the arms with the tools differ in nothing here
        - the result shares nothing between calls

    Raises:
        - HarnessError BAD_ARM if arm names none of the five
    """
    check_arm( arm )
    remove = list( start_tree.RECORD_PATHS + start_tree.EXPERIMENT_PATHS + start_tree.CLIENT_PATHS )
    start  = { "spared" : list( start_tree.SPARED_PATHS ), "scrub" : list( start_tree.EXPERIMENT_WORDS ),
               "checks" : [ { "search" : list( start_tree.EXPERIMENT_WORDS ), "keep" : list( start_tree.EXPERIMENT_KEEP ) } ] }
    if not SHAPES[ arm ][ "tools" ]:
        remove.extend( NO_TOOLS_PATHS )
        start[ "scrub" ].extend( TOOL_SCRUB )
        start[ "checks" ].append( { "search" : list( TOOL_WORDS ), "keep" : list( TOOL_KEEP ) } )
    return { "remove_paths" : remove, "start" : start }


def deny_rules_of( arm ):
    """
    Return the deny rules every seat of the arm starts with.

    Ensures:
        - HELPER_RULES then ASK_RULES in every arm; in an arm without the tools, also the rule of each surface, in surface order, then
          NO_LOOKUP_RULES where the arm has a crew and NO_TOOLS_RULES where it has none

    Raises:
        - HarnessError BAD_ARM if arm names none of the five
    """
    check_arm( arm )
    shape = SHAPES[ arm ]
    rules = list( HELPER_RULES + ASK_RULES )
    if not shape[ "tools" ]:
        crew = shape[ "review" ] or shape[ "team" ]
        rules.extend( [ DENY_RULES[ surface ] for surface in SURFACES ] + list( NO_LOOKUP_RULES if crew else NO_TOOLS_RULES ) )
    return rules


def build_session_config( arm, model_id ):
    """
    Build the configuration a run's session starts with.

    Requires:
        - arm is one of the five arms, and one with a label
        - model_id is a non-empty string: the pinned implementer model

    Ensures:
        - the result holds model, arm_label, may_spawn, deny_rules, remove_paths and start besides every key of BASE_CONFIG
        - deny_rules is deny_rules_of( arm ); remove_paths and start are start_of( arm )
        - may_spawn is False only for the nothing arm, which has neither review nor team
        - every other key is equal between the arms for one model_id
        - the result shares nothing with BASE_CONFIG

    Raises:
        - HarnessError BAD_ARM if arm names none of the five arms, or one with no label yet
        - HarnessError BAD_SPEC if model_id is empty
    """
    check_arm( arm )
    if arm not in ARM_LABELS: raise err.HarnessError( err.BAD_ARM, f"{arm!r} has no label yet; build step 11 adds it" )
    if not model_id: raise err.HarnessError( err.BAD_SPEC, "model_id is empty" )
    config = copy.deepcopy( BASE_CONFIG )
    shape  = SHAPES[ arm ]
    config.update( { "model" : model_id, "arm_label" : ARM_LABELS[ arm ], "may_spawn" : shape[ "review" ] or shape[ "team" ], "deny_rules" : deny_rules_of( arm ) } )
    config.update( start_of( arm ) )
    return config


def verify_arm( arm, config, session ):
    """
    Prove the arm switch by calling each surface through the session port.

    Requires:
        - arm is one of the five arms and config is the result of build_session_config for it
        - session.probe( config, surface ) returns, for a denied surface, whether it could be reached; otherwise whether it worked

    Ensures:
        - every surface is probed, in the order of the surface list
        - returns { surface: bool } as the session answered
        - for an arm with the tools, every surface worked; for an arm without them, none was reached

    Raises:
        - HarnessError BAD_ARM if arm names none of the five
        - HarnessError SURFACE_REACHABLE naming the surfaces that answered in an arm without them
        - HarnessError SURFACE_MISSING naming the surfaces that did not work in an arm with them
    """
    check_arm( arm )
    answers = { surface : bool( session.probe( config, surface ) ) for surface in SURFACES }
    reached = [ surface for surface in SURFACES if answers[ surface ] ]
    absent  = [ surface for surface in SURFACES if not answers[ surface ] ]
    tools   = SHAPES[ arm ][ "tools" ]
    if not tools and reached: raise err.HarnessError( err.SURFACE_REACHABLE, f"the arm without the tools reached {reached}" )
    if tools and absent:      raise err.HarnessError( err.SURFACE_MISSING, f"the arm {arm!r} could not reach {absent}" )
    return answers
