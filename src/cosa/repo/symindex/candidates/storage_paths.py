"""
Where the candidate stage keeps its files.

Every location comes from an INI key, and an environment variable overrides the key.
No path is written in code, and a missing key is a named error, never a default.
"""
import os
import pathlib

from cosa.repo import code_health_settings as chs
from cosa.repo.symindex.candidates.errors import CandidateError, STORAGE_KEY_MISSING, DEPENDENCY_MISSING

CONFIG_ENV_VAR = "LUPIN_CONFIG_MGR_CLI_ARGS"

# name : ( INI key, environment override )
KEYS = {
    "data_subdir"  : ( "reuse review data subdir",              "LUPIN_REUSE_REVIEW_DATA_SUBDIR" ),
    "vectors"      : ( "reuse candidate vectors subdir",        "LUPIN_REUSE_CANDIDATE_VECTORS_DIR" ),
    "query_cache"  : ( "reuse candidate query cache subdir",    "LUPIN_REUSE_CANDIDATE_QUERY_CACHE_DIR" ),
    "purpose"      : ( "reuse candidate purpose lines subdir",  "LUPIN_REUSE_CANDIDATE_PURPOSE_DIR" ),
    "interpreter"  : ( "reuse candidate search interpreter",    "LUPIN_REUSE_CANDIDATE_INTERPRETER" ),
    "handoff"      : ( "reuse candidate purpose handoff subdir",   "LUPIN_REUSE_CANDIDATE_HANDOFF_DIR" ),
    "container_root" : ( "reuse candidate container root",         "LUPIN_REUSE_CANDIDATE_CONTAINER_ROOT" )
}
HANDOFF_NOT_IN_CONTAINER = "HANDOFF_NOT_IN_CONTAINER"
ARM_KEY                  = ( "reuse candidate shortlist arm", "LUPIN_REUSE_CANDIDATE_ARM" )      # not in the key table: a blank value means the shipped default, never an error
EXPANSION_KEY            = ( "reuse candidate need expansion enabled", "LUPIN_REUSE_CANDIDATE_NEED_EXPANSION" )     # not in the key table: absent or blank means off, never an error
TRUE_WORDS               = ( "true", "1", "yes", "on" )
PROTECTED_HEAD_KEY       = ( "reuse candidate need expansion protected head", "LUPIN_REUSE_CANDIDATE_NEED_EXPANSION_PROTECTED_HEAD" )      # not in the key table: blank or absent means the default
PROTECTED_HEAD_DEFAULT   = 64
PROTECTED_HEAD_INVALID   = "PROTECTED_HEAD_INVALID"
SHORTLIST_SIZE_KEY       = "reuse candidate shortlist size"      # not in the key table: it has no override variable and no default
SHORTLIST_SIZE_INVALID   = "SHORTLIST_SIZE_INVALID"


def build_config():
    """
    Build the ConfigurationManager of this process.

    Ensures:
        - returns the manager built from the environment variable of the registered command

    Raises:
        - CandidateError DEPENDENCY_MISSING when the manager cannot be built
    """
    try:
        from cosa.config.configuration_manager import ConfigurationManager
        return ConfigurationManager( env_var_name=CONFIG_ENV_VAR )
    except Exception as e:
        raise CandidateError( DEPENDENCY_MISSING, f"no ConfigurationManager in this process: {e}" )


def _read( name, config, environ ):
    """
    Read one key.

    Ensures:
        - returns ( value, from_env ) with the environment value when it is set and not blank
        - otherwise returns the INI value, with from_env False

    Raises:
        - CandidateError DEPENDENCY_MISSING for the interpreter key, STORAGE_KEY_MISSING for the others,
          when both sources are absent or blank
    """
    ini_key, env_var = KEYS[ name ]
    env_value        = environ.get( env_var, "" ).strip()
    if env_value: return env_value, True
    manager = config if config is not None else build_config()
    value   = manager.get( ini_key, silent=True )
    value   = "" if value is None else str( value ).strip()
    if value: return value, False
    code = DEPENDENCY_MISSING if name == "interpreter" else STORAGE_KEY_MISSING
    raise CandidateError( code, f"the INI key '{ini_key}' is missing or empty and {env_var} is not set" )


def data_subdir( config=None, environ=None ):
    """
    Return the reuse-review data directory name, relative to the fleet data root.

    Requires:
        - config is a ConfigurationManager, or None to build one
        - environ is a mapping, or None for os.environ

    Ensures:
        - returns the override variable's value when set, else the INI value

    Raises:
        - CandidateError STORAGE_KEY_MISSING when neither is set
    """
    return _read( "data_subdir", config, os.environ if environ is None else environ )[ 0 ]


def candidate_dir( name, data_directory, config=None, environ=None ):
    """
    Return one candidate directory: vectors, query_cache or purpose.

    Requires:
        - name is one of "vectors", "query_cache" and "purpose"
        - data_directory is the data directory that paths.data_dir returned

    Ensures:
        - an override variable is an absolute path and is returned as it is
        - an INI value is relative to data_directory

    Raises:
        - CandidateError STORAGE_KEY_MISSING when the key is absent, or an override is not absolute
    """
    value, from_env = _read( name, config, os.environ if environ is None else environ )
    if not from_env: return pathlib.Path( data_directory ) / value
    if not pathlib.PurePath( value ).is_absolute():
        raise CandidateError( STORAGE_KEY_MISSING, f"{KEYS[ name ][ 1 ]} must be an absolute path, got {value!r}" )
    return pathlib.Path( value )


def purpose_label( config=None, environ=None ):
    """
    Return the name of the purpose-lines folder, to tag a saved raw response.

    Requires:
        - config is a ConfigurationManager, or None to build one
        - environ is a mapping, or None for os.environ

    Ensures:
        - returns the last component of the configured purpose-lines folder, from the override variable when set

    Raises:
        - CandidateError STORAGE_KEY_MISSING when neither source is set
    """
    value, _ = _read( "purpose", config, os.environ if environ is None else environ )
    return pathlib.PurePath( value ).name


def search_interpreter( config=None, environ=None ):
    """
    Return the interpreter that runs the search process.

    Ensures:
        - returns the path as a string, from the override variable or the INI key
        - the file is checked to exist

    Raises:
        - CandidateError DEPENDENCY_MISSING when the key is absent or the file is not there
    """
    value = _read( "interpreter", config, os.environ if environ is None else environ )[ 0 ]
    if not pathlib.Path( value ).is_file():
        raise CandidateError( DEPENDENCY_MISSING, f"the search interpreter {value!r} is not a file" )
    return value


def main_checkout( root ):
    """
    Return the main checkout of the repository that root belongs to.

    Requires:
        - root is a repository root or a worktree of one

    Ensures:
        - a worktree resolves to its parent checkout, the tree the containers mount
    """
    from lupin_cli.claude_code.hooks.lib.heartbeat_hold import _main_repo_path
    return pathlib.Path( _main_repo_path( pathlib.Path( root ) ) )


def handoff_dir( root, config=None, environ=None ):
    """
    Return the folder where the purpose-line job's request and response files are exchanged.

    Requires:
        - root is a repository root or a worktree of one

    Ensures:
        - an override variable is an absolute path and is returned as it is
        - an INI value is relative to the main checkout, so the containers can see it

    Raises:
        - CandidateError STORAGE_KEY_MISSING when the key is absent, or an override is not absolute
    """
    value, from_env = _read( "handoff", config, os.environ if environ is None else environ )
    if not from_env: return main_checkout( root ) / value
    if not pathlib.PurePath( value ).is_absolute():
        raise CandidateError( STORAGE_KEY_MISSING, f"{KEYS[ 'handoff' ][ 1 ]} must be an absolute path, got {value!r}" )
    return pathlib.Path( value )


def registered_checkout( root, config=None ):
    """
    Return where the containers mount a second repo's checkout.

    Requires:
        - root is a checkout of the repo or one of its worktrees
        - config is a ConfigurationManager, or None to build one

    Ensures:
        - returns the `external repo <name> path` value, the name being the main checkout's folder name
        - returns None for Lupin, whose container root is its own key, and for a repo with no such value
    """
    name = main_checkout( root ).name
    if name == chs.DEFAULT_REPO: return None
    config = build_config() if config is None else config
    return chs.read_text( config, chs.repo_key( name, "path" ) ) or None


def container_path( host_path, root, config=None, environ=None ):
    """
    Translate a host path of one repo to the path the container sees.

    Requires:
        - host_path is under the main checkout of root, or under that repo's reuse-review data folder

    Ensures:
        - a path under the main checkout answers with the checkout's container folder joined to its relative path:
          registered_checkout( root ) for a second repo, the container root key otherwise
        - a path under the reuse-review data folder of Lupin or a registered second repo is returned as it is,
          because the containers mount that folder at the host's own path

    Raises:
        - CandidateError HANDOFF_NOT_IN_CONTAINER for any other path
        - CandidateError STORAGE_KEY_MISSING when a key that is needed is absent
    """
    environ = os.environ if environ is None else environ
    main    = main_checkout( root )
    other   = registered_checkout( root, config )
    path    = pathlib.Path( host_path )
    if path == main or main in path.parents:
        container_root = other or _read( "container_root", config, environ )[ 0 ]
        return str( pathlib.PurePosixPath( container_root ) / path.relative_to( main ).as_posix() )
    if other is not None or main.name == chs.DEFAULT_REPO:
        from lupin_cli.claude_code.hooks.lib.heartbeat_hold import fleet_data_root
        data = pathlib.Path( fleet_data_root( main ) ) / data_subdir( config, environ )
        if data in path.parents: return str( path )
    raise CandidateError( HANDOFF_NOT_IN_CONTAINER, f"{host_path} is outside {main}, which is what the container mounts" )


def shortlist_arm( default, config=None, environ=None ):
    """
    Return the shortlist search arm the shipped stage runs.

    Requires:
        - default is the arm name to use when neither source names one

    Ensures:
        - returns the override variable's value when set and not blank, else the INI value when not blank, else default
        - the name is stripped and not checked here: the stage refuses an unknown arm

    Raises:
        - CandidateError DEPENDENCY_MISSING when the INI has to be read and no manager can be built
    """
    environ   = os.environ if environ is None else environ
    env_value = environ.get( ARM_KEY[ 1 ], "" ).strip()
    if env_value: return env_value
    manager = config if config is not None else build_config()
    value   = manager.get( ARM_KEY[ 0 ], silent=True )
    value   = "" if value is None else str( value ).strip()
    return value if value else default


def need_expansion_enabled( config=None, environ=None ):
    """
    Say whether the candidate stage expands each need before it searches.

    Ensures:
        - returns True only when the override variable, or, when that is blank, the INI key `reuse candidate need expansion enabled`, reads true, 1, yes or on in any case
        - returns False for a missing key, a blank value and any other word, so the shipped answer is off
        - a non-blank override variable decides alone and the INI is not read

    Raises:
        - CandidateError DEPENDENCY_MISSING when the INI has to be read and no manager can be built
    """
    environ   = os.environ if environ is None else environ
    env_value = environ.get( EXPANSION_KEY[ 1 ], "" ).strip()
    if env_value: return env_value.lower() in TRUE_WORDS
    manager = config if config is not None else build_config()
    value   = manager.get( EXPANSION_KEY[ 0 ], silent=True )
    return value is not None and str( value ).strip().lower() in TRUE_WORDS


def need_expansion_protected_head( config=None, environ=None ):
    """
    Return how many of the plain need's own top ids an expanded shortlist keeps.

    Ensures:
        - returns the override variable's value when set and not blank, else the INI key `reuse candidate need expansion protected head`, else 64
        - the value is a whole number of 0 or more; 0 keeps no id back, which is plain expansion
        - a blank or missing value is the default, never an error

    Raises:
        - CandidateError PROTECTED_HEAD_INVALID when the value is not a whole number of 0 or more
        - CandidateError DEPENDENCY_MISSING when the INI has to be read and no manager can be built
    """
    environ   = os.environ if environ is None else environ
    env_value = environ.get( PROTECTED_HEAD_KEY[ 1 ], "" ).strip()
    if env_value: text = env_value
    else:
        manager = config if config is not None else build_config()
        value   = manager.get( PROTECTED_HEAD_KEY[ 0 ], silent=True )
        text    = "" if value is None else str( value ).strip()
    if not text: return PROTECTED_HEAD_DEFAULT
    if not text.isdigit(): raise CandidateError( PROTECTED_HEAD_INVALID, f"{PROTECTED_HEAD_KEY[ 0 ]} is {text!r}, not a whole number of 0 or more" )
    return int( text )


def shortlist_size( config=None ):
    """
    Return K, how many candidates the shortlist search keeps.

    Ensures:
        - returns the INI key `reuse candidate shortlist size` as an int of 1 or more
        - there is no override variable and no default: the number is set in one place, the INI file

    Raises:
        - CandidateError STORAGE_KEY_MISSING when the key is missing or blank
        - CandidateError SHORTLIST_SIZE_INVALID when the value is not a whole number of 1 or more
        - CandidateError DEPENDENCY_MISSING when no manager can be built
    """
    manager = config if config is not None else build_config()
    if not chs.read_text( manager, SHORTLIST_SIZE_KEY ): raise CandidateError( STORAGE_KEY_MISSING, f"the INI key '{SHORTLIST_SIZE_KEY}' is missing or empty" )
    try: return chs.read_positive_int( manager, SHORTLIST_SIZE_KEY )
    except chs.CodeHealthSettingError as e: raise CandidateError( SHORTLIST_SIZE_INVALID, str( e ) ) from e
