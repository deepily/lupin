"""
The accuracy proof on a repo other than Lupin: labelling packets, then the proof command.

The repo is a scratch tree of Python and Dart. The models, the embedder and the judge are
stand-ins. Every file the process opens is watched, so a read of Lupin's monolith fails the test.

Venue: :7999-eligible. Every file is written under the test's temporary folder; no model call.
"""
import functools
import json
import pathlib
import sys

import pytest

import cosa.utils.util as cu
from cosa.repo import code_health_settings as chs
from cosa.repo.doc_lint import model_transport
from cosa.repo.duplicate_check import config as cf
from cosa.repo.duplicate_check import judge as jd
from cosa.repo.duplicate_check.proof import label_load as ll
from cosa.repo.duplicate_check.proof import label_prep as lp
from cosa.repo.duplicate_check.proof import plant
from cosa.repo.duplicate_check.proof import proof_cli as pc
from cosa.repo.duplicate_check.proof import proof_run as pr
from cosa.repo.labelling import pair_labels as pl
from cosa.repo.symindex import paths as sx_paths
from tests.unit.test_code_health_settings_connected import settings                    # noqa: F401 - fixture
from tests.unit.test_dart_extractor import dart                                       # noqa: F401 - fixture
from tests.unit.test_duplicate_check_daily import commit, git, repo                   # noqa: F401 - fixture
from tests.unit.test_duplicate_check_label_prep import SENTENCE, FakeEmbed, monolith_root, MONOLITH_TEXT
from tests.unit.test_duplicate_check_proof_label_load import answer
from tests.unit.test_duplicate_check_score_run import JSCPD, SCRUB, FakeBackend, FakeClient

PROV       = { "source_commit": "a" * 40, "index_generation": "gen-0123456789" }
PY_REWRITE = "def zz( q ):\n    return sorted( { w for w in q if w } )\n"
DART_REWRITE = "List<int> zz( List<int> q ) => q.where( ( w ) => w > 0 ).toList();\n"

_opened, _watching = [], []


def _record_open( event, args ):
    if _watching and event == "open" and str( args[ 0 ] ).endswith( lp.MONOLITH_FILE ): _opened.append( str( args[ 0 ] ) )


sys.addaudithook( _record_open )          # a hook cannot be removed, so it records only while a test is watching


@pytest.fixture
def opened():
    """Ensures: yields the list of monolith paths this process opens during the test."""
    _opened.clear()
    _watching.append( True )
    yield _opened
    _watching.clear()


def py_source( i ):
    return f"def py{i}( items ):\n    tags = [ \"MARKA\" ]\n    out = []\n    for item in items:\n        out.append( item * {i + 2} + len( tags ) )\n    return out\n"


def dart_source( i ):
    return f"List<int> dart{i}( List<int> items ) {{\n  final out = <int>[];\n  for ( final item in items ) {{ out.add( item * {i + 2} ); }}\n  return out;\n}}\n"


def asks():
    """Ensures: returns stand-in models that answer in the language they were asked about."""
    reply = lambda user: PY_REWRITE if "def " in user or "Python" in user else DART_REWRITE
    return { "rewrite": lambda system, user: reply( user ), "sentence": lambda system, user: SENTENCE, "alike": lambda system, user: reply( user ) }


@pytest.fixture
def app( repo, settings, tmp_path, monkeypatch, dart ):
    """Ensures: returns the second repo, registered to judge Python and Dart."""
    monkeypatch.setenv( "DEEPILY_DATA_DIR", str( tmp_path / "data" ) )
    git( repo, "init", "-q", "-b", "main" )
    files = { **{ f"pkg/p{i}.py": py_source( i ) for i in range( 8 ) }, **{ f"lib/d{i}.dart": dart_source( i ) for i in range( 8 ) } }
    commit( repo, files, "the app", 48 )
    settings( "repo", { chs.CHECK_LANGUAGES_KIND: "py,dart", chs.LANGUAGES_KIND: "py,dart", chs.SOURCE_DIRS_KIND: "pkg,lib" } )
    return repo


def stand_in_wiring( root, cache_dir ):
    return { **lp.tree_definitions( root ), "asks": asks(), "client": FakeEmbed(), "cache_dir": cache_dir,
             "shape_of": { "py": plant.python_shape, "ts": lp.script_shape, "dart": lambda text, name: lp.dart_shape( text, sx_paths.data_dir( root ), name ) } }


def test_the_proof_runs_end_to_end_on_a_second_repo_and_never_reads_lupins_monolith( app, tmp_path, monkeypatch, capsys, opened ):
    cfg    = cf.build_config( "max-plan", "unsettable:bounded-cc", "stub", *jd.prompt_parts(), SCRUB, 4000, JSCPD, min_nodes=10 )
    frozen = tmp_path / "frozen.json"
    cf.freeze( cfg, str( frozen ) )
    out    = tmp_path / "run"
    made   = lp.run( app, out, cfg, stand_in_wiring( str( app ), out / "vectors" ), seed=3, count=6, provenance=PROV )
    planted = json.loads( ( out / "key" / lp.PLANTED_FILE ).read_text( encoding="utf-8" ) )[ "planted" ]
    key     = out / "key" / lp.KEY_FILE
    assert { p[ "original" ][ "lang" ] for p in planted } == { "py", "dart" } and made[ "monolith" ] == { "structural": 0, "neighbour": 0, "nominated": 0 }
    from_dart = sum( p[ "original" ][ "lang" ] == "dart" for p in planted )
    assert { k: made[ "dart_kinds" ][ k ][ "planted" ] for k in ( "function", "method" ) } == { "function": from_dart, "method": 0 }, "the run returns the figures by kind"
    assert made[ "dart_kinds_without_a_plant" ] == [ k for k in plant.DART_KINDS if k != "function" ]
    assert json.loads( key.read_text( encoding="utf-8" ) )[ "monolith_blob" ] is None
    assert { p[ "original" ][ "file" ].split( "/" )[ 0 ] for p in planted } == { "pkg", "lib" }, "every sample is the target repo's own"
    truth  = { pr.label_key( row[ "a" ], row[ "b" ] ): True for row in ll.key_rows( key ).values() }
    packets = { r: pathlib.Path( p ) for r, p in made[ "packets" ].items() }
    for reviewer in packets: answer( packets, key, reviewer, truth )
    monkeypatch.setattr( pc.frozen, "frozen_path", lambda: str( frozen ) )
    monkeypatch.setattr( pc.frozen, "live_config", lambda: cfg )
    monkeypatch.setattr( model_transport, "configure", lambda cli_path=None, cwd=None: None )
    monkeypatch.setattr( model_transport, "cli_version", lambda path: "9.9" )
    monkeypatch.setattr( pc.judge, "MaxPlanBackend", FakeBackend )
    live  = functools.partial( pc.live_parts, prep_wiring=lambda root, vectors: { **lp.tree_definitions( root ), "client": FakeClient() } )
    argv  = [ "--root", str( app ), "--run-dir", str( out ), "--claude-cli-path", "/bin/claude" ]
    for reviewer in packets: argv += [ "--labels", str( pl.labels_path( packets[ reviewer ] ) ) ]
    capsys.readouterr()
    assert pc.main( argv, make_parts=live ) == 0
    record = json.loads( capsys.readouterr().out )
    assert record[ "counts" ][ "true_pairs" ] == len( planted ), record
    written = sorted( ( chs.data_dir( app ) ).rglob( "proof/*.json" ) )
    assert written and str( tmp_path / "data" / "repo" ) in str( written[ 0 ] ), "the record is under the second repo's data folder"
    assert opened == []


def test_the_watch_sees_a_read_of_the_monolith( tmp_path, monkeypatch, opened ):
    root = monolith_root( tmp_path / "lupin", monkeypatch, MONOLITH_TEXT )
    tmp, defs = lp.monolith_definitions( root, 25 )
    tmp.cleanup()
    assert defs and opened


@pytest.mark.parametrize( "given", [ True, False ] )
def test_the_labelling_command_runs_over_the_root_it_is_given( tmp_path, monkeypatch, capsys, given ):
    seen = []
    monkeypatch.setattr( lp.model_transport, "configure", lambda path: None )
    monkeypatch.setattr( lp.cfg_mod, "verify_frozen", lambda *a: {} )
    monkeypatch.setattr( lp.frozen, "live_config", lambda: {} )
    monkeypatch.setattr( lp.frozen, "frozen_path", lambda: "frozen.json" )
    monkeypatch.setattr( lp, "run", lambda root, out, cfg, wiring: seen.append( root ) or {} )
    argv = [ "--out", str( tmp_path / "o" ), *( [ "--root", str( tmp_path / "app" ) ] if given else [] ) ]
    lp.main( argv, make_wiring=lambda root, cache: seen.append( root ) )
    assert seen == [ str( tmp_path / "app" ) if given else cu.get_project_root() ] * 2


def test_the_freshness_check_reads_the_repos_index_keys( tmp_path, settings, monkeypatch ):
    root = tmp_path / "app"
    ( root / "lib" ).mkdir( parents=True )
    git( root, "init", "-q", "-b", "main" )
    commit( root, { "lib/a.py": py_source( 1 ) }, "one", 48 )
    gen = tmp_path / "out" / "gen-abc1234567"
    gen.mkdir( parents=True )
    ( tmp_path / "out" / "current" ).symlink_to( gen.name )
    monkeypatch.setattr( lp.sx_paths, "default_out_dir", lambda where: tmp_path / "out" )
    settings( "app", { chs.SOURCE_DIRS_KIND: "lib" } )
    seen = []
    lp.source_provenance( root, fresh_fn=lambda spec, out: seen.append( spec.py_roots ) or True )
    assert seen == [ ( root.resolve() / "lib", ) ]
