"""
The five checks for a docstring burn-down: lint, docs-only, missing, pairs and verdict.

A burn-down seat rewrites docstrings in a repo it does not own. Each batch must change docstrings
and nothing else, lose no docstring and drop no claim. The five checks here run on the batch before
any commit. Each one prints why it refuses and returns 1; a pass returns 0.

Run `python -m cosa.repo.doc_lint.burn_down <check> ...` with `LUPIN_ROOT` and `PYTHONPATH` set to
the Lupin checkout whose word list and linters apply.
"""

import ast
import io
import json
import subprocess
import sys
import tokenize

from cosa.repo.doc_lint import cli, docs_only_diff, docstring_lint

DEFAULT_SCOPE = "src/uhw_kernel/"

# The fixed citation pair: the rewrite drops the sentence that names a decision in words with its path.
CITATION_OLD = ( "Admit a persona only when the fleet has room for it. The fleet admission decision in "
                 "src/rnd/v0.0.1/01-framework.md requires this check before every launch. Returns the admission verdict." )
CITATION_CUT = "The fleet admission decision in src/rnd/v0.0.1/01-framework.md requires this check before every launch. "

DEFINITIONS = ( ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef )


def git_text( repo, *args ):
    """
    Run one git command in a repo and return its standard output.

    Requires:
        - repo is a path to a git working tree
        - args are git arguments

    Ensures:
        - returns the command's output as text

    Raises:
        - subprocess.CalledProcessError if git exits non-zero
    """
    return subprocess.run( [ "git", "-C", repo, *args ], capture_output=True, text=True, check=True ).stdout


def comments_of( source ):
    """
    List every comment in a Python source, in order.

    Requires:
        - source is Python text that tokenizes

    Ensures:
        - returns the comment strings in source order
    """
    return [ t.string for t in tokenize.generate_tokens( io.StringIO( source ).readline ) if t.type == tokenize.COMMENT ]


def docstrings_by_name( source ):
    """
    Map each docstring to its qualified name; a repeated name in one scope gets `#2`, `#3`.

    Requires:
        - source is Python text that parses

    Ensures:
        - the module docstring is keyed `<module>`
        - two methods that share a name stay apart
        - a definition with no docstring has no entry
    """
    found = {}

    def visit( node, prefix ):
        seen = {}
        for child in ast.iter_child_nodes( node ):
            if isinstance( child, DEFINITIONS ):
                seen[ child.name ] = seen.get( child.name, 0 ) + 1
                key  = prefix + child.name + ( f"#{seen[ child.name ]}" if seen[ child.name ] > 1 else "" )
                text = ast.get_docstring( child, clean=False )
                if text is not None: found[ key ] = text
                visit( child, key + "." )
            else:
                visit( child, prefix )

    tree = ast.parse( source )
    if ast.get_docstring( tree, clean=False ) is not None: found[ "<module>" ] = ast.get_docstring( tree, clean=False )
    visit( tree, "" )
    return found


def missing_count( source ):
    """
    Count the functions and classes with no docstring, nested ones included.

    Requires:
        - source is Python text that parses

    Ensures:
        - returns a non-negative integer
    """
    return sum( 1 for d in ast.walk( ast.parse( source ) ) if isinstance( d, DEFINITIONS ) and ast.get_docstring( d ) is None )


def lint_check( argv, out=None ):
    """
    Lint another repo's Python docstrings with Lupin's linter and Lupin's word list.

    Requires:
        - argv is [ repo, lupin, base_or_ALL, path... ]
        - repo and lupin are git working trees

    Ensures:
        - the base `ALL` lints each named file whole; a commit lints only the lines changed since it, uncommitted edits included
        - returns the linter's exit code

    Raises:
        - IndexError if fewer than three arguments are given
    """
    out                  = sys.stdout if out is None else out
    repo, lupin, base    = argv[ 0 ], argv[ 1 ], argv[ 2 ]
    stats                = { "exempted" : 0 }
    linter_argv          = [ "--repo-root", repo, "--strict" ] + ( [] if base == "ALL" else [ "--changed", base ] ) + list( argv[ 3: ] )

    return cli.run_linter( "Python docstrings", ( ".py", ),
        lambda path, source, root: docstring_lint.lint_source( path, source, root, stats ),
        linter_argv, out, words_root=lupin )


def docs_only_check( argv, out=None ):
    """
    Refuse any change besides docstrings, comment edits and files outside the scope included.

    Requires:
        - argv is [ repo, base ] or [ repo, base, scope ]
        - base is a commit of repo

    Ensures:
        - prints one line per problem, each starting with the word refused, and a summary line
        - returns 1 on any problem, otherwise 0
    """
    out      = sys.stdout if out is None else out
    repo     = argv[ 0 ]
    base     = argv[ 1 ]
    scope    = argv[ 2 ] if len( argv ) > 2 else DEFAULT_SCOPE
    problems = []

    for line in git_text( repo, "status", "--porcelain", "--untracked-files=all" ).splitlines():
        path = line[ 3: ]
        if line[ :3 ] != " M " or not path.startswith( scope ) or not path.endswith( ".py" ) or "/tests/" in path:
            problems.append( f"not allowed in a burn-down: {line!r}" )

    changed = git_text( repo, "diff", "--name-only", base ).split()
    for path in changed:
        if not path.startswith( scope ) or not path.endswith( ".py" ) or "/tests/" in path:
            problems.append( f"not allowed in a burn-down: {path}" )

    code_out = io.StringIO()
    if docs_only_diff.main( [ "--base", base, "--repo-root", repo ], code_out ) != 0:
        problems.append( "docs_only_diff:\n" + code_out.getvalue().strip() )

    for path in changed:
        if path.endswith( ".py" ) and comments_of( git_text( repo, "show", f"{base}:{path}" ) ) != comments_of( open( f"{repo}/{path}" ).read() ):
            problems.append( f"a comment changed in {path}" )

    for problem in problems: print( f"REFUSED {problem}", file=out )
    print( f"check 1: {len( changed )} changed files, {len( problems )} problems", file=out )

    return 1 if problems else 0


def missing_check( argv, out=None ):
    """
    Refuse a batch that loses a docstring, and require the listed files to reach zero missing.

    Requires:
        - argv is [ repo, base ] with an optional trailing `--zero` and file paths
        - base is a commit of repo

    Ensures:
        - prints one line per changed or listed file, then a summary line
        - returns 1 when any file's missing count rose or a `--zero` file is not at 0, otherwise 0
    """
    out  = sys.stdout if out is None else out
    repo = argv[ 0 ]
    base = argv[ 1 ]
    zero = set( argv[ argv.index( "--zero" ) + 1: ] ) if "--zero" in argv else set()

    changed  = git_text( repo, "diff", "--name-only", base, "--", "*.py" ).split()
    problems = 0
    for path in sorted( set( changed ) | zero ):
        before    = missing_count( git_text( repo, "show", f"{base}:{path}" ) )
        now       = missing_count( open( f"{repo}/{path}" ).read() )
        refused   = now > before or ( path in zero and now != 0 )
        problems += refused
        print( f"{'REFUSED' if refused else 'ok':7} {path}: missing {before} -> {now}{' (must reach 0)' if path in zero else ''}", file=out )
    print( f"check 3: {problems} problems", file=out )

    return 1 if problems else 0


def last_sentence_start( text ):
    """
    Find where the last sentence of a docstring begins.

    Requires:
        - text is a string

    Ensures:
        - returns the index of the last `. ` before the final character, or -1 when there is none
    """
    return text.rstrip().rfind( ". ", 0, len( text.rstrip() ) - 1 )


def build_pairs( repo, base ):
    """
    Pair every changed docstring with its old text, and plant two dropped-claim pairs.

    Requires:
        - repo is a git working tree and base is one of its commits

    Ensures:
        - returns ( pairs, deleted ): the pair list with its planted pairs last, and the names of docstrings gone from the new side
        - a new docstring has no old text and never becomes a pair
        - pair one drops the last sentence of the longest changed docstring with two or more sentences, and is left out when none has
        - pair two is always planted, from the fixed citation text
    """
    pairs, deleted = [], []
    for path in git_text( repo, "diff", "--name-only", "--diff-filter=M", base, "--", "*.py" ).split():
        old = docstrings_by_name( git_text( repo, "show", f"{base}:{path}" ) )
        new = docstrings_by_name( open( f"{repo}/{path}" ).read() )
        for key, old_text in old.items():
            if key not in new: deleted.append( f"{path}::{key}" )
            elif new[ key ] != old_text: pairs.append( { "id" : f"{path}::{key}", "old" : old_text, "new" : new[ key ] } )

    donors = [ p for p in pairs if last_sentence_start( p[ "old" ] ) > 0 ]
    if donors:
        donor = max( donors, key=lambda p: len( p[ "old" ] ) )
        text  = donor[ "old" ].rstrip()
        cut   = last_sentence_start( text )
        pairs.append( { "id" : "PLANTED::" + donor[ "id" ], "old" : text, "new" : text[ :cut + 1 ], "seed_span" : [ cut + 2, len( text ) ] } )

    start = CITATION_OLD.index( CITATION_CUT )
    pairs.append( { "id" : "PLANTED::citation", "old" : CITATION_OLD, "new" : CITATION_OLD.replace( CITATION_CUT, "" ),
                    "seed_span" : [ start, start + len( CITATION_CUT ) - 1 ] } )

    return pairs, deleted


def pairs_check( argv, out=None ):
    """
    Write the judge's input pairs for a batch, refusing a batch that deleted a docstring.

    Requires:
        - argv is [ repo, base, out_path ]

    Ensures:
        - writes the pair list to out_path as JSON and prints how many real and planted pairs it holds
        - returns 1 and writes nothing when a docstring is gone from the new side, otherwise 0
    """
    out                    = sys.stdout if out is None else out
    repo, base, out_path   = argv[ 0 ], argv[ 1 ], argv[ 2 ]
    pairs, deleted         = build_pairs( repo, base )

    if deleted:
        for name in deleted: print( f"REFUSED docstring deleted: {name}", file=out )
        return 1

    with open( out_path, "w" ) as handle: json.dump( pairs, handle, indent=1 )
    planted = sum( 1 for p in pairs if p[ "id" ].startswith( "PLANTED::" ) )
    print( f"{len( pairs ) - planted} real pairs, {planted} planted pairs -> {out_path}", file=out )

    return 0


def verdict_check( argv, out=None ):
    """
    Pass the judge's report only when every planted pair was caught and nothing else flagged.

    Requires:
        - argv is [ report_path, planted_count ]
        - the report has a `lists` array of extractor lists

    Ensures:
        - prints one line per list and a final `check 4` line
        - returns 0 only when there is at least one list and each has positives equal to the planted count and 0 misses, 0 review pairs, 0 parse failures
    """
    out              = sys.stdout if out is None else out
    report, planted  = json.load( open( argv[ 0 ] ) ), int( argv[ 1 ] )
    bad              = [ l for l in report[ "lists" ]
                         if ( l[ "positives" ], l[ "misses" ], l[ "review_pairs" ], l[ "parse_failed_pairs" ] ) != ( planted, 0, 0, 0 ) ]

    for l in report[ "lists" ]:
        print( f"list {l[ 'slot' ]}: positives {l[ 'positives' ]}, misses {l[ 'misses' ]}, review_pairs {l[ 'review_pairs' ]}, parse_failed_pairs {l[ 'parse_failed_pairs' ]}", file=out )
    refused = bool( bad ) or not report[ "lists" ]
    print( "check 4: " + ( "REFUSED" if refused else "passed" ), file=out )

    return 1 if refused else 0


CHECKS = {
    "lint"     : lint_check,
    "docs-only": docs_only_check,
    "missing"  : missing_check,
    "pairs"    : pairs_check,
    "verdict"  : verdict_check,
}


def main( argv=None, out=None ):
    """
    Run one burn-down check named on the command line.

    Requires:
        - argv[ 0 ] is one of lint, docs-only, missing, pairs, verdict

    Ensures:
        - returns the check's exit code
        - returns 2 and prints the usage line for a missing or unknown check name
    """
    argv = sys.argv[ 1: ] if argv is None else argv
    out  = sys.stdout if out is None else out

    if not argv or argv[ 0 ] not in CHECKS:
        print( "usage: burn_down.py {" + "|".join( CHECKS ) + "} <arguments>", file=out )
        return 2

    return CHECKS[ argv[ 0 ] ]( argv[ 1: ], out )


if __name__ == "__main__":
    sys.exit( main() )
