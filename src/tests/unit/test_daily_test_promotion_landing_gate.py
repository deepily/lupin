"""
The landing gate: a new code tip reaches the test VM only at a fixed window.

Rick ruled on 2 December 2026 to promote at 10:00, 13:00, 16:00 and 19:00 Eastern instead of hourly. A docs-only tip
is never promoted. The gate runs against a real git repository in tmp_path. So the changed paths come from the same
`git diff` the watcher's call reads, and the landing time from the branch's real reflog.
"""
import datetime
import io
import json
import os
import pathlib
import subprocess
import zoneinfo
from contextlib import redirect_stdout

import pytest

from cosa.config.configuration_manager import MissingConfigKeyError
from lupin_mcp import daily_test_promotion as dtp

GIT_ENV   = { "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@example.com", "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@example.com" }
REAL_ROOT = os.environ.get( "LUPIN_ROOT", os.getcwd() )      # the checkout whose job registry ships
ZONE      = zoneinfo.ZoneInfo( "America/New_York" )
WINDOWS   = ( ( 10, 0 ), ( 13, 0 ), ( 16, 0 ), ( 19, 0 ) )
DAY       = datetime.date( 2026, 12, 3 )


def at( clock, day=DAY ):
    """Epoch seconds of an HH:MM or HH:MM:SS clock time in New York on day."""
    parts = [ int( part ) for part in clock.split( ":" ) ] + [ 0 ]
    return int( datetime.datetime( day.year, day.month, day.day, parts[ 0 ], parts[ 1 ], parts[ 2 ], tzinfo=ZONE ).timestamp() )


YESTERDAY = DAY - datetime.timedelta( days=1 )
EARLY     = at( "08:00", YESTERDAY )      # well before every window the tests look at


class Repo:
    """A repository on wip-x whose first commit holds a code file and a doc, landed long ago."""

    def __init__( self, root ):
        self.root = str( root )
        self.git( "init", "-q", "-b", "wip-x" )
        self.write( "src/cosa/app.py", "x = 1\n" )
        self.write( "src/docs/guide.md", "one\n" )
        self.first = self.commit( "one" )

    def git( self, *args, when=EARLY ):
        env = { **os.environ, **GIT_ENV, "GIT_COMMITTER_DATE": f"@{when}", "GIT_AUTHOR_DATE": f"@{when}" }
        return subprocess.run( [ "git", *args ], cwd=self.root, check=True, capture_output=True, text=True, env=env ).stdout.strip()

    def write( self, rel, text ):
        path = os.path.join( self.root, rel )
        os.makedirs( os.path.dirname( path ), exist_ok=True )
        with open( path, "w" ) as f: f.write( text )

    def commit( self, message, *rels, when=EARLY ):
        for rel in rels or ( "-A", ): self.git( "add", rel )
        self.git( "commit", "-q", "--allow-empty", "-m", message, when=when )
        return self.git( "rev-parse", "HEAD" )


class Config:
    """The configuration manager's two members the gate reads."""

    config_block_id = "test"

    def __init__( self, **keys ):
        self.keys = { "app timezone": "America/New_York", dtp.WINDOWS_KEY: "10:00, 13:00, 16:00, 19:00", **keys }

    def get_required( self, key ):
        if key not in self.keys: raise MissingConfigKeyError( key, self.config_block_id, None )
        return self.keys[ key ]


@pytest.fixture
def repo( tmp_path ):
    return Repo( tmp_path )


def _gate( repo, state, now=None, branch="wip-x", **kw ):
    """Ensures: returns landing_gate's answer at now, or 10:00 on the test day when now is None."""
    return dtp.landing_gate( repo.root, branch, state, at( "10:00" ) if now is None else now, ZONE, WINDOWS, **kw )


# ── is_docs_only ──────────────────────────────────────────────────────────────

@pytest.mark.parametrize( "path", [
    "src/docs/wiki/capabilities/x.md", "src/docs/a.png", "src/rnd/v0.2/plan.md", "src/cosa/rnd/note.md",
    "io/tmp/brief.md", "history/2026-11-history.md", "todo-history/a.md", "src/cosa/history/b.md",
    "history.md", "TODO.md", "src/cosa/history.md",
] )
def test_every_named_docs_path_is_docs_only( path ):
    assert dtp.is_docs_only( path ) is True


@pytest.mark.parametrize( "path", [
    "README.md", "src/cosa/README.md", "src/lupin_mcp/x.py", "src/conf/lupin-app.ini", "iox/a.md",
    "src/docsy/a.md", "src/scripts/bounce-watcher.sh", "CLAUDE.md", "history.md.bak",
] )
def test_anything_else_is_not( path ):
    assert dtp.is_docs_only( path ) is False


# ── parse_windows and window_bounds ──────────────────────────────────────────

def test_the_windows_are_read_as_sorted_hours_and_minutes():
    assert dtp.parse_windows( "19:00, 10:00,13:30 , 16:05" ) == ( ( 10, 0 ), ( 13, 30 ), ( 16, 5 ), ( 19, 0 ) )
    assert dtp.parse_windows( "7:00" ) == ( ( 7, 0 ), )


@pytest.mark.parametrize( "text", [ "", " , ", "10", "25:00", "10:60", "a:b", "10:00, 10:00", "10:00 13:00", "-1:00", "10:5" ] )
def test_a_window_list_that_does_not_read_cleanly_is_refused( text ):
    with pytest.raises( ValueError, match=dtp.WINDOWS_KEY ):
        dtp.parse_windows( text )


@pytest.mark.parametrize( "now, last, next_", [
    ( at( "10:00" ),    at( "10:00" ),            at( "13:00" ) ),
    ( at( "10:30" ),    at( "10:00" ),            at( "13:00" ) ),
    ( at( "12:59:59" ), at( "10:00" ),            at( "13:00" ) ),
    ( at( "09:00" ),    at( "19:00", YESTERDAY ), at( "10:00" ) ),
    ( at( "19:00" ),    at( "19:00" ),            at( "10:00", DAY + datetime.timedelta( days=1 ) ) ),
    ( at( "23:59" ),    at( "19:00" ),            at( "10:00", DAY + datetime.timedelta( days=1 ) ) ),
] )
def test_the_last_window_is_at_or_before_now_and_the_next_is_after_it( now, last, next_ ):
    assert dtp.window_bounds( now, ZONE, WINDOWS ) == ( last, next_ )


def test_one_window_a_day_reaches_back_to_yesterday_and_on_to_tomorrow():
    assert dtp.window_bounds( at( "12:00" ), ZONE, ( ( 13, 0 ), ) ) == ( at( "13:00", YESTERDAY ), at( "13:00" ) )


def test_the_windows_follow_the_zone_across_the_clock_change():
    sunday = datetime.date( 2026, 11, 1 )      # New York falls back at 02:00
    assert dtp.window_bounds( at( "11:00", sunday ), ZONE, WINDOWS ) == ( at( "10:00", sunday ), at( "13:00", sunday ) )


# ── landed_at ────────────────────────────────────────────────────────────────

def test_the_landing_time_is_when_the_branch_moved_not_the_commit_date( repo ):
    repo.git( "checkout", "-q", "-b", "side" )
    side = repo.commit( "made on a seat at 09:00", when=at( "09:00" ) )
    repo.git( "checkout", "-q", "wip-x" )
    repo.git( "merge", "-q", "--ff-only", "side", when=at( "11:00" ) )      # a fast-forward keeps the commit's 09:00 date
    assert dtp.landed_at( repo.root, "wip-x", side ) == at( "11:00" )


def test_with_no_reflog_the_commit_date_is_the_landing_time( repo ):
    tip = repo.commit( "two", when=at( "11:00" ) )
    os.remove( os.path.join( repo.root, ".git", "logs", "refs", "heads", "wip-x" ) )
    assert dtp.landed_at( repo.root, "wip-x", tip ) == at( "11:00" )


def test_a_reflog_whose_newest_entry_is_another_commit_is_not_believed( repo ):
    tip = repo.commit( "two", when=at( "11:00" ) )
    later = repo.commit( "three", when=at( "12:00" ) )
    pathlib.Path( repo.root, ".git", "refs", "heads", "wip-x" ).write_text( tip + "\n" )      # moved with no reflog entry
    assert repo.git( "rev-parse", "wip-x" ) == tip and later != tip
    assert dtp.landed_at( repo.root, "wip-x", tip ) == at( "11:00" )


# ── landing_gate: the windows (the row's acceptance cases) ──────────────────────

def test_a_tip_landing_at_10_30_waits_for_13_00( repo ):
    tip = repo.commit( "code", when=at( "10:30" ) )
    state = { "last_promoted_sha": repo.first }
    verdict, sha, left, detail = _gate( repo, state, now=at( "10:31" ) )
    assert ( verdict, sha, left ) == ( dtp.GATE_WAIT, tip, at( "13:00" ) - at( "10:31" ) )
    assert "10:30" in detail and "13:00" in detail
    assert _gate( repo, state, now=at( "12:59:59" ) )[ :3 ] == ( dtp.GATE_WAIT, tip, 1 )
    assert _gate( repo, state, now=at( "13:00" ) )[ :3 ] == ( dtp.GATE_PROMOTE, tip, 0 )


def test_a_tip_landing_at_12_59_is_promoted_at_13_00( repo ):
    tip = repo.commit( "code", when=at( "12:59" ) )
    assert _gate( repo, {}, now=at( "12:59:30" ) )[ :3 ] == ( dtp.GATE_WAIT, tip, 30 )
    assert _gate( repo, {}, now=at( "13:00" ) )[ :3 ] == ( dtp.GATE_PROMOTE, tip, 0 )


def test_a_tip_landing_exactly_at_a_window_is_promoted_at_that_window( repo ):
    tip = repo.commit( "code", when=at( "13:00" ) )
    assert _gate( repo, {}, now=at( "13:00" ) )[ :3 ] == ( dtp.GATE_PROMOTE, tip, 0 )


def test_a_host_that_slept_through_the_window_promotes_at_its_first_poll( repo ):
    tip = repo.commit( "code", when=at( "12:00" ) )
    assert _gate( repo, {}, now=at( "14:00" ) )[ :3 ] == ( dtp.GATE_PROMOTE, tip, 0 )


def test_before_the_first_window_the_evening_window_of_yesterday_is_the_last( repo ):
    late = repo.commit( "after yesterday's last window", when=at( "20:00", YESTERDAY ) )
    assert _gate( repo, {}, now=at( "09:00" ) )[ :3 ] == ( dtp.GATE_WAIT, late, at( "10:00" ) - at( "09:00" ) )
    assert _gate( repo, {}, now=at( "10:00" ) )[ 0 ] == dtp.GATE_PROMOTE


def test_a_fast_forward_at_10_30_of_a_commit_made_at_09_00_waits( repo ):
    repo.git( "checkout", "-q", "-b", "side" )
    side = repo.commit( "made at 09:00", when=at( "09:00" ) )
    repo.git( "checkout", "-q", "wip-x" )
    repo.git( "merge", "-q", "--ff-only", "side", when=at( "10:30" ) )
    assert _gate( repo, {}, now=at( "11:00" ) )[ :2 ] == ( dtp.GATE_WAIT, side )


# ── landing_gate: docs-only and the stored sha ─────────────────────────────────

def test_a_docs_only_change_since_the_last_promotion_is_skipped_even_between_windows( repo ):
    repo.write( "src/docs/guide.md", "two\n" )
    repo.write( "TODO.md", "- a\n" )
    tip = repo.commit( "docs", when=at( "10:30" ) )
    verdict, sha, left, detail = _gate( repo, { "last_promoted_sha": repo.first }, now=at( "10:31" ) )
    assert ( verdict, sha, left ) == ( dtp.GATE_SKIP, tip, 0 )
    assert "2 path(s)" in detail and repo.first[ :12 ] in detail


def test_code_anywhere_in_the_range_is_promoted_even_when_the_tip_is_docs( repo ):
    repo.write( "src/cosa/app.py", "x = 2\n" )
    repo.commit( "code" )
    repo.write( "src/docs/guide.md", "two\n" )
    repo.commit( "docs on top" )
    assert _gate( repo, { "last_promoted_sha": repo.first } )[ 0 ] == dtp.GATE_PROMOTE


def test_an_empty_range_is_promoted_and_left_to_the_run( repo ):
    repo.commit( "empty" )
    assert _gate( repo, { "last_promoted_sha": repo.first } )[ 0 ] == dtp.GATE_PROMOTE


def test_the_stored_sha_equal_to_the_tip_is_promoted_and_left_to_the_run( repo ):
    assert _gate( repo, { "last_promoted_sha": repo.first } )[ 0 ] == dtp.GATE_PROMOTE


def test_an_unreadable_diff_is_promoted( repo ):
    def broken( root, base, head ):
        raise RuntimeError( "git diff failed" )
    repo.write( "src/docs/guide.md", "two\n" )
    repo.commit( "docs" )
    assert _gate( repo, { "last_promoted_sha": repo.first }, changed_fn=broken )[ 0 ] == dtp.GATE_PROMOTE


def test_a_stored_sha_git_does_not_know_is_promoted( repo ):
    assert _gate( repo, { "last_promoted_sha": "f" * 40 } )[ 0 ] == dtp.GATE_PROMOTE


def test_a_recent_deploy_no_longer_holds_a_tip_that_landed_before_the_window( repo ):
    tip = repo.commit( "code", when=at( "09:00" ) )
    assert _gate( repo, { "last_promoted_at": at( "09:59" ) }, now=at( "10:00" ) )[ :2 ] == ( dtp.GATE_PROMOTE, tip )


# ── the branch pin ──────────────────────────────────────────────────────────

def _stray( repo ):
    """A wip-* branch newer than the working branch, as a seat's leftover would be."""
    repo.git( "branch", "wip-zzz-stray" )
    repo.git( "checkout", "-q", "wip-zzz-stray" )
    stray = repo.commit( "stray", when=at( "09:00" ) )
    repo.git( "checkout", "-q", "wip-x" )
    return stray


def test_current_is_the_branch_the_checkout_has_out_and_a_newer_stray_wip_branch_is_not_promoted( repo ):
    stray = _stray( repo )
    assert dtp.pick_sha( repo.root, dtp.BRANCH_CURRENT ) == ( "wip-x", repo.first )
    verdict, sha, _, _ = _gate( repo, {}, branch=dtp.BRANCH_CURRENT )
    assert ( verdict, sha ) == ( dtp.GATE_PROMOTE, repo.first ) and sha != stray


def test_a_named_branch_is_taken_as_named( repo ):
    stray = _stray( repo )
    assert dtp.pick_sha( repo.root, "wip-zzz-stray" ) == ( "wip-zzz-stray", stray )


def test_auto_is_refused_rather_than_guessed( repo ):
    _stray( repo )
    with pytest.raises( RuntimeError, match="--branch auto" ):
        dtp.pick_sha( repo.root, "auto" )


def test_a_detached_head_names_no_branch_and_is_refused( repo ):
    repo.git( "checkout", "-q", "--detach" )
    with pytest.raises( RuntimeError, match="no current branch" ):
        dtp.pick_sha( repo.root, dtp.BRANCH_CURRENT )


def test_a_missing_named_branch_is_refused_by_name( repo ):
    with pytest.raises( RuntimeError, match="branch no-such-branch does not exist" ):
        dtp.landing_gate( repo.root, "no-such-branch", {}, at( "10:00" ), ZONE, WINDOWS )


# ── the command line ───────────────────────────────────────────────────────

def _main( repo, *argv, config=None ):
    out = io.StringIO()
    with redirect_stdout( out ):
        code = dtp.main( [ "--landing-gate", *argv ], environ={ "LUPIN_ROOT": repo.root, dtp.CONFIG_ENV: "set" }, config=config or Config() )
    return code, out.getvalue().strip()


def test_the_command_line_reads_the_job_folder_and_the_windows_key_and_prints_one_line( repo ):
    folder = os.path.join( repo.root, "io", "jobs", dtp.JOB )
    os.makedirs( folder )
    with open( os.path.join( folder, "state.json" ), "w" ) as f: json.dump( { "last_promoted_sha": repo.first }, f )
    repo.write( "src/cosa/app.py", "x = 3\n" )
    tip = repo.commit( "code", "src/cosa/app.py", when=at( "10:30" ) )
    code, line = _main( repo, "--now", str( at( "11:00" ) ) )
    assert code == 0
    assert line.split( " ", 3 )[ :3 ] == [ dtp.GATE_WAIT, tip, str( at( "13:00" ) - at( "11:00" ) ) ]
    code, line = _main( repo, "--now", str( at( "11:00" ) ), config=Config( **{ dtp.WINDOWS_KEY: "11:00" } ) )
    assert line.split( " ", 3 )[ :3 ] == [ dtp.GATE_PROMOTE, tip, "0" ]


def test_the_command_line_takes_the_current_branch_by_default( repo ):
    _stray( repo )
    code, line = _main( repo, "--now", str( at( "10:00" ) ) )
    assert code == 0 and line.split()[ :2 ] == [ dtp.GATE_PROMOTE, repo.first ]


def test_the_command_line_without_now_uses_the_clock( repo ):
    code, line = _main( repo )
    assert code == 0 and line.split()[ 0 ] == dtp.GATE_PROMOTE


@pytest.mark.parametrize( "argv, config, says", [
    ( [ "--branch", "auto" ],     None,                                           "--branch auto" ),
    ( [ "--branch", "nope" ],     None,                                           "branch nope does not exist" ),
    ( [],                         Config( **{ dtp.WINDOWS_KEY: "ten o'clock" } ), dtp.WINDOWS_KEY ),
    ( [],                         Config( **{ "app timezone": "Not/AZone" } ),    "Not/AZone" ),
] )
def test_a_gate_that_cannot_decide_prints_a_refusal_and_exits_0( repo, argv, config, says ):
    code, line = _main( repo, *argv, config=config )
    verdict, sha, left, detail = line.split( " ", 3 )
    assert ( code, verdict, sha, left ) == ( 0, dtp.GATE_REFUSE, "-", "0" ) and says in detail


def test_a_missing_windows_key_is_a_refusal( repo ):
    config = Config()
    del config.keys[ dtp.WINDOWS_KEY ]
    code, line = _main( repo, config=config )
    assert line.split()[ 0 ] == dtp.GATE_REFUSE and dtp.WINDOWS_KEY in line


def test_with_no_config_the_gate_reads_the_configuration_manager( repo, monkeypatch ):
    import cosa.config.configuration_manager as manager
    monkeypatch.setattr( manager, "ConfigurationManager", lambda env_var_name, silent, mute_splainer: Config( **{ dtp.WINDOWS_KEY: "09:00" } ) )
    out = io.StringIO()
    with redirect_stdout( out ):
        dtp.main( [ "--landing-gate", "--now", str( at( "09:30" ) ) ], environ={ "LUPIN_ROOT": repo.root, dtp.CONFIG_ENV: "set" } )
    assert out.getvalue().split()[ 0 ] == dtp.GATE_PROMOTE


def test_a_caller_without_the_config_variable_gets_the_registry_settings_first( repo, monkeypatch ):
    real = dtp.jr.load_registry( REAL_ROOT )
    monkeypatch.setattr( dtp.jr, "load_registry", lambda root: real )
    environ = { "LUPIN_ROOT": repo.root }
    with redirect_stdout( io.StringIO() ):
        dtp.main( [ "--landing-gate", "--now", str( at( "10:00" ) ) ], environ=environ, config=Config() )
    assert environ[ dtp.CONFIG_ENV ] == real[ "defaults" ][ "run_env" ][ dtp.CONFIG_ENV ], "the watcher passes only LUPIN_ROOT"
    assert environ[ "PYTHONPATH" ] == repo.root + "/src"


def test_a_caller_that_names_the_config_keeps_it( repo ):
    environ = { "LUPIN_ROOT": repo.root, dtp.CONFIG_ENV: "mine" }
    with redirect_stdout( io.StringIO() ):
        dtp.main( [ "--landing-gate", "--now", str( at( "10:00" ) ) ], environ=environ, config=Config() )
    assert environ == { "LUPIN_ROOT": repo.root, dtp.CONFIG_ENV: "mine" }


def test_the_gate_writes_nothing( repo ):
    before = repo.git( "status", "--porcelain", "--ignored" )
    _main( repo, "--now", str( at( "10:00" ) ) )
    assert repo.git( "status", "--porcelain", "--ignored" ) == before


def test_the_windows_key_is_in_the_configuration_with_an_explainer_and_reads_as_rick_ruled():
    root = pathlib.Path( os.environ.get( "LUPIN_ROOT", os.getcwd() ) ) / "src" / "conf"
    for name in ( "lupin-app" + ".ini", "lupin-app-splainer.ini" ):
        lines = [ line for line in ( root / name ).read_text().splitlines() if line.split( "=" )[ 0 ].strip() == dtp.WINDOWS_KEY ]
        assert len( lines ) == 1, f"{name} defines {dtp.WINDOWS_KEY} once"
        if name.startswith( "lupin-app." ): assert dtp.parse_windows( lines[ 0 ].split( "=", 1 )[ 1 ] ) == WINDOWS
