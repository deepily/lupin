#!/usr/bin/env python3
"""
The test VM's store lets the ticket copier close an original, and nothing else.

Mr. Radio ruled the door on 7 Dec 2026. It allows any closed status from any open one.
The actor ends "(vm-propagator)" and a `dev_row` receipt names the dev row.
The target is not itself a copy. These
tests drive HTTP, because the gates the door skips are all called from the transition route. The
harness is the manager-close file's: faked database, enforcement on, a promotion ask that is recorded.
"""
import configparser

import pytest

import cosa.utils.util as cu
from cosa.rest import task_approval_settings as approval
from cosa.rest import task_store_rules as rules
from tests.unit.test_a_manager_can_close_a_ticket import _item, _client, _armed, repo, settings, seats, asks  # noqa: F401 (fixtures)

DEV_ID = "11111111-2222-4333-8444-555555555555"
COPIER = "mr radio (vm-propagator)"
KEY    = "task store vm propagator close enabled"
SWITCH = getattr( approval, "get_vm_propagator_close_enabled", None )


def reason_for( status, receipts='{"commit": "abc1234"}', dev_row=DEV_ID ):
    """Ensures: returns a close reason in the shape the copier writes."""
    return f"Closed on dev: row {dev_row} is {status}. Dev receipts: {receipts}. Dev reason: fixed"


@pytest.fixture( autouse=True )
def door_switched_on( monkeypatch ):
    """Ensures: this host has the door, as the test VM does; the switch's own tests undo it."""
    monkeypatch.setattr( approval, "get_vm_propagator_close_enabled", lambda: True, raising=False )


def send( repo, item, **overrides ):
    """Ensures: posts the copier's close for item, with overrides, and returns the response."""
    _armed( repo, item, f"{item.status}->{overrides.get( 'to_status', 'done' )}" )
    body = { "to_status": "done", "actor": COPIER, "authority": "standing", "receipt_refs": { "dev_row": DEV_ID },
             "reason": reason_for( overrides.get( "to_status", "done" ) ) }
    body.update( overrides )
    return _client().post( f"/api/tasks/{item.id}/transition", json=body )


@pytest.mark.parametrize( "to_status", [ "done", "dropped", "wont_fix" ] )
@pytest.mark.parametrize( "from_status", [ "not_approved", "queued", "in_progress", "blocked", "parked" ] )
def test_the_copier_closes_an_original_from_any_open_status( repo, settings, seats, asks, capsys, from_status, to_status ):
    item     = _item( status=from_status, origin_ref=None )
    response = send( repo, item, to_status=to_status )
    assert response.status_code == 200, response.text
    written = repo.apply_transition.call_args.kwargs
    assert written[ "to_status" ] == to_status and written[ "receipt_refs" ] == { "dev_row": DEV_ID }
    assert asks == [ ], "the operator must not be asked to approve a close"
    assert f"vm-propagator close used by {COPIER}: {item.id} {from_status}->{to_status}, dev row {DEV_ID}" in capsys.readouterr().out


@pytest.mark.parametrize( "item_overrides, body_overrides", [
    ( {},                            { "actor": "mr radio 649af6b8" } ),
    ( { "origin_ref": "vm:other" },  {} ),
    ( {},                            { "to_status": "queued" } ),
    ( {},                            { "to_status": "dropped", "reason": "   " } ),
    ( {},                            { "reason": "fixed on dev" } ),
    ( {},                            { "reason": reason_for( "done", receipts="none" ) } ),
] )
def test_a_request_outside_the_door_writes_nothing( repo, settings, seats, asks, item_overrides, body_overrides ):
    response = send( repo, _item( **{ "origin_ref": None, **item_overrides } ), **body_overrides )
    assert response.status_code in ( 403, 422 ), response.text
    repo.apply_transition.assert_not_called()


def test_the_dev_row_receipt_is_refused_by_name_from_anyone_else( repo, settings, seats, asks ):
    response = send( repo, _item( status="queued", origin_ref=None ), to_status="dropped", actor="sam 5a3f00c1" )
    assert response.status_code == 403 and "dev_row" in response.json()[ "detail" ]


def test_a_closed_row_stays_closed_to_the_copier( repo, settings, seats, asks ):
    response = send( repo, _item( status="done", origin_ref=None ), to_status="dropped" )
    assert response.status_code == 422 and "append-only" in response.text
    repo.apply_transition.assert_not_called()


def test_without_the_door_a_held_row_is_still_refused_to_the_same_actor( repo, settings, seats, asks ):
    response = send( repo, _item( status="not_approved", origin_ref=None ), to_status="dropped", receipt_refs=None )
    assert response.status_code == 403, response.text
    repo.apply_transition.assert_not_called()


@pytest.mark.parametrize( "actor, to_status, receipts, origin_ref, reason, expected", [
    ( COPIER, "done",     { "dev_row": DEV_ID },       None,   reason_for( "done" ),                     True ),
    ( COPIER, "dropped",  { "dev_row": DEV_ID },       "",     reason_for( "dropped", receipts="none" ), True ),
    ( COPIER, "wont_fix", { "dev_row": DEV_ID },       None,   reason_for( "wont_fix", receipts="none" ), True ),
    ( COPIER, "parked",   { "dev_row": DEV_ID },       None,   reason_for( "parked" ),                   False ),
    ( COPIER, "done",     { "dev_row": DEV_ID },       "vm:x", reason_for( "done" ),                     False ),
    ( None,   "done",     { "dev_row": DEV_ID },       None,   reason_for( "done" ),                     False ),
    ( "x",    "done",     { "dev_row": DEV_ID },       None,   reason_for( "done" ),                     False ),
    ( COPIER, "done",     { "dev_row": DEV_ID },       None,   None,                                     False ),
    ( COPIER, "done",     { "dev_row": DEV_ID },       None,   "why",                                    False ),
    ( COPIER, "done",     { "dev_row": DEV_ID },       None,   reason_for( "done", dev_row="99999999-2222-4333-8444-555555555555" ), False ),
    ( COPIER, "done",     { "dev_row": DEV_ID },       None,   reason_for( "dropped" ),                  False ),
    ( COPIER, "done",     { "dev_row": DEV_ID },       None,   reason_for( "done", receipts="none" ),    False ),
    ( COPIER, "done",     { "dev_row": DEV_ID },       None,   reason_for( "done", receipts="{}" ),      False ),
    ( COPIER, "dropped",  { "dev_row": DEV_ID },       None,   reason_for( "dropped", receipts="" ),     False ),
    ( COPIER, "done",     None,                        None,   reason_for( "done" ),                     False ),
    ( COPIER, "done",     { "commit": "abc1234" },     None,   reason_for( "done" ),                     False ),
    ( COPIER, "done",     { "dev_row": "not-a-uuid" }, None,   reason_for( "done" ),                     False ),
    ( COPIER, "done",     { "dev_row": 7 },            None,   reason_for( "done" ),                     False ),
] )
def test_the_door_rule( actor, to_status, receipts, origin_ref, reason, expected ):
    assert rules.is_vm_propagator_close( actor, to_status, receipts, origin_ref, reason ) is expected


@pytest.mark.parametrize( "from_status", [ "not_approved", "queued" ] )
def test_a_host_with_the_switch_off_has_no_door( repo, settings, seats, asks, monkeypatch, from_status ):
    monkeypatch.setattr( approval, "get_vm_propagator_close_enabled", lambda: False )
    response = send( repo, _item( status=from_status, origin_ref=None ), to_status="dropped" )
    assert response.status_code == 403 and "dev_row" in response.json()[ "detail" ]
    repo.apply_transition.assert_not_called()


@pytest.mark.parametrize( "configured, expected", [ ( "True", True ), ( "False", False ), ( None, False ), ( "banana", False ) ] )
def test_the_switch_reads_its_ini_key_and_defaults_to_off( monkeypatch, configured, expected ):
    asked = [ ]
    monkeypatch.setattr( approval, "_ini_value", lambda key, kind, fallback: asked.append( key ) or configured )
    assert SWITCH() is expected and asked == [ KEY ]


def test_only_the_test_vm_block_of_the_shipped_config_has_the_door():
    ini = configparser.ConfigParser( interpolation=None )
    ini.read( cu.get_project_root() + "/src/conf/lupin-app.ini" )
    on  = { block for block in ini.sections() if ini[ block ].get( KEY, "False" ) == "True" }
    assert on == { "Lupin: Testing-GCS" }
    assert ini[ "Lupin: Development" ][ KEY ] == "False" and ini[ "Lupin: Testing" ][ KEY ] == "False"


def test_a_dev_row_receipt_must_be_a_uuid():
    assert rules.validate_receipt_refs( { "dev_row": "nope" } ) == [ "receipt dev_row 'nope' must be a canonical lowercase UUID" ]
