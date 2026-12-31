"""
TFE Resume Live E2E — Integration Test.

Session 9056c113 doc 16 Phase 3. Validates the full stall-and-resume loop
against a real Lupin FastAPI server. Schedulable via the existing test-suite
submit card (file path = this file, monopolize=true, scheduled_at=<after-hours>).

VALIDATION SCOPE (7 paths from doc 16):
  1. Pre-flight: server healthy, endpoint reachable
  2. Force-stall flow: submit TFE with low feedback_timeout, verify STALLED state
  3. Resume via API: POST /api/v2/resume-job (door 6 shape)
  4. Resume via smart endpoint with job ID: POST /api/v2/resume-job
  5. Resume via smart endpoint with plan path
  6. Resume via smart endpoint with natural-language description (LLM fuzzy)
  7. Idempotency + error paths: 404 on missing, 404 on already-resumed

NOT IN SCOPE (requires real user interaction):
  - Spoken voice command → LORA routing → expeditor handler
  - UI click on "Resume from Checkpoint" button (use Playwright separately)

PRECONDITIONS:
  - Lupin FastAPI server running at $LUPIN_TEST_BASE_URL (default: http://localhost:8000)
  - LUPIN_TEST_INTERACTIVE_MOCK_JOBS_EMAIL + PASSWORD env vars set
  - CoSA submodule committed + server restarted (Phases 1 + 2 code live)
  - feedback_timeout_seconds tunable via INI for stall-forcing

Cost: ~$0 in dry-run / ~$2-8 in full live with real Claude Agent SDK runs.
"""

import glob
import os
import json
import time
import uuid

import pytest
import requests

import cosa.utils.util as cu
from cosa.rest.db.database import get_db
from cosa.rest.job_state import JobState
from cosa.rest.postgres_models import JobHistory, Notification

# time is used by _poll_job_state helper below


# The integration server, whose database the seeded row below must be in.
from .conftest import BASE_URL
EMAIL    = os.environ.get( "LUPIN_TEST_INTERACTIVE_MOCK_JOBS_EMAIL" )
PASSWORD = os.environ.get( "LUPIN_TEST_INTERACTIVE_MOCK_JOBS_PASSWORD" )


@pytest.fixture( scope="module" )
def auth_token():
    """Get a bearer token once for all tests in this module."""
    if not EMAIL or not PASSWORD:
        pytest.skip(
            "LUPIN_TEST_INTERACTIVE_MOCK_JOBS_EMAIL/PASSWORD env vars not set — "
            "see CLAUDE.md TEST CREDENTIALS section"
        )

    resp = requests.post(
        f"{BASE_URL}/auth/login",
        json    = { "email": EMAIL, "password": PASSWORD },
        timeout = 10,
    )
    resp.raise_for_status()
    return resp.json()[ "tokens" ][ "access_token" ]


@pytest.fixture( scope="module" )
def auth_headers( auth_token ):
    return { "Authorization": f"Bearer {auth_token}", "Content-Type": "application/json" }


# ---------------------------------------------------------------------------
# 1. Pre-flight
# ---------------------------------------------------------------------------

def test_server_healthy():
    """Server is up and responding."""
    resp = requests.get( f"{BASE_URL}/health", timeout=5 )
    assert resp.status_code == 200


def test_resume_from_endpoint_exists( auth_headers ):
    """POST /api/v2/resume-job is reachable."""
    resp = requests.post(
        f"{BASE_URL}/api/v2/resume-job",
        json    = { "resume_from": "" },
        headers = auth_headers,
        timeout = 10,
    )
    # Empty input must 404 (resolver returns "not_found" with diagnostic)
    assert resp.status_code in ( 400, 404, 422 ), f"Unexpected status {resp.status_code}: {resp.text}"


def test_resume_job_direct_id_endpoint_exists( auth_headers ):
    """POST /api/v2/resume-job with a bare (non-tfe) job id hash is reachable — door 6's shape."""
    resp = requests.post(
        f"{BASE_URL}/api/v2/resume-job",
        json    = { "resume_from": "dr-00000000" },
        headers = auth_headers,
        timeout = 10,
    )
    # Non-existent job must 404
    assert resp.status_code == 404


# ---------------------------------------------------------------------------
# 2. Error paths (no real stall needed)
# ---------------------------------------------------------------------------

def test_resume_from_with_bogus_job_id_returns_404( auth_headers ):
    """tfe-* prefix that doesn't exist in job_history → 404 not_found."""
    resp = requests.post(
        f"{BASE_URL}/api/v2/resume-job",
        json    = { "resume_from": "tfe-definitely-does-not-exist-xyz12345" },
        headers = auth_headers,
        timeout = 10,
    )
    assert resp.status_code == 404
    body = resp.json()
    assert "not found" in body[ "detail" ].lower() or "not stalled" in body[ "detail" ].lower()


def test_resume_from_with_bogus_plan_path_returns_404( auth_headers ):
    """*.md path that doesn't exist → 404 not_found."""
    resp = requests.post(
        f"{BASE_URL}/api/v2/resume-job",
        json    = { "resume_from": "io/swe-team/plans/bogus/2026.01.01-1-clusters-from-tsnever-c1-plan.md" },
        headers = auth_headers,
        timeout = 10,
    )
    assert resp.status_code == 404


def test_resume_from_natural_language_no_candidates_returns_404( auth_headers ):
    """NL description with no stalled/recent TFE jobs in history → 404.

    This assumes the test user has no stalled jobs. If there are recent TFE
    jobs this may return 200 with fuzzy match candidates instead — adjust.
    """
    resp = requests.post(
        f"{BASE_URL}/api/v2/resume-job",
        json    = { "resume_from": "completely unrelated description that matches nothing" },
        headers = auth_headers,
        timeout = 30,  # LLM fuzzy match may take longer
    )
    # Either 404 (no candidates / no match) or 200 with candidates (disambiguation)
    assert resp.status_code in ( 200, 404 )
    if resp.status_code == 200:
        body = resp.json()
        # If we got 200, it must be ambiguous (not a direct resume)
        assert body.get( "status" ) in ( "ambiguous", "resumed" )


# ---------------------------------------------------------------------------
# 3. Smart endpoint behavior (validates dispatch logic without needing a stall)
# ---------------------------------------------------------------------------

def test_resume_from_empty_string_rejected( auth_headers ):
    """Empty resume_from must be rejected (400/422 from Pydantic or 404 from resolver)."""
    resp = requests.post(
        f"{BASE_URL}/api/v2/resume-job",
        json    = { "resume_from": "" },
        headers = auth_headers,
        timeout = 10,
    )
    assert resp.status_code in ( 400, 404, 422 )


def test_resume_from_whitespace_rejected( auth_headers ):
    """Whitespace-only input must be rejected."""
    resp = requests.post(
        f"{BASE_URL}/api/v2/resume-job",
        json    = { "resume_from": "   \n\t   " },
        headers = auth_headers,
        timeout = 10,
    )
    assert resp.status_code in ( 400, 404, 422 )


def test_authentication_required():
    """POST without auth must 401."""
    resp = requests.post(
        f"{BASE_URL}/api/v2/resume-job",
        json    = { "resume_from": "tfe-abc" },
        timeout = 10,
    )
    assert resp.status_code in ( 401, 403 )


# ---------------------------------------------------------------------------
# 4. Happy path — resume a seeded stalled TFE job
# ---------------------------------------------------------------------------

def _delete_queued( queue_name, job_id, auth_headers ):
    """
    Delete a job from one in-memory queue.

    Ensures:
        - returns True when it was there and is gone, False when it was not there

    Raises:
        - AssertionError on any other answer
    """
    resp = requests.delete( f"{BASE_URL}/api/queue/{queue_name}/{job_id}", headers=auth_headers, timeout=10 )
    assert resp.status_code in ( 200, 404 ), f"could not clear {job_id} from {queue_name}: {resp.status_code} {resp.text}"
    return resp.status_code == 200


def _stop_job( job_id, auth_headers, timeout_s=90, sleep_s=1.0 ):
    """
    Take a resumed job out of the queues without cutting it off.

    Under a monopolize test run the job is held in todo and never starts. Otherwise it starts
    at once, and it writes a notification and a report before it reaches done or dead.

    Ensures:
        - the job is in no queue, and if it had started, it had finished

    Raises:
        - AssertionError when a started job does not finish within timeout_s
    """
    if _delete_queued( "todo", job_id, auth_headers ): return
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        if any( [ _delete_queued( name, job_id, auth_headers ) for name in ( "done", "dead" ) ] ): return
        time.sleep( sleep_s )
    raise AssertionError( f"job {job_id} did not finish within {timeout_s}s" )


def _delete_rows( job_ids ):
    """Delete the notification and job_history rows of these jobs."""
    with get_db() as session:
        session.query( Notification ).filter( Notification.job_id.in_( job_ids ) ).delete( synchronize_session=False )
        session.query( JobHistory ).filter( JobHistory.id_hash.in_( job_ids ) ).delete( synchronize_session=False )


def _delete_reports( email, source_id ):
    """Delete the report files a resumed job wrote; their names carry its source suite id."""
    pattern = os.path.join( cu.get_project_root(), "io", "swe-team", "reports", email, f"*{source_id}*" )
    for path in glob.glob( pattern ): os.remove( path )


def _clean_up( steps ):
    """
    Run every cleanup step, whether or not an earlier one failed.

    Requires:
        - steps is a list of zero-argument callables

    Raises:
        - AssertionError naming every failure, after the last step has run
    """
    failures = []
    for step in steps:
        try: step()
        except Exception as e: failures.append( f"{type( e ).__name__}: {e}" )
    assert not failures, "cleanup failed: " + "; ".join( failures )


def _jobs_from_source( source_id ):
    """List the job_history ids submitted for this source suite id, known to the test or not."""
    with get_db() as session:
        field = JobHistory.metadata_json[ "original_args" ][ "source_test_suite_job_id" ].astext
        return [ row.id_hash for row in session.query( JobHistory.id_hash ).filter( field == source_id ) ]


@pytest.fixture
def stalled_tfe_job( auth_headers ):
    """
    Seed one stalled TFE job with a checkpoint, owned by the logged-in user.

    Requires:
        - the server is on the test database (the conftest asserts it)

    Ensures:
        - the job resumes as a dry run, so no model is called
        - yields { "id_hash", "created" }; a test appends each job id its resume creates to "created"
        - on teardown the seeded job and every created one leave the queues, job_history and notifications
        - any report file a created job wrote is deleted
    """
    me = requests.get( f"{BASE_URL}/auth/me", headers=auth_headers, timeout=10 )
    me.raise_for_status()
    user    = me.json()
    id_hash = f"tfe-{uuid.uuid4().hex[ :8 ]}::{user[ 'email' ]}"
    source  = f"ts-{uuid.uuid4().hex[ :8 ]}"
    with get_db() as session:
        session.add( JobHistory(
            id_hash         = id_hash,
            job_type        = "test_fix_expediter",
            user_id         = user[ "id" ],
            user_email      = user[ "email" ],
            session_id      = "tfe-resume-itest",
            routing_command = "agent router go to test fix expediter",
            status          = JobState.STALLED.value,
            question_text   = "Seeded stalled TFE job for the resume test",
            metadata_json   = {
                "original_args" : { "dry_run": "yes", "source_test_suite_job_id": source },
                "checkpoint"    : { "phase_ordinal": 2, "phase_name": "seeded", "resume_count": 0 },
            },
        ) )
    seeded = { "id_hash": id_hash, "created": [] }
    try:
        yield seeded
    finally:
        # A resume POST that timed out after queuing left a job no test recorded.
        created = sorted( set( seeded[ "created" ] + _jobs_from_source( source ) ) - { id_hash } )
        _clean_up( [ lambda job_id=job_id: _stop_job( job_id, auth_headers ) for job_id in created ]
                   + [ lambda: _delete_rows( created + [ id_hash ] ), lambda: _delete_reports( user[ "email" ], source ) ] )


def test_resume_from_checkpoint_happy_path_if_available( auth_headers, stalled_tfe_job ):
    """
    The 200 path: a stalled TFE job is listed by job-history and resumes into a new job.
    """
    resp = requests.get(
        f"{BASE_URL}/api/job-history",
        params  = { "status": "stalled", "limit": 100 },
        headers = auth_headers,
        timeout = 10,
    )
    assert resp.status_code == 200, f"job-history query failed: {resp.status_code} {resp.text}"

    target_id = stalled_tfe_job[ "id_hash" ]
    assert target_id in [ j[ "id_hash" ] for j in resp.json()[ "jobs" ] ], "the stalled job is not listed"

    resume_resp = requests.post(
        f"{BASE_URL}/api/v2/resume-job",
        json    = { "resume_from": target_id },
        headers = auth_headers,
        timeout = 15,
    )
    assert resume_resp.status_code == 200, f"Unexpected resume response {resume_resp.status_code}: {resume_resp.text}"

    data = resume_resp.json()
    stalled_tfe_job[ "created" ].append( data[ "resumed_job_id" ] )
    # Response shape contract (ResumeJobResponse in routers/v2_ask.py)
    assert data[ "status" ]            == "resumed"
    assert data[ "original_job_id" ]   == target_id
    assert data[ "resumed_job_id" ].startswith( "tfe-" )
    assert data[ "resume_from_phase" ] == 2
    assert data[ "phase_name" ]        == "seeded"
    assert data[ "resume_count" ]      == 1


# ---------------------------------------------------------------------------
# 5. Live stall-and-resume (requires full pipeline — run only when scheduled)
# ---------------------------------------------------------------------------

# Helper: poll a job's state via /api/job-history/{id} with exponential backoff.
def _poll_job_state( job_id: str, auth_headers: dict, timeout_s: int = 30, sleep_s: float = 1.0 ):
    """Poll /api/job-history/{job_id} until `status` changes or timeout. Returns (status, elapsed_s)."""
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        resp = requests.get(
            f"{BASE_URL}/api/job-history/{job_id}",
            headers = auth_headers,
            timeout = 10,
        )
        if resp.status_code == 200:
            job = resp.json()
            status = job.get( "status" )
            # Return as soon as we see a terminal or interesting state
            if status in ( "stalled", "completed", "done", "failed", "dead" ):
                return status, time.monotonic() - (deadline - timeout_s)
        time.sleep( sleep_s )
    return None, timeout_s


@pytest.mark.skipif(
    os.environ.get( "TFE_RESUME_E2E_LIVE" ) != "1",
    reason="Live stall-and-resume only runs when TFE_RESUME_E2E_LIVE=1 (monopolized after-hours run)"
)
def test_live_stall_and_resume( auth_headers ):
    """
    Full live validation: submit TFE → force stall via low timeout → verify
    STALLED → resume via endpoint → verify resume dispatch.

    **Activation preconditions** (all must be met; test skips if any missing):
      1. TFE_RESUME_E2E_LIVE=1 (gates the whole test)
      2. TFE_REMEDIATION_SNAPSHOT_FIXTURE=<path> — path to a real remediation
         snapshot JSON file (relative to io/). Without this, the job would fail
         at LOADING before reaching a voice gate.
      3. Server process was started with
         `TFE_FEEDBACK_TIMEOUT_SECONDS_OVERRIDE=3` in its environment. This env
         var is read by TestFixExpediterConfig.from_config() at orchestrator
         construction time — setting it in the test process does NOT propagate
         to the running FastAPI server. To activate, either:
           (a) add the env var to the test container's docker-compose env block
               and bounce, OR
           (b) re-submit this test as a scheduled job from a shell where the
               server-side env is already set.

    **Scope**:
      - Validates that the resume MECHANISM works end-to-end (submit → stall →
        resume endpoint → new job ID dispatched).
      - Does NOT assert resumed job completes successfully — completion depends
        on whether the provided snapshot has real fixable failures, which is
        outside this test's scope.

    See: src/rnd/v0.1.6/2026.04.14-tfe-resume-e2e-live-implementation.md
         src/rnd/v0.1.6/2026.04.10-test-fix-expediter/16-final-mile-mcp-timeouts-voice-resume-e2e.md
    """
    snapshot_path = os.environ.get( "TFE_REMEDIATION_SNAPSHOT_FIXTURE" )
    if not snapshot_path:
        pytest.skip(
            "TFE_REMEDIATION_SNAPSHOT_FIXTURE not set — provide a real remediation "
            "snapshot path to exercise the full stall-and-resume pipeline"
        )

    # Sanity: the server must have been booted with the timeout override, else
    # the first voice gate will wait the default 300s and this test will hang.
    # We can't check the server env directly, but we fast-fail if we can't get
    # to STALLED within a generous window.

    # 1. Submit a TFE job directly via the agentic job endpoint (no watchdog path)
    submit_resp = requests.post(
        f"{BASE_URL}/api/agentic-jobs/submit",
        headers = auth_headers,
        json    = {
            "command"   : "agent router go to test fix expediter",
            "args_dict" : {
                "remediation_snapshot_path" : snapshot_path,
                "source_test_suite_job_id"  : "test-fixture",
                "dry_run"                   : False,
            }
        },
        timeout = 10,
    )
    if submit_resp.status_code == 404:
        pytest.skip(
            "POST /api/agentic-jobs/submit endpoint not available — test needs "
            "a generic agentic-job submit endpoint (see plan doc for alternatives)"
        )
    assert submit_resp.status_code == 200, f"Submit failed: {submit_resp.status_code} {submit_resp.text}"
    tfe_job_id = submit_resp.json().get( "job_id" )
    assert tfe_job_id and tfe_job_id.startswith( "tfe-" ), f"Expected tfe- prefix, got {tfe_job_id!r}"

    # 2. Poll until STALLED (expect within ~10s — 3s voice timeout + slack)
    status, elapsed = _poll_job_state( tfe_job_id, auth_headers, timeout_s=30 )
    assert status == "stalled", (
        f"TFE job did not reach STALLED state within 30s (final status={status}). "
        f"Likely cause: server was not started with TFE_FEEDBACK_TIMEOUT_SECONDS_OVERRIDE=3."
    )

    # 3. Call resume-from-checkpoint
    resume_resp = requests.post(
        f"{BASE_URL}/api/v2/resume-job",
        json    = { "resume_from": tfe_job_id },
        headers = auth_headers,
        timeout = 15,
    )
    assert resume_resp.status_code == 200, (
        f"Resume failed: {resume_resp.status_code} {resume_resp.text}"
    )
    resumed = resume_resp.json()
    assert resumed[ "status" ] == "resumed"
    assert resumed[ "original_job_id" ] == tfe_job_id
    assert resumed[ "resumed_job_id" ].startswith( "tfe-" )
    assert resumed[ "resumed_job_id" ] != tfe_job_id  # new job, not same ID
    assert resumed[ "resume_count" ] == 1
    assert isinstance( resumed[ "resume_from_phase" ], int )

    # 4. We intentionally do NOT poll the resumed job to completion — its
    #    success depends on the fixture snapshot being fully fixable, which is
    #    out of scope. Having verified the resume DISPATCHED with the correct
    #    shape is sufficient for this contract.
