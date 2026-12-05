"""
Run one merge gate of an onboarded repository, for the `:8000` per-repo test-suite job.

The job runs this module once per gate named in `external repo <name> merge gates`.
Each run checks the requested commit out into a new worktree under the run folder, and runs the gate there.
Then it removes the worktree. The live checkout is never measured, and the run names the commit it measured.

Usage:
    python -m cosa.agents.test_suite.repo_gates --repo <name> --gate <gate> --run-dir <folder> [--ref <commit>] [--base <branch>]

Exit codes: 0 passed, 1 failed, 3 not checked. A run that could not check prints the reason and no summary block,
so the job reads it as not executed.
"""
import argparse
import ast
import os
import pathlib
import shlex
import subprocess
import sys

from cosa.repo import code_health_settings as chs
from cosa.repo.doc_lint import markdown_scope
from cosa.repo.symindex import paths as sym_paths
from cosa.repo.symindex.candidates import errors as cand_errors
from lupin_mcp.reuse_harness.commands import run_command
from lupin_mcp.reuse_needset import errors as needset_errors
from lupin_mcp.reuse_needset import source_at

EXIT_OK          = 0
EXIT_FAILED      = 1
EXIT_NOT_CHECKED = 3
COPY_NAME        = "copy"


class RepoGateError( RuntimeError ):
    """Raised when the gate cannot check: a gate not listed, a bad command, no merge base."""


def summary( total, failed ):
    """
    Build the summary block the test-suite job reads.

    Ensures:
        - returns the lines `Total Tests`, `Passed` and `Failed`, in that order
    """
    return [ f"Total Tests: {total}", f"Passed: {total - failed}", f"Failed: {failed}" ]


def run_doclint( copy, base_sha, lupin_root, out, scope_file=None ):
    """
    Lint the lines the branch changed since its merge base, with the package's linters.

    Requires:
        - copy is the detached worktree; base_sha is the merge base; lupin_root holds the word list
        - scope_file is the repo's markdown scope file relative to its root, or None

    Ensures:
        - each linter of code_health.gate.LINTERS runs once over its files with --changed base_sha and --strict
        - with a scope_file, the Markdown findings are held to the page classes the merge base's copy of it gives
        - prints each linter's report, then the summary block counted in linters
        - returns EXIT_FAILED when any linter leaves a finding on a changed line, else EXIT_OK

    Raises:
        - RuntimeError or OSError from git when a diff or listing fails
        - ScopeError when the scope file at the merge base is malformed
    """
    from code_health.doc_lint import cli
    from code_health.gate import LINTERS, markdown_keep
    keep   = markdown_keep( copy, base_sha, scope_file, out )
    failed = 0
    for description, suffixes, lint_source in LINTERS:
        argv    = [ "--repo-root", str( copy ), "--changed", base_sha, "--strict" ]
        failed += cli.run_linter( description, suffixes, lint_source, argv, out, words_root=lupin_root, keep=keep if ".md" in suffixes else None ) == 1
    out.write( "\n".join( summary( len( LINTERS ), failed ) ) + "\n" )
    return EXIT_FAILED if failed else EXIT_OK


def _git_out( copy, args ):
    """
    Run one git command in copy and return its standard output.

    Ensures:
        - returns git's standard output as text

    Raises:
        - RuntimeError naming the command and git's message when git exits non-zero
    """
    done = subprocess.run( [ "git", "-C", str( copy ) ] + args, capture_output=True, text=True )
    if done.returncode != 0: raise RuntimeError( f"git {' '.join( args )} failed: {done.stderr.strip()}" )
    return done.stdout


def _is_test_path( path, test_dirs ):
    """
    Say whether a repo-relative path is a test file.

    Ensures:
        - True for a path under one of test_dirs, or a file named test_*.py, *_test.py or conftest.py
    """
    name = path.rsplit( "/", 1 )[ -1 ]
    if name == "conftest.py" or name.startswith( "test_" ) or name.endswith( "_test.py" ): return True
    return any( path == d or path.startswith( d.rstrip( "/" ) + "/" ) for d in test_dirs )


def _definitions( source ):
    """
    List the functions and classes of one Python source, with whether each has a docstring.

    Ensures:
        - returns { qualified name: ( line, has docstring ) } for module-level functions and classes, and the methods and classes nested in classes
        - a function or class nested inside a function is not listed, because it cannot be reached from another module
        - returns None when the source does not parse
    """
    try: tree = ast.parse( source )
    except SyntaxError: return None
    found = {}
    def walk( body, prefix ):
        """Ensures: records each definition of body under prefix, and descends into classes only."""
        for node in body:
            if isinstance( node, ( ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef ) ):
                name          = prefix + node.name
                found[ name ] = ( node.lineno, ast.get_docstring( node ) is not None )
                if isinstance( node, ast.ClassDef ): walk( node.body, name + "." )
    walk( tree.body, "" )
    return found


def run_docstring_presence( copy, base_sha, source_dirs, test_dirs, out ):
    """
    Refuse any function or class the branch adds under the source dirs without a docstring.

    The documentation gate lints a docstring that is there; it cannot see one that is absent. This check can.

    Requires:
        - copy is the detached worktree at the commit measured; base_sha is the merge base
        - source_dirs and test_dirs are repo-relative folders, as `index source dirs` and `index test dirs` give them

    Ensures:
        - reads the `.py` files HEAD adds, changes or renames under source_dirs since base_sha; test files are skipped (_is_test_path)
        - a definition is new when its qualified name is absent from the file at base_sha; a renamed file is read at its old path
        - prints one line per new definition without a docstring, and one per changed file that does not parse
        - prints the summary block: one check for the scan, plus one per new definition and one per file that does not parse
        - returns EXIT_FAILED when any new definition lacks a docstring or any changed file does not parse, else EXIT_OK

    Raises:
        - RepoGateError when source_dirs is empty, because checking nothing would read as a pass
        - RuntimeError when git fails
    """
    if not source_dirs: raise RepoGateError( "no source dirs are set (`index source dirs`), so there is nothing to check" )
    raw     = _git_out( copy, [ "diff", "--name-status", "-z", "-M", "--diff-filter=AMR", base_sha, "HEAD", "--" ] + list( source_dirs ) )
    fields  = raw.split( "\0" )
    total   = 1
    failed  = 0
    i       = 0
    while i < len( fields ) - 1:
        status = fields[ i ]
        if status.startswith( "R" ): old, new, i = fields[ i + 1 ], fields[ i + 2 ], i + 3
        else:                        old, new, i = fields[ i + 1 ], fields[ i + 1 ], i + 2
        if not new.endswith( ".py" ) or _is_test_path( new, test_dirs ): continue
        now = _definitions( _git_out( copy, [ "show", f"HEAD:{new}" ] ) )
        if now is None:
            total += 1; failed += 1
            out.write( f"{new}: does not parse, so its definitions cannot be checked\n" )
            continue
        held = {} if status.startswith( "A" ) else ( _definitions( _git_out( copy, [ "show", f"{base_sha}:{old}" ] ) ) or {} )
        for name, ( line, documented ) in sorted( now.items(), key=lambda kv: kv[ 1 ][ 0 ] ):
            if name in held: continue
            total += 1
            if not documented:
                failed += 1
                out.write( f"{new}:{line}: {name} has no docstring\n" )
    out.write( "\n".join( summary( total, failed ) ) + "\n" )
    return EXIT_FAILED if failed else EXIT_OK


def run_reuse( copy, checkout, run_dir, base, out, since=None, shortlist_since=None ):
    """
    Judge the reuse outcome lines the branch adds, against the repo's own call log.

    Requires:
        - run_dir is a writable folder; base is a branch name or None for the gate's default branches
        - since and shortlist_since are the repo's own commits, or None

    Ensures:
        - runs lupin_mcp.reuse_merge_gate from the merge base, reading the data folder of checkout, never of the copy
        - refusals.jsonl is written to run_dir only
        - since exempts the lines and definitions added before it; shortlist_since turns the shortlist check on after it; None leaves each as the merge base reads it
        - returns the gate's exit code: EXIT_OK, EXIT_FAILED, or EXIT_NOT_CHECKED with the reason printed

    Raises:
        - CandidateError when the reuse data folder setting is missing
    """
    from lupin_mcp import reuse_merge_gate
    data = sym_paths.data_dir( checkout )
    argv = [ "--root", str( copy ), "--data-dir", str( data ), "--log-dir", str( data / "call-log" ),
             "--refusals-dir", str( run_dir ), "--since-merge-base" ] + ( [ "--base", base ] if base else [] )
    argv += ( [ "--since", since ] if since else [] ) + ( [ "--shortlist-since", shortlist_since ] if shortlist_since else [] )
    return reuse_merge_gate.main( argv, out )


def run_repo_command( copy, command, base_sha, out ):
    """
    Run the repo's own merge gate command in the copy.

    Requires:
        - command is the text of `external repo <name> merge gate command`; `{base}` in it is the merge base

    Ensures:
        - prints the command's output, then a summary block of one check
        - returns EXIT_OK when the command exits 0, else EXIT_FAILED
        - a command that cannot start fails with exit code 127 and the error printed, as run_command reports it
        - the command runs with no time limit of its own; the job's suite budget stops it

    Raises:
        - RepoGateError when the command cannot be split
    """
    try: argv = shlex.split( command.replace( "{base}", base_sha ) )
    except ValueError as e: raise RepoGateError( f"the merge gate command cannot be split: {e}" )
    code, text = run_command( argv, cwd=str( copy ), timeout=None )
    out.write( text + "\n" )
    out.write( f"merge gate command exited {code}\n" )
    out.write( "\n".join( summary( 1, int( code != 0 ) ) ) + "\n" )
    return EXIT_OK if code == 0 else EXIT_FAILED


def run_gate( config, repo, gate, run_dir, ref="HEAD", base=None, lupin_root=None, out=None ):
    """
    Run one listed gate of one repo in a detached copy of the requested commit.

    Requires:
        - config has a ConfigurationManager `get` method; run_dir is a folder this run owns

    Ensures:
        - the gate runs in run_dir/copy, a worktree source_at.ensure_worktree makes and locks at the commit ref names
        - the copy is unlocked and removed afterwards by duplicate_check_daily.release, whatever the gate did
        - prints the repo, the commit measured and the merge base before the gate's own output
        - the docstring-presence gate reads the repo's `index source dirs` and `index test dirs`; blank source dirs refuse it
        - returns the gate's exit code

    Raises:
        - RepoGateError when the gate is not listed for the repo, HEAD of the copy has no merge base with base, or docstring-presence has no source dirs
        - NeedsetError when git does not know the commit or cannot make the worktree
        - CodeHealthSettingError naming the key for a bad or missing setting
    """
    from lupin_mcp import reuse_merge_gate
    from lupin_mcp.duplicate_check_daily import release
    out   = out if out is not None else sys.stdout
    gates = chs.merge_gates( config, repo )
    if gate not in gates: raise RepoGateError( f"{gate!r} is not in {chs.repo_key( repo, chs.MERGE_GATES_KIND )} ({', '.join( gates ) or 'blank'})" )
    checkout = chs.read_required_text( config, chs.repo_key( repo, chs.CHECKOUT_PATH_WORD ) )
    run_dir  = pathlib.Path( run_dir )
    run_dir.mkdir( parents=True, exist_ok=True )
    copy     = run_dir / COPY_NAME
    sha      = source_at.full_sha( checkout, ref )
    source_at.ensure_worktree( checkout, sha, dest=copy )
    try:
        base_sha = reuse_merge_gate.resolve_base( copy, base )
        if base_sha is None: raise RepoGateError( f"{sha} has no merge base with {base or ', '.join( reuse_merge_gate.BASE_CANDIDATES )}" )
        out.write( f"repo {repo} gate {gate}: measured {sha}, merge base {base_sha}\n" )
        if gate == "doclint":  code = run_doclint( copy, base_sha, lupin_root or os.environ.get( "LUPIN_ROOT", "" ), out, chs.markdown_scope_file( config, repo ) )
        elif gate == "reuse":  code = run_reuse( copy, checkout, run_dir, base, out, chs.reuse_merge_gate_since( config, repo ), chs.reuse_shortlist_since( config, repo ) )
        elif gate == "docstring-presence":
            code = run_docstring_presence( copy, base_sha, chs.relative_paths( config, repo, chs.SOURCE_DIRS_KIND ), chs.relative_paths( config, repo, chs.TEST_DIRS_KIND ), out )
        else:                  code = run_repo_command( copy, chs.merge_gate_command( config, repo ), base_sha, out )
    finally:
        release( checkout, copy )
    return code


def main( argv=None, out=None, config=None ):
    """
    Command line: run one gate of one repo.

    Ensures:
        - returns run_gate's exit code
        - returns EXIT_NOT_CHECKED with the reason printed, and no summary block, when the gate could not check

    Raises:
        - SystemExit from argparse for a bad argument
    """
    parser = argparse.ArgumentParser( description="Run one merge gate of an onboarded repository in a detached copy." )
    parser.add_argument( "--repo", required=True )
    parser.add_argument( "--gate", required=True, choices=chs.MERGE_GATE_MENU )
    parser.add_argument( "--run-dir", required=True )
    parser.add_argument( "--ref", default="HEAD" )
    parser.add_argument( "--base", default=None )
    args = parser.parse_args( argv )
    out  = out if out is not None else sys.stdout
    if config is None:
        from cosa.config.configuration_manager import ConfigurationManager
        config = ConfigurationManager( env_var_name="LUPIN_CONFIG_MGR_CLI_ARGS" )
    try: return run_gate( config, args.repo, args.gate, args.run_dir, args.ref, args.base, out=out )
    except ( RepoGateError, markdown_scope.ScopeError, needset_errors.NeedsetError, cand_errors.CandidateError, chs.CodeHealthSettingError, RuntimeError, OSError, subprocess.TimeoutExpired ) as e:
        out.write( f"REFUSING: {e}. Nothing was checked.\n" )
        return EXIT_NOT_CHECKED


if __name__ == "__main__":  # pragma: no cover - thin process entry, main() is tested
    sys.exit( main() )
