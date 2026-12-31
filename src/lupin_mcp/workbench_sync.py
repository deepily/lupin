"""
Bring the test VM's workbench copy to the working tip and refresh its search index.

The workbench copy is a second Lupin checkout on the VM, beside the promoted platform copy. It is where
kernel work happens, and reuse search on the VM reads its index. The VM holds no git credentials, so the
commits travel as a git bundle. The job writes its own bundle and copies it with `lupin-vm.sh push-file`.
Only the workbench copy fetches from it, and a deploy's bundle is a different file.

One run goes in this order. It picks the head of the branch the main checkout has out. A stored synced sha
equal to the pick ends the run with no VM contact. A VM that is not running ends it too; this job never
starts the VM. Otherwise it takes its own run lock, so two entries cannot write the bundle at once.
Under it, the bundle is pushed, the workbench copy is fast-forwarded and given back to uid 1001, its owner,
and its index is refreshed. The sha is recorded only when every step succeeded.

Nothing in the platform copy is written, its .git included. A workbench copy with uncommitted edits, or
with commits that are not on the branch, keeps its HEAD and files and is reported.

The job is off until the INI key `cron job workbench-sync enabled` is true. Nothing schedules it: it runs only
when someone presses Run now on the background jobs page, or runs it by hand.

Usage:  python -m lupin_mcp.workbench_sync [--branch current|<name>] [--trigger cron|boot|hand|landing]

Exit codes: 0 synced, up to date, skipped or put off; 1 for any failure.
"""
import argparse
import datetime
import os
import pathlib
import subprocess
import sys

import cosa.utils.util as cu
from cosa.utils import secret_redaction
from cosa.utils.atomic_json import load_json_dict, write_json_atomic
from lupin_mcp import daily_test_promotion as dtp
from lupin_mcp import duplicate_check_daily as dcd
from lupin_mcp import job_run
from lupin_mcp import job_summary as js
from lupin_mcp import vm_access

JOB             = "workbench-sync"
NAME            = "lupin-workbench"
SYNC_REF        = "refs/workbench/tip"      # outside refs/heads, so no branch is made
PROJECTS_DIR    = "/mnt/lupin-data"
PLATFORM        = f"{PROJECTS_DIR}/lupin"
WORKBENCH       = f"{PROJECTS_DIR}/{NAME}"
BUNDLE          = f"{PROJECTS_DIR}/{NAME}.bundle"          # this job's own; a deploy writes lupin-wip.bundle
OWNER_UID       = "1001:1001"
INDEX_DIR       = "src/docs/index"      # where a Lupin tree's symbol index is written
HANDOFF_KEY     = "reuse candidate purpose handoff subdir"
TIMEOUTS        = { "push-file": 900, "update": 900, "refresh": 3600 }
LOCK_HELD_EXIT  = 4      # reuse-vector-refresh.sh: another build holds the build lock
UPDATE_FAILURES = { 10: "the workbench copy is not on the VM",
                    11: "the workbench copy has uncommitted changes, so it was left as it is",
                    12: "the workbench copy has commits that are not on the branch, so it was left as it is",
                    13: f"the platform copy has no settings for {NAME} yet; promote it first",
                    14: "the workbench copy could not be fast-forwarded, so it was left as it is" }
TAIL_LINES      = 8


def update_command():
    """
    Build the shell command that fast-forwards the workbench copy on the VM.

    Ensures:
        - fetches SYNC_REF from the bundle and fast-forwards only, with git under sudo
        - gives the workbench .git back to OWNER_UID on every exit once the checkout is entered, a failed one included
        - exits 10 with no workbench checkout, 13 when the platform copy's INI lacks the repo's keys, 11 on uncommitted tracked edits, 12 when HEAD is not an ancestor of the fetched tip and 14 when the fast-forward fails; none of these moves the workbench HEAD
        - only reads the platform copy
        - purges __pycache__ and leaves the index folder and the purpose hand-off folder group-writable for the login user, who runs the refresh
    """
    git  = f"sudo git -c safe.directory={WORKBENCH}"
    skip = f"\\( -path './{INDEX_DIR}' -o -path \"./$handoff\" \\) -prune -o"
    return "\n".join( [
        "set -e",
        f"test -d {WORKBENCH}/.git || exit 10",
        f"grep -q '^external repo {NAME} model transport' {PLATFORM}/src/conf/lupin-app.ini || exit 13",
        f"cd {WORKBENCH}",
        f"trap 'sudo chown -R {OWNER_UID} .git' EXIT",      # git under sudo leaves root-owned files behind
        f"dirty=\"$( {git} status --porcelain --untracked-files=no )\"",
        "[ -z \"$dirty\" ] || { echo \"$dirty\"; exit 11; }",
        f"{git} fetch {BUNDLE} {SYNC_REF}",
        f"{git} merge-base --is-ancestor HEAD FETCH_HEAD || exit 12",   # a merge alone passes a copy that is ahead
        f"{git} merge --ff-only FETCH_HEAD || exit 14",
        f"handoff=\"$( sed -n 's/^{HANDOFF_KEY} *= *//p' src/conf/lupin-app.ini | head -1 )\"",
        "[ -n \"$handoff\" ] || { echo 'no purpose hand-off folder in the settings'; exit 1; }",
        "sudo find src -name '__pycache__' -type d -prune -exec rm -rf {} +",
        f"sudo find . {skip} -exec chown -h {OWNER_UID} {{}} +",
        f"for folder in {INDEX_DIR} \"$handoff\"; do",
        "  sudo install -d -m 2775 -o 1001 -g \"$( id -g )\" \"$folder\"",
        "  sudo chgrp -R \"$( id -g )\" \"$folder\" && sudo chmod -R g+rwX \"$folder\"",
        "done",
        f"{git} rev-parse HEAD",
    ] )


def refresh_command():
    """
    Build the shell command that refreshes the workbench copy's search index on the VM.

    Ensures:
        - runs the platform copy's reuse-vector-refresh.sh against the workbench copy with --force, which skips the once-a-day rule and still does nothing when the set is current
        - carries the data folder, the planning repo, git's safe.directory and a search path with ~/.local/bin, where agy is; a non-interactive ssh shell has none of them
    """
    return " ".join( [
        "PATH=\"$HOME/.local/bin:$PATH\"",
        f"LUPIN_ROOT={PLATFORM}",
        f"DEEPILY_DATA_DIR={PROJECTS_DIR}/projects-data",
        f"PLANNING_IS_PROMPTING_ROOT={PROJECTS_DIR}/planning-is-prompting",
        "GIT_CONFIG_COUNT=1 GIT_CONFIG_KEY_0=safe.directory",
        f"GIT_CONFIG_VALUE_0={WORKBENCH}",
        f"REUSE_VECTOR_REFRESH_ROOT={WORKBENCH}",
        "REUSE_VECTOR_REFRESH_ENV=\"$HOME/.lupin/reuse-vector-refresh.env\"",
        f"{PLATFORM}/src/scripts/reuse-vector-refresh.sh --force",
    ] )


def call_wrapper( runner, script, env, kind, args ):
    """
    Make one lupin-vm.sh call.

    Requires:
        - runner has subprocess.run's signature; kind is a TIMEOUTS key

    Ensures:
        - returns ( exit code, the last TAIL_LINES lines of each stream, stdout first, with credentials replaced )
        - returns exit code 127 and the error text when the call cannot start or runs past its timeout
    """
    try:
        done = runner( [ script, *args ], capture_output=True, text=True, timeout=TIMEOUTS[ kind ], env=env )
    except ( OSError, subprocess.TimeoutExpired ) as error:
        return 127, str( error )
    tail = "\n".join( "\n".join( stream.strip().split( "\n" )[ -TAIL_LINES: ] ) for stream in ( done.stdout, done.stderr ) ).strip()      # each stream apart: ssh warnings fill stderr and would push out the reason on stdout
    return done.returncode, secret_redaction.redact_output( tail, secret_redaction.credential_env_values( env ), () )


def push_and_update( root, sha, script, env, runner ):
    """
    Push the bundle to the VM and fast-forward the workbench copy.

    Requires:
        - the caller holds this job's run lock

    Ensures:
        - points `SYNC_REF` at sha and bundles it beside the job's summary, under `BUNDLE`'s name
        - copies that file to `BUNDLE`, then updates the workbench copy, and stops at the first call that fails
        - returns None when both succeeded, else ( "failed", stage, detail )
    """
    dcd.git( root, "update-ref", SYNC_REF, sha )
    bundle = pathlib.Path( root ) / "io" / "jobs" / JOB / pathlib.Path( BUNDLE ).name
    bundle.parent.mkdir( parents=True, exist_ok=True )
    dcd.git( root, "bundle", "create", str( bundle ), SYNC_REF )
    code, tail = call_wrapper( runner, script, env, "push-file", [ "push-file", str( bundle ), BUNDLE ] )
    if code != 0: return "failed", "push-file", f"exit {code}: {tail}"
    code, tail = call_wrapper( runner, script, env, "update", [ "run", update_command() ] )
    if code != 0: return "failed", "update", f"{UPDATE_FAILURES.get( code, f'exit {code}' )}: {tail}"
    return None


def sync( root, sha, script, env, runner ):
    """
    Move one commit to the workbench copy and refresh its index.

    Requires:
        - root is the checkout that holds sha; the VM is running

    Ensures:
        - returns ( outcome, stage, detail ), outcome one of "clean", "carried" and "failed"
        - holds this job's run lock over the bundle push, the fast-forward and the refresh
        - is "carried" when another run of this job holds that lock, or another index build holds the build lock
    """
    summary = pathlib.Path( root ) / "io" / "jobs" / JOB / "job-summary.json"
    with job_run.job_lock( str( summary ), "run.lock" ) as held:
        stopped = push_and_update( root, sha, script, env, runner ) if held else ( "carried", "lock", "another workbench sync is running; the next run tries again" )
        if not stopped: code, tail = call_wrapper( runner, script, env, "refresh", [ "run", refresh_command() ] )
    if stopped: return stopped
    if code == LOCK_HELD_EXIT: return "carried", "refresh", "another index build is running; the next run tries again"
    if code != 0: return "failed", "refresh", f"exit {code}: {tail}"
    return "clean", None, f"the workbench copy is at {sha[ :12 ]} with a current index"


def decide( root, branch, state, environ, runner ):
    """
    Work out what one run does, and do it.

    Ensures:
        - returns ( outcome, stage, detail, sha ), sha None when no commit could be picked
        - an unchanged tip ends the run before any VM call
        - a VM that is not running is skipped and is never started; a state that cannot be read is a failure
    """
    try:
        _, sha = dtp.pick_sha( root, branch )
    except RuntimeError as error:
        return "failed", "pick-branch", str( error ), None
    if state.get( "synced_sha" ) == sha: return "clean", None, f"already at {sha[ :12 ]}", sha
    try:
        script, env = vm_access.vm_env( environ, str( root ) )
    except vm_access.VmAccessError as error:
        return "failed", "vm-access", str( error ), sha
    power = vm_access.vm_state( script, env, runner )
    if power is None: return "failed", "vm-status", "the instance state could not be read", sha
    if power != dtp.RUNNING: return "skipped", None, f"the VM is {power}; {sha[ :12 ]} is synced when it next runs", sha
    return ( *sync( root, sha, script, env, runner ), sha )


def run( root, now, trigger, branch, environ, runner ):
    """
    One entry of the job.

    Requires:
        - trigger is cron, boot, hand or landing; now is aware

    Ensures:
        - writes the job summary, and state.json when a commit reached the workbench copy with a current index
        - prints one line and returns 1 for a failure, else 0
    """
    folder     = pathlib.Path( root ) / "io" / "jobs" / JOB
    state_path = folder / "state.json"
    folder.mkdir( parents=True, exist_ok=True )
    state   = load_json_dict( state_path )
    started = js.iso_now( now )
    outcome, stage, detail, sha = decide( root, branch, state, environ, runner )
    attempt = { "started_at": started, "finished_at": js.iso_now(), "trigger": trigger, "outcome": outcome,
                "stage": stage if outcome == "failed" else None, "failure": stage if outcome == "failed" else None, "evidence": detail, "mode": outcome }
    js.write_summary( str( folder / "job-summary.json" ), JOB, attempt, now=now )
    if outcome == "clean" and state.get( "synced_sha" ) != sha:
        write_json_atomic( state_path, { "synced_sha": sha, "synced_at": js.iso_now() } )
    print( f"{JOB}: {outcome}: {detail}" )
    return 1 if outcome == "failed" else 0


def main( argv=None, environ=None, runner=subprocess.run, now=None ):
    """
    Run the job from the command line.

    Ensures:
        - returns the exit code of run; runner and now are test seams
    """
    environ = os.environ if environ is None else environ
    parser  = argparse.ArgumentParser( description="Bring the test VM's workbench copy up to the working branch and refresh its index." )
    parser.add_argument( "--branch", default=dtp.BRANCH_CURRENT, help="current (the branch the checkout has out) or a branch name" )
    parser.add_argument( "--trigger", default="cron", choices=sorted( dtp.TRIGGER_NAMES ) )
    args    = parser.parse_args( argv )
    root    = environ.get( "LUPIN_ROOT" ) or cu.get_project_root()
    return run( root, now or datetime.datetime.now().astimezone(), dtp.TRIGGER_NAMES[ args.trigger ], args.branch, environ, runner )


if __name__ == "__main__":  # pragma: no cover - process entry point
    sys.exit( main() )
