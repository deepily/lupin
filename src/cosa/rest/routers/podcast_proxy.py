"""
The podcast-proxy router: the doc viewer's two old URLs, kept for the phone app.

The doc viewer's doors live in `cosa.rest.routers.approved_jobs`, at `/api/approved-jobs/from-viewer`
and `/from-viewer/check`. That module also registers both functions onto this router. They are left
out of the schema, and `/api/podcast-proxy/from-viewer` and `/from-viewer/check` answer until the phone
app moves. A seat asks for a job through the approved-job door's ask.
"""

from fastapi import APIRouter, HTTPException

from cosa.rest import podcast_proxy as proxy

router = APIRouter( prefix="/api/podcast-proxy", tags=[ "podcast-proxy" ] )


def _refuse( status, code, message ):
    """An HTTP error whose detail is { code, message }, so a client can tell the refusals apart."""
    return HTTPException( status_code=status, detail=proxy.refusal_detail( code, message ) )
