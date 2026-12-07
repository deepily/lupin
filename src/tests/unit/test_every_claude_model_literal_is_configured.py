"""
Census guard: Claude model ids written into Python code may only become fewer.

The model-spec ticket set this up on 6 Dec 2026, when Rick chose a ratchet guard.
A model id belongs in the app INI, under `model tier <name>`. A role key names a tier, so a model move is one edit. Code
that needs a literal id anyway marks the line with `# model-literal: <reason>`, and that line is not counted.

The committed baseline holds today's count for each file. A file above its count, or a file with no row
that holds a literal, fails. A file below its count also fails until the baseline is lowered, so a literal
that was removed cannot come back. Regenerate the baseline after removing literals:

    LUPIN_ROOT="$PWD" PYTHONPATH="$PWD/src" python src/tests/unit/test_every_claude_model_literal_is_configured.py --write-baseline
"""
import json
import os
import re
import subprocess
import sys

MODEL_ID = re.compile( r"claude-(?:(?:haiku|sonnet|opus|fable)-\d+(?:-\d+)*|\d+(?:-\d+)?-(?:haiku|sonnet|opus)(?:-\d+)*)" )
MARKER   = "# model-literal:"
SKIPPED  = ( "/.venv/", "/node_modules/", "/site-packages/", "/rnd/", "/history/" )
BASELINE = "src/tests/unit/fixtures/model_literal_baseline.json"
THIS     = "src/tests/unit/test_every_claude_model_literal_is_configured.py"


def literal_count( source ):
    """
    Count the Claude model ids in one source text, skipping lines that carry the marker.

    Requires:
        - source is the text of one file

    Ensures:
        - returns the number of model-id matches on lines without `# model-literal:`
    """
    return sum( len( MODEL_ID.findall( line ) ) for line in source.splitlines() if MARKER not in line )


def _root():
    """The project root every path in this guard is relative to."""
    import cosa.utils.util as du
    return du.get_project_root()


def population( root ):
    """
    The tracked Python files this guard walks, minus vendored trees, archives and itself.

    Ensures:
        - returns a sorted list of repo-relative paths
    """
    files = subprocess.run( [ "git", "ls-files", "*.py" ], cwd=root, capture_output=True, text=True, check=True ).stdout.split()
    return sorted( f for f in files if f != THIS and not any( skip in "/" + f for skip in SKIPPED ) )


def current_counts( root ):
    """
    Count the literals in every file of the population that exists on disk.

    Ensures:
        - returns { path: count } holding only the files whose count is above zero
    """
    counts = {}
    for rel in population( root ):
        path = os.path.join( root, rel )
        if not os.path.isfile( path ): continue
        with open( path, encoding="utf-8", errors="replace" ) as handle:
            count = literal_count( handle.read() )
        if count: counts[ rel ] = count
    return counts


def _baseline( root ):
    with open( os.path.join( root, BASELINE ), encoding="utf-8" ) as handle:
        return json.load( handle )


def test_the_counter_finds_each_id_shape_and_skips_a_marked_line():
    """Positive control: both id shapes are counted, a marked line and a tier name are not."""
    planted = "\n".join( [
        'a = "claude-opus-5-5"',                                       # current shape
        'b = "claude-3-5-sonnet-20241022"',                             # older shape
        'c = [ "claude-haiku-5-5", "claude-fable-5-2" ]',               # two on one line
        'd = "claude-sonnet-5-5"  # model-literal: a fixture id',        # marked, not counted
        'e = "opus"',                                                  # a tier name is not an id
    ] )
    assert literal_count( planted ) == 4


def test_the_population_is_the_tracked_python_tree():
    root  = _root()
    files = population( root )
    assert len( files ) > 1000, f"only {len( files )} tracked .py files walked; the population is wrong"
    assert "src/cosa/agents/shared/config_loader.py" in files and THIS not in files


def test_the_census_finds_literals_before_it_compares_them():
    """
    Positive control: the walk finds marked ids, and the pattern sees them unmarked.
    """
    root   = _root()
    known  = "src/cosa/agents/deep_research/cost_tracker.py"
    assert known in population( root )
    with open( os.path.join( root, known ), encoding="utf-8" ) as handle:
        source = handle.read()
    marked = [ line for line in source.splitlines() if MARKER in line and MODEL_ID.search( line ) ]
    assert len( marked ) >= 10, f"only {len( marked )} marked model ids in {known}; the pattern or the walk is broken"
    assert literal_count( source ) == 0 and literal_count( source.replace( MARKER, "# marker removed:" ) ) >= 10


def test_the_walk_counts_a_planted_literal( tmp_path, monkeypatch ):
    """
    Positive control on the walk: a planted literal in a one-file population is counted.
    """
    ( tmp_path / "planted.py" ).write_text( 'a = "claude-opus-5-5"\n', encoding="utf-8" )  # model-literal: the planted id this control must find
    monkeypatch.setattr( sys.modules[ __name__ ], "population", lambda root: [ "planted.py" ] )
    assert current_counts( str( tmp_path ) ) == { "planted.py": 1 }


def test_no_file_holds_more_literals_than_its_baseline():
    root     = _root()
    baseline = _baseline( root )
    grown    = { f: ( baseline.get( f, 0 ), n ) for f, n in current_counts( root ).items() if n > baseline.get( f, 0 ) }
    assert not grown, (
        "model ids were added to code (file: (baseline, now)). Put the id in lupin-app.ini and read it through "
        f"cosa.utils.model_spec.resolve_model, or mark a line that must hold one with `{MARKER} <reason>`: {grown}" )


def test_the_baseline_is_lowered_when_a_count_falls():
    root     = _root()
    counts   = current_counts( root )
    stale    = { f: ( n, counts.get( f, 0 ) ) for f, n in _baseline( root ).items() if counts.get( f, 0 ) < n }
    assert not stale, (
        "literals were removed but the baseline still allows them (file: (baseline, now)); regenerate it with "
        f"the command in this file's docstring: {stale}" )


if __name__ == "__main__" and "--write-baseline" in sys.argv:
    lupin_root = os.environ.get( "LUPIN_ROOT" )
    if lupin_root is None: raise RuntimeError( "LUPIN_ROOT not set — export LUPIN_ROOT=/path/to/project" )
    src_path = os.path.join( lupin_root, "src" )
    if src_path not in sys.path: sys.path.insert( 0, src_path )
    root   = _root()
    counts = current_counts( root )
    with open( os.path.join( root, BASELINE ), "w", encoding="utf-8" ) as handle:
        json.dump( counts, handle, indent=1, sort_keys=True )
        handle.write( "\n" )
    print( f"wrote {BASELINE}: {len( counts )} files, {sum( counts.values() )} literals" )
