"""
Tests of the ticket copier's exemption at the task-store create door.

A create held for approval that names the VM row it copies, filed under the copier's tool name, keeps its priority.
That includes P0. It also skips the closed-vs-new ratio gate. Every other create stays under both, unchanged.
"""
import pytest

from cosa.rest import flow_ratio_settings as frs
from cosa.rest import task_store_rules as rules
from tests.unit.test_task_origin_ref import ORIGIN, create, repo  # noqa: F401 (fixture)
from tests.unit.test_the_priority_firewall_at_the_real_http_door import settings  # noqa: F401 (fixture)

COPIER = rules.filer_created_by( "Mr Radio", rules.VM_PROPAGATOR_TOOL )
WORKER = "john 54250c10"


@pytest.fixture
def full_window( monkeypatch, repo ):  # noqa: F811
    """
    Make the ratio gate refuse every create it is asked about.

    Ensures:
        - enforcement is on and the window holds many creates and no closes
    """
    repo.count_created_and_closed.return_value = { "created": 500, "closed": 0 }
    monkeypatch.setattr( frs, "get_enforcement_active", lambda: True )
    monkeypatch.setattr( frs, "get_free_creates", lambda: 0 )
    return repo


@pytest.mark.parametrize( "created_by, origin, status, expected", [
    ( "mr radio (vm-propagator)",   "vm:x",  "not_approved", True ),
    ( " mr radio (vm-propagator) ", "vm:x",  "not_approved", True ),
    ( "mr radio (vm-propagator)",   None,    "not_approved", False ),
    ( "mr radio (vm-propagator)",   "  ",    "not_approved", False ),
    ( "mr radio (vm-propagator)",   7,       "not_approved", False ),
    ( "mr radio (vm-propagator)",   "x",     "not_approved", False ),
    ( "mr radio (vm-propagator)",   "vm: ",  "not_approved", False ),
    ( "mr radio (vm-propagator)",   "pr:x",  "not_approved", False ),
    ( "mr radio (vm-propagator)",   "vm:x",  "queued",       False ),
    ( "mr radio (vm-propagator)",   "vm:x",  None,           False ),
    ( "mr radio (wiki tick)",       "vm:x",  "not_approved", False ),
    ( "mr radio 649af6b8",          "vm:x",  "not_approved", False ),
    ( None,                         "vm:x",  "not_approved", False ),
] )
def test_only_a_held_vm_origin_under_the_copiers_tool_name_is_a_propagation( created_by, origin, status, expected ):
    assert rules.is_vm_propagation( created_by, origin, status ) is expected


def test_the_copier_stamp_is_the_shape_the_rule_matches():
    assert COPIER == "mr radio (vm-propagator)"
    assert ORIGIN.startswith( rules.VM_ORIGIN_PREFIX )
    assert rules.is_vm_propagation( COPIER, ORIGIN, "not_approved" )


@pytest.mark.parametrize( "priority", [ "P0", "P1", "P3" ] )
def test_a_copied_row_keeps_its_priority_exactly_and_the_use_is_logged( settings, repo, capsys, priority ):  # noqa: F811
    r = create( created_by=COPIER, origin_ref=ORIGIN, priority=priority, status="not_approved" )
    assert r.status_code == 201, r.text
    assert r.json()[ "priority" ] == priority
    assert repo.create_item.call_args.kwargs[ "priority" ] == priority
    assert "petition" not in r.json() or r.json()[ "petition" ] is None
    out = capsys.readouterr().out
    assert f"vm-propagator exemption used by {COPIER}" in out
    assert f"at {priority}, copied from {ORIGIN}" in out


@pytest.mark.parametrize( "created_by, origin, status", [
    ( COPIER, None,           "not_approved" ),
    ( WORKER, ORIGIN,         "not_approved" ),
    ( COPIER, ORIGIN,         "queued" ),
    ( COPIER, "pr:elsewhere", "not_approved" ),
] )
def test_p0_without_every_part_of_the_claim_is_still_refused_403( settings, repo, created_by, origin, status ):  # noqa: F811
    r = create( created_by=created_by, origin_ref=origin, priority="P0", status=status )
    assert r.status_code == 403, r.text
    assert not repo.create_item.called


def test_a_copied_row_skips_a_ratio_gate_that_refuses_everyone_else( settings, full_window ):
    refused = create( created_by=WORKER, priority="P5" )
    assert refused.status_code == 422, refused.text
    assert not full_window.create_item.called, "positive control: the gate does refuse an ordinary create"
    copied = create( created_by=COPIER, origin_ref=ORIGIN, priority="P5", status="not_approved" )
    assert copied.status_code == 201, copied.text


@pytest.mark.parametrize( "priority", [ "P0", "P5" ] )
def test_the_create_door_accepts_a_copy_under_the_kernel_builders_project_and_stores_the_name_unchanged( settings, repo, priority ):  # noqa: F811
    r = create( created_by=COPIER, origin_ref=ORIGIN, priority=priority, status="not_approved", project="unified-headless-wrapper-builder" )
    assert r.status_code == 201, r.text
    assert repo.create_item.call_args.kwargs[ "project" ] == "unified-headless-wrapper-builder"
    assert r.json()[ "priority" ] == priority
