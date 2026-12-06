#!/usr/bin/env python3
"""
Heartbeat Hook pure decision composition (`decide_heartbeat`).

Implements the five-step `Stop`-hook decision logic as a pure function over
already-fetched leaf state. Composes the three leaf modules:
    - heartbeat_hold      → is_honored, declared_work_owed   (over the hold dict)
    - heartbeat_work_owed → build_poke_reason                (over the verdict)
    - heartbeat_poke_cap  → the poke_count and cap values are passed in

Why this module exists: all decision logic lives in pure, exhaustively-tested
modules, so the gated `stop.py` Branch-C surface shrinks to a thin adapter.
The adapter reads session_id, fetches live TODO and commons state plus the hold
file and poke_count, calls `decide_heartbeat`, and acts on the result.
This module touches nothing in `stop.py`.

Decision logic (local):
    1. (caller reads the hold file)
    2. Hold present + fresh + reason non-empty → honor → {"continue": true}.
    3. Else determine work-owed (hold's declared work_owed first, else the
       oracle verdict). None owed → {"continue": true} (truly done).
    4. Work owed + poke_count < cap → {"decision":"block","reason": …}; the
       caller then increments the counter.
    5. poke_count >= cap → {"continue": true}; the caller fires a "max
       auto-nudges reached" notify().

Purity contract: this function performs no I/O and no side effects. The counter
increment of the poke case and the cap notify of the cap case are side effects
owned by the adapter. `decide_heartbeat` only signals them via `should_increment`
and `should_notify_cap`, so the adapter stays trivial and this core stays pure.

The `reason` channel: the poke rides the top-level Stop-hook `reason` field,
never `systemMessage`, because CC silently ignores that (see the seam-analysis errata).

Design authority (locked): planning-is-prompting →
    planning-is-prompting/src/rnd/2026.06.02-stop-hook-natural-heartbeat-poker.md
"""
from lupin_cli.claude_code.hooks.lib.heartbeat_hold import is_honored, declared_work_owed
from lupin_cli.claude_code.hooks.lib.heartbeat_work_owed import build_poke_reason, POKE_PROMPT_SENTINEL


# Outcome vocabulary (the adapter routes side effects off this)
OUTCOME_HONORED     = "honored"       # fresh declared hold → don't poke
OUTCOME_NOT_OWED    = "not_owed"      # nothing owed → genuinely done
OUTCOME_POKE        = "poked"         # owed + under cap → self-poke
OUTCOME_CAP_REACHED = "cap_reached"   # owed + at/over cap → stop nudging
# Lever A (item 6fc8d78d, Tiberius 2026-07-07) — the stale-declared-owed FALSE
# POKE we now SUPPRESS: a hold self-declares work_owed=True but is NOT honored
# (is_honored False — stale or reasonless) AND the oracle sees nothing owed AND no
# obligation override fired. Its own DISTINCT outcome (never OUTCOME_NOT_OWED) so
# the oracle log line lets María's FP watch audit the gate. {"continue": True},
# no increment, no cap-notify; emit_outcome self-filters it OUT of the fleet rail.
OUTCOME_SUPPRESSED_STALE_DECLARED_OWED = "suppressed_stale_declared_owed"

# Reason that WAS emitted when work was owed via the hold's self-declared
# work_owed=True but the oracle verdict had no specifics to quote. Opens with the
# shared POKE_PROMPT_SENTINEL (c121037b — one descriptive name everywhere) so
# is_heartbeat_poke_prompt recognizes this poke too; names the FULL session id
# in the hold-write instruction (facet 2 — short-id holds are silently ignored).
# RETIRED FROM EMISSION by Lever A (item 6fc8d78d, 2026-07-07): that exact
# shape (declared-owed + oracle-empty) is the production false-poke and now
# routes to OUTCOME_SUPPRESSED_STALE_DECLARED_OWED. The constant is retained as a
# recognized-poke-prompt fixture (heartbeat_work_owed.is_heartbeat_poke_prompt
# tests still assert its shape) — decide_heartbeat no longer references it.
DECLARED_OWED_REASON = (
    POKE_PROMPT_SENTINEL + " — work owed, no fresh hold. "
    "Pick one and act before you stop:\n"
    "1. Owe work? Resume and finish it now.\n"
    '2. Blocked on someone? DM them for status ("where are we on X?"), then declare a fresh hold — '
    "write .heartbeat-hold-<your-FULL-session-id>.json (use the full hyphenated session id, "
    "NOT the short 8-char form) with a reason and awaiting: peer:<name>.\n"
    "3. Truly nothing to do? Declare it — write a hold with work_owed: false."
)


def _result( outcome, hook_output, should_increment=False, should_notify_cap=False ):
    """
    Build the structured decision result.

    Ensures:
        - Returns a dict with:
            outcome           : one of the OUTCOME_* constants
            hook_output       : the exact dict the adapter should emit to CC
                                ({"continue": True} or {"decision":"block","reason":…})
            should_increment  : True only for a poke (adapter bumps the counter)
            should_notify_cap : True only at cap (adapter fires the notify)
    """
    return {
        "outcome"           : outcome,
        "hook_output"       : hook_output,
        "should_increment"  : should_increment,
        "should_notify_cap" : should_notify_cap,
    }


def decide_heartbeat( hold, oracle_verdict, poke_count, cap, now=None, goal_line="", sweep_line="",
                      may_ask_user=False ):
    """
    Pure five-step Stop-hook decision over fetched leaf state.

    Requires:
        - hold is the hold dict (heartbeat_hold.read_hold) or None
        - oracle_verdict is the heartbeat_work_owed.evaluate_work_owed dict or None
        - poke_count is the current heartbeat poke count (int >= 0)
        - cap is the per-session poke cap (int > 0)
        - now is an aware datetime or None (freshness check); may_ask_user is a bool picking the USER-BLOCKED text
        - goal_line is the role-selected north-star goal echo (role-goals phases two and three) or "", an
          injected string the IO shell reads from config; when non-empty it is appended as a trailing
          blank-line-separated block to the poke reason (both the oracle-owed and the self-declared paths).
          Empty means the reason is byte-identical to the pre-role-goals output. Canonical goal text:
          planning-is-prompting -> workflow/role-goals.md.
        - sweep_line is the per-persona board-sweep progress gate (board_sweep.sweep_progress_line) or "", the
          order that a sweeping seat may not stop until every owed row has been iterated. Injected like goal_line
          (the ledger read is IO and stays in the shell) and appended after it, being the more specific of the two.

    Ensures:
        - Returns the _result(...) structure; no I/O, no side effects
        - Honored fresh hold        → OUTCOME_HONORED,    {"continue": True}
        - Hold self-declares done   → OUTCOME_NOT_OWED,   {"continue": True}
        - Nothing owed (no hold + oracle empty) → OUTCOME_NOT_OWED
        - Owed via a stale self-declared hold only (declared work_owed=True, is_honored False, oracle empty, no
          obligation override) → OUTCOME_SUPPRESSED_STALE_DECLARED_OWED, {"continue": True}, no increment, no
          cap-notify. This is Lever A: the production false-poke (a blocked-waiting session nagged after its hold
          aged out) is suppressed observably, with its own outcome, never OUTCOME_NOT_OWED, so the false-poke watch
          can audit the gate. Runs before the cap gate (a suppressed false poke never fires the "max nudges" notify).
        - Oracle-owed + poke_count >= cap  → OUTCOME_CAP_REACHED, {"continue": True},
                                      should_notify_cap=True
        - Oracle-owed + poke_count <  cap  → OUTCOME_POKE, {"decision":"block","reason": …}, should_increment=True
        - The poke reason quotes the oracle specifics (build_poke_reason). Lever A retired the self-declared
          DECLARED_OWED_REASON poke path, so oracle-owed is the only surviving poke
        - Obligation override (an inversion of hold semantics): when the verdict carries `needs_verification` (the
          manager owes a worker look-in) or `outstanding_user_gate` (the session owes a re-ask to Rick), both the
          honored-hold short-circuit and the self-declared-done short-circuit are skipped. The obligation is owed
          work that a declared hold must not suppress (a user-gated or verification-owing hold is a standing
          obligation to act, never a license to go quiet). Every other signal leaves a fresh reasoned hold honored
          exactly as before. The cap still bounds the poke (an obligation stops nagging at poke_cap; the durable
          re-ask cadence is the /loop tick plus the arbiter backstop).
    """
    # 6929f4ac obligation override — does a receipts-of-progress obligation
    # outrank the hold's quiescence this tick?
    signals              = ( oracle_verdict or { } ).get( "signals" ) or [ ]
    obligation_overrides = ( "needs_verification" in signals
                             or "outstanding_user_gate" in signals )

    if obligation_overrides:
        # The obligation IS owed work by construction (the signal ⇒ the verdict's
        # work_owed is True), so skip steps 2-3 and head straight to the cap gate.
        oracle_owed = True
        owed        = True
    else:
        # Step 2 — honored declared hold defends its quiescence → never poke
        if is_honored( hold, now=now ):
            return _result( OUTCOME_HONORED, { "continue": True } )

        # Step 3 — work-owed: the hold's self-declared work_owed wins; else oracle
        declared = declared_work_owed( hold )
        if declared is False:
            return _result( OUTCOME_NOT_OWED, { "continue": True } )

        oracle_owed = bool( oracle_verdict and oracle_verdict.get( "work_owed" ) )
        owed        = True if declared is True else oracle_owed
        if not owed:
            return _result( OUTCOME_NOT_OWED, { "continue": True } )

    # ── Lever A (item 6fc8d78d, Tiberius 2026-07-07 sign-off) — suppress the
    # stale self-declared-owed FALSE POKE ─────────────────────────────────────
    # We reach here with owed=True. When `oracle_owed` is False the ONLY basis for
    # the poke is the hold's self-declared work_owed=True (owed became True via
    # `declared is True`; obligation_overrides forces oracle_owed True, so it is
    # excluded here). oracle_owed False ⇒ evaluate_work_owed fired ZERO signals ⇒
    # every secondary trigger (delegation / inbound / verification / user-gate /
    # spinup) is zero. And the hold is is_honored=False by construction — a fresh
    # reasoned hold already returned OUTCOME_HONORED at step 2. That exact shape is
    # the 9-row, six-persona production FP (a blocked-waiting session nagged after
    # its hold aged out). Trust the oracle's "nothing owed" over the stale
    # self-declaration and go quiet — but OBSERVABLY, via a DISTINCT outcome (never
    # NOT_OWED) so María's standing FP watch can audit the gate. This runs BEFORE
    # the cap gate so a suppressed FP never fires the spurious "max nudges" notify.
    if not oracle_owed:
        return _result( OUTCOME_SUPPRESSED_STALE_DECLARED_OWED, { "continue": True } )

    # Steps 4 / 5 — owed: poke under cap, else stop nudging
    if poke_count >= cap:
        return _result( OUTCOME_CAP_REACHED, { "continue": True }, should_notify_cap=True )

    # Oracle-owed poke — the ONLY surviving poke path. Lever A eliminated the
    # self-declared-owed poke (DECLARED_OWED_REASON): it fired ONLY when oracle_owed
    # was False, which the gate above now routes to OUTCOME_SUPPRESSED_STALE_DECLARED_OWED.
    # So `oracle_owed` is True by construction here (obligation_overrides forces it
    # True; the declared-only path returned above). build_poke_reason quotes the
    # oracle specifics and threads the role-selected goal echo (empty ⇒ unchanged).
    # bug d0d7f068 (honest text): an obligation-override poke past a genuinely
    # honored hold must read "honored-but-overridden", not the false "no fresh hold"
    # (the non-override path already returned OUTCOME_HONORED for any honored hold,
    # so hold_overridden is False there).
    hold_overridden = obligation_overrides and is_honored( hold, now=now )
    reason = build_poke_reason( oracle_verdict, goal_line=goal_line, hold_overridden=hold_overridden, sweep_line=sweep_line,
                                may_ask_user=may_ask_user )
    return _result( OUTCOME_POKE, { "decision": "block", "reason": reason }, should_increment=True )


def quick_smoke_test():
    """
    Self-contained smoke test over the four outcome paths.

    Ensures:
        - Returns True if honor / not-owed / poke / cap-reached resolve as
          designed; raises AssertionError otherwise.
    """
    import datetime
    from lupin_cli.claude_code.hooks.lib import heartbeat_work_owed as owed_mod

    now      = datetime.datetime( 2026, 6, 4, 12, 0, 0, tzinfo=datetime.timezone.utc )
    fresh_at = now.isoformat()

    # Honored fresh declared hold → no poke
    honored_hold = { "held_at": fresh_at, "ttl_seconds": 900, "reason": "holding on Rachel", "work_owed": True }
    r = decide_heartbeat( honored_hold, None, 0, 3, now=now )
    assert r[ "outcome" ] == OUTCOME_HONORED
    assert r[ "hook_output" ] == { "continue": True }

    # No hold, oracle says owed, under cap → poke
    verdict = owed_mod.evaluate_work_owed( todo_items=[ { "status": owed_mod.TODO_IN_PROGRESS, "owned_by_me": True } ] )
    r = decide_heartbeat( None, verdict, 0, 3, now=now )
    assert r[ "outcome" ] == OUTCOME_POKE
    assert r[ "hook_output" ][ "decision" ] == "block"
    assert "reason" in r[ "hook_output" ]
    assert r[ "should_increment" ] is True

    # Owed but at cap → stop nudging + notify signal
    r = decide_heartbeat( None, verdict, 3, 3, now=now )
    assert r[ "outcome" ] == OUTCOME_CAP_REACHED
    assert r[ "should_notify_cap" ] is True

    # Nothing owed → done
    empty = owed_mod.evaluate_work_owed()
    r = decide_heartbeat( None, empty, 0, 3, now=now )
    assert r[ "outcome" ] == OUTCOME_NOT_OWED

    # 6929f4ac override — an open user-gate POKES even under a fresh reasoned hold
    gate_verdict = owed_mod.evaluate_work_owed( open_user_gates=[ { "id": "g1" } ] )
    r = decide_heartbeat( honored_hold, gate_verdict, 0, 3, now=now )
    assert r[ "outcome" ] == OUTCOME_POKE, "open user-gate must override an honored hold"
    # …and a verification debt likewise overrides a self-declared-done hold
    done_hold = { "held_at": fresh_at, "ttl_seconds": 900, "reason": "done", "work_owed": False }
    verify_verdict = owed_mod.evaluate_work_owed( needs_verification=True )
    r = decide_heartbeat( done_hold, verify_verdict, 0, 3, now=now )
    assert r[ "outcome" ] == OUTCOME_POKE, "verification debt must override declared-done"

    return True


if __name__ == "__main__":   # pragma: no cover - manual smoke entrypoint
    ok = quick_smoke_test()
    print( f"heartbeat_decision smoke: {'PASS' if ok else 'FAIL'}" )
