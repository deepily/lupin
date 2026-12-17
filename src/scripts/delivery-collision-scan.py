#!/usr/bin/env python3
"""
delivery-collision-scan.py — the delivery step, made loud.

Finds files that two or more lines of work edited, where neither edit has reached the target branch.

Notes:
    Why it exists:
    - A commit in a worktree moves nobody's tree but its author's.
    - So several engineers looked at a clean tree, saw no fix, and each wrote the same fix.

    Where it looks:
    - Every branch, the HEAD of every detached worktree, and every pin under refs/keep.
    - Fleet seats commit on detached heads, so the branch list alone shows none of their work.

    What one line of work is:
    - A tip with no descendant among the other tips. So a seat's stacked worktrees, and their pins, are one line.
    - An amended or rebased commit keeps its author date and subject, so both versions count as one change.
    - A change that was squashed, or amended with a new subject, counts as a new change.

    The trigger, at any age:
    - Two lines of work with undelivered edits to one file, where no line holds both edits.
    - Two seats editing one file on one morning is the collision case, so a filter for old commits would miss it.

    Why not `merge-base --is-ancestor`:
    - Lupin delivers epics by squash, which destroys ancestry, patch-id and subject at once.
    - Ancestry over-reported about 3x on the measured population, and nobody reads a scan that cries wolf.
    - So a commit is reported only once a line it added is confirmed absent from the target branch's tree.

    Filters must name what they excluded:
    - Branches crossing the 7-day boundary once dropped the count from 143 to 14 with nothing delivered.
    - So `_print_not_examined` states the exclusions on every run. Quote the window with any figure.

    Exit codes, three because two failure modes that want opposite remedies must not share one code:
    - 0 means scanned with no collision. 1 means a collision. 2 means refused, and never reads as clean.

    Worktree-safe:
    - The repo root comes from this file's location, never from $LUPIN_ROOT.
    - The helpers it imports can still come from another tree, when PYTHONPATH names one.
"""

import argparse
import subprocess
import sys
import time
from collections import Counter, defaultdict
from pathlib import Path

# Derived from THIS FILE, never from $LUPIN_ROOT — see the module docstring.
REPO_ROOT = Path( __file__ ).resolve().parents[ 2 ]
sys.path.insert( 0, str( REPO_ROOT / "src" ) )

from cosa.agents.shared.worktree_reaper import list_worktrees, main_worktree_branch
from cosa.utils.main_checkout import main_checkout_of

SEAT_TREES = ".claude/worktrees/"          # the folder a seat's tree is named inside
NAME_JOIN  = " = "                         # between the names of one commit, in a line's label

CODE_SUFFIXES = ( ".py", ".js", ".ts", ".tsx", ".jsx", ".sh" )

# A probe line must be long enough to be distinctive. A short added line ("import os",
# "return None") appears in hundreds of files and would report delivered content as
# present no matter which commit it came from.
MIN_PROBE_LINE = 45

# What an amend, a rebase and a cherry-pick all keep: the author date and the subject.
CHANGE_KEY = "%at %s"

# Opens a commit's field in NUL-separated `git log -z` output, where the other fields are file names.
# The -z matters: without it git quotes a name holding an accent or a quote mark, and the suffix test misses it.
COMMIT_MARK = "\x01"


def _git( *args, check=False ):
    """
    Run a git command in REPO_ROOT and return its stdout.

    Requires:
        - args form a valid git invocation

    Ensures:
        - returns stdout as str (empty string when git fails and check is False)
        - a byte that is not UTF-8 reads as the replacement character

    Raises:
        - subprocess.CalledProcessError when check is True and git exits non-zero
    """
    result = subprocess.run(
        [ "git", "-C", str( REPO_ROOT ), *args ],
        capture_output=True, text=True, encoding="utf-8", errors="replace"
    )
    if check and result.returncode != 0:
        raise subprocess.CalledProcessError( result.returncode, args, result.stdout, result.stderr )
    return result.stdout


def discover_tips( target, max_tip_age_days ):
    """
    Discover every commit that may head undelivered work, from git and never from a hand list.

    A population discovered from the artifact picks up tip number N+1 the day it is created.
    A hand-list silently stops watching everything added after it was written.

    Requires:
        - target is a branch name that exists
        - max_tip_age_days is a positive number

    Ensures:
        - returns ( inside, excluded, unread ); the first two are [ ( label, tip_unixtime, sha ), ... ]
        - unread names each worktree whose HEAD git lists and cannot read
        - the tips are the branches, the HEADs of detached worktrees and the pins under refs/keep
        - a pin on an annotated tag stands for the commit the tag names
        - a commit is listed once; its label joins all its names with NAME_JOIN, worktrees first
        - target itself is in neither list
        - `inside` holds tips newer than max_tip_age_days; `excluded` holds the rest

    Raises:
        - LookupError when git cannot name the main checkout or list its worktrees
        - subprocess.CalledProcessError when git cannot list the refs or read a tip

    Notes:
        - It returns what it excluded, because a collision on an excluded tip is invisible, not absent.
        - Dropping aged-out branches silently once turned an unchanged backlog into an apparent drain.
        - A worktree whose folder was deleted still counts until git prunes it, because its commits are still undelivered.
        - A tip's age is its commit date. Amending or rebasing renews it, and pinning does not.
    """
    cutoff = time.time() - max_tip_age_days * 86400
    main   = main_checkout_of( REPO_ROOT )
    trees  = list_worktrees( main ) if main is not None else []
    if not trees:
        # list_worktrees answers [] when git fails, and a working repo always lists its main checkout
        raise LookupError( "git could not list the worktrees, so the work on detached heads cannot be seen." )
    names  = defaultdict( list )
    unread = []
    for tree in trees:
        if tree[ "branch" ] is not None: continue
        name = tree[ "path" ].removeprefix( f"{main}/{SEAT_TREES}" )
        if tree[ "head" ] is None: unread.append( name )
        else: names[ tree[ "head" ] ].append( name )
    refs = _git( "for-each-ref", "refs/heads", "refs/keep", "--format=%(objectname) %(refname:short)", check=True )
    refs   = [ line.split( " ", 1 ) for line in refs.splitlines() ]
    peeled = _git( "rev-parse", *( f"{sha}^{{}}" for sha, _ in refs ), check=True ).split()
    for commit, ( _, name ) in zip( peeled, refs ):
        if name != target: names[ commit ].append( name )
    if not names: return [], [], unread

    inside   = []
    excluded = []
    for line in _git( "log", "--no-walk", "--format=%H %ct", *names, check=True ).splitlines():
        sha, tip = line.split()
        ( inside if int( tip ) >= cutoff else excluded ).append( ( NAME_JOIN.join( names[ sha ] ), int( tip ), sha ) )
    return inside, excluded, unread


def independent_tips( tips, target ):
    """
    Keep the tips that head their own line of work.

    Requires:
        - tips is a list of ( label, tip_unixtime, sha ); target names a commit that exists

    Ensures:
        - returns the tips, in order, that neither target nor another tip contains

    Raises:
        - subprocess.CalledProcessError when git cannot compare the commits
    """
    target_sha = _git( "rev-parse", f"{target}^{{commit}}", check=True ).strip()
    heads      = set( _git( "merge-base", "--independent", target_sha, *( sha for _, _, sha in tips ), check=True ).split() )
    return [ tip for tip in tips if tip[ 2 ] in heads - { target_sha } ]


def commit_file_map( branch, target ):
    """
    Every non-ancestor commit on branch, with its change key and the code files it touched.

    Uses one git invocation per branch, not one per commit.
    `git log --name-only` answers the same question in a single pass.

    Requires:
        - branch and target name commits that exist

    Ensures:
        - returns [ ( sha, change, [ path, ... ] ), ... ], merges excluded, code files only
        - change is the author date and subject, which an amend or a rebase keeps
        - a commit touching no code file is still returned, with an empty list

    Notes:
        - One subprocess per commit did not finish a 7-day window, with about 1,600 candidate commits.
        - Speed is not cosmetic, because a delivery check nobody waits for is a delivery check nobody runs.
        - Ancestry over-reports about 3x in this repo because of squash delivery.
        - So this is a pre-filter and never a verdict, and survivors go through `is_absent_from`.
    """
    out = _git(
        "log", "-z", "--no-merges", f"--format={COMMIT_MARK}%H {CHANGE_KEY}", "--name-only", branch, "--not", target, check=True
    )

    commits = []
    for field in out.split( "\0" ):
        if field.startswith( COMMIT_MARK ):
            sha, change = field.removeprefix( COMMIT_MARK ).split( " ", 1 )
            commits.append( ( sha, change, [] ) )
        elif field.endswith( CODE_SUFFIXES ):
            commits[ -1 ][ 2 ].append( field.removeprefix( "\n" ) )      # git puts a newline before a commit's first name
    return [ ( sha, change, sorted( set( files ) ) ) for sha, change, files in commits ]


def code_files_of( sha ):
    """
    The code files a commit touched.

    Requires:
        - sha names a commit that exists

    Ensures:
        - returns a sorted list of repo-relative paths ending in a CODE_SUFFIXES entry
    """
    out = _git( "show", "-z", "--name-only", "--format=", sha )
    return sorted( { name for name in out.split( "\0" ) if name.endswith( CODE_SUFFIXES ) } )


_ABSENCE_CACHE = {}


def is_absent_from( sha, target, path ):
    """
    Is this commit's contribution to `path` missing from target's tree?

    This is the one instrument with controls in both directions.
    Known-undelivered commits read absent, and known ancestors of the target read present.

    Requires:
        - sha names a commit that exists
        - target is a branch name that exists
        - path is repo-relative and touched by sha

    Ensures:
        - returns True when a long line sha added to path is not in target's copy
        - returns False when that line is present (delivered by some other route)
        - returns False when no probe line can be found, because unprobeable is not evidence of absence.
          Silence is the safe direction for a check that must not cry wolf.
        - a path that target does not have reads absent, and a path that sha does not touch has no probe line

    Raises:
        - subprocess.CalledProcessError when git cannot read the commit or target's copy

    Notes:
        - A line holding a byte that is not UTF-8 is no probe, because it was not decoded exactly.
        - Ancestry, patch-id and subject-matching each failed one direction, because delivery here is by squash.
        - Results are memoised per ( sha, path ).
        - One commit touches many contested files, so the naive loop asked about 17x more questions than exist.
        - The `git grep` is scoped to the path, not run over the whole tree, and is about 30x faster per call.
        - That is also the more correct question: whether the content landed in that file, not somewhere in the repo.
    """
    key = ( sha, path )
    if key in _ABSENCE_CACHE: return _ABSENCE_CACHE[ key ]

    verdict = False
    diff    = _git( "show", sha, "--", path, check=True )
    for line in diff.splitlines():
        if not line.startswith( "+" ) or line.startswith( "+++" ): continue
        probe = line[ 1: ]
        if len( probe ) <= MIN_PROBE_LINE or "\ufffd" in probe: continue
        # `git grep -q` answers in its EXIT CODE, which _git discards, so this call
        # is made directly rather than through the helper.
        hit = subprocess.run(
            [ "git", "-C", str( REPO_ROOT ), "grep", "-qF", "--", probe, target, "--", path ],
            capture_output=True, text=True, encoding="utf-8", errors="replace"
        )
        # 1 means no match, but git also answers 1 for a file it could not read, and then it prints an error
        if hit.returncode > 1 or hit.stderr.strip():
            raise subprocess.CalledProcessError( hit.returncode, ( "grep", target, path ), hit.stdout, hit.stderr )
        verdict = hit.returncode != 0
        break

    _ABSENCE_CACHE[ key ] = verdict
    return verdict


def find_rivals( by_change ):
    """
    Keep the changes to one file that some other line of work does not hold.

    Requires:
        - by_change maps a change key to [ ( label, sha ), ... ], one entry per line of work holding it

    Ensures:
        - returns the part of by_change whose holders share no line with another change's holders
        - returns {} when one line holds every change, or each pair of changes meets in some line
    """
    holders = { change: { label for label, _ in entries } for change, entries in by_change.items() }
    return {
        change: entries for change, entries in by_change.items()
        if any( holders[ change ].isdisjoint( other ) for other in holders.values() )
    }


def scan( target, max_tip_age_days, deadline_seconds=None, progress=None, mine=None ):
    """
    Find files carrying undelivered edits from more than one line of work.

    Requires:
        - target is a branch name that exists
        - mine is None or one name of a tip: a branch, a detached worktree or a pin

    Ensures:
        - returns ( collisions, stats ) where collisions maps
          path -> [ ( label, sha ), ... ] with at least two distinct labels
        - a change is delivered when target holds its content or a rewritten copy of it
        - stats carries the denominators this scan actually covered
        - stats "mine" holds the labels of the lines that contain a tip named mine, none when target contains them all
        - a branch and a worktree can share a name; two lines with one label get their tip's sha added to it

    Raises:
        - LookupError when discovery is vacuous, with zero tips or zero candidate commits.
          An empty scan passes every per-item check, so it must refuse.
        - LookupError when mine names no tip, or any tip outside the window, because its collisions cannot be told
        - TimeoutError when deadline_seconds elapses mid-probe. A partial scan is not a clean scan.
          It has looked at some of the corpus and none of the rest. Reporting its findings as
          complete is the same substitution this script exists to stop. It refuses and says how far it reached.
        - subprocess.CalledProcessError when git cannot answer, for example when target does not exist
    """
    started = time.time()
    inside, aged, unread = discover_tips( target, max_tip_age_days )
    if not inside:
        raise LookupError(
            f"discovered ZERO branches, worktrees or pins with a tip inside {max_tip_age_days} days. "
            "Nothing was scanned; this is not an all-clear."
        )
    mine_tips = [ sha for label, _, sha in inside if mine in label.split( NAME_JOIN ) ]
    if any( mine in label.split( NAME_JOIN ) for label, _, _ in aged ):
        raise LookupError( f"--mine {mine} has a tip older than {max_tip_age_days} days. Raise --max-tip-age-days." )
    if mine is not None and not mine_tips:
        raise LookupError( f"--mine {mine} names no branch, detached worktree or pin other than the target." )

    lines    = independent_tips( inside, target )
    uses     = Counter( label for label, _, _ in lines )
    lines    = [ ( f"{label} @ {sha}" if uses[ label ] > 1 else label, tip, sha ) for label, tip, sha in lines ]
    excluded = [ tip for tip in independent_tips( inside + aged, target ) if tip in aged ]

    # one row per commit per line of work holding it, built from the ancestry pre-filter
    rows = [
        ( label, sha, change, paths )
        for label, _tip, tip_sha in lines
        for sha, change, paths in commit_file_map( tip_sha, target )
    ]
    if not rows:
        raise LookupError(
            f"{len( inside )} branches, worktrees and pins discovered but ZERO candidate commits. "
            "Nothing was scanned; this is not an all-clear."
        )

    # A rewritten copy is committed no earlier than the change was authored, so older history cannot hold one.
    oldest    = min( int( change.split( " ", 1 )[ 0 ] ) for _, _, change, _ in rows )
    rewritten = set( _git( "log", "--no-merges", f"--since={oldest}", f"--format={CHANGE_KEY}", target, check=True ).split( "\n" ) )

    # file -> { change -> [ ( label, sha ), ... ] }
    touch = defaultdict( lambda: defaultdict( list ) )
    for label, sha, change, paths in rows:
        if change in rewritten: continue
        for path in paths:
            touch[ path ][ change ].append( ( label, sha ) )

    # Contested by the cheap instrument. Only these get the expensive content probe —
    # filter first, probe the survivors.
    contested = { path: rivals for path, by_change in touch.items() if ( rivals := find_rivals( by_change ) ) }

    collisions = {}
    probed     = 0
    for n_done, ( path, rivals ) in enumerate( sorted( contested.items() ), start=1 ):
        if deadline_seconds is not None and time.time() - started > deadline_seconds:
            raise TimeoutError(
                f"deadline of {deadline_seconds}s reached after {n_done - 1} of "
                f"{len( contested )} contested files. A PARTIAL scan is not a clean scan."
            )
        if progress is not None and n_done % 25 == 0:
            progress( f"  ... {n_done}/{len( contested )} contested files probed "
                      f"({probed} probes, {len( collisions )} confirmed)" )

        surviving = {}
        for change, entries in rivals.items():
            # every version must be absent: an old version outlives the delivery of the final one
            verdicts = [ is_absent_from( sha, target, path ) for _, sha in entries ]
            probed  += len( verdicts )
            if all( verdicts ): surviving[ change ] = entries
        confirmed = find_rivals( surviving )
        if confirmed: collisions[ path ] = sorted( entry for entries in confirmed.values() for entry in entries )

    mine_lines = {
        label for label, _, tip_sha in lines
        if mine_tips and not set( mine_tips ).isdisjoint( _git( "rev-list", tip_sha, "--not", target, check=True ).split() )
    }

    stats = {
        "mine"              : mine_lines,
        "tips"              : len( inside ),
        "lines"             : len( lines ),
        "candidate_commits" : len( { sha for _, sha, _, _ in rows } ),
        "rewritten"         : len( { sha for _, sha, change, _ in rows if change in rewritten } ),
        "files_touched"     : len( touch ),
        "contested_cheap"   : len( contested ),
        "content_probed"    : probed,
        "collisions"        : len( collisions ),
        # NOT a denominator of what was scanned — a denominator of what was NOT.
        # Carried so main() can say so on every run, clean ones included.
        "unread_trees"      : unread,
        "excluded_by_age"   : len( excluded ),
        "excluded_tips"     : sorted( ( ( label, tip ) for label, tip, _ in excluded ), key=lambda lt: -lt[ 1 ] ),
    }
    return collisions, stats


def _print_not_examined( stats, max_tip_age_days, now=None, cap=20 ):
    """
    Say what the age filter did not look at, before anyone reads what it found.

    This prints on every run, clean ones included, and the lines of work are named, most recent tip first.

    Requires:
        - stats carries "excluded_by_age", "excluded_tips" and "unread_trees"

    Ensures:
        - prints one line for each worktree whose HEAD git cannot read
        - prints exactly one more line when nothing was excluded by age, so silence never means
          "the filter did not run"; it says every tip was examined only when that is true
        - never prints more than `cap` names, and says how many it withheld

    Notes:
        - A count that falls from aging out looks like one that falls from delivery, and the delivery reading is the flattering one.
        - Naming the count alone is not enough, because an unnamed count is the easiest thing in a report to wave at.
        - A line that aged out an hour ago is likelier to be live work than one that aged out in March.
    """
    for name in stats[ "unread_trees" ]:
        print( f"  ⚠️ worktree {name} NOT EXAMINED: git cannot read its HEAD. A collision on it is INVISIBLE, not absent." )

    n = stats[ "excluded_by_age" ]
    if not n:
        rest = "the other branches, worktrees and pins were" if stats[ "unread_trees" ] else "every branch, worktree and pin was"
        print( f"  0 lines of work excluded by age — {rest} examined at {max_tip_age_days}d" )
        return

    now = time.time() if now is None else now
    print( f"  ⚠️ {n} lines of work NOT EXAMINED (tip older than {max_tip_age_days}d). "
           "A collision on these is INVISIBLE, not absent:" )
    shown = stats[ "excluded_tips" ][ :cap ]
    for name, tip in shown:
        print( f"      {name}  ({( now - tip ) / 86400:.1f}d)" )
    if n > len( shown ):
        print( f"      … and {n - len( shown )} more — raise --max-tip-age-days to examine them" )


def main( argv=None ):
    """
    Report delivery collisions and exit 0 / 1 / 2.

    Ensures:
        - prints its own denominators on every run, clean or not
        - exit 0 no collision, 1 collision, 2 refused: nothing scanned, or git or the deadline stopped it
    """
    parser = argparse.ArgumentParser( description=__doc__.splitlines()[ 1 ] )
    parser.add_argument( "--target", default=None,
                         help="the branch work is delivered INTO (default: the branch of the main checkout)" )
    parser.add_argument( "--max-tip-age-days", type=float, default=7.0,
                         help="ignore branches, worktrees and pins whose tip commit is older than this" )
    parser.add_argument( "--mine", default=None,
                         help="only fail when the line of work holding THIS branch, worktree or pin is a colliding party" )
    parser.add_argument( "--deadline-seconds", type=float, default=300.0,
                         help="refuse (exit 2) rather than return a PARTIAL scan" )
    parser.add_argument( "--quiet", action="store_true", help="suppress progress lines" )
    args = parser.parse_args( argv )

    progress = None if args.quiet else ( lambda m: print( m, file=sys.stderr, flush=True ) )

    try:
        target = args.target
        if target is None:
            main_root = main_checkout_of( REPO_ROOT )
            target    = main_worktree_branch( list_worktrees( main_root ) ) if main_root is not None else None
        if target is None:
            raise LookupError(
                "no --target given, and the main checkout is on no branch or git could not list the worktrees. "
                "Pass --target <branch>."
            )
        collisions, stats = scan(
            target, args.max_tip_age_days,
            deadline_seconds=args.deadline_seconds, progress=progress, mine=args.mine
        )
    except subprocess.CalledProcessError as failure:
        print( f"REFUSED: git {failure.cmd[ 0 ]} failed: {failure.stderr.strip()}", file=sys.stderr )
        print( "exit 2 — the scan could not finish. Do not read this as a clean run.", file=sys.stderr )
        return 2
    except LookupError as refusal:
        print( f"REFUSED: {refusal}", file=sys.stderr )
        print( "exit 2 — nothing was scanned. Do not read this as a clean run.", file=sys.stderr )
        return 2
    except TimeoutError as refusal:
        print( f"REFUSED: {refusal}", file=sys.stderr )
        print( "exit 2 — the scan is INCOMPLETE. Raise --deadline-seconds or narrow "
               "--max-tip-age-days; do not read this as a clean run.", file=sys.stderr )
        return 2

    # A scan that cannot state its own denominator is telling you about its corpus,
    # not about your code — so print it whether or not anything was found.
    print( f"delivery collision scan — target {target}" )
    print( "  branches, worktrees and pins {tips} · lines of work {lines} · candidate commits {candidate_commits} "
           "({rewritten} already delivered as a rewritten copy) · code files {files_touched}".format( **stats ) )
    print( "  contested (cheap) {contested_cheap} · content-probed {content_probed} · "
           "CONFIRMED {collisions}".format( **stats ) )
    _print_not_examined( stats, args.max_tip_age_days )

    reportable = collisions
    if args.mine is not None:
        reportable = {
            p: v for p, v in collisions.items()
            if any( label in stats[ "mine" ] for label, _ in v )
        }
        print( f"  filtered to collisions involving {args.mine}: {len( reportable )}" )

    if not reportable:
        return 0

    print()
    print( "🔴 UNDELIVERED EDITS FROM MORE THAN ONE LINE OF WORK ON ONE FILE:" )
    for path in sorted( reportable ):
        print( f"  {path}" )
        for label, sha in reportable[ path ]:
            print( f"      {sha[ :8 ]}  {label}" )
    print()
    print( "Each of these is somebody's finished work that has not reached anyone's tree." )
    print( "Deliver them, or read the other line's commit before you write the same fix again." )
    return 1


if __name__ == "__main__":
    sys.exit( main() )
