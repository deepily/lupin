"""
E2E UI: the legacy client shows the open abstract below an action-required card.

In horizontal layout the card moves into a slot at the top
of the reading pane. The abstract that was showing stays in the pane body below it. Opening another notification's
abstract while the card shows loads it below the card. When the card is answered, the slot
empties and the abstract takes the whole pane again. Vertical layout is unchanged.

Drives the real `handleNotificationUpdate` → `_enterActionRequiredPaneMode` path, the real
`_openContentPane` that a 📋 click calls, and the real `showConfirmation` that an accepted
answer calls.

Venue: :8000 (scheduled monopolize-mode via /api/v2/submit), half `e2e_a`.
"""

from .test_action_required_in_pane import _click_layout_toggle, _emit_action_required

ABSTRACT_ONE = "E2E-ABOVE-ONE first abstract"
ABSTRACT_TWO = "E2E-ABOVE-TWO second abstract"


def _open_abstract( page, text, title ):
    page.evaluate(
        "( a ) => window.notificationsUI._openContentPane( 'abstract', a.text, a.title )",
        { "text": text, "title": title },
    )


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
            const content = document.getElementById( 'action-required-content' );
            const pane    = document.getElementById( 'content-pane' );
            return {
                cardInSlot : !!( slot && content && content.parentNode === slot ),
                slotHidden : slot ? slot.hidden : null,
                bodyHidden : body ? body.hidden : null,
                paneHidden : pane ? pane.hidden : null,
                slotBox    : box( slot ),
                bodyBox    : box( body ),
                paneBox    : box( pane ),
                bodyText   : body ? body.textContent : "",
                cardText   : content ? content.textContent : "",
            };
        }"""
    )


class TestActionRequiredAboveContentPane:

    def test_horizontal_card_on_top_and_abstract_below_both_visible( self, notifications_page ):
        page = notifications_page
        _click_layout_toggle( page )                       # → horizontal
        _open_abstract( page, ABSTRACT_ONE, "First" )
        _emit_action_required( page, "ar-above-1" )
        page.wait_for_timeout( 250 )

        info = _layout( page )
        assert info[ "cardInSlot" ] is True, "the card must sit in the slot at the top of the pane"
        assert info[ "slotHidden" ] is False and info[ "bodyHidden" ] is False
        assert ABSTRACT_ONE in info[ "bodyText" ], "the abstract must stay in the body below the card"
        assert "Deploy to prod?" in info[ "cardText" ]
        assert info[ "slotBox" ][ "height" ] > 0 and info[ "bodyBox" ][ "height" ] > 0, "both must have a visible height"
        assert info[ "slotBox" ][ "bottom" ] <= info[ "bodyBox" ][ "top" ] + 1, "the card must render above the abstract"
        assert info[ "bodyBox" ][ "bottom" ] <= info[ "paneBox" ][ "bottom" ] + 1, "the abstract must stay inside the pane"

        # Another notification's abstract opens below the card; the card stays.
        _open_abstract( page, ABSTRACT_TWO, "Second" )
        info = _layout( page )
        assert ABSTRACT_TWO in info[ "bodyText" ]
        assert info[ "cardInSlot" ] is True, "opening another abstract must not dismiss the card"

        # Answer the card: the abstract takes the whole pane again.
        page.evaluate( "() => window.notificationsUI.showConfirmation( 'ar-above-1', 'yes' )" )
        page.wait_for_function(
            "() => window.notificationsUI._actionRequiredInPane === false", timeout=5000,
        )
        info = _layout( page )
        assert info[ "slotHidden" ] is True and info[ "cardInSlot" ] is False
        assert info[ "paneHidden" ] is False, "the pane stays open with the abstract"
        assert ABSTRACT_TWO in info[ "bodyText" ]

    def test_vertical_layout_is_unchanged( self, notifications_page ):
        page = notifications_page
        # Default load is vertical: the card stays in its home section and the pane stays shut.
        _emit_action_required( page, "ar-above-vert-1" )
        page.wait_for_timeout( 250 )
        info = _layout( page )
        assert info[ "cardInSlot" ] is False, "vertical layout must not lift the card"
        assert info[ "slotHidden" ] is True
        assert "Deploy to prod?" in info[ "cardText" ]
