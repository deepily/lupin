"""
Index specification: which directories of a repository are indexed, and which are skipped.

The skip rules match directory names in the path relative to the index root.
A fixture repository under a `tests/` directory is therefore still indexed when it is the root.
"""
import hashlib
import os
import pathlib
import subprocess

from cosa.repo import code_health_settings as chs

LUPIN_PY_PACKAGES = ( "cosa", "lupin_cli", "lupin_mcp", "lupin_app", "lupin_arbiter_app", "lupin_model_server", "scripts", "code_health" )
LUPIN_JS_DIRS     = ( "src/lupin_app/static/js", "src/scripts", "src/cosa/repo/symindex", "src/conf", "src/lupin_app/static/html" )          # the script roots of a lupin tree; test_script_files_census names what is left out
SKIP_PARTS        = frozenset( { "tests", "migrations", ".venv", "vendor", "node_modules", "rnd", "__pycache__", ".git" } )
DART_SKIP_PARTS   = frozenset( { "generated", ".dart_tool", "build" } )
SKIP_SUFFIXES     = ( ".d.ts", ".min.js", ".g.dart", ".freezed.dart", ".mocks.dart" )
SCRIPT_SUFFIXES   = ( ".js", ".mjs", ".cjs", ".ts", ".tsx" )          # what a script file is, for every reader of the index
TESTS_DIRS        = ( "src/tests", "src/cosa/tests" )                  # where the tests spec reads: neither is under any LUPIN_PY_PACKAGES root
SUFFIX_LANG       = { ".py": "py", ".js": "ts", ".mjs": "ts", ".cjs": "ts", ".ts": "ts", ".tsx": "ts", ".dart": "dart" }          # the `lang` of a record, by suffix


class NotARepo( Exception ):
    """Raised when a directory is not inside a git working tree."""


class IndexSpec:
    """
    What to index under one root.

    Requires:
        - root is an existing directory
    Ensures:
        - py_roots, js_roots and dart_roots are absolute directories that exist
        - module_base is the directory dotted Python module names are taken relative to
    """

    def __init__( self, root, name, py_roots, js_roots, dart_roots, module_base, skip_parts, scopes=None, skip_globs=() ):
        """
        Store the index spec fields, converted to Path, tuples and a frozenset.

        Requires:
            - py_roots, js_roots and dart_roots are iterables of directories
            - skip_parts is an iterable of directory names to leave out
            - scopes is None for the build's own search scopes, or a tuple of record scopes this spec publishes as searchable
            - skip_globs is an iterable of file patterns, relative to root, to leave out

        Ensures:
            - root and module_base are pathlib.Path; the three root sets and skip_globs are tuples; skip_parts is a frozenset
            - no directory is checked here; spec_for lists only the ones that exist
        """
        self.root        = pathlib.Path( root )
        self.name        = name
        self.py_roots    = tuple( py_roots )
        self.js_roots    = tuple( js_roots )
        self.dart_roots  = tuple( dart_roots )
        self.module_base = pathlib.Path( module_base )
        self.skip_parts  = frozenset( skip_parts )
        self.scopes      = None if scopes is None else tuple( scopes )
        self.skip_globs  = tuple( skip_globs )


def git_toplevel( start=None ):
    """
    Return the git working-tree root that contains `start` (default: the current directory).

    Requires:
        - git is on `PATH`
    Ensures:
        - returns an absolute pathlib.Path
    Raises:
        - NotARepo if `start` is not inside a git working tree
    """
    cwd = str( start ) if start is not None else os.getcwd()
    res = subprocess.run( [ "git", "rev-parse", "--show-toplevel" ], cwd=cwd, capture_output=True, text=True )
    if res.returncode != 0: raise NotARepo( f"not a git working tree: {cwd}" )
    return pathlib.Path( res.stdout.strip() )


def is_lupin_tree( root ):
    """
    Say whether a directory is a lupin checkout.

    Ensures:
        - True iff `root` holds the lupin source layout (src/cosa and src/lupin_mcp)
    """
    root = pathlib.Path( root )
    return ( root / "src" / "cosa" ).is_dir() and ( root / "src" / "lupin_mcp" ).is_dir()


def detected_spec( root ):
    """
    Build the IndexSpec detection gives for a repository root, with no INI override.

    Ensures:
        - a lupin tree indexes the lupin packages and the script roots of LUPIN_JS_DIRS (the web client's js directory, src/scripts, the index's own extractors, src/conf and the admin and auth page scripts under static/html)
        - a Flutter tree (pubspec.yaml + lib/) indexes lib/ as Dart
        - any other tree indexes every Python, JavaScript and TypeScript file under the root
    """
    root = pathlib.Path( root ).resolve()
    skip = set( SKIP_PARTS )
    if is_lupin_tree( root ):
        py  = [ root / "src" / p for p in LUPIN_PY_PACKAGES ]
        js  = [ root / d for d in LUPIN_JS_DIRS ]
        return IndexSpec( root, root.name, [ p for p in py if p.is_dir() ], [ p for p in js if p.is_dir() ], [], root / "src", skip )
    if ( root / "pubspec.yaml" ).is_file() and ( root / "lib" ).is_dir():
        return IndexSpec( root, root.name, [], [], [ root / "lib" ], root, skip | DART_SKIP_PARTS )
    return IndexSpec( root, root.name, [ root ], [ root ], [], root, skip )


def configured_dirs( root, key, entries, missing_ok=False ):
    """
    Resolve the repo-relative directories a key lists.

    Requires:
        - entries are relative paths already checked by code_health_settings

    Ensures:
        - returns absolute directories under root, in the key's order
        - with missing_ok, an entry that is not a directory is left out, as a folder with nothing in it

    Raises:
        - CodeHealthSettingError naming the key for an entry that is not an existing directory, unless missing_ok
    """
    dirs = [ root / entry for entry in entries ]
    if missing_ok: return [ path for path in dirs if path.is_dir() ]
    for entry, path in zip( entries, dirs ):
        if not path.is_dir(): raise chs.CodeHealthSettingError( f"{key}: {entry!r} is not a directory under {root}" )
    return dirs


def check_module_base( spec, name ):
    """
    Refuse a spec whose dotted Python module names would all start with `src`.

    Requires:
        - spec is an IndexSpec; name is the repo name used in the INI keys

    Ensures:
        - returns None for a lupin tree, whose module_base is its `src` directory
        - returns None when the spec has no py_roots, or any py root lies outside <root>/src
        - a module_base other than the root (`index module base`, or src/ for a lupin tree) is honoured: every py root must then be it or lie under it

    Raises:
        - CodeHealthSettingError naming `index source dirs` when module_base is the root and every py root is <root>/src or lies under it
        - CodeHealthSettingError naming `index module base` when a py root lies outside a module_base other than the root
    """
    src = spec.root / "src"
    if spec.module_base != spec.root:
        outside = [ root for root in spec.py_roots if root != spec.module_base and spec.module_base not in root.parents ]
        if outside: raise chs.CodeHealthSettingError( f"{chs.repo_key( name, chs.MODULE_BASE_KIND )}: {outside[ 0 ]} lies outside the module base {spec.module_base}, so its module names cannot be taken from it" )
        return
    if not spec.py_roots: return
    if all( root == src or src in root.parents for root in spec.py_roots ):
        raise chs.CodeHealthSettingError( f"{chs.repo_key( name, chs.SOURCE_DIRS_KIND )}: every Python dir is under src/, so module names would start with `src`; module_base is the repo root outside a lupin tree, unless `index module base` names src" )


def override_spec( detected, settings, name, missing_ok=False, on_disk=True ):
    """
    Apply a repo's INI settings to a detected IndexSpec, field by field.

    Requires:
        - settings is the dict cosa.repo.code_health_settings.repo_settings returns

    Ensures:
        - a blank `index languages` keeps the languages whose detected roots are not empty
        - a language not listed gets no roots; a listed language keeps its detected roots
        - a non-blank `index source dirs` replaces the roots of every listed language: py goes to py_roots, ts to js_roots, dart to dart_roots
        - with missing_ok, a source dir that does not exist adds no root; when none exists the listed languages have no roots
        - a non-blank `index exclude` replaces skip_parts; a blank one keeps the detected set
        - `index exclude files` becomes skip_globs
        - a non-blank `index module base` replaces the detected module_base; a blank one keeps it
        - with on_disk False, the source dirs and the module base are taken as paths and never looked for, so a checkout on another host can be checked
        - root, name and scopes are the detected ones

    Raises:
        - CodeHealthSettingError naming `index source dirs` for an entry that is not a directory, or for Python dirs all under src/ in a tree that is not a lupin tree (check_module_base)
        - CodeHealthSettingError naming `index module base` when it is not a directory, or a Python dir lies outside it
    """
    found  = { "py": detected.py_roots, "ts": detected.js_roots, "dart": detected.dart_roots }
    listed = settings[ "index_languages" ] or [ lang for lang, roots in found.items() if roots ]
    dirs   = configured_dirs( detected.root, chs.repo_key( name, chs.SOURCE_DIRS_KIND ), settings[ "index_source_dirs" ], missing_ok ) if on_disk else \
             [ detected.root / entry for entry in settings[ "index_source_dirs" ] ]
    roots  = { lang: ( dirs if settings[ "index_source_dirs" ] else found[ lang ] ) if lang in listed else () for lang in found }
    skip, globs = index_skips( detected, settings )
    base   = module_base_of( detected, settings, name, missing_ok, on_disk )
    spec   = IndexSpec( detected.root, detected.name, roots[ "py" ], roots[ "ts" ], roots[ "dart" ], base, skip, scopes=detected.scopes,
                    skip_globs=globs )
    check_module_base( spec, name )
    return spec


def index_skips( detected, settings ):
    """
    Give the directory names and path patterns a repo's index skips.

    Requires:
        - detected is the IndexSpec detection gives; settings is the dict cosa.repo.code_health_settings.repo_settings returns

    Ensures:
        - returns ( skip_parts, skip_globs ) for skipped()
        - a non-blank `index exclude` replaces detected.skip_parts; a blank one keeps the detected set
        - skip_globs is `index exclude files`
    """
    return frozenset( settings[ "index_exclude" ] ) or detected.skip_parts, settings[ "index_exclude_files" ]


def module_base_of( detected, settings, name, missing_ok=False, on_disk=True ):
    """
    Give the folder a repo's dotted Python module names are taken from.

    Requires:
        - detected is the IndexSpec detection gives; settings is the dict cosa.repo.code_health_settings.repo_settings returns

    Ensures:
        - a blank `index module base` returns detected.module_base
        - a set one returns that folder under the root; with on_disk it must be a directory, unless missing_ok

    Raises:
        - CodeHealthSettingError naming `index module base` when, on disk, it is not a directory and missing_ok is False
    """
    entry = settings[ "index_module_base" ]
    if entry is None: return detected.module_base
    base  = detected.root / entry
    if on_disk and not missing_ok and not base.is_dir(): raise chs.CodeHealthSettingError( f"{chs.repo_key( name, chs.MODULE_BASE_KIND )}: {entry!r} is not a directory under {detected.root}" )
    return base


def repo_keys( root, config=None ):
    """
    Give the configuration and repo name that spec_for and tests_spec take for a checkout.

    Requires:
        - root is a repository checkout or one of its worktrees
        - config has a ConfigurationManager `get` method, or is None to build the process's own

    Ensures:
        - returns ( config, name ), where name is the checkout's fleet data folder name, so a worktree reads its main repo's keys
        - building the process's own manager writes its banner to stderr, never stdout, which the callers print results on

    Raises:
        - CandidateError DEPENDENCY_MISSING when no manager can be built, so a repo with keys is never silently detected
    """
    import contextlib                                                             # imported here: coupling_census pins lines near the top
    import sys
    from lupin_cli.claude_code.hooks.lib.heartbeat_hold import fleet_data_root
    if config is None:
        from cosa.repo.symindex.candidates import storage_paths
        with contextlib.redirect_stdout( sys.stderr ): config = storage_paths.build_config()
    return config, fleet_data_root( pathlib.Path( root ).resolve() ).name


def spec_for( root, config=None, name=None, missing_ok=False ):
    """
    Build the IndexSpec for a repository root.

    Requires:
        - config is None, or a ConfigurationManager
        - missing_ok is True only for a tree read at an older commit, where a configured source dir may not exist yet

    Ensures:
        - with no config the result is detected_spec( root )
        - with a config, the repo's `external repo <name> index *` keys override detection field by field (override_spec); name defaults to the root's directory name

    Raises:
        - CodeHealthSettingError naming the key for a language outside py, ts and dart, a path in `index exclude`, or a source dir that does not exist
    """
    detected = detected_spec( root )
    if config is None: return detected
    name = detected.name if name is None else name
    return override_spec( detected, chs.repo_settings( config, name ), name, missing_ok )


def tests_spec( root, config=None, name=None ):
    """
    Build the IndexSpec of a repository's test files.

    Requires:
        - config is None, or a ConfigurationManager

    Ensures:
        - a lupin tree reads Python and script files under src/tests and src/cosa/tests, whichever exist
        - any other tree reads a `tests` or `src/tests` directory when it has one, and nothing otherwise
        - with a config, a non-blank `index test dirs` replaces those directories
        - skip_parts is the main set less `tests`, so a test file is indexed here and nowhere else; a non-blank `index exclude` replaces the main set
        - a non-blank `index module base` replaces the module base, as in override_spec
        - with `index module base` set, every test dir must be it or lie under it (check_module_base); a detected base is not checked, as before
        - the spec publishes the scope `test` as its searchable scope

    Raises:
        - CodeHealthSettingError naming the key for a test dir that does not exist or a path in `index exclude`
        - CodeHealthSettingError naming `index module base` for a test dir outside the base that key sets
    """
    root  = pathlib.Path( root ).resolve()
    names = TESTS_DIRS if is_lupin_tree( root ) else ( "tests", "src/tests" )
    dirs  = [ root / n for n in names if ( root / n ).is_dir() ]
    base  = root / "src" if is_lupin_tree( root ) else root
    skip  = set( SKIP_PARTS )
    set_base = False
    if config is not None:
        name     = root.name if name is None else name
        settings = chs.repo_settings( config, name )
        dirs     = configured_dirs( root, chs.repo_key( name, chs.TEST_DIRS_KIND ), settings[ "index_test_dirs" ] ) or dirs
        skip     = set( settings[ "index_exclude" ] ) or skip
        base     = module_base_of( IndexSpec( root, root.name, [], [], [], base, skip ), settings, name )
        set_base = settings[ "index_module_base" ] is not None
    spec = IndexSpec( root, root.name, dirs, dirs, [], base, skip - { "tests" }, scopes=( "test", ) )
    if set_base: check_module_base( spec, name )
    return spec


def is_test_path( rel_path ):
    """
    Say whether a relative path lies in a tests directory.

    Ensures:
        - True iff a directory component of the path is named `tests`
        - the file name itself is never matched
    """
    return "tests" in pathlib.PurePosixPath( rel_path ).parts[ :-1 ]


def skip_rule( rel_path, skip_parts, skip_globs=() ):
    """
    Name the rule that excludes a relative path from the index.

    Ensures:
        - returns the first directory component of the path that is in skip_parts
        - otherwise the first skip_globs pattern the whole path matches, by pathlib's full_match
        - otherwise the SKIP_SUFFIXES entry the file name ends with
        - otherwise None: the path is not skipped
        - the file name itself is never matched against skip_parts
    """
    rel  = pathlib.PurePosixPath( rel_path )
    part = next( ( p for p in rel.parts[ :-1 ] if p in skip_parts ), None )
    if part is not None: return part
    glob = next( ( g for g in skip_globs if rel.full_match( g ) ), None )
    if glob is not None: return glob
    return next( ( s for s in SKIP_SUFFIXES if rel.name.endswith( s ) ), None )


def skipped( rel_path, skip_parts, skip_globs=() ):
    """
    Say whether a relative path is excluded from the index.

    Ensures:
        - True iff skip_rule names a rule for it: a directory component in skip_parts, a skip_globs pattern, or a SKIP_SUFFIXES ending
        - the file name itself is never matched, only checked against SKIP_SUFFIXES
    """
    return skip_rule( rel_path, skip_parts, skip_globs ) is not None


def iter_files( spec, roots, suffixes, skipped_into=None ):
    """
    List the indexable files under some roots.

    Requires:
        - skipped_into is None, or a dict the call fills with { relative path: rule } for each file it drops

    Ensures:
        - returns a sorted list of absolute paths under `roots` with one of `suffixes`
        - a path is dropped when it would be skipped relative to spec.root
        - each path appears once even when roots overlap
        - a dropped file with one of `suffixes` is recorded in skipped_into under the rule that dropped it, once
    """
    seen = set()
    for base in roots:
        for p in base.rglob( "*" ):
            if p.suffix not in suffixes or not p.is_file(): continue
            rel  = p.relative_to( spec.root ).as_posix()
            rule = skip_rule( rel, spec.skip_parts, spec.skip_globs )
            if rule is not None:
                if skipped_into is not None: skipped_into[ rel ] = rule
                continue
            seen.add( p )
    return sorted( seen )


def all_files( spec ):
    """
    List every file the index covers.

    Ensures:
        - returns the full indexed population: Python, JavaScript, TypeScript and Dart files, one sorted list
        - build() and the freshness check both read this function, so they never disagree
    """
    return sorted( set( iter_files( spec, spec.py_roots, { ".py" } ) )
                   | set( iter_files( spec, spec.js_roots, set( SCRIPT_SUFFIXES ) ) )
                   | set( iter_files( spec, spec.dart_roots, { ".dart" } ) ) )


def manifest( spec ):
    """
    Return a digest that changes whenever the set of indexed files changes.

    Ensures:
        - returns a hex digest of the sorted (relative path, mtime_ns, size) set of indexed files
        - an added, deleted, resized or touched file changes the digest
    """
    h = hashlib.sha1()
    for p in all_files( spec ):
        st = p.stat()
        h.update( f"{p.relative_to( spec.root ).as_posix()}\0{st.st_mtime_ns}\0{st.st_size}\n".encode( "utf-8" ) )
    return h.hexdigest()
