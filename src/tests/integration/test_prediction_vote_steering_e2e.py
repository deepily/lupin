#!/usr/bin/env python3
"""
Integration tests: which stored cases steer a yes/no prediction, on the live server.

Only the recipient's own human answers vote; an approved one weighs more, a rejected one counts against.
A thumbs vote on a hint is stored as "hint_vote" and casts none, as the 18 November remediation plan decided.
Run it on the test server only, as a scheduled integration run: it writes to the database.

Requires:
    - the test server under the testing config block
    - the test database and the embedding provider reachable
    - vote weights at their defaults, approved 2.0 and rejected 2.0
"""

import os

import json
import time
import uuid
import threading

import requests
import pytest

import cosa.utils.util as cu
from tests.helpers.dev_server_guard import refuse_dev_server

BASE_URL           = refuse_dev_server( os.environ.get( "LUPIN_TEST_BASE_URL", "http://localhost:8000" ) )
TEST_LANCEDB_TABLE = "prediction_decisions_test"


def _send_notification_sse( headers, params, result_holder ):
    """Send a response-required notification in a background thread (SSE blocks)."""
    try:
        r = requests.post( f"{BASE_URL}/api/notify", headers=headers, params=params,
                           stream=True, timeout=30 )
        result_holder[ "status_code" ] = r.status_code
        for line in r.iter_lines():
            pass  # drain the SSE stream until the response/timeout closes it
    except Exception as e:
        result_holder[ "error" ] = str( e )


def _find_notification_id( session_factory ):
    """Most recent notification ID from the DB, or None."""
    from cosa.rest.postgres_models import Notification

    with session_factory() as session:
        notif = session.query( Notification ).order_by(
            Notification.created_at.desc()
        ).first()
        if notif:
            return str( notif.id )
    return None


def _get_prediction_log( session_factory, notification_id ):
    """prediction_log row for a notification (detached), or None."""
    from sqlalchemy.orm import make_transient
    from cosa.rest.db.repositories.prediction_log_repository import PredictionLogRepository

    with session_factory() as session:
        repo = PredictionLogRepository( session )
        log  = repo.get_by_notification_id( notification_id )
        if log is not None:
            session.refresh( log )
            make_transient( log )
        return log


def _assert_reset_ok( response ):
    """
    Fail loudly when the prediction-engine reset did not happen.

    An unread reply would let a refused reset pass, and the test would run on leftover cases.

    Requires:
        - response is the requests.Response from POST /api/prediction-engine/reset

    Ensures:
        - returns None on a 200 whose payload reports success
        - raises AssertionError otherwise, naming the status and body
    """
    assert response.status_code == 200, (
        f"prediction-engine reset failed: {response.status_code} {response.text[ :200 ]}"
    )
    body = response.json()
    assert body.get( "status" ) == "success", f"prediction-engine reset reported: {body}"


class TestPredictionVoteSteeringE2E:
    """Seed cases and record thumbs votes, then check which side a later prediction lands on."""

    @pytest.fixture( autouse=True )
    def setup_auth( self, ws_connection ):
        self.user_data    = ws_connection
        self.auth_headers = { "Authorization": f"Bearer {ws_connection[ 'access_token' ]}" }
        self.target_email = ws_connection[ "email" ]
        self.target_id    = ws_connection[ "user_id" ]

    @pytest.fixture( autouse=True )
    def setup_db( self ):
        from cosa.rest.db.database import get_db
        self._get_db = get_db

    @pytest.fixture( autouse=True )
    def clean_prediction_state( self, reset_auth_headers ):
        """Clear the case store and reset the engine on the server, before and after each test."""
        _assert_reset_ok( requests.post( f"{BASE_URL}/api/prediction-engine/reset",
                       params={ "drop_table": "true" }, headers=reset_auth_headers ) )
        yield
        _assert_reset_ok( requests.post( f"{BASE_URL}/api/prediction-engine/reset",
                       params={ "drop_table": "true" }, headers=reset_auth_headers ) )

    # -- helpers ------------------------------------------------------------

    def _generate_embedding_http( self, text ):
        response = requests.post(
            f"{BASE_URL}/api/embeddings/generate",
            json    = { "text": text, "content_type": "prose" },
            headers = self.auth_headers,
            timeout = 10
        )
        assert response.status_code == 200, f"Embedding generation failed: {response.text}"
        embedding = response.json()[ "embedding" ]
        assert len( embedding ) == 768
        return embedding

    def _seed_decision( self, question, category, decision_value, response_type="yes_no", ratification_state="not_required" ):
        """Seed one of the recipient's own human answers, the only kind of case that casts a vote."""
        from cosa.agents.prediction_engine.proxy_decision_embeddings import ProxyDecisionEmbeddings
        from datetime import datetime, timezone

        embedding    = self._generate_embedding_http( question )
        # NO db_path (decision 2b20a6d6). These are E2E tests: they seed here and then ask
        # the SERVER to predict, so the seed MUST land where the server reads. Under the
        # live `postgres` backend that is the PredictionDecisionRepository, and the
        # store path this used to pass was never honored — it only made the call look
        # isolated. No constructor accepts one now.
        #
        # Venue note: pytest runs inside the test container (LUPIN_ENV=testing), so both
        # this process and the server resolve to `lupin_db_test` — the dedicated test
        # database, NOT the live `lupin_db_dev` store Rick's ruling protects.
        #
        # TEST_LANCEDB_TABLE is retained for the LanceDB path only; _pg_add_decision does
        # not forward table_name to the repository, so it buys no isolation under postgres.
        store        = ProxyDecisionEmbeddings(
            table_name    = TEST_LANCEDB_TABLE,
            embedding_dim = 768,
            debug         = False
        )
        store.add_decision(
            id                 = str( uuid.uuid4() ),
            question           = question,
            category           = category,
            decision_value     = decision_value,
            ratification_state = ratification_state,
            question_embedding = embedding,
            created_at         = datetime.now( timezone.utc ).isoformat(),
            data_origin        = "synthetic_seed",
            response_type      = response_type,
            owner_user_id      = self.target_id,
            answer_source      = "human"
        )

    def _stored_case( self, case_id ):
        """( ratification_state, answer_source ) of one stored case, or None."""
        from cosa.rest.db.repositories.prediction_decision_repository import PredictionDecisionRepository

        with self._get_db() as session:
            row = PredictionDecisionRepository( session ).get_by_id( case_id )
            return None if row is None else ( row.ratification_state, row.answer_source )

    def _vote( self, vote, question, predicted_value, category, response_type="yes_no" ):
        """
        Record one thumbs vote through the capture endpoint and return its reply.

        The notification id is new and not a stored one, so each vote makes its own case from the question sent.
        """
        notification_id = f"steer-{uuid.uuid4().hex[ :12 ]}"
        response = requests.post(
            f"{BASE_URL}/api/notify/prediction-vote/{notification_id}",
            headers = self.auth_headers,
            json    = {
                "vote"            : vote,
                "question"        : question,
                "predicted_value" : predicted_value,
                "category"        : category,
                "response_type"   : response_type,
            },
            timeout = 30
        )
        assert response.status_code == 200, f"vote POST failed: {response.text}"
        body = response.json()
        expected_state = "approved" if vote == "up" else "rejected"
        assert body[ "ratification_state" ] == expected_state
        return body

    def _send_and_respond( self, message, response_type, response_value, response_default="yes" ):
        """Send a response-required notification, answer it, return its id."""
        params = {
            "message"            : message,
            "type"               : "custom",
            "priority"           : "medium",
            "target_user"        : self.target_email,
            "response_requested" : True,
            "response_type"      : response_type,
            "timeout_seconds"    : 10,
            "response_default"   : response_default,
        }

        sse_result = {}
        sse_thread = threading.Thread(
            target = _send_notification_sse,
            args   = ( self.auth_headers, params, sse_result )
        )
        sse_thread.start()

        notification_id = None
        for _ in range( 20 ):
            time.sleep( 0.5 )
            notification_id = _find_notification_id( self._get_db )
            if notification_id:
                break
        assert notification_id is not None, "Notification was not created in DB within timeout"

        response = requests.post(
            f"{BASE_URL}/api/notify/response",
            json    = { "notification_id": notification_id, "response_value": response_value },
            headers = self.auth_headers,
        )
        assert response.status_code == 200, f"Response submission failed: {response.text}"

        sse_thread.join( timeout=15 )
        time.sleep( 0.5 )
        return notification_id

    def _predict( self, message ):
        """Ask the question, answer it, and return its prediction_log row, which must be a warm one."""
        notification_id = self._send_and_respond(
            message        = message,
            response_type  = "yes_no",
            response_value = "no",
        )
        log = _get_prediction_log( self._get_db, notification_id )
        assert log is not None, "No prediction_log entry found"
        assert log.prediction_strategy == "cbr_majority_vote", \
            f"expected warm CBR prediction, got {log.prediction_strategy} (similarity retrieval failed?)"
        return log

    # -- the steering contests ----------------------------------------------
    # Every message in a contest keys one category only: 'should i' alone is 'permission'; 'push' with 'branch', or
    # 'commit' with 'merge', is 'workflow'.

    def test_an_approved_case_steers_prediction_toward_its_answer( self ):
        """3 ordinary 'no' (3.0) against 2 approved 'yes' (2.0 each, 4.0): the approved weight wins."""
        self._seed_decision( "Should I archive the stale draft documents?", "permission", "no" )
        self._seed_decision( "Should I archive the old draft documents?", "permission", "no" )
        self._seed_decision( "Should I archive stale draft documents now?", "permission", "no" )
        self._seed_decision( "Should I archive stale draft documents today?", "permission", "yes", ratification_state="approved" )
        self._seed_decision( "Should I archive the stale drafts?", "permission", "yes", ratification_state="approved" )

        log = self._predict( "Should I archive the stale draft documents this week?" )
        assert log.predicted_value[ "value" ] == "yes", log.predicted_value

    def test_a_rejected_case_steers_prediction_away_from_its_answer( self ):
        """
        2 ordinary 'yes', 2 ordinary 'no' and 1 rejected 'yes' (-2.0): 'yes' tallies 0 and 'no' 2.

        The lead of 2.0 clears the INI key "prediction engine yes no no margin" (1.35), so the answer is 'no'.
        """
        self._seed_decision( "Should I force-push the rebased branch?", "workflow", "yes" )
        self._seed_decision( "Should I force push the rebased branch?", "workflow", "yes" )
        self._seed_decision( "Force-push the rebased branch to origin?", "workflow", "no" )
        self._seed_decision( "Is it fine to force-push the rebased branch?", "workflow", "no" )
        self._seed_decision( "Should we force-push rebased branches?", "workflow", "yes", ratification_state="rejected" )

        log = self._predict( "Should I force-push the rebased feature branch?" )
        assert log.predicted_value[ "value" ] == "no", log.predicted_value

    def test_a_rejected_case_with_a_single_no_stays_yes_by_the_d14_prior( self ):
        """'yes' tallies 0 and 'no' 1: that lead is under the margin of 1.35, so 'yes' stays."""
        self._seed_decision( "Should I force-push the rebased branch?", "workflow", "yes" )
        self._seed_decision( "Should I force push the rebased branch?", "workflow", "yes" )
        self._seed_decision( "Force-push the rebased branch to origin?", "workflow", "no" )
        self._seed_decision( "Should we force-push rebased branches?", "workflow", "yes", ratification_state="rejected" )

        log = self._predict( "Should I force-push the rebased feature branch?" )
        assert log.predicted_value[ "value" ] == "yes", log.predicted_value

    def test_thumbs_up_votes_are_stored_and_cast_no_vote( self ):
        """3 human 'no' against 2 thumbs-up 'yes', which would weigh 4.0 and win if counted."""
        self._seed_decision( "Should I archive the stale draft documents?", "permission", "no" )
        self._seed_decision( "Should I archive the old draft documents?", "permission", "no" )
        self._seed_decision( "Should I archive stale draft documents now?", "permission", "no" )

        for question in ( "Should I archive stale draft documents today?", "Should I archive the stale drafts?" ):
            case_id = f"hintvote-{self._vote( 'up', question, 'yes', 'permission' )[ 'notification_id' ]}"
            assert self._stored_case( case_id ) == ( "approved", "hint_vote" )

        log = self._predict( "Should I archive the stale draft documents this week?" )
        assert log.predicted_value[ "value" ] == "no", log.predicted_value

    def test_revote_flips_the_case_in_place_and_still_casts_no_vote( self ):
        """
        A thumbs-up then a thumbs-down on one notification id flips the one case to rejected.

        The human cases tie at 2 'yes' and 2 'no', so the prior says 'yes'. Counted, the rejected thumbs would
        take 2.0 off 'yes' and give 'no'.
        """
        self._seed_decision( "Should I squash the migration commits before merge?", "workflow", "yes" )
        self._seed_decision( "Squash the migration commits before the merge?", "workflow", "yes" )
        self._seed_decision( "Is it fine to squash migration commits before merge?", "workflow", "no" )
        self._seed_decision( "Should we squash the migration commits at merge?", "workflow", "no" )

        notification_id_voted = f"steer-revote-{uuid.uuid4().hex[ :8 ]}"
        for vote, expected_updated in ( ( "up", False ), ( "down", True ) ):
            response = requests.post(
                f"{BASE_URL}/api/notify/prediction-vote/{notification_id_voted}",
                headers = self.auth_headers,
                json    = { "vote": vote, "question": "Should we squash migration commits before merge?",
                            "predicted_value": "yes", "category": "workflow", "response_type": "yes_no" },
                timeout = 30
            )
            assert response.status_code == 200, f"vote POST failed: {response.text}"
            assert response.json()[ "updated" ] is expected_updated

        assert self._stored_case( f"hintvote-{notification_id_voted}" ) == ( "rejected", "hint_vote" )
        log = self._predict( "Should I squash migration commits before the merge?" )
        assert log.predicted_value[ "value" ] == "yes", log.predicted_value
