"""
Fleet map self-reports: publish and read.

    POST /api/fleet/reports   a seat's MCP server stores that seat's latest report
    GET  /api/fleet/reports   every latest report, or one seat's (?session_id=)

Both take an `X-API-Key` or a Bearer JWT, like `/api/arbiter/fleet-state`.

The identity check compares the persona with the fleet state's row for the stable session id.
It catches mistakes, not spoofing: anyone holding the key can read both values from the fleet
state. A seat the fleet state does not list yet, or an unreachable arbiter, is stored with
`identity_verified` false and checked again on every read.

Nothing here may run on the event loop. The two handlers are plain `def`, so FastAPI runs them
in a worker thread. The fleet-state pull makes a synchronous HTTP call inside a coroutine, so it
runs on its own loop in a worker thread too.
"""

import asyncio
from datetime import datetime, timezone
from typing import Annotated, Dict, Optional

from fastapi import APIRouter, Depends, HTTPException

from cosa.rest.db.database import get_db
from cosa.rest.db.repositories.seat_report_repository import SeatReportRepository
from cosa.rest.fleet_report_schema import SeatReportPublish
from cosa.rest.middleware.api_key_auth import require_api_key_or_jwt
from cosa.rest.routers import arbiter as arbiter_router
from cosa.utils.iso_timestamp import aware_moment
from lupin_cli.claude_code.hooks.lib.session_bridge import canonical_persona_key


router = APIRouter( prefix="/api/fleet", tags=[ "fleet" ] )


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
    section   = composite.get( "fleet_arbiter" ) or { }
    return { row[ "session_id" ]: row.get( "persona" ) for row in section.get( "sessions" ) or [ ] }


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


@router.post(
    "/reports",
    summary     = "Publish this seat's latest report",
    description = "Replaces the seat's previous report. 409 when the fleet state names another persona for the stable session id."
)
def publish_report(
    payload : SeatReportPublish,
    fleet   : Annotated[ Dict, Depends( get_fleet_sessions ) ]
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
        return _serialize( row, fleet )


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
