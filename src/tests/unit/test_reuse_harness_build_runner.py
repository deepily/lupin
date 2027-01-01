"""The runner of a list of builds on the test VM, driven against a stand-in VM."""
import datetime
import json
import os
import re
import subprocess
import types

import pytest

import cosa.utils.util as cu
from lupin_mcp.reuse_harness import build_runner as rbr

FROZEN  = "a" * 40
HARNESS = "b" * 40
NOW     = datetime.datetime( 2027, 1, 1, 20, 0, tzinfo=datetime.timezone.utc )
TOOLS   = { "check_exists" : True, "fetch_similar" : True, "read_capability" : True, "reuse-reviewer" : True, "crew_lookup" : "yes\nnoise", "metadata_server_reachable" : False }
NOTHING = { "check_exists" : False, "fetch_similar" : False, "read_capability" : False, "reuse-reviewer" : False, "metadata_server_reachable" : False }
CREW    = { **NOTHING, "crew" : "yes" }
ANSWERS = { "nothing" : NOTHING, "crew" : CREW, "everything" : TOOLS }
RESULT  = { "stop" : "all_pass", "passing_tests" : 9, "scored_tests" : 9, "host_passing_tests" : 2, "host_tests" : 2, "seat_hours" : 3.5 }


class Vm:
    """
    A stand-in for the VM: it keeps units and writes the files a real run leaves.

    Each command is recorded in calls. answers overrides what a command prints, by a word it holds.
    A value that is an exception is raised. A pair is ( exit code, output ).
    """

    def __init__( self, root ):
        """Lay out an experiment folder with nothing running."""
        self.root, self.calls, self.answers, self.time = root, [], {}, NOW
        self.status_dir = os.path.join( root, "status" )
        self.units, self.timers, self.running_polls = {}, [], 1
        self.end    = { "service_result" : "success", "exit_status" : "0", "cleanup" : "not_needed", "problems" : [] }
        self.result = RESULT
        self.trial  = None
        for name in ( "HOLD.d", "status", "runs" ): os.makedirs( os.path.join( root, name ), exist_ok=True )

    def now( self ):
        """Return the stand-in time."""
        return self.time

    def sleep( self, seconds ):
        """Let the stand-in time pass."""
        self.time += datetime.timedelta( seconds=seconds )

    def run( self, words, **kwargs ):
        """Answer one command as the VM would."""
        self.calls.append( words )
        text = " ".join( words )
        for key, answer in self.answers.items():
            if key in text:
                if isinstance( answer, BaseException ): raise answer
                code, out = answer if isinstance( answer, tuple ) else ( 0, answer )
                return types.SimpleNamespace( returncode=code, stdout=out, stderr="" )
        return types.SimpleNamespace( returncode=0, stdout=self.reply( words, text ), stderr="" )

    def reply( self, words, text ):
        """What a healthy VM prints for a command, doing what the command does."""
        if words[ 0 ] == "git": return HARNESS + "\n"
        if "reuse-seat-lockout.sh" in text: return "closed\nSEAT_LOCKED_OUT /x\n"
        if "list-units" in words: return ""
        if words[ 0 ] == "loginctl": return "Linger=yes\n"
        if "list-timers" in words: return "\n".join( self.timers )
        if "is-active" in words and words[ -1 ].startswith( "reuse-run-" ):
            left = self.units.get( words[ -1 ][ len( "reuse-run-" ): ], 0 )
            if left: self.units[ words[ -1 ][ len( "reuse-run-" ): ] ] = left - 1
            return "active\n" if left else "inactive\n"
        if words[ 0 ] == "journalctl":
            answers = self.trial
            if answers is None: answers = ANSWERS[ self.arm ]
            return f"noise\n{{ not json\n{{\"other\": 1}}\n{json.dumps( answers )}\n"
        if words[ 0 ] == "systemd-run": self.unit( words )
        return ""

    def unit( self, words ):
        """Take a systemd-run: a stop timer is listed, a run leaves its end record and result."""
        name = next( word for word in words if word.startswith( "--unit=" ) )[ len( "--unit=" ): ]
        if name.startswith( "reuse-stop-" ): self.timers.append( f"{name}.timer" )
        if not name.startswith( "reuse-run-" ): return
        run_id   = name[ len( "reuse-run-" ): ]
        self.arm = words[ words.index( "--arm" ) + 1 ]
        self.units[ run_id ] = self.running_polls
        if self.end is not None:
            with open( os.path.join( self.status_dir, f"{run_id}.end.json" ), "w" ) as f: json.dump( self.end, f )
        if "--dry-run" in words or self.result is None: return
        folder = os.path.join( self.root, "runs", "label", run_id )
        os.makedirs( folder )
        with open( os.path.join( folder, "result.json" ), "w" ) as f: f.write( self.result if isinstance( self.result, str ) else json.dumps( self.result ) )


def write_list( tmp_path, **changes ):
    """Write a list of one build of each arm, with changes, and return its path."""
    data = { "end_after" : "2027-01-03T21:00:00-05:00", "frozen_sha" : FROZEN, "harness_sha" : HARNESS, "model_id" : "a-model-id",
             "builds" : [ { "run_id" : "p1-nothing", "arm" : "nothing", "hours" : 5 }, { "run_id" : "p1-tools", "arm" : "everything", "hours" : 0.5 } ] }
    data.update( changes )
    path = tmp_path / "experiment" / "runner" / "list.json"
    path.parent.mkdir( parents=True, exist_ok=True )
    path.write_text( json.dumps( data ) )
    return str( path )


@pytest.fixture
def vm( tmp_path ):
    """A healthy stand-in VM."""
    return Vm( str( tmp_path / "experiment" ) )


def runner_of( vm, tmp_path, free_gb=100, **changes ):
    """A runner over the stand-in VM."""
    disk = lambda path: types.SimpleNamespace( free=free_gb * 2**30 )
    return rbr.Runner( write_list( tmp_path, **changes ), experiment_dir=vm.root, bridge_dir=str( tmp_path / "no-bridge" ), run=vm.run, sleep=vm.sleep, now=vm.now, disk=disk )


def steps( runner ):
    """The status lines as ( build, step ) pairs."""
    with open( runner.status ) as f: return [ ( row[ "build" ], row[ "step" ] ) for row in map( json.loads, f ) ]


def last_detail( runner ):
    """The detail of the last status line."""
    with open( runner.status ) as f: return json.loads( f.readlines()[ -1 ] )[ "detail" ]


def test_a_list_of_two_builds_runs_each_from_trial_to_close( vm, tmp_path ):
    runner = runner_of( vm, tmp_path )
    assert runner.work() == 0
    assert steps( runner ) == [ ( run_id, step ) for run_id in ( "p1-nothing", "p1-tools" ) for step in ( "trial_starting", "trial_passed", "started", "first_check", "ended", "closed" ) ] + [ ( None, "finished" ) ]
    text = [ " ".join( words ) for words in vm.calls ]
    assert sum( "reuse-seat-lockout.sh" in line for line in text ) == 6
    assert sum( "user@2001.service" in line for line in text ) == 1
    assert "--on-active=18000s" in " ".join( text ) and "--on-active=1800s" in " ".join( text )
    order = [ next( i for i, line in enumerate( text ) if mark in line ) for mark in ( "--dry-run", "--unit=reuse-stop-p1-nothing", "--unit=reuse-run-p1-nothing ", "--unit=reuse-tokens-p1-nothing" ) ]
    assert order == sorted( order )


def test_an_end_time_that_comes_during_the_trial_start_leaves_the_run_unstarted( vm, tmp_path ):
    runner = runner_of( vm, tmp_path, end_after=( NOW + datetime.timedelta( seconds=30 ) ).isoformat() )
    assert runner.work() == 0
    assert steps( runner )[ -2: ] == [ ( "p1-nothing", "trial_passed" ), ( None, "finished" ) ]
    assert not any( "--unit=reuse-run-p1-nothing" in words for words in vm.calls )


def test_a_build_refused_before_anything_ran_can_be_tried_again( vm, tmp_path ):
    open( os.path.join( vm.root, "HOLD.d", "other" ), "w" ).close()
    runner = runner_of( vm, tmp_path )
    assert runner.work() == 1
    os.remove( os.path.join( vm.root, "HOLD.d", "other" ) )
    assert runner.work() == 0


def four_builds():
    """A list of four control builds."""
    return [ { "run_id" : f"p{n}", "arm" : "nothing", "hours" : 1 } for n in range( 1, 5 ) ]


def test_two_builds_in_a_row_short_of_all_pass_stop_the_list_after_closing_the_second( vm, tmp_path ):
    vm.result = { **RESULT, "stop" : "session_ended" }
    runner = runner_of( vm, tmp_path, builds=four_builds() )
    assert runner.work() == 1
    assert steps( runner )[ -2: ] == [ ( "p2", "closed" ), ( "p2", "stopped" ) ]
    assert "2 builds in a row" in last_detail( runner )


def test_one_build_short_of_all_pass_between_two_that_pass_does_not_stop_the_list( vm, tmp_path ):
    ends = iter( [ "cap", "all_pass", "final_not_all_pass", "all_pass" ] )
    unit = vm.unit

    def next_end( words ):
        """Give each real run the next stop reason."""
        if any( word.startswith( "--unit=reuse-run-" ) for word in words ) and "--dry-run" not in words: vm.result = { **RESULT, "stop" : next( ends ) }
        unit( words )

    vm.unit = next_end
    runner = runner_of( vm, tmp_path, builds=four_builds() )
    assert runner.work() == 0 and ( "p4", "closed" ) in steps( runner )


@pytest.mark.parametrize( "place", [ "list.json", "lupin/list.json", "test-trees/deep/list.json", "../list.json" ] )
def test_a_list_the_lockout_would_not_hide_is_refused( vm, tmp_path, place ):
    path = os.path.join( vm.root, place )
    os.makedirs( os.path.dirname( path ), exist_ok=True )
    with pytest.raises( rbr.Stop, match="that the seat lockout closes" ):
        rbr.Runner( path, experiment_dir=vm.root, run=vm.run )


def test_a_crew_build_starts_the_seat_manager_and_no_lookup_service( vm, tmp_path ):
    runner = runner_of( vm, tmp_path, builds=[ { "run_id" : "p1", "arm" : "crew", "hours" : 1 } ] )
    assert runner.work() == 0 and ( "p1", "closed" ) in steps( runner )
    text = " ".join( " ".join( words ) for words in vm.calls )
    assert "user@2001.service" in text and "reuse-jev-proxy" not in text and "--arm crew" in text


def test_the_run_is_started_with_the_words_harness_run_uses( vm, tmp_path ):
    runner_of( vm, tmp_path ).work()
    words = next( words for words in vm.calls if "--unit=reuse-run-p1-nothing" in words )
    for flag, value in ( ( "--arm", "nothing" ), ( "--frozen-sha", FROZEN ), ( "--model-id", "a-model-id" ), ( "--sheet-freeze", "F1" ), ( "--workflow-stamp", rbr.STAMP ),
                         ( "--start-reds", os.path.join( vm.root, "runs", f"start-reds-{FROZEN}.json" ) ), ( "--hold-dir", os.path.join( vm.root, "HOLD.d" ) ) ):
        assert words[ words.index( flag ) + 1 ] == value
    assert "--pilot" in words and "--require-metadata-blocked" in words


def test_the_places_match_what_lupin_vm_sh_names():
    root    = cu.get_project_root()
    harness = open( os.path.join( root, "src/scripts/lib/reuse-harness-vm.sh" ) ).read()
    main    = open( os.path.join( root, "src/scripts/lupin-vm.sh" ) ).read()
    default = lambda text, name: re.search( rf'^{name}="(?:\$\{{[A-Z_]+:-)?([^"}}]+)\}}?"', text, re.M ).group( 1 )
    assert default( harness, "VM_EXPERIMENT_DIR" ) == rbr.EXPERIMENT_DIR
    assert default( harness, "VM_BRIDGE_DIR" ) == rbr.BRIDGE_DIR
    assert default( harness, "VM_SHEET_FREEZE" ) == rbr.SHEET_FREEZE
    assert int( default( harness, "VM_STOP_SECONDS" ) ) == rbr.STOP_SECONDS
    assert default( main, "VM_PIP_ROOT" ) + ".source-ref" == rbr.STAMP
    assert default( main, "VM_HOLD_DIR" ) == os.path.join( rbr.EXPERIMENT_DIR, "HOLD.d" )
    assert int( default( harness, "VM_EXPERIMENT_NEED_GB" ) if 'VM_EXPERIMENT_NEED_GB="' in harness else 20 ) == rbr.NEED_GB[ rbr.EXPERIMENT_DIR ]
    assert "VM_EXPERIMENT_NEED_GB=20\nVM_ROOT_NEED_GB=2\n" in harness and rbr.NEED_GB[ "/" ] == 2


@pytest.mark.parametrize( "answers, why", [
    ( ( "reuse-seat-lockout.sh", "nothing happened\n" ),                  "not locked out" ),
    ( ( "reuse-seat-lockout.sh", "" ),                                    "not locked out" ),
    ( ( "reuse-seat-lockout.sh", ( 3, "no checkout" ) ),                  "exit 3" ),
    ( ( "rev-parse", "c" * 40 ),                                          "the experiment clone is at" ),
    ( ( "list-units", "reuse-run-other.service loaded active running x" ), "a run is active: other" ),
    ( ( "loginctl", "Linger=no" ),                                        "does not linger" ),
    ( ( "journalctl", "only noise" ),                                     "gave no answers" ),
    ( ( "list-timers", "" ),                                              "no stop timer" ),
    ( ( "--unit=reuse-run-p1-nothing-dry", ( 1, "" ) ),                   "was not started" ),
    ( ( "docker ps", "lupin-run-p1-nothing-dry" ),                        "left containers" ),
    ( ( "ps -u", "41\n42\n" ),                                            "left seat processes: 41 42" ),
    ( ( "journalctl", OSError( "gone" ) ),                                "gone" ),
] )
def test_a_step_that_goes_wrong_stops_the_runner_before_the_build_starts( vm, tmp_path, answers, why ):
    key, answer = answers
    if key.startswith( "--unit=" ): answer = subprocess.CalledProcessError( 1, "systemd-run" )
    vm.answers[ key ] = answer
    runner = runner_of( vm, tmp_path )
    assert runner.work() == 1
    assert why in last_detail( runner ) and steps( runner )[ -1 ][ 1 ] == "stopped"
    assert not any( "--unit=reuse-run-p1-nothing" in words for words in vm.calls )


@pytest.mark.parametrize( "arm, change, named", [
    ( "nothing",    { "fetch_similar" : True },              "fetch_similar" ),
    ( "nothing",    { "metadata_server_reachable" : True },  "metadata_server_reachable" ),
    ( "everything", { "check_exists" : False },              "check_exists" ),
    ( "everything", { "crew_lookup" : "no: refused" },       "crew_lookup" ),
    ( "crew",       { "crew" : "no: refused" },              "crew" ),
    ( "crew",       { "reuse-reviewer" : True },             "reuse-reviewer" ),
] )
def test_a_trial_answer_of_the_wrong_kind_stops_the_runner( vm, tmp_path, arm, change, named ):
    vm.trial = { **ANSWERS[ arm ], **change }
    runner = runner_of( vm, tmp_path, builds=[ { "run_id" : "p1", "arm" : arm, "hours" : 1 } ] )
    assert runner.work() == 1
    assert f"answered wrongly for {named}" in last_detail( runner )


@pytest.mark.parametrize( "set_up, why", [
    ( lambda vm: setattr( vm, "end", None ),                                               "no end record" ),
    ( lambda vm: setattr( vm, "end", [ 1 ] ),                                              "is not usable" ),
    ( lambda vm: setattr( vm, "end", { **vm.end, "service_result" : "exit-code" } ),       "did not end cleanly" ),
    ( lambda vm: setattr( vm, "end", { **vm.end, "cleanup" : "done" } ),                   "did not end cleanly" ),
    ( lambda vm: setattr( vm, "running_polls", 10**9 ),                                    "still running past its stop timer" ),
    ( lambda vm: vm.answers.update( { "is-active reuse-run-" : ( 1, "" ) } ),              "could not be read" ),
] )
def test_a_trial_that_does_not_end_cleanly_stops_the_runner( vm, tmp_path, set_up, why ):
    set_up( vm )
    runner = runner_of( vm, tmp_path )
    assert runner.work() == 1
    assert why in last_detail( runner )


@pytest.mark.parametrize( "result, why", [ ( None, "without one result.json" ), ( "{", "could not be read" ), ( { "stop" : "cap" }, "could not be read" ) ] )
def test_a_build_without_a_readable_result_stops_and_leaves_its_timer( vm, tmp_path, result, why ):
    vm.result = result
    runner = runner_of( vm, tmp_path )
    assert runner.work() == 1
    assert why in last_detail( runner ) and ( "p1-nothing", "closed" ) not in steps( runner )
    assert not any( words[ :3 ] == [ "systemctl", "--user", "stop" ] for words in vm.calls )


def test_a_hold_left_by_a_run_stops_the_runner( vm, tmp_path ):
    open( os.path.join( vm.root, "HOLD.d", "old" ), "w" ).close()
    runner = runner_of( vm, tmp_path )
    assert runner.work() == 1
    assert "a run holds the VM: old" in last_detail( runner )


def test_a_hold_left_by_the_trial_itself_is_named( vm, tmp_path ):
    held = os.path.join( vm.root, "HOLD.d", "p1-nothing-dry" )
    unit = vm.unit
    vm.unit = lambda words: ( unit( words ), open( held, "w" ).close() )
    runner = runner_of( vm, tmp_path )
    assert runner.work() == 1
    assert "left the VM held" in last_detail( runner )


@pytest.mark.parametrize( "used", [ "status/p1-nothing.end.json", "status/p1-nothing-dry.end.json", "runs/label/p1-nothing/result.json" ] )
def test_a_run_id_that_has_been_used_is_refused( vm, tmp_path, used ):
    path = os.path.join( vm.root, used )
    os.makedirs( os.path.dirname( path ), exist_ok=True )
    open( path, "w" ).close()
    runner = runner_of( vm, tmp_path )
    assert runner.work() == 1
    assert "has been used" in last_detail( runner )


def test_too_little_disk_starts_nothing( vm, tmp_path ):
    runner = runner_of( vm, tmp_path, free_gb=3 )
    assert runner.work() == 1
    assert "3 GB free, 20 GB needed" in last_detail( runner )
    assert not any( words[ 0 ] == "systemd-run" for words in vm.calls )


def test_nothing_starts_at_or_after_the_end_time( vm, tmp_path ):
    runner = runner_of( vm, tmp_path, end_after=NOW.isoformat() )
    assert runner.work() == 0
    assert steps( runner ) == [ ( None, "finished" ) ] and "p1-nothing and what follows" in last_detail( runner )


def test_the_pause_file_holds_the_runner_between_builds( vm, tmp_path ):
    runner = runner_of( vm, tmp_path, builds=[ { "run_id" : "p1", "arm" : "nothing", "hours" : 1 } ] )
    open( runner.pause_file, "w" ).close()
    slept = []

    def sleep( seconds ):
        """Take the pause file away after the second wait."""
        slept.append( seconds )
        vm.sleep( seconds )
        if len( slept ) == 2: os.remove( runner.pause_file )

    runner.sleep = sleep
    assert runner.work() == 0
    assert steps( runner )[ :2 ] == [ ( None, "paused" ), ( None, "resumed" ) ] and ( "p1", "closed" ) in steps( runner )


def test_a_restart_skips_closed_builds_and_refuses_a_half_built_one( vm, tmp_path ):
    runner = runner_of( vm, tmp_path )
    runner.say( "p1-nothing", "closed" )
    runner.say( "p1-tools", "started" )
    runner.say( None, "finished" )
    assert runner.work() == 1
    assert "p1-tools was begun earlier and not closed" in last_detail( runner )
    assert not any( words[ 0 ] == "systemd-run" for words in vm.calls )


@pytest.mark.parametrize( "changes", [
    { "end_after" : "2027-01-03T21:00:00" }, { "end_after" : "soon" }, { "frozen_sha" : "abc" }, { "harness_sha" : None }, { "model_id" : "a b" }, { "builds" : [] },
    { "builds" : [ { "run_id" : "A", "arm" : "nothing", "hours" : 1 } ] }, { "builds" : [ { "run_id" : "a" * 37, "arm" : "nothing", "hours" : 1 } ] },
    { "builds" : [ { "run_id" : "a", "arm" : "nothing", "hours" : 1 } ] * 2 }, { "builds" : [ { "run_id" : "a", "arm" : "other", "hours" : 1 } ] },
    { "builds" : [ { "run_id" : "a", "arm" : "nothing", "hours" : 25 } ] }, { "builds" : [ { "run_id" : "a", "arm" : "nothing" } ] },
] )
def test_a_list_that_is_not_usable_is_refused( tmp_path, changes ):
    with pytest.raises( rbr.Stop, match="is not usable" ):
        rbr.load_list( write_list( tmp_path, **changes ) )


def test_main_works_through_the_list_or_says_why_not( tmp_path, capsys ):
    seen = []
    worker = lambda path: seen.append( path ) or types.SimpleNamespace( work=lambda: 0 )
    assert rbr.main( [ "list.json" ], runner=worker ) == 0 and seen == [ os.path.abspath( "list.json" ) ]
    assert rbr.main( [ str( tmp_path / "no-such.json" ) ] ) == 2
    assert "that the seat lockout closes" in capsys.readouterr().err


def test_the_default_clock_is_aware( vm, tmp_path ):
    runner = rbr.Runner( write_list( tmp_path ), experiment_dir=vm.root, run=vm.run )
    assert runner.now().tzinfo is not None
