"""
An agy updated to an unlisted version leaves one tagged message in each caller's log.

One test per caller of the version check. The agy binary is a real script, found on the search
path, that reports a version nobody has read. So the subprocess, the check and each caller's own
error handling all run. The two scheduled jobs write to standard output and error, which their
cron lines append to the job's log. Venue: :7999-eligible.
"""
import io
import os

import pytest

from cosa.orchestration.agy import runtime as agy_runtime
from cosa.repo.doc_lint import burn_down_rewrite
from cosa.repo.doc_lint import harness_cli
from cosa.repo.doc_lint import model_transport as mt
from cosa.repo.duplicate_check import judge
from cosa.repo.symindex import candidate_build as cb
from cosa.repo.symindex import vector_refresh as vr
from lupin_mcp import duplicate_check_daily as dd

from test_doc_lint_agy_transport import cli_args, write_pairs
from test_vector_refresh import ConfigFor, world  # noqa: F401  (world is a fixture)

TAG     = "[AGY-UNKNOWN-VERSION]"
UNREAD  = "9.9.9"


def assert_tagged_once( log ):
    """Ensures: the log carries the tag once, with the new version, the known list and the steps."""
    assert log.count( TAG ) == 1, log
    for words in ( UNREAD, ", ".join( agy_runtime.KNOWN_AGY_VERSIONS ), "src/docs/agy-accept-a-new-version.md",
                   "REAL_STDOUT_<version>", "KNOWN_AGY_VERSIONS in src/cosa/orchestration/agy/runtime.py" ):
        assert words in log


@pytest.fixture( autouse=True )
def new_agy( tmp_path, monkeypatch ):
    """An agy on the search path that reports an unread version; its other commands fail."""
    folder = tmp_path / "bin"
    folder.mkdir()
    path = folder / "agy"
    path.write_text( f'#!/bin/sh\n[ "$1" = "--version" ] && {{ echo {UNREAD}; exit 0; }}\necho "changed listing" >&2; exit 1\n' )
    path.chmod( 0o755 )
    monkeypatch.setenv( "PATH", f"{folder}{os.pathsep}{os.environ[ 'PATH' ]}" )
    yield str( path )
    mt.configure_claude()


def test_the_duplicate_check_job_logs_the_tag( tmp_path, monkeypatch, capsys ):
    monkeypatch.setattr( dd.proof_cli.chs, "checkout_model_transport", lambda root=None, config=None: "agy" )
    monkeypatch.setattr( dd.proof_cli.chs, "model_id", lambda key, config=None: "judge-model" )
    root = tmp_path / "lupin"                                    # a run with no job name is taken only for Lupin's folder
    root.mkdir()
    code = dd.main( [ "--ceiling", "5", "--root", str( root ), "--claude-cli-path", "/bin/true" ], environ={} )
    said = capsys.readouterr()
    assert code == 1
    assert_tagged_once( said.out + said.err )


def agy_repo( monkeypatch ):
    """Ensures: the purpose-line writer's settings name agy and a model."""
    monkeypatch.setattr( cb.sp, "build_config", lambda: ConfigFor() )
    monkeypatch.setattr( cb.sp, "main_checkout", lambda root: root )
    monkeypatch.setattr( cb.chs, "repo_model_transport", lambda config, name: "agy" )
    monkeypatch.setattr( cb.chs, "model_id", lambda key, config=None: "writer-model" )


def test_the_vector_refresh_job_logs_the_tag( world, monkeypatch ):
    agy_repo( monkeypatch )
    out, err = io.StringIO(), io.StringIO()                       # main binds its default streams at import, so they are handed in
    code = vr.main( [ "--root", str( world[ "root" ] ) ], environ={}, enabled_fn=lambda: True, counts_fn=lambda: {}, out=out, err=err )
    assert code == vr.EXIT_NAMED
    assert_tagged_once( out.getvalue() + err.getvalue() )


def test_the_candidate_build_command_prints_the_tag( world, monkeypatch, capsys ):
    agy_repo( monkeypatch )
    code = cb.main( [ "--root", str( world[ "root" ] ) ], environ={} )
    said = capsys.readouterr()
    assert code == 2
    assert_tagged_once( said.out + said.err )


def test_the_doc_lint_harness_prints_the_tag( tmp_path, capsys ):
    write_pairs( tmp_path )
    code = harness_cli.main( cli_args( tmp_path, "--transport", "agy" ) )
    said = capsys.readouterr()
    assert code == 2
    assert_tagged_once( said.out + said.err )


def test_the_burn_down_rewrite_raises_with_the_tag( tmp_path, monkeypatch, new_agy ):
    for name in ( "source.py", "findings.txt", "rules.txt" ): ( tmp_path / name ).write_text( "x = 1\n" )
    monkeypatch.setattr( burn_down_rewrite, "folder_refusal", lambda: None )
    monkeypatch.setenv( "AGY_BIN", new_agy )
    with pytest.raises( ValueError ) as refused:
        burn_down_rewrite.rewrite_one( [ "m", str( tmp_path / "source.py" ), str( tmp_path / "findings.txt" ), str( tmp_path / "out.py" ), str( tmp_path / "rules.txt" ) ] )
    assert_tagged_once( str( refused.value ) )


def test_a_new_version_that_also_changed_the_model_list_is_still_named_by_its_version( new_agy ):
    with pytest.raises( ValueError ) as refused:
        judge.AgyBackend( new_agy, models={ "judge-model": "agy-name" } )
    assert_tagged_once( str( refused.value ) )
    assert mt.TRANSPORT == "claude" and mt.AGY_PIN is None
