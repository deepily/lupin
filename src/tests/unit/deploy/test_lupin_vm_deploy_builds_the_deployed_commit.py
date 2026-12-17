"""
`lupin-vm.sh deploy` ships bundles built from the commit it deployed.

On 29 Nov a peer's landing moved HEAD in the middle of a promotion. push-dist stamped the bundles from the live
checkout. So the VM's preflight refused them, and the rollback failed the same way. The 18:00 run that day failed
earlier still, because cron could not find npm.

The script under test is the real one, in a scratch git checkout. gcloud and npm are stubs: no VM, no network.
"""
import os
import shutil
import subprocess
import tarfile
from pathlib import Path

import pytest

ROOT      = Path( os.environ.get( "LUPIN_ROOT", os.getcwd() ) )
VM_SCRIPT = ROOT / "src" / "scripts" / "lupin-vm.sh"
BUNDLES   = ( "multiplexer", "console", "doc-podcast", "explainer-preview" )
GIT_ENV   = { "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@example.com", "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@example.com" }

# Moves the checkout's HEAD as the code bundle is sent, as a peer's landing mid-run does, and keeps the dist archive.
GCLOUD = """#!/bin/bash
echo "$*" >> "$STUB/gcloud.log"
if [ -n "${MOVE_HEAD:-}" ] && [ ! -e "$STUB/moved" ] && [[ "$*" == *"compute scp"*"lupin-wip.bundle"* ]]; then
    touch "$STUB/moved"
    echo two > "$MOVE_HEAD/source.txt"
    git -C "$MOVE_HEAD" commit -q -am landed-mid-run
fi
for word in "$@"; do case "$word" in *lupin-dist-*.tar.gz) cp "$word" "$STUB/dist.tar.gz" ;; esac; done
exit 0
"""

# `npm run build`: writes each bundle from the source file of the tree it runs in. Fails the first $NPM_FAILS times.
NPM = """#!/bin/bash
echo "$* in $PWD" >> "$STUB/npm.log"
n="$( wc -l < "$STUB/npm.log" )"
if [ "$n" -le "${NPM_FAILS:-0}" ]; then echo "npm-stdout-attempt-$n"; echo "npm-stderr-attempt-$n" >&2; exit 1; fi
for b in multiplexer console doc-podcast explainer-preview; do
    mkdir -p "src/lupin_app/static/dist/$b"
    echo '{}' > "src/lupin_app/static/dist/$b/manifest.json"
    cp source.txt "src/lupin_app/static/dist/$b/built-from.txt"
done
"""


def git( folder, *args ):
    return subprocess.run( [ "git", *args ], cwd=folder, check=True, capture_output=True, text=True, env={ **os.environ, **GIT_ENV } ).stdout.strip()


def executable( path, text ):
    path.write_text( text )
    path.chmod( 0o755 )


@pytest.fixture
def box( tmp_path ):
    """A committed checkout holding the real lupin-vm.sh, with stub gcloud and npm."""
    repo, stub = tmp_path / "repo", tmp_path / "stub"
    ( repo / "src" / "scripts" ).mkdir( parents=True )
    stub.mkdir()
    shutil.copy( VM_SCRIPT, repo / "src" / "scripts" / "lupin-vm.sh" )
    ( repo / "src" / "scripts" / "check_bundle_freshness.py" ).write_text( "import sys\nsys.exit( 0 )\n" )
    ( repo / ".gitignore" ).write_text( "src/lupin_app/static/dist/\n.claude/\nnode_modules\n" )
    ( repo / "source.txt" ).write_text( "one\n" )
    git( repo, "init", "-q", "-b", "wip-x" )
    git( repo, "add", "." )
    git( repo, "commit", "-q", "-m", "one" )
    ( repo / "node_modules" ).mkdir()
    executable( stub / "gcloud", GCLOUD )
    executable( stub / "npm", NPM )
    env = { **GIT_ENV, "PATH": f"{stub}:/usr/bin:/bin", "HOME": str( tmp_path / "home" ), "STUB": str( stub ), "LUPIN_GCP_PROJECT_ID": "proj-x",
            "LUPIN_VM_DEV_EMAIL": "operator@example.com", "LUPIN_SKIP_PREFLIGHT": "1", "LUPIN_SKIP_PIP_SYNC": "1" }
    return repo, stub, env


def vm( box, *args, **extra ):
    repo, _, env = box
    return subprocess.run( [ "bash", str( repo / "src" / "scripts" / "lupin-vm.sh" ), *args ], capture_output=True, text=True, env={ **env, **extra } )


def shipped( stub, name ):
    with tarfile.open( stub / "dist.tar.gz" ) as archive:
        return archive.extractfile( name ).read().decode().strip()


def test_a_landing_in_the_middle_of_a_deploy_changes_neither_the_stamp_nor_the_bundles( box ):
    repo, stub, _ = box
    deployed = git( repo, "rev-parse", "HEAD" )
    done     = vm( box, "deploy", "wip-x", MOVE_HEAD=str( repo ) )
    assert git( repo, "rev-parse", "HEAD" ) != deployed, "the stub did not move HEAD, so this proves nothing"
    assert ( stub / "dist.tar.gz" ).exists(), done.stdout + done.stderr
    assert shipped( stub, ".dist-stamp" ) == deployed
    assert shipped( stub, "multiplexer/built-from.txt" ) == "one"
    assert "push-dist FAILED" not in done.stdout


def test_the_build_tree_is_removed_after_the_bundles_are_sent_and_when_the_build_fails( box ):
    repo, stub, _ = box
    sha = git( repo, "rev-parse", "HEAD" )
    for fails, code in ( ( 0, 0 ), ( 9, 1 ) ):
        ( stub / "npm.log" ).unlink( missing_ok=True )
        done = vm( box, "push-dist", sha, NPM_FAILS=str( fails ) )
        assert done.returncode == code, done.stdout + done.stderr
        assert "promote-build-" in ( stub / "npm.log" ).read_text(), "the build did not run in the detached tree"
        assert git( repo, "worktree", "list" ).count( "\n" ) == 0, "a build tree was left registered"
        assert not list( ( repo / ".claude" / "worktrees" ).glob( "*" ) )
        assert git( repo, "for-each-ref", "--format=%(refname)", "refs/heads" ) == "refs/heads/wip-x"


def test_a_sha_this_checkout_does_not_hold_is_refused_and_nothing_is_sent( box ):
    _, stub, _ = box
    done = vm( box, "push-dist", "f" * 40 )
    assert done.returncode == 1 and "not a commit" in done.stderr and "Nothing was sent" in done.stderr
    assert not ( stub / "gcloud.log" ).exists()


def test_a_dry_run_deploy_builds_nothing_and_names_the_commit_it_would_build( box ):
    repo, stub, _ = box
    done = vm( box, "--dry-run", "deploy", "wip-x" )
    assert done.returncode == 0, done.stdout + done.stderr
    assert f"would build the bundles from {git( repo, 'rev-parse', 'HEAD' )}" in done.stdout
    assert not ( stub / "npm.log" ).exists() and len( git( repo, "worktree", "list" ).splitlines() ) == 1


def test_a_build_that_fails_once_is_retried_and_the_bundles_are_sent( box ):
    repo, stub, _ = box
    done = vm( box, "push-dist", git( repo, "rev-parse", "HEAD" ), NPM_FAILS="1" )
    assert done.returncode == 0, done.stdout + done.stderr
    assert len( ( stub / "npm.log" ).read_text().splitlines() ) == 2
    assert "npm-stdout-attempt-1" in done.stdout and "npm-stderr-attempt-1" in done.stderr
    assert ( stub / "dist.tar.gz" ).exists()


def test_a_build_that_fails_twice_refuses_with_both_attempts_output_in_the_streams( box ):
    repo, stub, _ = box
    done = vm( box, "push-dist", git( repo, "rev-parse", "HEAD" ), NPM_FAILS="9" )
    assert done.returncode == 1 and "npm run build failed twice" in done.stderr and "Nothing was sent" in done.stderr
    assert len( ( stub / "npm.log" ).read_text().splitlines() ) == 2
    for part in ( "attempt-1", "attempt-2" ):
        assert f"npm-stdout-{part}" in done.stdout and f"npm-stderr-{part}" in done.stderr
    assert not ( stub / "dist.tar.gz" ).exists()


def test_npm_under_nvm_is_found_when_the_path_holds_none( box, tmp_path ):
    repo, stub, env = box
    assert shutil.which( "npm", path="/usr/bin:/bin" ) is None, "this host has a system npm, so the test cannot tell"
    for version in ( "v9.9.0", "v22.1.0" ):
        folder = tmp_path / "home" / ".nvm" / "versions" / "node" / version / "bin"
        folder.mkdir( parents=True )
        executable( folder / "npm", NPM.replace( 'echo "$* in $PWD"', f'echo "{version} $* in $PWD"' ) )
    ( stub / "npm" ).unlink()
    done = vm( box, "push-dist", git( repo, "rev-parse", "HEAD" ) )
    assert done.returncode == 0, done.stdout + done.stderr
    assert ( stub / "npm.log" ).read_text().startswith( "v22.1.0 run build" )


def test_removing_the_build_tree_leaves_another_prunable_worktree_registered( box, tmp_path ):
    repo, _, _ = box
    other = tmp_path / "someone-elses-tree"
    git( repo, "worktree", "add", "-q", "--detach", str( other ) )
    shutil.rmtree( other )
    done = vm( box, "push-dist", git( repo, "rev-parse", "HEAD" ) )
    assert done.returncode == 0, done.stdout + done.stderr
    assert "someone-elses-tree" in git( repo, "worktree", "list" )


def test_a_bundle_that_names_no_commit_stops_the_deploy_before_the_vm_is_touched( box ):
    repo, stub, env = box
    executable( stub / "git", '#!/bin/bash\ncase " $* " in *" bundle list-heads "*) exit 0 ;; esac\nexec /usr/bin/git "$@"\n' )
    done = vm( box, "deploy", "wip-x" )
    assert done.returncode == 1 and "could not read the bundled commit" in done.stderr, done.stdout + done.stderr
    assert "lupin-wip.bundle" not in ( stub / "gcloud.log" ).read_text() and not ( stub / "npm.log" ).exists()


def vm_commands( stub ):
    return ( stub / "gcloud.log" ).read_text()


def test_deploying_a_ref_outside_refs_heads_fetches_that_ref_and_checks_out_a_fixed_vm_branch( box ):
    repo, stub, _ = box
    git( repo, "update-ref", "refs/promote/test", "HEAD" )
    done = vm( box, "deploy", "refs/promote/test" )
    log  = vm_commands( stub )
    assert done.returncode == 0, done.stdout + done.stderr
    assert "fetch origin refs/promote/test " in log
    assert "checkout -B promote/test FETCH_HEAD" in log
    assert "checkout -B refs/" not in log
    assert shipped( stub, ".dist-stamp" ) == git( repo, "rev-parse", "HEAD" )
