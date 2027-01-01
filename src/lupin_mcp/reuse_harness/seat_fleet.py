"""
The seat side of the fleet verbs: what runs as lupin-seat for each seat action.

The seat wrapper checks every argument and then runs this module from the harness's own checkout, which the seat account cannot write.
Everything the seat can write is a claim here, never a limit: its session records, its own files, the program named `claude` in its path.
A limit holds only when a file the seat cannot write names it, or the operating system enforces it.

Each verb prints on stdout and answers 0, or says why on stderr and answers 2. Nothing is read from stdin but what the verb names.
"""
import contextlib
import hashlib
import json
import os
import re
import shutil
import stat
import subprocess
import sys
import time
import uuid
from pathlib import Path

from cosa.utils import claude_trust
from cosa.utils.atomic_json import load_json_dict, write_bytes_atomic
from lupin_cli.claude_code.hooks.lib import hook_common
from lupin_cli.claude_code.hooks.lib import session_bridge
from lupin_mcp import run_profile
from lupin_mcp import session_spawner
from lupin_mcp.reuse_harness import arms
from lupin_mcp.reuse_harness import plain_workflows, session
from lupin_mcp.reuse_harness.databases import SENDER_EMAIL
from lupin_mcp.reuse_harness.seat_wrapper import descendants_of

FOLDER          = Path( "/usr/local/lib/reuse-seat" )
PROFILE_ROOT    = Path( "/mnt/lupin-data/reuse-experiment/profiles" )
CLAUDE          = FOLDER / "bin" / "claude"
CLAUDE_HASH     = FOLDER / "claude.sha256"
LAUNCHER        = "src/scripts/start-cc-with-tmux.sh"
ROOT_UID        = 0
MIN_FREE_BYTES  = 8 * 1024 ** 3
BRIEF_BYTES     = 32 * 1024
RESULT_BYTES    = 16 * 1024    # of the test result typed after the resume prompt
KEY_PATTERN     = re.compile( r"ck_live_[A-Za-z0-9_-]{16,128}" )
PASSWORD_PATTERN = re.compile( r"[A-Za-z0-9_-]{24,128}" )
# The project name a hook resolves from where it runs is not known here, so the account answers to each name it may use.
CREDENTIAL_SECTIONS = ( "lupin", "tree", "owner" )
SESSION_PATTERN = re.compile( r"[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}" )
TMUX_PATTERN    = re.compile( r"[A-Za-z0-9._:-]{1,80}" )
TEXT_CHARS      = re.compile( r"[^ -~]" )
TEXT_LIMIT      = 64
SEAT_IDS        = 8
PROBE_BYTES     = 16 * 1024 * 1024
PROBE_SECONDS   = session.PROBE_TIMEOUT
CREW_ROLE       = "implementer"
CREW_SECONDS    = 240    # for the crew member's lookup, inside the probe verb's own limit
CREW_POLL       = 5
CREW_PROMPT     = ( "This is a start check. Call the tool mcp__cosa-voice__check_exists once, with need \"{need}\" "
                    "and language \"ts\". Then call the tool mcp__cosa-voice__commons_post once, with topic \"crew-check\" and body \"{line}\". "
                    "Then stop. Do nothing else." )
# For the arm that denies the tools, the member also says which workflow folder it was given.
DENIED_CREW_PROMPT = ( "This is a start check. Run the shell command echo \"$PLANNING_IS_PROMPTING_ROOT\" once. Then call the tool "
                       "mcp__cosa-voice__check_exists once, with need \"{need}\" and language \"ts\". Then call the tool "
                       "mcp__cosa-voice__commons_post once, with topic \"crew-check\" and body \"{line} \" followed by exactly what "
                       "the command printed. Then stop. Do nothing else." )
# The VM's copy of planning-is-prompting, which lupin-vm.sh deploys; the cascaded review reads its workflow files there.
PIP_ROOT        = "/mnt/lupin-data/planning-is-prompting"
ENVIRONMENT     = { "PATH" : f"{FOLDER}/bin:/usr/bin:/bin", "PYTHONNOUSERSITE" : "1", "PLANNING_IS_PROMPTING_ROOT" : PIP_ROOT }
NOT_WRITABLE    = stat.S_IWGRP | stat.S_IWOTH
SCOPE           = ( "systemd-run", "--user", "--scope", "--quiet", "--collect" )


class Refused( Exception ):
    """The verb will not do what was asked."""


def seat_environment( profile, tree ):
    """
    Return the variables a seat and its crew start with.

    Ensures:
        - the search path and the workflow folder, as the module's own environment has them
        - for a run that may spawn but is denied every reuse surface, the root is a copy made now beside the tree,
          with nothing in it that names a reuse tool
    """
    found = { name : ENVIRONMENT[ name ] for name in ( "PATH", "PLANNING_IS_PROMPTING_ROOT" ) }
    if all( arms.DENY_RULES[ surface ] in profile[ "deny_rules" ] for surface in arms.SURFACES ) and profile[ "may_spawn" ]:
        if not Path( PIP_ROOT ).is_dir(): raise Refused( f"there is no workflow folder at {PIP_ROOT} to copy" )
        plain = tree.parent / "planning-is-prompting"
        try: plain_workflows.copy( PIP_ROOT, plain )
        except ValueError as error: raise Refused( f"the crew's workflow copy could not be made: {error}" ) from error
        found[ "PLANNING_IS_PROMPTING_ROOT" ] = str( plain )
    return found


def check_fixed_file( path, owner, own_uid=None ):
    """
    Return path when it is a plain file nobody the seat controls can change.

    Requires:
        - owner is the one uid that may own it, or None when any uid but the seat's will do

    Ensures:
        - the path has no link in it, and neither it nor any folder above it is owned by the seat or writable by a group or others
        - a folder above it that others may write is allowed only when it is sticky and not the seat's, as /tmp is, because the seat then cannot move what is not its own
        - the file's owner is exactly owner, when owner is given

    Raises:
        - Refused naming the first place that fails
    """
    own_uid = os.getuid() if own_uid is None else own_uid
    path    = Path( path )
    if os.path.realpath( path ) != str( path ): raise Refused( f"{path} is not a path without links" )
    for place in [ path, *path.parents ]:
        about  = place.lstat()
        sticky = place != path and stat.S_ISDIR( about.st_mode ) and about.st_mode & stat.S_ISVTX
        if about.st_uid == own_uid or ( about.st_mode & NOT_WRITABLE and not sticky ): raise Refused( f"{place} can be changed by the seat" )
    if not stat.S_ISREG( path.lstat().st_mode ): raise Refused( f"{path} is not a regular file" )
    if owner is not None and path.lstat().st_uid != owner: raise Refused( f"{path} is not owned by uid {owner}" )
    return path


def check_claude( path=CLAUDE, hash_file=CLAUDE_HASH ):
    """
    Return the one program that may start a seat.

    Ensures:
        - it is a root-owned file in a root-owned chain, and its sha256 is the one the install script recorded

    Raises:
        - Refused if any of that fails
    """
    wanted = check_fixed_file( hash_file, ROOT_UID ).read_text().split()[ 0 ]
    real   = Path( os.path.realpath( path ) )
    check_fixed_file( real, ROOT_UID )
    if hashlib.sha256( real.read_bytes() ).hexdigest() != wanted: raise Refused( "the claude program is not the one that was installed" )
    return real


def read_profile( run_id, root=PROFILE_ROOT ):
    """
    Read the run's profile from the folder the seat cannot write, and return it with its path.

    Raises:
        - Refused if the file is one the seat could have changed, or it is not a profile of this run with a seat object
    """
    path = check_fixed_file( root / f"{run_id}.json", None )
    try:
        profile = run_profile.read_run_profile( str( path ) )
    except run_profile.RunProfileError as error:
        raise Refused( f"the profile of run {run_id} cannot be honoured" ) from error
    if profile[ "run_id" ] != run_id or "seat" not in profile: raise Refused( f"{path} is not the profile of run {run_id} with a seat" )
    for key in ( "settings_file", "mcp_file" ): check_fixed_file( profile[ "seat" ][ key ], ROOT_UID )
    return profile


# A seat's grep, find and rg run the claude program under these names, so each shows as a claude process while it searches.
SEARCH_TOOLS = ( b"ugrep", b"bfs", b"rg" )


def clean_text( value ):
    """Return a record's text as printable ASCII, cut to the limit; the seat's claim."""
    return TEXT_CHARS.sub( "?", str( value ) )[ :TEXT_LIMIT ]


def process_alive( pid, uid=None, proc="/proc" ):
    """Say whether the process lives and is the seat's uid, by the process table."""
    uid = os.getuid() if uid is None else uid
    try:
        lines = dict( line.split( ":", 1 ) for line in ( Path( proc ) / str( pid ) / "status" ).read_text().splitlines() if ":" in line )
    except OSError:
        return False
    return str( uid ) in lines[ "Uid" ].split()[ :1 ] and lines[ "State" ].split()[ 0 ] != "Z"


def claude_processes( uid=None, proc="/proc", seat_pids=() ):
    """
    Count the living processes of the uid named claude, which a session record may leave out.

    Requires:
        - seat_pids holds the process ids of the recorded seats

    Ensures:
        - one process is left out of the count only if both hold: it was started under a name of SEARCH_TOOLS, which runs
          claude as its built-in search tool, and it runs under a recorded seat's process
    """
    uid   = os.getuid() if uid is None else uid
    under = { child for pid in seat_pids for child in descendants_of( pid, Path( proc ) ) }
    total = 0
    for entry in Path( proc ).iterdir():
        if not entry.name.isdigit() or not process_alive( entry.name, uid, proc ): continue
        try:
            if ( entry / "comm" ).read_text().strip() != "claude": continue
            total += not ( int( entry.name ) in under and ( entry / "cmdline" ).read_bytes().split( b"\0" )[ 0 ] in SEARCH_TOOLS )
        except OSError:
            continue
    return total


def seat_records( run_id, bridges=session_bridge.build_live_bridge_index, alive=process_alive, stamp=os.stat ):
    """
    Return the live seats of one run as plain records.

    Ensures:
        - a record counts only when its file is named for a pid that is a living process of the seat's uid
        - the run's seats are those that lead back to the run id by spawned_by, as measure.run_seats finds them
        - ids and the tmux name pass their patterns or the record is left out; every other text is cut and made printable
    """
    from lupin_mcp.reuse_harness import measure
    records = []
    for path, data, ids in bridges():
        match = re.fullmatch( r"cc-([0-9]{1,9})\.json", path.name )
        if match is None or not alive( match.group( 1 ) ): continue
        ids = [ one for one in ids if isinstance( one, str ) and SESSION_PATTERN.fullmatch( one ) ][ :SEAT_IDS ]
        tmux = data.get( "tmux_session" )
        if not ids or not isinstance( tmux, str ) or not TMUX_PATTERN.fullmatch( tmux ): continue
        records.append( { "pid" : int( match.group( 1 ) ), "session_id" : ids[ 0 ], "all_ids" : ids, "tmux_session" : tmux, "spawned_by" : clean_text( data.get( "spawned_by", "" ) ),
                          "role" : clean_text( data.get( "role", "" ) ), "persona" : clean_text( ( data.get( "voice_persona" ) or {} ).get( "name", "" ) ),
                          "transcript_path" : data.get( "transcript_path" ) } )
    seats = []
    for _, record in measure.run_seats( records, run_id ):
        try:
            mtime = stamp( record[ "transcript_path" ] ).st_mtime
        except ( OSError, TypeError ):
            mtime = None
        seats.append( { key : value for key, value in record.items() if key != "transcript_path" } | { "transcript_mtime" : mtime } )
    return seats


def seat_of( run_id, session_id, **kwargs ):
    """
    Return the run's live seat that answers to session_id.

    Raises:
        - Refused if there is none; an id the seat supplied is no more than a request to look
    """
    found = [ seat for seat in seat_records( run_id, **kwargs ) if session_id in seat[ "all_ids" ] ]
    if not found: raise Refused( f"no live seat of run {run_id} answers to {session_id}" )
    return found[ 0 ]


def write_private( path, text ):
    """Write text to a new file only the seat's account reads; a link or old file is refused."""
    descriptor = os.open( path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600 )
    with os.fdopen( descriptor, "w" ) as f: f.write( text )


def trust_tree( home, tree ):
    """
    Mark one tree as trusted, refusing as the verbs do.

    Raises:
        - Refused, with the file untouched, when it exists and is not the shape of a .claude.json
    """
    try:
        claude_trust.trust_tree( home, tree )
    except ValueError as error:
        raise Refused( str( error ) ) from error


def credentials_text( port, password ):
    """
    Return the hook credentials file of one run, from its throwaway account.

    Ensures:
        - one section for each name a seat's hooks may look up, all holding the same account, and the run server as the one environment
    """
    account = f"email = {SENDER_EMAIL}\npassword = {password}\n"
    return ( "\n".join( f"[{name}]\n{account}" for name in CREDENTIAL_SECTIONS )
             + f"\n[environments]\ndefault = local\n\n[local]\napi_url = http://127.0.0.1:{port}\n" )


def scoped_runner( runner=session_spawner.default_runner, uid=None, extra=None ):
    """
    Return a runner that starts every program in the account's own systemd user scope.

    A program started through sudo stays in the caller's session, so the account's slice limits do not
    bind it. The scope puts it under the account's own manager, and that manager sits in the limited slice.
    The variables in extra reach the program, so the caller's own environment is never changed.
    """
    uid = os.getuid() if uid is None else uid

    def run( argv, env=None ):
        """Run argv in a user scope, with the account's runtime folder and bus named."""
        full = dict( os.environ if env is None else env, **( extra or {} ), XDG_RUNTIME_DIR=f"/run/user/{uid}", DBUS_SESSION_BUS_ADDRESS=f"unix:path=/run/user/{uid}/bus" )
        return runner( [ *SCOPE, *argv ], env=full )

    return run


def check_slice( session_name, runner=session_spawner.default_runner, uid=None, proc="/proc" ):
    """
    Refuse and stop the seat unless its panes run under the account's limited slice.

    Requires:
        - session_name matches the tmux name pattern

    Raises:
        - Refused when the session has no pane, or a pane's control group is not under the account's slice
    """
    uid  = os.getuid() if uid is None else uid
    done = runner( [ "tmux", "list-panes", "-t", session_name, "-F", "#{pane_pid}" ] )
    pids = [ line for line in ( done.stdout or "" ).split() if line.isdigit() ]
    for pid in pids:
        try: groups = ( Path( proc ) / pid / "cgroup" ).read_text()
        except OSError: groups = ""
        if f"/user-{uid}.slice/" in groups: continue
        runner( [ "tmux", "kill-session", "-t", session_name ] )
        raise Refused( f"the seat does not run under the limited slice of account {uid}, so it was stopped" )
    if not pids: raise Refused( "the seat has no pane to read the control group of" )


def check_manager( uid=None, exists=os.path.exists ):
    """
    Refuse unless the account's own systemd manager is running.

    Raises:
        - Refused when the manager's bus is not there, because a seat started without it would not be under the limits
    """
    uid = os.getuid() if uid is None else uid
    if not exists( f"/run/user/{uid}/bus" ): raise Refused( "the account's systemd manager is not running; the harness starts it before a run" )


def start( run_id, port, source, sink, home=None, spawn=session_spawner.spawn_sessions, check=check_claude, free=shutil.disk_usage, root=None, own=None, runner=session_spawner.default_runner, in_slice=check_slice, manager=check_manager ):
    """
    Start the run's first seat as a real fleet seat, and print its tmux session name.

    Requires:
        - source holds the run's key on its first line, the run's account password on its second and the brief after them

    Ensures:
        - nothing starts unless the account's systemd manager is running and the claude program, the profile and its two files pass their checks and the disk has room
        - the key goes into runs/<run id>/key of the seat's home, mode 0600, and the hook credentials into runs/<run id>/config; neither is an argument, and the environment holds only the config file's name
        - the run's tree, and no other, is marked trusted in the seat's .claude.json before the spawn
        - the seat is spawned by the fleet's own path under the profile, so its children get the same files
        - the seat is spawned in the account's own systemd user scope, and is stopped and refused unless its panes run under the account's limited slice

    Raises:
        - Refused for any failed check, a spawner that refuses, or a seat that did not launch
    """
    home    = Path( os.path.expanduser( "~" ) ) if home is None else home
    profile = read_profile( run_id ) if root is None else read_profile( run_id, root )
    check()
    manager()
    if profile[ "seat" ][ "server_url" ] != f"http://127.0.0.1:{port}": raise Refused( "the port is not the profile's server" )
    if free( home ).free < MIN_FREE_BYTES: raise Refused( "the disk has too little room for a run" )
    text  = source.read( BRIEF_BYTES + 512 ).decode( "utf-8" )
    key, _, rest = text.partition( "\n" )
    password, _, brief = rest.partition( "\n" )
    if not KEY_PATTERN.fullmatch( key ) or not PASSWORD_PATTERN.fullmatch( password ) or not brief.strip() or len( brief.encode( "utf-8" ) ) > BRIEF_BYTES or "\0" in brief:
        raise Refused( "the key, the password or the brief is not in the shape start takes" )
    tree = home / "runs" / run_id / "tree"
    if not tree.is_dir() or seat_records( run_id ): raise Refused( f"run {run_id} has no tree, or already has a seat" )
    trust_tree( home, tree )
    write_private( tree.parent / "key", key )
    write_private( tree.parent / "config", credentials_text( port, password ) )
    scoped = scoped_runner( runner, extra={ "LUPIN_CONFIG_FILE" : str( tree.parent / "config" ), **seat_environment( profile, tree ) } )
    try:
        result = spawn( 1, brief, run_id, script_path=str( Path( os.environ[ "LUPIN_ROOT" ] ) / LAUNCHER ), role=session.SEAT_ROLE, run_profile=profile[ "path" ], seat_tree=str( tree ), runner=scoped )
    except ValueError as error:
        raise Refused( f"the spawner refused: {error}" ) from error
    seat = result[ "spawned" ][ 0 ]
    if seat[ "status" ] != "spawned": raise Refused( f"the first seat did not launch: {clean_text( seat.get( 'reason' ) )}" )
    in_slice( seat[ "session_name" ], runner )
    sink.write( ( seat[ "session_name" ] + "\n" ).encode( "utf-8" ) )


def list_seats( run_id, source, sink, **kwargs ):
    """Print the run's live seats as JSON, with the count of claude processes the account runs."""
    seats = seat_records( run_id, **kwargs )
    count = claude_processes( seat_pids={ seat[ "pid" ] for seat in seats } )
    sink.write( json.dumps( { "seats" : seats, "claude_processes" : count } ).encode( "utf-8" ) )


def wake( run_id, session_id, port, source, sink, inject=hook_common.inject_qualifier_via_tmux, **kwargs ):
    """
    Type the fixed resume prompt into a live seat, followed by the harness's test result.

    Ensures:
        - source is read as the result: at most RESULT_BYTES of it, with every control character and line break taken out,
          so it cannot press a key; the prompt before it is this program's own
    """
    seat   = seat_of( run_id, session_id, **kwargs )
    given  = source.read( RESULT_BYTES ).decode( "utf-8", "replace" )
    result = "".join( char for char in " ".join( given.split() ) if char.isprintable() )
    prompt = session.FLEET_RESUME.replace( session.SERVER_TOKEN, f"http://127.0.0.1:{port}" )
    inject( seat[ "session_id" ], " ".join( part for part in ( prompt, result ) if part ), wrap=False )


def dismiss( run_id, session_id, source, sink, reap=session_spawner.dismiss_sessions, **kwargs ):
    """
    Dismiss one live seat of the run through its spawner's manifest, whatever its verdict.

    Raises:
        - Refused if the reap reports the seat neither killed nor already gone
    """
    seat   = seat_of( run_id, session_id, **kwargs )
    result = reap( seat[ "spawned_by" ], session_names=[ seat[ "tmux_session" ] ], reason="reuse harness: the run's cap or guard", write_memento=False, force_kill=True )
    states = [ entry[ "status" ] for entry in result[ "dismissed" ] if entry[ "session_name" ] == seat[ "tmux_session" ] ]
    if not states or states[ 0 ] not in ( "killed", "already_gone" ): raise Refused( f"seat {seat[ 'tmux_session' ]} was not dismissed" )


def crew_lookup_answer( tree, home ):
    """
    Read what the crew member's lookup answered, from the transcripts of its own folder.

    Ensures:
        - returns None while no transcript of tree holds a check_exists result, "yes" for a working answer the Jev server
          gave in that call, else "no: " and the reason
        - a transcript that is a link is not read
    """
    folder = Path( home ) / ".claude" / "projects" / re.sub( r"[^A-Za-z0-9]", "-", str( tree ) )
    events = []
    for path in sorted( folder.glob( "*.jsonl" ) ):
        if not path.is_symlink(): events += session.events_of( path.read_bytes()[ :PROBE_BYTES ].decode( "utf-8", "replace" ) )
    calls   = { block.get( "id" ) for block in session.blocks_of( events, "tool_use" ) if block.get( "name" ) == arms.DENY_RULES[ arms.SURFACE_CHECK_EXISTS ] }
    reasons = [ session.answer_failure( block, True ) for block in session.blocks_of( events, "tool_result" ) if block.get( "tool_use_id" ) in calls ]
    if not reasons: return None
    return "yes" if None in reasons else f"no: {clean_text( reasons[ -1 ] )}"


@contextlib.contextmanager
def seat_settings( mcp_file ):
    """
    Give this process the variables of the seats' tool server, and then put the old ones back.

    A lead spawns its crew from inside that server, so a spawn made here needs the same variables.

    Raises:
        - Refused if the file is not an MCP config that gives the server its variables
    """
    try:
        variables = dict( json.loads( Path( mcp_file ).read_text( encoding="utf-8" ) )[ "mcpServers" ][ "cosa-voice" ][ "env" ] )
    except ( OSError, ValueError, KeyError, TypeError ) as error:
        raise Refused( f"the seats' MCP file gives the server no variables: {type( error ).__name__}" ) from error
    before = dict( os.environ )
    os.environ.update( variables )
    try:
        yield
    finally:
        os.environ.clear()
        os.environ.update( before )


def crew_probe( run_id, port, source, sink, home=None, spawn=session_spawner.spawn_sessions, check=check_claude, root=None,
                runner=session_spawner.default_runner, in_slice=check_slice, manager=check_manager, reap=session_spawner.dismiss_sessions,
                clock=time.monotonic, sleep=time.sleep ):
    """
    Start a crew member, wait for its lookup and commons line, dismiss it, print yes or no.

    Requires:
        - the run's profile is written and its tree made; no seat of the run is alive

    Ensures:
        - the member is spawned by the fleet's own path under the profile, so it gets a tree of its own, trusted, and the run's files
        - the spawn runs with the variables of the profile's MCP file, as a lead's spawn does, and they are gone after it
        - it starts only under the account's limited slice, and is dismissed whatever happens after its launch
        - yes also needs the member's line in the commons folder the run's seats share
        - where the profile denies every reuse surface, yes means no lookup of it answered and its line reports the workflow folder it was given
        - what it answers is the seat's claim

    Raises:
        - Refused for a failed check before anything starts, or a member that could not be dismissed
    """
    home    = Path( os.path.expanduser( "~" ) ) if home is None else home
    profile = read_profile( run_id ) if root is None else read_profile( run_id, root )
    check()
    manager()
    if profile[ "seat" ][ "server_url" ] != f"http://127.0.0.1:{port}": raise Refused( "the port is not the profile's server" )
    tree = home / "runs" / run_id / "tree"
    if not tree.is_dir() or seat_records( run_id ): raise Refused( f"run {run_id} has no tree, or already has a seat" )
    environment = seat_environment( profile, tree )
    scoped = scoped_runner( runner, extra=environment )
    line   = f"crew-check {uuid.uuid4().hex[ :12 ]}"
    shared = Path( run_profile.seat_commons_root( profile, str( home ) ) ) / "io" / "commons"
    denied = all( arms.DENY_RULES[ surface ] in profile[ "deny_rules" ] for surface in arms.SURFACES )
    brief  = ( DENIED_CREW_PROMPT if denied else CREW_PROMPT ).format( need=f"{session.PROBE_NEED} (check {uuid.uuid4().hex[ :12 ]})", line=line )
    notes  = lambda: "\n".join( path.read_text( encoding="utf-8", errors="replace" ) for path in shared.glob( "*.md" ) if not path.is_symlink() )
    posted = lambda: line in notes()
    try:
        with seat_settings( profile[ "seat" ][ "mcp_file" ] ):
            seat = spawn( 1, brief, run_id, script_path=str( Path( os.environ[ "LUPIN_ROOT" ] ) / LAUNCHER ), role=CREW_ROLE,
                          run_profile=profile[ "path" ], runner=scoped )[ "spawned" ][ 0 ]
    except ValueError as error:
        sink.write( f"no: the spawner refused: {clean_text( error )}\n".encode( "utf-8" ) )
        return
    if seat[ "status" ] != "spawned":
        sink.write( f"no: the crew member did not launch: {clean_text( seat.get( 'reason' ) )}\n".encode( "utf-8" ) )
        return
    try:
        if seat[ "work_dir" ] == str( tree ): raise Refused( "it was not given a folder of its own" )
        in_slice( seat[ "session_name" ], runner )
        until  = clock() + CREW_SECONDS
        if denied:    # the member writes its line after its lookup, so the transcript is read once the line is there
            while not posted() and clock() < until: sleep( CREW_POLL )
            if crew_lookup_answer( seat[ "work_dir" ], home ) == "yes": answer = "no: its lookup answered although the arm denies it"
            elif not posted(): answer = f"no: it wrote no line in the shared commons within {CREW_SECONDS} seconds"
            else:
                wanted = environment[ "PLANNING_IS_PROMPTING_ROOT" ]
                seen   = re.search( re.escape( line ) + r"[ \t]*(\S*)", notes() ).group( 1 )
                answer = "yes" if seen == wanted else f"no: it saw the workflow folder {clean_text( seen )!r}, not the crew's copy"
        else:
            answer = crew_lookup_answer( seat[ "work_dir" ], home )
            while ( answer is None or ( answer == "yes" and not posted() ) ) and clock() < until:
                sleep( CREW_POLL )
                answer = crew_lookup_answer( seat[ "work_dir" ], home )
            if answer is None: answer = f"no: it made no lookup within {CREW_SECONDS} seconds"
            if answer == "yes" and not posted(): answer = f"no: it wrote no line in the shared commons within {CREW_SECONDS} seconds"
    except Refused as refusal:
        answer = f"no: {clean_text( refusal )}"
    finally:
        done   = reap( run_id, session_names=[ seat[ "session_name" ] ], reason="reuse harness: the dry run's crew check", write_memento=False, force_kill=True )
        states = [ entry[ "status" ] for entry in done[ "dismissed" ] if entry[ "session_name" ] == seat[ "session_name" ] ]
        if not states or states[ 0 ] not in ( "killed", "already_gone" ): raise Refused( f"the crew member {seat[ 'session_name' ]} was not dismissed" )
    sink.write( ( answer + "\n" ).encode( "utf-8" ) )


def probe( run_id, surface, port, source, sink, run=subprocess.run, check=check_claude, root=None, home=None, crew=crew_probe ):
    """
    Try one named surface in a short claude session, and print its stream-json.

    The surface "crew" runs crew_probe instead, and prints its one line.

    Ensures:
        - the prompt is session.probe_prompt's for the surface; the model, deny rules, files and sources are the profile's
        - hooks are off, so a probe is not a fleet seat; the environment is built here and holds no key
        - what the session says is the seat's claim, and it never stands in for the rights test

    Raises:
        - Refused for an unknown surface, a failed check or output past PROBE_BYTES
    """
    if surface == session.CREW_SURFACE: return crew( run_id, port, source, sink, home=None if home is None else Path( home ), check=check, root=root )
    if surface not in session.PROBE_PROMPTS: raise Refused( f"not a surface: {surface}" )
    profile = read_profile( run_id ) if root is None else read_profile( run_id, root )
    claude  = check()
    home    = os.path.expanduser( "~" ) if home is None else home
    seat    = profile[ "seat" ]
    settings = json.dumps( { "disableAllHooks" : True, "permissions" : { "deny" : run_profile.seat_deny_rules( profile ) } }, separators=( ",", ":" ) )
    argv    = [ str( claude ), "-p", session.probe_prompt( surface ), "--model", profile[ "model" ], "--setting-sources", ",".join( seat[ "setting_sources" ] ),
                "--settings", settings, "--mcp-config", seat[ "mcp_file" ], "--strict-mcp-config", "--permission-mode", session.PERMISSION_MODE,
                "--output-format", "stream-json", "--verbose", "--no-session-persistence" ]
    env     = dict( ENVIRONMENT, HOME=home, LUPIN_ROOT=profile[ "run_tree" ], PYTHONPATH=os.path.join( profile[ "run_tree" ], "src" ), **{ run_profile.RUN_PROFILE_ENV : profile[ "path" ] } )
    try:
        done = run( argv, cwd=profile[ "run_tree" ], env=env, stdin=subprocess.DEVNULL, capture_output=True, timeout=PROBE_SECONDS )
    except subprocess.TimeoutExpired as error:
        raise Refused( f"the probe ran past {PROBE_SECONDS} seconds" ) from error
    if len( done.stdout ) > PROBE_BYTES: raise Refused( "the probe wrote too much" )
    sink.write( done.stdout )


VERBS = { "start" : ( start, 2 ), "seats" : ( list_seats, 1 ), "wake" : ( wake, 3 ), "dismiss" : ( dismiss, 2 ), "probe" : ( probe, 3 ) }


def main( argv, source=None, sink=None, verbs=None ):
    """
    Run one verb; answer 0 when it ran and 2, with the reason on stderr, when it refused.

    Ensures:
        - a verb or argument count outside the verb table is refused before anything is read
    """
    source = sys.stdin.buffer if source is None else source
    sink   = sys.stdout.buffer if sink is None else sink
    verbs  = VERBS if verbs is None else verbs
    try:
        if not argv or argv[ 0 ] not in verbs or len( argv ) != verbs[ argv[ 0 ] ][ 1 ] + 1: raise Refused( f"the verbs are {', '.join( verbs )}" )
        verbs[ argv[ 0 ] ][ 0 ]( *argv[ 1: ], source, sink )
    except Refused as refusal:
        print( f"REFUSED: {refusal}", file=sys.stderr )
        return 2
    return 0


if __name__ == "__main__":
    sys.exit( main( sys.argv[ 1: ] ) )
