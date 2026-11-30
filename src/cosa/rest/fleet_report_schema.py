"""
The fixed answer form a seat fills in to report on itself, for the fleet map.

A seat writes the report only. Its identity travels beside it, filled by the MCP tool from
the session bridge, and the server stamps the time. Row ids are the full 36 characters,
because a short id will not join to the task store.
"""

from datetime import datetime
from typing import Annotated, List, Literal, Optional

from pydantic import AfterValidator, BaseModel, ConfigDict, Field, model_validator

from cosa.rest.task_store_owed import is_canonical_uuid
from cosa.rest.task_store_rules import VALID_BLOCKED_BY_KINDS


HEADLINE_MAX_WORDS = 15
HEADLINE_MAX_CHARS = 200
SUMMARY_MAX_CHARS  = 300
MAX_RECENT_ENTRIES = 3
MAX_WAIT_ENTRIES   = 5
MAX_ESTIMATE_MIN   = 10080
WORK_STATES        = ( "working", "waiting_on_user", "waiting_on_peer", "blocked_on_task", "idle" )


def _require_full_row_id( value: str ) -> str:
    """
    Accept only a full 36 character row id.

    Raises:
        - ValueError for a short, compact or non-UUID string
    """
    if not is_canonical_uuid( value ):
        raise ValueError( f"row id must be the full 36 characters, got {value!r}" )
    return value


def _require_aware_stamp( value: str ) -> str:
    """
    Accept only an ISO-8601 time that names its zone, and keep the text as sent.

    Raises:
        - ValueError for text that does not parse, or that names no zone
    """
    try:
        zone = datetime.fromisoformat( value.replace( "Z", "+00:00" ) ).tzinfo
    except ValueError:
        zone = None
    if zone is None:
        raise ValueError( f"time must be ISO-8601 with a zone, got {value!r}" )
    return value


RowId   = Annotated[ str, AfterValidator( _require_full_row_id ) ]
Summary = Annotated[ str, Field( min_length=1, max_length=SUMMARY_MAX_CHARS ) ]
Stamp   = Annotated[ str, Field( max_length=40 ), AfterValidator( _require_aware_stamp ) ]


class _Strict( BaseModel ):
    """Base for every part of the form: an unknown field is a refusal, never dropped."""

    model_config = ConfigDict( extra="forbid", str_strip_whitespace=True )


class NowWork( _Strict ):
    summary                : Summary
    row                    : Optional[ RowId ] = None
    started                : Optional[ Stamp ] = None
    estimate_remaining_min : Optional[ int ]   = Field( default=None, ge=0, le=MAX_ESTIMATE_MIN )
    confidence             : Optional[ Literal[ "low", "medium", "high" ] ] = None


class FinishedWork( _Strict ):
    summary  : Summary
    row      : Optional[ RowId ] = None
    finished : Optional[ Stamp ] = None


class NextWork( _Strict ):
    summary : Summary
    row     : Optional[ RowId ] = None


class BlockedOn( _Strict ):
    """One thing the seat waits on, in the task store's own blocked_by kinds."""

    kind : str
    id   : Summary
    why  : Optional[ Summary ] = None

    @model_validator( mode="after" )
    def _check_kind_and_id( self ):
        """
        Check the kind, and the id of an item blocker.

        Ensures:
            - kind is one of the store's blocked_by kinds
            - an item blocker carries a full row id
        """
        if self.kind not in VALID_BLOCKED_BY_KINDS:
            raise ValueError( f"kind must be one of {VALID_BLOCKED_BY_KINDS}, got {self.kind!r}" )
        if self.kind == "item": _require_full_row_id( self.id )
        return self


class DependsOn( _Strict ):
    row : RowId
    why : Summary


class SeatReportForm( _Strict ):
    """
    The answer form.

    Requires:
        - headline is one sentence of at most HEADLINE_MAX_WORDS words
        - work_state is one of WORK_STATES

    Ensures:
        - an unknown field, an unknown work_state, a short row id, a long headline or an
          over-long list raises pydantic.ValidationError
    """

    headline      : str = Field( min_length=1, max_length=HEADLINE_MAX_CHARS )
    work_state    : Literal[ WORK_STATES ]
    now           : Optional[ NowWork ]  = None
    just_finished : List[ FinishedWork ] = Field( default_factory=list, max_length=MAX_RECENT_ENTRIES )
    up_next       : List[ NextWork ]     = Field( default_factory=list, max_length=MAX_RECENT_ENTRIES )
    blocked_on    : List[ BlockedOn ]    = Field( default_factory=list, max_length=MAX_WAIT_ENTRIES )
    depends_on    : List[ DependsOn ]    = Field( default_factory=list, max_length=MAX_WAIT_ENTRIES )

    @model_validator( mode="after" )
    def _cap_headline_words( self ):
        """
        Count the headline's words.

        Ensures:
            - a headline over HEADLINE_MAX_WORDS words is refused with the count
        """
        words = len( self.headline.split() )
        if words > HEADLINE_MAX_WORDS:
            raise ValueError( f"headline has {words} words; the limit is {HEADLINE_MAX_WORDS}" )
        return self


class SeatReportPublish( _Strict ):
    """The publish body: who the seat is, as its MCP server read it, and the report."""

    session_id        : str = Field( min_length=8, max_length=64 )
    stable_session_id : str = Field( min_length=8, max_length=64 )
    persona           : str = Field( min_length=1, max_length=64 )
    project           : str = Field( min_length=1, max_length=64 )
    report            : SeatReportForm
