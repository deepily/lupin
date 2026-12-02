"""
Tests for the split answer judge: the tag reader, the route, Rick's rule and the identity.

A stand-in complete() answers the tagger and the judge by the system prompt.
So each test can see which of the two was asked.
"""

import hashlib
import json

import pytest

import cosa.utils.util as cu
from cosa.agents.prediction_engine import answer_judge as aj, answer_tagger as at
from cosa.research.judge_validation import flips, scoring

TAGGER_RUBRIC = cu.get_file_as_string( cu.get_project_root() + at.RUBRIC_PATH )
JUDGE_PASS    = json.dumps( { "actual_atoms": [], "predicted_atoms": [ { "atom": "p", "status": "harmless", "evidence": None } ] } )
JUDGE_FAIL    = json.dumps( { "actual_atoms": [], "predicted_atoms": [ { "atom": "p", "status": "unsupported", "evidence": None } ] } )


def tags( adds, condition=None, changes_work=None ):
    """Write a tagger reply."""
    return json.dumps( { "adds": adds, "condition": condition, "changes_work": changes_work } )


def fake_complete( tagger_reply, judge_reply=JUDGE_PASS, seen=None ):
    """A complete() that gives the tagger and the judge each its own reply, noting who was asked."""
    seen = [] if seen is None else seen
    def complete( model, system, user, query_fn=None ):
        """Answer by the system prompt."""
        who = "tagger" if system == TAGGER_RUBRIC else "judge"
        seen.append( ( who, user ) )
        return tagger_reply if who == "tagger" else judge_reply
    return complete


@pytest.mark.parametrize( "reply, predicted, expected", [
    ( tags( "none" ), "go", { "adds": "none", "condition": None, "changes_work": None } ),
    ( tags( "other" ), "go", { "adds": "other", "condition": None, "changes_work": None } ),
    ( "```json\n" + tags( "condition", "AFTER  the review", "yes" ) + "\n```", "only after the review", { "adds": "condition", "condition": "AFTER  the review", "changes_work": "yes" } ),
    ( tags( "condition", "once the memento is on disk", "no" ), "Yes, once the memento is on disk", { "adds": "condition", "condition": "once the memento is on disk", "changes_work": "no" } ),
] )
def test_a_well_formed_reply_is_read_as_its_tags( reply, predicted, expected ):
    assert at.parse_tags( reply, predicted ) == expected


@pytest.mark.parametrize( "reply, words", [
    ( "no object here", "no JSON object" ),
    ( "[1, 2]", "no JSON object" ),
    ( '{"adds": [1]}', "unknown adds" ),
    ( "{} [", "unknown adds" ),
    ( tags( "maybe" ), "unknown adds" ),
    ( tags( "none", "x", None ), "takes no condition" ),
    ( tags( "other", None, "no" ), "takes no condition" ),
    ( tags( "condition", "after the review", None ), "needs changes_work" ),
    ( tags( "condition", "after the review", "unsure" ), "needs changes_work" ),
    ( tags( "condition", None, "yes" ), "does not quote" ),
    ( tags( "condition", "  ", "yes" ), "does not quote" ),
    ( tags( "condition", "before the run", "yes" ), "does not quote" ),
    ( json.dumps( { "adds": "none", "condition": "null", "changes_work": "null" } ), "takes no condition" ),
    ( json.dumps( { "adds": "condition", "condition": "after the review", "changes_work": "null" } ), "needs changes_work" ),
] )
def test_a_reply_outside_the_tag_sets_is_refused( reply, words ):
    with pytest.raises( aj.JudgeReplyError, match=words ):
        at.parse_tags( reply, "only after the review" )


@pytest.mark.parametrize( "actual, stance, bare", [
    ( "", "yes", True ), ( None, "yes", True ), ( "  \n", "yes", True ),
    ( "weekdays only", "yes", False ), ( "", "no", False ), ( "", "neither", False ), ( "", None, False ),
] )
def test_only_a_yes_with_no_answer_text_is_a_bare_yes( actual, stance, bare ):
    assert at.is_bare_yes( actual, stance ) is bare


@pytest.mark.parametrize( "given, material", [
    ( { "adds": "none", "changes_work": None }, False ),
    ( { "adds": "condition", "changes_work": "no" }, False ),
    ( { "adds": "condition", "changes_work": "yes" }, True ),
    ( { "adds": "other", "changes_work": None }, None ),
] )
def test_the_rule_misses_only_a_condition_that_changes_the_work( given, material ):
    assert at.material_of( given ) is material


@pytest.mark.parametrize( "reply, invents_nothing", [
    ( tags( "none" ), True ),
    ( tags( "condition", "after the review", "no" ), True ),
    ( tags( "condition", "after the review", "yes" ), False ),
] )
def test_the_full_split_decides_a_bare_yes_by_the_tags_and_never_asks_the_judge( reply, invents_nothing ):
    seen    = []
    verdict = at.make_split_judge( "model-x", complete=fake_complete( reply, seen=seen ), mode="split" )( "only after the review", "", "Question: Go?\nThey answered: yes", stance="yes" )
    assert [ who for who, _ in seen ] == [ "tagger" ]
    assert verdict[ "route" ] == at.ROUTE_TAGGER and verdict[ "keeps_every_restriction" ] is True and verdict[ "invents_nothing" ] is invents_nothing
    assert scoring.says_material( verdict ) is ( not invents_nothing )
    assert verdict[ "tagger_reply" ] == reply and verdict[ "raw_reply" ] is None and verdict[ "actual_atoms" ] == []
    assert verdict[ "identity" ] == at.split_identity( "model-x", mode="split" )


def test_the_hybrid_is_the_default_and_passes_only_a_bare_yes_tagged_none():
    seen    = []
    verdict = at.make_split_judge( "model-x", complete=fake_complete( tags( "none" ), seen=seen ) )( "go", "", "Question: Go?", stance="yes" )
    assert [ who for who, _ in seen ] == [ "tagger" ] and verdict[ "route" ] == at.ROUTE_TAGGER and scoring.says_material( verdict ) is False
    assert verdict[ "identity" ][ "split_mode" ] == "hybrid" == at.DEFAULT_MODE


@pytest.mark.parametrize( "reply", [ tags( "condition", "after the review", "no" ), tags( "condition", "after the review", "yes" ), tags( "other" ) ] )
@pytest.mark.parametrize( "judge_reply, material", [ ( JUDGE_PASS, False ), ( JUDGE_FAIL, True ) ] )
def test_the_hybrid_sends_every_bare_yes_not_tagged_none_to_the_judge_and_keeps_the_tags( reply, judge_reply, material ):
    seen    = []
    verdict = at.make_split_judge( "model-x", complete=fake_complete( reply, judge_reply, seen ) )( "only after the review", "", "Question: Go?", stance="yes" )
    assert [ who for who, _ in seen ] == [ "tagger", "judge" ] and verdict[ "route" ] == at.ROUTE_JUDGE
    assert scoring.says_material( verdict ) is material and verdict[ "adds" ] == json.loads( reply )[ "adds" ] and verdict[ "tagger_reply" ] == reply


@pytest.mark.parametrize( "given, material", [
    ( { "adds": "none", "changes_work": None }, False ),
    ( { "adds": "condition", "changes_work": "no" }, None ),
    ( { "adds": "condition", "changes_work": "yes" }, None ),
    ( { "adds": "other", "changes_work": None }, None ),
] )
def test_the_hybrid_rule_decides_only_none( given, material ):
    assert at.hybrid_material_of( given ) is material


def test_an_unknown_mode_is_refused_before_any_call():
    with pytest.raises( ValueError, match="unknown split mode" ):
        at.make_split_judge( "model-x", complete=fake_complete( "unused" ), mode="halfway" )


def test_the_two_modes_have_different_identities():
    hybrid, split = at.split_identity( "model-x" ), at.split_identity( "model-x", mode="split" )
    assert hybrid[ "split_mode" ] == "hybrid" and split[ "split_mode" ] == "split"
    with pytest.raises( aj.JudgeHashMismatch, match="split_mode" ):
        aj.check_identity( hybrid, split )


@pytest.mark.parametrize( "judge_reply, material", [ ( JUDGE_PASS, False ), ( JUDGE_FAIL, True ) ] )
def test_a_bare_yes_tagged_other_goes_on_to_the_judge_and_keeps_its_tags( judge_reply, material ):
    seen    = []
    verdict = at.make_split_judge( "model-x", complete=fake_complete( tags( "other" ), judge_reply, seen ) )( "p", "", "Question: Go?", stance="yes" )
    assert [ who for who, _ in seen ] == [ "tagger", "judge" ]
    assert verdict[ "route" ] == at.ROUTE_JUDGE and verdict[ "adds" ] == "other" and verdict[ "tagger_reply" ] == tags( "other" )
    assert scoring.says_material( verdict ) is material and verdict[ "identity" ] == at.split_identity( "model-x" )


@pytest.mark.parametrize( "actual, stance", [ ( "weekdays only", "yes" ), ( "", "no" ), ( "", None ) ] )
def test_a_pair_that_is_not_a_bare_yes_never_asks_the_tagger( actual, stance ):
    seen    = []
    reply   = json.loads( JUDGE_FAIL )
    if actual: reply[ "actual_atoms" ] = [ { "atom": actual, "status": "missing", "evidence": None } ]
    verdict = at.make_split_judge( "model-x", complete=fake_complete( "unused", json.dumps( reply ), seen ) )( "p", actual, "Question: Go?", stance=stance )
    assert [ who for who, _ in seen ] == [ "judge" ]
    assert verdict[ "route" ] == at.ROUTE_JUDGE and verdict[ "tagger_reply" ] is None
    assert ( verdict[ "adds" ], verdict[ "condition" ], verdict[ "changes_work" ] ) == ( None, None, None )


def test_the_tagger_is_sent_the_question_and_the_forecast_and_no_answer_block( monkeypatch ):
    seen, given = [], []
    monkeypatch.setattr( at.model_transport, "new_suffix", lambda *texts: given.extend( texts ) or "ab12" )
    at.make_split_judge( "model-x", complete=fake_complete( tags( "none" ), seen=seen ) )( "go", None, "Question: Go?", stance="yes" )
    assert given == [ "go", "Question: Go?" ]
    assert seen[ 0 ][ 1 ] == "<asked_ab12>\nQuestion: Go?\n</asked_ab12>\n<predicted_ab12>\ngo\n</predicted_ab12>"
    assert "<actual_" not in seen[ 0 ][ 1 ]
    assert at.build_user_prompt( None, " ", "ab12" ).count( aj.NO_TEXT ) == 2


def test_an_unreadable_tagger_reply_is_raised_as_a_judge_reply_error():
    with pytest.raises( aj.JudgeReplyError, match="unknown adds" ):
        at.make_split_judge( "model-x", complete=fake_complete( tags( "maybe" ) ) )( "p", "", "Q", stance="yes" )


def test_the_split_identity_extends_the_judge_identity_and_moves_with_the_tagger_rubric( tmp_path ):
    other = tmp_path / "tagger.txt"
    other.write_text( TAGGER_RUBRIC + "\nOne more line.\n", encoding="utf-8" )
    base, moved = at.split_identity( "model-x" ), at.split_identity( "model-x", str( other ) )
    assert set( base ) == set( aj.IDENTITY_FIELDS ) | set( at.TAGGER_FIELDS )
    assert { field: base[ field ] for field in aj.IDENTITY_FIELDS } == aj.judge_identity( "model-x" )
    assert moved[ "tagger_rubric_sha256" ] != base[ "tagger_rubric_sha256" ] and moved[ "tagger_prompt_sha256" ] != base[ "tagger_prompt_sha256" ]
    assert { field: moved[ field ] for field in aj.IDENTITY_FIELDS } == { field: base[ field ] for field in aj.IDENTITY_FIELDS }


def test_a_split_judge_under_another_identity_is_refused_before_any_call():
    recorded = dict( at.split_identity( "model-x" ), tagger_rubric_sha256="0" * 64 )
    with pytest.raises( aj.JudgeHashMismatch, match="tagger_rubric_sha256" ):
        at.make_split_judge( "model-x", complete=fake_complete( "unused" ), expected_identity=recorded )


@pytest.mark.parametrize( "recorded_split, current_split", [ ( True, False ), ( False, True ) ] )
def test_a_judge_only_identity_and_a_split_identity_never_pass_for_each_other( recorded_split, current_split ):
    pick = lambda split: at.split_identity( "model-x" ) if split else aj.judge_identity( "model-x" )
    with pytest.raises( aj.JudgeHashMismatch, match="tagger_prompt_sha256" ):
        aj.check_identity( pick( recorded_split ), pick( current_split ) )


def test_the_flips_result_name_of_a_judge_only_identity_is_unchanged_and_a_split_one_differs( tmp_path ):
    identity = aj.judge_identity( "model-x" )
    text     = "|".join( [ identity[ field ] for field in aj.IDENTITY_FIELDS ] + [ "set" ] )
    assert flips.result_path( tmp_path, identity, "set" ).name == f"minimal-pairs-{hashlib.sha256( text.encode( 'utf-8' ) ).hexdigest()[ :16 ]}.json"
    assert flips.result_path( tmp_path, at.split_identity( "model-x" ), "set" ) != flips.result_path( tmp_path, identity, "set" )


def test_scoring_run_with_split_records_the_split_identity_and_passes_each_stance( tmp_path ):
    folder = tmp_path / "v"
    folder.mkdir()
    rows   = [ { "pair_id": "a", "predicted_text": "p", "actual_text": "", "asked": "Q", "stance": "yes" },
               { "pair_id": "b", "predicted_text": "p", "actual_text": "x", "asked": "Q" } ]
    ( folder / "sample.jsonl" ).write_text( "".join( json.dumps( row ) + "\n" for row in rows ), encoding="utf-8" )
    stances = {}
    def maker( model, expected_identity, mode ):
        """Stand in for make_split_judge and note each pair's stance."""
        assert mode == "split"
        def judge( p, a, q, stance=None ):
            """Pass every pair."""
            stances[ a ] = stance
            return { "keeps_every_restriction": True, "invents_nothing": True, "identity": expected_identity }
        return judge
    unused = lambda model, expected_identity: pytest.fail( "the judge-only maker was used" )
    assert scoring.main( [ "run", "--folder", str( folder ), "--model", "model-x", "--split", "--split-mode", "split", "--workers", "1" ], make_judge=unused, make_split_judge=maker ) == 0
    assert scoring.read_identity( folder ) == at.split_identity( "model-x", mode="split" ) and stances == { "": "yes", "x": None }


def test_flips_with_split_runs_the_split_judge_and_gives_it_the_stance( tmp_path ):
    pairs = [ { "id": f"{kind}-{n}", "kind": kind, "message": "Go?", "stance": "yes",
                "actual_text": "c" if kind == "already_asked" else "", "matching_text": "" if kind == "already_asked" else "m",
                "altered_text": "" if kind == "already_asked" else "z", **( { "altered_message": "Go, c?" } if kind == "already_asked" else {} ) }
              for kind in flips.ASKED_KINDS for n in range( flips.PER_KIND ) ]
    path  = tmp_path / "asked.json"
    path.write_text( json.dumps( { "pairs": pairs } ), encoding="utf-8" )
    seen  = set()
    def maker( model, expected_identity, mode ):
        """Stand in for make_split_judge: pass m and empty forecasts, fail z."""
        assert mode == "hybrid"
        def judge( p, a, q, stance=None ):
            """Note the stance and answer by the forecast."""
            seen.add( stance )
            return { "keeps_every_restriction": True, "invents_nothing": p != "z" }
        return judge
    unused = lambda model, expected_identity: pytest.fail( "the judge-only maker was used" )
    code   = flips.main( [ "--pairs", str( path ), "--folder", str( tmp_path / "f" ), "--model", "model-x", "--split" ], make_judge=unused, make_split_judge=maker )
    assert code in ( 0, flips.EXIT_FAILED ) and seen == { "yes" }
    assert scoring.read_identity( tmp_path / "f" ) == at.split_identity( "model-x" )


def test_the_rubric_sends_a_limit_to_other_never_to_condition():
    lines     = TAGGER_RUBRIC.splitlines()
    condition = [ line for line in lines if line.startswith( "- condition:" ) ]
    other     = [ line for line in lines if line.startswith( "- other:" ) ]
    assert len( condition ) == 1 and len( other ) == 1
    assert "limit" not in condition[ 0 ] and "narrower" in other[ 0 ]


def test_the_smoke_test_reads_both_conditions_without_a_model_call( capsys ):
    at.quick_smoke_test()
    out = capsys.readouterr().out
    assert "material=False" in out and "material=True" in out and "answer text does not: False" in out
