"""
Tall action-required cards, and the checks on how the reading pane shows them.

Shared by the two `*_action_required_above_content_pane.py` files, one per client.
"""

import pytest

TALL_QUESTIONS = [
    {
        "header"      : f"q{i}",
        "question"    : f"E2E tall question {i}?",
        "multiSelect" : False,
        "options"     : [ { "label": f"Option {i}-{j}", "description": "why you might pick it" } for j in range( 4 ) ],
    }
    for i in range( 3 )
]

LONG_MESSAGE  = "Which store should the copier use, and why? " * 40
LONG_ABSTRACT = "\n".join( f"- option {i}: pros, cons and the recommended choice" for i in range( 40 ) )

# One long card per response type: its options, then the answer controls of each client (notifications, multiplexer).
LONG_CARDS = [
    pytest.param( "yes_no", None,
                  [ ".response-button.yes", ".response-button.no", ".response-button.neither" ],
                  [ ".action-required-btn-yes", ".action-required-btn-no", ".action-required-btn-neither" ], id="yes_no" ),
    pytest.param( "open_ended", None,
                  [ ".response-text-input", ".response-submit-button" ],
                  [ ".action-required-input", ".action-required-btn-submit" ], id="open_ended" ),
    pytest.param( "multiple_choice", { "questions": TALL_QUESTIONS }, [ ".mc-next" ], [ ".action-required-btn-next" ], id="multiple_choice" ),
    pytest.param( "open_ended_batch", { "questions": [ { "header": f"h{i}", "question": "Long batch question? " * 20 } for i in range( 4 ) ] },
                  [ ".batch-submit-all" ], [ ".action-required-btn-submit-all" ], id="open_ended_batch" ),
]


def long_card( nid, response_type="yes_no", response_options=None ):
    """
    Build an action-required notification with a long message and a long abstract.

    Ensures:
        - returns the notification dict both clients accept, keyed by nid
    """
    return {
        "id"                 : nid,
        "id_hash"            : nid,
        "type"               : "custom",
        "message"            : LONG_MESSAGE,
        "abstract"           : LONG_ABSTRACT,
        "response_requested" : True,
        "response_type"      : response_type,
        "response_options"   : response_options,
        "timeout_seconds"    : 300,
        "timestamp"          : "2026-12-07T12:00:00.000Z",
        "sender_id"          : "claude.code@lupin.deepily.ai#arlong1",
    }


def _split( page ):
    return page.evaluate(
        """() => {
            const slot = document.getElementById( 'content-pane-action-slot' );
            const body = document.getElementById( 'content-pane-body' );
            const bar  = document.getElementById( 'content-pane-card-splitter' );
            const b    = bar.getBoundingClientRect();
            return {
                slot       : slot.getBoundingClientRect().height,
                slotClient : slot.clientHeight,
                slotScroll : slot.scrollHeight,
                body       : body.getBoundingClientRect().height,
                paneHeight : document.getElementById( 'content-pane' ).clientHeight,
                barHeight  : b.height,
                barX       : b.x + b.width / 2,
                barY       : b.y + b.height / 2,
            };
        }"""
    )


def assert_card_shown_in_full( page ):
    """
    Assert the default split fits the whole of a card that the pane has room for.

    Requires:
        - horizontal layout, a TALL_QUESTIONS card in the pane slot, an abstract open below it,
          and a viewport tall enough for both

    Ensures:
        - fails if the card is not taller than half the pane, where an even split would show it anyway
        - fails if the slot hides any part of the card
        - fails if the abstract below is shorter than 120px
    """
    info = _split( page )
    assert info[ "slotScroll" ] > info[ "paneHeight" ] * 0.5, f"the card is too short to test the fit: {info}"
    assert info[ "slotClient" ] >= info[ "slotScroll" ] - 1, f"the slot cuts off the bottom of the card: {info}"
    assert info[ "body" ] >= 119, f"the abstract below the card lost its readable height: {info}"


def assert_control_in_view( page, selector ):
    """
    Assert an answer control is on screen in the card's slot, with nothing scrolled.

    Requires:
        - selector matches one visible element inside the slot

    Ensures:
        - fails if any part of it is outside the slot's box
        - fails if another element is on top of its centre
    """
    info = page.evaluate(
        """( selector ) => {
            const slot = document.getElementById( 'content-pane-action-slot' );
            const el   = slot.querySelector( selector );
            const r    = el.getBoundingClientRect();
            const s    = slot.getBoundingClientRect();
            const hit  = document.elementFromPoint( r.x + r.width / 2, r.y + r.height / 2 );
            return { top: r.top, bottom: r.bottom, height: r.height, slotTop: s.top, slotBottom: s.bottom, onTop: !!hit && el.contains( hit ) };
        }""",
        selector,
    )
    assert info[ "height" ] > 0, f"{selector} has no height: {info}"
    assert info[ "top" ] >= info[ "slotTop" ] - 1 and info[ "bottom" ] <= info[ "slotBottom" ] + 1, f"{selector} is outside the card's slot: {info}"
    assert info[ "onTop" ] is True, f"{selector} is covered: {info}"


def assert_card_overflows( page ):
    """
    Assert the card is taller than its slot, so an in-view control is not in view by default.
    """
    info = _split( page )
    assert info[ "slotScroll" ] > info[ "slotClient" ] + 100, f"the card is too short to test the buttons: {info}"


def _drag_bar( page, dy ):
    info = _split( page )
    page.mouse.move( info[ "barX" ], info[ "barY" ] )
    page.mouse.down()
    page.mouse.move( info[ "barX" ], info[ "barY" ] + dy, steps=8 )
    page.mouse.up()


def assert_bar_changes_split( page ):
    """
    Drag the bar with the mouse and assert the split follows it.

    Requires:
        - horizontal layout, an overflowing card in the slot and content open below it

    Ensures:
        - fails unless the bar is visible
        - fails unless dragging up 150px takes 150px from the card and gives it to the content
        - fails unless dragging past the bottom of the pane leaves the content 120px
    """
    before = _split( page )
    assert before[ "barHeight" ] > 0, f"the drag bar is not showing: {before}"
    _drag_bar( page, -150 )
    up = _split( page )
    assert abs( ( before[ "slot" ] - up[ "slot" ] ) - 150 ) <= 8, f"dragging up did not shrink the card by the drag: {before} {up}"
    assert abs( ( up[ "body" ] - before[ "body" ] ) - 150 ) <= 8, f"dragging up did not grow the content by the drag: {before} {up}"
    _drag_bar( page, 2000 )
    down = _split( page )
    assert down[ "slot" ] > up[ "slot" ] + 100, f"dragging down did not grow the card: {up} {down}"
    assert abs( down[ "body" ] - 120 ) <= 2, f"the content did not keep its minimum height: {down}"


def assert_controls_usable( page, controls ):
    """
    Assert every answer control is in view as the slot stands, and can be clicked.

    Requires:
        - controls are selectors inside the slot; a text input among them comes first

    Ensures:
        - a text input is given a value first, so a Submit that waits for text is enabled
        - fails if any control is out of view, covered or disabled
    """
    for selector in controls:
        if selector.endswith( "input" ): page.fill( f"#content-pane-action-slot {selector}", "an answer" )
        assert_control_in_view( page, selector )
        page.click( f"#content-pane-action-slot {selector}", trial=True, timeout=3000 )


def assert_controls_usable_at_top_limit( page, controls ):
    """
    Drag the bar as far up as it goes and assert the answer controls are still usable.

    Requires:
        - horizontal layout, an overflowing card in the slot and content open below it

    Ensures:
        - fails unless the drag shortened the card
        - fails if any control is out of view, covered or disabled at that height
    """
    before = _split( page )
    _drag_bar( page, -2000 )
    top = _split( page )
    assert top[ "slot" ] < before[ "slot" ] - 100, f"dragging to the top did not shorten the card: {before} {top}"
    assert_controls_usable( page, controls )
