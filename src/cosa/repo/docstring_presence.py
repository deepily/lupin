"""
Find the functions and classes a change adds without a docstring.

The `:8000` merge gate and the commit hook of an onboarded repository both ask this one question. The module is stdlib
only, so the hook can load it under a Python that holds none of the server's packages.
"""
import ast

from cosa.repo.doc_lint import range_gate
from cosa.repo.symindex import py_index
from cosa.repo.symindex import spec as sym_spec


def is_test_path( path, test_dirs ):
    """
    Say whether a repo-relative path is a test file.

    Ensures:
        - True for a path under one of test_dirs, or a file named test_*.py, *_test.py or conftest.py
    """
    name = path.rsplit( "/", 1 )[ -1 ]
    if name == "conftest.py" or name.startswith( "test_" ) or name.endswith( "_test.py" ): return True
    return any( path == d or path.startswith( d.rstrip( "/" ) + "/" ) for d in test_dirs )


def definitions( source ):
    """
    List the functions and classes of one Python source, with whether each has a docstring.

    Ensures:
        - returns { qualified name: ( line, has docstring ) } for module-level functions and classes, and the methods and classes nested in classes
        - the walk is the symbol index's own (py_index._walk_scope), so a definition under an if, a try or a loop is listed too
        - a function or class nested inside a function is not listed, because it cannot be reached from another module
        - returns None when the source does not parse
    """
    try: tree = ast.parse( source )
    except SyntaxError: return None
    return { ".".join( parts ): ( node.lineno, ast.get_docstring( node ) is not None )
             for parts, node, _ in py_index._walk_scope( tree.body, [], False, True ) if "<locals>" not in parts }


def missing_docstrings( root, base, source_dirs, test_dirs, skip_parts=frozenset(), skip_globs=() ):
    """
    Check each definition a change adds for a docstring.

    Requires:
        - root is a git working tree
        - base is the commit to compare HEAD with, or None to compare the staged index with HEAD
        - source_dirs and test_dirs are repo-relative folders; an empty source_dirs reads the whole tree
        - skip_parts and skip_globs are index skips (symindex.spec.skipped)

    Ensures:
        - returns ( checked, problems ): the number of new definitions and unreadable files, and one report line per failure
        - reads the `.py` files added, changed or renamed under source_dirs; test files (is_test_path) and skipped files are not read
        - a definition is new when its qualified name is absent from the earlier copy; a renamed file is read at its old path
        - with base None, the staged bytes are judged, not the working tree's, and a repo with no commit yet is read too
        - a file that does not parse is one check and one failure

    Raises:
        - RuntimeError when git fails
    """
    span    = ( "--cached", ) if base is None else ( base, "HEAD" )
    raw     = range_gate.git( root, "diff", "--name-status", "-z", "-M", "--diff-filter=AMR", *span, "--", *source_dirs )
    fields  = raw.split( "\0" )
    earlier = "HEAD" if base is None else base
    later   = "" if base is None else "HEAD"
    checked, problems, i = 0, [], 0
    while i < len( fields ) - 1:
        status = fields[ i ]
        if status.startswith( "R" ): old, new, i = fields[ i + 1 ], fields[ i + 2 ], i + 3
        else:                        old, new, i = fields[ i + 1 ], fields[ i + 1 ], i + 2
        if not new.endswith( ".py" ) or is_test_path( new, test_dirs ) or sym_spec.skipped( new, skip_parts, skip_globs ): continue
        now = definitions( range_gate.git( root, "show", f"{later}:{new}" ) )
        if now is None:
            checked += 1
            problems.append( f"{new}: does not parse, so its definitions cannot be checked" )
            continue
        held = {} if status.startswith( "A" ) else ( definitions( range_gate.git( root, "show", f"{earlier}:{old}" ) ) or {} )
        for name, ( line, documented ) in sorted( now.items(), key=lambda kv: kv[ 1 ][ 0 ] ):
            if name in held: continue
            checked += 1
            if not documented: problems.append( f"{new}:{line}: {name} has no docstring" )
    return checked, problems
