"""
Guard for row 730b33f2 item 3 — the sweep must be IN `crontab -l`, not just in a file.

🔴 WHY THIS EXISTS, AND WHY THE FILE-BASED GUARD BESIDE IT IS NOT ENOUGH.
`test_a_cron_entry_fires_inside_the_hosts_waking_hours.py` opens
`src/scripts/disk-hygiene.crontab` and asserts what that FILE says. It will stay
green forever with nothing installed on the host. A `.crontab` file is a document
PROPOSING a crontab entry; the row's item 3 asks for a scheduled sweep, and until
the line is in `crontab -l`, io/tmp/ is io/write-ups/ with a shorter name — which
the sweep script's own header names as the exact failure it exists to prevent.

The file itself already carried the warning three lines above the new entry
("⚠️ A .crontab FILE IS NOT AN INSTALLED SWEEP… verify with `crontab -l | grep
sweep-io-tmp`"). The warning was right and the test checked the other thing.
Caught by Rachel 🕊️ in review, 2026-09-26. A doc that is half machine-checked is
the worst of both: the checked half earns trust the unchecked half then spends.

AND IT IS NOT HYPOTHETICAL FOR THE NEIGHBOURS EITHER. Rachel measured that the two
Sunday disk-hygiene entries HAVE been in `crontab -l` since 2026-08-23 and have
still never run — their log files do not exist and 03:00 falls outside every
recent boot. So "installed" and "running" are two different claims, and this file
only makes the first. The second is the schedule guard's job.

⚠️ EXPECTED TO BE RED UNTIL SOMEONE INSTALLS IT. Whoever merges runs the install
line at the top of src/scripts/disk-hygiene.crontab. This test going green IS the
receipt that it happened; that is the point of writing it rather than trusting a
step in a hand-off message.

THE INSTRUMENT IS CONTROLLED. Every case first proves `crontab -l` returned a
listing it can see entries in, by finding a line known to be present. A grep over
an empty or unreadable listing returns zero for the same reason a genuinely
missing entry does, and reporting one as the other is the failure this project has
already paid for twice today.

The sweep now runs through generated `cron-job.sh io-tmp-sweep` lines.
These cases match the job name and tag, and read `--apply` from the registry.

VENUE: :7999. Reads the invoking user's crontab, writes nothing, sub-second.
"""

import json
import os
import shutil
import subprocess

import pytest

import cosa.utils.util as cu
from cosa.rest.job_registry import CATCH_UP_FLAG, crontab_schedule

# A line known to be in this host's crontab, used ONLY as a positive control.
# If it ever goes away, these tests skip loudly rather than passing or failing on
# an instrument nobody has watched work.
CONTROL_NEEDLE = "context-pressure-tick.sh"

SWEEP_JOB      = "io-tmp-sweep"
SWEEP_SCRIPT   = "src/scripts/sweep-io-tmp.sh"
INSTALL_HINT   = "Install (a person, from the main checkout): python -m lupin_mcp.cron_generate --install"


def _sweep_job():
    """
    The io/tmp sweep's row in the shipped job registry.

    Ensures:
        - returns the registry dict whose "job" is SWEEP_JOB
        - fails the test when the registry has no such job, since every case below reads it
    """
    path = os.path.join( cu.get_project_root(), "src/conf/job-registry.json" )
    with open( path ) as handle: jobs = json.load( handle )[ "jobs" ]
    found = [ job for job in jobs if job[ "job" ] == SWEEP_JOB ]
    assert len( found ) == 1, f"expected exactly one {SWEEP_JOB!r} job in {path}, found {len( found )}"
    return found[ 0 ]


def _crontab_lines():
    """
    Return the invoking user's crontab as a list of lines.

    Ensures:
        - returns [] when crontab is absent from PATH or exits non-zero
    """
    if shutil.which( "crontab" ) is None: return []
    result = subprocess.run( [ "crontab", "-l" ], capture_output=True, text=True, timeout=60 )
    if result.returncode != 0: return []
    return result.stdout.splitlines()


def _sweep_lines( lines, trigger ):
    """
    The uncommented generated sweep lines for one trigger.

    Requires:
        - lines is a crontab listing; trigger is "cron" or "boot"
    Ensures:
        - returns the lines that run cron-job.sh with the sweep job and that trigger and end with the job's cron_tag
    """
    job = _sweep_job()
    return [
        ln for ln in lines
        if not ln.lstrip().startswith( "#" )
        and f"cron-job.sh {job[ 'job' ]} {trigger}" in ln
        and ln.rstrip().endswith( f"# {job[ 'cron_tag' ]}" )
    ]


def _daily_hours( lines ):
    """
    The hours the daily sweep line fires at.

    The hours come from job_registry.crontab_schedule, the same reading the jobs page makes. It leaves out
    the hourly catch-up line, whose hour field is a range such as 0-18,20-23, so no range is parsed here.

    Requires:
        - lines is a crontab listing
    Ensures:
        - returns one hour per five-field line tagged with the sweep's cron_tag, in listing order
        - the catch-up line and the @reboot line add no hour
    """
    schedule = crontab_schedule( "\n".join( lines ), _sweep_job()[ "cron_tag" ] )
    return [ int( entry[ "cron" ].split()[ 1 ] ) for entry in schedule if "cron" in entry ]


@pytest.fixture( scope="module" )
def crontab_listing():
    """
    The listing, with the instrument proven before anything is concluded from it.

    Ensures:
        - returns the full list of lines
        - SKIPS (never passes, never fails) when the control line is absent, because
          a zero from a listing we cannot read says nothing about the sweep
    """
    lines = _crontab_lines()
    if not any( CONTROL_NEEDLE in ln for ln in lines ):
        pytest.skip(
            f"positive control {CONTROL_NEEDLE!r} not found in `crontab -l` "
            f"({len( lines )} lines read) — the instrument is not proven, so a zero "
            "for the sweep would be a silence rather than a measurement"
        )
    return lines


def test_the_sweep_is_actually_in_the_users_crontab( crontab_listing ):
    hits = _sweep_lines( crontab_listing, "cron" )
    assert hits, (
        f"row 730b33f2 item 3 is NOT satisfied: no uncommented `cron-job.sh {SWEEP_JOB} cron` "
        "line in `crontab -l`. The registry proposing the job is not the job installed — "
        "until it is, io/tmp/ never clears and the folder is io/write-ups/ with a shorter name.\n"
        + INSTALL_HINT
    )


def test_the_registry_runs_the_sweep_with_apply():
    """
    Check the registry runs the sweep script with --apply.

    The installed line runs cron-job.sh, which reads this argv at run time.
    Without --apply the sweep would only dry-run.
    """
    argv = _sweep_job()[ "run" ][ "argv" ]
    assert argv[ 0 ].endswith( SWEEP_SCRIPT ), f"the {SWEEP_JOB} job no longer runs {SWEEP_SCRIPT}: {argv!r}"
    assert "--apply" in argv[ 1: ], f"the {SWEEP_JOB} job's argv has no --apply, so it can only ever dry-run: {argv!r}"


def test_the_installed_daily_line_is_not_in_the_dead_window( crontab_listing ):
    """
    The schedule guard next door asserts this about a FILE. What runs is what is
    installed, and the two can differ by exactly one stale install.
    """
    if not _sweep_lines( crontab_listing, "cron" ): pytest.skip( "covered by test_the_sweep_is_actually_in_the_users_crontab" )
    hours = _daily_hours( crontab_listing )
    assert hours, f"only catch-up lines carry the sweep; no daily line without {CATCH_UP_FLAG} is installed"
    for hour in hours:
        assert 19 <= hour <= 20, (
            f"the installed sweep fires at {hour}:00, outside the host's observed waking "
            f"hours (19:00-20:59, latest boot start 18:12, earliest completed-boot end "
            f"20:13, measured 2026-09-26 over 20 boots). It will not run late; it will not run."
        )


def test_a_catch_up_line_with_an_hour_range_is_never_read_as_the_daily_hour():
    """
    Check a listing holding the hourly catch-up line gives the daily hour alone and does not crash.

    The catch-up hour field 0-18,20-23 is not a number; reading it as one raised ValueError.
    """
    job       = _sweep_job()
    tail      = f">> /tmp/sweep.log 2>&1 # {job[ 'cron_tag' ]}"
    daily     = f"0 19 * * * /x/src/scripts/cron-job.sh {job[ 'job' ]} cron {tail}"
    catch_up  = f"0 0-18,20-23 * * * /x/src/scripts/cron-job.sh {job[ 'job' ]} cron {CATCH_UP_FLAG} 24 {tail}"
    assert _daily_hours( [ daily, catch_up ] ) == [ 19 ]
    assert _daily_hours( [ catch_up ] ) == []
    assert len( _sweep_lines( [ daily, catch_up ], "cron" ) ) == 2, "the catch-up line is still a sweep line, only not the daily one"


def test_the_reboot_catch_up_arm_is_installed_too( crontab_listing ):
    hits = [ ln for ln in _sweep_lines( crontab_listing, "boot" ) if ln.startswith( "@reboot" ) ]
    assert hits, (
        "the @reboot catch-up arm is not installed — a day the host is down at 19:00 then "
        "skips a whole cycle instead of sweeping at the next power-on\n" + INSTALL_HINT
    )


def test_the_line_matcher_finds_nothing_when_the_sweep_is_absent( crontab_listing ):
    """
    Check the matcher finds the sweep in the real listing and nothing once it is removed.

    A matcher that answers the same either way cannot tell installed from absent.
    """
    tag      = f"# {_sweep_job()[ 'cron_tag' ]}"
    assert _sweep_lines( crontab_listing, "cron" ), "the real listing yields no hits, so this control proves nothing"
    stripped = [ ln for ln in crontab_listing if not ln.rstrip().endswith( tag ) ]
    assert _sweep_lines( stripped, "cron" ) == []
    assert _sweep_lines( stripped, "boot" ) == []
    commented = [ "# " + ln if ln.rstrip().endswith( tag ) else ln for ln in crontab_listing ]
    assert _sweep_lines( commented, "cron" ) == [], "a commented-out sweep line must not count as installed"
