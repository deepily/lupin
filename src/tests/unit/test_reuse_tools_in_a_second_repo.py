"""
The reuse tools in a second repo's seat: what they answer from, and what is held back.

The second repo is a stand-in mobile checkout with temporary data folders and a stand-in judge.
Each absence has a control that finds the thing for Lupin.
"""
import asyncio
import datetime
import io
import json
import pathlib

import pytest
from fastmcp import Client, FastMCP

import cosa.utils.util as cu
from cosa.agents.test_suite.job import ALL_SUITE_COMPONENTS, SUITE_SCRIPTS
from cosa.repo import code_health_settings as chs
from cosa.repo.symindex import build as sx_build
from cosa.repo.symindex.paths import default_out_dir
from lupin_mcp import reuse_behaviour as rb
from lupin_mcp import reuse_call_log_middleware as mw
from lupin_mcp import reuse_ledger as rl
from lupin_mcp import reuse_search
from lupin_mcp import reuse_shadow as rs
from lupin_mcp import reuse_tools as rt
from tests.unit.symindex_helpers import make_lupin_repo
from tests.unit.test_reuse_ledger_sync import config, limit                              # noqa: F401  (fixtures)
from tests.unit.test_reuse_ledger_two_repos import MOBILE, git, home, run_one_lookup     # noqa: F401  (home is a fixture)

PAGE  = "---\ncapability: app-settings\n---\n# App settings\n\nReads the app's settings.\n"
NEED  = "read the settings of the app"
TERMS = [ "read", "settings", "path" ]
ENTRY = f"{MOBILE}:app.settings.read_settings"           # a second repo's ids carry its name


@pytest.fixture
def mobile( config, home ):   # noqa: F811
    """The mobile checkout with its ledger in place; gives ( checkout, its data folder )."""
    checkout, _, data = home
    rl.AccountLedger.create( data / MOBILE / "jev-spend-ledger.jsonl", 1428571428, "t", "stand-in" )
    return checkout, data / MOBILE


def write_page( checkout, folder ):
    """Put one capability page under a wiki folder of the checkout."""
    capabilities = checkout / folder / "capabilities"
    capabilities.mkdir( parents=True )
    ( capabilities / "app-settings.md" ).write_text( PAGE, encoding="utf-8" )


def test_the_four_tools_each_answer_from_the_mobile_index( mobile, monkeypatch ):
    checkout, data = mobile
    write_page( checkout, "src/docs/wiki" )
    git( checkout, "init", "-q" )                                                      # record_search greps the checkout with git
    git( checkout, "add", "app" )
    git( checkout, "commit", "-q", "-m", "app" )
    found = run_one_lookup( checkout, monkeypatch )
    assert found[ "status" ] == "ok", found
    similar = rt.fetch_similar_impl( ENTRY, rt.context_from_environment( checkout ), language="py" )
    assert similar[ "status" ] == "ok", similar
    searched = reuse_search.record_search_impl( found[ "receipt_id" ], None, TERMS, None, rt.context_from_environment( checkout ) )
    assert searched[ "status" ] == "ok" and [ c[ "file" ] for c in searched[ "candidates" ] ] == [ "app/settings.py" ], searched
    read = rt.read_capability_impl( [ "app-settings" ], rt.context_from_environment( checkout ) )
    assert read[ "pages" ] == { "app-settings": PAGE }
    assert { p.stem for p in ( data / "reuse-review" / "receipts" ).glob( "*.json" ) } >= { found[ "receipt_id" ], similar[ "receipt_id" ], read[ "receipt_id" ] }


def test_a_mobile_entry_sent_without_its_repo_prefix_is_told_to_add_it( mobile, monkeypatch ):
    """
    An entry without the mobile prefix is refused, and the refusal names the id to send.

    Tiffany's fetch_similar and record_search sent "lib.features..." on 2 Dec and were refused with no hint.
    """
    checkout, _ = mobile
    for name in ( "LUPIN_REUSE_JEV_PACK_SIZE", "LUPIN_REUSE_DATA_DIR", "LUPIN_REUSE_OUT_DIR" ): monkeypatch.delenv( name, raising=False )
    git( checkout, "init", "-q" )
    git( checkout, "add", "app" )
    git( checkout, "commit", "-q", "-m", "app" )
    sx_build.ensure( checkout, rt.context_from_environment( checkout ).out_dir )
    bare   = ENTRY.split( ":", 1 )[ 1 ]
    ctx    = rt.context_from_environment( checkout )
    hint   = f"the ids of this index start with a repo prefix; try {ENTRY}"
    assert rt.fetch_similar_impl( bare, ctx, language="py" ) == { "status": "error", "error": "UNKNOWN_ENTRY", "entry": bare, "detail": hint }
    assert rt.sweep_need_impl( NEED, bare, rt.context_from_environment( checkout ), language="py" ) == { "status": "error", "error": "UNKNOWN_ENTRY", "entry": bare, "detail": hint }
    searched = reuse_search.record_search_impl( None, bare, TERMS, "py", rt.context_from_environment( checkout ) )
    assert searched == { "status": "error", "error": "UNKNOWN_ENTRY", "detail": f"{bare}: {hint}" }
    wrong = f"{MOBILE}:app.settings.nowhere"                                          # a prefixed id that is absent gets no hint: it has its prefix
    assert rt.fetch_similar_impl( wrong, rt.context_from_environment( checkout ), language="py" ) == { "status": "error", "error": "UNKNOWN_ENTRY", "entry": wrong }
    assert reuse_search.record_search_impl( None, wrong, TERMS, "py", rt.context_from_environment( checkout ) ) == { "status": "error", "error": "UNKNOWN_ENTRY", "detail": wrong }


def test_a_mobile_seats_calls_are_logged_in_the_mobile_call_log( mobile, monkeypatch ):
    checkout, data = mobile
    sx_build.build( checkout, default_out_dir( checkout ) )
    for name in ( "LUPIN_REUSE_JEV_PACK_SIZE", "LUPIN_REUSE_DATA_DIR", "LUPIN_REUSE_OUT_DIR" ): monkeypatch.delenv( name, raising=False )
    monkeypatch.chdir( checkout )                                                     # the server of a seat runs in the seat's checkout
    server = FastMCP( "t" )
    for tool in ( "check_exists", "fetch_similar", "record_search", "read_capability" ):
        server.tool( name=tool )( lambda: { "status": "ok", "receipt_id": "r1" } )
    server.add_middleware( mw.ReuseCallLogMiddleware( identity=lambda: "pat 1", session_id="s1" ) )

    async def go():
        async with Client( server ) as client:
            for tool in ( "check_exists", "fetch_similar", "record_search", "read_capability" ): await client.call_tool( tool, {} )

    asyncio.run( go() )
    log = data / "reuse-review" / "call-log" / "s1.jsonl"
    assert [ json.loads( l )[ "tool" ] for l in log.read_text( encoding="utf-8" ).splitlines() ] == [ "check_exists", "fetch_similar", "record_search", "read_capability" ]
    assert not ( data.parent / "lupin" / "reuse-review" / "call-log" ).exists()


def ids_of( root, data, out ):
    """The ids a call on this checkout can answer from."""
    return { e[ "id" ] for e in rt.prepare( rt.ReuseContext( root, data, out_dir=out ) )[ 1 ] }


def test_language_all_answers_with_mobile_code_only( mobile, tmp_path, monkeypatch ):
    checkout, data = mobile
    found = run_one_lookup( checkout, monkeypatch )                                    # run_one_lookup asks with language all
    named = { e[ "id" ] for key in ( "shortlist", "nearest" ) for e in found[ key ] }
    assert named and all( i.startswith( f"{MOBILE}:app." ) for i in named ), named
    lupin = make_lupin_repo( tmp_path / "control" )
    assert "cosa.mathx.add" in ids_of( lupin, tmp_path / "control-data", tmp_path / "control-out" )


def test_a_mobile_wiki_is_read_from_the_folder_its_key_names( mobile, config ):   # noqa: F811
    checkout, _ = mobile
    config.set_config( f"external repo {MOBILE} wiki dir", "docs/wiki" )
    write_page( checkout, "docs/wiki" )
    ctx = rt.context_from_environment( checkout )
    assert ctx.wiki_dir == checkout / "docs" / "wiki"
    assert rt.read_capability_impl( [ "app-settings" ], ctx )[ "pages" ] == { "app-settings": PAGE }


def test_a_mobile_dart_page_is_scoped_by_its_pinned_file( tmp_path ):
    ( tmp_path / "capabilities" ).mkdir()
    ( tmp_path / "capabilities" / "app-start.md" ).write_text( "---\npins:\n  - app.main.run@0123456789\n---\n# Start\n", encoding="utf-8" )
    ( tmp_path / "INDEX.md" ).write_text( "- [[app-start]] — how the app starts\n", encoding="utf-8" )
    page, = rt.page_candidates( tmp_path, [ { "id": "app.main.run", "file": "lib/main.dart" } ] )
    assert page[ "scope" ] == [ "lib/main.dart" ] and rt.in_scope( "lib/main.dart", page[ "scope" ] )


def test_test_lookups_are_refused_by_message_for_a_repo_whose_tests_cannot_be_indexed( mobile, config ):   # noqa: F811
    checkout, _ = mobile
    sx_build.build( checkout, default_out_dir( checkout ) )
    ( checkout / "lib" ).mkdir()
    config.set_config( f"external repo {MOBILE} index languages", "py,dart" )
    config.set_config( f"external repo {MOBILE} index source dirs", "app, lib" )
    ( checkout / "lib" / "main.dart" ).write_text( "void main() {}\n", encoding="utf-8" )
    refusal = { "status": "error", "error": "TESTS_NOT_OFFERED",
                "detail": "test lookups are not offered for this repo: its test code is not indexed; call again without include_tests" }
    assert rt.check_exists_impl( NEED, rt.context_from_environment( checkout ), language="all", include_tests=True ) == refusal
    assert rt.fetch_similar_impl( ENTRY, rt.context_from_environment( checkout ), language="py", include_tests=True ) == refusal


def test_an_ordinary_lookup_answers_for_a_repo_whose_index_reads_dart( mobile, config, monkeypatch ):   # noqa: F811
    checkout, _ = mobile
    ( checkout / "lib" ).mkdir()
    config.set_config( f"external repo {MOBILE} index languages", "py,dart" )
    config.set_config( f"external repo {MOBILE} index source dirs", "app, lib" )
    ( checkout / "lib" / "main.dart" ).write_text( "void main() {}\n", encoding="utf-8" )
    answer = run_one_lookup( checkout, monkeypatch )                                   # no include_tests
    assert answer[ "status" ] == "ok", answer


def test_test_lookups_are_still_offered_for_lupin( tmp_path ):
    root = make_lupin_repo( tmp_path )
    ( root / "src" / "tests" ).mkdir( parents=True, exist_ok=True )
    ( root / "src" / "tests" / "test_math.py" ).write_text( 'def test_add():\n    """Adds."""\n', encoding="utf-8" )
    ctx = rt.ReuseContext( root, tmp_path / "data", out_dir=tmp_path / "out" )
    assert any( e[ "id" ].endswith( "test_add" ) for e in rt.prepare( ctx, include_tests=True )[ 1 ] )


@pytest.mark.parametrize( "which, on, queued", [ ( "mobile", "lupin-mobile", 1 ), ( "mobile", None, 0 ), ( "mobile", "lupin", 0 ),
                                                  ( "lupin", "lupin", 1 ), ( "lupin", "lupin-mobile", 0 ) ] )
def test_a_repo_is_offered_to_the_shadow_audit_exactly_when_its_own_switch_is_on( mobile, monkeypatch, which, on, queued ):
    """Each repo's own shadow-audit switch decides; Lupin is the positive control."""
    checkout, data = mobile
    offered, asked = [], []
    switch = chs.repo_key( on, chs.SHADOW_ENABLED_KIND ) if on else None
    monkeypatch.setattr( rt, "run_question", lambda *a, **k: { "receipt_id": "r1" } )
    monkeypatch.setattr( rt, "_public", lambda receipt: { "status": "ok" } )
    monkeypatch.setattr( rs, "pending_cap_for", lambda ctx: 5 )
    monkeypatch.setattr( rs, "audit_inputs", lambda receipt: ( "a need", "py", "gen", "idx", {} ) )
    def fake_ini( key, reader=None, errors=None ):
        """Ensures: answers the repo list, and records every other key asked."""
        if key == "external repos": return "lupin, lupin-mobile"
        asked.append( key )
        return "true" if key == switch else "false"
    monkeypatch.setattr( rs.lt, "read_value", fake_ini )
    monkeypatch.setattr( rs.sa, "enqueue_if_sampled", lambda folder, *a, **k: offered.append( folder ) or "q1" )
    ctx = rt.ReuseContext( checkout if which == "mobile" else cu.get_project_root(), data / "reuse-review" )
    assert rt.check_exists_impl( NEED, ctx, language="py" ) == { "status": "ok" } and len( offered ) == queued
    assert asked == [ chs.repo_key( "lupin-mobile" if which == "mobile" else "lupin", chs.SHADOW_ENABLED_KIND ) ]
    assert offered in ( [ ], [ ctx.data ] )


def test_the_usage_page_of_the_mobile_data_folder_counts_a_mobile_call( mobile, monkeypatch ):
    checkout, data = mobile
    sx_build.build( checkout, default_out_dir( checkout ) )
    for name in ( "LUPIN_REUSE_JEV_PACK_SIZE", "LUPIN_REUSE_DATA_DIR", "LUPIN_REUSE_OUT_DIR" ): monkeypatch.delenv( name, raising=False )
    today = datetime.datetime.now( datetime.timezone.utc )
    rt.append_call_log( rt.context_from_environment( checkout ), "s1", { "ts": today.isoformat(), "tool": "check_exists", "caller": "pat 1", "session": "s1",
                                                                        "receipt_id": "r1", "error": None, "args": "{}" } )
    monkeypatch.setattr( rb, "local_tz", lambda: datetime.timezone.utc )

    class NoStore:
        """A store that holds nothing."""
        def query( self, key ): return True, 200, { "tasks": [] }

    pages = {}
    for name, folder in ( ( "mobile", data / "reuse-review" ), ( "lupin", data.parent / "lupin" / "reuse-review" ) ):
        ( folder / "call-log" ).mkdir( parents=True, exist_ok=True )
        out = io.StringIO()
        assert rb.main( [ "--data-dir", str( folder ), "--end", rb.week_of( today.date().isoformat() )[ 1 ].isoformat() ], out=out, store=NoStore() ) == 0
        pages[ name ] = out.getvalue()
    assert "| check_exists | 1 |" in pages[ "mobile" ] and "| check_exists | 0 |" in pages[ "lupin" ]


GATE_MODULES = ( "lupin_mcp.reuse_merge_gate", "lupin_mcp.reuse_review_gate", "run-reuse-gate.sh" )


def test_lupins_reuse_gates_are_not_applied_to_the_mobile_app():
    """
    No mobile job runs Lupin's reuse gates, so the mobile app's findings stay advisory.

    Control: Lupin's merge pyramid runs the reuse gate, on Lupin's own checkout.
    """
    root   = pathlib.Path( cu.get_project_root() )
    jobs   = json.loads( ( root / "src/conf/job-registry.json" ).read_text( encoding="utf-8" ) )[ "jobs" ]
    mobile = [ job for job in jobs if chs.repo_of( job ) == MOBILE ]
    assert len( mobile ) >= 3, [ job[ "job" ] for job in mobile ]                     # the loop below has rows to look at
    for job in mobile:
        assert not any( gate in " ".join( job[ "run" ][ "argv" ] ) for gate in GATE_MODULES ), job[ "job" ]
    assert SUITE_SCRIPTS[ "reuse" ] == "src/tests/run-reuse-gate.sh" and "reuse" in ALL_SUITE_COMPONENTS
    runner = ( root / SUITE_SCRIPTS[ "reuse" ] ).read_text( encoding="utf-8" )
    assert 'PROJECT_ROOT="$( cd "$SCRIPT_DIR/../.." && pwd )"' in runner                # the script's own checkout, Lupin's
    assert '-m lupin_mcp.reuse_merge_gate --root "$PROJECT_ROOT"' in runner


@pytest.mark.parametrize( "which", [ "mobile", "lupin" ] )
def test_a_seat_given_both_packed_variables_builds_a_packed_lookup( mobile, monkeypatch, which ):
    """
    A seat with both packed values builds a packed lookup; without the ceiling it is refused.

    The installer registers the tool server once, at user scope, passing both values, so a mobile seat
    receives what a Lupin seat does. Lupin is the control.
    """
    checkout, _ = mobile
    top = checkout if which == "mobile" else cu.get_project_root()
    monkeypatch.setattr( rt, "_candidate_stage", lambda top: None )
    if which == "lupin": monkeypatch.setattr( rt, "_refuse_drifted_ledger", lambda path, top: None )   # Lupin's real ledger is not read here
    for name in ( "LUPIN_REUSE_JEV_RUN_NAME", "LUPIN_REUSE_LEDGER_PATH", "LUPIN_REUSE_DATA_DIR", "LUPIN_REUSE_OUT_DIR" ): monkeypatch.delenv( name, raising=False )
    monkeypatch.setenv( "LUPIN_REUSE_JEV_PACK_SIZE", "50" )
    monkeypatch.setenv( "LUPIN_REUSE_JEV_TOKEN_CEILING", "71000000" )
    ctx = rt.context_from_environment( top )
    assert ( ctx.pack_size, ctx.token_ceiling, ctx.single_use ) == ( 50, 71000000, True )
    monkeypatch.delenv( "LUPIN_REUSE_JEV_TOKEN_CEILING" )
    with pytest.raises( rt.ReuseError ) as refused: rt.context_from_environment( top )
    assert refused.value.name == "BAD_SPEND_LIMIT"
    installer = ( pathlib.Path( cu.get_project_root() ) / "src/scripts/install-cosa-voice.sh" ).read_text( encoding="utf-8" )
    assert 'REUSE_PASSTHROUGH_VARS="LUPIN_REUSE_JEV_PACK_SIZE LUPIN_REUSE_JEV_TOKEN_CEILING"' in installer and "--scope user" in installer


DART = """/// Reads the saved settings.
String readSavedSettings( String path ) {
  return path;
}

/// Writes the saved settings.
void writeSavedSettings( String path ) {
  print( path );
}
"""


def test_a_dart_record_search_gives_its_hits_to_the_definitions_that_hold_them( mobile, config, monkeypatch ):   # noqa: F811
    """
    A Dart search names the definition its hits fall in, instead of dropping every hit.

    A hit belongs to the definition whose span holds it, so this needs end_line on Dart records.
    The span starts at start_line, the first /// line, so the doc comment's hits are kept too.
    """
    checkout, _ = mobile
    for name in ( "LUPIN_REUSE_JEV_PACK_SIZE", "LUPIN_REUSE_DATA_DIR", "LUPIN_REUSE_OUT_DIR" ): monkeypatch.delenv( name, raising=False )
    ( checkout / "lib" ).mkdir()
    ( checkout / "lib" / "settings.dart" ).write_text( DART, encoding="utf-8" )
    config.set_config( f"external repo {MOBILE} index languages", "py,dart" )
    config.set_config( f"external repo {MOBILE} index source dirs", "app, lib" )
    git( checkout, "init", "-q" )
    ctx    = rt.context_from_environment( checkout )
    ids    = { r[ "name" ]: r[ "id" ] for r in sx_build.read_searchable( sx_build.ensure( checkout, ctx.out_dir ) ) if r[ "lang" ] == "dart" }
    result = reuse_search.record_search_impl( None, ids[ "readSavedSettings" ], [ "saved settings" ], "dart", ctx )
    assert result[ "status" ] == "ok", result
    assert [ c[ "id" ] for c in result[ "candidates" ] ] == [ ids[ "writeSavedSettings" ] ], result
    assert result[ "dropped_hits" ] == 0, result                                       # the two /// lines are inside the spans that start at start_line
