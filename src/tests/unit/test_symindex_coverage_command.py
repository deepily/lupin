"""
The index `coverage` command compares the files the index selects with what git tracks.

The tree is a real git repository under tmp_path, with a Dart and a Python half, and one file per kind of exclusion.

Venue: :7999 (unit, no server, tmp_path only).
"""
import json
import subprocess

import pytest

import cosa.repo.symindex.__main__ as cli
from cosa.repo.symindex.spec import IndexSpec

KEPT     = [ "lib/a.dart", "lib/deep/b.dart", "tool/c.dart", "src/scripts/d.py" ]
LEFT_OUT = [ "lib/x.g.dart", "lib/generated/y.dart", "test/z_test.dart", "README.md" ]
ARGS     = [ "--dirs", "lib", "tool/", "src/scripts", "--suffixes", ".dart", ".py", "--exclude-dirs", "generated", "--exclude-suffixes", ".g.dart" ]


def git( root, *args ):
    subprocess.run( [ "git", "-C", str( root ), *args ], check=True, capture_output=True )


@pytest.fixture
def tree( tmp_path, monkeypatch ):
    """A tracked tree whose index spec matches ARGS; a test changes one side to differ."""
    root = tmp_path / "app"
    for rel in KEPT + LEFT_OUT:
        ( root / rel ).parent.mkdir( parents=True, exist_ok=True )
        ( root / rel ).write_text( "x\n" )
    git( root, "init", "-q" )
    git( root, "add", "-A" )
    held = { "skip": frozenset( { "generated" } ) }

    def spec_of( where, config=None, name=None ):
        return IndexSpec( root, "app", [ root / "src" / "scripts" ], [], [ root / "lib", root / "tool" ], root, held[ "skip" ] )

    monkeypatch.setattr( cli, "spec_for", spec_of )
    monkeypatch.setattr( cli, "repo_keys", lambda where: ( None, "app" ) )
    return root, held


def run( root, capsys, args=None ):
    """Ensures: returns ( exit code, the printed report ); args None means ARGS."""
    code = cli.main( [ "coverage", "--root", str( root ), *( ARGS if args is None else args ) ] )
    return code, json.loads( capsys.readouterr().out )


def test_a_matching_tree_exits_zero_with_two_empty_differences( tree, capsys ):
    code, gap = run( tree[ 0 ], capsys )
    assert code == 0
    assert gap == { "indexed": 4, "tracked": 4, "only_in_index": [], "only_in_git": [] }


def test_a_file_git_does_not_track_is_only_in_the_index( tree, capsys ):
    ( tree[ 0 ] / "lib" / "new.dart" ).write_text( "x\n" )
    code, gap = run( tree[ 0 ], capsys )
    assert code == 1 and gap[ "only_in_index" ] == [ "lib/new.dart" ] and gap[ "only_in_git" ] == []


def test_a_tracked_file_missing_from_disk_is_only_in_git( tree, capsys ):
    ( tree[ 0 ] / "tool" / "c.dart" ).unlink()
    code, gap = run( tree[ 0 ], capsys )
    assert code == 1 and gap[ "only_in_git" ] == [ "tool/c.dart" ] and gap[ "only_in_index" ] == []


def test_the_index_settings_play_no_part_in_the_git_side( tree, capsys ):
    root, held = tree
    held[ "skip" ] = frozenset( { "generated", "deep" } )
    code, gap = run( root, capsys )
    assert code == 1 and gap[ "only_in_git" ] == [ "lib/deep/b.dart" ]


@pytest.mark.parametrize( "dropped, extra", [ ( "--exclude-dirs", "lib/generated/y.dart" ), ( "--exclude-suffixes", "lib/x.g.dart" ) ] )
def test_each_exclusion_argument_is_what_keeps_its_file_off_the_git_side( tree, capsys, dropped, extra ):
    at   = ARGS.index( dropped )
    args = ARGS[ :at ] + ARGS[ at + 2: ]
    root, held = tree
    code, gap  = run( root, capsys, args )
    assert code == 1 and extra in gap[ "only_in_git" ]


def test_an_empty_index_is_not_a_pass( tree, capsys, monkeypatch ):
    root = tree[ 0 ]
    monkeypatch.setattr( cli, "spec_for", lambda *a: IndexSpec( root, "app", [], [], [], root, frozenset() ) )
    code, gap = run( root, capsys, [ "--dirs", "nothing", "--suffixes", ".dart" ] )
    assert code == 1 and gap == { "indexed": 0, "tracked": 0, "only_in_index": [], "only_in_git": [] }


def add_tracked( root, rel ):
    """Write one more file into the tree and track it."""
    ( root / rel ).parent.mkdir( parents=True, exist_ok=True )
    ( root / rel ).write_text( "x\n" )
    git( root, "add", rel )


def test_a_file_the_documentation_scope_would_drop_stays_on_the_git_side( tree, capsys ):
    add_tracked( tree[ 0 ], "src/scripts/test_e.py" )
    code, gap = run( tree[ 0 ], capsys )
    assert code == 0 and ( gap[ "indexed" ], gap[ "tracked" ] ) == ( 5, 5 ), gap


def test_a_folder_whose_name_only_begins_like_a_named_dir_is_not_counted( tree, capsys ):
    add_tracked( tree[ 0 ], "library/s.dart" )                                          # beside lib, which --dirs names
    code, gap = run( tree[ 0 ], capsys )
    assert code == 0 and gap[ "tracked" ] == 4 and gap[ "only_in_git" ] == [], gap
