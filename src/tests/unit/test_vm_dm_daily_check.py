"""
The daily dev-to-VM message check: a refusal back within five minutes, or an alert.

The servers are `tests.helpers.dm_relay_fakes.FakeServer`, which run the real DM route code, and the
real relay pass carries the probe. No test opens a socket, runs gcloud or sleeps.
"""
import io
import json
import pathlib
from datetime import datetime, timezone
from types import SimpleNamespace

import pytest

from cosa.rest.dm_address import read_relay_entry
from lupin_mcp import vm_dm_daily_check as check
from lupin_mcp import vm_dm_relay as relay
from tests.helpers.dm_relay_fakes import TAG, FakeServer

NOW  = datetime( 2026, 12, 9, 15, 30, 0, tzinfo=timezone.utc )
ROOT = pathlib.Path( __file__ ).parents[ 3 ]


@pytest.fixture( autouse=True )
def _no_tutor( monkeypatch ):
    """The tutor calls a model."""
    from cosa.rest.routers import dm
    monkeypatch.setattr( dm, "_apply_dm_tutor", lambda text: ( text, None ) )


class World:
    """Both hosts, the relay's state file, a clock that sleep advances, and the alerts sent."""

    def __init__( self, tmp_path ):
        self.dev      = FakeServer( "dev", "test-vm", { "mr radio": "aaaaaaaa-1111-1111-1111-111111111111" } )
        self.vm       = FakeServer( "test-vm", "dev", { "maria": "cccccccc-3333-3333-3333-333333333333" } )
        self.path     = str( tmp_path / "state.json" )
        self.tmp      = tmp_path
        self.states   = [ "RUNNING" ]      # what vm-status answers, one per ask; the last repeats
        self.relaying = True
        self.vm_up    = True
        self.seconds  = 0.0
        self.alerts   = [ ]
        self.arrives  = True
        self.out      = io.StringIO()

    def call( self, server, method, path, params=None, payload=None ):
        return { "vm": self.vm }.get( server[ 0 ], self.dev ).call( method, path, params, payload )

    def sleep( self, seconds ):
        self.seconds += seconds
        if not self.relaying: return
        hosts = { "dev": ( "dev", "k" ), "test-vm": ( "vm", "k" ) if self.vm_up else None }
        relay.run_pass( hosts, None if self.vm_up else "test-vm cannot be reached", self.path,
                        lambda session, ids: set(), TAG, NOW, io.StringIO(), self.call )

    def runner( self, args, **kwargs ):
        assert args[ 1 ] == "vm-status", args
        word = self.states.pop( 0 ) if len( self.states ) > 1 else self.states[ 0 ]
        return SimpleNamespace( returncode=0, stdout=f"{word}\n", stderr="" )

    def notify( self, message, abstract, **kwargs ):
        self.alerts.append( ( message, abstract, kwargs ) )
        return self.arrives

    def main( self, **seams ):
        seams = { "dev_key": "k", "environ": { "LUPIN_GCP_PROJECT_ID": "p", "LUPIN_ROOT": str( self.tmp ) },
                  "entry_fn": lambda message_id: read_relay_entry( message_id, self.path ), **seams }
        return check.main( [ ], out=self.out, call=self.call, runner=self.runner, notify=self.notify,
                           sleep=self.sleep, clock=lambda: self.seconds, **seams )

    def probes( self ):
        return [ p for path, p in self.dev.posts if p.get( "recipient_persona" ) == check.ADDRESS ]


@pytest.fixture
def world( tmp_path ):
    return World( tmp_path )


def _only_alert( world ):
    assert len( world.alerts ) == 1, world.alerts
    message, abstract, kwargs = world.alerts[ 0 ]
    assert kwargs[ "job" ] == check.JOB and kwargs[ "priority" ] == "high" and len( message ) <= 500
    return message


def test_the_vms_refusal_coming_back_is_a_silent_pass_with_one_log_line( world ):
    assert world.main() == check.EXIT_PASS
    assert world.alerts == [ ] and len( world.probes() ) == 1
    assert world.out.getvalue().count( "\n" ) == 1 and "pass" in world.out.getvalue()
    assert "recipient_not_found; seats there: maria" in world.out.getvalue()
    assert world.seconds < check.WAIT_SECONDS


def test_a_send_the_dev_server_refuses_alerts_with_the_refusal( world ):
    world.dev.fail[ "/api/dm/send" ] = ( 422, { "detail": { "error": "unknown_host_label" } } )
    assert world.main() == check.EXIT_TOLD
    message = _only_alert( world )
    assert "send was refused on dev" in message and "422" in message and "unknown_host_label" in message
    assert world.seconds == 0


@pytest.mark.parametrize( "answer, words", [
    ( ( None, { "error": "URLError: refused" } ), "URLError: refused" ),
    ( ( 500, { "detail": "Internal Server Error" } ), "500" ),
] )
def test_a_send_with_no_usable_answer_alerts_as_a_failed_send( world, answer, words ):
    world.dev.fail[ "/api/dm/send" ] = answer
    assert world.main() == check.EXIT_TOLD
    message = _only_alert( world )
    assert "send was refused on dev" in message and words in message


def test_a_host_with_no_dev_key_alerts_and_sends_nothing( world, monkeypatch ):
    monkeypatch.setattr( check, "load_outbound_api_key", lambda: None )
    assert world.main( dev_key=None ) == check.EXIT_TOLD
    assert "send was refused on dev" in _only_alert( world ) and world.dev.posts == [ ]


def test_the_dev_key_is_the_outbound_key_when_none_is_given( world, monkeypatch ):
    monkeypatch.setattr( check, "load_outbound_api_key", lambda: "loaded" )
    assert world.main( dev_key=None ) == check.EXIT_PASS


def test_a_relay_that_never_takes_the_probe_alerts_as_still_pending( world ):
    world.relaying = False
    assert world.main() == check.EXIT_TOLD
    message = _only_alert( world )
    assert "still pending" in message and "has not picked it up" in message
    assert world.seconds >= check.WAIT_SECONDS


def test_a_probe_the_relay_holds_but_cannot_carry_alerts_as_still_pending( world ):
    world.vm_up = False
    assert world.main() == check.EXIT_TOLD
    message = _only_alert( world )
    assert "still pending" in message and "has not sent it to the VM" in message


def test_a_probe_carried_with_no_answer_back_alerts_as_no_answer( world ):
    world.vm.fail[ "/api/dm/send" ] = ( 500, { "detail": "boom" } )
    assert world.main() == check.EXIT_TOLD
    message = _only_alert( world )
    assert "carried to the VM" in message and "no answer" in message and "still pending" not in message


def test_a_vm_that_stores_the_probe_for_a_seat_alerts( world ):
    world.vm.seats[ check.NAME ] = "dddddddd-4444-4444-4444-444444444444"
    assert world.main() == check.EXIT_TOLD
    assert "stored it for a seat" in _only_alert( world )


def test_a_refusal_for_any_other_reason_alerts_with_that_reason( world ):
    world.vm.fail[ "/api/dm/send" ] = ( 422, { "detail": { "error": "cross_host_addressing_off" } } )
    assert world.main() == check.EXIT_TOLD
    message = _only_alert( world )
    assert "wrong reason" in message and "cross_host_addressing_off" in message


def test_a_stopped_vm_is_reported_as_off_and_nothing_is_sent( world ):
    world.states = [ "TERMINATED" ]
    assert world.main() == check.EXIT_VM_OFF
    assert world.alerts == [ ] and world.dev.posts == [ ] and "VM off" in world.out.getvalue()


def test_a_vm_that_stops_during_the_wait_is_reported_as_off( world ):
    world.states, world.vm_up = [ "RUNNING", "SUSPENDED" ], False
    assert world.main() == check.EXIT_VM_OFF
    assert world.alerts == [ ] and "VM off" in world.out.getvalue()


def test_a_vm_whose_state_cannot_be_read_is_still_tested( world ):
    world.relaying = False
    assert world.main( environ={ "LUPIN_ROOT": str( world.tmp ) } ) == check.EXIT_TOLD
    assert "still pending" in _only_alert( world ) and len( world.probes() ) == 1


def test_an_alert_that_does_not_arrive_has_its_own_exit_code( world ):
    world.relaying, world.arrives = False, False
    assert world.main() == check.EXIT_ALERT_LOST
    assert "the alert did not arrive" in world.out.getvalue()


def test_the_defaults_read_the_relays_own_state_file_and_the_process_environment( world, monkeypatch ):
    monkeypatch.setattr( check, "relay_state_path", lambda root=None: world.path )
    monkeypatch.setenv( "LUPIN_GCP_PROJECT_ID", "p" )
    monkeypatch.setattr( "sys.stdout", world.out )
    code = check.main( [ ], call=world.call, runner=world.runner, notify=world.notify, sleep=world.sleep,
                       clock=lambda: world.seconds, dev_key="k" )
    assert code == check.EXIT_PASS and "pass" in world.out.getvalue()


def test_the_job_is_registered_daily_at_half_past_ten_and_ships_switched_off():
    jobs  = json.loads( ( ROOT / "src/conf/job-registry.json" ).read_text() )[ "jobs" ]
    entry = next( j for j in jobs if j[ "job" ] == check.JOB )
    assert entry[ "schedule" ] == [ { "cron": "30 10 * * *" } ]
    assert entry[ "run" ][ "argv" ] == [ "{python}", "-m", "lupin_mcp.vm_dm_daily_check" ]
    assert entry[ "clean_exit_codes" ] == [ check.EXIT_PASS, check.EXIT_VM_OFF ]
    assert entry[ "cron_managed" ] is True
    ini = ( ROOT / "src/conf/lupin-app.ini" ).read_text()
    assert [ line.split( "=" )[ 1 ].strip() for line in ini.splitlines() if line.startswith( entry[ "enabled_key" ] ) ] == [ "false" ]
