"""
Measure a repository's documentation backlog before its documentation gates block.

    PYTHONPATH=src python -m cosa.repo.doc_lint.backlog <checkout>

It reports docstring findings and Markdown findings by rule, and the number of missing docstrings. It writes nothing
and calls no model. The files are the git-tracked ones the linters judge, so test files and `rnd` folders are not
counted. The Markdown count ignores the repo's scope file. The word list is Lupin's.

Exit codes: 0 measured, 2 could not measure.
"""
import argparse
import collections
import io
import json
import sys

from . import burn_down, cli, docstring_lint, md_lint, range_gate

EXIT_MEASURED     = 0
EXIT_NOT_MEASURED = 2
LINTERS           = ( ( ".py", "docstring", docstring_lint ), ( ".md", "Markdown", md_lint ) )


def lint_findings( root, suffix, linter, words_root ):
    """
    Lint every judged file of one suffix in a checkout.

    Requires:
        - root is a git working tree; linter has lint_source( path, source, root ); words_root holds the word list

    Ensures:
        - returns the findings as dicts with the keys path, line, rule and message

    Raises:
        - RuntimeError naming the git error when the file listing fails
    """
    out = io.StringIO()
    cli.run_linter( "backlog", ( suffix, ), linter.lint_source, [ "--repo-root", root, "--json" ], out, words_root=words_root )
    return json.loads( out.getvalue() )


def count_missing( root ):
    """
    Count the functions and classes with no docstring, which the linter cannot see.

    Requires:
        - root is a git working tree

    Ensures:
        - returns ( missing, files, unread ): the count, the number of files that hold one, and the paths that could
          not be read or parsed, whose definitions are not in the count

    Raises:
        - RuntimeError naming the git error when the file listing fails
    """
    missing, files, unread = 0, 0, []
    for path in cli.tracked_files( root, ( ".py", ) ):
        try:
            with open( f"{root}/{path}", encoding="utf-8" ) as handle: count = burn_down.missing_count( handle.read() )
        except ( OSError, SyntaxError, ValueError ):
            unread.append( path )
            continue
        missing += count
        files   += count > 0
    return missing, files, unread


def read_measured_commit( root ):
    """
    Name the commit a measurement was taken on.

    Requires:
        - root is a git working tree

    Ensures:
        - returns the HEAD sha, followed by "plus uncommitted changes" when a tracked or staged file differs from it
        - an untracked file is not a change, because no linter reads it

    Raises:
        - RuntimeError when root is not a git tree or has no commit
    """
    sha = range_gate.git( root, "rev-parse", "HEAD" ).strip()
    return f"{sha} plus uncommitted changes" if range_gate.git( root, "--no-optional-locks", "status", "--porcelain", "--untracked-files=no" ).strip() else sha


def main( argv=None, out=None, words_root=None ):
    """
    Measure one checkout and print the backlog.

    Requires:
        - argv is a list of arguments, or None for the process arguments
        - words_root is a checkout that holds the word list, or None for the project root

    Ensures:
        - returns 0 after printing the commit, each linter's finding and file counts with one line per rule, largest
          first, and the missing-docstring count
        - returns 2, saying why, when the checkout cannot be read

    Raises:
        - SystemExit from argparse for a bad argument
    """
    import cosa.utils.util as cu
    out    = out if out is not None else sys.stdout
    parser = argparse.ArgumentParser( description="Measure a repository's docstring and Markdown backlog." )
    parser.add_argument( "checkout", help="the git checkout to measure" )
    root   = parser.parse_args( argv ).checkout
    words  = words_root or cu.get_project_root()
    try:
        lines = [ f"documentation backlog of {root} at {read_measured_commit( root )}" ]
        for suffix, word, linter in LINTERS:
            found = lint_findings( root, suffix, linter, words )
            lines.append( f"{word} findings: {len( found )} in {len( { f[ 'path' ] for f in found } )} files" )
            lines += [ f"  {rule}: {count}" for rule, count in collections.Counter( f[ "rule" ] for f in found ).most_common() ]
        missing, files, unread = count_missing( root )
    except ( OSError, RuntimeError ) as err:
        out.write( f"REFUSING: the backlog could not be measured. {err}\n" )
        return EXIT_NOT_MEASURED
    lines.append( f"missing docstrings: {missing} in {files} files" )
    if unread: lines.append( f"not counted, could not be read or parsed: {', '.join( cli.shown( path ) for path in unread )}" )
    lines.append( "not measured: test files and rnd folders; the Markdown count ignores the scope file" )
    out.writelines( f"{line}\n" for line in lines )
    return EXIT_MEASURED


if __name__ == "__main__":  # pragma: no cover - reached only when the module is run as a program
    sys.exit( main() )
