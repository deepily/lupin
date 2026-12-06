"""
Tests for judge validation scoring: identity, run, pass line, agreement and arm bias.

Figures are written as literals worked from the planted counts.
"""

import json
import pathlib
import re

import pytest

from cosa.agents.prediction_engine import answer_judge as aj
from cosa.repo.labelling import errors as er
from cosa.research.judge_validation import scoring

IDENTITY = { "model": "m", "rubric_sha256": "r", "prompt_sha256": "p" }
OTHER    = dict( IDENTITY, rubric_sha256="r2" )


def verdict( ok ):
    """A verdict that passes or fails both ways."""
    return { "keeps_every_restriction": ok, "invents_nothing": True, "request_settings": { "model": "m", "sampling": {} } }


def judge_by_text( predicted, actual, asked, stance=None ):
    """Pass when the texts agree; 'garble' is an unreadable reply."""
    if predicted == "garble": raise aj.JudgeReplyError( "unreadable", "???" )
    return verdict( predicted == actual )


def sample_row( n, kind="yes_no", card=None, inclusion=0.5, predicted="a", actual="b" ):
    return { "pair_id": f"p{n}", "notification_id": card or f"card{n}", "response_type": kind, "pattern": "differ", "inclusion": inclusion,
             "predicted_text": predicted, "actual_text": actual, "refers_to_earlier": False, "stance": "yes",
             "field_key": "", "asked": "Question: Go?" }


def planted( caught=29, missed=1, passed=28, false_alarm=2 ):
    """A stratum of material and fine pairs with a set number of judge errors."""
    plan = [ ( True, True ) ] * caught + [ ( True, False ) ] * missed + [ ( False, False ) ] * passed + [ ( False, True ) ] * false_alarm
    sample   = [ sample_row( n ) for n in range( len( plan ) ) ]
    labels   = [ { "pair_id": f"p{n}", "material_error": human, "readers": { "one": human, "two": human } } for n, ( human, _ ) in enumerate( plan ) ]
    verdicts = [ { "pair_id": f"p{n}", "material": call, "identity": IDENTITY, "request_settings": { "sampling": {} } } for n, ( _, call ) in enumerate( plan ) ]
    key      = { f"p{n}": { "arm": "B1" if n % 2 else "C0", "model": "haiku" } for n in range( len( plan ) ) }
    return sample, verdicts, labels, key


def every_unit( sample ):
    """Name every unit of a sample, so passes reads as "all of them validated"."""
    kinds = sorted( { row[ "response_type" ] for row in sample } )
    return [ name for kind in kinds for name in ( [ f"yes_no:{s}" for s in scoring.STANCES ] if kind == "yes_no" else [ kind ] ) ]


def report_of( parts, current=None, floor_unit="pairs", adopt=None ):
    adopt = every_unit( parts[ 0 ] ) if adopt is None else adopt
    return scoring.build_report( *parts, IDENTITY, current or IDENTITY, floor_unit, adopt )


@pytest.mark.parametrize( "keeps, invents_nothing, material", [ ( True, True, False ), ( True, False, True ), ( False, True, True ), ( False, False, True ) ] )
def test_a_pair_is_material_unless_both_booleans_hold( keeps, invents_nothing, material ):
    assert scoring.says_material( { "keeps_every_restriction": keeps, "invents_nothing": invents_nothing } ) is material


def test_the_identity_is_recorded_once_and_another_is_refused( tmp_path ):
    assert scoring.record_identity( tmp_path / "v", IDENTITY ) == IDENTITY
    assert scoring.record_identity( tmp_path / "v", IDENTITY ) == IDENTITY
    with pytest.raises( aj.JudgeHashMismatch, match="rubric_sha256" ):
        scoring.record_identity( tmp_path / "v", OTHER )
    assert scoring.read_identity( tmp_path / "v" ) == IDENTITY


def test_the_run_resumes_and_keeps_unreadable_replies( tmp_path ):
    out    = tmp_path / "verdicts.jsonl"
    sample = [ sample_row( 1, predicted="a", actual="a" ), sample_row( 2, predicted="garble" ), sample_row( 3 ) ]
    assert scoring.run_judge( sample[ :2 ], judge_by_text, IDENTITY, out, workers=2 ) == 2
    assert scoring.run_judge( sample, judge_by_text, IDENTITY, out ) == 1
    rows = { row[ "pair_id" ]: row for row in map( json.loads, out.read_text().splitlines() ) }
    assert [ rows[ p ][ "material" ] for p in ( "p1", "p2", "p3" ) ] == [ False, None, True ]
    assert rows[ "p2" ][ "raw_reply" ] == "???" and all( row[ "identity" ] == IDENTITY for row in rows.values() )


def test_a_verdict_file_from_another_judge_stops_the_run_before_any_call( tmp_path ):
    out = tmp_path / "verdicts.jsonl"
    out.write_text( json.dumps( { "pair_id": "p1", "identity": OTHER } ) + "\n" )
    def never( *args, **kwargs ): raise AssertionError( "called" )
    with pytest.raises( aj.JudgeHashMismatch ):
        scoring.run_judge( [ sample_row( 2 ) ], never, IDENTITY, out )


def test_an_outage_is_not_recorded_as_a_verdict( tmp_path ):
    def down( *args, **kwargs ): raise RuntimeError( "outage" )
    with pytest.raises( RuntimeError, match="outage" ):
        scoring.run_judge( [ sample_row( 1 ) ], down, IDENTITY, tmp_path / "v.jsonl" )
    assert ( tmp_path / "v.jsonl" ).read_text() == ""


def test_the_report_gives_rates_intervals_agreement_and_passes():
    report = report_of( planted() )
    assert report[ "pooled_passes" ] is True and report[ "passes" ] is False and report[ "class_counts" ] == { "material": 30, "not_material": 30 }
    assert ( report[ "sensitivity" ][ "successes" ], report[ "sensitivity" ][ "trials" ] ) == ( 29, 30 )
    assert report[ "sensitivity" ][ "lower" ] == pytest.approx( 0.8278, abs=1e-4 )
    assert report[ "specificity" ][ "rate" ] == pytest.approx( 28 / 30 )
    assert report[ "specificity" ][ "weighted_rate" ] == pytest.approx( 28 / 30 )
    assert report[ "judge_against_human" ][ "kappa" ] == pytest.approx( 0.9 )
    assert report[ "human_against_human" ][ "one / two" ][ "kappa" ] == pytest.approx( 1.0 )
    assert report[ "request_settings" ] == [ { "sampling": {} } ] and report[ "unscored_strata" ] == []
    assert report[ "card_types" ] == { "yes_no (neither)": "judge not validated", "yes_no (no)": "judge not validated", "yes_no (yes)": "validated" }
    assert report[ "strata" ][ "yes_no/error" ][ "successes" ] == 29 and report[ "patterns" ][ "differ" ][ "trials" ] == 60
    groups = { row[ "group" ]: row for row in report[ "arm_bias" ] }
    assert sum( row[ "n" ] for row in groups.values() ) == 60 and sum( row[ "wrong" ] for row in groups.values() ) == 3
    assert groups[ "C0 (haiku) · material" ][ "bound" ] is not None


@pytest.mark.parametrize( "counts", [ dict( caught=26, missed=4 ), dict( passed=26, false_alarm=4 ) ] )
def test_either_rate_below_the_floor_misses_the_line( counts ):
    assert report_of( planted( **counts ) )[ "pooled_passes" ] is False


def test_an_unreadable_reply_counts_against_the_judge_on_both_sides():
    sample, verdicts, labels, key = planted( caught=30, missed=0, passed=30, false_alarm=0 )
    verdicts[ 0 ][ "material" ] = None
    verdicts[ 59 ][ "material" ] = None
    report = report_of( ( sample, verdicts, labels, key ) )
    assert report[ "sensitivity" ][ "successes" ] == 29 and report[ "specificity" ][ "successes" ] == 29
    assert report[ "unreadable" ] == 2 and report[ "judge_against_human" ][ "n" ] == 58


def test_a_stratum_under_thirty_pairs_is_listed_and_not_scored():
    sample, verdicts, labels, key = planted()
    for n in range( 60, 89 ):
        sample.append( sample_row( n, kind="multiple_choice", card="one-card" if n < 88 else "other" ) )
        labels.append( { "pair_id": f"p{n}", "material_error": True } )
        verdicts.append( { "pair_id": f"p{n}", "material": False, "identity": IDENTITY } )
        key[ f"p{n}" ] = { "arm": "B1", "model": "haiku" }
    labels[ 0 ][ "material_error" ] = None
    report = report_of( ( sample, verdicts, labels, key ) )
    small  = report[ "strata" ][ "multiple_choice/error" ]
    assert ( small[ "trials" ], small[ "successes" ], small[ "cards" ], small[ "scored" ] ) == ( 29, 0, 2, False )
    assert report[ "unscored_strata" ] == [ "multiple_choice/correct", "multiple_choice/error", "yes_no/error" ]
    assert report[ "unresolved" ] == 1 and report[ "sensitivity" ][ "trials" ] == 0 and report[ "pooled_passes" ] is False
    assert set( report[ "card_types" ].values() ) == { "judge not validated" }


def test_an_unscored_cell_leaves_the_other_types_passing():
    sample, verdicts, labels, key = planted( caught=30, missed=0, passed=30, false_alarm=0 )
    sample.append( sample_row( 60, kind="open_ended" ) )
    labels.append( { "pair_id": "p60", "material_error": True } )
    verdicts.append( { "pair_id": "p60", "material": False, "identity": IDENTITY } )
    key[ "p60" ] = { "arm": "B1", "model": "haiku" }
    report = report_of( ( sample, verdicts, labels, key ) )
    assert report[ "pooled_passes" ] is True and report[ "passes" ] is False and report[ "card_types" ][ "open_ended" ] == "judge not validated" and report[ "card_types" ][ "yes_no (yes)" ] == "validated"


def test_no_scored_stratum_never_passes():
    report = report_of( planted( caught=2, missed=0, passed=2, false_alarm=0 ) )
    assert report[ "pooled_passes" ] is False and report[ "arm_bias" ] == []
    assert report[ "sensitivity" ] == { "successes": 0, "trials": 0, "rate": None, "lower": None, "upper": None, "weighted_rate": None }
    assert report[ "judge_against_human" ][ "reason" ] == "no items"


@pytest.mark.parametrize( "field, value", [ ( "material_error", "no" ), ( "material_error", "can't tell" ), ( "material_error", 0 ), ( "readers", { "one": "no" } ) ] )
def test_a_label_that_is_not_a_boolean_is_refused( field, value ):
    parts = planted()
    parts[ 2 ][ 3 ][ field ] = value
    with pytest.raises( ValueError, match="pair p3: a label must be true, false or null" ):
        report_of( parts )


def test_a_reader_who_could_not_tell_is_left_out_of_that_pair():
    parts = planted()
    parts[ 2 ][ 3 ][ "readers" ] = { "one": None, "two": True }
    assert report_of( parts )[ "human_against_human" ][ "one / two" ][ "n" ] == 59


def test_a_missed_line_validates_no_card_type():
    report = report_of( planted( caught=26, missed=4 ) )
    assert report[ "unscored_strata" ] == [] and set( report[ "card_types" ].values() ) == { "judge not validated" }


def test_unresolved_pairs_are_bounded_both_ways_and_readers_are_compared_on_every_pair():
    sample, verdicts, labels, key = planted( caught=30, missed=0, passed=30, false_alarm=0 )
    for n in ( 0, 1, 2, 3, 4 ):
        labels[ n ] = { "pair_id": f"p{n}", "material_error": None, "readers": { "one": True, "two": False } }
    report = report_of( ( sample + [ sample_row( 60 ) ], verdicts + [ dict( verdicts[ 59 ], pair_id="p60" ) ],
                          labels + [ { "pair_id": "p60", "material_error": False } ], dict( key, p60={ "arm": "B1", "model": "haiku" } ) ) )
    assert report[ "unresolved" ] == 5 and report[ "human_against_human" ][ "one / two" ][ "n" ] == 60
    bounds = report[ "unresolved_bounds" ]
    assert ( bounds[ "unresolved_as_error" ][ "sensitivity" ][ "successes" ], bounds[ "unresolved_as_error" ][ "sensitivity" ][ "trials" ] ) == ( 30, 30 )
    assert ( bounds[ "unresolved_as_correct" ][ "specificity" ][ "successes" ], bounds[ "unresolved_as_correct" ][ "specificity" ][ "trials" ] ) == ( 31, 36 )
    assert bounds[ "unresolved_as_correct" ][ "pooled_passes" ] is False


def test_the_worst_case_labels_each_unresolved_pair_against_the_judge():
    sample, verdicts, labels, key = planted( caught=50, missed=0, passed=50, false_alarm=0 )
    for n in range( 100, 112 ):
        call = n % 2 == 0
        sample.append( sample_row( n ) )
        verdicts.append( { "pair_id": f"p{n}", "material": call, "identity": IDENTITY } )
        labels.append( { "pair_id": f"p{n}", "material_error": None } )
        key[ f"p{n}" ] = { "arm": "B1", "model": "haiku" }
    bounds = report_of( ( sample, verdicts, labels, key ) )[ "unresolved_bounds" ]
    assert bounds[ "unresolved_as_error" ][ "pooled_passes" ] and bounds[ "unresolved_as_correct" ][ "pooled_passes" ]
    assert bounds[ "worst" ][ "pooled_passes" ] is False and bounds[ "worst" ][ "sensitivity" ][ "rate" ] == pytest.approx( 50 / 56 )
    assert bounds[ "best" ][ "pooled_passes" ] is True and bounds[ "best" ][ "sensitivity" ][ "rate" ] == 1.0
    verdicts[ -1 ][ "material" ] = None
    again = report_of( ( sample, verdicts, labels, key ) )[ "unresolved_bounds" ]
    assert again[ "worst" ][ "sensitivity" ][ "successes" ] == 50


def test_agreement_says_why_kappa_is_undefined():
    assert scoring.agreement( [ True, True ], [ True, True ] ) == { "n": 2, "kappa": None, "positive": 1.0, "negative": None, "reason": "both used one category" }


@pytest.mark.parametrize( "drop, words", [ ( 1, "no verdict" ), ( 2, "no label" ), ( 3, "no key" ) ] )
def test_a_sampled_pair_with_a_missing_input_is_refused( drop, words ):
    parts = list( planted() )
    if drop == 3: del parts[ 3 ][ "p5" ]
    else: parts[ drop ] = [ row for row in parts[ drop ] if row[ "pair_id" ] != "p5" ]
    with pytest.raises( ValueError, match=words ):
        report_of( parts )


def test_the_report_refuses_another_judge_now_or_in_any_row():
    with pytest.raises( aj.JudgeHashMismatch ):
        report_of( planted(), current=OTHER )
    parts = planted()
    parts[ 1 ][ 7 ][ "identity" ] = OTHER
    with pytest.raises( aj.JudgeHashMismatch ):
        report_of( parts )


def write_folder( folder, parts ):
    """Lay out a validation folder with sample, labels and key files."""
    sample, _, labels, key = parts
    folder.mkdir()
    ( folder / "sample.jsonl" ).write_text( "".join( json.dumps( r ) + "\n" for r in sample ) )
    ( folder / "labels.jsonl" ).write_text( "".join( json.dumps( r ) + "\n" for r in labels ) )
    ( folder / "key.json" ).write_text( json.dumps( key ) )
    return [ "--folder", str( folder ), "--labels", str( folder / "labels.jsonl" ), "--key", str( folder / "key.json" ), "--floor-unit", "pairs", "--adopt", "yes_no:yes" if sample[ 0 ][ "response_type" ] == "yes_no" else sample[ 0 ][ "response_type" ] ]


@pytest.mark.parametrize( "agree, code", [ ( True, 0 ), ( False, scoring.EXIT_FAILED ) ] )
def test_the_command_runs_then_reports( tmp_path, capsys, agree, code ):
    parts = planted( caught=30, missed=0, passed=30, false_alarm=0 )
    for row, label in zip( parts[ 0 ], parts[ 2 ] ):
        row[ "response_type" ]  = "open_ended"
        row[ "predicted_text" ] = "a"
        row[ "actual_text" ]    = "b" if label[ "material_error" ] == agree else "a"
    folder = tmp_path / "v"
    args   = write_folder( folder, parts )
    maker  = lambda model, expected_identity: ( lambda p, a, q, stance=None: dict( verdict( p == a ), identity=expected_identity ) )
    assert scoring.main( [ "run", "--folder", str( folder ) ], make_judge=maker ) == 0
    assert "judged 60 pairs" in capsys.readouterr().out
    assert scoring.main( [ "report" ] + args ) == code
    report = json.loads( ( folder / "report.json" ).read_text() )
    assert report[ "passes" ] is agree and report[ "pooled_passes" ] is agree and set( report[ "inputs" ] ) == { "sample", "verdicts", "labels", "key" }


def test_the_command_refuses_and_writes_no_report( tmp_path, capsys ):
    folder = tmp_path / "v"
    args   = write_folder( folder, planted() )
    assert scoring.main( [ "report", "--folder", str( folder ) ] ) == scoring.EXIT_REFUSED
    assert "needs --labels" in capsys.readouterr().err
    for without in ( args[ :-2 ], args[ :-4 ] + args[ -2: ] ):       # no --adopt, then no --floor-unit
        assert scoring.main( [ "report" ] + without ) == scoring.EXIT_REFUSED
        assert "--floor-unit and --adopt" in capsys.readouterr().err
    scoring.record_identity( folder, OTHER )
    ( folder / "verdicts.jsonl" ).write_text( "" )
    assert scoring.main( [ "report" ] + args ) == scoring.EXIT_REFUSED
    assert "refusing to score" in capsys.readouterr().err and not ( folder / "report.json" ).exists()


def test_agreement_on_self_referring_forecasts_is_split_by_arm_and_card_type():
    sample, verdicts, labels, key = planted( caught=4, missed=0, passed=0, false_alarm=0 )
    for n in ( 0, 1, 2 ): sample[ n ][ "refers_to_earlier" ] = True
    for n in range( 4 ): key[ f"p{n}" ] = { "arm": "B1", "model": "haiku" }
    verdicts[ 0 ][ "material" ] = False        # flagged, judge disagrees
    verdicts[ 1 ][ "material" ] = None         # flagged, unreadable
    labels[ 2 ][ "material_error" ] = None     # flagged, unresolved
    sample.append( sample_row( 4, kind="open_ended" ) )
    labels.append( { "pair_id": "p4", "material_error": False } )
    verdicts.append( { "pair_id": "p4", "material": False, "identity": IDENTITY } )
    key[ "p4" ] = { "arm": "C0", "model": "opus" }
    rows = report_of( ( sample, verdicts, labels, key ) )[ "self_reference" ]
    assert [ ( r[ "arm" ], r[ "response_type" ], r[ "pairs" ], r[ "share_flagged" ] ) for r in rows ] == [
        ( "B1 (haiku)", "yes_no", 4, 0.75 ), ( "C0 (opus)", "open_ended", 1, 0.0 ) ]
    assert [ ( rows[ 0 ][ side ][ "successes" ], rows[ 0 ][ side ][ "trials" ] ) for side in ( "flagged", "unflagged" ) ] == [ ( 0, 2 ), ( 1, 1 ) ]
    assert rows[ 1 ][ "flagged" ][ "rate" ] is None and rows[ 1 ][ "unflagged" ][ "successes" ] == 1


def test_a_sampled_pair_without_a_key_stops_the_self_reference_split():
    with pytest.raises( ValueError, match="p1 has no key" ):
        scoring.self_reference( [ sample_row( 1 ) ], [], {} )


def typed( kind, caught, missed, passed, false_alarm, start=0, cards=None, inclusion=0.5, stance="yes" ):
    """Pairs of one card type with a set confusion table; cards cycles that many card ids."""
    plan = [ ( True, True ) ] * caught + [ ( True, False ) ] * missed + [ ( False, False ) ] * passed + [ ( False, True ) ] * false_alarm
    parts = ( [], [], [], {} )
    for i, ( human, call ) in enumerate( plan ):
        n    = start + i
        card = f"{kind}-{i % cards}" if cards else f"card{n}"
        parts[ 0 ].append( dict( sample_row( n, kind=kind, card=card, inclusion=inclusion ), stance=stance ) )
        parts[ 1 ].append( { "pair_id": f"p{n}", "material": call, "identity": IDENTITY } )
        parts[ 2 ].append( { "pair_id": f"p{n}", "material_error": human } )
        parts[ 3 ][ f"p{n}" ] = { "arm": "B1", "model": "haiku" }
    return parts


def joined( *sets ):
    return ( sum( ( s[ 0 ] for s in sets ), [] ), sum( ( s[ 1 ] for s in sets ), [] ), sum( ( s[ 2 ] for s in sets ), [] ),
             { pair_id: entry for s in sets for pair_id, entry in s[ 3 ].items() } )


def test_each_type_is_decided_on_its_own_pairs_and_pooling_adopts_nothing():
    good, bad = typed( "open_ended", 30, 0, 30, 0 ), typed( "multiple_choice", 26, 4, 30, 0, start=100 )
    big       = typed( "yes_no", 100, 0, 100, 0, start=200 )
    report    = report_of( joined( good, bad, big ) )
    assert report[ "pooled_passes" ] is True and report[ "passes" ] is False and report[ "card_types" ][ "multiple_choice" ] == "judge not validated"
    assert report[ "card_types" ][ "open_ended" ] == "validated" and report[ "card_types" ][ "yes_no (yes)" ] == "validated"


def test_a_type_block_gives_the_confusion_table_rates_intervals_and_cards():
    parts = typed( "open_ended", 29, 1, 28, 2, cards=7 )
    parts[ 1 ][ 29 ][ "material" ] = None          # the one missed error becomes unreadable
    parts[ 2 ][ 59 ][ "material_error" ] = None    # one false alarm becomes unresolved
    block = report_of( parts )[ "types" ][ "open_ended" ]
    assert ( block[ "pairs" ], block[ "unresolved" ], block[ "design" ] ) == ( 60, 1, "sample" ) and "note" not in block
    assert block[ "confusion" ] == { "material": { "material": 29, "not_material": 0, "unreadable": 1 },
                                     "not_material": { "material": 1, "not_material": 28, "unreadable": 0 } }
    assert ( block[ "sensitivity" ][ "successes" ], block[ "sensitivity" ][ "trials" ] ) == ( 29, 30 )
    assert ( block[ "specificity" ][ "successes" ], block[ "specificity" ][ "trials" ] ) == ( 28, 29 )
    assert block[ "sensitivity" ][ "lower" ] == pytest.approx( 0.8278, abs=1e-4 )
    assert block[ "specificity" ][ "weighted_rate" ] == pytest.approx( 28 / 29 )
    assert block[ "class_pairs" ] == { "material": 30, "not_material": 29 } and block[ "cards" ] == { "material": 7, "not_material": 7 }
    assert block[ "verdict" ] == "judge not validated"       # 29 correct pairs, one under the floor


def test_leaving_one_card_out_moves_the_rates_and_names_the_cards_that_change_the_verdict():
    parts = typed( "open_ended", 38, 4, 40, 0 )
    for row in parts[ 0 ][ 38:42 ]: row[ "notification_id" ] = "missed-card"     # all four misses on one card
    for row in parts[ 0 ][ :11 ]:   row[ "notification_id" ] = "caught-card"
    out = report_of( parts )[ "types" ][ "open_ended" ][ "leave_one_card_out" ]
    assert out[ "cards" ] == 69
    assert out[ "sensitivity" ] == { "min": pytest.approx( 27 / 31 ), "max": 1.0 }
    assert out[ "specificity" ] == { "min": 1.0, "max": 1.0 }
    assert out[ "verdict_changes" ] == [ "caught-card" ]


def test_a_yes_no_result_is_split_by_the_stance_the_answer_took():
    report = report_of( joined( typed( "yes_no", 30, 0, 30, 0 ), typed( "yes_no", 2, 0, 1, 0, start=100, stance="no" ) ) )
    assert report[ "card_types" ] == { "yes_no (neither)": "judge not validated", "yes_no (no)": "judge not validated", "yes_no (yes)": "validated" }
    empty = report[ "types" ][ "yes_no (neither)" ]
    assert empty[ "pairs" ] == 0 and empty[ "design" ] == "sample" and empty[ "sensitivity" ][ "rate" ] is None
    assert empty[ "leave_one_card_out" ] == { "cards": 0, "verdict_changes": [], "sensitivity": { "min": None, "max": None },
                                              "specificity": { "min": None, "max": None } }
    assert report[ "types" ][ "yes_no (no)" ][ "pairs" ] == 3


def test_a_batch_census_is_named_and_counts_the_floor_in_pairs():
    block = report_of( typed( "open_ended_batch", 36, 2, 35, 2, cards=25, inclusion=1.0 ) )[ "types" ][ "open_ended_batch" ]
    assert block[ "design" ] == "census" and block[ "note" ].startswith( "75-pair census of the eligible pool" )
    assert block[ "cards" ] == { "material": 25, "not_material": 25 } and block[ "verdict" ] == "validated"
    other = report_of( typed( "open_ended", 30, 0, 30, 0, inclusion=1.0 ) )[ "types" ][ "open_ended" ]
    assert other[ "design" ] == "census" and "note" not in other


def test_an_unknown_stance_is_refused():
    with pytest.raises( ValueError, match="unknown stance 'maybe'" ):
        report_of( typed( "yes_no", 1, 0, 1, 0, stance="maybe" ) )


def test_the_floor_counts_pairs_or_distinct_cards_as_the_caller_says():
    parts = typed( "open_ended_batch", 38, 0, 37, 0, cards=25, inclusion=1.0 )
    pairs, cards = report_of( parts, floor_unit="pairs" ), report_of( parts, floor_unit="cards" )
    assert ( pairs[ "floor_unit" ], cards[ "floor_unit" ] ) == ( "pairs", "cards" )
    assert pairs[ "passes" ] is True and pairs[ "pooled_passes" ] is True and pairs[ "card_types" ] == { "open_ended_batch": "validated" } and pairs[ "unscored_strata" ] == []
    assert cards[ "passes" ] is False and cards[ "pooled_passes" ] is False and cards[ "card_types" ] == { "open_ended_batch": "judge not validated" }
    assert cards[ "unscored_strata" ] == [ "open_ended_batch/correct", "open_ended_batch/error" ]
    for report in ( pairs, cards ):
        block = report[ "types" ][ "open_ended_batch" ]
        assert block[ "class_pairs" ] == { "material": 38, "not_material": 37 } and block[ "cards" ] == { "material": 25, "not_material": 25 }
        assert ( report[ "strata" ][ "open_ended_batch/error" ][ "trials" ], report[ "strata" ][ "open_ended_batch/error" ][ "cards" ] ) == ( 38, 25 )
    enough = report_of( typed( "open_ended", 30, 0, 30, 0, cards=30 ), floor_unit="cards" )
    assert enough[ "card_types" ] == { "open_ended": "validated" }


def test_an_unknown_floor_unit_is_refused():
    with pytest.raises( ValueError, match="floor unit must be one of" ):
        report_of( planted(), floor_unit="rows" )


def test_a_type_weights_each_rate_over_its_own_class():
    block = report_of( typed( "open_ended", 29, 1, 28, 2 ) )[ "types" ][ "open_ended" ]
    assert block[ "sensitivity" ][ "weighted_rate" ] == pytest.approx( 29 / 30 )
    assert block[ "specificity" ][ "weighted_rate" ] == pytest.approx( 28 / 30 )


def test_one_pair_with_inclusion_one_does_not_make_a_census_or_earn_the_batch_note():
    parts = typed( "open_ended_batch", 30, 0, 30, 0 )
    parts[ 0 ][ 0 ][ "inclusion" ] = 1.0
    block = report_of( parts )[ "types" ][ "open_ended_batch" ]
    assert block[ "design" ] == "sample" and "note" not in block


def test_the_unresolved_bounds_read_the_floor_in_the_named_unit():
    parts = typed( "open_ended", 38, 0, 37, 0, cards=25 )
    parts[ 2 ][ 0 ][ "material_error" ] = None
    for unit, expected in ( ( "pairs", True ), ( "cards", False ) ):
        bounds = report_of( parts, floor_unit=unit )[ "unresolved_bounds" ][ "best" ]
        assert bounds[ "pooled_passes" ] is expected
        assert ( bounds[ "types" ][ "open_ended" ][ "verdict" ] == "validated" ) is expected


def test_each_type_has_its_own_best_and_worst_case():
    parts = joined( typed( "open_ended", 33, 0, 33, 0 ), typed( "multiple_choice", 33, 0, 33, 0, start=100 ) )
    for i in range( 4 ): parts[ 2 ][ i ][ "material_error" ] = None       # four open-ended errors still disputed
    report = report_of( parts )
    best, worst = report[ "unresolved_bounds" ][ "best" ][ "types" ], report[ "unresolved_bounds" ][ "worst" ][ "types" ]
    assert report[ "card_types" ] == { "multiple_choice": "validated", "open_ended": "judge not validated" }     # 29 errors resolved
    assert best[ "open_ended" ][ "verdict" ] == "validated" and best[ "open_ended" ][ "sensitivity" ][ "successes" ] == 33
    assert worst[ "open_ended" ][ "verdict" ] == "judge not validated"
    assert ( worst[ "open_ended" ][ "specificity" ][ "successes" ], worst[ "open_ended" ][ "specificity" ][ "trials" ] ) == ( 33, 37 )
    assert best[ "multiple_choice" ] == worst[ "multiple_choice" ] and worst[ "multiple_choice" ][ "verdict" ] == "validated"


@pytest.mark.parametrize( "adopt, code", [
    ( [ "yes_no:yes" ], 0 ), ( [ "yes_no:yes", "open_ended" ], scoring.EXIT_FAILED ), ( [ "yes_no:no" ], scoring.EXIT_FAILED ),
    ( [ "yes_no" ], scoring.EXIT_REFUSED ), ( [ "yes_no:maybe" ], scoring.EXIT_REFUSED ), ( [], scoring.EXIT_REFUSED ) ] )
def test_the_command_exits_on_the_adopted_units_alone( tmp_path, capsys, adopt, code ):
    parts = joined( typed( "yes_no", 30, 0, 30, 0 ), typed( "open_ended", 2, 0, 2, 0, start=100 ) )
    for row, label in zip( parts[ 0 ], parts[ 2 ] ):
        row[ "predicted_text" ], row[ "actual_text" ] = "a", "b" if label[ "material_error" ] else "a"
    folder = tmp_path / "v"
    args   = write_folder( folder, parts )
    args   = args[ :args.index( "--adopt" ) ] + [ word for name in adopt for word in ( "--adopt", name ) ]
    maker  = lambda model, expected_identity: ( lambda p, a, q, stance=None: dict( verdict( p == a ), identity=expected_identity ) )
    scoring.main( [ "run", "--folder", str( folder ) ], make_judge=maker )
    assert scoring.main( [ "report" ] + args ) == code
    assert ( folder / "report.json" ).exists() is ( code != scoring.EXIT_REFUSED )
    if code == scoring.EXIT_REFUSED: return
    report = json.loads( ( folder / "report.json" ).read_text() )
    assert report[ "adopt" ] == adopt and report[ "passes" ] is ( code == 0 )
    assert sorted( report[ "card_types" ] ) == [ "open_ended", "yes_no (neither)", "yes_no (no)", "yes_no (yes)" ]
    assert sorted( report[ "types" ] ) == sorted( report[ "card_types" ] )


def test_an_empty_sample_passes_nothing():
    with pytest.raises( ValueError, match="cannot adopt" ):
        report_of( ( [], [], [], {} ), adopt=[ "open_ended" ] )
    with pytest.raises( ValueError, match="name what is being adopted" ):
        report_of( ( [], [], [], {} ) )


def references( path, rows ):
    """Write one reader's reference file from { pair_id: [ ( atom, span ) ] } and give its path."""
    path.write_text( "".join( json.dumps( { "pair_id": pair_id, "action": "go", "ambiguity": None,
                                            "conditions": [ { "atom": a, "span": s } for a, s in held ] } ) + "\n" for pair_id, held in rows.items() ) )
    return str( path )


ONE = { "p1": [ ( "Only today", "only today" ), ( "keep the log", "keep the log" ), ( "no push", "do not push" ) ], "p2": [] }
TWO = { "p1": [ ( "only  today.", "only today" ), ( "logs stay", "Keep the log" ) ], "p2": [ ( "ask first", "ask first" ) ] }


def test_atom_agreement_pins_a_known_figure_for_wording_and_for_quoted_words( tmp_path ):
    files = { "b": references( tmp_path / "b.jsonl", TWO ), "a": references( tmp_path / "a.jsonl", ONE ) }
    out   = scoring.atom_figures( [ "p1", "p2" ], files )
    assert ( out[ "reference" ], out[ "other" ] ) == ( "a", "b" )
    assert out[ "note" ] == "Both match rules were chosen after seeing the counts, and neither is a pass line."
    for field, shared in ( ( "atom", 1 ), ( "span", 2 ) ):
        block = out[ field ]
        assert ( block[ "reference_atoms" ], block[ "other_atoms" ], block[ "shared_atoms" ] ) == ( 3, 3, shared )
        assert block[ "precision" ] == pytest.approx( shared / 3 ) and block[ "recall" ] == pytest.approx( shared / 3 )
        assert "only_other" not in block
    assert "keep the log" not in json.dumps( out )


@pytest.mark.parametrize( "second, words", [
    ( { "p1": [] }, "each sampled pair once" ), ( { "p1": [], "p2": [], "p3": [] }, "each sampled pair once" ) ] )
def test_a_reference_file_over_other_pairs_is_refused( tmp_path, second, words ):
    files = { "a": references( tmp_path / "a.jsonl", ONE ), "b": references( tmp_path / "b.jsonl", second ) }
    with pytest.raises( ValueError, match=words ):
        scoring.atom_figures( [ "p1", "p2" ], files )


def test_one_reader_a_repeated_pair_or_a_missing_field_is_refused( tmp_path ):
    good = references( tmp_path / "a.jsonl", ONE )
    with pytest.raises( ValueError, match="two readers" ):
        scoring.atom_figures( [ "p1", "p2" ], { "a": good } )
    twice = tmp_path / "t.jsonl"
    twice.write_text( pathlib.Path( good ).read_text() * 2 )
    with pytest.raises( ValueError, match="each sampled pair once" ):
        scoring.atom_figures( [ "p1", "p2" ], { "a": good, "b": str( twice ) } )
    bare = tmp_path / "n.jsonl"
    bare.write_text( "".join( json.dumps( { "pair_id": p, "conditions": [ { "atom": "x" } ] } ) + "\n" for p in ( "p1", "p2" ) ) )
    with pytest.raises( ValueError, match="lacks the field 'span'" ):
        scoring.atom_figures( [ "p1", "p2" ], { "a": good, "b": str( bare ) } )


def test_a_condition_written_as_text_counts_the_same_as_its_dict( tmp_path ):
    text = tmp_path / "t.jsonl"
    rows = { "p1": [ 'Only today [card: "only today"]', 'keep the log [answer: "keep the log"]', 'no push [question: "do not push"]' ], "p2": [] }
    text.write_text( "".join( json.dumps( { "pair_id": p, "conditions": held } ) + "\n" for p, held in rows.items() ) )
    as_dicts = scoring.atom_figures( [ "p1", "p2" ], { "a": references( tmp_path / "a.jsonl", ONE ), "b": references( tmp_path / "b.jsonl", ONE ) } )
    as_text  = scoring.atom_figures( [ "p1", "p2" ], { "a": references( tmp_path / "a.jsonl", ONE ), "b": str( text ) } )
    assert as_text == as_dicts and as_text[ "span" ][ "shared_atoms" ] == 3
    assert scoring.condition_fields( 'go [card: "say "yes" now"]', "w" ) == { "atom": "go", "source": "card", "span": 'say "yes" now' }


@pytest.mark.parametrize( "condition", [ "only today", 'go [card: "x"] trailing', 'go [card: x]', 7, None ] )
def test_a_condition_of_neither_shape_is_refused_by_name( tmp_path, condition ):
    bad = tmp_path / "x.jsonl"
    bad.write_text( "".join( json.dumps( { "pair_id": p, "conditions": [ condition ] if p == "p2" else [] } ) + "\n" for p in ( "p1", "p2" ) ) )
    with pytest.raises( er.LabellingError, match=rf"^BAD_LABEL: {re.escape( str( bad ) )} pair p2: a condition is neither" ):
        scoring.atom_figures( [ "p1", "p2" ], { "a": references( tmp_path / "a.jsonl", ONE ), "b": str( bad ) } )


def test_the_report_command_carries_atom_agreement_and_its_input_shas( tmp_path, capsys ):
    parts  = typed( "open_ended", 1, 0, 1, 0 )
    folder = tmp_path / "v"
    args   = write_folder( folder, parts )
    scoring.main( [ "run", "--folder", str( folder ) ], make_judge=lambda model, expected_identity: ( lambda p, a, q, stance=None: dict( verdict( True ), identity=expected_identity ) ) )
    scoring.main( [ "report" ] + args )
    assert json.loads( ( folder / "report.json" ).read_text() )[ "atom_agreement" ] is None
    one  = references( tmp_path / "a.jsonl", { "p0": [ ( "x", "x" ) ], "p1": [] } )
    two  = references( tmp_path / "b.jsonl", { "p0": [ ( "x", "x" ) ], "p1": [] } )
    scoring.main( [ "report" ] + args + [ "--references", f"one={one}", "--references", f"two={two}" ] )
    report = json.loads( ( folder / "report.json" ).read_text() )
    assert report[ "atom_agreement" ][ "atom" ][ "recall" ] == 1.0 and { "references one", "references two" } <= set( report[ "inputs" ] )
    ( folder / "report.json" ).unlink()
    blank = references( tmp_path / "c.jsonl", { "p0": [ ( " ", "x" ) ], "p1": [] } )
    for extra in ( [ f"one={one}", f"two={blank}" ], [ f"one={one}", f"two={two}", f"one={two}" ] ):
        assert scoring.main( [ "report" ] + args + [ word for item in extra for word in ( "--references", item ) ] ) == scoring.EXIT_REFUSED
        assert not ( folder / "report.json" ).exists()


def test_a_run_given_the_cards_writes_the_question_into_a_sample_drawn_without_it( tmp_path, capsys ):
    sample = [ { key: value for key, value in sample_row( n ).items() if key != "asked" } for n in range( 2 ) ]
    folder = tmp_path / "v"
    folder.mkdir()
    ( folder / "sample.jsonl" ).write_text( "".join( json.dumps( r ) + "\n" for r in sample ) )
    cards = tmp_path / "cards.jsonl"
    cards.write_text( "".join( json.dumps( { "notification_id": r[ "notification_id" ], "response_type": "yes_no", "message": "Go?", "abstract": None,
                                             "options": None, "answer": "stored-answer" } ) + "\n" for r in sample ) )
    seen  = []
    maker = lambda model, expected_identity: ( lambda p, a, q, stance=None: seen.append( q ) or dict( verdict( True ), identity=expected_identity ) )
    assert scoring.main( [ "run", "--folder", str( folder ), "--cards", str( cards ), "--workers", "1" ], make_judge=maker ) == 0
    assert seen == [ "Question: Go?\nThey answered: yes" ] * 2
