"""
EVERY query-bearing read on NotificationRepository is CLASSIFIED, and adding a new one
without classifying it turns this file red. Row 4f320c27 follow-up.

🔴 THE DEFECT THIS EXISTS TO PREVENT, and it is the one Mr. Radio named. The fix for the
ack leak was six `Notification.type.notin_( … )` clauses, one per query. That is an
ENUMERATION, not a predicate: it is correct on the day it is written and silently wrong
the first time somebody adds a twenty-third read. Nothing would fail. The new read would
simply answer with rows that are not messages, invisibly — which is exactly how the first
six got there.

So the control is not "remember the filter". It is: **you cannot add a read without
saying which kind it is.** `CLASSIFICATION` below must name every query-bearing public
method, and the denominator is derived by INTROSPECTION rather than typed out — a method
this file has never heard of is a failure, not a silent pass.

THE PREDICATE, stated once so the classification is a judgement and not a vibe:
    a read is CONVERSATION_FACING iff its answer is shown to the user as their messages,
    their correspondents, or a count of either.
A broadcast ack is a tally element addressed to the broadcaster — no body, no reply, and
its own endpoint (`get_latest_acks_for_broadcast`) to be read from. It is therefore never
part of that answer.

WHAT EACH BUCKET ASSERTS
  CONVERSATION_FACING  — the rendered SQL must carry the exclusion. Measured, not assumed.
  ACK_SURFACE          — must NOT carry it; this is the read that exists to return acks.
  STRUCTURALLY_IMMUNE  — its own filters already exclude acks, so the clause would be
                         dead weight. The REASON is recorded per method, because
                         "immune" without a mechanism is just a hope.
  LEFT_DELIBERATELY    — returns acks and is knowingly untouched (no live caller).
  WRITE_PATH           — deletes/updates. MUST NOT exclude: a row you refuse to see is a
                         row the user can never clear.

🔴 THE DENOMINATOR IS `NotificationRepository`, AND THAT IS NOT EVERY NOTIFICATION READ
IN THE TREE. `_query_bearing_methods` introspects this one class, so a read that goes
straight to the ORM is invisible to it — not excused, just out of frame, and a guard that
cannot state what it does not cover is telling you about its corpus. Four such reads
exist (María counted three; Rachel added the approved-job pass's), and each is
immune for a reason of its own:

  routers/queues.py           `Notification.job_id == job_id`  — an ack is created with
                              no job_id, and `= NULL` matches nothing in SQL.
  job_persistence.py          `Notification.job_id.in_( job_ids )` — same mechanism; a
                              NULL job_id joins no IN list.
  agents/heartbeat_arbiter/   `Notification.direction == "ai_to_ai"` — an ack is saved
  arbiter_job.py              ai_to_human, the create_notification default.
  approved_jobs.py            `payload ->> 'kind' = 'approved_job'` (`startable_cards`) —
                              only the approved-job ask door writes that kind, and an ack
                              is not written by it.

Two of the first three lean on the SAME fact (an ack carries no job_id), so they fail together
or not at all. If a future ack ever carries a job_id, these three are where to look, and
nothing in this file will point you there.

⚠️ THE STRUCTURALLY_IMMUNE CLAIMS ARE MEASURED IN A SIBLING FILE, NOT HERE.
`src/tests/smoke/test_acks_are_not_conversations.py` runs the real queries against a real
Postgres holding exactly one ack. This file is static: it pins the classification and the
SQL. Neither is sufficient alone — static analysis cannot prove a filter excludes, and a
behavioural test cannot prove a NEW method was considered.
"""

import ast
import inspect
import textwrap

import pytest

from cosa.rest.db.repositories.notification_repository import NotificationRepository


CONVERSATION_FACING = "conversation_facing"
ACK_SURFACE         = "ack_surface"
STRUCTURALLY_IMMUNE = "structurally_immune"
LEFT_DELIBERATELY   = "left_deliberately"
WRITE_PATH          = "write_path"

# (bucket, why). The `why` is not decoration: for STRUCTURALLY_IMMUNE it is the mechanism,
# and a mechanism that stops being true is how this classification would rot.
CLASSIFICATION = {
    # ── shown to the user as their messages / correspondents / counts ──────────────
    "get_sender_last_activities"        : ( CONVERSATION_FACING, "the sender roster" ),
    "get_sender_last_activities_visible": ( CONVERSATION_FACING, "the operator focus bar; the multiplexer strip hydrates from it" ),
    "get_sender_conversation"           : ( CONVERSATION_FACING, "the conversation window" ),
    "get_sender_conversations_by_date"  : ( CONVERSATION_FACING, "the multiplexer's history hydration" ),
    "get_sender_date_summaries"         : ( CONVERSATION_FACING, "the per-date counts beside a conversation" ),
    "get_active_conversation"           : ( CONVERSATION_FACING, "picks whose conversation is open; an acker is not a correspondent" ),

    # ── the read that exists to return acks ───────────────────────────────────────
    "get_latest_acks_for_broadcast"     : ( ACK_SURFACE, "this IS the ack read; excluding here would hide acks from their own endpoint" ),

    # ── already cannot contain an ack, by their own filters ───────────────────────
    "get_undelivered_for_recipient"     : ( STRUCTURALLY_IMMUNE, "state in (created, queued). 🔴 THE MECHANISM IS NOT IN THIS QUERY: the ack is delivered only because CommonsAckWatcher._persist_ack_row calls update_state(row.id, 'delivered') right after creating it. Delete that one line and this immunity is false. Pinned by test_acks_are_not_conversations.py::TestTheUndeliveredImmunityIsTheWATCHERSDoingNotTheQUERYS" ),
    "count_undelivered_for_recipient"   : ( STRUCTURALLY_IMMUNE, "the same state in (created, queued) filter as the getter it counts — and it leans on the same watcher line, not on anything in this query" ),
    "dismiss_undelivered_for_recipient" : ( STRUCTURALLY_IMMUNE, "same state filter, same watcher dependency; also a write. A dismiss that swept acks would hide them and erase the broadcast tally" ),
    "get_dm_thread"                     : ( STRUCTURALLY_IMMUNE, "direction == ai_to_ai; an ack is ai_to_human" ),
    "get_dm_inbox"                      : ( STRUCTURALLY_IMMUNE, "direction == ai_to_ai; an ack is saved ai_to_human (the create_notification default)" ),
    "get_answers_owed_for_persona"      : ( STRUCTURALLY_IMMUNE, "response_requested AND responded_at IS NOT NULL; an ack requests no response" ),
    "find_live_unpark_card"             : ( STRUCTURALLY_IMMUNE, "payload kind == unpark_ask, a column only the un-park mint writes on a question; AND response_requested, which an ack never sets. An ack carries neither" ),
    "find_answered_unpark_card"         : ( STRUCTURALLY_IMMUNE, "payload kind == unpark_ask, a column only the un-park mint writes on a question; AND responded_at IS NOT NULL, which an ack never reaches" ),
    "find_live_podcast_card"            : ( STRUCTURALLY_IMMUNE, "not shown to the user as messages, correspondents or a count: the approved-job ask door reads it once to name a card still waiting for the same file, and the 409 carries only the card id. Its own filters exclude acks too: payload kind == approved_job with a job_kind, columns only that ask door writes on a question; AND response_requested, which an ack never sets" ),
    "get_pending_for_recipient"         : ( STRUCTURALLY_IMMUNE, "response-pending states an ack never enters" ),
    "get_expired_notifications"         : ( STRUCTURALLY_IMMUNE, "expires_at IS NOT NULL; an ack carries no expiry" ),
    "mark_expired"                      : ( STRUCTURALLY_IMMUNE, "acts on the expired set, which an ack never joins" ),
    "count_by_job_ids"                  : ( STRUCTURALLY_IMMUNE, "keyed by job_id; an ack has none. NOTE: it returns one dict KEY per INPUT id, so a len() of 1 over one input id is not a row" ),

    # ── returns acks, knowingly untouched ─────────────────────────────────────────
    "count_by_sender"                   : ( LEFT_DELIBERATELY, "returns the ack, but has no caller outside tests — excluding would be churn in code nothing reads" ),
    "get_by_recipient"                  : ( LEFT_DELIBERATELY, "returns the ack, but has no caller outside tests" ),

    # ── writes: excluding would strand rows ───────────────────────────────────────
    "bulk_delete_by_user"               : ( WRITE_PATH, "a row you refuse to see is a row the user can never clear" ),
    "delete_by_sender"                  : ( WRITE_PATH, "clearing a sender must remove its ack rows too, or they persist with no way to reach them" ),
    "delete_one_for_recipient"          : ( WRITE_PATH, "deleting one row by id must reach an ack row too, or the user can never clear it" ),
    "soft_delete_by_date"               : ( WRITE_PATH, "the clear-this-day action must hide that day's ack rows as well" ),
    "update_response"                   : ( WRITE_PATH, "records one answer on one card by id; its query is the guarded write, and shows nobody a message or a count" ),
}


def _query_bearing_methods():
    """
    The DENOMINATOR, derived rather than typed. Every public method DEFINED ON this class
    whose body touches `session.query`. Inherited BaseRepository methods are out of scope:
    they are generic CRUD over any model and carry no notification semantics.

    A public read can also hand its query to a private helper it calls as `self._name(`.
    The two conversation loads do this. Such a read stays in the frame, or the exclusion
    would leave the guard's sight.
    It records its own source plus each helper's, and `_renders_the_exclusion` wants the
    clause in each def that queries. One helper cannot vouch for another.
    """
    helpers = {
        name : inspect.getsource( fn ) for name, fn in vars( NotificationRepository ).items()
        if name.startswith( "_" ) and inspect.isfunction( fn ) and "session.query" in inspect.getsource( fn )
    }
    found = {}
    for name, fn in vars( NotificationRepository ).items():
        if name.startswith( "_" ) or not inspect.isfunction( fn ):
            continue
        source  = inspect.getsource( fn )
        called  = [ helper for helper in helpers if f"self.{helper}(" in source ]
        if "session.query" in source:
            found[ name ] = source
        elif called:
            found[ name ] = "\n".join( [ textwrap.dedent( source ) ] + [ textwrap.dedent( helpers[ h ] ) for h in called ] )
    return found


def _renders_the_exclusion( source ):
    """
    🔴 DOES THE QUERY EXCLUDE ACKS — not "does the word appear somewhere in the method".

    MARÍA'S FINDING, and it had already fired. This used to be
    `"NON_CONVERSATION_TYPES" in source`, and TWO METHODS NAME THE CONSTANT IN THEIR
    OWN DOCSTRINGS: `get_sender_last_activities` and `get_sender_last_activities_visible`
    both say "EXCLUDES NON_CONVERSATION_TYPES, so a seat never appears as a sender purely
    for having acked a broadcast". So for exactly the two rosters this guard was written
    to watch, the prose vouched for the filter and the guard read the prose. MEASURED:
    with the detector in its old form and the real clause deleted from
    `get_sender_last_activities`, `test_every_conversation_facing_read_carries_the_exclusion`
    PASSED.

    A check that a comment can satisfy is a check on the comment. So this parses the
    method and looks for the CALL — `Notification.type.notin_( self.NON_CONVERSATION_TYPES )`
    — which a docstring cannot contain and a comment cannot be.
    """
    tree = ast.parse( textwrap.dedent( source ) )
    defs = [ n for n in tree.body if isinstance( n, ast.FunctionDef ) and "session.query" in ast.unparse( n ) ]
    return bool( defs ) and all( _def_carries_the_call( node ) for node in defs )


def _def_carries_the_call( func ):
    """Say whether this def calls the ack exclusion on `type`."""
    for node in ast.walk( func ):
        if not isinstance( node, ast.Call ):
            continue
        fn = node.func
        if not ( isinstance( fn, ast.Attribute ) and fn.attr == "notin_" ):
            continue
        # the column it filters is load-bearing: `state.notin_( … )` is not this filter
        if not ( isinstance( fn.value, ast.Attribute ) and fn.value.attr == "type" ):
            continue
        for arg in node.args:
            if isinstance( arg, ast.Attribute ) and arg.attr == "NON_CONVERSATION_TYPES":
                return True
    return False


class TestTheClassificationCoversEveryRead:

    def test_the_denominator_is_what_we_think_it_is( self ):
        """
        🔴 A GUARD THAT CANNOT STATE ITS DENOMINATOR IS TELLING YOU ABOUT ITS CORPUS.
        There are 27 reads now; there were 26 before find_answered_unpark_card, 25 before
        delete_one_for_recipient (row ad10e5e4), and 24 before update_response gained its guarded write.
        This is a tripwire, not a constant to keep green by editing: if it moves, a read
        was added or removed and the map below must say so.
        """
        assert len( _query_bearing_methods() ) == 27, (
            f"the number of query-bearing reads changed to {len( _query_bearing_methods() )}. "
            f"Classify the new one in CLASSIFICATION and update this count deliberately." )

    def test_every_query_bearing_read_is_classified( self ):
        """
        🔴 THE CONTROL MR. RADIO ASKED FOR. Six per-query filters are an enumeration:
        correct today, silently wrong the first time a twenty-third read is added. This
        makes that addition IMPOSSIBLE TO DO SILENTLY — the new method is unclassified,
        and this fails naming it.
        """
        unclassified = sorted( set( _query_bearing_methods() ) - set( CLASSIFICATION ) )
        assert not unclassified, (
            f"these reads are not classified: {unclassified}. Decide, for each: is its "
            f"answer shown to the user as their messages, their correspondents, or a "
            f"count of either? If yes it is CONVERSATION_FACING and needs "
            f"`Notification.type.notin_( self.NON_CONVERSATION_TYPES )`." )

    def test_the_map_does_not_name_reads_that_no_longer_exist( self ):
        """A classification for a deleted method is a stale reassurance, which is worse
        than no entry at all — it reads as coverage."""
        stale = sorted( set( CLASSIFICATION ) - set( _query_bearing_methods() ) )
        assert not stale, f"CLASSIFICATION names methods that are gone: {stale}"

    def test_every_entry_carries_a_reason( self ):
        missing = sorted( n for n, ( _, why ) in CLASSIFICATION.items() if not why or len( why ) < 10 )
        assert not missing, f"these classifications carry no usable reason: {missing}"


class TestEachBucketHoldsItsPromise:

    def test_every_conversation_facing_read_carries_the_exclusion( self ):
        """The six. Measured off the source, so a filter deleted later fails here."""
        methods = _query_bearing_methods()
        missing = sorted(
            name for name, ( bucket, _ ) in CLASSIFICATION.items()
            if bucket == CONVERSATION_FACING and not _renders_the_exclusion( methods[ name ] ) )
        assert not missing, f"conversation-facing reads missing the exclusion: {missing}"

    def test_the_ack_surface_does_NOT_carry_the_exclusion( self ):
        """
        🔴 THE INVERSE, AND IT IS NOT SYMMETRY FOR ITS OWN SAKE. A well-meaning sweep that
        added the clause everywhere would hide acks from the one endpoint built to return
        them, and every other assertion in this file would still pass.
        """
        methods = _query_bearing_methods()
        wrong = sorted(
            name for name, ( bucket, _ ) in CLASSIFICATION.items()
            if bucket == ACK_SURFACE and _renders_the_exclusion( methods[ name ] ) )
        assert not wrong, f"the ack surface must NOT exclude acks: {wrong}"

    def test_no_write_path_carries_the_exclusion( self ):
        """A row a delete refuses to see is a row the user can never clear."""
        methods = _query_bearing_methods()
        wrong = sorted(
            name for name, ( bucket, _ ) in CLASSIFICATION.items()
            if bucket == WRITE_PATH and _renders_the_exclusion( methods[ name ] ) )
        assert not wrong, f"write paths must not exclude acks or the rows become unclearable: {wrong}"

    def test_no_structurally_immune_read_carries_the_exclusion( self ):
        """
        🔴 MARÍA'S FINDING: MISCLASSIFICATION WAS NOT CAUGHT. She moved
        `get_active_conversation` — the worst of the six, the read that decides whose
        conversation is open — out of CONVERSATION_FACING and into STRUCTURALLY_IMMUNE,
        and all 87 tests still passed. Every bucket assertion here was written as
        "members of bucket X must have property P", so a read DEMOTED out of a watched
        bucket simply stopped being watched. The map could be edited into agreeing with
        anything.

        This closes it from the other side, and it is not symmetry for its own sake — it
        is the bucket's own definition asserted back: STRUCTURALLY_IMMUNE means "its own
        filters already exclude acks, so the clause would be DEAD WEIGHT". A method
        carrying the clause while claiming immunity is a contradiction in terms, and it is
        exactly the shape a demotion leaves behind.

        The other half of the demotion — moving the read AND deleting its clause — is
        caught behaviourally by test_acks_are_not_conversations.py, which asks the live
        query rather than the map. Neither file catches it alone.
        """
        methods = _query_bearing_methods()
        wrong   = sorted(
            name for name, ( bucket, _ ) in CLASSIFICATION.items()
            if bucket == STRUCTURALLY_IMMUNE and _renders_the_exclusion( methods[ name ] ) )
        assert not wrong, (
            f"these reads are classified STRUCTURALLY_IMMUNE but carry the ack exclusion: "
            f"{wrong}. Immune means the clause would be dead weight — so either the read "
            f"is NOT immune (it is conversation-facing and was demoted; put it back), or "
            f"it truly is and the clause should go. It cannot be both." )

    def test_the_two_deliberate_exceptions_still_have_no_live_caller( self ):
        """
        LEFT_DELIBERATELY rests entirely on "nothing calls it". That is a fact about the
        tree, and facts about the tree change — so it is re-derived here rather than
        trusted. If somebody wires one of these to an endpoint, the reason evaporates and
        the read must be reclassified.
        """
        import pathlib, re
        src_root = pathlib.Path( __file__ ).resolve().parents[ 2 ]
        for name, ( bucket, _ ) in CLASSIFICATION.items():
            if bucket != LEFT_DELIBERATELY:
                continue
            callers = []
            for path in src_root.rglob( "*.py" ):
                parts = path.parts
                if "tests" in parts or ".venv" in parts or "node_modules" in parts:
                    continue
                if path.name == "notification_repository.py":
                    continue
                if re.search( rf"\.{re.escape( name )}\s*\(", path.read_text( errors="ignore" ) ):
                    callers.append( str( path.relative_to( src_root ) ) )
            assert not callers, (
                f"{name} is classified LEFT_DELIBERATELY because nothing calls it, but it "
                f"is now called from {callers}. Reclassify it — most likely CONVERSATION_FACING." )


class TestTheseChecksCanSeeAPositive:
    """Each predicate above is a match that passes. Each is run once against a value that must fail it."""

    def test_the_exclusion_detector_rejects_a_body_without_it( self ):
        assert not _renders_the_exclusion( "return self.session.query( Notification ).all()" )

    def test_the_exclusion_detector_accepts_a_body_with_it( self ):
        assert _renders_the_exclusion(
            "def f( self ):\n"
            "    return self.session.query( Notification ).filter(\n"
            "        Notification.type.notin_( self.NON_CONVERSATION_TYPES ) ).all()\n" )

    def test_the_exclusion_detector_is_NOT_fooled_by_a_DOCSTRING( self ):
        """
        🔴 THE MEASURED FOOLING CASE, NOT A HYPOTHETICAL ONE. This is verbatim the shape
        of `get_sender_last_activities` and `get_sender_last_activities_visible`, the two
        rosters whose docstrings say "EXCLUDES NON_CONVERSATION_TYPES". Under the old
        substring check this returned True with no filter present at all — so the guard
        was vouching for prose on precisely the two methods it was written to watch.
        """
        assert not _renders_the_exclusion(
            'def f( self ):\n'
            '    """\n'
            '    Ensures:\n'
            '        - EXCLUDES NON_CONVERSATION_TYPES, so a seat never appears as a sender\n'
            '    """\n'
            '    return self.session.query( Notification ).all()\n' )

    def test_the_exclusion_detector_is_NOT_fooled_by_a_COMMENT( self ):
        assert not _renders_the_exclusion(
            "def f( self ):\n"
            "    # NON_CONVERSATION_TYPES is handled upstream\n"
            "    return self.session.query( Notification ).all()\n" )

    def test_the_exclusion_detector_reads_the_COLUMN_too( self ):
        """`state.notin_( … )` is a different filter doing a different job. Naming the
        constant is not enough — the clause has to be on `type`."""
        assert not _renders_the_exclusion(
            "def f( self ):\n"
            "    return self.session.query( Notification ).filter(\n"
            "        Notification.state.notin_( self.NON_CONVERSATION_TYPES ) ).all()\n" )

    def test_the_denominator_finder_ignores_a_method_that_never_queries( self ):
        """`update_state` is public and does not query; it must not inflate the denominator."""
        assert "update_state" not in _query_bearing_methods()

    def test_the_denominator_finder_finds_a_method_that_does_query( self ):
        assert "get_sender_last_activities" in _query_bearing_methods()

    def test_the_denominator_finder_follows_a_private_helper_and_carries_its_clause( self ):
        """The conversation loads hold no `session.query` of their own; the helper they call does."""
        found = _query_bearing_methods()
        assert "session.query" not in inspect.getsource( NotificationRepository.get_sender_conversation )
        assert _renders_the_exclusion( found[ "get_sender_conversation" ] )
        assert _renders_the_exclusion( found[ "get_sender_conversations_by_date" ] )
