"""
Unit tests for src/scripts/typed_reply_judge_sample.py.

The archive is a real SQLite file read through the script's own read-only door.
"""

import json
import os
import sys
import uuid

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

sys.path.insert( 0, os.path.join( os.environ[ "LUPIN_ROOT" ], "src", "scripts" ) )

import cosa.research.preference_replay.scratch_db  # noqa: F401
import typed_reply_judge_sample as tool
from cosa.rest.postgres_models import Notification

CARD_ID = uuid.uuid4()
OPTIONS = { "questions": [ { "header": "Plan", "question": "Which plan?", "options": [ { "label": "Plan A" } ] },
                           { "header": "Extras", "question": "Which extras?", "options": [ { "label": "Docs" } ] } ] }
PAIR    = { "id": str( CARD_ID ), "field": "Plan", "actual": "Why does B cost more?", "predicted": "What does it cost?" }


@pytest.fixture
def archive( tmp_path ):
    """Build an archive holding one two-field card."""
    path   = tmp_path / "archive.sqlite"
    engine = create_engine( f"sqlite:///{path}" )
    Notification.__table__.create( engine )
    with Session( engine ) as db:
        db.add( Notification( id=CARD_ID, sender_id="s", recipient_id=uuid.uuid4(), title="t", message="Pick a plan", abstract="the plan",
                              type="task", priority="medium", response_type="multiple_choice", response_options=OPTIONS ) )
        db.commit()
    engine.dispose()
    return path


def _write( path, rows ):
    """Write rows as JSON lines."""
    path.write_text( "".join( json.dumps( row ) + "\n" for row in rows ) )


def _verdict( pair_id, material, keeps=True, invents=True ):
    """Return one verdict row."""
    return { "pair_id": pair_id, "material": material, "keeps_every_restriction": keeps, "invents_nothing": invents }


def test_the_sample_step_writes_what_the_judge_reads_and_only_the_named_fields_options( tmp_path, archive ):
    pairs, folder, lines = tmp_path / "pairs.jsonl", tmp_path / "run", []
    _write( pairs, [ PAIR ] )
    argv = [ "sample", "--pairs", str( pairs ), "--archive", str( archive ), "--folder", str( folder ) ]
    assert tool.main( argv, out=lines.append ) == 0
    [ row ] = [ json.loads( line ) for line in ( folder / "sample.jsonl" ).read_text().splitlines() ]
    assert ( row[ "pair_id" ], row[ "field_key" ] ) == ( f"{CARD_ID}:Plan", "Plan" )
    assert ( row[ "actual_text" ], row[ "predicted_text" ] ) == ( PAIR[ "actual" ], PAIR[ "predicted" ] )
    assert "Question: Pick a plan" in row[ "asked" ] and "- Plan A" in row[ "asked" ] and "Docs" not in row[ "asked" ]
    assert "stance" not in row and lines[ 0 ].startswith( "1 pairs written" )
    with pytest.raises( FileExistsError ): tool.main( argv, out=lines.append )


def test_a_card_missing_from_the_archive_is_refused( tmp_path, archive ):
    pairs = tmp_path / "pairs.jsonl"
    _write( pairs, [ dict( PAIR, id=str( uuid.uuid4() ) ) ] )
    with pytest.raises( ValueError, match="not in the archive" ):
        tool.main( [ "sample", "--pairs", str( pairs ), "--archive", str( archive ), "--folder", str( tmp_path / "run" ) ] )


def test_the_sample_step_needs_both_inputs( tmp_path ):
    with pytest.raises( ValueError, match="needs --pairs and --archive" ):
        tool.main( [ "sample", "--folder", str( tmp_path ), "--pairs", "x" ] )


def test_the_summary_counts_hits_components_and_unreadable_apart( tmp_path ):
    names = [ "a", "b", "c", "d" ]
    _write( tmp_path / "sample.jsonl", [ { "pair_id": name } for name in names ] )
    _write( tmp_path / "verdicts.jsonl", [ _verdict( "a", False ), _verdict( "b", True, True, False ),
                                          _verdict( "c", True, False, False ), { "pair_id": "d", "material": None } ] )
    lines = []
    assert tool.main( [ "summary", "--folder", str( tmp_path ) ], out=lines.append ) == 0
    assert lines[ 0 ].startswith( "provisional" )
    assert lines[ 1 ].startswith( "hits: 1/4 (25.0%, " )
    assert lines[ 2 ].startswith( "keeps_every_restriction: 2/4" ) and lines[ 3 ].startswith( "invents_nothing: 1/4" )
    assert lines[ 4 ] == "unreadable: 1"


def test_verdicts_that_do_not_match_the_sample_are_refused():
    with pytest.raises( ValueError, match="one for one" ):
        tool.summarise( [ { "pair_id": "a" }, { "pair_id": "b" } ], [ _verdict( "a", False ) ] )
