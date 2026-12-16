#!/usr/bin/env python3
"""
submit-test-suite.py — submit one test-suite job to a Lupin server.

It posts to POST /api/v2/submit with the command `agent router go to test suite`.
The old /api/test-suite/submit door is retired and answers 410.

This is the sanctioned door for :8000 runs (CLAUDE.md section Testing venues).
It is wrapped so a seat does not hand-roll a login and a POST each time.
It does not check that the venue is idle.
Run `PYTHONPATH=src python3 -m cosa.rest.venue_idle --port 8000` first and read its exit code.

Usage:
    submit-test-suite.py --test-types e2e_b --pytest-args "-v -k 'name_a or name_b'"
    submit-test-suite.py --test-types e2e_a --scheduled-at 2026-09-28T19:00:00-04:00
    submit-test-suite.py --test-types integration --dry-run
    submit-test-suite.py --test-types integration --env LUPIN_TEST_V2_EVAL_LIMIT=20

`--demo-video-row <full row id>` asks for a silent demo video of the one test that proves a UI fix.
The row's priority is read from the task store on the dev server.
Only a P0 or P1 row is submitted for recording.

The test container refuses the unit suite through this door, dry run or not: the unit suite runs on the host with `pytest src/tests/unit/`.
`--env KEY=VALUE` (repeatable) sets an environment variable for that run's pytest process only.
The server keeps only names with a test-scoped prefix and drops the rest. Its log line is one
the submitter never sees, so this script refuses such a name here, before anything is sent.

Credentials: LUPIN_TEST_INTERACTIVE_MOCK_JOBS_EMAIL / _PASSWORD (the shared tester account).
auto_fix_on_failure defaults to False, the landing-run convention.
Pass --auto-fix only for a deliberate bug-hunt.

Exit codes: 0 submitted, 1 bad usage or missing credentials, 2 login failed, 3 submit refused.
Version 2 answers HTTP 200 with status "failed" for a refused submit.
An unknown suite name is one example, so the exit code reads the reply, not the HTTP code.
"""
import argparse, json, os, sys

# Bootstrap: this script runs before cosa is importable.
_lupin_root = os.environ.get( "LUPIN_ROOT" )
if _lupin_root is None:
    raise RuntimeError( "LUPIN_ROOT not set -- export LUPIN_ROOT=/path/to/project" )
_src_path = os.path.join( _lupin_root, "src" )
if _src_path not in sys.path: sys.path.insert( 0, _src_path )

import requests

from cosa.agents.test_suite import demo_recording
from cosa.agents.test_suite.v2_client import submit_body, read_reply
from cosa.agents.test_suite.job import TestSuiteJob
from lupin_cli.claude_code.hooks.lib import task_store_client
from lupin_cli.claude_code.hooks.lib.task_store_settings import load_task_store_settings


def parse_args( argv ):
    """
    Requires:
        - argv is a list of command-line strings

    Ensures:
        - returns the parsed namespace; --test-types is required
    """
    p = argparse.ArgumentParser( description="Submit one test-suite job." )
    p.add_argument( "--test-types",   required=True, help="comma-separated suite names, e.g. e2e_b or e2e_a,e2e_b" )
    p.add_argument( "--pytest-args",  default=None,  help="extra pytest args, one shell-style string" )
    p.add_argument( "--scheduled-at", default=None,  help="ISO datetime; omit to run now" )
    p.add_argument( "--base-url",     default=os.environ.get( "LUPIN_SCHEDULE_BASE_URL", "http://localhost:8000" ) )
    p.add_argument( "--auto-fix",     action="store_true", help="enable TFE auto-dispatch for this run" )
    p.add_argument( "--dry-run",      action="store_true", help="queue the job but skip the pytest subprocess" )
    p.add_argument( "--repo",         default=None,  help="a registered repo other than lupin: run its merge gates (doclint, reuse, repo-command, docstring-presence) in a detached copy" )
    p.add_argument( "--repo-ref",     default=None,  help="with --repo, the commit to measure; default HEAD of its checkout" )
    p.add_argument( "--repo-base",    default=None,  help="with --repo, the branch the work merges into; default main or origin/main" )
    p.add_argument( "--env",          action="append", default=[], metavar="KEY=VALUE",
                    help="environment variable for this run's pytest process; repeatable; "
                         f"the name must start with one of {', '.join( TestSuiteJob._ENV_VAR_ALLOWED_PREFIXES )}" )
    p.add_argument( "--demo-video-row", default=None, metavar="ROW_ID",
                    help="full id of the P0 or P1 UI-fix row whose proving test should be recorded" )
    return p.parse_args( argv )


def parse_env( pairs ):
    """
    Turn the --env values into the env_vars dict the suite job takes.

    Requires:
        - pairs is a list of strings from --env

    Ensures:
        - returns a dict of name to value; an empty list gives an empty dict
        - a value may be empty and may itself contain "="; only the first "=" splits
        - a later pair for the same name wins

    Raises:
        - ValueError naming the pair when it has no "=", has an empty name, or has a name
          the suite job's own filter would drop. The filter is asked, not restated
        - ValueError for a demo recording name: only --demo-video-row sets those, from the store
    """
    env_vars = {}
    for pair in pairs:
        name, sep, value = pair.partition( "=" )
        if not sep or not name:
            raise ValueError( f"--env takes KEY=VALUE, got {pair!r}" )
        if name.startswith( demo_recording.ENV_PREFIX ):
            raise ValueError( f"--env {name}: use --demo-video-row, which reads the row's priority from the task store" )
        if name not in TestSuiteJob._filter_env_vars( { name: value } ):
            raise ValueError( f"--env {name}: the server keeps only names starting with one of "
                              f"{', '.join( TestSuiteJob._ENV_VAR_ALLOWED_PREFIXES )} and would drop this one" )
        env_vars[ name ] = value
    return env_vars


def demo_video_env( row_id ):
    """
    Turn a row id into the env_vars that ask the suite job to record a demo video.

    Requires:
        - LUPIN_ROOT holds the hook-writer key file the task store accepts

    Ensures:
        - returns the row id and the priority the task store holds for it

    Raises:
        - ValueError when the store cannot be read, or the row is not P0 or P1
    """
    ok, status, body = task_store_client.get_task(
        load_task_store_settings(), task_store_client.read_api_key(), row_id )
    if not ok:
        raise ValueError( f"--demo-video-row: the task store answered {status}: {body}" )
    if body.get( "priority" ) not in demo_recording.RECORDED_PRIORITIES:
        raise ValueError( f"--demo-video-row: only P0 and P1 fixes are recorded; this row is {body.get( 'priority' )}" )
    return { demo_recording.ROW_ENV: body[ "id" ], demo_recording.PRIORITY_ENV: body[ "priority" ] }


def build_payload( args ):
    """
    Requires:
        - args is the namespace from parse_args

    Ensures:
        - returns the JSON body for /api/v2/submit, omitting unset optional fields
        - --env pairs travel as args.env_vars; with none given the field is absent
        - --demo-video-row adds the row's id and stored priority to args.env_vars
        - --repo, --repo-ref and --repo-base travel only when given

    Raises:
        - ValueError from parse_env for a malformed or refused --env pair, or from demo_video_env
        - auto_fix_on_failure is always sent (False unless --auto-fix), per the landing-run convention
    """
    return submit_body(
        args.test_types,
        pytest_args         = args.pytest_args,
        dry_run             = args.dry_run,
        auto_fix_on_failure = args.auto_fix,
        env_vars            = { **parse_env( args.env ), **( demo_video_env( args.demo_video_row ) if args.demo_video_row else {} ) },
        scheduled_at        = args.scheduled_at,
        repo                = args.repo,
        repo_ref            = args.repo_ref,
        repo_base           = args.repo_base,
    )


def main( argv ):
    """
    Requires:
        - the tester credentials are exported

    Ensures:
        - prints the server's response and returns an exit code per the module docstring
    """
    args     = parse_args( argv )
    try:
        payload = build_payload( args )
    except ValueError as e:
        print( f"ERROR: {e}", file=sys.stderr )
        return 1
    email    = os.environ.get( "LUPIN_TEST_INTERACTIVE_MOCK_JOBS_EMAIL" )
    password = os.environ.get( "LUPIN_TEST_INTERACTIVE_MOCK_JOBS_PASSWORD" )
    if not email or not password:
        print( "ERROR: set LUPIN_TEST_INTERACTIVE_MOCK_JOBS_EMAIL and _PASSWORD", file=sys.stderr )
        return 1

    login = requests.post( f"{args.base_url}/auth/login", json={ "email": email, "password": password }, timeout=10 )
    if login.status_code != 200:
        print( f"ERROR: login to {args.base_url} answered {login.status_code}: {login.text[ :300 ]}", file=sys.stderr )
        return 2
    token = login.json()[ "tokens" ][ "access_token" ]

    print( f"POST {args.base_url}/api/v2/submit {json.dumps( payload )}" )
    resp = requests.post( f"{args.base_url}/api/v2/submit",
                          headers={ "Authorization": f"Bearer {token}" }, json=payload, timeout=10 )
    print( f"HTTP {resp.status_code}: {resp.text[ :1000 ]}" )
    try:    body = resp.json()
    except ValueError: body = None
    ok, info = read_reply( resp.status_code, body )
    if ok: print( f"queued: job_id={info[ 'job_id' ]} queue_position={info[ 'queue_position' ]}" )
    else:  print( f"REFUSED: {info[ 'error' ]}", file=sys.stderr )
    return 0 if ok else 3


if __name__ == "__main__":
    sys.exit( main( sys.argv[ 1: ] ) )
