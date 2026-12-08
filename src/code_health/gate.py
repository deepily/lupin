"""
Run the cheap commit gate inside a repository that Lupin onboarded.

The installed pre-commit hook calls this module. It runs Lupin's own Dart and Markdown linters,
through `cli.run_linter --staged --strict`, over the staged files of each kind.
Staged Python gets two checks. The docstring linter reads the staged lines. A function or class that the commit
adds with no docstring is refused. The merge gate's documentation linters do not read Python.
A Markdown finding whose line carries a `<!-- doc-lint: waive <rule> -- <reason> -->` marker is dropped. The word list
comes from the Lupin checkout that holds this package, because the onboarded repo has none.

Usage:
    python3 -m code_health.gate --hook pre-commit --repo-root <repo> --lupin-root <lupin checkout>

Exit codes: 0 no finding on a staged line, 2 could not check, 3 refused with the findings printed.
"""
import argparse
import os
import sys
import types

from code_health.doc_lint import cli, dartdoc_lint, md_lint
from cosa.repo import code_health_settings as chs
from cosa.repo import docstring_presence
from cosa.repo.doc_lint import counts, markdown_scope, range_gate
from cosa.repo.doc_lint.gate import staged_paths
from cosa.repo.symindex import spec as sym_spec
from cosa.utils.csv_text import split_csv
from lupin_mcp import fleet_cap_ini_io as ini_io

EXIT_OK        = 0
EXIT_UNCHECKED = 2
EXIT_REFUSED   = 3
LINTERS        = ( ( "Dart doc comments", ( ".dart", ), dartdoc_lint.lint_source ),
                   ( "Markdown", ( ".md", ), md_lint.lint_source_with_waivers ) )   # the repo's own Markdown gate honours its waive markers, so this one does too
INI_REL        = "src/conf/lupin-app.ini"


def settings_of( repo_root, lupin_root ):
    """
    Open the repo's settings in the Lupin checkout's INI file on disk.

    Requires:
        - repo_root is the onboarded repo or one of its worktrees; lupin_root is the Lupin checkout

    Ensures:
        - returns ( config, name ): a reader with a `get` method over the file, and the repo's registered name
        - name is what checkout_repo_name finds, so a clone in a folder with another name still reads its repo's keys
        - a key that is blank, absent or defined twice reads as the default
        - reads the file, not a configuration manager, because a hook's shell may not name a settings block
    """
    ini    = os.path.join( lupin_root, INI_REL )
    config = types.SimpleNamespace( get=lambda key, default="", silent=True: ini_io.read_value_from_disk( ini, key ) or default )
    return config, chs.checkout_repo_name( repo_root, split_csv( config.get( "external repos" ) ) )


def scope_file_of( repo_root, lupin_root ):
    """
    Read the repo's markdown scope file setting.

    Requires:
        - the arguments are those of settings_of

    Ensures:
        - reads `external repo <name> markdown scope file` through settings_of
        - returns the relative path, or None when the key is blank, absent, or defined twice

    Raises:
        - CodeHealthSettingError naming the key for an absolute path or one with `..`
    """
    return chs.markdown_scope_file( *settings_of( repo_root, lupin_root ) )


def python_findings( path, source, root ):
    """
    Lint one Python file's docstrings, less what its own lines waive.

    Requires:
        - the arguments are those of docstring_lint.lint_source

    Ensures:
        - returns the findings counts.file_count keeps, so a `doc-lint: waive` marker means here what it means in Lupin
    """
    return counts.file_count( path, source, root ).findings


def check_python( repo_root, lupin_root, staged, out ):
    """
    Run both Python checks over the staged files the repo's own settings put in scope.

    Requires:
        - staged is the staged_paths listing; out is a text stream

    Ensures:
        - a file is in scope when it ends in `.py`, is under `index source dirs` (any folder when blank), is not a test
          file or under `index test dirs`, and is not one the repo's index skips
        - the docstring linter runs on the staged lines of those files, and prints its findings and a count line
        - each function or class the commit adds with no docstring is printed, then a count line
        - with no file in scope, nothing runs and nothing is printed
        - returns True when either check found something

    Raises:
        - CodeHealthSettingError naming the key for a bad setting; RuntimeError when git fails
    """
    python = [ p for p in staged if p.endswith( ".py" ) ]
    if not python: return False
    config, name = settings_of( repo_root, lupin_root )
    settings     = chs.repo_settings( config, name )
    source_dirs  = settings[ "index_source_dirs" ]
    test_dirs    = settings[ "index_test_dirs" ]
    skip, globs  = sym_spec.index_skips( sym_spec.detected_spec( repo_root ), settings )
    under        = set( range_gate.git( repo_root, "diff", "--cached", "--name-only", "-z", "--", *source_dirs ).split( "\0" ) )    # git reads the folders, as the check below does
    paths        = [ p for p in python if p in under and not docstring_presence.is_test_path( p, test_dirs ) and not sym_spec.skipped( p, skip, globs ) ]
    if not paths: return False
    argv   = [ "--repo-root", repo_root, "--staged", "--strict" ] + paths
    linted = cli.run_linter( "Python docstrings", ( ".py", ), python_findings, argv, out, words_root=lupin_root ) == 1
    # The staged_paths listing has already left out the folders the documentation standard never reads, so they are skipped here too
    checked, problems = docstring_presence.missing_docstrings( repo_root, None, source_dirs, test_dirs, skip | cli.SKIP_SEGMENTS, globs )
    out.writelines( f"{problem}\n" for problem in problems )
    out.write( f"{len( problems )} missing docstrings in {checked} new definitions\n" )
    return linted or bool( problems )


def markdown_keep( root, rev, scope_file, out ):
    """
    Build the keep callable that holds Markdown findings to the repo's page classes.

    Requires:
        - root is a git working tree; rev is the revision whose scope file judges the change; out is a text stream

    Ensures:
        - returns None when scope_file is None, so every page stays a reference page
        - otherwise reads the file as rev has it, prints the notice read_scope gives, and returns scope_filter's callable

    Raises:
        - ScopeError when the file at rev is malformed
    """
    if scope_file is None: return None
    entries, notice = markdown_scope.read_scope( root, rev, scope_file )
    if notice is not None: out.write( notice + "\n" )
    return markdown_scope.scope_filter( entries, out )


def main( argv=None, out=None, err=None ):
    """
    Run the gate from a hook.

    Requires:
        - argv names the hook, the repository and the Lupin checkout

    Ensures:
        - each linter runs over its files among staged_paths (staged, in scope, not deleted), and prints its findings and a count line
        - the Markdown findings are held to the page classes HEAD's copy of the repo's markdown scope file gives
        - a kind with no such file is not run, because run_linter would then read every tracked file
        - the staged Python files go through check_python
        - returns EXIT_OK with no finding, EXIT_REFUSED with one or more
        - returns EXIT_UNCHECKED when git, the word list, a repo setting or the scope file fails

    Raises:
        - SystemExit from argparse for a bad argument
    """
    out    = out if out is not None else sys.stdout
    err    = err if err is not None else sys.stderr
    parser = argparse.ArgumentParser( description="The code-health commit gate of an onboarded repository." )
    parser.add_argument( "--hook", choices=( "pre-commit", ), required=True )
    parser.add_argument( "--repo-root", required=True )
    parser.add_argument( "--lupin-root", required=True )
    args    = parser.parse_args( argv )
    refused = False
    try:
        staged = sorted( staged_paths( args.repo_root ) )
        keep   = None
        if any( p.endswith( ".md" ) for p in staged ): keep = markdown_keep( args.repo_root, "HEAD", scope_file_of( args.repo_root, args.lupin_root ), out )
        for description, suffixes, lint_source in LINTERS:
            paths = [ p for p in staged if p.endswith( suffixes ) ]
            if not paths: continue
            argv_ = [ "--repo-root", args.repo_root, "--staged", "--strict" ] + paths
            refused = cli.run_linter( description, suffixes, lint_source, argv_, out, words_root=args.lupin_root, keep=keep if ".md" in suffixes else None ) == 1 or refused
        refused = check_python( args.repo_root, args.lupin_root, staged, out ) or refused
    except ( RuntimeError, OSError, ValueError ) as e:
        err.write( f"code-health gate: could not check: {e}\n" )
        return EXIT_UNCHECKED
    return EXIT_REFUSED if refused else EXIT_OK


if __name__ == "__main__":
    sys.exit( main() )
