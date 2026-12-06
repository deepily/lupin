"""
Unit tests for duplicate_check.proof.label_prep: planting, monolith pairs, packets, key.
"""
import asyncio
import json
import pathlib
import subprocess

import pytest

from cosa.repo.doc_lint import model_transport
from cosa.repo.labelling import errors as lb_errors
from cosa.repo.labelling import packets as lb_packets
from cosa.repo.duplicate_check import blind
from cosa.repo.duplicate_check import errors as err
from cosa.repo.duplicate_check import extract as ex
from cosa.repo.duplicate_check import frozen as fz
from cosa.repo.duplicate_check.proof import label_prep as lp
from cosa.repo.duplicate_check.proof import monolith_pairs as mp
from cosa.repo.duplicate_check.proof import plant
from cosa.repo.symindex import need_input

PY_FIT = "def fit( rows ):\n    total = 0\n    for row in rows:\n        if row > 1:\n            total = total + row * 2\n    return total\n"
SENTENCE = "A function that adds up the given numbers and returns the total."
CFG = { "min_nodes": 25, "clone_cover": 0.5, "body_chars": 10000, "config_sha": "c" * 64, "jscpd": fz.JSCPD }


class FakeEmbed:
    """Embed a text as its word counts over a fixed vocabulary, so unlike texts differ."""

    VOCAB = ( "alpha", "beta", "gamma", "delta", "return", "const", "total", "items" )

    def embed( self, texts, content_type, role ):
        return [ [ float( t.count( w ) ) for w in self.VOCAB ] for t in texts ]

    def info( self ):
        return { "engines": { "code": { "revision": "r1", "model": "m" } } }


def js_function( name, body_words ):
    """Return a script function long enough to be judged, whose body repeats the words given."""
    lines = "\n".join( f"    const {w}{i} = items.map( x => x + {i} ).filter( x => x > {i} );" for i, w in enumerate( body_words ) )
    return f"function {name}( items ) {{\n{lines}\n    return items.length;\n}}\n"


# ---- small helpers ----------------------------------------------------------------------------------------------

@pytest.mark.parametrize( "reply, expected", [
    ( "```python\ndef f():\n    return 1\n```", "def f():\n    return 1" ),
    ( "```\nx = 1\n```", "x = 1" ),
    ( "  def f(): pass  \n", "def f(): pass" ),
] )
def test_unfence_removes_exactly_one_surrounding_fence_and_nothing_else( reply, expected ):
    assert lp.unfence( reply ) == expected


def test_make_ask_passes_the_model_and_both_prompts_and_unfences_the_reply():
    seen = []
    async def complete( model, system, user ):
        seen.append( ( model, system, user ) )
        return "```ts\nfunction a() {}\n```"
    assert lp.make_ask( complete, "m1" )( "sys", "usr" ) == "function a() {}"
    assert seen == [ ( "m1", "sys", "usr" ) ]


def test_script_shape_reads_a_function_a_bare_method_and_returns_none_for_a_non_function():
    func   = lp.script_shape( "function a( x ) { return x + 1; }" )
    method = lp.script_shape( "a( x ) { return x + 1; }" )
    assert func and method and len( func & method ) >= 4          # the same body, a declaration against a member, so they share most windows and not all
    assert lp.script_shape( "const value = 5;" ) is None
    assert lp.script_shape( "function a( x ) { return x + 1; }" ) != lp.script_shape( "function a( x ) { for ( const y of x ) { if ( y ) { while ( y ) { y--; } } } return x; }" )


def test_the_need_for_a_python_definition_comes_from_need_input_and_a_script_one_is_stripped( monkeypatch ):
    got  = need_input.NeedInput( member_id="m.fit", kind="function", text="def NAME(): pass", forbidden=[ "fit" ] )
    monkeypatch.setattr( plant, "python_need", lambda rec, root: got )
    assert lp._need_for( { "lang": "py" }, "/r" ) is got
    rec  = { "lang": "ts", "id": "d-1", "name": "Panel.render", "declared": [ "items" ], "text": "render( items ) { return items; }" }          # a class member: the name is qualified, the source holds the bare name
    need = lp._need_for( rec, "/r" )
    assert ( need.kind, need.member_id, need.forbidden ) == ( "method", "d-1", [ "render", "items" ] ) and need.text == "NAME( ARG1 ) { return ARG1; }"
    nested = lp._need_for( { **rec, "name": "outer.<locals>.inner" }, "/r" )
    assert nested.kind == "function"
    assert lp._need_for( { **rec, "name": "plain" }, "/r" ).kind == "function"


def test_a_script_need_leaves_short_local_names_alone_so_a_sentence_can_use_the_words_a_and_b():
    rec  = { "lang": "ts", "id": "d-1", "name": "pick", "declared": [ "a", "b", "xs", "items" ], "text": "pick( a, b, xs, items ) { return a + b + xs + items; }" }
    need = lp._need_for( rec, "/r" )
    assert need.forbidden == [ "pick", "items" ] and "a" not in need.forbidden and "b" not in need.forbidden and "xs" not in need.forbidden
    assert need.text == "NAME( a, b, xs, ARG1 ) { return a + b + xs + ARG1; }"


def test_a_retry_names_the_own_word_the_last_sentence_used_and_how_long_it_was():
    need  = need_input.NeedInput( member_id="m", kind="function", text="def NAME(): pass", forbidden=[ "fit" ] )
    users = []
    replies = iter( [ "A function that returns the fit of the given rows into a number.", SENTENCE ] )
    def ask( system, user ):
        users.append( user )
        return next( replies )
    assert lp.write_sentence( need, "py", ask )[ 0 ] == SENTENCE
    assert 'the word "fit" is a name in the original code' in users[ 1 ] and "own_identifier" in users[ 1 ]
    assert 'the word "fit"' not in users[ 0 ]


def test_a_retry_after_a_too_short_sentence_says_how_many_words_it_had():
    need  = need_input.NeedInput( member_id="m", kind="function", text="def NAME(): pass", forbidden=[ "fit" ] )
    users = []
    replies = iter( [ "A function that adds numbers.", SENTENCE ] )
    def ask( system, user ):
        users.append( user )
        return next( replies )
    assert lp.write_sentence( need, "py", ask )[ 0 ] == SENTENCE
    assert "Your last sentence had 5 words" in users[ 1 ] and "Say a little more" in users[ 1 ] and "had" not in users[ 0 ]


def test_top_up_saves_after_every_wave_so_a_later_error_loses_nothing( tmp_path, monkeypatch ):
    pools = { "script": [ synthetic( "ts", i ) for i in range( 4 ) ], "python": [] }
    doc   = doc_of( 10, 8, [], [] )
    seen  = []
    def fake_one( rec, root, method, asks, shape_of ):
        if rec[ "id" ] == "d-ts-000": return { "original": rec[ "id" ], "stratum": method, "status": "failed", "failures": [] }
        return { "original": rec[ "id" ], "stratum": method, "status": "planted", "rewrite_text": TS_TEXT, "tries": 1 }
    monkeypatch.setattr( lp, "plant_one", fake_one )
    lp.top_up_alikes( doc, pools, "/r", { "asks": {}, "shape_of": { "py": None, "ts": None } }, tmp_path, count=60, threads=1, save=lambda: seen.append( len( doc[ "planted" ] ) ) )
    assert len( seen ) >= 2 and seen == sorted( seen ) and seen[ 0 ] < seen[ -1 ]


def test_write_sentence_retries_with_the_failure_kinds_and_gives_up_after_three_tries():
    need  = need_input.NeedInput( member_id="m", kind="function", text="def NAME(): pass", forbidden=[ "fit" ] )
    users = []
    replies = iter( [ "Adds things.", SENTENCE ] )
    def ask( system, user ):
        users.append( user )
        return next( replies )
    assert lp.write_sentence( need, "py", ask ) == ( SENTENCE, [ [ "opener", "word_count" ] ] )
    assert "word_count" in users[ 1 ] and "word_count" not in users[ 0 ]
    calls = []
    assert lp.write_sentence( need, "py", lambda s, u: calls.append( u ) or "Adds things." ) == ( None, [ [ "opener", "word_count" ] ] * 3 ) and len( calls ) == 3


# ---- planting ---------------------------------------------------------------------------------------------------

def orig( lang="py", name="fit", text=PY_FIT, i=1 ):
    """Build a definition record the way extract does."""
    return { "id": f"d-{i}", "lang": lang, "name": name, "file": "src/mod.py" if lang == "py" else "src/js/mod.ts", "text": text, "declared": [ "rows", "total", "row" ], "origin": "server" }


def asks_with( rewrite="def g( a ):\n    return a + 1\n", alike="def g( a ):\n    return sum( a )\n", sentence=SENTENCE ):
    """Return the three asks, each a recording function that answers with its own fixed reply."""
    log = { "rewrite": [], "sentence": [], "alike": [] }
    def make( name, reply ):
        return lambda system, user: log[ name ].append( ( system, user ) ) or reply
    return { "rewrite": make( "rewrite", rewrite ), "sentence": make( "sentence", sentence ), "alike": make( "alike", alike ) }, log


def patch_need( monkeypatch ):
    monkeypatch.setattr( plant, "python_need", lambda rec, root: need_input.NeedInput( member_id="m.fit", kind="function", text="def NAME( ARG1 ): pass", forbidden=[ "fit", "rows" ] ) )


def test_a_fable_rewrite_is_planted_when_it_avoids_the_banned_words_and_the_shape( monkeypatch ):
    patch_need( monkeypatch )
    asks, log = asks_with()
    got = lp.plant_one( orig(), "/r", lp.STRATA[ 0 ], asks, plant.python_shape )
    assert got == { "original": "d-1", "stratum": "fable-planted", "status": "planted", "rewrite_text": "def g( a ):\n    return a + 1\n", "tries": 1 }
    assert "rows" in log[ "rewrite" ][ 0 ][ 1 ] and PY_FIT in log[ "rewrite" ][ 0 ][ 1 ] and not log[ "sentence" ] and not log[ "alike" ]


def test_a_fable_rewrite_that_keeps_a_banned_word_fails_after_three_tries_with_the_failure_kinds( monkeypatch ):
    patch_need( monkeypatch )
    asks, log = asks_with( rewrite="def g( rows ):\n    return rows\n" )
    got = lp.plant_one( orig(), "/r", lp.STRATA[ 0 ], asks, plant.python_shape )
    assert got[ "status" ] == "failed" and len( log[ "rewrite" ] ) == 3 and all( "banned_word" in f for f in got[ "failures" ] )


def test_a_script_original_has_no_python_forbidden_names_but_its_own_declared_names_are_banned():
    asks, log = asks_with( rewrite="function g( a ) { return a + 1; }" )
    rec = orig( "ts", "fit", "function fit( rows ) { let total = 0; for ( const row of rows ) { total += row * 2; } return total; }" )
    got = lp.plant_one( rec, "/r", lp.STRATA[ 0 ], asks, lp.script_shape )
    assert got[ "status" ] == "planted" and "rows" in log[ "rewrite" ][ 0 ][ 1 ]


def test_an_opus_work_alike_is_written_from_the_sentence_alone_and_never_sees_the_original( monkeypatch ):
    patch_need( monkeypatch )
    asks, log = asks_with()
    got = lp.plant_one( orig(), "/r", lp.STRATA[ 1 ], asks, plant.python_shape )
    assert got == { "original": "d-1", "stratum": "opus-work-alike", "status": "planted", "rewrite_text": "def g( a ):\n    return sum( a )\n", "tries": 1, "sentence": SENTENCE }
    sent = " ".join( log[ "alike" ][ 0 ] )
    assert SENTENCE in sent and "Python" in sent and "rows" not in sent and "for row in" not in sent and PY_FIT not in sent


def test_a_work_alike_fails_when_no_sentence_passes_or_the_reply_is_unparsable_or_has_the_original_shape( monkeypatch ):
    patch_need( monkeypatch )
    asks, _ = asks_with( sentence="Adds." )
    assert lp.plant_one( orig(), "/r", lp.STRATA[ 1 ], asks, plant.python_shape ) == {
        "original": "d-1", "stratum": "opus-work-alike", "status": "failed", "failures": [ { "sentence": [ [ "opener", "word_count" ] ] * 3 } ] }
    asks, _ = asks_with( alike="def g( :\n" )
    assert lp.plant_one( orig(), "/r", lp.STRATA[ 1 ], asks, plant.python_shape )[ "failures" ] == [ { "unparsable": True } ]
    asks, _ = asks_with( alike=PY_FIT.replace( "fit", "other" ) )
    assert "same_shape" in lp.plant_one( orig(), "/r", lp.STRATA[ 1 ], asks, plant.python_shape )[ "failures" ][ 0 ]


def test_an_original_whose_need_cannot_be_resolved_is_a_named_failure_and_not_a_crash( monkeypatch ):
    def unresolved( rec, root ): raise ValueError( "outer.<locals>.inner not found" )
    monkeypatch.setattr( plant, "python_need", unresolved )
    asks, log = asks_with()
    got = lp.plant_one( orig(), "/r", lp.STRATA[ 0 ], asks, plant.python_shape )
    assert got == { "original": "d-1", "stratum": "fable-planted", "status": "failed", "failures": [ { "need": "outer.<locals>.inner not found" } ] }
    assert not log[ "rewrite" ]


def test_plant_all_makes_every_third_original_a_work_alike_and_tries_replacements_for_failures( monkeypatch ):
    patch_need( monkeypatch )
    tried = []
    def fake_one( rec, root, method, asks, shape_of ):
        tried.append( ( rec[ "id" ], method ) )
        ok = rec[ "id" ] not in ( "d-2", "d-3" )
        return { "original": rec[ "id" ], "stratum": method, "status": "planted" if ok else "failed" }
    monkeypatch.setattr( lp, "plant_one", fake_one )
    got = lp.plant_all( [ orig( i=i ) for i in range( 8 ) ], "/r", {}, None, count=4, threads=2 )
    assert [ p[ "original" ] for p in got[ "planted" ] ] == [ "d-0", "d-1", "d-4", "d-5" ] and [ f[ "original" ] for f in got[ "failed" ] ] == [ "d-2", "d-3" ]
    assert tried == [ ( "d-0", "opus-work-alike" ), ( "d-1", "fable-planted" ), ( "d-2", "fable-planted" ), ( "d-3", "opus-work-alike" ),
                      ( "d-4", "fable-planted" ), ( "d-5", "fable-planted" ) ] or sorted( tried ) == sorted( [ ( "d-0", "opus-work-alike" ), ( "d-1", "fable-planted" ), ( "d-2", "fable-planted" ),
                      ( "d-3", "opus-work-alike" ), ( "d-4", "fable-planted" ), ( "d-5", "fable-planted" ) ] )
    short = lp.plant_all( [ orig( i=i ) for i in range( 2 ) ], "/r", {}, None, count=9, threads=2 )
    assert len( short[ "planted" ] ) == 2 and short[ "failed" ] == []


# ---- the monolith -----------------------------------------------------------------------------------------------

def monolith_root( tmp_path, monkeypatch, text ):
    """Write a monolith file under a temporary root and pin the module to its blob sha."""
    path = tmp_path / lp.MONOLITH_FILE
    path.parent.mkdir( parents=True )
    for part in ( "src/cosa", "src/lupin_mcp" ): ( tmp_path / part ).mkdir( parents=True )       # a Lupin layout, which alone has a monolith
    path.write_text( text, encoding="utf-8" )
    monkeypatch.setattr( lp, "MONOLITH_BLOB", mp.blob_sha( path ) )
    return tmp_path


LOOP_TEXT = "function {name}( {arg} ) {{\n    try {{\n        while ( {arg}.length > 0 ) {{\n            {arg}.pop();\n            if ( {arg}.length === 3 ) {{ break; }}\n        }}\n    }} catch ( {err} ) {{\n        return [ {err}, {arg} ];\n    }}\n    return {arg};\n}}\n"
SWITCH_TEXT = "function {name}( kind ) {{\n    switch ( kind ) {{\n        case 1: return \"one\";\n        case 2: return \"two\";\n        case 3: return \"three\";\n        default: {{ const label = String( kind ); return label.toUpperCase() + label.length; }}\n    }}\n}}\n"
# first and second are copies (jscpd and dups both see them); third and fourth share a shape under other identifiers (only dups sees them); fifth has its own shape.
MONOLITH_TEXT = ( js_function( "first", [ "alpha", "beta", "gamma" ] ) + js_function( "second", [ "alpha", "beta", "gamma" ] ) + LOOP_TEXT.format( name="third", arg="queue", err="failure" )
                  + LOOP_TEXT.format( name="fourth", arg="stack", err="problem" ) + SWITCH_TEXT.format( name="fifth" ) + "function tiny() { return 1; }\n" )


def test_the_monolith_is_read_from_a_copy_of_the_pinned_bytes_and_small_definitions_are_left_out( tmp_path, monkeypatch ):
    root = monolith_root( tmp_path, monkeypatch, MONOLITH_TEXT )
    tmp, defs = lp.monolith_definitions( root, 25 )
    with tmp:
        assert sorted( d[ "name" ] for d in defs ) == [ "fifth", "first", "fourth", "second", "third" ]
        assert all( d[ "file" ] == lp.MONOLITH_FILE and d[ "origin" ] == "server" for d in defs )
        assert pathlib.Path( tmp.name, lp.MONOLITH_FILE ).read_text( encoding="utf-8" ) == MONOLITH_TEXT
    in_repo = { d[ "id" ] for d in ex.extract_tree( root, [ root / lp.MONOLITH_FILE ], "server" )[ "definitions" ] if d[ "nodes" ] >= 25 }
    assert { d[ "id" ] for d in defs } == in_repo


def test_a_monolith_that_is_not_the_pinned_blob_is_refused( tmp_path, monkeypatch ):
    root = monolith_root( tmp_path, monkeypatch, MONOLITH_TEXT )
    ( root / lp.MONOLITH_FILE ).write_text( MONOLITH_TEXT + "// edited\n", encoding="utf-8" )
    with pytest.raises( ValueError, match="pinned" ): lp.monolith_definitions( root, 25 )


def named( got ):
    """Return each pair as ( sorted names, source )."""
    names = { d[ "id" ]: d[ "name" ] for d in got[ "defs" ] }
    return [ ( sorted( names[ i ] for i in p[ "ids" ] ), p[ "source" ] ) for p in got[ "pairs" ] ]


def test_monolith_candidates_takes_structural_pairs_from_jscpd_and_dups_and_fills_to_the_total_with_neighbours( tmp_path, monkeypatch ):
    root = monolith_root( tmp_path, monkeypatch, MONOLITH_TEXT )
    tmp, defs = lp.monolith_definitions( root, 25 )
    with tmp: seen_by_jscpd = lp.structural.parse_jscpd( lp.structural.run_jscpd( tmp.name, [ lp.CLIENT_DIR ], CFG ), defs, 0.5 )
    names = { d[ "id" ]: d[ "name" ] for d in defs }
    assert [ sorted( names[ i ] for i in p[ "ids" ] ) for p in seen_by_jscpd ] == [ [ "first", "second" ] ]          # jscpd alone does not see third and fourth
    got   = lp.monolith_candidates( root, CFG, FakeEmbed(), tmp_path / "vec", per_source=30, total=5 )
    pairs = named( got )
    structural = [ n for n, source in pairs if source == "structural" ]
    assert [ "first", "second" ] in structural and [ "fourth", "third" ] in structural          # the second is dups only
    assert len( pairs ) == 5 and sum( 1 for _, source in pairs if source == "neighbour" ) == 5 - len( structural ) and got[ "blob" ] == lp.MONOLITH_BLOB
    assert len( { tuple( n ) for n, _ in pairs } ) == 5


BLOCK = "".join( f"    const item{i} = items.map( x => x + {i} ).filter( x => x > {i} ).reduce( ( a, b ) => a + b, {i} );\n" for i in range( 9 ) )
# xray and yankee share a long identical block and end in different shapes: jscpd pairs them, dups does not. The two tiny functions share a shape below the node minimum.
JSCPD_ONLY_TEXT = ( "function xray( items ) {\n" + BLOCK + "    switch ( items.length ) {\n        case 1: return 'one';\n        case 2: return 'two';\n        default: return 'many';\n    }\n}\n"
                    + "function yankee( items ) {\n" + BLOCK + "    try {\n        while ( items.length > 0 ) { items.pop(); }\n    } catch ( e ) {\n        return [ e ];\n    }\n    return items;\n}\n"
                    + "function tiny() { return 1; }\nfunction tinier() { return 2; }\n" + SWITCH_TEXT.format( name="fifth" ) )


def test_a_pair_only_jscpd_sees_is_kept_as_structural_and_a_pair_below_the_node_minimum_is_not_asked_of_dups( tmp_path, monkeypatch ):
    root = monolith_root( tmp_path, monkeypatch, JSCPD_ONLY_TEXT )
    tmp, defs = lp.monolith_definitions( root, 25 )
    with tmp:
        spec  = lp.sp.spec_for( tmp.name )
        files = [ pathlib.Path( tmp.name ) / lp.MONOLITH_FILE ]
        assert lp.structural.script_clones( spec, files, defs, 25 ) == []                  # dups does not pair xray and yankee
        assert lp.structural.script_clones( spec, files, ex.extract_tree( tmp.name, files, "server" )[ "definitions" ], 5 ) != []         # but it does pair the tiny two when the minimum is 5
    got = lp.monolith_candidates( root, CFG, FakeEmbed(), tmp_path / "vec", per_source=30, total=3 )         # a minimum of 5 here would make dups name a tiny definition this tree left out
    assert ( [ "xray", "yankee" ], "structural" ) in named( got )


TWIN_TEXT = "function twin( x ) {\n    return x;\n}\n" + LOOP_TEXT.format( name="twin", arg="queue", err="failure" ) + LOOP_TEXT.format( name="peer", arg="stack", err="problem" )


def test_monolith_candidates_numbers_a_repeated_name_before_the_node_cut_so_a_large_second_twin_still_pairs( tmp_path, monkeypatch ):
    root = monolith_root( tmp_path, monkeypatch, TWIN_TEXT )
    tmp, defs = lp.monolith_definitions( root, 25 )
    tmp.cleanup()
    assert sorted( ( d[ "name" ], d[ "line" ] > 1 ) for d in defs ) == [ ( "peer", True ), ( "twin", True ) ]          # the small twin is cut, so only the second is left
    got = lp.monolith_candidates( root, CFG, FakeEmbed(), tmp_path / "vec", per_source=30, total=1 )
    assert ( [ "peer", "twin" ], "structural" ) in named( got )


def test_the_monolith_list_is_sixty_long_by_default_with_thirty_from_each_automatic_source( tmp_path, monkeypatch ):
    root = monolith_root( tmp_path, monkeypatch, MONOLITH_TEXT )
    seen = []
    real = lp.monolith_pairs.candidate_pairs
    monkeypatch.setattr( lp.monolith_pairs, "candidate_pairs", lambda *a: seen.append( a[ 4: ] ) or real( *a ) )
    lp.monolith_candidates( root, CFG, FakeEmbed(), tmp_path / "vec" )
    assert seen == [ ( 30, 60 ) ] and ( lp.PER_SOURCE, lp.MONOLITH_TOTAL ) == ( 30, 60 )


def test_monolith_candidates_stops_at_its_total_and_adds_nominated_pairs_on_top_of_the_quota( tmp_path, monkeypatch ):
    root = monolith_root( tmp_path, monkeypatch, MONOLITH_TEXT )
    ids  = { d[ "name" ]: d[ "id" ] for d in lp.monolith_definitions( root, 25 )[ 1 ] }
    small = lp.monolith_candidates( root, CFG, FakeEmbed(), tmp_path / "vec", per_source=30, total=3 )
    assert len( small[ "pairs" ] ) == 3
    nominated = lp.monolith_candidates( root, CFG, FakeEmbed(), tmp_path / "vec", per_source=30, nominated=[ [ ids[ "first" ], ids[ "fifth" ] ] ], total=4 )
    kinds = [ p[ "source" ] for p in nominated[ "pairs" ] ]
    assert kinds.count( "nominated" ) == 1 and len( kinds ) == 4


# ---- items, packets and the key ---------------------------------------------------------------------------------

def rec( i, text ):
    return { "id": f"d-{i}", "text": text }


def test_a_pair_item_holds_only_the_two_texts_and_a_key_row_says_which_id_is_a():
    made = lp.pair_item( rec( 1, "first text" ), rec( 2, "second text" ), 7 )
    assert made[ "item" ][ "type" ] == "semdup_pair" and set( made[ "item" ][ "payload" ] ) == { "a", "b" }
    ids = { "first text": "d-1", "second text": "d-2" }
    assert made[ "row" ] == { "a": ids[ made[ "item" ][ "payload" ][ "a" ] ], "b": ids[ made[ "item" ][ "payload" ][ "b" ] ] }
    assert made[ "item" ][ "item_id" ].startswith( "pair-" ) and "d-1" not in made[ "item" ][ "item_id" ]
    swapped = lp.pair_item( rec( 2, "second text" ), rec( 1, "first text" ), 7 )
    assert swapped == made
    orders = { lp.pair_item( rec( 1, "first text" ), rec( 2, "second text" ), s )[ "item" ][ "payload" ][ "a" ] for s in range( 12 ) }
    assert orders == { "first text", "second text" }


def test_an_item_id_is_the_same_for_either_order_and_differs_between_pairs():
    assert lp.item_id( "d-1", "d-2" ) == lp.item_id( "d-2", "d-1" ) != lp.item_id( "d-1", "d-3" )
    assert lp.unordered_key( "d-2", "d-1" ) == "d-1|d-2"


def test_a_rewrite_record_is_a_new_origin_definition_with_a_stable_id( tmp_path ):
    made = lp.rewrite_record( { "rewrite_text": "def g( a ):\n    return a + 1" }, orig(), tmp_path, 3 )
    assert ( made[ "origin" ], made[ "file" ], made[ "name" ], made[ "lang" ] ) == ( "new", "src/mod.py", "g", "py" )
    again = lp.rewrite_record( { "rewrite_text": "def g( a ):\n    return a + 1" }, orig(), tmp_path / "other", 3 )
    assert again[ "id" ] == made[ "id" ]
    script = lp.rewrite_record( { "rewrite_text": "function g( a ) { return a + 1; }" }, orig( "ts" ), tmp_path, 4 )
    assert ( script[ "file" ], script[ "lang" ], script[ "name" ] ) == ( "src/js/mod.ts", "ts", "g" )
    with pytest.raises( ValueError, match="no definition" ): lp.rewrite_record( { "rewrite_text": "# nothing here" }, orig(), tmp_path, 5 )
    with pytest.raises( ValueError, match="no definition" ): lp.rewrite_record( { "rewrite_text": "const value = 5;" }, orig( "ts" ), tmp_path, 7 )


def test_a_relative_folder_gives_the_same_record_as_an_absolute_one( tmp_path, monkeypatch ):
    monkeypatch.chdir( tmp_path )
    result = { "rewrite_text": "def g( a ):\n    return a + 1" }
    assert lp.rewrite_record( result, orig(), "rel/out", 1 ) == lp.rewrite_record( result, orig(), tmp_path / "abs", 1 )


def test_a_class_member_rewrite_is_read_inside_a_class_and_loses_the_class_name_and_carries_the_originals_path( tmp_path ):
    member = { "rewrite_text": "public unmount(): void {\n    this.open = false;\n}" }
    made   = lp.rewrite_record( member, orig( "ts" ), tmp_path, 6 )
    assert ( made[ "name" ], made[ "file" ], made[ "origin" ] ) == ( "unmount", "src/js/mod.ts", "new" )
    assert made[ "id" ] == ex.definition_id( "new", "src/js/mod.ts", "unmount", made[ "text" ] ) and "PlantedWrapper" not in json.dumps( made )
    assert "planted" not in json.dumps( made )


def test_a_rewrite_that_cannot_be_extracted_is_a_named_failure_so_the_next_original_takes_its_place( monkeypatch ):
    patch_need( monkeypatch )
    shape = lambda text: { 1, 2, 3 } if "def " in text else { 7, 8, 9 }
    for method, kwargs in ( ( lp.STRATA[ 0 ], { "rewrite": "x = 1\n" } ), ( lp.STRATA[ 1 ], { "alike": "x = 1\n" } ) ):
        asks, _ = asks_with( **kwargs )
        got = lp.plant_one( orig(), "/r", method, asks, shape )
        assert got[ "status" ] == "failed" and got[ "stratum" ] == method and "no definition could be extracted" in got[ "failures" ][ 0 ][ "extract" ]


PROV = { "source_commit": "a" * 40, "index_generation": "gen-0123456789" }


def planted_pair( i, stratum="fable-planted" ):
    o = rec( f"o{i}", f"original text {i}" )
    return { "original": o, "rewrite": rec( f"r{i}", f"rewrite text {i}" ), "stratum": stratum }


def test_prepare_writes_one_blind_packet_per_reviewer_and_the_key_apart_and_only_once( tmp_path ):
    mono = { "defs": [ rec( "m1", "mono one" ), rec( "m2", "mono two" ) ], "pairs": [ { "ids": [ "d-m1", "d-m2" ], "source": "structural" } ], "blob": "b" * 40 }
    got  = lp.prepare( [ planted_pair( 1 ), planted_pair( 2, "opus-work-alike" ) ], mono, [ "rick", "reviewer-2" ], 5, tmp_path, "c" * 64, PROV )
    assert got[ "items" ] == 3 and set( got[ "packets" ] ) == { "rick", "reviewer-2" }
    key = json.loads( pathlib.Path( got[ "key" ] ).read_text( encoding="utf-8" ) )
    assert key[ "config_sha" ] == "c" * 64 and key[ "monolith_blob" ] == "b" * 40 and len( key[ "items" ] ) == 3
    assert sorted( r[ "stratum" ] for r in key[ "items" ].values() ) == [ "fable-planted", "monolith:structural", "opus-work-alike" ]
    assert sorted( r[ "kind" ] for r in key[ "items" ].values() ) == [ "monolith", "planted", "planted" ]
    assert not pathlib.Path( got[ "key" ] ).is_relative_to( tmp_path / "packets" )
    lines = [ json.loads( l ) for l in pathlib.Path( got[ "packets" ][ "rick" ] ).read_text( encoding="utf-8" ).splitlines() ]
    assert sorted( l[ "item_id" ] for l in lines ) == sorted( key[ "items" ] ) and all( set( l ) == { "item_id", "type", "payload" } and set( l[ "payload" ] ) == { "a", "b" } for l in lines )
    assert not any( word in json.dumps( lines ) for word in ( "d-", "fable", "opus", "monolith:", "structural", "o1", "r1" ) )
    other = [ json.loads( l )[ "item_id" ] for l in pathlib.Path( got[ "packets" ][ "reviewer-2" ] ).read_text( encoding="utf-8" ).splitlines() ]
    assert other != [ l[ "item_id" ] for l in lines ] and sorted( other ) == sorted( key[ "items" ] )
    before = pathlib.Path( got[ "packets" ][ "rick" ] ).read_bytes()
    with pytest.raises( FileExistsError, match="already exists" ): lp.prepare( [ planted_pair( 1 ) ], mono, [ "rick", "reviewer-2" ], 5, tmp_path, "c" * 64, PROV )
    assert pathlib.Path( got[ "packets" ][ "rick" ] ).read_bytes() == before


def test_a_packet_prepared_here_is_read_back_by_the_packet_tools_blind_form( tmp_path ):
    mono = { "defs": [ rec( "m1", "mono one" ), rec( "m2", "mono two" ) ], "pairs": [ { "ids": [ "d-m1", "d-m2" ], "source": "neighbour" } ], "blob": "b" * 40 }
    got  = lp.prepare( [ planted_pair( 1 ) ], mono, [ "rick", "reviewer-2" ], 5, tmp_path, "c" * 64, PROV )
    for line in pathlib.Path( got[ "packets" ][ "rick" ] ).read_text( encoding="utf-8" ).splitlines(): assert lb_packets.blind_form( json.loads( line ) ) == json.loads( line )


# ---- pools and the whole run ------------------------------------------------------------------------------------

def synthetic( lang, i ):
    """Return a definition record big enough to be drawn, with a body of its own."""
    ext  = "py" if lang == "py" else "ts"
    text = f"def fn_{i}( v ):\n    return v\n" if lang == "py" else f"function fn_{i}( v ) {{ return v; }}\n"
    return { "id": f"d-{lang}-{i:03d}", "origin": "server", "lang": lang, "file": f"src/{ext}/m{i}.{ext}", "name": f"fn_{i}", "sig": f"fn_{i}( v )", "text": text,
             "declared": [ "v" ], "nodes": 40 }


def test_select_pools_draws_sixty_percent_script_leaves_out_scrub_token_definitions_and_is_the_same_whatever_the_order():
    server = [ synthetic( "py", i ) for i in range( 100 ) ]
    client = [ synthetic( "ts", i ) for i in range( 100 ) ]
    client.append( { **synthetic( "ts", 500 ), "text": "function check_exists() { return 1; }" } )
    client.append( { **synthetic( "ts", 501 ), "name": "outer.<locals>.inner" } )
    got  = lp.select_pools( server, client, CFG, 11, 60 )
    assert ( len( got[ "script" ] ), len( got[ "python" ] ) ) == ( 72, 48 )
    assert not { "d-ts-500", "d-ts-501" } & { d[ "id" ] for d in got[ "script" ] }
    assert lp.select_pools( list( reversed( server ) ), list( reversed( client ) ), CFG, 11, 60 ) == got


def with_text( i, word ):
    """Return a synthetic Python definition whose body holds the word."""
    return { **synthetic( "py", i ), "text": f"def fn_{i}( v ):\n    return \"{word}\"\n" }


@pytest.mark.parametrize( "label", fz.ARM_LABELS )
def test_a_definition_holding_either_frozen_arm_label_is_left_out_of_the_pools( label ):
    labelled = with_text( 500, label )
    assert blind.breaching_ids( [ labelled ], blind.scrub_tokens( () ) ) == [] and blind.breaching_ids( [ labelled ], blind.scrub_tokens( fz.ARM_LABELS ) ) == [ "d-py-500" ]     # only the label makes it a breach
    plain = [ synthetic( "py", i ) for i in range( 48 ) ]
    got   = lp.select_pools( [ *plain, labelled ], [ synthetic( "ts", i ) for i in range( 72 ) ], CFG, 11, 60 )
    assert [ d[ "id" ] for d in got[ "python" ] ] == [ d[ "id" ] for d in plain ]     # 48 are needed and 48 are clean, so the label alone decides


def test_a_definition_holding_only_the_letter_a_stays_in_the_pools():
    odd = with_text( 501, "a" )
    assert blind.breaching_ids( [ odd ], blind.scrub_tokens( fz.ARM_LABELS ) ) == []
    got = lp.select_pools( [ *[ synthetic( "py", i ) for i in range( 47 ) ], odd ], [ synthetic( "ts", i ) for i in range( 72 ) ], CFG, 11, 60 )
    assert "d-py-501" in { d[ "id" ] for d in got[ "python" ] }     # 48 are needed and only 48 exist, so dropping it would raise


def resume_wiring( tmp_path ):
    """Wiring whose models fail the test if they are asked anything."""
    def never( system, user ): raise AssertionError( "a model was asked" )
    return { "server_defs": [ synthetic( "py", i ) for i in range( 100 ) ], "client_defs": [ synthetic( "ts", i ) for i in range( 100 ) ],
             "asks": { "rewrite": never, "sentence": never, "alike": never }, "shape_of": { "py": None, "ts": None }, "client": FakeEmbed(), "cache_dir": tmp_path / "vec" }


@pytest.mark.parametrize( "changed", [ { "seed": 4 }, { "count": 61 }, { "config_sha": "d" * 64 } ] )
def test_a_saved_planted_file_made_for_other_inputs_is_refused_before_any_model_call( tmp_path, changed ):
    made  = { "seed": 3, "count": 60, "config_sha": CFG[ "config_sha" ] }
    lp.save_doc( tmp_path / "out" / "key" / lp.PLANTED_FILE, { "planted": [], "failed": [], "inputs": made } )
    asked = { "seed": 3, "count": 60, "cfg": CFG, **{ ( "cfg" if k == "config_sha" else k ): ( { **CFG, "config_sha": v } if k == "config_sha" else v ) for k, v in changed.items() } }
    with pytest.raises( ValueError, match="was made for" ): lp.run( tmp_path / "repo", tmp_path / "out", asked[ "cfg" ], resume_wiring( tmp_path ), seed=asked[ "seed" ], count=asked[ "count" ], provenance=PROV )


def test_a_saved_planted_file_that_records_no_inputs_is_refused( tmp_path ):
    lp.save_doc( tmp_path / "out" / "key" / lp.PLANTED_FILE, { "planted": [], "failed": [] } )
    with pytest.raises( ValueError, match="was made for None" ): lp.run( tmp_path / "repo", tmp_path / "out", CFG, resume_wiring( tmp_path ), seed=3, provenance=PROV )


def test_a_relative_out_folder_gives_absolute_paths_whatever_the_working_folder( tmp_path, monkeypatch ):
    root = monolith_root( tmp_path / "repo", monkeypatch, MONOLITH_TEXT )
    monkeypatch.setattr( plant, "python_need", lambda r, rt: need_input.NeedInput( member_id="m", kind="function", text="def NAME(): pass", forbidden=[ "fn" ] ) )
    wiring = { **resume_wiring( tmp_path ), "asks": { "rewrite": lambda s, u: PY_TEXT if "def " in u else TS_TEXT, "sentence": lambda s, u: SENTENCE, "alike": lambda s, u: PY_TEXT if "Python" in u else TS_TEXT },
               "shape_of": { "py": lambda text: {1, 2, 3} if "fn_" in text else {7, 8, 9}, "ts": lambda text: {1, 2, 3} if "fn_" in text else {7, 8, 9} } }
    monkeypatch.chdir( tmp_path )
    out = lp.run( tmp_path / "repo", "rel-out", CFG, wiring, seed=3, provenance=PROV )
    assert out[ "key" ] == str( tmp_path / "rel-out" / "key" / lp.KEY_FILE ) and all( v.startswith( str( tmp_path / "rel-out" ) ) for v in out[ "packets" ].values() )


def test_the_whole_run_plants_sixty_pairs_sixty_forty_one_third_work_alikes_and_writes_packets_and_key( tmp_path, monkeypatch ):
    root = monolith_root( tmp_path / "repo", monkeypatch, MONOLITH_TEXT )
    monkeypatch.setattr( plant, "python_need", lambda r, rt: need_input.NeedInput( member_id="m", kind="function", text="def NAME(): pass", forbidden=[ "fn", "zzz" ] ) )
    py_reply = "def g( a ):\n    for b in a:\n        if b:\n            a = a + [ b ]\n    return a\n"
    ts_reply = "function g( a ) { for ( const b of a ) { if ( b ) { a.push( b ); } } return a; }"
    def rewrite( system, user ): return py_reply if "def " in user else ts_reply
    def alike( system, user ): return py_reply if "Python" in user else ts_reply
    wiring = { "server_defs": [ synthetic( "py", i ) for i in range( 100 ) ], "client_defs": [ synthetic( "ts", i ) for i in range( 100 ) ],
               "asks": { "rewrite": rewrite, "sentence": lambda s, u: SENTENCE, "alike": alike },
               "shape_of": { "py": lambda text: {1, 2, 3} if "fn_" in text else {7, 8, 9}, "ts": lambda text: {1, 2, 3} if "fn_" in text else {7, 8, 9} },
               "client": FakeEmbed(), "cache_dir": tmp_path / "vec" }
    out = lp.run( tmp_path / "repo", tmp_path / "out", CFG, wiring, seed=3, provenance=PROV )
    assert out[ "planted" ] == { "fable-planted": 40, "opus-work-alike": 20 } and out[ "failed" ] == 0 and out[ "items" ] == 60 + sum( out[ "monolith" ].values() )
    assert set( out[ "monolith" ] ) == { "structural", "neighbour", "nominated" } and out[ "monolith" ][ "nominated" ] == 0
    key  = json.loads( pathlib.Path( out[ "key" ] ).read_text( encoding="utf-8" ) )
    kinds = [ r[ "kind" ] for r in key[ "items" ].values() ]
    assert kinds.count( "planted" ) == 60 and len( key[ "items" ] ) == out[ "items" ]
    planted = [ r for r in key[ "items" ].values() if r[ "kind" ] == "planted" ]
    assert sum( 1 for r in planted if r[ "a" ].startswith( "d-ts" ) or r[ "b" ].startswith( "d-ts" ) ) == 36 and sum( 1 for r in planted if r[ "a" ].startswith( "d-py" ) or r[ "b" ].startswith( "d-py" ) ) == 24
    assert (tmp_path / "out" / "key" / "rewrites" / "000" / "src" / "ts" / "m0.ts").is_file() or any( (tmp_path / "out" / "key" / "rewrites").rglob( "*.ts" ) )


def test_a_failure_after_planting_costs_no_model_call_on_the_next_run( tmp_path, monkeypatch ):
    root = monolith_root( tmp_path / "repo", monkeypatch, MONOLITH_TEXT )
    monkeypatch.setattr( plant, "python_need", lambda r, rt: need_input.NeedInput( member_id="m", kind="function", text="def NAME(): pass", forbidden=[ "fn" ] ) )
    py_reply = "def g( a ):\n    for b in a:\n        if b:\n            a = a + [ b ]\n    return a\n"
    ts_reply = "function g( a ) { for ( const b of a ) { if ( b ) { a.push( b ); } } return a; }"
    calls    = []
    def ask( reply ): return lambda system, user: calls.append( 1 ) or ( reply if "Python" in user or "def " in user else ts_reply )
    class Broken:
        def info( self ): raise RuntimeError( "embeddings info: no API key found" )
    wiring = { "server_defs": [ synthetic( "py", i ) for i in range( 100 ) ], "client_defs": [ synthetic( "ts", i ) for i in range( 100 ) ],
               "asks": { "rewrite": ask( py_reply ), "sentence": lambda s, u: calls.append( 1 ) or SENTENCE, "alike": ask( py_reply ) },
               "shape_of": { "py": lambda text: {1, 2, 3} if "fn_" in text else {7, 8, 9}, "ts": lambda text: {1, 2, 3} if "fn_" in text else {7, 8, 9} },
               "client": Broken(), "cache_dir": tmp_path / "vec" }
    with pytest.raises( RuntimeError, match="no API key" ): lp.run( tmp_path / "repo", tmp_path / "out", CFG, wiring, seed=3, provenance=PROV )
    used = len( calls )
    assert used >= 60 and ( tmp_path / "out" / "key" / lp.PLANTED_FILE ).is_file() and not ( tmp_path / "out" / "key" / lp.KEY_FILE ).exists()
    out = lp.run( tmp_path / "repo", tmp_path / "out", CFG, { **wiring, "client": FakeEmbed() }, seed=3, provenance=PROV )
    assert len( calls ) == used and out[ "planted" ] == { "fable-planted": 40, "opus-work-alike": 20 } and out[ "failed" ] == 0


PY_TEXT = "def g( a ):\n    for b in a:\n        if b:\n            a = a + [ b ]\n    return a\n"
TS_TEXT = "function g( a ) { for ( const b of a ) { if ( b ) { a.push( b ); } } return a; }"


def doc_of( have_ts, have_py, failed_ts, failed_py ):
    """Build a planted document with some work-alikes and some failed originals."""
    planted = [ { "original": synthetic( "ts", 900 + i ), "rewrite": {}, "stratum": "opus-work-alike" } for i in range( have_ts ) ]
    planted += [ { "original": synthetic( "py", 900 + i ), "rewrite": {}, "stratum": "opus-work-alike" } for i in range( have_py ) ]
    planted += [ { "original": synthetic( "ts", 800 ), "rewrite": {}, "stratum": "fable-planted" } ]
    failed = [ { "original": f"d-ts-{i:03d}", "stratum": "opus-work-alike", "status": "failed", "failures": [] } for i in failed_ts ]
    failed += [ { "original": f"d-py-{i:03d}", "stratum": "opus-work-alike", "status": "failed", "failures": [] } for i in failed_py ]
    return { "planted": planted, "failed": failed }


def test_top_up_retries_failed_work_alikes_first_then_fresh_originals_until_each_share_is_full( tmp_path, monkeypatch ):
    pools = { "script": [ synthetic( "ts", i ) for i in range( 8 ) ], "python": [ synthetic( "py", i ) for i in range( 8 ) ] }
    doc   = doc_of( 10, 5, [ 0, 1 ], [ 0, 1, 2 ] )
    asked = []
    def fake_one( rec, root, method, asks, shape_of ):
        asked.append( rec[ "id" ] )
        if rec[ "id" ] in ( "d-ts-000", "d-py-001" ): return { "original": rec[ "id" ], "stratum": method, "status": "failed", "failures": [ { "again": True } ] }
        return { "original": rec[ "id" ], "stratum": method, "status": "planted", "rewrite_text": TS_TEXT if rec[ "lang" ] != "py" else PY_TEXT, "tries": 1 }
    monkeypatch.setattr( lp, "plant_one", fake_one )
    wiring = { "asks": {}, "shape_of": { "py": None, "ts": None } }
    added  = lp.top_up_alikes( doc, pools, "/r", wiring, tmp_path, count=60, threads=1 )
    assert added == 5 and asked == [ "d-ts-000", "d-ts-001", "d-ts-002", "d-py-000", "d-py-001", "d-py-002", "d-py-003" ]     # failed ones first, a second failure is not tried a third time
    opus = lambda lang: sum( 1 for p in doc[ "planted" ] if p[ "stratum" ] == "opus-work-alike" and ( p[ "original" ][ "lang" ] == "py" ) == ( lang == "py" ) )
    assert ( opus( "ts" ), opus( "py" ) ) == ( 12, 8 )
    assert doc[ "planted" ][ -1 ][ "rewrite" ][ "origin" ] == "new" and (tmp_path / f"{len( doc[ 'planted' ] ) - 1:03d}").is_dir()
    assert sum( 1 for f in doc[ "failed" ] if f.get( "failures" ) == [ { "again": True } ] ) >= 2


def test_top_up_stops_after_its_waves_when_a_group_cannot_be_filled_and_does_nothing_when_it_is_full( tmp_path, monkeypatch ):
    pools = { "script": [ synthetic( "ts", i ) for i in range( 3 ) ], "python": [] }
    monkeypatch.setattr( lp, "plant_one", lambda rec, root, method, asks, shape_of: { "original": rec[ "id" ], "stratum": method, "status": "failed", "failures": [] } )
    doc   = doc_of( 10, 8, [], [] )
    assert lp.top_up_alikes( doc, pools, "/r", { "asks": {}, "shape_of": { "py": None, "ts": None } }, tmp_path, count=60, threads=1, waves=2 ) == 0
    assert len( doc[ "failed" ] ) == 4                      # two places open: two fresh originals, then each of those once more, and no third try
    full = doc_of( 12, 8, [], [] )
    assert lp.top_up_alikes( full, pools, "/r", { "asks": {}, "shape_of": { "py": None, "ts": None } }, tmp_path, count=60 ) == 0 and full[ "failed" ] == []


def test_the_planted_document_is_replaced_whole_and_leaves_no_temporary_file( tmp_path ):
    path = tmp_path / "key" / "planted.json"
    lp.save_doc( path, { "planted": [], "failed": [ 1 ] } )
    lp.save_doc( path, { "planted": [ 1 ], "failed": [] } )
    assert json.loads( path.read_text( encoding="utf-8" ) ) == { "planted": [ 1 ], "failed": [] } and sorted( p.name for p in path.parent.iterdir() ) == [ "planted.json" ]


def test_a_resumed_run_tops_up_the_work_alikes_saves_the_document_and_then_asks_the_models_nothing( tmp_path, monkeypatch ):
    root = monolith_root( tmp_path / "repo", monkeypatch, MONOLITH_TEXT )
    monkeypatch.setattr( plant, "python_need", lambda r, rt: need_input.NeedInput( member_id="m", kind="function", text="def NAME(): pass", forbidden=[ "fn" ] ) )
    state = { "sentence": "Adds.", "calls": 0 }
    def sentence( system, user ):
        state[ "calls" ] += 1
        return state[ "sentence" ]
    def rewrite( system, user ):
        state[ "calls" ] += 1
        return PY_TEXT if "def " in user else TS_TEXT
    def alike( system, user ):
        state[ "calls" ] += 1
        return PY_TEXT if "Python" in user else TS_TEXT
    wiring = { "server_defs": [ synthetic( "py", i ) for i in range( 100 ) ], "client_defs": [ synthetic( "ts", i ) for i in range( 100 ) ],
               "asks": { "rewrite": rewrite, "sentence": sentence, "alike": alike },
               "shape_of": { "py": lambda text: {1, 2, 3} if "fn_" in text else {7, 8, 9}, "ts": lambda text: {1, 2, 3} if "fn_" in text else {7, 8, 9} },
               "client": FakeEmbed(), "cache_dir": tmp_path / "vec" }
    class Broken:
        def info( self ): raise RuntimeError( "no key" )
    real_top_up = lp.top_up_alikes
    monkeypatch.setattr( lp, "top_up_alikes", lambda *a, **k: 0 )                  # the first run stops before any top-up, as a crash would
    with pytest.raises( RuntimeError, match="no key" ): lp.run( tmp_path / "repo", tmp_path / "out", CFG, { **wiring, "client": Broken() }, seed=3, provenance=PROV )
    monkeypatch.setattr( lp, "top_up_alikes", real_top_up )
    saved = tmp_path / "out" / "key" / lp.PLANTED_FILE
    first = json.loads( saved.read_text( encoding="utf-8" ) )
    assert not any( p[ "stratum" ] == "opus-work-alike" for p in first[ "planted" ] ) and len( first[ "failed" ] ) > 0
    assert first[ "inputs" ] == { "seed": 3, "count": 60, "config_sha": CFG[ "config_sha" ] }
    state[ "sentence" ] = SENTENCE
    out  = lp.run( tmp_path / "repo", tmp_path / "out", CFG, wiring, seed=3, provenance=PROV )
    assert out[ "planted" ][ "opus-work-alike" ] == 20 and out[ "planted" ][ "fable-planted" ] == len( first[ "planted" ] )
    assert json.loads( saved.read_text( encoding="utf-8" ) )[ "planted" ][ :len( first[ "planted" ] ) ] == first[ "planted" ]
    used = state[ "calls" ]
    again = tmp_path / "out2"
    ( again / "key" ).mkdir( parents=True )
    ( again / "key" / lp.PLANTED_FILE ).write_text( saved.read_text( encoding="utf-8" ), encoding="utf-8" )
    lp.run( tmp_path / "repo", again, CFG, wiring, seed=3, provenance=PROV )
    assert state[ "calls" ] == used


# ---- the wiring and the command ---------------------------------------------------------------------------------

def test_live_wiring_extracts_the_server_and_client_trees_without_the_monolith_and_builds_three_asks( tmp_path, monkeypatch ):
    for part in ( "src/cosa", "src/lupin_mcp" ): ( tmp_path / part ).mkdir( parents=True )       # a Lupin layout, which alone has a client folder
    py = tmp_path / "src" / "mod.py"
    py.write_text( PY_FIT, encoding="utf-8" )
    js = tmp_path / "src/lupin_app/static/js/a.ts"
    js.parent.mkdir( parents=True )
    js.write_text( "function a( x ) { return x; }\n", encoding="utf-8" )
    ( js.parent / "notifications.js" ).write_text( "function m() { return 1; }\n", encoding="utf-8" )
    ( js.parent / "a.d.ts" ).write_text( "declare function d(): void;\n", encoding="utf-8" )
    monkeypatch.setattr( lp.sp, "all_files", lambda spec: [ py, tmp_path / "skip.txt" ] )
    listing = "\n".join( [ "src/lupin_app/static/js/a.ts", "src/lupin_app/static/js/notifications.js", "src/lupin_app/static/js/a.d.ts", "src/lupin_app/static/js/readme.md" ] )
    real    = subprocess.run
    monkeypatch.setattr( lp.subprocess, "run", lambda cmd, *a, **k: subprocess.CompletedProcess( cmd, 0, stdout=listing, stderr="" ) if cmd[ :2 ] == [ "git", "ls-files" ] else real( cmd, *a, **k ) )
    models = []
    async def complete( model, system, user ):
        models.append( model )
        return "ok"
    monkeypatch.setattr( lp.chs, "model_id", lambda key, config=None: f"ini:{key}" )
    client = FakeEmbed()
    got = lp.live_wiring( tmp_path, tmp_path / "vec", complete=complete, client=client )
    assert [ d[ "name" ] for d in got[ "server_defs" ] ] == [ "fit" ] and [ d[ "name" ] for d in got[ "client_defs" ] ] == [ "a" ]
    assert got[ "client" ] is client and got[ "cache_dir" ] == tmp_path / "vec" and sorted( got[ "shape_of" ] ) == [ "dart", "py", "ts" ]
    assert ( got[ "shape_of" ][ "py" ], got[ "shape_of" ][ "ts" ] ) == ( plant.python_shape, lp.script_shape )
    for name in ( "rewrite", "sentence", "alike" ): got[ "asks" ][ name ]( "s", "u" )
    assert models == [ "ini:duplicate check proof rewrite model", "ini:symindex need writer model", "ini:duplicate check proof alike model" ]
    default = lp.live_wiring( tmp_path, tmp_path / "vec", complete=complete )
    assert type( default[ "client" ] ).__name__ == "EndpointClient"


def test_main_checks_the_frozen_file_configures_the_binary_runs_and_prints_the_result( tmp_path, monkeypatch, capsys ):
    configured, ran = [], []
    monkeypatch.setattr( model_transport, "configure", lambda path=None: configured.append( path ) )
    monkeypatch.setattr( lp, "run", lambda root, out, cfg, wiring: ran.append( ( root, out, cfg[ "config_sha" ], wiring ) ) or { "items": 1 } )
    assert lp.main( [ "--out", str( tmp_path / "o" ), "--claude-cli-path", "/bin/claude" ], make_wiring=lambda root, cache: ( root, str( cache ) ) ) == 0
    assert configured == [ "/bin/claude" ] and json.loads( capsys.readouterr().out ) == { "items": 1 }
    assert ran[ 0 ][ 2 ] == fz.live_config()[ "config_sha" ] and ran[ 0 ][ 3 ][ 1 ] == str( tmp_path / "o" / "vectors" )
    lp.main( [ "--out", str( tmp_path / "o2" ) ], make_wiring=lambda root, cache: None )
    assert configured[ -1 ] is None


def test_main_refuses_to_run_when_the_frozen_file_is_not_the_live_configuration( tmp_path, monkeypatch ):
    drifted = json.loads( pathlib.Path( fz.frozen_path() ).read_text( encoding="utf-8" ) )
    drifted[ "body_chars" ] = 1
    path = tmp_path / "frozen.json"
    path.write_text( json.dumps( drifted ), encoding="utf-8" )
    monkeypatch.setattr( fz, "frozen_path", lambda: str( path ) )
    monkeypatch.setattr( model_transport, "configure", lambda path=None: None )
    with pytest.raises( err.DuplicateCheckError ) as caught: lp.main( [ "--out", str( tmp_path / "o" ) ], make_wiring=lambda root, cache: None )
    assert caught.value.code == err.CONFIG_DRIFT


# ---- provenance: the commit and index generation the run is cut from ----------------------------------------------

def mono_pairs():
    """Return a small monolith result for prepare."""
    return { "defs": [ rec( "m1", "mono one" ), rec( "m2", "mono two" ) ], "pairs": [ { "ids": [ "d-m1", "d-m2" ], "source": "structural" } ], "blob": "b" * 40 }


def test_the_answer_key_records_the_source_commit_and_the_index_generation( tmp_path ):
    got = lp.prepare( [ planted_pair( 1 ) ], mono_pairs(), [ "rick", "reviewer-2" ], 5, tmp_path, "c" * 64, PROV )
    key = json.loads( pathlib.Path( got[ "key" ] ).read_text( encoding="utf-8" ) )
    assert key[ "source_commit" ] == "a" * 40 and key[ "index_generation" ] == "gen-0123456789"
    for path in got[ "packets" ].values(): assert lb_packets.read_provenance( path ) == PROV


@pytest.mark.parametrize( "bad", [ { }, { "index_generation": "gen-1" }, { "source_commit": "a" * 40 }, { "source_commit": "", "index_generation": "gen-1" } ] )
def test_prepare_refuses_a_run_without_a_commit_or_index_generation_before_writing_anything( tmp_path, bad ):
    with pytest.raises( lb_errors.LabellingError ) as e: lp.prepare( [ planted_pair( 1 ) ], mono_pairs(), [ "rick", "reviewer-2" ], 5, tmp_path, "c" * 64, bad )
    assert e.value.code == lb_errors.PROVENANCE_MISSING
    assert not list( tmp_path.iterdir() )


def git_tree( tmp_path, monkeypatch, name="tree", commit=True ):
    """Return a git tree whose live index generation is gen-abc1234567."""
    tree = tmp_path / name
    gen  = tree / "index" / "gen-abc1234567"
    gen.mkdir( parents=True )
    ( tree / "index" / "current" ).symlink_to( gen.name )
    monkeypatch.setattr( lp.sx_paths, "default_out_dir", lambda root: pathlib.Path( root ) / "index" )
    subprocess.run( [ "git", "init", "-q" ], cwd=tree, check=True )
    ( tree / "f.txt" ).write_text( "one", encoding="utf-8" )
    subprocess.run( [ "git", "add", "f.txt" ], cwd=tree, check=True )
    if commit: subprocess.run( [ "git", "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-q", "-m", "x" ], cwd=tree, check=True )
    return tree


def head_of( tree ):
    """Return the full id of HEAD in tree."""
    return subprocess.run( [ "git", "rev-parse", "HEAD" ], cwd=tree, capture_output=True, text=True, check=True ).stdout.strip()


def refused( fn, *args, **kw ):
    """Return the detail of the PROVENANCE_MISSING that fn raises."""
    with pytest.raises( lb_errors.LabellingError ) as e: fn( *args, **kw )
    assert e.value.code == lb_errors.PROVENANCE_MISSING
    return e.value.detail


def test_source_provenance_names_the_head_commit_and_the_live_generation_when_the_index_is_fresh( tmp_path, monkeypatch ):
    tree  = git_tree( tmp_path, monkeypatch )
    asked = []
    got   = lp.source_provenance( tree, spec_fn=lambda root: ( "spec", str( root ) ), fresh_fn=lambda spec, out: asked.append( ( spec, out ) ) or True )
    assert got == { "source_commit": head_of( tree ), "index_generation": "gen-abc1234567" }
    assert asked == [ ( ( "spec", str( tree ) ), tree / "index" ) ]


def test_source_provenance_refuses_a_stale_index_because_it_was_not_built_from_this_commit( tmp_path, monkeypatch ):
    tree   = git_tree( tmp_path, monkeypatch )
    detail = refused( lp.source_provenance, tree, spec_fn=lambda root: None, fresh_fn=lambda spec, out: False )
    assert "stale" in detail and "gen-abc1234567" in detail


def test_source_provenance_refuses_a_tree_whose_tracked_files_differ_from_head( tmp_path, monkeypatch ):
    tree = git_tree( tmp_path, monkeypatch )
    ( tree / "f.txt" ).write_text( "two", encoding="utf-8" )
    assert "differ from HEAD" in refused( lp.source_provenance, tree, spec_fn=lambda root: None, fresh_fn=lambda spec, out: True )
    ( tree / "f.txt" ).write_text( "one", encoding="utf-8" )
    ( tree / "untracked.txt" ).write_text( "x", encoding="utf-8" )
    assert lp.source_provenance( tree, spec_fn=lambda root: None, fresh_fn=lambda spec, out: True )[ "source_commit" ] == head_of( tree )


def test_source_provenance_counts_a_failed_status_read_as_a_dirty_tree( tmp_path, monkeypatch ):
    tree = git_tree( tmp_path, monkeypatch )
    real = lp._git
    monkeypatch.setattr( lp, "_git", lambda root, *args: None if args[ 0 ] == "status" else real( root, *args ) )
    assert "could not be read" in refused( lp.source_provenance, tree, spec_fn=lambda root: None, fresh_fn=lambda spec, out: True )


def test_source_provenance_refuses_a_tree_with_no_commit_or_no_published_index( tmp_path, monkeypatch ):
    never = dict( spec_fn=lambda root: None, fresh_fn=lambda spec, out: True )
    assert "source_commit" in refused( lp.source_provenance, tmp_path / "absent", **never )
    bare = git_tree( tmp_path, monkeypatch, "bare", commit=False )
    assert "source_commit" in refused( lp.source_provenance, bare, **never )
    nogen = git_tree( tmp_path, monkeypatch, "nogen" )
    ( nogen / "index" / "current" ).unlink()
    assert "index_generation" in refused( lp.source_provenance, nogen, **never )


def test_run_takes_the_provenance_from_the_tree_when_none_is_given_and_refuses_before_any_model_call( tmp_path ):
    wiring = resume_wiring( tmp_path )
    with pytest.raises( lb_errors.LabellingError ) as e: lp.run( tmp_path / "repo", tmp_path / "out", CFG, wiring, seed=3 )
    assert e.value.code == lb_errors.PROVENANCE_MISSING and not ( tmp_path / "out" ).exists()


@pytest.mark.parametrize( "lupin, expected", [ ( True, [ "widget" ] ), ( False, [ "widget", "helper" ] ) ] )
def test_lupins_client_folder_is_the_only_script_read_in_a_lupin_checkout( tmp_path, lupin, expected ):
    root = tmp_path / "repo"
    ( root / lp.CLIENT_DIR ).mkdir( parents=True )
    if lupin:
        for part in ( "src/cosa", "src/lupin_mcp" ): ( root / part ).mkdir( parents=True )
    ( root / lp.CLIENT_DIR / "widget.js" ).write_text( js_function( "widget", [ "alpha" ] ), encoding="utf-8" )
    ( root / "tools" ).mkdir()
    ( root / "tools" / "helper.js" ).write_text( js_function( "helper", [ "beta" ] ), encoding="utf-8" )
    subprocess.run( [ "git", "init", "-q" ], cwd=root, check=True )
    subprocess.run( [ "git", "add", "-A" ], cwd=root, check=True )
    assert [ d[ "name" ] for d in lp.tree_definitions( root )[ "client_defs" ] ] == expected
