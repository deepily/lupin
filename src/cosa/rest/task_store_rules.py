"""
Structural validation rules for the unified task store, as pure functions.

The API enforces structural invariants here; role and social rules stay in practice.
The module covers four areas:

    - enum membership for status, item_class, gate_class, priority, urgency and authority
    - the receipt_refs key whitelist and the shape rule for each key
    - typed blocked_by refs of the form {kind: item|persona|user, id}
    - transition rules: terminal states are append-only, done needs valid receipts,
      and blocked needs next_chase_ts plus at least one typed blocked_by ref

Every function is pure: callers pass state in and get a list of error strings back.
An empty list means valid. The router maps a non-empty list to HTTP 422, so the
repository never sees invalid input. A log_line receipt has the shape
"<scope>/<rel-path>:<lineno>" and its file must exist.

The design record is planning-is-prompting/src/rnd/2026.06.11-unified-task-store-design.md, in the
planning-is-prompting repo, not this one.
"""

import os
import re
import subprocess
import uuid
from typing import Optional

from lupin_mcp.persona_normalization import canonical_persona_key


# ---------------------------------------------------------------------------
# Enums (design §2.1) — plain tuples, app-validated (house style: no PG ENUM)
# ---------------------------------------------------------------------------

VALID_STATUSES         = ( "not_approved", "queued", "claimed", "in_progress", "blocked", "parked", "review", "done", "dropped", "wont_fix" )
TERMINAL_STATUSES      = ( "done", "dropped", "wont_fix" )
VALID_ITEM_CLASSES     = ( "task", "decision", "review_request", "bug", "gate" )

# The deliberate-hold status (2026-07-19). A row is `parked` when a HUMAN ruled it
# not-now: approved, not abandoned, not blocked on anything. `queued` then means,
# honestly, "actually workable now". NON-terminal by design — parking buys bounded,
# self-expiring silence, never an exit.
#
# The VOCABULARY lives here with the other enums (one home for the store's words);
# the READ-TIME predicate over it lives in `task_store_owed`, which imports these.
# The dependency runs owed -> rules and never back, so `task_store_rules` keeps its
# purity contract ("no DB, no HTTP") while the SQLAlchemy twin stays out of it.
PARK_STATUS              = "parked"
QUEUED_STATUS            = "queued"

# The park ENTRY set. Park is legal from these statuses. This is what makes
# re-admitting expired-parked rows to the owed set an exact RESTORATION rather than
# a widening: such a row provably came from queued/in_progress, so it can never drag
# in a blocked/claimed/review row. A `parked_from_status` COLUMN was rejected — Rick's
# standing rule, a new field where a rule suffices.
#
# ⚠️ ENTRY, not ADMISSION — the two are no longer the same set (store row aa543525,
# 2026-07-27). `parked -> parked` is ALSO legal (see `is_park_legal_from`), but it is
# a RE-ENTRY, not an entry, and it must NOT be added here: this tuple is the set whose
# subset relation to OWED_BASE_STATUSES carries the restoration proof, and `parked` is
# not an owed status. Widening this tuple to include it would trip the import-time
# assert in `task_store_owed` — correctly, because the proof it guards is about where
# parked rows COME FROM, and a re-park introduces no new provenance.
PARK_LEGAL_FROM_STATUSES = ( "queued", "in_progress" )

# The waiting status (store row 00a6bde2, 2026-07-25). Named here for the same reason
# PARK_STATUS is: the word belongs with the other enums, the READ-TIME predicate over
# it (`blocker_is_terminal`) lives in `task_store_owed`.
#
# WHY IT EARNED A CONSTANT. `blocked` is the ONE status that cannot self-heal. A parked
# row's chase expires at read time and it rejoins the owed count with no human action;
# a blocked row's EDGE is never recomputed at all. So the only status with no
# self-healing arm was also the only one with no staleness oracle — six rows sat
# unsatisfiable for up to eight days before two seats found them by hand.
BLOCKED_STATUS           = "blocked"

# ── THE HOLDING AREA (Rick's P0, 2026-09-02) ────────────────────────────────────
#
# Two words, deliberately asymmetric, because they answer different questions and
# borrowing one shape for the other breaks a live reader.
#
# `wont_fix` is TERMINAL. A row nobody will act on, closed on purpose rather than
# left to rot in the owed count. Terminal membership is not a convenience here —
# it is what hides the row from EVERY denylist reader in one edit (the two
# `TERMINAL_STATUSES.notin_` filters in task_repository), gives it no out-edges
# through the derived LEGAL_TRANSITIONS graph, and keeps `blocker_is_terminal`
# honest: a row blocked on a won't-fix row IS unblocked, because nothing further
# is coming.
WONT_FIX_STATUS          = "wont_fix"

# `not_approved` is NOT terminal, and must never be added to TERMINAL_STATUSES to
# borrow its hiding. Doing so would tell `blocker_is_terminal` that a row waiting
# on an unapproved row is free to proceed — the exact opposite of the truth — and
# would break the rejoin logic, which reads terminality as "no further movement".
# An unapproved row's whole point is that it is WAITING for movement.
#
# It is a PRE-queued state: filed, not yet admitted to anyone's board.
NOT_APPROVED_STATUS      = "not_approved"

# The board-invisibility set — what an un-status'd query drops. TERMINAL plus the
# holding area, and it exists precisely BECAUSE the two have different reasons to
# be invisible: terminal rows are finished, `not_approved` rows have not started.
# Kept as its own name so a future reader cannot mistake "hidden from the board"
# for "terminal", which is the confusion the paragraph above exists to prevent.
BOARD_INVISIBLE_STATUSES = TERMINAL_STATUSES + ( NOT_APPROVED_STATUS, )
VALID_GATE_CLASSES     = ( "none", "manager", "operator" )
# Priority value space. WIDENED from P0-P3 to P0-P5 on 2026-09-07 (Rick's broadcast
# e254ec7d): "the editors for the tickets will mean that you need to have a range of
# P0 through P5." P5 is the new floor AND the new default for every creation path.
#
# THE ORDER MATTERS AND IT IS NOT WHAT THE INSTRUCTION SOUNDS LIKE: P4 and P5 were not
# legal values before this line changed, so a default flipped to P5 first would have
# made every create fail validation here. The enum widens, THEN the defaults move.
#
# Read by BOTH validators — the create path at ~:978 and the edit path at ~:2000 — so
# this tuple is the single decider and neither one carries its own copy.
VALID_PRIORITIES       = ( "P0", "P1", "P2", "P3", "P4", "P5" )
# proactive-manager A2 (fcb5dbc0): operator-gate TIME-SENSITIVITY, distinct from the
# `priority` IMPORTANCE field. Default "normal". The arbiter (single pusher) routes an
# operator gate by this: urgent→interrupt, normal→digest, low→queue-until-pulled.
VALID_URGENCIES        = ( "urgent", "normal", "low" )
VALID_AUTHORITIES      = ( "standing", "user_direct", "manager_relay" )
VALID_BLOCKED_BY_KINDS = ( "item", "persona", "user" )

# Class-scoped owner guard (persona-key follow-on policy, 2026-07-11 / task
# c03d1870). The OWNED-WORK item classes: an omitted owner_persona on CREATE
# defaults to the creator's persona (see persona_from_created_by) — forgiving,
# never a hard 422. The operator-queue classes (decision/gate) stay ownerless
# BY DESIGN (Rick's court), so they are DELIBERATELY excluded here.
DEFAULT_OWNER_CLASSES  = ( "task", "bug", "review_request" )

# Legal-transition graph (Phase 2.1, ratified 2026-06-15). The RATIFIED graph:
# every NON-terminal status may move to every OTHER status; terminal statuses
# (done/dropped) have NO out-edges (append-only finality); same->same is a no-op.
# This is BEHAVIOR-PRESERVING — it makes the Phase-1 implicit graph EXPLICIT so a
# future tightening has one home (and the mirror-edge regression can prove the
# live hook's edges stay legal). Derived from the enums, never hand-listed.
LEGAL_TRANSITIONS = {
    src: tuple( dst for dst in VALID_STATUSES if dst != src )
    for src in VALID_STATUSES if src not in TERMINAL_STATUSES
}

# Receipt key whitelist + shape rules (design §4.1 AC1)
# The card a manager cites to un-park a row. Not a closing key: it never closes anything, and the
# server, not the caller, decides whether it counts (task_promotion_gate.unpark_card_refusal).
APPROVAL_CARD_KEY = "approval_card"

# The dev row a test-VM original is closed for (row 311aac51). It closes a row only through
# is_vm_propagator_close; the router refuses it anywhere else.
DEV_ROW_RECEIPT_KEY = "dev_row"

# The VM row a dev copy is closed for, when the VM original closed first (Rick, 8 Dec 2026). It closes a row
# only through is_vm_copy_close; the router refuses it anywhere else.
VM_ROW_RECEIPT_KEY = "vm_row"

RECEIPT_KEY_WHITELIST = ( "commit", "test_run", "qid", "doc_path", "log_line", "operator_attestation", "manager_attestation", APPROVAL_CARD_KEY, DEV_ROW_RECEIPT_KEY, VM_ROW_RECEIPT_KEY )

# The subset a THIRD PARTY can independently check without taking the closer's word
# (row 9bfb4b73). The others are not junk — they are context — but `doc_path` and
# `log_line` only prove a file exists, which is true whether or not the work landed,
# and `qid` names a question rather than an outcome. None of the three can carry a
# close on its own.
CHECKABLE_RECEIPT_KEYS = ( "commit", "test_run" )

# ---------------------------------------------------------------------------
# The operator attestation (Rick's ruling, 2026-09-04, row 1e12cc08)
# ---------------------------------------------------------------------------
#
# "HIS CLICK IS THE RECEIPT." Rick can already mark a row won't-fix from the
# progressive-disclosure controls and cannot mark one FIXED, and he named the cost
# himself: "I'm not waiting around for you guys to do proper task list hygiene." A
# board whose only human-driven terminal verb is a NEGATIVE one drifts toward an
# inflated open count, and the ticket ratio gate reads that count.
OPERATOR_ATTESTATION_KEY = "operator_attestation"

# 🔴 TWO PROPERTIES, KEPT APART ON PURPOSE — AND CONFLATING THEM IS THE ONE WAY TO
# BUILD THIS WRONG. An attestation is SUFFICIENT TO CLOSE and is NOT INDEPENDENTLY
# CHECKABLE: its whole content is that a human looked and said so. Adding it to
# CHECKABLE_RECEIPT_KEYS would have been the one-line version of this change, and it
# would have silently redefined that constant to mean "sufficient", taking the
# doc_path/log_line refusal's stated reason — "something a third party can
# independently check" — with it. So the closing set is its own name.
#
# This is also María's constraint 1 falling out of the data model rather than out of
# a convention somebody has to remember: a reader looking at a closed row sees the
# KEY, and `operator_attestation: "rick"` cannot be mistaken for `commit: "f4e0370"`.
# ---------------------------------------------------------------------------
# The manager attestation (Rick's ruling, 2026-09-10, row adaf7698)
# ---------------------------------------------------------------------------
#
# "A manager should be able to close a ticket. That is not a matter of state security."
# Scope ruled ~17:28 EDT: close only, and a manager's close COUNTS toward the
# create/close ratio like any other close.
#
# A decision row's product is a ruling, so it has no commit and no test run to cite,
# and every agent seat is refused `operator_attestation`. This key is what closes it.
# Its own key rather than a reuse of the operator's, so a reader of a closed row can
# tell "a manager said so" from "Rick said so" from "commit f4e0370".
#
# ⚠️ THE SAME SPLIT AS THE OPERATOR KEY, AND FOR THE SAME REASON. This module only
# checks the SHAPE. Whether the caller is a manager is decided in the ROUTER, by
# `_resolved_manager_attestation`, which also overwrites the caller's value with the
# identity the server resolved.
MANAGER_ATTESTATION_KEY = "manager_attestation"

CLOSING_RECEIPT_KEYS = CHECKABLE_RECEIPT_KEYS + ( OPERATOR_ATTESTATION_KEY, MANAGER_ATTESTATION_KEY )

# Shape only — 1..255 chars, no control characters. The column is String(255), the
# same cap `task_events.actor` carries.
#
# ⚠️ THIS PATTERN AUTHENTICATES NOTHING, AND SAYING SO HERE IS LOAD-BEARING. The
# rules module is PURE: it has no request, no token, no account. It cannot tell
# Rick's attestation from an agent typing {"operator_attestation": "rick"} straight
# at the API, and it must not be read as though it could. The enforcement lives in
# the ROUTER, where `account_email` exists — see `_resolved_operator_attestation` in
# routers/tasks.py. A future reader who moves that check down here to "tidy it up"
# re-opens the hole this key was designed around, because the fact the check needs
# does not exist at this layer.
OPERATOR_ATTESTATION_PATTERN = re.compile( r"^[^\x00-\x1f\x7f]{1,255}$" )


# ---------------------------------------------------------------------------
# Unscoped-query guard (design 2026.07.07 task_query unscoped-guard — Option B)
# ---------------------------------------------------------------------------
#
# Rick's operational mandate (voice, 2026-07-07): the task DB only grows; make
# task_query FAIL so nobody can pull hundreds/thousands of rows. The guard is a
# REPOSITORY-layer enforcement (universal, un-bypassable by any repo-direct
# caller) that HARD-FAILS a BARE, unscoped query that would return more than
# UNSCOPED_QUERY_THRESHOLD non-terminal rows — UNLESS the caller passes an
# explicit `unscoped_audit=True` (the deliberate-full-sweep escape the arbiter
# and the two UI board cards use).

# The row ceiling for an unscoped pull. Counted NON-terminal always (done/dropped
# are excluded from the count, mirroring the default query payload).
UNSCOPED_QUERY_THRESHOLD = 50

# A non-terse pull returning more than this many rows earns an OBSERVABLE WARN
# (never a failure — María #3 warn-not-fail): a nudge toward terse=True. Distinct
# axis from UNSCOPED_QUERY_THRESHOLD (that gates unscoped SIZE; this nudges
# non-terse WEIGHT), same number by coincidence, not by coupling.
NONTERSE_WARN_THRESHOLD = 50

# The RESPONSE BYTE BUDGET (mini-plan 02 T3, 2026-07-21). `limit` caps ROWS, and a
# row cap is NOT a size cap: measured 2026-07-21, the SAME 100-row default page is
# 21,379 chars terse and 424,209 chars full, because rows carry multi-KB bodies with
# stacked amendments. The one knob that existed governed the wrong quantity, so a
# properly-SCOPED query (owner_persona="mr radio" + include_terminal) still returned
# 387,119 chars ~= 97k tokens into a caller's context.
#
# Serialization stops once the accumulated payload reaches this many characters and
# the response says so (`truncated: true`) alongside the honest `total`. It is a
# SECOND, independent bound beside `limit` — neither subsumes the other, and NEITHER
# may ever stop silently.
#
# 100,000 chars ~= 25k tokens: comfortably above the heaviest measured TERSE page
# (21,379), so the cheap shape is never truncated, while the expensive shape is
# capped at roughly a quarter of the blowup that motivated this.
RESPONSE_CHAR_BUDGET = 100_000

# "scoped" = ANY genuinely-narrowing filter present. Broadened past María's literal
# four (owner_persona/status/item_class/project) to also protect the arbiter's
# operator-gate sweep (gate_class), manager board-audits (accountable_manager), and
# idempotency probes (correlation_key). `urgency` is deliberately EXCLUDED — it is
# too coarse to meaningfully narrow the store, so a bare urgency filter is still
# "unscoped" and still guarded.
SCOPING_FILTERS = (
    "owner_persona", "status", "item_class", "project",
    "gate_class", "accountable_manager", "correlation_key",
    # id_prefix is the NARROWEST filter there is — it names at most a handful of
    # rows by identity. Omitting it here would make `task_query(id_prefix=...)`
    # count as a bare unscoped pull and get rejected by the guard, which is the
    # opposite of what the guard is for (row f45b37a9 remedy 2 / 4288dd53).
    "id_prefix",
    # "What waits on me" names one persona, so it narrows as sharply as owner_persona does.
    "blocked_by_persona",
)


class UnscopedQueryError( Exception ):
    """
    Signal that a bare query would return too many non-terminal rows.

    TaskRepository.query_tasks raises it when an unscoped query matches more than UNSCOPED_QUERY_THRESHOLD
    non-terminal rows and the caller did not pass unscoped_audit=True. It carries the row count and the
    threshold. The router renders an HTTP 400 naming both fixes, and the MCP verb returns an error dict.
    """

    def __init__( self, count: int, threshold: int = UNSCOPED_QUERY_THRESHOLD ):
        self.count     = count
        self.threshold = threshold
        super().__init__(
            f"unscoped task_query would return {count} non-terminal rows "
            f"(> {threshold}) — narrow it with a filter (owner_persona / status / "
            f"item_class / project / gate_class / accountable_manager / "
            f"correlation_key) or pass unscoped_audit=true for a deliberate audit"
        )


def is_unscoped( filters: dict ) -> bool:
    """
    Return True when no narrowing filter from SCOPING_FILTERS is present in the filters.

    A True result marks a bare full-store pull that the size guard must check.

    Requires:
        - filters is a dict of filter-name -> value (absent keys and explicit
          None both count as "not present")

    Ensures:
        - returns True when every SCOPING_FILTERS entry is absent or None
          (urgency is not a scoping filter, so an urgency-only query is
          still unscoped)
        - returns False as soon as any scoping filter carries a non-None value
        - never raises (a missing key is treated as None)
    """
    return not any( filters.get( name ) is not None for name in SCOPING_FILTERS )

# Shape patterns are applied via re.fullmatch ONLY — never re.match + `$`,
# because Python's `$` matches before a trailing newline, letting
# "abcdef1\n" smuggle through the AC1 gate (cold-review N1, live-proven).
COMMIT_PATTERN   = re.compile( r"[0-9a-f]{7,40}" )
TEST_RUN_PATTERN = re.compile( r"ts-[0-9a-f]{8}" )
QID_PATTERN      = re.compile( r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}" )
LOG_LINE_PATTERN = re.compile( r"(.+):(\d+)" )


# ---------------------------------------------------------------------------
# Scope-root resolution for doc_path / log_line exists-in-repo checks
# ---------------------------------------------------------------------------

_SCOPE_ROOTS: Optional[dict] = None  # lazy singleton — None means "not built yet"


def _get_default_scope_roots() -> dict:
    """
    Build the scope-name to absolute-root map used for receipt path checks.

    The map comes from the doc-viewer scope registry, so receipt paths add no new
    path grammar: doc_path validation is an exists-in-repo check and nothing more.
    It is built once per process.

    Requires:
        - ConfigurationManager singleton is constructible (server context)

    Ensures:
        - returns { scope_name: absolute_root } for every registered repo
        - built exactly once; subsequent calls return the cached map
    """
    global _SCOPE_ROOTS
    if _SCOPE_ROOTS is None:
        from cosa.rest.dependencies.config import get_config_manager
        from cosa.rest.routers._scope_registry import build_scope_registry

        registry     = build_scope_registry( get_config_manager() )
        _SCOPE_ROOTS = { name: cfg.root for name, cfg in registry.items() }
    return _SCOPE_ROOTS


def _validate_scoped_path( value: str, scope_roots: Optional[dict] ) -> list:
    """
    Validate a "<scope>/<relative-path>" receipt path.

    The path needs a registered scope, no root escape, and an existing file.

    Requires:
        - value is a non-empty string
        - scope_roots is a { scope: abs_root } dict, or None to use the
          process-default registry-backed map

    Ensures:
        - returns [] when the path names an existing file inside a registered
          scope root
        - returns one error string otherwise (unknown scope, escape, blocklisted, missing)
    """
    roots = scope_roots if scope_roots is not None else _get_default_scope_roots()

    if "/" not in value:
        return [ f"receipt path '{value}' must be '<scope>/<relative-path>' (e.g. 'lupin/src/rnd/foo.md')" ]

    scope, rel = value.split( "/", 1 )
    if scope not in roots:
        return [ f"receipt path scope '{scope}' is not a registered repo scope" ]

    # Resolve where the path LANDS, by the same predicate the doc-viewer door uses (row cc39cee6).
    # `normpath` never follows a symlink, so containment judged the typed name while `isfile`
    # followed the link to a different file.
    from cosa.rest.routers._scope_registry import ScopeConfig, _is_secrets_path, landed_relative_path, resolve_in_scope
    cfg = ScopeConfig( name=scope, root=roots[ scope ].rstrip( os.sep ), allowed_prefixes=() )
    try:
        full = resolve_in_scope( cfg, rel )
    except ValueError:
        return [ f"receipt path '{value}' escapes its scope root" ]

    # The floor blocklist judges where the path LANDED and runs BEFORE the existence check, so a
    # receipt naming a credential file answers the same whether or not the file exists (row 9b80ef75).
    if _is_secrets_path( landed_relative_path( full, cfg.root ) ):
        return [ f"receipt path '{value}' is blocklisted and cannot be a receipt" ]

    if not os.path.isfile( full ):
        return [ f"receipt path '{value}' does not exist in scope '{scope}'" ]

    return [ ]


def _validate_commit_reachable( sha: str, scope_roots: Optional[dict] ) -> list:
    """
    Check that a receipt commit is reachable from some branch in a registered repo.

    The check searches every registered scope, because a receipt is validated without its row in hand.
    A sha on a branch of any repo the store serves is one a human can read.
    Accepting a receipt the store cannot verify would defeat the check, so an unverifiable sha is refused.

    Requires:
        - sha has already passed COMMIT_PATTERN (7-40 lowercase hex)
        - scope_roots is a { scope: abs_root } dict, or None for the default map

    Ensures:
        - returns [] when `git branch --all --contains <sha>` names at least one
          branch in at least one registered scope that is a git work tree
        - returns one error when every usable repo was searched and none has the
          sha on a branch; an orphaned sha left by a reset or rebase resolves now
          but disappears at the next gc
        - returns one error quoting git's first stderr line and naming the repo when
          git failed to run on any scope (dubious ownership, permission denied,
          not a repo, missing binary, timeout) and no scope had the sha; the sha
          was never checked there, so it is never reported as "not found"
        - returns one error, naming the reason, when no registered scope is a
          usable git work tree; the store cannot check, so it refuses
        - never raises: a missing git binary, a timeout, or an unreadable repo
          all resolve to the cannot-verify refusal, never to an exception and
          never to a pass
    """
    roots     = scope_roots if scope_roots is not None else _get_default_scope_roots()
    searched   = [ ]
    unsearched = [ ]
    failures   = [ ]

    for scope, root in sorted( roots.items() ):
        if not root or not os.path.isdir( os.path.join( root, ".git" ) ):
            unsearched.append( scope )
            continue
        try:
            proc = subprocess.run(
                [ "git", "-C", root, "branch", "--all", "--contains", sha ],
                capture_output = True,
                text           = True,
                timeout        = 15,
                # git translates its messages under LANG; the not-found split below
                # matches the English text, so pin the locale (row 81f09303).
                env            = { **os.environ, "LC_ALL": "C", "LANGUAGE": "C" },
            )
        except ( OSError, subprocess.SubprocessError ) as e:
            failures.append( ( scope, root, f"{type( e ).__name__}: {e}" ) )
            continue

        # Non-zero exit splits two ways (row 81f09303). git saying the OBJECT is
        # unknown ("no such commit" / "malformed object name") means git RAN and the
        # sha is absent here — another scope may still have it. ANY other non-zero
        # exit (dubious ownership, permission denied, not a repo) means git could not
        # answer, so the sha was never checked in this repo and must not be reported
        # as "not found".
        if proc.returncode != 0:
            stderr_lines = proc.stderr.strip().splitlines()
            first_line   = stderr_lines[ 0 ] if stderr_lines else f"git exited {proc.returncode} with no stderr"
            if "no such commit" not in proc.stderr and "malformed object name" not in proc.stderr:
                failures.append( ( scope, root, first_line ) )
                continue

        searched.append( scope )
        # Empty stdout on a zero exit means the object exists but sits on no
        # branch: the orphan case.
        if proc.returncode == 0 and proc.stdout.strip():
            return [ ]

    if failures:
        detail = "; ".join( f"{scope} ({root}): {reason}" for scope, root, reason in failures )
        return [
            f"receipt commit '{sha}' could NOT be verified — git could not run on "
            f"{len( failures )} repo(s), so the sha was never checked there: {detail}. "
            f"This is a server-side git failure, not a verdict on your sha. "
            f"Searched cleanly: {searched or 'none'} (row 81f09303)."
        ]

    if not searched:
        return [
            f"receipt commit '{sha}' could NOT be verified — no registered scope is a usable "
            f"git work tree (checked: {sorted( roots ) or 'none'}). The store refuses a receipt "
            f"it cannot check rather than accepting it quietly (row 9bfb4b73)."
        ]

    # WORDING IS LOAD-BEARING (María, 2026-08-15). This refusal must NOT lead with
    # "fabricated". A commit that is perfectly real and on a branch reads exactly
    # like this one when its repo is simply not mounted on the server — and being
    # told your own sha looks fabricated sends an honest person hunting a bug that
    # does not exist. The one cause they will never guess is the unmounted repo, so
    # the message names the repos actually searched and the ones that were not. The
    # refusal is right either way; the accusation is not.
    not_searched = f" NOT searched (no git tree on this server): {unsearched}." if unsearched else ""
    return [
        f"receipt commit '{sha}' could not be found on any branch of the repos this server "
        f"can search: {searched}.{not_searched} If your repo is in that not-searched list, the "
        f"sha is probably fine and simply unreachable from here — cite a ts- test_run instead, "
        f"or a commit from a searched repo, and put this sha in the reason. If your repo IS "
        f"searched, the object is not on any branch: an orphan from a reset or rebase resolves "
        f"today and is gone at the next gc. ANY branch counts, not just main (row 9bfb4b73)."
    ]


# ---------------------------------------------------------------------------
# Receipt validation (design §4.1 AC1 — "not theater-able")
# ---------------------------------------------------------------------------

def validate_receipt_refs( receipt_refs, scope_roots: Optional[dict] = None,
                           require_checkable: bool = False ) -> list:
    """
    Validate a receipt_refs object against the key whitelist and per-key shapes.

    A closing receipt must carry something a third party can check. A file path may accompany a close but cannot be the close. A doc_path or log_line only proves a file exists, which touching it satisfies.
    A commit must be reachable from a branch. A shape check passes "deadbeef". A sha orphaned by a reset or rebase vanishes at the next gc. The rule applies to every closing row, with no code-bearing classification.
    A green result is a shape check, not an authorization; the router decides who may assert an attestation.

    Requires:
        - receipt_refs is the candidate receipts value (any type accepted;
          non-dict and empty-dict are rejected with errors, not exceptions)
        - scope_roots: optional { scope: abs_root } override for path checks
          (tests inject tmpdirs; server uses the registry default)
        - require_checkable: True on a done transition; it adds the closing rules below, and every other caller keeps shape-only behaviour

    Ensures:
        - returns [] iff receipt_refs is a non-empty dict whose every key is
          whitelisted and every value passes its shape rule:
            commit   - 7-40 lowercase hex chars
            test_run - "ts-" + 8 hex chars (test-suite job id format)
            qid      - canonical lowercase UUID
            doc_path - "<scope>/<rel>" existing file in a registered scope
            log_line - "<scope>/<rel>:<lineno>" with the file existing
            operator_attestation - 1-255 chars, no control characters (shape only)
            manager_attestation  - the same shape as operator_attestation
        - an attestation is checked for shape only: this module cannot tell a real operator from a caller
          who typed the key. A test of this function alone cannot speak to authorization
        - a non-empty-but-junk receipt ({doc_path: "trust me"}) returns errors
        - never raises on malformed input; errors are data, not exceptions
        - with require_checkable, an agent still needs commit or test_run. Agents authenticate by API key,
          have no login account, and are refused the attestation key upstream. The widening does not weaken the rule
        - for a human operator the receipt is the assertion itself: no artifact exists to cite, and a
          test-shaped receipt would be dishonest
        - with require_checkable, the receipts include a key from CLOSING_RECEIPT_KEYS
          (commit, test_run, operator_attestation or manager_attestation), so a path alone never closes a row
        - with require_checkable, every commit is reachable from a branch in any
          registered scope, not only main, so a legitimate pre-merge close is not refused
        - with require_checkable and no scope that is a git work tree, the check
          refuses rather than accepting the receipt unverified, which would be the same hole
    """
    if not isinstance( receipt_refs, dict ) or not receipt_refs:
        return [ f"receipt_refs must be a non-empty object with at least one whitelisted key {RECEIPT_KEY_WHITELIST}" ]

    errors = [ ]
    for key, value in receipt_refs.items():
        if key not in RECEIPT_KEY_WHITELIST:
            errors.append( f"unknown receipt key '{key}' — whitelist: {RECEIPT_KEY_WHITELIST}" )
            continue
        if not isinstance( value, str ) or not value:
            errors.append( f"receipt '{key}' must be a non-empty string" )
            continue

        if key == "commit" and not COMMIT_PATTERN.fullmatch( value ):
            errors.append( f"receipt commit '{value}' must be 7-40 lowercase hex chars" )
        elif key == "test_run" and not TEST_RUN_PATTERN.fullmatch( value ):
            errors.append( f"receipt test_run '{value}' must match 'ts-<8 hex chars>'" )
        elif key == "qid" and not QID_PATTERN.fullmatch( value ):
            errors.append( f"receipt qid '{value}' must be a canonical lowercase UUID" )
        elif key in ( APPROVAL_CARD_KEY, DEV_ROW_RECEIPT_KEY, VM_ROW_RECEIPT_KEY ) and not QID_PATTERN.fullmatch( value ):
            errors.append( f"receipt {key} '{value}' must be a canonical lowercase UUID" )
        elif key in ( OPERATOR_ATTESTATION_KEY, MANAGER_ATTESTATION_KEY ) and not OPERATOR_ATTESTATION_PATTERN.fullmatch( value ):
            # Shape only, for both attestations. Whether this caller may ASSERT one is
            # the router's question and cannot be asked here — see
            # OPERATOR_ATTESTATION_PATTERN's note.
            errors.append(
                f"receipt {key} '{value}' must be 1-255 chars "
                f"with no control characters"
            )
        elif key == "doc_path":
            errors.extend( _validate_scoped_path( value, scope_roots ) )
        elif key == "log_line":
            match = LOG_LINE_PATTERN.fullmatch( value )
            if not match:
                errors.append( f"receipt log_line '{value}' must be '<scope>/<rel-path>:<lineno>'" )
            else:
                errors.extend( _validate_scoped_path( match.group( 1 ), scope_roots ) )

    if require_checkable:
        present = [ k for k in CLOSING_RECEIPT_KEYS if isinstance( receipt_refs.get( k ), str ) and receipt_refs[ k ] ]
        if not present:
            errors.append(
                f"a ->done receipt must cite at least one ref that can CARRY a close "
                f"{CLOSING_RECEIPT_KEYS} — got only {sorted( receipt_refs )}. A doc_path or "
                f"log_line proves a file exists, which is true whether or not the work landed; "
                f"it may accompany a close but cannot be the close (row 9bfb4b73). "
                f"'{OPERATOR_ATTESTATION_KEY}' is a HUMAN OPERATOR's assertion and is accepted "
                f"ONLY from a logged-in account the server resolves itself — an API-key caller "
                f"cannot mint one (row 1e12cc08). '{MANAGER_ATTESTATION_KEY}' is a MANAGER "
                f"seat's assertion, also resolved by the server — a worker seat cannot mint "
                f"one, and should ask its manager to close the row (row adaf7698)."
            )
        # Reachability is checked only on a shape-valid sha — otherwise the caller
        # would get two errors for one mistake, the second of them confusing.
        commit = receipt_refs.get( "commit" )
        if isinstance( commit, str ) and COMMIT_PATTERN.fullmatch( commit ):
            errors.extend( _validate_commit_reachable( commit, scope_roots ) )

    return errors


# ---------------------------------------------------------------------------
# Typed blocked_by refs (design §2.1)
# ---------------------------------------------------------------------------

def validate_blocked_by_refs( blocked_by ) -> list:
    """
    Validate a blocked_by value as a non-empty list of typed refs.

    A persona ref cannot be resolved, because the store has no persona lifecycle to check a name against. A still-waiting edge looks the same as one waiting on someone who left. Persona names are re-granted after a reap, so a stale edge can re-point at another session, a false green.
    A persona ref can carry an optional session_id, which tells those sessions apart. It is accepted before any checker exists, because the cost of delay is asymmetric. An unstamped edge can never be resolved later, while a stamped one is checkable once a persona-liveness surface exists.
    The field is optional so existing callers are not rejected; requiring it is a separate decision once callers send it.

    Requires:
        - blocked_by is the candidate value (any type accepted; non-list and
          empty-list are rejected with errors, not exceptions)

    Ensures:
        - returns [] iff blocked_by is a non-empty list where every entry is
          { "kind": item|persona|user, "id": non-empty string } plus, on a persona
          ref only, an optional non-empty "session_id"; refs are typed, never a
          mixed string field
        - unknown keys remain errors; session_id is the only key added to the
          allowed set, and only for persona refs
        - a session_id on a non-persona ref is an error, not silently ignored: an item id already
          resolves in this store and a user has no session, so it would look authoritative and mean nothing
    """
    if not isinstance( blocked_by, list ) or not blocked_by:
        return [ "blocked_by must be a non-empty list of typed refs [{kind, id}]" ]

    errors = [ ]
    for i, ref in enumerate( blocked_by ):
        if not isinstance( ref, dict ) or not { "kind", "id" } <= set( ref.keys() ) \
           or not set( ref.keys() ) <= { "kind", "id", "session_id" }:
            errors.append( f"blocked_by[{i}] must be {{kind, id}} plus an optional session_id on a persona ref" )
            continue
        if ref[ "kind" ] not in VALID_BLOCKED_BY_KINDS:
            errors.append( f"blocked_by[{i}].kind '{ref['kind']}' must be one of {VALID_BLOCKED_BY_KINDS}" )
        if not isinstance( ref[ "id" ], str ) or not ref[ "id" ]:
            errors.append( f"blocked_by[{i}].id must be a non-empty string" )
        if "session_id" in ref:
            if ref[ "kind" ] != "persona":
                errors.append(
                    f"blocked_by[{i}].session_id is only meaningful on a {{kind:persona}} ref — "
                    f"an item id already resolves against this store and a user has no session" )
            elif not isinstance( ref[ "session_id" ], str ) or not ref[ "session_id" ]:
                errors.append( f"blocked_by[{i}].session_id must be a non-empty string when present" )

    return errors


def blocked_by_has_persona( blocked_by ) -> bool:
    """
    Return True when blocked_by contains at least one {kind: "persona"} ref.

    This mirrors the database check constraint on `blocked_by @> '[{"kind":"persona"}]'`. A persona blocker needs a chase time,
    because a peer is chaseable; a user-only or item-only block does not. The predicate tolerates malformed input,
    so a bad ref is a 422 from validate_blocked_by_refs and not a 500 from here.

    Requires:
        - blocked_by is the candidate value (any type accepted; non-list -> False)

    Ensures:
        - True iff blocked_by is a list containing a dict ref whose kind == "persona"
        - a user-only block needs no chase time because a user cannot be scheduled; an item-only block needs none because an item resolves on its own edge
        - kept as a predicate apart from the check so the rule and the database constraint are each expressed once, and a test can pin them to agree
        - False for None, non-list, empty list, or a list with no persona ref
        - never raises
    """
    if not isinstance( blocked_by, list ):
        return False
    return any(
        isinstance( ref, dict ) and ref.get( "kind" ) == "persona"
        for ref in blocked_by
    )


def validate_blocked_fields( blocked_by, next_chase_ts ) -> list:
    """
    Check the blocked-status invariant: a typed ref list and a kind-aware chase time.

    validate_transition (blocked branch) and validate_create_status (blocked mint)
    both call this function. A transition into blocked and a create as blocked
    therefore apply one rule.

    Requires:
        - blocked_by / next_chase_ts are the candidate payload fields (each any
          type; None accepted; malformed input never raises, it returns the
          error strings the caller maps to 422)

    Ensures:
        - returns [] iff both hold:
            next_chase_ts is present when blocked_by contains a {kind:persona}
            ref (a peer is chaseable, so a chase is honest; a user-only or item-only
            block needs none: a user cannot be scheduled and an item resolves on its own edge)
            blocked_by passes validate_blocked_by_refs (>=1 typed ref)
        - returns every violation otherwise (both at once)
    """
    errors = [ ]
    if next_chase_ts is None and blocked_by_has_persona( blocked_by ):
        errors.append( "a persona blocker requires a chase time: next_chase_ts is REQUIRED when blocked_by contains a {kind:persona} ref (I3 — a peer is chaseable)" )
    errors.extend( validate_blocked_by_refs( blocked_by ) )
    return errors


# ---------------------------------------------------------------------------
# Task-reference classification — 8-hex prefix support (f45b37a9 leg 1)
# ---------------------------------------------------------------------------
#
# THE DEFECT: every brief, DM and cross-reference in this fleet names rows by
# 8-hex prefix, and NO READ VERB ACCEPTED THAT FORM. `task_get("86ce4c43")`
# returned a 422 uuid_parsing error, so the identifier the fleet actually
# communicates in could not fetch the thing it names.
#
# ⚠️ READS ONLY. The mutating routes keep strict uuid.UUID typing. A prefix that
# resolves to the wrong row on a READ is merely wrong; on a transition it is
# DESTRUCTIVE — it would move a row nobody named. The convenience is worth
# having exactly where the blast radius is zero, and a test asserts the fence.

TASK_REF_FULL    = "full"
TASK_REF_PREFIX  = "prefix"
TASK_REF_INVALID = "invalid"

# A ref must be at least this many hex chars to be a usable prefix. One or two
# characters would match a large fraction of a growing table and the resulting
# "ambiguous" error would name too many candidates to be actionable — the
# unscoped-query defect wearing a different hat.
MIN_TASK_REF_PREFIX_LEN = 4


def hyphenate_compact_prefix( compact_prefix ) -> str:
    """
    Re-insert canonical UUID hyphens into a compact hex prefix.

    A compact prefix cannot be matched with `LIKE` against the stored id, because stored ids are hyphenated.
    TaskRepository.find_by_id_prefix and the id_prefix query filter share this implementation, so both match the same rows.

    Requires:
        - compact_prefix is lowercase hex with hyphens already stripped, as
          `classify_task_ref` returns for TASK_REF_PREFIX

    Ensures:
        - returns the prefix re-hyphenated at 8-4-4-4-12 positions, truncated to
          the supplied length (no trailing hyphen for an exact-boundary prefix)
        - a prefix shorter than 8 chars is returned unchanged
        - re-hyphenation is needed because ids render hyphenated, so a prefix longer than 8 chars crosses a hyphen boundary the compact form lacks
        - one shared implementation, because a second copy of the matching rule would let two read paths disagree about which rows an identifier names
        - never raises
    """
    chunks = [ ( 0, 8 ), ( 8, 12 ), ( 12, 16 ), ( 16, 20 ), ( 20, 32 ) ]
    parts  = [ compact_prefix[ start:end ] for start, end in chunks if compact_prefix[ start:end ] ]
    return "-".join( parts )


def classify_task_ref( ref ) -> tuple:
    """
    Classify a caller-supplied task reference as a full UUID, a hex prefix, or invalid.

    The function is pure: it does no database access and makes no HTTP calls.

    Requires:
        - ref is the raw caller value (any type; None and non-strings accepted
          and classified invalid rather than raising)

    Ensures:
        - returns ( kind, value )
        - a canonical UUID (any accepted UUID spelling) -> ( TASK_REF_FULL,
          uuid.UUID instance )
        - a hex string of >= MIN_TASK_REF_PREFIX_LEN chars, hyphens tolerated
          (a partially copied UUID looks like this), -> ( TASK_REF_PREFIX,
          lowercased hex with hyphens stripped ); lowercased because the stored
          id renders lowercase
        - anything else -> ( TASK_REF_INVALID, None ); junk never classifies as a
          prefix, because a `LIKE` pattern built from arbitrary caller text would
          turn an id lookup into a search surface
    """
    if not isinstance( ref, str ):
        return ( TASK_REF_INVALID, None )

    candidate = ref.strip()
    if not candidate:
        return ( TASK_REF_INVALID, None )

    try:
        return ( TASK_REF_FULL, uuid.UUID( candidate ) )
    except ( ValueError, AttributeError, TypeError ):
        pass

    compact = candidate.replace( "-", "" ).lower()
    if len( compact ) >= MIN_TASK_REF_PREFIX_LEN and all( c in "0123456789abcdef" for c in compact ):
        return ( TASK_REF_PREFIX, compact )

    return ( TASK_REF_INVALID, None )


# ---------------------------------------------------------------------------
# Per-status field normalization — THE SINGLE SOURCE (86ce4c43 #2, 2026-07-21)
# ---------------------------------------------------------------------------
#
# WHY THIS EXISTS AT ALL: `TaskRepository.create_item` and
# `TaskRepository.apply_transition` used to implement these rules INDEPENDENTLY.
# create_item's docstring admitted it — it owned per-status consistency "the same
# way apply_transition does". Two implementations of one invariant by
# acknowledged parallel construction, with NOTHING enforcing agreement: a
# divergence produces a store where a value survives a create and dies on the
# next transition, silently, and green. Both callers now route through here.
#
# THE BEHAVIOR CHANGE: `next_chase_ts` is NO LONGER nulled outside
# blocked/parked. A chase is a SCHEDULE, not a WAIT. "A queued row waits on
# nothing" is true about DEPENDENCIES and says nothing about SCHEDULING — and
# conflating the two is what forced a seat to mark a merely-scheduled row
# `blocked_by {kind:user, id:rick}`, asserting a false dependency on the
# principal (86ce4c43 defect #2). The DB never forbade this: BOTH CHECK
# constraints are one-directional implications that COMPEL a chase in two states
# and forbid one nowhere, so this DELETES AN APPLICATION-LAYER DELETION rather
# than adding a schema capability. No migration.
#
# ⚠️ THE ASYMMETRY IS DELIBERATE: `blocked_by` keeps its per-status clearing
# while the chase does not. A blocked_by ref is a DEPENDENCY whose meaning is
# defined by the blocked status, so a non-blocked row genuinely holds none. A
# chase is independent of status. That distinction IS the fix.
#
# ⚠️ OUT OF SCOPE BY RULING (Mr Radio, 2026-07-21): a queued row with a FUTURE
# chase STILL COUNTS AS OWED. The suppression shape exists in task_store_owed
# (`park_is_active`) and was deliberately NOT copied — `parked` earns its
# exclusion because a HUMAN ruled the row not-now and the chase bounds that
# ruling, with a quoted park_reason the next reader can refute. A chase on a
# queued row is a schedule with nobody's ruling behind it; copying the clause
# would let any caller silence a row from the fleet's liveness oracle with a
# timestamp and no human in the loop. Scheduled-not-owed needs its own
# ratification with stop.py and the arbiter named as consumers.

def normalize_status_fields( status, blocked_by, next_chase_ts ) -> tuple:
    """
    Resolve the status-dependent fields for a write and report what was dropped.

    Both repository write paths (create_item and apply_transition) use this function for per-status field consistency.
    Anything discarded is named in the second return value, so a caller always learns that a field was dropped.

    Requires:
        - status is the target status (already whitelist-validated by the caller;
          this function normalizes, it does not validate)
        - blocked_by is the candidate typed-ref list, or None
        - next_chase_ts is the candidate chase time, or None

    Ensures:
        - returns ( resolved, dropped )
        - pure: no database, HTTP or clock
        - a rule that says be loud gets forgotten, so the normalizer is a mechanism that cannot silently drop; it covers whatever field is added next
        - resolved is a dict with only the keys "blocked_by" and
          "next_chase_ts"
        - resolved["blocked_by"] is the given list when status == "blocked"
          (None -> []), and [] for every other status, since a non-blocked row
          waits on nothing
        - resolved["next_chase_ts"] is always the caller's value, on every
          status; supplying None means None
        - dropped is a list of field names whose caller-supplied value was
          discarded; "blocked_by" appears iff a non-empty blocked_by was emptied
        - dropped is [] (never None) when nothing was discarded
        - an already-empty blocked_by is never reported as dropped, because
          discarding [] to [] discards nothing
    """
    dropped = [ ]

    if status == "blocked":
        resolved_blocked_by = blocked_by if blocked_by is not None else [ ]
    else:
        # Every non-blocked status (including parked) waits on nothing.
        resolved_blocked_by = [ ]
        if blocked_by:
            dropped.append( "blocked_by" )

    return (
        { "blocked_by" : resolved_blocked_by, "next_chase_ts" : next_chase_ts },
        dropped,
    )


# The audit marker a discarded value leaves behind. Kept as a MODULE CONSTANT
# prefix so a future reader can grep the audit trail for discards instead of
# parsing free prose — the whole complaint 86ce4c43 makes about reason strings.
DROPPED_MARKER_PREFIX = "[dropped: "


def compose_drop_marker( dropped, existing_reason=None ) -> Optional[str]:
    """
    Fold a normalizer drop-list into an event reason so a discard reaches the audit trail.

    Both repository write paths compose their event reason through this function.
    A caller that ignores the drop-list from normalize_status_fields still records the discard.

    Requires:
        - dropped is the normalizer's second return value (a list of field
          names; [] when nothing was discarded)
        - existing_reason is the caller's own reason string, or None

    Ensures:
        - dropped is empty -> returns existing_reason unchanged (including None),
          so a no-op discard adds no marker
        - dropped is non-empty -> returns a string containing DROPPED_MARKER_PREFIX
          followed by the comma-joined field names
        - a caller that binds the drop-list and throws it away would reproduce the same silence one layer up, so the fold lives here
        - an empty drop-list adds no marker; otherwise every row would carry one and the marker would mean nothing
        - the no-silent-drop guarantee is a mechanism, not a convention
        - an existing reason is preserved, never replaced; the caller's
          justification and the machine's disclosure both survive
    """
    if not dropped:
        return existing_reason

    marker = f"{DROPPED_MARKER_PREFIX}{', '.join( dropped )}]"
    if existing_reason:
        return f"{existing_reason} {marker}"
    return marker


# ---------------------------------------------------------------------------
# Creation + transition rules
# ---------------------------------------------------------------------------

# The statuses a CREATE may mint (Rick's ruling 2026-07-20). `queued` is the
# default (today's behavior preserved); `blocked` mints an already-blocked row in
# ONE call. Terminal (done/dropped) is rejected — those need receipts / a drop
# reason and an audit history a fresh row has none of. `parked` is rejected — it
# needs park_reason + captured_at and is legal ONLY from queued/in_progress (a
# human ruling EXISTING work not-now), never at mint. `claimed`/`in_progress`/
# `review` are transition-only lifecycle states, not mintable.
CREATE_ALLOWED_STATUSES = ( "queued", "blocked", "not_approved" )

# 🔴 `not_approved` JOINED THE MINT WHITELIST FOR PHASE 4 (Rick's P0, 2026-09-02) AND
# THE ORDER MATTERED. It is the LAST thing to land, after the holding-area view that
# reads it — this fleet's own rule, learned from 072ef7e/d4f6c29 landing an instruction
# for a file no code created, which cost two days. Ship the mint before the reader and
# every submission fleet-wide falls into a bin nobody can open.
#
# It is mintable where `parked` is not, and the difference is not arbitrary: parking is
# a HUMAN ruling EXISTING work not-now, so it needs a park_reason quoting a row that
# already exists. A holding-area row has no history to quote — being unexamined is its
# whole content, and it is the state a row is BORN in, not one it is moved to.

def validate_create( item_class: str, gate_class: str, priority: str, authority: str,
                     urgency: str = "normal" ) -> list:
    """
    Validate the enum fields of a new item.

    A new item always starts as queued, the creation event stamps "->queued", and transitions move it onward from there.

    Requires:
        - item_class, gate_class, priority, authority are the candidate
          string values (authority stamps the "->queued" creation event)
        - urgency is the candidate operator-gate time-sensitivity (default
          "normal"); a proactive-manager dimension, distinct from priority

    Ensures:
        - returns [] iff all five are members of their enums
        - one error string per offending field otherwise
    """
    errors = [ ]
    if item_class not in VALID_ITEM_CLASSES:
        errors.append( f"item_class '{item_class}' must be one of {VALID_ITEM_CLASSES}" )
    if gate_class not in VALID_GATE_CLASSES:
        errors.append( f"gate_class '{gate_class}' must be one of {VALID_GATE_CLASSES}" )
    if priority not in VALID_PRIORITIES:
        errors.append( f"priority '{priority}' must be one of {VALID_PRIORITIES}" )
    if authority not in VALID_AUTHORITIES:
        errors.append( f"authority '{authority}' must be one of {VALID_AUTHORITIES}" )
    if urgency not in VALID_URGENCIES:
        errors.append( f"urgency '{urgency}' must be one of {VALID_URGENCIES}" )
    return errors


def validate_create_status( status, blocked_by, next_chase_ts ) -> list:
    """
    Validate the mint status of a new item: queued, blocked or not_approved only.

    A create may mint queued, blocked or not_approved, in a single call. This is the status-whitelist half of the blocked-mint rule. The router (create_task) enforces the manager-only guard.
    That guard needs bridge IO to resolve the caller's role, and this module is pure. The whitelist is a data rule testable with no config; the guard is an authorization rule.

    Requires:
        - status is the candidate mint status (any string)
        - blocked_by / next_chase_ts are the candidate payload fields (only read
          when status == "blocked"); each any type, None accepted

    Ensures:
        - status not in CREATE_ALLOWED_STATUSES -> one error naming the whitelist
          and why the rejected states are off it (done/dropped need receipts and
          audit history; parked needs park_reason and is legal only from
          queued/in_progress; claimed/in_progress/review are transition-only);
          this returns at once, since the blocked-field rules mean nothing without
          a valid mint status
        - status == "blocked" -> the same blocked invariant a transition enforces,
          via validate_blocked_fields (>=1 typed ref and a kind-aware chase)
        - status == "queued" or "not_approved" -> [] (blocked_by / next_chase_ts are
          ignored; those mints carry neither)
        - never raises; every violation is a returned string the router maps to 422
    """
    if status not in CREATE_ALLOWED_STATUSES:
        return [
            f"status '{status}' cannot be minted at create — a create may mint only "
            f"{CREATE_ALLOWED_STATUSES}. done/dropped need receipts + audit history, "
            f"parked needs a park_reason and is legal only from queued/in_progress, "
            f"and claimed/in_progress/review are transition-only. Transition after create."
        ]
    if status == "blocked":
        return validate_blocked_fields( blocked_by, next_chase_ts )
    return [ ]


# ---------------------------------------------------------------------------
# Soft title guard (design 2026.06.29 task-list row redesign — §4.3 / handoff #1)
# ---------------------------------------------------------------------------

# The soft title-length cap (handoff #5 / D4): ~60 chars, applied IDENTICALLY to
# this store-side guard AND each client's render-truncation backstop (one number
# at every layer). Tune later if real rows warrant.
#
# ⚠️ "One number at every layer" was FALSE from the day PATCH /api/tasks/{id}
# gained an editable `title` until 2026-07-21: that path never called this guard,
# so the same string was capped at 60 through create and unbounded through PATCH.
# Both write paths now route through soft_guard_title (bug 28fc1fb4). The claim is
# true again — it is recorded here rather than quietly corrected because a comment
# that was wrong for months is evidence about how this file gets maintained.
#
# 🔴 RAISED 60 -> 120 BY RICK'S RULING, 2026-09-01 (decision cc6519a6, bug 6ce252e7):
# "Raise to 120 with a 422 over it." The cap moved AND the two doors deliberately
# stopped agreeing about what happens above it — see validate_edit_title_length.
#
# WHY 120, with the population named both times rather than quoted once:
#   Rio, n=44 (the four newest full-row pages of 1,748): median 76 · p95 106 · max 144.
#   Maria, whole-board re-measurement, n=960: p95 is 130, and ~7.7% of authored
#   titles exceed 120.
# ⇒ Those two do not agree, and the fuller count is the one that survives: at n=960
# the number 120 sits BELOW p95, so the "between p95 and the max" argument Rio and I
# both carried does NOT hold on the whole board. 120 is Rick's dial, chosen knowing
# it refuses roughly one authored title in thirteen — and refusing is now the point
# on the edit path, where a writer is present to shorten the string.
TITLE_SOFT_CAP = 120

# The marker the relocated title overflow is filed under when the body is NOT
# empty (bug 28fc1fb4, 2026-07-21). It is a literal, greppable line rather than
# a bare prepend so the overflow is recoverable BY SEARCH across the whole store
# — a reader who never saw the write can still find every row whose title was
# cut, and reconstruct the original from `title + overflow`.
TITLE_OVERFLOW_MARKER = "[title overflow — the stored title was trimmed at the cap; the original continues here]"


# `title_may_be_trimmed` LIVED HERE AND WAS DELETED 2026-08-31 (bug 769b3574).
#
# It answered "was this title cut" with `len( title ) == TITLE_SOFT_CAP` — a
# re-derivation against whatever the cap currently is, rather than a record of
# what the write actually did. Measured over all 2,278 rows of lupin_db_dev
# through the real terse serializer, two arms over one variable: at cap 60 it
# flagged 1,606 rows, at cap 120 it flagged 1. So the pending cap raise
# (decision cc6519a6) would have switched the board's trim signal off across the
# whole existing corpus with nothing failing.
#
# The answer now lives on the row: `TaskItem.title_trimmed`, written by both
# write paths from this module's own `soft_guard_title` third return value, and
# backfilled by migration 47513717b7e5.
#
# ⚠️ DO NOT REINTRODUCE A LENGTH-DERIVED SECOND OPINION. Two answers to one
# question is the drift this bug was; the guard's return value is the only one
# that knows whether it cut.


def soft_guard_title( title, body, cap=TITLE_SOFT_CAP ):
    """
    Trim an over-long item title on write and move the overflow into the body.

    Workers put whole paragraphs in the title, clients show about 60 characters, and the body, the proper home for detail, sits underused. The guard fixes this at the one server-side write path every caller flows through (MCP wrapper, hook, raw POST). So a paragraph-title never lands unguarded.
    The cap is TITLE_SOFT_CAP, 120, and the overflow goes into the body and is never discarded. This guard stays fail-open on create and on POST /api/tasks, because a create is unattended and a rejected one loses the filing.
    Above the cap a create still trims, by ruling. The edit door rejects instead; see validate_edit_title_length.

    Requires:
        - title is a non-empty string (the column is `NOT NULL`; the wire model
          already rejects an empty title)
        - body is the candidate body value, a string or None
        - cap is a positive int (default TITLE_SOFT_CAP, 120, the same cap the edit door enforces)

    Ensures:
        - title length <= cap -> returns ( title, body, None ): a strict no-op,
          nothing trimmed, no advisory, body byte-for-byte unchanged
        - title length > cap -> returns ( title[:cap], new_body, advisory ):
            * the stored title is trimmed to exactly cap chars
            * when body is empty (None or whitespace-only): new_body is the
              overflow (title[cap:]), unmarked
            * when body is non-empty: new_body is the original body verbatim,
              then the TITLE_OVERFLOW_MARKER line (a stable string, so grep recovery works on older rows), then the overflow, so the body's
              first line is not displaced and repeated retitles stack at the foot
            * `title + <the overflow substring of new_body>` reconstructs the
              original title exactly, on both arms
            * advisory is { trimmed, original_length, cap,
              overflow_moved_to_body, lost_tail }; overflow_moved_to_body is
              True on both arms, and `lost_tail` is the exact text cut from the title;
              it is advisory only: it changes nothing stored, rejects nothing, and leaves
              the fail-open rule and exact reconstruction untouched
            * the trim removes the tail, where qualifiers such as "DECLINED" sit,
              so the terse projection flags it as `title_trimmed`
        - never raises; never returns a title longer than cap
    """
    if len( title ) <= cap:
        return title, body, None

    trimmed       = title[ :cap ]
    overflow      = title[ cap: ]
    body_is_empty = body is None or not body.strip()

    advisory = {
        "trimmed"               : True,
        "original_length"       : len( title ),
        "cap"                   : cap,
        "overflow_moved_to_body": True,
        # THE WORDS THAT FELL OFF, not just how many (row a6cb24e8, 2026-08-31).
        # The advisory used to report only a LENGTH, so a writer had to reconstruct
        # what was cut from a number. Seven titles lost their qualifier in one night
        # and nobody noticed, including three seats who had this advisory in hand.
        # `original_length: 106` is a fact about a string; "by design" is the claim
        # you just deleted. Showing the text is what makes the advisory readable at
        # the speed people actually read tool output.
        "lost_tail"             : overflow,
    }
    if body_is_empty:
        return trimmed, overflow, advisory
    return trimmed, f"{body}\n\n{TITLE_OVERFLOW_MARKER}\n{overflow}", advisory


# The markers a CLOSED row's title may be prefixed with (Rick's ruling, 2026-09-01,
# decision 45c4c932: "Prefix only"). A closed row is otherwise immutable — that wall
# is applied deliberately in three places — and this is the one carve-out.
#
# WHY A PREFIX AND NOT AN EDIT. The wall exists so a closed verdict cannot be
# silently RESTATED. A prefix restates nothing: the original text survives verbatim
# after the marker, so a reader sees both what the row said and that it no longer
# stands. It is the same add-never-overwrite rule the store already applies to
# bodies, which is why it needs no new trust model.
#
# WHY IT SITS AT THE FRONT. The head of a title is the only part the cap guarantees
# survives, so a correction anywhere else is a correction a skimming reader may not
# see — and a skimming reader is exactly who a false headline misleads.
#
# ⚠️ THIS RULING WAITED ON THE CAP, and the dependency was arithmetic rather than
# taste. At 60, prefixing the live case (`82ec60be`, already AT the cap because
# that is WHY it needed correcting) pushed 12 more characters off the tail the
# correction existed to rescue: the remedy ate the thing it was called in to save.
# At 120 it fits. Pocholo found that; the cap moved first, deliberately.
TERMINAL_TITLE_PREFIXES = ( "WITHDRAWN", "SUPERSEDED", "CORRECTED" )


def validate_terminal_title_prefix( old_title, new_title ):
    """
    Decide whether a closed row's proposed new title is a legal correction prefix.

    A terminal row accepts only `amend`, which writes to `body`, and the terse projection drops body.
    So a correction filed there is invisible on a routine board glance. Readers see the false headline, while the retraction sits in a field nobody is shown.
    This carve-out lets the headline be corrected without letting it be rewritten.

    Requires:
        - old_title is the row's stored title (a non-empty string)
        - new_title is the proposed replacement (a non-empty string)

    Ensures:
        - new_title == "<MARKER> — <old_title>" for a marker in
          TERMINAL_TITLE_PREFIXES -> [] (legal: the original survives verbatim)
        - anything else -> a one-element list naming the markers and showing the
          exact string that would have been accepted, since a "prefix only" rule without the literal format has to be guessed
        - the original text is compared byte-for-byte, so a prefix that also
          rewords the tail is refused: that is a rewrite wearing a prefix, which the immutability wall exists to stop
        - stacking is permitted: a row already prefixed "WITHDRAWN" may later take
          "SUPERSEDED" in front of it, because the previous marker is part of the
          old title it must reproduce verbatim; markers accumulate at the front in
          the order they happened
        - never raises, never mutates
    """
    for marker in TERMINAL_TITLE_PREFIXES:
        if new_title == f"{marker} — {old_title}":
            return [ ]
    return [
        f"a terminal row's title may only be PREFIXED, never rewritten (decision "
        f"45c4c932). Send exactly one of "
        f"{', '.join( f'{m} — <the existing title>' for m in TERMINAL_TITLE_PREFIXES )}, "
        f"with the existing title reproduced verbatim after the marker. The row's "
        f"current title is: {old_title!r}"
    ]


def validate_terminal_edit_fields( fields, current_title, status ):
    """
    Gate a PATCH against a terminal row: refuse everything except a title correction prefix.

    The field set is checked before the prefix, and the order is required. A legal prefix sent with a priority change is refused whole,
    so no other field rides along. A carve-out that leaks other fields is a hole.
    The carve-out allows the one change that keeps a closed board honest.

    Requires:
        - fields is the post-validation patch dict (may contain `title_trimmed`,
          which this verb ignores: the router derives it, no caller can send it)
        - current_title is the row's stored title
        - status is the row's terminal status, used only in the message

    Ensures:
        - no `title` in fields -> refused, naming the status (a patch that touches
          only non-title fields)
        - `title` present alongside any other caller-settable field -> refused,
          naming the extra fields rather than silently dropping them
        - `title` alone, and a legal prefix of current_title -> [] (accepted)
        - `title` alone, not a legal prefix -> the prefix verb's own message,
          which shows the exact string that would have been accepted
        - never raises, never mutates `fields`
    """
    # `title_trimmed` is derived by the router from the guard's own verdict, never
    # sent by a caller (TaskPatchIn forbids it at the wire), so it is not an
    # "extra field" a caller could be refused for.
    caller_fields = { k for k in fields if k != "title_trimmed" }

    if "title" not in caller_fields:
        return [
            f"item is terminal ('{status}') — no edits to closed history. The ONE "
            f"exception is a title correction PREFIX "
            f"({', '.join( TERMINAL_TITLE_PREFIXES )}); see decision 45c4c932."
        ]

    extras = sorted( caller_fields - { "title" } )
    if extras:
        return [
            f"item is terminal ('{status}') — a closed row accepts ONLY a title "
            f"correction prefix, and this patch also sets {extras}. Send the title "
            f"prefix on its own."
        ]

    return validate_terminal_title_prefix( current_title, fields[ "title" ] )


def validate_edit_title_length( title, cap=TITLE_SOFT_CAP ):
    """
    Reject an over-cap title on the edit door.

    The create and edit doors apply different rules. A create is unattended (hooks, the MCP wrapper, agents filing mid-task), so rejecting it would lose the filing; soft_guard_title trims it instead.
    A trim cuts the tail, but writers put the limiting qualifier at the end. An edit is a person who can shorten the title and knows which part is the qualifier.
    Rejection hands that choice back to the one who can make it well, where a flag only tells a reader something is missing. The router answers the returned error with a 422.

    Requires:
        - title is a string (the wire model already rejects empty / non-string)
        - cap is a positive int

    Ensures:
        - len( title ) <= cap -> [] (no error; the caller proceeds untouched)
        - len( title ) > cap -> a one-element list carrying the actual length and
          the cap, so the writer knows how much to cut
        - never raises, never mutates, never trims; this verb only reports
    """
    if len( title ) <= cap:
        return [ ]
    return [
        f"title is {len( title )} characters and the cap is {cap} — an EDIT rejects "
        f"an over-cap title rather than trimming it, because the trim cuts the TAIL "
        f"and the tail is where the qualifier lives. Shorten the title yourself, or "
        f"move the detail into `body`. (A CREATE still trims fail-open: bug 6ce252e7.)"
    ]


# ---------------------------------------------------------------------------
# Persona roster + policy helpers (persona-key follow-on policy, 2026-07-11)
# ---------------------------------------------------------------------------
#
# Two soft, non-blocking policies spun out of bug 951a22be, described in
# the design note "2026.07.11-persona-key-followon-policy", deleted in commit 8420e8b0a:
#
#   (1) UNKNOWN-PERSONA SOFT-FLAG: an owner_persona / accountable_manager that
#       matches NO known persona earns a log-warn + advisory — NEVER a 422 (new
#       / cross-project personas are legitimately absent from any roster).
#   (2) CLASS-SCOPED OWNER DEFAULT: an owned-work item (task/bug/review_request)
#       created without an owner_persona defaults to the creator's persona.
#
# The roster is config-derived, so it is exposed to this pure module by the SAME
# lazy-singleton-with-injectable-override pattern receipt validation already uses
# (_get_default_scope_roots + the scope_roots= param): _get_known_persona_keys()
# builds once from the voice-persona pool; build_persona_advisory takes a
# known_keys= override so every policy branch is unit-testable WITHOUT live config.

_KNOWN_PERSONA_KEYS: Optional[set] = None  # lazy singleton — None means "not built yet"

# A session-id tail on a bridge-stamped created_by ("<persona> <8-hex sid>",
# task_store_tools.py) is >=6 lowercase-hex chars. The >=6 floor keeps a short
# hex-looking persona WORD (e.g. "beef", 4 chars) from being mistaken for a sid
# and stripped off the persona.
_SESSION_ID_TAIL_PATTERN = re.compile( r"[0-9a-f]{6,}" )

# A note after the persona: "<persona> (<tool>)" from an automated filer, or a login's
# "<identity> (<declared>)" (task_actor_identity.recorded_actor). One trailing group only.
_TRAILING_NOTE_PATTERN = re.compile( r"\s*\([^()]*\)\s*$" )


def filer_created_by( persona, tool ):
    """
    The created_by stamp for a row that a tool files on a persona's behalf.

    Rick ruled on 9 Nov 2026 that every row is filed by a persona. A cron job has no session.
    So it names the persona it works for and keeps its own name in brackets.
    A login's rows already carry that shape.

    Requires:
        - persona is the persona name the tool files for, e.g. "cheech" or "Mr Radio"
        - tool is the tool's own name, e.g. "wiki-librarian tick"

    Ensures:
        - returns "<canonical persona key> (<tool>)", e.g. "cheech (wiki-librarian tick)"
        - persona_from_created_by( result ) is the canonical persona key

    Raises:
        - ValueError when persona canonicalizes to nothing, or tool is blank or holds a bracket
    """
    key = canonical_persona_key( persona )
    if not key: raise ValueError( f"a filer needs a persona to file as, got {persona!r}" )
    if not isinstance( tool, str ) or not tool.strip() or "(" in tool or ")" in tool:
        raise ValueError( f"a filer needs a plain tool name without brackets, got {tool!r}" )
    return f"{key} ({tool.strip()})"


# The tool name the VM-to-dev ticket copier files under, as filer_created_by( persona, VM_PROPAGATOR_TOOL ).
VM_PROPAGATOR_TOOL = "vm-propagator"
VM_ORIGIN_PREFIX   = "vm:"


def is_vm_propagation( created_by, origin_ref, status ):
    """
    Say whether a create is the ticket copier bringing a test-VM row across.

    Rick ruled on 5 Dec 2026 that a copied row keeps its priority exactly, P0 included, and skips the ratio
    gate. Mr. Radio and Chloé narrowed it to the shape a copy already has; the claim is not checked further.

    Requires:
        - created_by is the caller-declared creator string; origin_ref is the create's origin_ref or None
        - status is the status the create asks for, or None

    Ensures:
        - True only when origin_ref starts with "vm:" and names something after it, created_by ends with
          "(vm-propagator)", and status is not_approved
        - False for every other create, so the firewall and the ratio gate apply to it unchanged
    """
    if not isinstance( origin_ref, str ) or not origin_ref.startswith( VM_ORIGIN_PREFIX ) or not origin_ref[ len( VM_ORIGIN_PREFIX ): ].strip(): return False
    if status != "not_approved": return False
    return isinstance( created_by, str ) and created_by.strip().endswith( f"({VM_PROPAGATOR_TOOL})" )


def _reason_quotes_receipts( reason, prefix, to_status ):
    """
    Say whether a copier close reason opens with prefix, then quotes the other row's receipts.

    Requires:
        - prefix is DEV_CLOSE_PREFIX or VM_CLOSE_PREFIX, already filled in for this close

    Ensures:
        - True when reason starts with prefix followed by a receipts object (text opening '{"')
        - also True when the text after prefix is "none" and to_status is not done, because dropped and
          wont_fix close without receipts
        - False for anything else, a reason that is not a string included
    """
    if not isinstance( reason, str ) or not reason.startswith( prefix ): return False
    quoted = reason[ len( prefix ): ]
    if quoted.startswith( '{"' ): return True
    return to_status != "done" and quoted.startswith( "none" )


# The opening of the copier's close reason. The copier writes it and the door requires it, so a close
# always says which dev row it follows and what that row's receipts were.
DEV_CLOSE_PREFIX = "Closed on dev: row {dev_row} is {status}. Dev receipts: "


def is_vm_propagator_close( actor, to_status, receipt_refs, origin_ref, reason ):
    """
    Say whether a transition is the ticket copier closing a VM original for its dev copy.

    Mr. Radio ruled this on 7 Dec 2026 within Rick's "Copier closes it", shaped like
    is_vm_propagation: the claim is not checked further. Such a close skips the approval gates, from any
    open status, held and parked included.

    Requires:
        - actor, to_status and reason are the transition's own; receipt_refs is its receipts or None
        - origin_ref is the target row's origin_ref or None

    Ensures:
        - True only when to_status is done, dropped or wont_fix, actor ends with "(vm-propagator)", receipt_refs
          names a `dev_row` UUID, and the target is an original (no origin_ref)
        - reason opens with DEV_CLOSE_PREFIX for that dev row and status, followed by a non-empty
          receipts object; dropped and wont_fix may say "none", because they close without receipts
        - False for every other transition, so today's rules apply to it unchanged
    """
    if to_status not in TERMINAL_STATUSES or origin_ref: return False
    if not isinstance( actor, str ) or not actor.strip().endswith( f"({VM_PROPAGATOR_TOOL})" ): return False
    dev_row = receipt_refs.get( DEV_ROW_RECEIPT_KEY ) if isinstance( receipt_refs, dict ) else None
    if not isinstance( dev_row, str ) or QID_PATTERN.fullmatch( dev_row ) is None: return False
    return _reason_quotes_receipts( reason, DEV_CLOSE_PREFIX.format( dev_row=dev_row, status=to_status ), to_status )


# The opening of the copier's reason when it closes a dev copy whose VM original closed first. The copier
# writes it and dev's door requires it, so the close always says which VM row it follows and how that closed.
VM_CLOSE_PREFIX = "Closed on the VM: row {vm_row} is {status}. VM receipts: "


def is_vm_copy_close( actor, to_status, receipt_refs, origin_ref, reason ):
    """
    Say whether a transition is the copier closing a dev copy whose VM original closed first.

    Rick ruled on 8 Dec 2026: "a ticket closed on the VM first should be propagated to the Dev copy". This is
    the mirror of is_vm_propagator_close, for the dev store, and like it the claim is not checked further.

    Requires:
        - actor, to_status and reason are the transition's own; receipt_refs is its receipts or None
        - origin_ref is the target row's origin_ref or None

    Ensures:
        - True only when to_status is done, dropped or wont_fix, actor ends with "(vm-propagator)", receipt_refs
          names a `vm_row` UUID, and the target is the copy of exactly that row (origin_ref "vm:<that UUID>")
        - reason opens with VM_CLOSE_PREFIX for that VM row and status, followed by a non-empty receipts
          object; dropped and wont_fix may say "none", because they close without receipts
        - False for every other transition, so today's rules apply to it unchanged
    """
    if to_status not in TERMINAL_STATUSES: return False
    if not isinstance( actor, str ) or not actor.strip().endswith( f"({VM_PROPAGATOR_TOOL})" ): return False
    vm_row = receipt_refs.get( VM_ROW_RECEIPT_KEY ) if isinstance( receipt_refs, dict ) else None
    if not isinstance( vm_row, str ) or QID_PATTERN.fullmatch( vm_row ) is None: return False
    if origin_ref != f"{VM_ORIGIN_PREFIX}{vm_row}": return False
    return _reason_quotes_receipts( reason, VM_CLOSE_PREFIX.format( vm_row=vm_row, status=to_status ), to_status )


def creator_refusal( created_by, known_keys=None, approver_keys=None ):
    """
    Why a row's creator is not a persona, or None when it is.

    Requires:
        - created_by is the declared creator string of an API-key caller
        - known_keys is the persona roster to test against, or None for the configured pool
        - approver_keys is the set of approver persona keys, or None for none

    Ensures:
        - returns None for a seat's "<name> <session id>", whatever the name: an off-roster seat is
          soft-flagged, never refused (policy 1 above; a new persona's founding row must land)
        - with no session id, returns None when persona_from_created_by( created_by ) is on the roster
          or is an approver
        - otherwise returns a one-paragraph refusal naming the value, the persona it read and the
          two accepted shapes, "<persona> <session id>" and "<persona> (<tool>)"
        - never raises
    """
    if session_id_from_created_by( created_by ) is not None: return None
    roster    = known_keys if known_keys is not None else _get_known_persona_keys()
    approvers = approver_keys or set()
    persona   = persona_from_created_by( created_by )
    if persona and ( persona in roster or persona in approvers ): return None
    return ( f"created_by {created_by!r} does not name a persona (read as {persona!r}). Every row is filed "
             f"by a persona: a seat sends \"<persona> <session id>\", and a tool filing for a persona sends "
             f"\"<persona> (<tool>)\" (task_store_rules.filer_created_by). Rick, 9 Nov 2026, row 1c56470f." )


def _get_known_persona_keys() -> set:
    """
    Build the set of canonical keys for every known persona, once per process.

    The voice-persona pool loader in voice_persona_helpers is the roster accessor, so no second INI reader exists.
    Like _get_default_scope_roots, it imports the config dependency on first use, which keeps this module import-light.

    Requires:
        - ConfigurationManager singleton is constructible (server context)

    Ensures:
        - returns a set of canonical_persona_key values for the allocatable pool
          plus the overflow persona (each name canonicalized to the store key; the
          INI keeps mixed case "Rachel"/"Tiberius", the store key is lower)
        - built exactly once; subsequent calls return the cached set
    """
    global _KNOWN_PERSONA_KEYS
    if _KNOWN_PERSONA_KEYS is None:
        from cosa.rest.dependencies.config import get_config_manager
        from cosa.rest.voice_persona_helpers import (
            load_persona_pool_from_config,
            load_overflow_persona_from_config,
        )

        config_mgr = get_config_manager()
        keys       = set()
        for persona in load_persona_pool_from_config( config_mgr ):
            key = canonical_persona_key( persona[ "name" ] )
            if key:
                keys.add( key )
        overflow = load_overflow_persona_from_config( config_mgr )
        if overflow is not None:
            overflow_key = canonical_persona_key( overflow[ "name" ] )
            if overflow_key:
                keys.add( overflow_key )
        _KNOWN_PERSONA_KEYS = keys
    return _KNOWN_PERSONA_KEYS


def persona_from_created_by( created_by ) -> str:
    """
    Extract the canonical persona key from a bridge-stamped created_by string.

    created_by has the form "<persona> <8-hex session id>". A persona name may contain spaces,
    so the function strips a trailing session-id-shaped token (>=6 lowercase hex chars) and canonicalizes the rest.

    Requires:
        - created_by is the candidate value (any type; only a non-empty str is
          transformed)

    Ensures:
        - the persona is wanted without the session tail because the class-scoped owner default depends on it
        - the created_by format is stamped in task_store_tools.py
        - None / non-string / empty -> "" (canonical_persona_key's unmatchable
          sentinel; the caller treats "" as "no derivable owner")
        - "<persona> <hex sid>" -> canonical_persona_key( "<persona>" )
          (persona "mr radio" plus a session id -> "mr radio")
        - a value with no session-id-shaped tail -> canonical_persona_key( whole )
          ("krishna" -> "krishna")
        - a trailing parenthesised note is dropped first, so a tool's stamp
          "cheech (wiki-librarian tick)" and a login's "rick (rick)" give "cheech" and "rick"
    """
    if not created_by or not isinstance( created_by, str ):
        return ""
    created_by = _TRAILING_NOTE_PATTERN.sub( "", created_by )
    parts = created_by.rsplit( " ", 1 )
    if len( parts ) == 2 and _SESSION_ID_TAIL_PATTERN.fullmatch( parts[ 1 ] ):
        candidate = parts[ 0 ]
    else:
        candidate = created_by
    return canonical_persona_key( candidate )


def session_id_from_created_by( created_by ) -> Optional[str]:
    """
    Extract the session-id tail from a bridge-stamped created_by string.

    This is the inverse of persona_from_created_by. By contract, created_by is stamped "<persona> <8-hex session id>" (task_store_tools.py).
    The manager-only blocked-mint guard in create_task needs the session id
    to resolve the caller's bridge role. With no tail, the guard treats the caller as a non-manager, the safe default.

    Requires:
        - created_by is the candidate value (any type; only a non-empty str is
          parsed)

    Ensures:
        - None / non-string / empty -> None
        - "<persona> <hex sid>" -> the hex sid (the trailing >=6 lowercase hex chars)
        - a value with no session-id-shaped tail -> None (there is no sid to give,
          and fabricating one would defeat the guard)
    """
    if not created_by or not isinstance( created_by, str ):
        return None
    parts = created_by.rsplit( " ", 1 )
    if len( parts ) == 2 and _SESSION_ID_TAIL_PATTERN.fullmatch( parts[ 1 ] ):
        return parts[ 1 ]
    return None


def build_persona_advisory( owner_persona, accountable_manager, known_keys=None ):
    """
    Flag off-roster persona fields and build the advisory and audit marker.

    The create and reassign (PATCH) paths share this function. It never rejects: the router attaches the advisory,
    logs a warning, and folds the marker into the event reason, and the write proceeds.

    Requires:
        - owner_persona / accountable_manager are the candidate values (str or
          None; already canonical from the router's _canon_persona, but this
          re-canonicalizes defensively, idempotently, so a raw display value works)
        - known_keys is an explicit roster set to test against, or None to use
          the process-default _get_known_persona_keys() singleton (tests inject
          a fixed set; server uses the config-derived default)

    Ensures:
        - returns ( None, None ) when neither field is a non-empty off-roster key
          (an absent, blank or on-roster persona is not flagged)
        - otherwise returns ( advisory, marker ):
            * advisory = { field_name: canonical_key } for each off-roster field
              (owner_persona and/or accountable_manager)
            * marker   = a compact "[persona_flag: owner 'x', manager 'y'
              off-roster]" string for folding into the audit-event reason
        - never raises
    """
    roster  = known_keys if known_keys is not None else _get_known_persona_keys()
    flagged = { }
    for field_name, value in ( ( "owner_persona", owner_persona ), ( "accountable_manager", accountable_manager ) ):
        key = canonical_persona_key( value )
        if key and key not in roster:
            flagged[ field_name ] = key

    if not flagged:
        return None, None

    parts = [ ]
    if "owner_persona" in flagged:
        parts.append( f"owner '{flagged[ 'owner_persona' ]}'" )
    if "accountable_manager" in flagged:
        parts.append( f"manager '{flagged[ 'accountable_manager' ]}'" )
    marker = f"[persona_flag: {', '.join( parts )} off-roster]"
    return flagged, marker


def is_blocker_repoint( from_status, to_status, blocked_by, next_chase_ts,
                        current_blocked_by, current_next_chase_ts ):
    """
    Return True when a blocked->blocked transition really moves the blocker or its chase.

    Without this carve-out, nothing could change who a blocked row waits on short of a false in_progress event.
    The carve-out covers `blocked` alone and the graph is not modified. A general same-status permit would open
    queued->queued, in_progress->in_progress, review->review and parked->parked, which write meaningless events.

    Requires:
        - from_status / to_status are valid statuses
        - blocked_by / next_chase_ts are the candidate payload values
        - current_* are the row's values before this transition (values, not
          the ORM item, because this module is pure and must not import the model)

    Ensures:
        - returns True iff from_status == to_status == "blocked" and at least
          one of (blocked_by, next_chase_ts) differs from its current value
        - returns False when the current values are absent, so a caller that
          does not supply them gets the old behaviour and the carve-out never
          fires without evidence
        - returns False for every other status pair, including every other
          same-status pair
        - the false in_progress event it avoids misleads tooling that counts in_progress transitions; a reason string on it only mitigates
        - re-pointing is routine: a manager re-spin, a reaped blocking peer, or a decision escalated to the user
        - task_edit refuses the invariant-bearing fields and task_amend is body-only, so this edge is the only route
        - never relaxes the ->blocked payload rules: this opens an edge, and
          validate_blocked_fields still runs on the result
    """
    if from_status != "blocked" or to_status != "blocked":           return False
    if current_blocked_by is None and current_next_chase_ts is None: return False
    return blocked_by != current_blocked_by or next_chase_ts != current_next_chase_ts


def is_park_refresh( from_status, to_status, park_reason, next_chase_ts ):
    """
    Return True when a parked->parked transition refreshes the park quote.

    Every ->parked write stamps `park_reason_captured_at` and `updated_ts` to one instant, so a re-park is the one same-status
    operation that restores the post-park equality invariant. The carve-out covers `parked` alone and the graph is not modified.
    It has no "payload differs" test, because an identical re-park still moves the capture timestamp.

    Requires:
        - from_status / to_status are valid statuses
        - park_reason / next_chase_ts are the candidate payload values

    Ensures:
        - returns True iff from_status == to_status == PARK_STATUS and the park
          payload is present (non-blank reason and a chase)
        - returns False when either payload field is absent, so a caller that
          omits the park fields gets the old rejection
        - returns False for every other status pair, including every other
          same-status pair
        - every other same-status edge stays closed, because it would write an event that means nothing
        - a changed quote is not required, since that would refuse the commonest honest case: a reviewer confirming the park is still right
        - task_store_tools prescribes re-parking as the remedy for a stale park reason
        - without this edge the only route, parked -> queued -> parked, clears the quote and writes a false parked->queued event
        - never relaxes the ->parked payload rules: this opens an edge, and
          validate_park still runs on the result
    """
    if from_status != PARK_STATUS or to_status != PARK_STATUS:            return False
    if not isinstance( park_reason, str ) or not park_reason.strip():     return False
    return next_chase_ts is not None


def validate_transition(
    from_status   : str,
    to_status     : str,
    authority     : str,
    receipt_refs  = None,
    next_chase_ts = None,
    blocked_by    = None,
    reason        = None,
    scope_roots   : Optional[dict] = None,
    park_reason   = None,
    current_blocked_by    = None,
    current_next_chase_ts = None,
    vm_close      : bool  = False,
) -> list:
    """
    Validate one state transition against the structural rules.

    The derived LEGAL_TRANSITIONS graph is enforced here. A dropped, done or wont_fix source has no out-edges, so moving a closed row is refused by name.
    A ->done from a live row must also carry a checkable receipt. A richer map of which edges are meaningful is not enforced, and callers need no client-side guard for the edges refused here.
    A wrong verb arriving from a UI is refused, which is a rejection, not data corruption.

    Requires:
        - from_status is the item's current status (read inside the same DB
          session that will apply the transition)
        - to_status / authority are the candidate values
        - receipt_refs / next_chase_ts / blocked_by / reason are the candidate
          payload fields (each may be None)
        - scope_roots: optional override for receipt path checks (tests)
        - vm_close is True when is_vm_propagator_close or is_vm_copy_close allowed this request

    Ensures:
        - returns [] iff all hold:
            to_status is a valid status and differs from from_status
            authority is a valid authority
            from_status is not terminal (done, dropped and wont_fix are append-only)
            to_status == done => receipt_refs passes validate_receipt_refs and
            carries a key from CLOSING_RECEIPT_KEYS, unless vm_close
            receipt_refs present on any transition => it passes
            validate_receipt_refs, so junk never lands in the audit trail
            to_status == blocked => blocked_by passes validate_blocked_fields: at
            least one typed ref, and next_chase_ts only when a persona is among the
            blockers (a user-only or item-only block needs none)
            to_status == dropped or wont_fix => reason is a non-blank string, and so
            is a demotion into not_approved from another status
            to_status == parked => validate_park passes (legal only from queued or
            in_progress, with a chase time and a park reason)
        - the blocked-to-blocked repoint and the parked-to-parked refresh are the two
          self-edges let through; reason is optional on every other transition (free
          text, no shape rule; the router's Pydantic model caps its length at the wire)
        - returns the full list of violations otherwise, with one exception: an
          invalid to_status returns at once, since the dependent receipt, blocked
          and reason rules mean nothing without a valid target state
    """
    if to_status not in VALID_STATUSES:
        return [ f"to_status '{to_status}' must be one of {VALID_STATUSES}" ]
    # from_status comes from a free VARCHAR column (no enum CHECK) on a now-LIVE
    # write path — short-circuit an unknown source as a DATA error (symmetry with
    # to_status above), so the LEGAL_TRANSITIONS[from_status] lookup below can
    # never KeyError. Errors are data, not exceptions (D-DELTA, 2026-06-15).
    if from_status not in VALID_STATUSES:
        return [ f"from_status '{from_status}' must be one of {VALID_STATUSES}" ]

    errors = [ ]
    if authority not in VALID_AUTHORITIES:
        errors.append( f"authority '{authority}' must be one of {VALID_AUTHORITIES}" )
    # Legal-graph adjacency (Phase 2.1 D-DELTA-1): consult the EXPLICIT
    # LEGAL_TRANSITIONS graph. Terminal sources have no out-edges; for a
    # non-terminal source the only target not in "every other status" is
    # from_status itself (to_status is already a valid enum here), so this
    # rejects the no-op — behavior-preserving. The receipt / blocked / dropped
    # payload rules below are PREPENDED-to, never replaced.
    if from_status in TERMINAL_STATUSES:
        errors.append( f"item is terminal ('{from_status}') — {'/'.join( TERMINAL_STATUSES )} are append-only, no transitions out" )
    elif to_status not in LEGAL_TRANSITIONS[ from_status ] and not is_blocker_repoint(
        from_status, to_status, blocked_by, next_chase_ts, current_blocked_by, current_next_chase_ts
    ) and not is_park_refresh( from_status, to_status, park_reason, next_chase_ts ):
        # 🔴 TWO DIFFERENT FACTS, AND THE OLD MESSAGE TOLD THE CALLER THE WRONG ONE
        # (row 96cf5cec item 3). "not a legal edge" reads as "you asked for something
        # forbidden"; the actual condition, whenever from == to, is "the row is
        # ALREADY there" — i.e. SOMEBODY'S WRITE LANDED. A manager who reads a refusal
        # tells the worker it is still blocked, or retries a verb that may not be
        # idempotent. Measured twice on live rows (9c3b817a, bfcea79d): the 422 was the
        # success signal wearing a rejection's clothes.
        #
        # ⚠️ THE DISCRIMINATOR IS `from_status == to_status`, NOT AN ASSUMPTION ABOUT
        # THE GRAPH. Today LEGAL_TRANSITIONS[ src ] is "every status except src", so
        # this branch can ONLY be a no-op and a blanket reword would be correct — by
        # coincidence. Narrow that graph later and the blanket version starts calling a
        # genuine illegal edge "already there", which is a lie in the safer-sounding
        # direction. Ask the real condition; keep the old wording for the case it was
        # actually written for.
        # ⚠️ THE LEADING `no-op transition` IS A LOAD-BEARING MARKER — DO NOT DROP IT.
        # Eight assertions across the suite key on that exact phrase to tell "the
        # self-edge was refused" from "it was allowed", and ONE OF THEM IS NEGATIVE:
        # test_repoint_still_enforces_the_blocked_payload_invariant asserts the phrase
        # is ABSENT, proving the blocker-repoint carve-out really opened the edge.
        # Reword the phrase away and that guard passes VACUOUSLY — it stops being able
        # to see the thing it watches, while staying green.
        #
        # 🔴 THE NO-OP AND THE ILLEGAL EDGE ARE TWO DIFFERENT FACTS AND MUST NOT SHARE ONE
        # VOCABULARY (row 3bf6ad1b, Krishna 🦚 2026-09-05). This string used to end
        # "rejected — not a legal edge". For a genuine illegal edge that would be correct.
        # This branch never sees one: it is reachable on exactly 7 of the 100 ordered
        # (from, to) pairs and every one has from_status == to_status — MEASURED
        # exhaustively rather than reasoned off the comprehension, and pinned by
        # src/tests/unit/test_a_noop_transition_does_not_read_as_a_refusal.py. The three
        # terminal sources route to the terminal message above; an illegal park routes to
        # validate_park. So the softened wording cannot reach anything that ought to be
        # refused.
        #
        # MEASURED COST OF THE OLD WORDING: María 🌸 hit it three times on 2026-09-05
        # (rows 9c3b817a, bfcea79d, 88f4dfdb). Her admission call timed out client-side,
        # she retried, and the retry answered with this string. She read it as the
        # approval having FAILED twice. It had succeeded — the event log carries exactly
        # one not_approved->queued write per row (lupin_db_dev events 11428, 11435,
        # 11448). On that path this string was the ONLY evidence available that the
        # earlier call had landed, and it was phrased so as to say the opposite. A manager
        # DM'd a worker that a live row was still blocked and had to retract it.
        #
        # ⚠️ AND THE OBVIOUS REPAIR IS AN OVERCLAIM, WHICH IS WHY THE WORDING IS SO
        # CAREFUL. "Your earlier call landed" ATTRIBUTES the move. A no-op is genuinely
        # ambiguous about WHO moved the row — your own timed-out call, another actor, and
        # a retry of something that never needed doing are indistinguishable from here.
        # THE ONE THING ALWAYS TRUE IS THAT THE ROW IS NOW AT THE REQUESTED STATUS. Say
        # that; do not attribute it.
        #
        # ⚠️ WHAT WAS NOT DONE, and it is the row's other sanctioned option: returning an
        # idempotent 2xx instead of a 422. Not chosen — and NOT because it was shown
        # unsafe, it was not analysed. Permitting the no-op here would let the caller fall
        # through to APPLY, writing an audit event for a change that did not happen and
        # running the leave-`parked` field-clearing path; that blast radius is unmeasured.
        # The wording discharges the row's stated done-condition without touching the HTTP
        # contract any existing caller reads.
        #
        # MERGED (triage staging line, row ef0fa72b): both fixes above landed separately.
        # This keeps the `from == to` discriminator and the illegal-edge wording from row
        # 96cf5cec, and uses row 3bf6ad1b's wording for the no-op itself, which names the
        # row's status without saying whose call moved it; row 96cf5cec's closing advice to
        # re-read rather than retry is kept on the end of it.
        if from_status == to_status:
            errors.append(
                f"no-op transition '{from_status}'->'{to_status}' — NOTHING TO DO, and this is "
                f"NOT a refusal of your intent: the row is ALREADY at '{to_status}', so this "
                f"call changed nothing and wrote nothing. "
                f"⚠️ It does NOT tell you WHO moved the row there — your own earlier (possibly "
                f"timed-out) call, another actor, and a retry of something that never needed "
                f"doing are indistinguishable from here, so do not report this as your call "
                f"having landed. What it does establish is that the row is now at "
                f"'{to_status}'."
                f" Re-read the row rather than retrying."
            )
        else:
            errors.append( f"transition '{from_status}'->'{to_status}' rejected — not a legal edge" )

    if to_status == "done" or receipt_refs is not None:
        # require_checkable ONLY on ->done: a receipt attached to any other
        # transition is context, and forcing a commit there would gate progress
        # notes behind work that has not happened yet (row 9bfb4b73).
        # require_checkable ONLY on a ->done that could actually happen. Terminal
        # rows cannot transition at all, so running the closing gate (and its git
        # subprocess) on one spends work to emit a second error about a call that
        # was already refused — noise that makes the real reason harder to find.
        errors.extend( validate_receipt_refs(
            receipt_refs, scope_roots,
            require_checkable=( to_status == "done" and from_status not in TERMINAL_STATUSES and not vm_close ),
        ) )
    if to_status == "blocked":
        # I3 kind-aware chase + >=1 typed ref — the ->blocked invariant, expressed
        # ONCE in validate_blocked_fields and shared VERBATIM with the create-as-
        # blocked mint path (Rick 2026-07-20). A chase time is REQUIRED only when a
        # PERSONA blocks (a peer is chaseable, so a chase is honest); a user/item-only
        # block needs none (you cannot schedule Rick; an item resolves on its own
        # edge). This is the app-layer twin of the DB CHECK; the two agree by test.
        errors.extend( validate_blocked_fields( blocked_by, next_chase_ts ) )
    if to_status == "dropped" and ( not isinstance( reason, str ) or not reason.strip() ):
        errors.append( "reason is REQUIRED (non-blank) when transitioning to 'dropped' (C12 — the escape hatch carries its justification)" )
    # `wont_fix` carries the SAME obligation as `dropped`, for the same reason and
    # not by analogy: both are a refusal to do filed work, and a refusal whose
    # justification is not written down is indistinguishable from the work being
    # forgotten. The receipt gate above deliberately does NOT fire here
    # (`to_status == "done"` only) — a won't-fix has no commit to cite, which is
    # exactly why the reason is the only thing standing behind it.
    if to_status == WONT_FIX_STATUS and ( not isinstance( reason, str ) or not reason.strip() ):
        errors.append(
            f"reason is REQUIRED (non-blank) when transitioning to '{WONT_FIX_STATUS}' — "
            "a refusal carries its justification, exactly as 'dropped' does"
        )
    # -- THE DEMOTE REASON (Rick's P0, 2026-09-07, row d8be585a) ---------------
    #
    # Rick, by voice: "I want to be able to demote out of the active task list items
    # that I don't think merit being in the active task list." A demote is the
    # holding area's ENTRANCE -- the exact inverse of the admission out of it that
    # `task_approval_settings.refusal_for_admission` already guards at the exit.
    #
    # It carries the SAME obligation as `dropped` and `wont_fix` above, for the same
    # reason and not by analogy: a row that leaves the active list and reappears in
    # holding with no justification is INDISTINGUISHABLE FROM A BUG. The two produce
    # one observable -- a row that was on a board and now is not -- and the reason is
    # the only thing that tells the next reader which of them happened.
    #
    # The receipt gate above deliberately does not fire here (`to_status == "done"`
    # only): a demote has no commit to cite, which is precisely why the reason is the
    # only thing standing behind it.
    #
    # WHY THE `from_status` CLAUSE. It mirrors the approval gate's own shape. A
    # `not_approved -> not_approved` no-op is ALREADY refused as an illegal edge by
    # the derived LEGAL_TRANSITIONS graph, and telling that caller their REASON is
    # missing would name the wrong defect -- shape first, obligation second, the same
    # ordering every gate in this file is placed by.
    if to_status == NOT_APPROVED_STATUS and from_status != NOT_APPROVED_STATUS and (
        not isinstance( reason, str ) or not reason.strip()
    ):
        errors.append(
            f"reason is REQUIRED (non-blank) when transitioning to '{NOT_APPROVED_STATUS}' -- "
            "a demote sends a row back to triage, and a demote whose justification is "
            "not written down is indistinguishable from a row that was never approved"
        )
    if to_status == PARK_STATUS:
        errors.extend( validate_park( from_status, next_chase_ts, park_reason ) )

    # Envelope-tail refusal, row 91ccbc26 (Mr. Radio's ruling 2026-08-29). Runs on
    # EVERY transition, not just ->parked: the probe measured that `reason` carries
    # caller markup exactly as `park_reason` does, and guarding the field we happened
    # to notice while its sibling stays open is half a fix. Placed LAST so a caller
    # who is both mis-transitioning and carrying a captured tag hears about the
    # transition first — that is the error they can act on, and a markup complaint on
    # a write that was going to be refused anyway is noise.
    errors.extend( validate_no_envelope_tail( {
        "park_reason" : park_reason,
        "reason"      : reason,
    } ) )

    return errors


# ---------------------------------------------------------------------------
# Park rules, from the design note "2026.07.19-parked-status-board-hygiene" (deleted in commit 8420e8b0a)
# ---------------------------------------------------------------------------
#
# `parked` says a HUMAN ruled this row not-now: approved, not abandoned, not
# blocked on anything. The two required fields are what keep it from becoming a
# quiet graveyard, and each mirrors an existing rule rather than inventing one:
#
#   next_chase_ts — the SAME field ->blocked already requires (I3, "no 'pending
#                   X' graves"). Reused, never duplicated: Rick overruled a
#                   proposed `unpark_when` because the chase already exists.
#                   Expiry is computed at READ time (task_store_owed), so a
#                   passed chase rejoins the owed count with no daemon and no
#                   write-back. An unbounded hold is therefore structurally
#                   unrepresentable — any timestamp eventually passes.
#   park_reason   — MUST quote the row's own decisive sentence. Two catalogs
#                   mis-counted this board by reading titles; the quote is what
#                   makes a park decision refutable by the next reader.
#
# An indefinite hold is NOT a park — it is `dropped` with a reason, because
# dropping is VISIBLE.

def is_park_legal_from( from_status ) -> bool:
    """
    Return True when a row may be parked from from_status, by entry or by re-entry.

    Entry is queued or in_progress; re-entry is parked -> parked, a quote refresh. Every parked row therefore came from an owed status,
    so the owed set can admit every expired-parked row without widening any reader's owed definition.
    PARK_LEGAL_FROM_STATUSES stays the carrier of the entry invariant (asserted a subset of OWED_BASE_STATUSES in `task_store_owed`).

    Requires:
        - from_status is the row's current status (any value accepted)

    Ensures:
        - True iff from_status is in PARK_LEGAL_FROM_STATUSES, or is PARK_STATUS
        - False for every other status, including blocked/claimed/review and the
          terminal states
        - adding `parked` to PARK_LEGAL_FROM_STATUSES would break its import-time assert, so entry and re-entry stay separate names
        - a re-park keeps the pre-park provenance, so by induction over a row's park history it cannot widen admission
        - a re-park restores the post-park equality of updated_ts and park_reason_captured_at, which is what re-freezing the quote means
        - task_store_tools prescribes re-parking as the remedy for a stale park reason
        - without re-entry the only route out and back clears the quote and fires a false status-change event
        - never raises
    """
    return from_status in PARK_LEGAL_FROM_STATUSES or from_status == PARK_STATUS


def validate_park( from_status, next_chase_ts, park_reason ) -> list:
    """
    Validate a ->parked transition's source status and required fields.

    Requires:
        - from_status is the item's current status
        - next_chase_ts / park_reason are the candidate payload fields

    Ensures:
        - returns [] iff all hold:
            from_status is park-legal: queued / in_progress (entry), or
              already `parked` (re-entry, a quote refresh; see is_park_legal_from)
            next_chase_ts is present
            park_reason is a non-blank string
        - the source-status rule keeps owed-set restoration exact: an expired-parked
          row came from queued or in_progress, so re-admitting the whole expired-parked
          set never pulls in a blocked, claimed or review row
        - one error string per violation; never raises
    """
    errors = [ ]
    if not is_park_legal_from( from_status ):
        errors.append(
            f"cannot park from '{from_status}' — park is legal ONLY from "
            f"{PARK_LEGAL_FROM_STATUSES} (this is what keeps the owed-set "
            f"restoration exact rather than widening), or from "
            f"'{PARK_STATUS}' itself to re-freeze a stale quote"
        )
    if next_chase_ts is None:
        errors.append(
            "next_chase_ts is REQUIRED when transitioning to 'parked' (the chase "
            "IS the un-park — parking buys bounded, self-expiring silence, never an exit)"
        )
    if not isinstance( park_reason, str ) or not park_reason.strip():
        errors.append(
            "park_reason is REQUIRED (non-blank) when transitioning to 'parked' — "
            "it MUST quote the row's own decisive sentence, so the park is refutable"
        )
    return errors


# ---------------------------------------------------------------------------
# Item-field edit rules (Phase 2.1 — PATCH /api/tasks/{id})
# ---------------------------------------------------------------------------

PATCH_EDITABLE_FIELDS = ( "title", "body", "priority", "owner_persona", "accountable_manager", "gate_class", "urgency" )

# The persona-identity fields a PATCH may carry — the ONLY fields the
# owed-work oracle compares by canonical key, so the ONLY ones to normalize
# on write (title/body/priority/gate_class are never persona-matched).
PATCH_PERSONA_FIELDS = ( "owner_persona", "accountable_manager" )


def normalize_patch_fields( fields: dict ) -> dict:
    """
    Canonicalize the persona-identity fields of a PATCH so a re-owned item stays queryable.

    The function applies `canonical_persona_key` (lupin_mcp.persona_normalization) to owner_persona and accountable_manager, only when present and non-empty.
    A re-owned item is then stored under the key the owed-query reads, so a display name such as "María" cannot split the row.
    An explicit None (clear the owner) is preserved, and the normalizer is idempotent.

    Requires:
        - fields is the dict of provided editable fields (the router's
          model_dump(exclude_unset=True) minus actor/authority/reason); may be
          empty

    Ensures:
        - returns a new dict (input is never mutated)
        - every key not in PATCH_PERSONA_FIELDS is copied through verbatim
        - a persona field that is present and truthy -> canonical_persona_key( value )
        - a persona field that is present and falsy (None / "") -> left verbatim,
          so an explicit None clear survives and does not become the "" sentinel
        - a persona field that is absent -> stays absent (no key is invented)
        - this is the single, fully testable seam against the false-idle bug class
    """
    normalized = dict( fields )
    for field_name in PATCH_PERSONA_FIELDS:
        if field_name in normalized and normalized[ field_name ]:
            normalized[ field_name ] = canonical_persona_key( normalized[ field_name ] )
    return normalized


def validate_patch( fields: dict ) -> list:
    """
    Validate an item-field PATCH.

    `fields` holds the editable fields the caller set (the router passes model_dump(exclude_unset=True) minus actor/authority).
    The TaskPatchIn model rejects status, blocked_by, next_chase_ts, receipt_refs and correlation_key at the wire (extra='forbid', 422).
    An item PATCH therefore cannot bypass the transition oracle.

    Requires:
        - fields is a dict of provided editable fields (may be empty)

    Ensures:
        - returns [] iff at least one editable field is set and every provided
          constrained field is valid:
            title      - non-empty string (the column is `NOT NULL`)
            priority   - member of VALID_PRIORITIES
            gate_class - member of VALID_GATE_CLASSES
            urgency    - member of VALID_URGENCIES
          (body / owner_persona / accountable_manager are nullable free text;
          a provided null clears them, with no shape rule beyond the wire max_length)
        - an empty patch (no editable field set) is rejected, since a PATCH must
          change something
        - one error string per offending field; never raises
    """
    if not fields:
        return [ f"patch must set at least one editable field {PATCH_EDITABLE_FIELDS}" ]

    errors = [ ]
    if "title" in fields and ( not isinstance( fields[ "title" ], str ) or not fields[ "title" ].strip() ):
        errors.append( "title must be a non-empty string" )
    if "priority" in fields and fields[ "priority" ] not in VALID_PRIORITIES:
        errors.append( f"priority '{fields[ 'priority' ]}' must be one of {VALID_PRIORITIES}" )
    if "gate_class" in fields and fields[ "gate_class" ] not in VALID_GATE_CLASSES:
        errors.append( f"gate_class '{fields[ 'gate_class' ]}' must be one of {VALID_GATE_CLASSES}" )
    if "urgency" in fields and fields[ "urgency" ] not in VALID_URGENCIES:
        errors.append( f"urgency '{fields[ 'urgency' ]}' must be one of {VALID_URGENCIES}" )
    return errors


# ─────────────────────────────────────────────────────────────────────────────
# ---------------------------------------------------------------------------
# TOOL-CALL ENVELOPE TAIL — A LOUD REFUSAL (row 91ccbc26)
#
# THE DEFECT. Two writes, sam's and Rio's, on different rows at different
# fragment sizes, silently stored the tail of the writer's own tool-call
# envelope inside a free-text field. Neither failed. Neither warned. Both were
# caught only when a human re-read his own prose later.
#
# WHERE IT ENTERS, established by measurement rather than by the shape of the
# bytes. A differential probe (2026-08-29, Maya) sent one 242-byte canary
# through two entry paths — raw HTTP, and an MCP tool call — and read back an
# identical sha256 both ways. Krishna corroborated independently with an md5
# read straight out of postgres. So the transport and the store are FAITHFUL:
# `park_reason` is `Optional[str]` with only a max_length, and the repository
# does a verbatim assignment. The corruption is composed by the CALLER, above
# the JSON boundary, and nothing this repo owns can prevent it.
#
# WHY THIS REFUSES RATHER THAN ADVISES (Mr. Radio's ruling, 2026-08-29). What a
# boundary CAN fix is the property both incidents shared: silence. A refusal is
# recoverable and known to work — sam's THIRD attempt landed clean — and it
# turns a silent corruption into a loud, actionable failure at the moment the
# author can still fix it.
#
# 🔴 TAIL-ONLY, AND THE NARROWNESS IS THE WHOLE SAFETY ARGUMENT. A corrupted
# write and an HONEST quote are BYTE-IDENTICAL here — proven by deliberately
# sending the exact corruption bytes as legitimate content. Nothing at this
# boundary can read intent. So the signature must be as tight as the evidence
# allows: a CLOSED list of known envelope tags, matched only at the very END of
# the field. A reason may legitimately quote code, angle brackets and all, and
# row 91ccbc26 itself quotes both specimens mid-sentence — a guard that barred
# the characters outright, or that fired on any trailing close-tag, would refuse
# the very rows written about this defect. Under a REFUSAL policy a false
# positive blocks real work, so breadth is a liability; the negative tests in
# test_task_store_markup_tail.py are the load-bearing half of this feature.
#
# The closed list is Krishna's (commit bb73e857), kept over an open regex on
# Mr. Radio's ruling. The tags are assembled from pieces rather than written as
# literals: a real close-tag typed into a source file TERMINATES the tool call
# that writes it — the second failure mode of this same defect, which bit both
# of us while building the fix.
_LT = "<" + "/"
_ENVELOPE_TAGS = (
    _LT + "park_reason>",
    _LT + "invoke>",
    _LT + "parameter>",
    _LT + "function_calls>",
    _LT + "antml:invoke>",
    _LT + "antml:parameter>",
)

# EXACTLY THE THREE FIELDS Mr. Radio RULED, no more. The probe MEASURED that all
# three carry caller markup verbatim: `park_reason` on a park, `reason` on every
# transition, `note` on every amendment. Guarding one while its siblings stay
# open is half a fix. `body` and `title` are composed the same way and are
# presumably exposed too, but nobody has measured them and the ruling did not
# name them — listing an unmeasured field here would imply coverage that the
# call sites do not provide.
MARKUP_PRONE_FIELDS = ( "park_reason", "reason", "note" )


def envelope_tail_tag( text ):
    """
    Name the tool-call closing tag that `text` ends with, if any.

    Requires:
        - text is anything; only a str can produce a non-None result

    Ensures:
        - returns the offending tag when the value, ignoring trailing
          whitespace, ends with one of _ENVELOPE_TAGS
        - returns None for legitimate content, including a value that quotes one
          of these tags anywhere but the very end
        - returns None for a non-str and for a blank value, because validate_park
          and the amend handler already own the "missing / blank" message
        - never mutates or truncates; refusal is the caller's job, and the
          caller still holds every byte it sent
    """
    if not isinstance( text, str ): return None
    trimmed = text.rstrip()
    for tag in _ENVELOPE_TAGS:
        if trimmed.endswith( tag ): return tag
    return None


def validate_no_envelope_tail( fields ) -> list:
    """
    Refuse any free-text field ending in a tool-call envelope tag.

    Requires:
        - fields is a dict mapping field name -> candidate value

    Ensures:
        - returns one error string per offending field, naming both the field
          and the tag, and telling the author what to do about it
        - returns [] when every value is clean, non-str, or absent
        - reports every violation rather than the first, matching this module's
          other validators
        - never mutates the input dict and never rewrites a value
    """
    errors = [ ]
    for name in sorted( fields ):
        tag = envelope_tail_tag( fields[ name ] )
        if tag is None: continue
        errors.append(
            f"{name} ends with the tool-call markup '{tag}', which is almost certainly "
            f"your own envelope captured into the text rather than something you wrote. "
            f"Re-send it without the trailing tag. If you genuinely meant to END on that "
            f"tag, add a closing sentence after it."
        )
    return errors


# ---------------------------------------------------------------------------
# Epic-key guard at creation (row 5246bb67)
# ---------------------------------------------------------------------------
#
# RICK RULED THIS TWICE. First on 2026-08-31 ~19:40 EDT (reject on creation,
# `epic:unassigned` named in the error, warn-only for one week). Then again at
# ~20:35 EDT with Maya's evidence in front of him, keeping the decision and
# FIXING THE PREDICATE. The second ruling is the operative one.
#
# 🔴 THE PREDICATE IS `startswith("epic:")`, NOT `key != ""`, AND THAT IS THE
# WHOLE POINT. `correlation_key` has THREE tenants, measured on the live board:
#
#     epic:<slug>                          191 rows   the epic layer
#     cascade-* and other free-form        289 rows   cascade runs, historical
#     cc-task:<sid>:<n>                     52 rows   the harness mirror, automatic
#
# A blank-check is satisfied by all three, so it is INERT on two of the three
# lanes: a row carrying only an auto-stamped machine key passes the guard while
# carrying no epic at all, and the board then reads as covered precisely because
# the check passed. That is the defect this row was filed about, one level up.
#
# ⚠️ MAYA'S OBJECTION IS ANSWERED RATHER THAN OVERRIDDEN, and the distinction
# matters to anyone reading her amendment on the row. She argued a creation guard
# on a three-tenant field "buys the appearance of a covered field, which on a
# board people read INSTEAD of reading bodies is worse than the honest gap."
# That was aimed at a BLANK-check, which cannot discriminate. A startswith check
# is exactly the discrimination she showed was missing. Her DETECTOR
# recommendation was not taken; the DEFECT she found was.
#
# ⚠️ WHAT HER RECOMMENDATION STILL HOLDS THAT THIS DOES NOT: a detector reads the
# ROWS, so its stated reach is its actual reach and it covers creation paths
# nobody enumerated. This covers the doors somebody thought of. Her survey found
# `repo.create_item` has exactly ONE non-test caller today, so the door list is
# short — but it is a door list. A fifth creation path would be silent here.
# Worth revisiting when someone pays for the `epic_key` column migration.

EPIC_KEY_PREFIX     = "epic:"
EPIC_KEY_UNASSIGNED = "epic:unassigned"

# The harness mirror writes this on a path with NO HUMAN PRESENT to answer a 422.
# Exempt by ruling, not by oversight — see the enforcement note below.
MIRROR_KEY_PREFIX = "cc-task:"

# Warn-only ramp. Rick: "Ship it warn-only for one week first so no caller breaks
# by surprise." Flipping this to True turns the advisory into a 422 at the router.
#
# 🔴 THE DATE IS NOT DECORATION — `test_epic_key_guard.py` goes RED once it passes
# while the mode is still warn-only, so the flip is a forced decision rather than
# a remembered one. Prose does not fail a build; that lesson is Clayton's, from
# the xfail(strict=True) pin on e9b78e51, and it is why a ramp with only a comment
# on it silently becomes permanent.
EPIC_KEY_ENFORCEMENT_STARTS = "2026-09-08"

# 🔨 FLIPPED 2026-09-08 ~15:05 EDT ON RICK'S KEYPRESS (answered=true, default_used=false —
# a real click, not a timeout). His option, verbatim: "Enforce now — 422 on a bad key."
#
# The ramp ran its week and the guard above did exactly what it was written to do: it went
# red the day the date passed and forced the choice instead of letting warn-only become
# permanent by inattention. Recording that because the mechanism, not the date, is what
# made this a decision rather than a drift.
#
# ⚠️ WHAT HE ACCEPTED, written into the option he clicked: a create whose correlation_key
# is blank, or populated but not "epic:"-prefixed, now gets a 422 instead of a log line.
# The escape hatch is not new and is not a loophole — "epic:unassigned" is a legal,
# deliberate answer for a row that genuinely belongs to no story, and the "cc-task:"
# harness-mirror lane stays exempt by his earlier ruling (that path has no human present
# to answer a 422).
#
# ⚠️ NOT MEASURED BEFORE THE FLIP, and said plainly rather than left to be discovered: how
# many live callers pass a bare or machine key today. I offered to count first; he chose to
# enforce now. If a caller starts failing, that is the ramp working late rather than a
# regression — the fix is that caller's correlation_key, not this flag.
EPIC_KEY_ENFORCEMENT_ACTIVE = True


def epic_key_advisory( correlation_key ):
    """
    Judge one `correlation_key` against the epic-layer rule and return an advisory or None.

    The function does no I/O and reads no clock or config. The caller decides what to do with the verdict,
    so the warn-only ramp stays a one-line change at the router.

    Requires:
        - correlation_key is a str or None (any other type is treated as absent,
          because a create payload is client-supplied and a TypeError here would
          turn a soft advisory into a 500)

    Ensures:
        - returns None when the row is compliant or exempt:
            * a key beginning "epic:", including the explicit "epic:unassigned"
            * a key beginning "cc-task:", the harness mirror lane, which is exempt
        - otherwise returns a non-empty advisory string naming both the offending
          value and "epic:unassigned" as a legal explicit answer
        - the message says whether the key is blank or machine-style, so the advice
          fits a row that already carries a correlation_key
        - never raises and never rejects; rejection is the router's call, gated
          on EPIC_KEY_ENFORCEMENT_ACTIVE
    """
    key = correlation_key if isinstance( correlation_key, str ) else None
    key = ( key or "" ).strip()

    if key.startswith( EPIC_KEY_PREFIX ):   return None
    if key.startswith( MIRROR_KEY_PREFIX ): return None

    if not key:
        return (
            f"no epic key: correlation_key is absent, so this row cannot be grouped on the "
            f"board and will not appear under any story. Pass correlation_key='{EPIC_KEY_PREFIX}<slug>' "
            f"naming the story this belongs to — or '{EPIC_KEY_UNASSIGNED}' if it genuinely "
            f"belongs to none, which is a deliberate answer rather than a blank one."
        )
    return (
        f"correlation_key {key!r} is not an epic key — it does not begin '{EPIC_KEY_PREFIX}'. "
        f"The field has several tenants and only the '{EPIC_KEY_PREFIX}' one groups the board, "
        f"so a row carrying this is ungrouped even though the field is populated. Pass "
        f"'{EPIC_KEY_PREFIX}<slug>', or '{EPIC_KEY_UNASSIGNED}' if it belongs to no story."
    )


# ---------------------------------------------------------------------------
# Closed-vs-new ratio gate at creation (María's design, planning-is-prompting
# planning-is-prompting/src/rnd/2026.09.01-closed-vs-new-ratio-gate.md @ 845a34b)
# ---------------------------------------------------------------------------
#
# Rick's DURABLE, MECHANICAL replacement for the ticket moratorium he declared by
# voice on 2026-09-01: "It's way too easy for you guys to add tickets to the list
# and way too hard to get them removed. So in order to battle this asymmetry, I'm
# simply going to declare a moratorium on new tickets."
#
# A moratorium depends on everyone remembering. This does not — which is the whole
# point, and is why anything that makes it easy to switch off defeats it.
#
# HIS RULINGS, all six, and every one a real keypress:
#   Q1  ratio created ÷ closed, rolling window, ALLOW below 1.0
#   Q2  `done` only — `dropped` is NOT a closure
#   Q3  warn-only for one week first, then arm
#   Q4  P0 is EXEMPT, and every use LOGGED
#   Q5  scope is fleet-wide
#   Q6  the header label is always shown
#
# ⚠️ AND HE HOLDS THE THRESHOLD AS AN OPERATOR DIAL. By voice, later the same day:
# "I wouldn't worry too much about optimizing this gate member... it is dynamically
# adjustable on the fly... We're not creating perfection simply something that is
# good enough." So this is built to be tuned, not tuned to be right.

RATIO_GATE_EXEMPT_PRIORITIES = ( "P0", )

# 🔴 THE REFUSAL'S CLOSING HINT HAS TWO AUDIENCES, AND ONE OF THEM WAS BEING LIED TO
# (row d2b1b59a, Finding 4, measured live 2026-09-10 21:31Z). A P0 PETITION is judged
# here at the P1 it is minted at — deliberately, see `create_task` — so it is never
# exempt. It used to be refused with the same "(A P0 is exempt…)" every other caller
# gets: a manager who had just asked for P0, on Rick's order, was told P0 is exempt by
# the very refusal that had declined to exempt it. The rule is unchanged; only the
# sentence a petitioner reads now matches what the gate did.
RATIO_GATE_P0_EXEMPT_HINT = "(A P0 is exempt if this genuinely cannot wait.)"
RATIO_GATE_PETITION_HINT  = (
    "(Your P0 request was filed as a petition, so this gate judged it at P1 — the "
    "priority it holds until Rick approves. The P0 exemption covers only a P0 that is "
    "already granted, so it does not apply here. Rick's own tickets skip this gate: he "
    "can file it himself, or open the gate on the board's slider.)"
)


def _ratio_refusal_exemption_hint( petition ):
    """
    The closing sentence of a ratio-gate refusal, chosen by who is being refused.

    Requires:
        - petition is truthy when the create being judged is a P0 petition minted at P1

    Ensures:
        - returns RATIO_GATE_PETITION_HINT for a petition, never offering it the P0
          exemption the gate has just declined to give it
        - returns RATIO_GATE_P0_EXEMPT_HINT otherwise, byte-identical to the sentence
          every non-petition refusal carried before
    """
    return RATIO_GATE_PETITION_HINT if petition else RATIO_GATE_P0_EXEMPT_HINT

# Warn-only ramp, same shape as the epic-key guard above and for the same reason:
# a one-week ramp with only a comment on it is a permanent ramp, because prose does
# not fail a build. `test_flow_ratio_gate.py` goes RED once this date passes while
# enforcement is still off, so the flip is a forced choice rather than a remembered one.
RATIO_GATE_ENFORCEMENT_STARTS = "2026-09-08"

# 🔨 `RATIO_GATE_ENFORCEMENT_ACTIVE` USED TO LIVE HERE AND IS GONE — Rick, 2026-09-02:
# "Why is this not included as a configuration instead of a constant in the Python code
# file? Put it where it belongs!" It is now the INI key `task flow ratio enforcement
# active`, read through `cosa.rest.flow_ratio_settings.get_enforcement_active()` beside
# the window and the threshold, which were already operator-adjustable at runtime.
#
# ⚠️ DO NOT REINTRODUCE IT. Two sources for one switch is exactly the drift this file
# already warns about for `allow_below` — the board saying "allow" while the gate
# refuses, and nothing reporting the disagreement. A test pins its absence.


def ratio_gate_advisory( created, closed, priority=None, correlation_key=None, allow_below=None,
                         petition=False, free_creates=0 ):
    """
    Judge one create against the closed-vs-new ratio and return a refusal string or None.

    The function is pure when the caller passes allow_below and decides what to do with the verdict. That keeps the warn-only ramp a one-line router change and every case testable without a store.
    The None default reads cosa.rest.flow_ratio_settings so existing callers keep working; it is not the intended path. The router passes the value, so the gate and the endpoint verdict share one threshold.
    Two copies of the threshold could drift, showing "allow" on the board while the gate refuses, with nothing reporting the disagreement. The petition flag changes only the closing sentence of a refusal, never the verdict.

    Requires:
        - created / closed are non-negative ints for the ruled window
        - priority is the create payload's priority (e.g. "P0"), or None
        - correlation_key is the payload's key, or None
        - allow_below is the operator's live threshold, or None to read it from
          cosa.rest.flow_ratio_settings (the one impure path)
        - petition is True for a P0 petition minted at P1; the router passes the minted priority
        - free_creates is a non-negative int; the router passes the live setting. The default 0
          applies the ratio rule from the first create

    Ensures:
        - returns None when the write is allowed or exempt
        - otherwise returns a refusal string naming the real counts, the gate, and what
          to do about it; a bare refusal would not tell the operator why
        - exemptions, both returning None before any arithmetic:
            * priority P0, so the gate never blocks filing an outage row; a gate that did
              would be switched off the first time it was wrong
            * the harness mirror's `cc-task:` lane, which writes where no human is
              present to answer a 422, the same carve-out the epic-key guard makes
        - while created < free_creates the create is admitted whatever the ratio
        - a zero threshold is a deliberate freeze: it refuses everything, free creates included
        - from free_creates on, `closed == 0` with creations refuses, because a window where nothing was
          finished is what the gate is for, and it is common on a quiet day;
          `0/0` allows, because an idle window is not a failing window
        - a petition refusal never offers the P0 exemption
        - success is silent, because a confirmation on every ordinary create is noise; the board header already shows the number
        - never raises and never itself rejects; the router decides, gated on
          RATIO_GATE_ENFORCEMENT_ACTIVE
    """
    key = correlation_key if isinstance( correlation_key, str ) else ""
    if ( priority or "" ).upper() in RATIO_GATE_EXEMPT_PRIORITIES: return None
    if key.strip().startswith( MIRROR_KEY_PREFIX ):                return None

    if allow_below is None:
        from cosa.rest import flow_ratio_settings as frs      # local: keeps the module
        allow_below = frs.get_allow_below()                   # import-time side-effect free

    # ⚠️ A ZERO THRESHOLD IS A HARD STOP, AND IT MUST BE HANDLED BEFORE THE ARITHMETIC.
    # The gate opens STRICTLY BELOW allow_below, and no ratio is below 0 — so 0 means
    # "refuse every new ticket", which is exactly what the operator asked for when they
    # dragged the slider to 0% (Rick's ruling 2026-09-01: 0% = gate fully ON).
    #
    # It sits ABOVE the `closed == 0` branch on purpose. At 0 an IDLE window must refuse
    # too: "every new ticket" does not have an exception for a quiet day, and the idle
    # allowance below exists to stop a quiet window reading as a failing one, which is a
    # different question from an operator having deliberately shut the gate.
    #
    # 🔴 IT ALSO GUARDS A LIVE DIVIDE-BY-ZERO. `MIN_ALLOW_BELOW` is 0.0, so PATCHing
    # allow_below=0 was already reachable before the slider could reach it, and the
    # refusal builder below does `math.floor( created / allow_below )` — a
    # ZeroDivisionError out of a function whose contract says it never raises.
    # Measured 2026-09-01 at created=14, closed=3, allow_below=0.0.
    #
    # There is no "close N more" to offer: no number of closures opens a gate at 0, so
    # the message names the setting instead of quoting a target that cannot be reached.
    if allow_below <= 0:
        return (
            f"New tickets are gated: the create gate is set to open below 0%, so it is "
            f"shut for everything. In the last window the fleet created {created} and "
            f"closed {closed}. Closing more rows will not open it — raise the threshold "
            f"on the board's gate slider. "
            f"{_ratio_refusal_exemption_hint( petition )}"
        )

    # Asked after the zero-threshold freeze above, which the allowance must not open.
    if created < free_creates: return None

    if closed == 0:
        if created == 0: return None
        return (
            f"New tickets are gated: in the last window the fleet created {created} and "
            f"closed 0. Nothing was finished, so the ratio has no denominator and the gate "
            f"stays shut. Close or finish something before filing this one. "
            f"{_ratio_refusal_exemption_hint( petition )}"
        )

    ratio = created / closed
    if ratio < allow_below: return None

    # How many more closures reach the threshold. The gate opens STRICTLY BELOW it, so
    # the target is the smallest `c` with created/c < allow_below, i.e.
    # floor( created / allow_below ) + 1 — the +1 is what covers the exact-boundary case.
    #
    # ⚠️ `ceil()` IS WRONG HERE AND LOOKS RIGHT. At created=14, allow_below=1.0 it gives
    # 14 closures, i.e. 14/14 = 1.00, which REFUSES — the message would have told the
    # operator to close a number that still leaves the gate shut. Caught by
    # test_the_refusal_says_how_many_more_to_close, which is why that test exists.
    #
    # Generalises the old `created - closed + 1`: at allow_below = 1.0 the two agree
    # exactly, and this one is also correct for every other threshold.
    import math
    # 🔴 DERIVED FROM THE GATE'S OWN COMPARISON, NOT FROM ARITHMETIC THAT HAS TO AGREE WITH
    # IT (row aba30387, defect 3, measured 2026-09-04). The line below used to be
    # `max( 1, math.floor( created / allow_below ) + 1 - closed )`, and it was WRONG at
    # every exact boundary once the operator dial moved off 1.0:
    #
    #     created=209  closed=184  allow_below=1.10  ->  "close 6 more", i.e. reach 190
    #     at closed=190 the ratio is 1.100000 and the gate STILL REFUSES; 191 is the answer
    #
    # `209/1.10` is exactly 190.0 in real arithmetic and 189.99999999999997 in IEEE double,
    # so floor() returned one low and the `+1` — which exists precisely to clear the
    # boundary — only got back TO the boundary. The gate opens STRICTLY below.
    #
    # ⚠️ THE OLD FORM WAS UNTESTABLE-IF-WRONG, WHICH IS WHY IT SURVIVED. The guard written
    # for exactly this hazard runs created=14, closed=3 at threshold 1.0, where `14/1.0` is
    # exact and the error cannot appear. Swept exact-boundary pairs across six thresholds:
    # 18 cases where the prescribed target still refused.
    #
    # The fix is not better arithmetic — it is to stop deriving the target arithmetically
    # at all and ASK THE SAME COMPARISON THE GATE USES. The message can no longer disagree
    # with the gate, because it is now reading the gate. Both loops are bounded by the
    # float error, so they step at most once or twice.
    target = max( closed + 1, math.floor( created / allow_below ) )
    while created / target >= allow_below:                                 # not open yet
        target += 1
    while target - 1 > closed and created / ( target - 1 ) < allow_below:  # pragma: no cover - unreachable: floor() lands within one closure of the true target, so target - 1 never opens the gate
        target -= 1
    need = target - closed
    # 🔴 THE REMEDY MUST BE ONE THE CALLER CAN PERFORM (row aba30387, defect 2, maria's
    # finding). This used to say only "Close or finish N more rows before filing this one."
    # The count is FLEET-WIDE, and a worker who owns no open rows cannot close any — the
    # instruction sounded entirely actionable and was impossible for them to carry out.
    # Measured 2026-09-04: john was told to close 6 while holding zero open rows.
    #
    # So it now says whose number it is, and names the tier-1 fallback from
    # session-end.md — amending onto a related existing row — which a refused caller can
    # ALWAYS do. The finding gets routed instead of waiting on other people's work.
    return (
        f"New tickets are gated: in the last window THE FLEET created {created} and closed "
        f"{closed} (ratio {ratio:.2f} — the gate opens below {allow_below:.2f}). "
        f"Close or finish {need} more row{'s' if need != 1 else ''} before filing this one. "
        f"⚠️ THAT IS A FLEET-WIDE COUNT, NOT YOURS — you may own none of those rows, so "
        f"do not wait on it. Route the finding instead: amend it onto a related existing "
        f"row (task_amend), the tier-1 fallback in session-end.md, which is always "
        f"available to you. "
        f"{_ratio_refusal_exemption_hint( petition )}"
    )


def ratio_gate_reading( created, closed, allow_below, verdict, free_creates=0 ):
    """
    Return the log line describing the gate's reading on a path that does not refuse.

    ratio_gate_advisory returns None on an allow, so without this line a permit leaves no record of the counts and ratio. Without that record a working gate cannot be told from an absent one from outside.
    The board header is a live number read at page time, while a verdict is a reading taken at request time over a specific window. When the two differ, the header cannot say what the gate saw.
    The function is pure; the caller decides where the line goes.

    Requires:
        - created / closed are the non-negative ints the verdict was computed from
        - allow_below is the threshold in force at that moment
        - verdict is a short tag for the path taken, e.g. "allow" or "exempt-p0"

    Ensures:
        - when free_creates is above 0 the line names it, since it can permit a ratio over the
          threshold
        - returns a single line naming the verdict, both counts, the threshold, and the
          ratio, or "n/a" for the ratio when closed is 0, since printing one without a
          denominator would invent a reading
        - never raises
    """
    ratio = f"{created / closed:.2f}" if closed else "n/a (nothing closed)"
    free = f" free_creates={free_creates}" if free_creates else ""
    return (
        f"[task INFO] ratio gate {verdict}: created={created} closed={closed} "
        f"ratio={ratio} threshold={allow_below:.2f}{free}"
    )
# 🔴 HEADROOM IS A PROJECTION OF THE GATE, NEVER A SECOND GATE (Mr. Radio 🦉, 2026-09-05).
# The gate above ALREADY decides this question. A headroom check that re-derived the
# answer from the same inputs would be two pieces of code deciding one rule — the defect
# family this fleet spent two days on. So this function contains NO ratio arithmetic at
# all: it ASKS `ratio_gate_advisory` itself, which makes agreement structural rather than
# something a future editor has to maintain in two places.
#
# ⇒ If this number ever disagrees with what the gate does, the number is wrong — and it
# cannot, because the gate is the only thing here that decides anything.

_HEADROOM_PROBE_CEILING = 1 << 20   # a threshold high enough to admit a million more
                                    # creates is not a gate; report unbounded instead of
                                    # looping. Returns None, never a large-looking number.


def ratio_gate_headroom( created, closed, allow_below, free_creates=0 ):
    """
    Return how many more ordinary creates the ratio gate would admit right now.

    The function asks ratio_gate_advisory and counts, and holds no threshold comparison of its own, so it projects the gate and is not a second gate.
    The gate judges each create against the counts before it lands, so the create that tips the ratio to the threshold is admitted.
    The spec formula (created + N) / closed < allow_below therefore gives one fewer than the gate admits. Reporting that value would tell an operator the gate is shut while it is open, the disagreement this projection exists to prevent.

    Requires:
        - created / closed are non-negative ints for the ruled window
        - allow_below and free_creates are the operator's live settings, read once by the
          caller and passed in; reading them here could make projection and gate disagree

    Ensures:
        - returns the count of additional ordinary creates the gate would admit, i.e.
          the smallest n >= 0 at which the gate refuses
        - 0 when the gate refuses right now, including a zero threshold, which no closure can open
        - for an idle window (created 0, closed 0): free_creates, or 1 when that is 0, because
          nothing has been closed
        - None when no bound is found below _HEADROOM_PROBE_CEILING, meaning
          effectively unbounded, never a large number a caller might render as a target
        - example: created 10, closed 13, allow_below 1.00 returns 3 (judged at 10/13,
          11/13, 12/13; the fourth, at 13/13, is refused)
        - ordinary creates only: P0 and the harness mirror lane are exempt, so the
          answer for those is "always admitted" and is not returned as a number
        - describes the gate's verdict, not today's blocking: while
          `task flow ratio enforcement active` is off, the router logs the refusal
          and lets the write through
        - pure: no clock, no database, no settings read
    """
    return _walk_the_gate( created, closed, allow_below, free_creates, direction="create" )


def ratio_gate_close_needed( created, closed, allow_below, free_creates=0 ):
    """
    Return how many more closures the gate needs before it would admit an ordinary create.

    This verb and ratio_gate_headroom both delegate to `_walk_the_gate`, one loop with a direction flag, so they cannot drift apart.
    The only difference between the two verbs is which count moves.
    Increasing `closed` lowers created / closed, so walking it upward moves toward allow, the mirror of walking `created` toward refuse.

    Ensures:
        - 0 when the gate already admits (there is nothing to close)
        - otherwise the smallest number of additional closures at which it admits
        - None when no bound is found below _HEADROOM_PROBE_CEILING, which is the
          correct answer for a zero threshold: no number of closures opens a gate set
          to 0, so a number here would name a target that does not exist
        - pure: no clock, no database, no settings read
    """
    return _walk_the_gate( created, closed, allow_below, free_creates, direction="close" )


def ratio_loop_headroom( created, closed, allow_below, free_creates=0 ):
    """
    Return how many more creates leave the ratio under the threshold after they land.

    This is one fewer than ratio_gate_headroom, so the badge under-reports by one and errs toward a moratorium. A moratorium exists because adding tickets is too easy and getting them removed is too hard.
    The one-less result is a ruling, not a defect; changing it is a new decision, not a bug to patch here. The loop probes created+1, created+2 and stops at the last increment that still passes.
    The gate judges each create before it lands, so the create that tips the ratio to the threshold is admitted.

    Requires:
        - created / closed are non-negative ints for the ruled window
        - allow_below and free_creates are the operator's live settings, read once by the
          caller and passed in; reading them here could make the number and the gate disagree

    Ensures:
        - returns `ratio_gate_headroom( ... ) - 1` when the gate admits at all
        - returns 0 when the gate admits exactly one more: the "FULL" state, at capacity
          and still legal. Under loop semantics this state is reachable, which is the
          substance of Rick's ruling; under the gate's own semantics it has no inputs
        - returns None when the gate refuses right now; the honest answer there is negative, not zero, because the
          caller is past the line. That case belongs to
          `ratio_gate_close_needed` and its "CLOSE N" badge, and folding it into 0
          would make a healthy edge and a breach look identical
        - returns None when the gate finds no bound (e.g. a zero threshold no closure
          can open), since a badge naming a target that does not exist is worse than none
        - an empty window (created 0, closed 0) is not at capacity, so it never returns 0 and
          never renders "FULL". With free_creates N above 1 it returns N - 1; otherwise None,
          and the board renders that window as "idle"
        - example: created 10, closed 13, allow_below 1.00 returns 2 here and 3 from the gate
        - makes no ratio comparison of its own; it subtracts one from the gate's answer,
          so the display cannot drift from the gate's rules; a function that compared a ratio itself
          would be a second gate, and the board would keep quoting old rules after the gate changed
        - this is the one place the display may differ from the gate
        - ordinary creates only: P0 and the harness mirror lane are exempt unconditionally
        - describes the gate's verdict, not today's blocking, while
          `task flow ratio enforcement active` is off
        - pure: no clock, no database, no settings read
    """
    admitted = ratio_gate_headroom( created, closed, allow_below, free_creates )
    if admitted is None or admitted == 0: return None
    if admitted == 1 and created == 0 and closed == 0: return None
    return admitted - 1


def _walk_the_gate( created, closed, allow_below, free_creates, direction ):
    """
    Walk created or closed upward through ratio_gate_advisory and count the steps.

    The loop asks `ratio_gate_advisory` and counts, holding no threshold comparison of its own.
    With direction="create" the loop moves `created` up and counts admissions before the first refusal.
    With direction="close" it moves `closed` up and counts closures until the first admission.
    The two counts answer opposite questions about one boundary, which is why they differ by one.
    """
    def _admits( n ):
        # The ONE decision point in this module's projection. No comparison sits beside it.
        grew = ( created + n, closed ) if direction == "create" else ( created, closed + n )
        return ratio_gate_advisory( *grew, allow_below=allow_below, free_creates=free_creates ) is None

    if direction == "close":
        if _admits( 0 ): return 0
        # Monotone the other way: raising `closed` LOWERS the ratio, so once it admits it
        # keeps admitting. Probe for ANY admitting point, then bisect for the SMALLEST.
        hi = 1
        while not _admits( hi ):
            hi *= 2
            if hi > _HEADROOM_PROBE_CEILING: return None
        lo = 0                                   # refuses, checked above
        while lo + 1 < hi:                       # hi admits
            mid = ( lo + hi ) // 2
            if _admits( mid ): hi = mid
            else:              lo = mid
        return hi

    if not _admits( 0 ): return 0

    # Monotone: raising `created` raises the ratio, so once the gate refuses it stays
    # refused. That is what makes a search over it exact rather than a sample.
    hi = 1
    while _admits( hi ):
        hi *= 2
        if hi > _HEADROOM_PROBE_CEILING: return None

    lo = 0                                   # admits
    while lo + 1 < hi:                       # hi refuses
        mid = ( lo + hi ) // 2
        if _admits( mid ): lo = mid
        else:              hi = mid
    return hi                                # smallest n that refuses == creates admitted


def quick_smoke_test():
    """Smoke-test task_store_rules: each validator once on the happy path and once rejected."""
    import cosa.utils.util as cu

    cu.print_banner( "Task-Store Rules Smoke Test", prepend_nl=True )

    try:
        import tempfile

        with tempfile.TemporaryDirectory() as tmp:
            doc = os.path.join( tmp, "receipt.md" )
            with open( doc, "w" ) as f:
                f.write( "receipt\n" )
            roots = { "lupin": tmp }

            print( "Testing receipt validation..." )
            good = { "commit": "6be15f46", "doc_path": "lupin/receipt.md", "log_line": "lupin/receipt.md:1" }
            assert validate_receipt_refs( good, scope_roots=roots ) == [ ]
            assert validate_receipt_refs( { "doc_path": "trust me" }, scope_roots=roots ) != [ ]
            assert validate_receipt_refs( { }, scope_roots=roots ) != [ ]
            print( "✓ receipt whitelist + shapes enforced" )

            print( "Testing blocked_by validation..." )
            assert validate_blocked_by_refs( [ { "kind": "user", "id": "rick" } ] ) == [ ]
            assert validate_blocked_by_refs( [ ] ) != [ ]
            print( "✓ typed blocked_by refs enforced" )

            print( "Testing transition rules..." )
            assert validate_transition( "queued", "claimed", "standing" ) == [ ]
            assert validate_transition( "done", "queued", "standing" ) != [ ]
            assert validate_transition( "review", "done", "standing", receipt_refs={ "commit": "6be15f46" } ) == [ ]
            assert validate_transition( "in_progress", "blocked", "standing" ) != [ ]
            assert validate_transition( "queued", "dropped", "standing" ) != [ ]
            assert validate_transition( "queued", "dropped", "standing", reason="superseded-by-rewrite" ) == [ ]
            print( "✓ terminal / receipts-on-done / blocked / dropped-reason rules enforced" )

        print( "\n✓ Smoke test completed successfully" )

    except Exception as e:
        print( f"\n✗ Smoke test failed: {e}" )
        import traceback
        traceback.print_exc()


if __name__ == "__main__":
    quick_smoke_test()
