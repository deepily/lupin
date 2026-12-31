"""
Unit tests of the start-tree rules, and of every arm's start commit in this repository.

The rule tests use small texts. The real-repository tests cut every arm's start commit from this checkout's HEAD.
They work in a scratch repository that borrows the real objects, so nothing is written to the real repository.
They read the whole tree, so they are census guards: marked so src/tests/run-census-guards.sh runs them.
The commit under test is HEAD, so uncommitted edits are not seen until they are committed.
"""
import json
import os
import subprocess

import pytest

import cosa.utils.util as cu
from lupin_mcp.reuse_harness import arms
from lupin_mcp.reuse_harness import clean_plan
from lupin_mcp.reuse_harness import start_tree
from lupin_mcp.reuse_harness import worktree


def git_in( root, *args ):
    """Run git in a repository and return its output."""
    return subprocess.run( [ "git", "-C", str( root ), *args ], check=True, capture_output=True, text=True ).stdout


# ── the rules ───────────────────────────────────────────────────────────────────────────────

@pytest.mark.parametrize( "name, entry, expected", [
    ( "src/rnd", "src/rnd", True ),
    ( "src/rnd/a/b.md", "src/rnd", True ),
    ( "src/rnd/a/b.md", "src/rnd/", True ),
    ( "src/rnd-extra/b.md", "src/rnd", False ),
    ( "src/tests/unit/test_reuse_harness_run.py", "src/tests/unit/test_reuse_harness*", True ),
    ( "src/lupin_mcp/reuse_harness/sub/x.py", "src/lupin_mcp/reuse_harness/*", True ),
    ( "src/lupin_mcp/reuse_harnessx.py", "src/lupin_mcp/reuse_harness/*", False ),
    ( "a/b.py", "*.py", True ),
    ( "a/b.PY", "*.py", False ),
] )
def test_an_entry_is_a_path_a_folder_or_a_pattern( name, entry, expected ):
    assert start_tree.matches( name, entry ) is expected


def test_removed_paths_expand_the_entries_and_leave_the_spared_ones():
    tracked = [ "h/__init__.py", "h/run.py", "h/commands.py", "keep.md", "src/rnd/x.md", "TODO.md" ]
    assert start_tree.removed_paths( tracked, [ "h/*", "src/rnd", "TODO.md" ], [ "h/__init__.py", "h/commands.py" ] ) == [ "TODO.md", "h/run.py", "src/rnd/x.md" ]


def test_link_words_are_the_names_of_removed_wiki_pages_only():
    removed = [ "src/docs/wiki/capabilities/reuse-plugin.md", "src/docs/wiki/INDEX.json", "src/rnd/plan.md", "src/docs/wiki/capabilities/a.md" ]
    assert start_tree.link_words( removed ) == ( "a.md", "reuse-plugin.md" )


MARKDOWN = """# Title
Intro line
continues here.

- item one
  goes on
- item two
1. first
2) second
| a | b |
|---|---|
> quote
```
code
```
"""


def test_blocks_give_the_text_back_and_split_at_each_kind_of_start():
    found = start_tree.blocks( MARKDOWN )
    assert "".join( found ) == MARKDOWN
    assert found[ :6 ] == [ "# Title\n", "Intro line\ncontinues here.\n", "\n", "- item one\n  goes on\n", "- item two\n", "1. first\n" ]
    assert found[ 6: ] == [ "2) second\n", "| a | b |\n", "|---|---|\n", "> quote\n", "```\ncode\n", "```\n" ]


def test_blocks_of_an_empty_text_are_none():
    assert start_tree.blocks( "" ) == []


def test_scrub_drops_the_blocks_that_name_a_word_case_ignored_and_keeps_the_rest():
    assert start_tree.scrub( MARKDOWN, [ "CONTINUES", "item two" ] ) == MARKDOWN.replace( "Intro line\ncontinues here.\n", "" ).replace( "- item two\n", "" )
    assert start_tree.scrub( MARKDOWN, [] ) == MARKDOWN


def test_names_any_ignores_case_and_needs_one_word():
    assert ( start_tree.names_any( "Uses Check_Exists", [ "check_exists" ] ), start_tree.names_any( "nothing", [ "check_exists" ] ), start_tree.names_any( "x", [] ) ) == ( True, False, False )


def test_leaks_are_the_found_files_no_keep_entry_covers_sorted():
    assert start_tree.leaks( [ "z.md", "a.py", "src/tests/x.json", "b.md" ], [ "*.py", "src/tests/*" ] ) == [ "b.md", "z.md" ]


def test_the_harness_spares_only_the_package_and_the_command_runner():
    assert start_tree.SPARED_PATHS == ( "src/lupin_mcp/reuse_harness/__init__.py", "src/lupin_mcp/reuse_harness/commands.py" )


# ── every arm's start commit, cut from the real repository (build steps 4 and 5) ───────────

class Ok:
    """A provisioner that reports ready and links nothing."""

    def __call__( self, path ):
        """Answer ready."""
        return { "status" : "ok", "detail" : "" }


@pytest.fixture( scope="module" )
def real( tmp_path_factory ):
    """Cut every arm's start commit from this checkout's HEAD, in a scratch repository."""
    seat    = cu.get_project_root()
    head    = git_in( seat, "rev-parse", "HEAD" ).strip()
    objects = os.path.join( git_in( seat, "rev-parse", "--path-format=absolute", "--git-common-dir" ).strip(), "objects" )
    scratch = tmp_path_factory.mktemp( "real" )
    root    = scratch / "repo"
    git_in( scratch, "init", "-q", str( root ) )
    ( root / ".git" / "objects" / "info" / "alternates" ).write_text( objects + "\n" )
    trees   = worktree.Worktrees( str( root ), base_dir=str( scratch / "trees" ), venv=Ok(), artifacts=Ok() )
    paths   = { arm : trees.create( f"start-{arm}", head, **arms.start_of( arm ) ) for arm in arms.ARMS }
    yield { "head" : head, "root" : root, "paths" : paths }
    for path in paths.values(): trees.remove( path )


def grep( path, rev, words, count=False ):
    """Return { file : lines naming a word } at a revision, case ignored."""
    argv = [ "git", "-C", path, "grep", "-c" if count else "-l", "-i", "-F", *[ part for word in words for part in ( "-e", word ) ], rev ]
    done = subprocess.run( argv, capture_output=True, text=True )
    assert done.returncode in ( 0, 1 ), done.stderr
    found = {}
    for line in done.stdout.splitlines():
        name = line[ len( rev ) + 1: ]
        if count: name, number = name.rsplit( ":", 1 )
        found[ name ] = int( number ) if count else 1
    return found


@pytest.mark.census
@pytest.mark.parametrize( "arm", arms.ARMS )
def test_the_experiment_words_are_named_only_by_the_short_committed_list_of_code_files( real, arm ):
    found = sorted( grep( real[ "paths" ][ arm ], "HEAD", start_tree.EXPERIMENT_WORDS ) )
    assert found == sorted( start_tree.EXPERIMENT_KEEP )


@pytest.mark.census
@pytest.mark.parametrize( "arm", arms.ARMS )
def test_the_start_commit_has_no_records_and_no_harness_but_the_runner_and_holds_the_clean_plan( real, arm ):
    path = real[ "paths" ][ arm ]
    for gone in ( "src/rnd", "TODO.md", "history.md", "history", "src/docs/post-games", "src/tests/experiment_acceptance/README.md" ):
        assert not os.path.exists( os.path.join( path, gone ) ), gone
    assert sorted( os.listdir( os.path.join( path, start_tree.HARNESS_DIR ) ) ) == [ "__init__.py", "commands.py" ]
    source = git_in( path, "show", f"{real[ 'head' ]}:{clean_plan.SOURCE}" )
    assert open( os.path.join( path, clean_plan.CLEAN_PATH ), encoding="utf-8" ).read() == clean_plan.clean( source )
    assert git_in( path, "rev-list", "--count", "HEAD" ).strip() == "1" and git_in( path, "rev-parse", worktree.FROZEN_REF ).strip() == real[ "head" ]


@pytest.mark.census
def test_the_arm_without_the_tools_names_them_only_in_code_tests_and_settings( real ):
    path  = real[ "paths" ][ arms.ARM_NOTHING ]
    found = grep( path, "HEAD", arms.TOOL_WORDS )
    assert found and start_tree.leaks( found, arms.TOOL_KEEP ) == []
    assert any( name.endswith( ".py" ) for name in found )
    for gone in arms.NO_TOOLS_PATHS[ :3 ]: assert not os.path.lexists( os.path.join( path, gone ) ), gone


@pytest.mark.census
@pytest.mark.parametrize( "arm", [ arms.ARM_EVERYTHING, arms.ARM_PLANNING, arms.ARM_TEAM ] )
def test_the_arms_with_the_tools_keep_every_mention_outside_the_removed_records( real, arm ):
    path    = real[ "paths" ][ arm ]
    tracked = git_in( path, "ls-tree", "-r", "--name-only", real[ "head" ] ).splitlines()
    start   = arms.start_of( arm )
    removed = set( start_tree.removed_paths( tracked, start[ "remove_paths" ], start[ "start" ][ "spared" ] ) )
    removed |= set( git_in( path, "cat-file", "blob", worktree.REMOVED_REF ).splitlines() )
    before  = { name : number for name, number in grep( path, real[ "head" ], arms.TOOL_WORDS, count=True ).items() if name not in removed }
    assert before and grep( path, "HEAD", arms.TOOL_WORDS, count=True ) == before
    assert os.path.lexists( os.path.join( path, arms.SKILL_PATH ) )


@pytest.mark.census
def test_the_four_start_commits_differ_only_between_the_arm_without_the_tools_and_the_rest( real ):
    trees = { arm : git_in( path, "rev-parse", "HEAD^{tree}" ).strip() for arm, path in real[ "paths" ].items() }
    assert trees[ arms.ARM_EVERYTHING ] == trees[ arms.ARM_PLANNING ] == trees[ arms.ARM_TEAM ] != trees[ arms.ARM_NOTHING ]


@pytest.mark.census
@pytest.mark.parametrize( "arm", arms.ARMS )
def test_no_arm_keeps_a_test_or_a_page_about_the_current_client( real, arm ):
    path    = real[ "paths" ][ arm ]
    tracked = git_in( path, "ls-tree", "-r", "--name-only", real[ "head" ] ).splitlines()
    kept    = set( git_in( path, "ls-files" ).splitlines() )
    client  = [ name for name in kept if name.startswith( worktree.CLIENT_ROOT + "/" ) ]
    assert sorted( client ) == sorted( f"{worktree.CLIENT_ROOT}/{name}" for name in worktree.HOST_FILES )
    for entry in start_tree.CLIENT_PATHS:
        assert any( start_tree.matches( name, entry ) for name in tracked ), f"{entry} matches nothing, so it is stale"
        assert not any( start_tree.matches( name, entry ) for name in kept ), entry
    removed = git_in( path, "cat-file", "blob", worktree.REMOVED_REF ).splitlines()
    assert start_tree.media_files( tracked ) and start_tree.media_files( kept ) == []
    assert not any( name.startswith( ( "io/test-suite/", "io/phase2/" ) ) for name in kept )
    assert removed and not set( removed ) & kept and any( name.startswith( start_tree.CAPABILITY_DIR ) for name in removed )
    for name in ( "src/tests/unit/test_tasks_router.py", "src/tests/unit/test_multiplexer_route_liveness.py", "src/tests/experiment_acceptance/test_queue.py",
                  "src/docs/websocket-architecture.md", "src/docs/rest-api-reference.md", "src/cosa/rest/routers/notifications.py" ):
        assert name in kept, name


@pytest.mark.census
@pytest.mark.parametrize( "arm", arms.ARMS )
def test_every_wiki_index_entry_left_in_a_start_tree_has_its_page( real, arm ):
    wiki    = os.path.join( real[ "paths" ][ arm ], start_tree.WIKI_DIR )
    pages   = { name[ :-3 ] for _, _, names in os.walk( wiki ) for name in names if name.endswith( ".md" ) }
    with open( os.path.join( wiki, "INDEX.md" ), encoding="utf-8" ) as f:
        linked = [ entry[ 1 ] for entry in map( start_tree.WIKI_ENTRY.match, f ) if entry ]
    assert len( linked ) > 100 and not [ slug for slug in linked if slug not in pages ]


@pytest.mark.census
@pytest.mark.parametrize( "arm", arms.ARMS )
def test_every_count_entry_left_in_a_start_tree_names_a_file_it_has( real, arm ):
    root = real[ "paths" ][ arm ]
    with open( os.path.join( root, start_tree.PATH_COUNTS ), encoding="utf-8" ) as f: names = list( json.load( f )[ "files" ] )
    assert "src/lupin_app/static/js/lupin-nav.js" in names and not [ name for name in names if not os.path.isfile( os.path.join( root, name ) ) ]
