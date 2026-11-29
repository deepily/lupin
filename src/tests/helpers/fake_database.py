"""
The shared stand-in for the database in unit tests, so a test opens no connection.

database.SessionLocal is replaced, so every get_db, however it was imported, yields a session that runs no query.
A test names each repository method it needs; that method answers from memory and records its call.
Any other use of a session, and a call the real method would not accept, is refused.
A module that uses database.engine itself is not covered.
Production code often swallows a failed read or write, so a refused use also fails the test at teardown.

Use it from a test file:

    @pytest.fixture( autouse=True )
    def database( monkeypatch ):
        yield from fake_database( monkeypatch )

    database.fake( "cosa.rest.db.repositories.some_repository.SomeRepository.log_thing", result=None )

fake_trust_store is the same thing with the two trust-rebuild reads already named.
"""
import inspect
from pkgutil import resolve_name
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
        Start with nothing faked.

        Ensures:
            - calls, session_calls, other_uses and bad_calls start empty
            - answers maps a category to metadata dicts, newest first, and trust_rows is a list; only fake_trust_store reads them
        """
        self._monkeypatch                               = monkeypatch
        self.calls, self.session_calls                  = [], []
        self.other_uses, self.bad_calls                 = [], []
        self.answers, self.trust_rows                   = {}, []

    def session( self ):
        """Return a session with no database behind it; it stands in for database.SessionLocal."""
        return _Session( self )

    def fake( self, target, result=None, answer=None ):
        """
        Replace one repository method or function for this test.

        Requires:
            - target is the dotted path of a function, or of a method on a class or on a module-level object
            - answer, when given, is a callable taking the recorded arguments

        Ensures:
            - the target keeps its kind: a static method stays static and a class method stays a class method
            - each call appends ( name, args, kwargs ) to calls, name being the last part of target
            - a method's self and a class method's cls are left out of args
            - returns answer's value when answer is given, else result

        Raises:
            - TypeError when a call does not fit the replaced signature; it is also recorded in bad_calls
        """
        owner_path, name = target.rsplit( ".", 1 )
        owner            = resolve_name( owner_path )
        on_class         = inspect.isclass( owner )
        raw              = inspect.getattr_static( owner, name ) if on_class else getattr( owner, name )
        kind             = type( raw ) if isinstance( raw, ( staticmethod, classmethod ) ) else None
        original         = raw.__func__ if kind else raw
        signature        = inspect.signature( original )
        bound_first      = kind is classmethod or ( kind is None and on_class )

        def replacement( *args, **kwargs ):
            try:
                signature.bind( *args, **kwargs )
            except TypeError as error:
                self.bad_calls.append( f"{name}: {error}" )
                raise
            given = args[ 1: ] if bound_first else args
            self.calls.append( ( name, given, kwargs ) )
            return result if answer is None else answer( *given, **kwargs )

        self._monkeypatch.setattr( owner, name, kind( replacement ) if kind else replacement )

    def called( self, name ):
        """Return ( args, kwargs ) of every recorded call of this name, in order."""
        return [ ( args, kwargs ) for called, args, kwargs in self.calls if called == name ]


def fake_database( monkeypatch ):
    """
    Replace the session factory for one test.

    Requires:
        - monkeypatch is the test's pytest monkeypatch

    Ensures:
        - yields a FakeDatabase; every get_db yields its session, and the real get_db still commits, rolls back and closes it

    Raises:
        - AssertionError at teardown when a session was used for anything else, or a faked callable was called wrongly,
          even where the code swallowed the refusal
    """
    store = FakeDatabase( monkeypatch )
    monkeypatch.setattr( f"{DATABASE}.SessionLocal", store.session )
    yield store
    assert not store.other_uses, f"the test used the database beyond what it faked: {store.other_uses}"
    assert not store.bad_calls,  f"a faked callable was called in a way the real one refuses: {store.bad_calls}"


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


def fake_no_forecast_row( monkeypatch ):
    """
    Fake the database and the forecast-row read an answer makes, which finds no row.

    Requires:
        - monkeypatch is the test's pytest monkeypatch

    Ensures:
        - PredictionLogRepository.get_by_notification_id returns None and records its call
        - teardown is as for fake_database
    """
    for store in fake_database( monkeypatch ):
        store.fake( "cosa.rest.db.repositories.prediction_log_repository.PredictionLogRepository.get_by_notification_id" )
        yield store
