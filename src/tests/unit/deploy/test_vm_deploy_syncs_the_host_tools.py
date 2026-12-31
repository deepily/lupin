"""
A deploy brings the VM host's tools to what the deployed commit asks for.

Two hand steps rolled promotions back or stopped a daily job.
The tool venv's claude-agent-sdk stayed behind the pin, and the host had no Node packages.
The deploy now does both, and the preflight names the Node install.

Every outside program is a stub on a search path built for the test. No ssh, no network, no real install.
"""
import os
import shutil
import subprocess

import pytest

import cosa.utils.util as cu

from tests.unit.deploy.test_preflight_vm_post_deploy_readings import SCRIPT as PREFLIGHT, venue  # noqa: F401 — venue is a fixture

ROOT      = cu.get_project_root()
SDK_SYNC  = f"{ROOT}/src/scripts/lib/sync-host-sdk-pin.sh"
NODE_SYNC = f"{ROOT}/src/scripts/lib/sync-host-node-modules.sh"
LIB       = f"{ROOT}/src/scripts/lib/preflight-vm-lib.sh"
TOOLS     = ( "bash", "sh", "env", "sed", "grep", "wc", "cat", "mktemp", "rm", "stat", "id", "mkdir", "chmod", "dirname", "ln", "tr", "head", "tail" )


def _stub( folder, name, body ):
    path = folder / name
    if path.is_symlink(): path.unlink()
    path.write_text( "#!/bin/bash\n" + body )
    path.chmod( 0o755 )


@pytest.fixture
def box( tmp_path ):
    """A search path holding only the shell tools, plus a home and a log the stubs write to."""
    bindir = tmp_path / "bin"; bindir.mkdir()
    for tool in TOOLS: os.symlink( shutil.which( tool ), bindir / tool )
    home = tmp_path / "home"; home.mkdir()
    return { "bin" : bindir, "home" : home, "log" : tmp_path / "calls.log", "tmp" : tmp_path }


def _run( box, *argv, **extra ):
    env  = { "PATH" : str( box[ "bin" ] ), "HOME" : str( box[ "home" ] ), "CALLS" : str( box[ "log" ] ), "TMPDIR" : str( box[ "tmp" ] ), **extra }
    done = subprocess.run( [ shutil.which( "bash" ), *argv ], capture_output=True, text=True, env=env, timeout=60 )
    return done, done.stdout + done.stderr


def _calls( box ):
    return box[ "log" ].read_text().splitlines() if box[ "log" ].exists() else []


# ---- the tool venv's SDK -----------------------------------------------------

def _venv( box, installed ):
    """A stand-in venv whose python reports `installed` and whose pip records what it installs."""
    venv  = box[ "home" ] / ".venv-lupin-mcp"; ( venv / "bin" ).mkdir( parents=True )
    state = box[ "tmp" ] / "sdk-version"; state.write_text( installed )
    _stub( venv / "bin", "python", f'''if [ "$1" = "-c" ]; then cat "{state}"; exit 0; fi
echo "pip $*" >> "$CALLS"
[ "${{PIP_FAILS:-0}}" = "1" ] && exit 1
[ "${{PIP_NOOP:-0}}" = "1" ] && exit 0
for a in "$@"; do case "$a" in claude-agent-sdk==*) printf %s "${{a#*==}}" > "{state}" ;; esac; done
''' )
    return state


def _pyproject( box, line='    "claude-agent-sdk==0.2.190",' ):
    path = box[ "tmp" ] / "pyproject.toml"; path.write_text( f"dependencies = [\n{line}\n]\n" )
    return str( path )


def test_a_venv_at_the_pin_installs_nothing( box ):
    _venv( box, "0.2.190" )
    done, out = _run( box, SDK_SYNC, _pyproject( box ) )
    assert done.returncode == 0, out
    assert _calls( box ) == []


def test_a_venv_behind_the_pin_is_brought_to_it_with_pip( box ):
    state     = _venv( box, "0.2.177" )
    done, out = _run( box, SDK_SYNC, _pyproject( box ) )
    assert done.returncode == 0, out
    assert state.read_text() == "0.2.190"
    assert _calls( box ) == [ "pip -m pip install --quiet claude-agent-sdk==0.2.190" ]


def test_uv_is_used_when_the_users_local_bin_holds_it( box ):
    state = _venv( box, "0.2.177" )
    local = box[ "home" ] / ".local" / "bin"; local.mkdir( parents=True )
    _stub( local, "uv", f'echo "uv $*" >> "$CALLS"; printf %s 0.2.190 > "{state}"\n' )
    done, out = _run( box, SDK_SYNC, _pyproject( box ) )
    assert done.returncode == 0, out
    assert _calls( box ) == [ f"uv pip install --python {box[ 'home' ]}/.venv-lupin-mcp/bin/python claude-agent-sdk==0.2.190" ]


@pytest.mark.parametrize( "switch", [ "PIP_FAILS", "PIP_NOOP" ] )
def test_an_install_that_does_not_reach_the_pin_is_a_failure( box, switch ):
    _venv( box, "0.2.177" )
    done, out = _run( box, SDK_SYNC, _pyproject( box ), **{ switch : "1" } )
    assert done.returncode == 1, out
    assert "is still '0.2.177', not 0.2.190" in out


def test_a_pyproject_with_no_pin_changes_nothing( box ):
    _venv( box, "0.2.177" )
    done, out = _run( box, SDK_SYNC, _pyproject( box, '    "fastapi",' ) )
    assert done.returncode == 2, out
    assert _calls( box ) == []


def test_a_host_with_no_tool_venv_says_so_and_creates_none( box ):
    done, out = _run( box, SDK_SYNC, _pyproject( box ) )
    assert done.returncode == 3, out
    assert "install-voice" in out
    assert not ( box[ "home" ] / ".venv-lupin-mcp" ).exists()


# ---- the checkout's Node packages --------------------------------------------

def _node( box, version="v22.23.5", npm_body=None ):
    _stub( box[ "bin" ], "node", f'echo {version}\n' )
    _stub( box[ "bin" ], "npm", npm_body or '''echo "npm $* HOME=$HOME cwd=$PWD" >> "$CALLS"
mkdir -p node_modules/.bin; printf '#!/bin/bash\\necho jscpd 5.3.3\\n' > node_modules/.bin/jscpd; chmod 755 node_modules/.bin/jscpd
''' )


def _checkout( box ):
    path = box[ "tmp" ] / "checkout"; path.mkdir()
    return path


def test_the_owner_of_the_checkout_runs_npm_ci_in_it( box ):
    _node( box ); tree = _checkout( box )
    done, out = _run( box, NODE_SYNC, str( tree ) )
    assert done.returncode == 0, out
    ( call, ) = _calls( box )
    assert call.startswith( "npm ci --ignore-scripts --no-audit --no-fund HOME=" ) and call.endswith( f"cwd={tree}" )
    assert f"HOME={box[ 'home' ]}" not in call, "npm's cache must not land in the deploying user's home"
    assert list( box[ "tmp" ].glob( "npm-home.*" ) ) == []


def test_a_checkout_owned_by_another_uid_is_installed_as_that_uid( box ):
    _node( box ); tree = _checkout( box )
    _stub( box[ "bin" ], "stat", 'echo 4321:998\n' )
    _stub( box[ "bin" ], "sudo", '''echo "sudo $*" >> "$CALLS"
if [ "$1" = "setpriv" ]; then while [ "$1" != "env" ]; do shift; done; exec "$@"; fi
[ "$1" = "chown" ] && exit 0
exec "$@"
''' )
    done, out = _run( box, NODE_SYNC, str( tree ) )
    assert done.returncode == 0, out
    calls = _calls( box )
    assert any( c.startswith( "sudo chown 4321:998 " ) for c in calls ), calls
    assert any( c.startswith( "sudo setpriv --reuid=4321 --regid=998 --clear-groups env HOME=" ) and " npm ci " in c for c in calls ), calls


def test_a_host_with_no_node_is_told_how_to_install_it( box ):
    done, out = _run( box, NODE_SYNC, str( _checkout( box ) ) )
    assert done.returncode == 3, out
    assert "deb.nodesource.com/node_22.x" in out and "apt-get install -y nodejs" in out


def test_a_failed_npm_ci_is_a_failure( box ):
    _node( box, npm_body="exit 1\n" )
    done, out = _run( box, NODE_SYNC, str( _checkout( box ) ) )
    assert done.returncode == 1, out
    assert "npm ci failed" in out


def test_an_install_that_leaves_no_jscpd_is_a_failure( box ):
    _node( box, npm_body="exit 0\n" )
    done, out = _run( box, NODE_SYNC, str( _checkout( box ) ) )
    assert done.returncode == 1, out
    assert "jscpd" in out


# ---- the preflight's reading of Node ------------------------------------------

def _status( box, tree ):
    done, out = _run( box, "-c", f'. "{LIB}"; pfv_node_status "{tree}"' )
    return done.returncode, done.stdout


def test_the_node_reading_tells_missing_old_unfilled_and_ready_apart( box ):
    tree = _checkout( box )
    assert _status( box, tree ) == ( 1, "MISSING" )
    _node( box, version="v12.22.9" )
    assert _status( box, tree ) == ( 2, "OLD:v12.22.9" )
    _node( box )
    assert _status( box, tree ) == ( 3, "UNFILLED:v22.23.5" )
    ( tree / "node_modules" / ".bin" ).mkdir( parents=True )
    _stub( tree / "node_modules" / ".bin", "jscpd", "exit 0\n" )
    assert _status( box, tree ) == ( 0, "OK:v22.23.5" )


@pytest.mark.parametrize( "version, words", [ ( None, "Node is not installed" ), ( "v12.22.9", "Node v12.22.9 is too old" ) ] )
def test_the_preflight_warns_and_names_the_node_install( venue, version, words ):
    bindir = venue[ "tmp" ] / "node-bin"; bindir.mkdir()
    path   = [ d for d in venue[ "env" ][ "PATH" ].split( os.pathsep ) if not os.path.exists( os.path.join( d, "node" ) ) ]
    if version is not None:
        _stub( bindir, "node", f"echo {version}\n" ); _stub( bindir, "npm", "exit 0\n" )
    env  = { **venue[ "env" ], "PATH" : os.pathsep.join( [ str( bindir ), *path ] ) }
    done = subprocess.run( [ "bash", PREFLIGHT, "--phase", "post" ], capture_output=True, text=True, env=env, timeout=300 )
    out  = done.stdout + done.stderr
    ( line, ) = [ l for l in out.splitlines() if words in l ]
    assert "WARN" in line, line
    assert "deb.nodesource.com/node_22.x" in out


# ---- the deploy runs both before its post check -------------------------------

def test_the_deploy_syncs_the_sdk_and_the_node_packages_before_the_post_preflight( box ):
    _stub( box[ "bin" ], "gcloud", 'echo "$*" >> "$CALLS"\n' )
    env  = { "PATH" : f"{box[ 'bin' ]}:{os.environ[ 'PATH' ]}", "CALLS" : str( box[ "log" ] ), "HOME" : str( box[ "home" ] ),
             "LUPIN_GCP_PROJECT_ID" : "a-real-looking-project", "LUPIN_VM_DEV_EMAIL" : "operator@example.com" }
    done = subprocess.run( [ "bash", f"{ROOT}/src/scripts/lupin-vm.sh", "--dry-run", "deploy" ], capture_output=True, text=True, env=env, timeout=120 )
    text = done.stdout + done.stderr
    assert done.returncode == 0, text
    post = text.index( "preflight-vm.sh --phase post" )
    assert 0 <= text.find( "bash src/scripts/lib/sync-host-sdk-pin.sh pyproject.toml ||" ) < post
    assert 0 <= text.find( "bash src/scripts/lib/sync-host-node-modules.sh /mnt/lupin-data/lupin ||" ) < post
