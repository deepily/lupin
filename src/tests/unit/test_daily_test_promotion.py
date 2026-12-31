"""
The daily test promotion, with the VM and the store faked.

Every wrapper call goes through one recording runner, so a test reads the exact calls a run made and in what
order. The git repository is a real one in a temporary folder. The ref the deploy takes is the thing to prove.
It is one fixed ref outside refs/heads, so no branch is ever made.
"""
import datetime
import fcntl
import json
import os
import pathlib
import subprocess
import sys
import types
import zoneinfo

import pytest

_src_path = os.path.join( os.environ.get( "LUPIN_ROOT", os.getcwd() ), "src" )
if _src_path not in sys.path:
    sys.path.insert( 0, _src_path )

from cosa.utils.atomic_json import load_json_dict
from lupin_mcp import daily_test_promotion as dtp
from lupin_mcp import duplicate_check_filing as filing
from lupin_mcp import job_run
from lupin_mcp import job_summary as js

UTC      = datetime.timezone.utc
ZONE     = zoneinfo.ZoneInfo( "America/New_York" )                   # the zone the app timezone key holds on this host
NOW      = datetime.datetime( 2026, 11, 14, 23, 0, tzinfo=UTC )          # 18:00 in New York
SLOT     = datetime.datetime( 2026, 11, 15, 0, 0, tzinfo=UTC )           # 19:00 in New York: the daily slot, the last promotion window
GIT_ENV  = { "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@example.com", "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@example.com" }


def _git( folder, *args ):
    """Run git in folder and return the stripped stdout."""
    return subprocess.run( [ "git", *args ], cwd=folder, check=True, capture_output=True, text=True, env={ **os.environ, **GIT_ENV } ).stdout.strip()


class Repo( type( pathlib.Path() ) ):
    """A checkout path that carries two shas."""


@pytest.fixture
def repo( tmp_path ):
    """A checkout on branch wip-x with two commits: old is the first, new the second."""
    folder = Repo( tmp_path / "checkout" )
    folder.mkdir()
    _git( folder, "init", "-q", "-b", "wip-x" )
    ( folder / "a.txt" ).write_text( "one" )
    _git( folder, "add", "a.txt" )
    _git( folder, "commit", "-q", "-m", "one" )
    old = _git( folder, "rev-parse", "HEAD" )
    ( folder / "a.txt" ).write_text( "two" )
    _git( folder, "commit", "-q", "-am", "two" )
    new = _git( folder, "rev-parse", "HEAD" )
    folder.old, folder.new = old, new
    return folder


class Runner:
    """Records each wrapper call and answers from a script of replies."""

    def __init__( self, **replies ):
        self.calls   = []
        self.refs    = []                    # the branch each deploy was asked for, in order
        self.replies = { key: ( list( value ) if isinstance( value, list ) else [ value ] ) for key, value in replies.items() }

    def __call__( self, argv, timeout ):
        key = " ".join( argv[ 1:3 ] ) if argv[ 1 ] in ( "test-server", "preflight" ) else argv[ 1 ]
        if key == "run" and "/api/code-identity" in argv[ 2 ]: key = "identity"
        self.calls.append( key )
        if key == "deploy": self.refs.append( argv[ 2 ] )
        if key == "identity" and key not in self.replies: return 0, json.dumps( { "git_sha" : self.stamped[ :9 ] } ), ""      # the app server loaded what the stamp says
        queue = self.replies.get( key, [ ( 0, "" ) ] )
        reply = queue.pop( 0 ) if len( queue ) > 1 else queue[ 0 ]
        if key == "run" and argv[ 2 ].startswith( "cat " ): self.stamped = reply[ 1 ].split()[ 0 ] if reply[ 1 ].split() else ""
        return reply if len( reply ) == 3 else ( *reply, "" )      # ( code, stdout ) stands for an empty stderr


class Store:
    """The filer's store in memory: it keeps rows by correlation key."""

    def __init__( self, probe_ok=True ):
        self.rows, self.probe_ok = {}, probe_ok

    def query( self, key ):
        return self.probe_ok, 200, { "count": 1 if key in self.rows else 0 }

    def create( self, payload ):
        self.rows[ payload[ "correlation_key" ] ] = payload
        return True, 201, { }


class Config:
    """The configuration manager's two members this job reads, holding a zone name."""

    config_block_id = "test"

    def __init__( self, zone="America/New_York" ):
        self.zone = zone

    def get_required( self, key ):
        assert key == "app timezone"
        return self.zone


@pytest.fixture( autouse=True )
def vm_root( tmp_path, monkeypatch ):
    """The folder a Vm built with no root writes its failure files under."""
    monkeypatch.setitem( vm_of.__kwdefaults__, "root", tmp_path / "vm-root" )
    return tmp_path / "vm-root"


@pytest.fixture( autouse=True )
def sent_notices( monkeypatch ):
    """Ensures: no test here can notify a person; returns what would have been sent."""
    sent = []
    monkeypatch.setattr( dtp.dcd, "live_notifier", lambda message, abstract, **kwargs: sent.append( ( message, abstract, kwargs ) ) or True )
    return sent


def vm_of( runner, *, root=None ):
    return dtp.Vm( root, runner, clock=lambda: 1000.5 )


# ── the wrapper ──────────────────────────────────────────────────────────

def test_run_command_returns_the_code_and_stdout():
    assert dtp.run_command( [ "sh", "-c", "echo hi; echo no >&2; exit 3" ], 5 ) == ( 3, "hi\n", "no\n" )


def test_run_command_turns_a_missing_program_and_a_timeout_into_127():
    code, out, err = dtp.run_command( [ "/no/such/program" ], 5 )
    assert ( code, out ) == ( 127, "" ) and "FileNotFoundError" in err
    code, out, err = dtp.run_command( [ "sh", "-c", "echo seen; echo oops >&2; sleep 5" ], 0.5 )
    assert ( code, out ) == ( 127, "seen\n" ) and err.startswith( "TimeoutExpired:" ) and err.endswith( "oops\n" )


def test_the_power_state_is_the_last_word_upper_cased():
    assert vm_of( Runner( **{ "vm-status": ( 0, "[lupin-vm] x\nsuspended\n" ) } ) ).power() == "SUSPENDED"
    assert vm_of( Runner( **{ "vm-status": ( 1, "RUNNING" ) } ) ).power() is None
    assert vm_of( Runner( **{ "vm-status": ( 0, "" ) } ) ).power() is None


def test_start_and_restore_make_the_calls_each_state_needs():
    runner = Runner()
    vm     = vm_of( runner )
    assert vm.start() is True
    assert [ vm.restore( word ) for word in ( "SUSPENDED", "SUSPENDING", "STOPPED", "TERMINATED", "RUNNING", None ) ] == [ True ] * 6
    assert runner.calls == [ "vm-start", "vm-suspend", "vm-suspend", "vm-stop", "vm-stop" ]
    assert vm_of( Runner( **{ "vm-start": ( 1, "" ) } ) ).start() is False
    assert vm_of( Runner( **{ "vm-suspend": ( 1, "" ) } ) ).restore( "SUSPENDED" ) is False


def test_the_deployed_sha_is_the_first_field_of_the_stamp():
    sha = "67456220d1972800f5bc00254274162c57028261"
    assert vm_of( Runner( run=( 0, f"{sha} 2026-11-14T00:00:00Z push-bundle-reset\n" ) ) ).deployed_sha() == sha
    assert vm_of( Runner( run=( 1, sha ) ) ).deployed_sha() is None
    assert vm_of( Runner( run=( 0, "" ) ) ).deployed_sha() == ""


def test_the_wrappers_echo_line_is_never_read_as_the_sha():
    sha  = "27e646d0edc7fd64e8b9c8fbe962016ce06d4f38"
    echo = "[lupin-vm] + gcloud compute ssh lupin-host-test --command cat /mnt/lupin-data/lupin/.deployed-ref\n"
    assert vm_of( Runner( run=( 0, f"{echo}{sha} 2026-11-17T02:39:55Z push-bundle-reset\n" ) ) ).deployed_sha() == sha
    assert vm_of( Runner( run=( 0, echo ) ) ).deployed_sha() == ""
    assert vm_of( Runner( run=( 0, f"{echo}not-a-sha 2026-11-17T02:39:55Z x\n" ) ) ).deployed_sha() == ""


@pytest.mark.parametrize( "content", [ None, "", "not-a-sha\n", "a" * 40 + " 2026-11-17T02:39:55Z x\n" ] )
def test_the_command_sent_to_the_vm_exits_zero_whatever_the_stamp_file_holds( tmp_path, content ):
    sent = [ ]
    def runner( argv, timeout ):
        sent.append( argv[ 2 ] )
        return 0, "", ""
    vm_of( runner ).deployed_sha()
    stamp = tmp_path / ".deployed-ref"
    if content is not None: stamp.write_text( content )
    done = subprocess.run( [ "bash", "-c", sent[ 0 ].replace( dtp.VM_DEPLOYED, str( stamp ) ) ], capture_output=True, text=True )
    assert ( done.returncode, done.stdout ) == ( 0, content or "" )


def test_smoke_names_the_first_check_that_failed():
    assert vm_of( Runner() ).smoke() is None
    assert vm_of( Runner( **{ "test-server idle": ( 1, "" ) } ) ).smoke() is None, "busy still means the server answers"
    assert vm_of( Runner( **{ "preflight post": ( 1, "" ) } ) ).smoke() == "post preflight"
    assert vm_of( Runner( **{ "test-server idle": ( 2, "" ) } ) ).smoke() == "test server idle read"
    assert vm_of( Runner() ).idle() == 0 and vm_of( Runner() ).deploy( "b" ) is True
    assert vm_of( Runner( deploy=( 4, "" ) ) ).deploy( "b" ) is False


# ── time ─────────────────────────────────────────────────────────────────

@pytest.mark.parametrize( "now,last,expected", [
    ( datetime.datetime( 2026, 11, 14, 23, 59, tzinfo=UTC ), "2026-11-13T19:00:05-05:00", False ),     # 18:59 in New York: yesterday's slot was served
    ( datetime.datetime( 2026, 11, 14, 23, 59, tzinfo=UTC ), "2026-11-12T19:00:05-05:00", True ),      # yesterday's slot was missed
    ( datetime.datetime( 2026, 11, 15, 0, 0, tzinfo=UTC ),   "2026-11-13T19:00:05-05:00", True ),      # exactly 19:00: today's slot has opened
    ( datetime.datetime( 2026, 11, 15, 0, 0, tzinfo=UTC ),   "2026-11-14T19:00:00-05:00", False ),     # an attempt at the slot itself counts
    ( datetime.datetime( 2026, 3, 9, 14, 0, tzinfo=UTC ),    "2026-03-08T22:59:00+00:00", True ),      # day after spring forward: the slot was 23:00 UTC, so 22:59 UTC missed it
    ( datetime.datetime( 2026, 3, 9, 14, 0, tzinfo=UTC ),    "2026-03-08T23:00:00+00:00", False ),     # the same slot on summer time, served at 23:00 UTC
    ( datetime.datetime( 2026, 11, 1, 13, 0, tzinfo=UTC ),   "2026-10-31T22:59:00+00:00", True ),      # morning of fall back: the slot was 23:00 UTC on summer time
    ( datetime.datetime( 2026, 11, 1, 13, 0, tzinfo=UTC ),   "2026-10-31T23:00:00+00:00", False ),
], ids=[ "before-served", "before-missed", "exact-open", "exact-served", "spring-missed", "spring-served", "fall-missed", "fall-served" ] )
def test_a_boot_is_due_exactly_when_no_attempt_follows_the_latest_19_00_slot_in_the_configured_zone( now, last, expected ):
    assert dtp.due( "boot", { "last_attempt_at": last }, now, ZONE ) is expected


def test_the_daily_slot_is_the_last_promotion_window():
    assert dtp.SLOT_HOUR == 19 and dtp.SLOT_CRON == "0 19 * * *", "at 18:00 the backstop would deploy outside Rick's windows"


def test_a_cron_or_hand_entry_is_always_due_and_a_boot_only_when_no_attempt_follows_the_slot():
    state = { "last_attempt_at": "2026-11-14T19:00:05-05:00" }
    assert dtp.due( "cron", state, SLOT, ZONE ) and dtp.due( "hand", state, SLOT, ZONE )
    assert dtp.due( "boot", { }, SLOT, ZONE ) is True
    assert dtp.due( "boot", state, SLOT, ZONE ) is False                                       # 19:00:05 is after the 19:00 slot
    assert dtp.due( "boot", { "last_attempt_at": "2026-11-13T19:00:05-05:00" }, SLOT, ZONE ) is True
    morning = datetime.datetime( 2026, 11, 15, 14, 0, tzinfo=UTC )                       # the host was off at 19:00 and boots next morning
    assert dtp.due( "boot", { "last_attempt_at": "2026-11-13T19:00:05-05:00" }, morning, ZONE ) is True
    assert dtp.due( "boot", { "last_attempt_at": "2026-11-14T19:00:05-05:00" }, morning, zoneinfo.ZoneInfo( "Pacific/Auckland" ) ) is True, "the slot follows the configured zone, not New York"


# ── state and the stretch behind ─────────────────────────────────────────

def test_the_stretch_behind_starts_once_and_clears_on_success():
    state = { }
    dtp.behind_state( state, NOW, True )
    first = state[ "behind_since" ]
    dtp.behind_state( state, NOW + datetime.timedelta( days=1 ), True )
    assert state[ "behind_since" ] == first
    state[ "stale_filed_for" ] = first
    dtp.behind_state( state, NOW, False )
    assert state == { }


def test_stale_is_due_after_three_days_and_only_once_per_stretch():
    since = "2026-11-10T18:00:00-05:00"
    assert dtp.stale_due( { }, NOW ) is None
    assert dtp.stale_due( { "behind_since": since }, datetime.datetime( 2026, 11, 13, 22, 59, tzinfo=UTC ) ) is None
    assert dtp.stale_due( { "behind_since": since }, datetime.datetime( 2026, 11, 13, 23, 0, tzinfo=UTC ) ) == since
    assert dtp.stale_due( { "behind_since": since, "stale_filed_for": since }, NOW ) is None


def test_a_row_names_its_kind_and_sha_in_its_key_and_is_filed_by_the_job():
    row = dtp.row_payload( "failed", "a" * 40, "why", "mr radio" )
    assert row[ "correlation_key" ] == "epic:daily-test-promotion-failed-" + "a" * 12
    assert row[ "owner_persona" ] == row[ "accountable_manager" ] == "mr radio" and row[ "created_by" ].endswith( "(test-promotion)" )
    assert row[ "priority" ] == "P5"
    assert "URGENT" in dtp.row_payload( "rollback-failed", "b" * 40, "x", "mr radio" )[ "title" ]
    assert dtp.row_payload( "stale", "c" * 40, "x", "m", "2026-11-10" )[ "correlation_key" ].endswith( "stale-2026-11-10" )


# ── git: the pick and the deploy ref ─────────────────────────────────────

def test_the_pick_is_the_tip_of_the_branch_the_checkout_has_out( repo ):
    assert dtp.pick_sha( str( repo ), dtp.BRANCH_CURRENT ) == ( "wip-x", repo.new )
    assert dtp.pick_sha( str( repo ), "wip-x" ) == ( "wip-x", repo.new )


@pytest.mark.parametrize( "branch, says", [ ( "auto", "--branch auto" ), ( "wip-gone", "branch wip-gone does not exist" ) ] )
def test_a_run_on_a_refused_branch_fails_with_no_vm_contact_and_records_why( repo, capsys, branch, says ):
    runner = Runner()
    code   = dtp.run( str( repo ), NOW, "cron", branch, vm_of( runner, root=repo ), Store(), "mr radio", ZONE )
    record = js.read_summary( _folder( repo ) / "job-summary.json" )
    assert ( code, runner.calls ) == ( 1, [] )
    assert record[ "last_attempt" ][ "outcome" ] == "failed" and record[ "last_attempt" ][ "stage" ] == "pick-branch"
    assert says in record[ "last_attempt" ][ "evidence" ] and says in capsys.readouterr().out


def test_a_check_on_a_refused_branch_writes_nothing( repo ):
    _git( repo, "checkout", "-q", "--detach" )
    assert _run( repo, Runner(), Store(), check=True ) == 1
    assert not ( _folder( repo ) / "job-summary.json" ).exists()


def test_the_action_gets_one_fixed_ref_outside_refs_heads_holding_the_sha( repo ):
    seen = []

    def action( name ):
        seen.append( ( name, _git( repo, "rev-parse", name ) ) )
        return "done"

    assert dtp.with_ref( str( repo ), repo.new, action ) == "done"
    assert dtp.with_ref( str( repo ), repo.old, action ) == "done"
    assert seen == [ ( "refs/promote/test", repo.new ), ( "refs/promote/test", repo.old ) ]
    assert _git( repo, "for-each-ref", "--format=%(refname)", "refs/heads" ) == "refs/heads/wip-x", "a branch was made"


def test_a_hook_that_refuses_every_new_branch_refuses_nothing_the_deploy_does( repo ):
    hook = repo / ".git" / "hooks" / "reference-transaction"
    hook.write_text( '#!/bin/sh\n[ "$1" = prepared ] || exit 0\nwhile read -r old new ref; do case "$ref" in refs/heads/*) exit 1 ;; esac; done\n' )
    hook.chmod( 0o755 )
    with pytest.raises( subprocess.CalledProcessError ):
        _git( repo, "branch", "control" )
    assert dtp.with_ref( str( repo ), repo.new, lambda name: "ran" ) == "ran"


def test_the_tip_flag_prints_the_full_sha_of_the_working_branch_and_contacts_nothing( repo, capsys ):
    runner = Runner()
    assert dtp.main( [ "--tip" ], environ={ "LUPIN_ROOT": str( repo ) }, runner=runner ) == 0
    assert capsys.readouterr().out == f"{repo.new}\n"
    assert runner.calls == [] and not ( repo / "io" ).exists()


def test_this_checkout_holds_a_commit_it_has_and_not_one_it_lacks( repo ):
    assert dtp.holds_commit( str( repo ), repo.old ) is True
    assert dtp.holds_commit( str( repo ), "f" * 40 ) is False


# ── promote ──────────────────────────────────────────────────────────────

def test_a_clean_deploy_and_smoke_promotes( repo ):
    runner = Runner()
    assert dtp.promote( str( repo ), vm_of( runner ), repo.new, repo.old )[ 0 ] == dtp.PROMOTED
    assert runner.calls == [ "deploy", "preflight post", "test-server idle" ]
    assert _git( repo, "for-each-ref", "--format=%(refname)", "refs/heads" ) == "refs/heads/wip-x"


def test_a_failed_deploy_rolls_back_to_the_sha_the_vm_ran_before( repo ):
    runner = Runner( deploy=[ ( 5, "" ), ( 0, "" ) ] )
    result, stage, detail = dtp.promote( str( repo ), vm_of( runner ), repo.new, repo.old )
    assert ( result, stage ) == ( dtp.ROLLED_BACK, "deploy" ) and repo.old[ :12 ] in detail
    assert runner.calls == [ "deploy", "deploy", "preflight post", "test-server idle" ]
    assert runner.refs == [ "refs/promote/test", "refs/promote/test" ]
    assert _git( repo, "rev-parse", "refs/promote/test" ) == repo.old, "the second deploy is the rollback, to the sha the VM ran before"


def test_a_failed_smoke_rolls_back_and_a_failed_rollback_says_so( repo ):
    runner = Runner( **{ "preflight post": [ ( 1, "" ), ( 0, "" ) ] } )
    assert dtp.promote( str( repo ), vm_of( runner ), repo.new, repo.old )[ :2 ] == ( dtp.ROLLED_BACK, "post preflight" )
    runner = Runner( **{ "preflight post": ( 1, "" ) } )
    result, stage, detail = dtp.promote( str( repo ), vm_of( runner ), repo.new, repo.old )
    assert ( result, stage ) == ( dtp.ROLLBACK_FAIL, "post preflight" ) and "also failed at post preflight" in detail
    assert _git( repo, "for-each-ref", "--format=%(refname)", "refs/heads" ) == "refs/heads/wip-x"


def test_no_rollback_is_possible_without_a_known_previous_sha_or_one_this_checkout_holds( repo ):
    for previous in ( None, "f" * 40 ):
        runner = Runner( deploy=( 5, "" ) )
        result, stage, detail = dtp.promote( str( repo ), vm_of( runner ), repo.new, previous )
        assert ( result, stage ) == ( dtp.ROLLBACK_FAIL, "deploy" ) and "no rollback was possible" in detail
        assert runner.calls == [ "deploy" ]


# ── decide: the order of the calls ───────────────────────────────────────

def test_a_stored_sha_settles_the_run_without_starting_or_deploying( repo ):
    runner = Runner( **{ "vm-status": ( 0, "TERMINATED" ) } )
    assert dtp.decide( str( repo ), vm_of( runner ), repo.new, { "last_promoted_sha": repo.new } )[ 0 ] == dtp.UNCHECKED
    assert runner.calls == [ "vm-status" ]


def test_an_unreadable_power_state_ends_the_run_before_anything_is_started( repo ):
    runner = Runner( **{ "vm-status": ( 1, "" ) } )
    assert dtp.decide( str( repo ), vm_of( runner ), repo.new, { } )[ :2 ] == ( dtp.VM_FAILED, "vm-status" )
    assert runner.calls == [ "vm-status" ]


def test_a_vm_that_cannot_be_started_is_put_back_and_reported( repo ):
    runner = Runner( **{ "vm-status": ( 0, "SUSPENDED" ), "vm-start": ( 1, "" ) } )
    assert dtp.decide( str( repo ), vm_of( runner ), repo.new, { } )[ :2 ] == ( dtp.VM_FAILED, "vm-start" )
    assert runner.calls == [ "vm-status", "vm-start", "vm-suspend" ]


def test_a_vm_already_on_the_pick_is_up_to_date_and_its_sha_is_stored( repo ):
    runner = Runner( **{ "vm-status": ( 0, "RUNNING" ), "run": ( 0, repo.new + " stamp" ) } )
    state  = { }
    assert dtp.decide( str( repo ), vm_of( runner ), repo.new, state )[ 0 ] == dtp.UP_TO_DATE
    assert state == { "last_promoted_sha": repo.new} and runner.calls == [ "vm-status", "run", "identity", "preflight post", "test-server idle" ]


def _after_failed_rollback( repo ):
    """The state a failed rollback leaves: new sha on the VM, old sha stored as promoted."""
    return { "last_result" : dtp.ROLLBACK_FAIL, "last_promoted_sha" : repo.old }


def _stamped( repo, **more ):
    """A running VM whose stamp names the new sha, with any extra replies."""
    return Runner( **{ "vm-status" : ( 0, "RUNNING" ), "run" : ( 0, f"{repo.new} 2026-12-16T15:01:55Z x\n" ), **more } )


def test_after_a_failed_rollback_the_build_the_vm_runs_is_smoked_before_it_is_called_up_to_date( repo ):
    runner, state = _stamped( repo ), _after_failed_rollback( repo )
    result, stage, detail = dtp.decide( str( repo ), vm_of( runner ), repo.new, state )
    assert ( result, stage ) == ( dtp.UP_TO_DATE, None ) and "its smoke passed" in detail
    assert "preflight post" in runner.calls and "deploy" not in runner.calls
    assert state[ "last_promoted_sha" ] == repo.new and dtp.SMOKE_OWED not in state


def test_after_a_failed_rollback_a_failing_smoke_records_no_promotion_and_is_tried_again( repo ):
    runner, state = _stamped( repo, **{ "preflight post" : ( 1, "" ) } ), _after_failed_rollback( repo )
    result, stage, detail = dtp.decide( str( repo ), vm_of( runner ), repo.new, state )
    assert ( result, stage ) == ( dtp.ROLLBACK_FAIL, "post preflight" ) and "not recorded as promoted" in detail
    assert "deploy" not in runner.calls
    assert state[ "last_promoted_sha" ] == repo.old and state[ dtp.SMOKE_OWED ] is True


def test_a_smoke_still_owed_survives_a_run_that_overwrote_the_rollback_failure( repo ):
    state = _after_failed_rollback( repo )
    assert dtp.decide( str( repo ), vm_of( Runner( **{ "vm-status" : ( 1, "" ) } ) ), repo.new, state )[ 0 ] == dtp.VM_FAILED
    state[ "last_result" ] = dtp.VM_FAILED
    runner = _stamped( repo )
    assert dtp.decide( str( repo ), vm_of( runner ), repo.new, state )[ 0 ] == dtp.UP_TO_DATE
    assert "preflight post" in runner.calls and dtp.SMOKE_OWED not in state


def test_a_smoke_owed_stops_the_stored_sha_from_settling_the_run_unread( repo ):
    runner, state = _stamped( repo ), { "last_result" : dtp.ROLLBACK_FAIL, "last_promoted_sha" : repo.new }
    assert dtp.decide( str( repo ), vm_of( runner ), repo.new, state )[ 0 ] == dtp.UP_TO_DATE
    assert "preflight post" in runner.calls


@pytest.mark.parametrize( "script, result", [ ( { }, dtp.PROMOTED ), ( { "preflight post" : [ ( 1, "" ), ( 0, "" ) ] }, dtp.ROLLED_BACK ) ] )
def test_a_deploy_that_ends_on_a_smoked_build_clears_the_owed_smoke( repo, script, result ):
    runner = Runner( **{ "vm-status" : ( 0, "RUNNING" ), "run" : ( 0, f"{repo.old} 2026-12-16T15:01:55Z x\n" ), **script } )
    state  = _after_failed_rollback( repo )
    assert dtp.decide( str( repo ), vm_of( runner ), repo.new, state )[ 0 ] == result
    assert dtp.SMOKE_OWED not in state


def test_a_whole_run_after_a_failed_rollback_keeps_the_job_failing_until_the_smoke_passes( repo ):
    folder = _folder( repo )
    folder.mkdir( parents=True, exist_ok=True )
    ( folder / "state.json" ).write_text( json.dumps( _after_failed_rollback( repo ) ) )
    _run( repo, _stamped( repo, **{ "preflight post" : ( 1, "" ) } ), Store() )
    state = load_json_dict( folder / "state.json" )
    assert ( state[ "last_result" ], state[ "last_promoted_sha" ] ) == ( dtp.ROLLBACK_FAIL, repo.old )
    assert load_json_dict( folder / "job-summary.json" )[ "last_attempt" ][ "outcome" ] == "failed"
    _run( repo, _stamped( repo ), Store(), now=SLOT )
    state = load_json_dict( folder / "state.json" )
    assert ( state[ "last_result" ], state[ "last_promoted_sha" ] ) == ( dtp.UP_TO_DATE, repo.new )
    assert load_json_dict( folder / "job-summary.json" )[ "last_attempt" ][ "outcome" ] == "clean"


# ── a build this job never saw pass a smoke (row 84e1c5ea): a hand deploy, or a run killed after its deploy ──

@pytest.mark.parametrize( "extra", [ { }, { "last_result" : dtp.PROMOTED } ] )
def test_a_build_the_job_never_saw_pass_is_smoked_before_it_is_recorded( repo, extra ):
    runner, state = _stamped( repo ), { "last_promoted_sha" : repo.old, **extra }
    result, stage, detail = dtp.decide( str( repo ), vm_of( runner ), repo.new, state )
    assert ( result, stage ) == ( dtp.UP_TO_DATE, None ) and detail.endswith( "its smoke passed" )
    assert runner.calls == [ "vm-status", "run", "identity", "preflight post", "test-server idle" ]
    assert state[ "last_promoted_sha" ] == repo.new


@pytest.mark.parametrize( "replies, stage", [ ( { "preflight post" : ( 1, "" ) }, "post preflight" ), ( { "test-server idle" : ( 2, "" ) }, "test server idle read" ) ] )
def test_an_unseen_build_that_fails_its_smoke_is_not_recorded_and_is_smoked_again( repo, replies, stage ):
    folder = _folder( repo )
    folder.mkdir( parents=True, exist_ok=True )
    ( folder / "state.json" ).write_text( json.dumps( { "last_promoted_sha" : repo.old } ) )
    ( folder / dtp.DEFERRED_TIP ).write_text( f"{repo.new}\n" )
    store = Store()
    for now in ( NOW, SLOT ):
        runner = _stamped( repo, **replies )
        assert _run( repo, runner, store, now=now ) == 1
        assert "preflight post" in runner.calls and "deploy" not in runner.calls
    state = load_json_dict( folder / "state.json" )
    assert ( state[ "last_result" ], state[ "last_promoted_sha" ] ) == ( "smoke-failed", repo.old ) and "behind_since" in state
    attempt = load_json_dict( folder / "job-summary.json" )[ "last_attempt" ]
    assert ( attempt[ "outcome" ], attempt[ "stage" ] ) == ( "failed", stage )
    ( key, row ), = store.rows.items()
    assert key == f"epic:daily-test-promotion-smoke-failed-{repo.new[ :12 ]}" and "failed its smoke" in row[ "title" ]
    assert not ( folder / dtp.DEFERRED_TIP ).exists()


def test_an_unseen_build_whose_smoke_fails_under_a_lapsed_login_waits_for_the_login( repo ):
    runner, state = _stamped( repo, **{ "preflight post" : ( 1, "", LAPSE ) } ), { "last_promoted_sha" : repo.old }
    result, stage, detail = dtp.decide( str( repo ), vm_of( runner ), repo.new, state )
    assert ( result, stage ) == ( dtp.LOGIN_EXPIRED, "post preflight" ) and detail.startswith( "gcloud login expired" )
    assert state[ "last_promoted_sha" ] == repo.old


def test_an_owed_smoke_that_fails_under_a_lapsed_login_stays_a_failed_rollback_and_stays_owed( repo ):
    runner, state = _stamped( repo, **{ "preflight post" : ( 1, "", LAPSE ) } ), _after_failed_rollback( repo )
    result, stage, detail = dtp.decide( str( repo ), vm_of( runner ), repo.new, state )
    assert ( result, stage ) == ( dtp.ROLLBACK_FAIL, "post preflight" )
    assert detail.endswith( "gcloud login expired; run `gcloud auth login` on the dev host" )
    assert state[ dtp.SMOKE_OWED ] is True and state[ "last_promoted_sha" ] == repo.old


@pytest.mark.parametrize( "script, result", [
    ( { "deploy" : ( 1, "VM_DIRTY_REFUSED: the tree has local changes\n" ) }, dtp.DIRTY_REFUSED ),
    ( { "preflight post" : ( 1, "" ) }, dtp.ROLLBACK_FAIL ),
] )
def test_a_deploy_that_ends_on_no_smoked_build_keeps_the_owed_smoke( repo, script, result ):
    runner = Runner( **{ "vm-status" : ( 0, "RUNNING" ), "run" : ( 0, f"{repo.old} 2026-12-16T15:01:55Z x\n" ), **script } )
    state  = _after_failed_rollback( repo )
    assert dtp.decide( str( repo ), vm_of( runner ), repo.new, state )[ 0 ] == result
    assert state[ dtp.SMOKE_OWED ] is True


# ── the app server must have loaded the build the stamp names: a run killed between the stamp and the restart ──

STAMPED_AT = "2026-12-16T15:01:55Z"


def _identity( **record ):
    """The wrapper's echo line, then what GET /api/code-identity answered."""
    return 0, "[lupin-vm] + gcloud compute ssh x --command curl\n" + json.dumps( record )


@pytest.mark.parametrize( "reply", [
    _identity( git_sha="0" * 9, imported_at="2026-12-16T16:00:00+00:00" ),       # the old process: another sha, whatever its load time
    _identity( git_sha="unavailable", imported_at="2026-12-16T15:01:00+00:00" ),  # no sha, loaded before the stamp was written
    _identity( git_sha="", imported_at="2026-12-16T16:00:00+00:00" ),
    _identity( git_sha=None ),
    _identity( git_sha="unavailable" ),
    _identity( git_sha="unavailable", imported_at="2026-12-16T16:00:00" ),
    ( 0, "<html>Not Found</html>" ),
    ( 0, "{ broken" ),
    ( 7, "" ),
] )
def test_a_server_that_has_not_loaded_the_stamped_build_is_deployed_to( repo, reply ):
    runner, state = _stamped( repo, identity=reply ), { "last_promoted_sha" : repo.old }
    vm = vm_of( runner )
    result, _stage, detail = dtp.decide( str( repo ), vm, repo.new, state )
    assert result == dtp.PROMOTED and "had not loaded it" in detail
    assert runner.calls.count( "deploy" ) == 1 and state[ "last_promoted_sha" ] == repo.new
    assert "code-identity" in vm.saved[ 0 ], "what the server said is kept in a file"


def test_a_stale_server_after_a_failed_rollback_is_deployed_to_and_the_debt_is_paid( repo ):
    runner, state = _stamped( repo, identity=_identity( git_sha="0" * 9 ) ), _after_failed_rollback( repo )
    assert dtp.decide( str( repo ), vm_of( runner ), repo.new, state )[ 0 ] == dtp.PROMOTED
    assert "deploy" in runner.calls and dtp.SMOKE_OWED not in state


@pytest.mark.parametrize( "failing, stage", [ ( { "preflight post" : ( 1, "" ) }, "post preflight" ), ( { "deploy" : ( 5, "" ) }, "deploy" ) ] )
def test_a_redeploy_of_the_stamped_build_that_fails_is_not_rolled_back_to_itself( repo, failing, stage ):
    runner = _stamped( repo, identity=_identity( git_sha="0" * 9 ), **failing )
    state  = { "last_promoted_sha" : repo.new }
    result, got, detail = dtp.decide( str( repo ), vm_of( runner ), repo.new, state )
    assert ( result, got ) == ( dtp.SMOKE_FAILED, stage ) and "nothing to roll back to" in detail
    assert runner.calls.count( "deploy" ) == 1 and "last_promoted_sha" not in state


def test_a_stale_server_on_a_busy_vm_defers_and_records_nothing( repo ):
    runner = _stamped( repo, identity=_identity( git_sha="0" * 9 ), **{ "test-server idle" : ( 1, "" ) } )
    state  = { "last_promoted_sha" : repo.new }
    assert dtp.decide( str( repo ), vm_of( runner ), repo.new, state )[ :2 ] == ( dtp.DEFERRED, "venue" )
    assert "deploy" not in runner.calls and "last_promoted_sha" not in state


def test_with_no_sha_from_the_server_a_load_after_the_stamp_passes( repo ):
    runner, state = _stamped( repo, identity=_identity( git_sha="unavailable", imported_at="2026-12-16T15:02:30+00:00" ) ), { }
    assert dtp.decide( str( repo ), vm_of( runner ), repo.new, state )[ 0 ] == dtp.UP_TO_DATE
    assert state[ "last_promoted_sha" ] == repo.new


# ── the stored sha equals the tip: a running VM is still asked ──

def test_a_stored_sha_on_a_running_vm_asks_what_the_app_server_loaded( repo ):
    runner, state = _stamped( repo ), { "last_promoted_sha" : repo.new }
    result, stage, detail = dtp.decide( str( repo ), vm_of( runner ), repo.new, state )
    assert ( result, stage ) == ( dtp.UP_TO_DATE, None ) and "has loaded it" in detail
    assert runner.calls == [ "vm-status", "run", "identity" ] and state[ "last_promoted_sha" ] == repo.new


@pytest.mark.parametrize( "record", [ { "git_sha" : "0" * 9 }, { "git_sha" : "unavailable", "imported_at" : "2026-12-16T15:00:00+00:00" } ] )
def test_a_stored_sha_the_server_has_not_loaded_is_deployed( repo, record ):
    runner, state = _stamped( repo, identity=_identity( **record ) ), { "last_promoted_sha" : repo.new }
    assert dtp.decide( str( repo ), vm_of( runner ), repo.new, state )[ 0 ] == dtp.PROMOTED
    assert runner.calls.count( "deploy" ) == 1 and state[ "last_promoted_sha" ] == repo.new


def test_a_stored_sha_with_a_stamp_naming_another_build_is_deployed( repo ):
    runner = Runner( **{ "vm-status" : ( 0, "RUNNING" ), "run" : ( 0, f"{repo.old} {STAMPED_AT} x\n" ) } )
    state  = { "last_promoted_sha" : repo.new }
    result, _stage, detail = dtp.decide( str( repo ), vm_of( runner ), repo.new, state )
    assert result == dtp.PROMOTED and "had not loaded" not in detail
    assert runner.calls.count( "deploy" ) == 1 and "identity" not in runner.calls


def test_a_stored_sha_starts_no_vm_and_says_it_was_not_checked( repo ):
    runner, state = Runner( **{ "vm-status" : ( 0, "SUSPENDED" ) } ), { "last_promoted_sha" : repo.new }
    result, _stage, detail = dtp.decide( str( repo ), vm_of( runner ), repo.new, state )
    assert result == dtp.UNCHECKED and "was not checked" in detail and runner.calls == [ "vm-status" ]
    assert state[ dtp.IDENTITY_OWED ] == repo.new and dtp.SUMMARY_OF[ result ] == "carried"


@pytest.mark.parametrize( "replies, stage", [ ( { "vm-status" : ( 1, "" ) }, "vm-status" ), ( { "vm-status" : ( 0, "RUNNING" ), "run" : ( 1, "" ) }, "vm-sha" ) ] )
def test_a_stored_sha_on_a_vm_that_cannot_be_read_is_unreachable( repo, replies, stage ):
    state = { "last_promoted_sha" : repo.new }
    assert dtp.decide( str( repo ), vm_of( Runner( **replies ) ), repo.new, state )[ :2 ] == ( dtp.VM_FAILED, stage )
    assert state[ "last_promoted_sha" ] == repo.new


# captured from the test VM on 16 Dec 2026, 13:2x EST: its container cannot read a sha, so the load time is what decides there
VM_ANSWER = ( '{"git_sha":"unavailable","git_branch":"unavailable","git_sha_source":"unavailable: git could not read a HEAD sha at /var/lupin",'
              '"imported_at":"2026-12-16T15:03:49.304455+00:00","pid":1}\n' )


@pytest.mark.parametrize( "stamped_at, loaded", [ ( "2026-12-16T15:01:55Z", True ), ( "2026-12-16T15:04:00Z", False ) ] )
def test_the_answer_the_test_vm_really_gives_is_judged_by_its_load_time( stamped_at, loaded ):
    assert dtp.reads_as_loaded( VM_ANSWER, "26cae136ec397ba44bd70941cf7804efb752cf5c", stamped_at ) is loaded


def test_a_skipped_check_reads_carried_and_stays_owed_until_a_run_finds_the_vm_running( repo ):
    folder = _folder( repo )
    folder.mkdir( parents=True, exist_ok=True )
    ( folder / "state.json" ).write_text( json.dumps( { "last_promoted_sha" : repo.new } ) )
    assert _run( repo, Runner( **{ "vm-status" : ( 0, "SUSPENDED" ) } ), Store() ) == 0
    assert load_json_dict( folder / "state.json" )[ dtp.IDENTITY_OWED ] == repo.new
    assert load_json_dict( folder / "job-summary.json" )[ "last_attempt" ][ "outcome" ] == "carried"
    runner = _stamped( repo )
    assert _run( repo, runner, Store(), now=SLOT ) == 0 and "identity" in runner.calls
    assert dtp.IDENTITY_OWED not in load_json_dict( folder / "state.json" )
    assert load_json_dict( folder / "job-summary.json" )[ "last_attempt" ][ "outcome" ] == "clean"


@pytest.mark.parametrize( "stamp", [ "old", "new" ] )
def test_a_deploy_or_a_smoked_read_settles_an_owed_check( repo, stamp ):
    runner = Runner( **{ "vm-status" : ( 0, "RUNNING" ), "run" : ( 0, f"{getattr( repo, stamp )} {STAMPED_AT} x\n" ) } )
    state  = { "last_promoted_sha" : repo.old, dtp.IDENTITY_OWED : repo.old }
    assert dtp.decide( str( repo ), vm_of( runner ), repo.new, state )[ 0 ] in ( dtp.PROMOTED, dtp.UP_TO_DATE )
    assert dtp.IDENTITY_OWED not in state


def test_the_identity_is_read_from_the_app_port_and_a_loaded_build_that_fails_its_smoke_is_not_redeployed( repo ):
    assert dtp.IDENTITY_COMMAND.endswith( "http://localhost:7999/api/code-identity" )
    runner = _stamped( repo, **{ "preflight post" : ( 1, "" ) } )
    assert dtp.decide( str( repo ), vm_of( runner ), repo.new, { } )[ 0 ] == dtp.SMOKE_FAILED
    assert "deploy" not in runner.calls


def test_a_sha_that_cannot_be_read_from_the_vm_is_a_failure_and_the_vm_is_put_back( repo ):
    runner = Runner( **{ "vm-status": ( 0, "SUSPENDED" ), "run": ( 1, "" ) } )
    assert dtp.decide( str( repo ), vm_of( runner ), repo.new, { } )[ :2 ] == ( dtp.VM_FAILED, "vm-sha" )
    assert runner.calls == [ "vm-status", "vm-start", "run", "vm-suspend" ]


@pytest.mark.parametrize( "reply", [ "", "[lupin-vm] + gcloud compute ssh x --command cat y || true\n", "not-a-sha stamp\n" ] )
def test_a_vm_that_answers_with_no_sha_stamp_is_its_own_result_and_nothing_is_deployed( repo, reply ):
    runner = Runner( **{ "vm-status": ( 0, "SUSPENDED" ), "run": ( 0, reply ) } )
    result, stage, detail = dtp.decide( str( repo ), vm_of( runner ), repo.new, { } )
    assert ( result, stage ) == ( dtp.NO_STAMP, "vm-sha" )
    # push-bundle --checkout would stamp without building or restarting, and the next run would call that tip promoted
    assert dtp.VM_DEPLOYED in detail and detail.endswith( f"restore it with {dtp.VM_SCRIPT} deploy <branch>" )
    assert "push-bundle" not in detail
    assert runner.calls == [ "vm-status", "vm-start", "run", "vm-suspend" ]


@pytest.mark.parametrize( "idle", [ 1, 2 ] )
def test_a_busy_or_unknown_test_server_defers_the_run_without_a_deploy( repo, idle ):
    runner = Runner( **{ "vm-status": ( 0, "RUNNING" ), "run": ( 0, repo.old ), "test-server idle": ( idle, "" ) } )
    assert dtp.decide( str( repo ), vm_of( runner ), repo.new, { } )[ :2 ] == ( dtp.DEFERRED, "venue" )
    assert "deploy" not in runner.calls


def test_a_full_promotion_from_a_suspended_vm_makes_these_calls_in_this_order( repo ):
    runner = Runner( **{ "vm-status": ( 0, "SUSPENDED" ), "run": ( 0, repo.old ) } )
    state  = { }
    assert dtp.decide( str( repo ), vm_of( runner ), repo.new, state )[ 0 ] == dtp.PROMOTED
    assert runner.calls == [ "vm-status", "vm-start", "run", "test-server idle", "run", "run", "deploy", "preflight post", "test-server idle", "vm-suspend" ]
    assert state[ "last_promoted_sha" ] == repo.new


SENT = "[bounce-warn] warning sent to 3 recipient(s)."


class AppRunner( Runner ):
    """
    A Runner for a VM one build behind.

    It answers the sha read, the busy probe and the warning apart, and keeps the argv lists.
    """

    def __init__( self, repo, busy=0, warn=( 1, SENT ), **replies ):
        super().__init__( **{ "vm-status": ( 0, "RUNNING" ), "sha": ( 0, repo.old ), "busy": ( busy, "" ), "warn": warn, **replies } )
        self.argvs = []

    def __call__( self, argv, timeout ):
        self.argvs.append( argv )
        if argv[ 1 ] != "run": return super().__call__( argv, timeout )
        kind = "busy" if "bounce_busy_probe.py" in argv[ 2 ] else "warn" if "bounce_dev_warn.py" in argv[ 2 ] else "sha"
        return super().__call__( [ argv[ 0 ], kind ], timeout )

    def deploys( self ):
        return [ argv for argv in self.argvs if argv[ 1 ] == "deploy" ]


def test_a_job_on_the_app_server_defers_the_run_with_no_warning_and_no_deploy( repo ):
    runner = AppRunner( repo, busy=dtp.APP_BUSY_EXIT )
    assert dtp.decide( str( repo ), vm_of( runner, root=repo ), repo.new, { } )[ :2 ] == ( dtp.DEFERRED, "app-busy" )
    assert runner.calls == [ "vm-status", "sha", "test-server idle", "busy" ]


@pytest.mark.parametrize( "answer", [ 0, 20, 127, 255 ] )
def test_an_idle_or_silent_app_server_does_not_hold_a_deploy_up( repo, answer ):
    runner = AppRunner( repo, busy=answer )
    assert dtp.decide( str( repo ), vm_of( runner, root=repo ), repo.new, { } )[ 0 ] == dtp.PROMOTED


@pytest.mark.parametrize( "code", [ 0, 1 ] )
def test_the_seats_are_warned_and_the_restart_waits_two_minutes_from_then( repo, code ):
    runner = AppRunner( repo, warn=( code, SENT ) )
    result, _, detail = dtp.decide( str( repo ), vm_of( runner, root=repo ), repo.new, { } )
    assert result == dtp.PROMOTED and "could not be warned" not in detail
    assert runner.calls.index( "busy" ) < runner.calls.index( "warn" ) < runner.calls.index( "deploy" )
    assert runner.deploys()[ 0 ][ -2: ] == [ "--restart-not-before", "1121" ]      # clock 1000.5, rounded up, plus 120


@pytest.mark.parametrize( "warn, said", [ ( ( 0, "[bounce-warn] no active sessions to warn (filtered_out=0). Proceeding." ), False ), ( ( 1, "" ), True ), ( ( 2, "" ), True ), ( ( 255, "" ), True ) ] )
def test_with_nobody_warned_the_deploy_does_not_wait( repo, warn, said ):
    runner = AppRunner( repo, warn=warn )
    result, _, detail = dtp.decide( str( repo ), vm_of( runner, root=repo ), repo.new, { } )
    assert result == dtp.PROMOTED and ( "could not be warned" in detail ) is said
    assert "--restart-not-before" not in runner.deploys()[ 0 ]


def test_a_rollback_asks_nothing_again_and_its_wait_is_already_over( repo ):
    runner = AppRunner( repo, warn=( 0, SENT ), deploy=[ ( 5, "" ), ( 0, "" ) ] )
    assert dtp.decide( str( repo ), vm_of( runner, root=repo ), repo.new, { } )[ 0 ] == dtp.ROLLED_BACK
    assert ( runner.calls.count( "busy" ), runner.calls.count( "warn" ), len( runner.deploys() ) ) == ( 1, 1, 2 )


def test_the_commands_run_on_the_vm_hand_the_scripts_their_settings( repo, tmp_path ):
    # The commands are run as the VM's shell would run them, with its folder and home moved and stand-in scripts.
    runner = AppRunner( repo )
    dtp.decide( str( repo ), vm_of( runner, root=repo ), repo.new, { } )
    commands = [ argv[ 2 ] for argv in runner.argvs if argv[ 1 ] == "run" and "src/scripts/" in argv[ 2 ] ]
    root, python = tmp_path / "vm", tmp_path / "home" / ".venv-lupin-mcp" / "bin" / "python"
    ( root / "src" / "scripts" ).mkdir( parents=True )
    python.parent.mkdir( parents=True )
    python.symlink_to( sys.executable )
    names = ( "LUPIN_ROOT", "PYTHONPATH", "BOUNCE_MINUTES_AHEAD", "BOUNCE_REASON" )
    for script in ( "bounce_busy_probe.py", "bounce_dev_warn.py" ):
        ( root / "src" / "scripts" / script ).write_text( f"import os\nprint( [ os.environ.get( n ) for n in { names } ] )\n" )
    seen = [ ]
    for command in commands:
        assert command.count( "/mnt/lupin-data/lupin" ) == 1
        done = subprocess.run( [ "bash", "-c", command.replace( "/mnt/lupin-data/lupin", str( root ) ) ], capture_output=True, text=True, env={ "PATH": os.environ[ "PATH" ], "HOME": str( tmp_path / "home" ) } )
        assert done.returncode == 0, done.stderr
        seen.append( done.stdout.strip() )
    assert seen == [ str( [ str( root ), f"{root}/src", None, None ] ), str( [ str( root ), f"{root}/src", "2", "a new build is being deployed" ] ) ]


def test_a_failed_promotion_does_not_store_the_sha( repo ):
    runner = Runner( **{ "vm-status": ( 0, "RUNNING" ), "run": ( 0, repo.old ), "deploy": [ ( 5, "" ), ( 0, "" ) ] } )
    state  = { }
    assert dtp.decide( str( repo ), vm_of( runner ), repo.new, state )[ 0 ] == dtp.ROLLED_BACK
    assert "last_promoted_sha" not in state


def test_no_call_carries_a_credential_word( repo ):
    class Spy( Runner ):
        def __call__( self, argv, timeout ):
            self.argv = getattr( self, "argv", [] ) + [ argv ]
            return super().__call__( argv, timeout )

    runner = Spy( **{ "vm-status": ( 0, "SUSPENDED" ), "run": ( 0, repo.old ) } )
    dtp.decide( str( repo ), vm_of( runner ), repo.new, { } )
    words = " ".join( " ".join( argv ) for argv in runner.argv ).lower()
    assert runner.argv and not any( bad in words for bad in ( "password", "token", "secret", "authorization", "curl", "api-key", "apikey" ) )


# ── run: records, rows, lock, check ──────────────────────────────────────

def _run( repo, runner, store, now=NOW, trigger="cron", check=False ):
    return dtp.run( str( repo ), now, trigger, dtp.BRANCH_CURRENT, vm_of( runner, root=repo ), store, "mr radio", ZONE, check )


def _folder( repo ):
    return pathlib.Path( repo ) / "io" / "jobs" / "test-promotion"


def test_a_promotion_writes_a_clean_record_and_state_and_files_nothing( repo ):
    store = Store()
    code  = _run( repo, Runner( **{ "vm-status": ( 0, "RUNNING" ), "run": ( 0, repo.old ) } ), store )
    record, state = js.read_summary( _folder( repo ) / "job-summary.json" ), load_json_dict( _folder( repo ) / "state.json" )
    assert code == 0 and store.rows == { }
    assert record[ "last_attempt" ][ "outcome" ] == "clean" and record[ "last_attempt" ][ "mode" ] == dtp.PROMOTED
    assert state[ "last_promoted_sha" ] == repo.new and state[ "last_result" ] == dtp.PROMOTED and "behind_since" not in state


@pytest.mark.parametrize( "trigger", [ "cron", "boot", "hand", "landing" ] )
def test_a_promotion_by_any_trigger_records_when_it_deployed( repo, trigger ):
    _run( repo, Runner( **{ "vm-status": ( 0, "RUNNING" ), "run": ( 0, repo.old ) } ), Store(), trigger=trigger )
    state = load_json_dict( _folder( repo ) / "state.json" )
    assert state[ "last_promoted_at" ] == int( NOW.timestamp() )


def test_a_run_that_deploys_nothing_records_no_deploy_time( repo ):
    _run( repo, Runner( **{ "vm-status": ( 0, "RUNNING" ), "run": ( 0, repo.new ) } ), Store() )
    state = load_json_dict( _folder( repo ) / "state.json" )
    assert state[ "last_result" ] == dtp.UP_TO_DATE and "last_promoted_at" not in state


def test_a_second_run_on_the_same_sha_is_up_to_date_with_no_vm_call( repo ):
    _run( repo, Runner( **{ "vm-status": ( 0, "RUNNING" ), "run": ( 0, repo.old ) } ), Store() )
    runner = Runner( **{ "vm-status": ( 0, "TERMINATED" ) } )
    assert _run( repo, runner, Store() ) == 0 and runner.calls == [ "auth", "vm-status" ], "the login check and the power state"
    assert js.read_summary( _folder( repo ) / "job-summary.json" )[ "last_attempt" ][ "mode" ] == dtp.UNCHECKED


def test_a_rolled_back_promotion_files_exactly_one_row_even_when_it_repeats( repo ):
    store  = Store()
    script = { "vm-status": ( 0, "RUNNING" ), "run": ( 0, repo.old ), "deploy": [ ( 5, "" ), ( 0, "" ), ( 5, "" ), ( 0, "" ) ] }
    assert _run( repo, Runner( **script ), store ) == 1
    assert list( store.rows ) == [ "epic:daily-test-promotion-failed-" + repo.new[ :12 ] ]
    assert _run( repo, Runner( **script ), store ) == 1
    assert len( store.rows ) == 1, "the same fault on the next day is the same row"
    record = js.read_summary( _folder( repo ) / "job-summary.json" )[ "last_attempt" ]
    assert record[ "outcome" ] == "failed" and record[ "stage" ] == "deploy" and "row already_filed" in record[ "evidence" ]


def test_a_failed_rollback_files_the_urgent_row_and_an_unreachable_vm_its_own( repo ):
    store = Store()
    assert _run( repo, Runner( **{ "vm-status": ( 0, "RUNNING" ), "run": ( 0, repo.old ), "deploy": ( 5, "" ) } ), store ) == 1
    assert list( store.rows ) == [ "epic:daily-test-promotion-rollback-failed-" + repo.new[ :12 ] ]
    store = Store()
    assert _run( repo, Runner( **{ "vm-status": ( 1, "" ) } ), store ) == 1
    assert list( store.rows ) == [ "epic:daily-test-promotion-vm-unreachable-" + repo.new[ :12 ] ]


def test_a_row_the_store_cannot_take_is_named_in_the_record( repo ):
    assert _run( repo, Runner( **{ "vm-status": ( 1, "" ) } ), Store( probe_ok=False ) ) == 1
    assert "row queued_for_retry" in js.read_summary( _folder( repo ) / "job-summary.json" )[ "last_attempt" ][ "evidence" ]


def test_deferrals_for_three_days_file_one_stale_row_and_never_a_second_in_the_same_stretch( repo ):
    store  = Store()
    script = { "vm-status": ( 0, "RUNNING" ), "run": ( 0, repo.old ), "test-server idle": ( 1, "" ) }
    days   = [ NOW + datetime.timedelta( days=n ) for n in range( 5 ) ]
    codes  = [ _run( repo, Runner( **script ), store, now=day ) for day in days ]
    assert codes == [ 0 ] * 5, "a deferral is not a failure"
    stale  = [ key for key in store.rows if "-stale-" in key ]
    assert stale == [ "epic:daily-test-promotion-stale-2026-11-14" ], "one row, named for the day the stretch began"
    state = load_json_dict( _folder( repo ) / "state.json" )
    assert state[ "stale_filed_for" ] == state[ "behind_since" ]
    assert js.read_summary( _folder( repo ) / "job-summary.json" )[ "last_attempt" ][ "outcome" ] == "carried"


def test_a_promotion_after_a_stretch_behind_clears_the_stretch( repo ):
    store = Store()
    _run( repo, Runner( **{ "vm-status": ( 0, "RUNNING" ), "run": ( 0, repo.old ), "test-server idle": ( 1, "" ) } ), store )
    assert "behind_since" in load_json_dict( _folder( repo ) / "state.json" )
    _run( repo, Runner( **{ "vm-status": ( 0, "RUNNING" ), "run": ( 0, repo.old ) } ), store, now=NOW + datetime.timedelta( days=1 ) )
    assert "behind_since" not in load_json_dict( _folder( repo ) / "state.json" )


def test_a_boot_after_the_slot_was_served_records_a_skip_and_a_boot_after_a_missed_slot_runs( repo ):
    first = Runner( **{ "vm-status": ( 0, "RUNNING" ), "run": ( 0, repo.old ) } )
    _run( repo, first, Store(), now=SLOT + datetime.timedelta( seconds=5 ) )
    state_before = ( _folder( repo ) / "state.json" ).read_text()
    runner = Runner()
    late = SLOT + datetime.timedelta( hours=3 )
    assert _run( repo, runner, Store(), now=late, trigger="boot" ) == 0
    summary = js.read_summary( _folder( repo ) / "job-summary.json" )
    attempt = summary[ "last_attempt" ]
    assert runner.calls == [] and ( _folder( repo ) / "state.json" ).read_text() == state_before
    assert ( attempt[ "outcome" ], attempt[ "mode" ], attempt[ "trigger" ], attempt[ "started_at" ] ) == ( "skipped", "caught-up", "boot", js.iso_now( late ) )
    assert attempt[ "evidence" ] == "an attempt is already recorded since the 19:00 slot"
    assert summary[ "recent" ][ -1 ][ "outcome" ] == "skipped" and len( summary[ "recent" ] ) == 2
    next_morning = SLOT + datetime.timedelta( hours=15 )
    ran = Runner( **{ "vm-status": ( 0, "RUNNING" ), "run": ( 0, repo.new ) } )
    assert _run( repo, ran, Store(), now=next_morning + datetime.timedelta( days=1 ), trigger="boot" ) == 0
    assert js.read_summary( _folder( repo ) / "job-summary.json" )[ "last_attempt" ][ "trigger" ] == "boot"


def test_a_boot_after_a_failed_run_in_the_same_slot_keeps_the_failed_last_attempt_and_adds_the_skip( repo ):
    down = Runner( **{ "vm-status": ( 1, "" ) } )
    assert _run( repo, down, Store(), now=SLOT + datetime.timedelta( seconds=5 ) ) == 1
    state_before = ( _folder( repo ) / "state.json" ).read_text()
    assert _run( repo, Runner(), Store(), now=SLOT + datetime.timedelta( hours=3 ), trigger="boot" ) == 0
    summary = js.read_summary( _folder( repo ) / "job-summary.json" )
    assert summary[ "last_attempt" ][ "outcome" ] == "failed" and summary[ "last_attempt" ][ "trigger" ] == "cron"
    assert [ r[ "outcome" ] for r in summary[ "recent" ] ] == [ "failed", "skipped" ] and summary[ "consecutive_failures" ] == 1
    assert ( _folder( repo ) / "state.json" ).read_text() == state_before


def test_a_second_run_that_finds_the_lock_held_exits_without_touching_the_vm( repo ):
    _folder( repo ).mkdir( parents=True )
    with open( _folder( repo ) / "run.lock", "w" ) as held:
        fcntl.flock( held, fcntl.LOCK_EX )
        runner = Runner()
        assert _run( repo, runner, Store() ) == 0 and runner.calls == []
    assert not ( _folder( repo ) / "job-summary.json" ).exists()


def _deferred_mark( repo ):
    """The sha in the watcher's retry mark, or None when there is no mark."""
    path = _folder( repo ) / "deferred-tip"
    return path.read_text().strip() if path.exists() else None


def test_a_deferred_run_leaves_a_retry_mark_that_the_run_which_settles_it_removes( repo ):
    busy = { "vm-status": ( 0, "RUNNING" ), "run": ( 0, repo.old ), "test-server idle": ( 1, "" ) }
    assert _run( repo, Runner( **busy ), Store() ) == 0 and _deferred_mark( repo ) == repo.new
    assert _run( repo, Runner( **{ "vm-status": ( 0, "RUNNING" ), "run": ( 0, repo.old ) } ), Store() ) == 0
    assert _deferred_mark( repo ) is None


def test_a_run_that_finds_the_lock_held_leaves_the_retry_mark( repo ):
    _folder( repo ).mkdir( parents=True )
    with open( _folder( repo ) / "run.lock", "w" ) as held:
        fcntl.flock( held, fcntl.LOCK_EX )
        assert _run( repo, Runner(), Store() ) == 0
    assert _deferred_mark( repo ) == repo.new


@pytest.mark.parametrize( "script, result", [
    ( { "vm-status": ( 0, "RUNNING" ), "deploy": [ ( 5, "" ), ( 0, "" ) ] }, dtp.ROLLED_BACK ),
    ( { "vm-status": ( 0, "RUNNING" ), "deploy": ( 5, "" ) }, dtp.ROLLBACK_FAIL ),
] )
def test_a_failed_run_leaves_no_retry_mark_and_removes_one_for_its_own_commit( repo, script, result ):
    _folder( repo ).mkdir( parents=True )
    ( _folder( repo ) / "deferred-tip" ).write_text( repo.new + " unreachable\n" )
    assert _run( repo, Runner( run=( 0, repo.old ), **script ), Store() ) == 1
    assert load_json_dict( _folder( repo ) / "state.json" )[ "last_result" ] == result
    assert _deferred_mark( repo ) is None


@pytest.mark.parametrize( "script, stage", [
    ( { "vm-status": ( 1, "" ) }, "vm-status" ),
    ( { "vm-status": ( 0, "TERMINATED" ), "vm-start": ( 1, "" ) }, "vm-start" ),
    ( { "vm-status": ( 0, "RUNNING" ), "run": ( 1, "" ) }, "vm-sha" ),
] )
def test_an_unreachable_vm_leaves_a_retry_mark_saying_so_which_the_run_that_reaches_it_removes( repo, script, stage ):
    assert _run( repo, Runner( **script ), Store() ) == 1
    assert js.read_summary( _folder( repo ) / "job-summary.json" )[ "last_attempt" ][ "stage" ] == stage
    assert _deferred_mark( repo ) == repo.new + " unreachable"
    assert _run( repo, Runner( **{ "vm-status": ( 0, "RUNNING" ), "run": ( 0, repo.old ) } ), Store() ) == 0
    assert _deferred_mark( repo ) is None


NO_STAMP_VM = { "vm-status": ( 0, "RUNNING" ), "run": ( 0, "" ) }


def test_a_missing_stamp_fails_the_run_and_leaves_no_retry_mark( repo ):
    _folder( repo ).mkdir( parents=True )
    ( _folder( repo ) / "deferred-tip" ).write_text( repo.new + " unreachable\n" )
    assert _run( repo, Runner( **NO_STAMP_VM ), Store() ) == 1
    attempt = js.read_summary( _folder( repo ) / "job-summary.json" )[ "last_attempt" ]
    assert ( attempt[ "outcome" ], attempt[ "stage" ], attempt[ "failure" ] ) == ( "failed", "vm-sha", "vm-no-stamp" )
    assert _deferred_mark( repo ) is None


def test_a_missing_stamp_files_one_row_for_the_stretch_however_many_tips_land( repo ):
    store = Store()
    _run( repo, Runner( **NO_STAMP_VM ), store )
    _git( repo, "commit", "-q", "--allow-empty", "-m", "three" )
    for days in ( 1, 4 ): _run( repo, Runner( **NO_STAMP_VM ), store, now=NOW + datetime.timedelta( days=days ) )
    assert list( store.rows ) == [ "epic:daily-test-promotion-vm-no-stamp-2026-11-14" ]
    assert "no sha stamp" in store.rows[ "epic:daily-test-promotion-vm-no-stamp-2026-11-14" ][ "title" ]


def test_a_run_leaves_another_commits_retry_mark_alone( repo ):
    _folder( repo ).mkdir( parents=True )
    ( _folder( repo ) / "deferred-tip" ).write_text( "f" * 40 + "\n" )
    assert _run( repo, Runner( **{ "vm-status": ( 0, "RUNNING" ), "run": ( 0, repo.old ) } ), Store() ) == 0
    assert _deferred_mark( repo ) == "f" * 40


def test_check_changes_nothing_and_does_not_touch_the_vm( repo, capsys ):
    runner = Runner()
    assert _run( repo, runner, None, check=True ) == 0
    out = capsys.readouterr().out
    assert runner.calls == [] and repo.new[ :12 ] in out and "the VM is not contacted" in out and "due for cron" in out
    assert not ( _folder( repo ) / "state.json" ).exists() and not ( _folder( repo ) / "job-summary.json" ).exists()


def test_check_says_not_due_for_a_boot_whose_slot_was_served( repo, capsys ):
    _folder( repo ).mkdir( parents=True )
    ( _folder( repo ) / "state.json" ).write_text( json.dumps( { "last_attempt_at": "2026-11-14T18:00:05-05:00" } ) )
    _run( repo, Runner(), None, trigger="boot", check=True )
    assert "not due for boot" in capsys.readouterr().out


# ── main and the registry ────────────────────────────────────────────────

def test_main_builds_the_vm_and_the_live_store_and_maps_reboot_to_boot( repo, monkeypatch ):
    built = []

    class FakeLive( Store ):
        def __init__( self ):
            super().__init__()
            built.append( self )

    monkeypatch.setattr( filing, "LiveStore", FakeLive )
    runner = Runner( **{ "vm-status": ( 0, "RUNNING" ), "run": ( 0, repo.new ) } )
    assert dtp.main( [ "--trigger", "reboot", "--owner", "someone" ], environ={ "LUPIN_ROOT": str( repo ) }, runner=runner, now=NOW, config=Config() ) == 0
    assert len( built ) == 1 and runner.calls == [ "auth", "vm-status", "run", "identity", "preflight post", "test-server idle" ]
    assert js.read_summary( _folder( repo ) / "job-summary.json" )[ "last_attempt" ][ "trigger" ] == "boot"


def test_a_run_started_by_a_landing_is_recorded_as_landing_and_not_as_hand( repo ):
    runner = Runner( **{ "vm-status": ( 0, "RUNNING" ), "run": ( 0, repo.new ) } )
    assert dtp.main( [ "--trigger", "landing", "--owner", "someone" ], environ={ "LUPIN_ROOT": str( repo ) }, runner=runner, store=Store(), now=NOW, config=Config() ) == 0
    assert js.read_summary( _folder( repo ) / "job-summary.json" )[ "last_attempt" ][ "trigger" ] == "landing"


def test_with_no_owner_flag_the_failure_rows_go_to_the_registry_owner_as_the_stores_persona_key( repo, monkeypatch ):
    store = Store()
    monkeypatch.setattr( filing, "LiveStore", lambda: store )
    root  = os.environ.get( "LUPIN_ROOT", os.getcwd() )
    shipped = next( j[ "owner" ] for j in json.loads( ( pathlib.Path( root ) / "src/conf/job-registry.json" ).read_text() )[ "jobs" ] if j[ "job" ] == "test-promotion" )
    assert shipped == "mr-radio" and dtp.registry_owner( root ) == "mr radio"      # the registry's slug and the store's key are one persona
    ( repo / "src" / "conf" ).mkdir( parents=True )
    ( repo / "src" / "conf" / "job-registry.json" ).write_text( ( pathlib.Path( root ) / "src/conf/job-registry.json" ).read_text() )
    runner = Runner( **{ "vm-status": ( 0, "RUNNING" ), "run": ( 0, repo.old ), "deploy": [ ( 5, "" ), ( 0, "" ) ] } )
    assert dtp.main( [], environ={ "LUPIN_ROOT": str( repo ) }, runner=runner, now=NOW, config=Config() ) == 1
    row = next( iter( store.rows.values() ) )
    assert row[ "owner_persona" ] == row[ "accountable_manager" ] == "mr radio" and row[ "created_by" ] == "mr radio (test-promotion)"


def test_a_registry_with_no_entry_for_this_job_refuses_to_pick_an_owner( tmp_path ):
    ( tmp_path / "src" / "conf" ).mkdir( parents=True )
    ( tmp_path / "src" / "conf" / "job-registry.json" ).write_text( json.dumps( { "schema": "job-registry/1", "defaults": {}, "jobs": [] } ) )
    with pytest.raises( ValueError, match="no test-promotion entry" ): dtp.registry_owner( str( tmp_path ) )


def test_main_with_check_builds_no_store_and_takes_the_root_from_the_project_when_the_environment_has_none( repo, monkeypatch, capsys ):
    monkeypatch.setattr( dtp.cu, "get_project_root", lambda: str( repo ) )
    assert dtp.main( [ "--check" ], environ={ }, runner=Runner(), config=Config() ) == 0
    assert "test-promotion --check" in capsys.readouterr().out


def test_the_registry_entry_runs_this_module_through_job_run_with_its_switch_defined_once_and_its_trigger_flag_set():
    root  = pathlib.Path( os.environ.get( "LUPIN_ROOT", os.getcwd() ) )
    entry = next( job for job in json.loads( ( root / "src/conf/job-registry.json" ).read_text() )[ "jobs" ] if job[ "job" ] == "test-promotion" )
    assert entry[ "enabled_key" ] == "cron job test-promotion enabled" and entry[ "cron_managed" ] is True and entry[ "own_summary" ] is True
    assert entry[ "summary_path" ] == "{root}/io/jobs/test-promotion/job-summary.json" and entry[ "fix_debt_key" ] == "prefix:" + dtp.KEY_PREFIX
    assert entry[ "schedule" ] == [ { "cron": "0 19 * * *" }, { "after_boot_seconds": 600 } ]
    assert entry[ "run" ][ "argv" ][ 1:3 ] == [ "-m", "lupin_mcp.daily_test_promotion" ]
    assert entry[ "run" ][ "argv" ][ 3:5 ] == [ "--branch", dtp.BRANCH_CURRENT ], "the job names its branch; auto would guess the newest wip-* branch"
    assert job_run.with_trigger( entry[ "run" ][ "argv" ], "boot" )[ -1 ] == "reboot"
    ini = ( root / "src/conf" / ( "lupin-app" + ".ini" ) ).read_text()
    lines = [ line for line in ini.splitlines() if line.split( "=" )[ 0 ].strip() == "cron job test-promotion enabled" ]
    assert len( lines ) == 1 and lines[ 0 ].split( "=" )[ 1 ].strip() in ( "true", "false" ), "the switch is defined once as true or false"


def test_the_zone_comes_from_the_app_timezone_key_and_a_bad_name_stops_the_run():
    assert dtp.app_zone( Config( "Pacific/Auckland" ) ).key == "Pacific/Auckland"
    with pytest.raises( dtp.app_timezone.InvalidAppTimezoneError ):
        dtp.app_zone( Config( "Not/AZone" ) )


def test_with_no_config_the_zone_is_read_through_the_configuration_manager( monkeypatch ):
    import cosa.config.configuration_manager as manager
    seen = {}

    class FakeManager( Config ):
        def __init__( self, env_var_name, silent, mute_splainer ):
            super().__init__( "Europe/Berlin" )
            seen.update( env_var_name=env_var_name, silent=silent, mute_splainer=mute_splainer )

    monkeypatch.setattr( manager, "ConfigurationManager", FakeManager )
    assert dtp.app_zone().key == "Europe/Berlin"
    assert seen == { "env_var_name": "LUPIN_CONFIG_MGR_CLI_ARGS", "silent": True, "mute_splainer": True }


# ── the output of a failed step ──────────────────────────────────────────

def _failures( root ):
    """The failure files under root, oldest first, as ( relative name, text )."""
    return [ ( str( path.relative_to( root ) ), path.read_text() ) for path in sorted( ( pathlib.Path( root ) / dtp.FAILURE_DIR ).glob( "*.log" ) ) ]


def test_a_failed_post_preflight_writes_both_streams_and_the_line_the_summary_and_the_row_name_the_file( repo, capsys ):
    runner = AppRunner( repo, **{ "preflight post": [ ( 1, "[FAIL]  app /health", "ssh warning" ), ( 0, "" ) ] } )
    store  = Store()
    assert _run( repo, runner, store ) == 1
    [ ( name, text ) ] = _failures( repo )
    assert name.endswith( f"-post-preflight-{repo.new[ :12 ]}.log" )
    for part in ( "time: 2", "step: post-preflight\n", f"sha: {repo.new}\n", "exit code: 1\n", "lupin-vm.sh preflight post\n",
                  "----- stdout -----\n[FAIL]  app /health\n", "----- stderr -----\nssh warning\n" ):
        assert part in text
    [ row ] = store.rows.values()
    summary = load_json_dict( _folder( repo ) / "job-summary.json" )
    assert name in row[ "body" ] and name in summary[ "last_attempt" ][ "evidence" ] and name in capsys.readouterr().out


def test_every_failure_of_a_deploy_and_of_its_rollback_has_its_own_file( repo ):
    runner = Runner( **{ "deploy": ( 5, "d" ), "preflight post": ( 0, "" ) } )
    vm     = vm_of( runner, root=repo )
    result, _, _ = dtp.promote( str( repo ), vm, repo.new, repo.old )
    assert result == dtp.ROLLBACK_FAIL
    assert [ name for name, _ in _failures( repo ) ] == vm.saved
    assert vm.saved[ 0 ].endswith( f"-deploy-{repo.new[ :12 ]}.log" ) and vm.saved[ 1 ].endswith( f"-rollback-deploy-{repo.old[ :12 ]}.log" ) and len( vm.saved ) == 2
    assert ( vm.sha, vm.phase ) == ( repo.new, "" )


def test_a_rollback_whose_smoke_fails_records_the_preflight_and_the_idle_read( repo ):
    runner = Runner( **{ "preflight post": [ ( 1, "" ), ( 0, "" ) ], "test-server idle": ( 2, "unknown" ) } )
    vm     = vm_of( runner, root=repo )
    assert dtp.promote( str( repo ), vm, repo.new, repo.old )[ 0 ] == dtp.ROLLBACK_FAIL
    assert [ "rollback-idle-read" in name for name in vm.saved ] == [ False, True ]


def test_a_later_run_leaves_the_earlier_evidence_as_it_was( repo ):
    vm = vm_of( Runner( **{ "vm-start": [ ( 1, "first" ), ( 1, "second" ) ] } ), root=repo )
    vm.start()
    before = _failures( repo )
    vm.start()
    after  = _failures( repo )
    assert len( after ) == 2 and after[ 0 ] == before[ 0 ] and "second" in after[ 1 ][ 1 ] and "sha: None\n" in after[ 1 ][ 1 ] and "-start-no-sha.log" in after[ 1 ][ 0 ]


@pytest.mark.parametrize( "replies, step", [
    ( { "vm-status": ( 0, "" ) }, "status" ),
    ( { "vm-status": ( 0, "RUNNING" ), "run": ( 0, "no stamp here" ) }, "sha" ),
    ( { "vm-status": ( 0, "RUNNING" ), "run": "OLD", "test-server idle": ( 127, "" ) }, "idle-read" ),
    ( { "vm-status": ( 0, "SUSPENDED" ), "run": "NEW", "vm-suspend": ( 1, "" ) }, "suspend" ),
] )
def test_each_other_failing_read_is_kept_too( repo, replies, step ):
    if replies.get( "run" ) in ( "OLD", "NEW" ): replies = { **replies, "run": ( 0, repo.old if replies[ "run" ] == "OLD" else repo.new ) }
    vm = vm_of( Runner( **replies ), root=repo )
    dtp.decide( str( repo ), vm, repo.new, { } )
    assert len( vm.saved ) == 1 and vm.saved[ 0 ].endswith( f"-{step}-{repo.new[ :12 ]}.log" )


def test_a_clean_promotion_and_a_busy_server_write_no_failure_file( repo ):
    for idle in ( 0, 1 ):
        vm = vm_of( AppRunner( repo, **{ "test-server idle": ( idle, "" ) } ), root=repo )
        dtp.decide( str( repo ), vm, repo.new, { } )
        assert vm.saved == []
    assert not ( repo / dtp.FAILURE_DIR ).exists()


def test_the_file_never_holds_a_credential_value_the_jev_key_or_a_url_password( repo, monkeypatch ):
    monkeypatch.setenv( "SOME_PASSWORD", "hunter2-value" )
    monkeypatch.setenv( "JEV_API_TOASTER", "jev-key-value" )
    out = "pw hunter2-value\nkey jev-key-value\ndsn postgresql://lupin:s3cr3t-in-url@db:5432/x\nGH_TOKEN='quoted-token-value'"
    vm  = vm_of( Runner( deploy=( 1, out, out ) ), root=repo )
    vm.deploy( "b" )
    [ ( _, text ) ] = _failures( repo )
    for secret in ( "hunter2-value", "jev-key-value", "s3cr3t-in-url", "quoted-token-value" ):
        assert secret not in text
    assert "postgresql://lupin:***REDACTED***@db:5432/x" in text
    monkeypatch.delenv( "JEV_API_TOASTER" )
    vm.deploy( "b" )
    assert "jev-key-value" in _failures( repo )[ -1 ][ 1 ]


def test_a_deploy_that_exits_zero_after_a_refused_push_dist_keeps_its_output( repo ):
    out = "[lupin-vm] WARN: push-dist FAILED; pages may be missing\n"
    vm  = vm_of( Runner( deploy=( 0, out, "[lupin-vm] FATAL: push-dist: the bundles are not FRESH" ) ), root=repo )
    assert vm.deploy( "b" ) is True
    [ ( name, text ) ] = _failures( repo )
    assert vm.saved == [ name ] and "-deploy-" in name and "exit code: 0" in text and "not FRESH" in text


def test_a_file_that_cannot_be_written_is_named_and_the_rollback_still_runs( repo ):
    ( repo / "io" ).write_text( "a file where the folder would go" )
    runner = Runner( deploy=[ ( 5, "" ), ( 0, "" ) ] )
    vm     = vm_of( runner, root=repo )
    assert dtp.promote( str( repo ), vm, repo.new, repo.old )[ 0 ] == dtp.ROLLED_BACK
    assert len( vm.saved ) == 1 and vm.saved[ 0 ].startswith( "deploy output not saved (" )


def test_two_failures_at_one_instant_never_overwrite_the_first( repo, monkeypatch ):
    instant = datetime.datetime( 2026, 11, 28, 19, 40, 0, 123456, tzinfo=UTC )
    monkeypatch.setattr( dtp, "datetime", types.SimpleNamespace( datetime=types.SimpleNamespace( now=lambda: instant ) ) )
    vm = vm_of( Runner( **{ "vm-start": [ ( 1, "first" ), ( 1, "second" ) ] } ), root=repo )
    vm.start()
    vm.start()
    [ ( name, text ) ] = _failures( repo )
    assert "first" in text and "second" not in text
    assert vm.saved[ 0 ] == name and vm.saved[ 1 ].startswith( "start output not saved (" )


def test_a_rollback_that_raises_leaves_no_rollback_label_behind( repo ):
    def runner( argv, timeout ):
        """The first deploy fails and the rollback's deploy raises."""
        calls.append( argv[ 1 ] )
        if len( calls ) > 1: raise RuntimeError( "git broke" )
        return 5, "", ""
    calls = []
    vm    = vm_of( runner, root=repo )
    with pytest.raises( RuntimeError, match="git broke" ):
        dtp.promote( str( repo ), vm, repo.new, repo.old )
    assert ( vm.sha, vm.phase ) == ( repo.new, "" )


def test_the_jev_key_line_is_hidden_even_when_this_host_does_not_hold_the_key( repo, monkeypatch ):
    monkeypatch.delenv( "JEV_API_TOASTER", raising=False )
    vm = vm_of( Runner( deploy=( 1, "export JEV_API_TOASTER='from-the-vm'" ) ), root=repo )
    vm.deploy( "b" )
    [ ( _, text ) ] = _failures( repo )
    assert "from-the-vm" not in text and "export JEV_API_TOASTER=" in text


# ── a lapsed gcloud login and a dirty VM tree are named as themselves ────

LAPSE   = ( "ERROR: (gcloud.compute.instances.describe) There was a problem refreshing your current auth tokens: Reauthentication failed. "
            "cannot prompt during non-interactive execution.\nPlease run:\n\n  $ gcloud auth login\n" )
REFUSAL = ( "FETCHED\nVM_DIRTY_TREE: uncommitted changes in /mnt/lupin-data/lupin that a reset would discard:\n M docker-compose.cloud-gpu.yml\n"
            "VM_DIRTY_REFUSED: deploy stopped before the reset; commit them, or re-run with --discard-vm-changes to save a patch and discard\n" )


def test_an_unreadable_state_under_a_lapsed_login_says_the_login_expired( repo ):
    runner = Runner( **{ "vm-status": ( 1, "", LAPSE ) } )
    result, stage, detail = dtp.decide( str( repo ), vm_of( runner ), repo.new, { } )
    assert ( result, stage ) == ( dtp.LOGIN_EXPIRED, "vm-status" )
    assert detail == "gcloud login expired; run `gcloud auth login` on the dev host (the instance state could not be read)"


@pytest.mark.parametrize( "replies", [
    { "run": ( 1, "", LAPSE ) },                                                                       # was vm-unreachable
    { "run": ( 0, "a" * 40 + "\n" ), "test-server idle": ( 2, "", LAPSE ) },                            # was deferred
] )
def test_every_run_a_lapsed_login_stops_is_named_for_it( repo, replies ):
    runner = Runner( **{ "vm-status": ( 0, "RUNNING" ), **replies } )
    result, _stage, detail = dtp.decide( str( repo ), vm_of( runner ), repo.new, { } )
    assert result == dtp.LOGIN_EXPIRED and detail.startswith( "gcloud login expired" )


def test_a_failed_call_with_ordinary_error_text_stays_vm_unreachable( repo ):
    runner = Runner( **{ "vm-status": ( 1, "", "ERROR: (gcloud.compute.instances.describe) The resource was not found" ) } )
    assert dtp.decide( str( repo ), vm_of( runner ), repo.new, { } ) == ( dtp.VM_FAILED, "vm-status", "the instance state could not be read" )


def test_a_real_smoke_failure_then_a_lapsed_rollback_stays_a_failed_rollback( repo ):
    runner = Runner( **{ "vm-status": ( 0, "RUNNING" ), "run": ( 0, f"{repo.old}\n" ), "deploy": [ ( 0, "" ), ( 1, "", LAPSE ) ],
                         "preflight post": ( 1, "", "schema is not at head" ) } )
    state_dir = repo / "io" / "jobs" / "test-promotion"
    state_dir.mkdir( parents=True )
    vm, store, state = dtp.Vm( str( repo ), runner ), Store(), { }
    result, stage, detail = dtp.decide( str( repo ), vm, repo.new, state )
    assert ( result, stage ) == ( dtp.ROLLBACK_FAIL, "post preflight" )
    assert "also failed at deploy" in detail and detail.endswith( "gcloud login expired; run `gcloud auth login` on the dev host" )
    parts = { "root": str( repo ), "store": store, "owner": "mr radio", "sha": repo.new, "summary": str( state_dir / "job-summary.json" ),
              "state_path": state_dir / "state.json", "saved": vm.saved, "flips": vm.flips }
    dtp.conclude( parts, NOW, "cron", result, stage, detail, js.iso_now( NOW ), state )
    ( row, ), stored = store.rows.values(), load_json_dict( state_dir / "state.json" )
    assert "URGENT" in row[ "title" ] and stored[ "last_result" ] == "rollback-failed" and "last_promoted_sha" not in stored


def test_a_login_that_works_leaves_the_old_names_alone():
    vm = vm_of( Runner() )
    assert dtp.name_login( vm, dtp.VM_FAILED, "vm-sha", "d" ) == ( dtp.VM_FAILED, "vm-sha", "d" )
    vm.login_lapsed = True
    assert dtp.name_login( vm, dtp.PROMOTED, None, "d" ) == ( dtp.PROMOTED, None, "d" )
    assert dtp.name_login( vm, dtp.ROLLED_BACK, "deploy", "d" ) == ( dtp.ROLLED_BACK, "deploy", "d" )
    assert dtp.name_login( vm, dtp.ROLLBACK_FAIL, "deploy", "d" )[ :2 ] == ( dtp.ROLLBACK_FAIL, "deploy" )


def test_the_fix_text_no_longer_tells_people_to_pass_the_option_the_promotion_always_passes( repo ):
    detail = dtp.promote( str( repo ), vm_of( Runner( deploy=( 1, REFUSAL ) ) ), repo.new, repo.old )[ 2 ]
    assert "already passes --discard-vm-changes" in detail and "deploy <branch>" not in detail


def test_a_deploy_refused_for_a_dirty_vm_tree_is_not_rolled_back_and_names_the_fix( repo ):
    runner = Runner( deploy=( 1, REFUSAL ) )
    result, stage, detail = dtp.promote( str( repo ), vm_of( runner ), repo.new, repo.old )
    assert ( result, stage ) == ( dtp.DIRTY_REFUSED, "deploy" )
    assert detail.startswith( "refused: VM tree has local changes" ) and "--discard-vm-changes" in detail and "rollback" not in detail
    assert runner.calls == [ "deploy" ]


def test_the_refusal_mark_counts_only_on_a_failed_deploy_that_printed_it():
    assert vm_of( Runner( deploy=( 0, REFUSAL ) ) ).deploy( "r" ) is True
    vm = vm_of( Runner( deploy=[ ( 1, REFUSAL ), ( 1, "something else" ) ] ) )
    assert vm.deploy( "r" ) is False and vm.refused is True
    assert vm.deploy( "r" ) is False and vm.refused is False
    vm = vm_of( Runner( deploy=( 1, "reset: refuse if the tree is dirty (VM_DIRTY_REFUSED: in a description)" ) ) )
    assert vm.deploy( "r" ) is False and vm.refused is False


@pytest.mark.parametrize( "replies, result, kind, words", [
    ( { "vm-status": ( 1, "", LAPSE ) }, "gcloud-login-expired", "login-expired", "the gcloud login on the dev host has expired" ),
    ( { "vm-status": ( 0, "RUNNING" ), "run": ( 0, "OLD\n" ), "deploy": ( 1, REFUSAL ) }, "refused-vm-tree-dirty", "vm-dirty", "the test VM tree has local changes" ),
] )
def test_each_new_result_is_recorded_as_failed_and_files_one_row_for_the_stretch( repo, replies, result, kind, words ):
    if "run" in replies: replies = { **replies, "run": ( 0, f"{repo.old}\n" ) }
    store = Store()
    for sha in ( repo.new, repo.old[ ::-1 ] ):
        state_dir = repo / "io" / "jobs" / "test-promotion"
        state_dir.mkdir( parents=True, exist_ok=True )
        ( state_dir / dtp.DEFERRED_TIP ).write_text( f"{repo.new}\n" )
        vm    = dtp.Vm( str( repo ), Runner( **replies ) )
        state = load_json_dict( state_dir / "state.json" )
        parts = { "root": str( repo ), "store": store, "owner": "mr radio", "sha": repo.new, "summary": str( state_dir / "job-summary.json" ),
                  "state_path": state_dir / "state.json", "saved": vm.saved, "flips": vm.flips }
        got   = dtp.decide( str( repo ), vm, repo.new, state )
        assert dtp.conclude( parts, NOW, "cron", *got, js.iso_now( NOW ), state ) == 1
    ( key, row ), = store.rows.items()
    assert key == f"epic:daily-test-promotion-{kind}-{NOW.isoformat()[ :10 ]}" and words in row[ "title" ]
    assert load_json_dict( state_dir / "state.json" )[ "last_result" ] == result
    assert js.read_summary( state_dir / "job-summary.json" )[ "last_attempt" ][ "failure" ] == result
    assert not ( state_dir / dtp.DEFERRED_TIP ).exists(), "neither is retried by the landing watcher"


# ── the deploy discards the VM's local changes ──────────────────────────

SAVED = "VM_DIRTY_TREE: uncommitted changes:\n M a.py\nVM_DIRTY_SAVED: patch at /mnt/lupin-data/discard/20261201T230000Z.diff; discarding because --discard-vm-changes was given\n"


def test_the_promotions_deploy_passes_the_discard_option_and_the_ref():
    argv = []
    vm   = vm_of( lambda a, timeout: ( argv.append( a ) or ( 0, "", "" ) ) )
    assert vm.deploy( "r" ) is True
    assert argv[ 0 ][ 1: ] == [ "deploy", "r", "--discard-vm-changes" ]


def test_a_saved_patch_is_read_from_the_deploys_output_and_a_clean_deploy_reports_none():
    vm = vm_of( Runner( deploy=[ ( 0, SAVED ), ( 0, "FETCHED\n" ) ] ) )
    assert vm.deploy( "r" ) is True and vm.patches == [ "/mnt/lupin-data/discard/20261201T230000Z.diff" ]
    assert vm.deploy( "r" ) is True and vm.patches == [ "/mnt/lupin-data/discard/20261201T230000Z.diff" ]
    assert vm_of( Runner( deploy=( 0, "FETCHED\n" ) ) ).patches == []


def test_a_run_that_discarded_changes_names_the_patch_in_the_summary_and_a_clean_run_does_not( repo, capsys ):
    _run( repo, Runner( **{ "vm-status": ( 0, "RUNNING" ), "run": ( 0, repo.old ), "deploy": ( 0, SAVED ) } ), Store() )
    evidence = js.read_summary( _folder( repo ) / "job-summary.json" )[ "last_attempt" ][ "evidence" ]
    assert "saved as a patch" in evidence and "20261201T230000Z.diff" in evidence
    assert "20261201T230000Z.diff" in capsys.readouterr().out
    state = _folder( repo ) / "state.json"
    state.unlink()
    _run( repo, Runner( **{ "vm-status": ( 0, "RUNNING" ), "run": ( 0, repo.old ) } ), Store(), now=NOW + datetime.timedelta( days=1 ) )
    assert "patch" not in js.read_summary( _folder( repo ) / "job-summary.json" )[ "last_attempt" ][ "evidence" ]


# ── a deploy whose required step failed after the restart (exit 6) ──────

STEP_FAILED = "[lupin-vm] DEPLOY FINISHED WITH FAILURES: the planning-is-prompting refresh (step 1b); the servers were restarted, nothing was rolled back\n"


def test_an_exit_6_that_names_its_failed_step_counts_as_deployed_and_keeps_its_output( repo ):
    vm = vm_of( Runner( deploy=( 6, STEP_FAILED ) ), root=repo )
    assert vm.deploy( "b" ) is True
    assert vm.step_failed == "the planning-is-prompting refresh (step 1b); the servers were restarted, nothing was rolled back"
    [ ( name, text ) ] = _failures( repo )
    assert vm.saved == [ name ] and "exit code: 6" in text and "DEPLOY FINISHED WITH FAILURES" in text


@pytest.mark.parametrize( "code, out", [ ( 6, "[lupin-vm] something else\n" ), ( 1, STEP_FAILED ), ( 0, "" ) ] )
def test_only_exit_6_with_the_line_is_a_failed_step( code, out ):
    vm = vm_of( Runner( deploy=( code, out ) ) )
    assert vm.deploy( "b" ) is ( code == 0 ) and vm.step_failed is None


def test_a_failed_step_with_a_good_smoke_is_not_rolled_back( repo ):
    runner = Runner( deploy=( 6, STEP_FAILED ) )
    result, stage, detail = dtp.promote( str( repo ), vm_of( runner ), repo.new, repo.old )
    assert ( result, stage ) == ( dtp.PROMOTED_STEP_FAILED, "deploy" )
    assert repo.new[ :12 ] in detail and "the planning-is-prompting refresh (step 1b)" in detail
    assert runner.calls == [ "deploy", "preflight post", "test-server idle" ], "one deploy: no rollback"


def test_a_failed_step_whose_smoke_also_fails_is_rolled_back( repo ):
    runner = Runner( deploy=[ ( 6, STEP_FAILED ), ( 0, "" ) ], **{ "preflight post": [ ( 1, "" ), ( 0, "" ) ] } )
    assert dtp.promote( str( repo ), vm_of( runner ), repo.new, repo.old )[ :2 ] == ( dtp.ROLLED_BACK, "post preflight" )


def test_a_real_deploy_failure_exit_1_still_rolls_back( repo ):
    runner = Runner( deploy=[ ( 1, "[lupin-vm] FATAL: git fetch failed\n" ), ( 0, "" ) ] )
    result, stage, detail = dtp.promote( str( repo ), vm_of( runner ), repo.new, repo.old )
    assert ( result, stage ) == ( dtp.ROLLED_BACK, "deploy" ) and repo.old[ :12 ] in detail
    assert runner.calls == [ "deploy", "deploy", "preflight post", "test-server idle" ]


def test_a_failed_step_files_one_step_failed_row_and_stores_the_sha_as_promoted( repo ):
    store  = Store()
    script = { "vm-status": ( 0, "RUNNING" ), "run": ( 0, repo.old ), "deploy": ( 6, STEP_FAILED ) }
    assert _run( repo, Runner( **script ), store ) == 1
    ( key, row ), = store.rows.items()
    assert key == "epic:daily-test-promotion-step-failed-" + repo.new[ :12 ] and "not rolled back" in row[ "title" ]
    assert "the planning-is-prompting refresh (step 1b)" in row[ "body" ]
    state  = load_json_dict( _folder( repo ) / "state.json" )
    assert state[ "last_promoted_sha" ] == repo.new and state[ "last_promoted_at" ] == int( NOW.timestamp() ) and "behind_since" not in state
    record = js.read_summary( _folder( repo ) / "job-summary.json" )[ "last_attempt" ]
    assert ( record[ "outcome" ], record[ "stage" ], record[ "mode" ] ) == ( "failed", "deploy", dtp.PROMOTED_STEP_FAILED )
    runner = Runner( **{ "vm-status": ( 0, "TERMINATED" ) } )
    assert _run( repo, runner, store ) == 0 and runner.calls == [ "auth", "vm-status" ], "the next run finds the sha already promoted"


# ── the deploy writes recorded switch flips back (row c2eb0a11) ─────────

FLIPS = ( "== switch flips made on this server panel ==\n"
          "switch flips: kept a: off, the file already says so\n"
          "switch flips: re-applied b: on in [Lupin: Testing-GCS], flipped 2026-12-07T17:38:00\n"
          "switch flips: WARNING re-applied c: off in [Lupin: Testing-GCS], flipped 2026-12-07T17:39:00; it overrides the deployed value on\n" )
FLIPS_FAILED = "switch flips: FAILED, read-only file system\nWARN: the recorded switch flips were not re-applied (above), so the panel shows the deployed values\n"


def test_a_successful_deploys_summary_names_what_it_reapplied_and_warned_about( repo, capsys ):
    _run( repo, Runner( **{ "vm-status": ( 0, "RUNNING" ), "run": ( 0, repo.old ), "deploy": ( 0, FLIPS ) } ), Store() )
    evidence = js.read_summary( _folder( repo ) / "job-summary.json" )[ "last_attempt" ][ "evidence" ]
    assert "re-applied b: on" in evidence and "WARNING re-applied c: off" in evidence
    assert "kept a" not in evidence
    assert "WARNING re-applied c: off" in capsys.readouterr().out


def test_a_failed_reapply_is_named_though_the_deploy_exited_0_and_a_quiet_one_adds_nothing():
    vm = vm_of( Runner( deploy=[ ( 0, FLIPS_FAILED ), ( 0, "switch flips: nothing to re-apply: no flips are recorded\n" ) ] ) )
    assert vm.deploy( "r" ) is True
    assert vm.flips == [ "FAILED, read-only file system", "WARN: the recorded switch flips were not re-applied (above), so the panel shows the deployed values" ]
    assert vm.deploy( "r" ) is True and len( vm.flips ) == 2


def _flip_run( repo, deploy ):
    _run( repo, Runner( **{ "vm-status": ( 0, "RUNNING" ), "run": ( 0, repo.old ), "deploy": ( 0, deploy ) } ), Store() )
    return js.read_summary( _folder( repo ) / "job-summary.json" )[ "last_attempt" ]


@pytest.mark.parametrize( "deploy, says", [ ( FLIPS, "WARNING re-applied c: off" ), ( FLIPS_FAILED, "FAILED, read-only file system" ) ] )
def test_a_warned_or_failed_flip_notifies_rick_and_the_run_reads_warned_not_clean( repo, sent_notices, deploy, says ):
    attempt = _flip_run( repo, deploy )
    assert attempt[ "outcome" ] == "warned" and attempt[ "failure" ] is None and attempt[ "mode" ] == dtp.PROMOTED
    [ ( message, abstract, kwargs ) ] = sent_notices
    assert says in abstract and kwargs == { "job": "test-promotion" } and "switch" in message and len( message ) < 200
    assert js.read_summary( _folder( repo ) / "job-summary.json" )[ "last_finished" ][ "outcome" ] == "warned"


def test_a_flip_reapplied_without_a_warning_stays_clean_and_notifies_nobody( repo, sent_notices ):
    assert _flip_run( repo, "switch flips: re-applied b: on in [x], flipped t\n" )[ "outcome" ] == "clean"
    assert sent_notices == []


def test_a_notification_that_cannot_be_sent_is_said_in_the_evidence( repo, monkeypatch ):
    monkeypatch.setattr( dtp.dcd, "live_notifier", lambda message, abstract, **kwargs: False )
    assert "notification not sent" in _flip_run( repo, FLIPS )[ "evidence" ]


def test_a_failed_run_with_a_flip_warning_stays_failed_and_still_notifies( repo, sent_notices ):
    _run( repo, Runner( **{ "vm-status": ( 0, "RUNNING" ), "run": ( 0, repo.old ), "deploy": ( 6, FLIPS + STEP_FAILED ) } ), Store() )
    assert js.read_summary( _folder( repo ) / "job-summary.json" )[ "last_attempt" ][ "outcome" ] == "failed"
    assert len( sent_notices ) == 1


def _next_promotion( repo, day, deploy, code=0 ):
    """One more daily run, `day` days on, with a new tip so that it deploys again."""
    ( repo / "a.txt" ).write_text( f"day {day}" )
    _git( repo, "commit", "-q", "-am", f"day {day}" )
    _run( repo, Runner( **{ "vm-status": ( 0, "RUNNING" ), "run": ( 0, repo.old ), "deploy": [ ( code, deploy ), ( 0, deploy ) ] } ), Store(), now=NOW + datetime.timedelta( days=day ) )
    return js.read_summary( _folder( repo ) / "job-summary.json" )[ "last_attempt" ]


WARNED_C = "switch flips: WARNING re-applied c: off in [x], flipped t; it overrides the deployed value on\n"
WARNED_D = "switch flips: WARNING re-applied d: on in [x], flipped u; it overrides the deployed value off\n"


def test_the_same_flip_warning_notifies_once_and_every_such_run_still_reads_warned( repo, sent_notices ):
    outcomes = [ _next_promotion( repo, day, WARNED_C )[ "outcome" ] for day in ( 1, 2, 3 ) ]
    assert outcomes == [ "warned" ] * 3 and len( sent_notices ) == 1


def test_only_a_new_warning_is_sent_when_an_old_one_is_still_standing( repo, sent_notices ):
    _next_promotion( repo, 1, WARNED_C )
    _next_promotion( repo, 2, WARNED_C + WARNED_D )
    assert len( sent_notices ) == 2
    assert "re-applied d: on" in sent_notices[ 1 ][ 1 ] and "re-applied c: off" not in sent_notices[ 1 ][ 1 ]


def test_a_warning_that_went_away_and_came_back_notifies_again( repo, sent_notices ):
    for day, deploy in ( ( 1, WARNED_C ), ( 2, "switch flips: kept c: off, the file already says so\n" ), ( 3, WARNED_C ) ):
        _next_promotion( repo, day, deploy )
    assert len( sent_notices ) == 2


def test_a_run_that_did_not_promote_forgets_no_warning( repo, sent_notices ):
    _next_promotion( repo, 1, WARNED_C )
    assert _next_promotion( repo, 2, "", code=1 )[ "outcome" ] == "failed"
    _next_promotion( repo, 3, WARNED_C )
    assert len( sent_notices ) == 1


def test_a_warning_that_could_not_be_sent_is_sent_by_the_next_promotion( repo, monkeypatch ):
    answers, tried = [ False, True, True ], []
    monkeypatch.setattr( dtp.dcd, "live_notifier", lambda message, abstract, **kwargs: tried.append( abstract ) or answers.pop( 0 ) )
    for day in ( 1, 2, 3 ): _next_promotion( repo, day, WARNED_C )
    assert len( tried ) == 2


def test_a_reapply_that_keeps_failing_notifies_at_every_promotion( repo, sent_notices ):
    for day in ( 1, 2, 3 ): _next_promotion( repo, day, FLIPS_FAILED )
    assert len( sent_notices ) == 3
    assert all( "FAILED, read-only file system" in notice[ 1 ] for notice in sent_notices )


# ── the login gate (row cdf9619a) ────────────────────────────────────────

LAPSED_ERR = "ERROR: (gcloud.auth.print-access-token) Reauthentication failed. cannot prompt during non-interactive execution."


def gate_run( repo, runner, store, now=NOW, trigger="cron", check=False ):
    """One run of the job on the repo's wip-x, with the given runner and store."""
    return dtp.run( str( repo ), now, trigger, "wip-x", vm_of( runner, root=repo ), store, "mr radio", ZONE, check )


def job_file( repo, name ):
    return load_json_dict( repo / "io" / "jobs" / dtp.JOB / name )


def test_a_lapsed_login_stops_the_run_before_the_vm_and_files_one_row( repo, capsys ):
    folder = repo / "io" / "jobs" / dtp.JOB
    folder.mkdir( parents=True )
    before = { "last_attempt_at": "2026-11-13T19:00:00-05:00", "last_result": "promoted", "behind_since": "2026-11-13T19:00:00-05:00" }
    ( folder / "state.json" ).write_text( json.dumps( before ) )
    runner, store = Runner( auth=( 1, "", LAPSED_ERR ) ), Store()
    assert gate_run( repo, runner, store ) == 0
    assert runner.calls == [ "auth" ]
    state = job_file( repo, "state.json" )
    assert state == { **before, dtp.WAITING_KEY: js.iso_now( NOW ) }
    assert not ( repo / dtp.FAILURE_DIR ).exists()
    ( key, row ), = store.rows.items()
    assert key == f"{dtp.KEY_PREFIX}login-expired-{state[ dtp.WAITING_KEY ][ :10 ]}"
    assert "waits" in row[ "body" ] and "every 5 minutes" in row[ "body" ] and "gcloud auth login" in row[ "body" ]
    summary = job_file( repo, "job-summary.json" )
    assert ( summary[ "last_attempt" ][ "outcome" ], summary[ "last_attempt" ][ "mode" ], summary[ "consecutive_failures" ] ) == ( "skipped", "waiting-for-login", 0 )
    assert "waiting-for-login" in capsys.readouterr().out


def test_a_repeat_run_keeps_the_first_wait_and_the_one_row( repo, capsys ):
    store = Store()
    for later in ( datetime.timedelta( 0 ), datetime.timedelta( days=2 ) ):
        assert gate_run( repo, Runner( auth=( 1, "", LAPSED_ERR ) ), store, now=NOW + later ) == 0
    assert len( store.rows ) == 1
    assert job_file( repo, "state.json" )[ dtp.WAITING_KEY ] == js.iso_now( NOW )
    assert "Row already_filed" in capsys.readouterr().out


@pytest.mark.parametrize( "auth", [ ( 0, "token" ), ( 1, "", "Max retries exceeded" ) ] )
def test_a_login_that_is_not_lapsed_clears_the_wait_and_runs( repo, auth ):
    gate_run( repo, Runner( auth=( 1, "", LAPSED_ERR ) ), Store() )
    runner = Runner( auth=auth, **{ "vm-status": ( 0, "RUNNING" ), "run": ( 0, repo.new + " stamp" ) } )
    assert gate_run( repo, runner, Store(), trigger="hand" ) == 0
    assert runner.calls == [ "auth", "vm-status", "run", "identity", "preflight post", "test-server idle" ]
    state = job_file( repo, "state.json" )
    assert dtp.WAITING_KEY not in state and state[ "last_result" ] == dtp.UP_TO_DATE


def test_a_check_asks_gcloud_nothing( repo ):
    runner = Runner( auth=( 1, "", LAPSED_ERR ) )
    assert gate_run( repo, runner, Store(), check=True ) == 0
    assert runner.calls == []


def test_waiting_for_the_login_keeps_a_failed_run_showing( repo ):
    folder = repo / "io" / "jobs" / dtp.JOB
    folder.mkdir( parents=True )
    failed = { "started_at": js.iso_now( NOW ), "finished_at": js.iso_now( NOW ), "trigger": "cron", "outcome": "failed", "stage": "deploy",
               "failure": dtp.ROLLED_BACK, "evidence": "rolled back", "mode": dtp.ROLLED_BACK }
    js.write_summary( str( folder / "job-summary.json" ), dtp.JOB, failed, now=NOW )
    assert gate_run( repo, Runner( auth=( 1, "", LAPSED_ERR ) ), Store() ) == 0
    summary = job_file( repo, "job-summary.json" )
    assert ( summary[ "last_attempt" ][ "outcome" ], summary[ "last_attempt" ][ "mode" ] ) == ( "failed", dtp.ROLLED_BACK )
    assert summary[ "recent" ][ -1 ][ "mode" ] == dtp.WAITING
