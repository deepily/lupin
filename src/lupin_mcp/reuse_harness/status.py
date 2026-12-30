"""
The status port of the run harness: one small JSON file that says how a run is doing now.

The queue job that shows a run on its card reads <status dir>/<run id>.json and writes nothing to it.
The file is replaced whole at each poll of the seats and at each change of phase, so a reader never sees half of one.
It names the arm by its blind label only, as the log does.
A status that cannot be written is reported on standard error and never stops the run.
"""
import os
import sys

from cosa.utils.atomic_json import write_json_atomic
from lupin_mcp.reuse_harness import measure

PHASE_PREPARING     = "preparing"
PHASE_PROVING_ARM   = "proving_arm"
PHASE_WORKING       = "working"
PHASE_TESTING       = "testing"
PHASE_FINAL_TESTING = "final_testing"
PHASE_CLOSING       = "closing"
PHASE_FINISHED      = "finished"
PHASE_FAILED        = "failed"


class NoStatus:
    """The status port of a run that writes no status file: every call does nothing."""

    def phase( self, name, **fields ):
        """Ignore a change of phase."""

    def update( self, **fields ):
        """Ignore new figures."""

    def start_clock( self, started ):
        """Ignore the moment the run's clock started."""


class RunStatus( NoStatus ):
    """Keeps the figures of one run and writes them to its status file."""

    def __init__( self, status_dir, run_id, arm_label, clock ):
        """
        Remember where the status goes.

        Requires:
            - status_dir exists; run_id is the run's id and arm_label its blind label
            - clock.now() returns the current timezone-aware moment and clock.zone names the zone working days are counted in

        Ensures:
            - nothing is written yet
        """
        self.path    = os.path.join( status_dir, f"{run_id}.json" )
        self.clock   = clock
        self.started = None
        self.fields  = { "run" : run_id, "arm_label" : arm_label, "phase" : None, "phase_since" : None, "slice" : 0, "live_seats" : 0,
                         "seat_hours" : 0.0, "working_days" : None, "tests" : None, "tokens" : None, "stop" : None, "error" : None }

    def phase( self, name, **fields ):
        """
        Enter a phase and write the file.

        Requires:
            - name is one of the PHASE_ constants; fields are figures as update takes them

        Ensures:
            - the file holds the phase and phase_since, the moment it was entered
        """
        self.fields.update( phase=name, phase_since=self.clock.now().isoformat() )
        self.update( **fields )

    def update( self, **fields ):
        """
        Take new figures and write the file.

        Requires:
            - fields are JSON values under keys the file already has

        Ensures:
            - the file is replaced in one rename and holds every key, written_at the moment of this write
            - once the clock has started, working_days counts from then to now
            - a file that cannot be written is reported on standard error; nothing is raised for it

        Raises:
            - KeyError for a key the file does not have, so a mistyped figure is not dropped unseen
        """
        unknown = sorted( set( fields ) - set( self.fields ) )
        if unknown: raise KeyError( f"the status file has no key {unknown}" )
        self.fields.update( fields )
        now = self.clock.now()
        if self.started is not None: self.fields[ "working_days" ] = measure.working_days( self.started, now, self.clock.zone )
        try:
            write_json_atomic( self.path, dict( self.fields, written_at=now.isoformat() ) )
        except OSError as error:
            print( f"status file not written: {error}", file=sys.stderr )

    def start_clock( self, started ):
        """Keep the moment the run's clock started, which working days count from."""
        self.started = started
