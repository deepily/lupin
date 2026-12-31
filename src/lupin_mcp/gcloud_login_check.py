"""
Ask whether this host's gcloud login still works, and tell Rick when it does not.

A timed job, at boot and every 5 minutes. It runs `gcloud auth print-access-token` and throws the printed
credential away. A lapsed login sends an urgent notification that names the one fix. It is sent again once the
quiet window has passed, until the login works. When it works again, one all-clear goes out. A working login also
starts the daily test promotion, once, when its switch is on. That promotion must be waiting for the login, or its
last run failed on the login. That holds also when the login was fixed before any run here saw it lapse. So a
promotion that found the login lapsed starts within about 5 minutes of `gcloud auth login`.

Exit codes, each a different fact:
    0  the login works.
    1  the check could not tell: gcloud did not run, or failed for another reason such as the network.
    2  the login has lapsed and the notification arrived.
    3  a notification or the promotion start failed, so it is tried again on the next run.
    4  the login has lapsed and the last notification is inside the quiet window.

Usage:  python -m lupin_mcp.gcloud_login_check
Environment (optional): GCLOUD_LOGIN_RESEND_HOURS, LUPIN_API_BASE.
"""
import datetime
import os
import pathlib
import sys

from cosa.config.app_timezone import format_app_time
import cosa.utils.util as cu
from cosa.rest import job_service as svc
from cosa.repo.symindex.paths import data_dir
from cosa.utils import gcloud_login
from cosa.utils import hook_link_tick as hlt
from cosa.utils.atomic_json import load_json_dict, write_json_atomic
from lupin_mcp import cron_switch_read as csr
from lupin_mcp import daily_test_promotion as dtp
from lupin_mcp import duplicate_check_daily as dcd
from lupin_mcp.reuse_harness import commands

JOB             = "gcloud-login-check"
RESEND_HOURS    = 0.75      # an unfixed login is announced about once an hour, however often the check runs
INI             = "src/conf/lupin-app.ini"

WORKS, LAPSED, UNKNOWN = gcloud_login.WORKS, gcloud_login.LAPSED, gcloud_login.UNKNOWN
EXIT_WORKS, EXIT_CANNOT_TELL, EXIT_TOLD, EXIT_FAILED, EXIT_QUIET = 0, 1, 2, 3, 4


def check_login( runner=commands.run_command ):
    """
    Ask gcloud whether the login works, through `gcloud_login.check_login`.

    Requires:
        - runner takes ( argv, timeout=, split=True ) and returns ( exit code, stdout, stderr )

    Ensures:
        - returns ( works, lapsed or unknown, a one-line detail ), as gcloud_login.check_login does
    """
    return gcloud_login.check_login( lambda argv, timeout: runner( argv, timeout=timeout, split=True ) )


def tell( environ, message, abstract, priority, **seams ):
    """
    Send one notification from this job, as `duplicate_check_daily.live_notifier` does.

    Requires:
        - seams are live_notifier's query, api_key and target_of

    Ensures:
        - returns True only when the server answered HTTP 200
        - prints one line and returns False otherwise; never raises
    """
    if dcd.live_notifier( message, abstract, environ=environ, priority=priority, job=JOB, **seams ): return True
    print( f"{JOB}: the notification did not arrive" )
    return False


def promotion_failed_on_login( root ):
    """
    Name the daily test promotion's run that the login stopped, if one did.

    Ensures:
        - returns the stored waiting_for_login time when the promotion is waiting for the login
        - otherwise returns the stored last_attempt_at when the stored last result is the lapsed-login one
        - returns None for any other result and for no stored state
    """
    state = load_json_dict( pathlib.Path( root ) / "io" / "jobs" / dtp.JOB / "state.json" )
    if state.get( dtp.WAITING_KEY ): return state[ dtp.WAITING_KEY ]
    return state.get( "last_attempt_at" ) if state.get( "last_result" ) == dtp.LOGIN_EXPIRED else None


def start_promotion( root, now ):
    """
    Start one run of the daily test promotion, as Run now does.

    Requires:
        - the registry under root lists the promotion with a run block

    Ensures:
        - returns ( http status, body ) of job_service.run_now: 200 started, 409 its run lock is held
    """
    data = data_dir( root )
    return svc.run_now( root, data, dtp.JOB, None, svc.LiveDeps( root, data ), now )


def rerun( root, state, now, start=start_promotion ):
    """
    Start the promotion again after a run of it failed on the login.

    Requires:
        - the login works; state is this job's stored dict

    Ensures:
        - does nothing when the promotion's last run did not fail on the login, or that run was already dealt with
        - a switch not read as true starts nothing and records the run as switched_off_for, which a new lapse keeps,
          so switching it on later starts no old run
        - a start that was accepted deals with the run, recorded as restarted_for
        - a held run lock, a refused start and a start that raised leave the run to the next check
        - returns True when the start failed, which a held run lock is not; never raises for a failed start
    """
    attempt = promotion_failed_on_login( root )
    if attempt is None or attempt in ( state.get( "restarted_for" ), state.get( "switched_off_for" ) ): return False
    if csr.read_switch( str( pathlib.Path( root ) / INI ), dtp.JOB ) is not True:
        print( f"{JOB}: INI key '{csr.switch_key( dtp.JOB )}' is not true, so no promotion is started" )
        state[ "switched_off_for" ] = attempt
        return False
    try:
        status, body = start( root, now )
    except Exception as error:
        print( f"{JOB}: the daily test promotion was not started: {type( error ).__name__}: {error}" )
        return True
    if status == 200:
        print( f"{JOB}: started the daily test promotion again" )
        state[ "restarted_for" ] = attempt
        return False
    print( f"{JOB}: the daily test promotion was not started: HTTP {status} {body}" )
    return body.get( "reason" ) != svc.LOCK_HELD


def on_lapsed( state, now, environ, resend_hours, **seams ):
    """
    Announce a lapsed login, at most once per quiet window.

    Requires:
        - state is the stored dict; now is aware; seams are the keyword seams of `tell`

    Ensures:
        - records down_since on the first run that sees the lapse
        - drops restarted_for, so a promotion started before this lapse is started again once the login works
        - sends an urgent notification naming the fix when hook_link_tick.decide says one is due
        - advances last_sent_ts only when the notification arrived
        - returns EXIT_TOLD, EXIT_FAILED or EXIT_QUIET
    """
    state.setdefault( "down_since", now.isoformat() )
    state.pop( "restarted_for", None )
    due, reason = hlt.decide( LAPSED, state, now, resend_hours )
    if not due:
        print( f"{JOB}: gcloud login expired; {reason}" )
        return EXIT_QUIET
    abstract = ( f"**The gcloud login on the dev host has expired** (first seen {format_app_time( state[ 'down_since' ] )}).  \n"
                 f"Fix: run `{gcloud_login.FIX_COMMAND}` on the dev host.  \n"
                 "Until then the daily test promotion cannot reach the test VM." )
    if not tell( environ, f"Your gcloud login on the dev host has expired. Run {gcloud_login.FIX_COMMAND} to fix it.", abstract, "urgent", **seams ):
        return EXIT_FAILED
    state.update( { "fingerprint": LAPSED, "last_sent_ts": now.isoformat() } )
    print( f"{JOB}: gcloud login expired; notification delivered" )
    return EXIT_TOLD


def on_works( root, state, now, environ, start=start_promotion, **seams ):
    """
    Close an open lapse, then start a promotion the login blocked.

    Requires:
        - state is the stored dict; the login works

    Ensures:
        - sends one all-clear when a lapse was announced, and keeps the lapse open when that send fails
        - a failed all-clear holds back no promotion: `rerun` is still asked, and the run returns EXIT_FAILED
        - a lapse that was never announced closes with no message
        - `rerun` is asked on every run that gets this far, whether or not this job saw the lapse
        - returns EXIT_WORKS or EXIT_FAILED
    """
    unsent = False
    if "down_since" in state:
        if "last_sent_ts" in state:
            abstract = f"The gcloud login on the dev host works again (it was expired, first seen {format_app_time( state[ 'down_since' ] )})."
            unsent   = not tell( environ, "The gcloud login on the dev host works again.", abstract, "high", **seams )
            if not unsent: print( f"{JOB}: all-clear delivered" )
        if not unsent:
            for key in ( "down_since", "fingerprint", "last_sent_ts" ): state.pop( key, None )
    not_started = rerun( root, state, now, start )
    return EXIT_FAILED if unsent or not_started else EXIT_WORKS


def main( environ=None, now=None, runner=commands.run_command, start=start_promotion, **seams ):
    """
    Run one check.

    Requires:
        - LUPIN_ROOT or the project root names the checkout whose io/ and configuration are used

    Ensures:
        - returns one of the exit codes in the module docstring
        - writes io/jobs/gcloud-login-check/state.json, except when the check could not tell, which changes nothing
        - runner, start and the keyword seams of `tell` are test seams

    Raises:
        - ValueError when GCLOUD_LOGIN_RESEND_HOURS is not a number
    """
    environ = os.environ if environ is None else environ
    now     = now or datetime.datetime.now().astimezone()
    root    = environ.get( "LUPIN_ROOT" ) or cu.get_project_root()
    resend  = float( environ.get( "GCLOUD_LOGIN_RESEND_HOURS", RESEND_HOURS ) )
    found, detail = check_login( runner )
    if found == UNKNOWN:
        print( f"{JOB}: could not tell whether the login works: {detail}" )
        return EXIT_CANNOT_TELL
    path  = pathlib.Path( root ) / "io" / "jobs" / JOB / "state.json"
    path.parent.mkdir( parents=True, exist_ok=True )
    state = load_json_dict( path )
    code  = on_lapsed( state, now, environ, resend, **seams ) if found == LAPSED else on_works( root, state, now, environ, start, **seams )
    write_json_atomic( path, state )
    return code


if __name__ == "__main__":  # pragma: no cover - process entry point
    sys.exit( main() )
