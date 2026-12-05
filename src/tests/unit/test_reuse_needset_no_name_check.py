"""
The no-name check fails a need that names its target.

It refuses to vouch for a set it could not test.

Venue: :7999 (unit, no server, tmp_path only).
"""
import io
import json

from lupin_mcp.reuse_needset import no_name_check as nn


def need( nid="n-1", seed="lupin-mobile:lib.app.WsBlocDispatcher.dispatch", text="Route an incoming socket event to the handler that owns it.", symbols=None ):
    """Return one final need row."""
    return { "id": nid, "seed": seed, "key": { "symbols": symbols or [ seed ] }, "need": text }


def run( tmp_path, rows ):
    """Ensures: returns ( exit code, printed text ) of main over the rows written as JSON lines."""
    path = tmp_path / "needs.jsonl"
    path.write_text( "".join( json.dumps( r ) + "\n" for r in rows ) + "\n" )
    out = io.StringIO()
    return nn.main( [ "--needs", str( path ) ], out=out ), out.getvalue()


def test_symbol_name_drops_the_repo_prefix_and_the_duplicate_suffix():
    assert nn.symbol_name( "lupin-mobile:lib.app.WsBlocDispatcher.dispatch#2" ) == "dispatch"
    assert nn.symbol_name( "cosa.utils.util.get_api_key" ) == "get_api_key"


def test_target_names_hold_the_seed_and_every_key_symbol_once_in_lower_case():
    row = need( seed="m:lib.a.Basket.addItem", symbols=[ "m:lib.a.Basket.addItem", "m:lib.b.Cart.addItem", "m:lib.b.Cart.Total" ] )
    assert nn.target_names( row ) == [ "additem", "total" ]


def test_a_clean_set_passes_only_after_the_planted_control_is_caught( tmp_path ):
    code, text = run( tmp_path, [ need(), need( "n-2", "m:src.scripts.lib.project_root", "Find the top folder of the checkout." ) ] )
    assert code == nn.EXIT_CLEAN and "control caught; 2 needs checked" in text
    assert nn.named( nn.control_need( need() ) ) == [ "dispatch" ], "control: the planted need is the one the check catches"


def test_a_need_that_names_its_target_fails_by_name_whatever_its_case( tmp_path ):
    rows = [ need(), need( "n-2", text="Call Dispatch on the bloc with the event." ), need( "n-3", text="A dispatcher of events, not the name itself." ) ]
    code, text = run( tmp_path, rows )
    assert code == nn.EXIT_NAMED
    assert text.splitlines() == [ "NAMED n-2 (seed lupin-mobile:lib.app.WsBlocDispatcher.dispatch): dispatch" ]


def test_outcome_rows_are_read_and_failed_seeds_are_skipped( tmp_path ):
    rows = [ { "seed": "x", "need": None, "error": "boom" }, { "seed": "y", "need": need() } ]
    code, text = run( tmp_path, rows )
    assert code == nn.EXIT_CLEAN and "1 needs checked" in text


def test_no_needs_or_an_uncaught_control_is_not_checked( tmp_path, monkeypatch ):
    code, text = run( tmp_path, [ { "seed": "x", "need": None } ] )
    assert code == nn.EXIT_UNCHECKED and "NOT CHECKED: no needs" in text
    monkeypatch.setattr( nn, "control_need", lambda row: row )
    code, text = run( tmp_path, [ need() ] )
    assert code == nn.EXIT_UNCHECKED and "planted control was not caught" in text


def test_an_unreadable_file_is_not_checked( tmp_path ):
    out = io.StringIO()
    assert nn.main( [ "--needs", str( tmp_path / "absent.jsonl" ) ], out=out ) == nn.EXIT_UNCHECKED
    ( tmp_path / "bad.jsonl" ).write_text( "{not json\n" )
    assert nn.main( [ "--needs", str( tmp_path / "bad.jsonl" ) ], out=out ) == nn.EXIT_UNCHECKED
    assert out.getvalue().count( "could not read" ) == 2
