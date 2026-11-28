"""
E2E UI test for the prediction-hint thumbs up/down vote flow.

It renders a hinted notification's vote controls with the frontend's own render
function, `buildPredictionHintSection`, which also stashes the vote context.
It then clicks the thumbs in a browser and checks that the server answers the POST with 200.

It covers two bugs:
  - a 404: the button had no capture endpoint and the wrong inline onclick global
  - a 422: the client sent an empty question, which the endpoint now accepts

The render is driven directly, so the test does not wait on a notification that blocks for a response.
The path under test is render, button wiring, votePrediction, the vote endpoint and the CBR write.

Venue: :8000 (writes a CBR case via the real endpoint).
"""

from .conftest import BASE_URL


# Renders the real vote controls for a fabricated hinted notification and appends them
# to the page. buildPredictionHintSection() ALSO stashes the vote context that
# votePrediction() reads, so the subsequent click POSTs a complete body.
_RENDER_HINT_JS = """( args ) => {
    const ui = window.notificationsUI;
    if ( !ui || typeof ui.buildPredictionHintSection !== 'function' ) return 'no-ui';
    const notif = {
        id              : args.id,
        message         : args.message,
        response_type   : 'yes_no',
        prediction_hint : { state: 'ready', retrieval_metric: 'dot', predicted_value: 'yes', confidence: 0.9,
                            strategy: 'cbr_majority_vote', category: 'deploy',
                            vote_min_confidence_threshold: 0.5 },
    };
    const html = ui.buildPredictionHintSection( notif );
    const host = document.createElement( 'div' );
    host.setAttribute( 'data-testid', 'e2e-hint-host' );
    host.innerHTML = html;
    document.body.appendChild( host );
    // The forecast sits in a fold that starts closed; open it the way a reader does.
    host.querySelector( 'summary' ).click();
    return 'ok';
}"""


class TestPredictionHintVoteE2E:
    """End-to-end: real hint render → vote button → click → recorded by the server."""

    def test_thumbs_up_records_approved( self, logged_in_page ):
        """Clicking 👍🏼 POSTs to the vote endpoint and gets 200 / ratification_state=approved."""
        page = logged_in_page
        page.goto( f"{BASE_URL}/app/notifications?classic=1" )
        page.wait_for_load_state( "networkidle" )

        rendered = page.evaluate( _RENDER_HINT_JS, { "id": "e2e-hint-up", "message": "E2E: ship the release?" } )
        assert rendered == "ok", f"hint render failed: {rendered}"

        up = page.get_by_test_id( "prediction-vote-up" )
        up.wait_for( state="visible", timeout=10000 )
        assert "👍" in ( up.inner_text() or "" )                      # thumbs-up glyph present

        with page.expect_response(
            lambda r: "/api/notify/prediction-vote/" in r.url and r.request.method == "POST"
        ) as resp_info:
            up.click()
        resp = resp_info.value
        assert resp.status == 200, f"vote POST returned {resp.status}"
        body = resp.json()
        assert body[ "status" ] == "success"
        assert body[ "vote" ] == "up" and body[ "ratification_state" ] == "approved"

        page.wait_for_timeout( 400 )
        container = page.get_by_test_id( "prediction-hint-vote" )
        assert "voted" in ( container.get_attribute( "class" ) or "" )

    def test_thumbs_down_records_rejected_no_console_error( self, logged_in_page ):
        """Clicking 👎🏼 records 'rejected' and logs no 404 or 422 console error."""
        page   = logged_in_page
        errors = []
        page.on( "console", lambda m: errors.append( m.text ) if m.type == "error" else None )
        # The rendered card also reports itself "seen". This card has no forecast row and its id is not a UUID,
        # so the server would refuse that report. The test is about the vote, so the report is answered here.
        page.route( "**/api/notify/prediction-seen/**", lambda route: route.fulfill( status=200, content_type="application/json", body="{}" ) )

        page.goto( f"{BASE_URL}/app/notifications?classic=1" )
        page.wait_for_load_state( "networkidle" )
        rendered = page.evaluate( _RENDER_HINT_JS, { "id": "e2e-hint-down", "message": "E2E: ship the release?" } )
        assert rendered == "ok", f"hint render failed: {rendered}"

        down = page.get_by_test_id( "prediction-vote-down" )
        down.wait_for( state="visible", timeout=10000 )
        with page.expect_response(
            lambda r: "/api/notify/prediction-vote/" in r.url and r.request.method == "POST"
        ) as resp_info:
            down.click()
        resp = resp_info.value
        assert resp.status == 200, f"vote POST returned {resp.status}"
        assert resp.json()[ "ratification_state" ] == "rejected"

        page.wait_for_timeout( 400 )
        offending = [ e for e in errors if "PRED-VOTE" in e or "404" in e or "422" in e ]
        assert not offending, f"vote produced console errors: {offending}"
