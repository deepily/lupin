"""The fleet map answer form: what it accepts and every refusal."""

import pytest
from pydantic import ValidationError

from cosa.rest.fleet_report_schema import SeatReportForm, SeatReportPublish, WORK_STATES


ROW = "bd76f879-52f2-4cfa-9403-3f6db44a0c7e"


def _form( **extra ):
    return SeatReportForm( **{ "headline": "Writing the tests.", "work_state": "working", **extra } )


def test_a_full_form_round_trips_unchanged():
    sent = {
        "headline"      : "Writing the tests.",
        "work_state"    : "waiting_on_peer",
        "now"           : { "summary": "tests", "row": ROW, "started": "2026-11-29T23:00:00+00:00",
                            "estimate_remaining_min": 40, "confidence": "medium" },
        "just_finished" : [ { "summary": "schema", "row": None, "finished": "2026-11-29T22:00:00+00:00" } ],
        "up_next"       : [ { "summary": "ready file", "row": ROW } ],
        "blocked_on"    : [ { "kind": "persona", "id": "arnold", "why": "hook" },
                            { "kind": "item", "id": ROW, "why": None },
                            { "kind": "user", "id": "rick", "why": "a go" } ],
        "depends_on"    : [ { "row": ROW, "why": "route" } ],
    }
    assert SeatReportForm( **sent ).model_dump( mode="json" ) == sent


@pytest.mark.parametrize( "state", WORK_STATES )
def test_every_work_state_is_accepted( state ):
    assert _form( work_state=state ).work_state == state


@pytest.mark.parametrize( "bad", [
    { "work_state": "thinking" },
    { "headline": "" },
    { "headline": "   " },
    { "headline": "w " * 16 },
    { "headline": "x" * 201 },
    { "persona": "tiberius" },
    { "now": { "row": ROW } },
    { "now": { "summary": "s", "row": "bd76f879" } },
    { "now": { "summary": "s", "row": ROW.replace( "-", "" ) } },
    { "now": { "summary": "s", "confidence": "sure" } },
    { "now": { "summary": "s", "estimate_remaining_min": -1 } },
    { "now": { "summary": "s", "owner": "me" } },
    { "just_finished": [ { "summary": "s" } ] * 4 },
    { "up_next": [ { "summary": "s" } ] * 4 },
    { "blocked_on": [ { "kind": "user", "id": "rick" } ] * 6 },
    { "depends_on": [ { "row": ROW, "why": "w" } ] * 6 },
    { "blocked_on": [ { "kind": "row", "id": ROW } ] },
    { "blocked_on": [ { "kind": "item", "id": "bd76f879" } ] },
    { "depends_on": [ { "row": "bd76f879", "why": "w" } ] },
    { "depends_on": [ { "row": ROW } ] },
    { "now": { "summary": "s", "started": "yesterday-ish" } },
    { "now": { "summary": "s", "started": "2026-11-29T23:00:00" } },
    { "just_finished": [ { "summary": "s", "finished": "soon" } ] },
    { "now": { "summary": "s", "estimate_remaining_min": 10081 } },
] )
def test_each_bad_form_is_refused( bad ):
    with pytest.raises( ValidationError ):
        _form( **bad )


def test_the_limits_themselves_are_accepted():
    form = _form(
        headline      = "w " * 15,
        just_finished = [ { "summary": "s" } ] * 3,
        up_next       = [ { "summary": "s" } ] * 3,
        blocked_on    = [ { "kind": "user", "id": "rick" } ] * 5,
        depends_on    = [ { "row": ROW, "why": "w" } ] * 5,
    )
    assert len( form.headline.split() ) == 15 and len( form.blocked_on ) == 5


def test_a_zulu_time_and_the_largest_estimate_are_kept_as_sent():
    form = _form( now={ "summary": "s", "started": "2026-11-29T23:00:00Z", "estimate_remaining_min": 10080 } )
    assert ( form.now.started, form.now.estimate_remaining_min ) == ( "2026-11-29T23:00:00Z", 10080 )


def test_the_publish_body_needs_every_identity_value():
    whole = { "session_id": "abcdefgh-2", "stable_session_id": "abcdefgh-1", "persona": "john",
              "project": "lupin", "report": { "headline": "h", "work_state": "idle" } }
    assert SeatReportPublish( **whole ).persona == "john"
    for key in whole:
        with pytest.raises( ValidationError ):
            SeatReportPublish( **{ k: v for k, v in whole.items() if k != key } )
