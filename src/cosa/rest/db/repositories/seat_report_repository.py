"""
Store and read the latest self-report of each seat.

One row per stable session id. The caller commits.
"""

from datetime import datetime
from typing import List, Optional

from sqlalchemy import or_
from sqlalchemy.orm import Session

from cosa.rest.db.repositories.base import BaseRepository
from cosa.rest.postgres_models import SeatReport


class SeatReportRepository( BaseRepository[ SeatReport ] ):
    """Replace and list seat reports."""

    def __init__( self, session: Session ):
        """
        Bind the repository to SeatReport rows and the given session.

        Ensures:
            - nothing is read or written; the session stays the caller's to commit
        """
        super().__init__( SeatReport, session )

    def save_latest( self, stable_session_id: str, session_id: str, persona: str, project: str,
                     report: dict, identity_verified: bool, as_of: datetime ) -> SeatReport:
        """
        Write this seat's report over whatever it published before.

        Requires:
            - stable_session_id is the key; report is the validated form as a dict

        Ensures:
            - exactly one row exists for stable_session_id, holding the new values
            - the row is flushed and returned
        """
        row = self.session.merge( SeatReport(
            stable_session_id = stable_session_id,
            session_id        = session_id,
            persona           = persona,
            project           = project,
            report            = report,
            identity_verified = identity_verified,
            as_of             = as_of,
        ) )
        self.session.flush()
        return row

    def list_reports( self, session_id: Optional[ str ] = None ) -> List[ SeatReport ]:
        """
        Return the stored reports, ordered by persona.

        Ensures:
            - with session_id None, every row
            - otherwise the rows whose stable_session_id or session_id equals it
        """
        query = self.session.query( SeatReport )
        if session_id is not None:
            query = query.filter( or_( SeatReport.stable_session_id == session_id,
                                       SeatReport.session_id == session_id ) )
        return query.order_by( SeatReport.persona, SeatReport.stable_session_id ).all()
