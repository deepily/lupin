"""
Host-side orchestration for manager-spawned headless reviewer sessions.

A "manager" Claude Code persona (e.g. Tiberius) calls the cosa-voice MCP tools
`spawn_sessions` / `dismiss_sessions` / `list_spawned_sessions`; those thin
@mcp.tool wrappers delegate to the pure-ish functions here. This module is the
testable brain: it renders the task brief, builds the headless spawn invocation,
enforces the spawn cap, records lineage to a per-manager manifest, and reaps.

Design notes:
    - The cosa-voice MCP server runs HOST-side (stdio subprocess of `claude`),
      so it — and this module — can run `tmux`/scripts. A container REST
      endpoint could not. See src/rnd/v0.1.7/2026.05.28-manager-spawned-reviewers.md.
    - Lineage is tracked in a manifest file keyed by the manager's session_id
      (`<SESSION_DIR>/spawned-<manager>.json`), written by the spawner at spawn
      time. This sidesteps the race where a freshly-spawned child's bridge file
      does not yet exist when spawn returns. `dismiss_sessions` reconciles the
      manifest against live tmux (kill-session is idempotent).
    - All side effects (subprocess, clock) are injected so the logic is unit
      testable to 100% without launching real tmux sessions or `claude`.

See: src/rnd/v0.1.7/2026.05.28-manager-spawned-reviewers.md
"""

import json
import os
import subprocess
import time
from pathlib import Path
from typing  import Any, Callable, Dict, List, Optional, Tuple

from lupin_mcp.persona_normalization import persona_slug
from lupin_mcp import fleet_size_cap
from lupin_mcp import respin_credit
from lupin_mcp import skeleton_crew
from lupin_mcp import reap_memento
from lupin_mcp import reap_branch
from lupin_mcp import worker_voice_mode
from lupin_mcp import run_profile as run_profile_mod
from cosa.agents.shared import seat_teardown
from lupin_cli.claude_code.hooks.lib.sessions_dir import sessions_dir, iter_bridge_paths
from lupin_cli.claude_code.hooks.lib.persona_name_hold import write_name_holds
from cosa.agents.utils.sender_id import detect_project
from cosa.utils.main_checkout import main_checkout_of, run_git
from cosa.utils.worktree_venv import provision_worktree_venv
from cosa.utils.worktree_artifacts import provision_worktree_artifacts
from cosa.utils.model_spec import resolve_model
from cosa.utils.seat_worktree  import provision_seat_worktree, drift_disclosure


# Default ceiling on concurrent reviewers a single manager may spawn. Overridden
# at the call site by the INI key `cc session spawn max reviewers`.
DEFAULT_SPAWN_CAP = 8

# The default `project`. Named rather than repeated as a literal so the refusal
# message in spawn_sessions cannot drift from the value it describes — a message
# telling a caller what omitting the argument actually does has to read the same
# constant the signature does, or it goes wrong the day someone changes one of
# them (row 1cf6c918).
DEFAULT_SPAWN_PROJECT = "lupin"

# Directory holding session bridge + manifest files (mirrors session_bridge.py).
# Row 8ccc20ab — derived from the one seam (see
# lupin_cli/claude_code/hooks/lib/sessions_dir.py).
SESSION_DIR = sessions_dir()

# ── Persona-state vocabulary for the spawn roster (row 6f8fd858) ──────────────
#
# The roster's liveness axis (`alive`/`status`) answers "is this tmux session
# up?". It does NOT answer "who is sitting in it?" — the persona is written by
# the CHILD's SessionStart into the child's own bridge file, long after the
# PARENT wrote the manifest row. These four values are the identity axis, and
# they exist so that a caller can never read a green liveness row as an answer
# to the identity question.
#
# The critical distinction is between the last two: a child that BOOTED and got
# no persona is a different animal from a child whose bridge is simply not on
# disk yet (or never will be). Collapsing them into one reassuring word is the
# defect this vocabulary exists to prevent.
PERSONA_STATE_ALLOCATED = "allocated"           # bridge found, voice_persona names a persona
PERSONA_STATE_NONE      = "none"                # bridge found, voice_persona explicitly null — booting, or booted and got nothing
PERSONA_STATE_UNKNOWN   = "unknown_no_bridge"   # no bridge matches — mid-spawn RACE *or* dead SessionStart, AMBIGUOUS
PERSONA_STATE_UNREADABLE= "unreadable"          # bridge found, voice_persona present but malformed — instrument failure, not absence

# Measured on a live spawn, 2026-07-21 (row 6f8fd858 verification). A HEALTHY
# child walks all three of the first states in about a second:
#     t+0.00s  unknown_no_bridge   parent wrote the seat; child has written nothing
#     t+0.77s  none                bridge on disk, voice_persona still null
#     t+1.02s  allocated           persona named (Tiberius)
# So NEITHER "unknown_no_bridge" NOR "none" is a failure verdict on its own —
# both are normal for a child that is one second old, and both are damning for a
# child that is forty minutes old. This is exactly why `age_seconds` is reported
# next to the state and why the state itself never editorializes: the STATE says
# what is on disk, the AGE is the evidence, and the caller draws the conclusion.
# An instrument that guessed here would be repeating the row's original sin in a
# new place — asserting a verdict it cannot actually establish.
#
# ⚠️ SCOPE OF THIS REPAIR — stated so it is not mistaken for more than it is.
# A persona-less session is inconsistently visible across the identity-bearing
# surfaces, and they disagree with each other. Measured 2026-07-21 on ONE live
# session (cc-author-mr-radio-3), simultaneously:
#     list_spawned_sessions   said alive:true / status:"live"      → healthy
#     dm_send                 said recipient_unresolved/inactive,
#                             listing 7 live peers and omitting it → gone
#     the bridge-scan path    found no bridge for it               → nothing
# Three surfaces, three different answers, one session, no shared source of
# truth. THIS CHANGE REPAIRS ONLY THE FIRST. The DM resolver's blindness is a
# separate defect on a separate path and is NOT fixed here; do not read a
# now-honest roster as evidence that the other surfaces agree with it.


# ── Subprocess runner (injectable) ───────────────────────────────────────────

def default_runner( argv: List[ str ], env: Optional[ Dict[ str, str ] ] = None ) -> "subprocess.CompletedProcess":
    """
    Real subprocess runner: run argv, capture output, never raise on non-zero.

    Requires:
        - argv is a non-empty list of strings
        - env is a dict of env overrides or None (None → inherit os.environ)

    Ensures:
        - Returns the CompletedProcess (returncode/stdout/stderr captured as text)
        - Never raises on a non-zero exit (check returncode at the call site)
        - A 30s timeout guards against a hung spawn

    Args:
        argv: command + args
        env:  full environment for the child (None → inherit)

    Returns:
        subprocess.CompletedProcess
    """
    return run_git( argv, timeout=30, env=env )


# ── Prompt rendering ──────────────────────────────────────────────────────────

def render_task_prompt(
    template     : str,
    tokens       : Optional[ Dict[ str, Any ] ] = None,
    seed_memento : Optional[ str ]              = None
) -> str:
    """
    Substitute {token} placeholders in a task template, optionally prepending a
    seed memento for author narrative continuity.

    Requires:
        - template is a string (may contain {role} {section} {scope_sentence}
          {cascade_name} {parent_topic} {manager_session_id} placeholders)
        - tokens is a dict of name→value or None
        - seed_memento is a string or None. 🔴 EITHER A BLOB OR A PATH — see the
          note under Args; this line used to say "blob" while the MCP tool's said
          "path/ref", and both described the same code (row 75b36135)

    Ensures:
        - Each "{name}" occurrence whose name is in tokens is replaced by str(value)
        - Unknown placeholders are left intact (no KeyError — uses plain replace,
          not str.format, so stray braces in the template never raise)
        - When seed_memento is non-empty, it is APPENDED after the task as a
          trailing "Prior context (memento)" reference appendix — the task leads
          as the immediate actionable directive so a large memento never buries
          the instruction (Rick's directive 2026-05-28: append, not prepend)
        - Returns the rendered string; never raises

    Args:
        template: the task template
        tokens: placeholder substitutions
        seed_memento: optional prior context to append as a reference. It is
            appended VERBATIM and is never read, resolved or validated here, so it
            may be EITHER of two things and this function cannot tell them apart:

              · a prior-context BLOB — the memento's content
              · a PATH to a memento record — which is what CLAUDE.md's re-spin
                ladder tells the fleet to pass, and what the child then opens itself

            🔴 THE TWO DOCSTRINGS USED TO DISAGREE (row 75b36135, 2026-09-05). This
            one said "blob"; the MCP `spawn_sessions` tool said "path/ref". Both
            described the SAME code, so the split was never a behaviour difference —
            it was one caller reading one contract and another caller reading the
            other, with nothing able to tell them they had picked differently.

            ⚠️ AND THE PATH FORM IS THE ONE THAT WAS UNGUARDED. Every test pinned the
            blob side; ZERO passed a path-shaped value, so the contract the fleet is
            INSTRUCTED to use was watched by nothing. Closed by
            src/tests/unit/test_seed_memento_accepts_a_path_not_only_a_blob.py.

            MEASURED, so the path half is not merely asserted: a census of 1,660
            transcripts found 270 carrying the seed heading, 130 of them with an
            ABSOLUTE path, and every one of those 130 children opened a memento file.
            ⇒ a DOCUMENTATION defect, not the silent-wrong-seed failure it looked like.
            ⚠️ Two limits kept rather than rounded off: 103 relative-path seeds and 31
            unparsed bodies were NOT measured, so 130 is a FLOOR on that population;
            and "opened" is not "used what it read" — the nonce arm that would answer
            the second question has never run.

            ⚠️ The heading this is appended under says "your earlier work on this",
            which asserts CONTENT while the body may be a filename. Recorded on the row
            as an open tidiness question, NOT a proposed change: it cost nothing
            measurable across those 130 cases.

    Returns:
        str: the rendered task prompt
    """
    rendered = template
    for name, value in ( tokens or {} ).items():
        rendered = rendered.replace( "{" + name + "}", str( value ) )

    if seed_memento and seed_memento.strip():
        rendered = (
            f"{rendered}\n\n"
            "# Prior context (memento — your earlier work on this, for reference)\n"
            f"{seed_memento.strip()}"
        )
    return rendered


# ── Persona-chain transport ───────────────────────────────────────────────────

def persona_chain_csv( persona_preference ) -> Optional[ str ]:
    """
    Normalize a spawn persona_preference (str | list | None) into the CSV
    form carried by the COSA_VOICE_PERSONA_CHAIN child env var.

    Requires:
        - persona_preference is a str, a list, or None

    Ensures:
        - Returns the stripped string when persona_preference is a non-empty
          string (already CSV or a single name — passed through verbatim)
        - Returns a comma-joined string of stripped non-empty string items
          when persona_preference is a list (non-string items skipped)
        - Returns None for None, empty/whitespace input, an empty list, or
          any other type — callers omit the env var entirely in that case
        - Never raises

    Examples:
        "Rio"                       → "Rio"
        "Rio, Krishna ,*"           → "Rio, Krishna ,*"   (server-side parser strips)
        [ "Rio", "Krishna", "*" ]   → "Rio,Krishna,*"
        '["Rio", "Krishna", "*"]'   → "Rio,Krishna,*"     (JSON-array STRING, row e071e834)
        [] / None / "   " / 42      → None
    """
    if isinstance( persona_preference, str ):
        stripped = persona_preference.strip()
        if not stripped:
            return None
        # PRODUCER NORMALIZE (row e071e834, fix part 2 — defense in depth). A caller
        # that passes a STRINGIFIED list (json.dumps(list) → '["Rio","Krishna","*"]')
        # must NOT be forwarded verbatim: downstream that JSON-array string mangles in
        # parse_persona_chain and kills the `*` wildcard (→ 409 → nameless seat). Part 1
        # made the parser tolerate the JSON form; this normalizes it at the SOURCE so
        # the parser is not the only line of defense. If the string parses as a JSON
        # list, emit clean CSV exactly like a real list input; a non-JSON string is the
        # intended bare-CSV form and passes through unchanged.
        if stripped.startswith( "[" ):
            try:
                decoded = json.loads( stripped )
            except ( ValueError, TypeError ):
                decoded = None
            if isinstance( decoded, list ):
                items = [ item.strip() for item in decoded if isinstance( item, str ) and item.strip() ]
                return ",".join( items ) if items else None
        return stripped
    if isinstance( persona_preference, list ):
        items = [ item.strip() for item in persona_preference if isinstance( item, str ) and item.strip() ]
        return ",".join( items ) if items else None
    return None


# ── Spawn invocation construction ─────────────────────────────────────────────

def build_spawn_argv(
    script_path  : str,
    session_name : str,
    task_prompt  : str,
    dry_run      : bool = False,
    claude_args  : Optional[ List[ str ] ] = None,
    work_dir     : Optional[ str ] = None
) -> List[ str ]:
    """
    Build the argv for one headless spawn of start-cc-with-tmux.sh.

    Requires:
        - script_path is the path to start-cc-with-tmux.sh
        - session_name is a non-empty unique tmux session name
        - task_prompt is the rendered brief
        - claude_args is a list of pass-through claude args or None

    Ensures:
        - Returns ["bash", script_path, "--headless", (--dry-run?),
          (--work-dir <dir>?), session_name, *claude_args, "--prompt", task_prompt]
        - --dry-run is included iff dry_run is True
        - --work-dir is included iff work_dir is truthy. It sets the child's cwd,
          and therefore its CLAUDE.md and git identity (the WORK axis, row
          697a85fe). Omitted ⇒ the child inherits the caller's cwd, as before.
          It never affects the venv or PYTHONPATH, which stay pinned to lupin.
        - Never raises

    Args:
        script_path: path to the spawn script
        session_name: tmux session name
        task_prompt: rendered brief
        dry_run: include --dry-run
        claude_args: extra args forwarded to claude

    Returns:
        list[str]: argv
    """
    argv = [ "bash", script_path, "--headless" ]
    if dry_run:
        argv.append( "--dry-run" )
    if work_dir:
        argv.extend( [ "--work-dir", work_dir ] )
    argv.append( session_name )
    if claude_args:
        argv.extend( claude_args )
    argv.extend( [ "--prompt", task_prompt ] )
    return argv


# ── Manifest (lineage) persistence ────────────────────────────────────────────

def _manifest_path( manager_session_id: str, session_dir: Path = SESSION_DIR ) -> Path:
    """Path to the spawn manifest for a given manager session_id."""
    safe = "".join( c if c.isalnum() or c in "-_" else "_" for c in manager_session_id )
    return session_dir / f"spawned-{safe}.json"


def _read_manifest( path: Path ) -> List[ Dict[ str, Any ] ]:
    """
    Read a spawn manifest; return [] when absent or unreadable.

    Ensures:
        - Returns the list of spawn records, or [] on missing/corrupt file
        - Never raises
    """
    try:
        with open( path ) as f:
            data = json.load( f )
        return data if isinstance( data, list ) else []
    except ( FileNotFoundError, json.JSONDecodeError, OSError ):
        return []


def _write_manifest( path: Path, records: List[ Dict[ str, Any ] ] ) -> bool:
    """
    Write a spawn manifest atomically-ish; return success.

    Ensures:
        - Parent dir is created if missing
        - Returns True on success, False on OSError (never raises)
    """
    try:
        path.parent.mkdir( parents=True, exist_ok=True )
        with open( path, "w" ) as f:
            json.dump( records, f, indent=2 )
        return True
    except OSError:
        return False


# ── Orchestration ─────────────────────────────────────────────────────────────

def venv_alarm( provisioning ):
    """
    A one-line, top-level alarm when a spawn's seat could not be given an interpreter.

    WHY A SEPARATE TOP-LEVEL FIELD rather than leaving the verdict in the nested
    result: the reap learned this the hard way (row 3b0c5f90). Its per-seat memento
    verdicts were honest and nested, and managers missed them, because a caller reads
    the top of a result. A provisioning failure only discoverable by opening a
    sub-dict is a failure that reports as success.

    Requires:
        - provisioning is the dict returned by provision_worktree_venv, or None

    Ensures:
        - returns None when the seat has a usable interpreter, or when there was
          nothing to provision (no work_dir, no script, or the main checkout) — the
          field appears only when it means something
        - returns a single human-readable line naming the target and the reason
          otherwise
        - never raises

    Returns:
        str | None
    """
    if not provisioning or provisioning.get( "status" ) != "failed": return None
    return (
        f"the spawned seat's tree {provisioning.get( 'target' )} has no usable .venv "
        f"(exit {provisioning.get( 'exit_code' )}): {provisioning.get( 'detail' )} "
        f"- it will fail unit tests that a provisioned tree passes"
    )


def artifact_alarm( provisioning ):
    """
    A one-line, top-level alarm when a seat's tree did not get its borrowed artifacts.

    WHY THIS IS NOT A CLAUSE INSIDE `venv_alarm` (row dde8b87a). The two answer
    different questions and they failed independently for months: a tree can have a
    perfectly good interpreter and still be unable to run a single `.test.ts`. Folding
    them together would put two claims behind one field, and the whole point of this row
    is that `INTERPRETER OK` was read as a claim about the tree when it was only ever a
    claim about the interpreter.

    ⚠️ SOURCE_ABSENT IS NOT AN ALARM. A main checkout that never ran `npm install` has
    nothing to lend; that is the operator's business and not a provisioning failure.
    Alarming on it would make this fire on every spawn on a fresh box, and an alarm that
    fires always is an alarm nobody reads.

    Requires:
        - provisioning is the dict returned by provision_worktree_artifacts, or None

    Ensures:
        - returns None when there is nothing wrong, or when there was nothing to
          provision (no work_dir, no script, or the main checkout) — the field appears
          only when it means something, same contract as venv_alarm
        - returns a single human-readable line naming the target, the exit code and the
          artifacts that did not land otherwise
        - never raises

    Returns:
        str | None
    """
    if not provisioning or provisioning.get( "status" ) != "failed": return None
    artifacts = provisioning.get( "artifacts" ) or {}
    unlanded  = sorted( rel for rel, outcome in artifacts.items() if outcome == "REFUSED" )
    named     = ", ".join( unlanded ) if unlanded else "nothing reported"
    return (
        f"the spawned seat's tree {provisioning.get( 'target' )} did not get its "
        f"borrowed artifacts ({named}, exit {provisioning.get( 'exit_code' )}) "
        f"- a TypeScript run there will die naming a package, not a tree"
    )


def placement_alarm( provisioning ):
    """
    A one-line, top-level alarm when a spawn puts a seat in the SHARED MAIN CHECKOUT.

    WHY THIS IS NOT A CLAUSE INSIDE `venv_alarm`. Exit 3 from the part-1 script carries
    two facts at once: provisioning has nothing to do (benign, correct), and the seat is
    standing in the tree the whole fleet shares (not benign). Folding the second into a
    field named for the venv is the defect this closes, one level up — the only text a
    caller ever saw was the script's own `detail`, which is a sentence about a venv, so
    a careful operator read it as one. Measured 2026-09-02: two workers landed in the
    main checkout and one wrote to it during a live 14-minute tier run. A separate field
    names the right subject; `venv_alarm` stays about venvs and keeps returning None
    here, because there is genuinely no venv problem.

    Requires:
        - provisioning is the dict returned by provision_worktree_venv, or None

    Ensures:
        - returns None unless the seat landed in the main checkout — the field appears
          only when it means something, same contract as venv_alarm
        - returns a single human-readable line naming the tree and saying plainly that
          it is the shared main checkout, otherwise
        - never raises

    Returns:
        str | None
    """
    if not provisioning or provisioning.get( "status" ) != "main_repo": return None
    return (
        f"the spawned seat landed in {provisioning.get( 'target' )}, which is the "
        f"SHARED MAIN CHECKOUT and not an isolated worktree - anything it edits or runs "
        f"there is visible to every other seat on this repo"
    )


def _alarming_seat( seat_verdicts ):
    """
    The ONE seat the top-level fields describe.

    🔴 WHY ONE SEAT AND NOT A MIX (Rachel, reviewing 2026-09-03). The first cut of this
    reported `venv_provisioning` from seat 0 while both alarms came from the first
    ALARMING seat. A caller reading the pair together got a verdict about one seat and
    an alarm about another, with nothing in the payload saying they were different
    seats. That is a confident answer to a question nobody asked — the same defect the
    per-seat rows exist to remove, re-created one level up in the summary.

    Requires:
        - seat_verdicts is the per-seat list built in the spawn loop

    Ensures:
        - returns the first seat with something wrong, so the summary describes the seat
          a reader needs to look at
        - falls back to the first seat when every seat is clean, so the shape of the
          payload does not change on a healthy spawn
        - returns None for an empty list
        - never raises
    """
    for verdict in seat_verdicts:
        if ( venv_alarm( verdict.get( "venv" ) )
             or placement_alarm( verdict.get( "venv" ) )
             or artifact_alarm( verdict.get( "artifacts" ) ) ):
            return verdict
    return seat_verdicts[ 0 ] if seat_verdicts else None


def _first_alarm( seat_verdicts, key, render ):
    """
    The first seat verdict that has something to say, or None.

    WHY FIRST AND NOT ALL (row 9d654899). These two fields exist because a caller reads
    the TOP of a result and misses a nested dict — they are a flag, not a report. One
    line naming one seat is enough to send a reader to `seat_worktrees`, where every
    seat is listed. Concatenating N alarms would recreate the wall of text that made
    the reap's nested verdicts unreadable.

    Requires:
        - seat_verdicts is a list of per-seat dicts; key names the sub-dict to render
        - render is venv_alarm or placement_alarm

    Ensures:
        - returns the first non-None rendering, or None when every seat is clean
        - an empty list returns None
        - never raises
    """
    for verdict in seat_verdicts:
        line = render( verdict.get( key ) )
        if line is not None:
            return line
    return None


def _resolve_project_root( project ):
    """
    Resolve a project NAME to its repository root on this host (row 697a85fe).

    THE WORK AXIS ONLY. What this returns becomes the child's cwd — hence its
    CLAUDE.md and git identity. It is never used to pick a venv, a PYTHONPATH or
    a hook path; those stay pinned to lupin (the PLATFORM axis), because a child
    booted on another repo's venv cannot import fastmcp and so cannot DM, set a
    topic, or be reaped.

    Requires:
        - project is a project name, or None

    ⚠️ A WORKTREE IS NOT A SIBLING OF ITS PEERS (row 1cf6c918). This used to derive
    the projects directory as `parent( LUPIN_ROOT )`, which holds only while
    LUPIN_ROOT is a top-level checkout. In a git worktree LUPIN_ROOT is something
    like `<repo>/.claude/worktrees/<name>`, so that parent is `.../worktrees` — a
    directory with no project in it — and EVERY name resolved to None. Since
    `project` defaults to "lupin", that refused every spawn a worktree manager
    could make. Measured 2026-08-24 through the live entry point in a real
    worktree, not inferred from the failing tests: `project` omitted raised, and
    only an explicit `project=None` got through.

    So ask git where the main checkout is instead of guessing from a path shape.
    `--git-common-dir` points at the ONE `.git` all worktrees share; its parent is
    the main checkout and that checkout's parent is the projects directory. The
    path guess stays as a fallback for when git cannot answer (not a repo, no git
    binary), so nothing gets worse anywhere this already worked.

    Requires:
        - project is a project name, or None

    Ensures:
        - returns None for a falsy project (caller inherits its own cwd, the
          prior behaviour)
        - resolves the alias map first, so both "plan" and "planning-is-prompting"
          reach the same root
        - the CALLER'S OWN project name resolves to the CALLER'S OWN root — the
          worktree itself when it is in one. Isolation is the reason a manager is
          working in a worktree; sending its workers to the main checkout would
          quietly undo it. In a top-level checkout this returns the same path the
          sibling search already did, so it changes nothing there
        - any OTHER project resolves to a sibling of the MAIN CHECKOUT whose name
          matches and which contains a `.git` entry (a file in a worktree, a
          directory in a checkout — both count)
        - returns None when nothing matches — the caller REFUSES rather than
          falling back to its own cwd, because a silent fallback is the original
          defect wearing a new hat
        - never raises: a git failure degrades to the old path guess, never an
          exception out of a resolver

    Returns:
        str | None: absolute repo root, or None
    """
    if not project: return None

    # "plan" is the alias sender_id.detect_project() reports for this repo, so a
    # caller echoing that value back must resolve to the same place.
    reverse_aliases = { "plan" : "planning-is-prompting" }
    candidates      = [ project, reverse_aliases.get( project, project ) ]

    lupin_root = os.environ.get( "LUPIN_ROOT" )
    if not lupin_root: return None
    lupin_root = Path( lupin_root ).resolve()

    main_checkout = _main_checkout_of( lupin_root )
    projects_dir  = main_checkout.parent

    # The caller's own project, named. Answer with where the caller actually IS,
    # which is the worktree when it is in one — not with the main checkout that
    # happens to share its name.
    if main_checkout.name in candidates:
        return str( lupin_root )

    for name in candidates:
        candidate = projects_dir / name
        if ( candidate / ".git" ).exists():
            return str( candidate )
    return None


def _main_checkout_of( start ):
    """
    The MAIN checkout of the repository `start` belongs to (row 1cf6c918).

    Every worktree of a repo shares one `.git` directory, and `--git-common-dir`
    is the only thing that names it without knowing the tree's layout. Its parent
    is the main checkout; from a plain checkout it simply returns that checkout,
    which is why the caller needs no branch for the two cases.

    Requires:
        - start is an absolute Path that exists

    Ensures:
        - returns the main checkout's Path when git can answer
        - returns `start` unchanged when git cannot — not a repo, no git binary, a
          timeout. That is exactly the old behaviour, so a git failure costs the
          worktree fix and nothing else
        - never raises

    Returns:
        Path
    """
    owner = main_checkout_of( start )
    return Path( owner ).resolve() if owner is not None else start


def _credit_held( respin_credit_fn ):
    """
    Whether the re-spin credit check says yes.

    Ensures:
        - returns True only when the check returns a truthy value
        - a check that raises counts as no credit
        - never raises
    """
    try:
        return bool( respin_credit_fn() )
    except Exception:
        return False


def default_fleet_gate( requested, config_fn=None, census_fn=None, respin_credit_fn=None ):
    """
    The live fleet-cap check: read the cap, count the fleet, return a refusal or None.

    Requires:
        - requested >= 1
        - config_fn() -> a ConfigurationManager, or None
        - census_fn() -> an iterable of (bridge_path, session_id, persona) triples
        - respin_credit_fn() -> True when this spawn holds a fresh re-spin credit, or None

    Ensures:
        - returns the skeleton crew refusal first when the switch is on
        - returns None when the spawn fits under the cap
        - otherwise returns the refusal string, naming cap, total, split and headroom
        - NEVER raises and NEVER reaps — an unreadable fleet ALLOWS the spawn

    🔨 FAIL-OPEN, AND THIS IS THE ONE PLACE TONIGHT I CHOSE OPEN OVER CLOSED. The
    promotion gate fails CLOSED because it guards an authorisation: not knowing who is
    asking is a reason to refuse. This guards a RESOURCE LIMIT, and the failure modes
    are not symmetric — a broken census that refuses every spawn takes the whole fleet
    down over a bridge-read error, while one that allows lets the cap be briefly
    exceeded and the next spawn re-checks. Rick's own ruling points the same way: over
    cap REAPS NOBODY, so the cap is a soft brake by design rather than a hard interlock.

    ⚠️ SAID OUT LOUD BECAUSE IT CONTRADICTS THE OTHER GATE I BUILT TODAY, and a reader
    meeting both should see that the difference is deliberate rather than an
    inconsistency somebody missed.
    """
    try:
        # The skeleton crew switch answers before the cap does: with it on, no spawn is
        # allowed even when the fleet has room. It follows the same boundary as the cap
        # below. The default source reads the file fresh, and an injected configuration
        # is taken as the configuration.
        if config_fn is None:
            skeleton_refusal = skeleton_crew.skeleton_crew_refusal(
                None, disk_fn=skeleton_crew.default_disk_skeleton_reader )
        else:
            skeleton_refusal = skeleton_crew.skeleton_crew_refusal( config_fn() )
        if skeleton_refusal is not None:
            # A re-spin that holds a credit goes on to the cap check. The credit is only
            # looked at here. The launcher spends it, where the seat actually starts.
            if respin_credit_fn is None or not _credit_held( respin_credit_fn ):
                return skeleton_refusal
        # 🔴 THE FRESH DISK READ APPLIES TO THE DEFAULT SOURCE ONLY, AND THAT BOUNDARY IS
        # THE WHOLE OF IT. When nobody injects a config the cap comes from the
        # process-lifetime ConfigurationManager singleton, which has no reload — so in
        # the long-running MCP an operator's slider move would not bite until a bounce,
        # and `default_disk_cap_reader` closes that.
        #
        # But an INJECTED `config_fn` is a caller saying "this is the configuration".
        # Letting the real INI outvote it would make the injection a no-op: the gate's
        # own guards hand it a cap of 3 and would silently be answered by the live file's
        # 8. Measured — two of them went red the moment the disk read was unconditional,
        # and the honest fix is this boundary rather than pinning the file in the tests.
        disk_fn = None
        if config_fn is None:
            from cosa.config.configuration_manager import ConfigurationManager
            config_fn = lambda: ConfigurationManager( env_var_name="LUPIN_CONFIG_MGR_CLI_ARGS" )
            disk_fn   = fleet_size_cap.default_disk_cap_reader
        # 🔴 THE CAP COUNTS LIVE SEATS, NOT NAMED ONES (row 9c3b817a). This used to call
        # `find_active_voice_persona_sessions`, i.e. `require_persona=True` — the
        # POOL-OCCUPANCY projection, which is correct for `/allocate` ("which persona
        # names are taken") and wrong for a cap ("how many sessions exist"). Measured on
        # five live seats: it returned ONE. It drops every bridge without a parseable
        # `voice_persona` dict, and the common shape is not corruption — it is a seat
        # MID-BOOT, before allocation, which every seat passes through on its way up.
        #
        # ⚠️ THE LIVENESS FILTER IS UNCHANGED. Only the persona-parseability filter is
        # dropped. A dead seat must still not count, or the cap binds on ghosts nothing
        # can reap.
        unreadable_paths = [ ]
        if census_fn is None:
            from lupin_cli.claude_code.hooks.lib.session_bridge import find_active_sessions
            census_fn = lambda: find_active_sessions( require_persona=False,
                                                      unreadable_out=unreadable_paths )
        # 🔴 THE COUNTING PREDICATE, NOT THE AUTHORIZATION ONE. This used to pass
        # `is_manager_figure`, which classifies by PERSONA NAME and lets that name win
        # over an explicit declared role — measured 2026-09-04, Cheech carried
        # role="author" with a lineage and counted as a MANAGER while John carried the
        # identical role and counted as a worker. `is_manager_figure` is UNCHANGED and
        # must stay so: it gates store WRITES, where the name rule is ratified and the
        # fail-CLOSED degrade is deliberate. A similar name is not a shared predicate.
        cap    = fleet_size_cap.resolve_fleet_cap( config_fn(), disk_fn=disk_fn )
        # `unreadable_paths` is filled BY the census_fn call on the line above — a live
        # bridge that could not be identified is handed back through the scanner's own
        # out-parameter rather than by walking the directory again. An INJECTED census_fn
        # leaves it empty, which is right: a caller supplying its own population is
        # stating that population in full.
        sessions = census_fn()
        sessions = list( sessions )
        counts   = fleet_size_cap.census( sessions, fleet_size_cap.counting_classifier_for( sessions ),
                                          unreadable=len( unreadable_paths ) )
        return fleet_size_cap.refusal_for_spawn( requested, counts, cap )
    except Exception as e:
        # See the fail-open ruling above. A census that cannot be taken is not evidence
        # the fleet is full.
        #
        # 🔴 IT SAYS SO OUT LOUD, AND THAT LINE IS THE WHOLE OF THIS BRANCH'S CHANGE.
        # The behaviour is untouched: it still returns None, still allows the spawn,
        # still reaps nobody. What it no longer does is decline SILENTLY. Two seats
        # disagreed on 2026-09-04 about whether the cap had refused — one measured a
        # refusal at cap 8 / total 9, another watched the count go 10 to 12 — and
        # NEITHER account could be checked, because a gate that fails open leaves no
        # trace at all. The gate could not say "I did not refuse."
        #
        # ⚠️ This does NOT establish that this branch ever fired. It is what makes the
        # next disagreement answerable instead of unanswerable.
        try:
            print( f"[FLEET-CAP-GATE] DECLINED TO ANSWER, spawn ALLOWED: "
                   f"{type( e ).__name__}: {e}", flush=True )
        except Exception:
            pass                  # a gate must never fail because its own logging did
        return None


def _check_seat_tree( seat_tree, count, profile ):
    """
    Refuse a seat_tree that spawn_sessions cannot honour.

    Requires:
        - seat_tree is the argument as given; count the number of seats asked for
        - profile is the run profile read for this spawn, or None

    Ensures:
        - returns None when count is 1, seat_tree is an existing directory and, under
          a profile, the same directory as the profile's run tree

    Raises:
        - ValueError naming the cause otherwise. Per-seat trees exist so that no two
          seats share a tree, so a count above 1 is refused
    """
    if count != 1:
        raise ValueError( f"seat_tree seats exactly one session, {count} were asked for" )
    if not os.path.isdir( seat_tree ):
        raise ValueError( f"seat_tree {seat_tree!r} is not an existing directory" )
    if profile is not None and os.path.realpath( seat_tree ) != profile[ "run_tree" ]:
        raise run_profile_mod.RunProfileError(
            f"run {profile[ 'run_id' ]}: seat_tree {seat_tree!r} is not the run tree {profile[ 'run_tree' ]!r}" )


def _trust_crew_tree( profile, tree ):
    """
    Mark a crew tree of a seat account's run as trusted, so no trust question stops its seat.

    Requires:
        - profile is a run profile with a seat object, and tree the crew tree just made

    Ensures:
        - the entry for tree in the account's .claude.json is trusted, and no other entry changes

    Raises:
        - RunProfileError when the file cannot be read or written; no seat has been started
    """
    from lupin_mcp.reuse_harness import seat_fleet  # seat_fleet imports this module
    try:
        seat_fleet.trust_tree( os.path.expanduser( "~" ), tree )
    except ( seat_fleet.Refused, OSError ) as error:
        raise run_profile_mod.RunProfileError( f"run {profile[ 'run_id' ]}: the crew tree {tree} could not be trusted: {error}" ) from error


def _existing_tree_record( seat_tree ):
    """
    The provisioning record of a seat placed in an existing directory.

    Requires:
        - seat_tree passed _check_seat_tree

    Ensures:
        - returns the keys a provision_seat_worktree record has, status "existing" and
          work_dir the directory's real path; nothing on disk is touched
    """
    return { "provisioned": False, "status": "existing", "work_dir": os.path.realpath( seat_tree ),
             "drift_behind": None, "exit_code": None, "message": "the seat sits in an existing tree" }


def spawn_sessions(
    count              : int,
    task_prompt        : str,
    manager_session_id : str,
    *,
    script_path        : str,
    manager_persona    : Optional[ str ] = None,
    role               : str = "reviewer",
    project            : str = DEFAULT_SPAWN_PROJECT,
    persona_preference : Optional[ Any ] = None,
    seed_memento       : Optional[ str ] = None,
    tokens             : Optional[ Dict[ str, Any ] ] = None,
    spawn_cap          : int = DEFAULT_SPAWN_CAP,
    fleet_gate_fn      : Callable = default_fleet_gate,
    fleet_config_fn    : Optional[ Callable ] = None,
    fleet_census_fn    : Optional[ Callable ] = None,
    voice_config_fn    : Optional[ Callable ] = None,
    dry_run            : bool = False,
    model              : Optional[ str ] = None,
    runner             : Callable = default_runner,
    session_dir        : Path = SESSION_DIR,
    now_fn             : Callable = time.time,
    run_profile        : Optional[ str ] = None,
    seat_tree          : Optional[ str ] = None
) -> Dict[ str, Any ]:
    """
    Spawn `count` headless reviewer sessions; record lineage to the manager's
    manifest; return the spawned roster.

    Requires:
        - count is an int (validated: 1..spawn_cap)
        - task_prompt is a non-empty template string
        - manager_session_id is a non-empty string
        - script_path points to start-cc-with-tmux.sh
        - runner is a callable(argv, env=None) -> CompletedProcess-like

    Ensures:
        - Raises ValueError when count < 1 or count > spawn_cap (predictable cap,
          no silent truncation)
        - Renders the task prompt once per child with per-child tokens merged in
          ({role}, {manager_session_id}, {index}, {batch_index} always provided).
          {batch_index} is the seat's 1-based position in this call (1..count, in
          launch order, distinct per seat) — use it to pick one brief per seat.
          {index} is the session-name slot (the "-N" in cc-<role>-<mgr>-N): the
          lowest free number across roles and earlier batches, so it starts above 1
          whenever the manager already has seats, and skips slots held by occupied
          trees. It is distinct per seat but not the position in this spawn
        - Spawns each child via runner(build_spawn_argv(...)); a child whose
          runner returns non-zero is recorded with status "failed" (others still
          proceed — partial success is reported, not raised)
        - On a NON-dry-run, appends successful spawns to the manager's manifest
        - When persona_preference is non-empty, injects it into EVERY child's
          environment as COSA_VOICE_PERSONA_CHAIN (CSV) — the child's
          SessionStart walks the chain strictly (first FREE element wins,
          `*` = "then take anything free", exhaustion without `*` = loud
          fail, never a silent random re-allocation). Each child walks the
          SAME chain and takes the first unclaimed element; sibling boots
          serialize via the server's atomic allocate-or-409.
        - When `model` is a non-empty string, forwards `--model <model>` to every
          child via the build_spawn_argv claude_args seam, so the child boots on
          that model instead of the user default (managers inherit the user
          default, measured as Opus 5.5 on 13 Nov 2026; workers Sonnet 5.5).
          When `model` is None/empty, no --model
          flag is passed and the child inherits the user default (today's fail-open
          behavior). The resolved model is echoed on EVERY roster entry and at the
          top level (spawn-ack verification → verify-allocated-MODEL).
        - Under a run profile (the `run_profile` path, else the LUPIN_RUN_PROFILE
          variable; see `lupin_mcp.run_profile`): every child's command carries
          `--model <the profile's model>` and `--settings` with the profile's deny
          rules plus Agent, Task and Workflow; every child's environment carries the
          profile's path, so a grandchild is bound by it too; seat names carry the run
          id; each seat's tree is a new tree cut from the run tree's current head, and
          a slot whose tree is left over from earlier is skipped, never reused. Every
          tree is made before any child is launched. Raises ValueError, launching
          nothing, when the profile cannot be read, another model was asked for, a
          profile found only in the environment forbids spawning, or a tree cannot be
          made. Without a profile the command is the same as before, and the child's
          LUPIN_RUN_PROFILE is blank
        - With `seat_tree`, the one seat sits in that existing directory: no tree is
          made for it, its row says worktree_status "existing", and its command's
          --work-dir names that directory. Raises ValueError, launching nothing, when
          count is not 1, the directory does not exist, or a run profile names another
          run tree. Without `seat_tree` nothing changes
        - Stamps `spawned_ts` (epoch seconds, from now_fn) on EVERY spawn record,
          persisted to the manifest. The roster reads it back as `age_seconds` to
          distinguish a child mid-boot from a child whose SessionStart died — both
          present on disk as "no bridge yet" (row 6f8fd858). Pre-existing manifest
          records lack the key and surface age_seconds=None (honest absence).
        - Returns { spawned: [ {session_name, requested_role, status, model,
                    spawned_ts, ...} ], manager_session_id, collection_topic,
                    dry_run, requested, persona_preference, model }
        - Never raises except the cap ValueError and the run profile refusals above

    Args:
        count: number of reviewers
        task_prompt: brief template
        manager_session_id: the spawning manager's session id (lineage key)
        script_path: spawn script path
        role: requested role label (templated into the prompt)
        project: the child's WORKING DIRECTORY — hence its CLAUDE.md and git
            identity (row 697a85fe, Rick's ruling 2026-08-19). ⚠️ This text used
            to say the OPPOSITE ("a LABEL... does NOT set the child's working
            directory"). That was true before the ruling and has been contradicted
            by the code twenty lines below ever since; it is corrected here rather
            than left to mislead the next reader of the very argument being changed.
            Defaults to DEFAULT_SPAWN_PROJECT. An unresolvable project is REFUSED,
            never silently swapped for the caller's cwd. To genuinely inherit the
            caller's cwd, pass project=None EXPLICITLY — omitting the argument
            applies the default instead.
        persona_preference: str | list — ordered persona chain transported to
            the children via COSA_VOICE_PERSONA_CHAIN (see
            src/rnd/v0.1.8/2026.06.11-multi-manager-env-var-and-persona-preference-transport-fix.md)
        seed_memento: optional prior context for author continuity — a BLOB or a
            PATH to a memento record; passed through to `render_task_prompt`
            verbatim, which is the one place the contract is written out in full
            (row 75b36135)
        tokens: extra template tokens
        spawn_cap: max children
        dry_run: pass --dry-run; do not persist the manifest
        model: resolved model id to pin via `--model` (None → inherit user default)
        voice_config_fn: injected () -> ConfigurationManager for the worker voice mode key
        name_prefix: tmux session name prefix
        runner: injected subprocess runner
        session_dir: injected session/manifest directory
        now_fn: injected clock (epoch seconds) stamped onto each spawn record
        run_profile: path of the run profile to apply. None reads LUPIN_RUN_PROFILE;
            a blank string applies none
        seat_tree: an existing directory the one seat works in, instead of a tree of
            its own. The reuse harness starts a run's first seat in the run's tree
            this way (plan 13.2); its crew still get trees cut from that tree's head

    Returns:
        dict: spawn result roster
    """
    if count < 1:
        raise ValueError( f"count must be ≥ 1 (got {count})" )
    if count > spawn_cap:
        raise ValueError( f"count {count} exceeds spawn cap {spawn_cap}" )

    # ── The run profile (plan 13.3, 13.5), checked before anything else is touched ──
    # A profile named only by the environment belongs to the run this process is a seat
    # of. One that forbids spawning refuses here as well as through the seat's deny rule,
    # so a call that reaches this function some other way is still refused.
    profile_path = run_profile if run_profile is not None else run_profile_mod.run_profile_path_from_env()
    profile      = run_profile_mod.read_run_profile( profile_path ) if profile_path else None
    if profile is not None:
        if run_profile is None and not profile[ "may_spawn" ]:
            raise run_profile_mod.RunProfileError( f"run {profile[ 'run_id' ]} does not allow its seats to spawn" )
        model = run_profile_mod.seat_model( profile, model )
    if seat_tree is not None:
        _check_seat_tree( seat_tree, count, profile )

    # ── THE FLEET-WIDE CAP, RICK'S THREE RULINGS, ENFORCED HERE ──────────────────
    #
    # 🔨 The module existed and NOTHING CALLED IT. `resolve_fleet_cap` shipped at
    # `93f167e4` with zero production callers, so the dial turned and governed nothing
    # — which is why the slider was held: an operator moving a control that changes
    # nothing is worse than no control. This is the call site that makes it real.
    #
    # His rulings, applied and NOT re-derived: ONE number for the whole fleet, whoever
    # spawns; over-cap REFUSES the new spawn and REAPS NOBODY; every session counts,
    # managers included.
    #
    # ⚠️ THE SEAM IS `fleet_gate_fn` AND IT IS DELIBERATELY NOT THE THING TESTS SHOULD
    # PATCH. On 2026-09-03 a gate shipped whose only live path could not run, because
    # all 25 of its tests injected past the seam and the default never executed once.
    # The default here reads config and the live bridges through `census_fn`, so a test
    # can drive the REAL gate by supplying sessions one level lower instead of
    # replacing the gate wholesale.
    # ⚠️ THE SEAM IS REACHABLE FROM HERE NOW, WHICH IT WAS NOT WHEN IT SHIPPED. The
    # comment above says a test should "drive the REAL gate by supplying sessions one
    # level lower" — and there was no parameter to supply them through, so the only way
    # past the gate was to replace it wholesale, which is the thing that comment warns
    # against. `fleet_config_fn` / `fleet_census_fn` are threaded through when given, so
    # a caller can pin the world without stubbing the policy.
    # A one-for-one re-spin may go on while skeleton crew is on. The credit is looked for
    # only when the default gate is in use, so an injected gate keeps its own signature.
    respin_slug = respin_credit.respin_slug( persona_preference, seed_memento, count )
    seed_text   = ( seed_memento or "" ).strip()
    seed_file   = os.path.expanduser( seed_text )
    seed_path   = os.path.abspath( seed_file ) if os.path.isfile( seed_file ) else ""
    # One line ending ".md" is meant as a path even when no file is there, so a successor that
    # resolves no memento must still alarm. Any other text is a blob and names no file.
    seed_expects_memento = bool( seed_path ) or ( seed_text.endswith( ".md" ) and "\n" not in seed_text )
    gate_extra  = {}
    if respin_slug is not None and fleet_gate_fn is default_fleet_gate:
        gate_extra[ "respin_credit_fn" ] = (
            lambda: respin_credit.find( manager_session_id, respin_slug ) is not None )
    if fleet_config_fn is not None or fleet_census_fn is not None:
        refusal = fleet_gate_fn( count, config_fn=fleet_config_fn, census_fn=fleet_census_fn, **gate_extra )
    else:
        refusal = fleet_gate_fn( count, **gate_extra )
    if refusal:
        raise ValueError( refusal )

    # `project` NOW GENUINELY SETS THE CHILD'S WORKING DIRECTORY (row 697a85fe,
    # Rick's ruling 2026-08-19). It used to be a label read nowhere, while the
    # child inherited the CALLER's cwd — so a manager in one repo asking for a
    # seat in another got a seat in its OWN repo wearing the other repo's name.
    #
    # THE MODEL, and it is what dissolved the earlier objection to fixing this by
    # setting cwd. Two axes that the old code welded together:
    #   · PLATFORM — venv, PYTHONPATH, hook binaries, MCP ⇒ ALWAYS lupin.
    #   · WORK     — cwd, CLAUDE.md, git identity, detect_project() ⇒ the target.
    # A child carrying lupin's platform while sitting in another repo is not
    # half-migrated; it is telling the truth about what it is. Lupin IS the
    # platform a worker communicates and collaborates through.
    #
    # WHY THE PLATFORM PIN IS LOAD-BEARING RATHER THAN MERELY TOLERATED —
    # measured by María 2026-08-19, and the reason per-repo venv resolution was
    # rejected and should STAY rejected:
    #     planning-is-prompting/.venv → import fastmcp → ModuleNotFoundError
    #     lupin/.venv                 → cosa OK, platform stack present
    # A child booted on the WORK repo's venv could not DM, could not set a
    # session topic, and could not be reaped through the normal path. A seat
    # nobody can reach is worse than a mislabelled one.
    #
    # An UNRESOLVABLE project is still refused — that half was never the problem.
    # A spawn that cannot name a real directory would silently fall back to the
    # caller's cwd, which is the original defect wearing a new hat.
    work_dir = _resolve_project_root( project )
    if project and work_dir is None:
        # ⚠️ THE ADVICE MUST NAME AN ESCAPE THAT EXISTS (row 1cf6c918). This used to
        # say "omit `project` to inherit the caller's own repo" — but `project`
        # DEFAULTS to "lupin", so omitting it hands back the very value that just
        # failed, and a reader following the sentence verbatim loops. Only an
        # EXPLICIT project=None reaches the inherit-the-caller's-cwd path, and that
        # is what this now says.
        raise ValueError(
            f"cannot spawn into project {project!r}: no repository root resolves for it. "
            f"Pass a project whose root exists on this host, or pass project=None "
            f"EXPLICITLY to inherit the caller's own cwd — note that OMITTING the "
            f"argument does not do that, it applies the default {DEFAULT_SPAWN_PROJECT!r}. "
            f"The caller's own repo here is {detect_project()!r}."
        )

    # How the children's voice starts (row 92076977). Read once, before any child is spawned, so a
    # mistyped INI value refuses the whole spawn naming the key instead of failing half-way.
    # A manager role forwards `inherit` without reading the INI.
    if voice_config_fn is None:
        from cosa.config.configuration_manager import ConfigurationManager
        voice_config_fn = lambda: ConfigurationManager( env_var_name="LUPIN_CONFIG_MGR_CLI_ARGS" )
    voice_env = worker_voice_mode.worker_voice_env( role, voice_config_fn )

    # ── Give the seat a .venv it can actually run the unit tier with (row 9b2abfb7) ──
    #
    # `.venv` is gitignored, so `git worktree add` never produces one, and four unit
    # files shell out to `<PROJECT_ROOT>/.venv/bin/{python,pytest}`. A seat landing in
    # a venv-less worktree therefore sees failures that are a property of WHERE IT IS
    # STANDING and not of the branch. Measured on ONE tree at ONE sha (1daf5b1b) with
    # only the symlink flipped, over the SEVEN unit files known to carry this:
    # 35 failed without a .venv, 0 failed with one. Say the population out loud — a
    # bare "35" invites comparison with counts taken over different file sets, and
    # three such counts already exist for this same defect.
    #
    # PLACED HERE, NOT INSIDE `_resolve_project_root`, on purpose. This is the same
    # moment in the same code path — the resolver has exactly one caller — but keeping
    # a function named `_resolve_…` free of side effects means the unit tests that call
    # it directly do not start shelling out to a real script. Ruled by Mr. Radio,
    # 2026-08-31.
    #
    # ⚠️ FAIL OPEN. `provision_worktree_venv` never raises and never blocks: a seat
    # without a venv is worse off, a spawn that dies because provisioning failed is
    # worse still. It logs at WARNING on anything it could not finish. A falsy
    # `work_dir` — an explicit project=None, which inherits the caller's own cwd — is a
    # deliberate no-op, because this code does not know where that seat will land and
    # must not guess.
    #
    # 🔴 THE RESULT IS CAPTURED AND SURFACED, NOT DISCARDED (Rio, reviewing this
    # change). Calling this and dropping its answer would make a spawn report success
    # while the seat it just created cannot run its own test tier — the exact shape
    # this repo already names: a clean exit is not evidence the work happened. So the
    # verdict rides back on the payload, and a FAILURE gets a top-level alarm on the
    # same reasoning as the reap's `memento_alarm` (row 3b0c5f90): a caller reads the
    # top of a result, not a nested dict, and honest-but-nested is how the reap's
    # verdicts were missed. `venv_alarm` is None when nothing went wrong, so the line
    # only appears when it means something.
    #
    # 🔴 AND ONE CALL ANSWERS TWO QUESTIONS, SO IT GETS TWO ALARMS. Exit 3 means
    # provisioning had nothing to do AND the seat is in the shared main checkout.
    # `placement_alarm` carries the second, because a field named for the venv is where
    # that fact went to die — see its docstring for the 2026-09-02 receipt.
    # ⚠️ THE BATCH-LEVEL CALL IS GONE ON PURPOSE (row 9d654899). It used to run here,
    # once, against `work_dir` — the shared main checkout every seat was placed in.
    # Now each seat gets its OWN tree and its OWN venv inside the loop, so a single
    # verdict about a directory no seat stands in would be a confident answer to a
    # question nobody asked. The top-level fields below are AGGREGATED from the seats
    # instead, so a caller reading the top of the result still learns if ANY seat has
    # a problem — which is the property `venv_alarm` and `placement_alarm` were added
    # for (row 3b0c5f90: a caller reads the top of a result, not a nested dict).
    seat_verdicts = []

    # The DM/collection topic and the tmux SESSION name BOTH key on the manager
    # PERSONA, but with DIFFERENT separators — and they MUST stay separate
    # (Rick one-name mandate 2026-06-22). Coupling them through a single key is
    # precisely the divergence bug this fix closes:
    #
    #   • collection_topic → persona_slug( sep="_" ) → "dm-mr_radio" — THE canonical
    #     DM-topic form shared by _derive_dm_topic / _dm_topic_for / every
    #     *_gateway.dm_topic_for. The
    #     old sep="-" emitted "dm-mr-radio", a DIVERGENT topic string for
    #     MULTI-WORD personas (single-word personas have no internal space, so
    #     "dm-tiberius"/"dm-maria" are identical under either separator).
    #   • base session name → persona_slug( sep="-" ) → "cc-<role>-mr-radio-<n>" —
    #     the established tmux `cc-<role>-<persona>-<n>` convention that the sweep's
    #     scan_tmux_mismatches validates with sep="-". The field delimiter is '-';
    #     keeping the persona segment on sep="-" leaves the tmux parser + sweep
    #     UNTOUCHED (a deliberately-separate non-topic use). See the session-name
    #     caution in the persona-norm follow-on brief.
    #
    # Phase 3 accent-proofing is preserved on BOTH: persona_slug agrees with the
    # canonical store key, so "María" → "maria" (not the accent-leaky "maría" the
    # old `_slug` produced). `or "anon"` preserves `_slug`'s never-empty contract.
    # The fallback key is a SESSION ID (not a persona) → stays on `_slug` for BOTH
    # (hyphens survive, session-id path UNCHANGED); `role` is general text → also
    # stays on `_slug` (surgical: persona path only).
    dm_persona_key   = ( persona_slug( manager_persona, sep="_" ) or "anon" ) if manager_persona else _slug( manager_session_id )
    name_persona_key = ( persona_slug( manager_persona, sep="-" ) or "anon" ) if manager_persona else _slug( manager_session_id )
    collection_topic = f"dm-{dm_persona_key}"
    base             = f"cc-{_slug( role )}-{name_persona_key}"
    # Under a run profile the name carries the run id, so no tree left by another run matches.
    if profile is not None: base += f"-{_slug( profile[ 'run_id' ] )}"

    # Names key on ROLE + manager + a lowest-free index computed across the live
    # manifest. This avoids collisions across (a) roles — reviewers vs an author
    # for the same manager — and (b) batches — a second reviewer batch continues
    # past the first. Without it, every call restarted at index 1 and an author
    # would clash with reviewer #1's tmux session (the script would silently skip
    # it). (Caught by the 3-reviewer+author dry-run 2026-05-28.)
    used    = { r[ "session_name" ] for r in _read_manifest( _manifest_path( manager_session_id, session_dir ) ) }
    spawned = []
    n       = 0

    # Every slot is claimed, and every tree made, before any child is launched, so a tree
    # that cannot be made under a run profile refuses the whole spawn with nothing started.
    base_tree = profile[ "run_tree" ] if profile is not None else None
    slots     = []
    for _k in range( count ):
        n += 1
        # Slot search (row 81714af0): a slot whose existing tree is OCCUPIED — a live
        # process in it, or uncommitted work no memento claims — is skipped, and the
        # next free index is tried. The provisioning call below sits inside this loop
        # for that reason; it is the check that says whether a slot is really free.
        # Under a run profile a leftover tree is skipped the same way: it is never reused.
        seat_provisioning = None
        while True:
            while f"{base}-{n}" in used:
                n += 1
            session_name = f"{base}-{n}"
            used.add( session_name )
            if dry_run: break
            if seat_tree is not None:
                seat_provisioning = _existing_tree_record( seat_tree )
                break
            # A run's tree may be a repository of its own, so its crew trees are cut there, with this checkout's script.
            if base_tree is not None and work_dir:
                seat_provisioning = provision_seat_worktree( base_tree, session_name, base_tree=base_tree, script_root=work_dir )
            else:
                seat_provisioning = provision_seat_worktree( work_dir, session_name, base_tree=base_tree )
            if seat_provisioning[ "status" ] not in ( "occupied", "leftover" ): break
        if base_tree is not None and not dry_run and seat_provisioning[ "status" ] not in ( "created", "existing" ):
            raise run_profile_mod.RunProfileError(
                f"run {profile[ 'run_id' ]}: no tree for seat {session_name} from {base_tree} "
                f"({seat_provisioning[ 'status' ]}: {seat_provisioning[ 'message' ]})" )
        if profile is not None and "seat" in profile and seat_tree is None and not dry_run:
            _trust_crew_tree( profile, seat_provisioning[ "work_dir" ] )
        slots.append( ( n, session_name, seat_provisioning ) )

    for _k, ( n, session_name, seat_provisioning ) in enumerate( slots ):
        # ── Give THIS seat its own working tree (row 9d654899, Rick 2026-09-03) ──
        #
        # THE ALARM BECOMES THE FIX. Until now this path DETECTED the hazard and left
        # the seat in it: `placement_alarm` says "you are in the shared main checkout"
        # and nothing moves. Rick ruled per-session worktrees the default, so the
        # detection is now provisioning. The hazard it closes is per-HUNK and every
        # other control we have is per-FILE: `git commit -- <path>` commits that
        # path's WORKING-TREE CONTENT, so a seat committing a file it legitimately
        # owns still commits whatever a peer left uncommitted inside it. Fired three
        # times, once as a completed hit (57 lines under the wrong name).
        #
        # 🔴 PER SEAT, NOT PER SPAWN, AND THAT IS THE WHOLE POINT. `work_dir` is
        # resolved once above and is the same directory for every seat in the batch.
        # Two authors of one spawn landing in one tree is EXACTLY the contention this
        # closes — measured on this row's own crew, 2026-09-03, two authors aimed at
        # the same two modules. So the tree is keyed on `session_name`, which is
        # unique by construction a few lines above.
        #
        # ⚠️ FAIL-OPEN, AND THE FALLBACK IS TODAY'S BEHAVIOUR EXACTLY. A seat in the
        # shared checkout is worse off; a spawn that DIES because provisioning failed
        # is worse still — a fleet that cannot staff itself. On any failure
        # `seat_work_dir` stays `work_dir`, the venv call runs against it as before,
        # and `placement_alarm` fires exactly as it does today. Nothing about this
        # change can make a spawn fail that would otherwise have succeeded.
        #
        # 🔴 A DRY RUN PROVISIONS NOTHING, AND THIS IS NOT TIDINESS. `dry_run` means "do
        # not actually spawn", and creating a real worktree on disk is the loudest side
        # effect this function has. Two unit tests already drive the REAL spawn path
        # against the REAL main checkout with dry_run=True — without this gate, every
        # run of the unit tier would leave a `lupin-wt-cc-<role>-<mgr>-1` tree behind on
        # the box, forever, one per run. Found by reading what the existing tests do
        # before this landed, not by watching the trees pile up.
        if dry_run and seat_tree is not None:
            seat_provisioning = _existing_tree_record( seat_tree )
        elif dry_run:
            seat_provisioning = { "provisioned": False, "status": "dry_run", "work_dir": None,
                                  "drift_behind": None, "exit_code": None,
                                  "message": "dry run - no worktree provisioned" }
        seat_work_dir     = seat_provisioning[ "work_dir" ] or work_dir

        # The venv follows the seat into its own tree. Provisioning the shared
        # checkout instead would link nothing (it owns the real .venv) and leave the
        # new tree without an interpreter — 35 unit failures that are a property of
        # where the seat is standing, not of its branch.
        seat_venv = provision_worktree_venv( seat_work_dir )

        # ── And the rest of the untracked tree the seat needs (row dde8b87a) ──────
        #
        # 🔴 `INTERPRETER OK` AND A TIER-CAPABLE TREE ARE DIFFERENT CLAIMS, and until
        # this line the spawn path only ever made the first. Measured 2026-09-04: a
        # freshly spawned worktree had `.venv` and no `node_modules`, so every
        # `.test.ts` in it died with `Cannot find package 'tsx'` — a failure naming a
        # PACKAGE rather than a tree, which is why it reads as a broken test. The seat
        # was one report away from a false green.
        #
        # ⚠️ FAIL OPEN, same as the venv call above and for the same reason: a seat
        # missing `node_modules` is worse off, a spawn that dies because provisioning
        # failed is worse still. The verdict rides back on the payload and a failure
        # gets a top-level alarm, because a spawn reporting success over a seat that
        # cannot run its own tier is the exact shape this repo already names — a clean
        # exit is not evidence the work happened.
        # 🔴 A DRY RUN PROVISIONS NOTHING, AND THIS IS THE SAME RULING THE SEAT-WORKTREE
        # CALL ABOVE ALREADY CARRIES — I had to learn it a second time. The venv call is
        # not gated because it is a no-op in every tree that already has a `.venv`; THIS
        # one creates real symlinks, so an ungated version has the unit tier writing into
        # whatever tree it runs in. Measured 2026-09-04 on this very change:
        # `test_the_real_spawn_path_announces_the_placement` drives the REAL spawn path
        # with LUPIN_ROOT naming the tree under test, so one tier run silently linked
        # `node_modules` and `src/scripts/cloud-run.env` into my own worktree — and NINE
        # cloud-run.env failures vanished from that run's own failing set, part-way
        # through it. A tier whose result depends on which test ran first is not a
        # measurement.
        seat_artifacts = ( provision_worktree_artifacts( seat_work_dir ) if not dry_run
                           else { "provisioned": False, "status": "dry_run", "exit_code": None,
                                  "target": seat_work_dir, "detail": "dry run - nothing borrowed",
                                  "artifacts": {} } )
        merged       = { "role": role, "manager_session_id": manager_session_id, "index": n, "batch_index": _k + 1 }
        merged.update( tokens or {} )
        rendered     = render_task_prompt( task_prompt, merged, seed_memento )

        # Model-directive (2026-07-02): pin the child's model via the existing
        # claude_args pass-through seam. None/empty model → no flag → inherit the
        # user default (fail-open). The resolved model is chosen upstream (the MCP
        # wrapper's explicit-param → INI role key → INI default resolution).
        # A run profile adds its deny rules after the same `--model` argument.
        if profile is not None:
            claude_args = run_profile_mod.seat_claude_args( profile )
        else:
            claude_args = [ "--model", model ] if model else None
        argv = build_spawn_argv( script_path, session_name, rendered, dry_run=dry_run,
                                 claude_args=claude_args, work_dir=seat_work_dir )
        env  = {
            "COSA_VOICE_SPAWNED_BY" : manager_session_id,
            "COSA_VOICE_HEADLESS"   : "1",
            "COSA_VOICE_ROLE"       : role,
            **voice_env
        }
        # Owner-lineage drift fix (2026-06-22): freeze the manager's persona AS IT
        # IS NOW (spawn time) so the child can stamp it onto its bridge. The
        # arbiter then resolves a finished/dead worker's manager from this frozen
        # SNAPSHOT, never re-deriving the manager session's CURRENT persona (which
        # drifts as personas recycle). A manager may spawn without a resolved
        # persona: the value is then blank, which the launcher does not forward and
        # the child's hook ignores. Blank rather than absent, because this env is laid
        # over the manager's own, which holds its parent's persona when it was spawned.
        env[ "COSA_VOICE_SPAWNED_BY_PERSONA" ] = manager_persona or ""
        # Transport the persona chain to the child — THE missing link that
        # made spawn_sessions(persona_preference=...) a silent no-op for a
        # month (Rio→Krishna repros, root-caused 2026-06-11). The child's
        # SessionStart reads COSA_VOICE_PERSONA_CHAIN ahead of the per-repo
        # COSA_VOICE_PREFERRED_PERSONA__<PROJECT> default.
        chain_csv = persona_chain_csv( persona_preference )
        if chain_csv:
            env[ "COSA_VOICE_PERSONA_CHAIN" ] = chain_csv
        # A seat with no persona cannot look its memento up, so name the seed file for its
        # SessionStart. Blank for a text blob, for the same reason as the persona above.
        env[ "COSA_VOICE_SEED_MEMENTO" ] = seed_path
        # The run profile follows the seat, so its own spawns are bound by it too. Blank
        # without one, for the same reason as the persona above.
        env[ run_profile_mod.RUN_PROFILE_ENV ] = profile[ "path" ] if profile is not None else ""
        # A re-spin hands the launcher the credit it will spend. A spawn that is not a
        # re-spin carries nothing, so the launcher has nothing to spend.
        if respin_slug is not None:
            env[ respin_credit.CREDIT_ENV ] = respin_credit.env_value( manager_session_id, respin_slug )
        result = runner( argv, env=env )
        ok     = getattr( result, "returncode", 1 ) == 0

        row = {
            "session_name"   : session_name,
            "requested_role" : role,
            "project"        : project,
            "status"         : "spawned" if ok else "failed",
            "dry_run"        : dry_run,
            "model"          : model,
            # WHERE THIS SEAT ACTUALLY LANDED, on the row rather than inferred from
            # the batch. A caller reading `spawned[i]` should not have to re-derive
            # the cwd of the seat it is looking at, and after this change the seats
            # in one batch no longer share one.
            "work_dir"            : seat_work_dir,
            "worktree_status"     : seat_provisioning[ "status" ],
            "placement_alarm"     : placement_alarm( seat_venv ),
            "venv_alarm"          : venv_alarm( seat_venv ),
            "artifact_provisioning" : seat_artifacts,
            "artifact_alarm"        : artifact_alarm( seat_artifacts ),
            # The DISCLOSURE half of the ruling. None when the tree is level with the
            # main checkout, so the line appears only when it means something — the
            # row's own diagnosis was that the problem was never drift but UNSTATED
            # drift, and `git rev-list --count` is 0.00s at any depth.
            "drift_disclosure"    : drift_disclosure( seat_provisioning ),
            # Spawn-time stamp (row 6f8fd858). The roster's identity axis has a
            # genuinely ambiguous state — "no bridge on disk" is both a child
            # mid-boot and a child whose SessionStart died. Age does not resolve
            # the ambiguity (nothing on disk can), but it is the evidence that
            # lets a caller tell a 3-second race from a 40-minute corpse.
            "spawned_ts"     : now_fn()
        }
        # Silence fix (row 9c5dccd4): a failed spawn MUST carry WHY. The runner
        # captures the child's stderr (tmux "command too long" on an oversized
        # brief, a bad script path, a bootstrap crash); the row previously read
        # ONLY returncode and discarded the stderr, so a manager saw
        # status:"failed" with no cause and burned 20 minutes reconstructing it
        # by hand. Attach the captured stderr as `reason` on failure only — a
        # spawned row needs none. Empty stderr still names the exit code, never a
        # bare "failed".
        if not ok:
            stderr = ( getattr( result, "stderr", "" ) or "" ).strip()
            rc     = getattr( result, "returncode", None )
            row[ "reason" ] = stderr if stderr else f"spawn script exited with code {rc} and no stderr"
        seat_verdicts.append( { "session_name" : session_name,
                                "work_dir"     : seat_work_dir,
                                "venv"         : seat_venv,
                                "artifacts"    : seat_artifacts,
                                "worktree"     : seat_provisioning } )
        spawned.append( row )

    if not dry_run:
        successful = [ s for s in spawned if s[ "status" ] == "spawned" ]
        if successful:
            path    = _manifest_path( manager_session_id, session_dir )
            records = _read_manifest( path )
            records.extend( successful )
            _write_manifest( path, records )

    return {
        "spawned"            : spawned,
        "manager_session_id" : manager_session_id,
        "manager_persona"    : manager_persona,
        "collection_topic"   : collection_topic,
        "persona_preference" : persona_preference,
        "seed_expects_memento" : seed_expects_memento,
        "requested"          : count,
        "dry_run"            : dry_run,
        "model"              : model,
        "run_id"             : profile[ "run_id" ] if profile is not None else None,
        # AGGREGATED FROM THE SEATS, not from the batch. Each is the FIRST seat's
        # non-None verdict, so the field still appears only when it means something and
        # a caller reading the top of the result cannot miss a seat in trouble. With
        # provisioning working, `placement_alarm` is now None on an ordinary spawn —
        # that is the ruling landing, not the check going quiet: the seat is no longer
        # in the shared checkout for it to complain about. `seat_worktrees` is where a
        # caller looks to see WHERE each seat actually went.
        # ONE SEAT DESCRIBES THEM ALL. `_alarming_seat` picks the seat a reader needs
        # to look at — the first one with a problem, else the first one — so the verdicts
        # and the alarms can never be about different seats. `alarming_seat` names
        # it, because a summary that does not say WHICH seat it is about sends the
        # reader to `seat_worktrees` to guess.
        "venv_provisioning"  : ( _alarming_seat( seat_verdicts ) or {} ).get( "venv" ),
        "venv_alarm"         : venv_alarm( ( _alarming_seat( seat_verdicts ) or {} ).get( "venv" ) ),
        "placement_alarm"    : placement_alarm( ( _alarming_seat( seat_verdicts ) or {} ).get( "venv" ) ),
        "artifact_provisioning" : ( _alarming_seat( seat_verdicts ) or {} ).get( "artifacts" ),
        "artifact_alarm"     : artifact_alarm( ( _alarming_seat( seat_verdicts ) or {} ).get( "artifacts" ) ),
        "alarming_seat"      : ( _alarming_seat( seat_verdicts ) or {} ).get( "session_name" ),
        "seat_worktrees"     : [ { "session_name" : v[ "session_name" ],
                                   "work_dir"     : v[ "work_dir" ],
                                   "status"       : v[ "worktree" ][ "status" ],
                                   "drift_behind" : v[ "worktree" ][ "drift_behind" ] }
                                 for v in seat_verdicts ]
    }


def _iter_session_bridges( session_dir ):
    """
    Yield ( path, data ) for each bridge in `session_dir` that holds a JSON object.

    A reap and a persona lookup need bridges whose process is already dead, so no pid is
    checked here. `session_bridge.iter_live_bridges` drops those.

    Requires:
        - session_dir is a Path, or any object with a `glob( pattern )` method

    Ensures:
        - buffer and listener sidecar files are skipped
        - a file that is unreadable, not text, not JSON or not a JSON object is skipped
        - yields in glob order
        - a directory that cannot be listed yields nothing
        - never raises
    """
    from lupin_cli.claude_code.hooks.lib.session_bridge import _load_bridge_object
    try:
        candidates = list( iter_bridge_paths( session_dir ) )
    except OSError:
        return
    for path in candidates:
        try:
            data = _load_bridge_object( path )
        except ( ValueError, OSError ):    # ValueError: not a JSON object, or not text at all
            continue
        yield path, data


def _capture_reap_identity( session_dir: Path, tmux_session: str ) -> Optional[ Dict[ str, Any ] ]:
    """
    Capture { bridge_path, persona, sender_id, session_id } for a soon-to-be-
    reaped tmux session by scanning `session_dir` for the bridge whose
    `tmux_session` field matches. MUST run BEFORE the bridge is unlinked
    (sender_id + persona both derive from the bridge). Returns None when no
    bridge matches or is unreadable. Never raises.
    """
    for path, data in _iter_session_bridges( session_dir ):
        if data.get( "tmux_session" ) != tmux_session:
            continue
        session_id = data.get( "stable_session_id" ) or data.get( "session_id" )
        sender_id  = None
        try:
            from lupin_cli.claude_code.hooks.lib.session_bridge import build_sender_id_for_cc
            sender_id = build_sender_id_for_cc( session_id ) if session_id else None
        except Exception:
            pass
        return {
            "bridge_path" : path,
            "persona"     : data.get( "voice_persona" ),
            "sender_id"   : sender_id,
            "session_id"  : session_id,
            # The seat's OWN repo (row 80b930e6). Carried so the memento coordinator
            # derives THAT seat's io/mementos/ slot instead of the host's LUPIN_ROOT —
            # which verified every non-lupin seat against lupin's slot, i.e. against a
            # different persona's live memento. `data` was already parsed from the
            # bridge here; the field was simply being dropped on the floor.
            "cwd"         : data.get( "cwd" ),
        }
    return None


def _default_emit_reap( identity: Dict[ str, Any ], reason: str = "" ) -> None:
    """
    Default reap-event emitter (producer of Sam's reap-UI wiring, 2026-06-05):
    fire-and-forget POST of a `session_reaped` state-update onto the Lupin
    notification rail, envelope `sender_id` = the REAPED worker's sender_id
    (→ SenderStore drops its badge; the broadcast card refreshes). Best-effort:
    a down server / missing sender_id NEVER breaks a reap. Override via
    `dismiss_sessions(emit_reap_fn=...)` — tests inject a capture instead.

    Contract (locked with Sam): type="session_reaped", sender_id=reaped worker.
    """
    sender_id = identity.get( "sender_id" )
    if not sender_id:
        return
    try:
        import requests
        from cosa.utils.config_loader import get_api_config, load_api_key
        env     = os.getenv( "LUPIN_ENV", "local" )
        cfg     = get_api_config( env )
        api_key = load_api_key( cfg[ "api_key_file" ] )
        # /api/notify REQUIRES target_user — the reap event must route to the human
        # OWNER's UI (focus bar + broadcast card), not the worker. Resolve from the
        # dev/owner email (LUPIN_DEV_EMAIL), falling back to the configured recipient.
        target  = os.getenv( "LUPIN_DEV_EMAIL" ) or cfg.get( "global_notification_recipient" )
        if not target:
            return                          # can't route → skip (best-effort)
        name    = reap_memento.identity_bits( identity )[ 0 ] or "A worker"
        # 🔴 DELIBERATELY LEFT SHORT — excluded from the ~30s reload-window bump
        # (row 204911ca, 2026-07-20). Every other out-of-process `:7999` client
        # was raised to _SERVER_TRANSPORT_TIMEOUT_SECONDS (30) so it can outlast
        # a `uvicorn --reload` window. Not this one:
        #
        # The whole call is a best-effort notify inside `except: pass`, and it
        # sits ON the reap path. A 30s budget would delay EVERY reap by 30s
        # during a reload — the cost lands on the reap, which is real work, to
        # rescue a "<name> reaped" announcement, which is not. The exposure is
        # genuine; it is simply cheaper to lose the notification than to pay for
        # it. Do not raise this to match the cohort.
        requests.post(
            f"{cfg[ 'api_url' ].rstrip( '/' )}/api/notify",
            params  = {
                "message"     : f"{name} reaped",
                "type"        : "session_reaped",
                "priority"    : "low",
                "sender_id"   : sender_id,
                "target_user" : target,
            },
            headers = { "X-API-Key": api_key },
            timeout = 3,
        )
    except Exception:
        pass  # producer must NEVER break the reap


def _default_emit_reaped_tombstone( identity: Dict[ str, Any ] ) -> None:
    """
    Default reap-TOMBSTONE emitter (reap-tombstone roster-eviction fix,
    2026-06-15): append ONE authoritative `kind="reaped"` record onto the fleet
    heartbeat-event rail the arbiter polls, so the reaped session's roster row is
    force-offlined in ~1 poll instead of lingering "stale" for ~60 min. The reap
    deletes the bridge FIRST (destroying the PID the fast kill-0 death path
    needs), so this marker is the only fast death signal a reaped session can
    carry. Reads the `session_id` captured pre-unlink by `_capture_reap_identity`
    and passes the worker's persona NAME for nicer audit lines. Best-effort: a
    missing session_id, a bad write, or any error NEVER breaks the reap. Override
    via `dismiss_sessions(emit_reaped_fn=...)` — tests inject a capture instead.
    """
    session_id = identity.get( "session_id" )
    if not session_id:
        return                              # no id → fall back to the ~60-min age-out
    name = reap_memento.identity_bits( identity )[ 0 ]
    try:
        from lupin_cli.claude_code.hooks.lib.heartbeat_events import emit_reaped
        emit_reaped( session_id, persona=name )
    except Exception:
        pass  # producer must NEVER break the reap


def _default_clear_hold( identity: Dict[ str, Any ] ) -> bool:
    """
    Default hold-clearer (ping-storm durable Fix 1, 2026-06-24): delete the
    reaped session's `.heartbeat-hold-<sid>.json` so the arbiter stops
    re-deriving phantom "X is blocking Y" edges from an ORPHANED hold every poll.

    The reap already deletes the BRIDGE; the hold is a SEPARATE dotfile the
    arbiter's `read_hold` polls, and it lingered until TTL+6h (the janitor's
    grace) — long enough to seed phantom blocker pings every backoff window. The
    hold lives in the project root `read_hold` resolves (base_dir default =
    cu.get_project_root), so clearing by the captured session_id targets EXACTLY
    the artifact the arbiter sees. Best-effort: a missing session_id or any error
    NEVER breaks the reap. Override via `dismiss_sessions(clear_hold_fn=...)` —
    tests inject a capture instead.

    Ensures:
        - returns True iff a session_id was present AND clear_hold was invoked
        - returns False for a missing session_id (nothing to clear) or a
          swallowed error
        - never raises
    """
    session_id = identity.get( "session_id" )
    if not session_id:
        return False
    try:
        from lupin_cli.claude_code.hooks.lib.heartbeat_hold import clear_hold
        clear_hold( session_id )
        return True
    except Exception:
        return False


def _resolve_session_persona_name( session_dir, session_id ):
    """
    Resolve the voice_persona NAME for a `session_id` by scanning `session_dir`
    bridges — the SAME identity surface as `_capture_reap_identity`, but matched on
    stable_session_id/session_id instead of tmux_session. Used to learn the REAPING
    MANAGER's persona for the reap-reconcile orphan guard, since the MCP wrapper
    threads only `manager_session_id` (not the persona).

    Best-effort: returns None on a missing id, no match, an unreadable/non-JSON
    bridge, or a glob error. Never raises.
    """
    if not session_id:
        return None
    for _path, data in _iter_session_bridges( session_dir ):
        if data.get( "stable_session_id" ) == session_id or data.get( "session_id" ) == session_id:
            persona = data.get( "voice_persona" )
            return persona.get( "name" ) if isinstance( persona, dict ) else persona
    return None


def _is_store_error( resp ):
    """
    True if a `task_store_tools` response is a transport/HTTP error envelope (the
    `{ "status": "error", ... }` shape `task_store_request` returns on a non-2xx)
    OR not a dict at all. A successful 200 body ({item, event} / {tasks, count})
    carries no "status":"error", so this distinguishes a real mutation from a 422.
    """
    return ( not isinstance( resp, dict ) ) or resp.get( "status" ) == "error"


def _fetch_item_events( tst, api_url, api_key, item_id ):
    """
    Return an item's audit events, oldest first, or an empty list on any failure.

    Ensures:
        - returns a list; never raises
        - a store error, a non-dict body or a raising read all give an empty list
    """
    try:
        resp = tst.task_store_request( "GET", f"/api/tasks/{item_id}/events", api_url, api_key )
    except Exception:
        return []
    return ( resp.get( "events" ) if isinstance( resp, dict ) else None ) or []


def _latest_receipt( events ):
    """
    Return the receipt_refs on the newest event, or None.

    Ensures:
        - an empty list gives None
    """
    if not events:
        return None
    return events[ -1 ].get( "receipt_refs" ) or None


def _token_names_session( text, session_id ):
    """
    Say whether the last word of a label is a prefix of the session id.

    Ensures:
        - a blank or non-string label gives False
        - a last word under eight characters gives False
    """
    tokens = text.split() if isinstance( text, str ) else []
    return bool( tokens ) and len( tokens[ -1 ] ) >= 8 and session_id.startswith( tokens[ -1 ] )


def _row_is_other_sessions( item, events, session_id, reaping_manager ):
    """
    Say whether a row sharing the reaped persona name belongs to another session.

    A shared persona name does not say whose row it is. A row is foreign when the
    identity has a session id and no created_by or event actor names that session.
    The accountable manager must also differ from the reaping manager.

    Ensures:
        - without a session id, returns False and the name-keyed behaviour stands
    """
    if not session_id:
        return False
    if _token_names_session( item.get( "created_by" ), session_id ):
        return False
    if any( _token_names_session( event.get( "actor" ), session_id ) for event in events ):
        return False
    accountable = item.get( "accountable_manager" )
    return not ( accountable and reaping_manager and persona_slug( accountable ) == persona_slug( reaping_manager ) )


def _default_reconcile_store_items( identity, dead_owner_slugs, reaping_manager, reason="" ):
    """
    Default reap-RECONCILE producer (d647b531): on reap, reconcile the reaped
    worker's NON-TERMINAL store items so an orphaned "outstanding" task never
    survives the reap for the user to catch. Three arms:

      (a) AUTO-CLOSE — ONLY when the item's LATEST audit event already carries
          receipt_refs (a `->done` that produced a receipt but never persisted the
          status flip). Machine-checkable, zero inference. No receipt → never close.
      (b) REASSIGN — every other non-terminal item, with the orphan-guard
          precedence: accountable_manager IF ALIVE (its slug NOT in
          `dead_owner_slugs` — the set of every persona reaped in THIS batch,
          which INCLUDES the reaped owner itself) → else the REAPING MANAGER
          (`reaping_manager`) → else unclassifiable. This kills the self-owned-stub
          re-orphan (harness TaskCreate hardcodes owner==accountable_manager==self)
          AND the same-batch case.
      (c) Surface — always returns { closed, reassigned, unclassifiable,
          skipped_other_session } (lists of item ids); any per-item store error
          lands the item in unclassifiable.
      (d) Skip — a row owned by the same persona name but never touched by the
          reaped session is left alone and listed in skipped_other_session. The
          check runs before the receipt close, so such a row is never closed.

    Reaches the store via the SAME `task_store_tools` client cosa_voice_mcp uses
    for its task verbs, with api_url/api_key resolved exactly as the sibling
    `_default_emit_reap` producer does. Best-effort throughout: a missing owner,
    unreachable config, or a raising query yields an empty summary and NEVER raises
    (dismiss_sessions also swallows, but this stays self-contained). Override via
    `dismiss_sessions(reconcile_items_fn=...)` — tests inject a fake.

    Requires:
        - identity is a captured reap identity ({persona, session_id, ...}) or None
        - dead_owner_slugs is a set of persona slugs reaped in this batch
        - reaping_manager is the reaping manager's persona NAME, or None

    Ensures:
        - returns { "closed": [...], "reassigned": [...], "unclassifiable": [...],
          "skipped_other_session": [...] }
        - skips (never moves or closes) a row that `_row_is_other_sessions` calls
          foreign; with no session_id in the identity nothing is skipped
        - auto-closes ONLY on a positive latest-event receipt; otherwise reassigns
          per the alive→reaping-manager→unclassifiable precedence
        - never raises
    """
    summary    = { "closed": [], "reassigned": [], "unclassifiable": [], "skipped_other_session": [] }
    owner_name = reap_memento.identity_bits( identity )[ 0 ]
    if not owner_name:
        return summary                          # no owner key → nothing to query
    owner_key  = persona_slug( owner_name )
    session_id = identity.get( "session_id" )
    try:
        from lupin_mcp import task_store_tools as tst
        from cosa.utils.config_loader import get_api_config, load_api_key
        env     = os.getenv( "LUPIN_ENV", "local" )
        cfg     = get_api_config( env )
        api_url = cfg[ "api_url" ]
        api_key = load_api_key( cfg[ "api_key_file" ] )
    except Exception:
        return summary                          # can't reach store config → best-effort no-op
    actor = f"reap-reconcile {owner_name}"
    try:
        resp = tst.task_query_impl( api_url, api_key, owner_persona=owner_key )
    except Exception:
        return summary                          # query transport blew up → best-effort no-op
    items = ( resp.get( "tasks" ) if isinstance( resp, dict ) else None ) or []
    for item in items:
        item_id = item.get( "id" )
        if item.get( "status" ) in ( "done", "dropped" ):
            continue                            # terminal — nothing to reconcile
        try:
            events = _fetch_item_events( tst, api_url, api_key, item_id )
            if _row_is_other_sessions( item, events, session_id, reaping_manager ):
                summary[ "skipped_other_session" ].append( item_id )
                continue
            receipt = _latest_receipt( events )
            if receipt:
                resp_t = tst.task_transition_impl( api_url, api_key, actor, item_id, "done", receipt_refs=receipt )
                ( summary[ "unclassifiable" ] if _is_store_error( resp_t ) else summary[ "closed" ] ).append( item_id )
                continue
            target      = item.get( "accountable_manager" )
            target_slug = persona_slug( target ) if target else None
            if target_slug and target_slug not in dead_owner_slugs:
                reassign_to = target                # accountable_manager is alive
            elif reaping_manager:
                reassign_to = reaping_manager       # dead/empty target → escalate to the reaping manager
            else:
                summary[ "unclassifiable" ].append( item_id )   # no live target → never re-orphan
                continue
            resp_r = tst.task_reassign_impl(
                api_url, api_key, actor, item_id, reassign_to,
                f"owner {owner_name} reaped; auto-reassigned to {reassign_to} ({reason or 'reap'})" )
            ( summary[ "unclassifiable" ] if _is_store_error( resp_r ) else summary[ "reassigned" ] ).append( item_id )
        except Exception:
            summary[ "unclassifiable" ].append( item_id )   # any per-item error → surface, never break
    return summary


def dismiss_sessions(
    manager_session_id : str,
    *,
    session_names      : Optional[ List[ str ] ] = None,
    reason             : str = "",
    write_memento      : bool = True,
    runner             : Callable = default_runner,
    session_dir        : Path = SESSION_DIR,
    emit_reap_fn       : Optional[ Callable ] = None,
    emit_reaped_fn     : Optional[ Callable ] = None,
    clear_hold_fn      : Optional[ Callable ] = None,
    reconcile_items_fn : Optional[ Callable ] = None,
    respin_personas    : Optional[ List[ str ] ] = None,
    memento_coord_fn   : Optional[ Callable ] = None,
    memento_recheck_fn : Optional[ Callable ] = None,
    branch_probe_fn    : Optional[ Callable ] = None,
    seat_teardown_fn   : Optional[ Callable ] = None,
    force_kill         : bool = False
) -> Dict[ str, Any ]:
    """
    Reap reviewer sessions this manager spawned: kill their tmux sessions and
    drop them from the manifest.

    Requires:
        - manager_session_id is a non-empty string
        - session_names is a list of tmux session names to reap, or None for ALL
          sessions in this manager's manifest
        - runner is a callable(argv, env=None) -> CompletedProcess-like

    Ensures:
        - For each target, runs `tmux kill-session -t <name>` via runner
          (idempotent: already-dead sessions are fine — reported "already_gone")
        - Removes reaped names from the manifest; rewrites it (or deletes it when
          empty)
        - MEMENTO COORDINATION (row 0a36d83d): when `memento_coord_fn` is provided,
          it runs BEFORE the kill loop (the kill used to be the first statement, so
          a memento request without a wait lost the race) and returns a per-seat
          `memento_outcomes` map — each reaped seat is proven to have (or asked to
          write, then polled for) a fresh+complete memento on disk. FAIL-SAFE: a
          raising coordinator NEVER breaks the reap, but the failure is SURFACED in
          `memento_outcomes["_error"]` — never a silent success (that WAS the bug).
          DEFAULT is None (skip) so unit reaps + the write_memento=False idle-TTL
          path stay hermetic; the real coordinator is wired by the MCP wrapper.
        - THE SECOND LOOK, AHEAD OF THE KILL (row ee3d3c82, on top of row f94ab580):
          when `memento_recheck_fn` is provided it runs ONCE, BEFORE the kill loop and
          before the withhold decision below, so the verdict the kill consults is the
          RE-CHECKED one rather than the ask-time one.
          IT USED TO RUN AFTER THE KILL, and this contract used to say so. That was
          right for its original job — upgrading a seat whose file landed during
          teardown — and wrong the moment anything ACTS on the verdict: a re-check
          after the kill measures a seat that can no longer write, so it cannot tell
          "never wrote" from "killed before it could". Measured 2026-08-25: two of four
          alarmed seats had a complete, self-named memento on disk 30s later, and the
          coordinator's verdict is a snapshot at ASK TIME.
          It can only UPGRADE a seat that re-proves itself on the same predicate; an
          absent memento and another session's file stay loud. FAIL-SAFE and SURFACED
          the same way as the coordinator: a raising re-check leaves every honest
          verdict standing and records itself in `memento_outcomes["_recheck_error"]`
          — and a raised re-check also DISABLES the withhold below, because withholding
          the whole fleet on a crashed instrument is the wrong direction.
        - `reason` and `write_memento` are echoed in the result; `write_memento`
          coordination is NO LONGER a no-op — see MEMENTO COORDINATION above
        - `memento_alarm` (row 3b0c5f90) is a single TOP-LEVEL line naming every seat
          being killed without a proven memento, or None when there is none to name.
          The per-seat verdicts under `memento_outcomes` were already honest and still
          got missed — they sit in a nested dict while the reap reports success around
          them, so the losing seats need a place the reader cannot walk past
        - THE KILL IS CONDITIONAL (row ee3d3c82). A seat whose OWN work is not
          provably on disk is NOT killed: it gets `status: "withheld_no_memento"` — a
          FOURTH status alongside killed / already_gone — plus a per-entry `verdict`
          key carrying the memento status that caused the refusal. A caller switching
          on `status` MUST handle four values, and a withheld seat is STILL ALIVE: it
          keeps its manifest row, its bridge, its hold and its store rows.
          `reap_memento.seats_to_withhold` decides, and it DISCRIMINATES —
          `unproven_present` (this seat's own file, a gate failed) proceeds.
        - `withhold_notice` is the TOP-LEVEL companion to `memento_alarm`: one sentence
          naming every seat NOT killed and why, or None when nothing was withheld. Same
          reason `memento_alarm` is top-level — a verdict nobody reads is no verdict.
        - `force_kill=True` bypasses the withhold entirely, killing every target
          regardless of verdict. Without it the gate manufactures a class of immortal
          seat, and a non-responsive worker must stay reapable.
        - THE BRANCH PROBE (Cheech's design 2026-09-06, Half A): when `branch_probe_fn`
          is provided it runs BEFORE the kill (the seat's worktree must still exist for
          git to be asked in) and returns a per-seat `branch_outcomes` map. `branch_alarm`
          is its TOP-LEVEL line, naming every seat reaped while carrying commits the
          working line does not have.
          🔴 IT NEVER WITHHOLDS A KILL, and that asymmetry with the memento gate is
          deliberate: a memento is data only that seat can produce, while a branch is
          already durable in git and the worktree janitor provably keeps it. Withholding
          would manufacture an immortal seat for a condition that loses nothing — what is
          lost is not the work, it is that anybody is looking.
        - SEAT TEARDOWN (row 129cc96b, P3): when `seat_teardown_fn` is provided it runs
          AFTER the kill, once per REAPED seat (never a withheld one), as
          seat_teardown_fn( session_name, cwd ) with the cwd captured before the bridge
          was unlinked. `seat_trees` maps each seat to its outcome, with the long lists cut to a count and a capped sample, and
          `seat_tree_notice` is the TOP-LEVEL line naming every tree kept for work in it
          (uncommitted, unmerged, data files) — None when there is none. FAIL-SAFE: a
          raising teardown is recorded as that seat's outcome and never breaks the reap
        - Returns { dismissed: [ {session_name, status, verdict?} ], manager_session_id,
                    reason, write_memento, memento_alarm, withhold_notice,
                    memento_outcomes, branch_alarm, branch_outcomes, seat_trees,
                    seat_tree_notice, remaining,
                    bridges_deleted, holds_cleared,
                    reconciliation, retained_owner_personas, retained_unmatched,
                    respin_credits_minted, respin_names_held }
        - each re-spin persona whose seat this call killed has its name held for 900 seconds,
          so no draw gives it away before the successor asks for it; `respin_names_held` lists them
        - RE-SPIN RETENTION (4dfb2f3b): a persona named in `respin_personas` is
          reaped normally (tmux kill, bridge unlink, tombstone, hold-clear) but
          its store rows are NOT reconciled — the reconciler is not called for it
          at all, so ownership survives into the re-spun session. Surfaced, never
          silent: `retained_owner_personas` lists the slugs actually skipped and
          `retained_unmatched` lists requested slugs that matched no reaped
          persona (a stale/typo'd name protects nothing — the row reconciles as
          before, which is fail-safe, but the miss is NAMED rather than inferred
          from an absence).
          `retained_unmatched` HAS TWO CAUSES AND ONLY NAMES ONE. It is computed
          over the seats actually REAPED, so a seat whose kill was WITHHELD puts a
          PERFECTLY CORRECT `respin_personas` name into this list. Nothing was
          mis-typed and nothing failed to be protected — the seat is alive and still
          owns its rows, which is the outcome the caller wanted. Read a slug here
          against `dismissed`: paired with a `withheld_no_memento` entry it is a
          withhold, not a typo, and the two want opposite responses (re-ask for a
          memento versus fix the name).
        - reap-RECONCILE (d647b531): when `reconcile_items_fn` is provided, each
          reaped session's NON-TERMINAL store items are reconciled (close-if-
          receipt / reassign-to-live-manager / surface) and the per-session
          summaries are aggregated into the result's `reconciliation` block. The
          reconciler is FAIL-SAFE — a raising reconciler NEVER breaks the reap.
          The block also carries skipped_other_session: rows with the reaped
          persona's name that the reaped session never touched. They stay put.
          DEFAULT is None (skip) so unit reaps pointed at a live :7999 stay
          hermetic; the real `_default_reconcile_store_items` is wired by the MCP
          wrapper (the live reap entrypoint). See the seam comment below.
        - Never raises

    Args:
        manager_session_id: lineage key
        session_names: explicit targets, or None = all mine
        reason: recorded teardown reason
        write_memento: echoed; the wrapper gives the child a chance to write one
        runner: injected subprocess runner
        session_dir: injected session/manifest directory
        reconcile_items_fn: per-reaped-session store reconciler
            (identity, dead_owner_slugs, reaping_manager, reason) -> summary dict;
            None = skip reconcile (hermetic default)
        respin_personas: persona names coming straight back in a re-spin — their
            rows keep their owner (slug-tolerant matching); None/[] = every reaped
            session is a true reap and reconciles as before
        memento_coord_fn: pre-kill memento coordinator (identities) -> per-seat
            outcome map; None = skip (hermetic default). The MCP wrapper wires the
            live `reap_memento.coordinate_mementos`. See MEMENTO COORDINATION above.
        memento_recheck_fn: the second look (outcomes, identities) -> a revised
            outcome map; None = skip (hermetic default). The MCP wrapper wires the
            live `reap_memento.recheck_losing_seats`. Runs BEFORE the kill — see
            THE SECOND LOOK, AHEAD OF THE KILL above.
        branch_probe_fn: pre-kill unmerged-branch probe (identities) -> per-seat
            outcome map; None = skip (hermetic default). The MCP wrapper wires the live
            `reap_branch.probe_seat_branches`. It NEVER withholds a kill — see THE BRANCH
            PROBE above.
        seat_teardown_fn: post-kill own-tree teardown ( session_name, cwd ) -> outcome
            dict; None = skip (hermetic default). The MCP wrapper wires the live
            `seat_teardown.retire_seat_worktree`.
        force_kill: bypass the withhold and kill every target whatever its memento
            verdict. The escape hatch that keeps an unresponsive seat reapable; it
            does NOT silence `memento_alarm`, so the loss is still named.

    Returns:
        dict: dismissal result
    """
    path    = _manifest_path( manager_session_id, session_dir )
    records = _read_manifest( path )
    known   = [ r[ "session_name" ] for r in records ]

    targets   = session_names if session_names is not None else list( known )
    dismissed = []

    # Capture each target's bridge identity (persona + sender_id) BEFORE teardown —
    # the bridge is unlinked below, and sender_id/persona both derive from it.
    identities = { name: _capture_reap_identity( session_dir, name ) for name in targets }

    # MEMENTO COORDINATION (row 0a36d83d) — BEFORE any kill. Prove each seat the
    # manager asked to preserve has (or, if not, is asked to write and then polled
    # for) a fresh+complete memento on disk, recording an EXPLICIT per-seat outcome.
    # The kill below used to be the FIRST statement in this function — a memento
    # request without a wait lost the race — so this runs first and blocks on the
    # verified-on-disk check. FAIL-SAFE: a raising coordinator NEVER breaks the reap,
    # but the failure is SURFACED, never swallowed into a false success.
    memento_outcomes: Dict[ str, Any ] = {}
    if memento_coord_fn is not None:
        try:
            memento_outcomes = memento_coord_fn( identities )
        except Exception as error:
            memento_outcomes = { "_error": ( f"memento coordination raised "
                                             f"({error.__class__.__name__}: {error}) — reap proceeded "
                                             f"WITHOUT verified mementos" ) }

    # THE SECOND LOOK, MOVED AHEAD OF THE KILL (row ee3d3c82, on top of row f94ab580).
    # It used to run AFTER the kill. That was right for its original job — upgrading a
    # seat whose file landed during teardown — and WRONG the moment anything wants to
    # ACT on the verdict, for a reason Mr. Radio named: a re-check after the kill is
    # measuring a seat that can no longer write, so it cannot tell "never wrote" from
    # "killed before it could". The kill destroys the evidence the check needs.
    #
    # The coordinator above judged at ASK TIME and its verdict is a SNAPSHOT, never a
    # settled finding: row f94ab580 measured two of four alarmed seats holding complete,
    # self-named mementos SECONDS after their 45s window expired, one of which DM'd
    # "ready for re-spin" after it had already been killed and logged unproven. So the
    # verdict the kill consults must be the RE-CHECKED one, not the ask-time one.
    #
    # This can only UPGRADE a seat that re-proves itself on the same identity-checking
    # predicate — an absent memento stays absent, a prior holder's file stays a prior
    # holder's file. FAIL-SAFE: a raising re-check NEVER breaks the reap and NEVER
    # discards the honest verdicts it was given.
    if memento_recheck_fn is not None:
        try:
            memento_outcomes = memento_recheck_fn( memento_outcomes, identities )
        except Exception as error:
            memento_outcomes = dict( memento_outcomes )
            memento_outcomes[ "_recheck_error" ] = ( f"pre-kill memento re-check raised "
                                                     f"({error.__class__.__name__}: {error}) — the "
                                                     f"verdicts below are as of ASK TIME and a seat "
                                                     f"that wrote during teardown may be misreported" )

    # THE BRANCH PROBE (Cheech's design, 2026-09-06 §4 Half A) — BEFORE any kill, for the
    # same reason the memento seams are: `_capture_reap_identity` has already read each
    # seat's `cwd`, but the WORKTREE it names is what git must be asked in, and a reap can
    # remove it. Ask while the tree is still there.
    #
    # 🔴 IT NEVER WITHHOLDS. A memento is data only this seat can produce, so the memento
    # gate refuses the kill. A branch is ALREADY DURABLE IN GIT and the arbiter's worktree
    # janitor provably keeps it (measured 2026-09-06: dir removed, branch kept, WIP
    # committed). Withholding here would manufacture an immortal seat for a condition that
    # loses nothing. What is lost is not the work — it is that anybody is looking.
    #
    # FAIL-SAFE, like every other seam on this path: a raising probe NEVER breaks the reap.
    branch_outcomes: Dict[ str, Any ] = {}
    if branch_probe_fn is not None:
        try:
            branch_outcomes = branch_probe_fn( identities )
        except Exception as error:
            branch_outcomes = { "_error": ( f"branch probe raised "
                                            f"({error.__class__.__name__}: {error}) — the reap "
                                            f"proceeded WITHOUT checking for unmerged work" ) }

    # THE CONDITIONAL (row ee3d3c82). The verdict has always been computed, surfaced in
    # `memento_alarm` below, and never ACTED on: the loop was `for name in targets:`,
    # unconditional. self_respin refuses when it cannot prove a memento; this is the reap
    # doing the same. It DISCRIMINATES — only the verdicts where the seat's OWN work is
    # not provably on disk withhold. `unproven_present` (this seat's own file, a gate
    # failed) is deliberately NOT one: see reap_memento.WITHHOLD_KILL / PROCEED_KILL.
    # FAIL-SAFE: a re-check that RAISED leaves only ask-time verdicts, which row
    # f94ab580 measured are a snapshot and not a settled finding. Withholding the
    # whole fleet on a crashed instrument is the wrong direction — proceed, loudly.
    _recheck_ok = "_recheck_error" not in memento_outcomes
    withheld    = ( {} if ( force_kill or not _recheck_ok )
                    else reap_memento.seats_to_withhold( memento_outcomes ) )
    for name in targets:
        if name in withheld:
            dismissed.append( {
                "session_name" : name,
                "status"       : "withheld_no_memento",
                "verdict"      : withheld[ name ]
            } )
            continue
        result = runner( [ "tmux", "kill-session", "-t", name ] )
        ok     = getattr( result, "returncode", 1 ) == 0
        dismissed.append( {
            "session_name" : name,
            "status"       : "killed" if ok else "already_gone"
        } )

    # F3, Tiffany's finding, AUTHOR'S CALL — the belt stays and the CLAIM goes.
    # The old comment here said "everything below must act on the seats actually
    # KILLED", which reads as though something below consumes `targets`. NOTHING DOES:
    # every later step derives from `reaped_names`, which is built from `dismissed`
    # and already excludes the withheld. This narrowing is therefore DEAD TODAY, and
    # the comment sent a reader hunting a consumer that does not exist.
    # Kept anyway, deliberately: it is not a rule anyone has to remember, it is a
    # mechanical narrowing that applies to any FUTURE read of `targets`. Deleting it
    # converts a latent control into a latent hazard — the next person to reach for
    # `targets` below would silently operate on the ASKED-FOR set, which includes
    # seats that are still alive. One dead assignment is the cheaper side.
    targets = [ name for name in targets if name not in withheld ]   # noqa: F841

    reaped_names = { d[ "session_name" ] for d in dismissed
                     if d[ "status" ] != "withheld_no_memento" }
    remaining    = [ r for r in records if r[ "session_name" ] not in reaped_names ]

    # SEAT TEARDOWN (row 129cc96b, P3) — AFTER the kill, because the tree may only go
    # once its seat is gone, and only for seats actually reaped. The teardown itself
    # refuses anything that is not this seat's own `lupin-seat:` tree, and keeps (and
    # reports) a tree holding uncommitted or unmerged work. FAIL-SAFE like every seam here.
    seat_trees: Dict[ str, Any ] = {}
    if seat_teardown_fn is not None:
        for name in sorted( reaped_names ):
            try:
                seat_trees[ name ] = seat_teardown_fn( name, ( identities.get( name ) or {} ).get( "cwd" ) )
            except Exception as error:
                seat_trees[ name ] = f"{error.__class__.__name__}: {error}"

    if remaining:
        _write_manifest( path, remaining )
    else:
        try:
            path.unlink()
        except ( FileNotFoundError, OSError ):
            pass

    # Bridge-delete + reap-event emit (2026-06-05, Rick): per reaped session, delete
    # its bridge file so the mtime-filtered active-sessions list drops it IMMEDIATELY
    # (broadcast send-to list + focus bar), then emit the `session_reaped` event.
    # Ordering: kill + manifest-rewrite (above) → unlink bridge → emit. Producer is
    # fail-safe — a bad unlink/emit NEVER breaks the reap.
    emit             = emit_reap_fn    if emit_reap_fn    is not None else _default_emit_reap
    emit_tombstone   = emit_reaped_fn  if emit_reaped_fn  is not None else _default_emit_reaped_tombstone
    do_clear_hold    = clear_hold_fn   if clear_hold_fn   is not None else _default_clear_hold
    bridges_deleted  = 0
    holds_cleared    = 0

    # reap-RECONCILE seam (d647b531): when a reconciler is wired, reconcile each
    # reaped worker's NON-TERMINAL store items so an orphaned "outstanding" task
    # never survives the reap. INVARIANT — TWO reap paths exist:
    #   • the MCP wrapper (cosa_voice_mcp.dismiss_sessions) → LIVE-reconcile: it
    #     passes the real `_default_reconcile_store_items`.
    #   • `reap_stale_spawned` (idle-TTL backstop) → forwards reconcile_items_fn
    #     (None until that path is wired live).
    # ANY NEW reap path MUST thread `reconcile_items_fn` — adding a third path that
    # calls dismiss_sessions WITHOUT it silently re-introduces the orphan this seam
    # exists to kill. The default is None (skip) so unit reaps stay hermetic against
    # a live :7999; the reconciler resolves the reaping-manager persona + the
    # dead-owner slug set (every persona reaped in THIS batch, incl. the reaped
    # owner) so a self-owned stub is escalated to the manager, never re-orphaned.
    reconciliation   = { "closed": [], "reassigned": [], "unclassifiable": [], "skipped_other_session": [] }
    reaping_manager  = _resolve_session_persona_name( session_dir, manager_session_id ) if reconcile_items_fn is not None else None
    dead_owner_slugs = set()
    if reconcile_items_fn is not None:
        for name in reaped_names:
            name_persona = reap_memento.identity_bits( identities.get( name ) )[ 0 ]
            if name_persona:
                dead_owner_slugs.add( persona_slug( name_persona ) )

    # RE-SPIN RETENTION (4dfb2f3b): the reconciliation above exists to stop a reaped
    # worker's rows orphaning on a persona with no live session (d647b531) — real,
    # and untouched. A RE-SPIN is the one case where that premise is FALSE: the same
    # persona is coming straight back, so reassigning its rows to the manager makes a
    # worked lane read as un-owned, and does it SELF-CONCEALINGLY (the rows land on
    # the manager who ordered the reap, so his board only looks fuller). The caller
    # has always known which it is; this is the parameter that lets it say so.
    #   • retention is PER-PERSONA, not per-batch — a real reap mixes both.
    #   • a retained persona STAYS in `dead_owner_slugs`. That set answers a DIFFERENT
    #     question — may ANOTHER worker's row be reassigned TO this persona now? —
    #     and the reason not to widen it is TRUST SCOPE, not timing (Rio ⚡, review
    #     of 4e922b20; my original timing argument is struck, because "he'll be
    #     sitting before anyone reads the row" defeats it in about four seconds).
    #     `respin_personas` is an UNVERIFIED CALLER CLAIM. Price a FALSE one:
    #     narrow, it strands the claimant's OWN rows on a dead persona — the
    #     d647b531 orphan, confined to the lane that made the claim. Widened, that
    #     same false claim ALSO drags a THIRD PARTY's rows onto the dead persona.
    #     ⇒ widening multiplies the blast radius of an unverified claim from the
    #     claimant's lane into other workers' lanes, and that holds whether or not
    #     the seat is sitting. The "loss" is not one: escalating to the reaping
    #     manager parks the row on a live, addressable, accountable owner who can
    #     hand it over in one call the moment the seat is genuinely occupied.
    #   ⚠️ NAME-KEYED, AND THE KEY IS NOT SOUND TODAY. Retention matches on persona
    #     SLUG, but a persona name can be held by more than one live session (2026-
    #     07-21: `arnold` on two, one with an unresolvable bridge) and freed names
    #     are re-granted after a reap. A claim naming a re-granted name can retain
    #     the WRONG seat's rows. Not fixed here — the sound key is a session id, and
    #     that is a change to the whole spawn/reap surface, not to this parameter.
    #   • both outcomes are SURFACED below — a retention you cannot see is the same
    #     class of defect as the reassignment it replaces.
    respin_slugs     = { persona_slug( p ) for p in ( respin_personas or [] ) if p and persona_slug( p ) }
    retained_slugs   = []
    for name in reaped_names:
        name_persona = reap_memento.identity_bits( identities.get( name ) )[ 0 ]
        if name_persona and persona_slug( name_persona ) in respin_slugs:
            retained_slugs.append( persona_slug( name_persona ) )
    retained_unmatched = sorted( respin_slugs - set( retained_slugs ) )

    # One credit per persona that was killed and is coming straight back. It is what lets
    # that one spawn through while skeleton crew is on. A folder that cannot be written
    # never breaks the reap. The credit is simply not there, and the spawn is refused.
    # Only a seat this call actually killed earns one. A seat that was already gone would
    # make the spawn it licenses a net new seat.
    killed_slugs = set()
    for entry in dismissed:
        if entry[ "status" ] != "killed":
            continue
        killed_persona = reap_memento.identity_bits( identities.get( entry[ "session_name" ] ) )[ 0 ]
        if killed_persona and persona_slug( killed_persona ) in respin_slugs:
            killed_slugs.add( persona_slug( killed_persona ) )
    respin_credits_minted = []
    try:
        respin_credits_minted = respin_credit.mint( manager_session_id, sorted( killed_slugs ) )
    except Exception:
        pass

    # The name itself is held too (row 45951930). The bridge unlink below frees it, and the
    # successor has not booted yet. The credit cannot carry this: the launcher spends it first.
    respin_names_held = write_name_holds( session_dir, sorted( killed_slugs ), manager_session_id )

    for name in reaped_names:
        ident = identities.get( name )
        if not ident:
            continue
        bridge_path = ident.get( "bridge_path" )
        if bridge_path is not None:
            try:
                bridge_path.unlink()
                bridges_deleted += 1
            except ( FileNotFoundError, OSError ):
                pass
        try:
            emit( ident, reason )
        except Exception:
            pass  # producer must NEVER break the reap
        # Reap tombstone on the heartbeat-event rail (reap-tombstone fix): lets
        # the arbiter evict the roster row in ~1 poll. Fail-safe — a raising
        # emitter NEVER breaks the reap (same posture as the bridge unlink).
        try:
            emit_tombstone( ident )
        except Exception:
            pass  # producer must NEVER break the reap
        # Hold-clear on reap (ping-storm durable Fix 1, 2026-06-24): delete the
        # reaped session's `.heartbeat-hold-<sid>.json` so the arbiter stops
        # re-deriving phantom blocker edges from an orphaned hold every poll. The
        # bridge unlink above drops the session from liveness; the hold is a
        # SEPARATE artifact that lingered until TTL+6h. Fail-safe — a raising
        # clearer NEVER breaks the reap (same posture as the bridge unlink).
        try:
            if do_clear_hold( ident ):
                holds_cleared += 1
        except Exception:
            pass  # producer must NEVER break the reap
        # Reap-reconcile (d647b531): reconcile this worker's non-terminal store
        # items, aggregating the summary. Fail-safe — a raising reconciler NEVER
        # breaks the reap (same posture as the bridge unlink / emit / hold-clear).
        if reconcile_items_fn is not None and persona_slug( reap_memento.identity_bits( ident )[ 0 ] or "" ) not in respin_slugs:
            try:
                summary = reconcile_items_fn( ident, dead_owner_slugs, reaping_manager, reason )
                if isinstance( summary, dict ):
                    for category in ( "closed", "reassigned", "unclassifiable", "skipped_other_session" ):
                        reconciliation[ category ].extend( summary.get( category ) or [] )
            except Exception:
                pass  # producer must NEVER break the reap

    return {
        "dismissed"          : dismissed,
        "manager_session_id" : manager_session_id,
        "reason"             : reason,
        "write_memento"      : write_memento,
        # TOP-LEVEL AND LOUD (row 3b0c5f90). The per-seat verdicts below were already
        # honest and already missed — a manager reads the top of a result, not a nested
        # dict, and the reap reports success around them either way. None when nothing
        # was lost, so the line only appears when it means something.
        "memento_alarm"      : reap_memento.memento_alarm( memento_outcomes ),
        # TOP-LEVEL for the SAME reason memento_alarm is (row 3b0c5f90) — a manager reads
        # the top of a result. None when every reaped seat's work is already on the line.
        "branch_alarm"       : reap_branch.branch_alarm( branch_outcomes ),
        "branch_outcomes"    : branch_outcomes,
        "seat_trees"         : { name: seat_teardown.summarise_outcome( outcome ) for name, outcome in seat_trees.items() },
        "seat_tree_notice"   : seat_teardown.teardown_notice( seat_trees ),
        "withhold_notice"    : reap_memento.withhold_notice( withheld ),
        "memento_outcomes"   : memento_outcomes,
        "remaining"          : [ r[ "session_name" ] for r in remaining ],
        "bridges_deleted"    : bridges_deleted,
        "holds_cleared"      : holds_cleared,
        "reconciliation"     : reconciliation,
        "retained_owner_personas" : sorted( set( retained_slugs ) ),
        "retained_unmatched"      : retained_unmatched,
        "respin_credits_minted"   : respin_credits_minted,
        "respin_names_held"       : respin_names_held
    }


def list_spawned_sessions(
    manager_session_id : str,
    *,
    runner             : Callable = default_runner,
    session_dir        : Path = SESSION_DIR,
    now_fn             : Callable = time.time
) -> Dict[ str, Any ]:
    """
    List the sessions this manager spawned, on TWO independent axes: liveness
    (is the tmux session up?) and identity (who is sitting in it?).

    Row 6f8fd858 — this roster used to answer only the first axis while reading
    like a general health check. A manager asking "who took this seat?" got a
    green row and learned nothing, then briefed the wrong session by name. The
    liveness fields below keep their exact prior meaning; the identity fields
    are added alongside, and the roster now states out loud when identity could
    not be established rather than letting success stand in for verification.

    Requires:
        - manager_session_id is a non-empty string
        - runner is a callable(argv, env=None) -> CompletedProcess-like
        - now_fn is a callable() -> epoch seconds

    Ensures:
        - LIVENESS (unchanged): probes `tmux has-session -t <name>` per manifest
          entry; returncode 0 → alive=True/status="live", else dead
        - IDENTITY: each row carries `persona` (the name, or None) and
          `persona_state`, one of allocated / none / unknown_no_bridge /
          unreadable — a null persona is NEVER emitted without a state saying why,
          so a missing identity and an absent bridge can never read the same
        - `identity_verified` per row is True iff persona_state is "allocated"
        - `age_seconds` is seconds since the manifest recorded the spawn, or None
          for legacy records predating spawn-time capture (honest absence, never
          a guess) — it is the EVIDENCE that separates a live spawn race from a
          SessionStart that ran and failed, both of which present as "no bridge"
        - Top-level `identity_complete` is True iff EVERY row is "allocated"
          AND the bridge scan read every file it found (R-1, Rio 2026-07-21: a
          blind scan is not a complete one — an unreadable bridge cannot be
          ruled out as belonging to a seat listed here). `identity_warning` is
          None in that case and otherwise NAMES each unverified seat and/or the
          blindness, so a caller cannot read this dict as identity-verified
          unless the dict says so
        - `unattributable_bridges` reports bridge files the scan could not read —
          the instrument declaring its own blind spot
        - Returns { sessions, manager_session_id, count, identity_complete,
                    identity_warning, unattributable_bridges }
        - model surfaces the persisted manifest model id (None when a pre-fix
          record predates model capture — honest absence, never a guess)
        - Never raises (a missing manifest yields an empty list)
        - identity_complete is `warning is None`, and _build_identity_warning returns a
          warning whenever unattributable_bridges > 0 — REGARDLESS OF ROW COUNT. So an
          EMPTY roster with a corrupt bridge is identity_complete=FALSE, not True.
          🔴 This bullet used to promise the opposite ("an empty roster is
          identity_complete=True with no warning — nothing was claimed"), and it was
          FALSE from the moment the R-1 fix landed at 6ef13065 — stale inside its own fix
          commit, which is what row e788fce2 was filed for. Measured there: 0 records +
          1 corrupt bridge -> identity_complete=False. The code and its test agreed; the
          contract was the one lying, and a contract is the half a reader trusts.

    Args:
        manager_session_id: lineage key
        runner: injected subprocess runner
        session_dir: injected session/manifest directory
        now_fn: injected clock (epoch seconds) for age computation

    Returns:
        dict: roster with liveness AND identity, plus an explicit statement of
              which identity questions it could not answer
    """
    path    = _manifest_path( manager_session_id, session_dir )
    records = _read_manifest( path )
    out     = []

    # One scan for the whole roster — N rows must not mean N directory globs.
    persona_index, unattributable, corrupt_bridges = _scan_persona_by_tmux_session( session_dir )
    now = now_fn()

    for r in records:
        name   = r[ "session_name" ]
        result = runner( [ "tmux", "has-session", "-t", name ] )
        alive  = getattr( result, "returncode", 1 ) == 0

        # A seat absent from the index has NO bridge on disk. That is genuinely
        # ambiguous — mid-spawn race or dead SessionStart — and is reported as
        # ambiguous rather than smoothed into "this child has no persona".
        identity   = persona_index.get( name, { "persona": None, "persona_state": PERSONA_STATE_UNKNOWN } )
        spawned_ts = r.get( "spawned_ts" )
        age        = ( now - spawned_ts ) if isinstance( spawned_ts, ( int, float ) ) else None

        out.append( {
            "session_name"      : name,
            "requested_role"    : r.get( "requested_role", "reviewer" ),
            "status"            : "live" if alive else "dead",
            "alive"             : alive,
            "model"             : r.get( "model" ),
            "persona"           : identity[ "persona" ],
            "persona_state"     : identity[ "persona_state" ],
            "identity_verified" : identity[ "persona_state" ] == PERSONA_STATE_ALLOCATED,
            "age_seconds"       : age
        } )

    warning = _build_identity_warning( out, unattributable, corrupt_bridges )

    return {
        "sessions"              : out,
        "manager_session_id"    : manager_session_id,
        "count"                 : len( out ),
        "identity_complete"     : warning is None,
        "identity_warning"      : warning,
        "unattributable_bridges": unattributable,
        "corrupt_bridges"       : corrupt_bridges
    }


def _recover_tmux_session( raw: str ) -> Optional[ str ]:
    """
    Best-effort: recover the `tmux_session` from a bridge whose JSON will not
    load, so a corrupt bridge can NAME ITS SEAT instead of being an anonymous
    count.

    🔴 WHY THIS EXISTS (Rio ⚡ 2026-07-21, correcting his own ratified claim, and
    mine by inheritance). The scan reported corrupt bridges as an unattributable
    COUNT on the reasoning that "attribution requires reading the file." That is
    false for the failure mode this fleet actually produces. A SPLICE — two
    writers racing on one path — is A VALID DOCUMENT WITH GARBAGE AFTER IT, and
    `raw_decode` stops at the end of the first object and hands it back whole.
    Measured on the preserved specimen: `json.load` raised "Extra data", while
    `raw_decode` returned tmux_session `cc-author-mr-radio-3` intact. That seat's
    identity was in readable bytes the entire time the fleet called it
    unattributable — including in the roster this function backs.

    THE BOUNDARY, because a correction without one is just sloppiness in the
    other direction: recoverable IFF THE FIRST OBJECT IS COMPLETE.
        splice / short-write-over-long  → first object intact  → NAMEABLE
        first object itself truncated   → crashed write, full disk → genuinely
                                          nothing to name, and this returns None
    Verified against real files on both sides of that line.

    ⚠️ WHAT THIS DELIBERATELY DOES NOT DO: it does not return the persona, and
    the caller does not put the recovered document into the index. A corrupt
    bridge may be STALE — that is the whole basis of R-1 — so handing back a
    persona name from it would trade an anonymous blind spot for a confidently
    wrong one. This names the SEAT so a human can go repair the FILE; it does
    not supply a value anyone should trust.

    Requires:
        - raw is the file's text (may be malformed)

    Ensures:
        - Returns the `tmux_session` string when the leading JSON object decodes
          and carries a non-empty one
        - Returns None when the first object is incomplete, is not a dict, or
          has no usable tmux_session
        - Never raises

    Args:
        raw: unparseable bridge file contents

    Returns:
        str|None: the named seat, or None when genuinely unattributable
    """
    try:
        obj, _end = json.JSONDecoder().raw_decode( raw )
    except ( json.JSONDecodeError, ValueError ):
        return None
    if not isinstance( obj, dict ): return None
    named = obj.get( "tmux_session" )
    return named.strip() if isinstance( named, str ) and named.strip() else None


def _scan_persona_by_tmux_session( session_dir: Path ) -> Tuple[ Dict[ str, Dict[ str, Any ] ], int, List[ Dict[ str, str ] ] ]:
    """
    Scan the session-bridge directory once and index persona identity by the
    child's `tmux_session` name.

    This is the READ side of the identity axis. The parent never learns a
    child's persona at spawn time — the child's SessionStart writes it into its
    own bridge file afterwards — so the only honest way for a roster to answer
    "who is in this seat?" is to go look at the bridges.

    A bridge whose JSON will not parse cannot be attributed to any seat (bridge
    filenames key on pid, not on tmux session), so it is COUNTED rather than
    silently skipped: a scan that was partially blind must say so, otherwise a
    resulting "no bridge" verdict overstates what the scan actually established.

    Requires:
        - session_dir is a Path (need not exist)

    Ensures:
        - Returns ( index, unattributable_bridge_count, corrupt_bridges ) where
          index maps tmux_session -> { "persona": str|None, "persona_state": str }
        - corrupt_bridges lists { tmux_session, path } for every unparseable
          bridge whose SEAT could still be recovered (see _recover_tmux_session).
          The count KEEPS ITS EXACT PRIOR MEANING — every unreadable file still
          increments it, named or not — so identity_complete is unaffected by
          the naming and a recovered name never reads as a repaired file
        - a recovered document is NEVER merged into the index: a corrupt bridge
          may be stale, so its persona is not trusted, only its seat is named
        - persona_state is PERSONA_STATE_ALLOCATED when voice_persona is a dict
          carrying a non-empty string name (persona is that name)
        - persona_state is PERSONA_STATE_NONE when voice_persona is absent or
          explicitly null — the child wrote a bridge but has no persona in it
          (normal mid-boot; a failure only once aged — see the state vocabulary)
        - persona_state is PERSONA_STATE_UNREADABLE when voice_persona is
          present but malformed (not a dict, or a dict with no usable name);
          the record was found but the identity cannot be read from it
        - persona is None for every state except ALLOCATED — a name is only
          ever emitted when it was actually read
        - Bridges with no `tmux_session` field are ignored (not attributable)
        - Bridges whose JSON is unreadable/corrupt increment the returned count
        - Buffer/listener sidecar files are skipped (they are not bridges)
        - Never raises (an absent or unlistable session_dir yields ( {}, 0, [] ))

    Args:
        session_dir: directory holding cc-*.json bridge files

    Returns:
        tuple: ( { tmux_session: { persona, persona_state } }, unattributable_count,
                 [ { tmux_session, path } ] )
    """
    index         : Dict[ str, Dict[ str, Any ] ] = { }
    unattributable = 0
    corrupt        : List[ Dict[ str, str ] ] = [ ]

    try:
        candidates = sorted( session_dir.glob( "cc-*.json" ) )
    except OSError:
        return index, unattributable, corrupt

    for path in candidates:
        if "buffer" in path.name or "listener" in path.name: continue
        try:
            raw = path.read_text()
        except ( OSError, UnicodeDecodeError ):
            unattributable += 1
            continue
        try:
            data = json.loads( raw )
        except ( json.JSONDecodeError, ValueError ):
            unattributable += 1
            named = _recover_tmux_session( raw )
            if named: corrupt.append( { "tmux_session": named, "path": str( path ) } )
            continue
        if not isinstance( data, dict ):
            unattributable += 1
            continue

        tmux_session = data.get( "tmux_session" )
        if not tmux_session or not isinstance( tmux_session, str ): continue

        raw = data.get( "voice_persona" )
        if raw is None:
            entry = { "persona": None, "persona_state": PERSONA_STATE_NONE }
        elif isinstance( raw, dict ):
            name  = raw.get( "name" )
            if isinstance( name, str ) and name.strip():
                entry = { "persona": name.strip(), "persona_state": PERSONA_STATE_ALLOCATED }
            else:
                entry = { "persona": None, "persona_state": PERSONA_STATE_UNREADABLE }
        else:
            entry = { "persona": None, "persona_state": PERSONA_STATE_UNREADABLE }

        index[ tmux_session ] = entry

    return index, unattributable, corrupt


def _build_identity_warning(
    rows                  : List[ Dict[ str, Any ] ],
    unattributable_bridges: int,
    corrupt_bridges       : Optional[ List[ Dict[ str, str ] ] ] = None
) -> Optional[ str ]:
    """
    Compose the caller-facing sentence that REFUSES to let an all-green liveness
    roster be read as identity-verified.

    Returns None ONLY when every seat's identity was established AND the scan
    read every bridge it found — the roster warns about exactly what it could
    not answer, so the warning never becomes background noise a caller skips.

    🔴 A BLIND SCAN IS NOT A COMPLETE ONE, EVEN WHEN EVERY ROW LOOKS ALLOCATED.
    Found by Rio 2026-07-21 (R-1) against the first version of this function,
    which returned early on "no unverified rows" and dropped the blindness count
    on the floor — reporting identity_complete=True with unreadable bridges
    sitting on disk. That was this commit's own thesis inverted: the roster
    existed because an instrument sounded authoritative while silent on what it
    could not answer.

    WHY the blind case genuinely is incomplete, not merely surprising — the
    reason is load-bearing, so do not "simplify" it back: a bridge is attributed
    to a seat by the `tmux_session` field INSIDE it. When a bridge cannot be
    read, its tmux_session is unknown, so it CANNOT BE RULED OUT as belonging to
    a seat listed here — and a later-sorting bridge overwrites an earlier one in
    the index. An unreadable file may therefore be the CURRENT bridge for a seat
    this roster just reported as `allocated` under a stale name. Every row
    looking answered does not establish that every row was answered CORRECTLY.

    Requires:
        - rows is the assembled roster list (each row has session_name,
          persona_state, age_seconds)
        - unattributable_bridges is a non-negative count from the bridge scan

    Ensures:
        - Returns None IFF every row is PERSONA_STATE_ALLOCATED **AND**
          unattributable_bridges is 0 — both conditions, one source for the flag
        - Names EVERY unverified seat with its state, plus its age in whole
          seconds when the manifest recorded a spawn time (age is the evidence
          separating a live race from a dead SessionStart)
        - Reports scan blindness WHETHER OR NOT any row was unverified, and says
          which of the two situations the reader is in
        - Never raises

    Args:
        rows: assembled roster rows
        unattributable_bridges: bridges the scan could not parse or attribute

    Returns:
        str|None: the warning, or None when identity is fully established
    """
    unverified = [ r for r in rows if r[ "persona_state" ] != PERSONA_STATE_ALLOCATED ]
    if not unverified and not unattributable_bridges: return None

    if unverified:
        parts = []
        for r in unverified:
            age = r.get( "age_seconds" )
            if age is None:
                parts.append( f"{r[ 'session_name' ]} ({r[ 'persona_state' ]}, age unknown)" )
            else:
                parts.append( f"{r[ 'session_name' ]} ({r[ 'persona_state' ]}, {int( age )}s old)" )
        warning = (
            f"{len( unverified )} of {len( rows )} seat(s) could NOT be identity-verified: "
            + ", ".join( parts )
            + ". This roster answers LIVENESS; a live row is not proof of who is in it. "
              "Do not address these seats by persona name — confirm identity out of band."
        )
    else:
        warning = (
            f"Every one of {len( rows )} seat(s) resolved to a persona, but identity is NOT complete: "
            "the bridge scan was partially blind."
        )

    if unattributable_bridges:
        warning += (
            f" NOTE: the bridge scan skipped {unattributable_bridges} unreadable bridge file(s). "
        )
        named = [ c for c in ( corrupt_bridges or [ ] ) if c.get( "tmux_session" ) ]
        if named:
            # The seat IS recoverable from a spliced bridge, so say WHOSE it is
            # rather than leaving a nameable seat anonymous — that anonymity is
            # what let a live seat sit unaddressable while the fleet counted it
            # as one faceless bad file.
            warning += (
                "Of those, " + str( len( named ) ) + " could still be attributed: "
                + ", ".join( f"{c[ 'tmux_session' ]} ({c[ 'path' ]})" for c in named )
                + " — the file is corrupt but the seat is known; repair it rather than guessing. "
                  "The persona inside a corrupt bridge is NOT reported, because it may be stale. "
            )
        warning += (
            "An unreadable bridge's tmux_session cannot always be read, so it cannot be ruled out as "
            "belonging to a seat listed here"
        )
        warning += (
            " — an 'unknown_no_bridge' verdict above may be scan blindness rather than a missing bridge."
            if unverified else
            " — a seat reported as allocated may be named from a stale bridge the unreadable one supersedes."
        )
    return warning


def reap_stale_spawned(
    manager_session_id : str,
    *,
    is_stale           : Callable,
    reason             : str = "idle-ttl auto-reap",
    runner             : Callable = default_runner,
    session_dir        : Path = SESSION_DIR,
    reconcile_items_fn : Optional[ Callable ] = None
) -> Dict[ str, Any ]:
    """
    Idle-TTL auto-reap backstop (decision #3): reap spawned sessions the
    `is_stale` predicate flags, so a crashed/forgotten manager never strands
    reviewers burning OAuth.

    The staleness PREDICATE is injected — the host-side caller supplies one that
    checks the child's bridge mtime against the configured idle TTL (and/or tmux
    liveness); this keeps the reap LOGIC unit-testable without real bridges/tmux.

    Requires:
        - manager_session_id is a non-empty string
        - is_stale is a callable(session_name) -> bool
        - runner is a callable(argv, env=None) -> CompletedProcess-like

    Ensures:
        - Scans this manager's manifest; reaps (via dismiss_sessions) exactly the
          session_names for which is_stale(name) is True
        - When none are stale, returns { reaped: [], remaining: [all names] }
          without touching tmux or the manifest
        - When some are stale, delegates to dismiss_sessions (idempotent kill +
          manifest update) and returns its result augmented with reaped=stale
        - Never raises

    Args:
        manager_session_id: lineage key
        is_stale: predicate flagging a session_name as idle/dead
        reason: teardown reason recorded on the reap
        runner: injected subprocess runner
        session_dir: injected session/manifest directory
        reconcile_items_fn: forwarded to dismiss_sessions' reap-RECONCILE seam.
            None by default (this path has NO live caller yet — dormant). When a
            LIVE caller is wired, it MUST pass `_default_reconcile_store_items`
            here (as the MCP wrapper does), else a stale-reaped worker's store
            items silently orphan — the exact failure d647b531 closes, one level up.

    Returns:
        dict: reap result
    """
    path    = _manifest_path( manager_session_id, session_dir )
    records = _read_manifest( path )
    stale   = [ r[ "session_name" ] for r in records if is_stale( r[ "session_name" ] ) ]

    if not stale:
        return { "reaped": [], "remaining": [ r[ "session_name" ] for r in records ] }

    result = dismiss_sessions(
        manager_session_id, session_names=stale, reason=reason,
        write_memento=False, runner=runner, session_dir=session_dir,
        reconcile_items_fn=reconcile_items_fn   # forward — a LIVE wiring MUST pass _default_reconcile_store_items
    )
    result[ "reaped" ] = stale
    return result


def resolve_manager_identity(
    cc_meta             : Optional[ Dict[ str, Any ] ],
    fallback_session_id : Optional[ str ] = None
) -> "tuple":
    """
    Extract (manager_session_id, manager_persona) from a session-bridge metadata
    dict (as returned by session_bridge.get_session_metadata).

    Requires:
        - cc_meta is the bridge metadata dict or None
        - fallback_session_id is used when the bridge has no session id

    Ensures:
        - manager_session_id prefers stable_session_id, then session_id, then the
          fallback (lineage must be stable across /clear → prefer the stable id)
        - manager_persona is voice_persona.name, falling back to display_name,
          else None (the spawner then slugs the session_id for the topic)
        - Never raises (treats None/missing fields gracefully)

    Args:
        cc_meta: session bridge metadata
        fallback_session_id: last-resort session id

    Returns:
        (manager_session_id, manager_persona)
    """
    meta    = cc_meta or {}
    vp      = meta.get( "voice_persona" ) or {}
    persona = vp.get( "name" ) or vp.get( "display_name" )
    sid     = meta.get( "stable_session_id" ) or meta.get( "session_id" ) or fallback_session_id
    return sid, persona


def _spawn_model_id( value: Optional[ str ], config_mgr: Any ) -> Optional[ str ]:
    """
    Turn one spawn-role model setting into the id passed to `claude --model`.

    Requires:
        - value is the role key's string, or None when the key is absent
        - config_mgr exposes .get_required( key, silent= )

    Ensures:
        - None, or a blank string, returns None (no --model flag)
        - a tier name (haiku / sonnet / opus / fable, any case) returns the id in
          `model tier <name>`, or the lowercase tier name when that key is absent
        - any other value returns itself without surrounding space
        - never raises
    """
    if value is None or not value.strip(): return None
    from cosa.config.configuration_manager import MissingConfigKeyError
    try:
        return resolve_model( value, config_mgr )
    except MissingConfigKeyError:
        return value.strip().lower()                                       # only a tier name reads a key, so this is the alias


def resolve_spawn_config( config_mgr: Any ) -> Dict[ str, Any ]:
    """
    Resolve spawn-related INI keys via a ConfigurationManager, with defaults.

    Requires:
        - config_mgr is a ConfigurationManager (or test double exposing
          .get(key, default=, return_type=, silent=) and .get_required(key, silent=)) or None

    Ensures:
        - Returns { spawn_cap, ack_timeout_seconds, write_memento_default,
          spawn_models } with documented defaults (8, 120, True, all-None model
          map) when config_mgr is None or a key is absent
        - spawn_models maps each spawn role (reviewer / author / observer /
          manager / default) to its configured model id, or None when the key is absent
          (absent → no --model flag → child inherits the user default, fail-open).
        - a role key that holds a tier name (haiku / sonnet / opus / fable) maps to
          the id in `model tier <name>`; when that key is absent too, the bare tier
          name is kept, which `claude --model` reads as an alias (fail-open).
          The MCP wrapper resolves a child's model as explicit-param → role key →
          the "default" key (covers unknown/new roles) → None.
        - Never raises

    Args:
        config_mgr: configuration source or None

    Returns:
        dict of resolved spawn config
    """
    cap    = DEFAULT_SPAWN_CAP
    ack    = 120
    wm     = True
    models = { "reviewer": None, "author": None, "observer": None, "manager": None, "default": None }
    # Reap-memento coordination knobs (row 0a36d83d) — defaults track reap_memento's.
    mem_window   = reap_memento.DEFAULT_WINDOW_SECONDS
    mem_bytes    = reap_memento.DEFAULT_MIN_BYTES
    mem_timeout  = reap_memento.DEFAULT_ASK_TIMEOUT_SEC
    mem_interval = reap_memento.DEFAULT_POLL_INTERVAL_SEC
    if config_mgr is not None:
        cap = config_mgr.get( "cc session spawn max reviewers",
                              default=DEFAULT_SPAWN_CAP, return_type="int", silent=True )
        ack = config_mgr.get( "cc session spawn reviewer ack timeout seconds",
                              default=120, return_type="int", silent=True )
        wm  = config_mgr.get( "cc session spawn write memento default",
                              default=True, return_type="boolean", silent=True )
        for spawn_role in models:
            models[ spawn_role ] = _spawn_model_id( config_mgr.get( f"cc session spawn model {spawn_role}",
                                                                    default=None, return_type="string", silent=True ), config_mgr )
        mem_window   = config_mgr.get( "cc session reap memento freshness window seconds",
                                       default=reap_memento.DEFAULT_WINDOW_SECONDS, return_type="int", silent=True )
        mem_bytes    = config_mgr.get( "cc session reap memento min bytes",
                                       default=reap_memento.DEFAULT_MIN_BYTES, return_type="int", silent=True )
        mem_timeout  = config_mgr.get( "cc session reap memento ask timeout seconds",
                                       default=reap_memento.DEFAULT_ASK_TIMEOUT_SEC, return_type="int", silent=True )
        mem_interval = config_mgr.get( "cc session reap memento poll interval seconds",
                                       default=reap_memento.DEFAULT_POLL_INTERVAL_SEC, return_type="int", silent=True )
    return { "spawn_cap": cap, "ack_timeout_seconds": ack, "write_memento_default": wm,
             "spawn_models": models,
             "reap_memento_window_seconds"   : mem_window,
             "reap_memento_min_bytes"        : mem_bytes,
             "reap_memento_ask_timeout_sec"  : mem_timeout,
             "reap_memento_poll_interval_sec": mem_interval }


def _slug( text: str ) -> str:
    """
    Lowercase, keep alnum/-/_, collapse other runs to a single '-'. For session
    names + DM topics — matches the dm-{persona} convention (e.g. "Mr. Radio" →
    "mr-radio") used by the PG-6 slug.
    """
    out = "".join( c if c.isalnum() or c in "-_" else "-" for c in text.strip().lower() )
    while "--" in out:
        out = out.replace( "--", "-" )
    return out.strip( "-" ) or "anon"


# ── Quick smoke test ──────────────────────────────────────────────────────────

def quick_smoke_test():
    """Self-contained smoke test using a fake runner + temp manifest dir."""
    import tempfile

    print( "session_spawner smoke test" )
    print( "===========================" )

    class _FakeRunner:
        def __init__( self ): self.calls = []
        def __call__( self, argv, env=None ):
            self.calls.append( ( argv, env ) )
            class _R: returncode = 0; stdout = argv[ -1 ]; stderr = ""
            return _R()

    # render: token substitution + memento prepend
    r = render_task_prompt( "Review {section} as {role}", { "section": "A", "role": "reviewer" } )
    assert r == "Review A as reviewer", r
    r2 = render_task_prompt( "do {x}", { "x": "y" }, seed_memento="I wrote this plan." )
    assert "Prior context" in r2 and "do y" in r2
    # unknown placeholder left intact, no raise
    assert render_task_prompt( "keep {unknown}", {} ) == "keep {unknown}"
    print( "  ✓ render_task_prompt: tokens, memento, unknown-placeholder safe" )

    with tempfile.TemporaryDirectory() as tmp:
        sd     = Path( tmp )
        runner = _FakeRunner()

        # cap enforcement (flag pattern — no unreachable assert lines)
        over_capped = under_capped = False
        try:
            spawn_sessions( 99, "t", "mgr", script_path="x", spawn_cap=8, runner=runner, session_dir=sd )
        except ValueError:
            over_capped = True
        try:
            spawn_sessions( 0, "t", "mgr", script_path="x", runner=runner, session_dir=sd )
        except ValueError:
            under_capped = True
        assert over_capped and under_capped, "cap bounds must raise ValueError"

        # spawn 3 → manifest has 3; topic keys on PERSONA, manifest on session_id
        #
        # 🔴 THE SMOKE BODY STATES THE FLEET WORLD RATHER THAN READING THE OPERATOR'S
        # DIAL. `cc session fleet size cap` is rewritten in place by the fleet-size
        # slider and changes whenever the staffing call does — it read 9 one morning
        # and 2 the same afternoon, and this three-seat spawn went red on the second
        # read while the code was untouched. Injecting at `fleet_config_fn` /
        # `fleet_census_fn` leaves the real gate running; it just stops the smoke
        # asserting the operator's current preference (Rick's ruling 2026-09-08).
        smoke_fleet = { "fleet_config_fn" : lambda: None,
                        "fleet_census_fn" : lambda: [] }
        res = spawn_sessions( 3, "Review {section}", "mgr-abc", script_path="x",
                              manager_persona="Tiberius", role="reviewer",
                              runner=runner, session_dir=sd, tokens={ "section": "A" },
                              **smoke_fleet )
        assert len( res[ "spawned" ] ) == 3
        assert res[ "collection_topic" ] == "dm-tiberius"
        assert res[ "manager_persona" ] == "Tiberius"
        assert res[ "spawned" ][ 0 ][ "session_name" ] == "cc-reviewer-tiberius-1"
        assert all( s[ "status" ] == "spawned" for s in res[ "spawned" ] )
        # MULTI-WORD persona: DM topic on sep="_" (canonical, "dm-mr_radio") but
        # tmux session name on sep="-" ("cc-author-mr-radio-1") — the two MUST NOT
        # share a separator (one-name mandate 2026-06-22).
        mw = spawn_sessions( 1, "t", "mgr-mw", script_path="x", manager_persona="Mr. Radio",
                             role="author", runner=runner, session_dir=sd, **smoke_fleet )
        assert mw[ "collection_topic" ] == "dm-mr_radio", mw[ "collection_topic" ]
        assert mw[ "spawned" ][ 0 ][ "session_name" ] == "cc-author-mr-radio-1"
        listed = list_spawned_sessions( "mgr-abc", runner=runner, session_dir=sd )
        assert listed[ "count" ] == 3 and all( s[ "alive" ] for s in listed[ "sessions" ] )
        print( "  ✓ spawn 3 → manifest + list (all live)" )

        # dismiss one → 2 remain
        one = res[ "spawned" ][ 0 ][ "session_name" ]
        d   = dismiss_sessions( "mgr-abc", session_names=[ one ], runner=runner, session_dir=sd )
        assert d[ "dismissed" ][ 0 ][ "status" ] == "killed"
        assert len( d[ "remaining" ] ) == 2
        # dismiss all (None) → manifest deleted
        d2 = dismiss_sessions( "mgr-abc", runner=runner, session_dir=sd )
        assert d2[ "remaining" ] == []
        assert not _manifest_path( "mgr-abc", sd ).exists()
        print( "  ✓ dismiss (explicit + all) reaps + clears manifest" )

        # dry-run does NOT persist
        dr = spawn_sessions( 2, "t", "mgr-dry", script_path="x", dry_run=True, runner=runner, session_dir=sd, **smoke_fleet )
        assert dr[ "dry_run" ] and not _manifest_path( "mgr-dry", sd ).exists()
        print( "  ✓ dry-run leaves no manifest" )

        # idle-TTL auto-reap: predicate flags one of two as stale
        spawn_sessions( 2, "t", "mgr-reap", script_path="x", manager_persona="Rio",
                        runner=runner, session_dir=sd, **smoke_fleet )
        none_stale = reap_stale_spawned( "mgr-reap", is_stale=lambda n: False, runner=runner, session_dir=sd )
        assert none_stale[ "reaped" ] == [] and len( none_stale[ "remaining" ] ) == 2
        one_stale  = reap_stale_spawned( "mgr-reap", is_stale=lambda n: n.endswith( "-1" ),
                                         runner=runner, session_dir=sd )
        assert one_stale[ "reaped" ] == [ "cc-reviewer-rio-1" ]
        assert one_stale[ "remaining" ] == [ "cc-reviewer-rio-2" ]
        print( "  ✓ reap_stale_spawned reaps only predicate-flagged sessions" )

        # role in the name + lowest-free index across roles AND batches
        author = spawn_sessions( 1, "t", "mgr-roles", script_path="x", manager_persona="Rio",
                                 role="author", runner=runner, session_dir=sd, **smoke_fleet )
        assert author[ "spawned" ][ 0 ][ "session_name" ] == "cc-author-rio-1"
        spawn_sessions( 3, "t", "mgr-batch", script_path="x", manager_persona="Rio", runner=runner,
                        session_dir=sd, **smoke_fleet )
        batch2 = spawn_sessions( 2, "t", "mgr-batch", script_path="x", manager_persona="Rio", runner=runner,
                                 session_dir=sd, **smoke_fleet )
        assert [ s[ "session_name" ] for s in batch2[ "spawned" ] ] == [ "cc-reviewer-rio-4", "cc-reviewer-rio-5" ]
        print( "  ✓ role-in-name + lowest-free index across roles/batches (no collision)" )

    print( "\nAll session_spawner smoke tests: ✓ passed" )


if __name__ == "__main__":  # pragma: no cover  # __name__ is never "__main__" under an import, so this line cannot execute in any in-process test
    quick_smoke_test()
