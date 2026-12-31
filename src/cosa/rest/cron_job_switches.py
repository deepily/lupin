"""
The on/off switch of each scheduled job: where it lives, how it is read and written.

Each job in `src/conf/job-registry.json` has one key in the main configuration file,
`cron job <job> enabled`. The job reads it at its next start (lupin_mcp.job_run). This module
reads the key fresh from disk on every call, because the configuration manager is a
process-lifetime singleton and would keep a stale value.

`write_switch` and `reapply_flips` are the only functions in source that write one of these keys.
The router `cosa.rest.routers.cron_jobs` is the only caller of `write_switch`, and a census test in
the unit tier fails on any other writer.

A small record file beside the write lock says who flipped each switch, when and to what. The
switch itself is the key in the configuration file.

A server whose block sets `switch flips stay in server section` keeps its flips in its own section,
never in a shared one. A deploy replaces that server's file, so the deploy then runs
`python -m cosa.rest.cron_job_switches reapply`, which writes the recorded flips back.
"""
import argparse
import datetime
import os
import sys

from typing import Any, Dict, List, Optional

from cosa.rest import job_registry
from cosa.rest.job_cron import entry_label
from cosa.utils import atomic_json
import cosa.utils.util as cu
from lupin_mcp import config_write_lock, fleet_cap_ini_io, fleet_size_cap
from lupin_mcp.cron_switch_read import read_switch, switch_key

INI_OVERRIDE_ENV  = "LUPIN_CRON_SWITCH_INI"
STATE_FILENAME    = "cron-job-switches-state.json"
EVENT_NAME        = "cron_job_switch_changed"
OWN_SECTION_KEY   = "switch flips stay in server section"


def ini_path() -> str:
    """
    The configuration file the switches are read from and written to.

    Ensures:
        - returns the env override when it is set, so tests never touch the live file
        - otherwise returns the main checkout's file, the one the cron jobs read, so a seat in a
          worktree never reads or edits its own tracked copy
    """
    return fleet_size_cap.main_checkout_ini_path( INI_OVERRIDE_ENV )


def state_path() -> str:
    """
    The file that records who flipped each switch and when.

    Ensures:
        - sits beside the override file when the file is overridden, so a test never rewrites the real record
        - otherwise lives in the folder that holds the write lock
    """
    override = os.environ.get( INI_OVERRIDE_ENV )
    if override:
        return f"{override}.cron-state.json"
    return os.path.join( config_write_lock.lock_dir(), STATE_FILENAME )


def read_enabled( job: str ) -> Optional[ bool ]:
    """
    Read one job's switch fresh from the configuration file.

    Requires:
        - job is a registry job id

    Ensures:
        - returns what `lupin_mcp.cron_switch_read.read_switch` returns for the configuration file:
          True or False, or None when the key is absent, defined twice, unreadable or holds anything
          else. The row then shows the switch as unknown, never as on
        - never raises
    """
    return read_switch( ini_path(), job )


def read_attribution() -> Dict[ str, Any ]:
    """
    The record of who flipped which switch.

    Ensures:
        - returns { job: { "on", "at", "by", "section" } }, section absent in an older entry
        - returns {} when the file is missing, is not valid JSON, or is not an object
        - never raises
    """
    return atomic_json.load_json_dict( state_path() )


def own_section() -> Optional[ str ]:
    """
    The section this server keeps its own flips in, or None when it writes the line it reads.

    Ensures:
        - returns the active block's name when the configuration file sets OWN_SECTION_KEY true for it
        - returns None otherwise, including when the file cannot be read
    """
    value = fleet_cap_ini_io.read_value_from_disk( ini_path(), OWN_SECTION_KEY )
    return fleet_cap_ini_io.active_block() if value == "true" else None


def _write_attribution( job: str, on: bool, who: str, moment: datetime.datetime, section: str, base: Optional[ bool ] = None ) -> None:
    """
    Replace the attribution file with one more entry.

    Ensures:
        - the file is replaced atomically, holding every earlier job's entry too
        - base, when given, is stored: the value the switch had before any flip recorded here

    Raises:
        - OSError when the folder or the file cannot be written
    """
    record      = read_attribution()
    record[ job ] = { "on": bool( on ), "at": moment.astimezone().isoformat(), "by": who, "section": section }
    if base is not None: record[ job ][ "base" ] = base
    atomic_json.write_json_atomic( state_path(), record, fsync=True )


def write_switch( job: str, on: bool, who: str, now: Optional[ datetime.datetime ] = None ) -> None:
    """
    Flip one job's switch. The only writer of a `cron job <job> enabled` key.

    Requires:
        - job is a registry job id the caller has already checked
        - who is the administrator's email or user id

    Ensures:
        - the key is located before anything is written, so a key the file lacks or defines twice
          is refused with nothing written: the record file is left as it was
        - then the attribution record is written and the configuration file second, so a failed
          second write (an OS error) leaves a record that disagrees with the file
        - a key the file lacks is refused, not invented
        - on a server with an own section, the value is written there, adding the line if it has none, so a
          shared section is never edited; the record also keeps the value the switch had before the flips

    Raises:
        - fleet_cap_ini_io.KeyNotFound when the file has no such key
        - fleet_cap_ini_io.KeyDefinedTwice when the file defines it twice
        - OSError when either file cannot be written
    """
    moment = now if now is not None else datetime.datetime.now( datetime.timezone.utc )
    definition = fleet_cap_ini_io.locate_key( ini_path(), switch_key( job ) )
    section    = own_section()
    if section is None:
        _write_attribution( job, on, who, moment, definition.section )
        fleet_cap_ini_io.write_bool_to_disk( ini_path(), switch_key( job ), on )
        return
    before = read_enabled( job )
    noted  = read_attribution().get( job ) or {}
    base   = noted[ "base" ] if "base" in noted and noted.get( "on" ) is before else before      # the file still holds the last flip
    _write_attribution( job, on, who, moment, section, base )
    fleet_cap_ini_io.write_bool_in_section( ini_path(), switch_key( job ), section, on )


def reapply_flips( jobs: set ) -> List[ str ]:
    """
    After a deploy, write this server's recorded flips back into its own section.

    Requires:
        - jobs holds the registry's job ids

    Ensures:
        - returns one line per recorded flip, saying what was done with it, or one line saying why none were
        - on a server with no own section, nothing is written
        - a flip the file already agrees with, an unknown job and a job with no switch are not written
        - a line starts with `WARNING` when the flip overrides a value that changed since the flip, or
          one whose earlier value was not recorded
        - who flipped what is never changed, so every later deploy applies the same flips
        - a flip the deployed file already agrees with takes that value as its base, so a later change in git warns

    Raises:
        - fleet_cap_ini_io.KeyNotFound or KeyDefinedTwice for a section that cannot be written
        - OSError when the file or the record cannot be written
    """
    section = own_section()
    if section is None: return [ f"nothing to re-apply: `{OWN_SECTION_KEY}` is not true for {fleet_cap_ini_io.active_block()}" ]
    lines = []
    word  = { True: "on", False: "off" }
    record = read_attribution()
    agreed = False
    for job, noted in sorted( record.items() ):
        on  = noted.get( "on" ) is True
        now = read_enabled( job ) if job in jobs else None
        if now is None:
            lines.append( f"skipped {job}: no such job or no readable switch" )
        elif now is on:
            lines.append( f"kept {job}: {word[ on ]}, the file already says so" )
            if noted.get( "base" ) is not on:
                noted[ "base" ] = on
                agreed          = True
        else:
            fleet_cap_ini_io.write_bool_in_section( ini_path(), switch_key( job ), section, on )
            said = f"re-applied {job}: {word[ on ]} in [{section}], flipped {noted.get( 'at' )}"
            if noted.get( "base" ) is not now: said = f"WARNING {said}; it overrides the deployed value {word[ now ]}, which may be newer than the flip"
            lines.append( said )
    if agreed: atomic_json.write_json_atomic( state_path(), record, fsync=True )
    return lines or [ "nothing to re-apply: no flips are recorded" ]


def drift_is_flips( committed: str ) -> bool:
    """
    Say whether the file differs from its committed text only by this server's recorded flips.

    Requires:
        - committed is the configuration file's text as git holds it

    Ensures:
        - True only when the two texts differ, every difference is a recorded job's switch line in this
          server's own section, and each such line that changed says what the record says
        - False on a server with no own section, for a recorded line that was removed or written twice,
          and for two identical texts, where whatever git reports is not a flip

    Raises:
        - OSError when the file cannot be read
    """
    section = own_section()
    with open( ini_path(), "r", encoding="utf-8" ) as handle: current = handle.read()
    if section is None or current == committed: return False
    wanted = { switch_key( job ): "true" if noted.get( "on" ) is True else "false" for job, noted in read_attribution().items() }

    def split( text ):
        """Ensures: returns ( every other line, recorded key -> its lines in the own section )."""
        rest, mine, inside = [], {}, False
        for line in text.split( "\n" ):
            if line.startswith( "[" ): inside = line.strip() == f"[{section}]"
            key = line.split( "=", 1 )[ 0 ].strip()
            if inside and "=" in line and key in wanted: mine.setdefault( key, [] ).append( line )
            else: rest.append( line )
        return rest, mine

    rest_before, before = split( committed )
    rest_now, now       = split( current )
    if rest_before != rest_now or not set( before ) <= set( now ): return False
    return all( len( lines ) == 1 and ( lines == before.get( key ) or lines[ 0 ].split( "=", 1 )[ 1 ].strip() == wanted[ key ] ) for key, lines in now.items() )


def main( argv=None, out=None, committed=None ) -> int:
    """
    Command line in the app container: `reapply` (deploy) or `explains-drift` (preflight).

    Ensures:
        - reapply prints each line reapply_flips returns and returns 0
        - explains-drift reads the committed file from standard input and returns 0 when drift_is_flips
          says yes, 1 otherwise
        - returns 1 with the cause printed when the file or the registry cannot be read or written

    Raises:
        - SystemExit from argparse for a bad argument
    """
    out    = out if out is not None else sys.stdout
    parser = argparse.ArgumentParser( description="Re-apply this server's recorded switch flips, or say whether they explain the file's changes." )
    parser.add_argument( "command", choices=( "reapply", "explains-drift" ) )
    command = parser.parse_args( argv ).command
    try:
        if command == "explains-drift":
            return 0 if drift_is_flips( committed if committed is not None else sys.stdin.read() ) else 1
        jobs = { entry[ "job" ] for entry in job_registry.load_registry( cu.get_project_root() )[ "jobs" ] }
        for line in reapply_flips( jobs ): out.write( f"switch flips: {line}\n" )
    except ( OSError, ValueError, fleet_cap_ini_io.KeyNotFound, fleet_cap_ini_io.KeyDefinedTwice ) as e:
        out.write( f"switch flips: FAILED, {e}\n" )
        return 1
    return 0


JOB_RUN_READER = "lupin_mcp.job_run:switched_on"     # the switch_reader of a job whose cron line runs through cron-job.sh but is not generated here


def is_honoured( entry: Dict[ str, Any ] ) -> bool:
    """
    Whether the job reads its switch at run time.

    Requires:
        - entry is a registry job

    Ensures:
        - returns True for a job with `cron_managed` true: it runs through lupin_mcp.job_run,
          which reads the switch before every run
        - returns True for a job whose entry has an `enabled_key` and names its reader in
          `switch_reader`: a loop that checks a `TickSwitch` at the start of every tick. The
          census test `test_every_scheduled_job_reads_its_switch` checks that the named
          symbol exists and calls `.allowed(`, so the field is a checked claim
        - returns False for every other job: its switch would change a line nothing reads
    """
    if entry.get( "cron_managed" ) is True: return True
    reader = entry.get( "switch_reader" )
    return bool( entry.get( "enabled_key" ) ) and isinstance( reader, str ) and bool( reader.strip() )


def build_row( entry: Dict[ str, Any ], attribution: Dict[ str, Any ] ) -> Dict[ str, Any ]:
    """
    One row for the accordion, with the switch read fresh from the file.

    Requires:
        - entry is a registry job
        - attribution is what `read_attribution` returned

    Ensures:
        - returns { job, title, description, schedule, key, enabled, honoured, drift, last_changed_by, last_changed_at,
          reads, alarm, inside }
        - reads is "run" for a job job_run starts (cron_managed, or naming JOB_RUN_READER), "tick" for a
          loop that checks a TickSwitch, and None
          for a job that does not read its switch
        - alarm is True only for a registry entry with `"alarm": true`: a job whose being off silences
          what would report it, so the client asks for confirmation before turning it off
        - inside names the job whose tick this one runs in (the janitor runs inside fleet-arbiter's),
          or None
        - enabled is True, False, or None when the file does not say
        - honoured is computed from the registry by `is_honoured`, never typed by hand
        - drift is true only when enabled is known, a record exists and the record disagrees with
          the file: the file was edited outside the endpoint. A job never flipped has drift false
        - the attribution is shown only when it agrees with the file; a record that disagrees
          (the file was edited by hand) shows as unknown rather than naming the wrong person
    """
    job     = entry[ "job" ]
    enabled = read_enabled( job )
    noted   = attribution.get( job )
    known   = isinstance( noted, dict ) and enabled is not None
    agrees  = known and noted.get( "on" ) is enabled
    return {
        "job"             : job,
        "title"           : entry[ "title" ],
        "description"     : entry[ "description" ],
        "schedule"        : "; ".join( entry_label( e ) for e in entry.get( "schedule", [] ) ) or "not scheduled",
        "key"             : switch_key( job ),
        "enabled"         : enabled,
        "honoured"        : is_honoured( entry ),
        "drift"           : known and not agrees,
        "last_changed_by" : noted.get( "by" ) if agrees else None,
        "last_changed_at" : noted.get( "at" ) if agrees else None,
        "reads"           : ( "run" if entry.get( "cron_managed" ) is True or entry.get( "switch_reader" ) == JOB_RUN_READER else "tick" ) if is_honoured( entry ) else None,
        "alarm"           : entry.get( "alarm" ) is True,
        "inside"          : entry.get( "inside" ) if isinstance( entry.get( "inside" ), str ) else None,
    }


def build_rows( registry_jobs: List[ Dict[ str, Any ] ] ) -> List[ Dict[ str, Any ] ]:
    """
    A row per registry job, in registry order.

    Requires:
        - registry_jobs is the `jobs` list `load_registry` returns

    Ensures:
        - reads the attribution file once and every switch fresh from the configuration file
    """
    attribution = read_attribution()
    return [ build_row( entry, attribution ) for entry in registry_jobs ]


if __name__ == "__main__":  # pragma: no cover - thin process entry, main() is tested
    sys.exit( main() )
