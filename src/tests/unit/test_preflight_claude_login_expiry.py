#!/usr/bin/env python3
"""
Unit tests for the preflight check on the test container's Claude Code login.

An expired login makes every Claude Code job in the container fail with the word "success".
The preflight used to check only that the credentials file exists.
It reads the expiry and the refresh token's length, never a token. A CLI call is made only for a lapsed expiry, to renew it.
It fails with the remedy in words when the login is signed out, past its expiry or cannot be read.

The helper is tested directly, then the whole script runs against a stand-in docker command.
Nothing here touches a real container.
"""

import datetime
import zoneinfo
import importlib.util
import os
import stat
import subprocess
import sys

import pytest

import cosa.utils.util as cu

ROOT      = cu.get_project_root()
HELPER    = os.path.join( ROOT, "src/scripts/lib/claude_login_expiry.py" )
PREFLIGHT = os.path.join( ROOT, "src/scripts/preflight-test-container.sh" )

NOW_MS    = 1_790_000_000_000
EXPIRED   = 1_787_808_859_236     # 2026-08-27T05:34:19Z, the value seen in the test container
FAR_AHEAD = 4_102_444_800_000     # 2100-01-01T00:00:00Z


def _helper():
    spec   = importlib.util.spec_from_file_location( "claude_login_expiry", HELPER )
    module = importlib.util.module_from_spec( spec )
    spec.loader.exec_module( module )
    return module


ZONE_STAMP = "%Y.%m.%d at %H:%M:%S"


def _iso( ms ):
    return datetime.datetime.fromtimestamp( ms / 1000, zoneinfo.ZoneInfo( "America/New_York" ) ).strftime( ZONE_STAMP )


def test_a_past_expiry_is_expired_and_names_the_date():
    status, detail = _helper().classify( str( EXPIRED ), NOW_MS )
    assert status == "expired" and detail == _iso( EXPIRED )


def test_without_a_project_root_the_time_is_utc_and_says_so( monkeypatch ):
    monkeypatch.delenv( "LUPIN_ROOT", raising=False )
    assert _helper().classify( str( EXPIRED ), NOW_MS ) == ( "expired", "2026.08.27 at 05:34:19 UTC" )


def test_an_expiry_equal_to_now_is_expired():
    assert _helper().classify( str( NOW_MS ), NOW_MS )[ 0 ] == "expired"


def test_a_future_expiry_is_valid_and_names_the_date():
    status, detail = _helper().classify( str( FAR_AHEAD ), NOW_MS )
    assert status == "valid" and detail == _iso( FAR_AHEAD )


@pytest.mark.parametrize( "raw", [ "", "   ", "abc", "None", "null", "1.5e12", "1787808859.5", "-5", "0", "12 34" ] )
def test_a_value_that_is_not_a_positive_whole_number_is_unreadable( raw ):
    status, detail = _helper().classify( raw, NOW_MS )
    assert status == "unreadable" and detail


def test_surrounding_whitespace_is_ignored():
    assert _helper().classify( f" {FAR_AHEAD}\n", NOW_MS )[ 0 ] == "valid"


@pytest.mark.parametrize( "raw, word, code", [ ( str( EXPIRED ), "expired", 1 ), ( str( FAR_AHEAD ), "valid", 0 ), ( "oops", "unreadable", 1 ) ] )
def test_the_command_line_prints_one_line_and_exits_by_verdict( raw, word, code ):
    done = subprocess.run( [ sys.executable, HELPER, raw ], capture_output=True, text=True )
    assert done.returncode == code, done.stderr
    assert done.stdout.strip().split( " ", 1 )[ 0 ] == word and len( done.stdout.strip().splitlines() ) == 1


def _fake_docker( tmp_path ):
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    path = bin_dir / "docker"
    path.write_text(
        '#!/bin/bash\n'
        'echo "$@" >> "$FAKE_DOCKER_LOG"\n'
        'case "$1" in\n'
        '  info) exit 0 ;;\n'
        '  ps) echo "$FAKE_CONTAINER"; exit 0 ;;\n'
        'esac\n'
        'case "$*" in\n'
        '  *"test -f /home/rruiz/.claude/.credentials.json"*) exit 0 ;;\n'
        '  *"claude -p"*) if [ -n "${FAKE_RENEW_HANG:-}" ]; then exec sleep 30; fi; touch "$FAKE_DOCKER_LOG.renewed"; exit 0 ;;\n'
        '  *expiresAt*) if [ -n "${FAKE_EXPIRES_FAIL:-}" ]; then echo "KeyError" >&2; exit 1; fi; if [ -n "${FAKE_EXPIRES_AFTER:-}" ] && [ -e "$FAKE_DOCKER_LOG.renewed" ]; then echo "${FAKE_REFRESH_AFTER:-108} $FAKE_EXPIRES_AFTER"; else echo "${FAKE_REFRESH_LEN:-108} $FAKE_EXPIRES"; fi; exit 0 ;;\n'
        'esac\n'
        'exit 1\n' )
    path.chmod( path.stat().st_mode | stat.S_IXUSR )
    return bin_dir


def _preflight( tmp_path, expires="", fail=False, after=None, refresh_len=108, refresh_after=108 ):
    env = dict( os.environ, PATH=f"{_fake_docker( tmp_path )}:{os.environ[ 'PATH' ]}", FAKE_CONTAINER="fake-test",
                PREFLIGHT_CONTAINER="fake-test", FAKE_EXPIRES=str( expires ), FAKE_DOCKER_LOG=str( tmp_path / "docker.log" ),
                FAKE_REFRESH_LEN=str( refresh_len ), FAKE_REFRESH_AFTER=str( refresh_after ) )
    if fail: env[ "FAKE_EXPIRES_FAIL" ] = "1"
    if after is not None: env[ "FAKE_EXPIRES_AFTER" ] = str( after )
    done = subprocess.run( [ "bash", PREFLIGHT ], capture_output=True, text=True, env=env, cwd=ROOT )
    log  = ( tmp_path / "docker.log" ).read_text() if ( tmp_path / "docker.log" ).exists() else ""
    return done.stdout, log


def _login_line( out ):
    return next( l for l in out.splitlines() if "claude login" in l )


def test_an_expired_login_fails_the_preflight_with_the_remedy_in_words( tmp_path ):
    out, _ = _preflight( tmp_path, expires=EXPIRED )
    line = _login_line( out )
    assert "[FAIL]" in line and "expired" in line and _iso( EXPIRED ) in line, out
    assert "docker exec -it fake-test claude /login" in out and "browser" in out, out


def test_an_unreadable_login_fails_the_preflight_with_the_same_remedy( tmp_path ):
    out, _ = _preflight( tmp_path, fail=True )
    line = _login_line( out )
    assert "[FAIL]" in line and "could not be read" in line, out
    assert "docker exec -it fake-test claude /login" in out, out


def test_a_valid_login_passes_the_check_and_prints_its_expiry( tmp_path ):
    out, _ = _preflight( tmp_path, expires=FAR_AHEAD )
    line = _login_line( out )
    assert "[OK]" in line and _iso( FAR_AHEAD ) in line, out


def test_the_check_takes_only_the_length_of_the_refresh_token_and_never_calls_the_cli( tmp_path ):
    _, log = _preflight( tmp_path, expires=FAR_AHEAD )
    asked = [ l for l in log.splitlines() if "expiresAt" in l ]
    assert len( asked ) == 1, log
    assert log.count( "refreshToken" ) == log.count( "len( v.get( 'refreshToken' ) or '' )" ) == 1, log
    for forbidden in ( "accessToken", "claude -p", "claude --" ):
        assert forbidden not in log, log


def test_a_lapsed_expiry_that_one_call_renews_passes_without_a_login( tmp_path ):
    out, log = _preflight( tmp_path, expires=EXPIRED, after=FAR_AHEAD )
    line = _login_line( out )
    assert "[OK]" in line and _iso( FAR_AHEAD ) in line and "renewed from the refresh token" in line, out
    assert "claude /login" not in out, "no remedy for a login that was never lost"
    assert len( [ l for l in log.splitlines() if "claude -p" in l ] ) == 1, log
    assert len( [ l for l in log.splitlines() if "expiresAt" in l ] ) == 2, "one read before the call, one after"


def test_a_lapsed_expiry_that_the_call_does_not_move_still_fails_with_the_remedy( tmp_path ):
    out, log = _preflight( tmp_path, expires=EXPIRED, after=EXPIRED )
    line = _login_line( out )
    assert "[FAIL]" in line and "expired" in line and _iso( EXPIRED ) in line, out
    assert "docker exec -it fake-test claude /login" in out, out
    assert len( [ l for l in log.splitlines() if "claude -p" in l ] ) == 1, log


def test_an_unreadable_expiry_is_never_renewed( tmp_path ):
    _, log = _preflight( tmp_path, fail=True )
    assert "claude -p" not in log, log


def test_a_renewing_call_that_hangs_is_cut_off_and_reads_as_not_renewed( tmp_path, monkeypatch ):
    import time
    monkeypatch.setenv( "FAKE_RENEW_HANG", "1" )
    monkeypatch.setenv( "CLAUDE_LOGIN_RENEW_TIMEOUT", "1" )
    start = time.monotonic()
    out, log = _preflight( tmp_path, expires=EXPIRED, after=FAR_AHEAD )
    assert time.monotonic() - start < 20, "the 30-second hang was cut off by the timeout"
    line = _login_line( out )
    assert "[FAIL]" in line and "expired" in line and "renewed from the refresh token" not in line, out
    assert "docker exec -it fake-test claude /login" in out, out
    assert len( [ l for l in log.splitlines() if "claude -p" in l ] ) == 1, log


def test_the_renewing_call_runs_under_a_sixty_second_timeout_by_default( ):
    text = open( os.path.join( ROOT, "src/scripts/lib/claude-login-probe.sh" ) ).read()
    assert 'timeout "${CLAUDE_LOGIN_RENEW_TIMEOUT:-60}" docker exec' in text


# -- an expiry of 0: signed out, renewable, or malformed ----------------------


def test_zero_expiry_with_a_blank_refresh_token_is_signed_out():
    status, detail = _helper().classify( "0", NOW_MS, "0" )
    assert status == "signed-out" and "blank" in detail


def test_zero_expiry_with_a_refresh_token_is_expired():
    status, detail = _helper().classify( "0", NOW_MS, "108" )
    assert status == "expired" and "expiry of 0" in detail


@pytest.mark.parametrize( "raw, refresh_len", [ ( "0", "" ), ( "0", "abc" ), ( "0", "-1" ), ( "abc", "0" ), ( "", "0" ), ( "None", "108" ) ] )
def test_a_malformed_expiry_or_refresh_length_is_unreadable( raw, refresh_len ):
    assert _helper().classify( raw, NOW_MS, refresh_len )[ 0 ] == "unreadable"


def test_the_command_line_takes_the_refresh_length_as_a_second_argument():
    done = subprocess.run( [ sys.executable, HELPER, "0", "0" ], capture_output=True, text=True )
    assert done.returncode == 1 and done.stdout.startswith( "signed-out " )


def test_a_signed_out_login_says_so_and_makes_no_renewing_call( tmp_path ):
    out, log = _preflight( tmp_path, expires=0, refresh_len=0 )
    line = _login_line( out )
    assert "[FAIL]" in line and "signed out" in line and "could not be read" not in line, out
    assert "docker exec -it fake-test claude /login" in out, out
    assert "claude -p" not in log, log


def test_zero_expiry_with_a_refresh_token_gets_the_one_renewing_call( tmp_path ):
    out, log = _preflight( tmp_path, expires=0, after=FAR_AHEAD )
    assert "[OK]" in _login_line( out ) and "renewed from the refresh token" in _login_line( out ), out
    assert len( [ l for l in log.splitlines() if "claude -p" in l ] ) == 1, log


def test_a_renewing_call_that_is_rejected_reports_signed_out( tmp_path ):
    out, log = _preflight( tmp_path, expires=EXPIRED, after=0, refresh_after=0 )
    assert "[FAIL]" in _login_line( out ) and "signed out" in _login_line( out ), out
    assert len( [ l for l in log.splitlines() if "claude -p" in l ] ) == 1, log


def test_a_malformed_expiry_is_reported_as_unreadable_and_never_renewed( tmp_path ):
    out, log = _preflight( tmp_path, expires="12 34" )
    assert "could not be read" in _login_line( out ), out
    assert "claude -p" not in log, log


def _read_in_container( tmp_path, text ):
    """Run the probe's own one-line reader against a credentials file made here."""
    probe  = open( os.path.join( ROOT, "src/scripts/lib/claude-login-probe.sh" ), encoding="utf-8" ).read()
    code   = probe.split( 'python3 -c "', 1 )[ 1 ].split( '" 2>/dev/null', 1 )[ 0 ]
    creds  = tmp_path / "credentials.json"
    creds.write_text( text )
    code   = code.replace( "/home/rruiz/.claude/.credentials.json", str( creds ) )
    return subprocess.run( [ sys.executable, "-c", code ], capture_output=True, text=True )


@pytest.mark.parametrize( "entry, printed", [
    ( '{ "accessToken": "", "refreshToken": "", "expiresAt": 0 }',                         "0 0" ),
    ( '{ "accessToken": "SECRET-A", "refreshToken": "SECRET-R", "expiresAt": 0 }',         "8 0" ),
    ( '{ "expiresAt": 5 }',                                                                "0 5" ),
] )
def test_the_reader_prints_a_length_and_the_expiry_and_no_token( tmp_path, entry, printed ):
    done = _read_in_container( tmp_path, f'{{ "claudeAiOauth": {entry} }}' )
    assert done.stdout.strip() == printed, done.stderr
    assert "SECRET" not in done.stdout + done.stderr


@pytest.mark.parametrize( "text", [ "not json", "{}", '{ "claudeAiOauth": { "refreshToken": "x" } }' ] )
def test_the_reader_fails_on_a_malformed_credentials_file( tmp_path, text ):
    done = _read_in_container( tmp_path, text )
    assert done.returncode != 0 and not done.stdout.strip()
