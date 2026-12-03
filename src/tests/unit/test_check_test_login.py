"""
Tests for src/scripts/check_test_login.py, the tester check the VM runs after a deploy.

It says whether the test server's tester login would be accepted at sign-in.
"""

import importlib.util
import os
from contextlib import contextmanager
from unittest.mock import MagicMock

import pytest

import cosa.utils.util as cu


SCRIPT   = os.path.join( cu.get_project_root(), "src", "scripts", "check_test_login.py" )
EMAIL    = "tester@example.com"
FAKE_PASS    = "-".join( [ "not", "a", "real", "one" ] )
GOOD_ENV = { "LUPIN_TEST_INTERACTIVE_MOCK_JOBS_EMAIL": EMAIL, "LUPIN_TEST_INTERACTIVE_MOCK_JOBS_PASSWORD": FAKE_PASS }


@pytest.fixture
def mod():
    """Load the script as a module; its bootstrap reads LUPIN_ROOT, which the unit tier sets."""
    spec = importlib.util.spec_from_file_location( "check_test_login", SCRIPT )
    module = importlib.util.module_from_spec( spec )
    spec.loader.exec_module( module )
    return module


def _run( mod, environ, check ):
    lines = []
    code  = mod.main( environ=environ, out=lines.append, check=check )
    return code, lines


def test_an_accepted_pair_prints_signs_in_and_exits_zero( mod ):
    seen = []
    code, lines = _run( mod, GOOD_ENV, lambda e, p: seen.append( ( e, p ) ) or ( True, "Credentials accepted" ) )
    assert ( code, lines ) == ( 0, [ "SIGNS_IN" ] )
    assert seen == [ ( EMAIL, FAKE_PASS ) ]


def test_a_refused_pair_carries_sign_ins_message_and_exits_one( mod ):
    code, lines = _run( mod, GOOD_ENV, lambda e, p: ( False, "Invalid email or password" ) )
    assert ( code, lines ) == ( 1, [ "REFUSED Invalid email or password" ] )


@pytest.mark.parametrize( "missing", [ "LUPIN_TEST_INTERACTIVE_MOCK_JOBS_EMAIL", "LUPIN_TEST_INTERACTIVE_MOCK_JOBS_PASSWORD" ] )
@pytest.mark.parametrize( "value", [ None, "  " ] )
def test_a_missing_or_blank_variable_is_unknown_and_the_check_never_runs( mod, missing, value ):
    environ = dict( GOOD_ENV )
    if value is None: del environ[ missing ]
    else: environ[ missing ] = value
    check = MagicMock()
    code, lines = _run( mod, environ, check )
    assert ( code, lines ) == ( 2, [ f"UNKNOWN {missing} is not set" ] )
    check.assert_not_called()


def test_a_check_that_raises_is_unknown_and_names_only_the_error_type( mod ):
    def boom( e, p ): raise RuntimeError( f"could not connect for {e} with {p}" )
    code, lines = _run( mod, GOOD_ENV, boom )
    assert ( code, lines ) == ( 2, [ "UNKNOWN the check failed: RuntimeError" ] )


def test_the_email_and_password_reach_the_check_untrimmed_as_sign_in_receives_them( mod ):
    seen = []
    environ = { **GOOD_ENV, "LUPIN_TEST_INTERACTIVE_MOCK_JOBS_EMAIL": f" {EMAIL}\n", "LUPIN_TEST_INTERACTIVE_MOCK_JOBS_PASSWORD": " pw " }
    _run( mod, environ, lambda e, p: seen.append( ( e, p ) ) or ( True, "" ) )
    assert seen == [ ( f" {EMAIL}\n", " pw " ) ]


def test_no_line_ever_carries_the_address_or_the_password( mod ):
    for check in ( lambda e, p: ( True, "" ), lambda e, p: ( False, "Account is inactive" ) ):
        _, lines = _run( mod, GOOD_ENV, check )
        assert EMAIL not in "".join( lines ) and FAKE_PASS not in "".join( lines )


def test_main_reads_the_process_environment_when_given_none( mod, monkeypatch ):
    for k, v in GOOD_ENV.items(): monkeypatch.setenv( k, v )
    lines = []
    assert mod.main( out=lines.append, check=lambda e, p: ( True, "" ) ) == 0


def test_a_locked_account_is_refused_before_the_credentials_are_checked( mod, monkeypatch ):
    # Sign-in asks check_account_lockout first and answers 429; a locked tester must not read SIGNS_IN.
    import cosa.rest.rate_limiter as rate_limiter
    import cosa.rest.user_service as user_service

    locked = MagicMock( return_value=( True, "2026-12-03T02:30:00+00:00" ) )
    creds  = MagicMock( return_value=( True, "Credentials accepted", object() ) )
    monkeypatch.setattr( rate_limiter, "check_account_lockout", locked )
    monkeypatch.setattr( user_service, "check_credentials", creds )

    assert mod.check_with_database( EMAIL, FAKE_PASS ) == ( False, "Account locked until 2026-12-03T02:30:00+00:00" )
    locked.assert_called_once_with( EMAIL )
    creds.assert_not_called()
    lines = []
    assert mod.main( environ=GOOD_ENV, out=lines.append, check=mod.check_with_database ) == 1
    assert lines == [ "REFUSED Account locked until 2026-12-03T02:30:00+00:00" ]


def test_check_with_database_asks_check_credentials_through_one_session( mod, monkeypatch ):
    import cosa.rest.db.database as database
    import cosa.rest.db.repositories as repositories
    import cosa.rest.rate_limiter as rate_limiter
    import cosa.rest.user_service as user_service

    monkeypatch.setattr( rate_limiter, "check_account_lockout", MagicMock( return_value=( False, None ) ) )

    session = object()
    opened  = []

    @contextmanager
    def fake_get_db():
        opened.append( "open" )
        yield session
        opened.append( "closed" )

    repo_cls = MagicMock( name="UserRepository" )
    asked    = MagicMock( return_value=( False, "Account is inactive", None ) )
    monkeypatch.setattr( database, "get_db", fake_get_db )
    monkeypatch.setattr( repositories, "UserRepository", repo_cls )
    monkeypatch.setattr( user_service, "check_credentials", asked )

    assert mod.check_with_database( EMAIL, FAKE_PASS ) == ( False, "Account is inactive" )
    repo_cls.assert_called_once_with( session )
    asked.assert_called_once_with( repo_cls.return_value, EMAIL, FAKE_PASS )
    assert opened == [ "open", "closed" ]


def test_the_script_refuses_to_load_without_lupin_root( monkeypatch ):
    monkeypatch.delenv( "LUPIN_ROOT", raising=False )
    spec = importlib.util.spec_from_file_location( "check_test_login_no_root", SCRIPT )
    with pytest.raises( RuntimeError, match="LUPIN_ROOT not set" ):
        spec.loader.exec_module( importlib.util.module_from_spec( spec ) )
