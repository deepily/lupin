"""The answer sheet's files: entries, freeze points, the boundary file and the run register."""

import json
import threading

import pytest

from cosa.agents.answer_sheet import boundary, freeze, register, sheet
from cosa.utils.canonical_json import canonical_json
from cosa.utils.jsonl_file import append_jsonl
from answer_sheet_fixtures import NOW, add

JUDGE = { "model": "m", "prompt_sha256": "p" }


class TestEntries:

    def test_entries_are_numbered_and_a_later_one_replaces_its_slot_only( self, tmp_path ):
        first  = add( tmp_path, "a", "answer", "go" )
        never  = add( tmp_path, "a", "never", "skip" )
        second = add( tmp_path, "a", "ask_me" )
        assert [ first[ "entry_id" ], never[ "entry_id" ], second[ "entry_id" ] ] == [ "E1", "E2", "E3" ]
        assert ( never[ "replaces" ], second[ "replaces" ] ) == ( None, "E1" )
        held = sheet.effective( sheet.load_entries( tmp_path ) )
        assert [ entry[ "entry_id" ] for entry in held ] == [ "E2", "E3" ]

    def test_an_edited_sheet_is_refused( self, tmp_path ):
        add( tmp_path )
        path = tmp_path / sheet.SHEET_FILE
        path.write_text( path.read_text().replace( '"seq": 1', '"seq": 7' ) )
        with pytest.raises( sheet.AnswerSheetError, match="edited" ): sheet.load_entries( tmp_path )

    @pytest.mark.parametrize( "change, message", [
        ( { "decision_id": " " },               "decision_id" ),
        ( { "kind": "maybe" },                  "kind" ),
        ( { "decision": "" },                   "decision" ),
        ( { "wordings": [] },                   "wordings" ),
        ( { "wordings": "x" },                  "wordings" ),
        ( { "verdict_ref": "" },                "verdict_ref" ),
        ( { "action": None },                   "action" ),
        ( { "kind": "ask_me" },                 "carries no action" ),
        ( { "facts": [ "" ] },                  "facts" ),
        ( { "options": [ "a" ] },               "options" ),
        ( { "options": { "": "x" } },           "option label" ),
        ( { "options": { "a": "" } },           "option 'a'" ),
        ( { "reason": 3 },                      "reason" ),
    ] )
    def test_an_entry_breaking_a_rule_is_refused_by_name( self, change, message ):
        fields = { "decision_id": "d", "kind": "answer", "decision": "what", "wordings": [ "w" ], "verdict_ref": "card", "action": "do" }
        with pytest.raises( sheet.AnswerSheetError, match=message ): sheet.new_entry( **{ **fields, **change } )


class TestFreeze:

    def test_a_freeze_point_keeps_its_view_after_later_entries( self, tmp_path ):
        add( tmp_path, "a" )
        add( tmp_path, "b", "never", "skip" )
        first = freeze.cut( tmp_path, JUDGE, NOW )
        add( tmp_path, "a", "answer", "stop" )
        add( tmp_path, "c" )
        freeze.cut( tmp_path, JUDGE, NOW )
        assert first[ "name" ] == "F1"
        assert [ entry[ "entry_id" ] for entry in freeze.view( tmp_path, "F1" ) ] == [ "E1", "E2" ]
        assert [ entry[ "entry_id" ] for entry in freeze.view( tmp_path, "F2" ) ] == [ "E2", "E3", "E4" ]
        assert [ entry[ "entry_id" ] for entry in freeze.view( tmp_path, "F1", "only" ) ] == [ "E1", "E2" ]
        add( tmp_path, "d" )
        freeze.cut( tmp_path, JUDGE, NOW )
        assert [ entry[ "entry_id" ] for entry in freeze.view( tmp_path, "F3", "only" ) ] == [ "E2", "E5" ]

    def test_the_hash_ignores_key_order_and_follows_the_judge( self ):
        entries = [ { "a": 1, "b": 2 } ]
        assert freeze.freeze_hash( entries, JUDGE ) == freeze.freeze_hash( [ { "b": 2, "a": 1 } ], dict( reversed( list( JUDGE.items() ) ) ) )
        assert freeze.freeze_hash( entries, JUDGE ) != freeze.freeze_hash( entries, { **JUDGE, "model": "other" } )

    def test_cut_needs_an_identity_and_a_change( self, tmp_path ):
        add( tmp_path )
        for identity in ( {}, "m" ):
            with pytest.raises( sheet.AnswerSheetError, match="identity" ): freeze.cut( tmp_path, identity, NOW )
        freeze.cut( tmp_path, JUDGE, NOW )
        with pytest.raises( sheet.AnswerSheetError, match="nothing changed" ): freeze.cut( tmp_path, JUDGE, NOW )
        assert freeze.cut( tmp_path, { **JUDGE, "model": "other" }, NOW )[ "name" ] == "F2"

    def test_tampering_is_caught( self, tmp_path ):
        add( tmp_path )
        freeze.cut( tmp_path, JUDGE, NOW )
        with pytest.raises( sheet.AnswerSheetError, match="no freeze point" ): freeze.verify( tmp_path, "F9" )
        with pytest.raises( sheet.AnswerSheetError, match="mode must be" ): freeze.view( tmp_path, "F1", "some" )
        path     = tmp_path / sheet.SHEET_FILE
        original = path.read_text()
        path.write_text( original.replace( "re-spin the seat", "delete the seat" ) )
        with pytest.raises( sheet.AnswerSheetError, match="hash" ): freeze.verify( tmp_path, "F1" )
        path.write_text( "" )
        with pytest.raises( sheet.AnswerSheetError, match="covers 1 entries" ): freeze.verify( tmp_path, "F1" )
        freezes = tmp_path / freeze.FREEZE_FILE
        freezes.write_text( freezes.read_text().replace( '"F1"', '"F4"' ) )
        with pytest.raises( sheet.AnswerSheetError, match="edited" ): freeze.load_freezes( tmp_path )


class TestBoundary:

    def test_each_freeze_point_lists_what_it_added_and_replaced( self, tmp_path ):
        add( tmp_path, "a", "answer", "go" )
        freeze.cut( tmp_path, JUDGE, NOW )
        add( tmp_path, "a", "answer", "stop" )
        add( tmp_path, "b" )
        freeze.cut( tmp_path, { **JUDGE, "model": "other" }, NOW )
        rows = json.loads( open( boundary.write_boundary( tmp_path ) ).read() )[ "freeze_points" ]
        assert ( rows[ 0 ][ "added" ], rows[ 0 ][ "replaced" ], rows[ 0 ][ "judge_changed" ] ) == ( [ "E1" ], [], True )
        assert ( rows[ 1 ][ "added" ], rows[ 1 ][ "judge_changed" ] ) == ( [ "E3" ], True )
        assert rows[ 1 ][ "replaced" ] == [ { "entry_id": "E2", "decision_id": "a", "replaces": "E1",
                                              "old": { "kind": "answer", "action": "go" }, "new": { "kind": "answer", "action": "stop" } } ]


class TestSharedWriters:

    def test_append_jsonl_writes_a_bare_file_name_in_the_working_folder( self, tmp_path, monkeypatch ):
        monkeypatch.chdir( tmp_path )
        append_jsonl( "bare.jsonl", { "a": "é" } )
        append_jsonl( str( tmp_path / "deep" / "f.jsonl" ), [ 1 ] )
        assert ( tmp_path / "bare.jsonl" ).read_text( encoding="utf-8" ) == '{"a": "é"}\n'
        assert ( tmp_path / "deep" / "f.jsonl" ).read_text() == "[1]\n"

    def test_canonical_json_is_sorted_and_compact( self ):
        assert canonical_json( { "b": 2, "a": "é" } ) == '{"a":"é","b":2}'


class TestRegister:

    def test_a_write_that_fails_releases_the_lock( self, tmp_path ):
        with pytest.raises( TypeError ): register.record_ask( tmp_path, { "run_id": "r1" }, { "x": object() }, NOW )
        register.record_ask( tmp_path, { "run_id": "r1" }, {}, NOW )
        assert len( register.load_register( tmp_path, row_type="ask" ) ) == 1

    def test_nothing_is_written_without_the_lock( self, tmp_path ):
        ( tmp_path / register.LOCK_FILE ).mkdir()
        with pytest.raises( OSError, match="cannot lock" ): register.record_ask( tmp_path, { "run_id": "r1" }, {}, NOW )
        assert register.load_register( tmp_path ) == []

    def test_one_run_row_however_many_seats_write_at_once( self, tmp_path ):
        def write( index ): register.record_ask( tmp_path, { "run_id": "r1", "arm": "A" }, { "n": index }, NOW )
        threads = [ threading.Thread( target=write, args=( index, ) ) for index in range( 8 ) ]
        for thread in threads: thread.start()
        for thread in threads: thread.join()
        assert len( register.load_register( tmp_path, "r1", "run" ) ) == 1
        assert sorted( row[ "n" ] for row in register.load_register( tmp_path, row_type="ask" ) ) == list( range( 8 ) )

    def test_outcomes_and_boundaries( self, tmp_path ):
        assert register.load_register( tmp_path ) == []
        with pytest.raises( ValueError, match="no run" ): register.record_outcome( tmp_path, "r1", "done", NOW )
        register.record_ask( tmp_path, { "run_id": "r1" }, {}, NOW )
        register.record_outcome( tmp_path, "r1", "done", NOW )
        register.record_boundary( tmp_path, "fix", "abc", NOW )
        assert register.load_register( tmp_path, row_type="outcome" )[ 0 ][ "outcome" ] == "done"
        assert register.load_register( tmp_path, row_type="boundary" )[ 0 ][ "commit" ] == "abc"
        assert register.load_register( tmp_path, run_id="r2" ) == []
