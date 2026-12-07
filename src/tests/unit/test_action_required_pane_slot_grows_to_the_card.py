"""
The reading pane's action-required slot is as tall as the card, in both clients.

A height limit or a scroll box on `.content-pane-action-slot` cuts off the bottom of the card.
The rendered result is checked by `test_tall_card_is_shown_in_full` in the two
`*_action_required_above_content_pane.py` E2E files.
"""

import re

import pytest

import cosa.utils.util as cu

SHEETS = [
    "/src/lupin_app/static/css/notifications.css",
    "/src/lupin_app/static/css/multiplexer/reading-pane.css",
]


def _declarations( sheet, selector ):
    """
    Collect the declarations of every rule whose selector is exactly `selector`.

    Requires:
        - sheet is a project-relative CSS path

    Ensures:
        - returns { property: value } over all matching rules, and fails if none matches
    """
    with open( cu.get_project_root() + sheet, encoding="utf-8" ) as handle:
        css = re.sub( r"/\*.*?\*/", "", handle.read(), flags=re.DOTALL )

    bodies = [ body for found, body in re.findall( r"([^{}]+)\{([^{}]*)\}", css ) if " ".join( found.split() ) == selector ]
    assert bodies, f"no rule for {selector} in {sheet}"

    pairs = [ line.split( ":", 1 ) for body in bodies for line in body.split( ";" ) if ":" in line ]
    return { name.strip(): value.strip() for name, value in pairs }


@pytest.mark.parametrize( "sheet", SHEETS )
def test_slot_has_no_height_limit_and_does_not_shrink( sheet ):

    slot = _declarations( sheet, ".content-pane-action-slot" )

    assert slot[ "flex" ] == "0 0 auto"
    assert not { "height", "max-height", "overflow", "overflow-y" } & set( slot )


@pytest.mark.parametrize( "sheet", SHEETS )
def test_content_below_the_card_keeps_a_readable_height( sheet ):

    body = _declarations( sheet, ".content-pane-action-slot:not( [ hidden ] ) ~ .content-pane-body" )

    assert body[ "min-height" ] == "240px"
