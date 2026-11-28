"""
The shared stand-in for the database in unit tests, so a test opens no connection.

The session factory hands out a session that runs no query. A test names each repository method it needs,
and that method answers from memory and records its call. Any other use of a session is refused.
Production code often swallows a failed read or write, so a refused use also fails the test at teardown.

Use it from a test file:

    @pytest.fixture( autouse=True )
    def database( monkeypatch ):
        yield from fake_database( monkeypatch )

    database.fake( "cosa.rest.db.repositories.some_repository.SomeRepository.log_thing", result=None )

fake_trust_store is the same thing with the two trust-rebuild reads already named.
"""
import contextlib
from types import SimpleNamespace

DATABASE = "cosa.rest.db.database"
REPOS    = "cosa.rest.db.repositories.proxy_decision_repository"


class _Session:
    """A session with no database: it records commit, flush, rollback and close, nothing else."""

    def __init__( self, store ):
        self._store = store

    def commit( self ):   self._store.session_calls.append( "commit" )
    def flush( self ):    self._store.session_calls.append( "flush" )
    def rollback( self ): self._store.session_calls.append( "rollback" )
    def close( self ):    self._store.session_calls.append( "close" )

    def __getattr__( self, name ):
        self._store.other_uses.append( name )
        raise AssertionError( f"the fake database runs no query; the code used session.{name}" )


class FakeDatabase:
    """The record of one test's database traffic, and the way to name the methods that answer."""

    def __init__( self, monkeypatch ):
        """
        Start with nothing faked beyond the session itself.

        Ensures:
            - calls, session_calls and other_uses start empty
            - answers maps a category to metadata dicts, newest first, and trust_rows is a list; only fake_trust_store reads them
        """
        self._monkeypatch                                   = monkeypatch
        self.calls, self.session_calls, self.other_uses     = [], [], []
        self.answers, self.trust_rows                       = {}, []

    @contextlib.contextmanager
    def get_db( self ):
        """Yield a session with no database behind it."""
        yield _Session( self )

    def fake( self, target, result=None, answer=None ):
        """
        Replace one repository method or function for this test.

        Requires:
            - target is the dotted path of a method or function
            - answer, when given, is a callable taking the replaced callable's arguments

        Ensures:
            - each call appends ( name, args, kwargs ) to calls, name being the last part of target
            - a method's self is left out of args
            - returns answer's value when answer is given, else result
        """
        name      = target.rsplit( ".", 1 )[ 1 ]
        is_method = target.rsplit( ".", 2 )[ 1 ][ :1 ].isupper()

        def replacement( *args, **kwargs ):
            given = args[ 1: ] if is_method else args
            self.calls.append( ( name, given, kwargs ) )
            return result if answer is None else answer( *given, **kwargs )

        self._monkeypatch.setattr( target, replacement )

    def called( self, name ):
        """Return ( args, kwargs ) of every recorded call of this name, in order."""
        return [ ( args, kwargs ) for called, args, kwargs in self.calls if called == name ]


def fake_database( monkeypatch, importers=() ):
    """
    Replace the session factory for one test.

    Requires:
        - monkeypatch is the test's pytest monkeypatch
        - importers names modules that bound get_db at import, such as a router

    Ensures:
        - yields a FakeDatabase whose get_db stands in for cosa.rest.db.database.get_db and for each importer's get_db

    Raises:
        - AssertionError at teardown when a session was used for anything but commit, flush, rollback or close,
          even where the code swallowed the refusal
    """
    store = FakeDatabase( monkeypatch )
    for module in ( DATABASE, *importers ):
        monkeypatch.setattr( f"{module}.get_db", store.get_db )
    yield store
    assert not store.other_uses, f"the test used the database beyond what it faked: {store.other_uses}"


def fake_trust_store( monkeypatch ):
    """
    Fake the database and the two trust-rebuild reads of the orchestrators.

    Requires:
        - monkeypatch is the test's pytest monkeypatch

    Ensures:
        - ProxyDecisionRepository.iter_answered_newest_first yields the category's rows from answers
        - TrustStateRepository.get_all_for_user returns trust_rows
        - both are recorded in calls, and teardown is as for fake_database
    """
    for store in fake_database( monkeypatch ):
        store.fake( f"{REPOS}.ProxyDecisionRepository.iter_answered_newest_first",
                    answer=lambda domain, category: ( SimpleNamespace( metadata_json=m ) for m in store.answers.get( category, [] ) ) )
        store.fake( f"{REPOS}.TrustStateRepository.get_all_for_user",
                    answer=lambda user_email, domain=None: list( store.trust_rows ) )
        yield store
