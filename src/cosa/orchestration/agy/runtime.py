"""
Antigravity (agy) CLI runtime: one prompt in, one raw answer out.

Runs Google's `agy` command-line agent as a subprocess in print mode. Lupin code hands
it a single prompt for a Gemini model and reads back the text of the answer.

Design:
    - The prompt travels on standard input as one stream-json message, never on the
      command line. Prompts hold quotes and newlines, and one argv string is capped by
      the kernel at 131,072 bytes.
    - The answer is the `response` of the final `result` event on standard output. It is
      returned unparsed; the caller decides what the text means.
    - agy is an agent with tools and it runs unsandboxed. The subprocess starts with its
      working directory set to a caller-supplied scratch directory. No flag that grants
      edits is passed. Point `workspace_dir` at a disposable directory, never at a
      repository.
    - Every call without pictures passes `--settings` with LOCKDOWN_SETTINGS. agy reads it
      for that call only and saves nothing. `"agentMode": ""` turns off Auto mode, which agy 1.5.25
      starts headless runs in and which approves edits and safe commands without asking.
      `"toolPermission": "strict"` overrides a user settings file, such as the test VM's,
      that says `always-proceed`. `parse_result` refuses a run whose `init` event reports
      any other permission mode, so a future agy that ignores `--settings` fails loudly.
    - With its default agent, a model can answer a prompt by trying a tool instead of
      writing text. Print mode refuses the action and the answer comes back blank.
      `agent` names a custom agent for the call. agy finds custom agents as Markdown
      files under `.agents/agents/` in the working directory. One whose front matter
      says `tools: []` has no tools to try.
    - agy replaces its own binary when it finds an update, including in the middle of a
      run. `binary_fingerprint` identifies the binary on disk. Pass the fingerprint taken
      at the start of a run as `pinned_fingerprint`. `run_agy` then refuses to call a
      binary that has changed, and refuses an answer when the binary changed during
      the call. `agy_env` switches updating off here; the pin guards against a start by hand.
    - `pictures` lets the model look at pictures, under `picture_settings`.
      Every agy process runs under `agy_env`, so cron, systemd and SSH read the same file login.
    - There is no retry here. A timeout, a non-zero exit, a missing or failed result, and
      an empty answer all raise `AgyCallError`; the caller owns the retry policy.
The message and result shapes were read from agy 1.2.17, and again, unchanged, from 1.5.25,
1.5.26, 1.5.27, 1.5.29, 1.5.30, 1.5.32, 1.6.0, 1.6.1, 1.6.6 and 1.6.7. On each of those ten, under
LOCKDOWN_SETTINGS, agy denied a `write_file` and listed it in `denied_actions`. In 1.6.6 and 1.6.7
the step also ends in `ERROR`. Allow rules in the user's settings file still apply under `strict`.
The 503 text is from 1.2.17 only, the picture settings from 1.6.0, picture calls from 1.6.0, 1.6.1, 1.6.6 and 1.6.7.
"""

import contextlib
import hashlib
import json
import os
import re
import shutil
import stat
import subprocess
import tempfile
import time

from dataclasses import dataclass


DEFAULT_AGY_BIN         = "agy"

# The settings every call passes with --settings, for that call only. See the module docstring.
LOCKDOWN_SETTINGS = { "agentMode" : "", "toolPermission" : "strict" }

# The agy versions a run may use. model_transport.configure_agy refuses any other before the first
# call. 1.2.17 is left out: its only capture reports the permission mode "request-review", which
# parse_result refuses, so it would fail at its first call instead.
KNOWN_AGY_VERSIONS = ( "1.5.25", "1.5.26", "1.5.27", "1.5.29", "1.5.30", "1.5.32", "1.6.0", "1.6.1", "1.6.6", "1.6.7" )
DEFAULT_TIMEOUT_SECONDS = 300

# Makes agy keep its login in a file and not in the desktop keyring, however the process was
# started. Without it, the test VM's cron runs answered "authentication required" unless the SSH
# variables were set. Google's documentation does not name it (searched 30 December 2026). The name is in the
# agy program, 1.6.1 and 1.6.6, and on 1.6.6 it signed in under an empty cron-like environment
# that failed without it. So no SSH variable is faked. If a new agy drops it, a run under cron
# fails with "authentication required" again.
FILE_LOGIN_VARIABLE = "AGY_CLI_FORCE_FILE_TOKEN_STORAGE"

# agy's own switch against updating itself, and the only value it documents. agy renames its own file in the
# middle of a call. On 1 January 2027 that turned an explainer check into "could not check".
NO_SELF_UPDATE_VARIABLE = "AGY_CLI_DISABLE_AUTO_UPDATE"

# The agy versions a call with pictures may use. A version is here only when somebody has read what it does with
# the picture settings: its step events, a read outside the picture folder and a refused write. It is a shorter
# list than KNOWN_AGY_VERSIONS, whose calls have no tools. src/docs/agy-accept-a-new-version.md has the steps.
PICTURE_AGY_VERSIONS = ( "1.6.0", "1.6.1", "1.6.6", "1.6.7" )

# The outer subprocess timeout exceeds agy's own --print-timeout by this many seconds, so
# agy reports its timeout itself before the subprocess is killed.
OUTER_TIMEOUT_HEADROOM_SECONDS = 60

STDERR_TAIL_CHARS = 2000

# What agy prints when the service refuses a call for now. agy 1.2.17 prints it as
# "Eligibility check failed: UNAVAILABLE (code 503): The service is currently unavailable."
UNAVAILABLE_MARK = "(code 503)"

# Where the picture folders are made, and the temporary folder a picture call gives agy. agy reads its
# temporary folder freely, so a deny rule closes it and the picture folders must stay out of it.
PICTURE_PARENT   = "/var/tmp"
OPEN_READ_FOLDER = "/tmp"

# The name of a picture folder: this prefix and the eight characters tempfile adds. A killed call leaves its
# folder behind, so a later call removes one older than a day.
PICTURE_FOLDER_PREFIX      = "lupin-agy-pictures-"
PICTURE_FOLDER_NAME        = re.compile( re.escape( PICTURE_FOLDER_PREFIX ) + "[a-z0-9_]{8}" )
PICTURE_FOLDER_AGE_SECONDS = 24 * 60 * 60

# The events, the step types and their fields that a call with pictures may show. Each was seen in captured 1.6.0
# and 1.6.1 runs, and no captured run showed another, in those versions or in 1.6.6 and 1.6.7. A finished read of a picture carried its path, and from 1.6.1 on
# sometimes the option below as well. A read of a text file could carry a line range or an output, and a failed read
# carried an error.
PICTURE_EVENT_FIELDS = {
    "init"        : { "event", "conversation_id", "init" },
    "step_update" : { "event", "step_update" },
    "result"      : { "event", "result" }
}
# The one option agy 1.6.1 added to a picture read, in 2 of 3 captured runs; 1.6.6 and 1.6.7 send it on some reads too. Any other value, or any other option, is refused.
PICTURE_IMAGE_OPTIONS = { "MediaResolution" : "high" }
PICTURE_IMAGE_OPTION_VERSIONS = ( "1.6.1", "1.6.6", "1.6.7" )   # 1.6.0 picture calls never showed it
PICTURE_STEP_FIELDS = {
    "user_input"     : { "conversation_id", "step_index", "step_type", "state" },
    "agent_response" : { "conversation_id", "step_index", "step_type", "state", "duration_seconds", "text_delta", "usage" },
    "tool"           : { "conversation_id", "step_index", "step_type", "state", "duration_seconds", "tool_name", "tool_info" }
}

# What a call with pictures may never do.
PICTURE_DENY_RULES = ( "write_file(*)", "command(*)", "unsandboxed(*)", "read_url(*)", "execute_url(*)", "mcp(*)", f"read_file({OPEN_READ_FOLDER})" )

# The agent every call with pictures runs as. `view_file` is the name an agent
# definition uses for the tool the step events call `read_file`. On agy 1.6.0 a one-picture call cost about
# 2,600 input tokens under this agent and about 12,800 under the default one.
PICTURE_AGENT_NAME = "lupin-picture-reader"
PICTURE_AGENT_PATH = os.path.join( ".agents", "agents", PICTURE_AGENT_NAME + ".md" )
PICTURE_AGENT_TEXT = (
    "---\n"
    f"name: {PICTURE_AGENT_NAME}\n"
    "description: Reads the pictures the prompt names, then answers. Has no other tools.\n"
    "tools: [view_file]\n"
    "excludeDefaultComponents: true\n"
    "---\n"
    "You read the picture files the prompt names with your file-reading tool, then answer. You have no other tools.\n"
)


def agy_env( **extra ):
    """
    Build the environment of one agy process.

    Requires:
        - extra holds variables to set on top, all strings

    Ensures:
        - returns a copy of this process's environment; os.environ is not changed
        - FILE_LOGIN_VARIABLE is "1" unless this process already has a value for it
        - NO_SELF_UPDATE_VARIABLE is "true", whatever this process holds, so no agy process updates its own program
        - the variables in extra are set last
    """
    return { FILE_LOGIN_VARIABLE : "1", **os.environ, NO_SELF_UPDATE_VARIABLE : "true", **extra }


class AgyCallError( Exception ):
    """Raised when an agy call produced no usable answer."""


class AgyUnavailable( AgyCallError ):
    """
    Raised when agy exits non-zero with `(code 503)` in its error text.

    The service refused this call for now.

    It is an AgyCallError, so a caller that does not ask for the distinction is unchanged. A caller
    that retries can tell it from a failure a retry cannot cure, such as a quota that is used up.
    """


class AgyBinaryChanged( Exception ):
    """Raised when the agy binary on disk differs from the pinned fingerprint."""


@dataclass
class AgyResult:
    """
    The outcome of one successful agy call.

    Requires:
        - built by `run_agy` from a result event whose status is `SUCCESS`

    Ensures:
        - response is the model's answer exactly as agy reported it
        - response_bytes and response_sha describe the UTF-8 encoding of response
        - usage is agy's token report for the call (input_tokens, output_tokens,
          thinking_tokens, cache_read_tokens, total_tokens)
        - denied_actions lists tool actions print mode refused, empty when none
        - denied_actions is always a list
        - fingerprint is the binary's path, size and modification time, read before the
          call. When the call was pinned, it was also unchanged when the call ended
    """
    response         : str
    model            : str
    effort           : object
    conversation_id  : str
    num_turns        : int
    duration_seconds : float
    wall_seconds     : float
    usage            : dict
    denied_actions   : list
    response_bytes   : int
    response_sha     : str
    fingerprint      : dict


def binary_fingerprint( agy_bin=DEFAULT_AGY_BIN ):
    """
    Identify the agy binary on disk without starting it.

    The identity is read from the file itself, so taking it starts nothing.

    Requires:
        - agy_bin is a command name on the search path, or a path to the binary

    Ensures:
        - returns a dict with the resolved real path, the size in bytes and the
          modification time in nanoseconds
        - a replaced file gives a different dict unless the new file has the same path,
          size and modification time; the content is not hashed

    Raises:
        - AgyCallError if agy_bin cannot be found or cannot be read
    """
    resolved = shutil.which( agy_bin )
    if resolved is None:
        raise AgyCallError( f"agy binary not found: {agy_bin!r} is not on PATH and is not an executable path" )

    real_path = os.path.realpath( resolved )

    try:
        found = os.stat( real_path )
    except OSError as error:
        raise AgyCallError( f"agy binary cannot be read: {error}" )

    return {
        "path"     : real_path,
        "size"     : found.st_size,
        "mtime_ns" : found.st_mtime_ns
    }


def agy_version( agy_bin=DEFAULT_AGY_BIN, runner=None ):
    """
    Ask agy for its version string.

    This starts agy, under agy_env, so the start updates nothing. Call it once at the start
    of a run, then take the fingerprint.

    Requires:
        - agy_bin is a command name on the search path, or a path to the binary
        - runner (optional) is a subprocess.run-compatible callable

    Ensures:
        - returns the first line of `agy --version`, stripped

    Raises:
        - AgyCallError if agy cannot be started, exits non-zero, times out, or prints
          nothing
    """
    runner = runner if runner is not None else subprocess.run

    try:
        result = runner( [ agy_bin, "--version" ], capture_output=True, text=True, timeout=60, env=agy_env() )
    except subprocess.TimeoutExpired:
        raise AgyCallError( "agy --version timed out after 60s" )
    except OSError as error:
        raise AgyCallError( f"agy --version could not be started: {error}" )

    lines = ( result.stdout or "" ).strip().splitlines()
    if result.returncode != 0 or not lines:
        raise AgyCallError( f"agy --version failed: exit={result.returncode}, stderr={( result.stderr or '' )[ :500 ]}" )

    return lines[ 0 ].strip()


def agy_models( agy_bin=DEFAULT_AGY_BIN, runner=None ):
    """
    Ask agy which model names it accepts.

    Requires:
        - agy_bin is a command name on the search path, or a path to the binary
        - runner (optional) is a subprocess.run-compatible callable

    Ensures:
        - returns the names in agy's order, one for each stdout line holding a name, a tab and a label

    Raises:
        - AgyCallError if agy cannot be started, exits non-zero, times out, or names no model
    """
    runner = runner if runner is not None else subprocess.run

    try:
        result = runner( [ agy_bin, "models" ], capture_output=True, text=True, timeout=60, env=agy_env() )
    except subprocess.TimeoutExpired:
        raise AgyCallError( "agy models timed out after 60s" )
    except OSError as error:
        raise AgyCallError( f"agy models could not be started: {error}" )

    if result.returncode != 0:
        raise AgyCallError( f"agy models failed: exit={result.returncode}, stderr={( result.stderr or '' )[ :500 ]}" )
    names = [ line.split( "\t" )[ 0 ].strip() for line in ( result.stdout or "" ).splitlines() if "\t" in line ]
    if not names: raise AgyCallError( "agy models named no model" )

    return names


def build_argv( *, model, timeout_seconds, effort=None, agent=None, agy_bin=DEFAULT_AGY_BIN, settings=None ):
    """
    Build the agy print-mode command line for one call.

    Requires:
        - model is an agy model identifier, for example "gemini-3.1-pro-high"
        - timeout_seconds is a positive integer
        - effort is None or one of agy's reasoning effort names
        - agent is None or the name of an agent agy can find from its working directory
        - settings is None for LOCKDOWN_SETTINGS, or what picture_settings returned

    Ensures:
        - the prompt flag is attached empty (`-p=`); the prompt itself goes on stdin
        - the time limit carries a unit ("300s"); agy rejects a bare integer
        - carries --new-project so calls share no conversation state
        - carries --disable-slash-commands so a prompt beginning with "/" is sent as text
        - carries --settings with settings as JSON, on every call
        - never carries --mode accept-edits, --sandbox or --dangerously-skip-permissions
        - carries --effort only when effort is given, and --agent only when agent is given
    """
    if settings is None: settings = LOCKDOWN_SETTINGS

    argv = [
        agy_bin,
        "-p=",
        "--model", model,
        "--print-timeout", f"{timeout_seconds}s",
        "--new-project",
        "--disable-slash-commands",
        "--input-format", "stream-json",
        "--output-format", "stream-json",
        "--settings", json.dumps( settings )
    ]

    if effort is not None: argv.extend( [ "--effort", effort ] )
    if agent  is not None: argv.extend( [ "--agent",  agent  ] )

    return argv


def build_stdin( prompt ):
    """
    Encode a prompt as the single stream-json line agy reads from standard input.

    Requires:
        - prompt is a non-empty string

    Ensures:
        - returns one newline-terminated JSON line carrying a user message
        - quotes, backslashes, newlines and non-ASCII text survive unchanged

    Raises:
        - ValueError if prompt is empty or whitespace
    """
    if not prompt.strip():
        raise ValueError( "prompt is empty" )

    message = {
        "event"   : "user",
        "message" : { "role" : "user", "content" : prompt }
    }

    return json.dumps( message, ensure_ascii=False ) + "\n"


def read_picture( path ):
    """
    Read a picture file and say which type its first bytes show.

    Requires:
        - path is a string or path object

    Ensures:
        - returns ( data, extension ), where extension is "png", "jpg" or "webp"
        - the type comes from the content; the file's own name is not looked at
        - a link is followed only when the file it leads to is in the link's own folder

    Raises:
        - ValueError if path is not a readable regular file, is a link that leads to another
          folder, or holds no PNG, JPEG or WebP picture
    """
    real = os.path.realpath( path )
    if os.path.dirname( real ) != os.path.realpath( os.path.dirname( os.path.abspath( path ) ) ):
        raise ValueError( f"picture is a link that leads out of its folder: {path}" )

    if not os.path.isfile( real ):
        raise ValueError( f"picture is not a file: {path}" )

    try:
        with open( real, "rb" ) as f: data = f.read()
    except OSError as error:
        raise ValueError( f"picture cannot be read: {error}" )

    if data.startswith( b"\x89PNG\r\n\x1a\n" ):                  return data, "png"
    if data.startswith( b"\xff\xd8\xff" ):                       return data, "jpg"
    if data[ :4 ] == b"RIFF" and data[ 8:12 ] == b"WEBP":        return data, "webp"

    raise ValueError( f"picture is not a PNG, JPEG or WebP file: {path}" )


def remove_old_picture_folders():
    """
    Remove the picture folders that killed calls of this user left behind.

    Requires:
        - nothing; a PICTURE_PARENT that is absent or cannot be listed is left alone

    Ensures:
        - removes a folder in PICTURE_PARENT only when its whole name matches PICTURE_FOLDER_NAME,
          this user owns it, and it is more than PICTURE_FOLDER_AGE_SECONDS old
        - a link is never followed or removed, and nothing else in PICTURE_PARENT is touched
        - a folder that cannot be looked at or removed is left for a later call
    """
    try:
        names = os.listdir( PICTURE_PARENT )
    except OSError:
        return

    for name in names:
        if not PICTURE_FOLDER_NAME.fullmatch( name ): continue

        folder = os.path.join( PICTURE_PARENT, name )
        try:
            found = os.lstat( folder )
        except OSError:
            continue

        old = time.time() - found.st_mtime > PICTURE_FOLDER_AGE_SECONDS
        if stat.S_ISDIR( found.st_mode ) and found.st_uid == os.getuid() and old: shutil.rmtree( folder, ignore_errors=True )


@contextlib.contextmanager
def copied_pictures( pictures ):
    """
    Copy pictures into a fresh folder that holds nothing else, for as long as the block runs.

    An allow rule covers a whole folder, so the caller's own folder could show agy more than
    the pictures. The copies must also stay out of agy's temporary folder, which it reads with
    no rule at all. That folder is the one TMPDIR names, or /tmp.

    Requires:
        - pictures is a non-empty list or tuple of paths read_picture accepts

    Ensures:
        - yields the copies' real paths in the order given: picture-1.png, picture-2.jpg and so on
        - every picture is read before the folder is made, so a refusal leaves nothing behind
        - the folder is under PICTURE_PARENT and is removed when the block ends, however it ends

    Raises:
        - ValueError if pictures is not a non-empty list or tuple, or read_picture refuses one
        - AgyCallError if the folder cannot be made, filled or removed
        - AgyCallError if the folder's real path is under OPEN_READ_FOLDER
    """
    if not isinstance( pictures, ( list, tuple ) ) or not pictures:
        raise ValueError( f"pictures is not a non-empty list of paths: {pictures!r}" )

    read = [ read_picture( path ) for path in pictures ]

    try:
        with tempfile.TemporaryDirectory( prefix=PICTURE_FOLDER_PREFIX, dir=PICTURE_PARENT ) as made:
            folder = os.path.realpath( made )
            opened = os.path.realpath( OPEN_READ_FOLDER )
            if os.path.commonpath( [ folder, opened ] ) == opened:
                raise AgyCallError( f"the picture folder {folder} is under {opened}, where agy reads every file freely" )

            copies = []
            for number, ( data, extension ) in enumerate( read, start=1 ):
                copy = os.path.join( folder, f"picture-{number}.{extension}" )
                with open( copy, "wb" ) as f: f.write( data )
                copies.append( copy )

            yield copies
    except OSError as error:
        raise AgyCallError( f"the picture folder could not be made, filled or removed: {error}" )


def picture_settings( folder ):
    """
    Build the settings of a call that may read one folder and do nothing else.

    Strict mode refuses every file read, even one an allow rule names. In "request-review"
    print mode cannot ask, so agy denies whatever no rule allows.

    Requires:
        - folder is the real path of a folder copied_pictures made

    Ensures:
        - Auto mode is off and the permission mode is "request-review"
        - the one allow rule is reading folder; the deny rules are PICTURE_DENY_RULES
    """
    return {
        "agentMode"      : "",
        "toolPermission" : "request-review",
        "permissions"    : { "allow" : [ f"read_file({folder})" ], "deny" : list( PICTURE_DENY_RULES ) }
    }


def picture_prompt( prompt, copies ):
    """
    Put the place of each picture in front of a prompt.

    Requires:
        - prompt is a non-empty string; copies is a non-empty list of absolute paths

    Ensures:
        - numbers the pictures from 1 in the order given, so the prompt can say "picture 2"
        - the prompt itself follows unchanged
    """
    places = "\n".join( f"Picture {number}: {copy}" for number, copy in enumerate( copies, start=1 ) )

    return f"Before you answer, open each of these pictures with your file-reading tool. Use no other tool.\n{places}\n\n{prompt}"


def write_picture_agent( workspace_dir ):
    """
    Write the definition of the agent that can only read files, where agy looks for it.

    Requires:
        - workspace_dir is the existing directory agy will run in

    Ensures:
        - workspace_dir holds PICTURE_AGENT_TEXT at PICTURE_AGENT_PATH; it is left there
        - the file is put in place whole, so a call beside this one never reads half of it
        - returns the agent's name

    Raises:
        - AgyCallError if the definition cannot be written
    """
    target = os.path.join( workspace_dir, PICTURE_AGENT_PATH )

    try:
        os.makedirs( os.path.dirname( target ), exist_ok=True )
        handle, made = tempfile.mkstemp( prefix=PICTURE_AGENT_NAME + "-", suffix=".tmp", dir=os.path.dirname( target ) )
        try:
            with os.fdopen( handle, "w", encoding="utf-8" ) as f: f.write( PICTURE_AGENT_TEXT )
            os.replace( made, target )
        except OSError:
            os.remove( made )
            raise
    except OSError as error:
        raise AgyCallError( f"the picture agent could not be written: {error}" )

    return PICTURE_AGENT_NAME


def check_pictures_read( stdout, result, copies, version=None ):
    """
    Confirm from agy's own output that it read every picture and took no other action.

    The answer is not looked at: a model can describe a picture it never saw. An action no
    rule allows is listed in `denied_actions`, and its step can still say `DONE`. A read that
    fails, or an action a deny rule matches, ends its step in `ERROR` and is not listed.

    Requires:
        - stdout is the captured output; result is the object parse_result found in it
        - copies is the list of paths picture_prompt named

    Ensures:
        - returns None when `denied_actions` is empty and every step is text or a `read_file`
          that carries the path of one of copies, and PICTURE_IMAGE_OPTIONS as well only when version is in PICTURE_IMAGE_OPTION_VERSIONS
        - an event, a step type or a field that the two PICTURE_*_FIELDS tables lack is refused
        - a step is judged on each event it has, so one that only started is judged too
        - every step must end in `DONE`, and every path in copies must have been read

    Raises:
        - AgyCallError if `denied_actions` is not empty
        - AgyCallError naming the events and steps of any other kind, the steps that failed or
          never ended, or the pictures that were never read
    """
    others, steps = [], []
    for event in stream_events( stdout ):
        kind = str( event.get( "event" ) )
        if kind not in PICTURE_EVENT_FIELDS or not PICTURE_EVENT_FIELDS[ kind ].issuperset( event ): others.append( event )
        elif kind == "step_update": steps.append( event.get( "step_update" ) )

    denied = result.get( "denied_actions" )
    if denied:
        raise AgyCallError( f"agy denied an action in a call with pictures: {denied!r}; its steps: {str( steps )[ -STDERR_TAIL_CHARS: ]}" )

    read, last = [], {}
    for step in steps:
        if not isinstance( step, dict ) or type( step.get( "step_index" ) ) is not int:
            others.append( step )
            continue

        kind    = str( step.get( "step_type" ) )
        picture = next( ( copy for copy in copies if step.get( "tool_info" ) in picture_read_infos( copy, version ) ), None )
        is_read = step.get( "tool_name" ) == "read_file" and picture is not None
        if kind not in PICTURE_STEP_FIELDS or not PICTURE_STEP_FIELDS[ kind ].issuperset( step ) or ( kind == "tool" and not is_read ): others.append( step )

        # A step that has failed stays failed, whatever it says afterwards.
        state = step.get( "state" )
        if last.get( step[ "step_index" ], "ACTIVE" ) in ( "ACTIVE", "DONE" ): last[ step[ "step_index" ] ] = state
        if is_read and state == "DONE": read.append( picture )

    if others:
        raise AgyCallError( f"agy did something other than read the pictures: {str( others )[ -STDERR_TAIL_CHARS: ]}" )

    unfinished = [ step for step in steps if last[ step[ "step_index" ] ] != "DONE" ]
    if unfinished:
        raise AgyCallError( f"agy had a step that failed or never ended in a call with pictures: {str( unfinished )[ -STDERR_TAIL_CHARS: ]}" )

    unread = [ copy for copy in copies if copy not in read ]
    if unread:
        raise AgyCallError( f"agy never read {len( unread )} of {len( copies )} pictures: {unread}" )


def picture_read_infos( copy, version=None ):
    """
    List the forms a read of the picture file copy may take in a step's tool_info.

    Ensures:
        - the path alone, and nothing else, for any version outside PICTURE_IMAGE_OPTION_VERSIONS
        - for a version in it, also the path with PICTURE_IMAGE_OPTIONS beside it
    """
    forms = [ { "name" : "read_file", "parameters" : { "Path" : copy } } ]
    if version in PICTURE_IMAGE_OPTION_VERSIONS: forms.append( { "name" : "read_file", "parameters" : { "Path" : copy, "ImageOptions" : PICTURE_IMAGE_OPTIONS } } )
    return forms


def stream_events( stdout ):
    """
    Read the JSON events out of agy's stream-json output.

    Requires:
        - stdout is the captured standard output of a print-mode call, or None

    Ensures:
        - returns the lines that are JSON objects, in order; any other line is skipped
        - lines are split on the newline character only, so an answer holding another
          Unicode line separator stays on one line
    """
    events = []

    for line in ( stdout or "" ).split( "\n" ):
        # json.loads raises ValueError for bad JSON and for an over-long integer, and
        # RecursionError for very deep nesting.
        try:
            event = json.loads( line )
        except ( ValueError, RecursionError ):
            continue

        if isinstance( event, dict ): events.append( event )

    return events


def parse_result( stdout, permission_mode=LOCKDOWN_SETTINGS[ "toolPermission" ] ):
    """
    Find the final result event in agy's stream-json output; refuse a run not locked down.

    Requires:
        - stdout is the captured standard output of a print-mode call, or None
        - permission_mode is the `toolPermission` of the settings the call was given

    Ensures:
        - returns the `result` object of the last event whose `event` is "result"
        - stream_events decides what counts as an event
        - every `init` event must report permission_mode
        - a `SUCCESS` result needs at least one `init` event. A result with another status
          and no `init` event is returned, so the caller can report agy's own error

    Raises:
        - AgyCallError if no result event is present, or the last one carries no
          result object
        - AgyCallError if an `init` event reports another permission mode or none, or a
          `SUCCESS` result comes with no `init` event
    """
    found = None
    seen  = False
    modes = []

    for event in stream_events( stdout ):
        if event.get( "event" ) == "result":
            seen  = True
            found = event.get( "result" )
        elif event.get( "event" ) == "init":
            init = event.get( "init" )
            modes.append( init.get( "permission_mode" ) if isinstance( init, dict ) else None )

    if not seen:
        raise AgyCallError( "agy printed no result event" )

    if not isinstance( found, dict ):
        raise AgyCallError( f"agy result event carries no result object: {found!r}" )

    # agy reads --settings for the call; if it ever stops honouring it, the run is refused here.
    for mode in modes:
        if mode != permission_mode:
            raise AgyCallError( f"agy ran with permission mode {mode!r}, not {permission_mode!r}: the --settings lockdown did not take" )

    if not modes and found.get( "status" ) == "SUCCESS":
        raise AgyCallError( "agy printed no init event, so the permission mode of a successful run is unknown" )

    return found


# Each key a successful result must carry, with the type it must have.
RESULT_FIELD_TYPES = {
    "response"         : str,
    "conversation_id"  : str,
    "num_turns"        : int,
    "duration_seconds" : ( int, float ),
    "usage"            : dict
}


def check_success_fields( result ):
    """
    Confirm a successful result object carries every field `AgyResult` is built from.

    Requires:
        - result is a dict

    Ensures:
        - returns None when every key of RESULT_FIELD_TYPES is present with its type
        - a boolean is never accepted, although Python counts it as an integer

    Raises:
        - AgyCallError naming the first field that is missing or of the wrong type
    """
    for name, kind in RESULT_FIELD_TYPES.items():
        if name not in result:
            raise AgyCallError( f"agy result is missing the field {name!r}" )

        if isinstance( result[ name ], bool ) or not isinstance( result[ name ], kind ):
            raise AgyCallError( f"agy result field {name!r} has the wrong type: {result[ name ]!r}" )


def run_agy( prompt, *, model, workspace_dir, timeout_seconds=DEFAULT_TIMEOUT_SECONDS, effort=None, agent=None,
             agy_bin=DEFAULT_AGY_BIN, pinned_fingerprint=None, runner=None, pictures=None ):
    """
    Send one prompt to a model through agy and return its raw answer.

    Requires:
        - prompt is a non-empty string
        - model is an agy model identifier
        - workspace_dir is an existing scratch directory; agy runs with it as its working
          directory and can see what is in it
        - timeout_seconds is a positive integer; agy reads zero as no limit
        - agent (optional) names a custom agent defined under workspace_dir; not with pictures
        - pinned_fingerprint (optional) is a `binary_fingerprint` taken earlier
        - runner (optional) is a subprocess.run-compatible callable, injected by tests
        - pictures (optional) is a non-empty list of PNG, JPEG or WebP paths; the prompt can
          call them picture 1, picture 2 and so on

    Ensures:
        - without pictures the call runs under LOCKDOWN_SETTINGS
        - with pictures it runs under picture_settings as the agent of write_picture_agent, over
          the copies of copied_pictures, with TMPDIR set, and check_pictures_read must pass
        - with pictures agy must first report a version in PICTURE_AGY_VERSIONS, and is then pinned
        - refuses before calling when the binary differs from pinned_fingerprint
        - with a pin, refuses the answer when the binary changed while the call ran
        - starts the binary by the resolved path that was fingerprinted
        - the prompt is passed on standard input, encoded as UTF-8
        - agy runs under agy_env, so it reads its login from a file
        - returns an AgyResult only for exit 0 with a `SUCCESS` result and a non-blank answer

    Raises:
        - ValueError if prompt is not a non-empty string, workspace_dir is not a
          directory, timeout_seconds is not a positive integer, pictures come with an agent,
          or a picture is refused
        - AgyBinaryChanged if the binary on disk differs from its pin, before or after the call
        - AgyUnavailable, an AgyCallError, on a non-zero exit whose error text carries
          `(code 503)`. The match is on that substring of the last STDERR_TAIL_CHARS
          characters of standard error, not on the exit code: agy 1.2.17 exits 1 for it
        - AgyCallError on timeout, a binary that cannot be started, output that is not
          UTF-8, any other non-zero exit, a missing or malformed result, a status that is
          not `SUCCESS`, a picture not read, an action denied beside pictures, or a blank answer
    """
    if not isinstance( prompt, str ):
        raise ValueError( f"prompt is not a string: {prompt!r}" )

    if not os.path.isdir( workspace_dir ):
        raise ValueError( f"workspace_dir is not a directory: {workspace_dir}" )

    # bool is an int subclass, and True would render as the time limit "Trues".
    if isinstance( timeout_seconds, bool ) or not isinstance( timeout_seconds, int ) or timeout_seconds <= 0:
        raise ValueError( f"timeout_seconds is not a positive integer: {timeout_seconds!r}" )

    if pictures is not None and agent is not None:
        raise ValueError( f"a call with pictures runs as its own agent, so agent cannot be given: {agent!r}" )

    stdin_text  = build_stdin( prompt )
    fingerprint = binary_fingerprint( agy_bin )

    if pinned_fingerprint is not None and fingerprint != pinned_fingerprint:
        raise AgyBinaryChanged( f"agy binary changed since the run began: pinned {pinned_fingerprint}, now {fingerprint}" )

    if pictures is not None:
        remove_old_picture_folders()

        version = agy_version( fingerprint[ "path" ], runner=runner )
        if version not in PICTURE_AGY_VERSIONS:
            raise AgyCallError( f"agy {version} is not a version whose picture behaviour has been read: {', '.join( PICTURE_AGY_VERSIONS )}. See src/docs/agy-accept-a-new-version.md" )

        # An agy started by hand can update the file meanwhile, so the version holds only for an unchanged binary.
        if binary_fingerprint( fingerprint[ "path" ] ) != fingerprint:
            raise AgyBinaryChanged( f"agy binary changed while it was asked for its version: was {fingerprint}" )
        pinned_fingerprint = fingerprint

    runner   = runner if runner is not None else subprocess.run
    settings = LOCKDOWN_SETTINGS
    env      = agy_env()

    with contextlib.nullcontext( [] ) if pictures is None else copied_pictures( pictures ) as copies:
        if copies:
            settings   = picture_settings( os.path.dirname( copies[ 0 ] ) )
            stdin_text = build_stdin( picture_prompt( prompt, copies ) )
            env        = agy_env( TMPDIR=OPEN_READ_FOLDER )
            agent      = write_picture_agent( workspace_dir )

        # The resolved path, so the file that was fingerprinted is the file that runs. A
        # relative agy_bin would otherwise be looked up again from workspace_dir.
        argv = build_argv( model=model, timeout_seconds=timeout_seconds, effort=effort, agent=agent, agy_bin=fingerprint[ "path" ], settings=settings )

        outer_timeout = timeout_seconds + OUTER_TIMEOUT_HEADROOM_SECONDS
        started       = time.monotonic()

        try:
            completed = runner( argv, input=stdin_text, capture_output=True, text=True, encoding="utf-8", timeout=outer_timeout, cwd=workspace_dir, env=env )
        except subprocess.TimeoutExpired:
            raise AgyCallError( f"agy timed out after {outer_timeout}s (model {model})" )
        except OSError as error:
            raise AgyCallError( f"agy could not be started (model {model}): {error}" )
        except UnicodeError as error:
            raise AgyCallError( f"agy input or output is not valid UTF-8 (model {model}): {error}" )

        wall_seconds = round( time.monotonic() - started, 3 )

    if pinned_fingerprint is not None:
        try:
            after = binary_fingerprint( fingerprint[ "path" ] )
        except AgyCallError:
            after = None

        if after != fingerprint:
            raise AgyBinaryChanged( f"agy binary changed while the call ran: was {fingerprint}, now {after}" )
    stderr_tail  = ( completed.stderr or "" )[ -STDERR_TAIL_CHARS: ]

    if completed.returncode != 0:
        failure = AgyUnavailable if UNAVAILABLE_MARK in stderr_tail else AgyCallError
        raise failure( f"agy exited {completed.returncode} (model {model}); stderr: {stderr_tail}" )

    result = parse_result( completed.stdout, settings[ "toolPermission" ] )

    # A result with no status field reads as status None and fails here.
    status = result.get( "status" )
    if status != "SUCCESS":
        raise AgyCallError( f"agy result status {status} (model {model}): {result.get( 'error', '' )}" )

    check_success_fields( result )

    # Before the blank-answer check: a denied read ends the turn with a blank answer.
    if copies: check_pictures_read( completed.stdout, result, copies, version )

    response = result[ "response" ]
    if not response.strip():
        raise AgyCallError( f"agy returned a blank answer (model {model})" )

    # agy includes denied_actions only when print mode refused a tool action.
    denied_actions = result.get( "denied_actions" )
    if denied_actions is None: denied_actions = []

    if not isinstance( denied_actions, list ):
        raise AgyCallError( f"agy result field 'denied_actions' has the wrong type: {denied_actions!r}" )

    encoded = response.encode( "utf-8" )

    return AgyResult(
        response         = response,
        model            = model,
        effort           = effort,
        conversation_id  = result[ "conversation_id" ],
        num_turns        = result[ "num_turns" ],
        duration_seconds = result[ "duration_seconds" ],
        wall_seconds     = wall_seconds,
        usage            = result[ "usage" ],
        denied_actions   = denied_actions,
        response_bytes   = len( encoded ),
        response_sha     = hashlib.sha256( encoded ).hexdigest(),
        fingerprint      = fingerprint
    )
