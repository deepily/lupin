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


# One row each as typed_reply_score and the judge wrote them, pair 14 of the 11 Dec 2026 run. Only the words are redacted.
REAL_PAIR = (
    '{"id": "aeb14c20-eef3-49d8-9736-b6df1cd5f9e8", "field": "Stage two", "actual": "redacted reply", "kind": "pick_with_request", "predicted": "redacted prediction", '
    '"reason": null, "raw": null, "model": "claude-sonnet-5-5", "prompt_version": "typed-reply-575a630b22"}'  # model-literal: recorded by the 11 Dec run
)
REAL_VERDICT = (
    '{"actual_atoms": [{"atom": "redacted", "evidence": "redacted", "status": "covered"}], "adds": null, "changes_work": null, "condition": null, "identity": {"model": '
    '"claude-opus-5-5", "prompt_sha256": "16e793237fc7850a7bed7312f84d6fb9e84d29f40e1552ca604c869ab807a905", "rubric_sha256": '  # model-literal: recorded by the 11 Dec run
    '"1424c7c42db4e66048fa36ebc170ea6945a45868ff7d394de4b496b923125aee", "split_mode": "hybrid", "tagger_prompt_sha256": '
    '"36cd306c91e0cf7aee99691278b3d1d035973c15cff21877d7b9aec87f0586fb", "tagger_rubric_sha256": "f9795b0e04083b27fe423d3a82ba62c62948535440166bae8316fa67d534cc1a"}, '
    '"invents_nothing": false, "keeps_every_restriction": true, "material": true, "pair_id": "aeb14c20-eef3-49d8-9736-b6df1cd5f9e8:Stage two", "predicted_atoms": [{"atom": '
    '"redacted", "evidence": null, "status": "unsupported"}, {"atom": "redacted", "evidence": "redacted", "status": "supported"}, {"atom": "redacted", "evidence": null, '
    '"status": "unsupported"}, {"atom": "redacted", "evidence": null, "status": "unsupported"}], "raw_reply": "redacted", "request_settings": {"max_turns": 1, "model": '
    '"claude-opus-5-5", "permission_mode": "default", "sampling": {}, "tools": []}, "route": "judge", "tagger_reply": null}'  # model-literal: recorded by the 11 Dec run
)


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


def test_the_rows_the_real_run_wrote_are_read_by_both_steps( tmp_path ):
    real = json.loads( REAL_PAIR )
    card = { "questions": [ { "header": real[ "field" ], "question": "q", "options": [ ] } ] }
    path, pairs = tmp_path / "archive.sqlite", tmp_path / "pairs.jsonl"
    engine = create_engine( f"sqlite:///{path}" )
    Notification.__table__.create( engine )
    with Session( engine ) as db:
        db.add( Notification( id=uuid.UUID( real[ "id" ] ), sender_id="s", recipient_id=uuid.uuid4(), title="t", message="m",
                              type="task", priority="medium", response_type="multiple_choice", response_options=card ) )
        db.commit()
    engine.dispose()
    pairs.write_text( REAL_PAIR + "\n" )
    assert tool.main( [ "sample", "--pairs", str( pairs ), "--archive", str( path ), "--folder", str( tmp_path ) ], out=lambda line: None ) == 0
    ( tmp_path / "verdicts.jsonl" ).write_text( REAL_VERDICT + "\n" )
    lines = []
    assert tool.main( [ "summary", "--folder", str( tmp_path ) ], out=lines.append ) == 0
    assert [ line.split( " (" )[ 0 ] for line in lines[ 1: ] ] == [ "hits: 0/1", "keeps_every_restriction: 1/1", "invents_nothing: 0/1", "unreadable: 0" ]


def test_verdicts_that_do_not_match_the_sample_are_refused():
    with pytest.raises( ValueError, match="one for one" ):
        tool.summarise( [ { "pair_id": "a" }, { "pair_id": "b" } ], [ _verdict( "a", False ) ] )
