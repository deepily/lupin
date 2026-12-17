"""
The wrapper and key proxy install script, run against stub commands.

Nothing is installed on this machine. Venue: :7999 (unit).
"""
import os
import subprocess
from pathlib import Path

import pytest

ROOT    = Path( os.environ.get( "LUPIN_ROOT", os.getcwd() ) )
INSTALL = ROOT / "src/scripts/lib/reuse-seat-install.sh"

STUBS = {
    "id"      : '''case "$*" in "-u") echo "${STUB_UID:-0}" ;; "-u "*) [ "$2" != "${STUB_MISSING:-none}" ] && echo 1500 ;; esac''',
    "install" : '''echo "install $*" >> "$STUB_RAN"
if [ "$1" = -d ]; then mkdir -p "${@: -1}"; else cp "${@: -2:1}" "${@: -1}"; fi''',
    "visudo"  : '''echo "visudo $1" >> "$STUB_RAN"; cp "$2" "$STUB_CHECKED"; exit "${STUB_VISUDO:-0}"''',
    "useradd"   : '''echo "useradd $*" >> "$STUB_RAN"''',
    "systemctl" : '''echo "systemctl $*" >> "$STUB_RAN"''',
    "iptables"  : '''echo "iptables $*" >> "$STUB_RAN"; [ "$1" != -C ] || exit "${STUB_NO_RULE:-1}"''',
}
SETTINGS = { "LUPIN_PROXY_ADDRESS" : "172.30.0.1", "LUPIN_PROXY_PORT" : "17999", "LUPIN_PROXY_UPSTREAM" : "https://model.example",
             "LUPIN_PROXY_KEY_NAME" : "model-key" }


def write_settings( tmp_path, **changed ):
    ( tmp_path / "experiment/proxy.env" ).write_text( "".join( f'{name}="{value}"\n' for name, value in { **SETTINGS, **changed }.items() ) )


@pytest.fixture
def host( tmp_path ):
    """Stub commands and folders in place of the system's."""
    for name, body in STUBS.items():
        ( tmp_path / name ).write_text( f"#!/bin/bash\n{body}\n" ); ( tmp_path / name ).chmod( 0o755 )
    ( tmp_path / "experiment" ).mkdir()
    write_settings( tmp_path )
    keys = tmp_path / "checkout/src/conf/keys"
    keys.mkdir( parents=True )
    ( keys / "model-key" ).write_text( "the-key\n" )
    ( tmp_path / "ran.log" ).write_text( "" )
    env = { "PATH": f"{tmp_path}:{os.environ[ 'PATH' ]}", "STUB_RAN": str( tmp_path / "ran.log" ), "STUB_CHECKED": str( tmp_path / "checked" ),
            "LUPIN_VM_EXPERIMENT_DIR": str( tmp_path / "experiment" ), "LUPIN_SEAT_LIB_DIR": str( tmp_path / "lib" ),
            "LUPIN_SEAT_SUDOERS": str( tmp_path / "sudoers" ), "LUPIN_PROXY_DIR": str( tmp_path / "proxy" ),
            "LUPIN_PROXY_UNIT": str( tmp_path / "proxy.service" ), "LUPIN_VM_ROOT": str( tmp_path / "checkout" ) }

    def run( *args, **extra ):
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
    assert ran[ 2 ] == f"install -d -o admin_user -m 755 {host.tmp}/experiment/test-trees"
    assert ran[ 3 ] == "visudo -cf" and ran[ 4 ].startswith( "install -o root -g root -m 440 " )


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
        "systemctl daemon-reload", "systemctl enable reuse-key-proxy.service", "systemctl restart reuse-key-proxy.service" ]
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
