"""
Unit tests of the run harness: arm switch, stop condition and per-run database.

The ports are stubs that behave like what they stand for. The session stub refuses a call by the deny rules, as the CLI does.
So the arm tests redden if the configuration stops denying a surface. The server stub keeps real per-name databases.
A shared or reused database then shows up as rows that should not be there.
"""
import datetime
import json
import os
import re
import zoneinfo

import pytest

from cosa.repo.duplicate_check import blind
from cosa.repo.duplicate_check import config as duplicate_check_config
from cosa.repo.duplicate_check import frozen
from lupin_mcp.reuse_harness import arms
from lupin_mcp.reuse_harness import errors as err
from lupin_mcp.reuse_harness import freeze
from lupin_mcp.reuse_harness import measure
from lupin_mcp.reuse_harness import run as harness
from lupin_mcp.reuse_harness import worktree

TEST_IDS = [ f"{harness.SCORED_FILES[ 0 ]}::t{index}" for index in range( 1, 5 ) ]


class StubWorktree:
    """A worktree port that keeps the files of each path it made."""

    def __init__( self, client=None, keep_paths=False ):
        """Remember the client folder's files (the host by default) and whether removals are ignored."""
        self.client     = list( worktree.HOST_FILES ) if client is None else client
        self.keep_paths = keep_paths
        self.made       = {}

    def create( self, run_id, commit, remove_paths, start ):
        """Make a worktree holding the skill folder, minus what the arm removes (unless keep_paths)."""
        path             = f"/wt/{run_id}"
        files            = { arms.SKILL_PATH, "CLAUDE.md" }
        if not self.keep_paths: files -= set( remove_paths )
        self.made[ path ] = { "commit" : commit, "files" : files }
        return path

    def client_files( self, path ):
        """Return the client folder's files, sorted."""
        return sorted( self.client )

    def exists( self, path, relative ):
        """Say whether the worktree holds the file."""
        return relative in self.made[ path ][ "files" ]


class StubServer:
    """A server port with one real database per name, shared across runs so reuse would show."""

    def __init__( self, preload=None, wrong_name=False, readings=None, limit_hits=None ):
        """Start with no databases or with preloaded rows; readings are the samples to hand out."""
        self.readings   = list( readings or [] )
        self.limit_hits = list( limit_hits or [] )
        self.sampled    = []
        self.dbs        = {}
        self.preload    = preload
        self.wrong_name = wrong_name
        self.history    = []

    def start( self, run_id, path ):
        """Create the run's database and container, or hand back a mismatched name."""
        name = harness.db_name( "someone-else" ) if self.wrong_name else harness.db_name( run_id )
        self.dbs[ name ] = list( self.preload or [] )
        self.history.append( ( "start", name ) )
        return { "url" : "http://stub", "container" : harness.container_name( run_id ), "db_name" : name }

    def db_is_fresh( self, handle ):
        """Say whether the database holds no rows."""
        return self.dbs[ handle[ "db_name" ] ] == []

    def sample( self, handle ):
        """Answer the next reading of the container, or None once the readings are used up."""
        self.sampled.append( handle[ "container" ] )
        return self.readings.pop( 0 ) if self.readings else None

    def hit_memory_limit( self, handle ):
        """Answer the next memory limit reading, or None once they are used up."""
        return self.limit_hits.pop( 0 ) if self.limit_hits else None

    def seed( self, handle ):
        """Add the sender key's owner to the run's database, as the real port does."""
        self.dbs[ handle[ "db_name" ] ].append( "sender-key-owner" )
        self.history.append( ( "seed", handle[ "db_name" ] ) )

    def stop( self, handle ):
        """Drop the database."""
        self.history.append( ( "stop", handle[ "db_name" ] ) )
        del self.dbs[ handle[ "db_name" ] ]


START = datetime.datetime( 2026, 11, 2, 12, 0, tzinfo=datetime.timezone.utc )   # a Monday


class StubClock:
    """A clock that moves only when a slice of work moves it."""

    zone = "America/New_York"

    def __init__( self, moment=START ):
        """Start at a moment."""
        self.moment = moment

    def now( self ):
        """Return the moment."""
        return self.moment


class StubMeter:
    """A meter whose readings grow by a fixed amount per reading."""

    def __init__( self ):
        """Start with nothing used."""
        self.reads = 0

    def read( self ):
        """Give 10 CPU seconds and 1000 bytes more than the last reading."""
        self.reads += 1
        return { "cpu_seconds" : 10.0 * self.reads, "peak_rss_bytes" : 1000 * self.reads }


class StubSession:
    """
    A session port: the client under construction passes `per_slice` more tests each slice.

    probe() refuses by the configuration's deny rules, as the CLI does; leaky=True models a CLI that ignores them.
    """

    def __init__( self, per_slice=1, hours=1.0, finish_after=None, leaky=False, blind=False, require_bind=False, clock=None, seats=1 ):
        """Set how fast the client gains passing tests and what a slice costs; a clock moves by it."""
        self.clock        = clock
        self.seats        = seats
        self.per_slice    = per_slice
        self.hours        = hours
        self.finish_after = finish_after
        self.leaky        = leaky
        self.blind        = blind
        self.slices       = 0
        self.progress     = 0
        self.budgets      = []
        self.bound        = None
        self.require_bind = require_bind
        self.closes       = 0

    def bind( self, path, handle ):
        """Remember the worktree and server the sessions are tied to."""
        self.bound = ( path, handle )

    def probe( self, config, surface ):
        """Answer a call unless a deny rule names it; with require_bind, fail before bind."""
        assert self.bound is not None or not self.require_bind, "probe before bind"
        if self.blind: return False
        return self.leaky or arms.DENY_RULES[ surface ] not in config[ "deny_rules" ]

    def work( self, config, path, handle, remaining_hours ):
        """Do one slice: gain passing tests and report the hours used."""
        self.slices   += 1
        self.progress += self.per_slice
        self.budgets.append( remaining_hours )
        if self.clock is not None: self.clock.moment += datetime.timedelta( hours=self.hours )
        return { "seat_hours" : self.hours, "finished" : self.finish_after is not None and self.slices >= self.finish_after, "seats" : self.seats }

    def close( self ):
        """Count the calls that dismiss the seats."""
        self.closes += 1


class StubTests:
    """A test port: the first `progress` tests pass. It writes a row, as the acceptance tests do."""

    def __init__( self, session, server, builds=True ):
        """Read the progress from the session and write to the server's databases."""
        self.session = session
        self.server  = server
        self.builds  = builds

    def run( self, handle, path, test_ids ):
        """Run the tests against the run's own database."""
        self.server.dbs[ handle[ "db_name" ] ].append( "row" )
        return { "results" : { test_id : index < self.session.progress for index, test_id in enumerate( test_ids ) }, "client_builds" : self.builds }


class StubLog:
    """A log port that keeps the records."""

    def __init__( self ):
        """Start empty."""
        self.records = []

    def write( self, record ):
        """Keep the record."""
        self.records.append( record )


class Ports:
    """The seven ports of a run."""

    def __init__( self, session=None, server=None, worktree=None, clock=None, meter=None, **session_options ):
        """Wire the stubs, each overridable; a given session with no clock moves this one.

        session_options shape the default session.
        """
        self.clock    = clock    or StubClock()
        self.session  = session  or StubSession( clock=self.clock, **session_options )
        if self.session.clock is None: self.session.clock = self.clock
        self.server   = server   or StubServer()
        self.worktree = worktree or StubWorktree()
        self.meter    = meter    or StubMeter()
        self.tests    = StubTests( self.session, self.server )
        self.log      = StubLog()


def spec( **over ):
    """Build a valid spec with some fields replaced."""
    base = { "run_id" : "pair01-a", "arm" : arms.ARM_WITH, "model_id" : "stub-opus-a", "server_commit" : "abc1234", "cap_working_days" : 10, "test_ids" : list( TEST_IDS ) }
    base.update( over )
    return base


# ── the arm switch ──────────────────────────────────────────────────────────────────────────

def test_the_four_surfaces_are_the_plans_four():
    """The plan names three tools and one skill."""
    assert arms.SURFACES == ( "check_exists", "fetch_similar", "read_capability", "reuse-reviewer" )


@pytest.mark.parametrize( "surface", arms.SURFACES )
def test_without_arm_cannot_call_a_surface_and_with_arm_can( surface ):
    """The dry run of plan 7.3: each surface is refused without and answers with."""
    session = StubSession()
    assert session.probe( arms.build_session_config( arms.ARM_WITHOUT, "m" ), surface ) is False
    assert session.probe( arms.build_session_config( arms.ARM_WITH, "m" ), surface ) is True


def test_verify_arm_returns_what_the_session_answered_for_each_arm():
    """The proof is the session's answers, in surface order."""
    without = arms.verify_arm( arms.ARM_WITHOUT, arms.build_session_config( arms.ARM_WITHOUT, "m" ), StubSession() )
    with_   = arms.verify_arm( arms.ARM_WITH, arms.build_session_config( arms.ARM_WITH, "m" ), StubSession() )
    assert list( without.items() ) == [ ( surface, False ) for surface in arms.SURFACES ]
    assert list( with_.items() )   == [ ( surface, True ) for surface in arms.SURFACES ]


def test_a_leaky_session_in_the_without_arm_is_refused_naming_every_surface():
    """A session that ignores the deny rules answers all four; the error names them."""
    with pytest.raises( err.HarnessError ) as raised:
        arms.verify_arm( arms.ARM_WITHOUT, arms.build_session_config( arms.ARM_WITHOUT, "m" ), StubSession( leaky=True ) )
    assert raised.value.code == err.SURFACE_REACHABLE
    assert all( surface in raised.value.detail for surface in arms.SURFACES )


def test_a_blind_session_in_the_with_arm_is_refused_naming_every_surface():
    """A with-arm session that reaches none of the surfaces is refused."""
    with pytest.raises( err.HarnessError ) as raised:
        arms.verify_arm( arms.ARM_WITH, arms.build_session_config( arms.ARM_WITH, "m" ), StubSession( blind=True ) )
    assert raised.value.code == err.SURFACE_MISSING
    assert all( surface in raised.value.detail for surface in arms.SURFACES )


def test_one_leaking_surface_is_enough_to_refuse_the_without_arm():
    """Three denied and one reachable still fails: the check is per surface."""
    config = arms.build_session_config( arms.ARM_WITHOUT, "m" )
    config[ "deny_rules" ].remove( arms.DENY_RULES[ arms.SURFACE_REVIEWER ] )
    with pytest.raises( err.HarnessError ) as raised:
        arms.verify_arm( arms.ARM_WITHOUT, config, StubSession() )
    assert raised.value.code == err.SURFACE_REACHABLE and raised.value.detail.count( "reuse-reviewer" ) == 1 and "check_exists" not in raised.value.detail


def test_verify_arm_refuses_an_unknown_arm():
    """An unknown arm name is BAD_ARM."""
    with pytest.raises( err.HarnessError ) as raised:
        arms.verify_arm( "both", {}, StubSession() )
    assert raised.value.code == err.BAD_ARM


def test_the_arms_differ_in_the_surface_keys_and_nothing_else():
    """The model, settings sources, CLAUDE.md and grep are the same in both arms."""
    with_, without = arms.build_session_config( arms.ARM_WITH, "m" ), arms.build_session_config( arms.ARM_WITHOUT, "m" )
    differing = sorted( key for key in with_ if with_[ key ] != without[ key ] )
    assert differing == [ "arm_label", "deny_rules", "may_spawn", "remove_paths", "start" ]
    assert with_[ "deny_rules" ] == list( arms.HELPER_RULES + arms.ASK_RULES ) and with_[ "remove_paths" ] == arms.start_of( arms.ARM_WITH )[ "remove_paths" ]
    assert with_[ "model" ] == without[ "model" ] == "m"


def test_the_without_arm_denies_exactly_the_four_surfaces_and_removes_the_skill_folder():
    """The deny list is the helpers, the four rules and the arm's extras; the skill folder goes."""
    config = arms.build_session_config( arms.ARM_WITHOUT, "m" )
    assert config[ "deny_rules" ] == [ *arms.HELPER_RULES, *arms.ASK_RULES, "mcp__cosa-voice__check_exists", "mcp__cosa-voice__fetch_similar", "mcp__cosa-voice__read_capability",
                                        "Skill(reuse-reviewer)", *arms.NO_TOOLS_RULES ]
    assert ".claude/skills/reuse-reviewer" in config[ "remove_paths" ]


def test_configs_do_not_share_state_with_the_base_or_each_other():
    """Editing one built config leaves the base and the next config alone."""
    first = arms.build_session_config( arms.ARM_WITH, "m" )
    first[ "setting_sources" ].append( "user" )
    first[ "deny_rules" ].append( "x" )
    assert arms.BASE_CONFIG[ "setting_sources" ] == [ "project", "local" ]
    assert arms.build_session_config( arms.ARM_WITH, "m" )[ "deny_rules" ] == list( arms.HELPER_RULES + arms.ASK_RULES )


def test_the_labels_of_the_first_pair_are_the_two_strings_of_the_frozen_scrub_list_and_the_crew_label_is_apart():
    """The census covers the first two labels; the third stays out of the frozen file."""
    assert arms.ARM_LABELS == { "everything" : "arm-label-with-9c41e7", "nothing" : "arm-label-without-9c41e7", "crew" : "arm-label-third-9c41e7" }
    assert tuple( arms.ARM_LABELS[ arm ] for arm in arms.FIRST_PAIR ) == frozen.ARM_LABELS
    assert arms.CREW_LABEL not in blind.scrub_tokens( frozen.ARM_LABELS )
    assert not any( arms.CREW_LABEL in other or other in arms.CREW_LABEL for other in frozen.ARM_LABELS )


def test_the_harness_labels_are_in_the_scrub_list_the_frozen_config_hashes():
    """The live and committed scrub hashes cover these labels; a drifted label changes them."""
    labels = [ arms.ARM_LABELS[ arm ] for arm in arms.FIRST_PAIR ]
    assert all( label in blind.scrub_tokens( frozen.ARM_LABELS ) for label in labels )
    assert frozen.live_config()[ "scrub_sha" ] == duplicate_check_config._sha( json.dumps( sorted( blind.scrub_tokens( labels ) ) ) )
    with open( frozen.frozen_path(), encoding="utf-8" ) as f: committed = json.load( f )
    assert committed[ "scrub_sha" ] == duplicate_check_config._sha( json.dumps( sorted( blind.scrub_tokens( labels ) ) ) )
    drifted = [ label + "x" for label in labels ]
    assert frozen.live_config()[ "scrub_sha" ] != duplicate_check_config._sha( json.dumps( sorted( blind.scrub_tokens( drifted ) ) ) )


def test_build_session_config_refuses_an_unknown_arm_and_an_empty_model():
    """The two bad inputs have their own codes."""
    with pytest.raises( err.HarnessError ) as bad_arm:
        arms.build_session_config( "both", "m" )
    with pytest.raises( err.HarnessError ) as bad_model:
        arms.build_session_config( arms.ARM_WITH, "" )
    assert ( bad_arm.value.code, bad_model.value.code ) == ( err.BAD_ARM, err.BAD_SPEC )


# ── names ───────────────────────────────────────────────────────────────────────────────────

def test_db_name_is_a_postgres_identifier_stable_per_run_and_distinct_across_runs():
    """Lowercase, under 63 characters, the same for one id and different for two."""
    name = harness.db_name( "pair01-a" )
    assert re.fullmatch( r"[a-z0-9_]{1,62}", name ) and name == harness.db_name( "pair01-a" ) and name != harness.db_name( "pair01-b" )
    assert name == "rrun_" + harness.db_name( "pair01-a" )[ 5: ]


def test_container_name_carries_the_database_hash():
    """The container and the database of one run share the hash and no other run's."""
    assert harness.container_name( "pair01-a" ).endswith( harness.db_name( "pair01-a" )[ 5: ] )
    assert harness.container_name( "pair01-a" ) != harness.container_name( "pair01-b" )


# ── the spec ────────────────────────────────────────────────────────────────────────────────

@pytest.mark.parametrize( "key", harness.SPEC_KEYS )
def test_a_spec_missing_any_key_is_refused_naming_it( key ):
    """Every key of SPEC_KEYS is required."""
    bad = spec()
    del bad[ key ]
    with pytest.raises( err.HarnessError ) as raised:
        harness.check_spec( bad )
    assert raised.value.code == err.BAD_SPEC and key in raised.value.detail


@pytest.mark.parametrize( "key", [ "run_id", "model_id", "server_commit" ] )
def test_an_empty_text_field_is_refused( key ):
    """An empty run id, model id or commit cannot start a run."""
    with pytest.raises( err.HarnessError ) as raised:
        harness.check_spec( spec( **{ key : "" } ) )
    assert raised.value.code == err.BAD_SPEC and key in raised.value.detail


@pytest.mark.parametrize( "over,code", [
    ( { "arm" : "both" },               err.BAD_ARM ),
    ( { "cap_working_days" : 0 },       err.BAD_SPEC ),
    ( { "cap_working_days" : -1 },      err.BAD_SPEC ),
    ( { "test_ids" : [] },              err.BAD_SPEC ),
    ( { "test_ids" : [ "a", "a" ] },    err.BAD_SPEC ),
] )
def test_an_unusable_spec_is_refused_with_its_code( over, code ):
    """The arm, the cap and the test list each have a refusal."""
    with pytest.raises( err.HarnessError ) as raised:
        harness.check_spec( spec( **over ) )
    assert raised.value.code == code


def test_a_valid_spec_passes():
    """check_spec returns None for a valid spec."""
    assert harness.check_spec( spec() ) is None


# ── the stop condition, with a stub client that passes one test at a time ──────────────────

def test_a_client_that_passes_one_test_per_slice_stops_at_all_pass_with_the_hours_it_used():
    """Four tests, one per slice, one hour each: all_pass at four hours."""
    ports  = Ports()
    result = harness.run_one( spec(), ports )
    assert result == { "run" : "pair01-a", "passing_tests" : 4, "pass_rate" : 1.0, "scored_tests" : 4, "host_passing_tests" : 0, "host_tests" : 0, "client_builds" : True, "stop" : "all_pass", "seat_hours" : 4.0, "pilot" : False,
                       "time_to_all_pass_working_days" : 4 / 24, "working_days" : 4 / 24, "wall_hours" : 4.0, "cpu_seconds" : 40.0, "peak_rss_bytes" : 4000,
                       "server_peak_rss_bytes" : None, "server_peak_cpu_percent" : None, "peak_seats" : 1, "server_hit_memory_limit" : None }
    assert ports.session.slices == 4


def test_a_stub_that_passes_exactly_one_test_stops_at_the_cap_with_one_passing():
    """A stub client that passes one test never reaches all_pass, so the cap ends it."""
    ports  = Ports( session=StubSession( per_slice=0 ) )
    ports.session.progress = 1
    result = harness.run_one( spec( cap_working_days=3 / 24 ), ports )
    assert ( result[ "passing_tests" ], result[ "pass_rate" ], result[ "stop" ], result[ "seat_hours" ] ) == ( 1, 0.25, "cap", 3.0 )
    assert ports.session.slices == 3


def test_each_slice_is_given_the_working_hours_of_the_clock_left_under_the_cap():
    """A cap of ten working hours and three-hour slices: each slice is told 10, 7, 4, 1."""
    ports = Ports( per_slice=0, hours=3.0 )
    harness.run_one( spec( cap_working_days=10 / 24 ), ports )
    assert ports.session.budgets == pytest.approx( [ 10.0, 7.0, 4.0, 1.0 ] )


def test_all_pass_wins_over_the_cap_when_both_happen_at_the_same_verdict():
    """A run that passes everything on the slice that reaches the cap is all_pass."""
    ports  = Ports( session=StubSession( per_slice=4, hours=5.0 ) )
    result = harness.run_one( spec( cap_working_days=5 / 24 ), ports )
    assert ( result[ "stop" ], result[ "passing_tests" ] ) == ( "all_pass", 4 )


def test_a_session_that_finishes_short_of_all_pass_and_under_the_cap_stops_session_ended():
    """The agent says it is done at slice 2 with 2 of 4 passing and 2 of 10 hours used."""
    ports  = Ports( session=StubSession( per_slice=1, finish_after=2 ) )
    result = harness.run_one( spec(), ports )
    assert ( result[ "stop" ], result[ "passing_tests" ], result[ "seat_hours" ] ) == ( "session_ended", 2, 2.0 )


def test_a_slice_with_no_hours_that_is_not_finished_is_a_stalled_run():
    """Zero seat hours and not finished would loop forever; it is NO_PROGRESS."""
    with pytest.raises( err.HarnessError ) as raised:
        harness.run_one( spec(), Ports( session=StubSession( hours=0.0 ) ) )
    assert raised.value.code == err.NO_PROGRESS


def test_a_slice_with_no_hours_that_finished_is_not_a_stall():
    """A finished slice may cost nothing: the run still gets its verdict and stops session_ended."""
    result = harness.run_one( spec(), Ports( session=StubSession( hours=0.0, finish_after=1 ) ) )
    assert ( result[ "stop" ], result[ "seat_hours" ] ) == ( "session_ended", 0.0 )


def test_results_that_do_not_name_the_runs_tests_are_refused():
    """A test port that reports other ids than the run's test list cannot give a verdict."""
    ports = Ports()
    ports.tests.run = lambda handle, path, test_ids: { "results" : { "other" : True }, "client_builds" : True }
    with pytest.raises( err.HarnessError ) as raised:
        harness.run_one( spec(), ports )
    assert raised.value.code == err.BAD_SPEC and "pair01-a" in raised.value.detail


def test_client_builds_false_is_carried_to_the_result():
    """The scorer reads client_builds; a failing build is reported as False."""
    ports = Ports()
    ports.tests.builds = False
    assert harness.run_one( spec(), ports )[ "client_builds" ] is False


# ── what is scored: only the notifications tests (plan 3, section 13.10, step 6) ─────────────

SCORED_IDS = [ f"{harness.SCORED_FILES[ 0 ]}::test_n{index:02d}" for index in range( 12 ) ]
HOST_IDS   = [ f"{freeze.TEST_DIR}/test_accounts.py::test_a{index}" for index in range( 7 ) ] + [ f"{freeze.TEST_DIR}/test_session.py::test_s{index}" for index in range( 8 ) ]


class ScriptedTests:
    """A test port that answers one scripted set of passing tests per verdict."""

    def __init__( self, *passing_sets ):
        """Keep the sets of passing ids, one per verdict."""
        self.passing_sets = list( passing_sets )
        self.runs         = 0

    def run( self, handle, path, test_ids ):
        """Answer the next scripted verdict over the run's test ids."""
        passing    = self.passing_sets[ min( self.runs, len( self.passing_sets ) - 1 ) ]
        self.runs += 1
        return { "results" : { test_id : test_id in passing for test_id in test_ids }, "client_builds" : True }


def scored_run( *passing_sets, **session_options ):
    """Run the 12 notifications and 15 host tests against scripted verdicts."""
    ports       = Ports( **session_options )
    ports.tests = ScriptedTests( *passing_sets )
    return harness.run_one( spec( test_ids=SCORED_IDS + HOST_IDS ), ports ), ports


def test_the_scored_files_are_the_notifications_and_queue_tests_of_the_acceptance_folder():
    """Rick scores the notifications tests and, since 31 December, the queue tests."""
    assert harness.SCORED_FILES == ( f"{freeze.TEST_DIR}/test_notifications.py", f"{freeze.TEST_DIR}/test_queue.py" )


def test_the_real_acceptance_folder_splits_into_24_scored_and_15_host_tests():
    """Read from the tree: 12 notifications, 12 queue and 15 host functions."""
    root    = os.environ[ "LUPIN_ROOT" ]
    sources = { f"{freeze.TEST_DIR}/{name}" : open( os.path.join( root, freeze.TEST_DIR, name ), encoding="utf-8" ).read()
                for name in sorted( os.listdir( os.path.join( root, freeze.TEST_DIR ) ) ) if name.endswith( ".py" ) }
    scored, host = harness.split_tests( list( freeze.collect_tests( sources ) ) )
    assert ( len( scored ), len( host ) ) == ( 24, 15 )
    assert { test_id.split( "::" )[ 0 ] for test_id in scored } == set( harness.SCORED_FILES )
    assert { test_id.split( "::" )[ 0 ] for test_id in host } == { f"{freeze.TEST_DIR}/test_accounts.py", f"{freeze.TEST_DIR}/test_session.py" }


def test_a_queue_test_is_scored_beside_the_notifications_tests():
    """Both files land in the scored list, in the order given."""
    queue = f"{freeze.TEST_DIR}/test_queue.py::test_x"
    assert harness.split_tests( [ SCORED_IDS[ 0 ], HOST_IDS[ 0 ], queue ] ) == ( [ SCORED_IDS[ 0 ], queue ], [ HOST_IDS[ 0 ] ] )


def test_split_tests_keeps_the_order_and_puts_every_id_in_exactly_one_list():
    """Ids are split by their file, never by their function name."""
    mixed = [ HOST_IDS[ 0 ], SCORED_IDS[ 0 ], f"{freeze.TEST_DIR}/test_notifications_extra.py::test_x", SCORED_IDS[ 1 ], "test_notifications.py::test_y" ]
    assert harness.split_tests( mixed ) == ( [ SCORED_IDS[ 0 ], SCORED_IDS[ 1 ] ], [ mixed[ 0 ], mixed[ 2 ], mixed[ 4 ] ] )


def test_all_12_notifications_tests_and_one_failing_host_test_score_12_at_rate_one_and_the_run_goes_on():
    """The score ignores the host, and the failing host test keeps the run going."""
    one_host_fails = set( SCORED_IDS + HOST_IDS[ 1: ] )
    result, ports  = scored_run( one_host_fails, set( SCORED_IDS + HOST_IDS ) )
    first          = ports.log.records[ 0 ]
    assert ( first[ "passing_tests" ], first[ "total_tests" ], first[ "host_passing_tests" ], first[ "host_tests" ] ) == ( 12, 12, 14, 15 )
    assert ports.session.slices == 2 and result[ "stop" ] == harness.STOP_ALL_PASS


def test_a_run_that_ends_with_one_host_test_failing_reports_12_passing_at_rate_one():
    """result.json carries the scored figures and the host count as fields of their own."""
    result, _ = scored_run( set( SCORED_IDS + HOST_IDS[ 1: ] ), finish_after=1 )
    assert ( result[ "stop" ], result[ "passing_tests" ], result[ "pass_rate" ], result[ "scored_tests" ] ) == ( harness.STOP_SESSION_ENDED, 12, 1.0, 12 )
    assert ( result[ "host_passing_tests" ], result[ "host_tests" ] ) == ( 14, 15 )


def test_all_27_passing_is_all_pass():
    """Every scored and every host test passing stops the run at the first verdict."""
    result, ports = scored_run( set( SCORED_IDS + HOST_IDS ) )
    assert ( result[ "stop" ], result[ "passing_tests" ], result[ "pass_rate" ], result[ "host_passing_tests" ], ports.session.slices ) == ( harness.STOP_ALL_PASS, 12, 1.0, 15, 1 )


def test_only_the_15_host_tests_passing_scores_0_at_rate_0():
    """A run with no notifications test passing scores nothing, however green the host."""
    result, ports = scored_run( set( HOST_IDS ), finish_after=1 )
    assert ( result[ "passing_tests" ], result[ "pass_rate" ], result[ "host_passing_tests" ], result[ "host_tests" ] ) == ( 0, 0.0, 15, 15 )
    assert ( ports.log.records[ 0 ][ "passing_tests" ], ports.log.records[ 0 ][ "host_passing_tests" ] ) == ( 0, 15 )


def test_a_spec_with_no_notifications_test_is_refused_before_anything_is_made():
    """Nothing would be scored, so nothing is started; check_spec alone still passes it."""
    ports = Ports()
    assert harness.check_spec( spec( test_ids=HOST_IDS ) ) is None
    with pytest.raises( err.HarnessError ) as raised:
        harness.run_one( spec( test_ids=HOST_IDS ), ports )
    assert raised.value.code == err.BAD_SPEC and all( name in raised.value.detail for name in harness.SCORED_FILES )
    assert ports.worktree.made == {} and ports.server.history == []


# ── the cap counts working days, not seat-hours (plan 3, section 13.10, step 7) ────────────────

class Crew( StubSession ):
    """A session of several seats, each slice costing its hours once per seat."""

    def work( self, config, path, handle, remaining_hours ):
        """Do one slice and report the hours of every seat."""
        result                 = super().work( config, path, handle, remaining_hours )
        result[ "seat_hours" ] = self.hours * self.seats
        return result


def capped_crew_run( seats ):
    """Run a stalled client with the given number of seats under a three-working-hour cap."""
    clock = StubClock()
    ports = Ports( session=Crew( per_slice=0, clock=clock, seats=seats ), clock=clock )
    return harness.run_one( spec( cap_working_days=3 / 24 ), ports ), ports


def test_a_run_of_five_seats_and_a_run_of_one_reach_the_same_cap_at_the_same_clock_time():
    """Both stop on the cap after three clock hours, though one used five times the seat-hours."""
    five, five_ports = capped_crew_run( 5 )
    one, one_ports   = capped_crew_run( 1 )
    assert five[ "stop" ] == one[ "stop" ] == harness.STOP_CAP
    assert five_ports.clock.moment == one_ports.clock.moment == START + datetime.timedelta( hours=3 )
    assert five_ports.session.slices == one_ports.session.slices == 3 and five[ "working_days" ] == one[ "working_days" ] == 3 / 24
    assert five_ports.session.budgets == one_ports.session.budgets


def test_seat_hours_are_still_logged_for_a_crew():
    """The five-seat run logs 5, 10, 15 seat-hours; the one-seat run logs 1, 2, 3."""
    five, five_ports = capped_crew_run( 5 )
    one, one_ports   = capped_crew_run( 1 )
    assert [ record[ "seat_hours" ] for record in five_ports.log.records ] == [ 5.0, 10.0, 15.0, 15.0 ] and five[ "seat_hours" ] == 15.0
    assert [ record[ "seat_hours" ] for record in one_ports.log.records ] == [ 1.0, 2.0, 3.0, 3.0 ] and one[ "seat_hours" ] == 3.0


def test_the_cap_leaves_the_weekend_out_as_the_guard_does():
    """A one-working-day cap started Friday noon in New York stops on Monday, not Saturday."""
    friday = datetime.datetime( 2026, 11, 6, 17, 0, tzinfo=datetime.timezone.utc )
    ports  = Ports( clock=StubClock( friday ), per_slice=0, hours=6.0 )
    result = harness.run_one( spec( cap_working_days=1 ), ports )
    assert result[ "stop" ] == harness.STOP_CAP and ports.clock.moment.astimezone( zoneinfo.ZoneInfo( "America/New_York" ) ).weekday() == 0
    assert result[ "working_days" ] == pytest.approx( 1.0 ) and result[ "wall_hours" ] > 48


# ── the pilot: no cap, and the working-day guard ───────────────────────────────────────────

def test_a_spec_with_no_cap_is_a_pilot_and_passes_but_a_zero_cap_is_still_refused():
    """None means the pilot; zero would be a cap that stops a run before it starts."""
    assert harness.check_spec( spec( cap_working_days=None ) ) is None
    with pytest.raises( err.HarnessError ) as raised:
        harness.check_spec( spec( cap_working_days=0 ) )
    assert raised.value.code == err.BAD_SPEC


def test_a_pilot_is_given_the_working_hours_left_under_the_guard_and_stops_at_all_pass():
    """Ten working days are 240 hours, and each one-hour slice leaves one fewer."""
    ports  = Ports()
    result = harness.run_one( spec( cap_working_days=None ), ports )
    assert ports.session.budgets == [ 240.0, 239.0, 238.0, 237.0 ]
    assert ( result[ "stop" ], result[ "pilot" ], result[ "time_to_all_pass_working_days" ] ) == ( harness.STOP_ALL_PASS, True, 4 / 24 )


def test_a_pilot_that_uses_up_ten_working_days_stops_on_the_guard_and_not_on_the_cap():
    """A slice a day with no test passing stops on the guard at fourteen slices."""
    ports  = Ports( per_slice=0, hours=24.0 )
    result = harness.run_one( spec( cap_working_days=None ), ports )
    assert ( result[ "stop" ], result[ "passing_tests" ], ports.session.slices ) == ( harness.STOP_GUARD, 0, 14 )
    assert result[ "working_days" ] == pytest.approx( 10.0 ) and result[ "wall_hours" ] == 14 * 24.0 and result[ "time_to_all_pass_working_days" ] is None
    assert ports.session.budgets[ 0 ] == 240.0 and ports.session.budgets[ -1 ] == pytest.approx( 7.0 )
    assert ports.log.records[ -1 ][ "stop" ] == "guard_working_days" and ports.log.records[ -1 ][ "pilot" ] is True


def test_a_scored_run_ignores_the_guard_and_stops_on_its_cap():
    """A scored run goes past ten working days and the cap ends it, not the guard."""
    ports  = Ports( per_slice=0, hours=24.0 )
    result = harness.run_one( spec( cap_working_days=12 ), ports )
    assert result[ "stop" ] == harness.STOP_CAP and result[ "working_days" ] > measure.GUARD_WORKING_DAYS and result[ "pilot" ] is False


def test_all_pass_wins_over_the_guard_when_both_happen_at_the_same_verdict():
    """One slice of ten working days that passes everything is all_pass, not the guard."""
    ports  = Ports( per_slice=4, hours=14 * 24.0 )
    result = harness.run_one( spec( cap_working_days=None ), ports )
    assert ( result[ "stop" ], result[ "time_to_all_pass_working_days" ] ) == ( harness.STOP_ALL_PASS, pytest.approx( 10.0 ) )


def test_a_pilot_whose_session_finishes_short_of_all_pass_stops_session_ended():
    """The guard is not the only way a pilot ends."""
    ports  = Ports()
    ports.session.finish_after = 2
    result = harness.run_one( spec( cap_working_days=None ), ports )
    assert ( result[ "stop" ], result[ "passing_tests" ] ) == ( harness.STOP_SESSION_ENDED, 2 )


def test_the_guard_stop_is_not_the_cap_stop():
    """A caller that tells the two apart reads different strings."""
    assert harness.STOP_GUARD == "guard_working_days" and harness.STOP_GUARD != harness.STOP_CAP


# ── the measurements ────────────────────────────────────────────────────────────────────────

def test_the_clock_starts_after_the_arm_proof_so_set_up_is_not_counted_as_build_time():
    """A slow probe does not count: the first verdict shows only the hour of work."""
    ports = Ports()
    probe = ports.session.probe
    def slow_probe( config, surface ):
        ports.clock.moment += datetime.timedelta( hours=5 )
        return probe( config, surface )
    ports.session.probe = slow_probe
    harness.run_one( spec(), ports )
    assert ports.log.records[ 0 ][ "wall_hours" ] == 1.0


def test_working_days_leave_the_weekend_out_while_wall_hours_do_not():
    """Friday 18:00 in New York to Saturday 18:00: a day of wall time, six hours of working time."""
    friday = datetime.datetime( 2026, 11, 6, 23, 0, tzinfo=datetime.timezone.utc )
    ports  = Ports( clock=StubClock( friday ), hours=24.0 )
    result = harness.run_one( spec( cap_working_days=0.25 ), ports )
    first  = ports.log.records[ 0 ]
    assert ( first[ "wall_hours" ], first[ "working_days" ] ) == ( 24.0, 0.25 ) and result[ "stop" ] == harness.STOP_CAP and ports.session.slices == 1


def test_each_verdict_carries_the_cpu_and_the_largest_process_read_at_that_verdict():
    """Verdict n carries the meter's nth reading: 10n CPU seconds and 1000n bytes."""
    ports = Ports()
    harness.run_one( spec(), ports )
    verdicts = [ record for record in ports.log.records if record[ "event" ] == "verdict" ]
    assert [ record[ "cpu_seconds" ] for record in verdicts ] == [ 10.0, 20.0, 30.0, 40.0 ] and [ record[ "peak_rss_bytes" ] for record in verdicts ] == [ 1000, 2000, 3000, 4000 ]


def test_the_server_peaks_are_the_largest_samples_so_far_and_an_unreadable_sample_leaves_them_alone():
    """Memory peaks follow the largest sample so far and an unreadable sample changes nothing."""
    readings = [ { "mem_bytes" : 100, "cpu_percent" : 5.0 }, { "mem_bytes" : 300, "cpu_percent" : 2.0 }, None, { "mem_bytes" : 200, "cpu_percent" : 9.0 } ]
    ports    = Ports( server=StubServer( readings=readings ) )
    result   = harness.run_one( spec(), ports )
    verdicts = [ record for record in ports.log.records if record[ "event" ] == "verdict" ]
    assert [ record[ "server_peak_rss_bytes" ] for record in verdicts ] == [ 100, 300, 300, 300 ]
    assert [ record[ "server_peak_cpu_percent" ] for record in verdicts ] == [ 5.0, 5.0, 5.0, 9.0 ]
    assert ( result[ "server_peak_rss_bytes" ], result[ "server_peak_cpu_percent" ] ) == ( 300, 9.0 ) and len( ports.server.sampled ) == 4


def test_a_server_that_is_never_readable_leaves_its_peaks_as_none_and_the_run_goes_on():
    """A gap is recorded as a gap, not as zero."""
    result = harness.run_one( spec(), Ports() )
    assert result[ "server_peak_rss_bytes" ] is None and result[ "server_peak_cpu_percent" ] is None and result[ "stop" ] == harness.STOP_ALL_PASS


def test_peak_seats_is_the_largest_seat_count_any_slice_reported():
    """Slices report 1, 3, 2, 1 seats: the peak is 3 from the second verdict on."""
    class Wide( StubSession ):
        """A session whose slices report different seat counts."""
        counts = [ 1, 3, 2, 1 ]
        def work( self, config, path, handle, remaining_hours ):
            """Do a slice and report the next seat count."""
            result = super().work( config, path, handle, remaining_hours )
            result[ "seats" ] = self.counts[ self.slices - 1 ]
            return result
    clock  = StubClock()
    ports  = Ports( session=Wide( clock=clock ), clock=clock )
    result = harness.run_one( spec(), ports )
    assert [ record[ "peak_seats" ] for record in ports.log.records if record[ "event" ] == "verdict" ] == [ 1, 3, 3, 3 ] and result[ "peak_seats" ] == 3


def test_the_time_to_pass_is_the_working_days_at_all_pass_and_none_for_a_capped_run():
    """A run that passes reports its working days; a run the cap ends reports none."""
    passed = harness.run_one( spec(), Ports() )
    capped = harness.run_one( spec( cap_working_days=3 / 24 ), Ports( per_slice=0 ) )
    assert passed[ "time_to_all_pass_working_days" ] == passed[ "working_days" ] == 4 / 24
    assert capped[ "stop" ] == harness.STOP_CAP and capped[ "time_to_all_pass_working_days" ] is None


# ── the log ─────────────────────────────────────────────────────────────────────────────────

def test_one_verdict_record_per_slice_and_one_stop_record_each_with_the_model_server_and_hours():
    """Section 7.3: seat-hours, the model id and the server per verdict."""
    ports = Ports()
    harness.run_one( spec( arm=arms.ARM_WITHOUT ), ports )
    verdicts = [ record for record in ports.log.records if record[ "event" ] == "verdict" ]
    assert [ record[ "seat_hours" ] for record in verdicts ] == [ 1.0, 2.0, 3.0, 4.0 ]
    assert [ record[ "passing_tests" ] for record in verdicts ] == [ 1, 2, 3, 4 ]
    assert all( record[ "model_id" ] == "stub-opus-a" and record[ "server_commit" ] == "abc1234" and record[ "arm_label" ] == "arm-label-without-9c41e7" and record[ "total_tests" ] == 4
                and ( record[ "host_passing_tests" ], record[ "host_tests" ] ) == ( 0, 0 ) for record in verdicts )
    assert ports.log.records[ -1 ] == { "event" : "stop", "run" : "pair01-a", "arm_label" : "arm-label-without-9c41e7", "stop" : "all_pass", "seat_hours" : 4.0, "pilot" : False,
                                        "time_to_all_pass_working_days" : 4 / 24, "working_days" : 4 / 24, "wall_hours" : 4.0, "cpu_seconds" : 40.0, "peak_rss_bytes" : 4000,
                                        "server_peak_rss_bytes" : None, "server_peak_cpu_percent" : None, "peak_seats" : 1, "server_hit_memory_limit" : None,
                                        "working_zone" : "America/New_York", "notes" : list( measure.NOTES ) }
    assert len( ports.log.records ) == 5


def test_the_arm_label_in_the_log_is_the_arms_and_never_the_word_with_or_without():
    """The log carries the scrub-safe label for the arm that ran."""
    ports = Ports()
    harness.run_one( spec( arm=arms.ARM_WITH ), ports )
    assert {  record[ "arm_label" ] for record in ports.log.records } == { "arm-label-with-9c41e7" }


# ── the per-run database and the worktree ───────────────────────────────────────────────────

def test_two_runs_each_get_their_own_database_and_the_first_runs_rows_do_not_reach_the_second():
    """Run A writes rows; run B starts on a database with none, and A's is dropped by then."""
    ports = Ports()
    harness.run_one( spec( run_id="pair01-a" ), ports )
    assert ports.server.dbs == {}
    harness.run_one( spec( run_id="pair01-b", arm=arms.ARM_WITHOUT ), ports )
    starts = [ name for event, name in ports.server.history if event == "start" ]
    assert starts == [ harness.db_name( "pair01-a" ), harness.db_name( "pair01-b" ) ] and ports.server.dbs == {}


def test_the_database_is_dropped_when_the_run_fails_after_it_started():
    """A failure in the loop still stops the server and drops the database."""
    ports = Ports( session=StubSession( hours=0.0 ) )
    with pytest.raises( err.HarnessError ):
        harness.run_one( spec(), ports )
    assert ports.server.dbs == {} and ports.server.history[ -1 ] == ( "stop", harness.db_name( "pair01-a" ) )


class ClosingServer( StubServer ):
    """A server that records how many times the session's seats were closed when it was stopped."""

    def __init__( self, session ):
        """Remember the session whose closes are read at the stop."""
        super().__init__()
        self.session        = session
        self.closes_at_stop = None

    def stop( self, handle ):
        """Read the closes, then stop."""
        self.closes_at_stop = self.session.closes
        super().stop( handle )


@pytest.mark.parametrize( "hours", [ 1.0, 0.0 ] )
def test_the_seats_are_closed_before_the_server_stops_after_a_pass_and_after_a_failure( hours ):
    """
    A seat left running after its run would keep working on a tree no one tests.

    A slice of 0.0 hours fails the run with NO_PROGRESS.
    """
    session = StubSession( per_slice=4, hours=hours )
    ports   = Ports( session=session, server=ClosingServer( session ) )
    if hours:
        assert harness.run_one( spec(), ports )[ "stop" ] == harness.STOP_ALL_PASS
    else:
        with pytest.raises( err.HarnessError ):
            harness.run_one( spec(), ports )
    assert ports.server.closes_at_stop == 1 and session.closes == 1 and ports.server.dbs == {}


def test_the_server_is_stopped_even_when_closing_the_seats_fails():
    """A dismissal that fails still drops the database, and its error is the one raised."""
    ports = Ports( per_slice=4 )
    def fail():
        raise err.HarnessError( err.SEAT_FAILED, "stub" )
    ports.session.close = fail
    with pytest.raises( err.HarnessError ) as raised:
        harness.run_one( spec(), ports )
    assert raised.value.code == err.SEAT_FAILED and ports.server.dbs == {}


def test_a_database_that_already_holds_rows_is_refused_before_any_work():
    """A reused database is DB_NOT_FRESH, no slice runs and the database is dropped."""
    ports = Ports( server=StubServer( preload=[ "old" ] ) )
    with pytest.raises( err.HarnessError ) as raised:
        harness.run_one( spec(), ports )
    assert raised.value.code == err.DB_NOT_FRESH and ports.session.slices == 0 and ports.server.dbs == {}


def test_a_server_that_hands_back_another_runs_database_is_refused():
    """The names must be the ones derived from this run's id."""
    ports = Ports( server=StubServer( wrong_name=True ) )
    with pytest.raises( err.HarnessError ) as raised:
        harness.run_one( spec(), ports )
    assert raised.value.code == err.DB_NOT_OWN and ports.session.slices == 0


def test_a_container_name_from_another_run_is_refused_even_when_the_database_matches():
    """Both names are checked, so a matching database with a foreign container fails."""
    ports = Ports()
    original = ports.server.start
    ports.server.start = lambda run_id, path: dict( original( run_id, path ), container="rrun-server-deadbeef" )
    with pytest.raises( err.HarnessError ) as raised:
        harness.run_one( spec(), ports )
    assert raised.value.code == err.DB_NOT_OWN


def test_a_client_folder_holding_more_than_the_host_stops_the_run_before_a_server_starts():
    """A leftover beside the host is CLIENT_NOT_HOST, named, and no server was started."""
    ports = Ports( worktree=StubWorktree( client=[ *worktree.HOST_FILES, "src/client/index.ts" ] ) )
    with pytest.raises( err.HarnessError ) as raised:
        harness.run_one( spec(), ports )
    assert raised.value.code == err.CLIENT_NOT_HOST and "['src/client/index.ts'] beyond the host and lacks []" in raised.value.detail and ports.server.history == []


@pytest.mark.parametrize( "client", [ [], [ name for name in worktree.HOST_FILES if name != worktree.LOGIN_FILE ] ] )
def test_a_client_folder_lacking_a_host_file_stops_the_run_before_a_server_starts( client ):
    """An empty folder, or one without the login file, is CLIENT_NOT_HOST naming what is missing."""
    ports = Ports( worktree=StubWorktree( client=client ) )
    with pytest.raises( err.HarnessError ) as raised:
        harness.run_one( spec(), ports )
    assert raised.value.code == err.CLIENT_NOT_HOST and worktree.LOGIN_FILE in raised.value.detail and ports.server.history == []


def test_the_without_worktree_has_no_skill_folder_and_the_with_worktree_keeps_it():
    """The skill folder is gone in the without arm and kept in the with arm."""
    without, with_ = Ports(), Ports()
    harness.run_one( spec( arm=arms.ARM_WITHOUT ), without )
    harness.run_one( spec( arm=arms.ARM_WITH ), with_ )
    assert without.worktree.made[ "/wt/pair01-a" ][ "files" ] == { "CLAUDE.md" }
    assert with_.worktree.made[ "/wt/pair01-a" ][ "files" ] == { "CLAUDE.md", arms.SKILL_PATH }


def test_a_skill_folder_left_in_the_without_worktree_is_refused():
    """A worktree that keeps the skill folder is SURFACE_REACHABLE before any server."""
    ports = Ports( worktree=StubWorktree( keep_paths=True ) )
    with pytest.raises( err.HarnessError ) as raised:
        harness.run_one( spec( arm=arms.ARM_WITHOUT ), ports )
    assert raised.value.code == err.SURFACE_REACHABLE and ports.server.history == []


def test_a_with_worktree_that_lacks_the_skill_folder_is_refused():
    """The arm with the tools needs the skill folder; a worktree without it is SURFACE_MISSING."""
    ports = Ports( worktree=StubWorktree() )
    ports.worktree.create = lambda run_id, commit, remove_paths, start: ports.worktree.made.setdefault( "/wt/x", { "commit" : commit, "files" : {"CLAUDE.md"} } ) and "/wt/x"
    with pytest.raises( err.HarnessError ) as raised:
        harness.run_one( spec( arm=arms.ARM_WITH ), ports )
    assert raised.value.code == err.SURFACE_MISSING


def test_the_worktree_is_made_at_the_frozen_commit():
    """The server commit of the spec is the one the worktree is made from."""
    ports = Ports()
    harness.run_one( spec( server_commit="frozen99" ), ports )
    assert ports.worktree.made[ "/wt/pair01-a" ][ "commit" ] == "frozen99"


# ── the arm switch inside a run ─────────────────────────────────────────────────────────────

def test_a_leaky_session_stops_the_run_before_any_work_and_drops_the_database():
    """The arm is proven before the first slice: a leaky without-arm session never does work."""
    ports = Ports( session=StubSession( leaky=True ) )
    with pytest.raises( err.HarnessError ) as raised:
        harness.run_one( spec( arm=arms.ARM_WITHOUT ), ports )
    assert raised.value.code == err.SURFACE_REACHABLE and ports.session.slices == 0 and ports.server.dbs == {}


def test_the_session_is_given_the_arms_config_for_the_work():
    """The slices run under the arm's config: work() received the deny rules."""
    ports = Ports()
    seen  = []
    original = ports.session.work
    ports.session.work = lambda config, path, handle, remaining: ( seen.append( config ), original( config, path, handle, remaining ) )[ 1 ]
    harness.run_one( spec( arm=arms.ARM_WITHOUT ), ports )
    assert seen and all( config[ "deny_rules" ] and config[ "model" ] == "stub-opus-a" for config in seen )


def test_the_session_is_bound_to_the_runs_tree_and_server_before_the_arm_is_proved_and_not_when_the_database_is_refused():
    session = StubSession( require_bind=True )
    harness.run_one( spec(), Ports( session=session ) )
    assert session.bound[ 0 ] == "/wt/pair01-a" and session.bound[ 1 ][ "db_name" ] == harness.db_name( "pair01-a" )
    refused = StubSession()
    with pytest.raises( err.HarnessError ): harness.run_one( spec(), Ports( session=refused, server=StubServer( preload=[ "x" ] ) ) )
    assert refused.bound is None


def test_the_sender_key_is_seeded_after_the_fresh_check_and_before_the_session_is_bound_and_not_into_a_dirty_database():
    server  = StubServer()
    session = StubSession( require_bind=True )
    harness.run_one( spec(), Ports( session=session, server=server ) )
    assert ( "seed", harness.db_name( "pair01-a" ) ) in server.history
    dirty = StubServer( preload=[ "x" ] )
    with pytest.raises( err.HarnessError ): harness.run_one( spec(), Ports( server=dirty ) )
    assert not any( entry[ 0 ] == "seed" for entry in dirty.history )


def test_the_stop_record_names_the_zone_and_the_notes_on_how_the_figures_were_measured():
    """A reader of the log alone sees the working-day rule and the lower-bound notes."""
    ports = Ports()
    harness.run_one( spec(), ports )
    stop = ports.log.records[ -1 ]
    assert stop[ "working_zone" ] == "America/New_York" and stop[ "notes" ] == list( measure.NOTES )
    assert any( "Monday to Friday" in note for note in measure.NOTES ) and any( "lower bound" in note for note in measure.NOTES )
    assert all( "notes" not in record for record in ports.log.records[ :-1 ] )


@pytest.mark.parametrize( "readings, expected", [ ( [], None ), ( [ False ] * 4, False ), ( [ False, True, None, False ], True ) ] )
def test_the_record_says_whether_the_server_ever_reached_its_memory_limit( readings, expected ):
    ports  = Ports( server=StubServer( limit_hits=readings ) )
    result = harness.run_one( spec(), ports )
    assert result[ "server_hit_memory_limit" ] is expected
    assert [ record for record in ports.log.records if record[ "event" ] == "stop" ][ 0 ][ "server_hit_memory_limit" ] is expected


# ── the final run, after the seats are gone ──────────────────────────────────────────────

class FinalTests( StubTests ):
    """A seat test port whose final run passes `final_passing` tests."""

    def __init__( self, session, server, final_passing, events ):
        """Remember what the final run passes and the list that records the order of calls."""
        super().__init__( session, server )
        self.final_passing = final_passing
        self.events        = events

    def prepare( self, path ):
        """Record that the seat's tree was made."""
        self.events.append( "prepare" )

    def run( self, handle, path, test_ids ):
        """Run a slice, with the timings and hash a seat port adds."""
        self.events.append( "slice" )
        return { **super().run( handle, path, test_ids ), "report_sha256" : "slice-hash", "build_seconds" : 1.5, "test_seconds" : 2.5 }

    def stop_seats( self ):
        """Record the stop of the seat account's processes."""
        self.events.append( "stop_seats" )

    def finish( self, handle, path, test_ids ):
        """Record the final run and pass the first `final_passing` tests."""
        self.events.append( "finish" )
        return { "results" : { test_id : index < self.final_passing for index, test_id in enumerate( test_ids ) }, "client_builds" : True,
                 "report_sha256" : "final-hash", "build_seconds" : 3.0, "test_seconds" : 4.0 }


def test_the_session_is_closed_and_the_seats_stopped_before_the_final_run_and_its_count_is_the_score():
    """Three slices pass 3 of 4; the final run passes 2, and the run reports 2."""
    events = []
    ports  = Ports( per_slice=1 )
    ports.session.close = lambda: events.append( "close" )
    ports.session.bind  = lambda path, handle: events.append( "bind" )
    ports.tests = FinalTests( ports.session, ports.server, 2, events )
    result = harness.run_one( spec( cap_working_days=3 / 24 ), ports )
    assert events == [ "prepare", "bind", "slice", "slice", "slice", "close", "stop_seats", "finish" ]
    assert ( result[ "passing_tests" ], result[ "pass_rate" ] ) == ( 2, 0.5 )
    final = [ record for record in ports.log.records if record[ "event" ] == "final" ]
    assert len( final ) == 1 and ( final[ 0 ][ "passing_tests" ], final[ 0 ][ "report_sha256" ], final[ 0 ][ "build_seconds" ], final[ 0 ][ "test_seconds" ] ) == ( 2, "final-hash", 3.0, 4.0 )


def test_every_slice_verdict_carries_its_report_hash_and_the_build_and_test_times_apart():
    """A seat port's verdicts carry the hash and both times; a plain port's carry none."""
    ports = Ports( per_slice=1 )
    ports.tests = FinalTests( ports.session, ports.server, 4, [] )
    harness.run_one( spec( cap_working_days=2 / 24 ), ports )
    verdicts = [ record for record in ports.log.records if record[ "event" ] == "verdict" ]
    assert [ ( record[ "report_sha256" ], record[ "build_seconds" ], record[ "test_seconds" ] ) for record in verdicts ] == [ ( "slice-hash", 1.5, 2.5 ) ] * 2
    plain = Ports( per_slice=1 )
    harness.run_one( spec( cap_working_days=1 / 24 ), plain )
    assert all( "report_sha256" not in record for record in plain.log.records ) and not any( record[ "event" ] == "final" for record in plain.log.records )


def test_a_final_run_that_cannot_stop_the_seats_scores_nothing_and_still_stops_the_server():
    """When stop_seats refuses there is no final run, and the server is still stopped."""
    events = []
    ports  = Ports( per_slice=1 )
    ports.tests = FinalTests( ports.session, ports.server, 4, events )
    def refuse(): raise err.HarnessError( err.SEATS_NOT_STOPPED, "a process is left" )
    ports.tests.stop_seats = refuse
    with pytest.raises( err.HarnessError ) as caught: harness.run_one( spec( cap_working_days=1 / 24 ), ports )
    assert caught.value.code == err.SEATS_NOT_STOPPED and "finish" not in events and ports.session.closes == 1 and ports.server.dbs == {}


def test_a_run_that_fails_midway_still_stops_the_seat_account_and_the_first_error_is_the_one_raised():
    """A failed run stops the account's processes, and a refusal there keeps the first error."""
    stops = []
    ports = Ports( per_slice=1 )
    ports.tests = FinalTests( ports.session, ports.server, 4, [] )
    ports.tests.stop_seats = lambda: stops.append( "stop" ) or ( _ for _ in () ).throw( err.HarnessError( err.SEATS_NOT_STOPPED, "left" ) )
    ports.session.work = lambda *args: ( _ for _ in () ).throw( err.HarnessError( err.SEAT_FAILED, "the seat died" ) )
    with pytest.raises( err.HarnessError ) as caught: harness.run_one( spec( cap_working_days=1 / 24 ), ports )
    assert caught.value.code == err.SEAT_FAILED and stops == [ "stop" ] and ports.server.dbs == {}


def test_a_slice_that_passed_everything_but_a_final_run_that_does_not_is_not_reported_as_all_pass():
    """Four slices pass but the final run passes 3: the stop is final_not_all_pass, with no time."""
    ports = Ports( per_slice=1 )
    ports.tests = FinalTests( ports.session, ports.server, 3, [] )
    result = harness.run_one( spec(), ports )
    assert ( result[ "stop" ], result[ "passing_tests" ], result[ "time_to_all_pass_working_days" ] ) == ( harness.STOP_FINAL_NOT_ALL_PASS, 3, None )
    stop = [ record for record in ports.log.records if record[ "event" ] == "stop" ][ 0 ]
    assert stop[ "stop" ] == harness.STOP_FINAL_NOT_ALL_PASS


def test_a_final_run_that_also_passes_everything_keeps_the_all_pass_stop():
    """The final run passing all four keeps the stop and the time to all-pass."""
    ports = Ports( per_slice=1 )
    ports.tests = FinalTests( ports.session, ports.server, 4, [] )
    result = harness.run_one( spec(), ports )
    assert ( result[ "stop" ], result[ "passing_tests" ] ) == ( harness.STOP_ALL_PASS, 4 ) and result[ "time_to_all_pass_working_days" ] == 4 / 24


class ScriptedWithFinal( ScriptedTests ):
    """A scripted seat test port whose final run passes its own set of ids."""

    def __init__( self, final_passing, *passing_sets ):
        """Keep the final run's passing ids beside the slices'."""
        super().__init__( *passing_sets )
        self.final_passing = final_passing

    def stop_seats( self ):
        """Stop nothing: the stand-in has no seat account."""

    def finish( self, handle, path, test_ids ):
        """Answer the final run over the run's test ids."""
        return { "results" : { test_id : test_id in self.final_passing for test_id in test_ids }, "client_builds" : True,
                 "report_sha256" : "h", "build_seconds" : 0.0, "test_seconds" : 0.0 }


def test_a_final_run_that_fails_only_a_host_test_after_an_all_pass_slice_is_not_all_pass():
    """The final run passes every scored test but fails one host test: final_not_all_pass."""
    ports       = Ports()
    ports.tests = ScriptedWithFinal( set( SCORED_IDS + HOST_IDS[ 1: ] ), set( SCORED_IDS + HOST_IDS ) )
    result      = harness.run_one( spec( test_ids=SCORED_IDS + HOST_IDS ), ports )
    assert ( result[ "stop" ], result[ "passing_tests" ], result[ "host_passing_tests" ], result[ "time_to_all_pass_working_days" ] ) == ( harness.STOP_FINAL_NOT_ALL_PASS, 12, 14, None )


def test_the_session_is_told_each_result_and_the_verdict_records_whether_the_client_built():
    class Summed( FinalTests ):
        def run( self, handle, path, test_ids ):
            return { **super().run( handle, path, test_ids ), "client_builds" : False, "summary" : "Last result: 3 of 4." }

    told  = []
    ports = Ports( per_slice=1 )
    ports.session.note_result = told.append
    ports.tests = Summed( ports.session, ports.server, 4, [] )
    harness.run_one( spec( cap_working_days=2 / 24 ), ports )
    assert told == [ "Last result: 3 of 4." ] * 2
    assert [ record[ "client_builds" ] for record in ports.log.records if record[ "event" ] == "verdict" ] == [ False, False ]
