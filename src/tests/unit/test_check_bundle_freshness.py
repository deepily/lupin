"""
Unit tests for src/scripts/check_bundle_freshness.py — the dist/ staleness gate.

WHY THIS FILE EXISTS
--------------------
Nothing rebuilds `dist/` and nothing warned when it was behind. The check that closes that
was chosen over two rivals BY MEASUREMENT, and the arms below are what keep the choice honest
rather than merely asserted. Against one tree at one moment:

    mtime > bundle mtime              → 2 flagged, 2 WRONG
    sourcemap sourcesContent != file  → 1 flagged, 1 WRONG
    DRY-RUN REBUILD + HASH            → 0 flagged, CORRECT

Both losing arms flagged a file whose only change was an 18-line COMMENT. Minification strips
comments, so the delivered bytes had not moved. `test_a_comment_only_change_is_still_fresh` is
that exact case turned into a guard: it is the test that fails if anyone ever "improves" this
script back into a timestamp or a source-text comparison.

🔴 EVERY ARM HERE DRIVES THE REAL esbuild AND THE REAL SCRIPT ENTRY POINT (`mod.main`), never a
stand-in. A fake bundler would answer the same however the code behaved, and every assertion
written over it would inherit that blindness — the defect this repo files under
§ COVERAGE MEASURES WHETHER A LINE RAN, NEVER WHETHER THE TEST COULD HAVE NOTICED IT RUNNING
WRONG.

⚠️ THE MUTATION THAT DOES NOT WORK, RECORDED SO NOBODY REPEATS IT. The first negative control
appended `export const __probe_marker = 1` to a source and the hashes came back IDENTICAL —
esbuild TREE-SHOOK the unused export, so the mutation never reached the output and read as a
pass. A no-op break is indistinguishable from a check that cannot fail. The perturbation must
change a string that is actually EMITTED, which is what `_mutate_emitted_string` does, and
`test_the_stale_arm_perturbs_something_that_is_actually_emitted` asserts the marker really is
in the rebuilt bytes.

⚠️ SCOPE THIS FILE DOES NOT COVER, said out loud rather than left to be discovered: the script
cannot see work committed on an unmerged branch, by construction. That limit is not tested
because it is not fixable — it is asserted as OUTPUT TEXT instead, by
`test_the_report_states_the_limit_a_green_does_not_cover`.

VENUE: :7999-eligible. Pure reads plus a tmp_path build; esbuild runs in ~20 ms, nothing is
written outside the fixture, and no server is touched.
"""

import json
import os
import shutil
import subprocess
import sys

from pathlib import Path

import pytest


def _load_module():
    """Import the script under its real name so coverage targets the file."""
    root        = Path( __file__ ).resolve().parents[ 3 ]
    scripts_dir = str( root / "src" / "scripts" )
    if scripts_dir not in sys.path:
        sys.path.insert( 0, scripts_dir )
    import check_bundle_freshness
    return check_bundle_freshness


mod = _load_module()

REPO_ROOT = Path( __file__ ).resolve().parents[ 3 ]
ESBUILD   = REPO_ROOT / "node_modules" / ".bin" / "esbuild"

needs_esbuild = pytest.mark.skipif(
    not os.access( ESBUILD, os.X_OK ),
    reason=f"esbuild not executable at {ESBUILD} — run `npm install` from the project root"
)


# ── fixture tree ─────────────────────────────────────────────────────────────────

BUILD_SCRIPT = '''#!/usr/bin/env bash
set -euo pipefail
SCRIPT_DIR="$( cd "$( dirname "${BASH_SOURCE[0]}" )" && pwd )"
PROJECT_ROOT="$( cd "$SCRIPT_DIR/../.." && pwd )"
cd "$PROJECT_ROOT"

ENTRY="src/lupin_app/static/js/probe/boot.ts"
OUTDIR="src/lupin_app/static/dist/probe"
OUTFILE="$OUTDIR/boot.js"

ESBUILD="$PROJECT_ROOT/node_modules/.bin/esbuild"

"$ESBUILD" \\
  "$ENTRY" \\
  --bundle \\
  --format=esm \\
  --target=es2022 \\
  --platform=browser \\
  --minify \\
  --keep-names \\
  --sourcemap \\
  --outfile="$OUTFILE" \\
  --log-level=warning

cat > "$OUTDIR/manifest.json" <<EOF
{ "boot.js" : "x", "hash" : "y", "built" : "z" }
EOF
'''

ENTRY_TS = '''import { label } from "./label";

export function boot(): void {
  const node = document.createElement( "div" );
  node.className = label();
  document.body.appendChild( node );
}

boot();
'''

LABEL_TS = '''export function label(): string {
  return "probe-emitted-class";
}
'''


def _make_tree( tmp_path ):
    """
    Build a miniature repo the script can resolve: src/scripts + src/lupin_app/static + a
    node_modules symlink to the real esbuild.

    The script derives its root from its own location, so placing a copy at
    <tree>/src/scripts/ is what aims it at the fixture rather than at this repo.
    """
    tree = tmp_path / "tree"
    ( tree / "src" / "scripts" ).mkdir( parents=True )
    ( tree / "src" / "lupin_app" / "static" / "js" / "probe" ).mkdir( parents=True )

    ( tree / "node_modules" ).symlink_to( REPO_ROOT / "node_modules" )

    shutil.copy( REPO_ROOT / "src" / "scripts" / "check_bundle_freshness.py",
                 tree / "src" / "scripts" / "check_bundle_freshness.py" )
    ( tree / "src" / "scripts" / "build-probe.sh" ).write_text( BUILD_SCRIPT, encoding="utf-8" )
    ( tree / "src" / "lupin_app" / "static" / "js" / "probe" / "boot.ts"  ).write_text( ENTRY_TS, encoding="utf-8" )
    ( tree / "src" / "lupin_app" / "static" / "js" / "probe" / "label.ts" ).write_text( LABEL_TS, encoding="utf-8" )
    return tree


def _build( tree ):
    """Run the fixture's own build script, exactly as a human would run `npm run build`."""
    outdir = tree / "src" / "lupin_app" / "static" / "dist" / "probe"
    outdir.mkdir( parents=True, exist_ok=True )
    completed = subprocess.run(
        [ "bash", str( tree / "src" / "scripts" / "build-probe.sh" ) ],
        capture_output=True, text=True, check=False
    )
    assert completed.returncode == 0, f"fixture build failed: {completed.stderr}"

    built = ( outdir / "boot.js" ).read_bytes()
    ( outdir / "manifest.json" ).write_text(
        json.dumps( { "boot.js": "boot.js", "hash": mod.short_sha( built ), "built": "fixture" } ),
        encoding="utf-8"
    )
    return mod.short_sha( built )


def _run( tree ):
    """Drive the REAL entry point against the fixture and return (exit_code, stdout)."""
    completed = subprocess.run(
        [ sys.executable, str( tree / "src" / "scripts" / "check_bundle_freshness.py" ) ],
        capture_output=True, text=True, check=False
    )
    return completed.returncode, completed.stdout + completed.stderr


def _source( tree, name ):
    return tree / "src" / "lupin_app" / "static" / "js" / "probe" / name


def _mutate_emitted_string( tree ):
    """Change a string that survives minification into the output bytes."""
    path = _source( tree, "label.ts" )
    path.write_text( path.read_text( encoding="utf-8" ).replace(
        "probe-emitted-class", "probe-MUTATED-class" ), encoding="utf-8" )


# ── the discriminating pair ──────────────────────────────────────────────────────

@needs_esbuild
def test_a_tree_whose_bundle_matches_is_reported_fresh( tmp_path ):
    """The positive half. Without it, a STALE result would only prove the script can say STALE."""
    tree = _make_tree( tmp_path )
    _build( tree )

    code, out = _run( tree )

    assert code == mod.EXIT_FRESH, out
    assert "FRESH" in out
    assert "STALE" not in out


@needs_esbuild
def test_a_changed_emitted_string_is_reported_stale( tmp_path ):
    """The negative half — one variable against the test above: an emitted string."""
    tree = _make_tree( tmp_path )
    shipped = _build( tree )
    _mutate_emitted_string( tree )

    code, out = _run( tree )

    assert code == mod.EXIT_STALE, out
    assert "STALE" in out
    assert shipped in out, "the report must name the shipped hash it compared against"
    assert "Run: bash src/scripts/build-probe.sh" in out, "a STALE line must name the exact driver that rebuilds it"


@needs_esbuild
def test_the_stale_arm_perturbs_something_that_is_actually_emitted( tmp_path ):
    """
    Guards the guard. The first negative control appended an unused export, esbuild tree-shook
    it, and the pair came back identical — a no-op break reading as a pass. This asserts the
    mutation really does reach the bytes, so the arm above cannot silently stop discriminating.
    """
    tree = _make_tree( tmp_path )
    _build( tree )
    _mutate_emitted_string( tree )

    rebuilt = mod.check_bundle(
        tree, tree / "src" / "scripts" / "build-probe.sh", str( ESBUILD )
    )
    built_path = tree / "src" / "lupin_app" / "static" / "dist" / "probe" / "boot.js"

    subprocess.run( [ "bash", str( tree / "src" / "scripts" / "build-probe.sh" ) ],
                    capture_output=True, text=True, check=False )

    assert b"probe-MUTATED-class" in built_path.read_bytes(), \
        "the perturbation never reached the emitted bytes — this arm cannot fail"
    assert rebuilt[ "status" ] == mod.STALE


@needs_esbuild
def test_a_comment_only_change_is_still_fresh( tmp_path ):
    """
    🔴 THE ARM THAT SETTLED THE DESIGN. A comment-only edit is exactly what the two rejected
    instruments called STALE and what the delivered bytes call unchanged. If someone replaces
    this check with an mtime or a source-text comparison, this test goes red.
    """
    tree = _make_tree( tmp_path )
    _build( tree )

    path = _source( tree, "label.ts" )
    path.write_text( "// a comment that minification strips\n" + path.read_text( encoding="utf-8" ),
                     encoding="utf-8" )
    os.utime( path, ( 0, 0 ) )   # and an mtime moved BACKWARDS, to pin that mtime is not consulted

    code, out = _run( tree )

    assert code == mod.EXIT_FRESH, out
    assert "FRESH" in out


# ── refusal arms: a question it cannot answer is never a clean zero ──────────────

@needs_esbuild
def test_a_missing_manifest_refuses_rather_than_reporting_fresh( tmp_path ):
    """
    A tree that has never been built has nothing to compare against. That is not FRESH.

    The fixture tree is not a git repo, so `consumers_of` cannot be asked who references the
    output — and the script must REFUSE rather than assume nobody does. That is the
    conservative branch, and this pins it.
    """
    tree = _make_tree( tmp_path )

    code, out = _run( tree )

    assert code == mod.EXIT_REFUSED, out
    assert mod.REFUSED in out
    assert "FRESH" not in out
    assert "never been built" in out


# ── NOT-BUILT: the fourth state, and why it is not a refusal ─────────────────────

def test_a_never_built_bundle_nothing_loads_is_not_built_not_refused( tmp_path, monkeypatch ):
    """
    🔴 THE CORRECTION mr radio ASKED FOR. The first cut called an unbuilt bundle REFUSED, which
    made exit 0 UNREACHABLE in the main checkout forever over a bundle nobody ships — the same
    unclearable false alarm that got the mtime instrument rejected.

    Measured over all 5,067 tracked files: `dist/diagnostic` is named only by its own driver, a
    tsconfig outDir and one R&D doc, and is LOADED by nothing. So absence-with-no-consumers is
    informational, not a refusal.
    """
    tree = _make_tree( tmp_path )
    monkeypatch.setattr( mod, "consumers_of", lambda root, outdir: [] )

    result = mod.check_bundle( tree, tree / "src" / "scripts" / "build-probe.sh", str( ESBUILD ) )

    assert result[ "status" ] == mod.NOT_BUILT
    assert "dormant driver" in result[ "reason" ]


def test_a_never_built_bundle_something_loads_is_a_live_404_and_refuses( tmp_path, monkeypatch ):
    """
    The discriminating other half. Same absence, one variable — a consumer exists. Without this
    arm the state above would just be a way of going quiet, and a genuinely 404ing page would
    pass unnoticed.
    """
    tree = _make_tree( tmp_path )
    monkeypatch.setattr( mod, "consumers_of",
                         lambda root, outdir: [ "src/lupin_app/static/html/probe.html" ] )

    result = mod.check_bundle( tree, tree / "src" / "scripts" / "build-probe.sh", str( ESBUILD ) )

    assert result[ "status" ] == mod.REFUSED
    assert "live 404" in result[ "reason" ]
    assert "probe.html" in result[ "reason" ]


def test_an_all_not_built_tree_still_refuses_because_nothing_was_measured( tmp_path, monkeypatch ):
    """
    NOT-BUILT must not become a way to earn a green by measuring nothing. A tree where every
    bundle is unbuilt has answered no question at all — § A CLEAN EXIT IS NOT EVIDENCE THE WORK
    HAPPENED.
    """
    monkeypatch.setattr( mod, "discover_bundles", lambda root: [ "driver" ] )
    monkeypatch.setattr( mod, "discover_harness_bundles", lambda root: [] )   # main must not read the real harness driver
    monkeypatch.setattr( mod, "check_bundle",
                         lambda root, script, esbuild: { "name": "probe", "status": mod.NOT_BUILT,
                                                         "reason": "dormant", "shipped_hash": None,
                                                         "rebuilt_hash": None, "sources": None } )
    monkeypatch.setattr( mod, "current_sha", lambda root: "deadbeef" )

    assert mod.main( [] ) == mod.EXIT_REFUSED


def test_consumers_of_counts_loaders_and_ignores_mere_mentions():
    """
    § A HIT IS NOT A USE, on the real repo. `dist/diagnostic` is MENTIONED by its driver, a
    tsconfig and an R&D doc — none of which loads it — so the consumer list must be empty while
    a plain grep for the same string is not.
    """
    mentions = subprocess.run(
        [ "git", "grep", "-l", "--", "src/lupin_app/static/dist/diagnostic" ],
        cwd=REPO_ROOT, capture_output=True, text=True, check=False
    ).stdout.split()

    loaders = mod.consumers_of( REPO_ROOT, "src/lupin_app/static/dist/diagnostic" )

    assert mentions, "positive control: the string must appear somewhere, or this proves nothing"
    assert loaders == [], f"expected no loaders, got {loaders}"
    assert len( mentions ) > len( loaders ), "a mention count equal to the loader count means no filtering happened"


def test_consumers_of_still_finds_a_REAL_loader():
    """
    🔴 THE CONTROL THE ASSERTION ABOVE CANNOT DO WITHOUT, and its absence let two defects ship.

    `consumers_of( diagnostic ) == []` is satisfied by a correct answer AND by a filter that
    returns nothing for everything. Only a bundle that IS loaded can tell those apart, and the
    multiplexer is loaded by two real pages.

    WHAT THIS WOULD HAVE CAUGHT, both measured at 5a9b9096:
    · the SEARCH KEY was the repo path (`src/lupin_app/static/dist/multiplexer`) while a page
      loads the URL path (`/static/dist/multiplexer`). Different strings, different populations
      — 8 tracked files against 20 — and the function had therefore never found a loader in its
      life. It returned the Dockerfile and some tests, every one a mention.
    · the DENY LIST did not exclude `src/tests/`, so this very file became a "consumer" the
      moment it was committed. `git grep` cannot see an untracked file, so the check passed
      while the file was new and went red the instant it was tracked.
    """
    loaders = mod.consumers_of( REPO_ROOT, "src/lupin_app/static/dist/multiplexer" )

    assert loaders is not None, "git could not answer — this arm proves nothing without a list"
    assert "src/lupin_app/static/html/multiplexer.html" in loaders, (
        f"the page that loads the multiplexer is missing from {loaders} — the search key is "
        f"probably the repo path again, which no loader ever writes"
    )
    assert all( not p.startswith( ( "src/tests/", "src/scripts/", "docker/" ) ) for p in loaders ), (
        f"a mention was counted as a loader: {loaders}"
    )


def test_consumers_of_refuses_rather_than_assuming_zero_when_git_cannot_answer( tmp_path ):
    """
    A non-git directory must yield None, not []. Returning an empty list there would turn 'I
    could not ask' into 'nobody references it' — an empty result wearing a measured face.
    """
    assert mod.consumers_of( tmp_path, "some/outdir" ) is None


def test_a_missing_esbuild_refuses_rather_than_reporting_fresh( tmp_path ):
    """No bundler, no answer. Mr. Radio's requirement, and it must not degrade to a pass."""
    tree = _make_tree( tmp_path )

    result = mod.check_bundle( tree, tree / "src" / "scripts" / "build-probe.sh", None )

    assert result[ "status" ] == mod.REFUSED
    assert "esbuild" in result[ "reason" ]


def test_an_unparseable_build_script_refuses( tmp_path ):
    """A driver this script cannot reproduce is a refusal, never an assumption about its flags."""
    tree   = _make_tree( tmp_path )
    script = tree / "src" / "scripts" / "build-probe.sh"
    script.write_text( "#!/usr/bin/env bash\necho nothing useful here\n", encoding="utf-8" )

    result = mod.check_bundle( tree, script, str( ESBUILD ) )

    assert result[ "status" ] == mod.REFUSED
    assert "unparseable" in result[ "reason" ]


@needs_esbuild
def test_a_build_that_fails_refuses_rather_than_reporting_stale( tmp_path ):
    """
    A broken build produces no bytes to hash. Calling that STALE would send someone to run
    `npm run build`, which would fail the same way — the report must say it could not answer.
    """
    tree = _make_tree( tmp_path )
    _build( tree )
    _source( tree, "label.ts" ).write_text( "this is not valid typescript ((( \n", encoding="utf-8" )

    result = mod.check_bundle(
        tree, tree / "src" / "scripts" / "build-probe.sh", str( ESBUILD )
    )

    assert result[ "status" ] == mod.REFUSED
    assert "dry-run build failed" in result[ "reason" ]


@needs_esbuild
def test_a_missing_entry_refuses( tmp_path ):
    """An entry that is gone is a refusal, not a verdict about bytes."""
    tree = _make_tree( tmp_path )
    _build( tree )
    _source( tree, "boot.ts" ).unlink()

    result = mod.check_bundle(
        tree, tree / "src" / "scripts" / "build-probe.sh", str( ESBUILD )
    )

    assert result[ "status" ] == mod.REFUSED
    assert "entry not found" in result[ "reason" ]


# ── the report has to carry its own scope, or a green gets over-read ─────────────

@needs_esbuild
def test_the_report_states_the_limit_a_green_does_not_cover( tmp_path ):
    """
    A FRESH is silent about unmerged and unwired work, permanently. That limit is unfixable by
    instrument choice, so it lives in the output text — and a reader who never sees it will
    over-read the green. This asserts the sentence is actually printed.
    """
    tree = _make_tree( tmp_path )
    _build( tree )

    code, out = _run( tree )

    assert code == mod.EXIT_FRESH, out
    assert "unmerged" in out
    assert "not yet imported" in out


@needs_esbuild
def test_the_report_names_the_source_count_and_both_hashes( tmp_path ):
    """Mr. Radio's requirement. A bare verdict is the easiest thing in a log to wave at."""
    tree    = _make_tree( tmp_path )
    shipped = _build( tree )

    code, out = _run( tree )
    header    = [ line for line in out.splitlines() if line.strip().startswith( "probe" ) ]

    assert code == mod.EXIT_FRESH, out
    assert header, f"no report row for the probe bundle:\n{out}"
    assert shipped in header[ 0 ], "the shipped hash must appear on the row"
    assert " 2 " in header[ 0 ], f"the source count (2) must appear on the row: {header[ 0 ]}"


def test_the_root_is_derived_from_the_script_not_from_lupin_root( tmp_path, monkeypatch ):
    """
    $LUPIN_ROOT IS NOT CONSULTED — the wrong-tree family's remedy. A script shipped inside the
    tree it inspects can only be disagreed with by the environment, never informed by it.
    """
    tree = _make_tree( tmp_path )
    monkeypatch.setenv( "LUPIN_ROOT", "/nonexistent/decoy" )

    completed = subprocess.run(
        [ sys.executable, str( tree / "src" / "scripts" / "check_bundle_freshness.py" ) ],
        capture_output=True, text=True, check=False
    )

    assert str( tree ) in completed.stdout, \
        "the script reported on a tree other than the one it lives in"
    assert "/nonexistent/decoy" not in completed.stdout


# ── parsing the real build drivers, not a fixture of them ────────────────────────

def test_the_production_flags_are_read_from_the_real_build_script():
    """
    The flags must come from build-multiplexer.sh, not from this checker. If the build changes
    its flags and the checker keeps its own copy, the comparison silently becomes meaningless.
    """
    spec = mod.parse_build_script( REPO_ROOT / "src" / "scripts" / "build-multiplexer.sh" )

    assert spec[ "entry"        ] == "src/lupin_app/static/js/multiplexer/boot.ts"
    assert spec[ "outdir"       ] == "src/lupin_app/static/dist/multiplexer"
    assert spec[ "out_basename" ] == "boot.js"
    assert "--minify"     in spec[ "flags" ], "the production build minifies; a non-minified compare is a false STALE"
    assert "--keep-names" in spec[ "flags" ]
    assert not any( f.startswith( "--outfile"   ) for f in spec[ "flags" ] )
    assert not any( f.startswith( "--log-level" ) for f in spec[ "flags" ] )


def test_the_watch_branch_is_not_mistaken_for_the_production_build():
    """
    build-multiplexer.sh has TWO esbuild invocations. The `--watch` one omits --minify and
    --keep-names, so reproducing it would compare against a bundle nobody ships — a false
    STALE on every run. This pins that the production block is the one selected.
    """
    text = ( REPO_ROOT / "src" / "scripts" / "build-multiplexer.sh" ).read_text( encoding="utf-8" )
    assert text.count( '"$ESBUILD" \\' ) >= 2, \
        "fixture assumption gone: the build script no longer has both a watch and a production block"

    spec = mod.parse_build_script( REPO_ROOT / "src" / "scripts" / "build-multiplexer.sh" )

    assert "--watch" not in spec[ "flags" ]
    assert "--watch=forever" not in spec[ "flags" ]
    assert "--minify" in spec[ "flags" ]


def test_discovery_skips_a_driver_that_emits_no_manifest():
    """
    build-parity-harness.sh writes no manifest, so there is no recorded hash to compare against.
    Including it would mean inventing a baseline — a check that cannot fail.
    """
    found = { path.name for path in mod.discover_bundles( REPO_ROOT ) }

    assert "build-parity-harness.sh" not in found
    assert "build-multiplexer.sh" in found, "positive control: a real manifest-emitting driver is found"


def test_short_sha_matches_the_build_scripts_own_convention():
    """build-multiplexer.sh computes substr( sha256, 1, 12 ). A different width breaks every compare."""
    assert mod.short_sha( b"" ) == \
        "e3b0c44298fc", "sha256 of empty input, first 12 — the build script's convention"
    assert len( mod.short_sha( b"anything" ) ) == mod.HASH_LENGTH == 12


# ── in-process edges (row e1a36bb4, coverage to 100%) ────────────────────────────
# The cases above reach main() through a subprocess, which coverage never sees. These call the
# same entry point in-process against the fixture tree by repointing PROJECT_ROOT.

def _write_driver( path, body ):
    path.write_text( "#!/usr/bin/env bash\n" + body, encoding="utf-8" )
    return path


_HEAD = 'ENTRY="e.ts"\nOUTDIR="out/dir"\nOUTFILE="$OUTDIR/b.js"\n'


def test_a_driver_with_no_outfile_is_a_build_script_error( tmp_path ):
    script = _write_driver( tmp_path / "build-x.sh", 'ENTRY="e.ts"\nOUTDIR="out/dir"\n' )
    with pytest.raises( mod.BuildScriptError, match="OUTFILE" ):
        mod.parse_build_script( script )


def test_a_driver_with_no_production_esbuild_line_is_a_build_script_error( tmp_path ):
    script = _write_driver( tmp_path / "build-x.sh", _HEAD + 'exec "$ESBUILD" \\\n  --watch\n' )
    with pytest.raises( mod.BuildScriptError, match="no production" ):
        mod.parse_build_script( script )


def test_a_production_block_with_no_flags_is_a_build_script_error( tmp_path ):
    script = _write_driver( tmp_path / "build-x.sh", _HEAD + '"$ESBUILD" \\\n  --outfile="$OUTFILE" \\\n  --log-level=warning\n' )
    with pytest.raises( mod.BuildScriptError, match="carried no flags" ):
        mod.parse_build_script( script )


def test_a_flag_block_that_runs_to_end_of_file_still_returns_its_flags( tmp_path ):
    # no blank line and no unescaped last line: the loop is exhausted, not broken out of
    script = _write_driver( tmp_path / "build-x.sh", _HEAD + '"$ESBUILD" \\\n  --bundle \\\n  --minify \\\n' )
    spec = mod.parse_build_script( script )
    assert spec[ "flags" ] == [ "--bundle", "--minify" ]
    assert spec[ "out_basename" ] == "b.js"


def test_a_flag_block_ends_at_the_first_line_without_a_continuation( tmp_path ):
    # `--after` follows the unescaped `--minify`, so it is NOT part of the block
    script = _write_driver( tmp_path / "build-x.sh", _HEAD + '"$ESBUILD" \\\n  --bundle \\\n  --minify\n  --after\n' )
    assert mod.parse_build_script( script )[ "flags" ] == [ "--bundle", "--minify" ]


def test_a_never_built_bundle_git_cannot_answer_about_refuses( tmp_path, monkeypatch ):
    tree = _make_tree( tmp_path )
    monkeypatch.setattr( mod, "consumers_of", lambda root, outdir: None )
    result = mod.check_bundle( tree, tree / "src" / "scripts" / "build-probe.sh", str( ESBUILD ) )
    assert result[ "status" ] == mod.REFUSED
    assert "git could not be asked" in result[ "reason" ]


@pytest.mark.parametrize( "manifest_text", [ "{ not json", '{"boot.js": "x"}' ], ids=[ "bad-json", "no-hash-key" ] )
def test_a_manifest_without_a_readable_hash_refuses( tmp_path, manifest_text ):
    tree = _make_tree( tmp_path )
    outdir = tree / "src" / "lupin_app" / "static" / "dist" / "probe"
    outdir.mkdir( parents=True )
    ( outdir / "manifest.json" ).write_text( manifest_text, encoding="utf-8" )
    result = mod.check_bundle( tree, tree / "src" / "scripts" / "build-probe.sh", str( ESBUILD ) )
    assert result[ "status" ] == mod.REFUSED
    assert "carries no readable 'hash'" in result[ "reason" ]


@needs_esbuild
def test_a_rebuild_with_no_metafile_is_judged_with_an_unknown_source_count( tmp_path, monkeypatch ):
    """Without esbuild's metafile the verdict stands and the source count stays None."""
    tree = _make_tree( tmp_path )
    _build( tree )
    real_isfile = os.path.isfile
    monkeypatch.setattr( mod.os.path, "isfile", lambda p: False if str( p ).endswith( "meta.json" ) else real_isfile( p ) )
    result = mod.check_bundle( tree, tree / "src" / "scripts" / "build-probe.sh", str( ESBUILD ) )
    assert result[ "status" ] == mod.FRESH
    assert result[ "sources" ] is None


def test_current_sha_reports_the_short_sha_in_a_repo_and_unknown_outside_one( tmp_path ):
    assert mod.current_sha( REPO_ROOT ) not in ( "unknown", "" )
    assert mod.current_sha( tmp_path ) == "unknown"


def test_format_report_prints_a_question_mark_for_an_unknown_source_count():
    row = { "name": "probe", "status": mod.FRESH, "sources": None, "shipped_hash": "aaa", "rebuilt_hash": "aaa", "reason": None }
    lines = mod.format_report( "/t", [ row ], "abc123" )
    assert any( l.strip().startswith( "probe" ) and " ? " in l for l in lines )


def test_format_report_tells_the_reader_what_to_run_when_stale():
    row = { "name": "probe", "status": mod.STALE, "sources": 3, "shipped_hash": "aaa", "rebuilt_hash": "bbb", "reason": None }
    lines = mod.format_report( "/t", [ row ], "abc123" )
    assert any( "a rebuild WOULD change the delivered bytes. Run: bash src/scripts/build-probe.sh" in l for l in lines )
    assert any( "SCOPE" in l for l in lines )


def test_format_report_omits_the_scope_note_when_nothing_was_judged():
    row = { "name": "probe", "status": mod.NOT_BUILT, "sources": None, "shipped_hash": None, "rebuilt_hash": None, "reason": "dormant" }
    lines = mod.format_report( "/t", [ row ], "abc123" )
    assert not any( "SCOPE" in l for l in lines )
    assert any( "dormant" in l for l in lines )


def test_main_refuses_when_the_tree_has_no_manifest_emitting_driver( tmp_path, monkeypatch, capsys ):
    ( tmp_path / "src" / "scripts" ).mkdir( parents=True )
    monkeypatch.setattr( mod, "PROJECT_ROOT", tmp_path )
    assert mod.main( [] ) == mod.EXIT_REFUSED
    assert "no build-*.sh driver emits a manifest.json" in capsys.readouterr().err


@needs_esbuild
def test_main_in_process_fresh_stale_and_quiet( tmp_path, monkeypatch, capsys ):
    tree = _make_tree( tmp_path )
    _build( tree )
    monkeypatch.setattr( mod, "PROJECT_ROOT", tree )

    assert mod.main( [] ) == mod.EXIT_FRESH
    loud = capsys.readouterr().out
    assert any( not l.strip() for l in loud.splitlines() ), "the normal report carries blank spacer lines"

    assert mod.main( [ "--quiet" ] ) == mod.EXIT_FRESH
    quiet = capsys.readouterr().out
    assert not any( not l.strip() for l in quiet.splitlines() ), "--quiet drops every blank line"

    _mutate_emitted_string( tree )
    assert mod.main( [] ) == mod.EXIT_STALE
    assert "STALE" in capsys.readouterr().out


def test_main_in_process_refuses_when_a_bundle_is_refused_and_when_nothing_was_built( tmp_path, monkeypatch, capsys ):
    tree = _make_tree( tmp_path )
    monkeypatch.setattr( mod, "PROJECT_ROOT", tree )
    monkeypatch.setattr( mod, "consumers_of", lambda root, outdir: [ "page.html" ] )
    assert mod.main( [] ) == mod.EXIT_REFUSED                  # never built, something loads it

    monkeypatch.setattr( mod, "consumers_of", lambda root, outdir: [] )
    assert mod.main( [] ) == mod.EXIT_REFUSED                  # never built, nobody loads it: nothing measured
    assert "no bundle was built, so nothing was measured" in capsys.readouterr().err


def _row( status ):
    return { "name": status, "status": status, "sources": None, "shipped_hash": "aaa", "rebuilt_hash": "bbb", "reason": "" }


@pytest.mark.parametrize( "statuses, expected", [
    ( [ "REFUSED", "STALE" ],            "EXIT_STALE"   ),     # order must not matter
    ( [ "STALE", "REFUSED" ],            "EXIT_STALE"   ),
    ( [ "FRESH", "REFUSED", "STALE" ],   "EXIT_STALE"   ),
    ( [ "FRESH", "REFUSED" ],            "EXIT_REFUSED" ),     # refused with no stale bundle still refuses
] )
def test_a_stale_bundle_is_never_hidden_by_one_that_could_not_be_checked( statuses, expected, tmp_path, monkeypatch, capsys ):
    rows = [ _row( status ) for status in statuses ]
    monkeypatch.setattr( mod, "PROJECT_ROOT", tmp_path )
    monkeypatch.setattr( mod, "discover_bundles", lambda root: [ f"build-{i}.sh" for i in range( len( rows ) ) ] )
    monkeypatch.setattr( mod, "discover_harness_bundles", lambda root: [] )   # main must not read the real harness driver
    queue = iter( rows )
    monkeypatch.setattr( mod, "check_bundle", lambda root, script, esbuild: next( queue ) )
    monkeypatch.setattr( mod, "current_sha", lambda root: "abc123" )
    assert mod.main( [] ) == getattr( mod, expected )


def test_a_crash_exits_three_with_a_traceback_and_never_reads_as_stale( tmp_path, monkeypatch, capsys ):
    monkeypatch.setattr( mod, "PROJECT_ROOT", tmp_path )
    def boom( root ): raise RuntimeError( "scanner exploded" )
    monkeypatch.setattr( mod, "discover_bundles", boom )
    monkeypatch.setattr( mod, "discover_harness_bundles", lambda root: [] )   # main must not read the real harness driver
    code = mod.main( [] )
    err  = capsys.readouterr().err
    assert code == mod.EXIT_CRASHED == 3 and code not in ( mod.EXIT_STALE, mod.EXIT_REFUSED, mod.EXIT_FRESH )
    assert "RuntimeError: scanner exploded" in err and "not a STALE verdict" in err


def test_remedy_names_the_exact_driver_and_whether_npm_run_build_runs_it( tmp_path ):
    ( tmp_path / "package.json" ).write_text( json.dumps( { "scripts": { "build": "bash src/scripts/build-a.sh && bash src/scripts/build-b.sh" } } ), encoding="utf-8" )
    assert mod.remedy( tmp_path, "a" ) == "Run: npm run build (or bash src/scripts/build-a.sh)"
    assert mod.remedy( tmp_path, "nav" ) == "Run: bash src/scripts/build-nav.sh (`npm run build` does not build it)"
    assert mod.remedy( str( tmp_path / "missing" ), "nav" ) == "Run: bash src/scripts/build-nav.sh"
    ( tmp_path / "package.json" ).write_text( "{not json", encoding="utf-8" )
    assert mod.remedy( tmp_path, "nav" ) == "Run: bash src/scripts/build-nav.sh"
    ( tmp_path / "package.json" ).write_text( "{}", encoding="utf-8" )
    assert mod.remedy( tmp_path, "nav" ) == "Run: bash src/scripts/build-nav.sh"


def test_every_stale_remedy_in_this_repo_is_honest_about_npm_run_build():
    """Pin the real drivers and whether the build script runs each one."""
    drivers = sorted( p.name for p in mod.discover_bundles( REPO_ROOT ) )
    assert drivers == [ "build-console.sh", "build-diagnostic.sh", "build-doc-podcast.sh", "build-explainer-preview.sh", "build-multiplexer.sh", "build-nav.sh" ]
    for driver in drivers:
        name = driver[ len( "build-" ):-len( ".sh" ) ]
        runs = driver in json.loads( ( REPO_ROOT / "package.json" ).read_text( encoding="utf-8" ) )[ "scripts" ][ "build" ]
        assert ( "npm run build (or" in mod.remedy( REPO_ROOT, name ) ) == runs, name
    assert "does not build it" in mod.remedy( REPO_ROOT, "nav" ), "nav is dormant: nothing loads dist/nav, so the build omits it"


# ── DORMANT: built, drifted, and loaded by nothing ───────────────────────────────

def _drifted_tree( tmp_path ):
    """Ensures: returns a tree whose built probe bundle no longer matches a rebuild."""
    tree = _make_tree( tmp_path )
    _build( tree )
    _mutate_emitted_string( tree )
    return tree


@needs_esbuild
def test_a_drifted_bundle_that_no_page_loads_is_dormant_and_exits_clean( tmp_path, monkeypatch, capsys ):
    tree = _drifted_tree( tmp_path )
    monkeypatch.setattr( mod, "consumers_of", lambda root, outdir: [] )
    result = mod.check_bundle( tree, tree / "src" / "scripts" / "build-probe.sh", str( ESBUILD ) )
    assert result[ "status" ] == mod.DORMANT and result[ "shipped_hash" ] != result[ "rebuilt_hash" ]
    assert "no tracked file loads it" in result[ "reason" ]
    other = { "name": "live", "status": mod.FRESH, "sources": 1, "shipped_hash": "a", "rebuilt_hash": "a", "reason": None }
    monkeypatch.setattr( mod, "discover_bundles", lambda root: [ "one", "two" ] )
    monkeypatch.setattr( mod, "discover_harness_bundles", lambda root: [] )   # main must not read the real harness driver
    monkeypatch.setattr( mod, "check_bundle", lambda root, script, esbuild: result if script == "one" else other )
    monkeypatch.setattr( mod, "current_sha", lambda root: "deadbeef" )
    assert mod.main( [] ) == mod.EXIT_FRESH
    out = capsys.readouterr().out
    assert "DORMANT" in out and "a rebuild WOULD change" not in out, "no rebuild remedy is printed for a bundle nothing serves"


@needs_esbuild
@pytest.mark.parametrize( "loaders", [ [ "src/lupin_app/static/html/probe.html" ], None ], ids=[ "a page loads it", "git cannot say" ] )
def test_a_drifted_bundle_stays_stale_when_a_page_loads_it_or_git_cannot_say( tmp_path, monkeypatch, loaders ):
    tree = _drifted_tree( tmp_path )
    monkeypatch.setattr( mod, "consumers_of", lambda root, outdir: loaders )
    assert mod.check_bundle( tree, tree / "src" / "scripts" / "build-probe.sh", str( ESBUILD ) )[ "status" ] == mod.STALE


@needs_esbuild
def test_a_matching_bundle_never_asks_who_loads_it( tmp_path, monkeypatch ):
    tree = _make_tree( tmp_path )
    _build( tree )
    monkeypatch.setattr( mod, "consumers_of", lambda root, outdir: pytest.fail( "a fresh bundle needs no consumer search" ) )
    assert mod.check_bundle( tree, tree / "src" / "scripts" / "build-probe.sh", str( ESBUILD ) )[ "status" ] == mod.FRESH


def test_an_all_dormant_tree_still_refuses_because_nothing_was_judged_fresh( monkeypatch ):
    row = { "name": "probe", "status": mod.DORMANT, "sources": 2, "shipped_hash": "a", "rebuilt_hash": "b", "reason": "dormant: nothing loads it" }
    monkeypatch.setattr( mod, "discover_bundles", lambda root: [ "driver" ] )
    monkeypatch.setattr( mod, "discover_harness_bundles", lambda root: [] )   # main must not read the real harness driver
    monkeypatch.setattr( mod, "check_bundle", lambda root, script, esbuild: row )
    monkeypatch.setattr( mod, "current_sha", lambda root: "deadbeef" )
    assert mod.main( [] ) == mod.EXIT_REFUSED


def test_format_report_shows_a_dormant_row_with_its_reason_and_no_rebuild_remedy():
    row = { "name": "probe", "status": mod.DORMANT, "sources": None, "shipped_hash": "a", "rebuilt_hash": "b", "reason": "nothing loads it" }
    lines = mod.format_report( "/t", [ row ], "abc123" )
    assert any( "DORMANT" in l for l in lines ) and any( "nothing loads it" in l for l in lines )
    assert not any( "WOULD change" in l for l in lines )


# ── harness bundles: a driver that writes no manifest (row 2da35ac6) ─────────────
#
# `build-parity-harness.sh` writes parity-harness.js and accordion-harness.js and no manifest.json, so the manifest
# loop never saw them: a stale parity-harness.js passed the freshness check that the LUPIN_TEST_BASE_URL tests rely on.
# The fixture driver below has the same shape as the real one: two entry/outfile pairs, and a plain unminified build.

HARNESS_SCRIPT = '''#!/usr/bin/env bash
set -euo pipefail
SCRIPT_DIR="$( cd "$( dirname "${BASH_SOURCE[0]}" )" && pwd )"
PROJECT_ROOT="$( cd "$SCRIPT_DIR/../.." && pwd )"
cd "$PROJECT_ROOT"

ENTRY="src/lupin_app/static/js/probe/boot.ts"
SECOND_ENTRY="src/lupin_app/static/js/probe/second.ts"
OUTDIR="src/lupin_app/static/dist/probe"
OUTFILE="$OUTDIR/parity-harness.js"
SECOND_OUTFILE="$OUTDIR/accordion-harness.js"

ESBUILD="$PROJECT_ROOT/node_modules/.bin/esbuild"

build_one() {
  "$ESBUILD" \\
    "$1" \\
    --bundle \\
    --format=esm \\
    --target=es2022 \\
    --platform=browser \\
    --sourcemap \\
    --outfile="$2" \\
    --log-level=warning
}

build_one "$ENTRY"        "$OUTFILE"
build_one "$SECOND_ENTRY" "$SECOND_OUTFILE"
'''

SECOND_TS = '''export const second = "second-emitted-string";
document.title = second;
'''


def _make_harness_tree( tmp_path ):
    """A fixture tree whose only driver writes no manifest."""
    tree = _make_tree( tmp_path )
    ( tree / "src" / "scripts" / "build-probe.sh" ).unlink()
    ( tree / "src" / "scripts" / "build-probe-harness.sh" ).write_text( HARNESS_SCRIPT, encoding="utf-8" )
    ( _source( tree, "second.ts" ) ).write_text( SECOND_TS, encoding="utf-8" )
    return tree


def _build_harness( tree ):
    """Run the fixture harness driver so the shipped files exist."""
    ( tree / "src" / "lupin_app" / "static" / "dist" / "probe" ).mkdir( parents=True, exist_ok=True )
    completed = subprocess.run( [ "bash", str( tree / "src" / "scripts" / "build-probe-harness.sh" ) ],
                                capture_output=True, text=True, check=False )
    assert completed.returncode == 0, f"fixture harness build failed: {completed.stderr}"


def _shipped( tree, name ):
    return tree / "src" / "lupin_app" / "static" / "dist" / "probe" / name


@needs_esbuild
def test_a_fresh_parity_harness_is_reported_fresh_and_both_files_are_judged( tmp_path ):
    """A fresh harness bundle is fresh, and both outputs are judged.

    This is the positive half. The count shows that neither output is skipped.
    """
    tree = _make_harness_tree( tmp_path )
    _build_harness( tree )

    code, out = _run( tree )

    assert code == mod.EXIT_FRESH, out
    assert "parity-harness" in out and "accordion-harness" in out
    assert out.count( "FRESH" ) >= 2 and "STALE" not in out


@needs_esbuild
def test_a_stale_parity_harness_js_is_refused( tmp_path ):
    """A stale parity-harness.js is refused.

    A source change reaches parity-harness.js and the shipped file stays behind.
    Before the fix this tree answered exit 2, because no driver wrote a manifest.
    """
    tree = _make_harness_tree( tmp_path )
    _build_harness( tree )
    _mutate_emitted_string( tree )

    code, out = _run( tree )

    assert code == mod.EXIT_STALE, out
    assert "parity-harness" in out
    assert "Run: bash src/scripts/build-probe-harness.sh" in out, "the remedy names the harness driver, not build-parity-harness-less"


@needs_esbuild
def test_the_second_harness_bundle_alone_going_stale_is_refused( tmp_path ):
    """A stale second bundle alone is refused.

    A stale accordion-harness.js beside a fresh parity-harness.js is still stale, and only it is named.
    """
    tree = _make_harness_tree( tmp_path )
    _build_harness( tree )
    second = _source( tree, "second.ts" )
    second.write_text( second.read_text( encoding="utf-8" ).replace( "second-emitted-string", "second-MUTATED-string" ), encoding="utf-8" )

    results = { r[ "name" ]: r for r in ( mod.check_harness_bundle( tree, b, str( ESBUILD ) ) for b in mod.discover_harness_bundles( tree ) ) }

    assert results[ "parity-harness" ][ "status" ] == mod.FRESH
    assert results[ "accordion-harness" ][ "status" ] == mod.STALE


@needs_esbuild
def test_the_harness_stale_arm_perturbs_something_that_is_actually_emitted( tmp_path ):
    """The stale arm changes something that is really emitted.

    The mutation reaches the rebuilt bytes, so the arm above cannot pass by tree-shaking.
    """
    tree = _make_harness_tree( tmp_path )
    _build_harness( tree )
    _mutate_emitted_string( tree )
    shipped_before = _shipped( tree, "parity-harness.js" ).read_bytes()
    _build_harness( tree )

    assert b"probe-MUTATED-class" in _shipped( tree, "parity-harness.js" ).read_bytes()
    assert b"probe-MUTATED-class" not in shipped_before


@needs_esbuild
def test_a_harness_bundle_with_a_comment_only_change_is_fresh( tmp_path ):
    """A comment-only change leaves a harness bundle fresh.

    The delivered bytes did not move, as for a manifest bundle. No timestamp is consulted.
    """
    tree = _make_harness_tree( tmp_path )
    _build_harness( tree )
    path = _source( tree, "label.ts" )
    path.write_text( "// a comment\n" + path.read_text( encoding="utf-8" ), encoding="utf-8" )
    os.utime( path, ( 0, 0 ) )

    assert mod.check_harness_bundle( tree, mod.discover_harness_bundles( tree )[ 0 ], str( ESBUILD ) )[ "status" ] == mod.FRESH


@needs_esbuild
def test_a_drifted_harness_bundle_nothing_loads_is_dormant_not_stale( tmp_path, monkeypatch ):
    """A drifted harness bundle that nothing loads is dormant, not stale.

    Nobody serves the old bytes, so it does not block, as for a manifest bundle.
    """
    tree = _make_harness_tree( tmp_path )
    _build_harness( tree )
    _mutate_emitted_string( tree )
    monkeypatch.setattr( mod, "consumers_of", lambda root, outdir: [] )

    result = mod.check_harness_bundle( tree, mod.discover_harness_bundles( tree )[ 0 ], str( ESBUILD ) )

    assert result[ "status" ] == mod.DORMANT
    assert "no tracked file loads it" in result[ "reason" ]


def test_a_never_built_harness_bundle_is_a_live_404_nothing_loads_is_not_built_and_git_silence_refuses( tmp_path, monkeypatch ):
    """A never-built harness bundle has three answers, one variable each.

    A loader exists, nobody loads it, or git cannot say.
    """
    tree   = _make_harness_tree( tmp_path )
    bundle = mod.discover_harness_bundles( tree )[ 0 ]

    monkeypatch.setattr( mod, "consumers_of", lambda root, outdir: [ "src/lupin_app/static/html/parity-harness.html" ] )
    loaded = mod.check_harness_bundle( tree, bundle, str( ESBUILD ) )
    monkeypatch.setattr( mod, "consumers_of", lambda root, outdir: [] )
    quiet  = mod.check_harness_bundle( tree, bundle, str( ESBUILD ) )
    monkeypatch.setattr( mod, "consumers_of", lambda root, outdir: None )
    silent = mod.check_harness_bundle( tree, bundle, str( ESBUILD ) )

    assert ( loaded[ "status" ], "live 404" in loaded[ "reason" ], "parity-harness.html" in loaded[ "reason" ] ) == ( mod.REFUSED, True, True )
    assert quiet[ "status" ] == mod.NOT_BUILT and "dormant driver" in quiet[ "reason" ]
    assert silent[ "status" ] == mod.REFUSED and "git could not be asked" in silent[ "reason" ]


def test_harness_discovery_reads_both_pairs_and_skips_scripts_that_are_not_bundle_drivers( tmp_path ):
    """Discovery reads both pairs and skips what is not a bundle driver.

    The two outputs are named from the output-file lines.
    A script with no entry line is not a driver (build-local-venv.sh is one), and a manifest driver is left to the other loop.
    """
    tree = _make_harness_tree( tmp_path )
    ( tree / "src" / "scripts" / "build-not-a-bundle.sh" ).write_text( "#!/usr/bin/env bash\necho hi\n", encoding="utf-8" )
    ( tree / "src" / "scripts" / "build-probe.sh" ).write_text( BUILD_SCRIPT, encoding="utf-8" )

    found = mod.discover_harness_bundles( tree )

    assert [ b[ "name" ] for b in found ] == [ "parity-harness", "accordion-harness" ]
    assert [ b[ "outfile" ] for b in found ] == [ "src/lupin_app/static/dist/probe/parity-harness.js", "src/lupin_app/static/dist/probe/accordion-harness.js" ]
    assert all( b[ "driver" ] == "probe-harness" and b[ "error" ] is None and "--bundle" in b[ "flags" ] for b in found )


def test_a_harness_driver_that_cannot_be_read_is_refused_not_skipped( tmp_path ):
    """A harness driver that cannot be read is refused, not skipped.

    One case has an entry line and no output folder. The other has an entry with no output file.
    """
    tree = _make_harness_tree( tmp_path )
    broken = ( tree / "src" / "scripts" / "build-probe-harness.sh" )
    broken.write_text( 'ENTRY="src/lupin_app/static/js/probe/boot.ts"\n', encoding="utf-8" )
    unreadable = mod.discover_harness_bundles( tree )
    broken.write_text( HARNESS_SCRIPT.replace( 'SECOND_OUTFILE="$OUTDIR/accordion-harness.js"\n', "" ), encoding="utf-8" )
    half = mod.discover_harness_bundles( tree )

    assert len( unreadable ) == 1 and "unparseable build script" in unreadable[ 0 ][ "error" ]
    assert [ b[ "error" ] is None for b in half ] == [ True, False ] and "SECOND_OUTFILE" in half[ 1 ][ "error" ]
    assert half[ 1 ][ "name" ] == "second"
    assert [ mod.check_harness_bundle( tree, b, str( ESBUILD ) )[ "status" ] for b in half[ 1: ] ] == [ mod.REFUSED ]
    assert mod.check_harness_bundle( tree, unreadable[ 0 ], str( ESBUILD ) )[ "status" ] == mod.REFUSED


def test_a_harness_bundle_that_cannot_be_judged_is_refused( tmp_path ):
    """A harness bundle that cannot be judged is refused.

    No esbuild, a missing entry and a failing build each answer refused with a reason, never fresh.
    """
    tree   = _make_harness_tree( tmp_path )
    bundle = mod.discover_harness_bundles( tree )[ 0 ]
    no_esbuild = mod.check_harness_bundle( tree, bundle, None )

    _source( tree, "boot.ts" ).unlink()
    no_entry = mod.check_harness_bundle( tree, bundle, str( ESBUILD ) )

    _source( tree, "boot.ts" ).write_text( "import { nope } from './missing';\nnope();\n", encoding="utf-8" )
    _shipped( tree, "parity-harness.js" ).parent.mkdir( parents=True, exist_ok=True )
    _shipped( tree, "parity-harness.js" ).write_text( "shipped", encoding="utf-8" )
    failing = mod.check_harness_bundle( tree, bundle, str( ESBUILD ) )

    assert no_esbuild[ "status" ] == mod.REFUSED and "esbuild binary not found" in no_esbuild[ "reason" ]
    assert no_entry[ "status" ] == mod.REFUSED and "entry not found" in no_entry[ "reason" ]
    assert failing[ "status" ] == mod.REFUSED and "dry-run build failed" in failing[ "reason" ]


def test_remedy_names_the_driver_stem_when_it_differs_from_the_bundle_name( tmp_path ):
    """Remedy names the driver stem when it differs from the bundle name.

    The bundle accordion-harness is built by build-parity-harness.sh, so the line must name that driver.
    """
    ( tmp_path / "package.json" ).write_text( json.dumps( { "scripts": { "build": "bash src/scripts/build-parity-harness.sh" } } ), encoding="utf-8" )

    assert mod.remedy( tmp_path, "accordion-harness", "parity-harness" ) == "Run: npm run build (or bash src/scripts/build-parity-harness.sh)"
    assert mod.remedy( tmp_path, "accordion-harness" ) == "Run: bash src/scripts/build-accordion-harness.sh (`npm run build` does not build it)"


def test_stale_drivers_prints_only_each_stale_bundles_build_script_once( tmp_path, monkeypatch, capsys ):
    def row( name, status, script=None ):
        return { **_row( status ), "name": name, "script": f"build-{script or name}.sh" }
    bundles = { "build-a": row( "a", "FRESH" ), "build-nav": row( "nav", "STALE" ) }
    harnesses = [ row( "one-harness", "STALE", "parity-harness" ), row( "two-harness", "STALE", "parity-harness" ), row( "old", "DORMANT", "other" ) ]
    monkeypatch.setattr( mod, "PROJECT_ROOT", tmp_path )
    monkeypatch.setattr( mod, "discover_bundles", lambda root: list( bundles ) )
    monkeypatch.setattr( mod, "discover_harness_bundles", lambda root: harnesses )
    monkeypatch.setattr( mod, "check_bundle", lambda root, script, esbuild: bundles[ script ] )
    monkeypatch.setattr( mod, "check_harness_bundle", lambda root, bundle, esbuild: bundle )
    assert mod.main( [ "--stale-drivers" ] ) == mod.EXIT_STALE
    assert capsys.readouterr().out.splitlines() == [ "src/scripts/build-nav.sh", "src/scripts/build-parity-harness.sh" ]


def test_stale_drivers_names_the_build_script_of_a_missing_bundle_that_something_loads( tmp_path, monkeypatch, capsys ):
    tree = _make_tree( tmp_path )
    ( tree / "src" / "scripts" / "build-side.sh" ).write_text(
        BUILD_SCRIPT.split( "cat > " )[ 0 ].replace( "dist/probe", "dist/side" ), encoding="utf-8" )
    monkeypatch.setattr( mod, "PROJECT_ROOT", tree )
    monkeypatch.setattr( mod, "consumers_of", lambda root, outdir: [ "page.html" ] )
    monkeypatch.setattr( mod.os, "access", lambda path, mode: True )      # nothing is built, so esbuild never runs
    assert mod.main( [ "--stale-drivers" ] ) == mod.EXIT_REFUSED
    assert capsys.readouterr().out.splitlines() == [ "src/scripts/build-probe.sh", "src/scripts/build-side.sh" ]


def test_stale_drivers_names_nothing_for_a_bundle_refused_for_another_reason( tmp_path, monkeypatch, capsys ):
    tree = _make_tree( tmp_path )
    monkeypatch.setattr( mod, "PROJECT_ROOT", tree )
    monkeypatch.setattr( mod, "consumers_of", lambda root, outdir: None )      # git cannot say who loads it
    monkeypatch.setattr( mod.os, "access", lambda path, mode: True )
    assert mod.main( [ "--stale-drivers" ] ) == mod.EXIT_REFUSED
    assert capsys.readouterr().out == ""


# ── the two shared steps: each caller hands them its own output ─────────────────
@needs_esbuild
@pytest.mark.parametrize( "kind", [ "manifest", "harness" ] )
def test_each_check_asks_who_loads_its_own_output_when_never_built_and_when_drifted( tmp_path, monkeypatch, kind ):
    """A manifest bundle is loaded by its dist directory, a harness bundle by its shipped file."""
    asked = []
    monkeypatch.setattr( mod, "consumers_of", lambda root, target: asked.append( target ) or [] )
    if kind == "manifest":
        tree   = _make_tree( tmp_path )
        build  = _build
        target = "src/lupin_app/static/dist/probe"
        check  = lambda: mod.check_bundle( tree, tree / "src" / "scripts" / "build-probe.sh", str( ESBUILD ) )
    else:
        tree   = _make_harness_tree( tmp_path )
        build  = _build_harness
        bundle = mod.discover_harness_bundles( tree )[ 0 ]
        target = bundle[ "outfile" ]
        check  = lambda: mod.check_harness_bundle( tree, bundle, str( ESBUILD ) )

    never = check()
    build( tree )
    _mutate_emitted_string( tree )
    drifted = check()

    assert ( never[ "status" ], drifted[ "status" ], asked ) == ( mod.NOT_BUILT, mod.DORMANT, [ target, target ] )
    assert never[ "reason" ].startswith( f"{target} has never been built" )
    assert drifted[ "reason" ].startswith( f"{target} has drifted" )


@needs_esbuild
def test_a_harness_rebuild_with_no_metafile_is_judged_with_an_unknown_source_count( tmp_path, monkeypatch ):
    """The harness check shares the manifest check's guard, so a missing metafile is not a crash."""
    tree = _make_harness_tree( tmp_path )
    _build_harness( tree )
    real_isfile = mod.os.path.isfile
    monkeypatch.setattr( mod.os.path, "isfile", lambda p: False if str( p ).endswith( "meta.json" ) else real_isfile( p ) )

    result = mod.check_harness_bundle( tree, mod.discover_harness_bundles( tree )[ 0 ], str( ESBUILD ) )

    assert ( result[ "status" ], result[ "sources" ] ) == ( mod.FRESH, None )
