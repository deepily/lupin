"""
The run profile: one small file that every seat of one experiment run inherits.

The design is in sections 13.3 and 13.5 of the reuse detection remediation plan.
The harness writes `run-profile.json` for each run, outside every tree. Its path travels in the
environment variable `LUPIN_RUN_PROFILE`. The launcher forwards it into each seat. The seat's voice
server inherits it, and `session_spawner.spawn_sessions` reads it there. So a grandchild is bound
by the same file as its parent.

The file is a JSON object with five keys, and one optional one.

- `run_id`, text: the run's id. It goes into every seat name, so no leftover tree matches.
- `run_tree`, an absolute path: the run's own working tree. Crew trees are cut from its head.
- `model`, text: the one model id every seat runs on.
- `deny_rules`, a list of text: the tool rules every seat is denied.
- `may_spawn`, true or false: whether a seat of this run may start seats of its own.
- `answer_sheet`, optional object: lets the ask tools answer from the run's answer sheet.
  It holds `folder` (absolute path), `judge_model`, `arm`, `phase` and `learning` (true or
  false), and may hold `freeze`, `mode`, `start_commit` and `manifest_hash`.

Anything that cannot be honoured refuses the spawn. A file may be unreadable or not parse.
A key may be missing or of the wrong type. A caller may ask for a model that is not the profile's.

The optional `seat` object says how a seat is started on the test VM, where the seats are another account's.
It holds `settings_file` and `mcp_file` (absolute paths, root-owned files of the wrapper's folder), `setting_sources`
(a list that never names the user's source) and `server_url`. A seat of a profile with it gets those files by argument,
so a child is started the same way as its parent.

The three in-session helper tools are `Agent`, `Task` and `Workflow`. Every seat of every run is
denied them, whatever the file says (13.4). `TaskCreate` is a different tool and is never added.
"""

import json
import os
import re
from urllib.parse import urlsplit

from cosa.agents.answer_sheet.freeze import MODES

RUN_PROFILE_ENV = "LUPIN_RUN_PROFILE"

# Denied to every seat of every arm (13.4). Named exactly: `TaskCreate` and its siblings stay.
HELPER_TOOLS = ( "Agent", "Task", "Workflow" )

# The rule a seat of a run that may not spawn is denied, so it cannot see the spawn tool at all.
SPAWN_TOOL_RULE = "mcp__cosa-voice__spawn_sessions"

# A run id becomes part of a tmux session name and a folder name, so it is kept to safe characters.
_RUN_ID_PATTERN = re.compile( r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$" )


class RunProfileError( ValueError ):
    """A run profile that cannot be honoured; a ValueError, so the spawn tool reports a refusal."""


def run_profile_path_from_env( environ=None ):
    """
    Name the run profile the environment points at, or None.

    Requires:
        - environ is a mapping of environment variables, or None for os.environ

    Ensures:
        - returns the stripped value of LUPIN_RUN_PROFILE when it is set and not blank
        - returns None when the variable is absent or blank. Blank is how the launcher
          says "no profile", because it always sets the variable so a tmux server born
          during a run cannot hand the run's value to a later seat
        - never raises
    """
    value = ( os.environ if environ is None else environ ).get( RUN_PROFILE_ENV, "" ).strip()
    return value or None


def _require( data, key, kind, path ):
    """
    Return data[ key ] when it has the expected type.

    Requires:
        - data is a dict, key a text key, kind a type, path the profile's path for the message

    Ensures:
        - returns the value when present and of type `kind`
        - a bool never passes as another type, and nothing else passes as a bool

    Raises:
        - RunProfileError naming the key and the file when it is missing or of another type
    """
    value = data.get( key )
    if not isinstance( value, kind ) or ( kind is not bool and isinstance( value, bool ) ):
        raise RunProfileError( f"run profile {path}: {key!r} must be a {kind.__name__}, got {value!r}" )
    return value


# The routes the run's server may call a model by. Seats sign in as they always do; this setting does not move them.
MODEL_ROUTES = ( "max", "vertex" )
# A route named here is refused, with the reason, wherever it is asked for.
REFUSED_ROUTES = { "vertex": "a run has no key of its own yet, so it would use the VM's service account" }


def read_answer_sheet( data, path ):
    """
    Return the profile's answer_sheet object after checking it, or None when absent.

    Raises:
        - RunProfileError for a missing or mistyped key, a relative folder, an unknown
          mode, or a measured run with no freeze point
    """
    if data.get( "answer_sheet" ) is None: return None
    sheet = _require( data, "answer_sheet", dict, path )
    for key in ( "folder", "judge_model", "arm", "phase" ):
        if not _require( sheet, key, str, path ).strip():
            raise RunProfileError( f"run profile {path}: answer_sheet {key!r} is blank" )
    learning = _require( sheet, "learning", bool, path )
    if not os.path.isabs( sheet[ "folder" ] ):
        raise RunProfileError( f"run profile {path}: answer_sheet folder must be an absolute path" )
    for key in ( "freeze", "mode", "start_commit", "manifest_hash" ):
        if key in sheet: _require( sheet, key, str, path )
    if "mode" in sheet and sheet[ "mode" ] not in MODES:
        raise RunProfileError( f"run profile {path}: answer_sheet mode must be one of {MODES}" )
    if not learning and not sheet.get( "freeze" ):
        raise RunProfileError( f"run profile {path}: a measured run needs a freeze point" )
    return dict( sheet )


SEAT_SOURCES = ( "project", "local" )


def read_seat( data, path ):
    """
    Return the profile's seat object after checking it, or None when absent.

    Requires:
        - data is the parsed profile; path is the profile's path for the message

    Ensures:
        - the paths are absolute and the sources are a non-empty subset of SEAT_SOURCES, so the user's source is never named
        - server_url is exactly http://127.0.0.1:<port> by its parsed parts, so no userinfo, other host, path or query gets through, because a seat reaches only its own run's server

    Raises:
        - RunProfileError for a missing or mistyped key, a relative path, a source outside SEAT_SOURCES or a server_url off the loopback
    """
    if data.get( "seat" ) is None: return None
    seat = _require( data, "seat", dict, path )
    for key in ( "settings_file", "mcp_file" ):
        if not os.path.isabs( _require( seat, key, str, path ) ):
            raise RunProfileError( f"run profile {path}: seat {key!r} must be an absolute path" )
    sources = _require( seat, "setting_sources", list, path )
    if not sources or not all( source in SEAT_SOURCES for source in sources ):
        raise RunProfileError( f"run profile {path}: seat setting_sources must be a non-empty list of {SEAT_SOURCES}" )
    url = urlsplit( _require( seat, "server_url", str, path ) )
    try:
        port = url.port
    except ValueError:
        port = None
    if url.scheme != "http" or url.hostname != "127.0.0.1" or url.netloc != f"127.0.0.1:{port}" or port is None or url.path not in ( "", "/" ) or url.query or url.fragment:
        raise RunProfileError( f"run profile {path}: seat server_url must be http://127.0.0.1:<port>, nothing else" )
    return dict( seat )


def read_run_profile( path, seat_tree=None ):
    """
    Read and check one run profile file.

    Requires:
        - path is the profile's path as text
        - seat_tree is None, or the tree a seat account owns, which the reader may not be able to see

    Ensures:
        - returns a dict with keys path (absolute), run_id, run_tree (absolute), model,
          deny_rules (a list of text) and may_spawn (bool)
        - the dict also holds answer_sheet when, and only when, the file has that object
        - run_id is one to 64 letters, digits, dots, dashes or underscores, starting
          with a letter or digit
        - run_tree is an absolute path to an existing directory; given seat_tree, it must equal seat_tree and need not exist
        - model is not blank; every deny rule is non-blank text

    Raises:
        - RunProfileError when the file cannot be read, is not a JSON object, or any
          key is missing, of the wrong type or out of range. The message names the file.
    """
    try:
        with open( path, encoding="utf-8" ) as handle:
            data = json.load( handle )
    except ( OSError, ValueError ) as e:
        raise RunProfileError( f"run profile {path} cannot be read: {e}" ) from e
    if not isinstance( data, dict ):
        raise RunProfileError( f"run profile {path} is not a JSON object" )

    run_id     = _require( data, "run_id", str, path )
    run_tree   = _require( data, "run_tree", str, path )
    model      = _require( data, "model", str, path ).strip()
    deny_rules = _require( data, "deny_rules", list, path )
    may_spawn  = _require( data, "may_spawn", bool, path )

    if not _RUN_ID_PATTERN.match( run_id ):
        raise RunProfileError( f"run profile {path}: run_id {run_id!r} must be 1 to 64 safe characters" )
    if seat_tree is not None:
        if not os.path.isabs( run_tree ) or run_tree != seat_tree:
            raise RunProfileError( f"run profile {path}: run_tree {run_tree!r} must be the seat account's tree {seat_tree!r}" )
    elif not os.path.isabs( run_tree ) or not os.path.isdir( run_tree ):
        raise RunProfileError( f"run profile {path}: run_tree {run_tree!r} must be an absolute path to a directory" )
    if not model:
        raise RunProfileError( f"run profile {path}: model is blank" )
    if not all( isinstance( rule, str ) and rule.strip() for rule in deny_rules ):
        raise RunProfileError( f"run profile {path}: every deny rule must be non-blank text, got {deny_rules!r}" )

    model_route = data.get( "model_route" )
    if model_route is not None and model_route not in MODEL_ROUTES:
        raise RunProfileError( f"run profile {path}: model_route must be one of {MODEL_ROUTES}" )
    if model_route in REFUSED_ROUTES:
        raise RunProfileError( f"run profile {path}: model_route {model_route} is refused: {REFUSED_ROUTES[ model_route ]}" )

    answer_sheet = read_answer_sheet( data, path )
    profile      = { "path"       : os.path.abspath( path ),
             "run_id"     : run_id,
             "run_tree"   : os.path.realpath( run_tree ),
             "model"      : model,
             "deny_rules" : [ rule.strip() for rule in deny_rules ],
             "may_spawn"  : may_spawn }
    if answer_sheet is not None: profile[ "answer_sheet" ] = answer_sheet
    if model_route is not None: profile[ "model_route" ] = model_route
    seat = read_seat( data, path )
    if seat is not None: profile[ "seat" ] = seat
    return profile


def write_run_profile( path, run_id, run_tree, model, deny_rules, may_spawn, answer_sheet=None, model_route=None, seat=None, seat_tree=None ):
    """
    Write a run's profile once, then read it back as a seat would.

    Requires:
        - path is where the profile goes, outside every tree; no file is there yet
        - the other arguments are the keys of the module docstring
        - seat_tree is None, or the seat account's tree when the writer cannot look into the seat's home

    Ensures:
        - the file holds the five keys as JSON, and answer_sheet, model_route and seat when given
        - returns the profile as read_run_profile returns it, so a profile no seat could honour is refused here, before any seat starts

    Raises:
        - FileExistsError if a file is already at path, so one run never takes over another's profile
        - RunProfileError when the written profile cannot be honoured
    """
    data = { "run_id": run_id, "run_tree": run_tree, "model": model, "deny_rules": list( deny_rules ), "may_spawn": may_spawn }
    if answer_sheet is not None: data[ "answer_sheet" ] = dict( answer_sheet )
    if model_route is not None: data[ "model_route" ] = model_route
    if seat is not None: data[ "seat" ] = dict( seat )
    with open( path, "x", encoding="utf-8" ) as handle:
        json.dump( data, handle )
    return read_run_profile( path, seat_tree )


def seat_deny_rules( profile ):
    """
    Every tool rule a seat of this run is denied.

    Requires:
        - profile is a dict returned by read_run_profile

    Ensures:
        - returns the profile's rules, then each of HELPER_TOOLS, then SPAWN_TOOL_RULE
          when the run may not spawn
        - each rule appears once, at its first position
        - never adds `TaskCreate` or any rule not named above
    """
    rules = list( profile[ "deny_rules" ] ) + list( HELPER_TOOLS )
    if not profile[ "may_spawn" ]: rules.append( SPAWN_TOOL_RULE )
    return list( dict.fromkeys( rules ) )


def seat_claude_args( profile ):
    """
    The arguments added to a seat's `claude` command under this profile.

    It uses `--settings`, not `--disallowedTools`, which takes several words. The launcher
    puts the brief after the arguments, so it could be read as one more tool name. A deny
    rule from any settings source cannot be overridden by another source.

    Requires:
        - profile is a dict returned by read_run_profile

    Ensures:
        - returns [ "--model", <model>, "--settings", <JSON> ], the model first
        - the JSON is an object whose permissions.deny is seat_deny_rules( profile )
        - a profile with a seat object also merges the hooks of its settings file into that JSON, and adds
          --mcp-config, --strict-mcp-config and --setting-sources, so every seat of the run gets the same files
        - the deny rules are the profile's, whatever the settings file says

    Raises:
        - RunProfileError if the seat's settings file cannot be read as a JSON object
    """
    settings = { "permissions": { "deny": seat_deny_rules( profile ) } }
    seat     = profile.get( "seat" )
    if seat is not None:
        try:
            with open( seat[ "settings_file" ], encoding="utf-8" ) as handle: given = json.load( handle )
        except ( OSError, ValueError ) as e:
            raise RunProfileError( f"run {profile[ 'run_id' ]}: the seat settings file cannot be read: {e}" ) from e
        if not isinstance( given, dict ): raise RunProfileError( f"run {profile[ 'run_id' ]}: the seat settings file is not a JSON object" )
        settings = dict( given, permissions={ "deny": seat_deny_rules( profile ) } )
    args = [ "--model", profile[ "model" ], "--settings", json.dumps( settings, separators=( ",", ":" ) ) ]
    if seat is not None: args += [ "--mcp-config", seat[ "mcp_file" ], "--strict-mcp-config", "--setting-sources", ",".join( seat[ "setting_sources" ] ) ]
    return args


def seat_of_environment( environ=None ):
    """
    Return the profile of the run this process seats for, when it has a seat object.

    Requires:
        - environ is a mapping of environment variables, or None for os.environ

    Ensures:
        - returns the profile read_run_profile gives, or None when no profile is named or it has no seat object
        - never raises: a profile that cannot be read is no seat, and the caller falls back to what it did before
    """
    path = run_profile_path_from_env( environ )
    if path is None: return None
    try:
        profile = read_run_profile( path )
    except RunProfileError:
        return None
    return profile if "seat" in profile else None


def seat_key_path( profile, home ):
    """Return where start puts a run's key in the seat's home: runs/<run id>/key."""
    return os.path.join( home, "runs", profile[ "run_id" ], "key" )


def seat_commons_root( profile, home ):
    """Return the commons root the seats of a run share: runs/<run id> in the seat's home."""
    return os.path.join( home, "runs", profile[ "run_id" ] )


def seat_model( profile, requested ):
    """
    The model a seat runs on under this profile.

    Requires:
        - profile is a dict returned by read_run_profile
        - requested is the model the caller asked for, or None or blank

    Ensures:
        - returns the profile's model when nothing was requested or the same id was

    Raises:
        - RunProfileError when another model was requested. Ids are compared as given:
          a tier name such as "opus" is not the profile's full id
    """
    wanted = ( requested or "" ).strip()
    if wanted and wanted != profile[ "model" ]:
        raise RunProfileError( f"run {profile[ 'run_id' ]} pins model {profile[ 'model' ]!r}; "
                               f"{wanted!r} was asked for. Omit the model or pass the pinned id." )
    return profile[ "model" ]


def quick_smoke_test():
    """Non-destructive: writes one profile to a temporary folder and reads it back."""
    import tempfile
    import cosa.utils.util as du
    du.print_banner( "run_profile quick smoke test", prepend_nl=True )
    with tempfile.TemporaryDirectory() as tmp:
        path = os.path.join( tmp, "run-profile.json" )
        with open( path, "w", encoding="utf-8" ) as handle:
            json.dump( { "run_id": "r1", "run_tree": tmp, "model": "stub-pinned-model",
                         "deny_rules": [ "mcp__cosa-voice__check_exists" ], "may_spawn": False }, handle )
        profile = read_run_profile( path )
        args    = seat_claude_args( profile )
        print( f"  {'✓' if args[ :2 ] == [ '--model', 'stub-pinned-model' ] else '✗'} model leads the arguments" )
        print( f"  {'✓' if 'TaskCreate' not in args[ 3 ] and 'Workflow' in args[ 3 ] else '✗'} helpers denied, TaskCreate kept" )
        print( f"  {'✓' if SPAWN_TOOL_RULE in args[ 3 ] else '✗'} a no-spawn run denies the spawn tool" )
        print( f"  {'✓' if run_profile_path_from_env( { RUN_PROFILE_ENV: ' ' } ) is None else '✗'} blank variable means no profile" )


if __name__ == "__main__":
    quick_smoke_test()
