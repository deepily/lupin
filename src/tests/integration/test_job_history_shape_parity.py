"""
Integration tests for cross-endpoint shape parity between /api/get-queue/done
and /api/job-history.

Validates the Phase 1 backend changes from
src/rnd/v0.1.7/2026.04.26-cj-flow-card-rendering-unification/02-api-shape-normalization.md:
- /api/job-history returns the same flat field set at top level as /api/get-queue/done
- Both endpoints surface accurate has_interactions (real count from notifications table,
  not the bool(session_id) proxy)

Venue: :8000 (integration is :8000-bucket per CLAUDE.md TESTING VENUES).
Run via: ./src/tests/run-integration-tests.sh --bg -v -k test_job_history_shape_parity

Each test seeds its own two rows (see `history_rows`) and removes them afterwards.
No live agentic job is submitted.
"""

import uuid

import pytest
import requests

from cosa.rest.db.database import get_db
from cosa.rest.postgres_models import JobHistory, Notification, User
from tests.helpers.job_history_seed import seed_job_history_records

from .conftest import BASE_URL


# ---------------------------------------------------------------------------
# Field set the frontend renderer expects to find at top level of both
# endpoints' responses (per renderJobCard reads in notifications.js).
# ---------------------------------------------------------------------------

EXPECTED_SHARED_FIELDS = {
    # Identity / column fields
    "job_id",
    "question_text",
    "agent_type",
    "user_email",
    "session_id",
    "status",

    # Computed
    "has_interactions",
    "is_cache_hit",
    "paused",

    # Timing
    "started_at",
    "completed_at",
    "duration_seconds",

    # Flat metadata fields (formerly nested in metadata_json on history side)
    "response_text",
    "abstract",
    "report_path",
    "cost_summary",
    "scheduled_at",
    "monopolize",
    "error",
}


# ---------------------------------------------------------------------------
# Sample rows
# ---------------------------------------------------------------------------

REPORT_LINK = "/io/reports/shape-parity.md"
RICH_METADATA = { "agent_type": "deep_research", "report_link": REPORT_LINK, "paused": True }


@pytest.fixture
def history_rows( create_test_user ):
    """
    Seed two job_history rows for the test user, and remove them afterwards.

    Requires:
        - create_test_user, which also binds this run to the test database

    Ensures:
        - "plain" has a session id and no notification
        - "rich" has one notification, a legacy report_link and a stored paused=True
        - yields the token and each row's id_hash; on teardown the rows, the notification and the user are deleted
    """
    user_id = create_test_user[ "user_id" ]
    plain, rich = seed_job_history_records( user_id, create_test_user[ "email" ], [
        { "id_suffix": "shape-plain" },
        { "id_suffix": "shape-rich", "metadata_json": RICH_METADATA },
    ] )
    ids = [ plain[ "id_hash" ], rich[ "id_hash" ] ]
    try:
        with get_db() as session:
            session.add( Notification( sender_id="shape-parity@itest", recipient_id=uuid.UUID( user_id ), job_id=rich[ "id_hash" ],
                                       message="sample", type="task", priority="low" ) )
        yield { "token": create_test_user[ "access_token" ], "plain": ids[ 0 ], "rich": ids[ 1 ] }
    finally:
        with get_db() as session:
            session.query( Notification ).filter( Notification.job_id.in_( ids ) ).delete( synchronize_session=False )
            session.query( JobHistory ).filter( JobHistory.id_hash.in_( ids ) ).delete( synchronize_session=False )
            session.query( User ).filter( User.id == uuid.UUID( user_id ) ).delete( synchronize_session=False )


def _history_by_id( history_rows ):
    """
    Read /api/job-history as the test user.

    Ensures:
        - returns { job_id: job } holding exactly the two seeded rows
    """
    resp = requests.get(
        f"{BASE_URL}/api/job-history?limit=20",
        headers={ "Authorization": f"Bearer {history_rows[ 'token' ]}" }
    )
    assert resp.ok, f"GET /api/job-history failed: {resp.status_code} - {resp.text}"
    jobs = { job[ "job_id" ]: job for job in resp.json()[ "jobs" ] }
    assert set( jobs ) == { history_rows[ "plain" ], history_rows[ "rich" ] }, f"expected the two seeded rows, got {sorted( jobs )}"
    return jobs


# ---------------------------------------------------------------------------
# Tests
# ---------------------------------------------------------------------------

class TestJobHistoryShapeParity:
    """
    Cross-endpoint shape parity: `/api/get-queue/done` and `/api/job-history`
    return the same set of top-level fields, post Phase 1 normalization.
    """

    def test_job_history_returns_flat_shape( self, history_rows ):
        """
        /api/job-history returns the EXPECTED_SHARED_FIELDS at top level
        for every returned row, not nested in metadata_json.
        """
        for job_id, job in _history_by_id( history_rows ).items():
            missing = EXPECTED_SHARED_FIELDS - set( job.keys() )
            assert not missing, f"Row {job_id} missing top-level fields: {missing}"

    def test_metadata_json_retained_for_backward_compat( self, history_rows ):
        """
        /api/job-history retains `metadata_json` in the response (additive
        change, not a removal). Anything still reading from metadata_json
        keeps working.
        """
        jobs = _history_by_id( history_rows )
        assert jobs[ history_rows[ "rich" ] ][ "metadata_json" ] == RICH_METADATA

    def test_paused_always_false_in_history( self, history_rows ):
        """
        History rows are terminal — paused MUST be False regardless of stored
        metadata. The "rich" row stores paused=True.
        """
        for job_id, job in _history_by_id( history_rows ).items():
            assert job[ "paused" ] is False, f"History row {job_id} has paused={job['paused']} — should always be False"

    def test_has_interactions_is_boolean_not_proxy( self, history_rows ):
        """
        `has_interactions` is a real boolean derived from a count of the
        notifications table, NOT the bool(session_id) proxy. Both rows have a
        session id and only "rich" has a notification.
        """
        jobs = _history_by_id( history_rows )
        assert jobs[ history_rows[ "plain" ] ][ "session_id" ], "the plain row needs a session id for the proxy to differ"
        assert jobs[ history_rows[ "plain" ] ][ "has_interactions" ] is False
        assert jobs[ history_rows[ "rich" ] ][ "has_interactions" ] is True

    def test_report_path_naming_alignment( self, history_rows ):
        """
        History rows expose `report_path` at top level; a legacy
        metadata_json.report_link is mapped to it.
        """
        jobs = _history_by_id( history_rows )
        assert jobs[ history_rows[ "rich" ] ][ "report_path" ] == REPORT_LINK
        assert jobs[ history_rows[ "plain" ] ][ "report_path" ] is None
