"""The shared fake database answers named methods from memory and refuses all other use."""
import pytest

from cosa.rest.db import database
from cosa.rest.routers import notifications
from tests.helpers.fake_database import fake_database, fake_no_forecast_row

LOG = "cosa.rest.db.repositories.prediction_log_repository.PredictionLogRepository.get_by_notification_id"


def _finish( running ):
    with pytest.raises( StopIteration ): next( running )


def test_a_named_method_answers_and_records_its_call_without_self( monkeypatch ):
    from cosa.rest.db.repositories.prediction_log_repository import PredictionLogRepository
    running = fake_database( monkeypatch )
    store   = next( running )
    store.fake( LOG, result="row" )
    with database.get_db() as session:
        assert PredictionLogRepository( session ).get_by_notification_id( "n-1" ) == "row"
        session.commit(); session.flush(); session.rollback(); session.close()
    assert store.called( "get_by_notification_id" ) == [ ( ( "n-1", ), {} ) ]
    assert store.session_calls == [ "commit", "flush", "rollback", "close", "commit", "close" ]   # the last two are get_db's own
    _finish( running )


def named( category ): return "real"


def test_a_named_function_keeps_its_first_argument( monkeypatch ):
    running = fake_database( monkeypatch )
    store   = next( running )
    store.fake( f"{__name__}.named", answer=lambda category: [ category ] )
    assert named( "testing" ) == [ "testing" ]
    assert store.called( "named" ) == [ ( ( "testing", ), {} ) ]
    _finish( running )


def test_a_module_that_imported_get_db_at_the_top_gets_the_fake_session_too( monkeypatch ):
    running = fake_database( monkeypatch )
    store   = next( running )
    with notifications.get_db() as session:
        assert type( session ).__module__ == "tests.helpers.fake_database"
    assert store.session_calls == [ "commit", "close" ]
    with pytest.raises( ValueError ):
        with notifications.get_db():
            raise ValueError( "boom" )
    assert store.session_calls[ 2: ] == [ "rollback", "close" ]
    _finish( running )


class Sample:
    def plain( self, one ): return "real"

    @staticmethod
    def static( first, second ): return "real"

    @classmethod
    def of_class( cls, first ): return "real"


def test_a_faked_static_or_class_method_keeps_its_first_argument_and_its_kind( monkeypatch ):
    running = fake_database( monkeypatch )
    store   = next( running )
    for name in ( "plain", "static", "of_class" ): store.fake( f"{__name__}.Sample.{name}", result=name )
    assert [ Sample().plain( "a" ), Sample.static( "b", "c" ), Sample().static( "d", "e" ), Sample.of_class( "f" ) ] == [ "plain", "static", "static", "of_class" ]
    assert store.calls == [ ( "plain", ( "a", ), {} ), ( "static", ( "b", "c" ), {} ), ( "static", ( "d", "e" ), {} ), ( "of_class", ( "f", ), {} ) ]
    _finish( running )


shared = Sample()


def test_a_method_faked_on_a_module_level_object_takes_the_same_call_as_the_real_one( monkeypatch ):
    running = fake_database( monkeypatch )
    store   = next( running )
    for name in ( "plain", "static", "of_class" ): store.fake( f"{__name__}.shared.{name}", result=name )
    assert [ shared.plain( "a" ), shared.static( "b", "c" ), shared.of_class( "d" ) ] == [ "plain", "static", "of_class" ]
    assert store.calls == [ ( "plain", ( "a", ), {} ), ( "static", ( "b", "c" ), {} ), ( "of_class", ( "d", ), {} ) ]
    assert Sample().plain( "e" ) == "real"
    _finish( running )


def test_a_call_the_real_method_refuses_fails_the_test_even_when_swallowed( monkeypatch ):
    running = fake_database( monkeypatch )
    store   = next( running )
    store.fake( f"{__name__}.Sample.plain" )
    with pytest.raises( TypeError ):
        Sample().plain( 1, 2, nonsense=True )
    assert store.calls == [] and store.bad_calls[ 0 ].startswith( "plain: " )
    with pytest.raises( AssertionError, match="the real one refuses" ):
        next( running )


def test_an_answer_finds_no_forecast_row( monkeypatch ):
    from cosa.rest.db.repositories.prediction_log_repository import PredictionLogRepository
    running = fake_no_forecast_row( monkeypatch )
    store   = next( running )
    with database.get_db() as session:
        assert PredictionLogRepository( session ).get_by_notification_id( "n-1" ) is None
    assert store.called( "get_by_notification_id" ) == [ ( ( "n-1", ), {} ) ]
    _finish( running )


def test_any_other_session_use_is_refused_and_fails_the_test_even_when_swallowed( monkeypatch ):
    running = fake_database( monkeypatch )
    store   = next( running )
    with database.get_db() as session:
        with pytest.raises( AssertionError, match="session.add" ):
            session.add( object() )
    assert store.other_uses == [ "add" ]
    with pytest.raises( AssertionError, match="beyond what it faked" ):
        next( running )
