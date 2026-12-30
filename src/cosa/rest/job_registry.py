"""
The job registry, and the run-time overrides of two of its numbers.

`src/conf/job-registry.json` is edited by a person in a reviewed commit. A job that is dead cannot rewrite its own
promise, so "missed" is measured against this file. The notification interval and the grace period of each job
can be changed without a code change or a restart. A small overrides file is read on every request and wins
over the registry. Design: planning-is-prompting src/rnd/2026.11.07-background-job-reporting-format.md sections 1.2, 11.1, 12.4.
"""
import json
import pathlib
import re

from cosa.agents.dm_tutor.sentences import count_sentences
from cosa.repo import code_health_settings as chs
from cosa.utils.atomic_json import load_json_dict
from lupin_cli.claude_code.hooks.lib.heartbeat_hold import fleet_data_root

REGISTRY_SCHEMA  = "job-registry/1"
REGISTRY_FILE    = "src/conf/job-registry.json"
OVERRIDES_FILE   = "io/jobs/registry-overrides.json"
TUNABLE          = ( "grace_minutes", "notify_interval_minutes" )
SCHEDULE_KEYS    = ( "cron", "after_boot_seconds", "every_seconds" )
PERSONA_OWNER    = re.compile( r"^[a-z][a-z0-9-]*$" )                  # a seat name or "rick", never a role label such as "manager on duty"
MAX_SENTENCES    = 3
WRAPPER_LOCK     = "job-run.lock"                                      # lupin_mcp.job_run holds it beside a job's summary for the whole run
ENTRY_CALL       = re.compile( r"""(?<![\w.-])cron-job\.sh["']?[ \t]+["']?([A-Za-z0-9][\w.-]*)""" )   # the job name a crontab line hands the entry script
CATCH_UP_FLAG    = "--catch-up-hours"                                 # marks the hourly catch-up line cron_generate adds beside a daily entry; it is a retry, not a schedule


def load_registry( root ):
    """
    Read the registry and check its shape.

    Requires:
        - root is the Lupin root; REGISTRY_FILE sits under it
    Ensures:
        - returns { "defaults": {...}, "jobs": [...] }
        - every owner is a lowercase seat name (a role label is refused: its rows are invisible)
        - every job has a plain-English description of at most 3 sentences, which the 📋 abstract shows first
        - every job has a unique job id (with its target when it has one), a title, an owner, and schedule entries that each hold exactly one of cron, after_boot_seconds, every_seconds
        - a job's reporting field, when present, is "on" or "off", and "off" comes with a non-blank reporting_off_reason
    Raises:
        - ValueError when the file is not a job-registry/1 document or a job breaks those rules
        - OSError when the file cannot be read
    """
    doc = json.loads( ( pathlib.Path( root ) / REGISTRY_FILE ).read_text() )
    if doc.get( "schema" ) != REGISTRY_SCHEMA: raise ValueError( f"registry schema must be {REGISTRY_SCHEMA}" )
    seen = set()
    for job in doc[ "jobs" ]:
        for key in ( "job", "title", "owner" ):
            if not job.get( key ): raise ValueError( f"registry job {job.get( 'job' )!r} lacks {key}" )
        if job[ "job" ] in seen: raise ValueError( f"registry lists job {job[ 'job' ]!r} twice" )
        if not isinstance( job.get( "description" ), str ) or not job[ "description" ].strip(): raise ValueError( f"registry job {job[ 'job' ]!r} lacks a description" )
        if count_sentences( job[ "description" ] ) > MAX_SENTENCES: raise ValueError( f"job {job[ 'job' ]}: description runs over {MAX_SENTENCES} sentences" )
        if not PERSONA_OWNER.match( job[ "owner" ] ): raise ValueError( f"job {job[ 'job' ]}: owner {job[ 'owner' ]!r} is not a seat name" )
        seen.add( job[ "job" ] )
        if job.get( "reporting", "on" ) not in ( "on", "off" ): raise ValueError( f"job {job[ 'job' ]}: reporting must be \"on\" or \"off\", not {job[ 'reporting' ]!r}" )
        if job.get( "reporting" ) == "off" and not str( job.get( "reporting_off_reason", "" ) ).strip(): raise ValueError( f"job {job[ 'job' ]}: reporting off needs a reporting_off_reason" )
        for entry in job.get( "schedule", [] ):
            if sum( key in entry for key in SCHEDULE_KEYS ) != 1: raise ValueError( f"job {job[ 'job' ]}: a schedule entry needs exactly one of {SCHEDULE_KEYS}" )
    return { "defaults": doc[ "defaults" ], "jobs": doc[ "jobs" ] }


def every_seconds_of( registry, job_name ):
    """
    The one `every_seconds` interval a registered job runs on.

    An in-server loop sleeps this value, so the registry is the only place its interval is written.

    Requires:
        - registry is what load_registry returned
    Ensures:
        - returns the interval of the job's single every_seconds schedule entry
    Raises:
        - ValueError when the job is not registered, or holds no every_seconds entry or more than one
    """
    intervals = [ entry[ "every_seconds" ] for job in registry[ "jobs" ] if job[ "job" ] == job_name
                  for entry in job.get( "schedule", [] ) if "every_seconds" in entry ]
    if len( intervals ) != 1: raise ValueError( f"job {job_name!r} needs exactly one every_seconds entry, found {len( intervals )}" )
    return intervals[ 0 ]


def reporting_on( job ):
    """
    Say whether a job shows in the Background Jobs list.

    Requires:
        - job is a registry entry
    Ensures:
        - returns False only when the entry says "reporting": "off"; a missing field means on
        - switching reporting off hides the job from the list and the counts; it does not stop the job
    """
    return job.get( "reporting", "on" ) != "off"


def load_overrides( root ):
    """
    Read the run-time overrides.

    Requires:
        - root is the Lupin root
    Ensures:
        - returns { job id: { grace_minutes?, notify_interval_minutes? } } holding only positive numbers for known tunables
        - returns {} when the file is missing or unreadable: no override is the normal state
        - an entry that is not a dict, an unknown key, or a non-positive or non-numeric value is ignored, so one bad edit cannot take the page down
    """
    doc   = load_json_dict( pathlib.Path( root ) / OVERRIDES_FILE )
    clean = {}
    for job, values in doc.items():
        if not isinstance( values, dict ): continue
        good = { k: v for k, v in values.items() if k in TUNABLE and isinstance( v, ( int, float ) ) and not isinstance( v, bool ) and v > 0 }
        if good: clean[ job ] = good
    return clean


def effective( job, defaults, overrides ):
    """
    Resolve one job's settings: override, then registry entry, then defaults.

    Requires:
        - job is a registry entry; defaults and overrides come from load_registry and load_overrides
    Ensures:
        - returns a copy of job with grace_minutes and notify_interval_minutes always set
        - a job with grace_seconds keeps it (the interval-job addition); the reader prefers it over grace_minutes
    """
    out = dict( job )
    for key in TUNABLE:
        out[ key ] = overrides.get( job[ "job" ], {} ).get( key, job.get( key, defaults[ key ] ) )
    return out


def crontab_schedule( text, tag ):
    """
    Read a job's schedule off the installed crontab.

    Requires:
        - text is the output of crontab -l; tag is the marker comment a job's lines end with
    Ensures:
        - returns one entry per line that ends with "# <tag>": { cron } for a five-field line, { after_boot_seconds } for an @reboot line (its leading sleep, else 0)
        - returns [] when no line carries the tag, so the caller falls back to the registry
        - a commented-out line and a line that merely mentions the tag are ignored
        - a catch-up line (one carrying CATCH_UP_FLAG) is ignored: it runs only when the daily run was missed, so counting it would make the job look due every hour
    """
    out = []
    for line in text.splitlines():
        line = line.strip()
        if line.startswith( "#" ) or not line.endswith( f"# {tag}" ) or CATCH_UP_FLAG in line: continue
        if line.startswith( "@reboot" ):
            m = re.match( r"@reboot\s+sleep\s+(\d+)\b", line )
            out.append( { "after_boot_seconds": int( m.group( 1 ) ) if m else 0 } )
        else:
            fields = line.split( None, 5 )
            if len( fields ) == 6: out.append( { "cron": " ".join( fields[ :5 ] ) } )
    return out


def unlisted_crontab_jobs( registry, text ):
    """
    Name the jobs that crontab lines ask for and the registry does not list.

    Requires:
        - registry is the dict load_registry returns; text is the output of crontab -l

    Ensures:
        - reads the job name each line hands cron-job.sh; a commented-out line and an option such as --which-python name none
        - a job's former_names count as listed, because job_run still runs them
        - returns each unlisted name once, in crontab order
    """
    listed = { name for job in registry[ "jobs" ] for name in ( job[ "job" ], *job.get( "former_names", [] ) ) }
    asked  = [ name for line in text.splitlines() if not line.lstrip().startswith( "#" ) for name in ENTRY_CALL.findall( line ) ]
    return list( dict.fromkeys( name for name in asked if name not in listed ) )


def with_installed_schedule( job, crontab_text ):
    """
    Replace a tagged job's schedule with the installed one.

    Requires:
        - job is an effective registry entry; crontab_text is the crontab, or None when it could not be read
    Ensures:
        - returns job unchanged when it has no cron_tag
        - a tagged job whose crontab is unreadable or has no line with its tag keeps the registry schedule and gets schedule_unverified true
        - otherwise returns a copy whose schedule is the installed lines and schedule_unverified false
    """
    if not job.get( "cron_tag" ): return job
    installed = [] if crontab_text is None else crontab_schedule( crontab_text, job[ "cron_tag" ] )
    return { **job, "schedule": installed, "schedule_unverified": False } if installed else { **job, "schedule_unverified": True }


def resolve_path( template, root, data, target=None ):
    """
    Turn a registry path into a real one.

    Requires:
        - template may start with {root} (the Lupin root), {data} (the reuse-review data folder) or {code_health} (the code-health data folder under the fleet data root)
        - target is None, or the checkout of the repo the job works on; data is then that repo's reuse-review data folder
    Ensures:
        - returns a pathlib.Path; a template with none of the three prefixes is taken as relative to root
        - {code_health} is the target's folder when a target is given, else root's; {root} and a relative template stay under root
    """
    if template.startswith( "{code_health}" ): return chs.data_dir( root if target is None else target ) / template[ 14: ]
    if template.startswith( "{data}" ): return pathlib.Path( data ) / template[ 7: ]
    if template.startswith( "{root}" ): return pathlib.Path( root ) / template[ 7: ]
    return pathlib.Path( root ) / template


def row_of_run( registry, default_job, name, root ):
    """
    Find the registry row one scheduled run belongs to.

    Requires:
        - registry is the dict load_registry returns; default_job is the job's own Lupin row name
        - name is the value of LUPIN_JOB_NAME, or None or blank when the run was not told its row
        - root is the run's --root value, or None when it was given none
    Ensures:
        - returns the row named by name, when there is one
        - with no name, returns Lupin's row (default_job) when root is None or a Lupin checkout, and a worktree counts as its main checkout
    Raises:
        - ValueError for a name no row carries
        - ValueError for a run with no name whose root is another repo, so it cannot take Lupin's key and mark Lupin's rows cleared
        - ValueError when the registry has no row for default_job
    """
    wanted = name or default_job
    if not name and root is not None:
        repo = fleet_data_root( root ).name
        if repo != chs.DEFAULT_REPO:
            raise ValueError( f"this run has no LUPIN_JOB_NAME and its --root is the repo {repo!r}; run it through its job row so it takes that repo's settings" )
    row = next( ( j for j in registry[ "jobs" ] if j[ "job" ] == wanted ), None )
    if row is None: raise ValueError( f"the job registry has no row named {wanted!r}" )
    return row
