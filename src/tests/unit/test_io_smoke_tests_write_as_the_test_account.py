"""
The smoke tests that write input_and_output rows write them as the test account.

They run against the configured database, and a cleanup check finds their rows only by that account's id.

Venue: :7999 (unit, the table and the account lookup are stand-ins).
"""
import contextlib
from unittest.mock import MagicMock

import pytest

from cosa.memory import input_and_output_table
from cosa.rest import notification_fifo_queue, user_service

_EMAIL, _ID = "smoke@test.com", "account-42"


@pytest.fixture
def account( monkeypatch ):
    asked = []
    monkeypatch.setenv( "LUPIN_TEST_INTERACTIVE_MOCK_JOBS_EMAIL", _EMAIL )
    monkeypatch.setattr( user_service, "get_user_by_email", lambda email: asked.append( email ) or { "id": _ID } )
    return asked


def test_the_queue_smoke_test_writes_its_rows_as_the_test_account( monkeypatch, account ):
    table = MagicMock()
    monkeypatch.setattr( notification_fifo_queue, "InputAndOutputTable", MagicMock( return_value=table ) )
    notification_fifo_queue.quick_smoke_test()
    writers = [ call.kwargs[ "user_id" ] for call in table.insert_io_row.call_args_list ]
    assert account == [ _EMAIL ]
    assert len( writers ) >= 3 and set( writers ) == { _ID }, writers


def test_the_table_smoke_test_writes_its_rows_as_the_test_account( monkeypatch, account ):
    table = MagicMock()
    table._row_count.side_effect = iter( range( 0, 10_000 ) ).__next__
    table.get_knn_by_input.return_value = []
    monkeypatch.setattr( input_and_output_table, "InputAndOutputTable", MagicMock( return_value=table ) )
    input_and_output_table.quick_smoke_test()
    writers = [ call.kwargs[ "user_id" ] for call in table.insert_io_row.call_args_list ]
    assert account == [ _EMAIL ]
    assert writers == [ _ID ] * 5


@pytest.mark.parametrize( "module, raised", [ ( notification_fifo_queue, True ), ( input_and_output_table, False ) ] )
def test_a_smoke_test_without_a_test_account_writes_nothing( monkeypatch, capsys, module, raised ):
    """The queue smoke test re-raises, the table one reports; both name the missing variable."""
    monkeypatch.delenv( "LUPIN_TEST_INTERACTIVE_MOCK_JOBS_EMAIL", raising=False )
    table = MagicMock()
    monkeypatch.setattr( module, "InputAndOutputTable", MagicMock( return_value=table ) )
    with ( pytest.raises( KeyError ) if raised else contextlib.nullcontext() ):
        module.quick_smoke_test()
    table.insert_io_row.assert_not_called()
    assert "LUPIN_TEST_INTERACTIVE_MOCK_JOBS_EMAIL" in capsys.readouterr().out
