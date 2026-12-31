#!/usr/bin/env python3
"""
E2E test of the demo builder's script card, in both notification clients.

The card is the one build_script_card makes, sent through the real notify door and answered in the browser.
The test edits one line, silences another and presses Submit All. The asker's stream must then carry answers that
read_script_answers turns into his words and a yes. Nothing is recorded, and no demo folder is made.

Venue: :8000, scheduled. It lives in half B, so the suite is `e2e_b`. Select it with `-k demo_builder_script_card`.
"""

import json

import pytest

import cosa.utils.util as cu
from cosa.agents.demo_builder import script_card
from cosa.utils.notification_utils import convert_open_ended_batch_for_api

from .conftest import BASE_URL
from .test_the_x_dismisses_without_approving import _raise_ask

LINES   = [ { "at": "title", "scene": "Opening card", "say": "Here is the old opening." },
            { "at": '1.1 open the "Queues" page', "scene": "Scene 1, Queues", "say": "Keep this line." },
            { "at": "closing", "scene": "Closing card", "say": "That is all." } ]
SUMMARY = { "target_seconds": 60, "estimated_seconds": 41.0, "dropped": [ { "number": 2, "name": "Footer", "reason": "it ran long" } ], "refused": [ ],
            "scenes": [ { "number": 1, "name": "Queues", "seconds": 20.0, "steps": [ ], "stills": [ "stills/scene-1-1.png" ] } ] }

# Each client's page, its card for one notification id, its boxes and its button.
CLIENTS = [
    pytest.param( "/app/notifications?classic=1", "#action-required-{id}", ".batch-text-input", ".batch-submit-all", id="notifications" ),
    pytest.param( "/app/multiplexer", "[data-testid='multiplexer-action-required'][data-id-hash='{id}']", ".action-required-batch-input", ".action-required-btn-submit-all", id="multiplexer" ),
]


@pytest.mark.parametrize( "path, card, boxes, button", CLIENTS )
def test_demo_builder_script_card_returns_his_words_and_his_yes( logged_in_page, test_user_credentials, path, card, boxes, button ):
    page = logged_in_page
    page.goto( f"{BASE_URL}{path}" )
    page.wait_for_load_state( "networkidle" )
    questions, _abstract = script_card.build_script_card( f"{cu.get_project_root()}/io/demo-videos/e2e/demo-e2e", SUMMARY, LINES )
    frames, card_id, _raised = _raise_ask( page, test_user_credentials[ "email" ], "open_ended_batch", convert_open_ended_batch_for_api( questions ) )

    widget = page.locator( card.format( id=card_id ) )
    widget.wait_for( state="visible", timeout=15000 )
    inputs = widget.locator( boxes )
    assert [ inputs.nth( n ).input_value() for n in range( inputs.count() ) ] == [ "Here is the old opening.", "Keep this line.", "That is all.", "yes" ]
    inputs.nth( 0 ).fill( "Here is my own opening." )
    inputs.nth( 2 ).fill( "-" )
    widget.locator( button ).click()

    answered = next( frames )
    assert ( answered[ "status" ], answered[ "default_used" ] ) == ( "responded", False )
    record, lines, problem = script_card.read_script_answers( json.loads( answered[ "response" ] )[ "answers" ], LINES, 5000 )
    assert ( record, problem ) == ( True, "" )
    assert [ line[ "say" ] for line in lines ] == [ "Here is my own opening.", "Keep this line.", "" ]
