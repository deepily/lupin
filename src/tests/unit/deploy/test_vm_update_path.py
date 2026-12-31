"""
Tests for the VM server-update path: secrets check, cron check, overlay checks, deploy.

Nothing here touches a VM, Secret Manager or a crontab. Stand-ins for gcloud, docker, curl, sudo and crontab sit on the path.
The lib functions run in a bash subprocess. Venue: :7999 (unit).
"""
import os
import shutil
import stat
import subprocess

import pytest

import cosa.utils.util as cu

ROOT   = cu.get_project_root()
VMSH   = f"{ROOT}/src/scripts/lupin-vm.sh"
LIB    = f"{ROOT}/src/scripts/lib/preflight-vm-lib.sh"
PREFLT = f"{ROOT}/src/scripts/preflight-vm.sh"

SECRET_NAMES = [ "lupin-db-password", "lupin-db-test-password", "lupin-notification-api-key",
                 "lupin-test-mock-jobs-email", "lupin-test-mock-jobs-password" ]

CRON_LINE = "47 10 * * * /mnt/lupin-data/lupin/src/scripts/cron-job.sh vector-refresh-lupin cron >> /mnt/x/refresh.log 2>&1 # reuse-vector-refresh-lupin"
BOOT_LINE = "@reboot sleep 240 && /mnt/lupin-data/lupin/src/scripts/cron-job.sh vector-refresh-lupin boot >> /mnt/x/refresh.log 2>&1 # reuse-vector-refresh-lupin"


def _lib( call, **env ):
    """Run one lib call; returns ( stdout, returncode )."""
    done = subprocess.run( [ "bash", "-c", f'source "$LIB"; {call}' ], env={ **os.environ, "LIB": LIB, **env }, capture_output=True, text=True, timeout=30 )
    return done.stdout, done.returncode


def _exe( path, text ):
    path.write_text( text ); path.chmod( path.stat().st_mode | stat.S_IEXEC )


# ── lib: pfv_cron_status ─────────────────────────────────────────────────────

@pytest.mark.parametrize( "text,want,rc", [
    ( CRON_LINE,                                   "PRESENT", 0 ),
    ( f"MAILTO=x\n{BOOT_LINE}\n{CRON_LINE}\n",     "PRESENT", 0 ),
    ( "",                                          "ABSENT",  1 ),
    ( f"# {CRON_LINE}",                            "ABSENT",  1 ),
    ( BOOT_LINE,                                   "ABSENT",  1 ),
    ( "47 10 * * * other-job cron # something-else", "ABSENT", 1 ),
] )
def test_cron_status_reads_the_one_line_cron_generate_writes( text, want, rc ):
    assert _lib( 'pfv_cron_status "$T"', T=text ) == ( want, rc )


def test_cron_status_with_no_argument_is_absent():
    assert _lib( "pfv_cron_status" ) == ( "ABSENT", 1 )


# ── lib: pfv_cron_python_status (row 264a6318) ──────────────────────────────

def test_cron_python_status_names_the_interpreter_the_shipped_script_chooses():
    out, rc = _lib( f'pfv_cron_python_status "{ROOT}/src/scripts/cron-job.sh"' )
    assert rc == 0 and out.startswith( "OK:/" ) and out.endswith( "/bin/python" ), out


def test_cron_python_status_runs_the_script_without_lupin_root_or_pythonpath_and_reads_its_answer( tmp_path ):
    seen = tmp_path / "seen"
    _exe( tmp_path / "ok.sh", f'#!/bin/bash\n# --which-python\necho "root=${{LUPIN_ROOT-unset}} path=${{PYTHONPATH-unset}} arg=$1" > {seen}\necho noise; echo /venv/bin/python\n' )
    assert _lib( f'pfv_cron_python_status "{tmp_path}/ok.sh"', LUPIN_ROOT="/elsewhere", PYTHONPATH="/elsewhere/src" ) == ( "OK:/venv/bin/python", 0 )
    assert seen.read_text() == "root=unset path=unset arg=--which-python\n", "it runs the script the way cron does"
    _exe( tmp_path / "none.sh", "#!/bin/bash\n# --which-python\necho 'cron-job.sh: no interpreter that can import what job_run needs; /x: ModuleNotFoundError' >&2; exit 1\n" )
    assert _lib( f'pfv_cron_python_status "{tmp_path}/none.sh"' ) == ( "NONE:cron-job.sh: no interpreter that can import what job_run needs; /x: ModuleNotFoundError", 1 )


def test_cron_python_status_is_old_for_a_script_that_predates_which_python_or_is_missing( tmp_path ):
    ran = tmp_path / "ran"
    _exe( tmp_path / "old.sh", f"#!/bin/bash\ntouch {ran}\n" )
    assert _lib( f'pfv_cron_python_status "{tmp_path}/old.sh"' ) == ( "OLD", 2 )
    assert not ran.exists(), "an old script is not run: it would hand --which-python to job_run as a job name"
    assert _lib( f'pfv_cron_python_status "{tmp_path}/gone.sh"' ) == ( "OLD", 2 )
    assert _lib( "pfv_cron_python_status" ) == ( "OLD", 2 )


def test_preflight_reports_the_cron_interpreter_from_the_lib_with_a_phase_aware_tier():
    text = open( PREFLT ).read()
    assert 'pfv_cron_python_status "$REPO_ROOT/src/scripts/cron-job.sh"' in text
    block = text[ text.index( "# B14 " ): text.index( "# B11 " ) ]
    assert 'cron_py_tier="BLOCK"; [ "$PHASE" = "pre" ] && cron_py_tier="WARN"' in block
    for arm in ( "OK:*)", "NONE:*)", "*)" ): assert arm in block


# ── lib: pfv_overlay_present ─────────────────────────────────────────────────

def test_overlay_present_needs_the_exact_container_name():
    assert _lib( 'pfv_overlay_present "$N" lupin-rest-test', N="a\nlupin-rest-test\nb" )[ 1 ] == 0
    assert _lib( 'pfv_overlay_present "$N" lupin-rest-test', N="lupin-rest-test-old\nx-lupin-rest-test" )[ 1 ] == 1
    assert _lib( 'pfv_overlay_present "" lupin-rest-test' )[ 1 ] == 1


# ── lib: pfv_test_login_email ────────────────────────────────────────────────

def _env_file( tmp_path, email="tester@example.com", extra="" ):
    path = tmp_path / "test_env.sh"
    path.write_text( f"export LUPIN_TEST_INTERACTIVE_MOCK_JOBS_EMAIL='{email}'\nexport LUPIN_TEST_INTERACTIVE_MOCK_JOBS_PASSWORD='s3cret'\n{extra}" )
    return path


def test_login_email_prints_the_address_and_never_the_password( tmp_path ):
    out, rc = _lib( 'pfv_test_login_email "$F"', F=str( _env_file( tmp_path ) ) )
    assert ( out, rc ) == ( "tester@example.com", 0 ) and "s3cret" not in out


@pytest.mark.parametrize( "email", [ "a'b@x.com", "a b@x.com", "a;b@x.com", "" ] )
def test_login_email_refuses_a_character_that_could_break_the_sql_string( tmp_path, email ):
    assert _lib( 'pfv_test_login_email "$F"', F=str( _env_file( tmp_path, email=email ) ) ) == ( "", 1 )


def test_login_email_refuses_a_missing_file_and_a_missing_line( tmp_path ):
    assert _lib( 'pfv_test_login_email "$F"', F=str( tmp_path / "none" ) ) == ( "", 1 )
    blank = tmp_path / "blank.sh"; blank.write_text( "export OTHER='x'\n" )
    assert _lib( 'pfv_test_login_email "$F"', F=str( blank ) ) == ( "", 1 )


# ── lib: pfv_count_status ────────────────────────────────────────────────────

@pytest.mark.parametrize( "text,want,rc", [
    ( "1\n", "PRESENT", 0 ), ( " 12 ", "PRESENT", 0 ), ( "0\n", "ABSENT", 1 ), ( "000", "ABSENT", 1 ), ( "007", "PRESENT", 0 ),
    ( "", "UNKNOWN", 3 ), ( "ERROR: relation users does not exist", "UNKNOWN", 3 ),
] )
def test_count_status_reads_a_count_and_never_reads_an_error_as_zero( text, want, rc ):
    assert _lib( 'pfv_count_status "$T"', T=text ) == ( want, rc )


def test_count_status_with_no_argument_is_unknown():
    assert _lib( "pfv_count_status" ) == ( "UNKNOWN", 3 )


# ── lupin-vm.sh: the secret names are derived from the script ────────────────

def _vm( *args, env=None, script=VMSH, path=None ):
    base = { "PATH": path or os.environ[ "PATH" ], "HOME": "/nonexistent", "LUPIN_GCP_PROJECT_ID": "proj-x", "LUPIN_VM_DEV_EMAIL": "operator@example.com" }
    return subprocess.run( [ "bash", script, *args ], capture_output=True, text=True, env={ **base, **( env or {} ) }, timeout=60 )


def test_the_derived_names_are_exactly_the_five_the_verbs_read():
    done = _vm( "--dry-run", "secrets-check" )
    names = [ l.strip() for l in done.stdout.splitlines() if l.startswith( "    " ) ]
    assert done.returncode == 0 and names == SECRET_NAMES


def test_every_secret_flag_in_the_script_resolves_and_none_is_left_over():
    flags = open( VMSH ).read().count( '--secret="$' )
    assert flags == 5   # the denominator, pinned: five flag sites feed the five names, so a new site must be added here on purpose


def test_a_new_secret_reference_is_covered_without_anyone_editing_a_list( tmp_path ):
    copy = tmp_path / "lupin-vm.sh"
    copy.write_text( open( VMSH ).read().replace( 'TL_SECRET="lupin-db-test-password"', 'TL_SECRET="lupin-brand-new-secret"' ) )
    names = [ l.strip() for l in _vm( "--dry-run", "secrets-check", script=str( copy ) ).stdout.splitlines() if l.startswith( "    " ) ]
    assert "lupin-brand-new-secret" in names and "lupin-db-test-password" in names   # still named by the push-test-server-secrets list


def test_a_reference_that_cannot_be_resolved_fails_the_whole_call( tmp_path ):
    copy = tmp_path / "lupin-vm.sh"
    copy.write_text( open( VMSH ).read() + '\n: gcloud secrets versions access latest --secret="$NOWHERE_DEFINED"\n' )
    done = _vm( "--dry-run", "secrets-check", script=str( copy ) )
    assert "cannot resolve $NOWHERE_DEFINED" in done.stderr and "lupin-db-password" not in done.stdout


def test_a_script_with_no_secret_reference_fails_loudly( tmp_path ):
    copy = tmp_path / "lupin-vm.sh"
    copy.write_text( open( VMSH ).read().replace( '--secret="$', '--sekret="$' ) )
    done = _vm( "--dry-run", "secrets-check", script=str( copy ) )
    assert "no --secret= reference found" in done.stderr


# ── lupin-vm.sh secrets-check against a stand-in gcloud ──────────────────────

FAKE_GCLOUD = r'''#!/bin/bash
# gcloud secrets versions list NAME ... : prints a version name unless NAME is in $FAKE_MISSING
name="$4"
case " $FAKE_MISSING " in *" $name "*) exit 0 ;; esac
echo "projects/1/secrets/$name/versions/1"
'''


def _gcloud_path( tmp_path, missing="" ):
    bindir = tmp_path / "bin"; bindir.mkdir( exist_ok=True )
    _exe( bindir / "gcloud", FAKE_GCLOUD )
    return f"{bindir}:{os.environ[ 'PATH' ]}", { "FAKE_MISSING": missing }


def test_secrets_check_passes_when_every_secret_has_an_enabled_version( tmp_path ):
    path, env = _gcloud_path( tmp_path )
    done = _vm( "secrets-check", path=path, env=env )
    assert done.returncode == 0 and done.stdout.count( "[OK]" ) == 5 and "[FAIL]" not in done.stdout


def test_secrets_check_names_the_missing_secret_and_the_line_a_person_runs( tmp_path ):
    path, env = _gcloud_path( tmp_path, missing="lupin-db-test-password" )
    done = _vm( "secrets-check", path=path, env=env )
    assert done.returncode == 1 and done.stdout.count( "[OK]" ) == 4
    assert "[FAIL]  Secret Manager lupin-db-test-password is missing" in done.stdout
    assert "gcloud secrets create lupin-db-test-password --project=proj-x --data-file=-" in done.stdout
    assert "gcloud secrets versions add lupin-db-test-password" in done.stdout


def test_secrets_check_prints_names_only_never_a_value( tmp_path ):
    path, env = _gcloud_path( tmp_path )
    done = _vm( "secrets-check", path=path, env=env )
    assert "projects/1/secrets" not in done.stdout + done.stderr


def test_secrets_check_without_gcloud_says_it_could_not_ask_and_exits_2( tmp_path ):
    bindir = tmp_path / "bare"; bindir.mkdir()
    for tool in ( "bash", "grep", "sed", "sort", "head", "dirname", "printenv", "cat" ):
        shutil.copy( shutil.which( tool ), bindir / tool )
    done = _vm( "secrets-check", path=str( bindir ) )
    assert done.returncode == 2 and "gcloud is not on this host" in done.stdout


def test_secrets_check_needs_the_project_id():
    done = subprocess.run( [ "bash", VMSH, "secrets-check" ], capture_output=True, text=True,
                           env={ "PATH": os.environ[ "PATH" ], "HOME": "/nonexistent" } )
    assert done.returncode != 0 and "LUPIN_GCP_PROJECT_ID" in done.stderr


# ── lib: pfv_login_pair_fingerprint, pfv_login_pair_match (row 23d7026f) ──────────────────────────────────

def _sha12( value ):
    import hashlib
    return hashlib.sha256( value.encode() ).hexdigest()[ :12 ]


def test_a_pair_is_fingerprinted_from_its_export_lines_and_neither_value_is_printed( tmp_path ):
    f = _env_file( tmp_path )
    out, rc = _lib( 'pfv_login_pair_fingerprint "$F" LUPIN_TEST_INTERACTIVE_MOCK_JOBS', F=str( f ) )
    assert ( out, rc ) == ( f"{_sha12( 'tester@example.com' )} {_sha12( 's3cret' )}", 0 )
    assert "s3cret" not in out and "tester@" not in out


@pytest.mark.parametrize( "quote", [ "", '"', "'" ] )
def test_a_bashrc_pair_reads_the_same_in_any_quoting_and_the_last_line_wins( tmp_path, quote ):
    q = lambda v: f"{quote}{v}{quote}"  # noqa: E731
    f = tmp_path / "bashrc"
    f.write_text( BASHRC_PAIR.format( email=q( "old@example.com" ), password=q( "old" ) ) + BASHRC_PAIR.format( email=q( "tester@example.com" ), password=q( "s3cret" ) ) )
    out, rc = _lib( 'pfv_login_pair_fingerprint "$F" LUPIN_TEST', F=str( f ) )
    assert ( out, rc ) == ( f"{_sha12( 'tester@example.com' )} {_sha12( 's3cret' )}", 0 )


@pytest.mark.parametrize( "body", [ 'export LUPIN_TEST_EMAIL="a@b.c"\n', 'export LUPIN_TEST_EMAIL="a@b.c"\nexport LUPIN_TEST_PASSWORD=""\n', "" ] )
def test_a_missing_or_empty_value_prints_nothing_and_returns_one( tmp_path, body ):
    f = tmp_path / "bashrc"; f.write_text( body )
    assert _lib( 'pfv_login_pair_fingerprint "$F" LUPIN_TEST', F=str( f ) ) == ( "", 1 )
    assert _lib( 'pfv_login_pair_fingerprint "$F" LUPIN_TEST', F=str( tmp_path / "none" ) ) == ( "", 1 )


def test_the_fingerprint_sees_none_of_the_callers_environment( tmp_path ):
    f = tmp_path / "bashrc"; f.write_text( 'export LUPIN_TEST_EMAIL="a@b.c"\n' )
    assert _lib( 'pfv_login_pair_fingerprint "$F" LUPIN_TEST', F=str( f ), LUPIN_TEST_PASSWORD="from-the-caller" ) == ( "", 1 )


@pytest.mark.parametrize( "a, b, word, rc", [
    ( "e1 p1", "e1 p1", "SAME", 0 ), ( "e1 p1", "e2 p1", "EMAIL", 1 ), ( "e1 p1", "e1 p2", "PASSWORD", 1 ), ( "e1 p1", "e2 p2", "BOTH", 1 ),
] )
def test_two_pairs_compare_to_what_differs( a, b, word, rc ):
    assert _lib( 'pfv_login_pair_match "$A" "$B"', A=a, B=b ) == ( word, rc )


# ── lupin-vm.sh deploy: the wiring ───────────────────────────────────────────

def test_deploy_runs_the_secret_check_first_and_refreshes_the_overlay_before_the_post_arm():
    text = _vm( "--dry-run", "deploy" ).stdout + _vm( "--dry-run", "deploy" ).stderr
    assert "PRE-deploy secret check: lupin-vm.sh secrets-check" in text
    overlay = text.index( "test server overlay (only when its containers exist)" )
    assert text.index( "[1/3] restart" ) < overlay < text.index( "POST-deploy preflight (--phase post)" )
    assert "-f docker-compose.cloud-gpu.yml -f docker-compose.vm-test-overlay.yml --env-file cloud-gpu.env up -d --force-recreate --no-deps lupin-rest-test" in text
    assert "overlay lupin-rest-test is not on this VM; skipped" in text


def test_deploy_copies_the_companions_after_the_overlay_is_healthy_and_before_the_post_arm():
    # Row 114e469a: a rebuilt test database gets its accounts back from the deploy, not only from a person's verb.
    text = _vm( "--dry-run", "deploy" ).stdout + _vm( "--dry-run", "deploy" ).stderr
    seed = "docker exec -e LUPIN_ROOT=/var/lupin lupin-rest-cloud-gpu python3 /var/lupin/src/scripts/export_test_companions.py | sudo docker exec -i lupin-pgvector-test psql -U lupin_dev -d lupin_db_test -v ON_ERROR_STOP=1 -q"
    assert seed in text
    assert text.index( "up -d --force-recreate --no-deps lupin-rest-test" ) < text.index( seed ) < text.index( "overlay lupin-rest-test is not on this VM; skipped" )
    assert text.index( seed ) < text.index( "POST-deploy preflight (--phase post)" )
    assert "WARN: the companion copy into lupin_db_test failed" in text


def test_test_server_up_waits_for_health_then_copies_the_companions():
    out = _vm( "--dry-run", "test-server", "up" ); text = out.stdout + out.stderr
    compose = "docker-compose.vm-test-overlay.yml --env-file cloud-gpu.env up -d lupin-pgvector-test lupin-rest-test"
    seed    = "export_test_companions.py | sudo docker exec -i lupin-pgvector-test psql -U lupin_dev -d lupin_db_test"
    assert compose in text and seed in text
    assert text.index( compose ) < text.index( "localhost:8000/health" ) < text.index( seed )
    assert "companions not copied" in text


def test_deploy_warns_and_goes_on_when_the_secret_check_finds_a_problem( tmp_path ):
    # The one line that carries the decision, read from the script: advisory, never a die.
    line = [ l for l in open( VMSH ) if "vm_secrets_check ||" in l ][ 0 ]
    assert "WARN" in line and "die" not in line


def test_the_help_names_the_new_verb_and_the_update_path():
    text = _vm( "--help" ).stderr + _vm( "--help" ).stdout
    assert "secrets-check" in text and "the one command for a server update" in text


# ── preflight-vm.sh --phase post: cron and overlay ───────────────────────────

FAKE_DOCKER = r'''#!/bin/bash
case "$1" in
  ps) case "$*" in *"-a"*) printf '%s\n' "$FAKE_PS_ALL" ;; *) echo "$FAKE_CONTAINER" ;; esac ;;
  inspect) case "$*" in *Config.Labels*) printf %s "" ;; *State.Running*) echo true ;; esac ;;
  exec)
    case "$*" in
      *lupin-rest-test*check_schema_at_head*) echo "DETAIL=${FAKE_SCHEMA_DETAIL:-}"; exit "${FAKE_SCHEMA_RC:-0}" ;;
      *lupin-rest-test*check_test_login*) printf '%s\n' "${FAKE_LOGIN-SIGNS_IN}"; exit "${FAKE_LOGIN_RC:-0}" ;;
      *psql*lupin_db_test*) printf '%s\n' "${FAKE_COUNT-1}"; exit 0 ;;
      *) exit 1 ;;
    esac ;;
  *) exit 1 ;;
esac
'''
FAKE_SUDO = r'''#!/bin/bash
[ "$1" = "-n" ] && shift
case "$1" in
  env) echo "$*" >> "${FAKE_SUDO_LOG:-/dev/null}"; exit "${FAKE_ROLES_RC:-0}" ;;
  git) case "$*" in *rev-parse*) echo abc1234 ;; esac; exit 0 ;;
  *) exit 1 ;;
esac
'''


# The VM's ~/.bashrc shape: an interactive guard, other exports, and the pair the kernel's probe reads, unquoted as
# on the VM (read 2 Dec 2026, values not shown).
BASHRC_PAIR = """case $- in *i*) ;; *) return ;; esac
export PATH="$HOME/bin:$PATH"
export LUPIN_TEST_EMAIL={email}
export LUPIN_TEST_PASSWORD={password}
"""

KERNEL_CHECKER = "src/captures/t15_kernel_settings_for_lupin_files.py"
# Stands in for the Lupin kernel's settings checker: records its arguments, answers as FAKE_KC_RC says.
FAKE_KERNEL_CHECKER = r'''import os, sys
open( os.environ[ "FAKE_KC_ARGS" ], "w" ).write( " ".join( sys.argv[ 1: ] ) )
rc = int( os.environ.get( "FAKE_KC_RC", "0" ) )
if os.environ.get( "FAKE_KC_CRASH" ): print( "Traceback (most recent call last):\nModuleNotFoundError: No module named 'x'" ); sys.exit( 1 )
print( { 0: "0 faults in /x under [Lupin: Testing]", 1: "fault: no splainer line: kernel k\n1 faults in /x" }.get( rc, "Traceback: boom" ) )
sys.exit( rc )
'''


@pytest.fixture
def venue( tmp_path ):
    home = tmp_path / "home"; ( home / ".claude" / "projects" ).mkdir( parents=True )
    bindir = tmp_path / "bin"; bindir.mkdir()
    _exe( bindir / "docker", FAKE_DOCKER )
    _exe( bindir / "sudo", FAKE_SUDO )
    _exe( bindir / "curl", '#!/bin/bash\nprintf %s "${FAKE_HEALTH-200}"\n' )
    _exe( bindir / "crontab", '#!/bin/bash\n[ -f "$FAKE_CRONTAB" ] && cat "$FAKE_CRONTAB" || exit 1\n' )
    secrets = tmp_path / "secrets"; secrets.mkdir()
    _env_file( secrets ).rename( secrets / "test_env.sh" )
    ambient = { k: v for k, v in os.environ.items() if not k.startswith( ( "PREFLIGHT_VM_", "CLAUDE_CODE_USE_VERTEX" ) ) }
    env = { **ambient, "HOME": str( home ), "PATH": f"{bindir}:{os.environ[ 'PATH' ]}", "LUPIN_ROOT": ROOT,
            "PREFLIGHT_VM_CONTAINER": "fake-rest", "FAKE_CONTAINER": "fake-rest", "FAKE_PS_ALL": "fake-rest\nlupin-rest-test\nlupin-pgvector-test",
            "PREFLIGHT_VM_COMPOSE": f"{ROOT}/docker-compose.cloud-gpu.yml", "PREFLIGHT_VM_ENVFILE": str( tmp_path / "cloud-gpu.env" ),
            "PREFLIGHT_VM_PROJECT_MCP_JSON": str( tmp_path / "p.mcp.json" ), "PREFLIGHT_VM_OVERLAY_SECRETS": str( secrets ),
            "FAKE_CRONTAB": str( tmp_path / "crontab.txt" ) }
    ( tmp_path / "cloud-gpu.env" ).write_text( "LUPIN_GCP_PROJECT_ID=proj-x\n" )
    ( tmp_path / "crontab.txt" ).write_text( CRON_LINE + "\n" )
    ( home / ".bashrc" ).write_text( BASHRC_PAIR.format( email="tester@example.com", password="s3cret" ) )
    kernel = tmp_path / "uhw"; ( kernel / "src" / "captures" ).mkdir( parents=True )
    ( kernel / KERNEL_CHECKER ).write_text( FAKE_KERNEL_CHECKER )
    env.update( PREFLIGHT_VM_KERNEL_CHECKOUT=str( kernel ), FAKE_KC_ARGS=str( tmp_path / "kc-args.txt" ) )
    return { "env": env, "tmp": tmp_path, "secrets": secrets, "kernel": kernel, "home": home }


def _post( venue, phase="post" ):
    return subprocess.run( [ "bash", PREFLT, "--phase", phase ], env=venue[ "env" ], capture_output=True, text=True, timeout=180 ).stdout


def _line( out, needle ):
    hits = [ l for l in out.split( "\n" ) if needle in l ]
    assert hits, f"no line containing {needle!r} in:\n{out}"
    return "\n".join( hits )


def test_post_reports_the_cron_present( venue ):
    assert "[OK]" in _line( _post( venue ), "reuse-vector-refresh-lupin cron line is in this user's crontab" )


def test_post_warns_when_the_cron_is_absent_and_prints_the_line_a_person_runs( venue ):
    ( venue[ "tmp" ] / "crontab.txt" ).unlink()
    out = _post( venue )
    assert "[WARN]" in _line( out, "cron line is NOT in this user's crontab" )
    assert "src/scripts/lupin-vm.sh install-refresh-cron vm" in out


def test_pre_runs_neither_the_cron_nor_the_overlay_checks( venue ):
    out = _post( venue, phase="pre" )
    assert "reuse-vector-refresh-lupin cron" not in out and "overlay" not in out and "[SKIP]" not in out


def test_an_absent_overlay_is_a_skip_line_and_never_a_failure( venue ):
    venue[ "env" ][ "FAKE_PS_ALL" ] = "fake-rest"
    out = _post( venue )
    assert "[SKIP]  overlay test server lupin-rest-test is not on this host" in out
    assert "overlay" not in "\n".join( l for l in out.split( "\n" ) if l.startswith( ( "[FAIL]", "[WARN]", "[UNKN]", "[OK]" ) ) )


def test_a_healthy_overlay_passes_all_four_checks_without_showing_the_address( venue ):
    out = _post( venue )
    assert "[OK]" in _line( out, "overlay lupin-rest-test /health 200 on :8000" )
    assert "[OK]" in _line( out, "overlay DB schema is at the tree's head revision" )
    assert "[OK]" in _line( out, "overlay database roles and grants read back clean" )
    assert "[OK]" in _line( out, "the overlay's tester login signs in (sign-in's own checks, address not shown)" )
    assert "tester@example.com" not in out and "s3cret" not in out


def test_an_overlay_that_does_not_answer_health_fails_with_the_remedy( venue ):
    venue[ "env" ][ "FAKE_HEALTH" ] = "000"
    out = _post( venue )
    assert "[FAIL]" in _line( out, "overlay lupin-rest-test /health returned '000'" )
    assert "lupin-vm.sh test-server logs" in out


def test_overlay_schema_drift_names_the_recreate( venue ):
    venue[ "env" ].update( FAKE_SCHEMA_RC="1", FAKE_SCHEMA_DETAIL="db=a tree=b" )
    out = _post( venue )
    assert "[FAIL]" in _line( out, "overlay SCHEMA DRIFT — db=a tree=b" ) and "lupin-vm.sh test-server recreate" in out


def test_an_overlay_schema_that_cannot_be_read_is_unknown_not_drift( venue ):
    venue[ "env" ].update( FAKE_SCHEMA_RC="2", FAKE_SCHEMA_DETAIL="no db" )
    line = _line( _post( venue ), "cannot determine the overlay schema revision — no db" )
    assert "[UNKN]" in line and "DRIFT" not in line


def test_overlay_roles_that_are_not_clean_fail_with_the_two_verbs( venue ):
    venue[ "env" ][ "FAKE_ROLES_RC" ] = "1"
    out = _post( venue )
    assert "[FAIL]" in _line( out, "overlay database roles or grants are not clean" )
    assert "lupin-vm.sh test-server roles --apply" in out and "--grants-only" in out


def test_a_tester_login_that_sign_in_refuses_blocks_and_names_the_seed_verb( venue ):
    # Row 114e469a: on 2 Dec 2026 the tester row existed while the pairs people held were refused. A row count passed.
    venue[ "env" ].update( FAKE_LOGIN="REFUSED Invalid email or password", FAKE_LOGIN_RC="1" )
    out = _post( venue )
    assert "[FAIL]" in _line( out, "the overlay's tester login is refused: Invalid email or password" )
    assert "lupin-vm.sh test-server seed-companions" in out
    assert "signs in" not in _line( out, "tester login" )


def test_the_tester_check_runs_inside_the_app_container_after_sourcing_its_test_env( venue ):
    text = open( PREFLT ).read()
    assert "docker exec \"$OVERLAY_APP\" bash -c '. /home/rruiz/.lupin/test-env.sh && cd /var/lupin && LUPIN_ROOT=/var/lupin python3 src/scripts/check_test_login.py'" in text
    assert "select count(*) from users where email" not in text


@pytest.mark.parametrize( "login, rc", [ ( "UNKNOWN LUPIN_TEST_INTERACTIVE_MOCK_JOBS_PASSWORD is not set", "2" ), ( "", "1" ), ( "SIGNS_IN", "1" ) ] )
def test_a_tester_check_that_cannot_answer_is_unknown_not_refused( venue, login, rc ):
    venue[ "env" ].update( FAKE_LOGIN=login, FAKE_LOGIN_RC=rc )
    line = _line( _post( venue ), "could not check the overlay's tester login" )
    assert "[UNKN]" in line and f"(exit {rc})" in line and "refused" not in line


def test_an_unreadable_tester_address_is_unknown_and_points_at_the_secrets_verb( venue ):
    ( venue[ "secrets" ] / "test_env.sh" ).unlink()
    out = _post( venue )
    assert "[UNKN]" in _line( out, "tester address could not be read" ) and "lupin-vm.sh push-test-server-secrets" in out


# ── lib: pfv_kernel_check_verdict (row a863ee87, Sam's review) ───────────────────────────────────────────

# Three kinds of line from the real checker on the test VM, 12 Dec 2026, shortened to two findings.
SUSPENDED_OUT = "suspended: missing or blank under [Lupin: Testing-GCS]: kernel lupin url\nsuspended: not stated by [Lupin: Testing-GCS] itself: kernel lupin url\nnote : THE CHECK IS SUSPENDED (row 326, Rick, 2026-12-09): 2 would be faults; nothing is refused; --check --enforce gives the verdict\n0 faults in /t under [Lupin: Testing-GCS] are enforced while the check is suspended"


@pytest.mark.parametrize( "rc, out, verdict, code", [
    ( "0", "note : x\n0 faults in /t under [Lupin: Testing]", "CLEAN", 0 ),
    ( "0", SUSPENDED_OUT, "SUSPENDED", 4 ),
    ( "0", SUSPENDED_OUT.splitlines()[ -1 ], "CLEAN", 0 ),
    ( "1", SUSPENDED_OUT, "UNCHECKED", 3 ),
    ( "1", "fault: no splainer line: kernel k\n1 faults in /t", "FAULT", 1 ),
    ( "1", "fault: a\nfault: b\n2 faults in /t", "FAULT", 1 ),
    ( "1", "Traceback (most recent call last):\nModuleNotFoundError: x", "UNCHECKED", 3 ),
    ( "1", "1 faults in /t", "UNCHECKED", 3 ),
    ( "1", "fault: a\n0 faults in /t", "UNCHECKED", 3 ),
    ( "0", "", "UNCHECKED", 3 ),
    ( "0", "2 faults in /t", "UNCHECKED", 3 ),
    ( "2", "fault: a\n1 faults in /t", "UNCHECKED", 3 ),
    ( "255", "ssh: connect failed", "UNCHECKED", 3 ),
] )
def test_the_kernel_check_verdict_reads_the_count_line_as_well_as_the_exit_code( rc, out, verdict, code ):
    assert _lib( 'pfv_kernel_check_verdict "$RC" "$OUT"', RC=rc, OUT=out ) == ( verdict, code )


# ── row 23d7026f: the ~/.bashrc pair the kernel's probe reads is the pair the tester check tested ──────────

def test_a_bashrc_pair_that_is_the_test_env_pair_passes_without_showing_either( venue ):
    out = _post( venue )
    assert "[OK]" in _line( out, "the ~/.bashrc LUPIN_TEST_* pair is the overlay's tester pair" )
    assert "s3cret" not in out and "tester@example.com" not in out


@pytest.mark.parametrize( "email, password, says", [
    ( "tester@example.com", "drifted", "the password differs" ),
    ( "someone@example.com", "s3cret", "the email differs" ),
    ( "someone@example.com", "drifted", "the email and the password differ" ),
] )
def test_a_bashrc_pair_that_drifted_from_the_test_env_pair_blocks_and_says_which_part( venue, email, password, says ):
    ( venue[ "home" ] / ".bashrc" ).write_text( BASHRC_PAIR.format( email=email, password=password ) )
    out = _post( venue )
    assert "[FAIL]" in _line( out, f"the ~/.bashrc LUPIN_TEST_* pair is not the overlay's tester pair: {says}" )
    assert "drifted" not in out and "s3cret" not in out and "someone@" not in out


def test_a_commented_out_stale_pair_after_the_live_one_is_not_read( venue ):
    # A sourced file skips a commented line, so the live pair above it is the pair that stands. Only the
    # line anchor keeps the reader from taking the later `# export` lines as the last ones.
    stale = "# export LUPIN_TEST_EMAIL='someone@example.com'\n# export LUPIN_TEST_PASSWORD='drifted'\n"
    ( venue[ "home" ] / ".bashrc" ).write_text( BASHRC_PAIR.format( email="tester@example.com", password="s3cret" ) + stale )
    out = _post( venue )
    assert "[OK]" in _line( out, "the ~/.bashrc LUPIN_TEST_* pair is the overlay's tester pair" )
    assert "drifted" not in out and "s3cret" not in out and "someone@" not in out


# Values built only from characters nothing else in the run prints, so any character of them reaching the output is a
# leak, not a coincidence (Mr. Radio, 2 Dec 2026: fingerprints or True/False only, never a slice of a value).
SENTINEL_PASS = "".join( [ "ʘʬ", "ʭʮʯ" ] )  # characters nothing else in the run prints
SENTINEL_EMAIL = "ʰʱ@ʲʳ"


def _leaked( out, *values ):
    return sorted( set( "".join( values ) ) & set( out ) - set( "@" ) )


@pytest.mark.parametrize( "rc_email, rc_password", [
    ( "tester@example.com", SENTINEL_PASS ),       # same pair
    ( "tester@example.com", SENTINEL_PASS + "ʴ" ),  # the password differs
    ( SENTINEL_EMAIL, SENTINEL_PASS ),              # the email differs
] )
def test_no_character_of_either_value_reaches_the_preflight_output( venue, rc_email, rc_password ):
    ( venue[ "secrets" ] / "test_env.sh" ).write_text(
        f"export LUPIN_TEST_INTERACTIVE_MOCK_JOBS_EMAIL='tester@example.com'\nexport LUPIN_TEST_INTERACTIVE_MOCK_JOBS_PASSWORD='{SENTINEL_PASS}'\n" )
    ( venue[ "home" ] / ".bashrc" ).write_text( BASHRC_PAIR.format( email=rc_email, password=rc_password ) )
    out = _post( venue )
    assert "the ~/.bashrc LUPIN_TEST_* pair is" in out
    assert _leaked( out, SENTINEL_PASS + "ʴ", SENTINEL_EMAIL ) == [ ]


def test_the_fingerprint_output_holds_no_character_of_either_value( tmp_path ):
    f = tmp_path / "bashrc"; f.write_text( BASHRC_PAIR.format( email=SENTINEL_EMAIL, password=SENTINEL_PASS ) )
    out, rc = _lib( 'pfv_login_pair_fingerprint "$F" LUPIN_TEST', F=str( f ) )
    assert rc == 0 and len( out ) == 25 and _leaked( out, SENTINEL_EMAIL, SENTINEL_PASS ) == [ ]


def test_a_bashrc_without_the_pair_cannot_be_compared_and_only_warns( venue ):
    ( venue[ "home" ] / ".bashrc" ).write_text( "export PATH=$PATH\n" )
    line = _line( _post( venue ), "could not compare the ~/.bashrc LUPIN_TEST_* pair" )
    assert "[UNKN]" in line and "~/.bashrc: not read" in line and "test-env: read" in line and "treated as blocking" not in line


# ── row a863ee87: the deployed settings carry every key the Lupin kernel requires ──────────────────────

def test_the_post_arm_passes_when_the_kernel_checker_finds_no_fault_and_hands_it_the_deployed_tree( venue ):
    out = _post( venue )
    assert "[OK]" in _line( out, "the deployed settings carry every key the Lupin kernel requires" )
    assert ( venue[ "tmp" ] / "kc-args.txt" ).read_text() == f"--check --lupin {ROOT} --block Lupin: Testing"


def test_a_key_the_kernel_requires_missing_from_the_deployed_settings_blocks_and_names_the_fault( venue ):
    venue[ "env" ][ "FAKE_KC_RC" ] = "1"
    out = _post( venue )
    assert "[FAIL]" in _line( out, "the deployed settings lack a key the Lupin kernel requires" )
    assert "fault: no splainer line: kernel k" in out and "lupin-vm.sh kernel-settings-check" in out


def test_findings_of_a_suspended_kernel_check_warn_with_their_count_and_the_settings_are_not_called_complete( venue ):
    ( venue[ "kernel" ] / KERNEL_CHECKER ).write_text( f"print( {SUSPENDED_OUT!r} )\n" )
    out  = _post( venue )
    line = _line( out, "the Lupin kernel's settings check is suspended, and 2 finding(s) above" )
    assert "[WARN]" in line and "suspended: missing or blank under [Lupin: Testing-GCS]: kernel lupin url" in out
    assert "carry every key" not in out and "lack a key" not in out


@pytest.mark.parametrize( "rc, crash", [ ( "2", "" ), ( "1", "1" ) ] )
def test_a_kernel_checker_that_cannot_run_warns_and_does_not_block( venue, rc, crash ):
    # A crash exits 1, the code a named fault uses; without a count line it is not a fault.
    venue[ "env" ].update( FAKE_KC_RC=rc, FAKE_KC_CRASH=crash )
    out = _post( venue )
    line = _line( out, f"the Lupin kernel's settings checker could not run, or gave no fault count (exit {rc})" )
    assert "[UNKN]" in line and "treated as blocking" not in line and "lack a key" not in out


def test_no_kernel_checkout_is_a_skip_line_and_pre_does_not_run_the_kernel_check( venue ):
    ( venue[ "kernel" ] / KERNEL_CHECKER ).unlink()
    assert "[SKIP]  no Lupin kernel checker at" in _post( venue )
    ( venue[ "kernel" ] / KERNEL_CHECKER ).write_text( FAKE_KERNEL_CHECKER )
    assert "Lupin kernel" not in _post( venue, phase="pre" )


# ── the four bring-up fixes folded in from the 10 Nov bring-up ───────────────

def test_roles_runs_db_roles_with_the_vm_checkout_as_lupin_root():
    text = _vm( "--dry-run", "test-server", "roles", "--check" )
    out = text.stdout + text.stderr
    assert "sudo env LUPIN_ROOT=/mnt/lupin-data/lupin PYTHONPATH=src python3 -m cosa.utils.db_roles" in out


def test_the_preflight_roles_check_carries_lupin_root_too():
    assert 'sudo -n env LUPIN_ROOT="$REPO_ROOT" PYTHONPATH=src python3 -m cosa.utils.db_roles' in open( PREFLT ).read()


def test_up_db_starts_the_database_container_alone_and_the_docs_put_it_before_roles():
    out = _vm( "--dry-run", "test-server", "up-db" ); text = out.stdout + out.stderr
    assert "docker-compose.vm-test-overlay.yml --env-file cloud-gpu.env up -d lupin-pgvector-test" in text and "lupin-rest-test" not in text.split( "up -d" )[ -1 ]
    doc = open( f"{ROOT}/src/docs/vm-test-server.md" ).read()
    assert doc.index( "test-server up-db" ) < doc.index( "test-server roles" )


def test_refresh_waits_up_to_180_seconds_for_health():
    out = _vm( "--dry-run", "test-server", "refresh" ); text = out.stdout + out.stderr
    assert "seq 1 180" in text and "within 180s" in text and "seq 1 60" not in text


def test_the_deploy_overlay_step_recreates_and_waits_up_to_180_seconds():
    text = _vm( "--dry-run", "deploy" ); text = text.stdout + text.stderr
    assert "--env-file cloud-gpu.env up -d --force-recreate --no-deps lupin-rest-test" in text and "seq 1 90" in text


def test_the_deploy_overlay_step_never_restarts_the_test_app():
    # A restart keeps the old mounts and env, so a changed overlay file would silently not land. This reddens on `restart`.
    text = _vm( "--dry-run", "deploy" ); text = text.stdout + text.stderr
    step = text[ text.index( "test server overlay (only when its containers exist)" ) : text.index( "install git hooks" ) ]
    assert " restart lupin-rest-test" not in step and "--force-recreate" in step


def test_install_refresh_cron_exports_the_config_manager_args_from_the_job_registry( tmp_path ):
    # Run the exported prefix of the printed command against the real registry, with the root pointed at this tree.
    text = _vm( "--dry-run", "install-refresh-cron", "vm" ); lines = ( text.stdout + text.stderr ).splitlines()
    start = next( i for i, l in enumerate( lines ) if l.strip().startswith( "LUPIN_CONFIG_MGR_CLI_ARGS=" ) )
    snippet = "\n".join( l.strip() for l in lines[ start:start + 3 ] ).replace( "/mnt/lupin-data/lupin", ROOT )
    assert snippet.rstrip().endswith( "export LUPIN_CONFIG_MGR_CLI_ARGS" )
    done = subprocess.run( [ "bash", "-c", f"set -e\n{snippet}\nprintf %s \"$LUPIN_CONFIG_MGR_CLI_ARGS\"" ], capture_output=True, text=True, timeout=30 )
    import json
    want = json.load( open( f"{ROOT}/src/conf/job-registry.json" ) )[ "defaults" ][ "run_env" ][ "LUPIN_CONFIG_MGR_CLI_ARGS" ]
    assert done.returncode == 0 and done.stdout == want and "config_block_id=" in want


def test_install_refresh_cron_stops_when_the_registry_has_no_value( tmp_path ):
    text = _vm( "--dry-run", "install-refresh-cron", "vm" ); lines = ( text.stdout + text.stderr ).splitlines()
    start = next( i for i, l in enumerate( lines ) if l.strip().startswith( "LUPIN_CONFIG_MGR_CLI_ARGS=" ) )
    empty = tmp_path / "src" / "conf"; empty.mkdir( parents=True )
    ( empty / "job-registry.json" ).write_text( '{"defaults":{"run_env":{"LUPIN_CONFIG_MGR_CLI_ARGS":""}}}' )
    snippet = "\n".join( l.strip() for l in lines[ start:start + 3 ] ).replace( "/mnt/lupin-data/lupin", str( tmp_path ) )
    done = subprocess.run( [ "bash", "-c", f"set -e\n{snippet}" ], capture_output=True, text=True, timeout=30 )
    assert done.returncode == 1 and "no LUPIN_CONFIG_MGR_CLI_ARGS" in done.stdout


def test_the_roles_check_is_limited_to_lupin_db_test_so_an_empty_dev_database_cannot_block_it( venue ):
    log = venue[ "tmp" ] / "sudo.log"
    venue[ "env" ][ "FAKE_SUDO_LOG" ] = str( log )
    _post( venue )
    calls = [ l for l in log.read_text().splitlines() if "cosa.utils.db_roles" in l ]
    assert len( calls ) == 1 and calls[ 0 ].endswith( "--check --database lupin_db_test" )
    assert "--apply" not in calls[ 0 ] and "--grants-only" not in calls[ 0 ]
