"""
What keeps the seat account from reading the web client: script, check and start.

The script runs against stub commands and temporary folders; nothing on this machine is closed. Venue: :7999 (unit).
"""
import io
import os
import stat
import subprocess
import sys
from pathlib import Path

import pytest

from lupin_mcp.reuse_harness import errors as err
from lupin_mcp.reuse_harness import seat_client
from lupin_mcp.reuse_harness import seat_wrapper as wrapper

ROOT    = Path( os.environ.get( "LUPIN_ROOT", os.getcwd() ) )
LOCKOUT = ROOT / "src/scripts/lib/reuse-seat-lockout.sh"
EXP     = ( "secrets", "variables.env", "mcp.json", ".hidden", "token-watch", "runs", "status", "answer-sheet", "lupin/.git", "lupin/io", "lupin/.claude",
            "lupin/cloud-gpu.env", "lupin/src/lupin_app/static", "lupin/src/tests", "test-trees/old-1", "lupin-wip.bundle", "lupin/src/docs/shot.PNG" )
OPEN    = ( "browsers", "uv-python", "uv-cache", "profiles", "test-trees", "lupin", "lupin/.venv", "lupin/src", "lupin/src/lupin_mcp",
            "lupin/.venv/logo.png", "lupin/src/docs/node_modules/logo.png" )
CLOSED  = EXP
SETFACL = 'printf "%s\\n" "$*" >> "$STUB_ACL_LOG"; exit "${STUB_ACL_RC:-0}"'    # not echo, which takes -n as its own
PGREP   = 'if [ "$1" = -u ]; then exit "${STUB_SEAT_ALIVE:-1}"; fi; exit "${STUB_HARNESS_ALIVE:-1}"'


@pytest.fixture
def vm( tmp_path ):
    """Lay out the experiment folder and the seat's home, with stub id and getent."""
    for name, body in ( ( "id", 'echo "${STUB_UID:-0}"' ), ( "getent", 'echo "lupin-seat:x:2001:2001::${STUB_SEAT_HOME}:/bin/bash"' ), ( "pgrep", PGREP ), ( "setfacl", SETFACL ) ):
        ( tmp_path / name ).write_text( f"#!/bin/bash\n{body}\n" ); ( tmp_path / name ).chmod( 0o755 )
    for folder in ( "secrets", "answer-sheet", "browsers", "uv-python", "uv-cache", "profiles", "lupin/.git", "lupin/io", "lupin/.claude", "lupin/src/lupin_app/static",
                    "lupin/src/tests", "lupin/src/lupin_mcp", "lupin/src/docs/node_modules", "lupin/.venv", "test-trees/old-1" ):
        ( tmp_path / folder ).mkdir( parents=True, exist_ok=True )
    for name in ( "variables.env", "mcp.json", ".hidden", "lupin-wip.bundle", "lupin/cloud-gpu.env", "lupin/src/docs/shot.PNG", "lupin/.venv/logo.png",
                  "lupin/src/docs/node_modules/logo.png" ):
        ( tmp_path / name ).write_text( "x" )
    for name in ( "seat/rights-clone", "seat/runs/pilot-a/tree" ): ( tmp_path / name ).mkdir( parents=True )
    env = { "PATH" : f"{tmp_path}:{os.environ[ 'PATH' ]}", "LUPIN_VM_EXPERIMENT_DIR" : str( tmp_path ), "STUB_SEAT_HOME" : str( tmp_path / "seat" ),
            "LUPIN_SEAT_KEPT_DIR" : str( tmp_path / "kept" ), "LUPIN_VM_BUNDLE" : str( tmp_path / "lupin-wip.bundle" ),
            "LUPIN_SEAT_SHARED_DATA" : str( tmp_path / "browsers" / "shared" ), "LUPIN_VM_ROOT" : str( tmp_path / "browsers" / "live" ), "STUB_ACL_LOG" : str( tmp_path / "acl.log" ) }

    def run( **extra ):
        return subprocess.run( [ "bash", str( LOCKOUT ) ], capture_output=True, text=True, env={ **env, **extra }, timeout=60 )

    run.tmp = tmp_path
    return run


def others( path ):
    """Return the permission bits an account outside the owner and group has."""
    return stat.S_IMODE( path.stat().st_mode ) & stat.S_IRWXO


def test_everything_the_account_does_not_need_is_closed_and_what_it_needs_is_not( vm ):
    done = vm()
    assert done.returncode == 0 and "SEAT_LOCKED_OUT" in done.stdout, done.stderr
    assert [ name for name in CLOSED if others( vm.tmp / name ) ] == []
    assert [ name for name in OPEN if not others( vm.tmp / name ) ] == []


def test_the_compiler_folder_an_earlier_lockout_closed_is_opened_again( vm ):
    packages = vm.tmp / "lupin/node_modules"
    packages.mkdir( mode=0o750 )
    packages.chmod( 0o750 )
    assert vm().returncode == 0 and others( packages ) == stat.S_IROTH | stat.S_IXOTH


def test_only_the_compiler_is_left_of_the_packages_and_jscpd_is_not_reachable( vm ):
    packages = vm.tmp / "lupin/node_modules"
    for name in ( "typescript/lib", "jscpd/bin", "@jscpd/core", ".bin" ): ( packages / name ).mkdir( parents=True )
    ( packages / ".package-lock.json" ).write_text( "x" )
    for path in ( packages, *packages.rglob( "*" ) ): path.chmod( 0o755 )
    assert vm().returncode == 0
    assert [ name for name in ( "jscpd", "@jscpd", ".bin", ".package-lock.json" ) if others( packages / name ) ] == []
    assert others( packages ) == others( packages / "typescript" ) == others( packages / "typescript/lib" ) == 5


def test_the_folders_the_harness_has_not_made_yet_are_made_closed_and_owned_like_the_checkout( vm ):
    assert not ( vm.tmp / "runs" ).exists() and vm().returncode == 0
    for name in ( "runs", "status", "token-watch" ):
        assert others( vm.tmp / name ) == 0 and ( vm.tmp / name ).stat().st_uid == ( vm.tmp / "lupin" ).stat().st_uid


@pytest.mark.parametrize( "name, names", [ ( "SEAT_MAY_ENTER", wrapper.SEAT_MAY_ENTER ), ( "IN_CHECKOUT", wrapper.IN_CHECKOUT ), ( "IN_PACKAGES", wrapper.IN_PACKAGES ) ] )
def test_the_script_leaves_open_exactly_what_the_check_allows( name, names ):
    assert f'{name}="{" ".join( names )}"\n' in LOCKOUT.read_text()


def test_earlier_runs_and_the_old_checkout_leave_the_seats_home_and_nothing_is_deleted( vm ):
    done = vm()
    assert "SEAT_MOVED 2 " in done.stdout, done.stderr
    moved = Path( done.stdout.split( "SEAT_MOVED 2 " )[ 1 ].split( "\n" )[ 0 ] )
    assert sorted( p.name for p in moved.iterdir() ) == [ "pilot-a", "rights-clone" ] and ( moved / "pilot-a" / "tree" ).is_dir()
    assert not ( vm.tmp / "seat/rights-clone" ).exists() and list( ( vm.tmp / "seat/runs" ).iterdir() ) == []
    assert others( vm.tmp / "kept" ) == 0
    again = vm()
    assert again.returncode == 0 and "SEAT_MOVED" not in again.stdout, again.stderr


@pytest.mark.parametrize( "breaks, extra, why", [
    ( None, { "STUB_UID" : "1000" }, "run this as root" ),
    ( None, { "STUB_SEAT_HOME" : "/no/such/home" }, "no home of" ),
    ( None, { "LUPIN_VM_EXPERIMENT_DIR" : "/no/such/folder" }, "no checkout at" ),
    ( "link", {}, "is a link" ),
] )
def test_it_refuses_and_says_why( vm, breaks, extra, why ):
    if breaks:
        ( vm.tmp / "seat/runs" ).rename( vm.tmp / "elsewhere" )
        ( vm.tmp / "seat/runs" ).symlink_to( vm.tmp / "elsewhere" )
    done = vm( **extra )
    assert done.returncode == 3 and why in done.stderr, done.stderr
    assert ( vm.tmp / "seat/rights-clone" ).is_dir()


@pytest.fixture
def seat( tmp_path ):
    """Lay out an experiment folder, a home and a bundle for the check."""
    base  = tmp_path / "experiment"
    paths = { "base" : base, "home" : tmp_path / "home", "checkout" : base / "lupin", "root" : base / "test-trees", "bundle" : tmp_path / "wip.bundle", "live" : tmp_path / "live" }
    for folder in ( paths[ "home" ], paths[ "checkout" ] / "src/lupin_mcp", paths[ "checkout" ] / ".venv", paths[ "root" ] ): folder.mkdir( parents=True )
    for name in wrapper.SEAT_MAY_ENTER: ( base / name ).mkdir( exist_ok=True )
    return paths


def answer( seat, run_id="run1" ):
    """Run the check and return ( what it wrote, its refusal )."""
    sink = io.BytesIO()
    try:
        wrapper.locked( seat[ "home" ], run_id, None, sink, checkout=seat[ "checkout" ], root=seat[ "root" ], bundle=seat[ "bundle" ], live=seat[ "live" ] )
    except wrapper.Refused as refusal:
        return sink.getvalue(), str( refusal )
    return sink.getvalue(), ""


def test_with_nothing_open_the_check_answers_locked( seat ):
    for name in ( "run1-1", "run1-23" ): ( seat[ "root" ] / name ).mkdir()
    ( seat[ "home" ] / "runs" / "run1" ).mkdir( parents=True )
    assert answer( seat ) == ( b"LOCKED\n", "" )


@pytest.mark.parametrize( "place, name", [
    ( "checkout", ".git/" ), ( "checkout", "src/lupin_app/static/" ), ( "checkout", "src/tests/" ), ( "checkout", "io/" ), ( "checkout", ".claude/" ), ( "checkout", "cloud-gpu.env" ), ( "base", "runs/" ), ( "base", "secrets/" ), ( "base", "mcp.json" ),
    ( "checkout", "src/docs/shot.webp" ), ( "bundle", "" ), ( "live", "" ), ( "home", "rights-clone/" ), ( "home", "runs/pilot-a/" ),
    ( "root", "old-1/" ), ( "root", "run10-1/" ), ( "root", "run1-x/" ),
] )
def test_each_thing_a_run_must_not_read_fails_the_check_by_name_until_it_is_closed( seat, place, name ):
    path = seat[ place ] / name.rstrip( "/" ) if name else seat[ place ]
    if name.endswith( "/" ): path.mkdir( parents=True )
    else:
        path.parent.mkdir( parents=True, exist_ok=True ); path.write_text( "x" )
    wrote, refusal = answer( seat )
    assert wrote == b"" and "read 1 path(s)" in refusal and str( path ) in refusal
    path.chmod( 0 )
    try:
        assert answer( seat ) == ( b"LOCKED\n", "" )
    finally:
        path.chmod( 0o755 )


def test_the_check_names_each_package_but_the_compiler( seat ):
    packages = seat[ "checkout" ] / "node_modules"
    for name in ( "typescript", "jscpd", ".bin" ): ( packages / name ).mkdir( parents=True )
    refusal = answer( seat )[ 1 ]
    assert "read 2 path(s)" in refusal and str( packages / "jscpd" ) in refusal and str( packages / ".bin" ) in refusal
    for name in ( "jscpd", ".bin" ): ( packages / name ).chmod( 0 )
    try:
        assert answer( seat ) == ( b"LOCKED\n", "" )
        packages.chmod( 0o111 )    # entered by name and not listed, so what is in it cannot be checked
        assert str( packages ) in answer( seat )[ 1 ]
    finally:
        for path in ( packages, packages / "jscpd", packages / ".bin" ): path.chmod( 0o755 )


def test_a_check_that_cannot_see_the_server_folder_proves_nothing( seat ):
    ( seat[ "checkout" ] / "src/lupin_mcp" ).rmdir()
    assert "proves nothing" in answer( seat )[ 1 ]


def test_the_refusal_counts_all_and_names_only_the_first_ten( seat ):
    for n in range( 12 ): ( seat[ "root" ] / f"old-{n:02d}" ).mkdir()
    refusal = answer( seat )[ 1 ]
    assert "read 12 path(s)" in refusal and "old-09" in refusal and "old-10" not in refusal


def test_the_verb_is_offered_with_one_argument():
    assert wrapper.VERBS[ "locked" ] == ( wrapper.locked, 1 )


def client( script ):
    """A client whose wrapper is the given program."""
    return seat_client.SeatClient( command=( sys.executable, "-I", "-c", script ) )


def test_the_client_accepts_only_the_locked_answer():
    client( "import sys; assert sys.argv[ 1: ] == [ 'locked', 'run1' ]; print( 'LOCKED' )" ).locked( "run1" )
    for script in ( "print( 'yes' )", "import sys; sys.exit( 2 )" ):
        with pytest.raises( err.HarnessError ) as caught:
            client( script ).locked( "run1" )
        assert caught.value.code == err.SEAT_WRAPPER


def test_the_shared_projects_data_folder_is_closed_to_the_seat_account_alone( vm ):
    assert vm().returncode == 0 and not ( vm.tmp / "acl.log" ).exists()      # no folder, nothing to close
    shared = vm.tmp / "browsers" / "shared"                                # a folder the script otherwise leaves alone
    shared.mkdir()
    shared.chmod( 0o755 )                                                  # whatever the umask
    assert vm().returncode == 0
    assert ( vm.tmp / "acl.log" ).read_text() == f"-n -m u:lupin-seat:--- {shared}\n"
    assert others( shared ) == 5                                  # the servers that write there keep their access
    done = vm( STUB_ACL_RC="1" )
    assert done.returncode != 0 and "SEAT_LOCKED_OUT" not in done.stdout


def test_the_live_checkout_is_closed_to_the_seat_account_alone( vm ):
    live = vm.tmp / "browsers" / "live"                                    # a folder the script otherwise leaves alone
    live.mkdir()
    live.chmod( 0o775 )
    assert vm().returncode == 0
    assert ( vm.tmp / "acl.log" ).read_text() == f"-n -m u:lupin-seat:--- {live}\n"
    assert stat.S_IMODE( live.stat().st_mode ) == 0o775          # the live server and every other account keep their access
    done = vm( STUB_ACL_RC="1" )
    assert done.returncode != 0 and "SEAT_LOCKED_OUT" not in done.stdout


def test_the_check_looks_at_the_live_checkout_the_script_closes():
    assert f'LIVE="${{LUPIN_VM_ROOT:-{wrapper.LIVE_CHECKOUT}}}"\n' in LOCKOUT.read_text()
    assert f"Undo: setfacl -x u:lupin-seat {wrapper.LIVE_CHECKOUT}\n" in LOCKOUT.read_text()


def test_a_narrowed_mask_is_not_widened( vm ):
    ( vm.tmp / "setfacl" ).unlink()                                        # the real program, on a temporary folder
    live = vm.tmp / "browsers" / "live"
    live.mkdir()
    for change in ( "u:daemon:rwx", "m::r-x" ): subprocess.run( [ "setfacl", "-m", change, str( live ) ], check=True )
    assert vm( LUPIN_SEAT_USER="nobody" ).returncode == 0
    listed = subprocess.run( [ "getfacl", "-p", str( live ) ], capture_output=True, text=True, check=True ).stdout.split()
    assert "user:nobody:---" in listed and "mask::r-x" in listed
