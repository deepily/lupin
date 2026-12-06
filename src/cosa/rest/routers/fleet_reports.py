"""
Fleet map: seat self-reports, the joined map and its refresh.

    POST /api/fleet/reports   a seat's MCP server stores that seat's latest report.
    GET  /api/fleet/reports   every latest report, or one seat's (?session_id=).
    GET  /api/fleet/map       the joined cards the overlay draws.
    POST /api/fleet/refresh   ask the seats whose report is old, and return the map at once.

All take an `X-API-Key` or a Bearer JWT, like `/api/arbiter/fleet-state`.

The identity check compares the persona with the fleet state's row for the stable session id.
It catches mistakes, not spoofing: anyone holding the key can read both values from the fleet
state. A seat the fleet state does not list yet, or an unreachable arbiter, is stored with
`identity_verified` false and checked again on every read.

Nothing here may run on the event loop. The two handlers are plain `def`, so FastAPI runs them
in a worker thread. The fleet-state pull makes a synchronous HTTP call inside a coroutine, so it
runs on its own loop in a worker thread too.
"""

import asyncio
import threading
from datetime import datetime, timezone
from typing import Annotated, Dict, Optional

from fastapi import APIRouter, Depends, HTTPException

from cosa.rest.db.database import get_db
from cosa.rest.db.repositories.seat_report_repository import SeatReportRepository
from cosa.rest.fleet_refresh import FleetRefresher
from cosa.rest.fleet_report_schema import SeatReportPublish
from cosa.rest.middleware.api_key_auth import require_api_key_or_jwt
from cosa.rest.routers import arbiter as arbiter_router
from cosa.rest.routers.cc_transcript import _sessions_of
from cosa.utils.iso_timestamp import aware_moment
from lupin_cli.claude_code.hooks.lib.session_bridge import canonical_persona_key, find_session_by_id


router = APIRouter( prefix="/api/fleet", tags=[ "fleet" ] )

FLEET_REPORT_EVENT = "fleet_report_update"
ASKER_SESSION_ID   = "fleet-map"
ASKER_PERSONA      = "fleet map"

_refresher      = None
_refresher_lock = threading.Lock()


async def get_fleet_sessions(
    authenticated_user_id: Annotated[ str, Depends( require_api_key_or_jwt ) ]
) -> Dict[ str, Optional[ str ] ]:
    """
    Map each session the fleet state lists to its persona.

    Ensures:
        - returns { session_id: persona or None }; the fleet state's session id is the stable one
        - returns {} when the arbiter is unreachable or has not published yet
        - the pull runs off the server's event loop, so a hung arbiter delays only this request
    """
    composite = await asyncio.to_thread(
        lambda: asyncio.run( arbiter_router.get_fleet_state( authenticated_user_id=authenticated_user_id ) ) )
    return { row[ "session_id" ]: row.get( "persona" ) for row in _sessions_of( composite ) }


def _persona_check( fleet: Dict, stable_session_id: str, persona: str ) -> Optional[ bool ]:
    """
    Compare a persona with the fleet state's persona for the same stable id.

    Ensures:
        - None when the fleet state cannot say: no such session, or no persona on its row
        - otherwise True when the two names match, ignoring case, accents and punctuation
    """
    listed = canonical_persona_key( fleet.get( stable_session_id ) )
    if not listed: return None
    return listed == canonical_persona_key( persona )


def _serialize( row, fleet: Dict ) -> Dict:
    """
    One stored report as the read response carries it.

    Ensures:
        - as_of is ISO-8601 with an offset, UTC when the database returned a naive time
        - identity_verified is today's check when the fleet state can say, else the stored value
    """
    checked = _persona_check( fleet, row.stable_session_id, row.persona )
    return {
        "session_id"        : row.session_id,
        "stable_session_id" : row.stable_session_id,
        "persona"           : row.persona,
        "project"           : row.project,
        "as_of"             : aware_moment( row.as_of ).isoformat(),
        "identity_verified" : row.identity_verified if checked is None else checked,
        "report"            : row.report,
    }


def get_map_builder():
    """
    Return the join that turns fleet sessions and reports into the map.

    Ensures:
        - imports on first use, so the report routes do not load the join
    """
    from cosa.rest.fleet_map_join import build_fleet_map
    return build_fleet_map


def _fleet_session_rows():
    """
    The fleet state's session rows, whole.

    Requires:
        - the caller is not on the server's event loop

    Ensures:
        - returns [] when the arbiter is unreachable or has not published yet
    """
    composite = asyncio.run( arbiter_router.get_fleet_state( authenticated_user_id=ASKER_SESSION_ID ) )
    return _sessions_of( composite )


def _build_map( build_fn, refresher, sessions ):
    """
    Join the sessions and stored reports, then lay the refresh state over the cards.

    Ensures:
        - returns the join's result, with `refresh` and each seat's refresh_state and refresh_text replaced
    """
    fleet = { row[ "session_id" ]: row.get( "persona" ) for row in sessions }
    with get_db() as session:
        reports = [ _serialize( row, fleet ) for row in SeatReportRepository( session ).list_reports() ]
        result  = build_fn( session, sessions, reports, datetime.now( timezone.utc ) )
    for seat in result[ "seats" ]:
        seat[ "refresh_state" ], seat[ "refresh_text" ] = refresher.state_of( seat[ "session_id" ] )
    result[ "refresh" ] = refresher.block()
    return result


def _send_ask( session_id: str, persona: str, text: str ) -> bool:
    """
    Send one refresh request to a seat as a direct message.

    The seat's listener is signed in as the account its bridge names. The message is therefore
    sent under that account, whoever pressed refresh.

    Requires:
        - the caller is not on the server's event loop

    Ensures:
        - returns False when the seat has no bridge or account, or the send is refused
        - returns True once the message is stored and queued, which is not proof it was read
    """
    from cosa.rest.routers import dm
    from cosa.rest.routers.notifications import get_notification_queue

    bridge  = find_session_by_id( session_id, check_pid=False )
    account = bridge.get( "user_id" ) if bridge else None
    if not account: return False
    body = dm.DmSendRequest( sender_session_id=ASKER_SESSION_ID, sender_persona=ASKER_PERSONA,
                             sender_project="lupin", recipient_session_id=session_id, body=text )
    try:
        asyncio.run( dm._run_dm_send( body, account, get_notification_queue() ) )
    except HTTPException as refusal:
        print( f"[FLEET-MAP] ask to {persona} refused: {refusal.status_code} {refusal.detail}", flush=True )
        return False
    return True


def _emit_card( session_id: str ) -> None:
    """
    Push one seat's card, and every manager's, to every connected browser.

    A worker's wait is listed on a manager's card, so a report can change that card too.

    Requires:
        - the caller is not on the server's event loop

    Ensures:
        - emits FLEET_REPORT_EVENT with { seat, refresh } for the seat and for each card marked
          `manager_figure`, when the map holds the seat, else nothing
    """
    from cosa.rest.routers.notifications import get_websocket_manager

    result = _build_map( get_map_builder(), get_refresher(), _fleet_session_rows() )
    if not any( seat[ "session_id" ] == session_id for seat in result[ "seats" ] ):
        return
    for seat in result[ "seats" ]:
        if seat[ "session_id" ] == session_id or seat.get( "manager_figure" ) is True:
            get_websocket_manager().emit( FLEET_REPORT_EVENT, { "seat": seat, "refresh": result[ "refresh" ] } )


def get_refresher() -> FleetRefresher:
    """
    The server's one refresher, built from the configuration on first use.

    Ensures:
        - every request gets the same object, so the cooldown and the asks are shared
    """
    global _refresher
    with _refresher_lock:
        if _refresher is None:
            from cosa.rest.dependencies.config import get_config_manager
            config_mgr = get_config_manager()
            _refresher = FleetRefresher(
                send_fn               = _send_ask,
                clock_fn              = lambda: datetime.now( timezone.utc ),
                emit_fn               = _emit_card,
                stale_seconds         = config_mgr.get( "fleet map report stale seconds", default=600, return_type="int" ),
                cooldown_seconds      = config_mgr.get( "fleet map refresh cooldown seconds", default=180, return_type="int" ),
                reply_timeout_seconds = config_mgr.get( "fleet map refresh reply timeout seconds", default=90, return_type="int" ),
            )
        return _refresher


def _expire_later( refresher: FleetRefresher ) -> None:
    """Mark the silent seats once the reply limit has passed, without a request to prompt it."""
    timer = threading.Timer( refresher.reply_timeout_seconds + 1, refresher.expire )
    timer.daemon = True
    timer.start()


@router.get(
    "/map",
    summary     = "The joined fleet map",
    description = "One card per fleet session: records, the seat's own report, mismatch flags and refresh state."
)
def read_map(
    authenticated_user_id : Annotated[ str, Depends( require_api_key_or_jwt ) ],
    refresher             : Annotated[ FleetRefresher, Depends( get_refresher ) ],
    build_fn              = Depends( get_map_builder )
):
    """
    Serve the map as it stands.

    Ensures:
        - overdue asks are marked first, so a lost timer cannot leave a seat asking
    """
    refresher.expire()
    return _build_map( build_fn, refresher, _fleet_session_rows() )


@router.post(
    "/refresh",
    summary     = "Ask the seats whose report is old",
    description = "Returns the map at once with the asked seats marked. Inside the cooldown it answers 200, sends nothing and says how long is left."
)
def refresh_map(
    authenticated_user_id : Annotated[ str, Depends( require_api_key_or_jwt ) ],
    refresher             : Annotated[ FleetRefresher, Depends( get_refresher ) ],
    build_fn              = Depends( get_map_builder )
):
    """
    Start a refresh.

    Ensures:
        - a seat is asked only when its bridge says it has the report tool and its report is old or missing
        - answers arrive later on the websocket; a seat silent past the reply limit is marked no_reply
        - returns the map's own shape
    """
    refresher.expire()
    sessions = _fleet_session_rows()
    with get_db() as session:
        stamps = { r.stable_session_id: aware_moment( r.as_of ).isoformat()
                   for r in SeatReportRepository( session ).list_reports() }
    seats = [ ]
    for row in sessions:
        bridge = find_session_by_id( row[ "session_id" ], check_pid=False ) or { }
        seats.append( {
            "session_id"   : row[ "session_id" ],
            "persona"      : row.get( "persona" ),
            "project"      : row.get( "project" ),
            "report_as_of" : stamps.get( row[ "session_id" ] ),
            "has_tool"     : bridge.get( "fleet_report_tool" ) is True,
        } )
    if refresher.start( seats )[ "in_progress" ]: _expire_later( refresher )
    return _build_map( build_fn, refresher, sessions )


@router.post(
    "/reports",
    summary     = "Publish this seat's latest report",
    description = "Replaces the seat's previous report. 409 when the fleet state names another persona for the stable session id."
)
def publish_report(
    payload   : SeatReportPublish,
    fleet     : Annotated[ Dict, Depends( get_fleet_sessions ) ],
    refresher : Annotated[ FleetRefresher, Depends( get_refresher ) ]
):
    """
    Store one seat's report.

    Requires:
        - payload validates against SeatReportPublish (422 otherwise)

    Ensures:
        - 409 with detail.reason "persona_mismatch", storing nothing, when the fleet state
          lists the stable session id under another persona
        - otherwise the row for the stable session id is replaced, stamped with the server's time
        - returns the stored record in the read response's shape
    """
    checked = _persona_check( fleet, payload.stable_session_id, payload.persona )
    if checked is False:
        raise HTTPException( status_code=409, detail={
            "reason"  : "persona_mismatch",
            "message" : f"The fleet state lists session {payload.stable_session_id} as "
                        f"{fleet[ payload.stable_session_id ]!r}, not {payload.persona!r}. Nothing was stored."
        } )

    with get_db() as session:
        row = SeatReportRepository( session ).save_latest(
            stable_session_id = payload.stable_session_id,
            session_id        = payload.session_id,
            persona           = payload.persona,
            project           = payload.project,
            report            = payload.report.model_dump( mode="json" ),
            identity_verified = checked is True,
            as_of             = datetime.now( timezone.utc ),
        )
        stored = _serialize( row, fleet )

    # After the commit, so the pushed card is built from the new report.
    refresher.answered( payload.stable_session_id )
    return stored


@router.get(
    "/reports",
    summary     = "Read the latest seat reports",
    description = "Every seat's latest report, or with ?session_id= the one whose stable or publish-time session id matches."
)
def read_reports(
    fleet      : Annotated[ Dict, Depends( get_fleet_sessions ) ],
    session_id : Optional[ str ] = None
):
    """
    List stored reports.

    Ensures:
        - returns { count, reports }; a seat that never published is simply absent
    """
    with get_db() as session:
        reports = [ _serialize( row, fleet ) for row in SeatReportRepository( session ).list_reports( session_id ) ]
    return { "count": len( reports ), "reports": reports }
