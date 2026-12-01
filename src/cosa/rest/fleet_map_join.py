"""
Join the fleet state, the seats' self-reports and the records into the fleet map.

`build_fleet_map` returns the shape `GET /api/fleet/map` serves. Anything taken from a record is
a fact; anything taken from a report is the seat's own claim, and `mismatch_flags` says where the
two disagree. Every age and sentence is formatted here, because the clients format nothing.

A seat counts as waiting on the operator only on an open question. There are four kinds.
A row its report names that is still `not_approved` is one: it waits for the operator's approval.
A held row no report names is left off. One is an honoured hold awaiting `user:rick`. One is its own `blocked` row that waits on a user
or is operator-gated. One is an ask it sent that is unanswered and not expired. The container
cannot read hold files, so the hold arrives as `hold_awaiting` on the fleet-state row.

A worker never shows as waiting on the operator: workers ask through their manager. Its open
questions are listed on the card of the row's accountable manager, or of the manager that spawned it.

A seat's rows are found by persona alone, because a seat's project need not be its rows' project.
Project decides only when two listed seats share a persona.

Plan: planning-is-prompting src/rnd/2026.11.29-fleet-map-self-reported-overlay.md
"""

import re
import uuid
from datetime import timedelta

from cosa.rest.db.repositories.task_repository import TaskRepository
from cosa.rest.postgres_models import Notification, TaskEvent, TaskItem
from cosa.rest.task_approve_link import APPROVE_LINK_PATH
from cosa.rest.task_store_owed import blocker_is_terminal, item_blocker_ids
from cosa.rest.task_store_rules import TERMINAL_STATUSES
from cosa.utils.iso_timestamp import aware_moment
from cosa.utils.notification_utils import sender_session_suffix
from lupin_cli.claude_code.hooks.lib.manager_figure import figure_from_fields
from lupin_cli.claude_code.hooks.lib.session_bridge import MANAGER_FIGURE_BRIDGE_FIELD, _mtime_or_zero, build_live_bridge_index, canonical_persona_key, find_in_bridge_index


OPERATOR_AWAITING = "user:rick"
LOOK_BACK         = timedelta( hours=24 )
MAX_DONE_STRETCH  = 8
MAX_ROWS_PER_SEAT = 500

_SEAT_ACTOR_RE = re.compile( r" ([0-9a-f]{8})$" )


def _age_text( seconds ):
    """Format a length of time as 5 s, 40 min, 2 h or 3 d, floored, never below zero."""
    s = max( 0, int( seconds ) )
    if s < 60:    return f"{s} s"
    if s < 3600:  return f"{s // 60} min"
    if s < 86400: return f"{s // 3600} h"
    return f"{s // 86400} d"


def _since( stamp, now ):
    """Return how long ago an ISO text or datetime was, as `_age_text`, or None without a stamp."""
    moment = aware_moment( stamp )
    return None if moment is None else _age_text( ( now - moment ).total_seconds() )


def is_seat_actor( actor, stable_session_id ):
    """
    Say whether a task event's actor is this seat's own MCP write.

    Requires:
        - actor is the event's actor text; stable_session_id is the seat's id

    Ensures:
        - True only when the actor ends in a space and the id's first 8 hex characters, no more
        - a web write is never the seat's: it ends in a bracket or in a word
    """
    match = _SEAT_ACTOR_RE.search( actor or "" )
    return bool( match ) and match.group( 1 ) == stable_session_id[ :8 ]


def mismatch_flags( report, as_of, row_facts, stranded_titles, has_open_question, last_own_change ):
    """
    Compare one seat's report with the records. Pure.

    Requires:
        - report is the answer form dict, or None for a seat with no report
        - as_of is the report's aware datetime, or None with no report
        - row_facts maps a full row id to ( status, title ) for every row the report names
        - stranded_titles lists the seat's own `blocked` rows whose blocker can never move again
        - has_open_question is the record's answer to "is this seat waiting on the operator"
        - last_own_change is the aware datetime of the seat's newest own task event, or None

    Ensures:
        - returns a list of { code, text }, at most one per code and row
        - a seat with no report can carry only the store's `blocked_on_finished_work`
    """
    flags = [ { "code": "blocked_on_finished_work", "text": f"is blocked on finished work: {title}" } for title in stranded_titles ]
    if report is None:
        return flags

    def closed( row_id ):
        status, title = row_facts.get( row_id, ( None, None ) )
        return ( status, title ) if status in TERMINAL_STATUSES else None

    for blocker in report.get( "blocked_on" ) or [ ]:
        found = closed( blocker[ "id" ] ) if blocker[ "kind" ] == "item" else None
        if found:
            flags.append( { "code": "blocked_on_finished_work", "text": f"says blocked on {found[ 1 ]}, but it is {found[ 0 ]}" } )

    now_work = report.get( "now" ) or { }
    found    = closed( now_work.get( "row" ) )
    if found:
        flags.append( { "code": "working_on_closed_row", "text": f"says it is working on {found[ 1 ]}, but that row is {found[ 0 ]}" } )

    says_waiting = report[ "work_state" ] == "waiting_on_user" or any( b[ "kind" ] == "user" for b in report.get( "blocked_on" ) or [ ] )
    if says_waiting and not has_open_question:
        flags.append( { "code": "waiting_unrecorded", "text": "says it is waiting on you, but there is nothing on record for you to answer" } )
    if has_open_question and not says_waiting:
        flags.append( { "code": "waiting_unreported", "text": "is waiting on you, but its latest report does not say so; its waiting line says what you are asked" } )

    if last_own_change is not None and last_own_change > as_of:
        flags.append( { "code": "report_stale", "text": "its report is older than its last task change" } )
    return flags


def _default_bridge( index, stable_session_id ):
    """Return a seat's session bridge from an index of every bridge, or None."""
    hit = find_in_bridge_index( index, stable_session_id )
    return None if hit is None else hit[ 1 ]


def _shared_mark( row_project, seat_project, sharer_projects ):
    """
    Say whether a row owned by a seat's persona belongs on that seat's card.

    Requires:
        - sharer_projects holds one project per listed seat with the persona, this seat included

    Ensures:
        - returns "" when one seat has the persona, or the row is in this seat's project
        - returns None, for leave it off, when the row is in another sharer's project
        - returns " (shared persona)" when the row is in no sharer's project
    """
    if len( sharer_projects ) < 2 or row_project == seat_project:
        return ""
    return None if row_project in sharer_projects else " (shared persona)"


def _row_uuid( text ):
    """Return text as a UUID, or None."""
    try:
        return uuid.UUID( str( text ) )
    except ValueError:
        return None


def _listed_row_ids( report ):
    """
    Return every row id a report names, in the order it names them.

    Ensures:
        - covers now, just_finished, up_next, blocked_on items and depends_on; empty for no report
        - an id that is not a UUID is left out, and none repeats
    """
    report = report or { }
    named  = [ ( report.get( "now" ) or { } ).get( "row" ) ]
    named += [ e.get( "row" ) for key in ( "just_finished", "up_next", "depends_on" ) for e in report.get( key ) or [ ] ]
    named += [ b[ "id" ] for b in report.get( "blocked_on" ) or [ ] if b[ "kind" ] == "item" ]
    found  = [ _row_uuid( n ) for n in named if n ]
    return list( dict.fromkeys( u for u in found if u ) )


def _report_row_facts( db_session, report ):
    """
    Fetch status and title for every row id a report names.

    Ensures:
        - returns { id text: ( status, title ) } for the ids that exist
    """
    wanted = _listed_row_ids( report )
    if not wanted:
        return { }
    found = db_session.query( TaskItem ).filter( TaskItem.id.in_( wanted ) ).all()
    return { str( item.id ): ( item.status, item.title ) for item in found }


def _notification_questions( db_session, stable_session_id, now ):
    """
    Split a seat's asks of the last day into open and expired.

    An ask is open on the same terms as a live un-park card. It asked for a response, its state is
    `created` or `delivered`, and its expiry is ahead. An offline ask is stored as expired at once.

    Ensures:
        - returns ( open, expired ), each a list of Notification rows, oldest first
        - the sender is matched on the hex after `#`, as a prefix of the stable id
        - an answered ask is in neither list
    """
    asks = db_session.query( Notification ).filter(
        Notification.response_requested.is_( True ),
        Notification.direction  == "ai_to_human",
        Notification.sender_id.like( f"%#{stable_session_id[ :8 ]}%" ),
        Notification.created_at >= now - LOOK_BACK,
    ).order_by( Notification.created_at ).all()

    open_asks, expired = [ ], [ ]
    for ask in asks:
        suffix = sender_session_suffix( ask.sender_id ) or ""
        if len( suffix ) < 8 or not stable_session_id.startswith( suffix ):
            continue
        waiting = ask.state in ( "created", "delivered" )
        ends    = aware_moment( ask.expires_at )
        if waiting and ends is not None and ends > now:
            open_asks.append( ask )
        elif ask.state == "expired" or ( waiting and ends is not None ):
            expired.append( ask )
    return open_asks, expired


def _ask_sentence( source, persona, title, item_class, message, approvable ):
    """
    Say in one plain sentence what the operator is asked for one open question. Pure.

    Requires:
        - source is `hold`, `operator_block`, `notification` or `held_row`
        - title is the row's title, or None when the question names no row
        - item_class is the row's class, or None; message is an ask's own words, or None

    Ensures:
        - the sentence starts "Waiting on you:" and names the row by its title when there is one
        - an approvable row says to approve it; a blocked decision row says to rule on it
    """
    if source == "hold":
        return f"Waiting on you: {persona} has paused until you answer"
    if source == "operator_block":
        if item_class == "decision":
            return f"Waiting on you: rule on the decision “{title}”"
        return f"Waiting on you: act on “{title}”, which is blocked until you do"
    if approvable:   # an approval ask, and a held row the report names
        return f"Waiting on you: approve “{title}”"
    about = "" if title is None else f" about “{title}”"
    return f"Waiting on you: answer this question{about}: {message}"


def _questions( db_session, seat, owned, marks, now ):
    """
    List every question the records hold for one seat, open ones first.

    Ensures:
        - returns ( questions, has_open ), each question
          { text, expired, row, approvable, answer_link, source, ask, title, manager }
        - source is `hold`, `operator_block` or `notification`, naming the record it came from
        - approvable is True only while the named row is still `not_approved`
        - answer_link is that row's approve link when approvable, else None
        - ask is `_ask_sentence` for an open question and None for an expired one
        - title is the named row's title, or None; manager is its accountable manager, or None
        - a blocked row that an open ask also names is listed once, as the ask
    """
    persona = seat.get( "persona" )

    def question( source, text, item=None, title=None, row=None, expired=False, approvable=False ):
        return {
            "text"        : text,
            "expired"     : expired,
            "row"         : row,
            "approvable"  : approvable,
            "answer_link" : f"{APPROVE_LINK_PATH}{row}" if approvable else None,
            "source"      : source,
            "ask"         : None if expired else _ask_sentence( source, persona, title, None if item is None else item.item_class, text, approvable ),
            "title"       : title,
            "manager"     : None if item is None else item.accountable_manager,
        }

    open_questions = [ ]
    if ( seat.get( "hold_awaiting" ) or "" ).lower() == OPERATOR_AWAITING:
        open_questions.append( question( "hold", "is holding for your answer" ) )

    for item in owned:
        waits_on_user = any( ref.get( "kind" ) == "user" for ref in item.blocked_by or [ ] )
        if item.status == "blocked" and ( waits_on_user or item.gate_class == "operator" ):
            title = item.title + marks[ item.id ]
            open_questions.append( question( "operator_block", title, item=item, title=title, row=str( item.id ) ) )

    open_asks, expired = _notification_questions( db_session, seat[ "session_id" ], now )

    def card( ask, is_expired ):
        row  = _row_uuid( ( ask.payload or { } ).get( "task_id" ) )
        item = db_session.get( TaskItem, row ) if row else None
        return question(
            "notification", ask.message, item=item, title=None if item is None else item.title,
            row=str( row ) if row else None, expired=is_expired,
            approvable=not is_expired and item is not None and item.status == "not_approved" )

    asked = [ card( ask, False ) for ask in open_asks ]
    named = { q[ "row" ] for q in asked if q[ "row" ] }
    open_questions = [ q for q in open_questions if q[ "row" ] not in named ] + asked
    return open_questions + [ card( ask, True ) for ask in expired ], bool( open_questions )


def _held_row_questions( db_session, persona, report, questions ):
    """
    List the rows a report names that still wait for the operator's approval.

    Requires:
        - questions is the seat's list from `_questions`

    Ensures:
        - one question per named `not_approved` row, in `_questions` shape, source `held_row`
        - a row an open question already names is left out; one only an expired ask names is not
    """
    already = { q[ "row" ] for q in questions if not q[ "expired" ] }
    items   = [ db_session.get( TaskItem, row ) for row in _listed_row_ids( report ) if str( row ) not in already ]
    return [ {
        "text"        : item.title,
        "expired"     : False,
        "row"         : str( item.id ),
        "approvable"  : True,
        "answer_link" : f"{APPROVE_LINK_PATH}{item.id}",
        "source"      : "held_row",
        "ask"         : _ask_sentence( "held_row", persona, item.title, item.item_class, None, True ),
        "title"       : item.title,
        "manager"     : item.accountable_manager,
    } for item in items if item is not None and item.status == "not_approved" ]


def _boss_of( worker, question, cards ):
    """
    Pick the card a worker's question is listed on, or None to leave it where it is.

    Requires:
        - worker is a card that is not a manager's; cards is every card on the map

    Ensures:
        - only a card marked `manager_figure` is picked, so the order of the cards changes nothing
        - the row's accountable manager when that persona is such a card, the spawner first
        - else the manager that spawned the worker, else None
    """
    managers = [ c for c in cards if c[ "manager_figure" ] is True ]
    spawner  = next( ( c for c in managers if c[ "session_id" ] == worker[ "manager_session_id" ] ), None )
    wanted   = canonical_persona_key( question[ "manager" ] )
    named    = [ c for c in managers if wanted and canonical_persona_key( c[ "persona" ] ) == wanted ]
    if named:
        return min( named, key=lambda c: ( c is not spawner, c[ "project" ] != worker[ "project" ] ) )
    return spawner


def _attribute_waits( cards ):
    """
    Move each worker's wait on the operator to its manager's card, then add unrecorded claims.

    Requires:
        - cards are `_seat_card` results; they are changed in place

    Ensures:
        - a worker with a manager has no waiting flag, and reads "waiting_on_manager" for "waiting_on_user"
        - a question with no listed manager stays on the worker, so no wait is lost
        - a card lists each row once among its open questions, the approvable one when there is one,
          and its `ask` names every worker waiting on it
        - a card waiting on the operator, moved questions included, carries no `waiting_unrecorded`
        - a card with no open question whose report says it waits on the operator gets one
          `report_claim` line, unless it is a worker with a manager; it does not set waiting_on_user
        - every card's open questions come first, and no question carries `manager` or `waiter`
    """
    managed = [ ]
    for worker in cards:
        if worker[ "manager_figure" ] is True:
            continue
        kept = [ ]
        for question in worker[ "questions" ]:
            boss = _boss_of( worker, question, cards )
            if boss is None:
                kept.append( question )
                continue
            managed.append( worker )
            if not question[ "expired" ]:
                boss[ "waiting_on_user" ] = True
            boss[ "questions" ].append( { **question, "waiter": worker[ "persona" ] } )
        worker[ "questions" ]       = kept
        worker[ "waiting_on_user" ] = any( not q[ "expired" ] for q in kept )
        if worker[ "manager_session_id" ] is not None:
            managed.append( worker )

    for card in cards:
        rows = { }
        for question in card[ "questions" ]:
            if not question[ "expired" ]:
                rows.setdefault( question[ "row" ] or id( question ), [ ] ).append( question )
        listed = [ ]
        for same in rows.values():
            best    = dict( next( ( q for q in same if q[ "approvable" ] ), same[ 0 ] ) )
            waiters = list( dict.fromkeys( q[ "waiter" ] for q in same if q.get( "waiter" ) ) )
            if waiters:
                who          = " and ".join( waiters )
                best[ "ask" ] = f"{best[ 'ask' ]} ({who} {'is' if len( waiters ) == 1 else 'are'} waiting on this)"
            listed.append( best )
        card[ "questions" ] = listed + [ q for q in card[ "questions" ] if q[ "expired" ] ]

        claims = [ b for b in card[ "blocked_on" ] if b[ "kind" ] == "user" ]
        says   = card[ "work_state" ] == "waiting_on_user" or bool( claims )
        if card in managed and not card[ "waiting_on_user" ]:
            card[ "flags" ] = [ f for f in card[ "flags" ] if f[ "code" ] not in ( "waiting_unrecorded", "waiting_unreported" ) ]
            if card[ "work_state" ] == "waiting_on_user":
                card[ "work_state" ] = "waiting_on_manager"
        elif says and not listed:
            why = next( ( b[ "why" ] for b in claims if b.get( "why" ) ), None ) or card[ "headline" ]
            card[ "questions" ].insert( 0, {
                "text": why, "expired": False, "row": None, "approvable": False, "answer_link": None, "source": "report_claim",
                "ask": f"Its report says it is waiting on you: {why}", "title": None } )
        if card[ "waiting_on_user" ]:
            card[ "flags" ] = [ f for f in card[ "flags" ] if f[ "code" ] != "waiting_unrecorded" ]
    for card in cards:
        for question in card[ "questions" ]:
            question.pop( "manager", None )
            question.pop( "waiter", None )


def _own_events( db_session, stable_session_id, since ):
    """Return the seat's own task events from a moment on, oldest first."""
    query = db_session.query( TaskEvent ).filter(
        TaskEvent.actor.like( f"% {stable_session_id[ :8 ]}" ), TaskEvent.ts >= since )
    return query.order_by( TaskEvent.ts, TaskEvent.id ).all()


def _changes_by_others( db_session, persona, project, sharer_projects, stable_session_id, as_of ):
    """
    Say who else changed the seat's rows after its report. Not a flag: the seat may not know.

    The events are read straight from the store, so a row closed or dropped since still counts.

    Ensures:
        - returns one sentence per other actor, in the order they first changed something
        - the actor is named without its session id
        - a shared persona's rows are placed as `_shared_mark` says
    """
    if as_of is None or not persona:
        return [ ]
    found = db_session.query( TaskEvent, TaskItem.project ).join( TaskItem, TaskEvent.item_id == TaskItem.id ).filter(
        TaskItem.owner_persona == persona, TaskEvent.ts > as_of
    ).order_by( TaskEvent.ts, TaskEvent.id ).all()
    said = [ ]
    for e, row_project in found:
        mark = _shared_mark( row_project, project, sharer_projects )
        if mark is None or is_seat_actor( e.actor, stable_session_id ):
            continue
        said.append( f"changed by {_SEAT_ACTOR_RE.sub( '', e.actor )} since this report{mark}" )
    return list( dict.fromkeys( said ) )


def _timeline( db_session, stable_session_id, report, start, now ):
    """
    Lay out the seat's lane: finished stretches from the store, then its own current claim.

    A finished stretch runs from the seat moving a row into `in_progress` to the next event, by
    anyone, that moves the row out of it.

    Ensures:
        - returns { label, minutes, text, kind } entries: `done`, then `current`, then `estimate`
        - at most MAX_DONE_STRETCH finished stretches, the newest ones
    """
    started = [ e for e in _own_events( db_session, stable_session_id, start ) if e.transition.endswith( "->in_progress" ) ]
    done    = [ ]
    for begin in started:
        end = db_session.query( TaskEvent ).filter(
            TaskEvent.item_id == begin.item_id, TaskEvent.id > begin.id,
            TaskEvent.transition.like( "in_progress->%" )
        ).order_by( TaskEvent.id ).first()
        if end is None:
            continue
        minutes = int( ( aware_moment( end.ts ) - aware_moment( begin.ts ) ).total_seconds() // 60 )
        done.append( { "label": begin.item.title, "minutes": minutes, "text": _age_text( minutes * 60 ), "kind": "done" } )
    lane = done[ -MAX_DONE_STRETCH: ]

    work = ( report or { } ).get( "now" )
    if work is None:
        return lane
    began = aware_moment( work.get( "started" ) )
    if began is not None:
        seconds = max( 0, ( now - began ).total_seconds() )
        lane.append( { "label": work[ "summary" ], "minutes": int( seconds // 60 ), "text": f"{_age_text( seconds )} so far", "kind": "current" } )
    remaining = work.get( "estimate_remaining_min" )
    if remaining is not None:
        lane.append( { "label": "estimate", "minutes": remaining, "text": f"about {_age_text( remaining * 60 )} left", "kind": "estimate" } )
    return lane


def _report_parts( report, now ):
    """
    Carry the report's lists to the card with their ages and estimate in words.

    Ensures:
        - returns { now, just_finished, up_next, blocked_on, depends_on }, empty for no report
    """
    report = report or { }
    work   = report.get( "now" )
    if work is not None:
        said = [ ]
        if work.get( "estimate_remaining_min" ) is not None: said.append( f"about {_age_text( work[ 'estimate_remaining_min' ] * 60 )} left" )
        if work.get( "confidence" ):                          said.append( f"{work[ 'confidence' ]} confidence" )
        work = { "summary": work[ "summary" ], "row": work.get( "row" ), "age": _since( work.get( "started" ), now ),
                 "estimate_text": ", ".join( said ) or None }

    def finished( entry ):
        ago = _since( entry.get( "finished" ), now )
        return { "summary": entry[ "summary" ], "row": entry.get( "row" ), "age": None if ago is None else f"{ago} ago" }

    return {
        "now"           : work,
        "just_finished" : [ finished( e ) for e in report.get( "just_finished" ) or [ ] ],
        "up_next"       : [ { "summary": e[ "summary" ], "row": e.get( "row" ) } for e in report.get( "up_next" ) or [ ] ],
        "blocked_on"    : report.get( "blocked_on" ) or [ ],
        "depends_on"    : report.get( "depends_on" ) or [ ],
    }


def _seat_card( db_session, seat, stored, persona, project, sharer_projects, bridge, manager_id, now ):
    """Build one seat's card from its fleet row, its stored report and the records."""
    sid     = seat[ "session_id" ]
    repo    = TaskRepository( db_session )
    report  = None if stored is None else stored[ "report" ]
    as_of   = None if stored is None else aware_moment( stored[ "as_of" ] )

    found = repo.query_tasks( owner_persona=persona, limit=MAX_ROWS_PER_SEAT ) if persona else [ ]
    marks = { item.id: _shared_mark( item.project, project, sharer_projects ) for item in found }
    owned = [ item for item in found if marks[ item.id ] is not None ]

    blockers = [ i for item in owned for i in item_blocker_ids( item.blocked_by ) ]
    statuses = repo.statuses_for_ids( blockers )
    stranded = [ item.title + marks[ item.id ] for item in owned if blocker_is_terminal( item.status, item.blocked_by, statuses ) ]

    questions, has_open = _questions( db_session, seat, owned, marks, now )
    events              = _own_events( db_session, sid, as_of ) if as_of else [ ]
    flags               = mismatch_flags(
        report, as_of, { } if report is None else _report_row_facts( db_session, report ),
        stranded, has_open, aware_moment( events[ -1 ].ts ) if events else None )

    # After the flags: a listed held row is no disagreement between the report and the records.
    held      = _held_row_questions( db_session, seat.get( "persona" ), report, questions )
    questions = held + questions

    no_report = None
    if stored is None:
        no_report = "no report yet" if bridge.get( "fleet_report_tool" ) is True else "no report: needs a restart"

    spawned  = aware_moment( seat.get( "spawned_at" ) )
    liveness = seat.get( "liveness" )

    return {
        "session_id"           : sid,
        # The id the seat's message listener is keyed on. It survives a /clear; the transient id does not.
        "message_job_id"       : ( bridge.get( "stable_session_id" ) or sid )[ :8 ],
        "persona"              : seat.get( "persona" ),
        "icon"                 : ( bridge.get( "voice_persona" ) or { } ).get( "icon" ),
        "project"              : project,
        "manager_session_id"   : manager_id,
        "manager_figure"       : figure_from_fields(
            bridge.get( "role" ), ( bridge.get( "voice_persona" ) or { } ).get( "name" ), bridge.get( MANAGER_FIGURE_BRIDGE_FIELD ) ),
        "liveness"             : liveness.get( "verdict" ) if isinstance( liveness, dict ) else liveness,
        "spawned_at"           : seat.get( "spawned_at" ),
        "spawned_text"         : "spawn time unknown" if spawned is None else f"spawned {_since( spawned, now )} ago",
        "as_of"                : None if as_of is None else as_of.isoformat(),
        "work_state"           : None if report is None else report[ "work_state" ],
        "headline"             : None if report is None else report[ "headline" ],
        "report_age"           : None if as_of is None else f"{_since( as_of, now )} old",
        "no_report_text"       : no_report,
        "identity_text"        : "identity not yet confirmed" if stored is not None and stored[ "identity_verified" ] is False else None,
        "refresh_state"        : "idle",
        "refresh_text"         : "",
        "waiting_on_user"      : has_open or bool( held ),
        "flags"                : flags,
        **_report_parts( report, now ),
        "questions"            : questions,
        "changes_since_report" : _changes_by_others( db_session, persona, project, sharer_projects, sid, as_of ),
        "timeline"             : _timeline( db_session, sid, report, spawned or now - LOOK_BACK, now ),
    }


def build_fleet_map( db_session, fleet_sessions, reports, now, bridge_fn=None ):
    """
    Build the whole map, one card per fleet-state seat.

    Requires:
        - db_session is an open SQLAlchemy session; nothing is written
        - fleet_sessions is the fleet state's session rows; their session_id is the stable id
        - reports is the read route's `reports` list
        - now is an aware datetime
        - bridge_fn( stable_session_id ) returns the seat's bridge dict or None; the default reads
          every bridge file once, newest first, with no pid check a container cannot make

    Ensures:
        - returns { snapshot_age, as_of, refresh, seats }, seats in the fleet state's order
        - snapshot_age and as_of come from the newest report, and are None with no report
        - manager_session_id is the listed seat that the bridge's spawned_by names, else None
        - waits on the operator are placed on cards as `_attribute_waits` says
        - refresh and each seat's refresh fields are idle; the refresh route overwrites them
    """
    if bridge_fn is None:
        index     = sorted( build_live_bridge_index(), key=lambda entry: _mtime_or_zero( entry[ 0 ] ), reverse=True )
        bridge_fn = lambda sid: _default_bridge( index, sid )
    bridges   = { s[ "session_id" ]: bridge_fn( s[ "session_id" ] ) or { } for s in fleet_sessions }

    known_as = { }
    for sid, bridge in bridges.items():
        for alias in [ sid, bridge.get( "session_id" ), *( bridge.get( "session_ids" ) or [ ] ) ]:
            if alias: known_as[ alias ] = sid

    by_seat = { r[ "stable_session_id" ]: r for r in reports }
    named   = [ ]
    sharers = { }
    for s in fleet_sessions:
        stored  = by_seat.get( s[ "session_id" ] )
        persona = canonical_persona_key( s.get( "persona" ) or ( stored or { } ).get( "persona" ) )
        project = s.get( "project" ) or ( stored or { } ).get( "project" )
        named.append( ( s, stored, persona, project ) )
        sharers.setdefault( persona, [ ] ).append( project )

    seats = [
        _seat_card( db_session, s, stored, persona, project, sharers[ persona ], bridges[ s[ "session_id" ] ],
                    known_as.get( bridges[ s[ "session_id" ] ].get( "spawned_by" ) ), now )
        for s, stored, persona, project in named
    ]

    _attribute_waits( seats )

    newest = max( ( aware_moment( r[ "as_of" ] ) for r in reports ), default=None )
    return {
        "snapshot_age" : None if newest is None else f"{_since( newest, now )} ago",
        "as_of"        : None if newest is None else newest.isoformat(),
        "refresh"      : { "in_progress": False, "asked": 0, "answered": 0, "cooldown_remaining_s": 0 },
        "seats"        : seats,
    }
