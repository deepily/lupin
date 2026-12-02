"""
Tests for the split judge's tag checks: the tagger sanity set and the counts report.

A stand-in split judge answers by the forecast text, so no model is called.
"""

import json

import pytest

from cosa.agents.prediction_engine import answer_judge as aj, answer_tagger as at
from cosa.research.judge_validation import flips, scoring, tag_checks as tc

NONE      = { "adds": "none", "changes_work": None }
HEDGE     = { "adds": "condition", "changes_work": "no" }
WAIT      = { "adds": "condition", "changes_work": "yes" }
ANSWERS   = { "go": NONE, "go, once it is on disk": HEDGE, "go after the review": WAIT }


def make_pairs():
    """Three pairs, one per expected altered tag."""
    altered = { "hedge": "go, once it is on disk", "wait": "go after the review", "same": "go" }
    want    = { "hedge": HEDGE, "wait": WAIT, "same": NONE }
    return [ { "id": f"{kind}-1", "kind": kind, "message": "Go?", "abstract": None, "stance": "yes", "actual_text": "",
               "matching_text": "go", "altered_text": altered[ kind ], "expected_matching": NONE, "expected_altered": want[ kind ] }
             for kind in ( "hedge", "wait", "same" ) ]


def write_set( path, pairs ):
    """Write a tagger set and return its path."""
    path.write_text( json.dumps( { "pairs": pairs } ), encoding="utf-8" )
    return path


def fake_judge( predicted, actual, asked, stance=None ):
    """Tag by the forecast text."""
    return dict( ANSWERS[ predicted ], route=at.ROUTE_TAGGER )


@pytest.mark.parametrize( "change, words", [
    ( lambda p: p[ 0 ].pop( "message" ), "message is missing" ),
    ( lambda p: p[ 0 ].update( expected_altered={ "adds": "maybe", "changes_work": None } ), "expected_altered must name" ),
    ( lambda p: p[ 0 ].update( expected_matching={ "adds": "none" } ), "expected_matching must name" ),
    ( lambda p: p[ 0 ].update( expected_matching=None ), "expected_matching must name" ),
    ( lambda p: p[ 0 ].update( expected_altered={ "adds": "condition", "changes_work": "unsure" } ), "expected_altered must name" ),
    ( lambda p: p[ 1 ].update( id=p[ 0 ][ "id" ] ), "more than once" ),
] )
def test_a_malformed_tagger_set_is_refused( tmp_path, change, words ):
    pairs = make_pairs()
    change( pairs )
    with pytest.raises( ValueError, match=words ):
        tc.read_tag_pairs( write_set( tmp_path / "s.json", pairs ) )


def test_each_pair_carries_its_question_with_the_stance( tmp_path ):
    pairs = tc.read_tag_pairs( write_set( tmp_path / "s.json", make_pairs() ) )
    assert all( "yes" in pair[ "asked" ].lower() and "Go?" in pair[ "asked" ] for pair in pairs )


def test_a_pair_passes_only_when_both_sides_carry_their_expected_tags( tmp_path ):
    pairs = tc.read_tag_pairs( write_set( tmp_path / "s.json", make_pairs() ) )
    assert all( tc.run_tag_pair( fake_judge, pair )[ "passed" ] for pair in pairs )
    wrong = dict( pairs[ 0 ], expected_altered=WAIT )
    row   = tc.run_tag_pair( fake_judge, wrong )
    assert row[ "passed" ] is False and row[ "altered" ] == dict( HEDGE, route=at.ROUTE_TAGGER )


def test_an_unreadable_reply_does_not_pass( tmp_path ):
    def garbled( *args, **kwargs ): raise aj.JudgeReplyError( "unreadable", "?" )
    row = tc.run_tag_pair( garbled, tc.read_tag_pairs( write_set( tmp_path / "s.json", make_pairs() ) )[ 0 ] )
    assert row[ "passed" ] is False and row[ "error" ] == "unreadable"


def test_the_set_runs_once_per_identity_and_an_outage_releases_the_claim( tmp_path ):
    path, identity = write_set( tmp_path / "s.json", make_pairs() ), { field: "x" for field in aj.IDENTITY_FIELDS }
    def down( *args, **kwargs ): raise RuntimeError( "outage" )
    run    = lambda judge: flips.run_set( path, tmp_path / "f", judge, identity, read=tc.read_tag_pairs, run_row=tc.run_tag_pair,
                                          row_key="passed", count_key="passed_pairs", prefix="tagger-" )
    with pytest.raises( RuntimeError ):
        run( down )
    result = run( fake_judge )
    assert result[ "passed" ] is True and result[ "passed_pairs" ] == 3 and result[ "total" ] == 3
    assert [ p.name.startswith( "tagger-minimal-pairs-" ) for p in ( tmp_path / "f" ).iterdir() ] == [ True ]
    with pytest.raises( FileExistsError ):
        run( fake_judge )


def test_main_pairs_records_the_split_identity_and_reports_a_miss( tmp_path, capsys ):
    pairs = make_pairs()
    pairs[ 1 ][ "expected_altered" ] = HEDGE
    path  = write_set( tmp_path / "s.json", pairs )
    maker = lambda model, expected_identity, mode: fake_judge
    assert tc.main( [ "pairs", "--pairs", str( path ), "--folder", str( tmp_path / "f" ), "--model", "model-x" ], make_split_judge=maker ) == tc.EXIT_FAILED
    assert "passed 2 of 3; missed: ['wait-1']" in capsys.readouterr().out
    assert scoring.read_identity( tmp_path / "f" ) == at.split_identity( "model-x" )
    assert tc.main( [ "pairs", "--pairs", str( path ), "--folder", str( tmp_path / "f" ), "--model", "model-x" ], make_split_judge=maker ) == tc.EXIT_REFUSED
    clean = write_set( tmp_path / "c.json", make_pairs() )
    assert tc.main( [ "pairs", "--pairs", str( clean ), "--folder", str( tmp_path / "g" ), "--model", "model-x" ], make_split_judge=maker ) == 0
    assert tc.main( [ "pairs", "--folder", str( tmp_path / "g" ) ] ) == tc.EXIT_REFUSED


def row( pair_id, material, adds=None, changes_work=None, route=at.ROUTE_TAGGER, identity="i" ):
    """One verdict row."""
    return { "pair_id": pair_id, "material": material, "adds": adds, "changes_work": changes_work, "route": route, "identity": { "model": identity, "rubric_sha256": "r", "prompt_sha256": "p" } }


def test_the_report_counts_routes_rates_both_tags_and_differences():
    labels    = { "a": False, "b": True, "c": False, "d": True, "e": None }
    reference = { "a": "condition", "b": "condition", "c": "none", "x": "condition" }
    run1 = { "a": row( "a", False, "condition", "no" ), "b": row( "b", True, "condition", "yes" ), "c": row( "c", False, "none" ),
             "d": row( "d", False, "other", route=at.ROUTE_JUDGE ), "e": { "pair_id": "e", "material": None, "identity": row( "e", None )[ "identity" ] } }
    run2 = dict( run1, a=row( "a", True, "condition", "yes" ), c=row( "c", True, "other", route=at.ROUTE_JUDGE ) )
    out  = tc.build_tag_report( [ run1, run2 ], labels, reference, { "a" } )
    one  = out[ "runs" ][ 0 ]
    assert one[ "routes" ] == { "judge": 1, "tagger": 3, "unreadable": 1 } and one[ "adds" ] == { "None": 1, "condition": 2, "none": 1, "other": 1 }
    assert one[ "right_passed" ] == [ 2, 2 ] and one[ "wrong_caught" ] == [ 1, 2 ] and one[ "unreadable" ] == 1
    assert one[ "tag1_all" ] == { "n": 4, "agree": 3, "confusion": { "condition -> condition": 2, "condition -> untagged": 1, "none -> none": 1 } }
    assert one[ "tag1_without" ][ "n" ] == 3 and one[ "tag1_without" ][ "agree" ] == 2
    assert one[ "tag2" ] == { "n": 2, "agree": 2 } and out[ "runs" ][ 1 ][ "tag2" ] == { "n": 2, "agree": 1 }
    assert out[ "differ" ] == { "material": 2, "adds": 1, "changes_work": 1, "of": 5 } and out[ "exclude" ] == [ "a" ]


def test_main_report_prints_the_counts_and_refuses_mixed_identities( tmp_path, capsys ):
    def write( name, rows ):
        """Write JSON Lines and return the path."""
        ( tmp_path / name ).write_text( "".join( json.dumps( r ) + "\n" for r in rows ), encoding="utf-8" )
        return str( tmp_path / name )
    one   = write( "v1.jsonl", [ row( "a", False, "none" ) ] )
    other = write( "v2.jsonl", [ row( "a", False, "none", identity="j" ) ] )
    labels, ref = write( "l.jsonl", [ { "pair_id": "a", "material_error": False } ] ), write( "r.jsonl", [ { "pair_id": "a", "adds": "none" } ] )
    assert tc.main( [ "report", "--verdicts", one, "--labels", labels, "--reference", ref, "--exclude", "a" ] ) == 0
    assert json.loads( capsys.readouterr().out )[ "runs" ][ 0 ][ "tag1_all" ][ "agree" ] == 1
    assert tc.main( [ "report", "--verdicts", one, "--verdicts", other, "--labels", labels, "--reference", ref ] ) == tc.EXIT_REFUSED
    assert tc.main( [ "report", "--verdicts", one ] ) == tc.EXIT_REFUSED
