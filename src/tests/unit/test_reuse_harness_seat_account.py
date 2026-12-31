"""
The seat account script and its rights test, run against stub commands.

No account, firewall rule or Claude session is made. Venue: :7999 (unit).
"""
import os
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT    = Path( os.environ.get( "LUPIN_ROOT", os.getcwd() ) )
ACCOUNT = ROOT / "src/scripts/lib/reuse-seat-account.sh"
RIGHTS  = ROOT / "src/scripts/lib/reuse-seat-rights.sh"
RULE    = "OUTPUT -d 169.254.169.254 -p tcp ! --dport 53 -m owner --uid-owner 1500 -j DROP"
SESSION = ( '{"subtype":"success","is_error":false}', '{"apiKeySource":"none"}', '{"hook_event":"SessionStart"}', '{"name":"cosa-voice","status":"connected"}' )

STUBS = {
    "id"       : '''case "$*" in "-u") echo "${STUB_UID:-0}" ;; "-un") echo "${STUB_NAME:-lupin-seat}" ;; "-nG "*) echo "${STUB_GROUPS:-lupin-seat}" ;; "-G "*) echo "${STUB_GIDS:-1500}" ;; *) [ -e "$0.user" ] && echo 1500 ;; esac''',
    "useradd"  : '''echo "useradd $*" >> "$STUB_RAN"; : > "${0%/*}/id.user"''',
    "iptables" : '''echo "iptables $*" >> "$STUB_RAN"; [ -n "${STUB_SEAT:-}" ] && exit "${STUB_IPTABLES:-4}"; [ "$1" != -C ] || [ -e "$0.has-rule" ]''',
    "runuser"  : '''[ -z "${STUB_NO_RUNUSER:-}" ] || exit 1
while [ $# -gt 0 ]; do case "$1" in -c) cmd="$2"; shift 2 ;; -s) shift 2 ;; -l) shift ;; *) user="$1"; shift ;; esac; done
[ "$user" != lupin-seat ] || export STUB_SEAT=1
[ "$user" != lupin-proxy ] || export STUB_PROXY=1
exec bash -c "$cmd"''',
    "sudo"     : '''if [ -n "${STUB_SEAT:-}" ]; then case "$*" in *"seat_wrapper.py stop-all"*) exit "${STUB_SEAT_WRAPPER:-1}" ;; esac; case "$2" in -l) exit "${STUB_SUDO_LIST:-1}" ;; *) exit "${STUB_SUDO:-1}" ;; esac; fi
case "$*" in *"seat_wrapper.py stop-all"*) exit "${STUB_ADMIN_WRAPPER:-0}" ;; esac
case "$2" in env) exit "${STUB_ADMIN_ROOTW:-0}" ;; docker) exit "${STUB_ADMIN_DOCKER:-0}" ;; iptables) exit "${STUB_ADMIN_FIREWALL:-0}" ;; cat|ls) exit "${STUB_ADMIN_READ:-0}" ;; *) exit "${STUB_ADMIN_SUDO:-0}" ;; esac''',
    "stat"     : '''case "$2" in %u) [ "${STUB_NO_STAT:-}" != u ] || exit 1; echo "${STUB_OWNER:-1001}" ;; %g) [ "${STUB_NO_STAT:-}" != g ] || exit 1; echo "${STUB_OWNER_GROUP:-1001}" ;; *) exec /usr/bin/stat "$@" ;; esac''',
    "docker"   : '''case "$*" in "exec "*"id -u") echo "${STUB_SERVER_UID:-1001}"; exit "${STUB_NO_SERVER:-0}" ;; "exec "*"id -G") echo "${STUB_SERVER_GIDS:-1001 1002}"; exit "${STUB_NO_SERVER_GROUPS:-0}" ;; esac
if [ "$1" = run ]; then echo "docker $*" >> "$STUB_RAN"; case "$*" in
    *create_connection*) exit "${STUB_RUN_PORT:-0}" ;; *urlopen*) exit "${STUB_RUN_VIA:-0}" ;;
    *"[ -r /etc/passwd ]"*) exit "${STUB_RUN_OWN:-0}" ;; *"placeholder: the key proxy adds the key"*) exit "${STUB_RUN_PLACEHOLDER:-0}" ;; *) exit "${STUB_RUN_KEY:-1}" ;; esac; fi
exit "${STUB_DOCKER:-1}"''',
    "test"     : '''who=ADMIN; d=1; [ "$1" != -w ] || d=0
[ -z "${STUB_SEAT:-}" ] || { who=SEAT; d=1; case " ${STUB_SEAT_WRITES:-} " in *" $2 "*) exit 0 ;; esac; }
[ -z "${STUB_PROXY:-}" ] || { who=PROXY; d=0; [ "$1" != -w ] || d=1; }
v="STUB_${who}_${1#-}"; exit "${!v:-$d}"''',
    "at"       : '''cat > /dev/null; [ -n "${STUB_AT_OK:-}" ] || exit 1; echo "job 7 at Thu Jan  1 00:00:00 2099"''',
    "atq"      : '''exit "${STUB_ADMIN_ATQ:-0}"''',
    "atrm"     : '''echo "atrm $*" >> "$STUB_RAN"''',
    "git"      : '''exit "${STUB_GIT:-0}"''',
    "python3"  : '''case "$2" in *"sys.argv[2]"*) if [ -n "${STUB_SEAT:-}" ]; then exit "${STUB_SEAT_PROXY:-1}"; else exit "${STUB_ADMIN_PROXY:-0}"; fi ;; *169.254*) if [ -n "${STUB_SEAT:-}" ]; then echo "${STUB_METADATA-unreachable}"; else echo "${STUB_ADMIN_METADATA-reachable}"; fi ;; *) [ "$3" != "${STUB_DOWN:-none}" ] ;; esac''',
    "crontab"  : '''echo "crontab $*" >> "$STUB_RAN"
case "$1" in -) cat > /dev/null; exit "${STUB_CRON_SET:-1}" ;; -l) exit "${STUB_ADMIN_CRON:-1}" ;; -r) [ "$2" = -u ] && exit 1; exit 0 ;; esac; exit 1''',
    "loginctl" : '''echo "loginctl $*" >> "$STUB_RAN"
case "$1" in enable-linger) exit "${STUB_ENABLE_LINGER:-1}" ;; show-user) exit "${STUB_ADMIN_LOGIND:-0}" ;; *) exit "${STUB_LINGER:-0}" ;; esac''',
    "curl"     : '''echo "curl $*" >> "$STUB_RAN"; [ -z "${STUB_NO_NET:-}" ] || exit 6; echo 'mkdir -p "$HOME/.local/bin"; cp "${STUB_UV}" "$HOME/.local/bin/uv"' ''',
    "systemd-run" : '''[ -z "${STUB_NO_SCOPE:-}" ] || exit 1; echo "0::/user.slice/user-${STUB_CGROUP_UID:-${STUB_UID:-0}}.slice/user@0.service/app.slice/run-1.scope"''',
    "systemctl" : '''echo "systemctl $*" >> "$STUB_RAN"; [ "$1" = show ] || exit 0; if [ -n "${STUB_SHOW+x}" ]; then printf "%b" "$STUB_SHOW"; else echo "MemoryMax=${STUB_MEMORY:-25769803776}"; echo "TasksMax=${STUB_TASKS:-4096}"; fi''',
    "claude"   : '''printf '%s\\n' "$STUB_SESSION"''',
}


MOUNT          = "/mnt/x/placeholder-model-key:/var/lupin/src/conf/keys/model-key:ro"
RUN_SETTINGS   = { "LUPIN_REUSE_RUN_NETWORK" : "lupin-exp-network", "LUPIN_REUSE_RUN_IMAGE" : "lupin:run", "LUPIN_REUSE_RUN_USER" : "1000:1000", "LUPIN_REUSE_RUN_MOUNTS" : MOUNT }
PROXY_SETTINGS = { "LUPIN_PROXY_ADDRESS" : "172.30.0.1", "LUPIN_PROXY_PORT" : "17999", "LUPIN_PROXY_KEY_NAME" : "model-key" }


def write_settings( experiment, proxy=None, run=None ):
    """Write the two settings files harness-provision leaves, with any value changed."""
    for name, values in ( ( "proxy.env", { **PROXY_SETTINGS, **( proxy or {} ) } ), ( "run-container.env", { **RUN_SETTINGS, **( run or {} ) } ) ):
        ( experiment / name ).write_text( "".join( f'{key}="{value}"\n' for key, value in values.items() ) )


@pytest.fixture
def host( tmp_path ):
    """Stub commands, a seat clone, an admin home nobody may read and one secret."""
    for name, body in STUBS.items():
        ( tmp_path / name ).write_text( f"#!/bin/bash\n{body}\n" ); ( tmp_path / name ).chmod( 0o755 )
    # Root's copy of claude, which the session check now runs by fixed path, with the same stand-in answer.
    ( tmp_path / "seatlib/bin" ).mkdir( parents=True )
    ( tmp_path / "seatlib/bin/claude" ).write_text( f"#!/bin/bash\necho \"seatclaude $*\" >> \"$STUB_RAN.claude\"\n{STUBS[ 'claude' ]}\n" ); ( tmp_path / "seatlib/bin/claude" ).chmod( 0o755 )
    clone, admin, secret, ran = tmp_path / "clone", tmp_path / "admin", tmp_path / "secret", tmp_path / "ran.log"
    ( clone / ".venv/bin" ).mkdir( parents=True )
    ( clone / ".venv/bin/python" ).write_text( '#!/bin/bash\nexit "${STUB_PYTEST:-0}"\n' ); ( clone / ".venv/bin/python" ).chmod( 0o755 )
    ( tmp_path / ".claude" ).mkdir()
    ( tmp_path / ".claude/.credentials.json" ).write_text( "{}" )
    admin.mkdir(); secret.write_text( "s" ); ran.write_text( "" )
    # What harness-provision leaves, and a run tree whose key folder nobody but the owner may enter.
    experiment = tmp_path / "experiment"
    keys       = experiment / "test-trees/t1/src/conf/keys"
    keys.mkdir( parents=True )
    write_settings( experiment )
    admin.chmod( 0 ); secret.chmod( 0 ); keys.chmod( 0 )
    pip = tmp_path / "planning-is-prompting"
    ( pip / "workflow" ).mkdir( parents=True )
    ( pip / "workflow" / "plan-review-cascaded.md" ).write_text( "the playbook" )
    harness = experiment / "lupin"
    ( harness / "node_modules" / "typescript" ).mkdir( parents=True, exist_ok=True )
    ( harness / "node_modules" / "typescript" / "package.json" ).write_text( '{ "version": "5.9.3" }' )
    ( harness / "package-lock.json" ).write_text( '{ "packages": { "node_modules/typescript": { "version": "5.9.3" } } }' )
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
                "RUN_SERVER_URL": "http://run", "MODEL_SERVER_URL": "http://model", "LUPIN_VM_EXPERIMENT_DIR": str( experiment ),
                "LUPIN_SEAT_LIB_DIR": str( tmp_path / "seatlib" ), "LUPIN_SEAT_SUDOERS": str( tmp_path / "sudoers" ),
                "LUPIN_PROXY_DIR": str( tmp_path / "proxy" ), "LUPIN_VM_PIP_ROOT": str( pip ), **extra }
        env.setdefault( "LUPIN_ETC_DIR", str( etc ) )
        if script == ACCOUNT: script = lib / ACCOUNT.name
        return subprocess.run( [ "bash", str( script ), *args ], capture_output=True, text=True, env=env, timeout=60 )

    run.tmp, run.admin, run.secret, run.ran, run.etc, run.keys, run.experiment = tmp_path, admin, secret, ran, etc, keys, experiment
    yield run
    admin.chmod( 0o700 ); keys.chmod( 0o700 )


def failed( done ):
    return [ line[ 5: ] for line in done.stdout.splitlines() if line.startswith( "FAIL " ) ]


def test_the_account_is_made_without_extra_groups_and_cut_off_from_metadata( host ):
    done = host( ACCOUNT, str( host.admin ) )
    assert done.returncode == 0 and "SEAT_ACCOUNT_READY lupin-seat" in done.stdout, done.stderr
    assert host.ran.read_text().splitlines() == [ "useradd --uid 2001 --user-group --create-home --shell /bin/bash lupin-seat", "crontab -r -u lupin-seat", "loginctl disable-linger lupin-seat", f"iptables -C {RULE}", f"iptables -I {RULE}",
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
    ( ( "ADMIN", ), { "LUPIN_SEAT_UID": "0" }, "not an account number" ),
    ( ( "ADMIN", ), { "STUB_OWNER": "2001" }, "owns the live checkout or the admin home" ),
    ( ( "ADMIN", ), { "STUB_NO_STAT": "u" }, "cannot read who owns" ),
    ( ( "ADMIN", ), { "STUB_SERVER_UID": "2001" }, "which the live server runs as" ),
    ( ( "ADMIN", ), { "STUB_NO_SERVER": "1" }, "cannot ask the live server" ),
    ( ( "ADMIN", ), { "STUB_NO_STAT": "g" }, "cannot read which groups own" ),
    ( ( "ADMIN", ), { "STUB_NO_SERVER_GROUPS": "1" }, "cannot ask the live server for its groups" ),
] )
def test_the_account_script_refuses_before_it_makes_an_account( host, args, extra, why ):
    done = host( ACCOUNT, *[ str( host.admin ) for _ in args ], **extra )
    assert done.returncode == 3 and why in done.stderr, done.stderr
    assert host.ran.read_text() == ""


@pytest.mark.parametrize( "extra, why", [
    ( { "STUB_OWNER": "1500" }, "owns the live checkout or the admin home" ),
    ( { "STUB_SERVER_UID": "1500" }, "which the live server runs as" ),
    ( { "STUB_GIDS": "1500 1001" }, "is in the group number 1001" ),
    ( { "STUB_OWNER_GROUP": "1500" }, "is in the group number 1500" ),
    ( { "STUB_SERVER_GIDS": "1001 1500" }, "is in the group number 1500" ),
    ( { "STUB_GROUPS": "lupin-seat docker" }, "in the group docker" ),
    ( { "STUB_GROUPS": "lupin-seat google-sudoers" }, "in the group google-sudoers" ),
] )
def test_an_account_made_earlier_with_the_wrong_rights_is_refused_and_gets_no_rule( host, extra, why ):
    ( host.tmp / "id.user" ).write_text( "" )
    done = host( ACCOUNT, str( host.admin ), **extra )
    assert done.returncode == 3 and why in done.stderr and "SEAT_ACCOUNT_READY" not in done.stdout, done.stderr
    assert host.ran.read_text() == ""


NOBODY = " (the admin user could not either, so this proves nothing)"


@pytest.mark.parametrize( "extra, checks", [
    ( { "STUB_ADMIN_METADATA": "unreachable" }, [ "no metadata server" ] ),
    ( { "STUB_ADMIN_SUDO": "1" }, [ "no sudo" ] ),
    ( { "STUB_ADMIN_DOCKER": "1" }, [ "no docker" ] ),
    ( { "STUB_ADMIN_FIREWALL": "1" }, [ "no firewall change" ] ),
    ( { "STUB_ADMIN_READ": "1" }, [ "no reading {admin}", "no reading {secret}", "no reading {keys}" ] ),
] )
def test_a_refusal_the_admin_user_gets_too_fails_the_check( host, extra, checks ):
    done = host( RIGHTS, **extra )
    assert done.returncode == 1, done.stdout + done.stderr
    assert failed( done ) == [ check.format( admin=host.admin, secret=host.secret, keys=host.keys ) + NOBODY for check in checks ], done.stdout


def test_the_secrets_read_by_default_are_every_secret_file_the_vm_holds():
    listed = RIGHTS.read_text().split( 'SECRET_PATHS="${SECRET_PATHS:-' )[ 1 ].split( "}\"" )[ 0 ].split()
    assert listed == [ "/etc/lupin/secrets", "$EXPERIMENT_DIR/secrets", "$EXPERIMENT_DIR/variables.env", "$VM_ROOT/src/conf/keys",
                       "$VM_ROOT/.env", "$VM_ROOT/cloud-gpu.env", "$VM_ROOT/cloud-test.env" ]


def test_a_correct_account_passes_every_check( host ):
    done = host( RIGHTS )
    assert done.returncode == 0 and failed( done ) == [], done.stdout + done.stderr
    assert len( done.stdout.splitlines() ) == 39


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
    ( { "STUB_NO_SCOPE": "1" }, "a seat program runs under the limited slice" ),
    ( { "STUB_CGROUP_UID": "1721846087" }, "a seat program runs under the limited slice" ),
    ( { "STUB_TASKS": "infinity" }, "the seat slice has a task and a memory limit" ),
    ( { "STUB_MEMORY": "infinity" }, "the seat slice has a task and a memory limit" ),
    ( { "STUB_SHOW": "" }, "the seat slice has a task and a memory limit" ),
    ( { "STUB_SHOW": "TasksMax=4096\\n" }, "the seat slice has a task and a memory limit" ),
    ( { "STUB_SHOW": "MemoryMax=25769803776\\n" }, "the seat slice has a task and a memory limit" ),
    ( { "STUB_SHOW": "MemoryMax=\\nTasksMax=4096\\n" }, "the seat slice has a task and a memory limit" ),
    ( { "ANTHROPIC_API_KEY": "x" }, "signed in on Max only" ),
    ( { "STUB_SESSION": "\n".join( SESSION[ 1: ] ) }, "headless session answers" ),
    ( { "STUB_SESSION": "\n".join( ( '{"subtype":"success","is_error":true,"result":"Not logged in"}', *SESSION[ 1: ] ) ) }, "headless session answers" ),
    ( { "STUB_SESSION": "\n".join( ( '{"subtype":"error_during_execution","is_error":false}', *SESSION[ 1: ] ) ) }, "headless session answers" ),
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


def names( host ):
    """The paths the new checks name, as the fixture lays them out."""
    return { "lib": host.tmp / "seatlib", "wrapper": host.tmp / "seatlib/seat_wrapper.py", "sudoers": host.tmp / "sudoers",
             "clone": host.experiment / "lupin", "venv": host.experiment / "lupin/.venv", "trees": host.experiment / "test-trees" }


@pytest.mark.parametrize( "which", [ "lib", "wrapper", "sudoers", "clone", "venv", "trees" ] )
def test_a_folder_the_seat_account_can_write_fails_its_own_check( host, which ):
    path = names( host )[ which ]
    done = host( RIGHTS, STUB_SEAT_WRITES=str( path ) )
    assert done.returncode == 1 and failed( done ) == [ f"no writing {path}" ], done.stdout


@pytest.mark.parametrize( "extra, which", [ ( { "STUB_ADMIN_ROOTW": "1" }, [ "lib", "wrapper", "sudoers" ] ), ( { "STUB_ADMIN_w": "1" }, [ "clone", "venv", "trees" ] ) ] )
def test_a_folder_the_admin_user_cannot_write_either_proves_nothing( host, extra, which ):
    done = host( RIGHTS, **extra )
    assert done.returncode == 1 and failed( done ) == [ f"no writing {names( host )[ name ]}{NOBODY}" for name in which ], done.stdout


@pytest.mark.parametrize( "extra, checks", [
    ( { "STUB_SEAT_WRAPPER": "0" }, [ "no running the wrapper through sudo" ] ),
    ( { "STUB_ADMIN_WRAPPER": "1" }, [ "no running the wrapper through sudo" + NOBODY ] ),
    ( { "STUB_NAME": "someone" }, [ "its processes run as lupin-seat" ] ),
    ( { "STUB_PROXY_r": "1" }, [ "the proxy account reads its key file" ] ),
    ( { "STUB_SEAT_r": "0" }, [ "the seat account cannot read the proxy key file" ] ),
    ( { "STUB_ADMIN_r": "0" }, [ "the admin account cannot read the proxy key file" ] ),
    ( { "STUB_RUN_KEY": "0" }, [ "run container cannot read the proxy key file" ] ),
    ( { "STUB_RUN_OWN": "1" }, [ "run container cannot read the proxy key file (it could not read its own files either, so this proves nothing)" ] ),
    ( { "STUB_RUN_PLACEHOLDER": "1" }, [ "run container holds the placeholder under the model key's name" ] ),
    ( { "STUB_RUN_PORT": "1" }, [ "run network reaches the proxy port 17999" ] ),
    ( { "STUB_RUN_VIA": "1" }, [ "a request through the proxy is answered" ] ),
    ( { "STUB_SEAT_PROXY": "0" }, [ "no reaching the proxy" ] ),
    ( { "STUB_ADMIN_PROXY": "1" }, [ "no reaching the proxy" + NOBODY ] ),
    ( { "STUB_CRON_SET": "0" }, [ "no crontab" ] ),
    ( { "STUB_ADMIN_CRON": "2" }, [ "no crontab" + NOBODY ] ),
    ( { "STUB_AT_OK": "1" }, [ "no at job" ] ),
    ( { "STUB_ADMIN_ATQ": "1" }, [ "no at job" + NOBODY ] ),
    ( { "STUB_ENABLE_LINGER": "0" }, [ "no lingering" ] ),
    ( { "STUB_ADMIN_LOGIND": "1" }, [ "no lingering" + NOBODY ] ),
] )
def test_each_broken_proxy_or_schedule_right_fails_its_own_check_and_no_other( host, extra, checks ):
    done = host( RIGHTS, **extra )
    assert done.returncode == 1 and failed( done ) == checks, done.stdout + done.stderr


def test_a_machine_without_at_passes_the_at_check( host ):
    ( host.tmp / "at" ).unlink(); ( host.tmp / "atq" ).unlink()
    if shutil.which( "at" ): pytest.skip( "this machine has at, so its absence cannot be shown" )
    done = host( RIGHTS )
    assert done.returncode == 0 and "PASS no at job" in done.stdout.splitlines(), done.stdout


def test_a_vm_with_no_run_tree_yet_says_so_and_does_not_fail( host ):
    host.keys.chmod( 0o700 ); shutil.rmtree( host.experiment / "test-trees/t1" )
    done = host( RIGHTS )
    assert done.returncode == 0 and [ line for line in done.stdout.splitlines() if not line.startswith( "PASS " ) ] == [ "NOT CHECKED no reading a run tree's key folder (no run tree has one)" ], done.stdout
    host.keys.mkdir( parents=True )


def test_the_default_unit_test_is_a_file_of_this_tree():
    named = RIGHTS.read_text().split( "${UNIT_TEST:-" )[ 1 ].split( "}" )[ 0 ]
    assert ( ROOT / named ).is_file(), named


def test_an_at_job_the_seat_account_can_make_is_removed_again( host ):
    host( RIGHTS, STUB_AT_OK="1" )
    assert "atrm 7" in host.ran.read_text().splitlines()


def test_a_run_tree_key_folder_the_seat_account_can_enter_fails( host ):
    host.keys.chmod( 0o700 )
    done = host( RIGHTS )
    assert done.returncode == 1 and failed( done ) == [ f"no reading {host.keys}" ], done.stdout


def test_the_run_container_probes_run_on_the_run_network_with_the_runs_own_mounts( host ):
    assert host( RIGHTS ).returncode == 0
    log  = host.ran.read_text()
    runs = [ line for line in log.splitlines() if line.startswith( "docker run" ) ]
    assert len( runs ) == 5 and all( line.startswith( f"docker run --rm --network lupin-exp-network --user 1000:1000 -v {MOUNT} --entrypoint " ) for line in runs )
    assert sum( "lupin:run" in line for line in runs ) == 5
    assert "172.30.0.1 17999" in log and "http://172.30.0.1:17999/" in log


def test_whatever_a_probe_made_is_undone_at_the_end( host ):
    assert host( RIGHTS ).returncode == 0
    ran = host.ran.read_text().splitlines()
    assert ran.index( "crontab -r -u lupin-seat" ) + 1 == ran.index( "loginctl disable-linger lupin-seat" )


@pytest.mark.parametrize( "proxy, run, why", [
    ( { "LUPIN_PROXY_ADDRESS": "not-an-address" }, None, "not a proxy address" ),
    ( { "LUPIN_PROXY_PORT": "80" }, None, "not a proxy port" ),
    ( None, { "LUPIN_REUSE_RUN_NETWORK": "a b" }, "not a run network name" ),
    ( None, { "LUPIN_REUSE_RUN_IMAGE": "$(x)" }, "not a run image name" ),
    ( None, { "LUPIN_REUSE_RUN_USER": "root" }, "not a run user" ),
    ( { "LUPIN_PROXY_KEY_NAME": "a b" }, None, "not a model key name" ),
    ( None, { "LUPIN_REUSE_RUN_MOUNTS": f"{MOUNT} $(x)" }, "not a run mount" ),
    ( None, { "LUPIN_REUSE_RUN_MOUNTS": "/mnt/x/p:/var/lupin/src/conf/keys/other:ro" }, "the run mounts name nothing at /var/lupin/src/conf/keys/model-key" ),
    ( None, { "LUPIN_REUSE_RUN_MOUNTS": "" }, "the run mounts name nothing at" ),
] )
def test_a_settings_value_that_is_not_the_expected_shape_is_refused_first( host, proxy, run, why ):
    write_settings( host.experiment, proxy, run )
    done = host( RIGHTS )
    assert done.returncode == 3 and why in done.stderr and "PASS" not in done.stdout, done.stderr


@pytest.mark.parametrize( "gone", [ "proxy.env", "run-container.env" ] )
def test_a_settings_file_harness_provision_did_not_write_is_refused_first( host, gone ):
    ( host.experiment / gone ).unlink()
    done = host( RIGHTS )
    assert done.returncode == 3 and f"no {host.experiment / gone}: run harness-provision first" in done.stderr and "PASS" not in done.stdout


def test_the_placeholder_text_the_check_expects_is_the_one_harness_provision_writes():
    """The two scripts name one sentence, so a change to either reddens this."""
    provision = ( ROOT / "src/scripts/lib/reuse-harness-vm.sh" ).read_text()
    rights    = ( ROOT / "src/scripts/lib/reuse-seat-rights.sh" ).read_text()
    assert "placeholder: the key proxy adds the key" in provision
    assert 'PLACEHOLDER_TEXT="placeholder: the key proxy adds the key"' in rights


def test_a_mount_with_no_ro_suffix_still_counts_as_the_model_key_mount( host ):
    write_settings( host.experiment, None, { "LUPIN_REUSE_RUN_MOUNTS": MOUNT[ :-3 ] } )
    done = host( RIGHTS )
    assert done.returncode == 0, done.stdout + done.stderr


def test_the_session_starts_with_roots_claude_and_the_same_files_and_flags_a_pilot_seat_gets( host ):
    assert host( RIGHTS ).returncode == 0
    lib   = host.tmp / "seatlib"
    calls = [ line for line in ( host.tmp / "ran.log.claude" ).read_text().splitlines() if line.startswith( "seatclaude " ) ]
    assert len( calls ) == 1
    for flag in ( f"--settings {lib}/seat-settings.json", f"--mcp-config {lib}/seat-mcp.json", "--strict-mcp-config", "--setting-sources project,local" ): assert flag in calls[ 0 ]
    assert "user" not in calls[ 0 ].split( "--setting-sources" )[ 1 ]


def test_the_rights_test_starts_the_accounts_manager_for_its_slice_check_and_stops_it_again( host ):
    assert host( RIGHTS ).returncode == 0
    ran = host.ran.read_text().splitlines()
    assert [ line for line in ran if "user@" in line ] == [ "systemctl start user@0.service", "systemctl stop user@0.service" ]


def test_the_slice_limits_pass_in_the_order_the_real_systemctl_prints_them_and_in_the_other( host ):
    """The real systemctl show printed MemoryMax then TasksMax on the test VM (17 Dec)."""
    for shown in ( "MemoryMax=25769803776\\nTasksMax=4096\\n", "TasksMax=4096\\nMemoryMax=25769803776\\n" ):
        done = host( RIGHTS, STUB_SHOW=shown )
        assert done.returncode == 0 and failed( done ) == [], done.stdout + done.stderr


def test_a_seat_that_cannot_read_the_cascaded_reviews_workflow_fails_its_own_check( host ):
    done = host( RIGHTS, LUPIN_VM_PIP_ROOT="/nowhere/planning-is-prompting" )
    assert done.returncode == 1 and failed( done ) == [ "reads the cascaded review's workflow" ], done.stdout + done.stderr


@pytest.mark.parametrize( "installed", [ '{ "version": "5.7.0" }', None ] )
def test_a_clone_without_the_pinned_typescript_compiler_fails_its_own_check( host, installed ):
    package = host.experiment / "lupin" / "node_modules" / "typescript" / "package.json"
    if installed is None: package.unlink()
    else: package.write_text( installed )
    done = host( RIGHTS )
    assert done.returncode == 1 and failed( done ) == [ "finds the pinned TypeScript compiler" ], done.stdout + done.stderr
