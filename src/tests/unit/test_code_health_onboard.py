"""
The code-health onboarding command, and the scratch-repo acceptance test of its installer.

Each test builds a scratch projects folder. It holds a scratch Lupin main checkout and a scratch repo `demo`.
The Lupin checkout holds copies of the real INI, splainer, registry, compose file, hook installer and chain scripts. The
data folder and the config lock are under tmp_path. Assertions read the files the command wrote, not its report.

The voice check is the only faked command: it registers an MCP server for the whole user. The hook installer is
the real script, run as a subprocess. Installing cron lines stays a person's act and is never run here.

Venue: :7999-eligible. No server, no network, every write under tmp_path.
"""
import argparse
import hashlib
import io
import json
import os
import shutil
import subprocess

import pytest

import cosa.utils.util as cu
from cosa.repo import code_health_settings as chs
from cosa.repo.symindex.errors import DependencyMissing
from cosa.rest import job_registry
from lupin_mcp import code_health_onboard as ob
from lupin_mcp import fleet_cap_ini_io as ini_io
from lupin_mcp import reuse_ledger as rl

REAL = cu.get_project_root()
LIVE_DATA = "/mnt/DATA01/include/www.deepily.ai/projects-data"     # the data folder the committed compose file mounts
ARGS = ( "demo", "--owner", "Tiffany", "--manager", "tiffany", "--jev-token-limit", "1000", "--ceiling", "800" )


def _git( repo, *args ):
    return subprocess.run( [ "git", "-C", str( repo ), "-c", "user.email=t@example.com", "-c", "user.name=t", *args ], capture_output=True, text=True )


def _init( repo ):
    repo.mkdir( parents=True, exist_ok=True )
    subprocess.run( [ "git", "init", "-q", str( repo ) ], check=True )
    ( repo / "README.txt" ).write_text( "start\n" )
    _git( repo, "add", "README.txt" )
    _git( repo, "commit", "-qm", "start" )
    return repo


@pytest.fixture
def world( tmp_path, monkeypatch ):
    """Build a scratch Lupin checkout and a scratch repo `demo`; return both paths."""
    lupin = tmp_path / "projects" / "lupin"
    for rel in ( ob.INI_REL, ob.SPLAINER_REL, job_registry.REGISTRY_FILE, ob.COMPOSE_REL, ob.HOOKS_REL ) + tuple( f"{ob.CHAIN_DIR_REL}/{s}" for s in ob.CHAIN_SCRIPTS ):
        ( lupin / rel ).parent.mkdir( parents=True, exist_ok=True )
        shutil.copy2( f"{REAL}/{rel}", lupin / rel )
    compose = ( lupin / ob.COMPOSE_REL ).read_text()
    assert LIVE_DATA in compose
    ( lupin / ob.COMPOSE_REL ).write_text( compose.replace( LIVE_DATA, str( tmp_path / "projects-data" ) ) )     # no test makes a folder in the live one
    _init( lupin )
    demo = _init( tmp_path / "projects" / "demo" )
    page = demo / "src" / "docs" / "wiki" / "capabilities" / "one.md"
    page.parent.mkdir( parents=True )
    page.write_text( "# One\n" )
    _git( demo, "add", "src" )
    _git( demo, "commit", "-qm", "one capability page" )
    monkeypatch.setenv( "DEEPILY_DATA_DIR", str( tmp_path / "projects-data" ) )
    monkeypatch.setenv( "LUPIN_CONFIG_LOCK_DIR", str( tmp_path ) )
    return lupin, demo


def _runner( calls, voice_rc=0, hooks_rc=None ):
    """Fake the voice check, and the hook installer when hooks_rc is given; run the rest."""
    def run( argv ):
        calls.append( argv )
        if argv[ 1 ].endswith( ob.VOICE_CHECK_REL ): return subprocess.CompletedProcess( argv, voice_rc, "", "" )
        if hooks_rc is not None: return subprocess.CompletedProcess( argv, hooks_rc, "", "installer broke" )
        return ob.RUN( argv )
    return run


def _onboard( lupin, argv=ARGS, calls=None, **kw ):
    out = io.StringIO()
    rc  = ob.main( list( argv ), root=str( lupin ), run=_runner( [] if calls is None else calls, **kw ), out=out )
    return rc, out.getvalue()


def _snapshot( lupin ):
    return { rel: ( lupin / rel ).read_bytes() for rel in ( ob.INI_REL, ob.SPLAINER_REL, job_registry.REGISTRY_FILE, ob.COMPOSE_REL ) }


# ── the whole run ────────────────────────────────────────────────────────────

def test_onboarding_writes_a_complete_repo_and_only_composes_hooks_and_cron( world, monkeypatch ):
    lupin, demo = world
    ini, splainer = str( lupin / ob.INI_REL ), str( lupin / ob.SPLAINER_REL )
    monkeypatch.setattr( os, "symlink", lambda *a, **k: pytest.fail( "the command itself made a link; only install-git-hooks.sh may" ) )
    calls = []
    rc, out = _onboard( lupin, list( ARGS ) + [ "--hooks" ], calls=calls )
    assert rc == ob.EXIT_OK, out

    # every per-repo key, the doc-viewer pair and the job switches, each with a splainer twin
    kinds = [ chs.CHECKOUT_PATH_WORD, ob.PREFIXES_WORD ] + list( chs.PER_REPO_KINDS )
    assert len( kinds ) == 29
    for kind in kinds:
        assert ini_io.read_value_from_disk( ini, chs.repo_key( "demo", kind ) ) is not None, kind
        assert ini_io.read_value_from_disk( splainer, chs.repo_key( "demo", kind ) ), kind
    assert ini_io.read_value_from_disk( ini, "external repo demo path" ) == "/var/external-projects/demo"
    assert ini_io.read_value_from_disk( ini, "external repo demo jev token limit" ) == "1000"
    assert ini_io.read_value_from_disk( ini, "external repo demo index languages" ) == ""
    # the shadow audit: switched off, its budgets copied from the template so a person only switches it on (row ffe91497)
    assert ini_io.read_value_from_disk( ini, chs.repo_key( "demo", chs.SHADOW_ENABLED_KIND ) ) == "false"
    for kind in ob.COPIED_KINDS:
        assert ini_io.read_value_from_disk( ini, chs.repo_key( "demo", kind ) ) == ini_io.read_value_from_disk( ini, chs.repo_key( ob.TEMPLATE, kind ) ) != "", kind
    assert "demo" in [ r.strip() for r in ini_io.read_value_from_disk( ini, ob.REPOS_KEY ).split( "," ) ]

    # registry rows: four copies of the template's, valid, with the new names; the shadow audit's switch is written off
    registry = job_registry.load_registry( str( lupin ) )
    rows     = [ j for j in registry[ "jobs" ] if chs.repo_of( j ) == "demo" ]
    assert sorted( r[ "job" ] for r in rows ) == [ "duplicate-check-demo", "shadow-audit-demo", "vector-refresh-demo", "wiki-librarian-demo" ]
    shadow   = next( r for r in rows if r[ "job" ] == "shadow-audit-demo" )
    assert shadow[ "run" ][ "env" ][ "REUSE_SHADOW_AUDIT_ROOT" ] == str( demo ) and shadow[ "cron_tag" ] == "reuse-shadow-audit-demo"
    for row in rows:
        assert row[ "repo_root" ] == str( demo ) and row[ "owner" ] == "tiffany"
        assert row[ "run" ][ "env" ][ "COSA_VOICE_MANAGERS__DEMO" ] == "tiffany"
        assert "mobile" not in json.dumps( row )
        assert ini_io.read_value_from_disk( ini, f"cron job {row[ 'job' ]} enabled" ) == "false", row[ "job" ]
        assert "Written false by" in ini_io.read_value_from_disk( splainer, f"cron job {row[ 'job' ]} enabled" )
        assert f"cron job {row[ 'job' ]} enabled = false" in out

    # compose: the template's two data mounts copied in both servers, and the search root appended
    compose = ( lupin / ob.COMPOSE_REL ).read_text().split( "\n" )
    data    = demo.parent.parent / "projects-data"
    for leaf in ( "code-health", "reuse-review" ):
        assert len( [ l for l in compose if l.strip().startswith( "- " ) and f"projects-data/demo/{leaf}:" in l and l.endswith( ":ro" ) ] ) == 2
    assert len( [ l for l in compose if l.strip().startswith( ob.EXTRA_ROOTS ) and l.endswith( f"lupin-mobile/reuse-review:{data}/planning-is-prompting/reuse-review:{data}/demo/reuse-review" ) ] ) == 2

    # host folders, and the ledger seeded with a limit row equal to the key
    ledger = rl.AccountLedger( rl.ledger_path( demo ) )
    assert ledger.limit_tokens() == 1000
    assert ( demo.parent.parent / "projects-data" / "demo" ).is_dir()

    # hooks linked to the chain folder of the Lupin checkout, by the installer
    assert os.readlink( demo / ".git" / "hooks" / "pre-commit" ) == f"{lupin}/{ob.CHAIN_DIR_REL}/pre-commit-chain.sh"

    # composition: two commands ran, the voice check and the hook installer; nothing touched cron
    assert [ c[ 1 ].rsplit( "/", 1 )[ -1 ] for c in calls ] == [ "install-cosa-voice.sh", "install-git-hooks.sh" ]
    assert not any( "crontab" in " ".join( c ) or "cron_generate" in " ".join( c ) for c in calls )
    assert "cron_generate --install" in out and "venue_idle --port 8000" in out


def test_a_second_run_is_refused_and_changes_nothing( world ):
    lupin, _ = world
    assert _onboard( lupin )[ 0 ] == ob.EXIT_OK
    before = _snapshot( lupin )
    rc, out = _onboard( lupin )
    assert rc == ob.EXIT_REFUSED and "already onboarded" in out
    assert _snapshot( lupin ) == before


@pytest.mark.parametrize( "kind, value, code", [ ( chs.SHADOW_WEEKLY_KIND, "0", "AUDIT_WEEKLY_CAP_UNSET" ), ( chs.SHADOW_BUDGETS_KIND, "maybe", "AUDIT_BUDGETS_SWITCH" ),
                                                ( chs.SHADOW_CEILING_KIND, "", "AUDIT_CEILING_UNSET" ), ( chs.SHADOW_LIFETIME_KIND, "x", "AUDIT_LIFETIME_UNSET" ) ] )
def test_a_shadow_budget_the_drain_would_refuse_is_refused_before_any_write( world, kind, value, code ):
    lupin, _ = world
    before  = _snapshot( lupin )
    rc, out = _onboard( lupin, list( ARGS ) + [ "--set", f"{kind}={value}" ] )
    assert rc == ob.EXIT_REFUSED and code in out and chs.repo_key( "demo", kind ) in out and _snapshot( lupin ) == before


def test_a_dry_run_writes_nothing( world ):
    lupin, demo = world
    before  = _snapshot( lupin )
    rc, out = _onboard( lupin, list( ARGS ) + [ "--dry-run" ] )
    assert rc == ob.EXIT_OK and "nothing was written" in out and "4 registry rows" in out
    assert _snapshot( lupin ) == before and not ( demo / ".git" / "hooks" / "pre-commit" ).exists()


def test_a_repo_already_registered_for_the_doc_viewer_keeps_its_pair( world ):
    lupin, _ = world
    ini = str( lupin / ob.INI_REL )
    ini_io.write_text_to_disk( ini, ob.REPOS_KEY, ini_io.read_value_from_disk( ini, ob.REPOS_KEY ) + ", demo" )
    ini_io.write_text_to_disk( ini, "external repo demo path", "/var/external-projects/demo", insert_after="external repo lupin-mobile path" )
    rc, out = _onboard( lupin )
    assert rc == ob.EXIT_OK, out
    assert [ r.strip() for r in ini_io.read_value_from_disk( ini, ob.REPOS_KEY ).split( "," ) ].count( "demo" ) == 1
    assert ( lupin / ob.INI_REL ).read_text().count( "external repo demo path" ) == 1


def test_set_overrides_a_kind( world ):
    lupin, _ = world
    rc, out = _onboard( lupin, list( ARGS ) + [ "--set", "index languages=py", "--set", "wiki dir = docs/wiki" ] )
    assert rc == ob.EXIT_OK, out
    ini = str( lupin / ob.INI_REL )
    assert ini_io.read_value_from_disk( ini, "external repo demo index languages" ) == "py"
    assert ini_io.read_value_from_disk( ini, "external repo demo wiki dir" ) == "docs/wiki"


# ── refusals before any write ────────────────────────────────────────────────

@pytest.mark.parametrize( "argv, words", [
    ( [ "Demo" ] + list( ARGS[ 1: ] ), "not a repo name" ),
    ( [ "lupin-mobile" ] + list( ARGS[ 1: ] ), "not a repo name" ),
    ( [ "lupin" ] + list( ARGS[ 1: ] ), "not a repo name" ),
    ( list( ARGS ) + [ "--set", "index languages" ], "give <kind>=<value>" ),
    ( list( ARGS ) + [ "--set", "colour=blue" ], "give <kind>=<value>" ),
    ( list( ARGS ) + [ "--set", "jev token limit=5" ], "give <kind>=<value>" ),
    ( list( ARGS ) + [ "--set", "index exclude=src/rnd" ], "index exclude" ),
    ( [ "demo", "--owner", "Tiffany", "--manager", "tiffany", "--jev-token-limit", "0", "--ceiling", "800" ], "jev token limit" ),
    ( [ "demo", "--owner", " ", "--manager", "tiffany", "--jev-token-limit", "5", "--ceiling", "800" ], "triage owner" ),
] )
def test_a_bad_input_is_refused_before_any_write( world, argv, words ):
    lupin, _ = world
    before  = _snapshot( lupin )
    rc, out = _onboard( lupin, argv )
    assert rc == ob.EXIT_REFUSED and "REFUSED, nothing was written" in out and words in out
    assert _snapshot( lupin ) == before


def test_a_failed_voice_check_is_refused( world ):
    lupin, _ = world
    rc, out = _onboard( lupin, voice_rc=1 )
    assert rc == ob.EXIT_REFUSED and "--check-only exited 1" in out


def test_a_lupin_tree_that_is_not_a_main_checkout_is_refused( world, monkeypatch ):
    lupin, _ = world
    monkeypatch.setattr( ob, "main_checkout_of", lambda path: None )
    assert "not a main checkout" in _onboard( lupin )[ 1 ]


def test_missing_chain_scripts_are_refused( world ):
    lupin, _ = world
    ( lupin / ob.CHAIN_DIR_REL / "pre-push-chain.sh" ).unlink()
    assert "lacks pre-commit-chain.sh or pre-push-chain.sh" in _onboard( lupin )[ 1 ]


def test_a_checkout_named_otherwise_or_missing_is_refused( world, tmp_path ):
    lupin, _ = world
    other = _init( tmp_path / "projects" / "elsewhere" )
    assert "whose folder is named demo" in _onboard( lupin, list( ARGS ) + [ "--checkout", str( other ) ] )[ 1 ]
    assert "whose folder is named demo" in _onboard( lupin, list( ARGS ) + [ "--checkout", str( tmp_path / "nowhere" / "demo" ) ] )[ 1 ]


def test_a_template_with_no_path_key_is_refused( world ):
    lupin, _ = world
    ini  = lupin / ob.INI_REL
    ini.write_text( "\n".join( l for l in ini.read_text().split( "\n" ) if not l.startswith( "external repo lupin-mobile path" ) ) )
    assert "has no external repo lupin-mobile path" in _onboard( lupin )[ 1 ]


# ── the pieces ───────────────────────────────────────────────────────────────

def test_last_key_skips_comments_and_refuses_when_nothing_matches( tmp_path ):
    path = tmp_path / "x.ini"
    path.write_text( "# external repo a wiki dir = in a comment\nexternal repo a path = /p\nexternal repo a wiki dir =\n  external repo a later = indented\n" )
    assert ob.last_key( str( path ), "external repo a " ) == "external repo a wiki dir"
    with pytest.raises( ob.OnboardRefused, match="nothing to place" ): ob.last_key( str( path ), "external repo b " )


COMPOSE = """services:
  lupin-rest-dev:
    volumes:
      - /d/projects-data/lupin-mobile/code-health:/d/projects-data/lupin-mobile/code-health:ro
      - /d/projects-data/lupin-mobile/reuse-review:/d/projects-data/lupin-mobile/reuse-review:ro
    environment:
      LUPIN_REUSE_REVIEW_EXTRA_ROOTS: /d/projects-data/lupin-mobile/reuse-review
  lupin-rest-test:
    volumes:
      - /d/projects-data/lupin-mobile/reuse-review:/d/projects-data/lupin-mobile/reuse-review:ro
    environment:
      LUPIN_REUSE_REVIEW_EXTRA_ROOTS: /d/projects-data/lupin-mobile/reuse-review"""


def test_compose_edit_copies_each_services_template_mounts_and_appends_the_root():
    text, folders = ob.compose_edit( COMPOSE, "demo" )
    lines = text.split( "\n" )
    assert lines[ 5 ] == "      - /d/projects-data/demo/code-health:/d/projects-data/demo/code-health:ro"
    assert lines[ 6 ] == "      - /d/projects-data/demo/reuse-review:/d/projects-data/demo/reuse-review:ro"
    assert lines[ 8 ].endswith( "lupin-mobile/reuse-review:/d/projects-data/demo/reuse-review" )
    assert lines[ 12 ] == "      - /d/projects-data/demo/reuse-review:/d/projects-data/demo/reuse-review:ro"
    assert len( lines ) == len( COMPOSE.split( "\n" ) ) + 3
    assert folders == [ "/d/projects-data/demo/code-health", "/d/projects-data/demo/reuse-review" ]


@pytest.mark.parametrize( "broken, words", [
    ( COMPOSE.replace( "  lupin-rest-test:", "  lupin-rest-other:" ), "defined 0 times" ),
    ( COMPOSE.replace( "      LUPIN_REUSE_REVIEW_EXTRA_ROOTS: /d/projects-data/lupin-mobile/reuse-review\n  lupin-rest-test", "  lupin-rest-test" ), "needs one" ),
    ( COMPOSE.replace( "    volumes:\n      - /d/projects-data/lupin-mobile/reuse-review:/d/projects-data/lupin-mobile/reuse-review:ro\n    environment", "    environment" ), "no lupin-mobile data mount" ),
    ( COMPOSE + ":/d/projects-data/demo/reuse-review", "already mounts demo" ),
] )
def test_compose_edit_refuses_a_file_it_does_not_recognise( broken, words ):
    with pytest.raises( ob.OnboardRefused, match=words ): ob.compose_edit( broken, "demo" )


def test_new_rows_refuses_without_a_template_and_with_leftover_template_text():
    with pytest.raises( ob.OnboardRefused, match="no lupin-mobile row" ): ob.new_rows( { "jobs": [ { "job": "x" } ] }, "demo", "/p/demo", "a", "b" )
    row = { "job": "x-lupin-mobile", "repo": "lupin-mobile", "repo_root": "/p/lupin-mobile", "owner": "t", "run": { "env": {} }, "title": "a mobile app job" }
    with pytest.raises( ob.OnboardRefused, match="still names" ): ob.new_rows( { "jobs": [ row ] }, "demo", "/p/demo", "a", "b" )


def test_write_atomically_removes_its_temp_file_when_the_move_fails( tmp_path, monkeypatch ):
    target = tmp_path / "f.txt"
    target.write_text( "old" )
    monkeypatch.setattr( ob.os, "replace", lambda a, b: ( _ for _ in () ).throw( OSError( "no" ) ) )
    with pytest.raises( OSError ): ob.write_atomically( str( target ), "new" )
    assert target.read_text() == "old" and [ p.name for p in tmp_path.iterdir() ] == [ "f.txt" ]


# ── stopping partway ─────────────────────────────────────────────────────────

def test_a_registry_the_generator_refuses_is_refused_before_any_write( world, monkeypatch ):
    lupin, _ = world
    before = _snapshot( lupin )
    monkeypatch.setattr( ob.cron_generate, "managed_jobs", lambda registry: ( _ for _ in () ).throw( ValueError( "bad row" ) ) )
    rc, out = _onboard( lupin )
    assert rc == ob.EXIT_REFUSED and "REFUSED, nothing was written: bad row" in out
    assert _snapshot( lupin ) == before


def _as( owner="Tiffany", manager="tiffany" ):
    """The standard arguments with another owner or manager."""
    return [ "demo", "--owner", owner, "--manager", manager, "--jev-token-limit", "1000", "--ceiling", "800" ]


@pytest.mark.parametrize( "argv,words", [
    ( _as( owner="Mr. Radio" ), "owner 'mr. radio' is not a seat name" ),
    ( _as( manager="tiffany\nmaria" ), "accountable manager: a value must be one line" ),
    ( _as( manager="tiffany\rmaria" ), "accountable manager: a value must be one line" ),
] )
@pytest.mark.parametrize( "extra", [ [], [ "--dry-run" ] ] )
def test_a_bad_owner_or_manager_is_refused_by_the_run_and_the_dry_run_with_nothing_written( world, argv, words, extra ):
    lupin, _ = world
    before  = _snapshot( lupin )
    rc, out = _onboard( lupin, argv + extra )
    assert rc == ob.EXIT_REFUSED and "REFUSED, nothing was written" in out and words in out
    assert _snapshot( lupin ) == before


def test_an_anchor_key_the_writer_would_refuse_is_refused_before_any_write( world ):
    lupin, _ = world
    ini    = lupin / ob.INI_REL
    anchor = ob.last_key( ini, "cron job ", f"-{ob.TEMPLATE} enabled" )
    ini.write_text( ini.read_text().replace( f"{anchor} ", "was " ) + f"\n[default]\n{anchor} = false\n{anchor} = false\n" )      # at the end, so it stays the anchor
    before  = _snapshot( lupin )
    rc, out = _onboard( lupin )
    assert rc == ob.EXIT_REFUSED and "REFUSED, nothing was written" in out and anchor in out
    assert _snapshot( lupin ) == before


def _settings_shas( lupin ):
    """The sha256 of each of the two settings files."""
    return [ hashlib.sha256( ( lupin / rel ).read_bytes() ).hexdigest() for rel in ( ob.INI_REL, ob.SPLAINER_REL ) ]


@pytest.mark.parametrize( "rel,key", [
    ( ob.INI_REL,      "external repo demo wiki dir" ),
    ( ob.SPLAINER_REL, "external repo demo wiki dir" ),
    ( ob.INI_REL,      "external repo demo path" ),
    ( ob.INI_REL,      "cron job wiki-librarian-demo enabled" ),
    ( ob.SPLAINER_REL, "cron job wiki-librarian-demo enabled" ),
    ( ob.INI_REL,      ob.REPOS_KEY ),
] )
@pytest.mark.parametrize( "extra", [ [], [ "--dry-run" ] ] )
def test_a_key_to_be_written_that_is_already_defined_twice_is_refused_before_any_write( world, rel, key, extra ):
    lupin, _ = world
    path  = lupin / rel
    lines = [ line for line in path.read_text().split( "\n" ) if not line.startswith( key ) ]
    path.write_text( "\n".join( lines + [ "[default]", f"{key} = left over", f"{key} = left over", "" ] ) )      # at the end, so no anchor moves
    first   = len( lines ) + 2
    before  = _settings_shas( lupin ), _snapshot( lupin )
    rc, out = _onboard( lupin, list( ARGS ) + extra )
    assert ( _settings_shas( lupin ), _snapshot( lupin ) ) == before, out
    assert rc == ob.EXIT_REFUSED and "REFUSED, nothing was written" in out, out
    assert f"`{key}`" in out and str( path ) in out and f"line {first}" in out and f"line {first + 1}" in out, out


@pytest.mark.parametrize( "extra,said,origin", [
    ( [], "Written false", f"Copied from {ob.TEMPLATE}" ),
    ( [ "--set", "reuse shadow audit enabled=true", "--set", "reuse shadow audit weekly cap=3" ], "Written true", "Set with --set" ),
] )
def test_each_splainer_line_states_the_value_that_was_written( world, extra, said, origin ):
    lupin, _ = world
    assert _onboard( lupin, list( ARGS ) + extra )[ 0 ] == ob.EXIT_OK
    lines = { line.split( "=", 1 )[ 0 ].strip(): line for line in ( lupin / ob.SPLAINER_REL ).read_text().split( "\n" ) }
    assert said in lines[ "external repo demo reuse shadow audit enabled" ]
    assert origin in lines[ "external repo demo reuse shadow audit weekly cap" ]


def test_an_installer_that_cannot_run_stops_the_run_after_the_ledger( world ):
    lupin, _ = world
    rc, out = _onboard( lupin, list( ARGS ) + [ "--hooks" ], hooks_rc=2 )
    assert rc == ob.EXIT_PARTIAL and "done: ledger" in out and "could not run: installer broke" in out


def test_a_repo_that_tracks_its_hooks_folder_gets_an_action_line_and_keeps_its_hook( world ):
    lupin, demo = world
    ( demo / "tool" / "hooks" ).mkdir( parents=True )
    ( demo / "tool" / "hooks" / "pre-commit" ).write_text( "#!/bin/bash\nexit 0\n" )
    _git( demo, "add", "tool/hooks/pre-commit" )
    _git( demo, "commit", "-qm", "own hook" )
    _git( demo, "config", "core.hooksPath", "tool/hooks" )
    rc, out = _onboard( lupin, list( ARGS ) + [ "--hooks" ] )
    assert rc == ob.EXIT_OK, out
    assert "ACTION for demo's own session" in out and f"{lupin}/{ob.CHAIN_DIR_REL}/pre-commit-chain.sh" in out
    assert _git( demo, "status", "--porcelain" ).stdout == ""


def test_the_default_runner_captures_text_and_main_has_working_defaults( capsys ):
    assert ob.RUN( [ "bash", "-c", "echo hi; exit 3" ] ).stdout == "hi\n"
    assert ob.main( [ "Not-A-Name" ] + list( ARGS[ 1: ] ) ) == ob.EXIT_REFUSED
    assert "not a repo name" in capsys.readouterr().out


# ── the replay against the hand-made onboarding of lupin-mobile ───────────────
#
# lupin-mobile was onboarded by hand, in four commits. The command copies lupin-mobile, so it cannot replay
# lupin-mobile itself at the parent of the first commit: there is no template there yet. The test onboards a
# fresh repo, `demo`, with lupin-mobile's own values, and compares what it wrote with what those commits wrote.
# The registry and compose sides come from the commits themselves (git show), not from the template the command
# reads, so the expected side is the real producer's output. Not compared, by design: the comment lines the
# hand commits added to the compose file, and the splainer prose. The command writes neither of those.

HAND_REGISTRY = "0afaa586d"          # mobile job rows
HAND_MOUNTS   = "c710aa4b3"          # mobile data mounts in both servers
HAND_ROOTS    = "684cad648"          # mobile extra search root in both servers
RENAMED_PATHS = {
    "duplicate-check-demo" : { "correlation_key", "cron_tag", "description", "detail_link", "enabled_key", "fix_debt_key",
                               "job", "repo", "repo_root", "title",
                               "run.env.COSA_VOICE_MANAGERS__LUPIN_MOBILE", "run.env.COSA_VOICE_MANAGERS__DEMO" },
    "wiki-librarian-demo"  : { "correlation_key", "cron_tag", "description", "enabled_key", "job", "repo", "repo_root",
                               "rollup_prefix", "title",
                               "run.env.COSA_VOICE_MANAGERS__LUPIN_MOBILE", "run.env.COSA_VOICE_MANAGERS__DEMO" },
}


def _git_show( spec ):
    shown = subprocess.run( [ "git", "-C", REAL, "show" ] + spec.split(), capture_output=True, text=True )
    if shown.returncode != 0: pytest.fail( f"git show {spec} failed in {REAL}: {shown.stderr.strip()}" )
    return shown.stdout


def _paths( value, prefix="" ):
    """Flatten a JSON value into { dotted path: leaf }."""
    if isinstance( value, dict ):
        return { k: v for key, item in value.items() for k, v in _paths( item, f"{prefix}.{key}" if prefix else key ).items() }
    if isinstance( value, list ):
        return { k: v for i, item in enumerate( value ) for k, v in _paths( item, f"{prefix}[{i}]" ).items() }
    return { prefix: value }


def _as_demo( value ):
    """The hand-made value with each spelling of the mobile app's name written as demo."""
    if not isinstance( value, str ): return value
    for old, new in ( ( "(mobile app)", "(demo)" ), ( "the mobile app", "demo" ), ( "lupin-mobile", "demo" ) ): value = value.replace( old, new )
    return value


def test_onboarding_demo_with_mobile_values_matches_the_hand_made_mobile_commits( world ):
    lupin, demo = world
    ini, splainer = str( lupin / ob.INI_REL ), str( lupin / ob.SPLAINER_REL )
    read  = lambda name, kind: ini_io.read_value_from_disk( ini, chs.repo_key( name, kind ) )
    argv  = [ "demo", "--owner", read( "lupin-mobile", chs.OWNER_KIND ), "--manager", read( "lupin-mobile", chs.MANAGER_KIND ),
              "--jev-token-limit", read( "lupin-mobile", chs.JEV_LIMIT_KIND ), "--ceiling", read( "lupin-mobile", chs.CEILING_KIND ), "--switches", "on" ]
    for kind in chs.PER_REPO_KINDS:
        if kind not in ob.REQUIRED: argv += [ "--set", f"{kind}={read( 'lupin-mobile', kind )}" ]
    rc, out = _onboard( lupin, argv )
    assert rc == ob.EXIT_OK, out

    # INI: every per-repo key, the doc-viewer pair and the job switches hold lupin-mobile's values, path renamed
    kinds = [ chs.CHECKOUT_PATH_WORD, ob.PREFIXES_WORD ] + list( chs.PER_REPO_KINDS )
    assert { k: read( "demo", k ) for k in kinds } == { k: read( "lupin-mobile", k ).replace( "lupin-mobile", "demo" ) for k in kinds }
    # A new repo's switches, asked for with --switches on, ship as the onboarder writes them; the hand-made mobile switch may differ only by an operator's later switch-on
    for job in ( "duplicate-check", "wiki-librarian", "vector-refresh", "shadow-audit" ):
        shipped = "false" if job == "shadow-audit" else "true"
        assert ini_io.read_value_from_disk( ini, f"cron job {job}-demo enabled" ) == shipped, job
        assert ini_io.read_value_from_disk( ini, f"cron job {job}-lupin-mobile enabled" ) in { shipped, "true" }, job
        assert ini_io.read_value_from_disk( splainer, f"cron job {job}-demo enabled" )
    assert all( ini_io.read_value_from_disk( splainer, chs.repo_key( "demo", k ) ) for k in kinds )

    # registry: against the rows the hand commit wrote, only the fields that name the repo differ
    hand  = { j[ "job" ]: j for j in json.loads( _git_show( f"{HAND_REGISTRY}:src/conf/job-registry.json" ) )[ "jobs" ] if j.get( "repo" ) == "lupin-mobile" }
    mine  = { j[ "job" ]: j for j in job_registry.load_registry( str( lupin ) )[ "jobs" ] if chs.repo_of( j ) == "demo" }
    assert len( hand ) == 2
    for job, expected in RENAMED_PATHS.items():
        before, after = _paths( hand[ job.replace( "demo", "lupin-mobile" ) ] ), _paths( mine[ job ] )
        assert { p for p in before.keys() | after.keys() if before.get( p ) != after.get( p ) } == expected, job
        renamed = { p.replace( "LUPIN_MOBILE", "DEMO" ): _as_demo( v ) for p, v in before.items() }
        renamed[ "repo_root" ] = str( demo )
        assert after == renamed, job
        assert after[ "repo" ] == "demo" and after[ "run.env.COSA_VOICE_MANAGERS__DEMO" ] == "tiffany"

    # compose: each mount line the hand commit added, renamed, is in both servers; each server's search root names demo
    compose = ( lupin / ob.COMPOSE_REL ).read_text().replace( str( demo.parent.parent / "projects-data" ), LIVE_DATA ).split( "\n" )
    mounts  = { l[ 1: ] for l in _git_show( f"{HAND_MOUNTS} -- {ob.COMPOSE_REL}" ).split( "\n" ) if l.startswith( "+ " ) and l[ 1: ].strip().startswith( "- " ) }
    assert len( mounts ) == 2
    for line in mounts: assert compose.count( line.replace( "lupin-mobile", "demo" ) ) == 2, line
    roots = [ l for l in _git_show( f"{HAND_ROOTS} -- {ob.COMPOSE_REL}" ).split( "\n" ) if l.startswith( "+" ) and ob.EXTRA_ROOTS in l ]
    assert len( roots ) == 2
    wanted = roots[ 0 ].split( ":", 1 )[ 1 ].strip().replace( "lupin-mobile", "demo" )
    assert len( [ l for l in compose if l.strip().startswith( ob.EXTRA_ROOTS ) and l.endswith( f":{wanted}" ) ] ) == 2


# ── the two parts, --no-hooks and --switches (step A2 of the kernel onboarding) ──

def _hook_calls( calls ):
    return [ c for c in calls if c[ 1 ].endswith( ob.HOOKS_REL ) ]


def _settings( lupin, checkout, *extra, calls=None ):
    return _onboard( lupin, list( ARGS ) + [ "--part", "settings", "--checkout", str( checkout ), *extra ], calls=calls )


def _host( lupin, demo, *extra, calls=None ):
    return _onboard( lupin, [ "demo", "--part", "host", "--checkout", str( demo ), *extra ], calls=calls )


def test_the_settings_part_writes_keys_switches_and_rows_for_a_checkout_absent_here_and_nothing_else( world, tmp_path ):
    lupin, _ = world
    compose = ( lupin / ob.COMPOSE_REL ).read_bytes()
    away    = tmp_path / "vm" / "demo"
    calls   = []
    rc, out = _settings( lupin, away, calls=calls )
    assert rc == ob.EXIT_OK, out
    ini = str( lupin / ob.INI_REL )
    assert ini_io.read_value_from_disk( ini, chs.repo_key( "demo", chs.JEV_LIMIT_KIND ) ) == "1000"
    rows = [ j for j in job_registry.load_registry( str( lupin ) )[ "jobs" ] if chs.repo_of( j ) == "demo" ]
    assert len( rows ) == 4 and all( r[ "repo_root" ] == str( away ) for r in rows )
    assert ini_io.read_value_from_disk( ini, "cron job duplicate-check-demo enabled" ) == "false"
    assert ( lupin / ob.COMPOSE_REL ).read_bytes() == compose, "no compose line"
    assert calls == [ ], "no voice check and no hook installer"
    assert not away.exists() and not ( tmp_path / "projects-data" ).exists(), "no checkout, data folder or ledger"
    assert "done: host folders" not in out and f"--part host --checkout {away}" in out and "cron_generate --install" not in out


@pytest.mark.parametrize( "checkout, words", [ ( None, "needs an absolute --checkout" ), ( "vm/demo", "needs an absolute --checkout" ), ( "/vm/other", "must be a folder named demo" ) ] )
def test_the_settings_part_refuses_a_missing_relative_or_misnamed_checkout( world, checkout, words ):
    lupin, _ = world
    before  = _snapshot( lupin )
    argv    = list( ARGS ) + [ "--part", "settings" ] + ( [ "--checkout", checkout ] if checkout else [ ] )
    rc, out = _onboard( lupin, argv )
    assert rc == ob.EXIT_REFUSED and words in out and _snapshot( lupin ) == before


def test_a_layout_the_index_refuses_is_refused_before_any_write_and_a_module_base_clears_it( world, tmp_path ):
    """The kernel's layout, Python only under src/, is judged for an absent checkout."""
    lupin, _ = world
    before  = _snapshot( lupin )
    away    = tmp_path / "vm" / "demo"
    layout  = ( "--set", f"{chs.LANGUAGES_KIND}=py", "--set", f"{chs.SOURCE_DIRS_KIND}=src/demo" )
    rc, out = _settings( lupin, away, *layout )
    assert rc == ob.EXIT_REFUSED and f"{chs.repo_key( 'demo', chs.SOURCE_DIRS_KIND )}: every Python dir is under src/" in out and _snapshot( lupin ) == before
    rc, out = _settings( lupin, away, *layout, "--set", f"{chs.MODULE_BASE_KIND}=src" )
    assert rc == ob.EXIT_OK, out
    assert ini_io.read_value_from_disk( str( lupin / ob.INI_REL ), chs.repo_key( "demo", chs.MODULE_BASE_KIND ) ) == "src"


def test_the_settings_and_all_parts_need_the_four_values_and_the_host_part_does_not( world ):
    lupin, _ = world
    with pytest.raises( SystemExit ): _onboard( lupin, [ "demo", "--part", "settings", "--checkout", "/vm/demo" ] )
    with pytest.raises( SystemExit ): _onboard( lupin, [ "demo" ] )
    assert "REFUSED, nothing was written: AUDIT_CEILING_UNSET" in _onboard( lupin, [ "demo", "--part", "host" ] )[ 1 ], "the host part reaches its own key check"


def test_the_host_part_after_the_settings_part_writes_only_host_things( world, tmp_path ):
    lupin, demo = world
    assert _settings( lupin, demo )[ 0 ] == ob.EXIT_OK
    ( tmp_path / "projects-data" ).mkdir()
    before  = _snapshot( lupin )
    calls   = []
    rc, out = _host( lupin, demo, "--hooks", calls=calls )
    assert rc == ob.EXIT_OK, out
    assert _snapshot( lupin ) == before, "the host part writes nothing in the Lupin tree"
    assert ( tmp_path / "projects-data" / "demo" ).is_dir() and rl.AccountLedger( rl.ledger_path( demo ) ).limit_tokens() == 1000
    assert [ c[ 1 ].rsplit( "/", 1 )[ -1 ] for c in calls ] == [ "install-cosa-voice.sh", "install-git-hooks.sh" ], "with --hooks the installer runs"
    assert os.readlink( demo / ".git" / "hooks" / "pre-commit" ) == f"{lupin}/{ob.CHAIN_DIR_REL}/pre-commit-chain.sh"
    assert not ( tmp_path / "projects-data" / "demo" / "code-health" ).exists(), "no compose folders"
    assert "cron_generate --install" in out


def test_the_host_part_refuses_before_the_settings_are_there( world, tmp_path ):
    lupin, demo = world
    ( tmp_path / "projects-data" ).mkdir()
    assert _settings( lupin, demo )[ 0 ] == ob.EXIT_OK
    ini   = lupin / ob.INI_REL
    good  = ini.read_text()
    ini.write_text( "\n".join( l for l in good.split( "\n" ) if not l.startswith( "external repo demo duplicate check ceiling" ) ) )
    rc, out = _host( lupin, demo )
    assert rc == ob.EXIT_REFUSED and "duplicate check ceiling" in out and not ( tmp_path / "projects-data" / "demo" ).exists()
    ini.write_text( good )
    registry = lupin / job_registry.REGISTRY_FILE
    doc      = json.loads( registry.read_text() )
    next( j for j in doc[ "jobs" ] if j[ "job" ] == "vector-refresh-demo" )[ "repo_root" ] = "/elsewhere/demo"
    registry.write_text( json.dumps( doc ) )
    rc, out = _host( lupin, demo )
    assert rc == ob.EXIT_REFUSED and f"vector-refresh-demo name another repo_root than {demo}" in out
    doc[ "jobs" ] = [ j for j in doc[ "jobs" ] if chs.repo_of( j ) != "demo" ]
    registry.write_text( json.dumps( doc ) )
    rc, out = _host( lupin, demo )
    assert rc == ob.EXIT_REFUSED and "has no rows for demo: run --part settings and deploy its commit first" in out


def test_the_host_part_refuses_a_data_base_that_does_not_exist_and_names_the_variable( world, tmp_path ):
    lupin, demo = world
    assert _settings( lupin, demo )[ 0 ] == ob.EXIT_OK
    rc, out = _host( lupin, demo )
    assert rc == ob.EXIT_REFUSED and "DEEPILY_DATA_DIR" in out and f"{tmp_path / 'projects-data'} does not exist" in out
    assert not ( tmp_path / "projects-data" ).exists()


@pytest.mark.parametrize( "extra", [ (), ( "--no-hooks", ) ] )
def test_the_installer_never_runs_unless_asked_in_the_host_part_and_its_command_is_printed( world, tmp_path, extra ):
    lupin, demo = world
    assert _settings( lupin, demo )[ 0 ] == ob.EXIT_OK
    ( tmp_path / "projects-data" ).mkdir()
    calls   = []
    rc, out = _host( lupin, demo, *extra, calls=calls )
    command = f"bash {lupin}/{ob.HOOKS_REL} --target {demo} --chain-dir {lupin}/{ob.CHAIN_DIR_REL}"
    assert rc == ob.EXIT_OK and _hook_calls( calls ) == [ ] and f"run: {command}" in out
    assert not ( demo / ".git" / "hooks" / "pre-commit" ).is_symlink()


@pytest.mark.parametrize( "extra", [ (), ( "--no-hooks", ) ] )
def test_the_installer_never_runs_unless_asked_in_the_all_part( world, extra ):
    lupin, demo = world
    calls   = []
    rc, out = _onboard( lupin, list( ARGS ) + list( extra ), calls=calls )
    assert rc == ob.EXIT_OK and _hook_calls( calls ) == [ ] and "skipped: git hooks (--hooks was not given)" in out
    assert not ( demo / ".git" / "hooks" / "pre-commit" ).is_symlink()


def test_asking_for_hooks_and_no_hooks_at_once_is_refused( world ):
    with pytest.raises( SystemExit ): _onboard( world[ 0 ], list( ARGS ) + [ "--hooks", "--no-hooks" ] )


def test_switches_on_writes_every_job_on_except_the_shadow_audit( world ):
    lupin, _ = world
    rc, out = _onboard( lupin, list( ARGS ) + [ "--switches", "on" ] )
    assert rc == ob.EXIT_OK, out
    jobs = ( "duplicate-check", "wiki-librarian", "vector-refresh", "shadow-audit" )
    assert [ _switch( lupin, job ) for job in jobs ] == [ "true", "true", "true", "false" ]


def test_switches_off_writes_every_new_jobs_switch_false( world ):
    lupin, demo = world
    assert _settings( lupin, demo, "--switches", "off" )[ 0 ] == ob.EXIT_OK
    ini = str( lupin / ob.INI_REL )
    for job in ( "duplicate-check", "wiki-librarian", "vector-refresh", "shadow-audit" ):
        assert ini_io.read_value_from_disk( ini, f"cron job {job}-demo enabled" ) == "false", job
        assert "Written false by" in ini_io.read_value_from_disk( str( lupin / ob.SPLAINER_REL ), f"cron job {job}-demo enabled" )


def test_a_host_dry_run_writes_nothing( world, tmp_path ):
    lupin, demo = world
    assert _settings( lupin, demo )[ 0 ] == ob.EXIT_OK
    ( tmp_path / "projects-data" ).mkdir()
    rc, out = _host( lupin, demo, "--no-hooks", "--dry-run" )
    assert rc == ob.EXIT_OK and "hooks: not installed" in out and "nothing was written" in out and not ( tmp_path / "projects-data" / "demo" ).exists()
    rc, out = _host( lupin, demo, "--hooks", "--dry-run" )
    assert "hooks: installed" in out


def test_the_printed_host_command_carries_hooks_and_the_three_variables( world, tmp_path ):
    lupin, _ = world
    away    = tmp_path / "vm" / "demo"
    rc, out = _settings( lupin, away, "--hooks" )
    line    = next( l for l in out.splitlines() if "--part host" in l )
    assert rc == ob.EXIT_OK and line.endswith( f"--part host --checkout {away} --hooks" )
    for word in ( "DEEPILY_DATA_DIR=<data-root>", "LUPIN_CC_VENV=<venv>", 'PATH="$HOME/.local/bin:$PATH"' ): assert word in line, word
    assert "replace <data-root>" in out


def test_the_printed_host_command_installs_no_hooks_when_the_settings_run_asked_for_none( world, tmp_path ):
    lupin, _ = world
    away    = tmp_path / "vm" / "demo"
    rc, out = _settings( lupin, away )
    line    = next( l for l in out.splitlines() if "--part host" in l )
    assert rc == ob.EXIT_OK and line.endswith( f"--part host --checkout {away}" ) and "DEEPILY_DATA_DIR=<data-root>" in line


# ── what the rehearsal on the dev host's kernel copy found (row 4172e89b) ──

def test_a_failed_voice_check_names_the_check_that_failed( world ):
    lupin, _ = world
    said = "  \x1b[0;32m\u2713\x1b[0m venv found\n  \x1b[0;31m\u2717\x1b[0m outbound API key not found: /k\n    Copy the key\n"
    out  = io.StringIO()
    rc   = ob.main( list( ARGS ), root=str( lupin ), run=lambda argv: subprocess.CompletedProcess( argv, 1, said, "" ), out=out )
    assert rc == ob.EXIT_REFUSED and "--check-only exited 1: outbound API key not found: /k" in out.getvalue()
    assert "venv found" not in out.getvalue()


def test_a_voice_check_with_no_marked_line_shows_its_last_lines_or_says_it_printed_nothing():
    assert ob.voice_failure( subprocess.CompletedProcess( [], 1, "a\n\nb\nc\n", "d\n" ) ) == "b; c; d"
    assert ob.voice_failure( subprocess.CompletedProcess( [], 1, "", "" ) ) == "it printed nothing"


@pytest.mark.parametrize( "extra", [ (), ( "--dry-run", ) ] )
def test_the_all_part_refuses_when_compose_mounts_another_data_folder_than_this_host_uses( world, tmp_path, monkeypatch, extra ):
    lupin, _ = world
    monkeypatch.setenv( "DEEPILY_DATA_DIR", str( tmp_path / "elsewhere" ) )
    before  = _snapshot( lupin )
    rc, out = _onboard( lupin, list( ARGS ) + list( extra ) )
    assert rc == ob.EXIT_REFUSED and "DEEPILY_DATA_DIR" in out and str( tmp_path / "elsewhere" ) in out and str( tmp_path / "projects-data" / "demo" ) in out
    assert _snapshot( lupin ) == before and not ( tmp_path / "projects-data" ).exists() and not ( tmp_path / "elsewhere" ).exists()


def _switch( lupin, job ):
    return ini_io.read_value_from_disk( str( lupin / ob.INI_REL ), f"cron job {job}-demo enabled" )


def test_a_repo_with_no_capability_page_gets_its_librarian_switched_off_and_is_told( world ):
    lupin, demo = world
    shutil.rmtree( demo / "src" )
    rc, out = _onboard( lupin, list( ARGS ) + [ "--dry-run" ] )
    assert rc == ob.EXIT_OK and f"note: no capability page under {demo}/src/docs/wiki" in out
    rc, out = _onboard( lupin, list( ARGS ) + [ "--switches", "on" ] )
    assert rc == ob.EXIT_OK, out
    assert [ _switch( lupin, j ) for j in ( "duplicate-check", "wiki-librarian", "vector-refresh" ) ] == [ "true", "false", "true" ]
    assert "wiki-librarian job is therefore written switched off" in out


def test_the_wiki_dir_key_decides_where_the_capability_pages_are_looked_for( world ):
    lupin, demo = world
    rc, out = _onboard( lupin, list( ARGS ) + [ "--set", "wiki dir=docs/wiki", "--switches", "on" ] )
    assert rc == ob.EXIT_OK and f"no capability page under {demo}/docs/wiki" in out and _switch( lupin, "wiki-librarian" ) == "false"


def test_a_repo_with_a_capability_page_keeps_its_librarian_on_and_hears_nothing_of_it( world ):
    lupin, _ = world
    rc, out = _onboard( lupin, list( ARGS ) + [ "--switches", "on" ] )
    assert rc == ob.EXIT_OK and _switch( lupin, "wiki-librarian" ) == "true" and "capability page" not in out


def test_the_host_part_warns_that_a_switched_on_librarian_will_fail_without_a_page( world, tmp_path ):
    lupin, demo = world
    assert _settings( lupin, demo, "--switches", "on" )[ 0 ] == ob.EXIT_OK
    shutil.rmtree( demo / "src" )
    ( tmp_path / "projects-data" ).mkdir()
    for extra in ( ( "--dry-run", ), () ):
        rc, out = _host( lupin, demo, *extra )
        assert rc == ob.EXIT_OK and "the wiki-librarian job fails every run until one exists" in out, extra
    assert _switch( lupin, "wiki-librarian" ) == "true", "the host part writes nothing in the Lupin tree"


def test_the_run_says_what_the_index_reads_and_warns_when_module_names_start_with_src( world ):
    lupin, demo = world
    ( demo / "src" / "pkg" ).mkdir()
    ( demo / "src" / "pkg" / "a.py" ).write_text( "x = 1\n" )
    rc, out = _onboard( lupin, list( ARGS ) + [ "--dry-run" ] )
    assert rc == ob.EXIT_OK and "note: the index reads .; module names start at ." in out and "Python under src/ is named src." in out
    named   = ( "--set", "index languages=py", "--set", "index source dirs=src/pkg", "--set", "index module base=src" )
    rc, out = _onboard( lupin, list( ARGS ) + [ "--dry-run", *named ] )
    assert rc == ob.EXIT_OK and "note: the index reads src/pkg; module names start at src" in out and "is named src." not in out


def test_a_reuse_gate_with_no_since_commit_is_warned( world ):
    lupin, _ = world
    key = chs.repo_key( "demo", chs.REUSE_SINCE_KIND )
    for extra, warned in ( ( ( "--set", "merge gates=reuse" ), True ), ( ( "--set", "merge gates=reuse", "--set", "reuse merge gate since=abc1234" ), False ),
                           ( ( "--set", "merge gates=doclint" ), False ) ):
        rc, out = _onboard( lupin, list( ARGS ) + [ "--dry-run", *extra ] )
        assert rc == ob.EXIT_OK and ( f"`{key}` is blank" in out ) is warned, ( extra, out )


def test_only_a_run_that_edited_the_compose_file_asks_for_a_recreate( world, tmp_path ):
    lupin, demo = world
    assert _settings( lupin, demo )[ 0 ] == ob.EXIT_OK
    ( tmp_path / "projects-data" ).mkdir()
    rc, out = _host( lupin, demo )
    assert rc == ob.EXIT_OK and "--force-recreate" not in out and f"edits no compose file; they read {tmp_path / 'projects-data' / 'demo'} only if" in out


def test_the_all_part_asks_for_the_commit_and_both_recreates( world ):
    lupin, _ = world
    rc, out = _onboard( lupin )
    assert rc == ob.EXIT_OK and out.count( "--force-recreate" ) == 2
    assert f"commit: {ob.INI_REL}, {ob.SPLAINER_REL}, {job_registry.REGISTRY_FILE} and {ob.COMPOSE_REL} in {lupin}" in out


# ── the dry run shows what a real run writes (row 06e56557) ──

def _lines( out, prefix ):
    """The dry run's lines that start with prefix, without it."""
    return [ line[ len( prefix ): ] for line in out.splitlines() if line.startswith( prefix ) ]


def test_a_dry_run_lists_every_key_value_switch_row_and_folder_that_the_real_run_writes( world ):
    lupin, _ = world
    ini = str( lupin / ob.INI_REL )
    argv = list( ARGS ) + [ "--set", "index languages=py" ]
    rc, dry = _onboard( lupin, argv + [ "--dry-run" ] )
    assert rc == ob.EXIT_OK, dry
    assert _onboard( lupin, argv )[ 0 ] == ob.EXIT_OK
    keys = dict( line.split( " = ", 1 ) for line in _lines( dry, "key: " ) )
    assert set( keys ) == { ob.REPOS_KEY } | { chs.repo_key( "demo", k ) for k in ( chs.CHECKOUT_PATH_WORD, ob.PREFIXES_WORD, *chs.PER_REPO_KINDS ) }
    for key, value in keys.items(): assert ini_io.read_value_from_disk( ini, key ) == value, key
    switches = dict( line.split( " = ", 1 ) for line in _lines( dry, "switch: " ) )
    assert len( switches ) == 4 and set( switches.values() ) == { "false" }
    for key, value in switches.items(): assert ini_io.read_value_from_disk( ini, key ) == value, key
    assert sorted( _lines( dry, "registry row: " ) ) == [ "duplicate-check-demo", "shadow-audit-demo", "vector-refresh-demo", "wiki-librarian-demo" ]
    assert len( _lines( dry, "mounted folder: " ) ) == 2


def test_a_dry_run_shows_a_key_already_there_with_the_value_it_keeps( world ):
    lupin, _ = world
    ini = str( lupin / ob.INI_REL )
    ini_io.write_text_to_disk( ini, ob.REPOS_KEY, ini_io.read_value_from_disk( ini, ob.REPOS_KEY ) + ", demo" )
    ini_io.write_text_to_disk( ini, "external repo demo path", "/elsewhere/demo", insert_after="external repo lupin-mobile path" )
    out = _onboard( lupin, list( ARGS ) + [ "--dry-run" ] )[ 1 ]
    assert "key: external repo demo path = /elsewhere/demo  (already there, kept)" in out
    assert f"key: {ob.REPOS_KEY} =" not in out


def test_a_host_dry_run_lists_the_committed_keys_and_switches( world, tmp_path ):
    lupin, demo = world
    assert _settings( lupin, demo, "--switches", "on" )[ 0 ] == ob.EXIT_OK
    ( tmp_path / "projects-data" ).mkdir()
    out = _host( lupin, demo, "--dry-run" )[ 1 ]
    assert "already committed, not written by this part:\n" in out and "not listed:" not in out
    assert "key: external repo demo jev token limit = 1000" in out
    assert "switch: cron job duplicate-check-demo enabled = true" in out and "switch: cron job shadow-audit-demo enabled = false" in out
    assert "index: " in out


def test_a_settings_dry_run_for_a_checkout_on_another_host_says_nothing_was_counted( world, tmp_path ):
    lupin, _ = world
    away = tmp_path / "vm" / "demo"
    out  = _settings( lupin, away, "--dry-run", "--hooks" )[ 1 ]
    assert f"index: {away} is not on this host, so nothing was counted" in out and "hooks: the printed host command installs them" in out


def _code( demo ):
    """Two public and one private definition in a module, and a test file beside it with two."""
    ( demo / "tool" ).mkdir()
    ( demo / "tool" / "a.py" ).write_text( "def one(): pass\ndef two(): pass\ndef _three(): pass\n" )
    ( demo / "tool" / "test_a.py" ).write_text( "def test_one(): pass\ndef test_two(): pass\n" )


def test_a_dry_run_counts_what_the_index_reads_and_the_test_files_among_them( world, tmp_path ):
    lupin, demo = world
    _code( demo )
    out = _onboard( lupin, list( ARGS ) + [ "--dry-run" ] )[ 1 ]
    assert "index: 5 definitions, 4 public in 2 files, at most 1 purpose-line calls" in out
    assert "index: 1 of those files are named test_*, holding 2 public definitions" in out
    out = _onboard( lupin, list( ARGS ) + [ "--dry-run", "--set", "index exclude files=tool/test_*.py" ] )[ 1 ]
    assert "index: 3 definitions, 2 public in 1 files" in out and "0 of those files are named test_*, holding 0" in out
    assert not ( tmp_path / "projects-data" ).exists()


def test_a_missing_tool_and_an_unparsed_file_are_named( world, monkeypatch ):
    _, demo = world
    found = { "symbols": [ ], "all_symbols": [ ], "missing": [ "node" ], "unparsed": [ "x.py" ] }
    seen  = [ ]
    def collect( spec, dart_data_root=None ):
        seen.append( dart_data_root )
        assert os.path.isdir( dart_data_root )
        return found
    monkeypatch.setattr( "cosa.repo.symindex.build.collect", collect )
    lines = ob.build_index_report( "demo", str( demo ), lambda key: "" )
    assert "index: these tools are missing, so their files are not counted: node" in lines
    assert "index: 1 files do not parse and are not counted: x.py" in lines
    assert not os.path.exists( seen[ 0 ] ), "the Dart scratch folder is temporary"


def test_an_index_that_cannot_be_collected_is_said_and_not_raised( world, monkeypatch ):
    _, demo = world
    def collect( spec, dart_data_root=None ): raise RuntimeError( "node broke" )
    monkeypatch.setattr( "cosa.repo.symindex.build.collect", collect )
    assert ob.build_index_report( "demo", str( demo ), lambda key: "" ) == [ "index: nothing was counted: RuntimeError: node broke" ]


def test_collect_builds_the_dart_extractor_where_it_is_told( world, tmp_path, monkeypatch ):
    from cosa.repo.symindex import build, dart_extractor, spec as sym_spec
    _, demo = world
    ( demo / "lib" ).mkdir()
    ( demo / "lib" / "a.dart" ).write_text( "class A {}\n" )
    seen = [ ]
    monkeypatch.setattr( build, "environment", lambda spec: ( "algo", [ ] ) )
    monkeypatch.setattr( dart_extractor, "extract_dart", lambda root, files, data_root, unparsed=None: seen.append( data_root ) or [ ] )
    found = build.collect( sym_spec.IndexSpec( demo, "demo", [ ], [ ], [ demo / "lib" ], demo, set() ), dart_data_root=str( tmp_path / "scratch" ) )
    assert seen == [ str( tmp_path / "scratch" ) ] and found[ "symbols" ] == [ ]


@pytest.mark.parametrize( "error", [ DependencyMissing( "analyzer" ), subprocess.TimeoutExpired( "dart", 1 ) ] )
def test_a_missing_dart_package_or_a_slow_tool_is_said_and_not_raised( world, monkeypatch, error ):
    _, demo = world
    def collect( spec, dart_data_root=None ): raise error
    monkeypatch.setattr( "cosa.repo.symindex.build.collect", collect )
    lines = ob.build_index_report( "demo", str( demo ), lambda key: "" )
    assert len( lines ) == 1 and lines[ 0 ].startswith( f"index: nothing was counted: {type( error ).__name__}" )


@pytest.mark.parametrize( "held", [ "/elsewhere", None ] )
def test_the_count_ignores_and_then_restores_the_dart_scratch_variable( world, monkeypatch, held ):
    _, demo = world
    if held is None: monkeypatch.delenv( "LUPIN_DART_SCRATCH_DIR", raising=False )
    else: monkeypatch.setenv( "LUPIN_DART_SCRATCH_DIR", held )
    seen = [ ]
    def collect( spec, dart_data_root=None ):
        seen.append( os.environ.get( "LUPIN_DART_SCRATCH_DIR" ) )
        return { "symbols": [ ], "all_symbols": [ ], "missing": [ ], "unparsed": [ ] }
    monkeypatch.setattr( "cosa.repo.symindex.build.collect", collect )
    ob.build_index_report( "demo", str( demo ), lambda key: "" )
    assert seen == [ None ] and os.environ.get( "LUPIN_DART_SCRATCH_DIR" ) == held


def test_a_configured_folder_that_does_not_exist_is_named( world ):
    lupin, demo = world
    _code( demo )
    out = _onboard( lupin, list( ARGS ) + [ "--dry-run", "--set", "index source dirs=tol", "--set", "index test dirs=nope" ] )[ 1 ]
    assert "index: `index source dirs` names 'tol', which is not a folder in the checkout" in out
    assert "index: `index test dirs` names 'nope', which is not a folder in the checkout" in out
    out = _onboard( lupin, list( ARGS ) + [ "--dry-run", "--set", "index source dirs=tool" ] )[ 1 ]
    assert "which is not a folder" not in out


def test_the_hooks_default_does_not_depend_on_which_flag_is_registered_first( world, monkeypatch ):
    lupin, _ = world
    real = argparse._ActionsContainer.add_argument
    def add_argument( self, *flags, **kw ):
        if kw.get( "dest" ) == "wants_hooks": kw[ "default" ] = True
        return real( self, *flags, **kw )
    monkeypatch.setattr( argparse._ActionsContainer, "add_argument", add_argument )
    out = _onboard( lupin, list( ARGS ) + [ "--dry-run" ] )[ 1 ]
    assert "hooks: not installed; pass --hooks to install them" in out


def test_a_dry_run_says_what_it_does_not_list_or_write( world, tmp_path ):
    lupin, _ = world
    out = _onboard( lupin, list( ARGS ) + [ "--dry-run" ] )[ 1 ]
    assert "not listed: the LUPIN_REUSE_REVIEW_EXTRA_ROOTS entry added to each server, and the content of the registry rows" in out
    out = _settings( lupin, tmp_path / "vm" / "demo", "--dry-run" )[ 1 ]
    assert "not listed: the content of the registry rows\n" in out and "EXTRA_ROOTS" not in out
    assert "already committed" not in out


# ── the start time and the self-closing title ────────────────────────────────

def _registry_rows( lupin ):
    return job_registry.load_registry( str( lupin ) )[ "jobs" ]


def _vector_cron( lupin ):
    row = next( j for j in _registry_rows( lupin ) if j[ "job" ] == "vector-refresh-demo" )
    return [ e[ "cron" ] for e in row[ "schedule" ] if "cron" in e ]


def _add_row( lupin, cron ):
    """Put a switched-off row of no repo in the scratch registry, firing on `cron`."""
    path = lupin / job_registry.REGISTRY_FILE
    doc  = json.loads( path.read_text() )
    like = next( j for j in doc[ "jobs" ] if j[ "job" ] == "context-tick" )
    doc[ "jobs" ].append( { **like, "job": f"extra-{len( doc[ 'jobs' ] )}", "enabled_key": "no such switch", "cron_managed": False, "schedule": [ { "cron": cron } ] } )
    path.write_text( json.dumps( doc, indent=2 ) + "\n" )


def _titles( lupin ):
    return ini_io.read_value_from_disk( str( lupin / ob.INI_REL ), ob.TITLES_KEY ).split( ", " )


def test_busy_times_holds_hourly_listed_and_weekly_rows_and_leaves_out_an_every_minute_row():
    rows = [ { "schedule": [ { "cron": "30 10-11 * * *" }, { "after_boot_seconds": 1 } ] }, { "schedule": [ { "cron": "9,19 12 * * 1" } ] },
             { "schedule": [ { "cron": "* * * * *" } ] }, {} ]
    assert ob.busy_times( rows ) == { ( 10, 30 ), ( 11, 30 ), ( 12, 9 ), ( 12, 19 ) }


@pytest.mark.parametrize( "cron, busy, moved", [
    ( "17 11 * * *", set(),                          "17 11 * * *" ),      # a free template time is kept
    ( "17 11 * * *", { ( 11, 17 ) },                 "27 11 * * *" ),
    ( "57 11 * * 1", { ( 11, 57 ), ( 12, 7 ) },      "17 12 * * 1" ),      # the hour rolls over; the day fields stay
    ( "17 3 * * *",  set(),                          "0 10 * * *" ),       # before the waking hours
] )
def test_move_to_free_time_takes_the_first_free_time_in_the_waking_hours( cron, busy, moved ):
    row = { "job": "v", "schedule": [ { "cron": cron }, { "after_boot_seconds": 360 } ] }
    ob.move_to_free_time( row, busy )
    assert row[ "schedule" ] == [ { "cron": moved }, { "after_boot_seconds": 360 } ]


@pytest.mark.parametrize( "schedule", [ [], [ { "cron": "17 10-12 * * *" } ], [ { "cron": "0,30 11 * * *" } ], [ { "cron": "1 11 * * *" }, { "cron": "2 11 * * *" } ] ] )
def test_move_to_free_time_refuses_a_row_without_one_daily_time( schedule ):
    with pytest.raises( ob.OnboardRefused, match="one cron entry" ): ob.move_to_free_time( { "job": "v", "schedule": schedule }, set() )


EVERY_WAKING_MINUTE = { ( hour, minute ) for hour in range( 10, 23 ) for minute in range( 60 ) }


@pytest.mark.parametrize( "cron, busy, moved", [
    ( "47 22 * * *", { ( 22, 47 ), ( 22, 57 ) },                                   "0 10 * * *" ),      # the steps run out
    ( "17 23 * * *", set(),                                                        "0 10 * * *" ),      # a template past the waking hours
    ( "15 11 * * *", { ( h, m ) for h, m in EVERY_WAKING_MINUTE if m % 5 == 0 },   "1 10 * * *" ),      # every stepped time is taken
] )
def test_move_to_free_time_tries_every_waking_minute_once_the_steps_run_out( cron, busy, moved ):
    row = { "job": "v", "schedule": [ { "cron": cron } ] }
    ob.move_to_free_time( row, busy )
    assert row[ "schedule" ] == [ { "cron": moved } ]


def test_move_to_free_time_refuses_when_no_waking_minute_is_free():
    with pytest.raises( ob.OnboardRefused, match="every minute from 10:00 to 23:00 is taken" ):
        ob.move_to_free_time( { "job": "v", "schedule": [ { "cron": "47 22 * * *" } ] }, EVERY_WAKING_MINUTE )


def test_the_vector_refresh_starts_at_a_time_no_other_row_fires_at( world ):
    lupin, _ = world
    rc, out = _onboard( lupin )
    assert rc == ob.EXIT_OK, out
    others = [ j for j in _registry_rows( lupin ) if j[ "job" ] != "vector-refresh-demo" ]
    minute, hour = _vector_cron( lupin )[ 0 ].split()[ :2 ]
    assert ( int( hour ), int( minute ) ) not in ob.busy_times( others )


def test_an_hourly_row_at_the_next_candidate_is_stepped_over( world ):
    """An hourly row on the time the run would otherwise take makes it take another."""
    lupin, _ = world
    rc, out = _onboard( lupin, list( ARGS ) + [ "--dry-run" ] )
    assert rc == ob.EXIT_OK, out
    first = _lines( out, "start time: vector-refresh-demo: cron " )[ 0 ]
    minute, hour = first.split()[ :2 ]
    _add_row( lupin, f"{minute} {int( hour ) - 1}-{hour} * * *" )
    rc, out = _onboard( lupin )
    assert rc == ob.EXIT_OK, out
    assert _vector_cron( lupin )[ 0 ] != first


def test_onboarding_is_refused_and_writes_nothing_when_no_start_time_is_free( world ):
    lupin, _ = world
    _add_row( lupin, "* 10-22 * * *" )                                        # every minute: left out
    _add_row( lupin, "0-58 10-22 * * *" )
    _add_row( lupin, "59 10-22 * * *" )
    before = _snapshot( lupin )
    rc, out = _onboard( lupin )
    assert rc == ob.EXIT_REFUSED and "is taken in" in out and _snapshot( lupin ) == before


def test_the_stale_set_title_is_listed_once_with_the_repo_prefix( world ):
    lupin, _ = world
    before = _titles( lupin )
    rc, out = _onboard( lupin )
    assert rc == ob.EXIT_OK, out
    assert _titles( lupin ) == before + [ "[DEMO] reuse vector set is stale" ]
    assert "done: [DEMO] reuse vector set is stale is listed" in out


def test_a_configured_prefix_names_the_title_and_one_already_listed_is_not_added_again( world ):
    lupin, _ = world
    before = _titles( lupin )
    rc, out = _onboard( lupin, list( ARGS ) + [ "--set", "filed title prefix=[UHW]" ] )
    assert rc == ob.EXIT_OK, out
    assert _titles( lupin ) == before


@pytest.mark.parametrize( "old, new, extra, said", [
    ( None, None, [ "--set", "filed title prefix=[A,B]" ], "holds a comma" ),
    ( "task approval self-closing titles that mint queued", "task approval gone", [], "has no key" ),
] )
def test_a_title_that_cannot_be_listed_refuses_before_any_write( world, old, new, extra, said ):
    lupin, _ = world
    ini = lupin / ob.INI_REL
    if old: ini.write_text( ini.read_text().replace( f"\n{old}", f"\n{new}" ) )
    before = _snapshot( lupin )
    rc, out = _onboard( lupin, list( ARGS ) + extra )
    assert rc == ob.EXIT_REFUSED and said in out and _snapshot( lupin ) == before


def test_the_dry_run_and_the_host_dry_run_show_the_start_time_and_the_title( world ):
    lupin, demo = world
    rc, out = _onboard( lupin, list( ARGS ) + [ "--dry-run" ] )
    assert rc == ob.EXIT_OK, out
    assert _lines( out, "self-closing title: " ) == [ "[DEMO] reuse vector set is stale" ]
    planned = _lines( out, "start time: " )
    assert len( planned ) == 1 and planned[ 0 ].startswith( "vector-refresh-demo: cron " )
    assert _onboard( lupin )[ 0 ] == ob.EXIT_OK
    rc, out = _host( lupin, demo, "--dry-run" )
    assert rc == ob.EXIT_OK, out
    assert _lines( out, "start time: " ) == planned and _lines( out, "self-closing title: " ) == [ "[DEMO] reuse vector set is stale (listed)" ]


def _set_title_line( lupin, change ):
    """Rewrite the title list's line in the scratch INI as `change` says."""
    ini   = lupin / ob.INI_REL
    lines = ini.read_text().split( "\n" )
    at    = ini_io.locate_key( str( ini ), ob.TITLES_KEY ).index
    lines[ at:at + 1 ] = change( lines[ at ] )
    ini.write_text( "\n".join( lines ) )


@pytest.mark.parametrize( "change", [
    lambda line: [ line, "    [Z] reuse vector set is stale" ],
    lambda line: [ line, "", "# a comment", "\t, [Z] reuse vector set is stale" ],
] )
def test_a_title_list_on_two_lines_refuses_before_any_write( world, change ):
    lupin, _ = world
    _set_title_line( lupin, change )
    before = _snapshot( lupin )
    rc, out = _onboard( lupin )
    assert rc == ob.EXIT_REFUSED and "continues on a second line" in out and _snapshot( lupin ) == before


def test_a_title_key_defined_twice_refuses_before_any_write( world ):
    lupin, _ = world
    _set_title_line( lupin, lambda line: [ line, line ] )
    before = _snapshot( lupin )
    rc, out = _onboard( lupin )
    assert rc == ob.EXIT_REFUSED and "is defined 2 times" in out and _snapshot( lupin ) == before


@pytest.mark.parametrize( "change, said", [
    ( lambda line: [ f"{ob.TITLES_KEY} =" ],                   "(NOT listed in" ),
    ( lambda line: [ "" ],                                     "(NOT listed in" ),
    ( lambda line: [ f"{ob.TITLES_KEY} =", "    [Z] stale" ],  "(not checked: " ),
] )
def test_the_host_dry_run_says_when_the_title_is_not_listed( world, change, said ):
    lupin, demo = world
    assert _onboard( lupin )[ 0 ] == ob.EXIT_OK
    _set_title_line( lupin, change )
    rc, out = _host( lupin, demo, "--dry-run" )
    assert rc == ob.EXIT_OK, out
    assert _lines( out, "self-closing title: " )[ 0 ].startswith( f"[DEMO] reuse vector set is stale {said}" )
