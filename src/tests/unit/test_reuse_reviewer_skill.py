"""
Pins the reuse-reviewer skill to the plan and to the exit-gate script that enforces it.
"""
import io
import json
import pathlib
import re

import cosa.utils.util as cu
from lupin_mcp import reuse_exit_gate
from lupin_mcp import reuse_outcome as ro
from lupin_mcp import reuse_review_gate as gate
from tests.unit.test_reuse_exit_gate import SID, SID2, _call, _ruling, _search_call, _ten, _two_runs, _write_record

ROOT  = pathlib.Path( cu.get_project_root() )
SKILL = ROOT / ".claude" / "skills" / "reuse-reviewer" / "SKILL.md"


def test_skill_names_the_flag_and_the_gate_modules():
    text = SKILL.read_text( encoding="utf-8" )
    assert text.startswith( "---\nname: reuse-reviewer\n" )
    for needle in ( "reuse review gating", "lupin_mcp.reuse_review_gate", "reuse_exit_gate.py", "symindex diff", "--all", "fetch_similar" ):
        assert needle in text


def test_the_ruling_shape_in_the_skill_is_the_shape_the_gate_parses():
    text  = SKILL.read_text( encoding="utf-8" )
    shape = re.search( r"^\s*(RULING <symbol id> :: .+)$", text, re.M ).group( 1 )
    line  = shape.replace( "<symbol id>", "m.f" ).replace( "DUPLICATE | EXTEND <symbol> | DISTINCT <why>", "DUPLICATE" ).replace( "<receipt id>", "abc123" )
    assert reuse_exit_gate.parse_rulings( line ) == { "m.f": [ { "ruling": "DUPLICATE", "receipt": "abc123", "search": None } ] }


def test_the_skill_asks_for_a_recorded_search_and_one_searched_line_per_candidate():
    text  = SKILL.read_text( encoding="utf-8" )
    shape = re.search( r"^\s*(SEARCHED <symbol id> :: .+)$", text, re.M ).group( 1 )
    assert shape == "SEARCHED <symbol id> :: <search id> :: <candidate id> :: SAME_JOB | RELATED | UNRELATED :: <why>"
    assert "`record_search( receipt_id )`" in text and "`extra_terms`" in text and "`entry` and `language`" in text
    assert text.index( "record_search" ) < text.index( "5. **Rule**" )                 # the search comes before the ruling
    assert text.index( "SEARCHED <symbol id>" ) < text.index( "RULING <symbol id>" )   # and the ruling line stays the first RULING line of the shape
    assert text.count( ":: search: <search id>" ) == 1                                # the DISTINCT form cites its search, and only that form does


# ---- C2: the skill writes a kind on every finding (Plan 3 section 12.3) ----

def _sample_findings():
    """Ensures: returns the findings list of the skill's own example."""
    text   = SKILL.read_text( encoding="utf-8" )
    blocks = re.findall( r"```json\n(.*?)\n   ```", text, re.S )
    assert len( blocks ) == 1
    return json.loads( "\n".join( line[ 3: ] if line.startswith( "   " ) else line for line in blocks[ 0 ].splitlines() ) )


def _ini( tmp_path, value ):
    path = tmp_path / "lupin-app.ini"
    path.write_text( f"[default]\nreuse review gating = {value}\n", encoding="utf-8" )
    return str( path )


def test_the_skills_example_findings_file_runs_through_the_gate_and_blocks_on_its_reuse_findings( tmp_path ):
    findings = _sample_findings()
    path     = tmp_path / "findings.json"; path.write_text( json.dumps( findings ), encoding="utf-8" )
    out      = io.StringIO()
    assert gate.main( [ "--findings", str( path ), "--ini", _ini( tmp_path, "true" ) ], out=out ) == 1
    verdict  = json.loads( out.getvalue() )
    assert ( verdict[ "mode" ], verdict[ "count" ] ) == ( "reject", 3 )
    assert [ f[ "kind" ] for f in verdict[ "blocking" ] ] == [ "no_outcome_line", "ignored_ruling" ]     # the linter record in the example is advisory and is not among them
    report = io.StringIO()
    assert gate.main( [ "--findings", str( path ), "--ini", _ini( tmp_path, "false" ) ], out=report ) == 0     # the same file only reports while the flag is false
    assert json.loads( report.getvalue() )[ "count" ] == 3


def test_every_finding_in_the_skills_example_has_a_kind_the_gate_knows_or_is_a_linter_record():
    for finding in _sample_findings():
        assert gate.kind_of( finding ) in gate.REUSE_KINDS + ( gate.ADVISORY_KIND, )


def test_the_skill_names_every_blocking_kind_the_gate_knows_and_the_could_not_check_exit():
    text = SKILL.read_text( encoding="utf-8" )
    for kind in gate.REUSE_KINDS: assert f"`{kind}`" in text
    assert "`docstring_lint`" in text and "Exit code 3 means the gate could not check" in text and str( gate.EXIT_COULD_NOT_CHECK ) in text
    assert "A finding with no kind blocks" in text


def test_the_skill_tells_the_reader_to_read_reject_and_what_the_gate_prints_for_an_empty_or_lint_only_list( tmp_path ):
    text = SKILL.read_text( encoding="utf-8" )
    assert "**Read the `reject` field, not `mode`.**" in text
    flat = " ".join( text.split() )
    assert "an empty list and a list of linter findings only both print the mode `reject` with `reject` false. Both exit 0." in flat
    lint = [ f for f in _sample_findings() if gate.kind_of( f ) == gate.ADVISORY_KIND ]
    assert lint
    for findings in ( [ ], lint ):                                                   # the two cases the skill describes
        path = tmp_path / "findings.json"; path.write_text( json.dumps( findings ), encoding="utf-8" )
        out  = io.StringIO()
        assert gate.main( [ "--findings", str( path ), "--ini", _ini( tmp_path, "true" ) ], out=out ) == 0
        verdict = json.loads( out.getvalue() )
        assert ( verdict[ "mode" ], verdict[ "reject" ] ) == ( "reject", False )


def test_the_skill_pins_the_sentences_that_say_what_exit_3_and_a_linter_finding_do():
    text = SKILL.read_text( encoding="utf-8" )
    assert "Treat exit 3 as not passed: the diff does not go through" in text
    assert "A linter finding is advisory." in text
    assert "A linter finding blocks" not in text and "Treat exit 3 as a pass" not in text


def test_the_reviewer_skill_as_written_has_a_template_and_no_refused_line():
    text = SKILL.read_text( encoding="utf-8" )
    assert "REUSE-OUTCOME <receipt id>" in text, "the skill still carries the template this test reads"
    assert ro.parse_outcomes( text ) == [] and ro.unparsed_outcome_lines( text ) == []


def test_main_reads_the_data_dir_option_and_the_review_of_the_skill_passes_the_gate( tmp_path ):
    """The review lines are the skill's own example blocks, filled in.

    The fixture cannot be better formed than the skill.
    """
    text    = SKILL.read_text( encoding="utf-8" )
    grab    = lambda lead: re.search( rf"^\s*({lead} .+)$", text, re.M ).group( 1 )
    ids, rid = _ten()
    search_line  = grab( "SEARCHED <symbol id> :: <search id> :: <candidate id>" ).replace( "SAME_JOB | RELATED | UNRELATED", "UNRELATED" )
    none_line    = grab( "SEARCHED <symbol id> :: <search id> :: none" )
    distinct     = grab( "RULING <symbol id> :: DISTINCT <why>" )
    fill = lambda line, sym, sid, rid_: line.replace( "<symbol id>", sym ).replace( "<search id>", sid ).replace( "<candidate id>", "m.near" ).replace( "<why>", "it formats" ).replace( "<receipt id>", rid_ )
    review = [ _ruling( i, "DUPLICATE", rid[ i ] ) for i in ids[ 2: ] ]
    review += [ fill( distinct, ids[ 0 ], SID, rid[ ids[ 0 ] ] ), fill( search_line, ids[ 0 ], SID, "" ), fill( distinct, ids[ 1 ], SID2, rid[ ids[ 1 ] ] ), fill( none_line, ids[ 1 ], SID2, "" ) ]
    data = tmp_path / "elsewhere"; _write_record( data, SID, [ "m.near" ], entry=ids[ 0 ] ); _write_record( data, SID2, [], entry=ids[ 1 ] )
    calls = [ _call( "a", i, rid[ i ] ) for i in ids ] + [ _search_call( "a", SID, entry=ids[ 0 ] ), _search_call( "a", SID2, entry=ids[ 1 ] ) ]
    logs, runs = _two_runs( tmp_path, ( ids, review ), ( [], [] ), calls )
    args = [ "--log-dir", str( logs ) ] + [ x for r in runs for x in ( "--run", f"{r[ 'diff' ]}:{r[ 'review' ]}" ) ]
    buf = io.StringIO()
    assert reuse_exit_gate.main( args + [ "--data-dir", str( data ) ], out=buf ) == 0, buf.getvalue()
    assert json.loads( buf.getvalue() )[ "reasons" ] == []
    assert reuse_exit_gate.main( args, out=io.StringIO() ) == 1                                                  # the default data folder is the call log's parent: it holds no search records
