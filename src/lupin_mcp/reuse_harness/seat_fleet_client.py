"""
The harness's side of the fleet verbs, for seats that run as another account.

`SeatFleet` has the four calls `FleetLauncher` has, plus a head, a stamp and a reader for the seats' transcripts, so `FleetSessions` drives it unchanged.
`SeatProbes` has the two calls `Sessions` has for probes. Both reach the seat account only through `SeatClient`.

What a seat reports about itself is a claim, and so is the list of live seats. `SeatFleet` keeps the last such list to look up ids.
A transcript is a token that only the transcript verb turns into text, so the harness never opens a path a seat chose.
"""
import json
import tempfile
import time
from pathlib import Path
from urllib.parse import urlparse

from lupin_mcp.reuse_harness import errors as err
from lupin_mcp.reuse_harness import session
from lupin_mcp.reuse_harness.seat_acceptance import BRANCH, LOCAL_REF, run_seat_git

TOKEN_PREFIX    = "seat:"
SURPLUS_SECONDS = 120


class SeatFleet:
    """Starts, lists, wakes and dismisses a run's seats as the seat account."""

    def __init__( self, seat, run_id, key, password, clock=time.monotonic ):
        """
        Remember how to reach the seat account.

        Requires:
            - seat answers start, seats, wake, dismiss, commits and transcript_text as SeatClient does
            - clock returns seconds that never go backwards
            - key is the run's sender key and password the run's account password; they leave only on the start verb's input

        Ensures:
            - nothing is started; the port is unknown until start reads it from the run's profile
        """
        self.seat     = seat
        self.run_id   = run_id
        self.key      = key
        self.password = password
        self.port     = None
        self.known    = {}
        self.clock    = clock
        self.surplus_since = None

    def start( self, run_id, tree, brief, profile_path ):
        """
        Start the run's first seat as the seat account and return its tmux session name.

        Ensures:
            - the port is the one of the server address in the profile the harness wrote; the tree is the seat account's own, which start derives

        Raises:
            - HarnessError SEAT_FAILED if the profile has no seat address, or the verb refuses
        """
        try:
            with open( profile_path, encoding="utf-8" ) as handle: self.port = urlparse( json.load( handle )[ "seat" ][ "server_url" ] ).port
        except ( OSError, ValueError, KeyError, TypeError ) as error:
            raise err.HarnessError( err.SEAT_FAILED, f"run {run_id}: the profile {profile_path} names no seat server: {error!r}" ) from error
        return self.seat.start( run_id, self.port, self.key, self.password, brief )

    def seats( self ):
        """
        Return the run's live seats, each with a transcript token in place of a path.

        Ensures:
            - a surplus of processes younger than SURPLUS_SECONDS is let through, and its age starts over once the counts match
            - no process is stopped here

        Raises:
            - HarnessError SEAT_FAILED if the seat account has run more claude processes than it has records of for SURPLUS_SECONDS, which means a seat hides
        """
        records, processes = self.seat.seats( self.run_id )
        if processes <= len( records ):
            self.surplus_since = None
        else:
            now = self.clock()
            if self.surplus_since is None: self.surplus_since = now
            if now - self.surplus_since >= SURPLUS_SECONDS: raise err.HarnessError( err.SEAT_FAILED, f"run {self.run_id}: the seat account runs {processes} claude processes and reports {len( records )} seats" )
        self.known = { record[ "session_id" ] : record for record in records }
        return [ dict( record, transcript_path=f"{TOKEN_PREFIX}{record[ 'session_id' ]}" ) for record in records ]

    def wake( self, session_id, text ):
        """
        Have the fixed resume prompt, and the test result after it, typed into a seat.

        Raises:
            - HarnessError SEAT_FAILED if text does not start with that prompt for the run's server, so a changed prompt is loud
        """
        prompt = session.FLEET_RESUME.replace( session.SERVER_TOKEN, f"http://127.0.0.1:{self.port}" )
        if text != prompt and not text.startswith( prompt + " " ):
            raise err.HarnessError( err.SEAT_FAILED, f"run {self.run_id}: the seat account types only the fixed resume prompt" )
        self.seat.wake( self.run_id, session_id, self.port, text[ len( prompt ): ].strip() )

    def dismiss( self, parent_id, name ):
        """Dismiss the seat that has this tmux name; a seat that is already gone needs nothing."""
        self.seats()
        for record in self.known.values():
            if record[ "tmux_session" ] == name: self.seat.dismiss( self.run_id, record[ "session_id" ] )

    def head( self, path ):
        """
        Return ( the sha, the message ) of the head of the run branch the seat account holds.

        Ensures:
            - the bundle is fetched into a scratch repository with no hook and no settings file, and nothing of it is run

        Raises:
            - HarnessError WORKTREE_NOT_READY if git cannot read the head
        """
        bundle = self.seat.commits( self.run_id )
        with tempfile.TemporaryDirectory( prefix="seat-head-" ) as scratch:
            where = Path( scratch ) / "run.bundle"
            where.write_bytes( bundle )
            for args in ( [ "init", "-q" ], [ "fetch", "-q", str( where ), f"{BRANCH}:{LOCAL_REF}" ] ):
                self._git( scratch, args )
            sha, _, message = self._git( scratch, [ "log", "-1", "--format=%H%n%B", LOCAL_REF ] ).partition( "\n" )
        return sha.strip(), message

    def stamp( self, token ):
        """Return the modification time the seat account reported for a transcript token, or None."""
        record = self.known.get( token[ len( TOKEN_PREFIX ): ] )
        return None if record is None else record[ "transcript_mtime" ]

    def read_events( self, token ):
        """Return the events of the transcript a token names, or none when it cannot be given."""
        try:
            return session.events_of( self.seat.transcript_text( self.run_id, token[ len( TOKEN_PREFIX ): ] ) )
        except err.HarnessError as error:
            if error.code != err.SEAT_WRAPPER: raise
            return []

    def _git( self, scratch, args ):
        """Run git in the scratch folder and return its output, or refuse naming the failure."""
        done = run_seat_git( scratch, *args )
        if done.returncode != 0:
            raise err.HarnessError( err.WORKTREE_NOT_READY, f"run {self.run_id}: git {args[ 0 ]} of the seat's commits failed: {done.stderr.decode( 'utf-8', 'replace' ).strip()}" )
        return done.stdout.decode( "utf-8", "replace" )


class SeatProbes:
    """Probes an arm's surfaces through short sessions of the seat account."""

    def __init__( self, seat, run_id ):
        """Remember the seat account's client and the run; nothing is started."""
        self.seat        = seat
        self.run_id      = run_id
        self.port        = None
        self.last_output = None

    def bind( self, path, handle ):
        """Keep the run server's port; the seat account derives its own tree."""
        self.port = urlparse( handle[ "url" ] ).port

    def probe_crew( self ):
        """Return the seat account's claim about one crew member's lookup: yes, or no and why."""
        return self.seat.probe( self.run_id, session.CREW_SURFACE, self.port ).strip()

    def probe( self, config, surface ):
        """
        Try the surface in a short session and judge it as the arm needs.

        Ensures:
            - the model, deny rules and files are the run profile's; config's deny rules choose the judgement, and the answer is the seat's claim

        Raises:
            - HarnessError PROBE_BLIND if the output has no init event with a tool list
        """
        self.last_output = self.seat.probe( self.run_id, surface, self.port )
        return session.probe_verdict( config, self.last_output, surface )
