"""
Tests for the install-refresh-cron verb and the deploy sync step in lupin-vm.sh.

All runs are --dry-run, so no gcloud is called: the verb prints the exact command it would send.
"""
import os
import subprocess
from pathlib import Path

SCRIPT = Path( os.environ.get( "LUPIN_ROOT", os.getcwd() ) ) / "src" / "scripts" / "lupin-vm.sh"


def vm( *args, env=None ):
    base = { "PATH": os.environ[ "PATH" ], "HOME": "/nonexistent", "LUPIN_GCP_PROJECT_ID": "proj-x", "LUPIN_VM_DEV_EMAIL": "operator@example.com" }
    return subprocess.run( [ "bash", str( SCRIPT ), "--dry-run", *args ], capture_output=True, text=True, env={ **base, **( env or {} ) } )


def test_the_vm_install_sets_all_three_variables_from_the_known_vm_paths_and_not_from_the_callers_shell():
    done = vm( "install-refresh-cron", "vm", env={ "DEEPILY_DATA_DIR": "/dev/box", "PLANNING_IS_PROMPTING_ROOT": "/dev/pip" } )
    assert done.returncode == 0
    assert "export LUPIN_ROOT='/mnt/lupin-data/lupin' DEEPILY_DATA_DIR='/mnt/lupin-data/projects-data' PLANNING_IS_PROMPTING_ROOT='/mnt/lupin-data/planning-is-prompting'" in done.stderr + done.stdout
    assert "/dev/box" not in done.stdout + done.stderr
    text = done.stdout + done.stderr
    assert "lupin_mcp.cron_generate --only vector-refresh-lupin --install" in text and "reuse-vector-refresh.sh --status" in text
    assert "reuse-vector-refresh.sh --install" not in text and ".venv-lupin-mcp/bin/python" in text


def test_the_install_warns_when_the_test_login_file_is_missing_and_names_the_verb_that_writes_it():
    out = vm( "install-refresh-cron", "vm" )
    assert "push-test-mock-login vm" in out.stdout + out.stderr


def test_local_carries_the_callers_two_variables_and_the_checkout_it_runs_from():
    done = vm( "install-refresh-cron", env={ "DEEPILY_DATA_DIR": "/d", "PLANNING_IS_PROMPTING_ROOT": "/p" } )
    text = done.stdout + done.stderr
    assert done.returncode == 0 and f"DEEPILY_DATA_DIR='/d' PLANNING_IS_PROMPTING_ROOT='/p'" in text
    assert f"LUPIN_ROOT='{SCRIPT.parent.parent.parent}'" in text and "push-test-mock-login local" in text


def test_local_refuses_naming_the_missing_variable():
    one = vm( "install-refresh-cron", "local", env={ "PLANNING_IS_PROMPTING_ROOT": "/p" } )
    assert one.returncode == 1 and "needs DEEPILY_DATA_DIR" in one.stderr
    two = vm( "install-refresh-cron", "local", env={ "DEEPILY_DATA_DIR": "/d" } )
    assert two.returncode == 1 and "needs PLANNING_IS_PROMPTING_ROOT" in two.stderr


def test_the_vm_install_creates_the_handoff_folder_for_both_users_before_installing():
    text = vm( "install-refresh-cron", "vm" ).stderr + vm( "install-refresh-cron", "vm" ).stdout
    create = 'sudo install -d -m 2775 -o 1001 -g "$( id -g )" "/mnt/lupin-data/lupin/$HANDOFF"'
    assert create in text and "reuse candidate purpose handoff subdir" in text
    assert text.index( create ) < text.index( "cron_generate --only vector-refresh-lupin --install" )


def _backup_step():
    lines = vm( "install-refresh-cron", "vm" ).stdout.splitlines()
    start = next( i for i, l in enumerate( lines ) if l.strip().startswith( "BDIR=" ) )
    end   = next( i for i, l in enumerate( lines ) if i > start and l.strip().startswith( "for BPART" ) )
    return "\n".join( l.strip() for l in lines[ start : end + 1 ] )


def test_the_vm_install_creates_the_crontab_backup_folders_before_cron_generate_installs():
    text = vm( "install-refresh-cron", "vm" ).stdout
    assert "cron_generate --backup-dir" in text and "cron-generate" not in _backup_step()
    assert text.index( "cron_generate --backup-dir" ) < text.index( "sudo install -d -m 2775 -o 1001", text.index( "BPARTS" ) ) < text.index( "cron_generate --only vector-refresh-lupin --install" )


def test_the_backup_step_creates_each_level_below_io_group_writable_and_setgid( tmp_path ):
    # Run the printed step with sudo stubbed and a fake interpreter that answers like cron_generate --backup-dir.
    ( tmp_path / "bin" ).mkdir()
    ( tmp_path / "bin" / "sudo" ).write_text( '#!/bin/bash\necho "SUDO $*"\n' )
    ( tmp_path / "bin" / "sudo" ).chmod( 0o755 )
    fake = tmp_path / "py"
    fake.write_text( '#!/bin/bash\necho io/jobs/crontab-backups\n' )
    fake.chmod( 0o755 )
    script = f'LUPIN_ROOT=/x; CGPY={fake}\n' + _backup_step()
    done = subprocess.run( [ "bash", "-ec", script ], capture_output=True, text=True, env={ "PATH": f"{tmp_path / 'bin'}:{os.environ[ 'PATH' ]}" } )
    paths = [ l.rsplit( " ", 1 )[ 1 ] for l in done.stdout.splitlines() ]
    assert done.returncode == 0 and paths == [ "/mnt/lupin-data/lupin/io/jobs", "/mnt/lupin-data/lupin/io/jobs/crontab-backups" ]
    assert all( l.startswith( "SUDO install -d -m 2775 -o 1001 -g " ) for l in done.stdout.splitlines() )
    empty = tmp_path / "py2"
    empty.write_text( "#!/bin/bash\n:\n" )
    empty.chmod( 0o755 )
    bad = subprocess.run( [ "bash", "-ec", script.replace( str( fake ), str( empty ) ) ], capture_output=True, text=True, env={ "PATH": f"{tmp_path / 'bin'}:{os.environ[ 'PATH' ]}" } )
    assert bad.returncode == 1 and "printed nothing" in bad.stdout and "SUDO" not in bad.stdout


def test_the_local_install_creates_no_backup_folders():
    done = vm( "install-refresh-cron", "local", env={ "DEEPILY_DATA_DIR": "/d", "PLANNING_IS_PROMPTING_ROOT": "/p" } )
    assert "BPARTS" not in done.stdout + done.stderr


def test_the_handoff_step_reads_the_real_ini_key_and_refuses_when_it_is_absent( tmp_path ):
    # Run the printed lines in a scratch checkout with sudo stubbed, once with the key and once without.
    printed = vm( "install-refresh-cron", "vm" ).stdout
    lines   = [ l.strip() for l in printed.splitlines() if "HANDOFF" in l ]
    assert len( lines ) == 3
    script  = "\n".join( lines )
    ( tmp_path / "bin" ).mkdir()
    ( tmp_path / "bin" / "sudo" ).write_text( '#!/bin/bash\necho "SUDO $*"\n' )
    ( tmp_path / "bin" / "sudo" ).chmod( 0o755 )
    ( tmp_path / "src" / "conf" ).mkdir( parents=True )
    env = { "PATH": f"{tmp_path / 'bin'}:{os.environ[ 'PATH' ]}" }
    ( tmp_path / "src" / "conf" / "lupin-app.ini" ).write_text( "reuse candidate purpose handoff subdir          = io/reuse-candidate-purpose\n" )
    ok = subprocess.run( [ "bash", "-c", script ], cwd=tmp_path, capture_output=True, text=True, env=env )
    assert ok.returncode == 0 and "-o 1001" in ok.stdout and "/mnt/lupin-data/lupin/io/reuse-candidate-purpose" in ok.stdout
    ( tmp_path / "src" / "conf" / "lupin-app.ini" ).write_text( "other = 1\n" )
    bad = subprocess.run( [ "bash", "-c", script ], cwd=tmp_path, capture_output=True, text=True, env=env )
    assert bad.returncode == 1 and "has no reuse candidate purpose handoff subdir" in bad.stdout and "SUDO" not in bad.stdout


def _numpy_step():
    printed = vm( "install-refresh-cron", "vm" ).stdout
    lines   = printed.splitlines()
    start   = next( i for i, l in enumerate( lines ) if l.strip().startswith( "VENVPY=" ) )
    end     = next( i for i, l in enumerate( lines ) if i > start and l.strip() == "fi" )
    return start, "\n".join( l.strip() for l in lines[ start : end + 1 ] )


def _run_numpy_step( tmp_path, with_numpy, with_uv, with_scipy=True ):
    """Run the printed numpy step against fake pythons; return the log of what it called.

    The fake python's -c fails when the code it is given names a package it lacks. So a check that
    imports only one package cannot see the other missing.
    """
    home, log = tmp_path / "home", tmp_path / "log"
    ( home / ".venv-lupin-mcp" / "bin" ).mkdir( parents=True )
    ( home / ".local" / "bin" ).mkdir( parents=True )
    py = home / ".venv-lupin-mcp" / "bin" / "python"
    lacks = [ name for name, present in ( ( "numpy", with_numpy ), ( "scipy", with_scipy ) ) if not present ]
    tests = "".join( f'case "$2" in *{name}*) exit 1;; esac; ' for name in lacks )
    py.write_text( f'#!/bin/bash\nif [ "$1" = "-c" ]; then {tests}exit 0; fi\necho "PY $*" >> {log}\n' )
    py.chmod( 0o755 )
    if with_uv:
        uv = home / ".local" / "bin" / "uv"
        uv.write_text( f'#!/bin/bash\necho "UV $*" >> {log}\n' )
        uv.chmod( 0o755 )
    done = subprocess.run( [ "bash", "-ec", _numpy_step()[ 1 ] ], capture_output=True, text=True, env={ "HOME": str( home ), "PATH": "/usr/bin:/bin" } )
    return done, ( log.read_text() if log.exists() else "" )


def test_the_vm_install_puts_numpy_in_the_venv_before_installing_the_cron_lines():
    text = vm( "install-refresh-cron", "vm" ).stdout
    assert text.index( "requirements-reuse-vector-refresh.txt" ) < text.index( "cron_generate --only vector-refresh-lupin --install" )


def test_the_numpy_step_uses_uv_with_the_pinned_file_when_the_venv_lacks_numpy( tmp_path ):
    done, log = _run_numpy_step( tmp_path, with_numpy=False, with_uv=True )
    assert done.returncode == 0 and "UV pip install --python" in log and "/mnt/lupin-data/lupin/src/scripts/requirements-reuse-vector-refresh.txt" in log
    assert "PY -m" not in log


def test_the_numpy_step_falls_back_to_ensurepip_and_pip_when_there_is_no_uv( tmp_path ):
    done, log = _run_numpy_step( tmp_path, with_numpy=False, with_uv=False )
    assert done.returncode == 0 and "PY -m ensurepip --upgrade" in log and "PY -m pip install -r /mnt/lupin-data/lupin/src/scripts/requirements-reuse-vector-refresh.txt" in log


def test_the_step_installs_the_pinned_file_when_only_scipy_is_missing( tmp_path ):
    done, log = _run_numpy_step( tmp_path, with_numpy=True, with_uv=True, with_scipy=False )
    assert done.returncode == 0 and "UV pip install --python" in log and "requirements-reuse-vector-refresh.txt" in log


def test_the_numpy_step_does_nothing_when_numpy_is_already_importable( tmp_path ):
    done, log = _run_numpy_step( tmp_path, with_numpy=True, with_uv=True )
    assert done.returncode == 0 and log == ""


def test_the_numpy_step_skips_a_host_with_no_venv( tmp_path ):
    home = tmp_path / "home"; home.mkdir()
    done = subprocess.run( [ "bash", "-ec", _numpy_step()[ 1 ] ], capture_output=True, text=True, env={ "HOME": str( home ), "PATH": "/usr/bin:/bin" } )
    assert done.returncode == 0 and done.stdout == ""


def test_the_pinned_requirements_file_names_numpy_and_scipy():
    req = SCRIPT.parent / "requirements-reuse-vector-refresh.txt"
    assert [ l for l in req.read_text().splitlines() if l and not l.startswith( "#" ) ] == [ "numpy>=2.0,<3", "scipy>=1.15,<2" ]


def test_the_pinned_scipy_range_admits_the_docker_images_scipy():
    from packaging.specifiers import SpecifierSet
    image = [ l.split( "==" )[ 1 ] for l in ( SCRIPT.parent.parent / "cosa" / "requirements.txt" ).read_text().splitlines() if l.startswith( "scipy==" ) ]
    req   = SCRIPT.parent / "requirements-reuse-vector-refresh.txt"
    pin   = [ l[ len( "scipy" ): ] for l in req.read_text().splitlines() if l.startswith( "scipy" ) ]
    assert len( image ) == 1 and len( pin ) == 1, "one scipy line in each file"
    assert SpecifierSet( pin[ 0 ] ).contains( image[ 0 ] ), f"the image's scipy {image[ 0 ]} is outside the VM range {pin[ 0 ]}"


def test_the_local_install_has_no_numpy_step():
    done = vm( "install-refresh-cron", "local", env={ "DEEPILY_DATA_DIR": "/d", "PLANNING_IS_PROMPTING_ROOT": "/p" } )
    assert "VENVPY" not in done.stdout + done.stderr


def test_the_local_install_does_not_touch_the_handoff_folder():
    done = vm( "install-refresh-cron", "local", env={ "DEEPILY_DATA_DIR": "/d", "PLANNING_IS_PROMPTING_ROOT": "/p" } )
    assert "sudo install" not in done.stdout + done.stderr


def test_a_host_other_than_local_or_vm_is_refused():
    done = vm( "install-refresh-cron", "mars" )
    assert done.returncode == 1 and "takes local or vm, not 'mars'" in done.stderr


def test_the_usage_lists_the_verb():
    assert "install-refresh-cron [local|vm]" in vm( "help" ).stdout + vm( "help" ).stderr


# ── deploy refreshes the sibling planning-is-prompting copy ──


def pip_repo( tmp_path ):
    repo = tmp_path / "pip"
    repo.mkdir()
    subprocess.run( [ "git", "init", "-q", str( repo ) ], check=True )
    subprocess.run( [ "git", "-C", str( repo ), "-c", "user.email=a@b", "-c", "user.name=t", "commit", "-q", "--allow-empty", "-m", "x" ], check=True )
    return repo


def deploy( env ):
    # LUPIN_SKIP_PREFLIGHT keeps the dry run off the VM; the bundle step is a dry run too.
    return vm( "deploy", env={ "LUPIN_SKIP_PREFLIGHT": "1", **env } )


def test_deploy_pushes_the_local_planning_is_prompting_to_the_vms_sibling_path( tmp_path ):
    repo = pip_repo( tmp_path )
    done = deploy( { "PLANNING_IS_PROMPTING_ROOT": str( repo ) } )
    text = done.stdout + done.stderr
    assert f"archiving {repo} @ HEAD -> planning-is-prompting.tar.gz" in text
    assert "refreshing the VM's planning-is-prompting" in text


def test_deploy_warns_loudly_when_there_is_no_local_checkout_to_push( tmp_path ):
    done = deploy( { "PLANNING_IS_PROMPTING_ROOT": str( tmp_path ) } )
    assert "was NOT refreshed" in done.stdout + done.stderr
    assert "archiving" not in done.stdout + done.stderr
    # An unset root is no longer a warning: the deploy looks beside the main lupin checkout (test_lupin_vm_resolve_pip_root.py).


def test_deploy_skips_the_refresh_on_request( tmp_path ):
    done = deploy( { "PLANNING_IS_PROMPTING_ROOT": str( pip_repo( tmp_path ) ), "LUPIN_SKIP_PIP_SYNC": "1" } )
    assert "planning-is-prompting sync SKIPPED" in done.stdout + done.stderr and "archiving" not in done.stdout + done.stderr


def real_deploy( tmp_path, pip_push_fails, **extra_env ):
    """
    Run a real deploy in a scratch repo, with a gcloud stub that answers success.

    Ensures:
        - with pip_push_fails, the stub fails every call that names the planning-is-prompting archive
        - returns ( the finished process, its stdout and stderr together, the stub's call log )
    """
    repo = tmp_path / "lupin"
    ( repo / "src" / "scripts" ).mkdir( parents=True )
    ( repo / "src" / "scripts" / "lupin-vm.sh" ).write_text( SCRIPT.read_text() )
    git = [ "git", "-C", str( repo ), "-c", "user.email=a@b", "-c", "user.name=t" ]
    subprocess.run( [ "git", "init", "-q", "-b", "main", str( repo ) ], check=True )
    subprocess.run( [ *git, "add", "." ], check=True )
    subprocess.run( [ *git, "commit", "-q", "-m", "x" ], check=True )
    bindir, calls = tmp_path / "bin", tmp_path / "calls.log"
    bindir.mkdir()
    fail = 'case "$*" in *planning-is-prompting.tar.gz*) exit 1;; esac\n' if pip_push_fails else ""
    ( bindir / "gcloud" ).write_text( '#!/bin/bash\necho "$*" >> "$STUB_CALLS"\n' + fail + 'exit 0\n' )
    ( bindir / "gcloud" ).chmod( 0o755 )
    env = { "PATH": f"{bindir}:{os.environ[ 'PATH' ]}", "HOME": str( tmp_path ), "LUPIN_GCP_PROJECT_ID": "proj-x", "LUPIN_VM_DEV_EMAIL": "operator@example.com", "LUPIN_SKIP_PREFLIGHT": "1",
            "PLANNING_IS_PROMPTING_ROOT": str( pip_repo( tmp_path ) ), "STUB_CALLS": str( calls ), **extra_env }
    done = subprocess.run( [ "bash", str( repo / "src" / "scripts" / "lupin-vm.sh" ), "deploy", "main" ], capture_output=True, text=True, env=env )
    return done, done.stdout + done.stderr, calls


def test_a_failed_planning_is_prompting_sync_restarts_the_servers_then_fails_the_deploy( tmp_path ):
    done, text, calls = real_deploy( tmp_path, pip_push_fails=True )
    assert "FAILED: the planning-is-prompting refresh" in text
    assert "restarting :7999 rest" in text and "docker compose" in calls.read_text(), "the restart still runs"
    assert "WARN: push-dist FAILED" in text, "the later steps still run"
    assert "DEPLOY FINISHED WITH FAILURES: the planning-is-prompting refresh (step 1b)" in text
    assert done.returncode == 6, "6 is used by no other path of lupin-vm.sh"


def test_a_deploy_whose_planning_is_prompting_sync_succeeds_exits_zero( tmp_path ):
    """The control: push-dist fails here too but stays a warning, so the deploy exits 0."""
    done, text, calls = real_deploy( tmp_path, pip_push_fails=False )
    assert "FAILED: the planning-is-prompting refresh" not in text and "FINISHED WITH FAILURES" not in text
    assert "WARN: push-dist FAILED" in text
    assert done.returncode == 0, text[ -2000: ]


def test_a_skipped_planning_is_prompting_sync_is_not_a_failure( tmp_path ):
    done, text, calls = real_deploy( tmp_path, pip_push_fails=True, LUPIN_SKIP_PIP_SYNC="1" )
    assert "planning-is-prompting sync SKIPPED" in text and "FINISHED WITH FAILURES" not in text
    assert done.returncode == 0, text[ -2000: ]


def test_the_vm_installer_lets_cron_job_sh_pick_the_interpreter():
    # 2026-12-30: the VM's checkout had a .venv without requests, and picking it because it was executable stopped the install
    text = SCRIPT.read_text( encoding="utf-8" )
    step = text[ text.index( "    install-refresh-cron)" ) : text.index( "    kernel-settings-check)" ) ]
    assert step.count( "CGPY=" ) == 1 and 'CGPY=\\"\\$( src/scripts/cron-job.sh --which-python )\\"' in step
    assert step.index( "cd '$IR_ROOT'" ) < step.index( "CGPY=" ) < step.index( "\n$IR_BACKUP\n" )
