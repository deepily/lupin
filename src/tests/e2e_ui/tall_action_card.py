"""
A tall action-required card, and the check that the reading pane shows all of it.

Shared by the two `*_action_required_above_content_pane.py` files, one per client.
"""

TALL_QUESTIONS = [
    {
        "header"      : f"q{i}",
        "question"    : f"E2E tall question {i}?",
        "multiSelect" : False,
        "options"     : [ { "label": f"Option {i}-{j}", "description": "why you might pick it" } for j in range( 4 ) ],
    }
    for i in range( 3 )
]


def assert_card_shown_in_full( page ):
    """
    Assert the pane slot is as tall as the card and its last button can be reached.

    Requires:
        - horizontal layout, a TALL_QUESTIONS card in the pane slot and an abstract open below it

    Ensures:
        - fails if the slot hides any part of the card or is not taller than 60% of the pane
        - fails if the abstract below is shorter than 240px
        - fails if scrolling the pane cannot bring the card's last button inside the pane
    """
    info = page.evaluate(
        """() => {
            const pane    = document.getElementById( 'content-pane' );
            const slot    = document.getElementById( 'content-pane-action-slot' );
            const body    = document.getElementById( 'content-pane-body' );
            const buttons = [ ...slot.querySelectorAll( 'button' ) ].filter( b => b.offsetHeight > 0 );
            const last    = buttons.reduce( ( a, b ) => b.getBoundingClientRect().bottom > a.getBoundingClientRect().bottom ? b : a );
            last.scrollIntoView( { block: 'end' } );
            return {
                slotClient : slot.clientHeight,
                slotScroll : slot.scrollHeight,
                paneHeight : pane.clientHeight,
                bodyHeight : body.getBoundingClientRect().height,
                lastTop    : last.getBoundingClientRect().top,
                lastBottom : last.getBoundingClientRect().bottom,
                paneTop    : pane.getBoundingClientRect().top,
                paneBottom : pane.getBoundingClientRect().bottom,
            };
        }"""
    )
    assert info[ "slotScroll" ] > info[ "paneHeight" ] * 0.6, f"the card is too short to test the old 60% cap: {info}"
    assert info[ "slotClient" ] >= info[ "slotScroll" ] - 1, f"the slot cuts off the bottom of the card: {info}"
    assert info[ "bodyHeight" ] >= 239, f"the abstract below the card lost its readable height: {info}"
    assert info[ "lastTop" ] >= info[ "paneTop" ] - 1 and info[ "lastBottom" ] <= info[ "paneBottom" ] + 1, f"the card's last button is unreachable: {info}"
