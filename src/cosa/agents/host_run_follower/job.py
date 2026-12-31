"""
The host run follower job: ask the VM host to start one run, follow it, and cancel it.

The run is a systemd unit on the host, so it does not live or die with this server. The job writes
requests and reads status files through its `host` port. A job restored after a restart only looks
for its run and follows it. It never asks for a start a second time, because the stored row says the
job was running and not whether its request went out.
"""

import asyncio
import contextlib
import datetime
import re
import sys
import time

from cosa.agents.agentic_job_base import AgenticJobBase, JobDetached
from cosa.agents.shared.config_loader import required_positive_int
from cosa.config.app_timezone import get_app_timezone
from cosa.config.configuration_manager import ConfigurationManager
from cosa.rest.job_state import JobState
from cosa.utils.edt_timestamp import format_outreach_ts, resolve_tz
from cosa.utils.host_run_files import HostRunFileError

POLL_KEY         = "host run follower poll seconds"
CLEANUP_WAIT_KEY = "host run follower cleanup wait seconds"
# A start request lasts 300 seconds. Past this, one with no status and no live run will never start.
START_WAIT_SECONDS = 360
# How long a run must be missing from the heartbeat before it counts as gone: two heartbeats' worth,
# so a beat written before the unit started is not taken for a reboot.
GONE_SECONDS       = 60
# How often the job looks for a shutdown or a cancel, whatever the poll interval is.
TICK_SECONDS       = 1
END_CLEAN          = ( "not_needed", "done" )
TOKEN_FIGURES      = ( ( "input_tokens", "input" ), ( "cache_creation_input_tokens", "cache writes" ),
                       ( "cache_read_input_tokens", "cache reads" ), ( "output_tokens", "output" ) )
# An ISO-8601 time that names its offset, wherever it sits in a text. A time with no offset names no instant, so it is left alone.
ISO_TIME           = re.compile( r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}(?::\d{2}(?:\.\d+)?)?(?:Z|[+-]\d{2}:?\d{2})" )


def local_words( text, tz ):
    """
    A text for a person to read, with its times in the app's zone.

    Requires:
        - tz is a tzinfo

    Ensures:
        - returns text as a string, each ISO-8601 time with an offset rewritten as format_outreach_ts renders it
        - a time that cannot be read or converted stays as written, and nothing is raised for it
    """
    def shown( found ):
        try:
            return format_outreach_ts( datetime.datetime.fromisoformat( found.group( 0 ) ), tz )
        except ( ValueError, OverflowError ):
            return found.group( 0 )
    return ISO_TIME.sub( shown, str( text ) )


def arm_words( label ):
    """The arm named once: a blind label such as "arm-label-..." already begins with the word."""
    return label if str( label ).startswith( "arm-" ) else f"arm {label}"


def token_words( status ):
    """
    The four seat token figures of a status record, as words.

    Requires:
        - status is a status record, or None

    Ensures:
        - returns "" when there is no total, and never one sum of the four
        - a figure not yet read reads "unknown", and a stale total says so
    """
    total = ( ( status or { } ).get( "tokens" ) or { } ).get( "total" )
    if total is None: return ""
    figures = ", ".join( f"{label} {'unknown' if total.get( key ) is None else format( total[ key ], ',' )}" for key, label in TOKEN_FIGURES )
    return f"seat tokens{' (stale)' if total.get( 'stale' ) else ''}: {figures}"


def progress_words( status, cancel_sent, watcher_up, tz ):
    """
    The card's one progress line.

    Requires:
        - status is a status record, or None before the harness has written one
        - tz is the tzinfo its times are shown in

    Ensures:
        - names the arm only by its blind label, the phase with when it began, the slice, seats and test counts
        - says "stopping" once a stop was asked for, and says when the watcher is not answering
        - gives the time the figures were written, so an old figure can be told from a new one
        - every time is shown in tz; one that cannot be read is shown as written
    """
    words = [ "stopping" ] if cancel_sent else [ ]
    if not watcher_up: words.append( "watcher not answering" )
    if status is None: return "; ".join( words + [ "waiting for the run to start" ] )
    words.append( f"{arm_words( status.get( 'arm_label' ) )}, {status.get( 'phase' )} since {status.get( 'phase_since' )}" )
    words.append( f"slice {status.get( 'slice' )}, {status.get( 'live_seats' )} live seats" )
    if status.get( "tests" ) is not None: words.append( f"tests {status[ 'tests' ]}" )
    tokens = token_words( status )
    if tokens: words.append( tokens )
    words.append( f"as of {status.get( 'written_at' )}" )
    return local_words( "; ".join( words ), tz )


class HostRunFollowerJob( AgenticJobBase ):
    """
    Start one host run, follow it to its end, and stop it on cancel.

    Requires:
        - order is the checked run order the builder made; user_email is the account that asked
        - host has read( run_id ), request_start( run_id, order ) and request_stop( run_id ).
          read returns { status, end, alive, refusal, watcher }: the status and end records or None,
          alive True, False or None when unknown, refusal a sentence or None, watcher True when it answers

    Ensures:
        - at most one start request is written for the job, and none once it was restored
        - the job ends only when the run has ended, or when it can never start
    """

    JOB_TYPE   = "host_run_follower"
    JOB_PREFIX = "hr"

    def __init__( self, order, user_id, user_email, session_id, host=None, sleep=None, clock=None, debug=False, verbose=False ):
        """
        Build the job.

        Requires:
            - host is the port described on the class, or None for the request and status files
            - sleep is an async stand-in for asyncio.sleep and clock a stand-in for time.monotonic, or None

        Ensures:
            - the job id has the "hr" prefix
            - cost_summary is None, so a queue listing can serialize the job
        """
        super().__init__( user_id=user_id, user_email=user_email, session_id=session_id, debug=debug, verbose=verbose )
        self.order             = dict( order )
        self._host             = host
        self._sleep            = sleep or asyncio.sleep
        self._clock            = clock or time.monotonic
        self._stop_sent        = False
        self._run_may_exist    = False
        self._ended_by_cancel  = False
        self._line             = None
        self._zone             = None
        self.cost_summary      = None

    @property
    def last_question_asked( self ):
        """Display string for the queue listing."""
        return f"[Harness run] {self.base_id} at {self.order[ 'frozen_sha' ][ :8 ]}"

    @property
    def run_id( self ):
        """The run's id on the host: the job's own id, so a restored job finds the same run."""
        return self.base_id

    @property
    def host( self ):
        """The request and status file port, made on first use."""
        if self._host is None:
            from cosa.agents.host_run_follower.host_port import HostRunFiles
            self._host = HostRunFiles()
        return self._host

    @property
    def zone( self ):
        """The app's time zone, read from the `app timezone` key on first use."""
        if self._zone is None:
            with contextlib.redirect_stdout( sys.stderr ): config_mgr = ConfigurationManager( env_var_name="LUPIN_CONFIG_MGR_CLI_ARGS" )
            self._zone, _ = resolve_tz( get_app_timezone( config_mgr ) )
        return self._zone

    def request_cancel( self ):
        """
        Ask the run to stop, at once, so the request outlives a restart.

        Ensures:
            - the cancel flag is set
            - a stop request is written when a run may exist: this job got as far as asking or following, or was restored
            - a request that cannot be written is tried again by the follow loop
        """
        super().request_cancel()
        if self.reattached or self._run_may_exist: self._send_stop()

    def _send_stop( self ):
        """Write the stop request once; a failed write is printed and left for the next try."""
        if self._stop_sent: return
        try:
            self.host.request_stop( self.run_id )
        except OSError as error:
            print( f"[HostRunFollowerJob] {self.run_id}: stop request not written: {error}" )
            return
        self._stop_sent = True

    def do_all( self ):
        """
        Follow the run to its end.

        Ensures:
            - returns the sentence the queue stores
            - a run ended after a cancel leaves the job in the cancelled state
            - raises JobDetached at a server shutdown, leaving the run and the row as they are
        """
        result = self._run_execute( "HostRunFollowerJob", self.run_id, "Harness run failed" )
        if self._ended_by_cancel: self.state = JobState.CANCELLED
        return result

    async def _notify( self, message, priority, abstract=None, progress_group_id=None ):
        """Send one card for this job, under this job's sender and owner."""
        from cosa.agents.host_run_follower import cosa_interface
        self._set_chain_identity( cosa_interface )
        grouped = { } if progress_group_id is None else { "progress_group_id": progress_group_id }
        await cosa_interface.notify_progress( message, priority=priority, abstract=abstract, job_id=self.id_hash, **grouped )

    async def _report( self, view ):
        """Send the card's progress line again when its words have changed."""
        line = progress_words( view[ "status" ], self._stop_sent, view[ "watcher" ], self.zone )
        if line == self._line: return
        self._line = line
        await self._notify( line, "low", progress_group_id=f"pg-{self.base_id.split( '-' )[ -1 ]}" )

    async def _wait( self, seconds ):
        """
        Sleep, looking for a shutdown and a cancel as it goes.

        Raises:
            - JobDetached once detach() was called
        """
        until = self._clock() + seconds
        while True:
            if self._detach_requested: raise JobDetached( self.run_id )
            if self._cancel_requested: self._send_stop()
            if self._clock() >= until: return
            await self._sleep( TICK_SECONDS )

    async def _execute( self ):
        """
        Start the run unless this job was restored, then follow it.

        Ensures:
            - returns a sentence naming the outcome, with the figures in artifacts[ "abstract" ]
            - cancelled before the start: nothing is asked of the host

        Raises:
            - ValueError when the run can never start, ended badly, or left something behind
            - JobDetached at a server shutdown
        """
        poll, cleanup_wait = required_positive_int( POLL_KEY ), required_positive_int( CLEANUP_WAIT_KEY )
        view = self.host.read( self.run_id )
        if not self.reattached and view[ "status" ] is None and view[ "end" ] is None:
            if self._cancel_requested:
                self._ended_by_cancel = True
                return "Cancelled before the run was asked for. Nothing was started."
            if not view[ "watcher" ]: raise ValueError( "no watcher is answering on this server's host, so nothing was started" )
            self._run_may_exist = True
            self.host.request_start( self.run_id, self.order )
            await self._notify( "Asked the host to start the run.", "low" )
        self._run_may_exist = True
        asked_at  = self._clock()
        gone_at   = None
        stop_at   = None
        while True:
            try:
                view = self.host.read( self.run_id )
            except HostRunFileError as error:
                # One unreadable file must not end the job while the run goes on.
                print( f"[HostRunFollowerJob] {self.run_id}: {error}" )
                await self._wait( poll )
                continue
            await self._report( view )
            status, end = view[ "status" ], view[ "end" ]
            if end is not None: return await self._finish_from( status, end )
            if view[ "refusal" ] is not None:
                # A stop written before the watcher took the start refuses it, which is the cancel working.
                if not self._cancel_requested: raise ValueError( local_words( f"the run was not started: {view[ 'refusal' ]}", self.zone ) )
                self._ended_by_cancel = True
                return "Cancelled. No run had started."
            if view[ "nothing_left" ]:
                if not self._cancel_requested:
                    raise ValueError( f"nothing is left of the run {self.run_id} on the host, and no end was recorded" )
                self._ended_by_cancel = True
                return "Cancelled. The host has nothing left of the run."
            if status is None:
                # Unknown is not gone: with no watcher answering, the job only waits.
                if view[ "alive" ] is False and self._clock() - asked_at >= START_WAIT_SECONDS:
                    if self._cancel_requested:
                        self._ended_by_cancel = True
                        return "Cancelled. No run had started."
                    raise ValueError( "the run never started, and the job does not ask for it a second time" )
            elif view[ "alive" ] is False:
                if gone_at is None:
                    gone_at = self._clock()
                elif stop_at is None and self._clock() - gone_at >= GONE_SECONDS:
                    # The unit is gone with no exit record, as after a reboot: a stop request has the host clean up.
                    stop_at, self._stop_sent = self._clock(), False
                    self._send_stop()
                elif stop_at is not None and self._clock() - stop_at >= cleanup_wait:
                    raise ValueError( f"the run's unit is gone and no cleanup was recorded in {cleanup_wait} seconds; "
                                      f"check the VM for seats, the run container, the database and the hold file of {self.run_id}" )
            else:
                gone_at, stop_at = None, None
            await self._wait( poll )

    async def _finish_from( self, status, end ):
        """
        Turn the run's end record into the job's outcome.

        Requires:
            - end is the end record; status is the last status record, or None

        Ensures:
            - returns a sentence for a finished or cancelled run, and stores the card's note

        Raises:
            - ValueError when the cleanup left something, or the run did not finish and was not cancelled
        """
        phase = ( status or { } ).get( "phase" )
        note  = [ f"run {self.run_id}, {arm_words( ( status or { } ).get( 'arm_label' ) )}, last phase {phase}",
                  f"exit: {end.get( 'service_result' )} {end.get( 'exit_status' )}; cleanup: {end.get( 'cleanup' )}" ]
        tokens = token_words( status )
        if tokens: note.append( tokens )
        self.artifacts[ "abstract" ] = local_words( "\n".join( note ), self.zone )
        if end.get( "cleanup" ) not in END_CLEAN:
            raise ValueError( local_words( f"the run ended but its cleanup was {end.get( 'cleanup' )}: {'; '.join( end.get( 'problems' ) or [ ] )}", self.zone ) )
        if self._cancel_requested:
            self._ended_by_cancel = True
            return "Harness run cancelled and cleaned up."
        if phase != "finished":
            raise ValueError( local_words( f"the run did not finish: {( status or { } ).get( 'error' ) or end.get( 'service_result' )}", self.zone ) )
        return "Harness run finished."
