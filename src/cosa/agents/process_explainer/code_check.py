"""
The code check: each `code` source of a drawing against its repo's symbol index.

A `code` source names a function or class as `<repo>:<dotted name>`. This module builds the symbol index of that repo
and looks the name up. A made-up name is refused. A name whose pin differs from the one approved is reported as changed.
A repo the server cannot read, or a file of it the index could not parse, gives "could not check", and never a pass.

The scene file must already have passed scenes.check_scenes. Nothing here writes a file.
"""

import pathlib
import subprocess

from cosa.config.configuration_manager import ConfigurationManager
from cosa.repo import code_health_settings as chs
from cosa.repo.symindex import build
from cosa.repo.symindex import spec as sp

PASSED          = "passed"
REPORTED        = "reported"
COULD_NOT_CHECK = "could not check"
REFUSED         = "refused"


def read_code_sources( data ):
    """
    List every `code` source of a scene file, with the place that holds it.

    Requires:
        - data is a scene file that passed scenes.check_scenes

    Ensures:
        - returns ( where, code ) pairs, elements first and then arrows, in file order
        - where is worded as scenes.py words it: "element 'a' in state 'now'" or "arrow 1 in state 'now'"
        - a place or an arrow with no `code` adds nothing
    """
    found = []
    for name, entry in data.get( "elements", {} ).items():
        for state, place in entry.items():
            if "code" in place.get( "source", {} ): found.append( ( f"element '{name}' in state '{state}'", place[ "source" ][ "code" ] ) )
    for state, arrows in data.get( "arrows", {} ).items():
        for number, arrow in enumerate( arrows, start=1 ):
            if "code" in arrow.get( "source", {} ): found.append( ( f"arrow {number} in state '{state}'", arrow[ "source" ][ "code" ] ) )
    return found


def read_commit( root ):
    """
    Give the commit a checkout is at.

    Requires:
        - root is a directory

    Ensures:
        - returns the full sha of HEAD, or None when the folder is not a git checkout or git cannot be run
    """
    try:
        done = subprocess.run( [ "git", "rev-parse", "HEAD" ], cwd=root, capture_output=True, text=True )
    except OSError:
        return None
    return done.stdout.strip() if done.returncode == 0 and done.stdout.strip() else None


def read_clean( root ):
    """
    Say whether a checkout holds no change that is not committed.

    Requires:
        - root is a directory

    Ensures:
        - returns True when git lists no modified, staged or untracked file, and False when it lists one
        - returns None when the folder is not a git checkout or git cannot be run, so nothing is known
    """
    try:
        done = subprocess.run( [ "git", "status", "--porcelain" ], cwd=root, capture_output=True, text=True )
    except OSError:
        return None
    return not done.stdout.strip() if done.returncode == 0 else None


def read_repo_index( repo, repos, config ):
    """
    Build the symbol index of one repo the scene file names.

    Requires:
        - repos maps a repo's name to its ScopeConfig, as scenes.check_scenes takes it
        - config is a ConfigurationManager holding the repo's `index` keys

    Ensures:
        - returns ( symbols, unparsed, commit, why )
        - symbols maps each id, as "<repo>:<module>.<name>", to its pin, and why is None
        - unparsed lists the files the index could not read, and commit is the sha the code was read at
        - when the repo cannot be read, symbols is None and why says in one sentence what is missing
        - never raises for a repo the server cannot see or index
    """
    scope = repos.get( repo )
    if scope is None: return None, [], None, f"the server does not serve the repo '{repo}'"
    root = pathlib.Path( scope.root )
    if not root.is_dir(): return None, [], None, f"the folder of the repo '{repo}' is not on this server"
    try:
        spec      = sp.spec_for( root, config, repo )
        spec.name = repo
        found     = build.collect( spec )
    except ( chs.CodeHealthSettingError, sp.NotARepo, OSError ) as error:
        return None, [], None, f"the index of the repo '{repo}' could not be built: {error}"
    prefix  = build.id_prefix( spec )
    symbols = { f"{repo}:{record[ 'id' ].removeprefix( prefix )}": record[ "pin" ] for record in found[ "all_symbols" ] }
    return symbols, found[ "unparsed" ], read_commit( root ), None


def check_code( data, repos, approved=None, config=None ):
    """
    Check every `code` source of a scene file against the symbol index of its repo.

    Requires:
        - data is a scene file that passed scenes.check_scenes
        - repos maps a repo's name to its ScopeConfig
        - approved is None, or maps a code name such as "repo:module.function" to the pin approved for it
        - config is None for the process's own ConfigurationManager, or the one holding the repo's `index` keys

    Ensures:
        - returns a dict with verdict, commits, clean, pins, unpinned, refused, changed and could_not_check
        - refused holds one message for each code name the repo's index lacks, naming the place that holds it
        - changed holds one entry for each code name whose pin differs from the approved one, with both pins
        - could_not_check holds one entry for each repo that cannot be read, and for each missing name while a file of its repo did not parse
        - pins maps each name found to its pin, commits maps each repo read to its commit, clean says for each whether it held no uncommitted change, and unpinned lists the names found with no approved pin
        - verdict is "refused" when anything is refused, else "could not check" when anything could not be checked, else "reported" when anything changed, else "passed"
        - a repo that cannot be read is never counted as a pass
    """
    approved = approved or {}
    config   = ConfigurationManager( env_var_name="LUPIN_CONFIG_MGR_CLI_ARGS" ) if config is None else config
    report   = { "verdict": PASSED, "commits": {}, "clean": {}, "pins": {}, "unpinned": [], "refused": [], "changed": [], "could_not_check": [] }
    indexes  = {}
    for where, code in read_code_sources( data ):
        repo = code.partition( ":" )[ 0 ]
        if repo not in indexes:
            indexes[ repo ] = read_repo_index( repo, repos, config )
            if indexes[ repo ][ 3 ] is not None: report[ "could_not_check" ].append( { "repo": repo, "message": f"{repo}: could not check, {indexes[ repo ][ 3 ]}" } )
            else: report[ "commits" ][ repo ], report[ "clean" ][ repo ] = indexes[ repo ][ 2 ], read_clean( repos[ repo ].root )
        symbols, unparsed, _, why = indexes[ repo ]
        if why is not None: continue
        if code in symbols:
            report[ "pins" ][ code ] = symbols[ code ]
            if code not in approved and code not in report[ "unpinned" ]: report[ "unpinned" ].append( code )
            if code in approved and approved[ code ] != symbols[ code ]:
                report[ "changed" ].append( { "code": code, "approved": approved[ code ], "now": symbols[ code ],
                                              "message": f"{where}: the code '{code}' changed since it was approved, from pin {approved[ code ]} to {symbols[ code ]}" } )
        elif unparsed:
            report[ "could_not_check" ].append( { "repo": repo, "message": f"{where}: could not check '{code}', because the index could not read {', '.join( unparsed )}" } )
        else:
            report[ "refused" ].append( f"{where}: the code '{code}' is not in the index of the repo '{repo}'" )
    report[ "verdict" ] = REFUSED if report[ "refused" ] else COULD_NOT_CHECK if report[ "could_not_check" ] else REPORTED if report[ "changed" ] else PASSED
    return report
