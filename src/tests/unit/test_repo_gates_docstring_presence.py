"""
Tests of `repo_gates.run_docstring_presence`, the missing-docstring merge check.

It is the reuse onboarding plan's missing-docstring step.

Every repository is a temporary git repo with real commits; the check reads them through real git.
"""
import io

import pytest

from cosa.agents.test_suite import repo_gates as rg
from cosa.repo import docstring_presence
from tests.unit.test_reuse_merge_gate import git

DOCUMENTED   = 'def documented():\n    """Ensures: nothing."""\n    return 1\n'
UNDOCUMENTED = "def bare():\n    return 1\n"


@pytest.fixture
def repo( tmp_path ):
    """
    Make a repo whose main branch holds src/pkg/old.py.

    Ensures:
        - HEAD is on a new branch `feat`; returns ( path, base sha )
    """
    path = tmp_path / "demo"
    ( path / "src" / "pkg" ).mkdir( parents=True )
    git( path, "init", "-q", "-b", "main" )
    ( path / "src" / "pkg" / "old.py" ).write_text( UNDOCUMENTED + "\nclass Held:\n    def kept( self ):\n        return 2\n", encoding="utf-8" )
    git( path, "add", "." )
    git( path, "commit", "-q", "-m", "base" )
    base = git( path, "rev-parse", "HEAD" ).strip()
    git( path, "checkout", "-q", "-b", "feat" )
    return path, base


def commit( path, files, removed=() ):
    """
    Write the given files, remove the given paths, and commit.

    Ensures:
        - each { relative path: text } is written and each path of removed is removed with git
    """
    for rel, text in files.items():
        target = path / rel
        target.parent.mkdir( parents=True, exist_ok=True )
        target.write_text( text, encoding="utf-8" )
    for rel in removed: git( path, "rm", "-q", rel )
    git( path, "add", "-A" )
    git( path, "commit", "-q", "-m", "change" )


def check( path, base, source_dirs=( "src/pkg", ), test_dirs=( "src/pkg/tests", ) ):
    """Ensures: runs the check and returns ( exit code, printed text )."""
    out  = io.StringIO()
    code = rg.run_docstring_presence( path, base, list( source_dirs ), list( test_dirs ), out )
    return code, out.getvalue()


def test_a_known_bad_range_with_an_undocumented_new_function_is_refused( repo ):
    path, base = repo
    commit( path, { "src/pkg/new.py": DOCUMENTED + "\n" + UNDOCUMENTED } )
    code, text = check( path, base )
    assert code == rg.EXIT_FAILED
    assert "src/pkg/new.py:5: bare has no docstring" in text
    assert "documented" not in text.split( "Total Tests" )[ 0 ]
    assert text.endswith( "Total Tests: 3\nPassed: 2\nFailed: 1\n" )


def test_a_documented_new_function_class_and_async_method_pass( repo ):
    path, base = repo
    source = DOCUMENTED + 'class Fresh:\n    """Ensures: a class."""\n    async def go( self ):\n        """Ensures: a coroutine."""\n'
    commit( path, { "src/pkg/new.py": source } )
    code, text = check( path, base )
    assert code == rg.EXIT_OK
    assert text == "Total Tests: 4\nPassed: 4\nFailed: 0\n"


def test_a_range_that_adds_nothing_passes_with_only_the_scan_counted( repo ):
    path, base = repo
    code, text = check( path, base )
    assert ( code, text ) == ( rg.EXIT_OK, "Total Tests: 1\nPassed: 1\nFailed: 0\n" )


def test_definitions_held_at_the_merge_base_are_exempt_and_a_new_undocumented_method_is_named( repo ):
    path, base = repo
    old = ( path / "src" / "pkg" / "old.py" ).read_text( encoding="utf-8" )
    commit( path, { "src/pkg/old.py": old + "    def added( self ):\n        return 3\n" } )
    code, text = check( path, base )
    assert code == rg.EXIT_FAILED
    assert "Held.added has no docstring" in text
    assert "bare" not in text and "Held.kept" not in text
    assert text.endswith( "Total Tests: 2\nPassed: 1\nFailed: 1\n" )


def test_a_renamed_file_is_read_at_its_old_path_so_its_old_definitions_are_not_new( repo ):
    path, base = repo
    git( path, "mv", "src/pkg/old.py", "src/pkg/moved.py" )
    git( path, "commit", "-q", "-m", "rename" )
    assert "R100" in git( path, "diff", "--name-status", "-M", base, "HEAD" )
    code, text = check( path, base )
    assert ( code, text ) == ( rg.EXIT_OK, "Total Tests: 1\nPassed: 1\nFailed: 0\n" )


def test_test_files_other_suffixes_and_files_outside_the_source_dirs_are_not_read( repo ):
    path, base = repo
    commit( path, { "src/pkg/tests/helper.py": UNDOCUMENTED,
                    "src/pkg/test_thing.py"  : UNDOCUMENTED,
                    "src/pkg/thing_test.py"  : UNDOCUMENTED,
                    "src/pkg/conftest.py"    : UNDOCUMENTED,
                    "src/pkg/notes.txt"      : UNDOCUMENTED,
                    "scripts/tool.py"        : UNDOCUMENTED } )
    code, text = check( path, base )
    assert ( code, text ) == ( rg.EXIT_OK, "Total Tests: 1\nPassed: 1\nFailed: 0\n" )


def test_a_function_nested_in_a_function_is_not_listed_but_a_class_nested_in_a_class_is( repo ):
    path, base = repo
    source = ( 'def outer():\n    """Ensures: one."""\n    def inner():\n        return 1\n    return inner\n'
               'class Box:\n    """Ensures: a box."""\n    class Lid:\n        pass\n' )
    commit( path, { "src/pkg/nest.py": source } )
    code, text = check( path, base )
    assert code == rg.EXIT_FAILED
    assert "Box.Lid has no docstring" in text
    assert "inner" not in text


def test_a_changed_file_that_does_not_parse_fails_and_is_named( repo ):
    path, base = repo
    commit( path, { "src/pkg/broken.py": "def oops(:\n" } )
    code, text = check( path, base )
    assert code == rg.EXIT_FAILED
    assert "src/pkg/broken.py: does not parse" in text
    assert text.endswith( "Total Tests: 2\nPassed: 1\nFailed: 1\n" )


def test_a_file_that_did_not_parse_at_the_merge_base_counts_every_definition_as_new( tmp_path ):
    path = tmp_path / "demo"
    ( path / "src" ).mkdir( parents=True )
    git( path, "init", "-q", "-b", "main" )
    ( path / "src" / "mod.py" ).write_text( "def oops(:\n", encoding="utf-8" )
    git( path, "add", "." )
    git( path, "commit", "-q", "-m", "base" )
    base = git( path, "rev-parse", "HEAD" ).strip()
    commit( path, { "src/mod.py": UNDOCUMENTED } )
    code, text = check( path, base, source_dirs=( "src", ), test_dirs=() )
    assert code == rg.EXIT_FAILED
    assert "src/mod.py:1: bare has no docstring" in text


def test_a_test_dir_given_with_a_trailing_slash_still_matches_and_the_dir_itself_matches():
    assert docstring_presence.is_test_path( "src/pkg/tests/a.py", [ "src/pkg/tests/" ] )
    assert docstring_presence.is_test_path( "src/pkg/tests", [ "src/pkg/tests" ] )
    assert not docstring_presence.is_test_path( "src/pkg/testsuite.py", [ "src/pkg/tests" ] )


def test_no_source_dirs_is_not_checked( repo ):
    path, base = repo
    with pytest.raises( rg.RepoGateError, match="no source dirs" ): check( path, base, source_dirs=() )


def test_a_git_failure_raises_with_the_command_named( repo ):
    path, _base = repo
    with pytest.raises( RuntimeError, match="git diff .* failed" ): check( path, "0" * 40 )


def test_a_definition_under_an_if_or_a_try_is_listed_and_one_nested_in_a_function_is_not():
    source = ( "import sys\nif sys.version_info:\n    def guarded():\n        return 1\n"
               "try:\n    class Tried:\n        def method( self ):\n            '''Ensures: one.'''\n            return 1\nexcept ImportError:\n    pass\n"
               "def outer():\n    '''Ensures: one.'''\n    def inner():\n        return 1\n    return inner\n" )
    assert docstring_presence.definitions( source ) == { "guarded": ( 3, False ), "Tried": ( 6, False ), "Tried.method": ( 7, True ), "outer": ( 12, True ) }
