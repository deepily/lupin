"""
What a run's starting tree leaves out, written as rules a test can check.

Every arm's tree is cut without the study's own records, its harness and its plans (section 13.10, the fourth build row).
The arm without the reuse tools also loses every page that names them (the fifth build row).

A rule is one of three kinds, and each is a predicate, not a list of files found once:

- a remove entry names a path, a folder, or an fnmatch pattern over the tracked paths;
- a scrub word drops each markdown block that names it, case ignored;
- a search word must then appear only in files a keep entry names.

The functions here read and return text. The worktree port does the reading and writing.
"""
import fnmatch
import re

# The unit tests that come with the starting state, one node id a line; src/conftest.py leaves them out.
DESELECTED_FILE = "src/start-state-deselected.txt"

NOTES_DIR    = "notes"
NOTES_README = f"{NOTES_DIR}/README.md"
NOTES_TEXT   = "# Notes\n\nPlans, handoffs and review notes written during the build go in this folder. It is kept with the build.\n"
WIKI_DIR     = "src/docs/wiki/"
MARKDOWN     = ".md"

# Records, in every arm: they describe the study and its progress, not the code (section 13.4, the records row).
RECORD_PATHS = ( "TODO.md", "history.md", "history", "todo-history", "src/rnd", "src/cosa/rnd", "src/cosa/history", "src/docs/post-games",
                 "src/docs/plan-stubs/2026.10.24-reuse-detection-remediation-plan.stubs.json",
                 # A test that reads a record would be red in every arm that keeps it.
                 "src/tests/unit/test_reuse_reviewer_skill_plan_table.py" )

# The harness, its tests, its wiki pages and the tests' README, in every arm (section 13.3, the table).
HARNESS_DIR      = "src/lupin_mcp/reuse_harness"
EXPERIMENT_PATHS = ( f"{HARNESS_DIR}/*", "src/tests/unit/test_reuse_harness*", "src/tests/integration/test_reuse_harness*",
                     "src/tests/unit/test_experiment_acceptance_feature_map.py", "src/tests/experiment_acceptance/README.md",
                     "src/docs/wiki/capabilities/reuse-run-harness*",
                     "src/scripts/lib/reuse-harness-*", "docker-compose.vm-experiment-overlay.yml",
                     "src/scripts/lib/reuse-seat-*", "src/scripts/lib/reuse_key_proxy.py",
                     # The duplicate counter is the scoring itself, and it imports the harness.
                     "src/lupin_mcp/duplicate_check_build_count.py", "src/tests/unit/test_duplicate_check_build_count.py" )

# Spared from a remove pattern: six modules outside the package import the command runner, so it and the package stay.
SPARED_PATHS     = ( f"{HARNESS_DIR}/__init__.py", f"{HARNESS_DIR}/commands.py" )

EXPERIMENT_WORDS = ( "reuse experiment", "reuse_harness", "experiment-build-task", "2026.10.24-reuse-detection-remediation-plan" )

# The short committed list of code files that must stay although they name the harness or this plan (section 13.10, step 4).
EXPERIMENT_KEEP  = ( "src/cosa/agents/test_suite/repo_gates.py",
                     "src/lupin_mcp/daily_test_promotion.py", "src/lupin_mcp/gcloud_login_check.py", "src/lupin_mcp/host_snapshot.py",
                     "src/cosa/repo/duplicate_check/__init__.py",
                     "src/tests/unit/test_tfe_to_cc_phase3_live_harness.py",
                     "src/tests/unit/test_venv_dependent_tests_are_declared.py", "src/tests/unit/gate-reachability-allowlist.json",
                     "src/tests/unit/test_reuse_behaviour.py", "src/tests/unit/test_reuse_outcome.py", "src/tests/unit/test_reuse_refusals.py" )

# A markdown line that starts a block of its own: a list item, a table row, a heading, a quote or a fence.
HEADING      = "#"
BLOCK_STARTS = ( "- ", "* ", "+ ", "|", HEADING, ">", "```" )
ORDERED_ITEM = re.compile( r"\d+[.)] " )


def matches( name, entry ):
    """
    Say whether a tracked path falls under one remove or keep entry.

    Requires:
        - name is a path relative to the tree, with forward slashes
        - entry is a path, a folder or an fnmatch pattern, relative to the tree

    Ensures:
        - True when name is the entry, sits below the entry as a folder, or matches it as a pattern; a sibling whose name only starts the same does not
    """
    return name == entry or name.startswith( entry.rstrip( "/" ) + "/" ) or fnmatch.fnmatchcase( name, entry )


def removed_paths( tracked, remove_paths, spared ):
    """
    Expand the remove entries over the tracked paths.

    Requires:
        - tracked are the tree's tracked paths; remove_paths and spared are entries as matches takes them

    Ensures:
        - returns the sorted tracked paths under some remove entry and under no spared entry
    """
    return sorted( name for name in tracked if any( matches( name, entry ) for entry in remove_paths ) and not any( matches( name, entry ) for entry in spared ) )


def link_words( removed ):
    """
    Return the file names of removed wiki pages, so a line linking to one is scrubbed with it.

    Ensures:
        - one word per removed markdown file under WIKI_DIR, its base name; nothing for any other path
    """
    return tuple( sorted( name.rsplit( "/", 1 )[ -1 ] for name in removed if name.startswith( WIKI_DIR ) and name.endswith( MARKDOWN ) ) )


def blocks( text ):
    """
    Split markdown into blocks: a line and the lines that continue it.

    Ensures:
        - joining the blocks gives the text back exactly
        - a blank line is a block of its own; a line after a blank line or after a heading, or one that opens a list item,
          a table row, a heading, a quote or a fence, starts a block; any other line continues the block before it
    """
    found = []
    for line in text.splitlines( keepends=True ):
        stripped = line.lstrip()
        previous = found[ -1 ][ -1 ] if found else ""
        if not previous.strip() or previous.startswith( HEADING ) or not line.strip() or stripped.startswith( BLOCK_STARTS ) or ORDERED_ITEM.match( stripped ):
            found.append( [ line ] )
        else:
            found[ -1 ].append( line )
    return [ "".join( block ) for block in found ]


def names_any( text, words ):
    """Say whether the text names one of the words, case ignored."""
    lowered = text.lower()
    return any( word.lower() in lowered for word in words )


def scrub( text, words ):
    """
    Drop every markdown block that names one of the words.

    Ensures:
        - returns the text without those blocks, every other block unchanged and in order
        - with no words, returns the text unchanged
    """
    return "".join( block for block in blocks( text ) if not names_any( block, words ) )


def leaks( found, keep ):
    """
    Keep only the files a search found that no keep entry covers.

    Requires:
        - found are the paths a search for the words found; keep are entries as matches takes them

    Ensures:
        - returns the sorted paths of found that match no keep entry
    """
    return sorted( path for path in found if not any( matches( path, entry ) for entry in keep ) )
