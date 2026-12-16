"""
Promote the newest merged build to the cloud test VM, then smoke it.

The host watcher starts a run for a new tip of the working branch at the next promotion window. The windows are the
`test promotion windows` key: 10:00, 13:00, 16:00 and 19:00 in the app time zone. A daily cron entry is the backstop.

Every due run first asks gcloud whether this host's login works. A lapsed login stops the run before any VM contact.
No attempt and no failure is recorded. The run sets `waiting_for_login` in the state, files one row and ends as
waiting-for-login. The login check asks again every 5 minutes and starts a run once the login works.

One run goes in this order. It picks the head of the working branch, the branch the main checkout has out
(`--branch current`). It never guesses one from the wip-* names. A stored last-promoted sha equal to the
pick starts no VM: a running one is asked only whether its app server has loaded the pick. Otherwise it starts the VM if it is not running and reads the sha the
VM runs. An equal sha means this job has not seen that build pass a smoke, so it smokes it before storing it. A hand deploy
or a run killed after its deploy leaves such a build. The app server on :7999 must also report it loaded that sha. A failed smoke stores nothing and deploys nothing. A busy test server on the VM defers the run, and so does a job running on its
app server. Anything else is a deploy. The VM's seats are warned first, and the app server restarts no sooner than
RESTART_WARNING_MINUTES after that. The deploy goes through `lupin-vm.sh` deploy, then a short smoke. A failed deploy or smoke rolls back to the sha the VM ran
before the deploy and files one row. The VM is put back in the power state it was found in.

The smoke is the VM's own post preflight plus a venue-idle read. The preflight covers health on both servers,
schema at head, the roles and a tester login. The login is checked on the VM from its own secret files. So this
job holds no credential, passes none on a command line and sends none over the network.

A row is filed only when a person must decide. The cases are a failed promotion, a rollback that also failed and a VM that cannot be reached.
A lapsed gcloud login on this host is named as that, not as an unreachable VM or a busy one. A failed rollback keeps
its own name, and its detail adds that the login had lapsed.
A deploy the VM refused because its tree has local changes is named as that: nothing changed there, so nothing is rolled back.
Another is a VM that answers and holds no readable sha stamp. A run that finds that is not retried, since only a person can restore the stamp.
The last case is a VM that stayed behind the branch for STALE_DAYS days. Deferrals count toward those days.

Every wrapper call that fails writes its two output streams to a new file under FAILURE_DIR. The result line,
the job summary and the filed row name that file.

The deploy goes from DEPLOY_REF, one fixed ref outside refs/heads. No branch is made. So a hook that refuses
new branches has nothing to judge.

Usage:  python -m lupin_mcp.daily_test_promotion [--branch current|<name>] [--trigger cron|reboot|hand|landing] [--check | --tip | --landing-gate [--now N]]

Exit codes: 0 for promoted, up to date, deferred or skipped; 1 for any failure.
"""
import argparse
import datetime
import fcntl
import json
import json
import os
import pathlib
import re
import shlex
import sys
import time

import cosa.utils.util as cu
from cosa.config import app_timezone
from cosa.config.configuration_manager import MissingConfigKeyError
from cosa.rest import job_cron
from cosa.rest import job_registry as jr
from cosa.rest.code_identity import UNAVAILABLE
from cosa.utils import csv_text
from cosa.utils import gcloud_login
from cosa.utils import secret_redaction
from cosa.utils.atomic_json import load_json_dict, write_json_atomic
from lupin_mcp import duplicate_check_daily as dcd
from lupin_mcp import duplicate_check_filing as filing
from lupin_mcp import job_summary as js
from lupin_mcp.persona_normalization import canonical_persona_key
from lupin_mcp.reuse_harness import commands
from lupin_mcp.vm_access import parse_vm_state
from cosa.rest.task_store_rules import filer_created_by

JOB            = "test-promotion"
SLOT_HOUR      = 19      # the last promotion window, so the daily backstop never deploys outside the windows (row f9a7a31a)
SLOT_CRON      = f"0 {SLOT_HOUR} * * *"      # the registry's cron line; job_cron finds the last firing of it
STALE_DAYS     = 3
VM_SCRIPT      = "src/scripts/lupin-vm.sh"
VM_DEPLOYED    = "/mnt/lupin-data/lupin/.deployed-ref"      # first field: the sha the last completed deploy left on the VM
DEPLOY_REF     = "refs/promote/test"      # one fixed name, moved by this job; the VM checks it out as promote/test
KEY_PREFIX     = "epic:daily-test-promotion-"
FAILURE_DIR    = f"io/jobs/{JOB}/failures"      # one new file for each failed step; nothing here is rewritten or pruned
DEFERRED_TIP   = "deferred-tip"      # in the job's folder: the sha the host watcher should run again later
UNREACHABLE_MARK = "unreachable"    # second word of that mark when the VM did not answer: the watcher then waits longer each time
STEP_NAMES     = { "preflight": "post-preflight", "idle": "idle-read", "app-busy": "app-busy-read", "identity": "code-identity", "warn": "restart-warning" }      # other kinds are their own step name
SECRET_ENV     = ( "JEV_API_TOASTER", )         # deploy handles this key and its name does not read as a credential
ROW_PRIORITY   = "P5"      # the store lets a worker file only at P5, and a stamp with no session id reads as a worker; a manager raises the row
RUNNING        = "RUNNING"
SAVED_MARK     = "VM_DIRTY_SAVED: patch at "      # lupin-vm.sh deploy --discard-vm-changes prints this, then the path, then "; discarding ..."
DISCARD_FLAG   = "--discard-vm-changes"      # the promotion's deploy always passes it
NOT_BEFORE_FLAG = "--restart-not-before"     # with an epoch second: the deploy waits for it just before the restart
RESTART_WARNING_MINUTES = 2      # Rick, 11 Dec 2026 (row ef5023d9): the VM's seats hear of the restart this long before it
VM_ENV         = "cd /mnt/lupin-data/lupin && LUPIN_ROOT=$PWD PYTHONPATH=$PWD/src"      # more settings may follow it, then VM_PYTHON
VM_PYTHON      = "~/.venv-lupin-mcp/bin/python"
IDENTITY_COMMAND = "curl -s --max-time 20 http://localhost:7999/api/code-identity"      # what the app server loaded at process start
IDENTITY_STAGE = "code identity check"
APP_BUSY_EXIT  = 10      # bounce_busy_probe.py: a job is running
NOBODY_TO_WARN = "no active sessions to warn"      # bounce_dev_warn.py prints this when no seat is connected
WARNING_SENT   = "warning sent to"                 # and this once the message is out
DIRTY_MARK     = "VM_DIRTY_REFUSED:"      # lupin-vm.sh deploy prints this and stops before the VM's reset
FLIPS_MARK     = "switch flips: "      # cron_job_switches reapply starts each line with this, during the deploy
FLIPS_WARNING  = "WARN: the recorded switch flips"      # and lupin-vm.sh warns with this when that command failed, still exiting 0
FLIPS_QUIET    = ( "kept ", "nothing to re-apply: no flips" )
FLIPS_ALARM    = ( "WARNING", "FAILED", "WARN:" )      # a flip line a person must hear about
PUSH_DIST_WARNING = "WARN: push-dist FAILED"      # lupin-vm.sh deploy warns with this on stdout and still exits 0
STEP_FAILED_EXIT  = 6      # lupin-vm.sh deploy exits with this when a required step failed after the restart, which ran
STEP_FAILED_MARK  = "DEPLOY FINISHED WITH FAILURES: "      # and prints this on stdout, then the failed steps
SHA_LINE       = re.compile( r"^([0-9a-f]{40})(?:\s|$)" )      # the stamp's first field: a full sha, never the wrapper's own "[lupin-vm] + ..." log line
TRIGGER_NAMES  = { "cron": "cron", "reboot": "boot", "hand": "hand", "landing": "landing" }
TIMEOUTS       = { "status": 120, "start": 900, "suspend": 300, "stop": 300, "sha": 300, "idle": 300, "app-busy": 300, "identity": 300, "warn": 300, "deploy": 3600, "preflight": 900 }

PROMOTED       = "promoted"
PROMOTED_STEP_FAILED = "promoted-step-failed"      # the VM took the build, but a required deploy step failed; not rolled back
UP_TO_DATE     = "up-to-date"
UNCHECKED      = "up-to-date-unchecked"      # the stored sha is the pick and the VM was not running, so its app server was not asked
IDENTITY_OWED  = "identity_owed"             # state key: the sha whose app server check is still owed
DEFERRED       = "deferred"
CAUGHT_UP      = "already-run-this-slot"      # a boot that finds the slot served records a skipped attempt (mode caught-up), so the silence rule sees the boot ran; a failed last_attempt stays as it was, so the job still reads failing; state.json stays as it was
ROLLED_BACK    = "rolled-back"
ROLLBACK_FAIL  = "rollback-failed"
SMOKE_OWED     = "smoke_owed"                  # state key: a rollback failed and no smoke has passed on the VM since
SMOKE_FAILED   = "smoke-failed"                # the VM already runs the pick, this job never saw it pass, and its smoke failed
VM_FAILED      = "vm-unreachable"
NO_STAMP       = "vm-no-stamp"      # the VM answered and holds no readable sha stamp: nothing is deployed and the run is not retried
LOGIN_EXPIRED  = "gcloud-login-expired"      # not retried by the watcher: gcloud_login_check starts it again once the login works
WAITING        = "waiting-for-login"         # the mode of a run the login stopped before it began: a skipped run, not a result
WAITING_KEY    = "waiting_for_login"         # state.json: when the first such run happened; a run with a login that is not lapsed removes it
DIRTY_REFUSED  = "refused-vm-tree-dirty"      # the VM refused the deploy and nothing changed there
SUMMARY_OF     = { PROMOTED: "clean", PROMOTED_STEP_FAILED: "failed", UP_TO_DATE: "clean", UNCHECKED: "carried", DEFERRED: "carried", ROLLED_BACK: "failed", ROLLBACK_FAIL: "failed", SMOKE_FAILED: "failed", VM_FAILED: "failed", NO_STAMP: "failed", LOGIN_EXPIRED: "failed", DIRTY_REFUSED: "failed" }

# The promotion windows (Rick, 2 Dec 2026: fixed times instead of hourly, row f9a7a31a). The host watcher asks
# landing_gate before it starts a run for a new tip. Run now, the 19:00 cron entry and boot never ask it.
WINDOWS_KEY       = "test promotion windows"      # comma-separated HH:MM times in the app time zone
WINDOW_TIME       = re.compile( r"^([01]?[0-9]|2[0-3]):([0-5][0-9])$" )
REFLOG_STAMP      = re.compile( r"@\{(\d+)\}$" )      # `%gd` under --date=unix ends in @{<epoch>}
BRANCH_CURRENT    = "current"      # --branch current: the branch the checkout has out
DOCS_ONLY_DIRS    = ( "src/docs/", "src/rnd/", "src/cosa/rnd/", "io/", "history/", "todo-history/", "src/cosa/history/" )
DOCS_ONLY_FILES   = ( "history.md", "TODO.md", "src/cosa/history.md" )
GATE_PROMOTE      = "promote"
GATE_WAIT         = "wait"
GATE_SKIP         = "skip"
GATE_REFUSE       = "refuse"      # the gate could not decide: no branch to name, or an unreadable key
CONFIG_ENV        = "LUPIN_CONFIG_MGR_CLI_ARGS"      # names the INI files; the --landing-gate path fills it from the registry when the caller did not


def run_command( argv, timeout ):
    """
    Run one command and capture its output.

    Requires:
        - argv is a non-empty list of strings; timeout is in seconds

    Ensures:
        - returns ( exit code, stdout, stderr )
        - returns exit code 127, with the error text on stderr, when the command cannot start or runs past the timeout, as reuse_harness.commands.run_command with split
    """
    return commands.run_command( argv, timeout=timeout, split=True )


class Vm:
    """
    The cloud test VM, reached only through lupin-vm.sh.

    Every method makes one wrapper call through the runner and returns what it said. A call that fails is
    written to a file, and `saved` lists those files.
    """

    def __init__( self, root, runner=run_command, clock=time.time ):
        """
        Remember the wrapper's path and the runner.

        Requires:
            - root is the checkout that holds src/scripts/lupin-vm.sh
            - runner takes ( argv, timeout ) and returns ( exit code, stdout, stderr )
            - clock returns epoch seconds

        Ensures:
            - nothing is called until a method is used
            - not_before is None until `warn_seats` has warned a seat
            - sha is None and phase is empty until a run sets them; they label a failure file
            - stamped_at is empty until `deployed_sha` reads a stamp
            - login_lapsed and refused are False until a call shows a lapsed gcloud login or a dirty-tree refusal
        """
        self.root   = pathlib.Path( root )
        self.script = str( self.root / VM_SCRIPT )
        self.runner = runner
        self.clock  = clock
        self.not_before = None
        self.stamped_at = ""
        self.sha    = None
        self.phase  = ""
        self.saved  = []
        self.patches = []
        self.flips   = []
        self.login_lapsed = False
        self.refused      = False
        self.step_failed  = None

    def call( self, kind, *args, good=None ):
        """
        Make one wrapper call and keep its output when it failed.

        Requires:
            - good is None, or takes ( exit code, stdout ) and says whether the call succeeded

        Ensures:
            - returns ( exit code, stdout ) of the call under its kind's timeout
            - records the call when good says it failed, or with no good when the exit code is not 0
        """
        argv           = [ self.script, *args ]
        code, out, err = self.runner( argv, TIMEOUTS[ kind ] )
        if not ( code == 0 if good is None else good( code, out ) ): self.record( kind, argv, code, out, err )
        return code, out

    def record( self, kind, argv, code, out, err ):
        """
        Write one failed call to a new file.

        Requires:
            - kind is a TIMEOUTS key; out and err are the call's two streams

        Ensures:
            - writes the time, step, sha, exit code, command and both streams to a file under FAILURE_DIR whose name holds the time to the microsecond
            - opens it for exclusive creation, so an earlier file is never overwritten
            - replaces, before writing, what secret_redaction.redact_output covers: this host's credential and SECRET_ENV values,
              values under credential names, and URL passwords
            - appends the file's path, relative to the root, to saved; a write that fails appends the reason instead and raises nothing, so the rollback goes on
            - sets login_lapsed when err reads as a lapsed gcloud login
        """
        if gcloud_login.login_expired( err ): self.login_lapsed = True
        step   = f"{self.phase}{STEP_NAMES.get( kind, kind )}"
        now    = datetime.datetime.now().astimezone()
        name   = f"{FAILURE_DIR}/{now:%Y%m%dT%H%M%S%f}-{step}-{( self.sha or 'no-sha' )[ :12 ]}.log"
        text   = ( f"time: {now.isoformat()}\nstep: {step}\nsha: {self.sha}\nexit code: {code}\ncommand: {shlex.join( argv )}\n"
                   f"----- stdout -----\n{out}\n----- stderr -----\n{err}\n" )
        values = secret_redaction.credential_env_values() + [ os.environ[ key ] for key in SECRET_ENV if os.environ.get( key ) ]
        text   = secret_redaction.redact_output( text, values, SECRET_ENV )
        try:
            ( self.root / FAILURE_DIR ).mkdir( parents=True, exist_ok=True )
            with open( self.root / name, "x", encoding="utf-8" ) as handle: handle.write( text )
        except OSError as error:
            name = f"{step} output not saved ({error})"
        self.saved.append( name )

    def power( self ):
        """Ensures: returns the upper-case instance state word, or None when it cannot be read."""
        return parse_vm_state( *self.call( "status", "vm-status", good=lambda code, out: parse_vm_state( code, out ) is not None ) )

    def start( self ):
        """Ensures: returns True when vm-start finished with exit 0."""
        return self.call( "start", "vm-start" )[ 0 ] == 0

    def restore( self, found ):
        """
        Put the VM back in the power state it was found in.

        Requires:
            - found is the word `power` returned before the start

        Ensures:
            - returns True when nothing needed doing or the wrapper call exited 0
            - suspends a VM found suspended or suspending, and stops one found stopped or terminated
            - leaves a VM alone when its state was unknown or already running
        """
        if found in ( "SUSPENDED", "SUSPENDING" ): return self.call( "suspend", "vm-suspend" )[ 0 ] == 0
        if found in ( "STOPPED", "TERMINATED" ):   return self.call( "stop", "vm-stop" )[ 0 ] == 0
        return True

    def deployed_sha( self ):
        """
        Read the sha the VM's last deploy stamped.

        Ensures:
            - returns the first field of the first output line that starts with a 40-digit hex sha
            - skips the wrapper's own "[lupin-vm] + ..." echo, which comes first on stdout
            - sets stamped_at to the stamp's second field, the time it was written, or "" when there is none
            - returns None when the call failed, so the VM was not reached
            - returns "" when the call exited 0 and no line carries a sha: the VM answered and its stamp is missing or unreadable
            - the remote command ends in `|| true`, so a missing file exits 0 and only an unreached VM exits non-zero
        """
        code, out = self.call( "sha", "run", f"cat {VM_DEPLOYED} || true",
                               good=lambda code, out: code == 0 and any( SHA_LINE.match( line.strip() ) for line in out.splitlines() ) )
        if code != 0: return None
        for line in out.splitlines():
            found = SHA_LINE.match( line.strip() )
            if found:
                self.stamped_at = ( line.split() + [ "" ] )[ 1 ]
                return found.group( 1 )
        return ""

    def has_loaded( self, sha ):
        """
        Say whether the app server on :7999 has loaded the sha, by GET /api/code-identity.

        A stamp and a passed smoke can both describe a server still running old code.
        That covers only servers that serve /api/code-identity, not the static bundles.
        The test VM's container cannot read git, so only the load time is compared there.

        Requires:
            - `deployed_sha` has read the stamp

        Ensures:
            - returns reads_as_loaded of the server's answer; a call that failed is False
            - an answer that does not show the sha loaded is written to a failure file
        """
        good      = lambda code, out: code == 0 and reads_as_loaded( out, sha, self.stamped_at )
        code, out = self.call( "identity", "run", IDENTITY_COMMAND, good=good )
        return good( code, out )

    def idle( self ):
        """Ensures: returns venue_idle's exit code there: 0 idle, 1 busy, 2 unknown, 127 not reached."""
        return self.call( "idle", "test-server", "idle", good=lambda code, out: code in ( 0, 1 ) )[ 0 ]

    def app_busy( self ):
        """
        Say whether a job is running on the VM's app server, which the deploy restarts.

        Ensures:
            - returns True only when bounce_busy_probe.py there answered that a job is running
            - returns False when the probe got no answer, so a server that is down or stuck can still be deployed to
        """
        return self.call( "app-busy", "run", f"{VM_ENV} {VM_PYTHON} src/scripts/bounce_busy_probe.py", good=lambda code, out: code in ( 0, APP_BUSY_EXIT ) )[ 0 ] == APP_BUSY_EXIT

    def warn_seats( self ):
        """
        Tell the VM's seats that the app server restarts in RESTART_WARNING_MINUTES.

        Ensures:
            - sets not_before to that long after the call returned, so the wait starts once the message is out
            - leaves not_before None when no seat is connected or the message could not be sent: there is nobody to wait for
            - goes by the words the script prints, not its exit code, since a crash and a missing acknowledgement both exit 1
            - a seat that did not acknowledge changes nothing, since the VM's seats cannot write to the file that holds acknowledgements
            - returns None, or the words for the run's detail when the message could not be sent
        """
        command   = f"{VM_ENV} BOUNCE_MINUTES_AHEAD={RESTART_WARNING_MINUTES} BOUNCE_REASON='a new build is being deployed' {VM_PYTHON} src/scripts/bounce_dev_warn.py"
        _, out    = self.call( "warn", "run", command, good=lambda code, out: WARNING_SENT in out or NOBODY_TO_WARN in out )
        if WARNING_SENT in out: self.not_before = int( self.clock() ) + 1 + RESTART_WARNING_MINUTES * 60
        elif NOBODY_TO_WARN not in out: return "the VM's seats could not be warned before the restart"
        return None

    def deploy( self, ref ):
        """
        Deploy one ref.

        Ensures:
            - returns True when `deploy <ref>` exited 0
            - passes not_before when a seat was warned, so the restart waits for it; a rollback comes later, so it waits for nothing
            - always passes --discard-vm-changes: dev leads, so the VM's local changes are disposable, and the wrapper saves them as a patch first
            - adds to patches the paths this deploy's output names after VM_DIRTY_SAVED, so a rollback's deploy does not erase the first one; nothing is added when the VM had no local changes
            - adds to flips each switch flip this deploy re-applied, skipped or failed on; a flip git already agrees with adds nothing
            - sets refused when this deploy stopped because the VM's tree has local changes
            - keeps the call's output also when it exited 0 after warning that push-dist failed, since the post
              preflight then fails and only the deploy's own output says why the bundles were not sent
            - sets step_failed to the steps named after STEP_FAILED_MARK when the deploy exited STEP_FAILED_EXIT and printed it, else None
            - returns True for that exit too: the servers restarted on the new build, so a rollback would undo good code
        """
        wait         = [] if self.not_before is None else [ NOT_BEFORE_FLAG, str( self.not_before ) ]
        code, out    = self.call( "deploy", "deploy", ref, DISCARD_FLAG, *wait, good=lambda code, out: code == 0 and PUSH_DIST_WARNING not in out )
        self.patches += [ line.split( SAVED_MARK, 1 )[ 1 ].split( ";", 1 )[ 0 ].strip() for line in out.splitlines() if line.startswith( SAVED_MARK ) ]
        said         = [ line[ len( FLIPS_MARK ): ].strip() for line in out.splitlines() if line.startswith( FLIPS_MARK ) ]
        self.flips  += [ line for line in said if not line.startswith( FLIPS_QUIET ) ]
        self.flips  += [ line.strip() for line in out.splitlines() if line.startswith( FLIPS_WARNING ) ]
        self.refused = code != 0 and any( line.startswith( DIRTY_MARK ) for line in out.splitlines() )
        named        = [ line.split( STEP_FAILED_MARK, 1 )[ 1 ].strip() for line in out.splitlines() if STEP_FAILED_MARK in line ]
        self.step_failed = named[ -1 ] if code == STEP_FAILED_EXIT and named else None
        return code == 0 or self.step_failed is not None

    def smoke( self ):
        """
        Say whether the VM answers after a deploy.

        Ensures:
            - returns None when the post preflight exited 0 and the test server answered idle or busy
            - returns the name of the first check that failed otherwise
        """
        if self.call( "preflight", "preflight", "post" )[ 0 ] != 0: return "post preflight"
        if self.idle() not in ( 0, 1 ): return "test server idle read"
        return None


def reads_as_loaded( out, sha, stamped_at ):
    """
    Read one /api/code-identity answer against the build the VM is stamped with.

    Requires:
        - out is the call's stdout, which may hold the wrapper's own log lines; stamped_at is the stamp's time, or ""

    Ensures:
        - with a git_sha, returns True only when it is a prefix of sha at least 7 long, since the server reports it short
        - with git_sha unavailable, returns True only when imported_at is later than stamped_at
        - returns False for an answer, or a time, that cannot be read
    """
    line = next( ( line.strip() for line in out.splitlines() if line.strip().startswith( "{" ) ), "" )
    try:
        said = json.loads( line )
        if said[ "git_sha" ] != UNAVAILABLE: return len( said[ "git_sha" ] ) >= 7 and sha.startswith( said[ "git_sha" ] )
        return datetime.datetime.fromisoformat( said[ "imported_at" ] ) > datetime.datetime.fromisoformat( stamped_at )
    except ( ValueError, KeyError, TypeError ):
        return False


def config_manager( config=None ):
    """
    The configuration this job reads.

    Ensures:
        - returns config when it is given, else a configuration manager built from CONFIG_ENV
    """
    if config is not None: return config
    from cosa.config.configuration_manager import ConfigurationManager
    return ConfigurationManager( env_var_name=CONFIG_ENV, silent=True, mute_splainer=True )


def app_zone( config=None ):
    """
    The user's time zone, read from the `app timezone` key.

    Requires:
        - config has get_required and config_block_id as the configuration manager does, or is None to build one from LUPIN_CONFIG_MGR_CLI_ARGS

    Ensures:
        - returns the ZoneInfo the key names; no zone is written in code

    Raises:
        - MissingConfigKeyError when the key is absent or blank
        - InvalidAppTimezoneError when it names no zone
    """
    return app_timezone.get_app_zone( config_manager( config ) )


def due( trigger, state, now, zone ):
    """
    Whether this entry should run.

    Requires:
        - trigger is cron, boot, hand or landing; state is the stored dict; now is aware; zone is a ZoneInfo

    Ensures:
        - returns True for cron, hand and landing
        - returns True for boot only when no attempt is recorded since the latest SLOT_HOUR slot (19:00) in zone, so a
          reboot never repeats a day that already ran and never skips a day the host slept through
    """
    if trigger != "boot": return True
    last = state.get( "last_attempt_at" )
    return last is None or datetime.datetime.fromisoformat( last ) < job_cron.cron_last( SLOT_CRON, now.astimezone( zone ) )


def row_payload( kind, sha, detail, owner, extra_key=None ):
    """
    Build the store row for one decision.

    Requires:
        - kind is step-failed, failed, rollback-failed, smoke-failed, vm-unreachable, vm-no-stamp, login-expired, vm-dirty or stale; sha is the picked sha; owner is a persona

    Ensures:
        - returns a payload at ROW_PRIORITY whose correlation key names the kind and the sha (or extra_key), so a repeat of the same fault is one row
    """
    titles = { "step-failed": "a deploy step failed; the VM runs the build, not rolled back", "failed": "the daily promotion failed and was rolled back", "rollback-failed": "URGENT, the daily promotion failed and its rollback failed too",
               "smoke-failed": "the build the test VM already runs failed its smoke",
               "vm-unreachable": "the daily promotion could not reach the test VM", "vm-no-stamp": "the test VM has no sha stamp",
               "login-expired": "the gcloud login on the dev host has expired", "vm-dirty": "the deploy was refused because the test VM tree has local changes", "stale": f"the test VM has been behind the branch for {STALE_DAYS} days" }
    return { "item_class": "task", "title": f"[LUPIN] Daily test promotion: {titles[ kind ]} ({sha[ :12 ]})", "project": "lupin", "body": detail, "owner_persona": owner,
             "accountable_manager": owner, "priority": ROW_PRIORITY, "created_by": filer_created_by( owner, JOB ),
             "correlation_key": f"{KEY_PREFIX}{kind}-{extra_key or sha[ :12 ]}" }


def pick_sha( root, branch ):
    """
    The commit to promote.

    Requires:
        - branch is BRANCH_CURRENT or a branch name

    Ensures:
        - returns ( branch name, full sha of its tip )
        - current names the branch the checkout at root has out, so a newer stray wip-* branch is never taken

    Raises:
        - RuntimeError for auto, which would guess the newest wip-* branch
        - RuntimeError when current finds no branch checked out
        - RuntimeError naming the branch when it does not exist
    """
    if branch == dcd.BRANCH_AUTO:
        raise RuntimeError( f"--branch {dcd.BRANCH_AUTO} guesses the newest wip-* branch; name the branch or use --branch {BRANCH_CURRENT}" )
    name = branch
    if branch == BRANCH_CURRENT:
        try:
            name = dcd.git( root, "symbolic-ref", "--short", "-q", "HEAD" )
        except RuntimeError:
            raise RuntimeError( f"the checkout at {root} has no current branch (HEAD is detached, or it is not a git checkout), so nothing is promoted" ) from None
    try:
        return name, dcd.git( root, "rev-parse", "--verify", "-q", f"refs/heads/{name}^{{commit}}" )
    except RuntimeError:
        raise RuntimeError( f"branch {name} does not exist in {root}, so nothing is promoted" ) from None


def with_ref( root, sha, action ):
    """
    Point the deploy ref at sha, then run action on it.

    Requires:
        - action takes the ref name and returns a value
        - the caller holds the run lock, so no other run moves the ref during the action

    Ensures:
        - DEPLOY_REF holds sha when action starts, and is left there afterwards
        - returns whatever action returns
    """
    dcd.git( root, "update-ref", DEPLOY_REF, sha )
    return action( DEPLOY_REF )


def holds_commit( root, sha ):
    """Ensures: returns True when this checkout holds the commit, so the deploy ref can take it."""
    try:
        dcd.git( root, "cat-file", "-e", f"{sha}^{{commit}}" )
    except RuntimeError:
        return False
    return True


def deploy_and_smoke( vm ):
    """Ensures: returns a function that deploys a ref, smokes it and gives None or the stage."""
    return lambda name: "deploy" if not vm.deploy( name ) else vm.smoke()


def behind_state( state, now, ahead ):
    """
    Track how long the VM has been behind the branch.

    Requires:
        - ahead is True when the run ended with the VM still behind the pick

    Ensures:
        - sets behind_since on the first run that ends behind and keeps it after that
        - clears behind_since and the stale mark when the run ended with the VM current
    """
    if ahead:
        state.setdefault( "behind_since", js.iso_now( now ) )
    else:
        state.pop( "behind_since", None )
        state.pop( "stale_filed_for", None )


def stale_due( state, now ):
    """Ensures: returns behind_since when the stretch is old enough and unfiled, else None."""
    since = state.get( "behind_since" )
    if since is None or state.get( "stale_filed_for" ) == since: return None
    return since if now - datetime.datetime.fromisoformat( since ) >= datetime.timedelta( days=STALE_DAYS ) else None


def promote( root, vm, sha, previous ):
    """
    Deploy the sha, smoke it and roll back when either fails.

    Requires:
        - previous is the sha the VM ran before the deploy, or None

    Ensures:
        - returns ( result, stage, detail ) where result is promoted, promoted-step-failed, rolled-back, rollback-failed or refused-vm-tree-dirty
        - a deploy whose required step failed after the restart, and whose smoke passed, is promoted-step-failed and not rolled back
        - a deploy refused for local changes on the VM is not rolled back, since nothing changed there, and the detail names the fix
        - a failure rolls back to previous and smokes again; with no previous or a previous this checkout does not hold, the rollback fails and says why
        - labels the VM's failure files with the sha being deployed, and the rollback's with a rollback- step
    """
    vm.sha = sha
    failed = with_ref( root, sha, deploy_and_smoke( vm ) )
    if failed is None and vm.step_failed is not None:
        return PROMOTED_STEP_FAILED, "deploy", f"the VM now runs {sha[ :12 ]}, but the deploy reported a failed step: {vm.step_failed}"
    if failed is None: return PROMOTED, None, f"the VM now runs {sha[ :12 ]}"
    if failed == "deploy" and vm.refused:
        return DIRTY_REFUSED, failed, ( f"refused: VM tree has local changes, so {sha[ :12 ]} was not deployed and nothing changed on the VM; "
                                        f"the promotion already passes {DISCARD_FLAG}, so a refusal means the wrapper did not take it; "
                                        "commit or discard the files the output names on the VM" )
    if previous is None or not holds_commit( root, previous ):
        return ROLLBACK_FAIL, failed, f"{failed} failed on {sha[ :12 ]}; the sha the VM ran before ({previous}) is unknown here, so no rollback was possible"
    vm.sha, vm.phase = previous, "rollback-"
    try:
        again = with_ref( root, previous, deploy_and_smoke( vm ) )
    finally:
        vm.sha, vm.phase = sha, ""
    if again is None: return ROLLED_BACK, failed, f"{failed} failed on {sha[ :12 ]}; the VM was rolled back to {previous[ :12 ]} and passed its smoke"
    return ROLLBACK_FAIL, failed, f"{failed} failed on {sha[ :12 ]}; the rollback to {previous[ :12 ]} also failed at {again}"


def settle( root, vm, sha, state, found ):
    """
    The part of a run that needs the VM running.

    Requires:
        - found is the power state read before this call; the VM is started here when it was not running

    Ensures:
        - returns ( result, stage, detail ); updates state with last_promoted_sha when the VM ends on sha
        - a VM already on sha is smoked first, since `decide` gets here only when this job has not seen that build pass: a pass is
          up to date, once the app server is seen to have loaded sha, and clears SMOKE_OWED; a failure stores no sha and deploys nothing, and is rollback-failed when SMOKE_OWED is
          set, else smoke-failed
        - a promoted or rolled-back result clears SMOKE_OWED, since each passed a smoke
        - a deploy that saved a patch of the VM's local changes names its path in detail, which the job summary and the printed line carry
        - the switch flips a deploy re-applied, warned about or failed on are named in detail too
        - a job running on the VM's app server defers the run before anything is sent or changed
        - the VM's seats are warned only when a deploy follows; a warning that could not be sent is named in detail and stops nothing
    """
    if found != RUNNING and not vm.start(): return VM_FAILED, "vm-start", f"the instance was {found} and could not be started"
    current = vm.deployed_sha()
    if current == sha:
        owed   = state.get( SMOKE_OWED )
        failed = vm.smoke()
        if failed is None and not vm.has_loaded( sha ): failed = IDENTITY_STAGE
        if failed is not None:
            why = "after a failed rollback" if owed else "and this job never saw it pass a smoke"
            return ( ROLLBACK_FAIL if owed else SMOKE_FAILED ), failed, f"{failed} failed on {sha[ :12 ]}, which the VM runs {why}; it is not recorded as promoted"
        state.pop( SMOKE_OWED, None )
        state.pop( IDENTITY_OWED, None )
        state[ "last_promoted_sha" ] = sha
        return UP_TO_DATE, None, f"the VM already runs {sha[ :12 ]} (read); its smoke passed{' after a failed rollback' if owed else ''}"
    if current is None: return VM_FAILED, "vm-sha", "the sha the VM runs could not be read"
    if current == "": return NO_STAMP, "vm-sha", ( f"the VM answered but {VM_DEPLOYED} holds no sha, so nothing was deployed; "
                                                   f"restore it with {VM_SCRIPT} deploy <branch>" )
    if vm.idle() != 0: return DEFERRED, "venue", f"the VM's test server is busy or unknown, so {sha[ :12 ]} waits for the next run"
    if vm.app_busy(): return DEFERRED, "app-busy", f"a job is running on the VM's app server, so {sha[ :12 ]} waits for the next run"
    unwarned = vm.warn_seats()
    result, stage, detail = promote( root, vm, sha, current )
    if unwarned: detail = f"{detail}; {unwarned}"
    if vm.patches: detail = f"{detail}; the VM had local changes, saved as a patch before the reset: {', '.join( vm.patches )}"
    if vm.flips: detail = f"{detail}; switch flips on the VM: {' | '.join( vm.flips )}"
    if result in ( PROMOTED, PROMOTED_STEP_FAILED ): state[ "last_promoted_sha" ] = sha
    if result in ( PROMOTED, PROMOTED_STEP_FAILED, ROLLED_BACK ):
        state.pop( SMOKE_OWED, None )
        state.pop( IDENTITY_OWED, None )      # the deploy restarted the app server
    return result, stage, detail


def name_login( vm, result, stage, detail ):
    """
    Name a lapsed gcloud login as the cause of a run it stopped.

    Requires:
        - the run's calls have been made, so vm.login_lapsed is settled

    Ensures:
        - turns vm-unreachable, deferred and smoke-failed into gcloud-login-expired when a call showed a lapsed login, keeping the old detail in brackets
        - leaves rollback-failed as it is and adds the lapse to its detail: the VM may run the build that failed, so a person must
          decide, and nothing may restart the run and record that build as promoted
        - returns any other result, and any run with a working login, as it was
    """
    fix = f"gcloud login expired; run `{gcloud_login.FIX_COMMAND}` on the dev host"
    if vm.login_lapsed and result == ROLLBACK_FAIL: return result, stage, f"{detail}; {fix}"
    if not vm.login_lapsed or result not in ( VM_FAILED, DEFERRED, SMOKE_FAILED ): return result, stage, detail
    return LOGIN_EXPIRED, stage, f"{fix} ({detail})"


def check_stored( vm, sha, state ):
    """
    Settle a run whose pick is already stored as promoted.

    Ensures:
        - a VM that is not running is not started: the result is up-to-date-unchecked, which reads as carried and never
          clean, and IDENTITY_OWED holds sha until a run finds the VM running
        - on a running VM, up to date when the app server has loaded sha, and IDENTITY_OWED is cleared
        - otherwise smoke-failed, and last_promoted_sha is removed, so the next run reads and smokes the VM again
        - an unreadable power state or stamp is vm-unreachable
    """
    note  = f"the VM already runs {sha[ :12 ]} (stored)"
    vm.sha = sha
    found = vm.power()
    if found is None: return name_login( vm, VM_FAILED, "vm-status", "the instance state could not be read" )
    if found != RUNNING:
        state[ IDENTITY_OWED ] = sha
        return UNCHECKED, None, f"{note}; the VM is {found}, so what its app server loaded was not checked and is still owed"
    if vm.deployed_sha() is None: return name_login( vm, VM_FAILED, "vm-sha", "the sha the VM runs could not be read" )
    loaded = vm.has_loaded( sha )
    state.pop( IDENTITY_OWED, None )
    if loaded: return UP_TO_DATE, None, f"{note}; its app server has loaded it"
    state.pop( "last_promoted_sha" )
    return name_login( vm, SMOKE_FAILED, IDENTITY_STAGE, f"{IDENTITY_STAGE} failed on {sha[ :12 ]}: the app server has not loaded it, so it is no longer recorded as promoted" )


def decide( root, vm, sha, state ):
    """
    Settle one run for a picked sha.

    Requires:
        - state is the stored dict; it is updated in place with last_promoted_sha on success

    Ensures:
        - returns ( result, stage, detail )
        - a stored last_promoted_sha equal to sha is settled by `check_stored`, which starts no VM, unless a smoke is owed
        - a stored last_result of rollback-failed sets SMOKE_OWED, so a later run that overwrites that result still owes the smoke
        - any other case starts the VM when needed and reads the sha it runs; when equal, `settle` smokes it before storing it
        - a busy or unknown test server defers the run, and so does a job running on the app server
        - the VM's power state is restored before returning, in every case that started it
        - a run stopped by a lapsed gcloud login is named so, by `name_login`
    """
    if state.get( "last_result" ) == ROLLBACK_FAIL: state[ SMOKE_OWED ] = True
    if not state.get( SMOKE_OWED ) and state.get( "last_promoted_sha" ) == sha: return check_stored( vm, sha, state )
    vm.sha = sha
    found  = vm.power()
    if found is None: return name_login( vm, VM_FAILED, "vm-status", "the instance state could not be read" )
    try:
        return name_login( vm, *settle( root, vm, sha, state, found ) )
    finally:
        if found != RUNNING: vm.restore( found )


def conclude( parts, now, trigger, result, stage, detail, started, state ):
    """
    Write the run's record and the state, and file the row the result calls for.

    Requires:
        - parts holds root, store, owner, the picked sha, saved (the failure files of this run) and flips, its switch flip lines

    Ensures:
        - writes the job summary and the state file; a promoted result also records last_promoted_at, in epoch seconds
        - keys the vm-no-stamp, login-expired and vm-dirty rows by the day the VM fell behind, so later tips in that stretch file no second row
        - files at most one row: the failure row, else the stale row; a row that cannot be sent is named in the evidence
        - names every failure file in the row's body, the evidence and the printed line
        - a run with a flip line that warns or says it failed reads warned where it would read clean
        - sends Rick one notification for the lines not already in state flips_told; a notification that cannot be sent is
          said in the evidence and tried again by the next run that raises them
        - records only sent `WARNING` lines in flips_told: a failed re-apply lost the flips again, so every run that has one sends it
        - a promoted result drops from flips_told any warning its deploy no longer raised, so one that returns is sent again
        - a deferred result writes the sha to DEFERRED_TIP, and a vm-unreachable result writes the sha and UNREACHABLE_MARK there
        - any other result removes that file when it names this sha
        - returns the exit code, 0 unless the result is a failure
    """
    root, store, owner, sha = parts[ "root" ], parts[ "store" ], parts[ "owner" ], parts[ "sha" ]
    state[ "last_attempt_at" ] = js.iso_now( now )
    state[ "last_result" ]     = result
    if result in ( PROMOTED, PROMOTED_STEP_FAILED ): state[ "last_promoted_at" ] = int( now.timestamp() )      # when the VM last took a build, whatever started it; the gate reads windows, not this
    behind_state( state, now, result in ( DEFERRED, ROLLED_BACK, ROLLBACK_FAIL, SMOKE_FAILED, VM_FAILED, NO_STAMP, LOGIN_EXPIRED, DIRTY_REFUSED ) )
    kind  = { PROMOTED_STEP_FAILED: "step-failed", ROLLED_BACK: "failed", ROLLBACK_FAIL: "rollback-failed", SMOKE_FAILED: "smoke-failed", VM_FAILED: "vm-unreachable", NO_STAMP: "vm-no-stamp",
              LOGIN_EXPIRED: "login-expired", DIRTY_REFUSED: "vm-dirty" }.get( result )
    since = None if kind else stale_due( state, now )
    if since is not None: kind = "stale"
    day   = state[ "behind_since" ][ :10 ] if result in ( NO_STAMP, LOGIN_EXPIRED, DIRTY_REFUSED ) else since[ :10 ] if since else None
    if parts[ "saved" ]: detail = f"{detail}; output: {', '.join( parts[ 'saved' ] )}"
    note = detail
    if kind is not None:
        sent = filing.send_row( row_payload( kind, sha, detail, owner, day ), store )
        note = f"{detail}; row {sent[ 'outcome' ]}"
        if since is not None and sent[ "outcome" ] in ( filing.FILED, filing.ALREADY ): state[ "stale_filed_for" ] = since
    outcome = SUMMARY_OF[ result ]
    alarms  = [ line for line in parts[ "flips" ] if line.startswith( FLIPS_ALARM ) ]
    heard   = state.get( "flips_told", [] )
    fresh   = [ line for line in dict.fromkeys( alarms ) if line not in heard ]
    if fresh:
        if dcd.live_notifier( "The test VM promotion raised a warning about your switch flips. Details are attached.", "\n".join( fresh ), job=JOB ): heard = heard + [ line for line in fresh if line.startswith( "WARNING" ) ]
        else: note = f"{note}; notification not sent"
    if result in ( PROMOTED, PROMOTED_STEP_FAILED ): heard = [ line for line in heard if line in alarms ]      # only a finished deploy shows a warning is gone
    state[ "flips_told" ] = heard
    if alarms and outcome == "clean": outcome = "warned"
    attempt = { "started_at": started, "finished_at": js.iso_now(), "trigger": trigger, "outcome": outcome,
                "stage": stage if outcome == "failed" else None, "failure": result if outcome == "failed" else None, "evidence": note, "mode": result }
    js.write_summary( parts[ "summary" ], JOB, attempt, now=now )
    write_json_atomic( parts[ "state_path" ], state )
    mark = parts[ "state_path" ].parent / DEFERRED_TIP
    if result == DEFERRED: mark.write_text( f"{sha}\n" )
    elif result == VM_FAILED: mark.write_text( f"{sha} {UNREACHABLE_MARK}\n" )
    elif mark.exists() and mark.read_text().split()[ :1 ] == [ sha ]: mark.unlink()      # settled, or failed on the VM: neither is run again by itself
    print( f"test-promotion: {result}: {note}" )
    return 1 if outcome == "failed" else 0


def wait_for_login( parts, now, trigger, login_detail, started, state ):
    """
    Record a run that a lapsed gcloud login stopped before it began.

    Requires:
        - parts is conclude's; login_detail is check_login's one line; state is the stored dict

    Ensures:
        - sets WAITING_KEY to now unless it is already set, and writes the state file
        - leaves last_attempt_at, last_result and behind_since as they were, and writes no failure file
        - files one row, keyed by the day the wait began, so a repeat of the same wait comes back already filed
        - writes a skipped summary with mode waiting-for-login, so consecutive_failures holds
        - a stored failed last_attempt stays as last_attempt, so the job still reads failing
        - returns 0
    """
    state.setdefault( WAITING_KEY, js.iso_now( now ) )
    write_json_atomic( parts[ "state_path" ], state )
    detail = ( f"{login_detail}; the promotion of {parts[ 'sha' ][ :12 ]} waits since {state[ WAITING_KEY ]}. Run `{gcloud_login.FIX_COMMAND}` on the dev host. "
               "The login check re-tests every 5 minutes and starts the promotion once the login works." )
    sent   = filing.send_row( row_payload( "login-expired", parts[ "sha" ], detail, parts[ "owner" ], state[ WAITING_KEY ][ :10 ] ), parts[ "store" ] )
    note   = f"{detail} Row {sent[ 'outcome' ]}."
    attempt = { "started_at": started, "finished_at": js.iso_now(), "trigger": trigger, "outcome": "skipped", "stage": None, "failure": None, "evidence": note, "mode": WAITING }
    js.write_summary( parts[ "summary" ], JOB, attempt, now=now, keep_failed=True )
    print( f"test-promotion: {WAITING}: {note}" )
    return 0


def is_docs_only( path ):
    """
    Whether one changed path is documentation that a deploy never needs.

    Requires:
        - path is repo-relative with forward slashes, as git prints it

    Ensures:
        - True for a path under one of DOCS_ONLY_DIRS, or equal to one of DOCS_ONLY_FILES
        - False for anything else, including a markdown file elsewhere in the tree
    """
    return path in DOCS_ONLY_FILES or path.startswith( DOCS_ONLY_DIRS )


def parse_windows( text ):
    """
    Read the promotion windows from the `test promotion windows` value.

    Requires:
        - text is the key's value: comma-separated H:MM or HH:MM times

    Ensures:
        - returns the windows as ( hour, minute ) pairs, sorted, at least one

    Raises:
        - ValueError naming the key when the list names no time, a time does not read, or a time repeats; blank entries are dropped, as split_csv does
    """
    times = []
    for part in csv_text.split_csv( text ):
        found = WINDOW_TIME.match( part )
        if found is None: raise ValueError( f"{WINDOWS_KEY} holds {part!r} in {text!r}, which is not an HH:MM time" )
        times.append( ( int( found.group( 1 ) ), int( found.group( 2 ) ) ) )
    if not times: raise ValueError( f"{WINDOWS_KEY} names no time in {text!r}" )
    if len( set( times ) ) != len( times ): raise ValueError( f"{WINDOWS_KEY} names a time twice in {text!r}" )
    return tuple( sorted( times ) )


def window_bounds( now_epoch, zone, windows ):
    """
    The promotion windows on either side of now.

    Requires:
        - windows is what parse_windows returns; zone is a ZoneInfo

    Ensures:
        - returns ( last, next ) in epoch seconds: the latest window at or before now, and the earliest after it
        - before the day's first window, last is yesterday's final one; after the final one, next is tomorrow's first
    """
    today = datetime.datetime.fromtimestamp( now_epoch, zone ).date()
    times = [ int( datetime.datetime( day.year, day.month, day.day, hour, minute, tzinfo=zone ).timestamp() )
              for day in ( today + datetime.timedelta( days=offset ) for offset in ( -1, 0, 1 ) ) for hour, minute in windows ]
    return max( t for t in times if t <= now_epoch ), min( t for t in times if t > now_epoch )


def landed_at( root, branch, sha ):
    """
    When the branch's tip landed there.

    Requires:
        - sha is the branch's tip, as pick_sha returned it

    Ensures:
        - returns the epoch seconds of the branch's newest reflog entry when that entry moved the branch to sha: when
          the ref moved, since a fast-forward keeps a seat's older commit date
        - returns the commit date of sha when the reflog cannot be read or its newest entry names another commit
    """
    try:
        newest, stamp = dcd.git( root, "log", "-g", "-1", "--date=unix", "--format=%H %gd", f"refs/heads/{branch}" ).split( " ", 1 )
    except ( RuntimeError, ValueError ):
        newest, stamp = None, ""
    found = REFLOG_STAMP.search( stamp )
    if newest == sha and found: return int( found.group( 1 ) )
    return int( dcd.git( root, "log", "-1", "--format=%ct", sha ) )


def clock( epoch, zone ):
    """Ensures: returns epoch as HH:MM in zone, for a detail line."""
    return datetime.datetime.fromtimestamp( epoch, zone ).strftime( "%H:%M" )


def landing_gate( root, branch, state, now_epoch, zone, windows, changed_fn=None ):
    """
    Decide whether the watcher starts a landing run for the branch's tip now.

    Requires:
        - state is the job's stored dict; zone is the app zone; windows is what parse_windows returns
        - changed_fn( root, base, head ) returns the changed paths, or None for the git diff of docs_only_diff

    Ensures:
        - returns ( verdict, sha, wait_seconds, detail ); verdict is GATE_SKIP, GATE_WAIT or GATE_PROMOTE
        - skip: a promoted sha is stored and every path changed since it is docs-only, and at least one changed
        - wait: the tip landed after the latest window at or before now; wait_seconds runs to the next window
        - promote otherwise, including when no sha is stored or the diff against it fails
        - skip is decided before wait, so a docs-only tip is set aside at once

    Raises:
        - RuntimeError from pick_sha when there is no branch to name
    """
    name, sha = pick_sha( root, branch )
    last   = state.get( "last_promoted_sha" )
    if last and last != sha:
        if changed_fn is None:
            from cosa.repo.doc_lint.docs_only_diff import changed_files as changed_fn
        try:
            paths = list( changed_fn( root, last, sha ) )
        except RuntimeError:
            paths = None
        if paths and all( is_docs_only( p ) for p in paths ):
            return GATE_SKIP, sha, 0, f"only docs changed since {last[ :12 ]} ({len( paths )} path(s))"
    last_window, next_window = window_bounds( now_epoch, zone, windows )
    landed = landed_at( root, name, sha )
    if landed > last_window:
        left = next_window - now_epoch
        return GATE_WAIT, sha, left, ( f"{sha[ :12 ]} landed at {clock( landed, zone )}, after the {clock( last_window, zone )} window; "
                                       f"the next window opens at {clock( next_window, zone )}, in {left}s" )
    return GATE_PROMOTE, sha, 0, f"code changed, or nothing is stored to compare with, and it landed by the {clock( last_window, zone )} window"



def run( root, now, trigger, branch, vm, store, owner, zone, check=False ):
    """
    One entry of the job.

    Requires:
        - trigger is cron, boot, hand or landing; vm is a Vm; zone is a ZoneInfo; store has query and create as the filer's store does

    Ensures:
        - returns the exit code
        - holds the run lock; a second run that finds it held writes its sha to DEFERRED_TIP and exits 0 at once
        - with check, prints what would happen and changes nothing, VM and files alike, and does not call gcloud
        - a due run asks gcloud_login.check_login through vm.runner before decide; a lapsed login ends it in wait_for_login
        - a working login, or one gcloud could not judge, removes WAITING_KEY and the run goes on: an unreachable VM is reported by its own path
        - a branch pick_sha refuses ends the run with exit 1 and no VM contact; the job summary records it as failed at
          pick-branch, except under check, and the printed line names why
    """
    folder     = pathlib.Path( root ) / "io" / "jobs" / JOB
    folder.mkdir( parents=True, exist_ok=True )
    state_path = folder / "state.json"
    state      = load_json_dict( state_path )
    started    = js.iso_now( now )
    try:
        name, sha = pick_sha( root, branch )
    except RuntimeError as error:
        attempt = { "started_at": started, "finished_at": js.iso_now(), "trigger": trigger, "outcome": "failed", "stage": "pick-branch",
                    "failure": "no-branch", "evidence": str( error ), "mode": "refused" }
        if not check: js.write_summary( str( folder / "job-summary.json" ), JOB, attempt, now=now )
        print( f"test-promotion: refused: {error}" )
        return 1
    if check:
        print( f"test-promotion --check: branch {name} at {sha[ :12 ]}; stored last promoted {state.get( 'last_promoted_sha' )}; "
               f"{'due' if due( trigger, state, now, zone ) else 'not due'} for {trigger}; the VM is not contacted" )
        return 0
    with open( folder / "run.lock", "w" ) as lock:
        try:
            fcntl.flock( lock, fcntl.LOCK_EX | fcntl.LOCK_NB )
        except OSError:
            ( folder / DEFERRED_TIP ).write_text( f"{sha}\n" )      # the holder may have picked an older commit
            print( "test-promotion: another run holds the lock, so this one exits" )
            return 0
        parts = { "root": root, "store": store, "owner": owner, "sha": sha, "summary": str( folder / "job-summary.json" ), "state_path": state_path, "saved": vm.saved, "flips": vm.flips }
        if not due( trigger, state, now, zone ):
            note    = f"an attempt is already recorded since the {SLOT_HOUR}:00 slot"
            attempt = { "started_at": started, "finished_at": js.iso_now(), "trigger": trigger, "outcome": "skipped", "stage": None, "failure": None, "evidence": note, "mode": "caught-up" }
            js.write_summary( parts[ "summary" ], JOB, attempt, now=now, keep_failed=True )
            print( f"test-promotion: {CAUGHT_UP}: {note}" )
            return 0
        login, login_detail = gcloud_login.check_login( vm.runner )
        if login == gcloud_login.LAPSED:
            return wait_for_login( parts, now, trigger, login_detail, started, state )
        state.pop( WAITING_KEY, None )
        result, stage, detail = decide( root, vm, sha, state )
        return conclude( parts, now, trigger, result, stage, detail, started, state )


def registry_owner( root ):
    """
    Read this job's owner from the job registry.

    Requires:
        - the registry under root lists test-promotion
    Ensures:
        - returns the owner of the registry's test-promotion entry as the store's persona key (the registry's "mr-radio" is "mr radio"), so a failure row and the jobs page name one owner
    Raises:
        - ValueError when the registry has no entry for this job, or is invalid
    """
    owners = [ j[ "owner" ] for j in jr.load_registry( root )[ "jobs" ] if j[ "job" ] == JOB ]
    if not owners: raise ValueError( f"the job registry has no {JOB} entry, so the failure rows have no owner" )
    return canonical_persona_key( owners[ 0 ] )


def gate_line( root, args, now, config ):
    """
    The landing gate's answer for the command line.

    Requires:
        - args carries branch and now ( epoch seconds or None ); now is a datetime seam or None; config is as main takes it

    Ensures:
        - returns landing_gate's ( verdict, sha, wait, detail ) at the caller's clock, with the windows and the zone from the configuration
        - returns ( GATE_REFUSE, "-", 0, why ) when there is no branch to name, or the windows or the zone key is missing or unreadable
    """
    now_s = args.now if args.now is not None else int( ( now or datetime.datetime.now().astimezone() ).timestamp() )
    state = load_json_dict( pathlib.Path( root ) / "io" / "jobs" / JOB / "state.json" )
    try:
        config = config_manager( config )
        return landing_gate( root, args.branch, state, now_s, app_zone( config ), parse_windows( config.get_required( WINDOWS_KEY ) ) )
    except ( RuntimeError, ValueError, MissingConfigKeyError ) as error:
        return GATE_REFUSE, "-", 0, str( error )


def main( argv=None, environ=None, runner=run_command, store=None, now=None, config=None ):
    """
    Run the job from the command line.

    Requires:
        - the checkout holds the registry, so LUPIN_ROOT or the project root names it

    Ensures:
        - returns the exit code of run
        - with --tip, prints the picked sha on one line and returns 0; no config, store, VM or file is touched
        - with --landing-gate, prints gate_line's verdict, sha, wait and detail on one line and returns 0; it reads
          state.json and the configuration and writes nothing; when environ lacks CONFIG_ENV it first adds the
          registry bootstrap settings, as job_run does, because the watcher passes only LUPIN_ROOT
        - store None builds the live store and config None builds the configuration manager; runner and now are test seams
    """
    environ = os.environ if environ is None else environ
    parser  = argparse.ArgumentParser( description="Promote the newest merged build to the cloud test VM, then smoke it." )
    parser.add_argument( "--branch", default=BRANCH_CURRENT, help="current (the branch the checkout has out) or a branch name; auto is refused" )
    parser.add_argument( "--trigger", default="cron", choices=sorted( TRIGGER_NAMES ) )
    parser.add_argument( "--owner", default=None, help="the persona the failure rows are filed for; default is this job's owner in the job registry" )
    parser.add_argument( "--check", action="store_true", help="print what would happen and change nothing" )
    parser.add_argument( "--tip", action="store_true", help="print the full sha a run would pick, and do nothing else" )
    parser.add_argument( "--landing-gate", action="store_true", help="print the watcher's decision for the tip: verdict, sha, seconds to wait, detail" )
    parser.add_argument( "--now", type=int, default=None, help="the caller's epoch seconds, so the gate uses the caller's clock" )
    args    = parser.parse_args( argv )
    root    = environ.get( "LUPIN_ROOT" ) or cu.get_project_root()
    if args.tip:
        print( pick_sha( root, args.branch )[ 1 ] )
        return 0
    if args.landing_gate:
        if CONFIG_ENV not in environ:                       # the watcher's unit sets only LUPIN_ROOT; job_run fills the rest the same way
            from cosa.rest.job_service import bootstrap_env
            environ.update( bootstrap_env( jr.load_registry( root ), root ) )
        print( " ".join( str( part ) for part in gate_line( root, args, now, config ) ) )
        return 0
    now     = now or datetime.datetime.now().astimezone()
    trigger = TRIGGER_NAMES[ args.trigger ]
    owner   = args.owner or ( None if args.check else registry_owner( root ) )      # a check files no row, so it needs no owner
    return run( root, now, trigger, args.branch, Vm( root, runner ), store or ( None if args.check else filing.LiveStore() ), owner, app_zone( config ), args.check )


if __name__ == "__main__":  # pragma: no cover - process entry point
    sys.exit( main() )
