"""
Fixtures for the experiment acceptance tests.

Every test gets its own account, registered through the API, so tests are independent.
"""
import datetime
import os
import time
import uuid

import pytest
import requests



def make_password():
    """Return a fresh password that meets every register-page rule."""
    return f"Aa1!{uuid.uuid4().hex[ :12 ]}"


PASSWORD = make_password()

MOCK_JOB_COMMAND = "agent router go to mock job"    # the server's no-cost job: it only sleeps


def job_description():
    """Return a fresh job description, short enough for the mock job and unique in a run."""
    return f"exp job {uuid.uuid4().hex[ :8 ]}"


def pytest_configure( config ):
    """Register the feature marker the acceptance tests carry."""
    config.addinivalue_line( "markers", "feature(id): the feature in the feature list this test covers" )


@pytest.fixture( scope="session" )
def server_url():
    """
    Requires:
        - EXPERIMENT_SERVER_URL is set

    Ensures:
        - returns the server URL without a trailing slash
    """
    url = os.environ.get( "EXPERIMENT_SERVER_URL" )
    if not url: raise RuntimeError( "Set EXPERIMENT_SERVER_URL to the run's server" )
    return url.rstrip( "/" )


@pytest.fixture( scope="session" )
def notify_api_key():
    """
    Requires:
        - EXPERIMENT_NOTIFY_API_KEY is set

    Ensures:
        - returns the API key the sender side uses
    """
    key = os.environ.get( "EXPERIMENT_NOTIFY_API_KEY" )
    if not key: raise RuntimeError( "Set EXPERIMENT_NOTIFY_API_KEY" )
    return key


class Account:
    """A registered user plus API helpers acting as that user or as a sender."""

    def __init__( self, server_url, notify_api_key ):
        self.server_url     = server_url
        self.notify_api_key = notify_api_key
        self.email          = f"exp-{uuid.uuid4().hex[ :10 ]}@example.com"
        self.password       = PASSWORD
        response            = requests.post( f"{server_url}/auth/register", json={ "email": self.email, "password": self.password }, timeout=10 )
        assert response.status_code in ( 200, 201 ), f"register failed: {response.status_code} {response.text}"

    def login_tokens( self ):
        """Return the token pair for this account, from the API."""
        response = requests.post( f"{self.server_url}/auth/login", json={ "email": self.email, "password": self.password }, timeout=10 )
        assert response.status_code == 200, f"login failed: {response.status_code} {response.text}"
        return response.json()[ "tokens" ]

    def bearer( self ):
        """Return an Authorization header for this account."""
        return { "Authorization": f"Bearer {self.login_tokens()[ 'access_token' ]}" }

    def me( self ):
        """Return this account's record from the API."""
        response = requests.get( f"{self.server_url}/auth/me", headers=self.bearer(), timeout=10 )
        return response.json()

    def user_id( self ):
        """Return this account's system user id."""
        return self.me()[ "id" ]

    def awaiting_response( self ):
        """Return the raw text of the response cards still waiting for an answer."""
        response = requests.get( f"{self.server_url}/api/notifications/awaiting-response", headers=self.bearer(), timeout=10 )
        assert response.status_code == 200, f"awaiting-response failed: {response.status_code} {response.text}"
        return response.text

    def send( self, message, sender_id="exp-sender@lupin.deepily.ai", priority="medium", **extra ):
        """Send a notification to this account as an outside sender; returns the response."""
        params = { "message": message, "target_user": self.email, "sender_id": sender_id, "priority": priority, **extra }
        return requests.post( f"{self.server_url}/api/notify", params=params, headers={ "X-API-Key": self.notify_api_key }, timeout=30 )

    def submit_job( self, description, seconds=1.0, fails=False, start_in=None ):
        """
        Put one mock job on the server's queue as this account.

        Requires:
            - description is at most 100 characters
            - 0.1 <= seconds <= 30
            - start_in is None, or a number of seconds from now

        Ensures:
            - the job sleeps for seconds once, then completes, or fails when fails is True
            - with start_in set, the job waits in the to-do queue until that time
            - returns the job id
        """
        body = {
            "command" : MOCK_JOB_COMMAND,
            "args"    : { "description": description, "fixed_iterations": 1, "fixed_sleep": seconds, "failure_probability": 1.0 if fails else 0.0 },
            "speak"   : False
        }
        if start_in is not None:
            body[ "scheduled_at" ] = ( datetime.datetime.now( datetime.timezone.utc ) + datetime.timedelta( seconds=start_in ) ).isoformat()
        response = requests.post( f"{self.server_url}/api/v2/submit", headers=self.bearer(), json=body, timeout=60 )
        assert response.status_code == 200, f"submit failed: {response.status_code} {response.text}"
        answer = response.json()
        assert answer[ "status" ] == "waiting" and answer[ "job_id" ], f"the job was not queued: {answer}"
        return answer[ "job_id" ]

    def queue( self, name ):
        """Return this account's jobs in one queue: todo, run, done or dead."""
        response = requests.get( f"{self.server_url}/api/get-queue/{name}", headers=self.bearer(), timeout=10 )
        assert response.status_code == 200, f"queue {name} failed: {response.status_code} {response.text}"
        return response.json()[ f"{name}_jobs_metadata" ]

    def queue_ids( self, name ):
        """Return the ids of this account's jobs in one queue."""
        return [ job[ "job_id" ] for job in self.queue( name ) ]

    def wait_for_job( self, job_id, name, timeout=60 ):
        """Wait until the job is in the named queue; fail after timeout seconds."""
        deadline = time.monotonic() + timeout
        while job_id not in self.queue_ids( name ):
            assert time.monotonic() < deadline, f"{job_id} did not reach {name} within {timeout} seconds"
            time.sleep( 0.5 )

    def remove_job( self, name, job_id ):
        """Remove one job from a queue through the API."""
        response = requests.delete( f"{self.server_url}/api/queue/{name}/{job_id}", headers=self.bearer(), timeout=10 )
        assert response.status_code == 200, f"remove from {name} failed: {response.status_code} {response.text}"

    def history_ids( self ):
        """Return the ids of the jobs in this account's job history."""
        response = requests.get( f"{self.server_url}/api/job-history", headers=self.bearer(), params={ "limit": 100 }, timeout=10 )
        assert response.status_code == 200, f"job history failed: {response.status_code} {response.text}"
        return [ job[ "job_id" ] for job in response.json()[ "jobs" ] ]

    def notifications( self ):
        """Return this account's notifications as the API lists them."""
        response = requests.get( f"{self.server_url}/api/notifications/{self.user_id()}", headers=self.bearer(), timeout=10 )
        assert response.status_code == 200, f"notification list failed: {response.status_code} {response.text}"
        body = response.json()
        return body[ "notifications" ] if isinstance( body, dict ) else body


@pytest.fixture
def account( server_url, notify_api_key ):
    """A fresh registered account."""
    return Account( server_url, notify_api_key )


@pytest.fixture
def signed_in( page, server_url, account ):
    """A browser page signed in as a fresh account, via the login page."""
    page.goto( f"{server_url}/app/auth/login" )
    page.get_by_label( "Email Address" ).fill( account.email )
    page.get_by_label( "Password", exact=True ).fill( account.password )
    page.get_by_role( "button", name="Login" ).click()
    page.wait_for_url( f"{server_url}/app/notifications" )
    return page
