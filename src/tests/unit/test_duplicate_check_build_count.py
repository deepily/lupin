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


PAGE = '''<html><head>
<script>
function inPage( a ) { return a; }
</script>
<!-- <script>function gone() {}</script> --><script src="/x.js"></script><script type="application/json">{}</script><script> </script>
</head></html>'''


def test_copy_client_takes_the_builders_files_and_each_pages_own_script( tmp_path ):
    source, dest = tmp_path / "static", tmp_path / "copy"
    for name, text in [ ( "js/extra.js", "function a() {}" ), ( "html/page.html", PAGE ), ( "js/lupin-nav.js", "host" ), ( "dist/built.js", "x" ), ( "js/vendor.min.js", "x" ) ]:
        path = source / name
        path.parent.mkdir( parents=True, exist_ok=True )
        path.write_text( text, encoding="utf-8" )
    bc.copy_client( source, dest )
    assert sorted( p.relative_to( dest ).as_posix() for p in dest.rglob( "*" ) if p.is_file() ) == [ "html/page.html", "html/page.html.inline1.js", "js/extra.js" ]
    assert ( dest / "html/page.html.inline1.js" ).read_text().split( "\n" )[ 2 ].startswith( "function inPage" )


def judge_folder( folder, wiring, cfg, **kwargs ):
    """Judge every file of a folder."""
    return bc.judge_version( folder, bc.client_files( folder ), wiring, cfg, **kwargs )


def passes_that_flag( *per_pass ):
    """Return a judge_all stand-in giving each pass its own flagged name pairs."""
    return lambda *a, **k: judge_that_flags( *per_pass[ a[ 4 ] ] )( *a, **k )


def test_count_takes_a_pair_two_passes_find_and_lists_one_found_once( tmp_path, monkeypatch ):
    folder = make_client_folder( tmp_path )
    same, once, part = ( "first", "second" ), ( "first", "outer" ), ( "outer.<locals>.inner", "outer" )
    monkeypatch.setattr( bc.pipeline, "judge_all", passes_that_flag( [ same, part ], [ same, once ], [] ) )
    report = bc.settle( [ judge_folder( folder, { "backend": Backend() }, { "min_nodes": 1 }, clock=lambda: 0.0 ) ] )[ 0 ]
    ends   = lambda pair: sorted( side.split()[ -1 ] for side in pair )
    assert [ ends( p ) for p in report[ "pairs" ] ] == [ [ "first", "second" ] ]
    assert [ ( ends( u[ "pair" ] ), u[ "votes" ], u[ "of" ] ) for u in report[ "unsettled" ] ] == [ ( [ "first", "outer" ], 1, 3 ) ]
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


PAGE_LOADERS = '''
def loadList( state ):
    """Load the rows."""
    rows = fetchList()
    if rows: state.rows = rows
    render( state )


def loadPage( state ):
    """Load the page."""
    state.user = currentUser()
    rows = fetchList()
    state.rows = rows + state.rows
    render( state )
'''

EXTRA = '''

def helper( rows ):
    """Added by the second version."""
    total = 0
    for r in rows:
        total += r
    return total
'''


@pytest.mark.parametrize( "second_votes, counted", [ ( 2, 0 ), ( 3, 1 ) ] )
def test_an_unchanged_pair_gets_one_verdict_from_both_versions( tmp_path, monkeypatch, second_votes, counted ):
    pair, versions = ( "loadPage", "loadList" ), [ ]
    for number, ( text, votes ) in enumerate( [ ( PAGE_LOADERS, 1 ), ( PAGE_LOADERS + EXTRA, second_votes ) ] ):
        folder = make_client_folder( tmp_path / str( number ), text )
        monkeypatch.setattr( bc.pipeline, "judge_all", passes_that_flag( *[ [ pair ] if slot < votes else [] for slot in range( 3 ) ] ) )
        versions.append( judge_folder( folder, { "backend": Backend() }, { "min_nodes": 1 } ) )
    before, after = bc.settle( versions )
    assert [ len( before[ "pairs" ] ), len( after[ "pairs" ] ) ] == [ counted, counted ]
    for report in ( before, after ):
        assert [ ( u[ "votes" ], u[ "of" ] ) for u in report[ "unsettled" ] ] == ( [] if counted else [ ( 1 + second_votes, 6 ) ] )


def test_a_changed_function_is_voted_on_by_its_own_version_only( tmp_path, monkeypatch ):
    pair, versions = ( "loadPage", "loadList" ), [ ]
    for number, ( text, votes ) in enumerate( [ ( PAGE_LOADERS, 1 ), ( PAGE_LOADERS.replace( "rows + state.rows", "state.rows + rows" ), 2 ) ] ):
        folder = make_client_folder( tmp_path / str( number ), text )
        monkeypatch.setattr( bc.pipeline, "judge_all", passes_that_flag( *[ [ pair ] if slot < votes else [] for slot in range( 3 ) ] ) )
        versions.append( judge_folder( folder, { "backend": Backend() }, { "min_nodes": 1 } ) )
    before, after = bc.settle( versions )
    assert [ len( before[ "pairs" ] ), len( after[ "pairs" ] ) ] == [ 0, 1 ]
    assert [ ( u[ "votes" ], u[ "of" ] ) for u in before[ "unsettled" ] ] == [ ( 1, 3 ) ]


def test_the_builders_test_files_are_counted_on_their_own_line( tmp_path, monkeypatch ):
    folder = make_client_folder( tmp_path )
    ( folder / "rows.test.py" ).write_text( PAGE_LOADERS, encoding="utf-8" )

    def judge_all( judged, all_defs, *rest, **kwargs ):
        names = { d[ "name" ] for d in all_defs }
        pair  = ( "loadPage", "loadList" ) if "loadPage" in names else ( "first", "second" )
        assert not ( "loadPage" in names and "first" in names )
        return judge_that_flags( pair )( judged, all_defs, *rest, **kwargs )

    monkeypatch.setattr( bc.pipeline, "judge_all", judge_all )
    lines      = []
    wiring_for = lambda *a: ( { "backend": Backend() }, { "min_nodes": 1, "config_sha": "s", "model_id": "m" } )
    assert bc.main( [ "--run-dir", str( tmp_path ), "--cli-path", "c" ], wiring_for, lines.append ) == 0
    report = json.loads( ( tmp_path / bc.REPORT_NAME.format( version=bc.STANDING ) ).read_text() )
    assert ( len( report[ "pairs" ] ), report[ "surplus" ] ) == ( 1, 1 )
    assert report[ "test_files" ][ "files" ] == [ "rows.test.py" ]
    assert len( report[ "test_files" ][ "pairs" ] ) == 1
    assert lines[ 1 ].startswith( "folder test files: 1 pairs" )


@pytest.mark.parametrize( "name, expected", [ ( "a/main.ts", False ), ( "tests/a.ts", True ), ( "__tests__/a.js", True ), ( "a.test.ts", True ),
                                              ( "a.spec.js", True ), ( "test_a.py", True ), ( "ts/contest.ts", False ) ] )
def test_a_test_file_is_told_by_folder_or_name( name, expected ):
    assert bool( bc.TEST_FILE.search( name ) ) is expected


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
    wiring_for = lambda *a: ( { "backend": Backend() }, { "min_nodes": 1, "config_sha": "s", "model_id": "m" } )
    asked      = []
    counting   = wiring_for
    wiring_for = lambda *a: asked.append( a[ 3: ] ) or counting( *a )
    argv       = [ "--run-dir", str( run_dir ), "--repo", str( repo ), "--commit", before, "--commit", after, "--cli-path", "c" ]
    assert bc.main( argv, wiring_for, lines.append ) == 0
    assert asked == [ ( run_dir, before ), ( run_dir, after ) ]
    counts = { v: len( json.loads( ( run_dir / bc.REPORT_NAME.format( version=v ) ).read_text() )[ "pairs" ] ) for v in ( before, after ) }
    assert counts == { before: 1, after: 0 }
    assert len( lines ) == 4
    judged_before = len( seen )
    with pytest.raises( FileExistsError ):
        bc.main( argv, wiring_for, lines.append )
    assert len( seen ) == judged_before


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
        bc.live_wiring( ".", "c", 1, "run", "v", client=Client( off=True ) )


def test_live_wiring_gives_each_version_its_own_ledger( tmp_path, monkeypatch ):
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
    wiring, cfg = bc.live_wiring( "root", "c", 1, "run", "v" )
    assert cfg == { "min_nodes": 25 }
    assert asked[ "ledger" ] == ( "run", "c", "B", ( "judge-ledger-v", ) )
    assert wiring[ "cache_dir" ] == pathlib.Path( tmp_path ).joinpath( *bc.FOLDER, bc.VECTORS_DIR )
    assert wiring[ "backend" ] == ( "counted", "B" )
    assert wiring[ "structural_pairs" ] == ( "clones", "root" )


@pytest.mark.parametrize( "name, text", [ ( "rows.py", SOURCE + "# " + bc.UNSCRUBBED[ 0 ] + "\n" ), ( f"{bc.UNSCRUBBED[ 0 ]}.py", SOURCE ) ] )
def test_a_client_that_holds_an_unscrubbed_run_label_is_refused_before_anything_is_judged( tmp_path, monkeypatch, name, text ):
    folder = make_client_folder( tmp_path / "run" )
    ( folder / name ).write_text( text, encoding="utf-8" )
    judged = []
    monkeypatch.setattr( bc.pipeline, "judge_all", lambda *args, **kwargs : judged.append( args ) )
    wiring_for = lambda *a: ( { "backend": Backend() }, { "min_nodes": 1, "config_sha": "s", "model_id": "m" } )
    with pytest.raises( ValueError, match="a run label is in" ):
        bc.main( [ "--run-dir", str( tmp_path / "run" ), "--cli-path", "c" ], wiring_for, lambda line : None )
    assert judged == [] and list( ( tmp_path / "run" ).glob( "duplicate-count-*" ) ) == []


def test_the_labels_the_counter_refuses_are_those_the_frozen_list_does_not_scrub():
    assert bc.UNSCRUBBED == ( "arm-label-third-9c41e7", )
