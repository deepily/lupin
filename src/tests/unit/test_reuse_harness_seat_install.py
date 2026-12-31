"""
The wrapper and key proxy install script, run against stub commands.

Nothing is installed on this machine. Venue: :7999 (unit).
"""
import hashlib
import importlib.util
import json
import os
import subprocess
from pathlib import Path

import pytest

from lupin_mcp import reuse_tools

ROOT    = Path( os.environ.get( "LUPIN_ROOT", os.getcwd() ) )
INSTALL = ROOT / "src/scripts/lib/reuse-seat-install.sh"

STUBS = {
    "id"      : '''case "$*" in "-u") echo "${STUB_UID:-0}" ;; "-u "*) [ "$2" != "${STUB_MISSING:-none}" ] && echo "${STUB_SEAT_UID:-1500}" ;; esac''',
    "install" : '''echo "install $*" >> "$STUB_RAN"
if [ "$1" = -d ]; then mkdir -p "${@: -1}"; else cp "${@: -2:1}" "${@: -1}"; fi''',
    "visudo"  : '''echo "visudo $1" >> "$STUB_RAN"; cp "$2" "$STUB_CHECKED"; exit "${STUB_VISUDO:-0}"''',
    "getent"  : '''echo "lupin-seat:x:2001:2001::${STUB_SEAT_HOME}:/bin/bash"''',
    "useradd"   : '''echo "useradd $*" >> "$STUB_RAN"''',
    "loginctl"  : '''echo "loginctl $*" >> "$STUB_RAN"''',
    "systemctl" : '''echo "systemctl $*" >> "$STUB_RAN"''',
    "chown"     : '''echo "chown $*" >> "$STUB_RAN"''',
    "iptables"  : '''echo "iptables $*" >> "$STUB_RAN"; [ "$1" != -C ] || exit "${STUB_NO_RULE:-1}"''',
}
CLAUDE_SHA = hashlib.sha256( b"#!/bin/sh\necho claude\n" ).hexdigest()
SETTINGS = { "LUPIN_PROXY_ADDRESS" : "172.30.0.1", "LUPIN_PROXY_PORT" : "17999", "LUPIN_PROXY_UPSTREAM" : "https://model.example",
             "LUPIN_PROXY_KEY_NAME" : "model-key" }


PGREP = 'if [ "$1" = -u ]; then exit "${STUB_SEAT_ALIVE:-1}"; fi; exit "${STUB_HARNESS_ALIVE:-1}"'


def write_settings( tmp_path, **changed ):
    ( tmp_path / "experiment/proxy.env" ).write_text( "".join( f'{name}="{value}"\n' for name, value in { **SETTINGS, **changed }.items() ) )


@pytest.fixture
def host( tmp_path ):
    """Stub commands and folders in place of the system's."""
    for name, body in { **STUBS, "pgrep" : PGREP, "setfacl" : "exit 0" }.items():
        ( tmp_path / name ).write_text( f"#!/bin/bash\n{body}\n" ); ( tmp_path / name ).chmod( 0o755 )
    ( tmp_path / "experiment/lupin/src/tests" ).mkdir( parents=True )
    write_settings( tmp_path )
    keys = tmp_path / "checkout/src/conf/keys"
    keys.mkdir( parents=True )
    ( keys / "model-key" ).write_text( "the-key\n" )
    ( tmp_path / "ran.log" ).write_text( "" )
    ( tmp_path / "experiment/mcp.json" ).write_text( '{"mcpServers": {"cosa-voice": {"type": "stdio"}}}' )
    ( tmp_path / "seat-home" ).mkdir()
    ( tmp_path / "trusted" ).mkdir( mode=0o755 )
    ( tmp_path / "trusted/claude" ).write_text( "#!/bin/sh\necho claude\n" )
    ( tmp_path / "trusted/claude" ).chmod( 0o755 )
    env = { "PATH": f"{tmp_path}:{os.environ[ 'PATH' ]}", "STUB_RAN": str( tmp_path / "ran.log" ), "STUB_CHECKED": str( tmp_path / "checked" ),
            "LUPIN_VM_EXPERIMENT_DIR": str( tmp_path / "experiment" ), "LUPIN_SEAT_LIB_DIR": str( tmp_path / "lib" ),
            "LUPIN_SEAT_SUDOERS": str( tmp_path / "sudoers" ), "LUPIN_PROXY_DIR": str( tmp_path / "proxy" ),
            "LUPIN_PROXY_UNIT": str( tmp_path / "proxy.service" ), "LUPIN_JEV_UNIT": str( tmp_path / "jev.service" ), "STUB_SEAT_HOME": str( tmp_path / "seat-home" ), "LUPIN_SEAT_SLICE_DIR": str( tmp_path / "slices" ), "LUPIN_VM_ROOT": str( tmp_path / "checkout" ),
            "LUPIN_SEAT_KEPT_DIR": str( tmp_path / "kept" ), "LUPIN_VM_BUNDLE": str( tmp_path / "wip.bundle" ),
            "LUPIN_SEAT_SHARED_DATA": str( tmp_path / "shared" ) }

    def run( *args, **extra ):
        if len( args ) == 1: args = ( *args, str( tmp_path / "trusted/claude" ), CLAUDE_SHA )
        return subprocess.run( [ "bash", str( INSTALL ), *args ], capture_output=True, text=True, env={ **env, **extra }, timeout=60 )

    run.tmp = tmp_path
    return run


def test_the_wrapper_and_one_checked_line_are_installed_as_root( host ):
    done = host( "admin_user" )
    lib  = host.tmp / "lib"
    assert done.returncode == 0 and f"SEAT_WRAPPER_INSTALLED {lib}/seat_wrapper.py" in done.stdout, done.stderr
    assert ( lib / "seat_wrapper.py" ).read_bytes() == ( ROOT / "src/lupin_mcp/reuse_harness/seat_wrapper.py" ).read_bytes()
    line = f"admin_user ALL=(lupin-seat) NOPASSWD: /usr/bin/python3 -I {lib}/seat_wrapper.py *\n"
    assert ( host.tmp / "sudoers" ).read_text() == line == ( host.tmp / "checked" ).read_text()
    ran = ( host.tmp / "ran.log" ).read_text().splitlines()
    assert ran[ 0 ] == f"install -d -o root -g root -m 755 {lib}"
    assert ran[ 1 ].startswith( "install -o root -g root -m 755 " )
    assert f"install -d -o admin_user -m 755 {host.tmp}/experiment/test-trees" in ran[ 2: ]
    after = ran[ ran.index( f"install -d -o admin_user -m 755 {host.tmp}/experiment/test-trees" ) + 1: ]
    assert after[ 0 ] == "visudo -cf" and after[ 1 ].startswith( "install -o root -g root -m 440 " )


def test_the_install_closes_to_the_seat_what_a_run_must_not_read( host ):
    done = host( "admin_user" )
    assert done.returncode == 0 and "SEAT_LOCKED_OUT" in done.stdout, done.stderr
    assert ( host.tmp / "experiment/lupin/src/tests" ).stat().st_mode & 0o007 == 0


def test_a_line_that_does_not_parse_is_not_put_in_place( host ):
    done = host( "admin_user", STUB_VISUDO="1" )
    assert done.returncode == 3 and "does not parse" in done.stderr
    assert not ( host.tmp / "sudoers" ).exists()


@pytest.mark.parametrize( "args, extra, why", [
    ( (), {}, "account name" ),
    ( ( "a b", ), {}, "account name" ),
    ( ( "x ALL=(ALL) ALL", ), {}, "account name" ),
    ( ( "admin_user", ), { "STUB_UID": "1000" }, "run this as root" ),
    ( ( "root", ), {}, "for the admin user" ),
    ( ( "lupin-seat", ), {}, "for the admin user" ),
    ( ( "admin_user", ), { "STUB_MISSING": "admin_user" }, "no account admin_user" ),
    ( ( "admin_user", ), { "STUB_MISSING": "lupin-seat" }, "reuse-seat-account.sh first" ),
] )
def test_it_refuses_before_installing_anything( host, args, extra, why ):
    done = host( *args, **extra )
    assert done.returncode == 3 and why in done.stderr, done.stderr
    assert ( host.tmp / "ran.log" ).read_text() == ""


def test_the_proxy_gets_its_own_account_key_copy_unit_and_a_block_on_the_seat( host ):
    done = host( "admin_user", STUB_MISSING="lupin-proxy" )
    assert done.returncode == 0 and "KEY_PROXY_INSTALLED 172.30.0.1:17999" in done.stdout, done.stderr
    lib, proxy = host.tmp / "lib", host.tmp / "proxy"
    ran = ( host.tmp / "ran.log" ).read_text().splitlines()
    assert "useradd --system --user-group --no-create-home --shell /usr/sbin/nologin lupin-proxy" in ran
    assert f"install -d -o root -g lupin-proxy -m 750 {proxy}" in ran
    assert f"install -o lupin-proxy -g lupin-proxy -m 400 {host.tmp}/checkout/src/conf/keys/model-key {proxy}/model-key" in ran
    assert ( proxy / "model-key" ).read_text() == "the-key\n"
    assert ( lib / "reuse_key_proxy.py" ).read_bytes() == ( ROOT / "src/scripts/lib/reuse_key_proxy.py" ).read_bytes()
    unit = ( host.tmp / "proxy.service" ).read_text().splitlines()
    assert "User=lupin-proxy" in unit
    assert f"ExecStart=/usr/bin/python3 -I {lib}/reuse_key_proxy.py 172.30.0.1 17999 https://model.example {proxy}/model-key" in unit
    assert [ line for line in ran if line.startswith( "systemctl" ) ] == [
        "systemctl daemon-reload", "systemctl daemon-reload", "systemctl enable reuse-key-proxy.service", "systemctl restart reuse-key-proxy.service" ]
    assert "iptables -I OUTPUT -d 172.30.0.1 -p tcp --dport 17999 -m owner --uid-owner 1500 -j DROP" in ran
    assert "the-key" not in done.stdout + done.stderr


def test_a_rerun_makes_no_second_account_or_rule( host ):
    done = host( "admin_user", STUB_NO_RULE="0" )
    ran = ( host.tmp / "ran.log" ).read_text()
    assert done.returncode == 0 and "useradd" not in ran and "iptables -I" not in ran, done.stderr


@pytest.mark.parametrize( "changed, why", [
    ( { "LUPIN_PROXY_ADDRESS" : "0.0.0.0" }, "run network address" ),
    ( { "LUPIN_PROXY_ADDRESS" : "host.example" }, "run network address" ),
    ( { "LUPIN_PROXY_PORT" : "80 --evil" }, "not a port" ),
    ( { "LUPIN_PROXY_UPSTREAM" : "https://x.example extra" }, "model server address" ),
    ( { "LUPIN_PROXY_KEY_NAME" : "../.env" }, "not a key name" ),
    ( { "LUPIN_PROXY_KEY_NAME" : "other-key" }, "no key at" ),
] )
def test_a_proxy_setting_that_cannot_be_used_installs_nothing( host, changed, why ):
    write_settings( host.tmp, **changed )
    done = host( "admin_user" )
    assert done.returncode == 3 and why in done.stderr, done.stderr
    assert ( host.tmp / "ran.log" ).read_text() == ""


def test_with_no_proxy_settings_it_asks_for_harness_provision( host ):
    ( host.tmp / "experiment/proxy.env" ).unlink()
    done = host( "admin_user" )
    assert done.returncode == 3 and "run harness-provision first" in done.stderr, done.stderr


def test_it_refuses_when_the_proxy_is_not_beside_it( host ):
    copy = host.tmp / "src/scripts/lib"
    copy.mkdir( parents=True )
    ( copy / INSTALL.name ).write_text( INSTALL.read_text() )
    wrapper = host.tmp / "src/lupin_mcp/reuse_harness/seat_wrapper.py"
    wrapper.parent.mkdir( parents=True )
    wrapper.write_text( "x\n" )
    env = { "PATH": f"{host.tmp}:{os.environ[ 'PATH' ]}", "STUB_RAN": str( host.tmp / "ran.log" ) }
    done = subprocess.run( [ "bash", str( copy / INSTALL.name ), "admin_user" ], capture_output=True, text=True, env=env, timeout=60 )
    assert done.returncode == 3 and "no key proxy at" in done.stderr, done.stderr


def test_it_refuses_when_the_wrapper_is_not_beside_it( host ):
    copy = host.tmp / "scripts" / "lib"
    copy.mkdir( parents=True )
    ( copy / INSTALL.name ).write_text( INSTALL.read_text() )
    env = { "PATH": f"{host.tmp}:{os.environ[ 'PATH' ]}", "STUB_RAN": str( host.tmp / "ran.log" ) }
    done = subprocess.run( [ "bash", str( copy / INSTALL.name ), "admin_user" ], capture_output=True, text=True, env=env, timeout=60 )
    assert done.returncode == 3 and "no wrapper at" in done.stderr, done.stderr


def test_the_seats_start_files_the_claude_copy_and_its_hash_and_the_limits_are_installed_as_root_and_checked( host ):
    done = host( "admin_user" )
    lib  = host.tmp / "lib"
    assert done.returncode == 0, done.stderr
    settings = json.loads( ( lib / "seat-settings.json" ).read_text() )
    commands = [ hook[ "command" ] for groups in settings[ "hooks" ].values() for group in groups for hook in group[ "hooks" ] ]
    assert commands and all( f"{host.tmp}/experiment/lupin/" in command and "@CHECKOUT@" not in command and "$LUPIN_ROOT" not in command for command in commands )
    assert json.loads( ( lib / "seat-mcp.json" ).read_text() ) == { "mcpServers" : { "cosa-voice" : { "type" : "stdio" } } }
    assert ( lib / "bin/claude" ).read_text() == "#!/bin/sh\necho claude\n"
    assert ( lib / "claude.sha256" ).read_text().strip() == hashlib.sha256( ( lib / "bin/claude" ).read_bytes() ).hexdigest()
    assert f"SEAT_CLAUDE_INSTALLED {lib}/bin/claude" in done.stdout and "SEAT_FILES_INSTALLED" in done.stdout and "SEAT_LIMITS_INSTALLED tasks=4096 memory=24G" in done.stdout
    assert ( host.tmp / "slices/user-1500.slice.d/reuse-seat.conf" ).read_text() == "[Slice]\nTasksMax=4096\nMemoryMax=24G\n"
    assert ( host.tmp / "experiment/profiles" ).is_dir()
    ran = ( host.tmp / "ran.log" ).read_text()
    assert "install -o root -g root -m 644" in ran and "install -o root -g root -m 755" in ran and "systemctl daemon-reload" in ran
    assert not ( lib / "claude.sha256" ).is_symlink() and not ( lib / "seat-settings.json.previous" ).exists()


def test_a_second_install_keeps_the_files_it_replaces_so_the_step_can_be_undone( host ):
    host( "admin_user" )
    lib = host.tmp / "lib"
    ( lib / "seat-mcp.json" ).write_text( "old mcp" )
    ( lib / "bin/claude" ).write_text( "old claude" )
    assert host( "admin_user" ).returncode == 0
    assert ( lib / "seat-mcp.json.previous" ).read_text() == "old mcp" and ( lib / "bin/claude.previous" ).read_text() == "old claude"
    assert ( lib / "seat-settings.json.previous" ).exists()


@pytest.mark.parametrize( "change, said", [
    ( lambda tmp : ( tmp / "experiment/mcp.json" ).unlink(), "no MCP file" ),
    ( lambda tmp : ( tmp / "experiment/mcp.json" ).write_text( "[]" ), "does not name the one cosa-voice server" ),
    ( lambda tmp : ( tmp / "experiment/mcp.json" ).write_text( '{"mcpServers": {"cosa-voice": {}, "other": {}}}' ), "does not name the one cosa-voice server" ),
    ( lambda tmp : ( tmp / "trusted/claude" ).unlink(), "must be a regular file" ) ] )
def test_a_missing_or_wrong_start_file_stops_the_install_before_anything_is_put_in_place( host, change, said ):
    change( host.tmp )
    done = host( "admin_user" )
    assert done.returncode == 3 and said in done.stderr and not ( host.tmp / "lib/seat_wrapper.py" ).exists()


@pytest.mark.parametrize( "name, value, said", [ ( "LUPIN_SEAT_TASKS_MAX", "12", "not a task limit" ), ( "LUPIN_SEAT_MEMORY_MAX", "lots", "not a memory limit" ) ] )
def test_a_limit_that_is_not_a_plain_number_is_refused( host, name, value, said ):
    done = host( "admin_user", **{ name : value } )
    assert done.returncode == 3 and said in done.stderr


def source_of_claude( host, change ):
    """Change the trusted claude program, run the install and return what it did."""
    change( host.tmp )
    return host( "admin_user" )


@pytest.mark.parametrize( "change, said", [
    ( lambda tmp : ( tmp / "trusted/claude" ).chmod( 0o775 ), "can be written by a group or by anyone" ),
    ( lambda tmp : ( tmp / "trusted" ).chmod( 0o777 ), "can be written by a group or by anyone" ),
    ( lambda tmp : ( tmp / "trusted/claude" ).write_text( "#!/bin/sh\necho swapped\n" ), "does not match the sha256 given" ),
    ( lambda tmp : ( ( tmp / "trusted/real" ).write_text( "x" ), ( tmp / "trusted/claude" ).unlink(), ( tmp / "trusted/claude" ).symlink_to( tmp / "trusted/real" ) ), "must be a regular file" ) ] )
def test_a_claude_program_the_seat_could_change_or_that_is_not_the_one_named_installs_nothing( host, change, said ):
    done = source_of_claude( host, change )
    assert done.returncode == 3 and said in done.stderr
    assert not ( host.tmp / "lib/bin/claude" ).exists() and not ( host.tmp / "lib/seat_wrapper.py" ).exists() and not ( host.tmp / "sudoers" ).exists()


def test_a_program_owned_by_the_seat_or_inside_its_home_is_refused( host ):
    """Name this user's own uid as the seat's, so the program counts as the seat's."""
    done = host( "admin_user", STUB_SEAT_UID=str( os.getuid() ) )
    assert done.returncode == 3 and "belongs to the seat account" in done.stderr and not ( host.tmp / "lib/bin/claude" ).exists()
    ( host.tmp / "seat-home/claude" ).write_text( "x" )
    done = host( "admin_user", str( host.tmp / "seat-home/claude" ), CLAUDE_SHA )
    assert done.returncode == 3 and not ( host.tmp / "lib/bin/claude" ).exists()


def test_the_hash_is_asked_for_and_must_be_a_sha256( host ):
    assert "sha256" in host( "admin_user", str( host.tmp / "trusted/claude" ), "abc" ).stderr
    assert "sha256" in host( "admin_user", str( host.tmp / "trusted/claude" ) ).stderr


def test_linger_stays_off_and_a_missing_mcp_file_names_its_command( host ):
    assert host( "admin_user" ).returncode == 0
    assert "enable-linger" not in ( host.tmp / "ran.log" ).read_text()
    ( host.tmp / "experiment/mcp.json" ).unlink()
    done = host( "admin_user" )
    assert done.returncode == 3 and "lupin_mcp.reuse_harness.mcp_config" in done.stderr and "as the admin user" in done.stderr


JEV_URL = "http://127.0.0.1:17998/v1/systemone"


def with_jev( host, url=JEV_URL, key="fake-jev-key\n" ):
    """Give the seats a Jev address in the MCP file, and put a made-up key where an admin would."""
    ( host.tmp / "experiment/mcp.json" ).write_text( json.dumps( { "mcpServers" : { "cosa-voice" : { "env" : { "LUPIN_JEV_URL" : url } } } } ) )
    ( host.tmp / "proxy" ).mkdir( exist_ok=True )
    if key is not None: ( host.tmp / "proxy/jev-key" ).write_text( key )


def test_a_jev_address_in_the_mcp_file_installs_the_second_proxy( host ):
    with_jev( host )
    done = host( "admin_user" )
    assert done.returncode == 0 and "JEV_PROXY_INSTALLED 127.0.0.1:17998 calls=5000" in done.stdout, done.stderr
    lib, proxy = host.tmp / "lib", host.tmp / "proxy"
    unit = ( host.tmp / "jev.service" ).read_text().splitlines()
    assert "User=lupin-proxy" in unit and "ProtectSystem=strict" in unit and "NoNewPrivileges=yes" in unit
    assert f"ExecStart=/usr/bin/python3 -I {lib}/reuse_key_proxy.py jev 17998 https://api.typesafe.ai {proxy}/jev-key {reuse_tools.JEV_MODEL} 5000" in unit
    ran = ( host.tmp / "ran.log" ).read_text().splitlines()
    assert f"chown lupin-proxy:lupin-proxy {proxy}/jev-key" in ran and ( proxy / "jev-key" ).stat().st_mode & 0o777 == 0o400
    assert ran[ -2: ] == [ "systemctl enable reuse-jev-proxy.service", "systemctl restart reuse-jev-proxy.service" ]
    assert not [ line for line in ran if line.startswith( "iptables" ) and "17998" in line ]
    assert "fake-jev-key" not in done.stdout + done.stderr + ( host.tmp / "jev.service" ).read_text() + "\n".join( ran )


def test_the_installed_command_line_is_one_the_proxy_takes( host ):
    with_jev( host )
    assert host( "admin_user", LUPIN_JEV_MAX_CALLS="7" ).returncode == 0
    argv = next( line for line in ( host.tmp / "jev.service" ).read_text().splitlines() if line.startswith( "ExecStart=" ) ).split()[ 3: ]
    spec  = importlib.util.spec_from_file_location( "installed_proxy", host.tmp / "lib/reuse_key_proxy.py" )
    proxy = importlib.util.module_from_spec( spec ); spec.loader.exec_module( proxy )
    served = []

    class Server:
        def __init__( self, address, handler ): served.append( address )
        def serve_forever( self ): served.append( "served" )

    ( host.tmp / "proxy/jev-key" ).chmod( 0o600 )
    assert proxy.main( argv, serve=Server ) == 0 and served == [ ( "127.0.0.1", 17998 ), "served" ]


def test_with_no_jev_address_the_second_proxy_is_skipped_and_said_so( host ):
    done = host( "admin_user" )
    assert done.returncode == 0 and "JEV_PROXY_SKIPPED" in done.stdout and not ( host.tmp / "jev.service" ).exists()
    assert "jev" not in ( host.tmp / "ran.log" ).read_text().replace( str( host.tmp ), "" )


@pytest.mark.parametrize( "key, said", [ ( None, "no Jev key at" ), ( "", "no Jev key at" ),
                                         ( "export JEV_API_TOASTER='fake-jev-key'\n", "alone on one line" ),
                                         ( "fake-jev-key\nfake-jev-key\n", "alone on one line" ) ] )
def test_an_absent_or_wrong_key_file_is_said_plainly_and_nothing_is_installed( host, key, said ):
    with_jev( host, key=key )
    done = host( "admin_user" )
    assert done.returncode == 3 and said in done.stderr and str( host.tmp / "proxy/jev-key" ) in done.stderr, done.stderr
    assert "fake-jev-key" not in done.stdout + done.stderr
    assert ( host.tmp / "ran.log" ).read_text() == "" and not ( host.tmp / "lib" ).exists()


def test_a_key_that_is_a_link_is_refused( host ):
    with_jev( host, key=None )
    ( host.tmp / "elsewhere" ).write_text( "fake-jev-key\n" )
    ( host.tmp / "proxy/jev-key" ).symlink_to( host.tmp / "elsewhere" )
    done = host( "admin_user" )
    assert done.returncode == 3 and "no Jev key at" in done.stderr and ( host.tmp / "ran.log" ).read_text() == ""


@pytest.mark.parametrize( "url, extra, said", [
    ( "https://api.typesafe.ai/v1/systemone", {}, "must be http://127.0.0.1" ),
    ( "http://127.0.0.1:80 x/v1/systemone", {}, "must be http://127.0.0.1" ),
    ( "http://10.0.0.1:17998/v1/systemone", {}, "must be http://127.0.0.1" ),
    ( JEV_URL, { "LUPIN_JEV_MAX_CALLS" : "0" }, "not a call cap" ),
    ( JEV_URL, { "LUPIN_JEV_MAX_CALLS" : "5 --x" }, "not a call cap" ) ] )
def test_a_jev_setting_that_cannot_be_used_installs_nothing( host, url, extra, said ):
    with_jev( host, url=url )
    done = host( "admin_user", **extra )
    assert done.returncode == 3 and said in done.stderr, done.stderr
    assert ( host.tmp / "ran.log" ).read_text() == ""
