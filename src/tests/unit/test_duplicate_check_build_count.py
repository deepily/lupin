"""
Tests for the duplicate count of one finished build's saved versions.
"""

import json
import pathlib
import subprocess

import pytest

from cosa.repo.symindex import model_server_power as msp
from lupin_mcp import duplicate_check_build_count as bc

SOURCE = '''
def first( rows ):
    """One."""
    out = []
    for r in rows:
        if r not in out: out.append( r )
    return out


def second( rows ):
    """Two."""
    seen = []
    for r in rows:
        if r not in seen: seen.append( r )
    return seen


def outer( rows ):
    """Three."""
    def inner( values ):
        """Four."""
        total = 0
        for v in values:
            total += v * 2
        return total
    return inner( rows ) + len( rows )
'''


class Backend:
    """A call counter standing in for the daily check's counting backend."""
    calls = 0


def make_client_folder( tmp_path, text=SOURCE ):
    """Write one client file under tmp_path and return the folder."""
    folder = tmp_path / bc.CLIENT_PATH
    folder.mkdir( parents=True )
    ( folder / "rows.py" ).write_text( text, encoding="utf-8" )
    return folder


def judge_that_flags( *name_pairs ):
    """Return a judge_all stand-in ruling each named pair duplicate, one call a definition."""
    def judge_all( judged, all_defs, cfg, wiring, slot, skip_breaching ):
        by_name = { d[ "name" ]: d[ "id" ] for d in all_defs }
        wiring[ "backend" ].calls += len( judged )
        return { "verdicts": [ { "id": by_name[ a ], "candidate": by_name[ b ], "verdict": "duplicate" } for a, b in name_pairs ], "unjudged": [] }
    return judge_all


def test_client_files_refuses_an_empty_version( tmp_path ):
    with pytest.raises( ValueError, match="no client file" ):
        bc.client_files( tmp_path )


def passes_that_flag( *per_pass ):
    """Return a judge_all stand-in giving each pass its own flagged name pairs."""
    return lambda *a, **k: judge_that_flags( *per_pass[ a[ 4 ] ] )( *a, **k )


def test_count_takes_a_pair_two_passes_find_and_lists_one_found_once( tmp_path, monkeypatch ):
    folder = make_client_folder( tmp_path )
    same, once, part = ( "first", "second" ), ( "first", "outer" ), ( "outer.<locals>.inner", "outer" )
    monkeypatch.setattr( bc.pipeline, "judge_all", passes_that_flag( [ same, part ], [ same, once ], [] ) )
    report = bc.count_version( folder, { "backend": Backend() }, { "min_nodes": 1 }, clock=lambda: 0.0 )
    ends   = lambda pair: sorted( side.split()[ -1 ] for side in pair )
    assert [ ends( p ) for p in report[ "pairs" ] ] == [ [ "first", "second" ] ]
    assert [ ( ends( u[ "pair" ] ), u[ "passes" ] ) for u in report[ "unsettled" ] ] == [ ( [ "first", "outer" ], 1 ) ]
    assert [ ends( p ) for p in report[ "nested_pairs" ] ] == [ [ "outer", "outer.<locals>.inner" ] ]
    assert report[ "surplus" ] == 1
    assert [ p[ "pairs_found" ] for p in report[ "passes" ] ] == [ 1, 2, 0 ]
    assert [ p[ "judge_calls" ] for p in report[ "passes" ] ] == [ 4, 4, 4 ]
    assert report[ "below_min" ] == 0
    assert report[ "complete" ] is True
    assert report[ "rule" ] == bc.RULE


def test_count_says_when_a_pass_left_a_function_unjudged( tmp_path, monkeypatch ):
    make_client_folder( tmp_path )
    monkeypatch.setattr( bc.pipeline, "judge_all", lambda *a, **k: { "verdicts": [], "unjudged": [ { "id": "x" } ] } )
    wiring_for = lambda *a: ( { "backend": Backend() }, { "min_nodes": 1, "config_sha": "s", "model_id": "m" } )
    assert bc.main( [ "--run-dir", str( tmp_path ), "--cli-path", "c" ], wiring_for, lambda line: None ) == 2
    assert ( tmp_path / bc.REPORT_NAME.format( version=bc.STANDING ) ).exists()


def git( repo, *args ):
    """Run git in repo and return its output."""
    return subprocess.run( [ "git", "-C", str( repo ), *args ], check=True, capture_output=True, text=True ).stdout.strip()


def saved_tree( repo, text ):
    """Stage one version of the client and return its tree id, committing nothing."""
    ( repo / bc.CLIENT_PATH / "rows.py" ).write_text( text, encoding="utf-8" )
    git( repo, "add", "." )
    return git( repo, "write-tree" )


def test_main_writes_one_report_for_each_version( tmp_path, monkeypatch ):
    repo = tmp_path / "repo"
    make_client_folder( repo )
    git( repo, "init", "-q" )
    before, after = saved_tree( repo, SOURCE ), saved_tree( repo, SOURCE.split( "def second" )[ 0 ] )
    seen = []

    def judge_all( judged, all_defs, *rest, **kwargs ):
        seen.append( sorted( d[ "name" ] for d in all_defs ) )
        pairs = [ ( "first", "second" ) ] if "second" in seen[ -1 ] else []
        return judge_that_flags( *pairs )( judged, all_defs, *rest, **kwargs )

    monkeypatch.setattr( bc.pipeline, "judge_all", judge_all )
    lines, run_dir = [], tmp_path / "run"
    run_dir.mkdir()
    wiring_for = lambda root, cli_path, parallel: ( { "backend": Backend() }, { "min_nodes": 1, "config_sha": "s", "model_id": "m" } )
    argv       = [ "--run-dir", str( run_dir ), "--repo", str( repo ), "--commit", before, "--commit", after, "--cli-path", "c" ]
    assert bc.main( argv, wiring_for, lines.append ) == 0
    counts = { v: len( json.loads( ( run_dir / bc.REPORT_NAME.format( version=v ) ).read_text() )[ "pairs" ] ) for v in ( before, after ) }
    assert counts == { before: 1, after: 0 }
    assert len( lines ) == 2
    with pytest.raises( FileExistsError ):
        bc.main( argv, wiring_for, lines.append )


@pytest.mark.parametrize( "extra", [ [ "--commit", "a" ], [ "--passes", "2" ] ] )
def test_main_refuses_bad_arguments( tmp_path, extra ):
    with pytest.raises( SystemExit ):
        bc.main( [ "--run-dir", str( tmp_path ), "--cli-path", "c", *extra ] )


def test_export_commit_names_what_git_could_not_give( tmp_path ):
    with pytest.raises( ValueError, match="git could not give" ):
        bc.export_commit( tmp_path, "nothing", "src", tmp_path / "out" )


class Client:
    """An embedding client that is on, or says its server is off."""
    def __init__( self, off=False ):
        self.off = off

    def info( self ):
        if self.off: raise msp.ServerOff( "off" )
        return {}


def test_live_wiring_refuses_when_the_server_is_off():
    with pytest.raises( RuntimeError, match="ask maria" ):
        bc.live_wiring( ".", "c", 1, client=Client( off=True ) )


def test_live_wiring_keeps_its_own_ledger_and_cache( tmp_path, monkeypatch ):
    client = Client()
    base   = { "data_dir": str( tmp_path ), "backend": "B", "frozen_path": "f", "live": {}, "client": client }
    asked  = {}
    monkeypatch.setattr( bc.proof_cli, "base_wiring", lambda *a: dict( base ) )
    monkeypatch.setattr( bc.cfg_mod, "verify_frozen", lambda path, live: { "min_nodes": 25 } )
    monkeypatch.setattr( bc, "Counting", lambda backend: ( "counted", backend ) )
    monkeypatch.setattr( bc.proof_cli, "daily_ledger", lambda *a: asked.setdefault( "ledger", a ) )
    monkeypatch.setattr( bc.proof_cli, "structural_source", lambda root, rewrites, cfg: ( "clones", root ) )
    monkeypatch.setattr( bc.msp, "wrap", lambda c: client )
    monkeypatch.setattr( bc.vector_build, "EndpointClient", lambda: None )
    wiring, cfg = bc.live_wiring( "root", "c", 1 )
    assert cfg == { "min_nodes": 25 }
    assert asked[ "ledger" ] == ( str( tmp_path ), "c", "B", bc.FOLDER )
    assert wiring[ "cache_dir" ] == pathlib.Path( tmp_path ).joinpath( *bc.FOLDER, bc.VECTORS_DIR )
    assert wiring[ "backend" ] == ( "counted", "B" )
    assert wiring[ "structural_pairs" ] == ( "clones", "root" )
