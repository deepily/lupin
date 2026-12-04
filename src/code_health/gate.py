"""
Run the cheap commit gate inside a repository that Lupin onboarded.

The installed pre-commit hook calls this module. It runs Lupin's own Dart and Markdown linters,
through `cli.run_linter --staged --strict`, over the staged files of each kind. The word list
comes from the Lupin checkout that holds this package, because the onboarded repo has none.

Usage:
    python3 -m code_health.gate --hook pre-commit --repo-root <repo> --lupin-root <lupin checkout>

Exit codes: 0 no finding on a staged line, 2 could not check, 3 refused with the findings printed.
"""
import argparse
import sys

from code_health.doc_lint import cli, dartdoc_lint, md_lint
from cosa.repo.doc_lint.gate import staged_paths

EXIT_OK        = 0
EXIT_UNCHECKED = 2
EXIT_REFUSED   = 3
LINTERS        = ( ( "Dart doc comments", ( ".dart", ), dartdoc_lint.lint_source ),
                   ( "Markdown", ( ".md", ), md_lint.lint_source ) )


def main( argv=None, out=None, err=None ):
    """
    Run the gate from a hook.

    Requires:
        - argv names the hook, the repository and the Lupin checkout

    Ensures:
        - each linter runs over its files among staged_paths (staged, in scope, not deleted), and prints its findings and a count line
        - a kind with no such file is not run, because run_linter would then read every tracked file
        - returns EXIT_OK with no finding, EXIT_REFUSED with one or more, EXIT_UNCHECKED when git or the word list fails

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
        for description, suffixes, lint_source in LINTERS:
            paths = [ p for p in staged if p.endswith( suffixes ) ]
            if not paths: continue
            argv_ = [ "--repo-root", args.repo_root, "--staged", "--strict" ] + paths
            refused = cli.run_linter( description, suffixes, lint_source, argv_, out, words_root=args.lupin_root ) == 1 or refused
    except ( RuntimeError, OSError ) as e:
        err.write( f"code-health gate: could not check: {e}\n" )
        return EXIT_UNCHECKED
    return EXIT_REFUSED if refused else EXIT_OK


if __name__ == "__main__":
    sys.exit( main() )
