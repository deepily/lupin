"""
Rotation of the container logs, and the warning when `docker logs` cannot read one.

A host crash left NUL bytes in the dev server's json log, and every full read failed.
docker-compose.yml now rotates the dev and test logs. The bounce and preflight scripts
warn, and never fail, when a full read errors. Every arm runs against a fake docker.
The failing arm copies the real error shape: app lines, the daemon error, one empty line.
"""

import os
import subprocess
from pathlib import Path

import pytest
import yaml

import cosa.utils.util as cu

ROOT      = Path( cu.get_project_root() )
PROBE     = ROOT / "src/scripts/lib/check-container-logs.sh"
BOUNCE    = ROOT / "src/scripts/bounce-dev-server.sh"
PREFLIGHT = ROOT / "src/scripts/preflight-test-container.sh"

NUL_ERROR = "error from daemon in stream: Error grabbing logs: invalid character '\\x00' looking for beginning of value"


@pytest.mark.parametrize( "service", [ "lupin-rest-dev", "lupin-rest-test" ] )
def test_compose_rotates_the_container_log( service ):
    compose = yaml.safe_load( ( ROOT / "docker-compose.yml" ).read_text() )
    assert compose[ "services" ][ service ][ "logging" ] == {
        "driver"  : "json-file",
        "options" : { "max-size": "50m", "max-file": "5" },
    }


def _fake_docker( tmp_path, logs ):
    """
    A docker whose `logs` behaves as `logs` says: ok, nul, hang, or tail-only.

    Requires:
        - tmp_path is an existing directory
    Ensures:
        - returns a bin directory holding fake docker and curl
        - every docker call is appended to <tmp_path>/docker.log
    """
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    # The error text goes through a file so its backslash reaches stderr unchanged.
    ( tmp_path / "nul-error.txt" ).write_text( NUL_ERROR + "\n\n" )
    arms = {
        "ok"   : "echo 'app line'; echo 'app stderr line' >&2; exit 0",
        "nul"  : f"echo 'app line'; echo 'app stderr line' >&2; cat '{tmp_path}/nul-error.txt' >&2; exit 1",
        "hang" : "echo 'app stderr line' >&2; exec sleep 5",
    }
    docker = bin_dir / "docker"
    docker.write_text(
        "#!/bin/sh\n"
        f"echo \"$*\" >> '{tmp_path}/docker.log'\n"
        "case \"$1\" in\n"
        "  info) exit 0 ;;\n"
        "  ps) echo fake-test; exit 0 ;;\n"
        "  inspect) date -u +%Y-%m-%dT%H:%M:%S.000000000Z; exit 0 ;;\n"
        f"  logs) {arms[ logs ]} ;;\n"
        "  restart) exit 0 ;;\n"
        "esac\n"
        "exit 1\n"
    )
    docker.chmod( 0o755 )
    curl = bin_dir / "curl"
    curl.write_text( "#!/bin/sh\nexit 0\n" )
    curl.chmod( 0o755 )
    return bin_dir


def _env( tmp_path, logs, **extra ):
    env = { k: v for k, v in os.environ.items() if k != "LUPIN_CONTAINER_LOG_CHECK" }
    env[ "PATH" ] = f"{_fake_docker( tmp_path, logs )}{os.pathsep}{env[ 'PATH' ]}"
    env.update( extra )
    return env


def _probe( tmp_path, logs, **extra ):
    """Source the probe under `set -euo pipefail` and print what it said, then a marker line."""
    script = (
        "set -euo pipefail\n"
        "say_ok()   { echo \"OK: $1\"; }\n"
        "say_warn() { echo \"WARN: $1\"; }\n"
        "remedy()   { echo \"REMEDY: $1\"; }\n"
        f"source '{PROBE}'\n"
        "probe_container_logs c1\n"
        "echo AFTER\n"
    )
    done = subprocess.run( [ "bash", "-c", script ], env=_env( tmp_path, logs, **extra ), capture_output=True, text=True, timeout=30 )
    assert done.returncode == 0 and done.stdout.endswith( "AFTER\n" ), done.stdout + done.stderr
    return done.stdout


def _docker_calls( tmp_path ):
    log = tmp_path / "docker.log"
    return log.read_text().splitlines() if log.exists() else []


def test_a_clean_full_read_is_ok_and_prints_no_log_line( tmp_path ):
    out = _probe( tmp_path, "ok" )
    assert out.startswith( "OK: docker logs reads the whole log of c1" ) and "WARN" not in out and "app" not in out
    assert _docker_calls( tmp_path ) == [ "logs c1" ], "a --tail or --since read would miss the damage"


def test_a_read_that_errors_warns_with_the_daemon_error_and_the_remedy( tmp_path ):
    out = _probe( tmp_path, "nul" )
    assert "WARN: docker logs cannot read the whole log of c1 (exit 1): " + NUL_ERROR in out
    assert "--tail 200 c1" in out and "--force-recreate c1" in out
    assert "OK:" not in out and "app stderr line" not in out


def test_a_read_that_never_ends_warns_as_not_checked_and_echoes_no_log_line( tmp_path ):
    out = _probe( tmp_path, "hang", CONTAINER_LOG_READ_TIMEOUT_SECS="1" )
    assert "WARN: the log of c1 was NOT fully checked" in out and "more than 1s" in out
    assert "OK:" not in out and "app stderr line" not in out


def test_the_skip_variable_reads_nothing( tmp_path ):
    assert _probe( tmp_path, "nul", LUPIN_CONTAINER_LOG_CHECK="skip" ) == "AFTER\n"
    assert _docker_calls( tmp_path ) == []


def _bounce( tmp_path, logs, *flags ):
    """Run the real bounce script in a stub tree, with the other post-health steps skipped."""
    scripts = tmp_path / "tree/src/scripts"
    scripts.mkdir( parents=True )
    ( scripts / "bounce_busy_probe.py" ).write_text( "import sys\nsys.exit( 0 )\n" )
    ( scripts / "bounce_dev_warn.py" ).write_text( "import sys\nsys.exit( 0 )\n" )
    env = _env( tmp_path, logs, LUPIN_ROOT=str( tmp_path / "tree" ), UNWARNED_PAUSE_SECS="0", HEALTH_CONSECUTIVE="1",
                LUPIN_DB_GRANTS_CHECK="skip", LUPIN_CLAUDE_LOGIN_CHECK="skip", LUPIN_BUNDLE_FRESHNESS_CHECK="skip" )
    return subprocess.run( [ "bash", str( BOUNCE ), *flags ], env=env, capture_output=True, text=True, timeout=60 )


def test_a_healthy_bounce_with_an_unreadable_log_warns_and_still_exits_zero( tmp_path ):
    done = _bounce( tmp_path, "nul", "--quiet" )
    assert done.returncode == 0, done.stdout + done.stderr
    assert "bounced lupin-rest-dev" in done.stdout
    assert "WARNING: docker logs cannot read the whole log of lupin-rest-dev" in done.stderr


def test_a_quiet_bounce_with_a_readable_log_says_nothing_about_it( tmp_path ):
    done = _bounce( tmp_path, "ok", "--quiet" )
    assert done.returncode == 0, done.stdout + done.stderr
    assert "whole log" not in done.stdout + done.stderr
    assert "logs lupin-rest-dev" in _docker_calls( tmp_path ), "quiet must hide the OK line, not skip the read"


@pytest.mark.parametrize( "logs, mark", [ ( "nul", "[WARN]" ), ( "ok", "[OK]" ) ] )
def test_preflight_reports_the_log_read_without_counting_it_as_a_failure( tmp_path, logs, mark ):
    env = _env( tmp_path, logs, PREFLIGHT_CONTAINER="fake-test", LUPIN_BUNDLE_FRESHNESS_CMD="/bin/true",
                LUPIN_DB_GRANTS_CHECK="skip" )
    done  = subprocess.run( [ "bash", str( PREFLIGHT ) ], env=env, capture_output=True, text=True, cwd=ROOT, timeout=120 )
    lines = [ line for line in done.stdout.splitlines() if "whole log of fake-test" in line ]
    assert len( lines ) == 1 and mark in lines[ 0 ], done.stdout + done.stderr
    assert "[FAIL]" not in lines[ 0 ]
