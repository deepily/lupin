#!/usr/bin/env python3
"""
Dev's store lets the copier close a copy whose VM original closed first, and nothing else.

Rick ruled it on 8 Dec 2026: "a ticket closed on the VM first should be propagated to the Dev copy". It
mirrors the VM's close door in test_vm_propagator_close_door.py. It allows any closed status from any open
one. The actor ends "(vm-propagator)", and a `vm_row` receipt names the VM row the target is a copy of. These
tests drive HTTP, because the gates the door skips are all called from the transition route. The harness is
the manager-close file's: faked database, enforcement on, a promotion ask that is recorded.
"""
import configparser

import pytest

import cosa.utils.util as cu
from cosa.rest import task_approval_settings as approval
from cosa.rest import task_store_rules as rules
from tests.unit.test_a_manager_can_close_a_ticket import _item, _client, _armed, repo, settings, seats, asks  # noqa: F401 (fixtures)

VM_ID  = "22222222-3333-4444-8555-666666666666"
ORIGIN = f"vm:{VM_ID}"
COPIER = "mr radio (vm-propagator)"
KEY    = "task store vm copy close enabled"


def reason_for( status, receipts='{"commit": "abc1234"}', vm_row=VM_ID ):
    """Ensures: returns a close reason in the shape the copier writes for a dev copy."""
    return f"Closed on the VM: row {vm_row} is {status}. VM receipts: {receipts}. VM reason: fixed"


@pytest.fixture( autouse=True )
def dev_door_only( monkeypatch ):
    """Ensures: this host has dev's door and not the VM's; the switch's own tests undo it."""
    monkeypatch.setattr( approval, "get_vm_copy_close_enabled", lambda: True )
    monkeypatch.setattr( approval, "get_vm_propagator_close_enabled", lambda: False )


def send( repo, item, **overrides ):
    """Ensures: posts the copier's close for item, with overrides, and returns the response."""
    _armed( repo, item, f"{item.status}->{overrides.get( 'to_status', 'done' )}" )
    body = { "to_status": "done", "actor": COPIER, "authority": "standing", "receipt_refs": { "vm_row": VM_ID },
             "reason": reason_for( overrides.get( "to_status", "done" ) ) }
    body.update( overrides )
    return _client().post( f"/api/tasks/{item.id}/transition", json=body )


@pytest.mark.parametrize( "to_status", [ "done", "dropped", "wont_fix" ] )
@pytest.mark.parametrize( "from_status", [ "not_approved", "queued", "in_progress", "blocked", "parked" ] )
def test_the_copier_closes_a_copy_from_any_open_status( repo, settings, seats, asks, capsys, from_status, to_status ):
    item     = _item( status=from_status, origin_ref=ORIGIN )
    response = send( repo, item, to_status=to_status )
    assert response.status_code == 200, response.text
    written = repo.apply_transition.call_args.kwargs
    assert written[ "to_status" ] == to_status and written[ "receipt_refs" ] == { "vm_row": VM_ID }
    assert asks == [ ], "the operator must not be asked to approve a close"
    assert f"vm-propagator close used by {COPIER}: {item.id} {from_status}->{to_status}, VM row {VM_ID}" in capsys.readouterr().out


@pytest.mark.parametrize( "item_overrides, body_overrides", [
    ( {},                                { "actor": "mr radio 649af6b8" } ),
    ( { "origin_ref": None },            {} ),
    ( { "origin_ref": "vm:other" },      {} ),
    ( {},                                { "to_status": "queued" } ),
    ( {},                                { "reason": "fixed on the VM" } ),
    ( {},                                { "reason": reason_for( "done", receipts="none" ) } ),
] )
def test_a_request_outside_the_door_writes_nothing( repo, settings, seats, asks, item_overrides, body_overrides ):
    response = send( repo, _item( **{ "origin_ref": ORIGIN, **item_overrides } ), **body_overrides )
    assert response.status_code in ( 403, 422 ), response.text
    repo.apply_transition.assert_not_called()


def test_the_vm_row_receipt_is_refused_by_name_from_anyone_else( repo, settings, seats, asks ):
    response = send( repo, _item( status="queued", origin_ref=ORIGIN ), to_status="dropped", actor="sam 5a3f00c1" )
    assert response.status_code == 403 and "vm_row" in response.json()[ "detail" ]


def test_the_vms_door_does_not_open_on_dev( repo, settings, seats, asks ):
    response = send( repo, _item( status="queued", origin_ref=None ), to_status="dropped", receipt_refs={ "dev_row": VM_ID },
                     reason=f"Closed on dev: row {VM_ID} is dropped. Dev receipts: none. Dev reason: x" )
    assert response.status_code == 403 and "dev_row" in response.json()[ "detail" ]
    repo.apply_transition.assert_not_called()


@pytest.mark.parametrize( "from_status", [ "not_approved", "queued" ] )
def test_a_host_with_the_switch_off_has_no_door( repo, settings, seats, asks, monkeypatch, from_status ):
    monkeypatch.setattr( approval, "get_vm_copy_close_enabled", lambda: False )
    response = send( repo, _item( status=from_status, origin_ref=ORIGIN ), to_status="dropped" )
    assert response.status_code == 403 and "vm_row" in response.json()[ "detail" ]
    repo.apply_transition.assert_not_called()


@pytest.mark.parametrize( "actor, to_status, receipts, origin_ref, reason, expected", [
    ( COPIER, "done",     { "vm_row": VM_ID },        ORIGIN,       reason_for( "done" ),                      True ),
    ( COPIER, "dropped",  { "vm_row": VM_ID },        ORIGIN,       reason_for( "dropped", receipts="none" ),  True ),
    ( COPIER, "wont_fix", { "vm_row": VM_ID },        ORIGIN,       reason_for( "wont_fix", receipts="none" ), True ),
    ( COPIER, "parked",   { "vm_row": VM_ID },        ORIGIN,       reason_for( "parked" ),                    False ),
    ( COPIER, "done",     { "vm_row": VM_ID },        None,         reason_for( "done" ),                      False ),
    ( COPIER, "done",     { "vm_row": VM_ID },        "vm:other",   reason_for( "done" ),                      False ),
    ( COPIER, "done",     { "vm_row": VM_ID },        VM_ID,        reason_for( "done" ),                      False ),
    ( None,   "done",     { "vm_row": VM_ID },        ORIGIN,       reason_for( "done" ),                      False ),
    ( "x",    "done",     { "vm_row": VM_ID },        ORIGIN,       reason_for( "done" ),                      False ),
    ( COPIER, "done",     { "vm_row": VM_ID },        ORIGIN,       None,                                      False ),
    ( COPIER, "done",     { "vm_row": VM_ID },        ORIGIN,       "why",                                     False ),
    ( COPIER, "done",     { "vm_row": VM_ID },        ORIGIN,       reason_for( "dropped" ),                   False ),
    ( COPIER, "done",     { "vm_row": VM_ID },        ORIGIN,       reason_for( "done", receipts="none" ),     False ),
    ( COPIER, "done",     { "vm_row": VM_ID },        ORIGIN,       reason_for( "done", receipts="{}" ),       False ),
    ( COPIER, "dropped",  { "vm_row": VM_ID },        ORIGIN,       reason_for( "dropped", receipts="" ),      False ),
    ( COPIER, "done",     None,                       ORIGIN,       reason_for( "done" ),                      False ),
    ( COPIER, "done",     { "dev_row": VM_ID },       ORIGIN,       reason_for( "done" ),                      False ),
    ( COPIER, "done",     { "vm_row": "not-a-uuid" }, "vm:not-a-uuid", reason_for( "done", vm_row="not-a-uuid" ), False ),
    ( COPIER, "done",     { "vm_row": 7 },            ORIGIN,       reason_for( "done" ),                      False ),
] )
def test_the_door_rule( actor, to_status, receipts, origin_ref, reason, expected ):
    assert rules.is_vm_copy_close( actor, to_status, receipts, origin_ref, reason ) is expected


@pytest.mark.parametrize( "configured, expected", [ ( "True", True ), ( "False", False ), ( None, False ), ( "banana", False ) ] )
def test_the_switch_reads_its_ini_key_and_defaults_to_off( monkeypatch, configured, expected ):
    monkeypatch.undo()
    asked = [ ]
    monkeypatch.setattr( approval, "_ini_value", lambda key, kind, fallback: asked.append( key ) or configured )
    assert approval.get_vm_copy_close_enabled() is expected and asked == [ KEY ]


def test_only_the_dev_block_of_the_shipped_config_has_the_door():
    ini = configparser.ConfigParser( interpolation=None )
    ini.read( cu.get_project_root() + "/src/conf/lupin-app.ini" )
    on  = { block for block in ini.sections() if ini[ block ].get( KEY, "False" ) == "True" }
    assert on == { "Lupin: Development" }
    assert ini[ "Lupin: Testing" ][ KEY ] == "False" and ini[ "Lupin: Testing-GCS" ][ KEY ] == "False"


def test_a_vm_row_receipt_must_be_a_uuid():
    assert rules.validate_receipt_refs( { "vm_row": "nope" } ) == [ "receipt vm_row 'nope' must be a canonical lowercase UUID" ]
