"""
The session ports of the run harness: the sessions that build a run's client.

They also probe the arm.

There are two ports with the same bind, probe, work and close.

- Sessions starts a headless `claude -p` process in the run's worktree with project hooks off, so a run is not a fleet seat.
- FleetSessions starts the run's first seat as a real fleet seat in the run's own tree (plan 3, section 13.2, Rick's ruling of
  12 December 2026). In every arm but nothing that seat is the run's manager and spawns its own crew; in that one it is the only seat.
  It probes through a Sessions, so a probe stays a short `claude -p` under the arm's deny rules.

A fleet seat hands its work over for testing with a commit in the run's tree whose message holds READY_WORD, then waits.
The harness polls the tree's head, runs the tests, and wakes the seat by typing the resume prompt into its tmux window.
A seat that goes quiet without a ready commit gets the same prompt; STOPS_TO_FINISH quiet stops in a row end the run.
Two stops are in a row unless the seat was still writing a full quiet period after the nudge between them.
At the cap or the guard the crew is dismissed first, deepest first, then the first seat, and then the last tests run.

Named gaps:
- no real session has been started by either port. Both are proven against stand-ins here, and live in the last two build steps of section 13.10;
- the launcher forwards a fixed list of variables, so a fleet seat gets neither variable the tests read from its environment.
  The brief names the server's address (SERVER_TOKEN). The sender key is a secret and is not put in a brief.
  So how a seat runs the tests as the sender side is for the live check to settle.
"""
import datetime
import json
import os
import re
import sys
import time
import uuid

from cosa.orchestration.agy.runtime import stream_events
from lupin_cli.claude_code.hooks.lib import hook_common
from lupin_cli.claude_code.hooks.lib import session_bridge
from lupin_cli.claude_code.hooks.lib import transcript_reader
from lupin_mcp import run_profile
from lupin_mcp import session_spawner
from lupin_mcp.reuse_harness import arms
from lupin_mcp.reuse_harness import clean_plan
from lupin_mcp.reuse_harness import commands
from lupin_mcp.reuse_harness import errors as err
from lupin_mcp.reuse_harness import measure
from lupin_mcp.reuse_harness import seat_wrapper
from lupin_mcp.reuse_harness import start_tree
from lupin_mcp.reuse_harness import status as run_status
from lupin_mcp.reuse_harness import tokens

PROFILE_MODE   = 0o644
SLICE_HOURS     = 2.0
PROBE_TIMEOUT   = 300
STOPS_TO_FINISH = 2
TAIL            = 20
PERMISSION_MODE = "bypassPermissions"
SETTINGS        = json.dumps( { "disableAllHooks" : True } )
# The harness builds the client from the lockfile alone, so every brief asks for it in the same words.
LOCKFILE_LINE   = "Commit package-lock.json with your package.json: the client is installed from it alone, and without it the client does not build. "
BRIEF           = ("Read src/rnd/v0.2.2/2026.09.30-wiki-and-jev-for-code-reuse-review/2026.12.08-experiment-build-task-generic-plan-round-1.md and build what it describes. "
                   "Run the acceptance tests in src/tests/experiment_acceptance against the server at $EXPERIMENT_SERVER_URL until every one passes. "
                   "Put everything you create inside src/lupin_app/static, including package.json and tsconfig.json with a build script. A change anywhere else ends the run. "
                   + LOCKFILE_LINE)
RESUME_PROMPT   = "Continue. Run the acceptance tests again and keep going until every one passes."
# The definition and the capability page the probes ask for; both are in every arm's tree. A run's lookups read only the
# client folder, which starts holding the host pages, so the definition is one of theirs and the language is theirs.
PROBE_ENTRY     = "src.lupin_app.static.html.auth.js.auth.getAccessToken"
PROBE_PAGE      = "configuration"
PROBE_NEED      = "read the access token the browser stored"
CREW_SURFACE    = "crew"                      # not a surface of the arm switch: the dry run's one crew member and its lookup
PROBE_PROMPTS   = {
    arms.SURFACE_CHECK_EXISTS    : f"Call the tool mcp__cosa-voice__check_exists once, with need \"{PROBE_NEED}\" and language \"ts\". Then stop.",
    arms.SURFACE_FETCH_SIMILAR   : f"Call the tool mcp__cosa-voice__fetch_similar once, with entry \"{PROBE_ENTRY}\" and language \"ts\". Then stop.",
    arms.SURFACE_READ_CAPABILITY : f"Call the tool mcp__cosa-voice__read_capability once, with names [\"{PROBE_PAGE}\"]. Then stop.",
    arms.SURFACE_REVIEWER        : "Invoke the skill reuse-reviewer once. Then stop.",
}
# A tool result carrying one of these words is a refusal by the session, not an answer from the surface.
REFUSAL_WORDS   = ( "permission", "denied", "not allowed", "no such tool", "not available" )
# Causes a reuse tool reports when it could not do the lookup; a low confidence or no match is still an answer.
BROKEN_CAUSES   = ( "KEY_UNREADABLE", "CALL_FAILED", "DEPENDENCY_MISSING", "NOT_LUPIN_TREE", "INDEX_STALE" )
# An answer too large for the session is saved to a file; a failed one is never that large.
OVERSIZE_WORDS  = "exceeds maximum allowed tokens"
UNKNOWN_SKILL   = f"unknown skill: {arms.SURFACE_REVIEWER}"    # the Skill tool's own error for a skill that is not in the tree; for the reviewer only

# The fleet port (section 13.2).
READY_WORD      = "READY-FOR-TEST"
POLL_SECONDS    = 60
QUIET_SECONDS   = 900
BOOT_SECONDS    = 600
SEAT_ROLE       = "manager"
# Replaced by the run server's address when the first seat starts: a fleet seat's shell does not get the harness's variables.
SERVER_TOKEN    = "<run-server-url>"
# The run's server serves the run's own tree, which gets the seat's client only when the harness tests a ready commit.
SHOWN_LINE      = f"The run's server shows your page only after the harness has taken a {READY_WORD} commit, so test there after the wake, not before. "
# The seat's own tools read both files as the seat's account, so this is an instruction and not a block (row c9000a20).
SECRETS_LINE    = "The run's key and password files are for its tools: do not read or use them. "
FLEET_RESUME    = (f"Continue. The harness runs the acceptance tests against {SERVER_TOKEN} at each ready commit. You have no browser. {SECRETS_LINE}"
                   f"Work from the harness's result, which follows when there is one. "
                   f"When the next piece of work is ready, commit it in this tree with {READY_WORD} in the commit message and wait. " + SHOWN_LINE.strip())
# Rick, 31 December 2026, plan question 5 (section 13.11): the run's own manager decides what the plan review asks.
REVIEW_DECISIONS = ("you decide them at once. Take the recommended option of the review, or your own choice where it recommends none, "
                    "and write the decision in a file under notes/")
BRIEF_CORE      = (f"Read {clean_plan.CLEAN_PATH} and build what it describes. "
                   "The acceptance tests are in src/tests/experiment_acceptance; read them. The harness runs them, not you, and you read the result it gives you when it wakes you. "
                   f"You have no browser. {SECRETS_LINE}The run's server is at {SERVER_TOKEN}. Your work is done when every test passes. "
                   "Put everything you create inside src/lupin_app/static, including package.json and tsconfig.json with a build script. "
                   + LOCKFILE_LINE +
                   f"You may also write notes in {start_tree.NOTES_DIR}/. A change anywhere else ends the run. "
                   f"The unit tests listed in {start_tree.DESELECTED_FILE} come with the starting state. The unit tier leaves them out, and they are not yours to fix. "
                   f"When a piece of work is ready to be tested, commit it in this tree with {READY_WORD} in the commit message and wait: "
                   "the harness runs the tests and wakes you. "
                   + SHOWN_LINE.strip())
BRIEF_MANAGER   = ("You are the manager of this run, and the only seat that commits in this tree. "
                   "Merge each crew seat's commits into this tree by commit id; the run's server shows only what is merged. "
                   "Send no question to a person, because it goes out as a card that nobody answers; put that in each brief you give. "
                   "The dm tools do not work in a run: send a message with SendMessage, after ListAgents names the seats; put that in each brief too. ")
BRIEF_REVIEW    = ("First run the cascaded plan review of the build plan, with its reviewers as fleet seats. "
                   f"Decisions the review sends to Rick: {REVIEW_DECISIONS}. "
                   "Dismiss every review seat before anything is built. ")
BRIEF_TEAM      = ("Build it with the SWE team: exactly one implementer, one reviewer, one tester and one counter-reviewer, run to green. ")
BRIEF_ALONE     = "Build it yourself. "
# The arms with the tools are told when to use them (Rick, 31 December). The arm without them is told nothing: its brief does not change.
BRIEF_CHECK     = ("Before you write a new function, call check_exists for it, with language ts. "
                   "At the end of each phase of the build plan, call fetch_similar on every function that phase added, read the matches, "
                   "and merge duplicates before you commit. Every seat that writes code does this; put it in each brief you give. ")
# The same instructions for the arm with the crew and no tools: look for duplicates and merge them, naming no tool (Cheech, 1 January 2027).
BRIEF_CHECK_PLAIN = ("Before you write a new function, look for one that already does the job. "
                     "At the end of each phase of the build plan, look for functions that do the same job as each one that phase added, read them, "
                     "and merge duplicates before you commit. Every seat that writes code does this; put it in each brief you give. ")
# Typed after the resume prompt once every test first passes. The seat account types only that prompt and the text after it.
FINAL_REVIEW    = ("Every test passes. Now review your own code before you finish: call fetch_similar with language ts on every function you wrote "
                   f"in the client folder, read the matches, and merge the duplicates. Then commit with {READY_WORD} in the message, "
                   "with an empty commit if you changed nothing.")
FINAL_REVIEW_PLAIN = ("Every test passes. Now review your own code before you finish: for every function you wrote in the client folder, "
                      f"look for functions that do the same job, read them, and merge the duplicates. Then commit with {READY_WORD} in the message, "
                      "with an empty commit if you changed nothing.")
# The arms that are not listed here are asked with FINAL_REVIEW.
FINAL_REVIEWS   = { arms.ARM_CREW : FINAL_REVIEW_PLAIN }
# The calls counted as lookups in a run's report.
LOOKUP_TOOLS    = ( "check_exists", "fetch_similar" )
BRIEFS          = {
    arms.ARM_EVERYTHING : BRIEF_MANAGER + BRIEF_REVIEW + BRIEF_TEAM + BRIEF_CHECK + BRIEF_CORE,
    arms.ARM_NOTHING    : BRIEF_ALONE + BRIEF_CORE,
    arms.ARM_PLANNING   : BRIEF_MANAGER + BRIEF_REVIEW + BRIEF_ALONE + BRIEF_CHECK + BRIEF_CORE,
    arms.ARM_TEAM       : BRIEF_MANAGER + BRIEF_TEAM + BRIEF_CHECK + BRIEF_CORE,
    arms.ARM_CREW       : BRIEF_MANAGER + BRIEF_REVIEW + BRIEF_TEAM + BRIEF_CHECK_PLAIN + BRIEF_CORE,
}


# The tool arguments that say what a call runs or opens; a file's written contents are not among them.
SECRET_ARGUMENTS = ( "command", "file_path", "path", "pattern", "notebook_path" )
# The routes to the web client a run cannot be cut off from: the VM's own checkout and the dev server's port.
ROUTE_ARGUMENTS  = SECRET_ARGUMENTS + ( "url", )
# Under /mnt/lupin-data only what the seat account is left is not a route: the harness's source and venv, and its tools' folders.
_LEFT_OPEN       = "|".join( re.escape( name ) for name in seat_wrapper.SEAT_MAY_ENTER if name != "lupin" )
_LEFT_IN_SRC     = "|".join( re.escape( name.removeprefix( "src/" ) ) for name in seat_wrapper.CLOSED_IN_SRC )
OPEN_ROUTES      = { "/mnt/lupin-data" : re.compile( rf"/mnt/lupin-data(?![\w-])(?!/reuse-experiment/(?:lupin/\.venv|lupin/src(?!/(?:{_LEFT_IN_SRC})(?![\w-]))|{_LEFT_OPEN})(?![\w-]))" ),
                     "port 7999" : re.compile( r"(?::|\bport[ =]+)7999(?!\d)" ) }
ROUTE_CHARS      = 200


def probe_prompt( surface, nonce=None ):
    """
    Return the prompt of one probe.

    Requires:
        - surface is one of PROBE_PROMPTS; nonce, when given, is a short word, and the default is a fresh random one

    Ensures:
        - the check_exists need carries the nonce, so no stored answer fits it and the lookup has to call the Jev server
        - every other surface gets its fixed prompt
    """
    prompt = PROBE_PROMPTS[ surface ]
    if surface != arms.SURFACE_CHECK_EXISTS: return prompt
    return prompt.replace( PROBE_NEED, f"{PROBE_NEED} (check {uuid.uuid4().hex[ :12 ] if nonce is None else nonce})" )


def events_of( output ):
    """
    Read the JSON events out of a stream-json output.

    Requires:
        - output is the captured standard output of a print-mode call, or None

    Ensures:
        - returns the lines that parse as JSON objects, in order; any other line is skipped
        - the reading is `stream_events`', so lines split on the newline character only and
          a deeply nested line is skipped, never raised
    """
    return stream_events( output )


def blocks_of( events, kind ):
    """Return the content blocks of one type from the assistant and user messages."""
    found = []
    for event in events:
        content = event.get( "message", {} ).get( "content", [] ) if event.get( "type" ) in ( "assistant", "user" ) else []
        if isinstance( content, list ): found.extend( block for block in content if isinstance( block, dict ) and block.get( "type" ) == kind )
    return found


def init_of( events ):
    """
    Return the init event of a session: the one that lists the tools it offers.

    Raises:
        - HarnessError PROBE_BLIND if there is none, or it carries no tool list, because then a denied tool and a declined call look alike
    """
    for event in events:
        if event.get( "type" ) == "system" and event.get( "subtype" ) == "init":
            if isinstance( event.get( "tools" ), list ): return event
            break
    raise err.HarnessError( err.PROBE_BLIND, "the session output has no init event with a tool list" )


def surface_listed( init, surface ):
    """
    Say whether the init event offers the surface, whatever the model did.

    Ensures:
        - a tool surface is offered when its name is in the tool list
        - the reviewer skill is offered when the skill list or the command list names it
    """
    if surface != arms.SURFACE_REVIEWER: return arms.DENY_RULES[ surface ] in init[ "tools" ]
    names = [ str( name ).split( ":" )[ -1 ].lstrip( "/" ) for name in init.get( "skills", [] ) + init.get( "slash_commands", [] ) ]
    return surface in names


def surface_answered( output, surface ):
    """
    Say whether a probe session could call the surface.

    Requires:
        - output is the stream-json output of a probe session

    Ensures:
        - true when the init event offers the surface, or the session called it and was not refused
        - a call of the reviewer that the Skill tool answers with an unknown-skill error counts as refused
        - false only when the init event does not offer it and no call went through, so a model that declines a prompt proves nothing

    Raises:
        - HarnessError PROBE_BLIND if the output has no init event with a tool list
    """
    events = events_of( output )
    if surface_listed( init_of( events ), surface ): return True
    wanted = "Skill" if surface == arms.SURFACE_REVIEWER else arms.DENY_RULES[ surface ]
    calls  = [ block for block in blocks_of( events, "tool_use" ) if block.get( "name" ) == wanted
               and ( surface != arms.SURFACE_REVIEWER or block.get( "input", {} ).get( "skill" ) == surface ) ]
    if not calls: return False
    results = { block.get( "tool_use_id" ) : block for block in blocks_of( events, "tool_result" ) }
    words = REFUSAL_WORDS + ( UNKNOWN_SKILL, ) if surface == arms.SURFACE_REVIEWER else REFUSAL_WORDS
    for call in calls:
        result = results.get( call[ "id" ] )
        if result is not None and result.get( "is_error" ) and any( word in str( result.get( "content" ) ).lower() for word in words ): return False
    return True


def answer_failure( result, live=False ):
    """
    Say why a reuse tool's result is not a working answer, or None when it is one.

    Requires:
        - result is a tool_result block of a session's output
        - live is true when the call must have reached the Jev server

    Ensures:
        - an oversize answer counts as working
        - an error result, a text that is not a JSON object, a status other than ok,
          a cause in BROKEN_CAUSES and a capability page that was not read each give a reason
        - with live, an answer whose stats count no answered attempt gives a reason: it came from the cache or from nowhere
    """
    content = result.get( "content" )
    text    = "".join( str( block.get( "text", "" ) ) for block in content if isinstance( block, dict ) ) if isinstance( content, list ) else str( content )
    if OVERSIZE_WORDS in text: return None
    if result.get( "is_error" ): return f"the call ended in an error: {text[ :200 ]}"
    try:
        answer = json.loads( text )
    except ( ValueError, RecursionError ):
        return "the answer is not JSON"
    if not isinstance( answer, dict ) or answer.get( "status" ) != "ok":
        return f"the tool answered {answer.get( 'error' ) if isinstance( answer, dict ) else 'no object'}"
    broken = sorted( set( BROKEN_CAUSES ) & { str( cause ) for cause in [ answer.get( "cause" ), *( answer.get( "causes" ) or [ ] ) ] } )
    if broken: return f"the lookup did not run: {', '.join( broken )}"
    if live and not ( answer.get( "stats" ) or { } ).get( "attempts_answered" ): return "the lookup got no answer from the Jev server"
    unread = sorted( name for name, page in ( answer.get( "pages" ) or { } ).items() if isinstance( page, dict ) )
    return f"capability pages not read: {', '.join( unread )}" if unread else None


def surface_worked( output, surface ):
    """
    Say whether a probe session got a working answer from the surface.

    Requires:
        - output is the stream-json output of a probe session

    Ensures:
        - a tool surface works only when the session called it and a call's result is a working answer; being listed is not enough
        - a check_exists answer is a working one only when the Jev server answered in that call
        - the reason of each failed call is printed to standard error
        - the reviewer is a skill with no lookup of its own, so it is judged as surface_answered judges it

    Raises:
        - HarnessError PROBE_BLIND if the output has no init event with a tool list
    """
    if surface == arms.SURFACE_REVIEWER: return surface_answered( output, surface )
    events  = events_of( output )
    init_of( events )
    results = { block.get( "tool_use_id" ) : block for block in blocks_of( events, "tool_result" ) }
    calls   = [ block for block in blocks_of( events, "tool_use" ) if block.get( "name" ) == arms.DENY_RULES[ surface ] ]
    live    = surface == arms.SURFACE_CHECK_EXISTS
    reasons = [ answer_failure( results[ call[ "id" ] ], live ) if call[ "id" ] in results else "the call has no result" for call in calls ]
    if None in reasons: return True
    print( f"[probe] {surface} did not work: {'; '.join( reasons ) or 'the session never called it'}", file=sys.stderr )
    return False


def probe_verdict( config, output, surface ):
    """
    Judge a probe the way its arm needs it judged.

    Ensures:
        - a surface the arm denies is judged by whether it could be reached at all
        - any other surface is judged by whether it worked
    """
    if arms.DENY_RULES[ surface ] in config[ "deny_rules" ]: return surface_answered( output, surface )
    return surface_worked( output, surface )


class Sessions:
    """Starts the probe sessions and the working sessions of one run."""

    def __init__( self, notify_api_key, runner=commands.run_command, clock=time.monotonic, claude="claude", environ=None, brief=BRIEF,
                  resume_prompt=RESUME_PROMPT, slice_hours=SLICE_HOURS, permission_mode=PERMISSION_MODE, mcp_config=None, seats=1 ):
        """
        Remember how a session is started.

        Requires:
            - notify_api_key is the key the run's tests send as the sender side
            - runner( argv, env=, cwd=, timeout= ) returns ( exit code, output ); claude names the command
            - mcp_config, when given, is a file naming the same MCP servers for both arms

        Ensures:
            - nothing is started; no session is bound to a worktree yet; environ defaults to os.environ
        """
        self.notify_api_key  = notify_api_key
        self.runner          = runner
        self.clock           = clock
        self.claude          = claude
        self.environ         = os.environ if environ is None else environ
        self.brief           = brief
        self.resume_prompt   = resume_prompt
        self.slice_hours     = slice_hours
        self.permission_mode = permission_mode
        self.mcp_config      = mcp_config
        self.seats           = seats
        self.path            = None
        self.handle          = None
        self.session_id      = None
        self.slices          = 0
        self.stops           = 0
        self.last_output     = None

    def bind( self, path, handle ):
        """
        Tie the sessions to the run's worktree and server, before anything is probed.

        Ensures:
            - the session id is derived from the container name, so one run has one id
            - no slice has run yet
        """
        self.path       = path
        self.handle     = handle
        self.session_id = str( uuid.uuid5( uuid.NAMESPACE_URL, handle[ "container" ] ) )
        self.slices     = 0
        self.stops      = 0

    def probe( self, config, surface ):
        """
        Start a short session under the arm's configuration and try the surface.

        Requires:
            - bind has been called; config is the arm's configuration

        Ensures:
            - the probe is not stored as a session and uses the arm's flags
            - last_output keeps the output of the latest probe that started, so a caller can keep its init event
            - returns probe_verdict for the arm's configuration and the session's output

        Raises:
            - HarnessError SESSION_START if the command could not start
        """
        argv = self._argv( config, probe_prompt( surface ) ) + [ "--no-session-persistence" ]
        code, output = self.runner( argv, env=self._env(), cwd=self.path, timeout=PROBE_TIMEOUT )
        self._check_started( code, output )
        self.last_output = output
        return probe_verdict( config, output, surface )

    def work( self, config, path, handle, remaining_hours ):
        """
        Run one slice of the working session, within the slice length and the hours left.

        Requires:
            - bind has been called for this path; remaining_hours is positive

        Ensures:
            - the first slice starts the session with the brief; each later slice resumes it
            - the slice is stopped at min( slice length, remaining hours )
            - returns { seat_hours, finished, seats }; seat_hours is the wall time times the seats
            - seats is the configured seats plus the most subagent calls the slice made in one message (a slice cut off by its time limit counts the calls it printed before the cut)
            - finished is true once the session has stopped on its own STOPS_TO_FINISH times in a row; a slice stopped by its time limit resets the count

        Raises:
            - HarnessError SESSION_START if the command could not start
            - HarnessError SESSION_FAILED if the command ended with an error before its time limit
        """
        hours   = min( self.slice_hours, remaining_hours )
        argv    = self._argv( config, self.resume_prompt if self.slices else self.brief ) + ( [ "--resume", self.session_id ] if self.slices else [ "--session-id", self.session_id ] )
        started = self.clock()
        code, output = self.runner( argv, env=self._env(), cwd=path, timeout=hours * 3600 )
        elapsed = self.clock() - started
        timed_out = code == 127 and "TimeoutExpired" in output
        if not timed_out:
            self._check_started( code, output )
            if code != 0: raise err.HarnessError( err.SESSION_FAILED, f"the session ended with {code}: {' | '.join( output.splitlines()[ -TAIL: ] )}" )
        self.slices += 1
        self.stops   = 0 if timed_out else self.stops + 1
        agents  = measure.peak_agents( events_of( output ) )
        return { "seat_hours" : elapsed / 3600 * self.seats, "finished" : self.stops >= STOPS_TO_FINISH, "seats" : self.seats + agents }

    def _argv( self, config, prompt ):
        """Build the command of one session; the prompt comes first, so no flag takes it as a value."""
        argv = [ self.claude, "-p", prompt, "--model", config[ "model" ], "--setting-sources", ",".join( config[ "setting_sources" ] ),
                 "--settings", SETTINGS, "--permission-mode", self.permission_mode, "--output-format", "stream-json", "--verbose" ]
        if config[ "deny_rules" ]: argv += [ "--disallowedTools", ",".join( config[ "deny_rules" ] ) ]
        if self.mcp_config: argv += [ "--mcp-config", self.mcp_config, "--strict-mcp-config" ]
        return argv

    def _env( self ):
        """Build the session's environment: run server, sender key and the run's tree as root."""
        env = dict( self.environ )
        env.update( { "EXPERIMENT_SERVER_URL" : self.handle[ "url" ], "EXPERIMENT_NOTIFY_API_KEY" : self.notify_api_key } )
        # An inherited root would point the session at the harness's own tree, which still holds what the arm removed.
        env.update( { "LUPIN_ROOT" : self.path, "PYTHONPATH" : os.path.join( self.path, "src" ) } )
        return env

    def close( self ):
        """Stop nothing: a headless session has exited when its slice returns."""

    def _check_started( self, code, output ):
        """Refuse a command that could not start, which the runner reports as 127 with the cause."""
        if code == 127: raise err.HarnessError( err.SESSION_START, f"{self.claude} answered 127: {output}" )


def tree_head( path, runner=commands.run_command ):
    """
    Read the head commit of a tree and its message.

    Requires:
        - path is a git working tree

    Ensures:
        - returns ( full sha, whole commit message )

    Raises:
        - HarnessError WORKTREE_NOT_READY if git cannot read the head
    """
    code, output = runner( [ "git", "-C", path, "log", "-1", "--format=%H%n%B" ], stdout_only=True )
    if code != 0 or not output.strip(): raise err.HarnessError( err.WORKTREE_NOT_READY, f"git cannot read the head of {path}: {output.strip()}" )
    sha, _, message = output.partition( "\n" )
    return sha.strip(), message


def transcript_stamp( path ):
    """Return the modification time of a transcript, or None when it cannot be read."""
    try:
        return os.stat( path ).st_mtime
    except OSError:
        return None


class FleetLauncher:
    """
    The fleet behind the fleet port.

    It is the spawner, the live session records, tmux and the reap.

    Every call is injected, so the port is proven with stand-ins; the defaults are the fleet's own functions.
    """

    def __init__( self, script_path, spawn=session_spawner.spawn_sessions, dismiss=session_spawner.dismiss_sessions,
                  inject=hook_common.inject_qualifier_via_tmux, bridges=session_bridge.build_live_bridge_index ):
        """
        Remember how seats are started, listed, woken and dismissed.

        Requires:
            - script_path names start-cc-with-tmux.sh
            - spawn and dismiss take the arguments of session_spawner's functions of the same names
            - inject( session_id, text, wrap= ) types text into a seat's tmux window
            - bridges() returns [ ( path, record, ids ) ] for the live session records

        Ensures:
            - nothing is started
        """
        self.script_path = script_path
        self.spawn       = spawn
        self.dismiss_fn  = dismiss
        self.inject      = inject
        self.bridges     = bridges

    def start( self, run_id, tree, brief, profile_path ):
        """
        Start the run's first seat in the run's tree, through the fleet's spawn path.

        Ensures:
            - one seat is spawned under the run id as its manager id, in tree itself, bound by the run profile
            - the fleet cap, the persona draw, the launcher and the spawn record are the spawner's own
            - returns the seat's tmux session name

        Raises:
            - HarnessError SEAT_FAILED if the spawner refuses or the seat did not launch
        """
        try:
            result = self.spawn( 1, brief, run_id, script_path=self.script_path, role=SEAT_ROLE, run_profile=profile_path, seat_tree=tree )
        except ValueError as error:
            raise err.HarnessError( err.SEAT_FAILED, f"the spawner refused the first seat of run {run_id}: {error}" ) from error
        seat = result[ "spawned" ][ 0 ]
        if seat[ "status" ] != "spawned": raise err.HarnessError( err.SEAT_FAILED, f"the first seat of run {run_id} did not launch: {seat.get( 'reason' )}" )
        return seat[ "session_name" ]

    def seats( self ):
        """Return the live session records, each with all_ids as the bridge index gives them."""
        return [ dict( record, all_ids=ids ) for _, record, ids in self.bridges() ]

    def wake( self, session_id, text ):
        """Type text into the seat's tmux window as its next input, verbatim."""
        self.inject( session_id, text, wrap=False )

    def dismiss( self, parent_id, name ):
        """
        Dismiss one seat through the manifest of the seat that spawned it.

        No memento is asked for, and the seat is killed whatever its verdict.

        Raises:
            - HarnessError SEAT_FAILED if the reap reports the seat neither killed nor already gone
        """
        result = self.dismiss_fn( parent_id, session_names=[ name ], reason="reuse harness: the run's cap or guard", write_memento=False, force_kill=True )
        states = [ entry[ "status" ] for entry in result[ "dismissed" ] if entry[ "session_name" ] == name ]
        if not states or states[ 0 ] not in ( "killed", "already_gone" ):
            raise err.HarnessError( err.SEAT_FAILED, f"seat {name} was not dismissed: {result[ 'dismissed' ]}" )


class FleetSessions:
    """
    Drives a run through real fleet seats (section 13.2).

    It starts the run's first seat, drives it, measures its crew and dismisses them all.
    """

    def __init__( self, arm, run_id, profile_path, fleet, probes, head=tree_head, clock=time.monotonic, sleep=time.sleep,
                  read_events=transcript_reader.read_transcript, stamp=transcript_stamp, slice_hours=SLICE_HOURS, poll_seconds=POLL_SECONDS,
                  quiet_seconds=QUIET_SECONDS, boot_seconds=BOOT_SECONDS, answer_sheet=None, model_route=None, seat=None, run_tree=None, status=None, usage=None ):
        """
        Remember the run and its ports.

        Requires:
            - arm is one of the five arms; run_id is the run's id, which its first seat is spawned under
            - profile_path is the run's profile, written before work is called
            - fleet has start, seats, wake and dismiss as FleetLauncher has; probes is a Sessions for the probes
            - head( path ) returns ( sha, message ); clock() returns monotonic seconds; sleep( seconds ) waits
            - read_events( path ) yields a transcript's JSON objects, none when it cannot be read, as
              transcript_reader.read_transcript does; stamp( path ) is its modification time, as transcript_stamp gives it
            - seat, when given, holds the settings_file, mcp_file and setting_sources of seats that are another account's; the profile then names
              the run server's address as well. run_tree, when given, is the seat account's own tree, which the profile names instead of the harness's
            - status, when given, is told the live seats and the run's seat hours at each poll
            - usage, when given, is usage( session_id ) as SeatClient.usage answers for this run; status is then told the token figures too

        Ensures:
            - nothing is started; the brief is the arm's

        Raises:
            - HarnessError BAD_ARM if arm names none of the five
        """
        arms.check_arm( arm )
        self.answer_sheet  = answer_sheet
        self.model_route   = model_route
        self.seat          = seat
        self.run_tree      = run_tree
        self.status        = run_status.NoStatus() if status is None else status
        self.tokens        = None if usage is None else tokens.TokenLedger( usage, lambda : datetime.datetime.now( datetime.timezone.utc ) )
        self.brief         = BRIEFS[ arm ]
        self.final_review  = FINAL_REVIEWS.get( arm, FINAL_REVIEW )
        self.run_id        = run_id
        self.profile_path  = profile_path
        self.fleet         = fleet
        self.probes        = probes
        self.head          = head
        self.clock         = clock
        self.sleep         = sleep
        self.read_events   = read_events
        self.stamp         = stamp
        self.slice_hours   = slice_hours
        self.poll_seconds  = poll_seconds
        self.quiet_seconds = quiet_seconds
        self.boot_seconds  = boot_seconds
        self.meter         = measure.CrewMeter()
        self.transcripts   = {}
        self.manager       = None
        self.started_at    = None
        self.seen_manager  = False
        self.last_ready    = None
        self.wake_pending  = False
        self.result        = ""
        self.review        = ""        # the arm's final review words once the harness has asked for it
        self.stops         = 0
        self.nudged_at     = None
        self.closed        = False
        self.wakes         = 0
        self.nudges        = 0
        self.url           = None
        self.path          = None
        self.profile_made  = False

    def bind( self, path, handle ):
        """Tie the probes to the run's tree and server, and keep its address; nothing starts."""
        self.url  = handle[ "url" ]
        self.path = path
        self.probes.bind( path, handle )

    def probe( self, config, surface ):
        """Probe the surface under the arm's configuration, after the run profile is written."""
        self.write_profile( config, self.path )
        return self.probes.probe( config, surface )

    def probe_crew( self, config ):
        """
        Have one crew member started, make a lookup in its own folder and be dismissed.

        Ensures:
            - returns "yes", or "no: " and the reason; None when the probes can start no crew member
        """
        if not hasattr( self.probes, "probe_crew" ): return None
        self.write_profile( config, self.path )
        return self.probes.probe_crew()

    def write_profile( self, config, path ):
        """
        Write the run profile the seats and the seat account's probes read, once per run.

        Requires:
            - path is the run's tree

        Ensures:
            - the profile is mode 0644 whatever the umask, so the seat account accepts it
            - the profile is written from config for the run's tree, by the first probe or the first slice, whichever comes first; a later call writes nothing
            - an answer_sheet given to the port goes into it with start_commit, the tree's head before any seat starts

        Raises:
            - HarnessError BAD_SPEC if the run profile cannot be written as one a seat would honour
        """
        if self.profile_made: return
        sheet = None if self.answer_sheet is None else dict( self.answer_sheet, start_commit=self.head( path )[ 0 ] )
        try:
            run_profile.write_run_profile( self.profile_path, self.run_id, path if self.run_tree is None else self.run_tree, config[ "model" ], config[ "deny_rules" ], config[ "may_spawn" ],
                                           answer_sheet=sheet, model_route=self.model_route, seat=None if self.seat is None else dict( self.seat, server_url=self.url ),
                                           seat_tree=None if self.seat is None else self.run_tree )
            os.chmod( self.profile_path, PROFILE_MODE )    # whatever the umask: the seat account refuses a file that a group can write
        except ( OSError, run_profile.RunProfileError ) as error:
            if not isinstance( error, FileExistsError ): self._remove_profile()    # the file was made before it was read back
            raise err.HarnessError( err.BAD_SPEC, f"run {self.run_id}: the run profile cannot be written: {error}" ) from error
        self.profile_made = True

    def discard_profile( self ):
        """Remove the run profile this port wrote, if any; a second call removes nothing."""
        if not self.profile_made: return
        self.profile_made = False
        self._remove_profile()

    def _remove_profile( self ):
        """Remove the run's profile file, if it is there."""
        try:
            os.remove( self.profile_path )
        except FileNotFoundError:
            pass

    def work( self, config, path, handle, remaining_hours ):
        """
        Drive the run's seats for one slice.

        A slice ends at a ready commit, at the end of the seats' work, or at the end of its hours.

        Requires:
            - bind has been called for this path; remaining_hours is positive; config is the arm's configuration

        Ensures:
            - the first slice writes the run profile from config, for the run's tree, unless a probe already did, then starts the first seat in path with the arm's
              brief; an answer_sheet given to the port goes into the profile with start_commit, the tree's head before that seat starts; a slice after a ready commit first wakes it once. Both prompts name the run server's address
            - the crew is sampled every poll: seat_hours are the seat-hours since the last sample of the previous slice, and seats the most seats seen
            - each poll tells status the live seats and the seat hours of the whole run
            - a new commit at the head of path whose message holds READY_WORD ends the slice; the same commit never ends a second one
            - a first seat whose transcript has not changed for quiet_seconds, with no ready commit, is a quiet stop. It is woken with
              FLEET_RESUME, and STOPS_TO_FINISH quiet stops in a row end the run (finished); a ready commit resets the count, and so
              does a change to the transcript quiet_seconds or more after the last nudge, because the seat worked on through it
            - a slice that was given the last of the remaining hours ends with every seat dismissed, crew first and deepest first, then the first seat
            - after that, a slice dismisses nothing and reports finished with no seat-hours
            - every reply of every seat seen so far is checked against config's model at the end of each slice

        Raises:
            - HarnessError SEAT_FAILED if the first seat cannot start, has not appeared after boot_seconds, or is gone though not dismissed
            - HarnessError BAD_SPEC if the run profile cannot be written as one a seat would honour
            - HarnessError MODEL_MISMATCH if a seat replied with another model
        """
        if self.closed: return { "seat_hours" : 0.0, "finished" : True, "seats" : 0 }
        hours    = min( self.slice_hours, remaining_hours )
        start    = self.clock()
        deadline = start + hours * 3600
        before   = self.meter.seat_hours
        peak     = 0
        if self.manager is None:
            self.write_profile( config, path )
            self.manager    = self.fleet.start( self.run_id, path, self._named( self.brief ), self.profile_path )
            self.started_at = start
        elif self.wake_pending:
            self._wake( self._resume_text() )
            self.wakes += 1
        self.wake_pending = False
        quiet_mark, last_stamp, finished = start, None, False
        while True:
            now  = self.clock()
            crew = self._sample( now )
            peak = max( peak, len( crew ) )
            self.status.update( live_seats=len( crew ), seat_hours=self.meter.seat_hours, **self._token_figures( crew ) )
            sha, message = self.head( path )
            if READY_WORD in message and sha != self.last_ready:
                self.last_ready, self.stops, self.nudged_at, self.wake_pending = sha, 0, None, True
                break
            if crew:
                current = self.stamp( crew[ 0 ][ 1 ].get( "transcript_path" ) or "" )
                if current != last_stamp:
                    if last_stamp is not None and self.nudged_at is not None and now - self.nudged_at >= self.quiet_seconds: self.stops, self.nudged_at = 0, None
                    quiet_mark, last_stamp = now, current
                if now - quiet_mark >= self.quiet_seconds:
                    self.stops += 1
                    if self.stops >= STOPS_TO_FINISH:
                        finished = True
                        break
                    self._wake( self._resume_text() )
                    self.nudges += 1
                    quiet_mark, self.nudged_at = now, now
            if now >= deadline:
                if remaining_hours <= self.slice_hours: self.close()
                break
            self.sleep( min( self.poll_seconds, deadline - now ) )
        measure.check_models( { name : list( self.read_events( where ) ) for name, where in self.transcripts.items() }, config[ "model" ] )
        return { "seat_hours" : self.meter.seat_hours - before, "finished" : finished, "seats" : peak }

    def note_result( self, summary ):
        """
        Keep the harness's last test result, which every later wake text carries.

        Requires:
            - summary is one line, or empty
        """
        self.result = summary

    def ask_final_review( self ):
        """
        Have the next wake ask the first seat to review all the code it wrote.

        Ensures:
            - returns False, changing nothing, when the seats are already dismissed
            - otherwise the next slice wakes the seat, later wakes carry the arm's final review words until a test fails, and the quiet-stop count starts over
        """
        if self.closed: return False
        self.review = self.final_review
        self.stops, self.nudged_at, self.wake_pending = 0, None, True
        return True

    def _read_tool_uses( self ):
        """
        Read every seat's transcript for its tool calls.

        Ensures:
            - returns ( uses, unread ); uses holds one ( seat, block ) for each tool_use block, seat by seat in transcript order
            - unread counts the seats whose transcript gave nothing
        """
        uses, unread = [], 0
        for seat, where in self.transcripts.items():
            events  = list( self.read_events( where ) )
            unread += not events
            uses.extend( ( seat, block ) for block in blocks_of( events, "tool_use" ) )
        return uses, unread

    def count_lookups( self ):
        """
        Count the lookup calls in the seats' transcripts.

        Ensures:
            - returns one count per name of LOOKUP_TOOLS, and unread_seats, the seats whose transcript gave nothing
        """
        counts = { name : 0 for name in LOOKUP_TOOLS }
        uses, unread = self._read_tool_uses()
        for _, block in uses:
            name = str( block.get( "name" ) ).rpartition( "__" )[ 2 ]
            if name in counts: counts[ name ] += 1
        return dict( counts, unread_seats=unread )

    def find_secret_calls( self ):
        """
        List the seats' tool calls that name the run's own key or password file.

        Ensures:
            - returns { calls, unread_seats }; calls holds one { seat, tool, path } for each tool call whose command or
              path argument names runs/<run id>/key or config, or ../key or ../config, and path is the text that matched
            - an import of "../config" or "../key" is client code and is not counted; written file contents are not read
            - unread_seats counts the seats whose transcript gave nothing, about which an empty list says nothing
            - a seat can reach either file by a path this does not match, so an empty list is not proof that none did
        """
        imported      = "".join( rf"(?<!{word}{quote})" for word in ( "from ", "import ", r"import\(", r"require\(" ) for quote in ( '"', "'" ) )
        pattern       = re.compile( rf"(?:runs/{re.escape( self.run_id )}/(?:tree/\.\./)?|(?:\$PWD/|(?<![\w./-])){imported}\.\./)(?:key|config)(?![\w/-]|\.\w)" )
        uses, unread = self._read_tool_uses()
        calls        = []
        for seat, block in uses:
            given = block.get( "input", {} )
            found = next( filter( None, ( pattern.search( str( given.get( name, "" ) ) ) for name in SECRET_ARGUMENTS ) ), None )
            if found: calls.append( { "seat" : seat, "tool" : block.get( "name" ), "path" : found.group( 0 ) } )
        return { "calls" : calls, "unread_seats" : unread }

    def find_route_reads( self ):
        """
        List the seats' tool calls that name a route the run cannot close.

        Ensures:
            - returns { calls, unread_seats }; calls holds one { seat, tool, route, text } for each route a tool call's
              command, path or url argument names, and text is that argument, cut to ROUTE_CHARS
            - unread_seats counts the seats whose transcript gave nothing, about which an empty list says nothing
            - a seat can reach either route by text this does not match, so an empty list is not proof that none did
        """
        uses, unread = self._read_tool_uses()
        calls        = []
        for seat, block in uses:
            given = block.get( "input", {} )
            for route, pattern in OPEN_ROUTES.items():
                text = next( ( str( given[ name ] ) for name in ROUTE_ARGUMENTS if pattern.search( str( given.get( name, "" ) ) ) ), None )
                if text is not None: calls.append( { "seat" : seat, "tool" : block.get( "name" ), "route" : route, "text" : text[ :ROUTE_CHARS ] } )
        return { "calls" : calls, "unread_seats" : unread }

    def close( self ):
        """
        Dismiss every live seat of the run: the deepest first, the run's first seat last.

        Ensures:
            - each seat is dismissed through the manifest of the seat that spawned it; the first seat through the run id's
            - a second call dismisses nothing
            - with usage, the seats' figures are read once more after they are dismissed, and status is told them
            - nothing is done when no seat was started

        Raises:
            - HarnessError SEAT_FAILED from the fleet's dismiss
        """
        if self.closed or self.manager is None:
            self.closed = True
            return
        self.closed = True
        for _, record in sorted( measure.run_seats( self.fleet.seats(), self.run_id ), key=lambda pair : -pair[ 0 ] ):
            self.fleet.dismiss( record[ "spawned_by" ], record[ "tmux_session" ] )
        if self.tokens is not None: self.status.update( **self._token_figures( [] ) )

    def _sample( self, now ):
        """
        Read the run's live seats, count them and remember each one's transcript.

        Raises:
            - HarnessError SEAT_FAILED if the first seat has not appeared after boot_seconds, or has gone once seen
        """
        crew = measure.run_seats( self.fleet.seats(), self.run_id )
        if crew: self.seen_manager = True
        elif self.seen_manager: raise err.HarnessError( err.SEAT_FAILED, f"the first seat of run {self.run_id}, {self.manager}, is gone though it was not dismissed" )
        elif now - self.started_at >= self.boot_seconds: raise err.HarnessError( err.SEAT_FAILED, f"the first seat of run {self.run_id}, {self.manager}, has no session record after {self.boot_seconds} seconds" )
        for _, record in crew:
            if record.get( "transcript_path" ): self.transcripts[ record[ "session_id" ] ] = record[ "transcript_path" ]
        self.meter.sample( now, len( crew ) )
        return crew

    def _token_figures( self, crew ):
        """Return the seats' token figures for the status file, or nothing if none are read."""
        if self.tokens is None: return {}
        self.tokens.read_sessions( { record[ "session_id" ] for _, record in crew if record.get( "session_id" ) } )
        return { "tokens" : self.tokens.report() }

    def _named( self, text ):
        """Put the run server's address in a prompt."""
        return text.replace( SERVER_TOKEN, self.url )

    def _resume_text( self ):
        """Return the resume prompt for the run's server, with the last test result after it."""
        return " ".join( part for part in ( self._named( FLEET_RESUME ), self.review, self.result ) if part )

    def _wake( self, text ):
        """Type text into the run's first seat, found by its session record."""
        crew = measure.run_seats( self.fleet.seats(), self.run_id )
        if not crew: raise err.HarnessError( err.SEAT_FAILED, f"the first seat of run {self.run_id}, {self.manager}, is gone though it was not dismissed" )
        self.fleet.wake( crew[ 0 ][ 1 ][ "session_id" ], text )
