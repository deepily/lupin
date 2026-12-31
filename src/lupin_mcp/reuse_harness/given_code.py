"""
The code a run started with, as the duplicate scorer takes it.

A run's tree starts with the host and the shared library in its client folder (see worktree). That code is existing code.
The scorer must neither count it as written by the run, nor miss a run's definition that copies it.
The definitions are read from the start commit, so what the run changed or deleted afterwards does not alter them.
"""
import pathlib
import tempfile

from cosa.repo.duplicate_check import extract
from lupin_mcp.reuse_harness.gitrepo import GitRepo
from lupin_mcp.reuse_harness.worktree import CLIENT_ROOT, HOST_FILES, START_REF


def given_definitions( tree ):
    """
    Extract every definition of the script files a run's tree started with.

    Requires:
        - tree is a run's worktree, so it has START_REF, and that commit holds every script file of HOST_FILES
        - node and the typescript package are reachable, as extract.extract_script needs them

    Ensures:
        - returns definition records with origin "server", the file relative to the tree, as score_run takes them in given_defs
        - each file is read at START_REF, not from the working tree

    Raises:
        - RuntimeError from git if the tree has no START_REF or that commit lacks a file
        - DuplicateCheckError EXTRACT_INCOMPLETE if a file is read only in part
    """
    repo  = GitRepo( tree )
    start = repo.resolve( START_REF )
    with tempfile.TemporaryDirectory( prefix="reuse-given-" ) as scratch:
        root, files = pathlib.Path( scratch ).resolve(), []
        for relative in HOST_FILES:
            if not relative.endswith( extract.SCRIPT_SUFFIXES ): continue
            name   = f"{CLIENT_ROOT}/{relative}"
            target = root / name
            target.parent.mkdir( parents=True, exist_ok=True )
            target.write_bytes( repo.file_at( start, name ).encode( "utf-8" ) )
            files.append( target )
        report = extract.extract_tree( root, files, "server" )
    extract.completeness( report )
    return report[ "definitions" ]
