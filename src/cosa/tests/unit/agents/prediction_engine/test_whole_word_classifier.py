"""
Unit tests for the shared whole-word matcher, its switch and the re-categorisation script.

No test calls a model or reads a database. The script runs over a fake session. Every test also replaces
the live get_db, so a call that forgets its fake fails instead of opening a real database.
"""

import json
from contextlib import contextmanager
from types import SimpleNamespace

import pytest

import scripts.recategorise_prediction_decisions as script
from cosa.agents.prediction_engine import category_classifier
from cosa.agents.prediction_engine import config as cfg
from cosa.agents.prediction_engine.notification_category_classifier import NotificationCategoryClassifier
from cosa.agents.prediction_engine.prediction_engine import PredictionEngine
from cosa.agents.swe_team.proxy import engineering_classifier


def test_both_classifiers_use_one_matcher_from_the_base_module():
    assert engineering_classifier.keyword_in_text is category_classifier.keyword_in_text
    assert category_classifier.keyword_in_text( "test", "run the tests" )
    assert not category_classifier.keyword_in_text( "test", "the latest one" )


def test_a_keyword_inside_a_longer_word_matches_only_with_the_switch_off():
    # "pr" is a workflow keyword and "prune" holds it
    assert NotificationCategoryClassifier().classify( "Prune them?" )[ 0 ] != "uncategorized"
    assert NotificationCategoryClassifier( whole_word=True ).classify( "Prune them?" ) == ( "uncategorized", 0.0 )


def test_a_whole_keyword_still_matches_with_the_switch_on():
    off = NotificationCategoryClassifier().classify( "Shall I commit now?" )
    assert NotificationCategoryClassifier( whole_word=True ).classify( "Shall I commit now?" ) == off


@pytest.fixture( autouse=True )
def no_live_database( monkeypatch ):
    def refused( *args, **kwargs ):
        raise AssertionError( "this test tried to open the live database" )

    monkeypatch.setattr( "cosa.rest.db.database.get_db", refused )


# ---- the engine ----------------------------------------------------------------

@pytest.fixture( autouse=True )
def fresh_engine():
    PredictionEngine.reset()
    yield
    PredictionEngine.reset()


def test_the_switch_is_off_by_default_and_in_the_config_version_only_when_on():
    engine = PredictionEngine( debug=False )
    assert cfg.DEFAULT_WHOLE_WORD_CLASSIFIER_ENABLED is False and engine.classifier.whole_word is False
    off = engine.config_version()
    engine.whole_word_classifier_enabled = True
    assert engine.config_version() != off


def test_the_switch_is_read_from_the_ini_and_reaches_the_classifier():
    class Cfg:
        def get( self, key, default=None, return_type=None ):
            table = { "prediction engine whole word classifier enabled": True, "prediction engine retrieval metric": "cosine" }
            return table.get( key, { "boolean": False, "int": 5, "float": 0.5 }.get( return_type, default ) )

    assert PredictionEngine( config_mgr=Cfg() ).classifier.whole_word is True


# ---- the script ------------------------------------------------------------------

def _row( case_id, question, category, response_type="yes_no", answer_source="human" ):
    return SimpleNamespace( id=case_id, question=question, category=category, response_type=response_type, answer_source=answer_source )


class _Session:
    def __init__( self, rows ):
        self.rows, self.commits = rows, 0
    def query( self, model ):
        return SimpleNamespace( all=lambda: self.rows )
    def commit( self ):
        self.commits += 1


def _rows():
    return [ _row( "moves", "Prune them?", "workflow" ), _row( "stays", "Shall I commit now?", "workflow" ),
             _row( "batch", "Prune them?", "workflow", "open_ended_batch" ), _row( "blank", None, "workflow" ) ]


def _expected_category():
    return NotificationCategoryClassifier( whole_word=True ).classify( "Shall I commit now?" )[ 0 ]


def test_a_report_run_counts_the_moves_and_writes_nothing( tmp_path ):
    rows    = _rows()
    rows[ 1 ].category = _expected_category()
    session = _Session( rows )
    counts, moves = script.recategorise( session )
    assert counts == { "selected": 4, "changes": 1, "unchanged": 1, "skipped:batch_key": 1, "skipped:no_question": 1 }
    assert moves == { ( "workflow", "uncategorized" ): 1 }
    assert [ row.category for row in rows ][ 0 ] == "workflow" and session.commits == 0


def test_a_write_run_dumps_the_old_values_then_writes( tmp_path ):
    rows    = _rows()
    session = _Session( rows )
    dump    = tmp_path / "sub" / "old.jsonl"
    counts, _ = script.recategorise( session, write=True, dump_path=str( dump ) )
    lines = [ json.loads( line ) for line in dump.read_text().splitlines() ]
    assert lines[ 0 ] == { "id": "moves", "category": "workflow" }
    assert counts[ "dumped" ] == len( lines ) == counts[ "changes" ]
    assert rows[ 0 ].category == "uncategorized" and rows[ 2 ].category == "workflow" and session.commits == 1


def test_a_failed_dump_changes_nothing( tmp_path ):
    rows = _rows()
    ( tmp_path / "taken" ).write_text( "" )
    with pytest.raises( OSError ):
        script.recategorise( _Session( rows ), write=True, dump_path=str( tmp_path / "taken" / "old.jsonl" ) )
    assert rows[ 0 ].category == "workflow"


def test_a_write_run_needs_a_dump_path():
    with pytest.raises( ValueError ):
        script.recategorise( _Session( _rows() ), write=True )


@pytest.mark.parametrize( "argv, mode, written", [ ( [], "report only", False ), ( [ "--write" ], "WRITE", True ) ] )
def test_main_prints_the_counts_and_writes_only_when_asked( tmp_path, capsys, monkeypatch, argv, mode, written ):
    rows = _rows()

    @contextmanager
    def factory():
        yield _Session( rows )

    monkeypatch.setattr( script.cu, "get_project_root", lambda: str( tmp_path ) )
    assert script.main( argv, session_factory=factory ) == 0
    out = capsys.readouterr().out
    assert f"mode: {mode}" in out and "workflow -> uncategorized" in out
    assert ( rows[ 0 ].category == "uncategorized" ) is written
    assert bool( list( tmp_path.glob( "io/recategorise-*.jsonl" ) ) ) is written


def test_main_opens_the_live_database_when_no_factory_is_given( monkeypatch, capsys ):
    rows = _rows()

    @contextmanager
    def get_db():
        yield _Session( rows )

    monkeypatch.setattr( "cosa.rest.db.database.get_db", get_db )
    assert script.main( [] ) == 0
    assert "mode: report only" in capsys.readouterr().out


def test_a_second_write_run_never_overwrites_the_first_dump( tmp_path ):
    dump = tmp_path / "dump.jsonl"
    script.recategorise( _Session( _rows() ), write=True, dump_path=str( dump ) )
    saved = dump.read_text()
    again = _rows()
    with pytest.raises( FileExistsError ):
        script.recategorise( _Session( again ), write=True, dump_path=str( dump ) )
    assert dump.read_text() == saved and saved and again[ 0 ].category == "workflow"


@pytest.mark.parametrize( "response_type, answer_source", [ ( "", "proxy" ), ( None, "unknown" ), ( "", "unknown" ), ( "yes_no", "proxy" ) ] )
def test_a_decision_proxy_row_keeps_its_engineering_category( tmp_path, response_type, answer_source ):
    row       = _row( "proxy", "Should I deploy to production?", "deployment", response_type, answer_source )
    counts, _ = script.recategorise( _Session( [ row ] ), write=True, dump_path=str( tmp_path / "dump.jsonl" ) )
    assert row.category == "deployment"
    assert ( counts[ "skipped:proxy_row" ], counts[ "changes" ] ) == ( 1, 0 )


def test_a_shortened_write_flag_is_refused():
    opened = []

    @contextmanager
    def factory():
        opened.append( True )
        yield _Session( [] )

    with pytest.raises( SystemExit ):
        script.main( [ "--w" ], session_factory=factory )
    assert opened == []
