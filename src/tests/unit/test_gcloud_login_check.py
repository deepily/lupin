"""
The cloud login check, with gcloud, the server and the promotion start all faked.

No test here runs gcloud or sends a notification: every call goes to a recording fake.
"""
import datetime
import json

import pytest

from cosa.utils import gcloud_login
from lupin_mcp import daily_test_promotion as dtp
from lupin_mcp import gcloud_login_check as glc

NOW     = datetime.datetime( 2026, 12, 1, 15, 0, tzinfo=datetime.timezone.utc )
LATER   = NOW + datetime.timedelta( minutes=30 )
HOUR    = NOW + datetime.timedelta( minutes=60 )
# the shape of the real failure recorded on 1 Dec 2026, with the redacted word restored
REAL    = ( "ERROR: (gcloud.compute.instances.describe) There was a problem refreshing your current auth tokens: Reauthentication failed. "
            "cannot prompt during non-interactive execution.\nPlease run:\n\n  $ gcloud auth login\n\nto obtain new credentials.\n" )
OFFLINE = ( "ERROR: (gcloud.auth.print-access-token) There was a problem refreshing your current auth tokens: HTTPSConnectionPool: "
            "Max retries exceeded with url: /token (Failed to establish a new connection)\n" )

REFRESH = "ERROR: (gcloud.auth.print-access-token) There was a problem refreshing your current auth tokens: "
STAMP   = "2026-12-01T11:57:14-05:00"


class Gcloud:
    """Answers each check from a list, repeating the last answer."""

    def __init__( self, *replies ):
        self.replies, self.calls = list( replies ), []

    def __call__( self, argv, timeout, split ):
        self.calls.append( ( argv, timeout, split ) )
        return self.replies.pop( 0 ) if len( self.replies ) > 1 else self.replies[ 0 ]


class Notices:
    """The notification server: keeps what was posted and answers with a status."""

    def __init__( self, status=200 ):
        self.status, self.sent = status, []

    def __call__( self, base, key, path, params ):
        self.sent.append( { "base": base, "key": key, "path": path, **params } )
        return self.status, "reply"

    def seams( self ):
        return { "query": self, "api_key": lambda: "k", "target_of": lambda environ: "someone@example.com" }


class Starter:
    """The promotion start: records each call and answers with one reply."""

    def __init__( self, status=200, reason=None ):
        self.reply, self.calls = ( status, { "reason": reason } ), []

    def __call__( self, root, now ):
        self.calls.append( ( root, now ) )
        return self.reply


WORKS  = ( 0, "ya29.secret-value\n", "" )
LAPSED = ( 1, "", REAL )


def promoted( root, last_result, at=STAMP ):
    """Store the promotion's last attempt, as its own run would."""
    folder = root / "io" / "jobs" / "test-promotion"
    folder.mkdir( parents=True, exist_ok=True )
    ( folder / "state.json" ).write_text( json.dumps( { "last_result": last_result, "last_attempt_at": at } ) )


def checkout( tmp_path, last_result=None, switch="true" ):
    """A root holding the promotion's stored state and its switch."""
    ( tmp_path / "src" / "conf" ).mkdir( parents=True )
    ( tmp_path / glc.INI ).write_text( f"[default]\ncron job test-promotion enabled = {switch}\n" )
    if last_result: promoted( tmp_path, last_result )
    return tmp_path


def tick( root, gcloud, notices, now=NOW, starter=None, environ=None ):
    return glc.main( environ={ "LUPIN_ROOT": str( root ), **( environ or { } ) }, now=now, runner=gcloud, start=starter or Starter(), **notices.seams() )


def state_of( root ):
    return json.loads( ( root / "io" / "jobs" / "gcloud-login-check" / "state.json" ).read_text() )


# ── the predicate ────────────────────────────────────────────────────────

@pytest.mark.parametrize( "text, lapsed", [
    ( REAL, True ),
    ( "ERROR: You do not currently have an active account selected.", True ),
    ( "('invalid_grant: Bad Request', ...)", True ),
    ( OFFLINE, False ),
    ( REFRESH + "HttpError 503: Service Unavailable", False ),
    ( REFRESH + "('Connection aborted.', RemoteDisconnected('Remote end closed connection without response'))", False ),
    ( REFRESH + "[SSL: CERTIFICATE_VERIFY_FAILED] certificate verify failed", False ),
    ( REFRESH + "Reauthentication required.", True ),
    ( "ERROR: (gcloud) The zone was not found. Run gcloud auth login if unsure.", False ),
    ( "", False ),
] )
def test_only_a_lapsed_login_reads_as_one( text, lapsed ):
    assert gcloud_login.login_expired( text ) is lapsed


# ── the check ────────────────────────────────────────────────────────────

def test_the_check_runs_print_access_token_and_never_hands_the_credential_on():
    gcloud = Gcloud( WORKS )
    assert glc.check_login( gcloud ) == ( "works", "the login works" )
    assert gcloud.calls == [ ( [ "gcloud", "auth", "print-access-token" ], 60, True ) ]


def test_a_lapsed_login_and_another_failure_are_told_apart():
    assert glc.check_login( Gcloud( LAPSED ) ) == ( "lapsed", "gcloud login expired" )
    assert glc.check_login( Gcloud( ( 127, "", "FileNotFoundError: gcloud\nmore" ) ) ) == ( "unknown", "gcloud exited 127: FileNotFoundError: gcloud" )
    assert glc.check_login( Gcloud( ( 1, "", "" ) ) ) == ( "unknown", "gcloud exited 1: no error text" )


def test_a_check_that_cannot_tell_sends_nothing_and_writes_nothing( tmp_path, capsys ):
    notices = Notices()
    assert tick( tmp_path, Gcloud( ( 1, "", OFFLINE ) ), notices ) == 1
    assert notices.sent == [] and not ( tmp_path / "io" ).exists()
    assert "could not tell" in capsys.readouterr().out


# ── a lapsed login ───────────────────────────────────────────────────────

def test_a_lapsed_login_sends_one_urgent_notification_naming_the_fix( tmp_path ):
    notices = Notices()
    assert tick( checkout( tmp_path ), Gcloud( LAPSED ), notices ) == 2
    ( sent, ) = notices.sent
    assert sent[ "priority" ] == "urgent" and sent[ "target_user" ] == "someone@example.com" and sent[ "path" ] == "/api/notify"
    assert "gcloud auth login" in sent[ "message" ] and "gcloud auth login" in sent[ "abstract" ]
    assert sent[ "base" ] == "http://localhost:7999" and sent[ "sender_id" ] == "claude.code@lupin.deepily.ai#gcloud-login-check"
    assert state_of( tmp_path )[ "last_sent_ts" ] == NOW.isoformat()


def test_it_stays_quiet_inside_the_window_and_repeats_after_it( tmp_path ):
    root, notices = checkout( tmp_path ), Notices()
    codes = [ tick( root, Gcloud( LAPSED ), notices, now=when ) for when in ( NOW, LATER, HOUR ) ]
    assert codes == [ 2, 4, 2 ] and len( notices.sent ) == 2
    assert state_of( root )[ "down_since" ] == NOW.isoformat()


def test_the_quiet_window_is_read_from_the_environment( tmp_path ):
    root, notices = checkout( tmp_path ), Notices()
    quiet = { "GCLOUD_LOGIN_RESEND_HOURS": "0.25", "LUPIN_API_BASE": "http://elsewhere:1/" }
    assert [ tick( root, Gcloud( LAPSED ), notices, now=when, environ=quiet ) for when in ( NOW, LATER ) ] == [ 2, 2 ]
    assert notices.sent[ 0 ][ "base" ] == "http://elsewhere:1"


def test_a_refused_send_is_a_failure_and_is_tried_again_at_once( tmp_path, capsys ):
    root = checkout( tmp_path )
    assert tick( root, Gcloud( LAPSED ), Notices( status=500 ) ) == 3
    assert "did not arrive" in capsys.readouterr().out and "last_sent_ts" not in state_of( root )
    notices = Notices()
    assert tick( root, Gcloud( LAPSED ), notices, now=LATER ) == 2 and len( notices.sent ) == 1


def test_a_missing_recipient_counts_as_a_failed_send( capsys ):
    notices = Notices()
    assert glc.tell( { }, "m", "a", "urgent", query=notices, api_key=lambda: "k", target_of=lambda environ: None ) is False
    assert notices.sent == [] and "did not arrive" in capsys.readouterr().out


def waiting( root, since=STAMP, last_result="promoted" ):
    """Store a promotion that is waiting for the login."""
    promoted( root, last_result )
    path  = root / "io" / "jobs" / "test-promotion" / "state.json"
    path.write_text( json.dumps( { **json.loads( path.read_text() ), dtp.WAITING_KEY: since } ) )


def test_a_waiting_promotion_is_started_once_for_its_flag( tmp_path ):
    root, starter = checkout( tmp_path ), Starter()
    waiting( root )
    assert [ tick( root, Gcloud( WORKS ), Notices(), now=when, starter=starter ) for when in ( NOW, LATER ) ] == [ 0, 0 ]
    assert starter.calls == [ ( str( root ), NOW ) ] and state_of( root ) == { "restarted_for": STAMP }
    waiting( root, since="2026-12-01T18:00:02-05:00", last_result=dtp.LOGIN_EXPIRED )
    tick( root, Gcloud( WORKS ), Notices(), now=HOUR, starter=starter )
    assert len( starter.calls ) == 2 and state_of( root ) == { "restarted_for": "2026-12-01T18:00:02-05:00" }


def test_the_shared_check_takes_a_two_argument_runner():
    seen = [ ]
    def runner( argv, timeout ):
        seen.append( ( argv, timeout ) )
        return 0, "ya29.secret-value", ""
    assert gcloud_login.check_login( runner ) == ( gcloud_login.WORKS, "the login works" )
    assert seen == [ ( [ "gcloud", "auth", "print-access-token" ], 60 ) ]


# ── recovery ─────────────────────────────────────────────────────────────

def test_recovery_sends_one_all_clear_and_starts_the_promotion_that_failed_on_the_login( tmp_path ):
    root, notices, starter = checkout( tmp_path, last_result=dtp.LOGIN_EXPIRED ), Notices(), Starter()
    tick( root, Gcloud( LAPSED ), notices, starter=starter )
    assert tick( root, Gcloud( WORKS ), notices, now=LATER, starter=starter ) == 0
    assert tick( root, Gcloud( WORKS ), notices, now=HOUR, starter=starter ) == 0
    assert [ n[ "priority" ] for n in notices.sent ] == [ "urgent", "high" ]
    assert "works again" in notices.sent[ 1 ][ "message" ]
    assert starter.calls == [ ( str( root ), LATER ) ]
    assert state_of( root ) == { "restarted_for": STAMP }


def test_a_login_fixed_before_any_check_saw_it_lapse_still_starts_the_promotion_once( tmp_path ):
    root, notices, starter = checkout( tmp_path, last_result=dtp.LOGIN_EXPIRED ), Notices(), Starter()
    assert [ tick( root, Gcloud( WORKS ), notices, now=when, starter=starter ) for when in ( NOW, LATER ) ] == [ 0, 0 ]
    assert notices.sent == [] and starter.calls == [ ( str( root ), NOW ) ]


def test_a_later_run_that_fails_on_the_login_is_started_again_too( tmp_path ):
    root, notices, starter = checkout( tmp_path, last_result=dtp.LOGIN_EXPIRED ), Notices(), Starter()
    tick( root, Gcloud( WORKS ), notices, starter=starter )
    promoted( root, dtp.LOGIN_EXPIRED, at="2026-12-01T18:00:02-05:00" )
    tick( root, Gcloud( WORKS ), notices, now=LATER, starter=starter )
    assert len( starter.calls ) == 2 and state_of( root ) == { "restarted_for": "2026-12-01T18:00:02-05:00" }


@pytest.mark.parametrize( "switch", [ "false", "yes" ] )
def test_a_promotion_whose_switch_is_not_true_is_never_started( tmp_path, switch, capsys ):
    root, notices, starter = checkout( tmp_path, last_result=dtp.LOGIN_EXPIRED, switch=switch ), Notices(), Starter()
    tick( root, Gcloud( LAPSED ), notices, starter=starter )
    assert tick( root, Gcloud( WORKS ), notices, now=LATER, starter=starter ) == 0
    assert "'cron job test-promotion enabled' is not true" in capsys.readouterr().out
    ( root / glc.INI ).write_text( "[default]\ncron job test-promotion enabled = true\n" )
    assert tick( root, Gcloud( WORKS ), notices, now=HOUR, starter=starter ) == 0
    assert starter.calls == [], "switching it on later starts no old run"
    tick( root, Gcloud( LAPSED ), notices, now=HOUR, starter=starter )
    assert tick( root, Gcloud( WORKS ), notices, now=HOUR, starter=starter ) == 0
    assert starter.calls == [], "nor does a new lapse bring the old run back"
    promoted( root, dtp.LOGIN_EXPIRED, at="2026-12-01T18:00:02-05:00" )
    tick( root, Gcloud( WORKS ), notices, now=HOUR, starter=starter )
    assert len( starter.calls ) == 1, "a later failed run is still started"


@pytest.mark.parametrize( "last", [ None, "promoted", "rollback-failed", dtp.VM_FAILED, dtp.DIRTY_REFUSED ] )
def test_a_promotion_that_did_not_fail_on_the_login_is_not_started( tmp_path, last ):
    root, notices, starter = checkout( tmp_path, last_result=last ), Notices(), Starter()
    tick( root, Gcloud( LAPSED ), notices, starter=starter )
    tick( root, Gcloud( WORKS ), notices, now=LATER, starter=starter )
    assert starter.calls == [] and len( notices.sent ) == 2 and state_of( root ) == { }


def test_a_run_already_dealt_with_does_not_hide_a_clean_result_from_the_check( tmp_path ):
    """With restarted_for set, a promotion whose last result is clean must still start nothing."""
    root, starter = checkout( tmp_path, last_result="promoted" ), Starter()
    ( root / "io" / "jobs" / "gcloud-login-check" ).mkdir( parents=True )
    ( root / "io" / "jobs" / "gcloud-login-check" / "state.json" ).write_text( json.dumps( { "restarted_for": STAMP } ) )
    assert tick( root, Gcloud( WORKS ), Notices(), starter=starter ) == 0
    assert starter.calls == [] and state_of( root ) == { "restarted_for": STAMP }


def test_a_failed_all_clear_keeps_the_lapse_open_and_still_starts_the_promotion( tmp_path ):
    root, starter = checkout( tmp_path, last_result=dtp.LOGIN_EXPIRED ), Starter()
    tick( root, Gcloud( LAPSED ), Notices(), starter=starter )
    assert tick( root, Gcloud( WORKS ), Notices( status=0 ), now=LATER, starter=starter ) == 3
    assert len( starter.calls ) == 1 and "down_since" in state_of( root )
    assert tick( root, Gcloud( WORKS ), Notices(), now=HOUR, starter=starter ) == 0
    assert len( starter.calls ) == 1 and "down_since" not in state_of( root )


def test_a_lapse_that_was_never_announced_closes_without_a_message_and_still_starts_the_promotion( tmp_path ):
    root, starter = checkout( tmp_path, last_result=dtp.LOGIN_EXPIRED ), Starter()
    tick( root, Gcloud( LAPSED ), Notices( status=500 ), starter=starter )
    notices = Notices()
    assert tick( root, Gcloud( WORKS ), notices, now=LATER, starter=starter ) == 0
    assert notices.sent == [] and len( starter.calls ) == 1


@pytest.mark.parametrize( "reason, code", [ ( "lock_held", 0 ), ( "launch_failed", 3 ) ] )
def test_a_promotion_that_could_not_start_is_tried_on_the_next_check( tmp_path, reason, code ):
    root, notices = checkout( tmp_path, last_result=dtp.LOGIN_EXPIRED ), Notices()
    status = 409 if reason == "lock_held" else 422
    tick( root, Gcloud( LAPSED ), notices )
    assert tick( root, Gcloud( WORKS ), notices, now=LATER, starter=Starter( status, reason ) ) == code
    assert state_of( root ) == { }
    starter = Starter()
    assert tick( root, Gcloud( WORKS ), notices, now=HOUR, starter=starter ) == 0
    assert len( starter.calls ) == 1 and len( notices.sent ) == 2


def test_a_start_that_raises_fails_the_run_and_does_not_repeat_the_all_clear( tmp_path, capsys ):
    def broken( root, now ): raise ValueError( "no registry" )

    root, notices = checkout( tmp_path, last_result=dtp.LOGIN_EXPIRED ), Notices()
    tick( root, Gcloud( LAPSED ), notices )
    assert [ tick( root, Gcloud( WORKS ), notices, now=when, starter=broken ) for when in ( LATER, HOUR ) ] == [ 3, 3 ]
    assert [ n[ "priority" ] for n in notices.sent ] == [ "urgent", "high" ] and state_of( root ) == { }
    assert "ValueError: no registry" in capsys.readouterr().out


def test_the_real_start_is_run_now_on_the_promotion( monkeypatch, tmp_path ):
    seen = [ ]
    monkeypatch.setattr( glc, "data_dir", lambda root: tmp_path / "data" )
    monkeypatch.setattr( glc.svc, "run_now", lambda *args: seen.append( args ) or ( 200, { } ) )
    assert glc.start_promotion( str( tmp_path ), NOW ) == ( 200, { } )
    ( root, data, job, target, deps, now ), = seen
    assert ( root, data, job, target, now ) == ( str( tmp_path ), tmp_path / "data", "test-promotion", None, NOW )
    assert isinstance( deps, glc.svc.LiveDeps )


def test_main_defaults_read_the_process_environment_and_the_project_root( monkeypatch, tmp_path ):
    monkeypatch.delenv( "LUPIN_ROOT", raising=False )
    monkeypatch.setattr( glc.cu, "get_project_root", lambda: str( tmp_path ) )
    assert glc.main( runner=Gcloud( WORKS ), start=Starter() ) == 0
    assert state_of( tmp_path ) == { }


def test_a_lapse_after_a_start_lets_the_same_wait_start_again( tmp_path ):
    root, starter = checkout( tmp_path ), Starter()
    waiting( root )
    for gcloud, when in ( ( WORKS, NOW ), ( LAPSED, LATER ), ( WORKS, HOUR ) ):
        tick( root, Gcloud( gcloud ), Notices(), now=when, starter=starter )
    assert starter.calls == [ ( str( root ), NOW ), ( str( root ), HOUR ) ]


def test_a_failed_all_clear_still_starts_the_waiting_promotion( tmp_path ):
    root, starter = checkout( tmp_path ), Starter()
    waiting( root )
    tick( root, Gcloud( LAPSED ), Notices(), starter=starter )
    assert tick( root, Gcloud( WORKS ), Notices( status=500 ), now=LATER, starter=starter ) == 3
    assert starter.calls == [ ( str( root ), LATER ) ]
    assert "down_since" in state_of( root ) and state_of( root )[ "restarted_for" ] == STAMP
