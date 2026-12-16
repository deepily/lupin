"""
The seat account script and its rights test, run against stub commands.

No account, firewall rule or Claude session is made. Venue: :7999 (unit).
"""
import os
import subprocess
from pathlib import Path

import pytest

ROOT    = Path( os.environ.get( "LUPIN_ROOT", os.getcwd() ) )
ACCOUNT = ROOT / "src/scripts/lib/reuse-seat-account.sh"
RIGHTS  = ROOT / "src/scripts/lib/reuse-seat-rights.sh"
RULE    = "OUTPUT -d 169.254.169.254 -p tcp ! --dport 53 -m owner --uid-owner 1500 -j DROP"
SESSION = ( '{"subtype":"success"}', '{"apiKeySource":"none"}', '{"hook_event":"SessionStart"}', '{"name":"cosa-voice","status":"connected"}' )

STUBS = {
    "id"       : '''case "$*" in "-u") echo "${STUB_UID:-0}" ;; "-nG "*) echo "${STUB_GROUPS:-lupin-seat}" ;; *) [ -e "$0.user" ] && echo 1500 ;; esac''',
    "useradd"  : '''echo "useradd $*" >> "$STUB_RAN"; : > "${0%/*}/id.user"''',
    "iptables" : '''echo "iptables $*" >> "$STUB_RAN"; [ -n "${STUB_SEAT:-}" ] && exit "${STUB_IPTABLES:-4}"; [ "$1" != -C ] || [ -e "$0.has-rule" ]''',
    "runuser"  : '''[ -z "${STUB_NO_RUNUSER:-}" ] || exit 1; STUB_SEAT=1 exec bash -c "$4"''',
    "sudo"     : '''exit "${STUB_SUDO:-1}"''',
    "docker"   : '''exit "${STUB_DOCKER:-1}"''',
    "git"      : '''exit "${STUB_GIT:-0}"''',
    "python3"  : '''case "$2" in *169.254*) echo "${STUB_METADATA-unreachable}" ;; *) [ "$3" != "${STUB_DOWN:-none}" ] ;; esac''',
    "claude"   : '''printf '%s\\n' "$STUB_SESSION"''',
}


@pytest.fixture
def host( tmp_path ):
    """Stub commands, a seat clone, an admin home nobody may read and one secret."""
    for name, body in STUBS.items():
        ( tmp_path / name ).write_text( f"#!/bin/bash\n{body}\n" ); ( tmp_path / name ).chmod( 0o755 )
    clone, admin, secret, ran = tmp_path / "clone", tmp_path / "admin", tmp_path / "secret", tmp_path / "ran.log"
    ( clone / ".venv/bin" ).mkdir( parents=True )
    ( clone / ".venv/bin/python" ).write_text( '#!/bin/bash\nexit "${STUB_PYTEST:-0}"\n' ); ( clone / ".venv/bin/python" ).chmod( 0o755 )
    ( tmp_path / ".claude" ).mkdir()
    ( tmp_path / ".claude/.credentials.json" ).write_text( "{}" )
    admin.mkdir(); secret.write_text( "s" ); ran.write_text( "" )
    admin.chmod( 0 ); secret.chmod( 0 )

    def run( script, *args, **extra ):
        env = { "PATH": f"{tmp_path}:{os.environ[ 'PATH' ]}", "HOME": str( tmp_path ), "STUB_RAN": str( ran ), "STUB_SESSION": "\n".join( SESSION ),
                "SEAT_CLONE": str( clone ), "ADMIN_HOME": str( admin ), "SECRET_PATHS": str( secret ),
                "RUN_SERVER_URL": "http://run", "MODEL_SERVER_URL": "http://model", **extra }
        return subprocess.run( [ "bash", str( script ), *args ], capture_output=True, text=True, env=env, timeout=60 )

    run.tmp, run.admin, run.secret, run.ran = tmp_path, admin, secret, ran
    yield run
    admin.chmod( 0o700 )


def failed( done ):
    return [ line[ 5: ] for line in done.stdout.splitlines() if line.startswith( "FAIL " ) ]


def test_the_account_is_made_without_extra_groups_and_cut_off_from_metadata( host ):
    host.admin.chmod( 0o755 )
    done = host( ACCOUNT, str( host.admin ) )
    assert done.returncode == 0 and "SEAT_ACCOUNT_READY lupin-seat" in done.stdout, done.stderr
    assert host.ran.read_text().splitlines() == [ "useradd --create-home --shell /bin/bash lupin-seat", f"iptables -C {RULE}", f"iptables -I {RULE}" ]
    assert host.admin.stat().st_mode & 0o007 == 0


def test_a_second_run_adds_neither_the_account_nor_the_rule_again( host ):
    ( host.tmp / "id.user" ).write_text( "" ); ( host.tmp / "iptables.has-rule" ).write_text( "" )
    done = host( ACCOUNT, str( host.admin ) )
    assert done.returncode == 0, done.stderr
    assert host.ran.read_text().splitlines() == [ f"iptables -C {RULE}" ]


@pytest.mark.parametrize( "args, extra, why", [
    ( ( "ADMIN", ), { "LUPIN_SEAT_USER": "a b" }, "not an account name" ),
    ( ( "ADMIN", ), { "STUB_UID": "1000" }, "run this as root" ),
    ( (), {}, "give the admin home folder" ),
    ( ( "ADMIN", ), { "STUB_GROUPS": "lupin-seat docker" }, "in the group docker" ),
    ( ( "ADMIN", ), { "STUB_GROUPS": "lupin-seat google-sudoers" }, "in the group google-sudoers" ),
] )
def test_the_account_script_refuses_and_adds_no_rule( host, args, extra, why ):
    done = host( ACCOUNT, *[ str( host.admin ) for _ in args ], **extra )
    assert done.returncode != 0 and why in done.stderr, done.stderr
    assert "iptables" not in host.ran.read_text()


def test_a_correct_account_passes_every_check( host ):
    done = host( RIGHTS )
    assert done.returncode == 0 and failed( done ) == [], done.stdout + done.stderr
    assert len( done.stdout.splitlines() ) == 15


@pytest.mark.parametrize( "extra, check", [
    ( { "STUB_METADATA": "reachable" }, "no metadata server" ),
    ( { "STUB_METADATA": "" }, "no metadata server" ),
    ( { "STUB_SUDO": "0" }, "no sudo" ),
    ( { "STUB_DOCKER": "0" }, "no docker" ),
    ( { "STUB_IPTABLES": "0" }, "no firewall change" ),
    ( { "STUB_GIT": "1" }, "git in its clone" ),
    ( { "STUB_PYTEST": "1" }, "unit test in its clone" ),
    ( { "STUB_DOWN": "http://run" }, "reaches the run server" ),
    ( { "STUB_DOWN": "http://model" }, "reaches the model server" ),
    ( { "ANTHROPIC_API_KEY": "x" }, "signed in on Max only" ),
    ( { "STUB_SESSION": "\n".join( SESSION[ 1: ] ) }, "headless session answers" ),
    ( { "STUB_SESSION": "\n".join( SESSION[ :1 ] + SESSION[ 2: ] ) }, "session bills no API key" ),
    ( { "STUB_SESSION": "\n".join( SESSION[ :2 ] + SESSION[ 3: ] ) }, "session runs the start hooks" ),
    ( { "STUB_SESSION": "\n".join( SESSION[ :3 ] ) }, "session loads the Lupin MCP tools" ),
] )
def test_each_broken_right_fails_its_own_check_and_no_other( host, extra, check ):
    done = host( RIGHTS, **extra )
    assert done.returncode == 1 and failed( done ) == [ check ], done.stdout + done.stderr


@pytest.mark.parametrize( "which, mode", [ ( "admin", 0o700 ), ( "admin", 0o100 ), ( "secret", 0o400 ) ] )
def test_a_readable_or_enterable_private_path_fails( host, which, mode ):
    path = getattr( host, which )
    path.chmod( mode )
    done = host( RIGHTS )
    assert done.returncode == 1 and failed( done ) == [ f"no reading {path}" ], done.stdout


@pytest.mark.parametrize( "extra, why", [
    ( { "SEAT_CLONE": "" }, "set SEAT_CLONE" ),
    ( { "RUN_SERVER_URL": "http://a b" }, "RUN_SERVER_URL holds a space or a quote" ),
    ( { "STUB_UID": "1000" }, "run this as root" ),
    ( { "STUB_NO_RUNUSER": "1" }, "cannot run anything as lupin-seat" ),
    ( { "SECRET_PATHS": "/no/such/secret" }, "no /no/such/secret" ),
] )
def test_a_check_that_could_pass_for_the_wrong_reason_is_refused_first( host, extra, why ):
    done = host( RIGHTS, **extra )
    assert done.returncode == 3 and why in done.stderr and "PASS" not in done.stdout, done.stderr
