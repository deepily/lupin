"""
Unruled settings keep saved checks, and a writer's name needs the server's record.

Every check runs with a stand-in judge, so nothing is sent.
"""
import copy
import json

import pytest

from cosa.agents.demo_narration import video_folder as folders
from cosa.agents.process_explainer import checks, edits, host_command, run_folder as runs, scenes, typed
from cosa.utils.file_hash import file_sha256
from tests.unit.test_process_explainer_checks import Done, Site, StandIn, rulings, said, scene_data, site  # noqa: F401 -- site is a fixture
from tests.unit.test_process_explainer_run_folder import ADMIN

PERSON = ADMIN[ "email" ]


@pytest.fixture( autouse=True )
def videos( tmp_path, monkeypatch ):
    """The record lives in a scratch demo videos folder, never the checkout's own."""
    root = tmp_path / "videos"
    monkeypatch.setattr( folders, "demo_root", lambda project_root=None: root )
    return root


def with_settings( data, **settings ):
    data[ "scenes" ][ 0 ].update( settings )
    return data


def refusing(): return StandIn( said( json.dumps( rulings( "adds", "ok", "ok" ) ) ) )


def unread( argv, **options ):
    """A runner that answers the version and fails the test if the judge is asked."""
    if argv[ 1: ] == [ "--version" ]: return Done( "1.6.0\n" )
    raise AssertionError( "the judge was asked again" )


def as_before( site ):
    """Rewrite checks.json as a run made before content hashes left it."""
    saved = site.saved()
    saved[ "judged" ][ "scene_file" ] = file_sha256( site.scene )
    ( site.folder / checks.CHECKS_NAME ).write_text( json.dumps( saved ), encoding="utf-8" )


def test_a_pause_and_a_full_page_choice_keep_the_saved_verdicts_and_acceptance( site ):
    site.fails( refusing() )
    line = site.saved()[ "lines" ][ 0 ]
    checks.accept_line( site.scene, site.repos, site.folder, "a-tap", 1, rests_on=line[ "rests_on" ], fault=line[ "fault" ], reason=line[ "reason" ], person=PERSON )
    site.write( with_settings( scene_data(), pause=3, key_point_page=True ) )
    again = site.check( unread )
    assert again[ "lines" ][ 0 ][ "acceptance" ][ "by" ] == PERSON


def test_changing_the_pause_alone_keeps_every_line_hash( site ):
    before = checks.read_checked_files( site.scene, site.repos )[ 2: ]
    site.write( with_settings( scene_data(), pause=2.5, key_point_page=True ) )
    assert checks.read_checked_files( site.scene, site.repos )[ 2: ] == before


def test_a_result_saved_by_the_files_bytes_is_still_read_and_is_not_judged_again( site ):
    site.check( StandIn() )
    as_before( site )
    assert checks.read_checks( site.scene, site.repos, site.folder )[ "result" ] == checks.PASS
    assert site.check( unread )[ "result" ] == checks.PASS


def test_saving_a_new_pause_moves_an_old_result_onto_the_content_first( site ):
    site.check( StandIn() )
    as_before( site )
    checks.settle_saved( site.scene, scene_data(), site.folder )
    site.write( with_settings( scene_data(), pause=4 ) )
    assert checks.read_checks( site.scene, site.repos, site.folder )[ "result" ] == checks.PASS


def test_settling_writes_nothing_without_a_result_for_these_bytes( site ):
    checks.settle_saved( site.scene, scene_data(), site.folder )
    assert not ( site.folder / checks.CHECKS_NAME ).exists()
    site.check( StandIn() )
    held = ( site.folder / checks.CHECKS_NAME ).stat().st_mtime_ns
    checks.settle_saved( site.scene, scene_data(), site.folder )
    assert ( site.folder / checks.CHECKS_NAME ).stat().st_mtime_ns == held


def claimed( person=PERSON ):
    data = scene_data()
    data[ "scenes" ][ 0 ][ "lines" ][ 0 ][ "written_by" ] = person
    return data


def test_a_name_written_into_the_file_by_hand_gets_the_strict_check( site ):
    site.write( claimed() )
    failed = site.fails( refusing() )
    assert failed.checks[ "result" ] == checks.REFUSED and "typed_by" not in failed.checks[ "lines" ][ 0 ] and not checks.may_be_narrated( failed.checks )


def test_a_recorded_sentence_carries_the_name_the_record_holds( site ):
    typed.record_typed( [ ( "The phone asks the server to wait.", PERSON ) ] )
    site.write( claimed() )
    assert site.check( refusing() )[ "lines" ][ 0 ][ "typed_by" ] == PERSON
    assert checks.read_checks( site.scene, site.repos, site.folder )[ "lines" ][ 0 ][ "typed_by" ] == PERSON


def test_a_record_under_another_name_proves_nothing( site ):
    typed.record_typed( [ ( "The phone asks the server to wait.", "someone@example.com" ) ] )
    site.write( claimed() )
    assert "typed_by" not in site.fails( refusing() ).checks[ "lines" ][ 0 ]


def test_the_record_keeps_every_entry_and_passes_over_a_broken_line( videos ):
    typed.record_typed( [] )
    assert typed.read_typed() == set() and not videos.exists()
    typed.record_typed( [ ( "One.", "a" ) ] )
    with open( videos / typed.RECORD_NAME, "a", encoding="utf-8" ) as f: f.write( "not json\n[1]\n{}\n" )
    typed.record_typed( [ ( "Two.", "b" ) ] )
    assert typed.read_typed() == { ( "One.", "a" ), ( "Two.", "b" ) }


def test_only_words_new_under_the_name_count_as_typed():
    before = claimed()
    after  = with_settings( claimed(), key_point="Wait", key_point_by=PERSON )
    after[ "scenes" ][ 1 ][ "lines" ][ 0 ] = { "text": "It comes back.", "written_by": PERSON }
    assert edits.list_typed( before, after, PERSON ) == [ ( "Wait", PERSON ), ( "It comes back.", PERSON ) ]
    assert edits.list_typed( after, after, PERSON ) == []


def test_a_key_point_with_a_newline_is_refused( site ):
    site.write( with_settings( scene_data(), key_point="Wait\n" ) )
    with pytest.raises( scenes.ScriptError, match="one line of text" ): scenes.load_scenes( site.scene, site.repos )


# ---- the key point is checked like a sentence ----

def keyed( text="Nothing is lost", **more ): return with_settings( scene_data(), key_point=text, **more )


def test_the_judge_is_shown_a_key_point_after_its_scenes_lines( site ):
    site.write( keyed() )
    judge = StandIn( said( json.dumps( rulings( "ok", "ok", "ok", "ok" ) ) ) )
    found = site.check( judge )
    entry = [ line for line in found[ "lines" ] if line[ "scene" ] == "a-tap" ][ -1 ]
    assert ( entry[ "line" ], entry[ "text" ], entry[ "result" ] ) == ( len( scene_data()[ "scenes" ][ 0 ][ "lines" ] ) + 1, "Nothing is lost", checks.PASS )
    assert 'not spoken, shown on screen in the pause after the scene] "Nothing is lost"' in judge.prompts[ 0 ]


def test_a_typed_key_point_carries_its_writer_to_the_check():
    lines = scenes.list_said( keyed( key_point_by=PERSON )[ "scenes" ][ 0 ] )
    assert lines[ -1 ] == { "text": "Nothing is lost", "key_point": True, "written_by": PERSON }
    assert scenes.list_said( keyed()[ "scenes" ][ 0 ] )[ -1 ] == { "text": "Nothing is lost", "key_point": True }
    assert scenes.list_said( scene_data()[ "scenes" ][ 0 ] ) == scene_data()[ "scenes" ][ 0 ][ "lines" ]


def test_new_key_point_words_need_a_new_check_and_keep_what_the_lines_rest_on( site ):
    before = checks.read_checked_files( site.scene, site.repos )[ 2: ]
    site.write( keyed() )
    data, explainer, hashes, lines = checks.read_checked_files( site.scene, site.repos )
    assert hashes != before[ 0 ]
    assert [ line[ "rests_on" ] for line in lines if line[ "text" ] != "Nothing is lost" ] == [ line[ "rests_on" ] for line in before[ 1 ] ]
    one = next( line[ "rests_on" ] for line in lines if line[ "text" ] == "Nothing is lost" )
    site.write( keyed( "Something is lost" ) )
    assert one != next( line[ "rests_on" ] for line in checks.read_checked_files( site.scene, site.repos )[ 3 ] if line[ "text" ] == "Something is lost" )


# ---- a doubt about a typed sentence is advice ----

def typed_and_doubted( site, record=True, **over ):
    data = scene_data()
    data[ "scenes" ][ 0 ][ "lines" ][ 0 ][ "written_by" ] = PERSON
    data[ "scenes" ][ 0 ].update( over )
    site.write( data )
    if record: typed.record_typed( [ ( data[ "scenes" ][ 0 ][ "lines" ][ 0 ][ "text" ], PERSON ) ] )
    return data


def test_a_doubt_about_a_typed_sentence_is_saved_and_stops_nothing( site, capsys ):
    typed_and_doubted( site )
    found = site.check( refusing() )
    line  = found[ "lines" ][ 0 ]
    assert ( found[ "result" ], line[ "result" ], line[ "fault" ], line[ "typed_by" ], line[ "acceptance" ] ) == ( checks.REFUSED, checks.REFUSED, "adds", PERSON, None )
    assert checks.is_advice( line ) and checks.may_be_narrated( checks.read_checks( site.scene, site.repos, site.folder ) )
    assert site.check( unread )[ "lines" ][ 0 ][ "fault" ] == "adds"
    host_command._print_checks( found )
    assert "line 1: advice (adds" in capsys.readouterr().out
    accepted = checks.accept_line( site.scene, site.repos, site.folder, "a-tap", 1, rests_on=line[ "rests_on" ], fault=line[ "fault" ], reason=line[ "reason" ], person=PERSON )
    assert not checks.is_advice( accepted[ "lines" ][ 0 ] ) and checks.may_be_narrated( accepted )


def test_the_same_sentence_with_a_name_the_record_does_not_hold_is_refused( site ):
    typed_and_doubted( site, record=False )
    with pytest.raises( checks.ChecksFailed, match="line 1, adds" ):
        site.check( refusing() )


def test_a_doubt_about_claudes_sentence_still_stops_and_names_only_that_one( site ):
    typed_and_doubted( site )
    with pytest.raises( checks.ChecksFailed ) as stopped:
        site.check( StandIn( said( json.dumps( rulings( "adds", "adds", "ok" ) ) ) ) )
    assert "line 2, adds" in str( stopped.value ) and "line 1, adds" not in str( stopped.value )


def test_a_false_quote_still_stops_a_typed_scene( site ):
    typed_and_doubted( site, quote="no such words are here" )
    with pytest.raises( checks.ChecksFailed, match="quotes" ):
        site.check( StandIn() )


def test_a_typed_key_point_the_judge_doubts_is_advice_too( site ):
    site.write( keyed( key_point_by=PERSON ) )
    typed.record_typed( [ ( "Nothing is lost", PERSON ) ] )
    found = site.check( StandIn( said( json.dumps( rulings( "ok", "ok", "adds", "ok" ) ) ) ) )
    assert [ checks.is_advice( line ) for line in found[ "lines" ] ].count( True ) == 1


def test_a_typed_sentence_that_could_not_be_checked_still_stops( site ):
    typed_and_doubted( site )
    with pytest.raises( checks.ChecksFailed, match="could not check" ):
        site.check( StandIn( said( "not a ruling" ) ) )


def test_one_word_changed_after_typing_is_no_longer_the_typed_sentence( site ):
    data = typed_and_doubted( site )
    line = data[ "scenes" ][ 0 ][ "lines" ][ 0 ]
    line[ "text" ] = line[ "text" ][ :-1 ] + " again."
    site.write( data )
    with pytest.raises( checks.ChecksFailed, match="line 1, adds" ):
        site.check( refusing() )


def test_typed_sentences_that_could_not_be_checked_stop_nothing_and_stay_unchecked( site ):
    data  = scene_data()
    lines = [ line for scene in data[ "scenes" ] for line in scene[ "lines" ] ]
    for line in lines: line[ "written_by" ] = PERSON
    site.write( data )
    typed.record_typed( [ ( line[ "text" ], PERSON ) for line in lines ] )
    found = site.check( StandIn( said( "not a ruling" ) ) )
    assert [ ( line[ "result" ], line[ "typed_by" ], checks.is_advice( line ) ) for line in found[ "lines" ] ] == [ ( checks.COULD_NOT_CHECK, PERSON, True ) ] * len( lines )
    assert checks.may_be_narrated( found )
    later = site.check( StandIn( said( json.dumps( rulings( *[ "ok" ] * len( lines ) ) ) ) ) )
    assert [ line[ "result" ] for line in later[ "lines" ] ] == [ checks.PASS ] * len( lines )


def test_claudes_unchecked_sentence_still_stops_beside_typed_ones( site ):
    data  = scene_data()
    lines = [ line for scene in data[ "scenes" ] for line in scene[ "lines" ] ]
    for line in lines[ 1: ]: line[ "written_by" ] = PERSON
    site.write( data )
    typed.record_typed( [ ( line[ "text" ], PERSON ) for line in lines[ 1: ] ] )
    failed = site.fails( StandIn( said( "not a ruling" ) ) )
    assert [ checks.is_advice( line ) for line in failed.checks[ "lines" ] ] == [ False ] + [ True ] * ( len( lines ) - 1 )


def first_check( site ):
    """A checked file, then Rick types over its first sentence."""
    site.write( scene_data() )
    site.check( StandIn( said( json.dumps( rulings( "ok", "ok", "ok" ) ) ) ) )
    data = scene_data()
    line = data[ "scenes" ][ 0 ][ "lines" ][ 0 ]
    line[ "text" ], line[ "written_by" ] = line[ "text" ][ :-1 ] + " again.", PERSON
    return data


def may( site, data ):
    site.write( data )
    return checks.may_draw_first( str( site.scene ), site.repos, str( site.folder ) )


def test_only_typed_changes_may_be_drawn_before_the_judge_answers( site ):
    data = first_check( site )
    assert not may( site, data )      # the record does not hold the words yet
    typed.record_typed( [ ( data[ "scenes" ][ 0 ][ "lines" ][ 0 ][ "text" ], PERSON ) ] )
    assert may( site, data )
    del data[ "scenes" ][ 0 ][ "lines" ][ 0 ][ "written_by" ]
    assert not may( site, data )      # the file names nobody, so the sentence is Claude's


def test_a_file_never_checked_or_unchanged_is_not_drawn_early( site ):
    assert not may( site, scene_data() )
    site.check( StandIn( said( json.dumps( rulings( "ok", "ok", "ok" ) ) ) ) )
    assert not may( site, scene_data() )


def test_a_false_quote_a_new_explainer_or_a_failed_check_is_not_drawn_early( site ):
    data = first_check( site )
    typed.record_typed( [ ( data[ "scenes" ][ 0 ][ "lines" ][ 0 ][ "text" ], PERSON ) ] )
    quoted = copy.deepcopy( data )
    quoted[ "scenes" ][ 1 ][ "quote" ] = "everything is lost on the way"
    assert not may( site, quoted )
    saved = site.folder / checks.CHECKS_NAME
    held  = json.loads( saved.read_text() )
    saved.write_text( json.dumps( { **held, "judged": { **held[ "judged" ], "explainer": "0" * 64 } } ) )
    assert not may( site, data )
    held[ "lines" ][ 1 ].update( result=checks.REFUSED, fault="adds", reason="no" )
    saved.write_text( json.dumps( held ) )
    assert not may( site, data )
