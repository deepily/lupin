"""
Per-repo code-health settings, read from Lupin's INI through ConfigurationManager.

Each setting is a key named on the pattern `external repo <name> <kind>`, plus one global key for the data subdirectory.
A blank detection key means detect. The ceiling and the Jev token limit have no code default and are refused when blank.
The triage owner and the accountable manager are refused when blank too.
repo_context joins everything a service needs to know about one checkout.
Every bad value raises CodeHealthSettingError, and the message names the key.

Usage:
    from cosa.repo import code_health_settings as chs
    settings = chs.repo_settings( config_mgr, "lupin" )
"""
import pathlib
import re
import subprocess

from lupin_cli.claude_code.hooks.lib.heartbeat_hold import fleet_data_root
from cosa.utils.csv_text import split_csv
from cosa.utils.main_checkout import run_git

LANGUAGES_KIND   = "index languages"
SOURCE_DIRS_KIND = "index source dirs"
TEST_DIRS_KIND   = "index test dirs"
EXCLUDE_KIND     = "index exclude"
EXCLUDE_FILES_KIND   = "index exclude files"
MODULE_BASE_KIND     = "index module base"
WIKI_DIR_KIND    = "wiki dir"
TITLE_KIND       = "filed title prefix"
CEILING_KIND     = "duplicate check ceiling"
JEV_LIMIT_KIND   = "jev token limit"
OWNER_KIND       = "triage owner"
MANAGER_KIND     = "accountable manager"
DAILY_CAP_KIND   = "duplicate check daily cap"
CHECK_LANGUAGES_KIND = "duplicate check languages"
SAME_LANGUAGE_KIND   = "duplicate check same language only"
PURPOSE_RATE_KIND    = "purpose jobs per hour"
MERGE_GATES_KIND     = "merge gates"
MERGE_COMMAND_KIND   = "merge gate command"
MARKDOWN_SCOPE_KIND  = "markdown scope file"
REUSE_SINCE_KIND     = "reuse merge gate since"
SHORTLIST_SINCE_KIND = "reuse shortlist since"
MODEL_TRANSPORT_KIND = "model transport"
SHADOW_ENABLED_KIND  = "reuse shadow audit enabled"                # read by lupin_mcp.reuse_shadow, through librarian_tick's disk reader
SHADOW_CEILING_KIND  = "reuse shadow audit max tokens per drain"
SHADOW_LIFETIME_KIND = "reuse shadow audit lifetime token limit"
SHADOW_WEEKLY_KIND   = "reuse shadow audit weekly cap"
SHADOW_BUDGETS_KIND  = "reuse shadow audit budgets enabled"
SHADOW_KINDS     = ( SHADOW_ENABLED_KIND, SHADOW_CEILING_KIND, SHADOW_LIFETIME_KIND, SHADOW_WEEKLY_KIND, SHADOW_BUDGETS_KIND )
PER_REPO_KINDS   = ( LANGUAGES_KIND, SOURCE_DIRS_KIND, TEST_DIRS_KIND, EXCLUDE_KIND, EXCLUDE_FILES_KIND, MODULE_BASE_KIND, WIKI_DIR_KIND, TITLE_KIND, CEILING_KIND, JEV_LIMIT_KIND, OWNER_KIND, MANAGER_KIND, DAILY_CAP_KIND, CHECK_LANGUAGES_KIND, SAME_LANGUAGE_KIND, PURPOSE_RATE_KIND, MERGE_GATES_KIND, MERGE_COMMAND_KIND, MARKDOWN_SCOPE_KIND, REUSE_SINCE_KIND, SHORTLIST_SINCE_KIND, *SHADOW_KINDS, MODEL_TRANSPORT_KIND )
MODEL_TRANSPORTS = ( "claude", "agy" )     # the same words as model_transport.TRANSPORTS, which this module does not import because it loads the Claude SDK
DEFAULT_MODEL_TRANSPORT = "claude"
MERGE_GATE_MENU  = ( "doclint", "reuse", "repo-command", "docstring-presence" )
CHECKOUT_PATH_WORD = "path"
DATA_SUBDIR_KEY  = "code health data subdir"
DATA_SUBDIR      = "code-health"
LANGUAGES        = ( "py", "ts", "dart" )
DEFAULT_REPO     = "lupin"
WHOLE_NUMBER     = re.compile( r"[0-9]+" )
ONE_TOKEN        = re.compile( r"\S+" )
JUDGE_MODEL_KEY   = "duplicate check judge model"
REWRITE_MODEL_KEY = "duplicate check proof rewrite model"
DRAFTER_MODEL_KEY = "reuse need drafter model"
EXPANSION_MODEL_KEY = "reuse candidate need expansion model"
ALIKE_MODEL_KEY   = "duplicate check proof alike model"
NEED_WRITER_MODEL_KEY = "symindex need writer model"
SECOND_MODEL_KEY  = "reuse need second model"
DAILY_BUDGET_KEY  = "duplicate check daily call budget"
PURPOSE_AGY_MODEL_KEY = "symindex purpose writer agy model"
AGY_JUDGE_MODEL_KEY   = "duplicate check agy judge model"


class CodeHealthSettingError( ValueError ):
    """Raised when a code-health key holds a value the reader refuses; the message names the key."""


def repo_key( name, kind ):
    """
    Build the INI key of one per-repo setting.

    Requires:
        - name is a repo name from `external repos`
        - kind is one of PER_REPO_KINDS

    Ensures:
        - returns `external repo <name> <kind>`
    """
    return f"external repo {name} {kind}"


def read_text( config, key ):
    """
    Read one key as stripped text.

    Requires:
        - config has a ConfigurationManager `get` method

    Ensures:
        - returns the stripped value, or an empty string when the key is absent or blank
        - an absent key prints no splainer text
    """
    return str( config.get( key, default="", silent=True ) ).strip()


def read_entries( config, key ):
    """
    Read one key as a comma-separated list.

    Ensures:
        - returns the stripped, non-empty entries in file order
        - a blank or absent key returns an empty list
    """
    return split_csv( read_text( config, key ) )


def read_required_text( config, key ):
    """
    Read one key that has no default, as stripped text.

    Ensures:
        - returns the stripped value

    Raises:
        - CodeHealthSettingError naming the key when the value is blank or absent
    """
    text = read_text( config, key )
    if not text: raise CodeHealthSettingError( f"{key}: no value is set; this key has no default" )
    return text


def read_positive_int( config, key ):
    """
    Read one key as a positive whole number.

    Ensures:
        - returns the number as an int, at least 1

    Raises:
        - CodeHealthSettingError naming the key when the value is blank, absent, zero, negative or not a whole number
    """
    text = read_text( config, key )
    if WHOLE_NUMBER.fullmatch( text ) is None or int( text ) < 1:
        raise CodeHealthSettingError( f"{key}: {text!r} is not a positive whole number; this key has no default" )
    return int( text )


def read_optional_positive_int( config, key ):
    """
    Read one key as a positive whole number that may be left unset.

    Ensures:
        - returns the number as an int, at least 1, or None when the key is blank or absent

    Raises:
        - CodeHealthSettingError naming the key when a set value is zero, negative or not a whole number
    """
    return read_positive_int( config, key ) if read_text( config, key ) else None


def check_relative( key, entry ):
    """
    Refuse a path that is absolute or climbs out of the repo root.

    Ensures:
        - returns the entry when it is a relative path with no `..` part

    Raises:
        - CodeHealthSettingError naming the key for an absolute path or a `..` part
    """
    path = pathlib.PurePosixPath( entry )
    if path.is_absolute() or ".." in path.parts:
        raise CodeHealthSettingError( f"{key}: {entry!r} must be a path relative to the repo root, with no `..`" )
    return entry


def read_languages( config, key ):
    """
    Read one key as a list of language tokens.

    Ensures:
        - returns the entries, each one of py, ts and dart, or an empty list for a blank or absent key

    Raises:
        - CodeHealthSettingError naming the key for an entry outside py, ts and dart
    """
    entries = read_entries( config, key )
    for entry in entries:
        if entry not in LANGUAGES: raise CodeHealthSettingError( f"{key}: {entry!r} is not one of {', '.join( LANGUAGES )}" )
    return entries


def index_languages( config, name ):
    """
    Read the languages the index covers.

    Ensures:
        - returns a list of entries from py, ts and dart, or an empty list, which means detection

    Raises:
        - CodeHealthSettingError naming the key for an entry outside py, ts and dart
    """
    return read_languages( config, repo_key( name, LANGUAGES_KIND ) )


def relative_paths( config, name, kind ):
    """
    Read a list of paths relative to the repo root: the source or test dirs, or file patterns.

    Ensures:
        - returns the entries, or an empty list, which means detection

    Raises:
        - CodeHealthSettingError naming the key for an absolute entry or one with `..`
    """
    key = repo_key( name, kind )
    return [ check_relative( key, entry ) for entry in read_entries( config, key ) ]


def index_exclude( config, name ):
    """
    Read the directory names the index skips.

    Ensures:
        - returns the entries, or an empty list, which means the built-in skip names
        - an entry is a bare directory name

    Raises:
        - CodeHealthSettingError naming the key for an entry that holds a path separator
    """
    key     = repo_key( name, EXCLUDE_KIND )
    entries = read_entries( config, key )
    for entry in entries:
        if "/" in entry or "\\" in entry: raise CodeHealthSettingError( f"{key}: {entry!r} is a path; give directory names only" )
    return entries


def index_exclude_files( config, name ):
    """
    Read the path patterns the index skips, such as `tool/test_*.py`, from the repo root.

    Ensures:
        - returns the patterns, or an empty list, which skips no file by its path
        - `*` stays inside one folder and `**` crosses folders, as pathlib's full_match reads them

    Raises:
        - CodeHealthSettingError naming the key for an absolute pattern or one with `..`
    """
    return relative_paths( config, name, EXCLUDE_FILES_KIND )


def optional_relative_path( config, name, kind ):
    """
    Read one per-repo key that holds a single path relative to the repo root, or nothing.

    Ensures:
        - returns the relative path, or None when the key is blank or absent

    Raises:
        - CodeHealthSettingError naming the key for an absolute path or one with `..`
    """
    key  = repo_key( name, kind )
    text = read_text( config, key )
    return check_relative( key, text ) if text else None


def index_module_base( config, name ):
    """
    Read the folder, relative to the repo root, that dotted module names start from.

    Ensures:
        - returns the relative path, such as "src" for a repo whose packages sit in src/
        - a blank or absent key returns None, which keeps the detected base: src/ for a lupin tree, the root for any other

    Raises:
        - CodeHealthSettingError naming the key for an absolute path or one with `..`
    """
    return optional_relative_path( config, name, MODULE_BASE_KIND )


def wiki_dir( config, name ):
    """
    Read the wiki directory, relative to the repo root.

    Ensures:
        - returns the relative path, or None, which means the librarian derives `<root>/src/docs/wiki`

    Raises:
        - CodeHealthSettingError naming the key for an absolute path or one with `..`
    """
    return optional_relative_path( config, name, WIKI_DIR_KIND )


def filed_title_prefix( config, name ):
    """
    Read the prefix of a filed row's title.

    Ensures:
        - returns the configured text, or `[<NAME>]` with the name upper-cased when the key is blank or absent
    """
    return read_text( config, repo_key( name, TITLE_KIND ) ) or f"[{name.upper()}]"


def duplicate_check_ceiling( config, name ):
    """
    Read the most judge calls one duplicate-check run may make.

    Ensures:
        - returns a positive int

    Raises:
        - CodeHealthSettingError naming the key when the value is blank, absent or not a positive whole number
    """
    return read_positive_int( config, repo_key( name, CEILING_KIND ) )


def duplicate_check_daily_cap( config, name ):
    """
    Read the most judge calls the duplicate check may make for one repo in one calendar day.

    Ensures:
        - returns a positive int, or None when the key is blank or absent, which means the repo has no cap of its own

    Raises:
        - CodeHealthSettingError naming the key for a value that is not a positive whole number
    """
    return read_optional_positive_int( config, repo_key( name, DAILY_CAP_KIND ) )


def purpose_jobs_per_hour( config, name ):
    """
    Read the most purpose-line jobs one repo's vector build may submit in an hour.

    Ensures:
        - returns a positive int, or None when the key is blank or absent, which means the repo's jobs are not held back

    Raises:
        - CodeHealthSettingError naming the key for a value that is not a positive whole number
    """
    return read_optional_positive_int( config, repo_key( name, PURPOSE_RATE_KIND ) )


def duplicate_check_languages( config, name ):
    """
    Read the languages the duplicate check judges for one repo; `ts` means any script file.

    Ensures:
        - returns a list of entries from py, ts and dart; a blank or absent key returns py and ts, which is Python and script

    Raises:
        - CodeHealthSettingError naming the key for an entry outside py, ts and dart
    """
    return read_languages( config, repo_key( name, CHECK_LANGUAGES_KIND ) ) or [ "py", "ts" ]


def duplicate_check_same_language_only( config, name ):
    """
    Say whether the duplicate check compares definitions only within one language.

    Ensures:
        - returns True for `true`, in any case, and False for `false` or a blank or absent key

    Raises:
        - CodeHealthSettingError naming the key for any other word
    """
    key  = repo_key( name, SAME_LANGUAGE_KIND )
    text = read_text( config, key ).lower()
    if text not in ( "", "true", "false" ): raise CodeHealthSettingError( f"{key}: {text!r} is not true or false" )
    return text == "true"


def merge_gates( config, name ):
    """
    Read the gates the `:8000` per-repo job runs for one repo, in the order given.

    Ensures:
        - returns a list of entries from MERGE_GATE_MENU, each once; a blank or absent key returns an empty list, which means the repo has no per-repo gate job

    Raises:
        - CodeHealthSettingError naming the key for an entry outside MERGE_GATE_MENU or one given twice
        - CodeHealthSettingError naming both keys when `repo-command` is listed and the command key is blank
    """
    key   = repo_key( name, MERGE_GATES_KIND )
    gates = read_entries( config, key )
    bad   = [ g for g in gates if g not in MERGE_GATE_MENU ]
    if bad: raise CodeHealthSettingError( f"{key}: {', '.join( bad )} is not on the menu; the gates are {', '.join( MERGE_GATE_MENU )}" )
    if len( set( gates ) ) != len( gates ): raise CodeHealthSettingError( f"{key}: a gate is listed twice" )
    if "repo-command" in gates and not merge_gate_command( config, name ):
        raise CodeHealthSettingError( f"{key}: repo-command is listed and {repo_key( name, MERGE_COMMAND_KIND )} is blank" )
    return gates


def merge_gate_command( config, name ):
    """
    Read the one command the `repo-command` gate runs in a copy of the repo.

    Ensures:
        - returns the stripped command text, or an empty string when the key is blank or absent
        - the text may hold `{base}`, which the gate replaces with the merge base it measured from
    """
    return read_text( config, repo_key( name, MERGE_COMMAND_KIND ) )


def markdown_scope_file( config, name ):
    """
    Read the file that gives each markdown page of the repo a class, for the doclint gates.

    Ensures:
        - returns the path relative to the repo root, or None when the key is blank or absent, which means every page is a reference page

    Raises:
        - CodeHealthSettingError naming the key for an absolute path or one with `..`
    """
    return optional_relative_path( config, name, MARKDOWN_SCOPE_KIND )


def optional_commit( config, name, kind ):
    """
    Read one per-repo key that holds a commit, or nothing.

    Ensures:
        - returns the stripped commit text, or None when the key is blank or absent
        - a commit is 7 to 40 lowercase hexadecimal characters; whether git knows it is the reader's caller to check

    Raises:
        - CodeHealthSettingError naming the key for a value that is not a commit
    """
    key  = repo_key( name, kind )
    text = read_text( config, key )
    if not text: return None
    if not re.fullmatch( r"[0-9a-f]{7,40}", text ): raise CodeHealthSettingError( f"{key}: {text!r} is not a commit" )
    return text


def reuse_merge_gate_since( config, name ):
    """
    Read the commit after which the :8000 reuse gate checks the repo's lines and definitions.

    Ensures:
        - returns the commit, or None, which checks everything since the merge base
        - plays the part of Lupin's own `reuse merge gate since` for another repo

    Raises:
        - CodeHealthSettingError naming the key for a value that is not a commit
    """
    return optional_commit( config, name, REUSE_SINCE_KIND )


def reuse_shortlist_since( config, name ):
    """
    Read the commit after which the :8000 reuse gate judges searched lines on the shortlist.

    Ensures:
        - returns the commit, or None, which leaves the shortlist check off

    Raises:
        - CodeHealthSettingError naming the key for a value that is not a commit
    """
    return optional_commit( config, name, SHORTLIST_SINCE_KIND )


def repo_model_transport( config, name ):
    """
    Read which tool the repo's judge and purpose-line writer send their model calls through.

    Ensures:
        - returns "claude" for bounded Claude Code or "agy" for the Antigravity command-line agent
        - a blank or absent key returns "claude"

    Raises:
        - CodeHealthSettingError naming the key for any other word, so an unknown value never falls back to Claude
    """
    key  = repo_key( name, MODEL_TRANSPORT_KIND )
    text = read_text( config, key )
    if not text: return DEFAULT_MODEL_TRANSPORT
    if text not in MODEL_TRANSPORTS: raise CodeHealthSettingError( f"{key}: {text!r} is not one of {', '.join( MODEL_TRANSPORTS )}" )
    return text


def origin_repo_name( root ):
    """
    Name the repo a checkout's origin remote points at.

    Requires:
        - root is a directory

    Ensures:
        - returns the last path part of `remote.origin.url` with any `.git` removed, for a URL, an scp form or a local path
        - returns None when root is not a git checkout, has no origin, or git cannot run

    Raises:
        - nothing
    """
    try:
        url = run_git( [ "git", "-C", str( root ), "remote", "get-url", "origin" ] ).stdout.strip()
    except ( OSError, subprocess.TimeoutExpired ):
        return None
    name = re.split( r"[/:\\]", url.rstrip( "/" ) )[ -1 ]
    name = name[ :-len( ".git" ) ] if name.endswith( ".git" ) else name
    return name or None


def checkout_repo_name( root, registered ):
    """
    Say which registered repo a checkout is, even when its folder has another name.

    Requires:
        - root is a repo checkout or one of its worktrees; registered is a collection of registered repo names

    Ensures:
        - returns the fleet data folder name when it is registered, as every caller did before
        - otherwise returns the origin remote's repo name when that is registered, so a clone in a renamed folder is found
        - otherwise returns the folder name, so an unregistered checkout reads as it did before

    Raises:
        - nothing
    """
    folder = fleet_data_root( root ).name
    if folder in registered: return folder
    origin = origin_repo_name( root )
    return origin if origin in registered else folder


def checkout_model_transport( root=None, config=None ):
    """
    Read the model transport of the repo one checkout belongs to.

    Requires:
        - root is a repo checkout or one of its worktrees, or None for the project root
        - config has a ConfigurationManager `get` method, or None to build the process's own

    Ensures:
        - returns repo_model_transport for the checkout's fleet data folder name, the name repo_context uses

    Raises:
        - CodeHealthSettingError naming the key for a value other than claude or agy
    """
    if config is None:
        from cosa.config.configuration_manager import ConfigurationManager
        config = ConfigurationManager( env_var_name="LUPIN_CONFIG_MGR_CLI_ARGS" )
    return repo_model_transport( config, fleet_data_root( root ).name )


def jev_token_limit( config, name ):
    """
    Read the repo's Jev token limit.

    Ensures:
        - returns a positive int

    Raises:
        - CodeHealthSettingError naming the key when the value is blank, absent or not a positive whole number
    """
    return read_positive_int( config, repo_key( name, JEV_LIMIT_KIND ) )


def daily_call_budget( config, model ):
    """
    Read the most judge calls the duplicate check may start in one calendar day on one model.

    Requires:
        - the key holds comma-separated <model id>=<calls> pairs, such as `<opus id>=2400, <sonnet id>=2400`
        - config has a ConfigurationManager `get` method; model is the model id the run will send its calls to

    Ensures:
        - returns the calls listed for model, a positive int
        - a model the key does not list has no budget, and that is a refusal, never unlimited

    Raises:
        - CodeHealthSettingError naming the key when it is blank, a pair is malformed or repeats a model, a count is not a positive whole number, or model is not listed
    """
    text = read_text( config, DAILY_BUDGET_KEY )
    pairs = {}
    for entry in split_csv( text ):
        name, _, count = ( part.strip() for part in entry.partition( "=" ) )
        if ONE_TOKEN.fullmatch( name ) is None or WHOLE_NUMBER.fullmatch( count ) is None or int( count ) < 1:
            raise CodeHealthSettingError( f"{DAILY_BUDGET_KEY}: {entry!r} is not <model id>=<positive whole number of calls>; this key has no default" )
        if name in pairs: raise CodeHealthSettingError( f"{DAILY_BUDGET_KEY}: {name!r} is listed twice; this key has no default" )
        pairs[ name ] = int( count )
    if model not in pairs: raise CodeHealthSettingError( f"{DAILY_BUDGET_KEY}: no daily budget is listed for {model!r} (it lists {sorted( pairs )}); a model with no budget does not run" )
    return pairs[ model ]


def model_id( key, config=None ):
    """
    Read the model id one code-health caller sends its prompts to.

    Requires:
        - key is the INI key of a model id: one of this module's *_MODEL_KEY names, or another service's key, such as the notification proxy's fallback model
        - config has a ConfigurationManager `get` method, or is None to build the process's own

    Ensures:
        - returns the stripped value of the key, read when called through required_model_id, so an INI edit needs no code change
        - there is no default in code: the INI file is the only place a model id is set
        - building the process's own manager writes its start-up banner to stderr, never stdout, because the callers'
          command-line tools print their result as JSON on stdout

    Raises:
        - CodeHealthSettingError naming the key when the value is blank, absent or holds white space
    """
    from cosa.agents.shared.config_loader import required_model_id
    from cosa.config.configuration_manager import MissingConfigKeyError
    try:
        text = str( required_model_id( key, config ) ).strip()
    except MissingConfigKeyError as error:
        raise CodeHealthSettingError( f"{key}: {error}; this key has no default and lives only in lupin-app.ini" ) from error
    if ONE_TOKEN.fullmatch( text ) is None:
        raise CodeHealthSettingError( f"{key}: {text!r} is not one model id; this key has no default and lives only in lupin-app.ini" )
    return text


def data_subdir( config ):
    """
    Read the leaf folder under the fleet data root that holds code-health data.

    Ensures:
        - returns the configured name, or `code-health` when the key is blank or absent
        - the name is one path component, never a path

    Raises:
        - CodeHealthSettingError naming the key for a name with a separator, `.` or `..`
    """
    text = read_text( config, DATA_SUBDIR_KEY ) or DATA_SUBDIR
    if "/" in text or "\\" in text or text in ( ".", ".." ):
        raise CodeHealthSettingError( f"{DATA_SUBDIR_KEY}: {text!r} must be one folder name, not a path" )
    return text


def data_dir( root=None, config=None ):
    """
    Resolve the folder that holds one repo's code-health data.

    Requires:
        - root is the repo checkout, or None for the project root
        - config has a ConfigurationManager `get` method, or None to build the process's own

    Ensures:
        - returns `<fleet_data_root( root )>/<code health data subdir>` as a Path, outside the repo tree
        - never returns a path under the checkout's `io/` folder

    Raises:
        - CodeHealthSettingError naming the key when the subdir is a path
    """
    if config is None:
        from cosa.config.configuration_manager import ConfigurationManager
        config = ConfigurationManager( env_var_name="LUPIN_CONFIG_MGR_CLI_ARGS" )
    return fleet_data_root( root ) / data_subdir( config )


def repo_settings( config, name ):
    """
    Read every per-repo setting for one repo.

    Ensures:
        - returns a dict with one entry per detection or text kind, under the kind's name with spaces as underscores
        - the ceiling, the daily cap and the Jev limit are not read here, because a repo may run without them

    Raises:
        - CodeHealthSettingError naming the key for the first bad value
    """
    return { "index_languages": index_languages( config, name ), "index_source_dirs": relative_paths( config, name, SOURCE_DIRS_KIND ),
             "index_test_dirs": relative_paths( config, name, TEST_DIRS_KIND ), "index_exclude": index_exclude( config, name ),
             "index_exclude_files": index_exclude_files( config, name ), "index_module_base": index_module_base( config, name ),
             "wiki_dir": wiki_dir( config, name ), "filed_title_prefix": filed_title_prefix( config, name ) }


def repo_context( root, config=None, environ=None ):
    """
    Answer "which repo is this" for one checkout on the host.

    Requires:
        - root is a repo checkout or one of its worktrees
        - config has a ConfigurationManager `get` method, or is None to build the process's own
        - environ is a mapping that may hold the manager roster variable, or None for os.environ

    Ensures:
        - returns a dict of name, registered, settings, code_health_dir, reuse_review_dir, task_project, title_prefix, triage_owner, accountable_manager and manager_roster
        - name is the checkout's fleet data folder name, so a worktree answers with its main repo's name and keys
        - task_project is the name, and registered is True because an unregistered checkout is refused
        - manager_roster is the list of names in `COSA_VOICE_MANAGERS__<NAME>`, empty when unset
        - code_health_dir follows config, and reuse_review_dir follows the process's own data subdir setting

    Raises:
        - CodeHealthSettingError naming the repo and the checkout when the name is not in `external repos`
        - CodeHealthSettingError naming the key for a blank triage owner or accountable manager, or any bad setting
    """
    from cosa.repo.symindex import paths                                          # imported here: symindex imports this module
    from cosa.rest.voice_persona_helpers import pick_declared_managers_from_env
    if config is None:
        from cosa.config.configuration_manager import ConfigurationManager
        config = ConfigurationManager( env_var_name="LUPIN_CONFIG_MGR_CLI_ARGS" )
    name = fleet_data_root( root ).name
    if name not in paths.registered_repo_names( config ): raise CodeHealthSettingError( f"{name}: the checkout {root} is not registered; add {name!r} to `external repos`" )
    settings = repo_settings( config, name )
    return { "name"                : name,
             "registered"          : True,
             "settings"            : settings,
             "code_health_dir"     : data_dir( root, config ),
             "reuse_review_dir"    : paths.data_dir( root ),
             "task_project"        : name,
             "title_prefix"        : settings[ "filed_title_prefix" ],
             "triage_owner"        : read_required_text( config, repo_key( name, OWNER_KIND ) ),
             "accountable_manager" : read_required_text( config, repo_key( name, MANAGER_KIND ) ),
             "manager_roster"      : pick_declared_managers_from_env( name, environ ) }


def repo_of( job ):
    """
    Name the repo a registry job belongs to.

    Ensures:
        - returns the job's repo key, or lupin when it has none, so every row written before the key existed stays Lupin's
    """
    return job[ "repo" ] if "repo" in job else DEFAULT_REPO


def registry_repo_names( registry ):
    """
    List the repos that carry a row in the job registry.

    Requires:
        - registry is the dict cosa.rest.job_registry.load_registry returns, with a `jobs` list

    Ensures:
        - returns a sorted list of names: each job's `repo` value, or lupin for a job with no `repo` key
    """
    return sorted( { repo_of( job ) for job in registry[ "jobs" ] } )


def name_mismatches( checkouts ):
    """
    List repos whose registered name differs from their checkout's directory name.

    Requires:
        - checkouts maps a repo name to the path of its checkout

    Ensures:
        - returns a sorted list of names whose fleet data folder name is not the name
        - a worktree path counts as its main checkout, the rule fleet_data_root already uses
    """
    return sorted( name for name, path in checkouts.items() if fleet_data_root( path ).name != name )


def check_registry_names( registry, config ):
    """
    Refuse a registry whose repo names do not each equal their checkout's directory name.

    The data folder and the manager roster variable derive from the directory name. A row whose
    `repo` differs would read and write the wrong place. Only repos that carry a registry row are
    checked. The whole `external repos` list is not, because par-pacific and claude-plans differ from their directories.

    Requires:
        - registry is the dict cosa.rest.job_registry.load_registry returns
        - config has a ConfigurationManager `get` method, and each row's repo has `external repo <name> path`

    Ensures:
        - returns the sorted repo names that carry a row, at least one, when every name matches
        - a repo with no path key counts as failing, because its checkout cannot be compared

    Raises:
        - CodeHealthSettingError when the registry names no repo, so the check never passes on nothing
        - CodeHealthSettingError naming every repo whose name differs from its checkout's directory name or has no path
    """
    names = registry_repo_names( registry )
    if not names: raise CodeHealthSettingError( "the registry names no repo, so the directory-name check would pass on nothing" )
    paths   = { name: read_text( config, repo_key( name, CHECKOUT_PATH_WORD ) ) for name in names }
    missing = [ name for name, path in paths.items() if path == "" ]
    failing = sorted( missing + name_mismatches( { name: path for name, path in paths.items() if path != "" } ) )
    if failing: raise CodeHealthSettingError( f"repo name must equal its checkout's directory name; failing: {', '.join( failing )}" )
    return names
