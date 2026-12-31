"""
E2E UI: the multiplexer shows the open abstract below an action-required card.

In horizontal layout the card moves into a slot at the top
of the reading pane. The abstract that was showing stays in the pane body below it. Opening another abstract while the
card shows loads it below the card. When the card is answered, the slot empties and the
abstract takes the whole pane again. Vertical layout is unchanged.

A card too tall for the pane keeps its answer controls in view, and the bar under it changes the split.

Drives the real ReadingPaneStore and renderer through the boot test hook. The answer goes
through the real ActionRequiredStore, with the answer door stubbed as in the sibling drain test.

Venue: :8000 (scheduled monopolize-mode via /api/v2/submit), half `e2e_b`.
"""

import pytest

from .tall_action_card import (
    LONG_CARDS, TALL_QUESTIONS, assert_bar_changes_split, assert_card_overflows,
    assert_card_shown_in_full, assert_control_in_view, assert_controls_usable,
    assert_controls_usable_at_top_limit, long_card,
)
from .test_multiplexer_action_required_in_pane import _click_layout_toggle, _emit_action_required, _open_multiplexer

ABSTRACT_ONE = "E2E-MUX-ABOVE-ONE first abstract"
ABSTRACT_TWO = "E2E-MUX-ABOVE-TWO second abstract"


def _open_abstract( page, text, title ):
    page.evaluate(
        "( a ) => window.__multiplexerTestHook.stores.readingPane.open( 'abstract', a.text, a.title )",
        { "text": text, "title": title },
    )
    page.wait_for_timeout( 100 )


def _layout( page ):
    """
    Read where the card and the pane body sit, and what each shows.

    Ensures:
        - returns visibility, boxes and text for the slot, the card and the body
    """
    return page.evaluate(
        """() => {
            const box  = ( el ) => {
                if ( !el ) return null;
                const r = el.getBoundingClientRect();
                return { top: r.top, bottom: r.bottom, height: r.height, width: r.width };
            };
            const slot    = document.getElementById( 'content-pane-action-slot' );
            const body    = document.getElementById( 'content-pane-body' );
            const section = document.getElementById( 'action-required-section' );
            const pane    = document.getElementById( 'content-pane' );
            return {
                cardInSlot : !!( slot && section && section.parentNode === slot ),
                slotHidden : slot ? slot.hidden : null,
                bodyHidden : body ? body.hidden : null,
                paneHidden : pane ? pane.hidden : null,
                slotBox    : box( slot ),
                bodyBox    : box( body ),
                paneBox    : box( pane ),
                bodyText   : body ? body.textContent : "",
                titleText  : document.getElementById( 'content-pane-title' ).textContent,
                cardText   : section ? section.textContent : "",
            };
        }"""
    )


def _emit_card( page, card ):
    page.evaluate(
        "( n ) => window.__multiplexerTestHook.eventBus.emit( { type: 'notification_queue_update', payload: { notification: n } } )",
        card,
    )


class TestMultiplexerActionRequiredAboveContentPane:

    def test_horizontal_card_on_top_and_abstract_below_both_visible( self, logged_in_page ):
        page = logged_in_page
        _open_multiplexer( page )
        _click_layout_toggle( page )                       # → horizontal
        _open_abstract( page, ABSTRACT_ONE, "First" )
        _emit_action_required( page, "mux-ar-above-1" )

        info = _layout( page )
        assert info[ "cardInSlot" ] is True, "the card must sit in the slot at the top of the pane"
        assert info[ "slotHidden" ] is False and info[ "bodyHidden" ] is False
        assert ABSTRACT_ONE in info[ "bodyText" ], "the abstract must stay in the body below the card"
        assert info[ "titleText" ] == "Action Required · First"
        assert "Deploy to prod?" in info[ "cardText" ]
        assert info[ "slotBox" ][ "height" ] > 0 and info[ "bodyBox" ][ "height" ] > 0, "both must have a visible height"
        assert info[ "slotBox" ][ "bottom" ] <= info[ "bodyBox" ][ "top" ] + 1, "the card must render above the abstract"
        assert info[ "bodyBox" ][ "bottom" ] <= info[ "paneBox" ][ "bottom" ] + 1, "the abstract must stay inside the pane"

        # Another abstract opens below the card; the card stays.
        _open_abstract( page, ABSTRACT_TWO, "Second" )
        info = _layout( page )
        assert ABSTRACT_TWO in info[ "bodyText" ]
        assert info[ "titleText" ] == "Action Required · Second"
        assert info[ "cardInSlot" ] is True, "opening another abstract must not dismiss the card"

        # Answer the card. The notification is synthetic, so the answer door is stubbed with a 200.
        page.route(
            "**/api/notify/response",
            lambda route: route.fulfill( status=200, content_type="application/json", body='{"status": "success"}' ),
        )
        page.evaluate(
            "() => window.__multiplexerTestHook.stores.actionRequired.respondAndAwait( 'mux-ar-above-1', 'yes' )"
        )
        page.wait_for_function(
            "() => !window.__multiplexerTestHook.stores.readingPane.isActionRequiredInPane()", timeout=5000,
        )
        info = _layout( page )
        assert info[ "slotHidden" ] is True and info[ "cardInSlot" ] is False
        assert info[ "paneHidden" ] is False, "the pane stays open with the abstract"
        assert info[ "titleText" ] == "Second"
        assert ABSTRACT_TWO in info[ "bodyText" ]

    def test_tall_card_is_shown_in_full( self, logged_in_page ):
        page = logged_in_page
        page.set_viewport_size( { "width": 1280, "height": 1060 } )
        _open_multiplexer( page )
        _click_layout_toggle( page )                       # → horizontal
        _open_abstract( page, ABSTRACT_ONE, "First" )
        page.evaluate(
            """( questions ) => window.__multiplexerTestHook.eventBus.emit( { type: 'notification_queue_update', payload: { notification: {
                id_hash: 'mux-ar-tall-1', message: 'Which ones?', timestamp: '2026-12-07T12:00:00.000Z',
                response_requested: true, response_type: 'multiple_choice', timeout_seconds: 300,
                response_options: { questions },
                sender_id: 'claude.code@lupin.deepily.ai#artall1'
            } } } )""",
            TALL_QUESTIONS,
        )
        page.wait_for_function( "() => document.querySelectorAll( '#content-pane-action-slot button' ).length > 0", timeout=5000 )
        page.wait_for_timeout( 500 )
        assert_card_shown_in_full( page )

    @pytest.mark.parametrize( "response_type, options, _legacy_controls, controls", LONG_CARDS )
    def test_long_card_keeps_its_answer_control_in_view_and_the_bar_resizes( self, logged_in_page, response_type, options, _legacy_controls, controls ):
        page = logged_in_page
        page.set_viewport_size( { "width": 1280, "height": 720 } )
        _open_multiplexer( page )
        _click_layout_toggle( page )                       # → horizontal
        _open_abstract( page, ABSTRACT_ONE, "First" )
        _emit_card( page, long_card( "mux-ar-long-1", response_type, options ) )
        page.wait_for_selector( f"#content-pane-action-slot {controls[ 0 ]}" )
        page.wait_for_timeout( 500 )
        assert_card_overflows( page )
        assert_controls_usable( page, controls )
        assert_bar_changes_split( page )
        assert_controls_usable( page, controls )
        assert_controls_usable_at_top_limit( page, controls )

    def test_long_card_can_be_answered_by_clicking_yes( self, logged_in_page ):
        page = logged_in_page
        page.set_viewport_size( { "width": 1280, "height": 720 } )
        _open_multiplexer( page )
        _click_layout_toggle( page )                       # → horizontal
        _open_abstract( page, ABSTRACT_ONE, "First" )
        page.route(
            "**/api/notify/response",
            lambda route: route.fulfill( status=200, content_type="application/json", body='{"status": "success"}' ),
        )
        _emit_card( page, long_card( "mux-ar-long-yes-1" ) )
        page.wait_for_selector( "#content-pane-action-slot .action-required-btn-yes" )
        page.wait_for_timeout( 500 )
        assert_control_in_view( page, ".action-required-btn-yes" )
        with page.expect_request( "**/api/notify/response" ) as sent:
            page.click( "#content-pane-action-slot .action-required-btn-yes" )
        assert "yes" in sent.value.post_data
        page.wait_for_function(
            "() => !window.__multiplexerTestHook.stores.readingPane.isActionRequiredInPane()", timeout=8000,
        )

    def test_vertical_layout_is_unchanged( self, logged_in_page ):
        page = logged_in_page
        _open_multiplexer( page )
        # Default load is vertical: the card stays in its home section and the pane stays shut.
        _emit_action_required( page, "mux-ar-above-vert-1" )
        info = _layout( page )
        assert info[ "cardInSlot" ] is False, "vertical layout must not lift the card"
        assert info[ "slotHidden" ] is True
        assert "Deploy to prod?" in info[ "cardText" ]
