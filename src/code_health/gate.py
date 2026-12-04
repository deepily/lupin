"""
Run the cheap commit gate inside a repository that Lupin onboarded.

The installed pre-commit hook calls this module. It lints the staged Dart and Markdown files
with Lupin's rule modules. It keeps the findings on staged lines, as Lupin's own linters do
for `--staged`. The word list comes from the Lupin checkout that holds this package.

Usage:
    python3 -m code_health.gate --hook pre-commit --repo-root <repo> --lupin-root <lupin checkout>

Exit codes: 0 no finding on a staged line, 2 could not check, 3 refused with the findings printed.
"""
import argparse
import os
import sys

from code_health.doc_lint import changed_ranges, cli, dartdoc_lint, md_lint, text_rules, word_list

EXIT_OK        = 0
EXIT_UNCHECKED = 2
EXIT_REFUSED   = 3
LINTERS        = { ".dart": dartdoc_lint.lint_source, ".md": md_lint.lint_source }


def read_findings( repo_root, path ):
    """
    Lint one staged file of a known kind.

    Requires:
        - repo_root is a git working tree; path is repo-relative with a suffix in LINTERS

    Ensures:
        - returns the linter's findings for the file as it is in the working tree
        - a file that cannot be read as UTF-8 gives one `unreadable` finding on line 1, so it is never skipped

    Raises:
        - nothing
    """
    try:
        with open( os.path.join( repo_root, path ), encoding="utf-8" ) as handle: source = handle.read()
    except ( OSError, UnicodeDecodeError ) as err:
        return [ text_rules.Finding( path, 1, "unreadable", f"could not read the file as UTF-8: {err}" ) ]
    return LINTERS[ os.path.splitext( path )[ 1 ] ]( path, source, repo_root )


def staged_findings( repo_root, lupin_root ):
    """
    Lint the staged Dart and Markdown lines of one repository.

    Requires:
        - repo_root is a git working tree
        - lupin_root is a Lupin checkout that holds the word list

    Ensures:
        - returns the findings that sit on staged lines of in-scope `.dart` and `.md` files, in path order
        - a file of another kind, a deleted file and a path cli.in_scope rejects are not linted

    Raises:
        - RuntimeError when git cannot list the staged lines
        - OSError when the word list cannot be read
    """
    word_list.configure_root( lupin_root )
    ranges   = changed_ranges.changed_line_ranges( repo_root, None, cached=True )
    findings = []
    for path in sorted( ranges ):
        if os.path.splitext( path )[ 1 ] in LINTERS and cli.in_scope( path ) and os.path.lexists( os.path.join( repo_root, path ) ):
            findings += read_findings( repo_root, path )
    return changed_ranges.filter_findings( findings, ranges )


def main( argv=None, out=None, err=None ):
    """
    Run the gate from a hook.

    Requires:
        - argv names the hook, the repository and the Lupin checkout

    Ensures:
        - prints each finding as `path:line: rule: message`, then one count line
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
    args   = parser.parse_args( argv )
    try:
        findings = staged_findings( args.repo_root, args.lupin_root )
    except ( RuntimeError, OSError ) as e:
        err.write( f"code-health gate: could not check: {e}\n" )
        return EXIT_UNCHECKED
    for f in findings: out.write( f"{cli.shown( f.path )}:{f.line}: {f.rule}: {f.message}\n" )
    out.write( f"code-health gate: {len( findings )} findings on staged lines\n" )
    return EXIT_REFUSED if findings else EXIT_OK


if __name__ == "__main__":
    sys.exit( main() )
