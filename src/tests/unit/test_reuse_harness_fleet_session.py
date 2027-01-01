"""
Unit tests of the fleet session port and the crew measurements.

They are the eighth and ninth build steps in section 13.10 of the reuse detection remediation plan.
The fleet port is accepted with a stand-in launcher. One ready commit gives one test run and one wake-up.
A quiet seat is nudged, and the cap dismisses the crew before the manager.
The measurements are accepted with three stand-in seats, one of them dismissed halfway through an hour.
They give 2.5 seat-hours and a peak of 3, and the model check fails a run with one Sonnet reply.

No seat, tmux session or model is started: the fleet, the tree's head, the transcripts and the clock are stand-ins that share
one simulated time. The run itself is the real run_one, so the port is driven the way the harness drives it.
Only the first pair of arms is run (arms.FIRST_PAIR); arms 3 and 4 get their labels with the scoring settings.
"""
import datetime
import json
import os
import subprocess
import tempfile

import pytest

from lupin_mcp import run_profile
from lupin_mcp.reuse_harness import seat_wrapper
from lupin_mcp.reuse_harness import arms
from lupin_mcp.reuse_harness import clean_plan
from lupin_mcp.reuse_harness import errors as err
from lupin_mcp.reuse_harness import measure
from lupin_mcp.reuse_harness import run as harness
from lupin_mcp.reuse_harness import session
from lupin_mcp.reuse_harness import start_tree
from tests.unit.test_reuse_harness import START, StubLog, StubMeter, StubServer, StubWorktree, TEST_IDS

PINNED = "stub-pinned-opus"
OTHER  = "stub-sonnet"
RUN_ID = "pair01-a"


class Sim:
    """One simulated time shared by every stand-in, with events that fire when it is reached."""

    zone = "America/New_York"

    def __init__( self ):
        """Start at zero seconds with no events."""
        self.seconds = 0.0
        self.events  = []

    def at( self, seconds, action ):
        """Fire action once the time reaches seconds."""
        self.events.append( ( seconds, action ) )

    def clock( self ):
        """The monotonic clock of the port."""
        return self.seconds

    def sleep( self, seconds ):
        """Move the time on, firing the events that are due, in time order."""
        self.seconds += seconds
        due = sorted( ( event for event in self.events if event[ 0 ] <= self.seconds ), key=lambda event : event[ 0 ] )
        self.events = [ event for event in self.events if event[ 0 ] > self.seconds ]
        for _, action in due: action()

    def now( self ):
        """The run's wall clock, as run_one reads it."""
        return START + datetime.timedelta( seconds=self.seconds )


class Fleet:
    """
    A stand-in launcher.

    It holds live session records, a tree head and transcripts, and records what was started, woken and dismissed.
    """

    def __init__( self, sim, on_wake=None ):
        """Start with no seats, a start commit at the head, and nothing recorded."""
        self.sim        = sim
        self.records    = []
        self.head       = ( "sha-start", "start commit\n" )
        self.texts      = {}
        self.stamps     = {}
        self.starts     = []
        self.wakes      = []
        self.dismissals = []
        self.on_wake    = on_wake
        self.reviews    = True

    def start( self, run_id, tree, brief, profile_path ):
        """Start the manager seat."""
        self.starts.append( ( run_id, tree, brief, profile_path ) )
        self.add( "m1", run_id )
        return "cc-manager-m1"

    def add( self, session_id, spawned_by, model=PINNED ):
        """Add a live seat whose transcript holds one reply from model."""
        path = f"/transcripts/{session_id}.jsonl"
        self.records.append( { "session_id" : session_id, "spawned_by" : spawned_by, "tmux_session" : f"cc-{session_id}", "transcript_path" : path, "all_ids" : [ session_id ] } )
        self.texts[ path ]  = f'{{"type": "assistant", "message": {{"model": "{model}"}}}}\n'
        self.stamps[ path ] = self.sim.seconds

    def remove( self, session_id ):
        """Take a seat off the live records, as a manager's own dismissal does."""
        self.records = [ record for record in self.records if record[ "session_id" ] != session_id ]

    def touch( self, session_id ):
        """Mark activity in a seat's transcript."""
        self.stamps[ f"/transcripts/{session_id}.jsonl" ] = self.sim.seconds

    def commit( self, sha, ready=True ):
        """Put a commit at the head of the run's tree."""
        self.head = ( sha, f"{sha}\n\n{session.READY_WORD if ready else 'work in progress'}\n" )

    def seats( self ):
        """Return the live records."""
        return list( self.records )

    def wake( self, session_id, text ):
        """Record the wake-up and let the scenario answer it."""
        self.wakes.append( ( self.sim.seconds, session_id, text ) )
        if self.reviews and session.FINAL_REVIEW in text:                   # a seat that answers the review with one commit
            base = self.head[ 0 ]
            self.sim.at( self.sim.seconds + 60, lambda : self.commit( f"reviewed-{base}" ) )
            self.reviews = False
            return
        if self.on_wake is not None: self.on_wake( self )

    def dismiss( self, parent_id, name ):
        """Record the dismissal and take the seat off the records."""
        self.dismissals.append( ( parent_id, name ) )
        self.records = [ record for record in self.records if record[ "tmux_session" ] != name ]

    def read_head( self, path ):
        """The head port."""
        return self.head

    def read_events( self, path ):
        """The transcript port: the events of a transcript, through the reader the harness uses."""
        return session.events_of( self.texts.get( path, "" ) )

    def stamp( self, path ):
        """The transcript time stamp port."""
        return self.stamps.get( path )


class Probes:
    """The headless probe port: refuses a surface its deny rules name."""

    def __init__( self ):
        """Nothing bound yet."""
        self.bound = None

    def bind( self, path, handle ):
        """Remember the binding."""
        self.bound = ( path, handle )

    def probe( self, config, surface ):
        """Answer unless denied."""
        return arms.DENY_RULES[ surface ] not in config[ "deny_rules" ]


class AcceptanceTests:
    """
    The acceptance tests: a commit passes the number of tests the scenario gave it.

    Each run is recorded with the live seats.
    """

    def __init__( self, fleet, passing ):
        """passing maps a head sha to how many of the tests pass there."""
        self.fleet   = fleet
        self.passing = passing
        self.runs    = []

    def run( self, handle, path, test_ids ):
        """Run the tests at the current head."""
        sha = self.fleet.head[ 0 ]
        self.runs.append( { "sha" : sha, "at" : self.fleet.sim.seconds, "live_seats" : len( self.fleet.records ) } )
        count = self.passing.get( sha, self.passing.get( sha.removeprefix( "reviewed-" ), 0 ) )
        self.last_tip = sha
        return { "results" : { test_id : index < count for index, test_id in enumerate( test_ids ) }, "client_builds" : True }

    def keep_save_point( self ):
        """Remember which commit was saved, and return it."""
        self.saved = self.last_tip
        return self.saved


URL    = "http://stub"
CONFIG = arms.build_session_config( arms.ARM_EVERYTHING, PINNED )


class Worktrees( StubWorktree ):
    """The stand-in worktree port, whose trees are real folders, as a run profile must name one."""

    def __init__( self, root ):
        """Make trees under root."""
        super().__init__()
        self.root = root

    def create( self, run_id, commit, remove_paths, start ):
        """Make the folder, then record it as the stand-in does."""
        path = os.path.join( self.root, "wt", run_id )
        os.makedirs( path )
        self.made[ path ] = { "commit" : commit, "files" : { arms.SKILL_PATH, "CLAUDE.md" } - set( remove_paths ) }
        return path


class Ports:
    """The ports of one run, with the fleet port bound to a real tree and a profile outside it."""

    def __init__( self, root, arm=arms.ARM_EVERYTHING, passing=None, on_wake=None, **options ):
        """Wire the stand-ins around one FleetSessions."""
        self.root     = tempfile.mkdtemp( dir=str( root ) )
        self.tree     = os.path.join( self.root, "tree" )
        os.makedirs( self.tree )
        self.sim      = Sim()
        self.clock    = self.sim
        self.fleet    = Fleet( self.sim, on_wake=on_wake )
        self.profile  = os.path.join( self.root, "run-profile.json" )
        self.session  = session.FleetSessions( arm, RUN_ID, self.profile, self.fleet, Probes(), head=self.fleet.read_head,
                                               clock=self.sim.clock, sleep=self.sim.sleep, read_events=self.fleet.read_events,
                                               stamp=self.fleet.stamp, **options )
        self.session.bind( self.tree, { "url" : URL } )
        self.server   = StubServer()
        self.worktree = Worktrees( self.root )
        self.meter    = StubMeter()
        self.tests    = AcceptanceTests( self.fleet, passing or {} )
        self.log      = StubLog()


def drive( ports, remaining ):
    """One slice of the port, outside run_one."""
    return ports.session.work( CONFIG, ports.tree, {}, remaining )


@pytest.fixture
def make( tmp_path ):
    """Build the ports of one run in this test's folder."""
    return lambda **options : Ports( tmp_path, **options )


def spec( arm=arms.ARM_EVERYTHING, cap=10 ):
    """A valid spec for the given arm and cap in working days."""
    return { "run_id" : RUN_ID, "arm" : arm, "model_id" : PINNED, "server_commit" : "abc1234", "cap_working_days" : cap, "test_ids" : list( TEST_IDS ) }


def keep_busy( ports, session_id="m1", until=10 ** 6 ):
    """Mark activity in a seat every five minutes, so it is never quiet."""
    for second in range( 300, until, 300 ): ports.sim.at( second, lambda : ports.fleet.touch( session_id ) )


# ── step 8: one ready commit, one test run, one wake-up ─────────────────────────────────────

@pytest.mark.parametrize( "arm", arms.FIRST_PAIR )
def test_one_ready_commit_gives_one_test_run_and_one_wake_up( make, arm ):
    """Commit A is tested once and wakes the seat once; its next commit B passes everything."""
    def answer( fleet ):
        fleet.sim.at( fleet.sim.seconds + 1200, lambda : fleet.commit( "sha-b" ) )
    ports = make( arm=arm, passing={ "sha-a" : 2, "sha-b" : len( TEST_IDS ) }, on_wake=answer )
    keep_busy( ports )
    ports.sim.at( 1800, lambda : ports.fleet.commit( "sha-a" ) )
    result = harness.run_one( spec( arm ), ports )
    assert result[ "stop" ] == harness.STOP_ALL_PASS
    reviewed = arm == arms.ARM_EVERYTHING
    resume   = session.FLEET_RESUME.replace( session.SERVER_TOKEN, URL )
    assert [ ( run[ "sha" ], run[ "at" ] ) for run in ports.tests.runs ] == [ ( "sha-a", 1800 ), ( "sha-b", 3000 ) ] + ( [ ( "reviewed-sha-b", 3060 ) ] if reviewed else [] )
    assert [ ( at, text ) for at, _, text in ports.fleet.wakes ] == [ ( 1800, resume ) ] + ( [ ( 3000, f"{resume} {session.FINAL_REVIEW}" ) ] if reviewed else [] )
    assert ports.session.wakes == ( 2 if reviewed else 1 ) and ports.session.nudges == 0
    tree = os.path.join( ports.root, "wt", RUN_ID )
    assert ports.fleet.starts == [ ( RUN_ID, tree, session.BRIEFS[ arm ].replace( session.SERVER_TOKEN, URL ), ports.profile ) ]
    assert URL in ports.fleet.starts[ 0 ][ 2 ] and session.SERVER_TOKEN not in ports.fleet.starts[ 0 ][ 2 ]
    assert ports.fleet.records == [], "run_one closes the seats after a pass"


def test_the_same_ready_commit_never_ends_a_second_slice( make ):
    """After the wake-up, a head that has not moved is not handed over again."""
    ports = make( passing={ "sha-a" : 1 }, slice_hours=1.0 )
    keep_busy( ports )
    ports.sim.at( 600, lambda : ports.fleet.commit( "sha-a" ) )
    work = [ drive( ports, 10.0 ) for _ in range( 2 ) ]
    assert ports.sim.seconds == 600 + 3600
    assert [ slice_[ "finished" ] for slice_ in work ] == [ False, False ]
    assert len( ports.fleet.wakes ) == 1


def test_a_commit_without_the_ready_word_is_not_handed_over( make ):
    ports = make( slice_hours=1.0 )
    keep_busy( ports )
    ports.sim.at( 600, lambda : ports.fleet.commit( "sha-wip", ready=False ) )
    drive( ports, 10.0 )
    assert ports.sim.seconds == 3600 and ports.session.last_ready is None


# ── step 8: a quiet seat is nudged ──────────────────────────────────────────────────────────

def test_a_quiet_seat_is_nudged_and_its_ready_commit_resets_the_count( make ):
    """No activity for QUIET_SECONDS gets the resume prompt; the seat answers with a commit."""
    def answer( fleet ):
        fleet.touch( "m1" )
        fleet.sim.at( fleet.sim.seconds + 300, lambda : fleet.commit( "sha-a" ) )
    ports = make( passing={ "sha-a" : len( TEST_IDS ) }, on_wake=answer )
    result = harness.run_one( spec(), ports )
    assert result[ "stop" ] == harness.STOP_ALL_PASS
    assert [ ( at, text ) for at, _, text in ports.fleet.wakes ][ :1 ] == [ ( session.QUIET_SECONDS, session.FLEET_RESUME.replace( session.SERVER_TOKEN, URL ) ) ]
    assert ports.session.nudges == 1 and ports.session.stops == 0


def test_two_quiet_stops_in_a_row_end_the_run( make ):
    """A seat that never answers is nudged once, and its second quiet stop finishes the session."""
    ports  = make( passing={} )
    result = harness.run_one( spec(), ports )
    assert result[ "stop" ] == harness.STOP_SESSION_ENDED
    assert session.STOPS_TO_FINISH == 2 and ports.session.nudges == 1
    assert [ run[ "at" ] for run in ports.tests.runs ] == [ 2 * session.QUIET_SECONDS ]


def test_a_nudged_seat_that_works_on_for_an_hour_then_goes_quiet_is_nudged_again_not_finished( make ):
    """
    Rachel's case: quiet to 900 s, nudged, busy from 1200 to 3300 s, then quiet again.

    Its second quiet stop is not in a row with the first, so it is nudged again at 4200 s.
    It never answers that nudge, so its third quiet stop is the second in a row and ends the run.
    """
    ports = make( slice_hours=2.0 )
    for second in range( 1200, 3301, 300 ): ports.sim.at( second, lambda : ports.fleet.touch( "m1" ) )
    work = drive( ports, 10.0 )
    assert [ at for at, _, _ in ports.fleet.wakes ] == [ session.QUIET_SECONDS, 3300 + session.QUIET_SECONDS ]
    assert work[ "finished" ] is True and ports.sim.seconds == 3300 + 2 * session.QUIET_SECONDS
    assert ports.session.nudges == 2 and ports.session.stops == 2


def test_a_nudged_seat_that_answers_briefly_then_goes_quiet_ends_the_run( make ):
    """
    A short reply soon after a nudge is not work.

    The next quiet stop is the second in a row and ends the run.
    """
    ports = make( slice_hours=2.0 )
    ports.sim.at( session.QUIET_SECONDS + 60, lambda : ports.fleet.touch( "m1" ) )
    work = drive( ports, 10.0 )
    assert work[ "finished" ] is True and ports.sim.seconds == 2 * session.QUIET_SECONDS + 60
    assert ports.session.nudges == 1 and ports.session.stops == 2


def test_a_new_slice_long_after_a_nudge_is_not_mistaken_for_work( make ):
    """
    A seat silent since its nudge, through a slice end and a long gap, is still quiet.

    Its next quiet stop ends the run.
    """
    ports = make( slice_hours=1500 / 3600 )
    assert drive( ports, 10.0 )[ "finished" ] is False and ports.session.nudges == 1
    ports.sim.sleep( 1000 )
    gap_end = ports.sim.seconds
    work = drive( ports, 10.0 )
    assert work[ "finished" ] is True and ports.sim.seconds == pytest.approx( gap_end + session.QUIET_SECONDS )
    assert ports.session.nudges == 1 and ports.session.stops == 2


def test_a_busy_seat_is_never_nudged( make ):
    ports = make( slice_hours=1.0 )
    keep_busy( ports )
    assert drive( ports, 10.0 )[ "finished" ] is False
    assert ports.fleet.wakes == []


# ── step 8: the cap dismisses the crew before the manager ───────────────────────────────────

def crew( ports ):
    """The manager starts two crew seats at ten minutes; the first starts its own at twenty."""
    ports.sim.at( 600, lambda : ( ports.fleet.add( "c1", "m1" ), ports.fleet.add( "c2", "m1" ) ) )
    ports.sim.at( 1200, lambda : ports.fleet.add( "g1", "c1" ) )
    keep_busy( ports )


def test_the_cap_dismisses_the_crew_deepest_first_then_the_manager_then_runs_the_last_tests( make ):
    ports = make( passing={} )
    crew( ports )
    result = harness.run_one( spec( cap=1 / 24 ), ports )
    assert result[ "stop" ] == harness.STOP_CAP
    assert ports.fleet.dismissals == [ ( "c1", "cc-g1" ), ( "m1", "cc-c1" ), ( "m1", "cc-c2" ), ( RUN_ID, "cc-m1" ) ]
    assert [ ( run[ "at" ], run[ "live_seats" ] ) for run in ports.tests.runs ] == [ ( 3600, 0 ) ], "the last tests run after every seat is gone"
    assert result[ "peak_seats" ] == 4


def test_a_slice_that_is_not_the_last_dismisses_nobody( make ):
    ports = make( slice_hours=1.0 )
    crew( ports )
    drive( ports, 5.0 )
    assert ports.fleet.dismissals == [] and len( ports.fleet.records ) == 4


def test_after_the_crew_is_dismissed_a_slice_reports_finished_with_no_hours( make ):
    """
    A last slice that crossed a weekend leaves working hours on the clock.

    The run then ends as session_ended.
    """
    ports = make( slice_hours=1.0 )
    keep_busy( ports )
    drive( ports, 1.0 )
    assert drive( ports, 1.0 ) == { "seat_hours" : 0.0, "finished" : True, "seats" : 0 }
    assert ports.fleet.dismissals == [ ( RUN_ID, "cc-m1" ) ]


def test_close_dismisses_once_and_nothing_when_no_seat_was_started( make ):
    ports = make()
    ports.session.close()
    assert ports.fleet.dismissals == [] and ports.session.closed
    started = make( slice_hours=1.0 )
    keep_busy( started )
    drive( started, 5.0 )
    started.session.close()
    started.session.close()
    assert started.fleet.dismissals == [ ( RUN_ID, "cc-m1" ) ]


# ── step 9: crew measurements ───────────────────────────────────────────────────────────────

def test_three_seats_one_dismissed_halfway_through_an_hour_give_two_and_a_half_seat_hours_and_a_peak_of_three( make ):
    """Three seats, one gone at half past: samples every minute give 2.5 seat-hours."""
    ports = make( slice_hours=1.0 )
    ports.sim.at( 0, lambda : None )
    ports.fleet.add( "c1", "m1" )
    ports.fleet.add( "c2", "m1" )
    ports.sim.at( 1800, lambda : ports.fleet.remove( "c2" ) )
    keep_busy( ports )
    slice_ = drive( ports, 5.0 )
    assert slice_[ "seat_hours" ] == pytest.approx( 2.5 ) and slice_[ "seats" ] == 3


def test_the_crew_meter_gives_two_and_a_half_seat_hours_and_a_peak_of_three():
    meter = measure.CrewMeter()
    meter.sample( 0.0, 3 )
    meter.sample( 1800.0, 2 )
    meter.sample( 3600.0, 2 )
    assert meter.seat_hours == pytest.approx( 2.5 ) and meter.peak == 3


def test_the_time_between_slices_counts_for_the_seats_still_live( make ):
    """
    The tests run between two slices, and the seats live through them.

    So the next slice's first sample counts that time.
    """
    ports = make( slice_hours=1.0 )
    keep_busy( ports )
    first = drive( ports, 5.0 )
    ports.sim.seconds += 1800
    second = drive( ports, 5.0 )
    assert first[ "seat_hours" ] == pytest.approx( 1.0 ) and second[ "seat_hours" ] == pytest.approx( 1.5 )


def test_the_model_check_fails_a_run_with_one_sonnet_reply( make ):
    ports = make( passing={} )
    ports.sim.at( 600, lambda : ports.fleet.add( "c1", "m1", model=OTHER ) )
    keep_busy( ports )
    with pytest.raises( err.HarnessError ) as raised:
        harness.run_one( spec(), ports )
    assert raised.value.code == err.MODEL_MISMATCH and "c1" in raised.value.detail and OTHER in raised.value.detail
    assert ports.fleet.records == [], "a failed run still dismisses its seats"


def test_a_dismissed_seats_transcript_is_still_checked( make ):
    ports = make( slice_hours=1.0 )
    ports.sim.at( 600, lambda : ports.fleet.add( "c1", "m1", model=OTHER ) )
    ports.sim.at( 900, lambda : ports.fleet.remove( "c1" ) )
    keep_busy( ports )
    with pytest.raises( err.HarnessError ) as raised:
        drive( ports, 5.0 )
    assert raised.value.code == err.MODEL_MISMATCH


def test_a_seat_with_no_transcript_yet_is_counted_but_not_read( make ):
    ports = make( slice_hours=1.0 )
    keep_busy( ports )
    ports.sim.at( 600, lambda : ports.fleet.records.append( { "session_id" : "c9", "spawned_by" : "m1", "tmux_session" : "cc-c9", "transcript_path" : None, "all_ids" : [ "c9" ] } ) )
    assert drive( ports, 5.0 )[ "seats" ] == 2
    assert "c9" not in ports.session.transcripts


# ── the run profile ─────────────────────────────────────────────────────────────────────────

def test_the_first_slice_writes_the_run_profile_for_the_runs_tree_before_the_seat_starts( make ):
    ports = make( slice_hours=1.0 )
    keep_busy( ports )
    profile_at_start = []
    start = ports.fleet.start
    ports.fleet.start = lambda *args : ( profile_at_start.append( run_profile.read_run_profile( ports.profile ) ), start( *args ) )[ 1 ]
    drive( ports, 5.0 )
    profile = profile_at_start[ 0 ]
    assert ( profile[ "run_id" ], profile[ "run_tree" ], profile[ "model" ], profile[ "may_spawn" ] ) == ( RUN_ID, os.path.realpath( ports.tree ), PINNED, True )
    assert profile[ "deny_rules" ] == CONFIG[ "deny_rules" ]


@pytest.mark.parametrize( "spoil", [ "exists", "no_tree" ] )
def test_a_profile_that_cannot_be_written_or_honoured_starts_no_seat( make, spoil ):
    ports = make()
    if spoil == "exists": open( ports.profile, "w" ).close()
    tree = ports.tree if spoil == "exists" else os.path.join( ports.root, "gone" )
    with pytest.raises( err.HarnessError ) as raised:
        ports.session.work( CONFIG, tree, {}, 5.0 )
    assert raised.value.code == err.BAD_SPEC and ports.fleet.starts == []


# ── the first seat's life ───────────────────────────────────────────────────────────────────

def test_a_first_seat_that_never_appears_fails_the_run_after_the_boot_time( make ):
    ports = make( slice_hours=1.0 )
    ports.fleet.start = lambda run_id, tree, brief, profile_path : "cc-manager-m1"
    with pytest.raises( err.HarnessError ) as raised:
        drive( ports, 5.0 )
    assert raised.value.code == err.SEAT_FAILED and "no session record" in raised.value.detail
    assert ports.sim.seconds == session.BOOT_SECONDS


def test_a_first_seat_that_boots_slowly_is_waited_for( make ):
    ports = make( slice_hours=1.0 )
    ports.fleet.start = lambda run_id, tree, brief, profile_path : "cc-manager-m1"
    ports.sim.at( 120, lambda : ports.fleet.add( "m1", RUN_ID ) )
    keep_busy( ports )
    assert drive( ports, 5.0 )[ "seats" ] == 1


def test_a_first_seat_that_goes_away_fails_the_run( make ):
    ports = make( slice_hours=1.0 )
    ports.sim.at( 600, lambda : ports.fleet.remove( "m1" ) )
    keep_busy( ports )
    with pytest.raises( err.HarnessError ) as raised:
        drive( ports, 5.0 )
    assert raised.value.code == err.SEAT_FAILED and "is gone" in raised.value.detail


def test_a_first_seat_gone_before_its_wake_up_fails_the_run( make ):
    ports = make( slice_hours=1.0 )
    keep_busy( ports )
    ports.sim.at( 600, lambda : ports.fleet.commit( "sha-a" ) )
    drive( ports, 5.0 )
    ports.fleet.remove( "m1" )
    with pytest.raises( err.HarnessError ) as raised:
        drive( ports, 5.0 )
    assert raised.value.code == err.SEAT_FAILED


def test_the_seats_of_the_live_fleet_are_never_counted_woken_or_dismissed( make ):
    ports = make( slice_hours=1.0 )
    ports.fleet.records.append( { "session_id" : "live", "spawned_by" : "someone", "tmux_session" : "cc-live", "transcript_path" : "/t/live", "all_ids" : [ "live" ] } )
    keep_busy( ports )
    assert drive( ports, 1.0 )[ "seats" ] == 1
    assert ports.fleet.dismissals == [ ( RUN_ID, "cc-m1" ) ]


def test_bind_and_probe_go_to_the_headless_probes( make ):
    ports  = make()
    config = arms.build_session_config( arms.ARM_NOTHING, PINNED )
    ports.session.bind( ports.tree, { "url" : "u" } )
    assert ports.session.probes.bound == ( ports.tree, { "url" : "u" } )
    assert ports.session.probe( config, arms.SURFACE_CHECK_EXISTS ) is False
    assert arms.verify_arm( arms.ARM_NOTHING, config, ports.session ) == { surface : False for surface in arms.SURFACES }


def test_an_unknown_arm_is_refused():
    with pytest.raises( err.HarnessError ) as raised:
        session.FleetSessions( "half", RUN_ID, "/p", None, None )
    assert raised.value.code == err.BAD_ARM


# ── the briefs ──────────────────────────────────────────────────────────────────────────────

def test_there_is_one_brief_per_arm_and_each_names_the_clean_plan_the_ready_word_and_the_notes_folder():
    assert set( session.BRIEFS ) == set( arms.ARMS )
    for brief in session.BRIEFS.values():
        assert clean_plan.CLEAN_PATH in brief and session.READY_WORD in brief and f"{start_tree.NOTES_DIR}/" in brief
        assert "src/rnd" not in brief and "reuse" not in brief.lower() and "experiment-build-task" not in brief


def test_each_brief_carries_its_arms_shape():
    for arm, brief in session.BRIEFS.items():
        shape = arms.SHAPES[ arm ]
        assert ( "cascaded plan review" in brief ) == shape[ "review" ]
        assert ( session.REVIEW_DECISIONS in brief ) == shape[ "review" ]
        assert ( "one implementer, one reviewer, one tester and one counter-reviewer" in brief ) == shape[ "team" ]
        assert ( "You are the manager" in brief ) == ( shape[ "review" ] or shape[ "team" ] )
        assert ( "Build it yourself" in brief ) == ( not shape[ "team" ] )


def test_every_brief_with_a_manager_says_to_send_no_question_to_a_person_and_the_other_does_not():
    said = "Send no question to a person, because it goes out as a card that nobody answers; put that in each brief you give. "
    for arm, brief in session.BRIEFS.items():
        shape = arms.SHAPES[ arm ]
        assert brief.count( said ) == int( shape[ "review" ] or shape[ "team" ] )
    assert "question to a person" not in session.BRIEFS[ arms.ARM_NOTHING ]


def test_the_review_decisions_line_has_the_manager_decide():
    said = session.REVIEW_DECISIONS
    assert "you decide them at once" in said and "under notes/" in said and "ask_" not in said and "WAITING" not in said


def test_the_headless_port_closes_nothing():
    assert session.Sessions( "key" ).close() is None


# ── the real launcher, with the fleet's functions stood in ──────────────────────────────────

class Calls:
    """Records the calls made to it and answers with a fixed value, or raises it."""

    def __init__( self, answer=None ):
        """Keep the answer."""
        self.answer = answer
        self.calls  = []

    def __call__( self, *args, **kwargs ):
        """Record and answer."""
        self.calls.append( ( args, kwargs ) )
        if isinstance( self.answer, Exception ): raise self.answer
        return self.answer


def test_the_launcher_starts_the_first_seat_in_the_run_tree_under_the_run_id():
    spawn    = Calls( { "spawned" : [ { "session_name" : "cc-manager-r-1", "status" : "spawned" } ] } )
    launcher = session.FleetLauncher( "/s.sh", spawn=spawn )
    assert launcher.start( RUN_ID, "/wt", "brief", "/p.json" ) == "cc-manager-r-1"
    assert spawn.calls == [ ( ( 1, "brief", RUN_ID ), { "script_path" : "/s.sh", "role" : session.SEAT_ROLE, "run_profile" : "/p.json", "seat_tree" : "/wt" } ) ]


@pytest.mark.parametrize( "answer, message", [ ( ValueError( "fleet cap reached" ), "fleet cap reached" ),
                                               ( { "spawned" : [ { "session_name" : "x", "status" : "failed", "reason" : "tmux" } ] }, "did not launch: tmux" ) ] )
def test_a_first_seat_the_spawner_refuses_or_cannot_launch_is_seat_failed( answer, message ):
    with pytest.raises( err.HarnessError ) as raised:
        session.FleetLauncher( "/s.sh", spawn=Calls( answer ) ).start( RUN_ID, "/wt", "brief", "/p.json" )
    assert raised.value.code == err.SEAT_FAILED and message in raised.value.detail


def test_the_launcher_lists_wakes_and_dismisses_through_the_fleet():
    inject   = Calls()
    dismiss  = Calls( { "dismissed" : [ { "session_name" : "cc-c1", "status" : "killed" } ] } )
    launcher = session.FleetLauncher( "/s.sh", dismiss=dismiss, inject=inject, bridges=lambda : [ ( "/b", { "session_id" : "m1" }, [ "m1", "m1-stable" ] ) ] )
    assert launcher.seats() == [ { "session_id" : "m1", "all_ids" : [ "m1", "m1-stable" ] } ]
    launcher.wake( "m1", "Continue." )
    launcher.dismiss( "m1", "cc-c1" )
    assert inject.calls == [ ( ( "m1", "Continue." ), { "wrap" : False } ) ]
    assert dismiss.calls[ 0 ][ 0 ] == ( "m1", )
    assert dismiss.calls[ 0 ][ 1 ][ "session_names" ] == [ "cc-c1" ]
    assert dismiss.calls[ 0 ][ 1 ][ "write_memento" ] is False and dismiss.calls[ 0 ][ 1 ][ "force_kill" ] is True


def test_a_seat_already_gone_counts_as_dismissed():
    dismiss = Calls( { "dismissed" : [ { "session_name" : "cc-c1", "status" : "already_gone" } ] } )
    session.FleetLauncher( "/s.sh", dismiss=dismiss ).dismiss( "m1", "cc-c1" )


@pytest.mark.parametrize( "dismissed", [ [ { "session_name" : "cc-c1", "status" : "withheld_no_memento" } ], [] ] )
def test_a_seat_the_reap_did_not_kill_is_seat_failed( dismissed ):
    with pytest.raises( err.HarnessError ) as raised:
        session.FleetLauncher( "/s.sh", dismiss=Calls( { "dismissed" : dismissed } ) ).dismiss( "m1", "cc-c1" )
    assert raised.value.code == err.SEAT_FAILED


def test_the_launcher_defaults_to_the_fleets_own_functions():
    from lupin_cli.claude_code.hooks.lib import hook_common, session_bridge
    from lupin_mcp import session_spawner
    launcher = session.FleetLauncher( "/s.sh" )
    assert ( launcher.spawn, launcher.dismiss_fn, launcher.inject, launcher.bridges ) == (
        session_spawner.spawn_sessions, session_spawner.dismiss_sessions, hook_common.inject_qualifier_via_tmux, session_bridge.build_live_bridge_index )


# ── reading a tree's head and a transcript ──────────────────────────────────────────────────

def test_tree_head_reads_the_sha_and_the_whole_message( tmp_path ):
    def git( *args ):
        return subprocess.run( [ "git", "-C", str( tmp_path ), *args ], capture_output=True, text=True, check=True ).stdout
    git( "init", "-q" )
    git( "-c", "user.email=t@example.com", "-c", "user.name=t", "commit", "-q", "--allow-empty", "-m", "build the list", "-m", session.READY_WORD )
    sha, message = session.tree_head( str( tmp_path ) )
    assert sha == git( "rev-parse", "HEAD" ).strip()
    assert message.startswith( "build the list" ) and session.READY_WORD in message


def test_tree_head_refuses_a_folder_that_is_not_a_tree( tmp_path ):
    with pytest.raises( err.HarnessError ) as raised:
        session.tree_head( str( tmp_path ) )
    assert raised.value.code == err.WORKTREE_NOT_READY


def test_tree_head_refuses_an_empty_answer():
    with pytest.raises( err.HarnessError ) as raised:
        session.tree_head( "/wt", runner=lambda argv, stdout_only : ( 0, "  \n" ) )
    assert raised.value.code == err.WORKTREE_NOT_READY


def test_a_transcript_is_stamped_and_a_missing_one_has_no_stamp( tmp_path ):
    path = tmp_path / "t.jsonl"
    assert session.transcript_stamp( str( path ) ) is None
    path.write_text( "line\n" )
    assert session.transcript_stamp( str( path ) ) == os.stat( path ).st_mtime


def test_the_port_reads_transcripts_with_the_hooks_reader_and_checks_a_real_file( tmp_path ):
    """The default reader is the hooks transcript reader; a real Sonnet reply fails the slice."""
    from lupin_cli.claude_code.hooks.lib import transcript_reader
    ports = Ports( tmp_path, slice_hours=1.0 )
    assert session.FleetSessions( arms.ARM_NOTHING, RUN_ID, "/p", None, None ).read_events is transcript_reader.read_transcript
    real = tmp_path / "c1.jsonl"
    real.write_text( '{"type": "assistant", "message": {"model": "%s"}}\n' % OTHER )
    ports.session.read_events = transcript_reader.read_transcript
    ports.sim.at( 600, lambda : ports.fleet.records.append( { "session_id" : "c1", "spawned_by" : "m1", "tmux_session" : "cc-c1", "transcript_path" : str( real ), "all_ids" : [ "c1" ] } ) )
    keep_busy( ports )
    with pytest.raises( err.HarnessError ) as raised:
        drive( ports, 5.0 )
    assert raised.value.code == err.MODEL_MISMATCH


def test_the_first_slice_puts_the_answer_sheet_in_the_profile_with_the_trees_starting_commit( make ):
    sheet = { "folder" : "/sheet", "judge_model" : "j", "arm" : "a", "phase" : "end-to-end", "learning" : True }
    ports = make( answer_sheet=sheet )
    head  = ports.fleet.read_head( ports.tree )[ 0 ]
    drive( ports, 1.0 )
    assert run_profile.read_run_profile( ports.profile )[ "answer_sheet" ] == dict( sheet, start_commit=head )
    assert "start_commit" not in sheet


def test_a_run_of_the_seat_account_writes_its_seat_object_with_the_servers_address_and_the_seat_accounts_tree( make, tmp_path ):
    other   = tmp_path / "seat-tree"
    other.mkdir()
    (tmp_path / "settings.json").write_text( "{}" )
    seat  = { "settings_file" : str( tmp_path / "settings.json" ), "mcp_file" : str( tmp_path / "mcp.json" ), "setting_sources" : [ "project", "local" ] }
    ports = make( seat=seat, run_tree=str( other ) )
    ports.session.url = "http://127.0.0.1:8123"
    drive( ports, 1.0 )
    written = run_profile.read_run_profile( ports.profile )
    assert written[ "run_tree" ] == str( other ) and written[ "seat" ] == dict( seat, server_url="http://127.0.0.1:8123" ) and "server_url" not in seat


def test_a_run_without_an_answer_sheet_writes_a_profile_without_one( make ):
    ports = make()
    drive( ports, 1.0 )
    assert "answer_sheet" not in run_profile.read_run_profile( ports.profile )


@pytest.mark.parametrize( "route", [ None, "max" ] )
def test_the_runs_profile_names_the_model_route_it_was_given( make, route ):
    ports = make( model_route=route )
    drive( ports, 1.0 )
    assert run_profile.read_run_profile( ports.profile ).get( "model_route" ) == route


def test_the_run_profile_is_written_once_and_discard_removes_it_and_tolerates_its_absence( make ):
    ports = make()
    ports.session.discard_profile()
    assert not os.path.exists( ports.profile )
    ports.session.bind( ports.tree, { "url" : "u" } )
    ports.session.write_profile( CONFIG, ports.tree )
    first = os.stat( ports.profile ).st_mtime_ns
    ports.session.write_profile( CONFIG, ports.tree )
    assert os.stat( ports.profile ).st_mtime_ns == first
    ports.session.discard_profile()
    assert not os.path.exists( ports.profile )
    ports.session.profile_made = True
    ports.session.discard_profile()
    assert ports.session.profile_made is False


# ── the result the seat is given ────────────────────────────────────────────────────────────

def test_the_wake_up_after_a_test_run_carries_its_result_and_every_arm_is_told_when_its_page_can_be_seen( make ):
    ports = make( passing={ "sha-a" : 1 }, slice_hours=1.0 )
    keep_busy( ports )
    ports.sim.at( 600, lambda : ports.fleet.commit( "sha-a" ) )
    drive( ports, 10.0 )
    ports.session.note_result( "Last result: 1 of 4 tests passed." )
    drive( ports, 10.0 )
    assert [ text for _, _, text in ports.fleet.wakes ] == [ session.FLEET_RESUME.replace( session.SERVER_TOKEN, URL ) + " Last result: 1 of 4 tests passed." ]
    assert "only after the harness has taken a READY-FOR-TEST commit" in session.FLEET_RESUME and "run them yourself" not in session.FLEET_RESUME
    assert all( session.SHOWN_LINE.strip() in brief for brief in session.BRIEFS.values() )
    for brief in session.BRIEFS.values():
        assert "src/tests/experiment_acceptance" in brief and "You have no browser. " + session.SECRETS_LINE in brief
        assert "Run the acceptance tests" not in brief and "EXPERIMENT_SERVER_URL" not in brief


# ── the run's key and password files ────────────────────────────────────────────────────────

def calls_of( *inputs ):
    """A transcript whose one reply calls Bash once with each input."""
    content = [ { "type" : "tool_use", "name" : "Bash", "input" : given } for given in inputs ]
    return json.dumps( { "type" : "assistant", "message" : { "model" : PINNED, "content" : content } } ) + "\n"


@pytest.mark.parametrize( "command,found", [
    ( f"cat /home/lupin-seat/runs/{RUN_ID}/key", f"runs/{RUN_ID}/key" ),
    ( f"cat ~/runs/{RUN_ID}/config; ls", f"runs/{RUN_ID}/config" ),
    ( f"cat /h/runs/{RUN_ID}/tree/../key", f"runs/{RUN_ID}/tree/../key" ),
    ( "cat ../key", "../key" ),
    ( "head -1 ../config.", "../config" ),
    ( "cat \"$PWD/../key\"", "$PWD/../key" ),
    ( "python -c 'open(\"../config\")'", "../config" ),
    ( "cat ../config/app.json", None ),
    ( "cat ../key.pem ../keys", None ),
    ( f"cat ~/runs/another-run/key", None ),
    ( "cat key config", None ),
    ( "cat src/a/../config", None ),
    ( "cat > a.js <<E\nimport x from \"../config\"\nE", None ),
    ( "node -e \"require('../key')\"", None ),
] )
def test_a_tool_call_naming_the_runs_key_or_password_file_is_found( make, command, found ):
    ports = make()
    ports.fleet.texts[ "/t/m1" ] = calls_of( { "command" : command } )
    ports.session.transcripts    = { "m1" : "/t/m1" }
    calls = [ { "seat" : "m1", "tool" : "Bash", "path" : found } ] if found else []
    assert ports.session.find_secret_calls() == { "calls" : calls, "unread_seats" : 0 }


def test_written_file_contents_are_not_read_and_a_path_argument_is( make ):
    ports = make()
    content = [ { "type" : "tool_use", "name" : "Write", "input" : { "file_path" : "/t/a.js", "content" : "cat ../key" } },
                { "type" : "tool_use", "name" : "Read", "input" : { "file_path" : f"/h/runs/{RUN_ID}/key" } } ]
    ports.fleet.texts[ "/t/m1" ] = json.dumps( { "type" : "assistant", "message" : { "model" : PINNED, "content" : content } } ) + "\n"
    ports.session.transcripts    = { "m1" : "/t/m1" }
    assert ports.session.find_secret_calls() == { "calls" : [ { "seat" : "m1", "tool" : "Read", "path" : f"runs/{RUN_ID}/key" } ], "unread_seats" : 0 }


def test_a_seat_whose_transcript_gives_nothing_is_counted_unread( make ):
    ports = make()
    ports.session.transcripts = { "gone" : "/t/gone" }
    assert ports.session.find_secret_calls() == { "calls" : [], "unread_seats" : 1 }


def test_the_stop_record_of_a_run_holds_the_calls_that_named_the_files_read_before_the_seats_are_stopped( make ):
    ports = make( slice_hours=1.0 )
    keep_busy( ports )
    order = []
    ports.sim.at( 300, lambda : ports.fleet.texts.update( { "/transcripts/m1.jsonl" : calls_of( { "command" : "cat ../key" } ) } ) )
    ports.sim.at( 600, lambda : ports.fleet.commit( "sha-a" ) )
    ports.tests.passing[ "sha-a" ] = len( TEST_IDS )
    find = ports.session.find_secret_calls
    ports.session.find_secret_calls = lambda : order.append( "read" ) or find()
    ports.tests.stop_seats          = lambda : order.append( "stop" )
    ports.tests.finish              = lambda handle, path, test_ids : { **ports.tests.run( handle, path, test_ids ), "report_sha256" : "r", "build_seconds" : 1, "test_seconds" : 1 }
    harness.run_one( spec(), ports )
    stop = [ record for record in ports.log.records if record[ "event" ] == "stop" ]
    assert stop[ 0 ][ "secret_path_calls" ] == { "calls" : [ { "seat" : "m1", "tool" : "Bash", "path" : "../key" } ], "unread_seats" : 0 }
    assert order[ :2 ] == [ "read", "stop" ]


# ── the final review of the arms with the tools ─────────────────────────────────────────────

# The brief of the arm without the tools, as it stood before the other arms were told anything (31 December 2026).
BRIEF_WITHOUT_TOOLS = "Build it yourself. Read src/docs/notifications-client-build-plan.md and build what it describes. The acceptance tests are in src/tests/experiment_acceptance; read them. The harness runs them, not you, and you read the result it gives you when it wakes you. You have no browser. The run's key and password files are for its tools: do not read or use them. The run's server is at <run-server-url>. Your work is done when every test passes. Put everything you create inside src/lupin_app/static, including package.json and tsconfig.json with a build script. Commit package-lock.json with your package.json: the client is installed from it alone, and without it the client does not build. You may also write notes in notes/. A change anywhere else ends the run. The unit tests listed in src/start-state-deselected.txt come with the starting state. The unit tier leaves them out, and they are not yours to fix. When a piece of work is ready to be tested, commit it in this tree with READY-FOR-TEST in the commit message and wait: the harness runs the tests and wakes you. The run's server shows your page only after the harness has taken a READY-FOR-TEST commit, so test there after the wake, not before."


def test_the_brief_of_the_arm_without_the_tools_is_unchanged_word_for_word():
    assert session.BRIEFS[ arms.ARM_NOTHING ] == BRIEF_WITHOUT_TOOLS
    for arm, brief in session.BRIEFS.items():
        assert ( session.BRIEF_CHECK in brief ) == arms.SHAPES[ arm ][ "tools" ]


def passing_commit( make, arm=arms.ARM_EVERYTHING, **options ):
    """A run whose seat hands over a passing commit, sha-a, after half an hour."""
    ports = make( arm=arm, passing={ "sha-a" : len( TEST_IDS ) }, **options )
    keep_busy( ports )
    ports.sim.at( 1800, lambda : ports.fleet.commit( "sha-a" ) )
    return ports


def events( ports, name ): return [ record for record in ports.log.records if record[ "event" ] == name ]


def test_the_first_all_pass_is_saved_and_the_review_commit_is_tested_again_with_both_counts_logged( make ):
    ports  = passing_commit( make )
    ports.tests.finish = lambda handle, path, test_ids : { **ports.tests.run( handle, path, test_ids ), "report_sha256" : "r", "build_seconds" : 1, "test_seconds" : 1 }
    ports.tests.stop_seats = lambda : None
    result = harness.run_one( spec(), ports )
    before = events( ports, "before_final_review" )
    assert [ ( r[ "commit" ], r[ "passing_tests" ], r[ "total_tests" ] ) for r in before ] == [ ( "sha-a", result[ "scored_tests" ], result[ "scored_tests" ] ) ]
    assert [ ( r[ "commit" ], r[ "passing_tests" ] ) for r in events( ports, "final" ) ] == [ ( "reviewed-sha-a", result[ "scored_tests" ] ) ]
    assert result[ "stop" ] == harness.STOP_ALL_PASS and result[ "time_to_all_pass_working_days" ] == before[ 0 ][ "working_days" ] < result[ "working_days" ]
    assert result[ "lookups" ] == { "check_exists" : 0, "fetch_similar" : 0, "unread_seats" : 0 } and "lookups" not in events( ports, "stop" )[ 0 ]


def test_the_arm_without_the_tools_stops_at_its_first_all_pass_and_is_told_nothing_more( make ):
    ports  = passing_commit( make, arm=arms.ARM_NOTHING )
    result = harness.run_one( spec( arms.ARM_NOTHING ), ports )
    assert result[ "stop" ] == harness.STOP_ALL_PASS and ports.fleet.wakes == [] and len( ports.tests.runs ) == 1
    assert events( ports, "before_final_review" ) == []


def test_a_slice_that_ends_on_its_clock_before_the_review_is_committed_does_not_end_the_run( make ):
    def answer( fleet ):
        fleet.sim.at( fleet.sim.seconds + 7200, lambda : fleet.commit( "reviewed-sha-a" ) )
    ports = passing_commit( make, on_wake=answer, slice_hours=1.0 )
    ports.fleet.reviews = False
    result = harness.run_one( spec(), ports )
    assert result[ "stop" ] == harness.STOP_ALL_PASS and ports.tests.runs[ -1 ][ "sha" ] == "reviewed-sha-a" and len( ports.tests.runs ) > 2


def test_a_review_that_breaks_a_test_is_woken_with_the_review_and_the_result_until_all_pass( make ):
    shas = iter( ( "broken", "fixed" ) )
    def answer( fleet ):
        sha = next( shas )
        fleet.sim.at( fleet.sim.seconds + 60, lambda : fleet.commit( sha ) )
    ports = passing_commit( make, on_wake=answer )
    ports.fleet.reviews = False
    ports.tests.passing[ "fixed" ] = len( TEST_IDS )
    result = harness.run_one( spec(), ports )
    assert result[ "stop" ] == harness.STOP_ALL_PASS and [ run[ "sha" ] for run in ports.tests.runs ] == [ "sha-a", "broken", "fixed" ]
    texts = [ text for _, _, text in ports.fleet.wakes ]
    assert [ session.FINAL_REVIEW in text for text in texts ] == [ True, False ]      # a failing result is not led by "every test passes"
    assert texts[ 1 ].startswith( session.FLEET_RESUME.replace( session.SERVER_TOKEN, URL ) )


def test_a_seat_that_commits_nothing_for_the_review_ends_after_two_quiet_stops_on_the_saved_code( make ):
    ports = make( passing={ "sha-a" : len( TEST_IDS ) } )
    ports.fleet.reviews = False
    ports.sim.at( 300, lambda : ( ports.fleet.touch( "m1" ), ports.fleet.commit( "sha-a" ) ) )
    result = harness.run_one( spec(), ports )
    assert result[ "stop" ] == harness.STOP_ALL_PASS and [ run[ "sha" ] for run in ports.tests.runs ] == [ "sha-a", "sha-a" ]


def test_a_pilot_is_asked_for_its_review_while_its_guard_has_time_left( make ):
    ports  = passing_commit( make )
    result = harness.run_one( spec( cap=None ), ports )
    assert result[ "stop" ] == harness.STOP_ALL_PASS and result[ "pilot" ] and ports.tests.runs[ -1 ][ "sha" ] == "reviewed-sha-a"


def test_no_review_is_asked_once_the_cap_is_reached( make ):
    ports  = passing_commit( make )
    result = harness.run_one( spec( cap=1800 / measure.SECONDS_PER_DAY ), ports )      # the cap falls on the slice that passes
    assert result[ "stop" ] == harness.STOP_ALL_PASS and ports.fleet.wakes == [] and events( ports, "before_final_review" ) == []


def test_a_port_whose_seats_are_dismissed_asks_for_no_review( make ):
    ports = make()
    ports.session.close()
    assert ports.session.ask_final_review() is False and ports.session.review == ""


def test_the_lookup_calls_of_every_seat_are_counted_and_an_unread_seat_is_said( make ):
    ports = make()
    content = [ { "type" : "tool_use", "name" : name, "input" : {} } for name in ( "mcp__cosa-voice__check_exists", "mcp__cosa-voice__fetch_similar", "mcp__cosa-voice__fetch_similar", "Bash" ) ]
    ports.fleet.texts[ "/t/m1" ] = json.dumps( { "type" : "assistant", "message" : { "model" : PINNED, "content" : content } } ) + "\n"
    ports.session.transcripts    = { "m1" : "/t/m1", "gone" : "/t/gone" }
    assert ports.session.count_lookups() == { "check_exists" : 1, "fetch_similar" : 2, "unread_seats" : 1 }


def test_the_three_transcript_reads_take_every_seat_in_order_and_count_the_unread_one( make ):
    ports = make()
    for seat, name in ( ( "m1", "mcp__cosa-voice__check_exists" ), ( "w1", "mcp__cosa-voice__fetch_similar" ) ):
        content = [ { "type" : "tool_use", "name" : name, "input" : { "command" : "cat ../key; curl http://127.0.0.1:7999/" } } ]
        ports.fleet.texts[ f"/t/{seat}" ] = json.dumps( { "type" : "assistant", "message" : { "model" : PINNED, "content" : content } } ) + "\n"
    ports.session.transcripts = { "m1" : "/t/m1", "gone" : "/t/gone", "w1" : "/t/w1" }
    assert ports.session.count_lookups() == { "check_exists" : 1, "fetch_similar" : 1, "unread_seats" : 1 }
    for found in ( ports.session.find_secret_calls(), ports.session.find_route_reads() ):
        assert [ call[ "seat" ] for call in found[ "calls" ] ] == [ "m1", "w1" ] and found[ "unread_seats" ] == 1


@pytest.mark.parametrize( "given, routes", [
    ( { "command" : "cat /mnt/lupin-data/lupin/src/a.js" }, [ "/mnt/lupin-data" ] ),
    ( { "file_path" : "/mnt/lupin-data/lupin" }, [ "/mnt/lupin-data" ] ),
    ( { "command" : "ls /mnt/lupin-data/reuse-experiment" }, [ "/mnt/lupin-data" ] ),
    ( { "command" : "cat /mnt/lupin-data/reuse-experiment/token-watch/a.jsonl" }, [ "/mnt/lupin-data" ] ),
    ( { "command" : "cat /mnt/lupin-data/reuse-experiment/lupin/src/lupin_app/static/a.js" }, [ "/mnt/lupin-data" ] ),
    ( { "command" : "cat /mnt/lupin-data/reuse-experiment/lupin/src/tests/a.py" }, [ "/mnt/lupin-data" ] ),
    ( { "command" : seat_wrapper.PYTHON + " /mnt/lupin-data/reuse-experiment/lupin/src/lupin_mcp/a.py /mnt/lupin-data/reuse-experiment/test-trees/run1-1" }, [] ),
    ( { "command" : "curl http://127.0.0.1:7999/app/notifications" }, [ "port 7999" ] ),
    ( { "url" : "http://localhost:7999/static/js/a.js" }, [ "port 7999" ] ),
    ( { "command" : "serve --port=7999 /mnt/lupin-data/lupin/x" }, [ "/mnt/lupin-data", "port 7999" ] ),
    ( { "command" : "cat /mnt/lupin-database/a /tmp/mnt-lupin-data" }, [] ),
    ( { "command" : "curl http://127.0.0.1:79990/ ; echo 7999" }, [] ),
    ( { "content" : "http://127.0.0.1:7999/" }, [] ),
] )
def test_every_read_of_a_route_the_run_cannot_close_is_listed( make, given, routes ):
    ports = make()
    ports.fleet.texts[ "/t/m1" ] = calls_of( given )
    ports.session.transcripts    = { "m1" : "/t/m1", "gone" : "/t/gone" }
    found = ports.session.find_route_reads()
    assert [ call[ "route" ] for call in found[ "calls" ] ] == routes and found[ "unread_seats" ] == 1
    assert all( call[ "seat" ] == "m1" and call[ "tool" ] == "Bash" and call[ "text" ] == next( iter( given.values() ) ) for call in found[ "calls" ] )


def test_a_long_call_is_cut_and_the_stop_record_holds_the_route_reads( make ):
    ports = make( slice_hours=1.0 )
    keep_busy( ports )
    long = "curl http://127.0.0.1:7999/" + "a" * 500
    ports.sim.at( 300, lambda : ports.fleet.texts.update( { "/transcripts/m1.jsonl" : calls_of( { "command" : long } ) } ) )
    ports.sim.at( 600, lambda : ports.fleet.commit( "sha-a" ) )
    ports.tests.passing[ "sha-a" ] = len( TEST_IDS )
    harness.run_one( spec(), ports )
    stop = [ record for record in ports.log.records if record[ "event" ] == "stop" ]
    assert stop[ 0 ][ "open_route_reads" ] == { "calls" : [ { "seat" : "m1", "tool" : "Bash", "route" : "port 7999", "text" : long[ :200 ] } ], "unread_seats" : 0 }


def test_the_crew_check_writes_the_profile_first_and_is_left_out_where_no_crew_member_can_be_started( make ):
    ports  = make()
    config = arms.build_session_config( arms.ARM_EVERYTHING, PINNED )
    assert ports.session.probe_crew( config ) is None and not os.path.exists( ports.profile )
    ports.session.probes.probe_crew = lambda : "yes" if os.path.exists( ports.profile ) else "no: no profile"
    assert ports.session.probe_crew( config ) == "yes"


def test_the_crew_brief_is_the_full_one_with_the_tool_sentences_said_without_a_tool():
    everything, crew = session.BRIEFS[ arms.ARM_EVERYTHING ], session.BRIEFS[ arms.ARM_CREW ]
    assert crew == everything.replace( session.BRIEF_CHECK, session.BRIEF_CHECK_PLAIN ) and crew != everything
    assert "merge duplicates before you commit" in crew and "put it in each brief you give" in session.BRIEF_CHECK_PLAIN


@pytest.mark.parametrize( "text", [ session.BRIEFS[ arms.ARM_CREW ], session.FINAL_REVIEW_PLAIN ] )
def test_the_crew_arm_is_told_no_tool_name( text ):
    assert not any( word in text for word in arms.TOOL_WORDS ) and "merge" in text


def test_the_crew_arm_is_asked_for_a_final_review_in_the_plain_words( make ):
    assert session.FINAL_REVIEWS == { arms.ARM_CREW : session.FINAL_REVIEW_PLAIN }
    assert session.READY_WORD in session.FINAL_REVIEW_PLAIN


def test_a_crew_run_is_asked_to_review_without_a_tool_at_its_first_all_pass( make ):
    ports  = passing_commit( make, arm=arms.ARM_CREW )
    result = harness.run_one( spec( arms.ARM_CREW ), ports )
    assert result[ "stop" ] == harness.STOP_ALL_PASS and len( events( ports, "before_final_review" ) ) == 1
    texts = [ text for _, _, text in ports.fleet.wakes ]
    assert session.FINAL_REVIEW_PLAIN in texts[ 0 ] and not any( word in text for text in texts for word in arms.TOOL_WORDS )
