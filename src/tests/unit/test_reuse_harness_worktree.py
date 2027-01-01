"""
Unit tests of the worktree port, against a real git repository.

The commit the run is cut from holds the host, an old client beside it and the reuse skill.
A later commit changes both, so a tree cut from the tip of main shows up as the wrong file content.
The provisioners are stubs that record the path they got.
"""
import configparser
import os
import subprocess

import pytest

import cosa.utils.util as cu
from lupin_mcp.reuse_harness import arms
from lupin_mcp.reuse_harness import arms
from lupin_mcp.reuse_harness import clean_plan
from lupin_mcp.reuse_harness import errors as err
from lupin_mcp.reuse_harness import start_tree
from lupin_mcp.reuse_harness import worktree

# The real build plan, so a port built with the real cleaner (as the driver's tests build one) can cut a tree from these files.
with open( os.path.join( cu.get_project_root(), clean_plan.SOURCE ), encoding="utf-8" ) as plan_file: PLAN = plan_file.read()
NO_START = { "spared" : [], "scrub" : [], "checks" : [] }
SETTINGS = f"[block]\n# a comment\n{worktree.SWITCH_FROM}\nother = 1\n{worktree.PREDICTION_FROM}\n"


def cleaned( text ):
    """A stand-in for the plan's cleaner: it marks the text it was given."""
    return "clean: " + text


def switched( text ):
    """Return the text with every run switch set."""
    for _, before, after in worktree.RUN_SWITCHES: text = text.replace( before, after )
    return text


def git_in( root, *args ):
    """Run git in a test repository and return its output."""
    return subprocess.run( [ "git", "-C", str( root ), "-c", "user.name=t", "-c", "user.email=t@example.com", *args ], check=True, capture_output=True, text=True ).stdout.strip()


def host_files( login="    return '/app';\n" ):
    """Return { path : text } of a host with the given login fallback, and the build plan."""
    files = { f"{worktree.CLIENT_ROOT}/{relative}" : f"// {relative}\n" + ( login if relative == worktree.LOGIN_FILE else "" ) for relative in worktree.HOST_FILES }
    return { **files, clean_plan.SOURCE : PLAN, worktree.SETTINGS_FILE : SETTINGS }


def write_files( root, files ):
    """Write { path : text } under root, making the folders."""
    for relative, text in files.items():
        ( root / relative ).parent.mkdir( parents=True, exist_ok=True )
        ( root / relative ).write_text( text )


class Provisioner:
    """A provisioner stub that records the paths it was given and answers a fixed status."""

    def __init__( self, status="ok" ):
        """Remember the status to answer."""
        self.status = status
        self.paths  = []

    def __call__( self, path ):
        """Record the path and answer."""
        self.paths.append( path )
        return { "status" : self.status, "detail" : f"stub {self.status}" }


@pytest.fixture
def repo( tmp_path ):
    """Build a repository: a frozen commit, then a later commit that changes the skill."""
    git_in( tmp_path, "init", "-q", "-b", "main" )
    write_files( tmp_path, { f"{worktree.CLIENT_ROOT}/html/old.html": "old", f"{worktree.CLIENT_ROOT}/js/old.js": "old", f"{arms.SKILL_PATH}/SKILL.md": "frozen skill",
                             "CLAUDE.md": "rules", "src/cosa/server.py": "server", **host_files() } )
    git_in( tmp_path, "add", "." )
    git_in( tmp_path, "commit", "-q", "-m", "frozen" )
    frozen = git_in( tmp_path, "rev-parse", "HEAD" )
    ( tmp_path / arms.SKILL_PATH / "SKILL.md" ).write_text( "later skill" )
    git_in( tmp_path, "commit", "-q", "-a", "-m", "later" )
    venv, artifacts = Provisioner(), Provisioner()
    return { "root" : tmp_path, "frozen" : frozen, "venv" : venv, "artifacts" : artifacts,
             "trees" : worktree.Worktrees( str( tmp_path ), venv=venv, artifacts=artifacts, clean=cleaned ) }


def test_create_cuts_the_tree_at_the_frozen_sha_not_at_the_tip( repo ):
    path = repo[ "trees" ].create( "run1", repo[ "frozen" ], [], NO_START )
    assert ( open( os.path.join( path, arms.SKILL_PATH, "SKILL.md" ) ).read(), git_in( path, "rev-parse", worktree.FROZEN_REF ) ) == ( "frozen skill", repo[ "frozen" ] )


def test_create_puts_the_tree_under_the_worktrees_folder_and_returns_its_path( repo ):
    path = repo[ "trees" ].create( "run1", repo[ "frozen" ], [], NO_START )
    assert path == os.path.join( str( repo[ "root" ] ), worktree.BASE_DIR, "run1" )


def test_create_leaves_only_the_host_in_the_client_folder_and_keeps_the_server( repo ):
    path = repo[ "trees" ].create( "run1", repo[ "frozen" ], [], NO_START )
    assert repo[ "trees" ].client_files( path ) == list( worktree.HOST_FILES )
    assert repo[ "trees" ].exists( path, f"{worktree.CLIENT_ROOT}/html/old.html" ) is False
    assert repo[ "trees" ].exists( path, "src/cosa/server.py" )


def test_the_host_files_keep_the_commits_content_except_the_login_fallback( repo ):
    path     = repo[ "trees" ].create( "run1", repo[ "frozen" ], [], NO_START )
    expected = { relative : switched( text.replace( worktree.LOGIN_FROM, worktree.LOGIN_TO ) )
                 for relative, text in host_files().items() }
    assert { relative : open( os.path.join( path, relative ) ).read() for relative in expected } == expected
    assert open( os.path.join( path, worktree.CLIENT_ROOT, worktree.LOGIN_FILE ) ).read().endswith( "    return '/app/notifications';\n" )


def test_the_login_change_is_in_the_run_copy_only( repo ):
    repo[ "trees" ].create( "run1", repo[ "frozen" ], [], NO_START )
    assert ( repo[ "root" ] / worktree.CLIENT_ROOT / worktree.LOGIN_FILE ).read_text().endswith( "    return '/app';\n" )
    assert git_in( repo[ "root" ], "status", "--porcelain", "--", worktree.CLIENT_ROOT ) == ""


def test_the_host_list_is_sorted_and_names_the_login_file():
    assert list( worktree.HOST_FILES ) == sorted( worktree.HOST_FILES ) and worktree.LOGIN_FILE in worktree.HOST_FILES


def test_client_files_lists_every_file_below_the_client_folder_sorted( repo ):
    path = repo[ "trees" ].create( "run1", repo[ "frozen" ], [], NO_START )
    os.makedirs( os.path.join( path, worktree.CLIENT_ROOT, "app" ) )
    for name in ( "b.html", "app/a.js" ): open( os.path.join( path, worktree.CLIENT_ROOT, name ), "w" ).close()
    assert repo[ "trees" ].client_files( path ) == sorted( [ *worktree.HOST_FILES, "app/a.js", "b.html" ] )


@pytest.mark.parametrize( "ids, written", [
    ( [ "src/cosa/server.py::test_a", "src/gone.py::test_b[**/old.js]" ], "src/cosa/server.py::test_a\n" ),
    ( [ "src/gone.py::test_b" ], None ),
    ( [], None ),
] )
def test_create_lists_only_the_deselected_ids_whose_file_is_in_the_tree( repo, ids, written ):
    path   = repo[ "trees" ].create( "run1", repo[ "frozen" ], [], { **NO_START, "deselect" : ids } )
    target = os.path.join( path, start_tree.DESELECTED_FILE )
    assert ( open( target ).read() if os.path.isfile( target ) else None ) == written


def test_create_plain_cuts_a_provisioned_tree_with_nothing_changed( repo ):
    path = repo[ "trees" ].create_plain( "plain1", repo[ "frozen" ] )
    assert git_in( path, "rev-parse", "HEAD" ) == repo[ "frozen" ] and repo[ "trees" ].exists( path, f"{worktree.CLIENT_ROOT}/html/old.html" )
    assert repo[ "venv" ].paths == [ path ] == repo[ "artifacts" ].paths
    with pytest.raises( err.HarnessError ) as caught: repo[ "trees" ].create_plain( "plain1", repo[ "frozen" ] )
    assert caught.value.code == err.WORKTREE_EXISTS


def test_create_plain_removes_the_tree_a_provisioner_did_not_ready( repo ):
    trees = worktree.Worktrees( str( repo[ "root" ] ), venv=Provisioner( "failed" ), artifacts=Provisioner() )
    with pytest.raises( err.HarnessError ) as caught: trees.create_plain( "plain1", repo[ "frozen" ] )
    assert caught.value.code == err.WORKTREE_NOT_READY and not os.path.exists( os.path.join( str( repo[ "root" ] ), worktree.BASE_DIR, "plain1" ) )


def make_repo( root, files ):
    """Commit the files in a new repository and return its trees port and frozen sha."""
    git_in( root, "init", "-q", "-b", "main" )
    write_files( root, files )
    git_in( root, "add", "." )
    git_in( root, "commit", "-q", "-m", "frozen" )
    return worktree.Worktrees( str( root ), venv=Provisioner(), artifacts=Provisioner(), clean=cleaned ), git_in( root, "rev-parse", "HEAD" )


def test_create_refuses_a_commit_that_lacks_a_host_file_and_removes_the_tree( tmp_path ):
    files = host_files()
    del files[ f"{worktree.CLIENT_ROOT}/js/lupin-nav.js" ]
    trees, frozen = make_repo( tmp_path, files )
    with pytest.raises( err.HarnessError ) as caught: trees.create( "run1", frozen, [], NO_START )
    assert caught.value.code == err.WORKTREE_NOT_READY and "js/lupin-nav.js" in caught.value.detail
    assert ( tmp_path / worktree.BASE_DIR / "run1" ).exists() is False


@pytest.mark.parametrize( "login, count", [ ( "    return '/home';\n", 0 ), ( "    return '/app';\n    return '/app';\n", 2 ) ] )
def test_create_refuses_a_login_fallback_not_found_exactly_once( tmp_path, login, count ):
    trees, frozen = make_repo( tmp_path, host_files( login ) )
    with pytest.raises( err.HarnessError ) as caught: trees.create( "run1", frozen, [], NO_START )
    assert caught.value.code == err.WORKTREE_NOT_READY and f"{count} times" in caught.value.detail
    assert ( tmp_path / worktree.BASE_DIR / "run1" ).exists() is False


def test_create_removes_the_arms_paths_and_keeps_them_when_the_arm_removes_nothing( repo ):
    without = repo[ "trees" ].create( "run-without", repo[ "frozen" ], [ arms.SKILL_PATH ], NO_START )
    with_   = repo[ "trees" ].create( "run-with", repo[ "frozen" ], [], NO_START )
    assert ( repo[ "trees" ].exists( without, arms.SKILL_PATH ), repo[ "trees" ].exists( with_, arms.SKILL_PATH ) ) == ( False, True )
    assert repo[ "trees" ].exists( without, "CLAUDE.md" )


def test_create_removes_a_single_file_and_tolerates_a_path_that_is_already_absent( repo ):
    path = repo[ "trees" ].create( "run1", repo[ "frozen" ], [ "CLAUDE.md", "no/such/path" ], NO_START )
    assert repo[ "trees" ].exists( path, "CLAUDE.md" ) is False


def test_create_refuses_a_remove_path_that_leaves_the_tree( repo ):
    ( repo[ "root" ] / "outside.txt" ).write_text( "keep" )
    with pytest.raises( err.HarnessError ) as caught: repo[ "trees" ].create( "run1", repo[ "frozen" ], [ "../../../outside.txt" ], NO_START )
    assert caught.value.code == err.WORKTREE_NOT_READY
    assert ( repo[ "root" ] / "outside.txt" ).read_text() == "keep"
    assert ( repo[ "root" ] / worktree.BASE_DIR / "run1" ).exists() is False


def test_create_refuses_a_remove_path_into_a_sibling_tree_whose_name_starts_with_its_own( repo ):
    sibling = repo[ "root" ] / worktree.BASE_DIR / "run1-extra"
    sibling.mkdir( parents=True )
    ( sibling / "built.js" ).write_text( "keep" )
    with pytest.raises( err.HarnessError ) as caught: repo[ "trees" ].create( "run1", repo[ "frozen" ], [ "../run1-extra" ], NO_START )
    assert caught.value.code == err.WORKTREE_NOT_READY
    assert ( sibling / "built.js" ).read_text() == "keep"


def test_create_provisions_the_venv_and_the_artifacts_in_the_new_tree( repo ):
    path = repo[ "trees" ].create( "run1", repo[ "frozen" ], [], NO_START )
    assert ( repo[ "venv" ].paths, repo[ "artifacts" ].paths ) == ( [ path ], [ path ] )


@pytest.mark.parametrize( "which", [ "venv", "artifacts" ] )
def test_create_refuses_a_tree_a_provisioner_did_not_ready( repo, which ):
    trees = worktree.Worktrees( str( repo[ "root" ] ), venv=Provisioner( "failed" if which == "venv" else "ok" ), artifacts=Provisioner( "failed" if which == "artifacts" else "ok" ), clean=cleaned )
    with pytest.raises( err.HarnessError ) as caught: trees.create( "run1", repo[ "frozen" ], [], NO_START )
    assert caught.value.code == err.WORKTREE_NOT_READY and which in caught.value.detail and "stub failed" in caught.value.detail
    assert os.path.exists( os.path.join( str( repo[ "root" ] ), worktree.BASE_DIR, "run1" ) ) is False
    assert repo[ "trees" ].create( "run1", repo[ "frozen" ], [], NO_START ).endswith( "run1" )


def test_create_refuses_a_taken_path_and_leaves_it_alone( repo ):
    first = repo[ "trees" ].create( "run1", repo[ "frozen" ], [], NO_START )
    open( os.path.join( first, worktree.CLIENT_ROOT, "built.js" ), "w" ).close()
    with pytest.raises( err.HarnessError ) as caught: repo[ "trees" ].create( "run1", repo[ "frozen" ], [], NO_START )
    assert caught.value.code == err.WORKTREE_EXISTS
    assert "built.js" in repo[ "trees" ].client_files( first )


def test_create_lets_git_refuse_an_unknown_commit( repo ):
    with pytest.raises( RuntimeError ): repo[ "trees" ].create( "run1", "0" * 40, [], NO_START )


def test_the_default_provisioners_are_the_shared_ones():
    from cosa.utils.worktree_artifacts import provision_worktree_artifacts
    from cosa.utils.worktree_venv import provision_worktree_venv
    trees = worktree.Worktrees( "/x" )
    assert ( trees.venv, trees.artifacts, trees.clean ) == ( provision_worktree_venv, provision_worktree_artifacts, clean_plan.clean )


def test_a_relative_repo_root_still_gives_an_absolute_tree_path( repo, monkeypatch ):
    monkeypatch.chdir( repo[ "root" ] )
    path = worktree.Worktrees( ".", venv=repo[ "venv" ], artifacts=repo[ "artifacts" ], clean=cleaned ).create( "run1", repo[ "frozen" ], [], NO_START )
    assert path == os.path.join( os.path.realpath( repo[ "root" ] ), worktree.BASE_DIR, "run1" )


def test_remove_deletes_the_tree_and_refuses_a_path_that_is_not_one( repo ):
    path = repo[ "trees" ].create( "run1", repo[ "frozen" ], [], NO_START )
    repo[ "trees" ].remove( path )
    assert os.path.exists( path ) is False
    with pytest.raises( RuntimeError ): repo[ "trees" ].remove( path )


PLUGIN_SKILL = "plugins/lupin-reuse/skills/reuse-reviewer"


@pytest.fixture
def linked_repo( tmp_path ):
    """Build a repository whose skill path is a symlink to the plugin's copy, as in Lupin."""
    ( tmp_path / PLUGIN_SKILL ).mkdir( parents=True )
    ( tmp_path / PLUGIN_SKILL / "SKILL.md" ).write_text( "plugin skill" )
    ( tmp_path / arms.SKILL_PATH ).parent.mkdir( parents=True )
    os.symlink( "../../" + PLUGIN_SKILL, tmp_path / arms.SKILL_PATH )
    ( tmp_path / "outside-target" ).mkdir()
    ( tmp_path / "outside-target" / "keep.txt" ).write_text( "keep" )
    write_files( tmp_path, host_files() )
    git_in( tmp_path, "init", "-q", "-b", "main" )
    git_in( tmp_path, "add", "." )
    git_in( tmp_path, "commit", "-q", "-m", "linked" )
    return { "root" : tmp_path, "frozen" : git_in( tmp_path, "rev-parse", "HEAD" ),
             "trees" : worktree.Worktrees( str( tmp_path ), venv=Provisioner(), artifacts=Provisioner(), clean=cleaned ) }


def test_removing_the_skill_through_its_symlink_removes_the_link_and_keeps_the_plugin_copy( linked_repo ):
    path = linked_repo[ "trees" ].create( "run1", linked_repo[ "frozen" ], [ arms.SKILL_PATH ], NO_START )
    assert os.path.lexists( os.path.join( path, arms.SKILL_PATH ) ) is False
    assert open( os.path.join( path, PLUGIN_SKILL, "SKILL.md" ) ).read() == "plugin skill"


def test_removing_a_symlink_that_points_out_of_the_tree_removes_only_the_link( linked_repo ):
    outside = str( linked_repo[ "root" ] / "outside-target" )
    tree    = linked_repo[ "trees" ].create( "run1", linked_repo[ "frozen" ], [], NO_START )
    os.symlink( outside, os.path.join( tree, "escape" ) )
    linked_repo[ "trees" ]._remove( tree, "escape" )
    assert ( os.path.lexists( os.path.join( tree, "escape" ) ), open( os.path.join( outside, "keep.txt" ) ).read() ) == ( False, "keep" )


def test_a_remove_path_through_a_symlinked_folder_that_leaves_the_tree_is_refused( linked_repo ):
    outside = str( linked_repo[ "root" ] / "outside-target" )
    tree    = linked_repo[ "trees" ].create( "run1", linked_repo[ "frozen" ], [], NO_START )
    os.symlink( outside, os.path.join( tree, "escape" ) )
    with pytest.raises( err.HarnessError ) as caught: linked_repo[ "trees" ]._remove( tree, "escape/keep.txt" )
    assert caught.value.code == err.WORKTREE_NOT_READY
    assert open( os.path.join( outside, "keep.txt" ) ).read() == "keep"


# The start commit, the notes folder and the lock (build step 3), and the removals and scrubs it is made of (steps 4 and 5).


def test_the_starting_state_is_one_commit_and_the_start_ref_names_it( repo ):
    path = repo[ "trees" ].create( "run1", repo[ "frozen" ], [ arms.SKILL_PATH ], NO_START )
    head = git_in( path, "rev-parse", "HEAD" )
    assert ( git_in( path, "rev-list", "--count", "HEAD" ), git_in( path, "rev-parse", worktree.START_REF ), git_in( path, "log", "-1", "--format=%s" ) ) == ( "1", head, worktree.START_MESSAGE )
    assert git_in( path, "status", "--porcelain" ) == ""
    assert "lupin@localhost" in git_in( path, "log", "-1", "--format=%ae" )


def test_the_start_ref_is_the_trees_own_and_not_seen_from_the_main_checkout( repo ):
    repo[ "trees" ].create( "run1", repo[ "frozen" ], [], NO_START )
    with pytest.raises( subprocess.CalledProcessError ): git_in( repo[ "root" ], "rev-parse", "--verify", worktree.START_REF )


def test_a_tree_cut_from_the_start_commit_holds_only_the_host_client_the_plan_and_the_notes_folder( repo ):
    path  = repo[ "trees" ].create( "run1", repo[ "frozen" ], [ arms.SKILL_PATH ], NO_START )
    crew  = str( repo[ "root" ] / worktree.BASE_DIR / "crew1" )
    git_in( repo[ "root" ], "worktree", "add", "-q", "--detach", crew, git_in( path, "rev-parse", "HEAD" ) )
    assert repo[ "trees" ].client_files( crew ) == list( worktree.HOST_FILES )
    assert open( os.path.join( crew, clean_plan.CLEAN_PATH ) ).read() == "clean: " + PLAN
    assert open( os.path.join( crew, start_tree.NOTES_README ) ).read() == start_tree.NOTES_TEXT
    assert ( os.path.exists( os.path.join( crew, arms.SKILL_PATH ) ), os.path.exists( os.path.join( crew, worktree.CLIENT_ROOT, "html/old.html" ) ) ) == ( False, False )


def test_the_tree_is_locked_with_a_reason_that_is_neither_a_seats_nor_a_jobs( repo ):
    from cosa.agents.shared import worktree_reaper
    path    = repo[ "trees" ].create( "run1", repo[ "frozen" ], [], NO_START )
    listing = git_in( repo[ "root" ], "worktree", "list", "--porcelain" )
    assert f"locked {worktree.LOCK_PREFIX}run1" in listing
    assert not worktree.LOCK_PREFIX.startswith( ( worktree_reaper.SEAT_LOCK_PREFIX, worktree_reaper.JOB_LOCK_PREFIX ) )
    assert path


def test_the_janitor_skips_the_tree_even_when_it_is_idle_past_the_threshold( repo ):
    from cosa.agents.shared import worktree_reaper
    path    = repo[ "trees" ].create( "run1", repo[ "frozen" ], [], NO_START )
    drained = []
    outcome = worktree_reaper.reconcile_worktrees( sandbox_root=str( repo[ "root" ] / worktree.BASE_DIR ), project_root=str( repo[ "root" ] ), age_threshold_hours=0,
                                                   age_fn=lambda tree: 10 ** 6, drain_fn=lambda *args, **kwargs: drained.append( args ), cwds_fn=lambda: set() )
    assert { "path" : path, "reason" : "locked" } in outcome[ "skipped" ] and drained == [] and os.path.isdir( path )


def test_remove_deletes_a_locked_tree( repo ):
    path = repo[ "trees" ].create( "run1", repo[ "frozen" ], [], NO_START )
    repo[ "trees" ].remove( path )
    assert os.path.exists( path ) is False and worktree.LOCK_PREFIX not in git_in( repo[ "root" ], "worktree", "list", "--porcelain" )


def test_create_refuses_a_commit_without_the_build_plan_and_removes_the_tree( tmp_path ):
    files = host_files()
    del files[ clean_plan.SOURCE ]
    trees, frozen = make_repo( tmp_path, files )
    with pytest.raises( err.HarnessError ) as caught: trees.create( "run1", frozen, [], NO_START )
    assert caught.value.code == err.WORKTREE_NOT_READY and clean_plan.SOURCE in caught.value.detail
    assert ( tmp_path / worktree.BASE_DIR / "run1" ).exists() is False


def test_a_plan_the_cleaner_refuses_refuses_the_tree_and_removes_it( repo ):
    def refusing( text ): raise err.HarnessError( err.PLAN_NOT_CLEAN, "a rule did not fit" )
    trees = worktree.Worktrees( str( repo[ "root" ] ), venv=Provisioner(), artifacts=Provisioner(), clean=refusing )
    with pytest.raises( err.HarnessError ) as caught: trees.create( "run1", repo[ "frozen" ], [], NO_START )
    assert caught.value.code == err.PLAN_NOT_CLEAN and ( repo[ "root" ] / worktree.BASE_DIR / "run1" ).exists() is False


@pytest.fixture
def records_repo( tmp_path ):
    """Build a repository with records, a harness, wiki pages, an index and a page naming a tool."""
    files = { **host_files(),
              "TODO.md" : "todo\n", "src/rnd/plan.md" : "the study\n",
              f"{start_tree.HARNESS_DIR}/__init__.py" : "", f"{start_tree.HARNESS_DIR}/commands.py" : "def run(): pass\n", f"{start_tree.HARNESS_DIR}/arms.py" : "ARMS = 4\n",
              "src/docs/wiki/capabilities/reuse-run-harness.md" : "# The harness\n", "src/docs/wiki/capabilities/other.md" : "# Other\n",
              "src/docs/wiki/INDEX.md" : "# Index\n\n- [harness](capabilities/reuse-run-harness.md) the harness\n- [other](capabilities/other.md) other\n",
              "src/docs/guide.md" : "# Guide\n\nCall check_exists first.\nIt answers fast.\n\nKeep this.\n",
              "src/tool.py" : "def check_exists(): pass\n", "linked.md" : "x" }
    trees, frozen = make_repo( tmp_path, { name : text for name, text in files.items() if name != "linked.md" } )
    os.symlink( "src/docs/guide.md", tmp_path / "linked.md" )
    git_in( tmp_path, "add", "." )
    git_in( tmp_path, "commit", "-q", "-m", "with a markdown link" )
    return { "root" : tmp_path, "trees" : trees, "frozen" : git_in( tmp_path, "rev-parse", "HEAD" ) }


RECORDS = [ "TODO.md", "src/rnd", f"{start_tree.HARNESS_DIR}/*", "src/docs/wiki/capabilities/reuse-run-harness*" ]
SPARED  = { "spared" : [ f"{start_tree.HARNESS_DIR}/__init__.py", f"{start_tree.HARNESS_DIR}/commands.py" ], "scrub" : [ "check_exists" ], "checks" : [] }


def test_remove_patterns_take_every_tracked_match_but_the_spared_paths( records_repo ):
    path = records_repo[ "trees" ].create( "run1", records_repo[ "frozen" ], RECORDS, SPARED )
    gone = [ name for name in ( "TODO.md", "src/rnd/plan.md", f"{start_tree.HARNESS_DIR}/arms.py", "src/docs/wiki/capabilities/reuse-run-harness.md" ) if os.path.exists( os.path.join( path, name ) ) ]
    kept = [ name for name in SPARED[ "spared" ] + [ "src/docs/wiki/capabilities/other.md" ] if os.path.exists( os.path.join( path, name ) ) ]
    assert ( gone, kept ) == ( [], SPARED[ "spared" ] + [ "src/docs/wiki/capabilities/other.md" ] )


def test_a_page_loses_the_block_that_names_a_scrub_word_and_an_index_loses_the_line_to_a_removed_page( records_repo ):
    path = records_repo[ "trees" ].create( "run1", records_repo[ "frozen" ], RECORDS, SPARED )
    assert open( os.path.join( path, "src/docs/guide.md" ) ).read() == "# Guide\n\n\nKeep this.\n"
    assert open( os.path.join( path, "src/docs/wiki/INDEX.md" ) ).read() == "# Index\n\n- [other](capabilities/other.md) other\n"
    assert open( os.path.join( path, "src/tool.py" ) ).read() == "def check_exists(): pass\n"


def test_a_symlinked_markdown_file_is_not_scrubbed_through_its_link( records_repo ):
    path = records_repo[ "trees" ].create( "run1", records_repo[ "frozen" ], [], { **SPARED, "scrub" : [ "the study" ] } )
    assert os.path.islink( os.path.join( path, "linked.md" ) ) and open( os.path.join( path, "src/rnd/plan.md" ) ).read() == ""


def test_a_start_that_names_a_search_word_outside_its_keep_entries_is_refused_and_the_tree_removed( records_repo ):
    start = { **SPARED, "checks" : [ { "search" : [ "CHECK_EXISTS" ], "keep" : [ "*.py" ] }, { "search" : [ "# Other", "capabilities/other" ], "keep" : [] } ] }
    with pytest.raises( err.HarnessError ) as caught: records_repo[ "trees" ].create( "run1", records_repo[ "frozen" ], RECORDS, start )
    assert caught.value.code == err.START_LEAKS and caught.value.detail.startswith( "2 files" )
    assert "src/docs/wiki/INDEX.md" in caught.value.detail and "capabilities/other.md" in caught.value.detail and "src/tool.py" not in caught.value.detail
    assert ( records_repo[ "root" ] / worktree.BASE_DIR / "run1" ).exists() is False


def test_a_start_whose_search_words_are_kept_where_they_stay_is_committed( records_repo ):
    start = { **SPARED, "checks" : [ { "search" : [ "check_exists" ], "keep" : [ "*.py" ] } ] }
    path  = records_repo[ "trees" ].create( "run1", records_repo[ "frozen" ], RECORDS, start )
    assert git_in( path, "grep", "-l", "-i", "check_exists", "HEAD" ) == "HEAD:src/tool.py"


def test_a_search_git_cannot_run_raises_and_does_not_read_as_no_leak( records_repo ):
    with pytest.raises( RuntimeError ) as caught: records_repo[ "trees" ].create( "run1", records_repo[ "frozen" ], [], { **SPARED, "checks" : [ { "search" : [], "keep" : [] } ] } )
    assert "git grep failed" in str( caught.value ) and ( records_repo[ "root" ] / worktree.BASE_DIR / "run1" ).exists() is False


def test_the_runs_settings_file_turns_the_switch_on_and_changes_no_other_line( repo ):
    path = repo[ "trees" ].create( "run1", repo[ "frozen" ], [], NO_START )
    with open( os.path.join( path, worktree.SETTINGS_FILE ) ) as f: assert f.read() == switched( SETTINGS )
    assert git_in( path, "show", f"{worktree.START_REF}:{worktree.SETTINGS_FILE}" ).splitlines()[ 2 ] == worktree.SWITCH_TO


@pytest.mark.parametrize( "lines", [ "", "cj flow persistence keep mock jobs = true\n", f"{worktree.SWITCH_FROM}\n{worktree.SWITCH_FROM}\n",
                                     f"{worktree.SWITCH_FROM}\nCJ Flow Persistence Keep Mock Jobs: false\n", f"# {worktree.SWITCH_FROM}\n" ] )
def test_create_refuses_a_switch_not_set_by_its_one_line( tmp_path, lines ):
    trees, sha = make_repo( tmp_path, { **host_files(), worktree.SETTINGS_FILE : f"[block]\n{lines}" } )
    with pytest.raises( err.HarnessError ) as caught: trees.create( "run1", sha, [], NO_START )
    assert caught.value.code == err.WORKTREE_NOT_READY and "switch" in caught.value.detail
    assert not os.path.exists( os.path.join( str( tmp_path ), worktree.BASE_DIR, "run1" ) )


@pytest.mark.parametrize( "lines", [ "", f"{worktree.PREDICTION_TO}\n", f"{worktree.PREDICTION_FROM}\n{worktree.PREDICTION_FROM}\n" ] )
def test_create_refuses_a_prediction_switch_not_set_by_its_one_line( tmp_path, lines ):
    trees, sha = make_repo( tmp_path, { **host_files(), worktree.SETTINGS_FILE : f"[block]\n{worktree.SWITCH_FROM}\n{lines}" } )
    with pytest.raises( err.HarnessError ) as caught: trees.create( "run1", sha, [], NO_START )
    assert caught.value.code == err.WORKTREE_NOT_READY and "prediction engine" in caught.value.detail


@pytest.mark.parametrize( "arm", arms.ARMS )
def test_every_arms_run_server_reads_the_prediction_engine_off( tmp_path, arm ):
    with open( os.path.join( cu.get_project_root(), worktree.SETTINGS_FILE ), encoding="utf-8" ) as f: real = f.read()
    trees, sha = make_repo( tmp_path, { **host_files(), worktree.SETTINGS_FILE : real } )
    config = arms.start_of( arm )
    path   = trees.create( arm, sha, config[ "remove_paths" ], NO_START )
    parsed = configparser.RawConfigParser( strict=False, delimiters=( "=", ) )
    parsed.read( os.path.join( path, worktree.SETTINGS_FILE ), encoding="utf-8" )
    found = { parsed.get( block, "prediction engine enabled" ) for block in parsed.sections() if parsed.has_option( block, "prediction engine enabled" ) }
    assert found == { "false" }


def test_create_refuses_a_commit_without_the_settings_file( tmp_path ):
    files = host_files()
    del files[ worktree.SETTINGS_FILE ]
    trees, sha = make_repo( tmp_path, files )
    with pytest.raises( err.HarnessError ) as caught: trees.create( "run1", sha, [], NO_START )
    assert caught.value.code == err.WORKTREE_NOT_READY and worktree.SETTINGS_FILE in caught.value.detail


def test_the_real_settings_file_holds_the_switch_line_once_under_the_key_the_server_reads():
    from cosa.rest.job_persistence import MOCK_JOB_HISTORY_KEY
    with open( os.path.join( cu.get_project_root(), worktree.SETTINGS_FILE ), encoding="utf-8" ) as f: text = f.read()
    assert worktree.SWITCH_LINE.findall( text ) == [ worktree.SWITCH_FROM ] and worktree.SWITCH_FROM.startswith( f"{MOCK_JOB_HISTORY_KEY} =" )


def test_the_builders_plan_states_the_nine_files_the_run_tree_holds():
    assert "holds those nine files at the start." in clean_plan.clean( PLAN ) and len( worktree.HOST_FILES ) == 9


def test_the_start_commit_has_no_parent_and_the_frozen_commit_is_named_beside_it( repo ):
    path = repo[ "trees" ].create( "run1", repo[ "frozen" ], [], NO_START )
    assert git_in( path, "rev-list", "--parents", "-n", "1", "HEAD" ).split() == [ git_in( path, "rev-parse", worktree.START_REF ) ]
    assert git_in( path, "rev-parse", worktree.FROZEN_REF ) == repo[ "frozen" ]


CLIENT_REPO = {
    f"{worktree.CLIENT_ROOT}/js/app/panes/TaskPane.ts"       : "export class TaskPane {}\n",
    f"{worktree.CLIENT_ROOT}/js/notifications.js"            : "the old client\n",
    "src/tests/unit/test_pane_reads_the_client.py"           : "from cosa.utils.util import get_project_root\nOPEN = 'js/notifications.js'\n",
    "src/tests/unit/test_the_server_door.py"                 : "from cosa.rest import routers\n# notifications.js calls this\n",
    "src/tests/unit/test_of_nothing_client.py"               : "x = 1\n",
    "src/tests/experiment_acceptance/test_page.py"           : "PAGE = 'notifications.js'\n",
    "src/tests/unit/multiplexer/no_names.test.ts"            : "it\n",
    "src/docs/wiki/capabilities/the-pane.md"                 : "---\npins:\n  - src.lupin_app.static.js.app.panes.TaskPane.TaskPane@1\n---\n# Pane\n",
    "src/docs/wiki/capabilities/the-sign-in-page.md"         : "---\npins:\n  - src.lupin_app.static.html.auth.js.auth.login@1\n---\n# Sign in\n",
    "src/docs/wiki/INDEX.md"                                 : "- [[the-pane]] pane (the-pane.md)\n- [[the-sign-in-page]] sign in\n",
    "src/docs/websocket-events.md"                           : "# Events\n\n- `ping` is answered.\n- `TaskPane.ts` listens.\n",
    "src/cosa/rest/pages.py"                                 : "PAGE = 'js/notifications.js'\n",
}


def test_tests_and_pages_about_the_client_leave_and_server_tests_and_server_docs_stay( tmp_path ):
    trees, sha = make_repo( tmp_path, { **host_files(), **CLIENT_REPO } )
    path = trees.create( "run1", sha, start_tree.CLIENT_PATHS, NO_START )
    kept = set( git_in( path, "ls-files" ).splitlines() ) & set( CLIENT_REPO )
    assert kept == { "src/tests/unit/test_the_server_door.py", "src/tests/unit/test_of_nothing_client.py", "src/tests/experiment_acceptance/test_page.py",
                     "src/docs/wiki/capabilities/the-sign-in-page.md", "src/docs/wiki/INDEX.md", "src/docs/websocket-events.md", "src/cosa/rest/pages.py" }
    assert git_in( path, "cat-file", "blob", worktree.REMOVED_REF ).splitlines() == [ "src/docs/wiki/capabilities/the-pane.md", "src/tests/unit/test_pane_reads_the_client.py" ]
    with open( os.path.join( path, "src/docs/websocket-events.md" ) ) as f: assert f.read() == "# Events\n\n- `ping` is answered.\n"
    with open( os.path.join( path, "src/docs/wiki/INDEX.md" ) ) as f: assert f.read() == "- [[the-sign-in-page]] sign in\n"


@pytest.mark.parametrize( "leaking", [ "src/notes-on-the-client.txt", "src/scripts/open_it.sh", "src/tests/experiment_notes/x.txt" ] )
def test_a_kept_file_naming_a_client_module_refuses_the_start( tmp_path, leaking ):
    files = { **host_files(), **CLIENT_REPO, leaking : "see js/app/panes/TaskPane.ts\n" }
    if leaking.startswith( "src/tests/" ): files[ leaking ] = "from lupin_app import main\n" + files[ leaking ]
    trees, sha = make_repo( tmp_path, files )
    if leaking.startswith( "src/tests/" ):
        assert os.path.exists( os.path.join( trees.create( "run1", sha, [], NO_START ), leaking ) )
        return
    with pytest.raises( err.HarnessError ) as caught: trees.create( "run1", sha, [], NO_START )
    assert caught.value.code == err.START_LEAKS and leaking in caught.value.detail
    assert not os.path.exists( os.path.join( str( tmp_path ), worktree.BASE_DIR, "run1" ) )


def test_a_client_file_name_that_the_host_or_every_project_uses_is_not_looked_for():
    tracked = [ f"{worktree.CLIENT_ROOT}/{name}" for name in ( "js/app/index.ts", "js/app/auth.js", "js/app/panes/TaskPane.ts", "images/a.png", "html/auth/js/auth.js" ) ]
    names   = start_tree.client_names( tracked, worktree.CLIENT_ROOT, worktree.HOST_FILES )
    assert names == ( "TaskPane.ts", "images/a.png", "js/app", "js/app/auth.js", "js/app/index.ts", "js/app/panes", "js/app/panes/TaskPane.ts" )
    assert start_tree.name_pattern( () ) is None and start_tree.name_pattern( names ).search( "xTaskPane.ts TaskPane.tsx" ) is None


def test_a_search_for_client_names_git_cannot_run_raises( records_repo, tmp_path_factory ):
    outside = str( tmp_path_factory.mktemp( "no-repo" ) )
    with pytest.raises( RuntimeError ) as caught: records_repo[ "trees" ]._client_leaks( outside, ( "x.js", ) )
    assert "git grep failed" in str( caught.value )


def test_a_test_that_is_a_link_is_read_as_empty_and_stays( tmp_path ):
    link = "src/tests/unit/test_a_link.py"
    trees, sha = make_repo( tmp_path, { **host_files(), **CLIENT_REPO } )
    os.symlink( "test_pane_reads_the_client.py", tmp_path / link )
    git_in( tmp_path, "add", link )
    git_in( tmp_path, "commit", "-q", "-m", "a link" )
    path = trees.create( "run1", git_in( tmp_path, "rev-parse", "HEAD" ), [], NO_START )
    assert os.path.islink( os.path.join( path, link ) )


def test_every_picture_and_archive_leaves_the_start_and_is_listed( tmp_path ):
    pictures = { "io/shots/old-client.PNG" : "x", "src/docs/images/a.svg" : "<svg/>\n", "src/tests/fixtures/pack.zip" : "x" }
    trees, sha = make_repo( tmp_path, { **host_files(), **pictures, "src/conf/warmup.mp3" : "x" } )
    path = trees.create( "run1", sha, [], NO_START )
    kept = set( git_in( path, "ls-files" ).splitlines() )
    assert not kept & set( pictures ) and "src/conf/warmup.mp3" in kept
    assert git_in( path, "cat-file", "blob", worktree.REMOVED_REF ).splitlines() == sorted( pictures )


def test_a_picture_the_removals_spare_refuses_the_start( tmp_path ):
    spared = f"{start_tree.HARNESS_DIR}/shot.png"
    trees, sha = make_repo( tmp_path, { **host_files(), spared : "x" } )
    with pytest.raises( err.HarnessError ) as caught: trees.create( "run1", sha, [], NO_START )
    assert caught.value.code == err.START_LEAKS and spared in caught.value.detail
