"""
Guard for `src/scripts/delivery-collision-scan.py` — row d2dd3ee3.

WHAT THIS FILE IS FOR. The scan exists because four engineers wrote the same
gister fix in twenty-four hours, each looking at a clean tree. The scan is only
worth having if it actually DISCRIMINATES, so every case here is built on a
SYNTHETIC repository with one variable changed — not on the live tree, whose
branch set moves under the test and would make a red mean nothing.

🔴 THE CASE THAT CARRIES THE FILE IS `test_content_delivered_by_squash_is_not_reported`.
Lupin delivers epics by squash, and a squash destroys ancestry, patch-id AND
subject at once. Measured on the live repo at a3f45e6d, `merge-base --is-ancestor`
called 3,976 commits unmerged where content-probing found 1,283 — a 3.1x
over-report. A scan built on ancestry cries wolf at three times the real number,
and a check that cries wolf is a check nobody reads, which is the not-installed
failure the whole row is about. That case fails the moment somebody "simplifies"
the probe back to an ancestry test, which is the likeliest future regression.

⚠️ THE VACUOUS CASES ARE NOT CEREMONY. `disk-hygiene-report.sh` — the only other
script in this tree that computes merged-ness — dies on an unmatched glob and
prints nothing, and its silence is indistinguishable from a clean run. A scan that
discovered zero branches would print "no collisions" and be believed. Both refusal
cases below assert exit 2, never 0.
"""

import importlib.util
import os
import shutil
import subprocess
import sys
import types

import pytest

import cosa.utils.main_checkout as main_checkout
import cosa.utils.util as cu

SCAN_PATH = cu.get_project_root() + "/src/scripts/delivery-collision-scan.py"


def _load_scan():
    """
    Import the scan module despite its dashed filename.

    Ensures:
        - returns the imported module object
    """
    spec   = importlib.util.spec_from_file_location( "delivery_collision_scan", SCAN_PATH )
    module = importlib.util.module_from_spec( spec )
    spec.loader.exec_module( module )
    return module


def _git( repo, *args ):
    """Run git in repo and return stdout, raising with context on failure."""
    done = subprocess.run(
        [ "git", "-C", str( repo ), *args ], capture_output=True, text=True
    )
    if done.returncode != 0 and args[ 0 ] not in ( "grep", ):
        raise RuntimeError( f"git {' '.join( args )} failed: {done.stderr}" )
    return done.stdout


def _commit( repo, path, text, message ):
    """Write text to path and commit it."""
    target = repo / path
    target.parent.mkdir( parents=True, exist_ok=True )
    target.write_text( text )
    _git( repo, "add", str( path ) )
    _git( repo, "commit", "-q", "-m", message )
    return _git( repo, "rev-parse", "HEAD" ).strip()


@pytest.fixture
def repo( tmp_path ):
    """
    A synthetic repo with a `target` branch and one shared base commit.

    Ensures:
        - returns a Path to an initialised repo whose current branch is `target`
    """
    root = tmp_path / "synth"
    root.mkdir()
    _git( root, "init", "-q", "-b", "target" )
    _git( root, "config", "user.email", "guard@example.com" )
    _git( root, "config", "user.name", "guard" )
    _commit( root, "src/shared.py", "def base():\n    return 'the original implementation line'\n", "base" )
    return root


@pytest.fixture
def scan( repo, monkeypatch ):
    """
    The scan module, pointed at the synthetic repo instead of the real one.

    The module resolves REPO_ROOT from its own __file__ on purpose (commit
    5e7f74e8 removed exactly that steering from purge-pycache.sh after it cleaned
    the main checkout from inside a worktree). Redirecting it is therefore
    deliberate test surgery, not a supported flag.
    """
    module = _load_scan()
    monkeypatch.setattr( module, "REPO_ROOT", repo )
    module._ABSENCE_CACHE.clear()
    return module


# A line long enough to clear MIN_PROBE_LINE, so the probe has something to find.
LONG_A = "    return 'alpha branch adds this distinctly long marker line here'"
LONG_B = "    return 'beta branch adds a different but equally long marker line'"


def _branch_with( repo, name, path, text, message ):
    """Create name off target, commit one change, and return to target."""
    _git( repo, "checkout", "-q", "-b", name, "target" )
    sha = _commit( repo, path, text, message )
    _git( repo, "checkout", "-q", "target" )
    return sha


def test_two_branches_on_one_file_is_reported( scan, repo ):
    """
    POSITIVE CONTROL — the shape that cost Rick two days.

    Two branches carry undelivered edits to one file. That is the whole trigger,
    and it must fire regardless of age: the pair proven to conflict on 2026-09-05
    (dd81cc7f, 755b821c) were 14 hours and 0 hours old, so an age filter would
    have excluded both.
    """
    a = _branch_with( repo, "wt-alpha", "src/shared.py", f"def base():\n{LONG_A}\n", "alpha fix" )
    b = _branch_with( repo, "wt-beta",  "src/shared.py", f"def base():\n{LONG_B}\n", "beta fix" )

    collisions, stats = scan.scan( "target", max_tip_age_days=365 )

    assert "src/shared.py" in collisions, f"collision missed; stats={stats}"
    branches = { br for br, _ in collisions[ "src/shared.py" ] }
    assert branches == { "wt-alpha", "wt-beta" }
    assert { sha for _, sha in collisions[ "src/shared.py" ] } == { a, b }


def test_two_branches_on_DIFFERENT_files_is_not_reported( scan, repo ):
    """
    NEGATIVE CONTROL — without it, a scan that flagged everything would pass the
    case above and still be worthless.
    """
    _branch_with( repo, "wt-alpha", "src/alpha.py", f"def a():\n{LONG_A}\n", "alpha" )
    _branch_with( repo, "wt-beta",  "src/beta.py",  f"def b():\n{LONG_B}\n", "beta" )

    collisions, stats = scan.scan( "target", max_tip_age_days=365 )

    assert collisions == {}, f"false positive: {collisions}"
    assert stats[ "candidate_commits" ] == 2, "the scan must still have LOOKED at both"


def test_one_branch_alone_on_a_file_is_not_reported( scan, repo ):
    """A lone undelivered commit is not a collision — one branch is not two."""
    _branch_with( repo, "wt-alpha", "src/shared.py", f"def base():\n{LONG_A}\n", "alpha only" )

    collisions, _stats = scan.scan( "target", max_tip_age_days=365 )

    assert collisions == {}


def test_content_delivered_by_squash_is_not_reported( scan, repo ):
    """
    🔴 THE LOAD-BEARING CASE. Both branches' content is ALREADY in target, arriving
    the way this repo actually delivers — squashed into one commit, so neither
    branch is an ancestor and neither patch-id matches.

    An ancestry-based scan reports this as a two-branch collision. It is not one:
    the work has landed. Measured on the live repo, that mistake inflates the
    finding 3.1x, and a check that cries wolf is a check nobody reads.
    """
    # 🔴 BOTH BRANCHES MUST TOUCH THE SAME FILE, and this is not incidental. The
    # first cut of this case put them on DIFFERENT files, so the cheap contested
    # filter cleared it before the probe ever ran and the assertion below was
    # satisfied by a path it was not testing. Mutation M1 — replacing the probe
    # body with `return True` — SURVIVED that version: 11 passed, nothing red.
    # An assertion satisfied by more than one path cannot tell you which one fired.
    _branch_with( repo, "wt-alpha", "src/shared.py", f"def base():\n{LONG_A}\n", "alpha fix" )
    _branch_with( repo, "wt-beta",  "src/shared.py", f"def base():\n{LONG_B}\n", "beta fix" )

    # the squash: ONE commit on target carrying both branches' lines, so the file
    # is genuinely contested AND both contributions are genuinely delivered
    ( repo / "src" / "shared.py" ).write_text( f"def base():\n{LONG_A}\n{LONG_B}\n" )
    _git( repo, "add", "-A" )
    _git( repo, "commit", "-q", "-m", "Squash of alpha and beta (#99)" )

    # ancestry still calls both branches unmerged — the premise of the case
    for branch in ( "wt-alpha", "wt-beta" ):
        done = subprocess.run(
            [ "git", "-C", str( repo ), "merge-base", "--is-ancestor", branch, "target" ],
            capture_output=True, text=True
        )
        assert done.returncode != 0, f"{branch} became an ancestor; the case no longer tests what it says"

    collisions, _stats = scan.scan( "target", max_tip_age_days=365 )

    # The cheap filter cannot clear this one — both branches are on src/shared.py,  doc-lint: waive dangling-path -- a file in the synthetic repo the test builds
    # so it reaches the probe by construction. Only content-presence can clear it.
    assert collisions == {}, (
        "delivered-by-squash content was reported as undelivered — the probe has "
        f"regressed to an ancestry test: {collisions}"
    )


def test_zero_branches_REFUSES_rather_than_reporting_clean( scan, repo ):
    """
    VACUOUS DISCOVERY, case 1. No branch is inside the window, so nothing was
    scanned. Reporting "no collisions" here would be a confident answer to a
    question nobody asked.
    """
    _branch_with( repo, "wt-alpha", "src/shared.py", f"def base():\n{LONG_A}\n", "alpha" )
    _age_branch( repo, "wt-alpha", days=40 )

    with pytest.raises( LookupError, match="ZERO branches" ):
        scan.scan( "target", max_tip_age_days=7 )


@pytest.mark.parametrize( "phase", [ 0.0, 0.004, 0.0085, 0.5 ] )
def test_zero_branches_refusal_holds_at_every_clock_phase( scan, repo, monkeypatch, phase ):
    """
    The refusal must not depend on the moment within the second at which the scan runs.

    A 7-day window never admits a branch that is 40 days old, at any phase.
    The clock is pinned 40 days and `phase` seconds after the tip.
    """
    _branch_with( repo, "wt-alpha", "src/shared.py", f"def base():\n{LONG_A}\n", "alpha" )
    _age_branch( repo, "wt-alpha", days=40 )
    tip = int( _git( repo, "log", "-1", "--format=%ct", "wt-alpha" ).strip() )
    monkeypatch.setattr( scan, "time", types.SimpleNamespace( time=lambda: tip + 40 * 86400 + phase ) )

    with pytest.raises( LookupError, match="ZERO branches" ):
        scan.scan( "target", max_tip_age_days=7 )


def test_zero_candidate_commits_REFUSES_rather_than_reporting_clean( scan, repo ):
    """
    VACUOUS DISCOVERY, case 2 — and it is a DIFFERENT failure from case 1, which is
    why both exist. Branches are found, but none carries a non-ancestor commit, so
    the probe loop never executes. A loop over nothing satisfies every assertion
    inside it.
    """
    _git( repo, "branch", "wt-alpha", "target" )

    with pytest.raises( LookupError, match="ZERO candidate commits" ):
        scan.scan( "target", max_tip_age_days=365 )


def test_a_partial_scan_REFUSES_rather_than_reporting_what_it_reached( scan, repo ):
    """
    A scan cut short has looked at some of the corpus and none of the rest.
    Returning its findings would present a partial answer in the shape of a
    complete one.
    """
    _branch_with( repo, "wt-alpha", "src/shared.py", f"def base():\n{LONG_A}\n", "alpha" )
    _branch_with( repo, "wt-beta",  "src/shared.py", f"def base():\n{LONG_B}\n", "beta" )

    with pytest.raises( TimeoutError, match="PARTIAL scan is not a clean scan" ):
        scan.scan( "target", max_tip_age_days=365, deadline_seconds=-1.0 )


@pytest.mark.parametrize(
    "case, expected",
    [ ( "collision", 1 ), ( "clean", 0 ), ( "vacuous", 2 ) ],
)
def test_exit_codes_are_three_distinct_answers( scan, repo, case, expected, capsys ):
    """
    The three exit codes are a CONTRACT, and a caller reading `rc == 0` as "fine"
    must be right. Two failure modes wanting opposite remedies — fix your invocation
    versus deliver your work — must never share one code.
    """
    if case == "collision":
        _branch_with( repo, "wt-alpha", "src/shared.py", f"def base():\n{LONG_A}\n", "alpha" )
        _branch_with( repo, "wt-beta",  "src/shared.py", f"def base():\n{LONG_B}\n", "beta" )
        argv = [ "--target", "target", "--max-tip-age-days", "365" ]
    elif case == "clean":
        _branch_with( repo, "wt-alpha", "src/alpha.py", f"def a():\n{LONG_A}\n", "alpha" )
        argv = [ "--target", "target", "--max-tip-age-days", "365" ]
    else:
        _branch_with( repo, "wt-alpha", "src/shared.py", f"def base():\n{LONG_A}\n", "alpha" )
        _age_branch( repo, "wt-alpha", days=40 )
        argv = [ "--target", "target", "--max-tip-age-days", "7" ]

    assert scan.main( argv + [ "--quiet" ] ) == expected


@pytest.mark.parametrize( "phase", [ 0.0, 0.004, 0.0085, 0.5 ] )
def test_the_vacuous_exit_code_holds_at_every_clock_phase( scan, repo, monkeypatch, phase ):
    """
    The vacuous run exits 2 whatever the moment within the second at which the scan starts.

    The branch is 40 days old against a 7-day window. The clock is pinned 40 days and `phase` seconds after its tip.
    """
    _branch_with( repo, "wt-alpha", "src/shared.py", f"def base():\n{LONG_A}\n", "alpha" )
    _age_branch( repo, "wt-alpha", days=40 )
    tip = int( _git( repo, "log", "-1", "--format=%ct", "wt-alpha" ).strip() )
    monkeypatch.setattr( scan, "time", types.SimpleNamespace( time=lambda: tip + 40 * 86400 + phase ) )

    assert scan.main( [ "--target", "target", "--max-tip-age-days", "7", "--quiet" ] ) == 2


def test_the_scan_states_its_own_denominator( scan, repo, capsys ):
    """
    A guard that cannot state how much it scanned is telling you about its corpus,
    not about your code. The counts print on a CLEAN run too — that is the point.
    """
    _branch_with( repo, "wt-alpha", "src/alpha.py", f"def a():\n{LONG_A}\n", "alpha" )

    assert scan.main( [ "--target", "target", "--max-tip-age-days", "365", "--quiet" ] ) == 0

    out = capsys.readouterr().out
    for field in ( "branches, worktrees and pins", "lines of work", "candidate commits", "code files", "content-probed", "CONFIRMED" ):
        assert field in out, f"clean run did not state {field!r}: {out}"


# ---------------------------------------------------------------- the silent age filter
#
# Added 2026-09-05 (row d2dd3ee3, event 11968) after the scan's own confirmed count
# fell from 143 to 14 in EIGHTEEN MINUTES on this repo with nothing delivered: two
# branches carrying 1,626 and 1,627 undelivered commits crossed the seven-day
# boundary between two runs. **A falling number reads as a drain**, so a silent
# filter turned an unchanged backlog into apparent progress — the flattering
# reading this whole script exists to refuse, living inside the script.
#
# The filter is CORRECT and stays. What was wrong is that it said nothing.


def _age_branch( repo, name, days ):
    """
    Backdate a branch's tip so the age filter sees it as `days` old.

    Ensures:
        - the branch's committer date is moved back; nothing else about it changes
    """
    import subprocess, time as _t
    stamp = _t.strftime( "%Y-%m-%dT%H:%M:%S", _t.localtime( _t.time() - days * 86400 ) )
    subprocess.run(
        [ "git", "-C", str( repo ), "checkout", "-q", name ], capture_output=True, text=True
    )
    subprocess.run(
        [ "git", "-C", str( repo ), "commit", "-q", "--amend", "--no-edit", "--date", stamp ],
        capture_output=True, text=True,
        env={ **__import__( "os" ).environ, "GIT_COMMITTER_DATE": stamp },
    )
    subprocess.run(
        [ "git", "-C", str( repo ), "checkout", "-q", "target" ], capture_output=True, text=True
    )


def test_an_aged_out_branch_is_NAMED_rather_than_dropped( scan, repo ):
    """
    🔴 POSITIVE CONTROL — the branch the OLD parameterisation missed and the new one FINDS.

    `wt-old` collides with `wt-fresh` on one file and its tip is 40 days old, so a
    7-day window excludes it. Before this change the scan reported a smaller
    CONFIRMED count and said nothing at all about the exclusion; the reader had no
    way to tell a drained backlog from a filtered one.

    The claim under test is NOT that the collision is reported — it is correctly
    not reported at 7 days. The claim is that the branch is **named as unexamined**,
    so the absence is legible as invisibility rather than as absence.
    """
    _branch_with( repo, "wt-old",   "src/shared.py", f"def base():\n{LONG_A}\n", "old fix" )
    _branch_with( repo, "wt-fresh", "src/shared.py", f"def base():\n{LONG_B}\n", "fresh fix" )
    _age_branch( repo, "wt-old", days=40 )

    inside, excluded, _unread = scan.discover_tips( "target", max_tip_age_days=7 )

    assert "wt-old"   not in [ n for n, _, _ in inside ],   "fixture broken: wt-old should be outside the window"
    assert "wt-old"       in [ n for n, _, _ in excluded ], "the aged-out branch must be RETURNED, not dropped"
    assert "wt-fresh"     in [ n for n, _, _ in inside ]
    assert "wt-fresh" not in [ n for n, _, _ in excluded ]

    _collisions, stats = scan.scan( "target", max_tip_age_days=7 )
    assert stats[ "excluded_by_age" ] == 1
    assert [ n for n, _ in stats[ "excluded_tips" ] ] == [ "wt-old" ]


def test_a_branch_inside_the_window_is_found_by_both_settings( scan, repo ):
    """
    NEGATIVE CONTROL — the branch BOTH settings find, unchanged by this work.

    Without this, "the aged-out branch is named" is satisfied by an implementation
    that names EVERY branch as excluded, which would be a scan that examines
    nothing while reporting loudly. Two settings, one variable, and the in-window
    pair must collide under both.
    """
    _branch_with( repo, "wt-alpha", "src/shared.py", f"def base():\n{LONG_A}\n", "alpha fix" )
    _branch_with( repo, "wt-beta",  "src/shared.py", f"def base():\n{LONG_B}\n", "beta fix" )

    narrow, narrow_stats = scan.scan( "target", max_tip_age_days=7 )
    wide,   wide_stats   = scan.scan( "target", max_tip_age_days=365 )

    assert "src/shared.py" in narrow, f"in-window collision missed at 7d; stats={narrow_stats}"
    assert "src/shared.py" in wide,   f"in-window collision missed at 365d; stats={wide_stats}"
    assert narrow_stats[ "excluded_by_age" ] == 0, "nothing here is old; excluding anything would be a false alarm"
    assert wide_stats[ "excluded_by_age" ]   == 0


def test_the_not_examined_line_prints_even_when_nothing_was_excluded( scan, capsys ):
    """
    SILENCE MUST NEVER MEAN "THE FILTER DID NOT RUN".

    A reader who sees no exclusion line cannot tell a clean window from a build
    where the reporting was removed. So the zero case prints its own sentence.
    """
    scan._print_not_examined( { "excluded_by_age": 0, "excluded_tips": [], "unread_trees": [] }, 7.0 )
    out = capsys.readouterr().out
    assert "0 lines of work excluded by age" in out
    assert "every branch, worktree and pin was examined at 7.0d" in out


def test_the_not_examined_line_caps_its_list_and_says_how_many_it_withheld( scan, capsys ):
    """
    THE WARNING MUST NOT BECOME THE NOISE IT WARNS ABOUT.

    A repo with hundreds of stale branches would drown the summary it is meant to
    qualify. The count is always exact; the names are capped and the remainder is
    stated rather than silently dropped — which is the same defect one level down.
    """
    now      = 1_000_000_000.0
    excluded = [ ( f"wt-stale-{i:03d}", now - ( 10 + i ) * 86400 ) for i in range( 25 ) ]
    scan._print_not_examined(
        { "excluded_by_age": 25, "excluded_tips": excluded, "unread_trees": [] }, 7.0, now=now, cap=20
    )
    out = capsys.readouterr().out

    assert "25 lines of work NOT EXAMINED" in out
    assert "INVISIBLE, not absent" in out
    assert out.count( "wt-stale-" ) == 20, "the list must be capped"
    assert "and 5 more" in out, "the withheld remainder must be stated, never silently dropped"


def test_main_actually_prints_the_not_examined_line( scan, repo, capsys ):
    """
    🔴 IMPLEMENTED IS NOT INSTALLED — this drives `main()`, not the helper.

    Every case above calls `_print_not_examined` directly, so all of them stay green
    if the call site in `main()` is deleted: the helper would be complete, correct,
    fully covered and never reached, and the summary would go silent exactly as it
    was before this change. That is the defect this row keeps finding in other
    people's code and it would have shipped here.
    """
    _branch_with( repo, "wt-old",   "src/shared.py", f"def base():\n{LONG_A}\n", "old fix" )
    _branch_with( repo, "wt-fresh", "src/shared.py", f"def base():\n{LONG_B}\n", "fresh fix" )
    _age_branch( repo, "wt-old", days=40 )

    scan.main( [ "--target", "target", "--quiet", "--max-tip-age-days", "7" ] )
    out = capsys.readouterr().out

    assert "NOT EXAMINED" in out, "main() must surface the exclusion, not just be able to"
    assert "wt-old" in out
    assert "INVISIBLE, not absent" in out


# ── coverage of the helper edges (row e1a36bb4) ─────────────────────────────

def test_git_helper_returns_empty_on_failure_unless_check_is_set( scan ):
    """`check=False` swallows a failing git; `check=True` raises with git's own exit code."""
    assert scan._git( "rev-parse", "--verify", "no-such-ref-anywhere" ) == ""
    with pytest.raises( subprocess.CalledProcessError ) as caught:
        scan._git( "rev-parse", "--verify", "no-such-ref-anywhere", check=True )
    assert caught.value.returncode != 0


def test_code_files_of_returns_only_sorted_code_suffixes( scan, repo ):
    """A commit touching two code files and a doc reports only the code files, sorted."""
    ( repo / "docs" ).mkdir()
    ( repo / "docs" / "note.md" ).write_text( "prose\n" )
    ( repo / "z_last.sh" ).write_text( "echo z\n" )
    ( repo / "a_first.py" ).write_text( "x = 1\n" )
    _git( repo, "add", "-A" )
    _git( repo, "commit", "-q", "-m", "mixed" )
    sha = _git( repo, "rev-parse", "HEAD" ).strip()
    assert scan.code_files_of( sha ) == [ "a_first.py", "z_last.sh" ]


def test_a_commit_with_only_short_added_lines_is_unprobeable_not_absent( scan, repo ):
    """No line clears MIN_PROBE_LINE, so there is no evidence of absence: the verdict is False."""
    sha = _branch_with( repo, "wt-short", "src/shared.py", "def base():\n    return 1\n", "short" )
    assert scan.is_absent_from( sha, "target", "src/shared.py" ) is False


def test_a_short_added_line_is_skipped_and_the_next_long_one_is_probed( scan, repo ):
    """Short lines are skipped, so the later long line decides, and target lacks it."""
    sha = _branch_with( repo, "wt-mixed", "src/shared.py", f"def base():\n    return 1\n{LONG_A}\n", "mixed" )
    assert scan.is_absent_from( sha, "target", "src/shared.py" ) is True


def test_scan_reports_progress_every_25_contested_files( scan, repo ):
    """With 25 contested files the progress callback fires once, naming 25/25."""
    for name, long_line in ( ( "wt-alpha", LONG_A ), ( "wt-beta", LONG_B ) ):
        _git( repo, "checkout", "-q", "-b", name, "target" )
        for i in range( 25 ):
            ( repo / "src" / f"f{i:02d}.py" ).write_text( f"def f():\n{long_line} {i}\n" )
        _git( repo, "add", "-A" )
        _git( repo, "commit", "-q", "-m", name )
        _git( repo, "checkout", "-q", "target" )
    seen = []
    collisions, stats = scan.scan( "target", max_tip_age_days=365, progress=seen.append )
    assert stats[ "contested_cheap" ] == 25
    assert len( collisions ) == 25
    assert len( seen ) == 1
    assert "25/25 contested files probed" in seen[ 0 ]
    assert "(48 probes, 24 confirmed)" in seen[ 0 ]      # progress fires before the 25th file is probed


def test_main_exits_2_and_says_incomplete_when_the_deadline_passes( scan, repo, capsys ):
    """A blown deadline is a refusal (exit 2) that names the scan as incomplete, never a clean 0."""
    _branch_with( repo, "wt-alpha", "src/shared.py", f"def base():\n{LONG_A}\n", "alpha" )
    _branch_with( repo, "wt-beta",  "src/shared.py", f"def base():\n{LONG_B}\n", "beta" )
    rc = scan.main( [ "--target", "target", "--max-tip-age-days", "365", "--quiet", "--deadline-seconds", "-1" ] )
    err = capsys.readouterr().err
    assert rc == 2
    assert "the scan is INCOMPLETE" in err


@pytest.mark.parametrize( "mine, expected_rc, expected_count", [ ( "wt-alpha", 1, 1 ), ( "wt-elsewhere", 0, 0 ) ] )
def test_mine_filter_only_fails_for_collisions_involving_that_branch( scan, repo, capsys, mine, expected_rc, expected_count ):
    """--mine narrows the report: a party to the collision exits 1, a bystander exits 0."""
    _branch_with( repo, "wt-alpha", "src/shared.py", f"def base():\n{LONG_A}\n", "alpha" )
    _branch_with( repo, "wt-beta",  "src/shared.py", f"def base():\n{LONG_B}\n", "beta" )
    _branch_with( repo, "wt-elsewhere", "src/elsewhere.py", f"def base():\n{LONG_A}\n", "elsewhere" )
    rc  = scan.main( [ "--target", "target", "--max-tip-age-days", "365", "--quiet", "--mine", mine ] )
    out = capsys.readouterr().out
    assert rc == expected_rc
    assert f"filtered to collisions involving {mine}: {expected_count}" in out


# ── detached worktrees and pins, and what counts as one line of work ────────
#
# Fleet seats commit on detached heads in worktrees and pin commits under refs/keep.
# The cases below use real worktrees of the synthetic repo.

LONG_C = "    return 'a reviewed and reworded version of the alpha marker line'"
DAY    = 86400


def _tree( repo, name, start="target" ):
    """Add a detached worktree under the seat folder, at start, and return its path."""
    path = repo / ".claude" / "worktrees" / name
    _git( repo, "worktree", "add", "-q", "--detach", str( path ), start )
    return path


def _pin( repo, name, sha ):
    """Pin sha under refs/keep."""
    _git( repo, "update-ref", f"refs/keep/{name}", sha )


def _body( *lines ):
    """The shared file's text with these lines in its one function."""
    return "\n".join( ( "def base():", ) + lines ) + "\n"


def _amend( tree, path, text ):
    """Rewrite tree's last commit with new text, a day later, and return the new sha."""
    ( tree / path ).write_text( text )
    later = str( int( _git( tree, "log", "-1", "--format=%ct" ) ) + DAY ) + " +0000"
    subprocess.run(
        [ "git", "-C", str( tree ), "commit", "-qa", "--amend", "--no-edit" ],
        check=True, env={ **os.environ, "GIT_COMMITTER_DATE": later },
    )
    return _git( tree, "rev-parse", "HEAD" ).strip()


def test_two_detached_worktrees_on_one_file_are_reported_by_name( scan, repo, capsys ):
    """
    Two seats on detached heads write the same fix, and both are named.

    No branch holds either commit, and no --target is given.
    """
    a = _commit( _tree( repo, "seat-a" ), "src/shared.py", _body( LONG_A ), "a fix" )
    b = _commit( _tree( repo, "seat-b" ), "src/shared.py", _body( LONG_B ), "b fix" )
    assert _git( repo, "for-each-ref", "refs/heads", "--format=%(refname:short)" ).split() == [ "target" ]

    assert scan.main( [ "--quiet" ] ) == 1

    out = capsys.readouterr().out
    assert "target target" in out
    assert "  src/shared.py\n" in out
    assert f"      {a[ :8 ]}  seat-a\n" in out
    assert f"      {b[ :8 ]}  seat-b\n" in out


def test_one_seats_stacked_worktrees_are_one_line_of_work( scan, repo ):
    """A worktree built on the same seat's earlier, pinned commit is no collision."""
    first = _commit( _tree( repo, "seat-a-step1" ), "src/shared.py", _body( LONG_A ), "step 1" )
    _pin( repo, "seat-a/step1", first )
    _commit( _tree( repo, "seat-a-step2", first ), "src/shared.py", _body( LONG_A, LONG_B ), "step 2" )

    collisions, stats = scan.scan( "target", max_tip_age_days=7 )

    assert collisions == {}
    assert ( stats[ "tips" ], stats[ "lines" ], stats[ "candidate_commits" ] ) == ( 2, 1, 2 )


def test_a_stack_still_collides_with_another_seat( scan, repo ):
    """The stack is one party, the other seat is the second, and each commit is named."""
    first  = _commit( _tree( repo, "seat-a-step1" ), "src/shared.py", _body( LONG_A ), "step 1" )
    second = _commit( _tree( repo, "seat-a-step2", first ), "src/shared.py", _body( LONG_A, LONG_C ), "step 2" )
    other  = _commit( _tree( repo, "seat-b" ), "src/shared.py", _body( LONG_B ), "b fix" )

    collisions, _stats = scan.scan( "target", max_tip_age_days=7 )

    assert collisions == { "src/shared.py": sorted( [ ( "seat-a-step2", first ), ( "seat-a-step2", second ), ( "seat-b", other ) ] ) }


def test_a_shared_base_commit_is_not_a_party_but_the_forks_are( scan, repo ):
    """Two seats fork from one undelivered commit, and only their own edits can collide."""
    base  = _commit( _tree( repo, "seat-base" ), "src/shared.py", _body( LONG_C ), "shared base" )
    left  = _commit( _tree( repo, "seat-l", base ), "src/shared.py", _body( LONG_C, LONG_A ), "left" )
    tree  = _tree( repo, "seat-r", base )
    _commit( tree, "src/other.py", _body( LONG_B ), "right elsewhere" )
    assert scan.scan( "target", max_tip_age_days=7 )[ 0 ] == {}

    right = _commit( tree, "src/shared.py", _body( LONG_C, LONG_B ), "right" )
    assert scan.scan( "target", max_tip_age_days=7 )[ 0 ] == { "src/shared.py": sorted( [ ( "seat-l", left ), ( "seat-r", right ) ] ) }


def test_a_commit_with_several_names_is_one_tip_and_answers_to_each( scan, repo, capsys ):
    """A worktree HEAD that is also pinned is listed once, and --mine accepts either name."""
    a = _commit( _tree( repo, "seat-a" ), "src/shared.py", _body( LONG_A ), "a fix" )
    _pin( repo, "boss/a-fix", a )
    b = _commit( _tree( repo, "seat-b" ), "src/shared.py", _body( LONG_B ), "b fix" )

    collisions, stats = scan.scan( "target", max_tip_age_days=7 )
    assert collisions == { "src/shared.py": sorted( [ ( "seat-a = keep/boss/a-fix", a ), ( "seat-b", b ) ] ) }
    assert stats[ "tips" ] == 2
    for mine, rc in ( ( "seat-a", 1 ), ( "keep/boss/a-fix", 1 ), ( "seat", 2 ) ):
        assert scan.main( [ "--quiet", "--mine", mine ] ) == rc, mine


def test_a_pin_on_the_version_before_an_amend_is_the_same_change( scan, repo ):
    """A seat does not collide with the pinned version it later amended."""
    tree = _tree( repo, "seat-a" )
    old  = _commit( tree, "src/shared.py", _body( LONG_A ), "the fix" )
    _pin( repo, "seat-a/before-review", old )
    new  = _amend( tree, "src/shared.py", _body( LONG_C ) )
    _commit( tree, "src/shared.py", _body( LONG_C, LONG_B ), "a follow-up" )
    with pytest.raises( RuntimeError ): _git( repo, "merge-base", "--is-ancestor", old, new )

    collisions, stats = scan.scan( "target", max_tip_age_days=7 )

    assert collisions == {}
    assert ( stats[ "lines" ], stats[ "contested_cheap" ] ) == ( 2, 0 )


def test_a_pin_whose_amended_version_was_merged_is_delivered( scan, repo ):
    """The old text is nowhere in target, but a rewritten copy is in its history."""
    tree = _tree( repo, "seat-a" )
    _pin( repo, "seat-a/before-review", _commit( tree, "src/shared.py", _body( LONG_A ), "the fix" ) )
    _git( repo, "merge", "-q", "--ff-only", _amend( tree, "src/shared.py", _body( LONG_C ) ) )
    _commit( _tree( repo, "seat-b" ), "src/shared.py", _body( LONG_C, LONG_B ), "b fix" )

    collisions, stats = scan.scan( "target", max_tip_age_days=7 )

    assert collisions == {}
    assert ( stats[ "candidate_commits" ], stats[ "rewritten" ] ) == ( 2, 1 )


def test_an_old_version_is_delivered_once_the_final_version_was_squashed( scan, repo ):
    """
    The pinned first version stops counting once target holds the final text.

    The squash has another subject, so only the content can show it.
    """
    tree = _tree( repo, "seat-a" )
    _pin( repo, "seat-a/before-review", _commit( tree, "src/shared.py", _body( LONG_A ), "the fix" ) )
    _amend( tree, "src/shared.py", _body( LONG_C ) )
    _commit( _tree( repo, "seat-b" ), "src/shared.py", _body( LONG_B ), "b fix" )
    assert "src/shared.py" in scan.scan( "target", max_tip_age_days=7 )[ 0 ]

    _commit( repo, "src/shared.py", _body( LONG_C ), "squash (#9)" )
    scan._ABSENCE_CACHE.clear()
    collisions, stats = scan.scan( "target", max_tip_age_days=7 )

    assert collisions == {}
    assert ( stats[ "rewritten" ], stats[ "contested_cheap" ] ) == ( 0, 1 )


def test_a_worktree_whose_folder_was_deleted_still_counts( scan, repo ):
    """Deleting the folder delivers nothing, and git still names the HEAD until a prune."""
    gone = _tree( repo, "seat-gone" )
    a = _commit( gone, "src/shared.py", _body( LONG_A ), "a fix" )
    b = _commit( _tree( repo, "seat-b" ), "src/shared.py", _body( LONG_B ), "b fix" )
    shutil.rmtree( gone )

    collisions, _stats = scan.scan( "target", max_tip_age_days=7 )

    assert collisions == { "src/shared.py": sorted( [ ( "seat-gone", a ), ( "seat-b", b ) ] ) }


def test_an_old_pin_is_named_as_not_examined_unless_target_or_a_newer_tip_holds_it( scan, repo, monkeypatch ):
    """Of three pins past the window, only the one that heads its own line is named."""
    tree = _tree( repo, "seat-a" )
    _pin( repo, "old/delivered", "target" )
    stale = _commit( tree, "src/shared.py", _body( LONG_A ), "abandoned" )
    _pin( repo, "old/abandoned", stale )
    _git( tree, "checkout", "-q", "--detach", "target" )
    base = _commit( tree, "src/shared.py", _body( LONG_C ), "step 1" )
    _pin( repo, "old/step1", base )
    ( tree / "src" / "more.py" ).write_text( _body( LONG_B ) )
    _git( tree, "add", "src/more.py" )
    tip = int( _git( repo, "log", "-1", "--format=%ct", base ) )
    monkeypatch.setenv( "GIT_COMMITTER_DATE", f"{tip + DAY} +0000" )
    _git( tree, "commit", "-q", "-m", "step 2" )
    monkeypatch.setattr( scan, "time", types.SimpleNamespace( time=lambda: tip + 7 * DAY + DAY // 2 ) )

    _collisions, stats = scan.scan( "target", max_tip_age_days=7 )

    assert [ name for name, _ in stats[ "excluded_tips" ] ] == [ "keep/old/abandoned" ]
    assert stats[ "lines" ] == 1


def test_a_repo_with_only_the_target_refuses( scan ):
    """No other branch, no detached worktree and no pin: nothing was scanned."""
    with pytest.raises( LookupError, match="ZERO branches, worktrees or pins" ):
        scan.scan( "target", max_tip_age_days=7 )


def test_a_target_that_does_not_exist_is_refused_and_named( scan, repo, capsys ):
    """A target git cannot find is refused with git's own error and exit 2."""
    _branch_with( repo, "wt-alpha", "src/shared.py", _body( LONG_A ), "alpha" )
    assert scan.main( [ "--quiet", "--target", "no-such-branch" ] ) == 2
    err = capsys.readouterr().err
    assert "git rev-parse failed" in err and "no-such-branch" in err


def test_a_detached_main_checkout_needs_a_target( scan, repo, capsys ):
    """With no --target and the main checkout on no branch, there is nothing to measure against."""
    _git( repo, "checkout", "-q", "--detach" )
    assert scan.main( [ "--quiet" ] ) == 2
    assert "no --target given" in capsys.readouterr().err


# ── refusals: a failed look is exit 2, never a clean run and never a crash ──

def _collide( repo, path="src/shared.py" ):
    """Two detached seats with undelivered edits to path; returns their two worktree paths."""
    a, b = _tree( repo, "seat-a" ), _tree( repo, "seat-b" )
    _commit( a, path, _body( LONG_A ), "a fix" )
    _commit( b, path, _body( LONG_B ), "b fix" )
    return a, b


def _drop_object( repo, tree, spec ):
    """Delete from repo the loose object that spec names in tree, so git can no longer read it."""
    sha = _git( tree, "rev-parse", spec ).strip()
    ( repo / ".git" / "objects" / sha[ :2 ] / sha[ 2: ] ).unlink()


@pytest.mark.parametrize( "mine", [ "seat-a", "keep/a-step1", "seat-a2" ] )
def test_mine_accepts_a_tip_that_a_stacked_worktree_contains( scan, repo, capsys, mine ):
    """Work stacked on seat-a's commit does not hide seat-a from --mine."""
    _collide( repo )
    first = _git( repo / ".claude" / "worktrees" / "seat-a", "rev-parse", "HEAD" ).strip()
    _pin( repo, "a-step1", first )
    _commit( _tree( repo, "seat-a2", first ), "src/more.py", _body( LONG_C ), "step 2" )

    assert scan.main( [ "--quiet", "--mine", mine ] ) == 1
    assert f"filtered to collisions involving {mine}: 1" in capsys.readouterr().out


def test_mine_with_no_undelivered_work_is_no_party( scan, repo, capsys ):
    """A seat still on the target's commit is below every line, and no collision is its own."""
    _collide( repo )
    _tree( repo, "seat-idle" )
    assert scan.main( [ "--quiet", "--mine", "seat-idle" ] ) == 0
    assert "filtered to collisions involving seat-idle: 0" in capsys.readouterr().out


def test_mine_is_refused_when_its_name_is_unknown( scan, repo, capsys ):
    """A typing error in --mine must not read as no collisions."""
    _collide( repo )
    assert scan.main( [ "--quiet", "--mine", "seat-zzz" ] ) == 2
    assert "--mine seat-zzz names no branch, detached worktree or pin" in capsys.readouterr().err


def test_mine_is_refused_when_its_tip_is_outside_the_window( scan, repo, capsys ):
    """A tip the age window left out was not compared with anything."""
    _collide( repo )
    _branch_with( repo, "wt-old", "src/shared.py", _body( LONG_C ), "old fix" )
    _age_branch( repo, "wt-old", days=40 )
    assert scan.main( [ "--quiet", "--mine", "wt-old" ] ) == 2
    assert "--mine wt-old has a tip older than 7.0 days" in capsys.readouterr().err


@pytest.mark.parametrize( "argv", [ [], [ "--target", "target" ] ] )
@pytest.mark.parametrize( "name, answer", [ ( "list_worktrees", [] ), ( "main_checkout_of", None ) ] )
def test_a_failed_worktree_listing_is_refused( scan, repo, monkeypatch, capsys, name, answer, argv ):
    """A failed listing is refused even when other branches could be scanned."""
    _collide( repo )
    _branch_with( repo, "wt-alpha", "src/alpha.py", _body( LONG_C ), "alpha" )
    monkeypatch.setattr( scan, name, lambda *a: answer )
    assert scan.main( [ "--quiet", *argv ] ) == 2
    assert "could not list the worktrees" in capsys.readouterr().err


@pytest.mark.parametrize( "verb, mark", [
    ( "for-each-ref", "refs/keep"   ),
    ( "rev-parse",    "^{}"         ),
    ( "log",          "--no-walk"   ),
    ( "log",          "--name-only" ),
    ( "log",          "--since="    ),
    ( "merge-base",   "--independent" ),
    ( "rev-list",     "--not"       ),
    ( "show",         "src/shared.py" ),
    ( "grep",         "src/shared.py" ),
] )
def test_each_git_call_that_fails_refuses_the_run( scan, repo, monkeypatch, capsys, verb, mark ):
    """
    One failing git call ends the run with exit 2 and git's own error.

    The message is asserted because an empty answer can also exit 2, for the wrong reason.
    """
    _collide( repo )
    failed = []

    def run( argv, **kwargs ):
        if argv[ 3 ] == verb and any( mark in arg for arg in argv[ 4: ] ):
            failed.append( argv )
            return subprocess.CompletedProcess( argv, 128, "", "fatal: injected" )
        return subprocess.run( argv, **kwargs )

    monkeypatch.setattr( scan, "subprocess", types.SimpleNamespace( run=run, CalledProcessError=subprocess.CalledProcessError ) )
    # _git now runs through the shared main_checkout.run_git, which holds its own subprocess name
    monkeypatch.setattr( main_checkout, "subprocess", types.SimpleNamespace( run=run ) )

    assert scan.main( [ "--quiet", "--mine", "seat-a" ] ) == 2
    assert f"git {verb} failed: fatal: injected" in capsys.readouterr().err
    assert len( failed ) == 1


def test_a_commit_git_cannot_read_is_refused( scan, repo, capsys ):
    """A seat's missing blob once read as no evidence, and the run exited 0."""
    a, _b = _collide( repo )
    _drop_object( repo, a, "HEAD:src/shared.py" )
    assert scan.main( [ "--quiet" ] ) == 2
    assert "git show failed" in capsys.readouterr().err


def test_a_target_file_git_cannot_read_is_refused( scan, repo, capsys ):
    """`git grep` answers 1 for an unreadable file too, and only its error tells them apart."""
    _collide( repo )
    _commit( repo, "src/shared.py", _body( LONG_C ), "target moves on" )
    _drop_object( repo, repo, "HEAD:src/shared.py" )
    assert scan.main( [ "--quiet" ] ) == 2
    assert "git grep failed" in capsys.readouterr().err


def test_a_file_target_does_not_have_is_absent_and_not_a_failure( scan, repo ):
    """Two seats that add one new file collide; a file a commit did not touch is no evidence."""
    _collide( repo, "src/brand_new.py" )
    collisions, _stats = scan.scan( "target", max_tip_age_days=7 )
    assert list( collisions ) == [ "src/brand_new.py" ]
    sha = collisions[ "src/brand_new.py" ][ 0 ][ 1 ]
    assert scan.is_absent_from( sha, "target", "src/shared.py" ) is False


# ── file content, file names and tags ───────────────────────────────────────

def test_content_that_is_not_utf8_is_scanned( scan, repo ):
    """A Latin-1 file does not crash the run, and an undecoded line is never the probe."""
    a, b = _tree( repo, "seat-a" ), _tree( repo, "seat-b" )
    accented = "    note = 'a long Latin-1 line with an accent in caf\u00e9, over the limit'"
    for tree, line in ( ( a, LONG_A ), ( b, LONG_B ) ):
        ( tree / "src" / "shared.py" ).write_bytes( _body( accented, line ).encode( "latin-1" ) )
        _git( tree, "commit", "-qam", f"{tree.name} fix" )
    assert list( scan.scan( "target", max_tip_age_days=7 )[ 0 ] ) == [ "src/shared.py" ]

    ( repo / "src" / "shared.py" ).write_bytes( _body( accented, LONG_A, LONG_B ).encode( "latin-1" ) )
    _git( repo, "commit", "-qam", "squash" )
    scan._ABSENCE_CACHE.clear()
    assert scan.scan( "target", max_tip_age_days=7 )[ 0 ] == {}


@pytest.mark.parametrize( "name", [ "src/caf\u00e9.py", 'src/a"b.py', "src/my file.py" ] )
def test_a_file_name_git_would_quote_is_compared( scan, repo, name ):
    """An accent or a quote mark in a name does not hide the file."""
    a, _b = _collide( repo, name )
    assert list( scan.scan( "target", max_tip_age_days=7 )[ 0 ] ) == [ name ]
    assert scan.code_files_of( _git( a, "rev-parse", "HEAD" ).strip() ) == [ name ]


def test_a_commit_with_several_files_or_none_is_read_whole( scan, repo ):
    """Each file of a commit is listed, and an empty commit keeps its own entry."""
    tree = _tree( repo, "seat-a" )
    _git( tree, "commit", "-q", "--allow-empty", "-m", "empty" )
    for name in ( "b.py", "a.py", "notes.md" ): ( tree / "src" / name ).write_text( "x = 1\n" )
    _git( tree, "add", "src" )
    _git( tree, "commit", "-q", "-m", "two code files" )
    rows = scan.commit_file_map( _git( tree, "rev-parse", "HEAD" ).strip(), "target" )
    assert [ ( change.split( " ", 1 )[ 1 ], paths ) for _, change, paths in rows ] == [
        ( "two code files", [ "src/a.py", "src/b.py" ] ), ( "empty", [] ) ]


def test_a_pin_on_an_annotated_tag_keeps_its_name( scan, repo ):
    """The pin stands for the tagged commit, also through a tag of a tag."""
    a, b = _collide( repo )
    _git( a, "tag", "-a", "v1", "-m", "first" )
    _git( b, "tag", "-a", "v2", "-m", "second" )
    _git( b, "tag", "-a", "v3", "-m", "a tag of a tag", "v2" )
    _pin( repo, "one", _git( repo, "rev-parse", "v1" ).strip() )
    _pin( repo, "two", _git( repo, "rev-parse", "v3" ).strip() )
    for tree in ( a, b ): _git( repo, "worktree", "remove", "--force", str( tree ) )

    inside, _excluded, _unread = scan.discover_tips( "target", max_tip_age_days=7 )

    assert sorted( label for label, _, _ in inside ) == [ "keep/one", "keep/two" ]


# ── one name on two tips, and a worktree git cannot read ────────────────────

def test_mine_tests_every_tip_that_has_the_name( scan, repo, capsys ):
    """An idle worktree does not hide the colliding branch of the same name."""
    _tree( repo, "fixer" )
    _branch_with( repo, "fixer", "src/shared.py", _body( LONG_A ), "a fix" )
    _commit( _tree( repo, "seat-b" ), "src/shared.py", _body( LONG_B ), "b fix" )
    assert scan.main( [ "--quiet", "--mine", "fixer" ] ) == 1
    assert "filtered to collisions involving fixer: 1" in capsys.readouterr().out


def test_mine_is_refused_when_one_of_its_tips_is_outside_the_window( scan, repo, capsys ):
    """A fresh worktree does not hide the old branch of the same name."""
    _collide( repo )
    _tree( repo, "fixer" )
    _branch_with( repo, "fixer", "src/shared.py", _body( LONG_C ), "old fix" )
    _age_branch( repo, "fixer", days=40 )
    assert scan.main( [ "--quiet", "--mine", "fixer" ] ) == 2
    assert "--mine fixer has a tip older than 7.0 days" in capsys.readouterr().err


def test_two_tips_with_one_name_collide_and_are_told_apart( scan, repo, capsys ):
    """A worktree and a branch that share a name are two lines of work, each shown with its tip."""
    a = _commit( _tree( repo, "fixer" ), "src/shared.py", _body( LONG_A ), "a fix" )
    b = _branch_with( repo, "fixer", "src/shared.py", _body( LONG_B ), "b fix" )
    for argv in ( [], [ "--mine", "fixer" ] ):
        assert scan.main( [ "--quiet", *argv ] ) == 1
        out = capsys.readouterr().out
        for sha in ( a, b ): assert f"      {sha[ :8 ]}  fixer @ {sha}\n" in out


@pytest.mark.parametrize( "old_days, rest", [
    ( 0,  "0 lines of work excluded by age — the other branches, worktrees and pins were examined" ),
    ( 40, "1 lines of work NOT EXAMINED" ),
] )
def test_a_worktree_with_a_damaged_head_is_named( scan, repo, capsys, old_days, rest ):
    """The run names the tree, keeps its exit code and does not say that everything was examined."""
    _collide( repo )
    _tree( repo, "seat-damaged" )
    ( repo / ".git" / "worktrees" / "seat-damaged" / "HEAD" ).write_text( "garbage\n" )
    _branch_with( repo, "wt-other", "src/other.py", _body( LONG_C ), "other" )
    _age_branch( repo, "wt-other", days=old_days )

    assert scan.main( [ "--quiet" ] ) == 1

    out = capsys.readouterr().out
    assert out.count( "worktree seat-damaged NOT EXAMINED: git cannot read its HEAD" ) == 1
    assert rest in out
    assert "every branch, worktree and pin was examined" not in out
