"""
Seed a demo account on the test database, and remove it after recording.

A feature demo recorded on :8000 needs a user and believable rows to show.
This module creates them from a per-demo JSON seed and records the id of every row it writes.
When the recording is over it deletes the demo user, jobs and notifications it recorded, each by its own id.
Deleting the user also cascades to the rows that hang off it, such as its notifications and tokens.
Job history has no foreign key to the user, so the jobs the demo itself made are deleted by the user's id.
The login also leaves a line in the auth audit log. The between-suite reset of the test database clears that.
A process killed mid-recording keeps its ids only in memory and leaves the demo user behind.
A rerun is then refused until that reset.
It refuses to run unless the connected database is exactly lupin_db_test, so :7999's real data is out of reach.

The seed document is a JSON object with three keys.
The key demo_id is a short id of letters, digits and dashes.
The keys jobs and notifications are lists of objects whose fields default as in JOB_DEFAULTS and NOTE_DEFAULTS.

The demo user is `demo-<demo_id>@test.com`.
"""

import json
import os
import re
import secrets
import subprocess
import sys
import uuid

from sqlalchemy import text

import cosa.utils.util as cu
from cosa.rest.password_service import hash_password

TEST_DATABASE   = "lupin_db_test"
DEMO_DOMAIN     = "test.com"
DEMO_SENDER     = "demo-seed"
DEMO_ID_PATTERN = re.compile( r"^[A-Za-z0-9-]{1,40}$" )
JOB_DEFAULTS    = { "job_type": "demo job", "status": "done", "question_text": "", "duration_seconds": 1.0 }
REPLAY_MODULE   = "lupin_mcp.demo_video.demo_replay"
NOTE_DEFAULTS   = { "title": "", "message": "", "type": "task", "priority": "medium" }


class DemoSeedRefused( RuntimeError ):
    """The seed was refused: wrong database, bad seed document, or rows left after cleanup."""


def load_seed( path ):
    """
    Read and check a seed document.

    Requires:
        - path names a JSON file

    Ensures:
        - returns a dict with demo_id, jobs and notifications, the last two lists of dicts

    Raises:
        - DemoSeedRefused when demo_id is missing or not letters, digits and dashes, or a section is not a list
        - OSError or json.JSONDecodeError when the file cannot be read or parsed
    """
    with open( path, encoding="utf-8" ) as handle: document = json.load( handle )
    demo_id = document.get( "demo_id", "" )
    if not isinstance( demo_id, str ) or not DEMO_ID_PATTERN.match( demo_id ):
        raise DemoSeedRefused( f"demo_id must be 1-40 letters, digits or dashes, got {demo_id!r}" )
    for section in ( "jobs", "notifications" ):
        if not isinstance( document.get( section, [] ), list ): raise DemoSeedRefused( f"{section} must be a list" )
    return { "demo_id": demo_id, "jobs": document.get( "jobs", [] ), "notifications": document.get( "notifications", [] ) }


def check_test_database( session ):
    """
    Refuse unless the session is connected to a test database.

    Requires:
        - session.execute( text ).scalar() answers the database name

    Ensures:
        - returns the database name when it is exactly lupin_db_test

    Raises:
        - DemoSeedRefused for any other database, before anything is written
    """
    name = session.execute( text( "SELECT current_database()" ) ).scalar()
    if name != TEST_DATABASE:
        raise DemoSeedRefused( f"refusing: database {name!r} is not {TEST_DATABASE}" )
    return name


class DemoSeed:
    """
    One seeded demo: create the rows, remember their ids, delete exactly those ids.

    Use as a context manager; the rows are removed on exit even when the body raised.
    """

    def __init__( self, session, seed, password_hash ):
        """
        Hold the session and the seed; write nothing yet.

        Requires:
            - session is a SQLAlchemy session (or a stand-in with execute and commit)
            - seed comes from load_seed
            - password_hash is an already-hashed password the recorder's login will use

        Ensures:
            - nothing is written until the block is entered
        """
        self.session       = session
        self.seed          = seed
        self.password_hash = password_hash
        self.email         = f"demo-{seed[ 'demo_id' ]}@{DEMO_DOMAIN}"
        self.user_id       = None
        self.note_ids      = []
        self.job_ids       = []

    def __enter__( self ):
        """
        Check the database, then write the demo rows.

        Ensures:
            - the database was checked first; then the user, jobs and notifications are written and committed
            - a failure part-way removes what was written so far and re-raises
        """
        check_test_database( self.session )
        try:
            self._create()
        except BaseException:
            self.session.rollback()
            self.remove()
            raise
        return self

    def __exit__( self, exc_type, exc, traceback ):
        """
        Remove the rows on leaving the block.

        Ensures:
            - the rows are removed; the body's own exception, if any, still propagates
            - when cleanup also fails after a body exception, the cleanup error is raised from the body's
        """
        try:
            self.remove()
        except DemoSeedRefused as cleanup_error:
            if exc is None: raise
            raise cleanup_error from exc
        return False

    def _create( self ):
        """
        Write the user, jobs and notifications, noting each id.

        Ensures:
            - the user exists, and its id, the job ids and notification ids are recorded as each is written

        Raises:
            - DemoSeedRefused when the demo email already exists, so a row this module did not create is never adopted
        """
        taken = self.session.execute( text( "SELECT id FROM users WHERE email = :email" ), { "email": self.email } ).scalar()
        if taken is not None: raise DemoSeedRefused( f"{self.email} already exists; it was not created here and will not be touched" )
        user_id = str( uuid.uuid4() )
        self.session.execute(
            text( "INSERT INTO users ( id, email, password_hash, email_verified, is_active, roles ) "
                  "VALUES ( :id, :email, :hash, true, true, CAST( :roles AS jsonb ) )" ),
            { "id": user_id, "email": self.email, "hash": self.password_hash, "roles": '["user"]' } )
        self.user_id = user_id
        for index, job in enumerate( self.seed[ "jobs" ] ):
            row     = { **JOB_DEFAULTS, **job }
            id_hash = f"demo-{self.seed[ 'demo_id' ]}-{index}::{user_id}"
            self.session.execute(
                text( "INSERT INTO job_history ( id_hash, job_type, user_id, user_email, status, question_text, duration_seconds ) "
                      "VALUES ( :id_hash, :job_type, :user_id, :email, :status, :question_text, :duration_seconds )" ),
                { "id_hash": id_hash, "user_id": user_id, "email": self.email, **{ key: row[ key ] for key in JOB_DEFAULTS } } )
            self.job_ids.append( id_hash )
        for note in self.seed[ "notifications" ]:
            row     = { **NOTE_DEFAULTS, **note }
            note_id = str( uuid.uuid4() )
            self.session.execute(
                text( "INSERT INTO notifications ( id, sender_id, recipient_id, title, message, type, priority ) "
                      "VALUES ( :id, :sender, :user_id, :title, :message, :type, :priority )" ),
                { "id": note_id, "sender": DEMO_SENDER, "user_id": user_id, **{ key: row[ key ] for key in NOTE_DEFAULTS } } )
            self.note_ids.append( note_id )
        self.session.commit()

    def remove( self ):
        """
        Delete the recorded ids, each by its own key, then check none is left.

        Ensures:
            - the session is rolled back first, so a transaction aborted by a failed write cannot block cleanup
            - notifications, jobs and the user are deleted by id, never by pattern
            - every job the demo user owns goes too, so a job made during the recording is not left behind
            - the recorded lists are emptied once the check passes; calling it twice is harmless

        Raises:
            - DemoSeedRefused when a recorded row is still present after the delete
        """
        self.session.rollback()
        for note_id in self.note_ids:
            self.session.execute( text( "DELETE FROM notifications WHERE id = :id" ), { "id": note_id } )
        for id_hash in self.job_ids:
            self.session.execute( text( "DELETE FROM job_history WHERE id_hash = :id" ), { "id": id_hash } )
        if self.user_id is not None:
            self.session.execute( text( "DELETE FROM job_history WHERE user_id = :id" ), { "id": self.user_id } )
            self.session.execute( text( "DELETE FROM users WHERE id = :id" ), { "id": self.user_id } )
        self.session.commit()
        left = self._count_left()
        if left: raise DemoSeedRefused( f"{left} demo row(s) still present after cleanup" )
        self.note_ids, self.job_ids, self.user_id = [], [], None

    def _count_left( self ):
        """
        Count the recorded ids that still exist.

        Ensures:
            - returns how many of the recorded ids, and of the demo user's jobs, still exist
        """
        left = 0
        for note_id in self.note_ids:
            left += self.session.execute( text( "SELECT count(*) FROM notifications WHERE id = :id" ), { "id": note_id } ).scalar()
        for id_hash in self.job_ids:
            left += self.session.execute( text( "SELECT count(*) FROM job_history WHERE id_hash = :id" ), { "id": id_hash } ).scalar()
        if self.user_id is not None:
            left += self.session.execute( text( "SELECT count(*) FROM job_history WHERE user_id = :id" ), { "id": self.user_id } ).scalar()
            left += self.session.execute( text( "SELECT count(*) FROM users WHERE id = :id" ), { "id": self.user_id } ).scalar()
        return left


def record_seeded( session, script_path, seed_path, base_url, demo_id, run=subprocess.run ):
    """
    Record one demo script as a freshly seeded account, then remove the account.

    Requires:
        - session is connected to the test database, and base_url is the server that uses it
        - script_path and seed_path name the demo's JSON files, and demo_id its folder
        - run is subprocess.run, or a stand-in

    Ensures:
        - the replay runs in its own process, as the seeded account, with the writes a seeded demo may make
        - that process imports from this checkout, also where the caller only has src on sys.path, as under pytest
        - the account's password is made for this run and reaches the replay through its environment only
        - the seeded rows are gone afterwards, also when the replay failed
        - returns the finished process: code 0 recorded, 1 failed, 3 a step was denied

    Raises:
        - DemoSeedRefused for a bad seed, a database that is not the test one, or rows left behind
        - subprocess.TimeoutExpired after ten minutes
    """
    seed     = load_seed( seed_path )
    password = secrets.token_urlsafe( 24 )
    with DemoSeed( session, seed, hash_password( password ) ) as demo:
        return run(
            [ sys.executable, "-m", REPLAY_MODULE, str( script_path ), "--venue", "8000", "--seeded", "--base-url", base_url, "--demo-id", demo_id ],
            env={ **os.environ, "PYTHONPATH": cu.get_project_root() + "/src", "LUPIN_DEMO_EMAIL": demo.email, "LUPIN_DEMO_PASSWORD": password }, capture_output=True, text=True, timeout=600,
        )
