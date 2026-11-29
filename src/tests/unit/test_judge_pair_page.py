"""Rick's page for the forecast-pair labels: blind share, disputes and page script."""

import json
import pathlib
import re
import runpy
import shutil
import subprocess
import sys

import pytest

import cosa.utils.util as cu
from cosa.repo.labelling import errors as er
from cosa.repo.labelling import rick_page as rp
from cosa.research.judge_validation import labels
from cosa.research.judge_validation import pair_page as pp
from cosa.utils.file_hash import file_sha256

SCHEMA = { "questions": [ { "header": "Where", "question": "Where to run it?",
                            "options": [ { "label": "Test", "description": "the test server" }, { "label": "Dev" } ] } ] }


def write_lines( path, rows ):
    """Write rows as JSON Lines and return the path as text."""
    path.write_text( "".join( json.dumps( row ) + "\n" for row in rows ), encoding="utf-8" )
    return str( path )


def inputs( folder, count=10, differ=( "p01", "p02" ) ):
    """
    Write a synthetic set of the shape draw.py writes, and two readers' labels.

    Reader two flips material_error on the pairs named in differ, and differs in kind alone on p03.
    """
    cards = [ { "pair_id": f"p{i:02d}", "notification_id": f"n{i:02d}", "field_key": "answer", "actual_text": f"job {i}", "response_type": "yes_no", "message": f"Run job {i}?", "abstract": None,
                "options": None, "answer": f"yes [comment: only on test, job {i}]", "arm": "SECRET-ARM" } for i in range( count ) ]
    forecasts = [ { "pair_id": f"p{i:02d}", "notification_id": f"n{i:02d}", "field_key": "answer", "predicted_text": f"on dev {i}", "model": "SECRET-MODEL" }
                  for i in range( count ) ]
    one = [ { "pair_id": f"p{i:02d}", "material_error": False, "kind": "none", "atom": None, "note": "ONE-NOTE" } for i in range( count ) ]
    two = [ dict( row, material_error=row[ "pair_id" ] in differ, note="TWO-NOTE", kind="invented condition" if row[ "pair_id" ] == "p03" else "none" ) for row in one ]
    return { "answers": write_lines( folder / "answers.jsonl", cards ), "forecasts": write_lines( folder / "forecasts.jsonl", forecasts ),
             "one": write_lines( folder / "one.jsonl", one ), "two": write_lines( folder / "two.jsonl", two ) }


def loaded( folder, **kwargs ):
    """Return ( pairs, readers ) read from a synthetic set."""
    paths   = inputs( folder, **kwargs )
    pairs   = pp.read_pairs( paths[ "answers" ], paths[ "forecasts" ] )
    readers = { name: pp.read_reader( paths[ name ], pairs ) for name in ( "one", "two" ) }
    return pairs, readers


def argv_for( paths, out, seed="s1" ):
    """Return main's arguments for a synthetic set."""
    return [ "--answers", paths[ "answers" ], "--forecasts", paths[ "forecasts" ], "--labels", f"one={paths[ 'one' ]}", "--labels", f"two={paths[ 'two' ]}",
             "--seed", seed, "--out", str( out ) ]


def test_the_join_keeps_only_the_shown_fields_so_no_arm_or_model_reaches_a_page( tmp_path ):
    pairs, readers = loaded( tmp_path )
    html           = pp.render_page( pp.page_items( pairs, sorted( pairs ), [ "p01" ], readers ), "t" )

    assert set( pairs[ "p00" ] ) == { "pair_id", "field_key", "predicted_text", "response_type", "message", "abstract", "options", "answer", "actual_text" }
    assert "SECRET" not in html


@pytest.mark.parametrize( "rows,said", [
    ( [ { "pair_id": "p00", "field_key": "answer", "predicted_text": "x" } ] * 2, "appears twice" ),
    ( [ { "pair_id": "gone", "field_key": "answer", "predicted_text": "x" } ], "held by only one file: 3" ),
    ( [], "holds no pairs" ),
] )
def test_a_forecasts_file_that_does_not_join_is_refused( tmp_path, rows, said ):
    paths = inputs( tmp_path, count=2, differ=() )
    write_lines( tmp_path / "forecasts.jsonl", rows )

    with pytest.raises( er.LabellingError, match=said ):
        pp.read_pairs( paths[ "answers" ], paths[ "forecasts" ] )


@pytest.mark.parametrize( "rows,said", [
    ( [ "p00", "p00" ], "labelled twice" ),
    ( [ "p00" ], "differ on 1 ids" ),
    ( [ "p00", "p01", "p99" ], "differ on 1 ids" ),
] )
def test_labels_that_do_not_cover_exactly_the_pairs_are_refused( tmp_path, rows, said ):
    path = write_lines( tmp_path / "l.jsonl", [ { "pair_id": i, "material_error": True, "kind": "none", "atom": None, "note": "" } for i in rows ] )

    with pytest.raises( er.LabellingError, match=said ):
        pp.read_reader( path, [ "p00", "p01" ] )


def test_a_material_error_that_is_not_a_boolean_is_refused( tmp_path ):
    path = write_lines( tmp_path / "l.jsonl", [ { "pair_id": "p00", "material_error": "no", "kind": "none", "atom": None, "note": "" } ] )

    with pytest.raises( er.LabellingError, match="not true or false" ):
        pp.read_reader( path, [ "p00" ] )


def test_the_blind_share_of_320_is_64_repeatable_and_moves_with_the_seed():
    ids   = [ f"p{i:03d}" for i in range( 320 ) ]
    first = pp.draw_blind( ids, "s1" )

    assert len( first[ "ids" ] ) == 64 and first[ "population" ] == 320
    assert first == pp.draw_blind( list( reversed( ids ) ), "s1" )
    assert first[ "ids" ] != pp.draw_blind( ids, "s2" )[ "ids" ]
    assert first[ "ids_sha256" ] == rp.ids_sha256( first[ "ids" ] )


def test_only_a_difference_in_material_error_is_a_dispute( tmp_path ):
    _, readers = loaded( tmp_path )

    assert readers[ "one" ][ "p03" ][ "kind" ] != readers[ "two" ][ "p03" ][ "kind" ]
    assert pp.disputed_ids( readers[ "one" ], readers[ "two" ] ) == [ "p01", "p02" ]


def test_the_reader_reads_the_files_the_draw_itself_wrote( tmp_path ):
    """The fixtures are draw.write_sample's own output on made-up pairs, unedited."""
    folder = cu.get_project_root() + "/src/tests/fixtures/judge_pair_page/"
    with open( folder + "draw.json", encoding="utf-8" ) as handle:
        receipt = json.load( handle )
    for name in ( "reader-answers.jsonl", "reader-forecasts.jsonl" ):
        assert file_sha256( folder + name ) == receipt[ "files" ][ name ], name

    pairs = pp.read_pairs( folder + "reader-answers.jsonl", folder + "reader-forecasts.jsonl" )
    items = pp.page_items( pairs, sorted( pairs ), [], {} )
    shown = { item[ "card_html" ]: item for item in items }

    assert len( pairs ) == receipt[ "drawn" ] == 6
    picked = shown[ "<p>Made-up multiple_choice question 0?</p>" ]
    assert ( picked[ "question" ], picked[ "answer" ], picked[ "said" ], picked[ "forecast" ] ) == ( "Colour", "Colour: Green", "", "" )
    assert picked[ "options" ] == "Colour\n- Green: made up\n- Blue: made up"
    plain = shown[ "<p>Made-up yes_no question 2?</p>" ]
    assert ( plain[ "said" ], plain[ "comment" ], plain[ "actual" ], plain[ "forecast" ] ) == ( "Yes", "paint it green", "", "paint it green" )
    view = drive( tmp_path, [ [ "click", "start" ], [ "view" ] ], items=[ plain ] )[ "views" ][ 0 ]
    assert ( view[ "said" ], view[ "saidpred" ], view[ "comment" ], view[ "forecast" ], view[ "actual" ] ) == ( "Yes", "Yes", "paint it green", "paint it green", "" )
    assert view[ "optionsbox_shown" ] is False and view[ "answer" ] == "yes [comment: paint it green]"


def test_section_a_holds_no_reader_label_and_section_b_holds_both( tmp_path ):
    pairs, readers = loaded( tmp_path )
    items          = pp.page_items( pairs, [ "p01", "p00" ], [ "p01" ], readers )

    assert [ item[ "key" ] for item in items ] == [ "A:p00", "A:p01", "B:p01" ]
    assert all( item[ "readers" ] == [] for item in items[ :2 ] )
    assert "NOTE" not in json.dumps( items[ :2 ] )
    assert [ ( r[ "name" ], r[ "material_error" ], r[ "note" ] ) for r in items[ 2 ][ "readers" ] ] == [ ( "one", False, "ONE-NOTE" ), ( "two", True, "TWO-NOTE" ) ]


def test_the_ruling_shows_beside_a_dispute_once_it_is_open_and_never_in_the_blind_share( tmp_path ):
    """Items are A:p01 and B:p01: the ruling waits, with the readers, for the blind answer."""
    pairs, readers = loaded( tmp_path )
    items          = pp.page_items( pairs, [ "p01" ], [ "p01" ], readers, "A claim about another question is no error." )

    views = drive( tmp_path, [ [ "go", 0 ], [ "view" ], [ "go", 1 ], [ "view" ], [ "go", 0 ], [ "choose", "no" ], [ "go", 1 ], [ "view" ] ], items=items )[ "views" ]

    assert [ item[ "ruling" ] for item in items ] == [ "", "A claim about another question is no error." ]
    assert [ ( v[ "rulingbox_shown" ], v[ "ruling" ] ) for v in views ] == [ ( False, "" ), ( False, "" ), ( True, "A claim about another question is no error." ) ]


@pytest.mark.parametrize( "kind,field_key,asked", [
    ( "open_ended_batch", "", pp.WHOLE_CARD ),
    ( "open_ended_batch", "audience", "audience" ),
    ( "open_ended", "", "" ),
] )
def test_a_whole_card_batch_pair_says_to_judge_every_field_in_both_sections( tmp_path, kind, field_key, asked ):
    pairs, readers = loaded( tmp_path )
    pairs[ "p01" ].update( response_type=kind, field_key=field_key )

    items = pp.page_items( pairs, [ "p01" ], [ "p01" ], readers )

    assert [ ( item[ "section" ], item[ "question" ] ) for item in items ] == [ ( "A", asked ), ( "B", asked ) ]


def test_options_are_written_out_and_an_unknown_shape_is_shown_whole():
    assert pp.options_text( None ) == ""
    assert pp.options_text( SCHEMA ) == "Where: Where to run it?\n- Test: the test server\n- Dev"
    assert pp.options_text( { "questions": [ { "header": "H", "question": "Q?" } ] } ) == "H: Q?"
    assert json.loads( pp.options_text( [ "x", "y" ] ) ) == [ "x", "y" ]


def test_an_answer_with_picks_is_written_by_header_and_any_other_is_left_as_it_is():
    assert pp.answer_text( json.dumps( { "answers": { "Where": "Test", "When": [ "now", "later" ] } } ) ) == "Where: Test\nWhen: now, later"
    assert pp.answer_text( "yes [comment: only on test]" ) == "yes [comment: only on test]"
    assert pp.answer_text( "[1, 2]" ) == "[1, 2]"
    assert pp.answer_text( None ) == ""


@pytest.mark.parametrize( "text,said", [
    ( None, "" ),
    ( "  \n ", "" ),
    ( "one\ntwo\n\nthree", "<p>one<br>two</p><p>three</p>" ),
    ( "## Head **x**\n- a\n2. b\nafter", "<h4>Head <strong>x</strong></h4><ul><li>a</li><li>b</li></ul><p>after</p>" ),
    ( "intro\n* a", "<p>intro</p><ul><li>a</li></ul>" ),
    ( "text\n```\n**<b>**\n```\nend", "<p>text</p><pre>**&lt;b&gt;**</pre><p>end</p>" ),
    ( "```py\nx = 1", "<pre>x = 1</pre>" ),
    ( "run `a **b** <c>` now", "<p>run <code>a **b** &lt;c&gt;</code> now</p>" ),
    ( "see [the plan](https://example.invalid/x) and <img src=y>", "<p>see the plan and &lt;img src=y&gt;</p>" ),
    ( "~~gone~~ | not a table", "<p><del>gone</del> | not a table</p>" ),
    ( "x\n| A | B |\n|:--|--:|\n| **1** | a \\| <b> |\ny", '<p>x</p><div class="table"><table><tr><th>A</th><th>B</th></tr><tr><td><strong>1</strong></td><td>a | &lt;b&gt;</td></tr></table></div><p>y</p>' ),
    ( "- i\n| a |", '<ul><li>i</li></ul><div class="table"><table><tr><td>a</td></tr></table></div>' ),
    ( "| a |\n| b |", '<div class="table"><table><tr><td>a</td></tr><tr><td>b</td></tr></table></div>' ),
] )
def test_markdown_is_rendered_and_nothing_in_it_becomes_live_markup( text, said ):
    assert pp.markdown_html( text ) == said


@pytest.mark.parametrize( "kind,answer,said,comment", [
    ( "yes_no", "yes", "Yes", "" ),
    ( "yes_no", "no [comment: not today]", "No", "not today" ),
    ( "yes_no", "hmm", "", "hmm" ),
    ( "yes_no", None, "", "" ),
    ( "open_ended", "yes", "", "yes" ),
] )
def test_an_answer_is_split_into_the_stance_and_the_words_added( kind, answer, said, comment ):
    got = pp.said_and_comment( { "response_type": kind, "answer": answer } )

    assert got == ( ( said, comment ) if said else ( "", comment ) )


@pytest.mark.parametrize( "actual,shown", [ ( "no condition added", "" ), ( "only on test", "" ), ( "on test", "on test" ), ( None, "" ) ] )
def test_the_point_in_question_is_shown_only_when_it_adds_something( tmp_path, actual, shown ):
    pairs, readers = loaded( tmp_path )
    pairs[ "p00" ].update( answer="yes [comment: only on test]", actual_text=actual )

    assert pp.page_items( pairs, [ "p00" ], [], readers )[ 0 ][ "actual" ] == shown


def test_the_page_needs_nothing_outside_and_carries_the_offered_choices( tmp_path ):
    pairs, readers = loaded( tmp_path )
    pairs[ "p00" ][ "abstract" ] = "[a](https://example.invalid/) <script>x</script>"
    items          = pp.page_items( pairs, [ "p00" ], [], readers )
    html           = pp.render_page( items, "A <title>" )

    assert not re.search( r"(src|href)\s*=\s*[\"']https?:|@import|url\(|example\.invalid", html )
    assert "<title>A &lt;title&gt;</title>" in html and "__" not in html.split( "<script" )[ 0 ]
    assert "var CHOICES  = " + rp.embed_json( list( pp.CHOICES ) ) + ";" in html
    assert re.search( r'PAGE_ID  = "(\w+)"', html ).group( 1 ) == rp.page_id( [ "A:p00" ] )
    with pytest.raises( er.LabellingError ):
        pp.render_page( [], "t" )


def drive( tmp_path, steps, items=None, saved=None ):
    """Run judge_pair_page_driver.js on a built page under node and return what it reports."""
    if shutil.which( "node" ) is None: pytest.skip( "node is not installed" )
    if items is None:
        pairs, readers = loaded( tmp_path )
        items          = pp.page_items( pairs, [ "p00", "p01" ], [ "p01", "p02" ], readers )
    page, script = tmp_path / "page.html", tmp_path / "steps.json"
    page.write_text( pp.render_page( items, "t" ), encoding="utf-8" )
    script.write_text( json.dumps( steps ), encoding="utf-8" )
    command = [ "node", cu.get_project_root() + "/src/tests/unit/judge_pair_page_driver.js", str( page ), str( script ) ]
    if saved is not None:
        ( tmp_path / "saved.json" ).write_text( json.dumps( saved ), encoding="utf-8" )
        command.append( str( tmp_path / "saved.json" ) )
    result = subprocess.run( command, capture_output=True, text=True, timeout=60 )
    assert result.returncode == 0, result.stderr
    return json.loads( result.stdout.strip().splitlines()[ -1 ] )


START, VIEW = [ "click", "start" ], [ "view" ]


def line( pair_id="p00", section="A", error="no", note="", ts="2026-11-29T10:00:00Z", **more ):
    """Return one export line."""
    return dict( pair_id=pair_id, section=section, material_error=error, note=note, ts=ts, **more )


def test_the_first_screen_says_what_to_do_and_how_long_and_shows_no_item( tmp_path ):
    view = drive( tmp_path, [ VIEW ] )[ "views" ][ 0 ]

    assert view[ "screens" ] == [ "startscreen" ] and view[ "start" ] == "Start" and view[ "tools_shown" ] is True
    assert view[ "length" ] == "4 questions, about 2 minutes (a guess)." and view[ "allyes_shown" ] is True


def test_the_first_screen_claims_all_yes_only_when_that_is_so( tmp_path ):
    pairs, readers = loaded( tmp_path )
    pairs[ "p00" ][ "answer" ] = "no"

    view = drive( tmp_path, [ VIEW ], items=pp.page_items( pairs, [ "p00", "p01" ], [], readers ) )[ "views" ][ 0 ]

    assert view[ "allyes_shown" ] is False


def test_one_choice_saves_and_moves_to_the_next_question( tmp_path ):
    out = drive( tmp_path, [ START, VIEW, [ "button", 1 ], VIEW ] )
    first, second = out[ "views" ]

    assert first[ "screens" ] == [ "itemscreen" ] and first[ "part" ] == "Part 1: on your own · 1 of 2" and first[ "tools_shown" ] is False
    assert [ b[ "text" ] for b in first[ "choices" ] ] == [ "1   Yes, that would be a problem", "2   No, close enough", "3   I can't tell" ]
    assert second[ "part" ] == "Part 1: on your own · 2 of 2" and second[ "done" ] == "1 of 4 answered" and second[ "fill" ] == "25%"
    assert second[ "saved" ] == "Saved your answer: No, close enough. Use Back to change it."
    assert [ ( l[ "pair_id" ], l[ "section" ], l[ "material_error" ] ) for l in out[ "export" ] ] == [ ( "p00", "A", "no" ) ]
    assert set( out[ "export" ][ 0 ] ) == { "pair_id", "section", "material_error", "note", "ts" }
    assert out[ "key" ].startswith( "rick-yes:" )


def test_the_keys_answer_and_move_and_are_ignored_while_typing( tmp_path ):
    ignored = [ [ "key", "1", "TEXTAREA" ], [ "key", "1", "INPUT" ], [ "key", "1", None, "ctrlKey" ], [ "key", "1", None, "metaKey" ],
                [ "key", "1", None, "altKey" ], [ "key", "1", None, "repeat" ], [ "key", "x" ], [ "key", "ArrowRight", "TEXTAREA" ] ]
    out = drive( tmp_path, [ [ "key", "1" ], START ] + ignored + [ VIEW, [ "key", "3", "BUTTON" ], VIEW, [ "key", "ArrowLeft" ], VIEW, [ "key", "ArrowRight" ], VIEW ] )
    still, answered, back, forward = out[ "views" ]

    assert still[ "done" ] == "0 of 4 answered" and still[ "part" ].endswith( "1 of 2" ) and still[ "prev_disabled" ] is True
    assert answered[ "part" ].endswith( "2 of 2" )
    assert back[ "part" ].endswith( "1 of 2" ) and [ b[ "chosen" ] for b in back[ "choices" ] ] == [ False, False, True ] and back[ "saved" ] == ""
    assert forward[ "part" ].endswith( "2 of 2" )
    assert [ l[ "material_error" ] for l in out[ "export" ] ] == [ "cant_tell" ]


def test_part_two_is_announced_once_before_any_reader_is_shown( tmp_path ):
    out = drive( tmp_path, [ START, [ "choose", "no" ], [ "choose", "yes" ], VIEW, [ "choose", "no" ], VIEW, [ "click", "part2back" ], VIEW,
                             [ "click", "next" ], VIEW, [ "click", "part2go" ], VIEW, [ "click", "prev" ], [ "click", "next" ], VIEW ] )
    warned, ignored, went_back, again, second, returned = out[ "views" ]

    assert warned[ "screens" ] == [ "part2screen" ] == ignored[ "screens" ] and "seen" in out[ "saved" ] and len( out[ "export" ] ) == 2
    assert went_back[ "screens" ] == [ "itemscreen" ] and went_back[ "part" ].endswith( "2 of 2" ) and went_back[ "readersbox_shown" ] is False
    assert again[ "screens" ] == [ "part2screen" ]
    assert second[ "part" ] == "Part 2: second look · 1 of 2" and second[ "readersbox_shown" ] is True
    assert second[ "readers" ] == "AI checker 1: close enough\n   ONE-NOTE\nAI checker 2: a problem\n   TWO-NOTE"
    assert returned[ "screens" ] == [ "itemscreen" ] and returned[ "part" ].startswith( "Part 2" )


def test_a_checkers_atom_is_shown_and_an_empty_note_is_not( tmp_path ):
    pairs, readers = loaded( tmp_path )
    readers[ "one" ][ "p01" ].update( note="", atom="ATOM" )
    items = pp.page_items( pairs, [], [ "p01" ], readers )

    view = drive( tmp_path, [ START, [ "click", "part2back" ], [ "click", "part2go" ], VIEW ], items=items )[ "views" ][ 0 ]

    assert view[ "readers" ] == "AI checker 1: close enough\n   About: ATOM\nAI checker 2: a problem\n   TWO-NOTE"


def test_a_disputed_pair_of_the_blind_share_shows_no_reader_until_it_is_labelled_blind( tmp_path ):
    """Items are A:p00, A:p01, B:p01, B:p02."""
    out = drive( tmp_path, [
        [ "go", 1 ], VIEW,
        [ "go", 2 ], [ "choose", "yes" ], [ "note", "peeked" ], VIEW,
        [ "go", 3 ], VIEW,
        [ "go", 2 ], [ "click", "goblind" ], VIEW,
    ] )
    blind, locked, other, taken = out[ "views" ]

    assert blind[ "readersbox_shown" ] is False and "NOTE" not in blind[ "readers" ]
    assert locked[ "locknote" ].startswith( "Answer this one on your own first" ) and locked[ "readers" ] == "" and locked[ "goblind_shown" ] is True
    assert locked[ "ask_shown" ] is False and locked[ "note_disabled" ] is True and all( b[ "disabled" ] for b in locked[ "choices" ] )
    assert "ONE-NOTE" in other[ "readers" ] and "TWO-NOTE" in other[ "readers" ]
    assert taken[ "part" ] == "Part 1: on your own · 2 of 2"
    assert out[ "saved" ][ "answers" ] == {} and out[ "saved" ][ "seen" ] == {}


def test_a_blind_answer_cannot_change_once_its_readers_have_been_shown( tmp_path ):
    """A:p01 is answered, B:p01 is viewed, then every way of editing A:p01 is tried."""
    out = drive( tmp_path, [ [ "go", 1 ], [ "choose", "yes" ], [ "go", 1 ], VIEW, [ "go", 2 ], [ "go", 1 ], [ "choose", "no" ], [ "key", "2" ],
                             [ "note", "after peeking" ], VIEW, [ "go", 0 ], VIEW ] )
    before, after, other = out[ "views" ]

    assert before[ "lockedbox_shown" ] is False and not any( b[ "disabled" ] for b in before[ "choices" ] )
    assert after[ "lockedbox_shown" ] is True and "now fixed" in after[ "locknote" ] and after[ "goblind_shown" ] is False
    assert after[ "note_disabled" ] is True and all( b[ "disabled" ] for b in after[ "choices" ] ) and after[ "ask_shown" ] is True
    assert [ ( l[ "material_error" ], l[ "note" ], l[ "readers_seen" ] ) for l in out[ "export" ] ] == [ ( "yes", "", True ) ]
    assert other[ "lockedbox_shown" ] is False and out[ "saved" ][ "seen" ] == { "p01": True }


def test_the_lock_holds_across_a_reload( tmp_path ):
    saved = drive( tmp_path, [ [ "go", 1 ], [ "choose", "yes" ], [ "go", 2 ], [ "go", 0 ] ] )[ "saved" ]

    out = drive( tmp_path, [ [ "go", 1 ], [ "choose", "no" ], VIEW ], saved=saved )

    assert out[ "views" ][ 0 ][ "lockedbox_shown" ] is True
    assert out[ "export" ][ 0 ][ "material_error" ] == "yes"


def test_a_restore_neither_replaces_a_locked_answer_nor_loses_the_lock( tmp_path ):
    blind  = line( "p01", error="yes" )
    later  = dict( blind, material_error="no", ts="2026-11-29T12:00:00Z" )
    locked = dict( blind, readers_seen=True )
    seen_b = dict( blind, section="B", ts="2026-11-29T11:00:00Z" )
    edit   = [ [ "go", 1 ], [ "choose", "cant_tell" ] ]
    here   = drive( tmp_path, [ [ "go", 1 ], [ "choose", "yes" ], [ "go", 2 ], [ "restore", json.dumps( [ dict( later, ts="2099-01-01T00:00:00Z" ) ] ) ] ] )
    fresh  = drive( tmp_path, [ [ "restore", json.dumps( [ locked ] ) ] ] + edit )
    by_b   = drive( tmp_path, [ [ "restore", json.dumps( [ blind, seen_b ] ) ] ] + edit )
    over   = drive( tmp_path, [ [ "go", 1 ], [ "choose", "no" ], [ "restore", json.dumps( [ later, locked ] ) ] ] + edit )

    assert [ here[ "export" ][ 0 ][ "material_error" ], fresh[ "export" ][ 0 ][ "material_error" ] ] == [ "yes", "yes" ]
    assert by_b[ "export" ][ 0 ][ "material_error" ] == "yes" and by_b[ "export" ][ 0 ][ "readers_seen" ] is True
    assert over[ "export" ][ 0 ][ "material_error" ] == "yes" and over[ "saved" ][ "seen" ] == { "p01": True }


@pytest.mark.parametrize( "kind,answer,shared", [
    ( "yes_no", "no [comment: not today]", "Both answered no." ),
    ( "yes_no", "hmm", "" ),
    ( "multiple_choice", '{"answers": {"Where": "Test"}}', pp.SAME_CHOICE ),
    ( "open_ended", "do it later", "" ),
] )
def test_the_page_says_what_the_two_sides_already_agree_on( tmp_path, kind, answer, shared ):
    pairs, readers = loaded( tmp_path )
    pairs[ "p00" ].update( response_type=kind, answer=answer, actual_text=None, predicted_text=None )

    items = pp.page_items( pairs, [ "p00" ], [], readers )
    view  = drive( tmp_path, [ START, VIEW ], items=items )[ "views" ][ 0 ]

    assert items[ 0 ][ "shared" ] == shared
    assert view[ "forecast" ] == "(no extra conditions)" and view[ "actual" ] == "" and view[ "abstract" ] == "<p>(this card has no further text)</p>"


def test_the_part_the_forecast_is_about_and_a_shorter_summary_of_the_answer_are_shown( tmp_path ):
    pairs, readers = loaded( tmp_path )

    view = drive( tmp_path, [ START, VIEW ], items=pp.page_items( pairs, [ "p00" ], [], readers ) )[ "views" ][ 0 ]

    assert view[ "questionbox_shown" ] is True and view[ "question" ] == "answer"
    assert view[ "actual" ] == "On this point: job 0" and view[ "card" ] == "<p>Run job 0?</p>"


def test_an_open_answer_shows_as_the_comment_with_no_stance( tmp_path ):
    pairs, readers = loaded( tmp_path )
    pairs[ "p00" ].update( response_type="open_ended", answer="do it later", actual_text="do it later" )

    view = drive( tmp_path, [ START, VIEW ], items=pp.page_items( pairs, [ "p00" ], [], readers ) )[ "views" ][ 0 ]

    assert ( view[ "said" ], view[ "comment" ] ) == ( "", "do it later" )


def test_a_stance_with_no_comment_says_there_were_no_extra_conditions( tmp_path ):
    pairs, readers = loaded( tmp_path )
    pairs[ "p00" ][ "answer" ] = "yes"

    view = drive( tmp_path, [ START, VIEW ], items=pp.page_items( pairs, [ "p00" ], [], readers ) )[ "views" ][ 0 ]

    assert view[ "comment" ] == "(no extra conditions)"


def test_a_note_goes_with_the_choice_made_after_it( tmp_path ):
    out = drive( tmp_path, [ START, [ "note", "wrong server" ], [ "choose", "yes" ], [ "click", "prev" ], VIEW ] )
    view = out[ "views" ][ 0 ]

    assert view[ "note" ] == "wrong server" and view[ "note_open" ] is True
    assert out[ "export" ][ 0 ][ "note" ] == "wrong server"


def test_a_note_without_a_choice_stops_the_download_and_names_the_question( tmp_path ):
    steps = [ START, [ "note", "thinking" ], [ "go", 1 ], [ "click", "download" ], VIEW, [ "click", "copy" ], VIEW ]

    downloaded, copied = drive( tmp_path, steps )[ "views" ]

    assert downloaded[ "downloads" ] == 0 and downloaded[ "exportstatus" ].startswith( "Not downloaded: question 1 has a note" )
    assert copied[ "restorestatus" ] == downloaded[ "exportstatus" ] == copied[ "exporttext" ]


def test_the_last_screen_counts_what_is_missing_and_takes_the_reader_back_to_it( tmp_path ):
    out = drive( tmp_path, [ START, [ "click", "next" ], [ "choose", "no" ], [ "click", "part2back" ], [ "click", "next" ], [ "click", "part2go" ],
                             [ "click", "next" ], [ "click", "next" ], VIEW, [ "click", "gomissing" ], VIEW, [ "click", "prev" ] ] )
    done, taken = out[ "views" ]

    assert done[ "screens" ] == [ "donescreen" ] and done[ "donetitle" ] == "Almost there: 1 of 4 answered."
    assert done[ "missingbox_shown" ] is True and done[ "missing" ].startswith( "3 question(s)" ) and done[ "tools_shown" ] is True
    assert taken[ "part" ] == "Part 1: on your own · 1 of 2"


def test_when_every_question_is_answered_the_last_screen_downloads_a_file_the_real_reader_accepts( tmp_path ):
    steps = [ START, [ "choose", "yes" ], [ "choose", "no" ], [ "click", "part2go" ], [ "choose", "cant_tell" ], [ "choose", "yes" ], VIEW,
              [ "click", "download" ], VIEW, [ "click", "review" ], VIEW ]

    out = drive( tmp_path, steps )
    done, downloaded, review = out[ "views" ]
    saved = tmp_path / "export.json"
    saved.write_text( downloaded[ "exporttext" ], encoding="utf-8" )

    assert done[ "screens" ] == [ "donescreen" ] and done[ "donetitle" ] == "All 4 answered. Thank you." and done[ "missingbox_shown" ] is False
    assert downloaded[ "downloads" ] == 1 and re.fullmatch( r"rick-yes-labels-\w{12}-\d{4}-\d\d-\d\d\.json", downloaded[ "downloadName" ] )
    assert downloaded[ "exportstatus" ].startswith( "Downloaded 4 answers as rick-yes-labels-" )
    assert review[ "screens" ] == [ "itemscreen" ] and review[ "part" ].endswith( "1 of 2" )
    assert labels.read_export( saved, { "p00", "p01", "p02" } ) == { "A": { "p00": True, "p01": False }, "B": { "p01": None, "p02": True } }


def test_the_page_resumes_where_it_was_saved( tmp_path ):
    saved = { "answers": { "A:p00": { "material_error": "no", "note": "kept", "ts": "2026-11-29T10:00:00Z" } }, "position": 9 }

    first, second = drive( tmp_path, [ VIEW, START, VIEW ], saved=saved )[ "views" ]

    assert first[ "start" ] == "Continue (1 of 4 answered)" and second[ "part" ] == "Part 1: on your own · 2 of 2"


def test_the_page_works_when_the_browser_will_not_store_anything( tmp_path ):
    out = drive( tmp_path, [ START, [ "choose", "no" ] ], saved="THROWS" )

    assert len( out[ "export" ] ) == 1 and out[ "saved" ] is None


def test_an_export_restores_into_a_fresh_page_and_a_newer_answer_is_kept( tmp_path ):
    old  = line( note="old" )
    new  = line( error="yes", note="new", ts="2026-11-29T11:00:00Z" )
    kept = { "answers": { "A:p00": { "material_error": "cant_tell", "note": "mine", "ts": "2026-11-30T00:00:00Z" } }, "position": 0 }
    bare = { k: v for k, v in new.items() if k != "note" }

    fresh = drive( tmp_path, [ [ "paste", json.dumps( [ new, old ] ) ], VIEW ] )
    held  = drive( tmp_path, [ [ "restore", json.dumps( [ new ] ) ], VIEW ], saved=kept )
    filed = drive( tmp_path, [ [ "restorefile", json.dumps( [ old, bare ] ) ], VIEW ] )

    assert fresh[ "export" ] == [ new ]
    assert fresh[ "views" ][ 0 ][ "restorestatus" ].startswith( "Restored 1 answers (of 1" )
    assert held[ "export" ][ 0 ][ "note" ] == "mine" and held[ "views" ][ 0 ][ "restorestatus" ].startswith( "Restored 0 answers" )
    assert filed[ "export" ] == [ dict( bare, note="" ) ]


def test_no_chosen_file_does_nothing_and_an_unreadable_one_says_so( tmp_path ):
    none, bad = drive( tmp_path, [ [ "restorefile" ], VIEW, [ "restorefile", None ], VIEW ] )[ "views" ]

    assert none[ "restorestatus" ] == "" and bad[ "restorestatus" ] == "Nothing restored: the file could not be read."


@pytest.mark.parametrize( "text,said", [
    ( "not json", "not valid JSON" ),
    ( "{}", "not a list" ),
    ( '[ { "pair_id": "p00" } ]', "lacks pair_id, section or ts" ),
    ( '[ { "pair_id": "p99", "section": "A", "ts": "2026-11-29T10:00:00Z" } ]', "not on this page" ),
    ( '[ { "pair_id": "p00", "section": "A", "ts": "2026-11-29T10:00:00Z", "material_error": "maybe" } ]', "not one the page offers" ),
] )
def test_a_restore_that_is_not_this_pages_export_changes_nothing( tmp_path, text, said ):
    out = drive( tmp_path, [ [ "restore", text ], VIEW ] )

    assert said in out[ "views" ][ 0 ][ "restorestatus" ] and out[ "export" ] == []


def test_the_reader_and_page_hold_for_the_shapes_the_real_files_have( tmp_path ):
    """Invented rows with the shapes of a real yes/no row and a real multiple-choice row."""
    folder = cu.get_project_root() + "/src/tests/fixtures/judge_pair_page/invented/"

    pairs = pp.read_pairs( folder + "reader-answers.jsonl", folder + "reader-forecasts.jsonl" )
    mc, yn = pp.page_items( pairs, sorted( pairs ), [], {} )

    assert "stance" not in pairs[ "inv-yn" ]
    assert ( yn[ "shared" ], yn[ "said" ], yn[ "actual" ], yn[ "forecast" ] ) == ( "Both answered yes.", "Yes", "", "only on a dry day" )
    assert ( mc[ "shared" ], mc[ "answer" ], mc[ "question" ] ) == ( pp.SAME_CHOICE, "Colour: Green", "Colour" )
    assert mc[ "options" ] == "Colour: Which colour?\n- Green: invented\n- Blue: invented"


def test_main_writes_the_page_and_a_receipt_with_the_seed_and_the_drawn_ids( tmp_path, capsys ):
    paths = inputs( tmp_path )
    out   = tmp_path / "page.html"

    assert pp.main( argv_for( paths, out ) + [ "--ruling", "RULED-TEXT" ] ) == 0

    assert "RULED-TEXT" in out.read_text( encoding="utf-8" )
    receipt = json.loads( ( tmp_path / "page.html.receipt.json" ).read_text( encoding="utf-8" ) )
    assert receipt == json.loads( capsys.readouterr().out )
    assert receipt[ "draw" ][ "seed" ] == "s1" and len( receipt[ "draw" ][ "ids" ] ) == 2
    assert receipt[ "draw" ][ "ids_sha256" ] == rp.ids_sha256( receipt[ "draw" ][ "ids" ] )
    assert receipt[ "blind_ids" ] == receipt[ "draw" ][ "ids" ] and receipt[ "stance" ] is None
    assert receipt[ "ruling" ] == "RULED-TEXT" and receipt[ "disputed_ids" ] == [ "p01", "p02" ] and receipt[ "items" ] == 4
    assert set( receipt[ "inputs_sha256" ] ) == { "answers", "forecasts", "one", "two" }
    assert out.read_text( encoding="utf-8" ).startswith( "<!DOCTYPE html>" )


def test_a_page_of_one_stance_keeps_earlier_blind_ids_and_draws_only_from_the_new_file( tmp_path, capsys ):
    """p00 to p09 answer yes except p02 and p08, which answer no; p05 to p09 are the new file."""
    paths = inputs( tmp_path )
    cards = [ json.loads( text ) for text in pathlib.Path( paths[ "answers" ] ).read_text().splitlines() ]
    for card in cards:
        if card[ "pair_id" ] in ( "p02", "p08" ): card[ "answer" ] = "no"
    write_lines( tmp_path / "answers.jsonl", cards )
    ( tmp_path / "old.json" ).write_text( json.dumps( { "draw": { "ids": [ "p00", "p02", "gone" ] } } ) )
    new = write_lines( tmp_path / "new.jsonl", [ { "pair_id": f"p{i:02d}" } for i in range( 5, 10 ) ] )
    out = tmp_path / "page.html"

    assert pp.main( argv_for( paths, out ) + [ "--stance", "yes", "--kept-draw", str( tmp_path / "old.json" ), "--draw-from", new ] ) == 0

    receipt = json.loads( capsys.readouterr().out )
    assert receipt[ "draw" ][ "population" ] == 4 and len( receipt[ "draw" ][ "ids" ] ) == 1
    assert set( receipt[ "draw" ][ "ids" ] ) <= { "p05", "p06", "p07", "p09" }
    assert receipt[ "blind_ids" ] == sorted( receipt[ "draw" ][ "ids" ] + [ "p00" ] )
    assert receipt[ "disputed_ids" ] == [ "p01" ] and receipt[ "items" ] == 3 and receipt[ "stance" ] == "yes"
    assert set( receipt[ "inputs_sha256" ] ) == { "answers", "forecasts", "one", "two", "kept_draw", "draw_from" }


def test_main_never_overwrites_a_page( tmp_path, capsys ):
    out = tmp_path / "page.html"
    out.write_text( "mine", encoding="utf-8" )

    assert pp.main( argv_for( inputs( tmp_path ), out ) ) == 2
    assert out.read_text( encoding="utf-8" ) == "mine" and "never overwritten" in capsys.readouterr().err


@pytest.mark.parametrize( "names", [ ( "one", ), ( "one", "two", "three" ), ( "one", "one" ), ( "one", "two", "two" ) ] )
def test_main_takes_two_differently_named_readers_and_writes_nothing_otherwise( tmp_path, capsys, names ):
    """Every labels file here is readable, so only the count of readers can refuse."""
    paths  = inputs( tmp_path )
    labels = [ part for name in names for part in ( "--labels", f"{name}={paths[ 'one' ]}" ) ]
    argv   = [ "--answers", paths[ "answers" ], "--forecasts", paths[ "forecasts" ], *labels, "--seed", "s1", "--out", str( tmp_path / "page.html" ) ]

    assert pp.main( argv ) == 2
    assert not ( tmp_path / "page.html" ).exists() and "two different readers" in capsys.readouterr().err


def test_main_refuses_an_unreadable_file_and_writes_nothing( tmp_path, capsys ):
    out = tmp_path / "page.html"

    assert pp.main( argv_for( inputs( tmp_path ), out ) + [ "--answers", "nowhere" ] ) == 2
    assert not out.exists() and "cannot build the page" in capsys.readouterr().err


def test_run_as_a_module_exits_with_mains_code( tmp_path, monkeypatch ):
    """An output that exists makes main return 2, so the exit code is main's and not argparse's."""
    out = tmp_path / "page.html"
    out.write_text( "mine", encoding="utf-8" )
    monkeypatch.setattr( sys, "argv", [ "pair_page", *argv_for( inputs( tmp_path ), out ) ] )
    monkeypatch.delitem( sys.modules, "cosa.research.judge_validation.pair_page" )

    with pytest.raises( SystemExit ) as stopped:
        runpy.run_module( "cosa.research.judge_validation.pair_page", run_name="__main__" )

    assert stopped.value.code == 2


def test_an_empty_open_answer_adds_no_words_about_conditions( tmp_path ):
    pairs, readers = loaded( tmp_path )
    pairs[ "p00" ].update( response_type="open_ended", answer=None, actual_text=None )

    view = drive( tmp_path, [ START, VIEW ], items=pp.page_items( pairs, [ "p00" ], [], readers ) )[ "views" ][ 0 ]

    assert view[ "comment" ] == ""


def test_the_answers_can_be_selected_as_text_when_a_download_fails( tmp_path ):
    view = drive( tmp_path, [ START, [ "choose", "no" ], [ "click", "copy" ], VIEW ] )[ "views" ][ 0 ]

    assert view[ "restorestatus" ].startswith( "Text selected" ) and json.loads( view[ "exporttext" ] )[ 0 ][ "pair_id" ] == "p00"


@pytest.mark.parametrize( "steps", [
    [ START, [ "button", 1 ], [ "again", 1 ] ],
    [ START, [ "again", 1 ] ],
] )
def test_a_double_click_answers_no_second_question( tmp_path, steps ):
    """The second click lands on the screen the first one opened: after a choice, or after Start."""
    out  = drive( tmp_path, steps + [ VIEW ] )
    view = out[ "views" ][ 0 ]

    assert len( out[ "export" ] ) == len( steps ) - 2 and view[ "part" ].endswith( f"{len( steps ) - 1} of 2" )
    assert not any( b[ "chosen" ] for b in view[ "choices" ] )


def test_a_click_after_the_pause_answers_the_next_question( tmp_path ):
    out = drive( tmp_path, [ START, [ "button", 1 ], [ "button", 0 ] ] )

    assert [ l[ "material_error" ] for l in out[ "export" ] ] == [ "no", "yes" ]


def test_a_double_click_does_not_pass_the_part_two_warning( tmp_path ):
    out = drive( tmp_path, [ START, [ "choose", "no" ], [ "button", 1 ], [ "again", "part2go" ], VIEW ] )

    assert out[ "views" ][ 0 ][ "screens" ] == [ "part2screen" ] and out[ "saved" ][ "seen" ] == {}


def test_the_page_names_every_kind_of_error_the_readers_were_given( tmp_path ):
    pairs, readers = loaded( tmp_path )
    html           = pp.render_page( pp.page_items( pairs, [ "p00" ], [], readers ), "t" )
    means          = re.search( r'<div id="means"[\s\S]*?</div>', html ).group( 0 )

    for words in ( "did not allow", "skipped something you required", "held back or put off", "something different",
                   "condition or limit you never gave, and it changes what Claude does" ):
        assert words in means, words
    locked = drive( tmp_path, [ [ "go", 2 ], VIEW, [ "go", 0 ], VIEW ] )[ "views" ]
    assert [ v[ "means_shown" ] for v in locked ] == [ False, True ]
