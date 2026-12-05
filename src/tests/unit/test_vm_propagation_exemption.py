"""
Tests of the ticket copier's exemption at the task-store create door.

A create that names the row it copies and files under the copier's tool name keeps its priority.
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


@pytest.mark.parametrize( "created_by, origin, expected", [
    ( "mr radio (vm-propagator)",   "vm:x",  True ),
    ( " mr radio (vm-propagator) ", "vm:x",  True ),
    ( "mr radio (vm-propagator)",   None,    False ),
    ( "mr radio (vm-propagator)",   "  ",    False ),
    ( "mr radio (vm-propagator)",   7,       False ),
    ( "mr radio (wiki tick)",       "vm:x",  False ),
    ( "mr radio 649af6b8",          "vm:x",  False ),
    ( None,                         "vm:x",  False ),
] )
def test_only_a_named_origin_under_the_copiers_tool_name_is_a_propagation( created_by, origin, expected ):
    assert rules.is_vm_propagation( created_by, origin ) is expected


def test_the_copier_stamp_is_the_shape_the_rule_matches():
    assert COPIER == "mr radio (vm-propagator)"
    assert rules.is_vm_propagation( COPIER, ORIGIN )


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


@pytest.mark.parametrize( "created_by, origin", [
    ( COPIER, None ),
    ( WORKER, ORIGIN ),
] )
def test_p0_without_both_halves_of_the_claim_is_still_refused_403( settings, repo, created_by, origin ):  # noqa: F811
    r = create( created_by=created_by, origin_ref=origin, priority="P0" )
    assert r.status_code == 403, r.text
    assert not repo.create_item.called


def test_a_copied_row_skips_a_ratio_gate_that_refuses_everyone_else( settings, full_window ):
    refused = create( created_by=WORKER, priority="P5" )
    assert refused.status_code == 422, refused.text
    assert not full_window.create_item.called, "positive control: the gate does refuse an ordinary create"
    copied = create( created_by=COPIER, origin_ref=ORIGIN, priority="P5" )
    assert copied.status_code == 201, copied.text
