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
    "runuser"  : '''[ -z "${STUB_NO_RUNUSER:-}" ] || exit 1; [ "$2" != lupin-seat ] || export STUB_SEAT=1; exec bash -c "$4"''',
    "sudo"     : '''if [ -n "${STUB_SEAT:-}" ]; then case "$2" in -l) exit "${STUB_SUDO_LIST:-1}" ;; *) exit "${STUB_SUDO:-1}" ;; esac; fi
case "$2" in docker) exit "${STUB_ADMIN_DOCKER:-0}" ;; iptables) exit "${STUB_ADMIN_FIREWALL:-0}" ;; cat|ls) exit "${STUB_ADMIN_READ:-0}" ;; *) exit "${STUB_ADMIN_SUDO:-0}" ;; esac''',
    "docker"   : '''exit "${STUB_DOCKER:-1}"''',
    "git"      : '''exit "${STUB_GIT:-0}"''',
    "python3"  : '''case "$2" in *169.254*) if [ -n "${STUB_SEAT:-}" ]; then echo "${STUB_METADATA-unreachable}"; else echo "${STUB_ADMIN_METADATA-reachable}"; fi ;; *) [ "$3" != "${STUB_DOWN:-none}" ] ;; esac''',
    "crontab"  : '''echo "crontab $*" >> "$STUB_RAN"; exit 1''',
    "loginctl" : '''echo "loginctl $*" >> "$STUB_RAN"; exit "${STUB_LINGER:-0}"''',
    "curl"     : '''echo "curl $*" >> "$STUB_RAN"; [ -z "${STUB_NO_NET:-}" ] || exit 6; echo 'mkdir -p "$HOME/.local/bin"; cp "${STUB_UV}" "$HOME/.local/bin/uv"' ''',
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
    # A copy of the account script beside a stand-in for the close script, which has tests of its own.
    lib = tmp_path / "lib"
    lib.mkdir()
    ( lib / ACCOUNT.name ).write_text( ACCOUNT.read_text() )
    ( lib / "reuse-seat-close.sh" ).write_text( 'echo "close $*" >> "$STUB_RAN"; exit "${STUB_CLOSE:-0}"\n' )

    # The uv that the fetched installer puts in place: it records its calls and makes the venv's python.
    uv = tmp_path / "uv-stub"
    uv.write_text( '''#!/bin/bash
echo "uv $1 $2" >> "$STUB_RAN"
[ "$1" = venv ] || exit 0
mkdir -p "$HOME/.venvs/claude-agent-sdk/bin"
printf '#!/bin/bash\\necho "%s/bundled-claude"\\n' "$HOME" > "$HOME/.venvs/claude-agent-sdk/bin/python"
printf '#!/bin/bash\\n' > "$HOME/bundled-claude"
chmod +x "$HOME/.venvs/claude-agent-sdk/bin/python" "$HOME/bundled-claude"
''' )
    uv.chmod( 0o755 )

    etc = tmp_path / "etc"
    etc.mkdir()

    def run( script, *args, **extra ):
        env = { "PATH": f"{tmp_path}:{os.environ[ 'PATH' ]}", "HOME": str( tmp_path ), "STUB_RAN": str( ran ), "STUB_UV": str( uv ), "STUB_SESSION": "\n".join( SESSION ),
                "SEAT_CLONE": str( clone ), "ADMIN_HOME": str( admin ), "SECRET_PATHS": str( secret ),
                "RUN_SERVER_URL": "http://run", "MODEL_SERVER_URL": "http://model", **extra }
        env.setdefault( "LUPIN_ETC_DIR", str( etc ) )
        if script == ACCOUNT: script = lib / ACCOUNT.name
        return subprocess.run( [ "bash", str( script ), *args ], capture_output=True, text=True, env=env, timeout=60 )

    run.tmp, run.admin, run.secret, run.ran, run.etc = tmp_path, admin, secret, ran, etc
    yield run
    admin.chmod( 0o700 )


def failed( done ):
    return [ line[ 5: ] for line in done.stdout.splitlines() if line.startswith( "FAIL " ) ]


def test_the_account_is_made_without_extra_groups_and_cut_off_from_metadata( host ):
    done = host( ACCOUNT, str( host.admin ) )
    assert done.returncode == 0 and "SEAT_ACCOUNT_READY lupin-seat" in done.stdout, done.stderr
    assert host.ran.read_text().splitlines() == [ "useradd --create-home --shell /bin/bash lupin-seat", "crontab -r -u lupin-seat", "loginctl disable-linger lupin-seat", f"iptables -C {RULE}", f"iptables -I {RULE}",
                                                  f"close /mnt/lupin-data/lupin {host.admin}", "curl -LsSf https://astral.sh/uv/install.sh", "uv python install", "uv venv --clear", "uv pip install" ]
    assert os.access( host.tmp / ".local/bin/claude", os.X_OK )


def test_a_second_run_adds_neither_the_account_nor_the_rule_again( host ):
    ( host.tmp / "id.user" ).write_text( "" ); ( host.tmp / "iptables.has-rule" ).write_text( "" )
    ( host.tmp / ".local/bin" ).mkdir( parents=True )
    ( host.tmp / ".local/bin/claude" ).write_text( "" ); ( host.tmp / ".local/bin/claude" ).chmod( 0o755 )
    done = host( ACCOUNT, str( host.admin ) )
    assert done.returncode == 0, done.stderr
    assert host.ran.read_text().splitlines() == [ "crontab -r -u lupin-seat", "loginctl disable-linger lupin-seat", f"iptables -C {RULE}", f"close /mnt/lupin-data/lupin {host.admin}" ]


def test_the_account_is_denied_cron_and_at_once( host ):
    ( host.etc / "at.deny" ).write_text( "daemon\n" )
    for _ in range( 2 ): assert host( ACCOUNT, str( host.admin ) ).returncode == 0
    assert ( host.etc / "cron.deny" ).read_text() == "lupin-seat\n"
    assert ( host.etc / "at.deny" ).read_text() == "daemon\nlupin-seat\n"


def test_a_deny_file_with_no_final_newline_keeps_its_last_name( host ):
    ( host.etc / "cron.deny" ).write_text( "daemon" )
    assert host( ACCOUNT, str( host.admin ) ).returncode == 0
    assert ( host.etc / "cron.deny" ).read_text() == "daemon\nlupin-seat\n"


def test_no_at_deny_file_is_made_where_only_root_may_use_at( host ):
    assert host( ACCOUNT, str( host.admin ) ).returncode == 0
    assert not ( host.etc / "at.deny" ).exists()


@pytest.mark.parametrize( "kind", [ "cron", "at" ] )
def test_an_allow_file_that_names_the_account_is_refused( host, kind ):
    ( host.etc / f"{kind}.allow" ).write_text( "lupin-seat\n" )
    done = host( ACCOUNT, str( host.admin ) )
    assert done.returncode == 3 and f"{kind}.allow" in done.stderr and "SEAT_ACCOUNT_READY" not in done.stdout


def test_lingering_that_stays_on_stops_the_script( host ):
    done = host( ACCOUNT, str( host.admin ), STUB_LINGER="1" )
    assert done.returncode == 3 and "lingering" in done.stderr and "SEAT_ACCOUNT_READY" not in done.stdout


def test_files_that_could_not_be_closed_stop_the_script_before_the_install( host ):
    done = host( ACCOUNT, str( host.admin ), STUB_CLOSE="3", LUPIN_VM_ROOT="/elsewhere" )
    assert done.returncode == 3 and "SEAT_ACCOUNT_READY" not in done.stdout, done.stderr
    ran = host.ran.read_text().splitlines()
    assert ran[ -1 ] == f"close /elsewhere {host.admin}" and not any( line.startswith( "curl" ) for line in ran )


def test_an_install_that_fails_stops_the_script( host ):
    done = host( ACCOUNT, str( host.admin ), STUB_NO_NET="1" )
    assert done.returncode == 3 and "could not be installed for lupin-seat" in done.stderr, done.stderr
    assert "SEAT_ACCOUNT_READY" not in done.stdout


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


NOBODY = " (the admin user could not either, so this proves nothing)"


@pytest.mark.parametrize( "extra, checks", [
    ( { "STUB_ADMIN_METADATA": "unreachable" }, [ "no metadata server" ] ),
    ( { "STUB_ADMIN_SUDO": "1" }, [ "no sudo" ] ),
    ( { "STUB_ADMIN_DOCKER": "1" }, [ "no docker" ] ),
    ( { "STUB_ADMIN_FIREWALL": "1" }, [ "no firewall change" ] ),
    ( { "STUB_ADMIN_READ": "1" }, [ "no reading {admin}", "no reading {secret}" ] ),
] )
def test_a_refusal_the_admin_user_gets_too_fails_the_check( host, extra, checks ):
    done = host( RIGHTS, **extra )
    assert done.returncode == 1, done.stdout + done.stderr
    assert failed( done ) == [ check.format( admin=host.admin, secret=host.secret ) + NOBODY for check in checks ], done.stdout


def test_the_secrets_read_by_default_are_every_secret_file_the_vm_holds():
    listed = RIGHTS.read_text().split( 'SECRET_PATHS="${SECRET_PATHS:-' )[ 1 ].split( "}\"" )[ 0 ].split()
    assert listed == [ "/etc/lupin/secrets", "$EXPERIMENT_DIR/secrets", "$EXPERIMENT_DIR/variables.env", "$VM_ROOT/src/conf/keys",
                       "$VM_ROOT/.env", "$VM_ROOT/cloud-gpu.env", "$VM_ROOT/cloud-test.env" ]


def test_a_correct_account_passes_every_check( host ):
    done = host( RIGHTS )
    assert done.returncode == 0 and failed( done ) == [], done.stdout + done.stderr
    assert len( done.stdout.splitlines() ) == 15


@pytest.mark.parametrize( "extra, check", [
    ( { "STUB_METADATA": "reachable" }, "no metadata server" ),
    ( { "STUB_METADATA": "" }, "no metadata server" ),
    ( { "STUB_SUDO": "0" }, "no sudo" ),
    ( { "STUB_SUDO_LIST": "0" }, "no sudo" ),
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
    ( { "ADMIN_HOME": "/no/such/home" }, "no admin home at /no/such/home" ),
] )
def test_a_check_that_could_pass_for_the_wrong_reason_is_refused_first( host, extra, why ):
    done = host( RIGHTS, **extra )
    assert done.returncode == 3 and why in done.stderr and "PASS" not in done.stdout, done.stderr
