"""
The action-required slot is as tall as the card and has no height cap, in both clients.

A card too tall for the pane scrolls inside the slot, and a drag bar under the slot changes the split.
A height or max-height on `.content-pane-action-slot` would cut the card short again.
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


def _rules_that_style_the_slot( sheet ):
    """
    Collect the declarations of every rule that styles the slot itself, whatever precedes it.

    Requires:
        - sheet is a project-relative CSS path

    Ensures:
        - returns one ( selector, { property: value } ) per matching selector, and fails if none matches
    """
    with open( cu.get_project_root() + sheet, encoding="utf-8" ) as handle:
        css = re.sub( r"/\*.*?\*/", "", handle.read(), flags=re.DOTALL )

    found = []
    for selectors, body in re.findall( r"([^{}]+)\{([^{}]*)\}", css ):
        declared = dict( ( name.strip(), value.strip() ) for name, value in ( line.split( ":", 1 ) for line in body.split( ";" ) if ":" in line ) )
        for selector in selectors.split( "," ):
            subject = re.split( r"[\s>+~]+", re.sub( r"\([^)]*\)", "", selector ).strip() )[ -1 ]
            if re.search( r"\.content-pane-action-slot(?![\w-])", subject ): found.append( ( " ".join( selector.split() ), declared ) )
    assert found, f"no rule styles the slot in {sheet}"
    return found


@pytest.mark.parametrize( "sheet", SHEETS )
def test_slot_has_no_height_cap( sheet ):

    capped = { selector: sorted( { "height", "max-height" } & set( declared ) )
               for selector, declared in _rules_that_style_the_slot( sheet ) if { "height", "max-height" } & set( declared ) }

    assert capped == {}


@pytest.mark.parametrize( "sheet", SHEETS )
def test_a_card_too_tall_for_the_pane_scrolls_inside_the_slot( sheet ):

    slot = _declarations( sheet, ".content-pane-action-slot" )

    assert slot[ "flex" ] == "0 1 auto"
    assert slot[ "overflow-y" ] == "auto"
    assert slot[ "min-height" ] == "80px"


@pytest.mark.parametrize( "sheet", SHEETS )
def test_content_below_the_card_keeps_a_readable_height( sheet ):

    body = _declarations( sheet, ".content-pane-action-slot:not( [ hidden ] ) ~ .content-pane-body" )

    assert body[ "min-height" ] == "120px"
