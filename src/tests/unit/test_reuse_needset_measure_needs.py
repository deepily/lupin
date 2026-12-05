"""
The needs measure records whether each known answer was shortlisted and accepted.

Venue: :7999 (unit, no server, tmp_path only).
"""
import io
import json

from lupin_mcp.reuse_needset import measure_needs as mn


def need( nid="n-1", seed="m:lib.a.f", symbols=None ):
    """Return one final need row."""
    return { "id": nid, "seed": seed, "key": { "symbols": symbols or [ seed ] }, "need": "Do the thing." }


def receipt( rows, verdict="REUSE" ):
    """Return a checker receipt with the given shortlist rows of ( id, choice )."""
    return { "verdict": verdict, "shortlist": [ { "id": i, "choice": c } for i, c in rows ] }


def test_a_key_on_the_shortlist_with_extend_is_reached_and_accepted():
    got = mn.key_outcome( need(), receipt( [ ( "m:lib.b.g", "reuse" ), ( "m:lib.a.f", "extend" ) ] ) )
    assert got == { "id": "n-1", "seed": "m:lib.a.f", "verdict": "REUSE", "reached": True, "accepted": True, "choices": { "m:lib.a.f": "extend" } }


def test_a_key_rated_unrelated_is_reached_but_not_accepted_and_one_off_the_list_is_neither():
    got = mn.key_outcome( need(), receipt( [ ( "m:lib.a.f", "unrelated" ) ], "WRITE_NEW" ) )
    assert ( got[ "reached" ], got[ "accepted" ] ) == ( True, False )
    got = mn.key_outcome( need(), receipt( [ ( "m:lib.b.g", "reuse" ) ] ) )
    assert ( got[ "reached" ], got[ "accepted" ], got[ "choices" ] ) == ( False, False, {} ), "another symbol accepted is not the key accepted"


def test_measure_resumes_records_a_failed_ask_and_summarizes( tmp_path ):
    out   = tmp_path / "rows.jsonl"
    asked = []
    def ask( n ):
        asked.append( n[ "id" ] )
        if n[ "id" ] == "n-3": raise RuntimeError( "boom" )
        return receipt( [ ( n[ "seed" ], "reuse" if n[ "id" ] == "n-1" else "unrelated" ) ] )
    mn.measure( [ need() ], ask, out )
    rows = mn.measure( [ need(), need( "n-2", "m:x.y" ), need( "n-3", "m:z" ) ], ask, out )
    assert asked == [ "n-1", "n-2", "n-3" ], "the measured need is not asked again"
    assert rows[ 2 ] == { "id": "n-3", "seed": "m:z", "error": "RuntimeError('boom')" }
    assert mn.summarize( rows ) == { "needs": 3, "reached": 2, "accepted": 1, "errors": 1 }


def test_main_measures_the_needs_file_against_the_context_of_the_root( tmp_path ):
    ( tmp_path / "needs.jsonl" ).write_text( json.dumps( { "seed": "x", "need": None } ) + "\n" + json.dumps( { "seed": "m:lib.a.f", "need": need() } ) + "\n" )
    seen = {}
    def context( root ):
        seen[ "root" ] = root
        return "ctx"
    def check( n, ctx ):
        seen[ "ctx" ] = ctx
        return receipt( [ ( "m:lib.a.f", "reuse" ) ] )
    out  = io.StringIO()
    argv = [ "--root", "/repo", "--needs", str( tmp_path / "needs.jsonl" ), "--out", str( tmp_path / "rows.jsonl" ) ]
    assert mn.main( argv, out=out, context=context, check=check ) == 0
    assert seen == { "root": "/repo", "ctx": "ctx" }
    assert json.loads( out.getvalue() ) == { "needs": 1, "reached": 1, "accepted": 1, "errors": 0 }
