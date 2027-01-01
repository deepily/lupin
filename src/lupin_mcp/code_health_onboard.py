"""
Onboard a repository to the code-health services, as the abstraction plan describes.

lupin_mcp.code_health_offboard undoes it. Run it from Lupin's main checkout. A person or a manager runs it, and it never installs cron lines:

    python -m lupin_mcp.code_health_onboard <name> --owner <persona> --manager <persona> --jev-token-limit <tokens> --ceiling <calls>

Optional arguments: --set "<kind>=<value>" (repeatable), --checkout <path>, --part all|settings|host, --hooks,
--switches on|off and --dry-run. The default, --part all, does every step below on one host.
When the checkout lives on another host than the committed Lupin tree, split the run in two.
First, where Lupin is committed, add `--part settings --checkout <absolute path on that host>` to the usual arguments.
Then, on that host after the commit is deployed, run `<name> --part host --checkout <path>`.

The settings part writes the keys and the registry rows only. The checkout need not exist where it runs.
It edits no compose file. The host part makes the data root, seeds the ledger, links the hooks and runs the final check.
It refuses until every key and row reads back. It also refuses when the folder that holds the data root is missing (set DEEPILY_DATA_DIR).
It writes nothing in the Lupin tree. The other host's server mounts are added by hand.

Job switches are written false and no hook is installed without --hooks. With --switches on they are written true,
except the shadow audit's. A dry run lists every write and counts what the index would read.

It composes what exists. It checks every input before it writes anything, then works in this order:
  1. the INI and splainer keys: the repo in `external repos`, the doc-viewer pair, every per-repo kind, and a switch per new job.
     The shadow-audit keys copy lupin-mobile's budgets and are written switched off. So is the shadow-audit job's switch.
     The audit spends tokens, so a person switches it on after installing its cron line
  2. the registry rows, copied from lupin-mobile's rows with the names changed, the shadow-audit row among them.
     The vector refresh takes a time of day no other row starts at. Its stale-set ticket title joins the titles that mint queued
  3. the compose mounts and the extra search root, copied from lupin-mobile's lines in both servers
  4. the host data folders, made before any recreate so that Docker does not make them owned by root
  5. the Jev ledger, seeded through reuse_ledger_sync, then its drift check
  6. with --hooks only, the git hooks, through install-git-hooks.sh --target --chain-dir. A repo whose hooks folder it tracks
     is left alone, and the command prints the chain script that repo's own hook should call
  7. a final check through the real readers, then the commands a person runs next: the commit, the cron install and the two recreates

Where this host holds the checkout, `note:` lines say what the index reads and warn of a reuse gate with no `since` commit.
A wiki with no capability page is noted too, and the `all` part then writes the wiki-librarian switch false.
The `all` part also refuses when the compose file mounts another data folder than the one this host's jobs write.

Exit codes: 0 done, 1 refused before any write, 2 stopped partway (the output names the steps done and the step that failed).
"""
import argparse
import functools
import json
import os
import posixpath
import re
import shlex
import subprocess
import sys
import tempfile
import types

from cosa.repo import code_health_settings as chs
from cosa.repo.symindex import paths as sym_paths
from cosa.repo.symindex import spec as sym_spec
from cosa.repo.symindex import vector_status
from cosa.repo.symindex.candidates.errors import CandidateError
from cosa.repo.symindex.errors import DependencyMissing
from cosa.rest import job_cron
from cosa.rest import job_registry
from cosa.rest import task_approval_settings
from cosa.utils.csv_text import split_csv
from cosa.utils.main_checkout import main_checkout_of
from cosa.utils.pytest_collection_diagnosis import _strip_ansi
from lupin_cli.claude_code.hooks.lib.heartbeat_hold import fleet_data_root
from lupin_mcp import cron_generate
from lupin_mcp import fleet_cap_ini_io as ini_io
from lupin_mcp import reuse_ledger as rl
from lupin_mcp import reuse_ledger_sync as ledger_sync
from lupin_mcp import reuse_shadow as rs

TEMPLATE        = "lupin-mobile"
INI_REL         = "src/conf/lupin-app.ini"
SPLAINER_REL    = "src/conf/lupin-app-splainer.ini"
COMPOSE_REL     = "docker-compose.yml"
VOICE_CHECK_REL = "src/scripts/install-cosa-voice.sh"
HOOKS_REL       = "src/scripts/install-git-hooks.sh"
CHAIN_DIR_REL   = "src/code_health/hooks"
CHAIN_SCRIPTS   = ( "pre-commit-chain.sh", "pre-push-chain.sh" )
REPOS_KEY       = "external repos"
PREFIXES_WORD   = "allowed prefixes"
SERVICES        = ( "lupin-rest-dev", "lupin-rest-test" )
EXTRA_ROOTS     = "LUPIN_REUSE_REVIEW_EXTRA_ROOTS"
NAME_FORM       = re.compile( r"[a-z0-9][a-z0-9-]*" )
REQUIRED        = { chs.JEV_LIMIT_KIND: "jev_token_limit", chs.CEILING_KIND: "ceiling", chs.OWNER_KIND: "owner", chs.MANAGER_KIND: "manager" }
SHADOW_JOB      = "shadow-audit-"                                          # the prefix of the job whose switch is always written false
LIBRARIAN_JOB   = "wiki-librarian-"                                        # written false by --part all when the wiki has no capability page
RETIMED_JOB     = "vector-refresh-"                                        # the prefix of the job that gets a start time of its own
START_STEP      = 10                                                       # minutes between the start times tried, from the template's
WAKING_HOURS    = ( 10, 23 )                                               # the dev host is usually powered on from 10:00 to 23:00 local time
TITLES_KEY      = task_approval_settings.INI_KEY_SELF_CLOSING_TITLES
COPIED_KINDS    = ( chs.SHADOW_CEILING_KIND, chs.SHADOW_LIFETIME_KIND, chs.SHADOW_WEEKLY_KIND, chs.SHADOW_BUDGETS_KIND )   # copied from the template unless --set
EXIT_OK         = 0
EXIT_REFUSED    = 1
EXIT_PARTIAL    = 2
RUN             = functools.partial( subprocess.run, capture_output=True, text=True )     # a non-zero exit does not raise
SPLAINER_TEXT   = {
    chs.CHECKOUT_PATH_WORD   : "Absolute in-container path to the {name} checkout, under the projects mount. Written by the code-health onboarding.",
    PREFIXES_WORD            : "Path prefixes for {name} browsing. Empty means every path under the scope root is reachable. Written by the code-health onboarding.",
    chs.LANGUAGES_KIND       : "Languages the symbol index covers for {name}. Blank means detection. Read by code_health_settings.index_languages.",
    chs.SOURCE_DIRS_KIND     : "Source directories the index reads for {name}, relative to its root. Blank means detection.",
    chs.TEST_DIRS_KIND       : "Test directories the tests index reads for {name}. Blank means detection.",
    chs.EXCLUDE_KIND         : "Directory names the index skips in {name}. Blank means the built-in skip names.",
    chs.EXCLUDE_FILES_KIND   : "File patterns relative to the root of {name} that the index skips, such as tool/test_*.py. Blank skips no file by its path.",
    chs.MODULE_BASE_KIND     : "The folder of {name}, relative to its root, that dotted Python module names are taken from, such as src. Blank keeps the detected base, the root. Read by code_health_settings.index_module_base.",
    chs.REUSE_SINCE_KIND     : "A commit of {name}: the :8000 reuse gate checks only the lines and definitions added after it. Blank checks everything since the merge base.",
    chs.SHORTLIST_SINCE_KIND : "A commit of {name}: SEARCHED lines added after it must come from the cited receipt's shortlist. Blank leaves that check off.",
    chs.WIKI_DIR_KIND        : "The wiki directory of {name}, relative to its root. Blank means src/docs/wiki.",
    chs.TITLE_KIND           : "Text that starts the title of a row the duplicate check files for {name}. Blank means the repo name in capitals inside brackets.",
    chs.CEILING_KIND         : "The most judge calls one duplicate-check run may make for {name}. Used when the run is given no --ceiling.",
    chs.JEV_LIMIT_KIND       : "The Jev token limit of {name}, the single source for the limit row of its spend ledger.",
    chs.OWNER_KIND           : "The persona who owns the rows code health files for {name}. Read by code_health_settings.repo_context.",
    chs.MANAGER_KIND         : "The manager persona who chases the rows code health files for {name}. Read by code_health_settings.repo_context.",
    chs.DAILY_CAP_KIND       : "The most judge calls the duplicate check may make for {name} in one calendar day. Blank means no cap of its own.",
    chs.CHECK_LANGUAGES_KIND : "The languages the duplicate check judges for {name}. Blank means py and ts.",
    chs.SAME_LANGUAGE_KIND   : "true makes the duplicate check compare a {name} definition only with definitions in its own language. Blank means false.",
    chs.PURPOSE_RATE_KIND    : "The most purpose-line jobs the vector build of {name} may submit in an hour. Blank means no limit of its own.",
    chs.MERGE_GATES_KIND     : "The gates the :8000 per-repo job runs for {name}, from the menu doclint, reuse, repo-command and docstring-presence. Blank means no per-repo job. Read by code_health_settings.merge_gates.",
    chs.MERGE_COMMAND_KIND   : "The one command the repo-command gate runs in a detached copy of {name}; `{{base}}` in it becomes the merge base. Read by code_health_settings.merge_gate_command.",
    chs.MARKDOWN_SCOPE_KIND  : "The file, relative to the root of {name}, that gives each markdown page a class for the doclint gate and the pre-commit hook. Blank means every page is a reference page. Read by code_health_settings.markdown_scope_file.",
    chs.SHADOW_ENABLED_KIND  : "Whether the live reuse lookups of {name} are queued for its shadow audit and its daily drain may run. Written {value} by the code-health onboarding; absent or blank is off. Read by lupin_mcp.reuse_shadow.",
    chs.SHADOW_CEILING_KIND  : "The most tokens one drain of the shadow audit queue of {name} may spend. No default: blank makes the drain refuse. {origin} by the code-health onboarding.",
    chs.SHADOW_LIFETIME_KIND : "The most tokens all shadow audits of {name} together may ever spend, counted from its own Jev spend ledger. No default. {origin} by the code-health onboarding.",
    chs.SHADOW_WEEKLY_KIND   : "The most shadow audits of {name} one week may hold. No default. {origin} by the code-health onboarding.",
    chs.SHADOW_BUDGETS_KIND  : "true or false: whether the lifetime limit and the weekly cap of the shadow audit of {name} apply. No default. {origin} by the code-health onboarding.",
    chs.MODEL_TRANSPORT_KIND : "Which tool the duplicate-check judge and purpose-line writer of {name} send model calls through: claude or agy. Blank means claude. Read by code_health_settings.repo_model_transport.",
}
SWITCH_TEXT     = "true or false. false switches the {job} job off at run time, as for the lupin job. Written {value} by the code-health onboarding."


class OnboardRefused( Exception ):
    """An input or a file the onboarding needs is wrong; nothing was written."""


def last_key( path, prefix, suffix="" ):
    """
    Name the last key in a file that starts with prefix and ends with suffix.

    Requires:
        - path names a readable configuration file

    Ensures:
        - returns the key of the last defining line, in file order, whose key matches
        - a comment line never matches, because a key starts at column 0 and has an equals sign

    Raises:
        - OnboardRefused naming the file and the prefix when no line matches
    """
    with open( path, encoding="utf-8" ) as handle: lines = handle.read().split( "\n" )
    keys = [ line.split( "=", 1 )[ 0 ].strip() for line in lines if "=" in line and not line.startswith( ( "#", ";", " " ) ) ]
    keys = [ key for key in keys if key.startswith( prefix ) and key.endswith( suffix ) ]
    if not keys: raise OnboardRefused( f"{path} has no key that starts with {prefix!r} and ends with {suffix!r}, so there is nothing to place the new keys after" )
    return keys[ -1 ]


def planned_values( name, args, template_path, template_value ):
    """
    Work out the text of every per-repo key the onboarding writes.

    Requires:
        - args carries jev_token_limit, ceiling, owner, manager and sets, a list of "<kind>=<value>" texts
        - template_path is the template repo's `path` value
        - template_value is a callable from a kind to the template repo's text for it, "" when the template has none

    Ensures:
        - returns an ordered dict from key to text: the path and prefixes pair, then every kind of PER_REPO_KINDS in order
        - the four required kinds take their arguments, a --set value overrides any other kind
        - the shadow-audit budget kinds (COPIED_KINDS) take the template's text, the shadow-audit switch is false, and every other kind is blank

    Raises:
        - OnboardRefused naming the text for a --set that has no equals sign, names no per-repo kind, or names a required kind
    """
    overrides = {}
    for text in args.sets:
        kind, sep, value = text.partition( "=" )
        kind = kind.strip()
        if not sep or kind not in chs.PER_REPO_KINDS or kind in REQUIRED: raise OnboardRefused( f"--set {text!r}: give <kind>=<value> for a kind other than {', '.join( REQUIRED )}; the kinds are {', '.join( chs.PER_REPO_KINDS )}" )
        overrides[ kind ] = value.strip()
    values = { chs.repo_key( name, chs.CHECKOUT_PATH_WORD ): f"{posixpath.dirname( template_path )}/{name}", chs.repo_key( name, PREFIXES_WORD ): "" }
    fallback = { kind: template_value( kind ) for kind in COPIED_KINDS }
    fallback[ chs.SHADOW_ENABLED_KIND ] = "false"
    for kind in chs.PER_REPO_KINDS:
        values[ chs.repo_key( name, kind ) ] = str( getattr( args, REQUIRED[ kind ] ) ) if kind in REQUIRED else overrides.get( kind, fallback.get( kind, "" ) )
    return values


def check_values( name, read, checkout ):
    """
    Read every per-repo setting of one repo through the real readers.

    Requires:
        - read is a callable from a key to its text, "" for an absent key
        - checkout is the repo's absolute path on the host that runs it, which need not exist on this one

    Ensures:
        - returns None when every reader accepts its value, including the four that have no default
        - the shadow-audit budgets go through the drain's own readers, so a value the drain would refuse is refused here
        - the index spec is built from the settings by path (symindex.spec.override_spec, on_disk False), so a layout the index refuses, such as every Python dir under src/ with no module base, is refused here, before any write

    Raises:
        - OnboardRefused carrying the reader's message, which names the key
    """
    config = types.SimpleNamespace( get=lambda key, default="", silent=True: read( key ) )
    try:
        for reader in ( rs.read_ceiling, rs.read_lifetime_limit, rs.read_weekly_cap, rs.read_budgets_enabled ): reader( read, name )
    except CandidateError as e:
        raise OnboardRefused( f"{e.code}: {e.detail}" ) from e
    try:
        sym_spec.override_spec( sym_spec.detected_spec( checkout ), chs.repo_settings( config, name ), name, on_disk=False )
        chs.duplicate_check_ceiling( config, name )
        chs.jev_token_limit( config, name )
        chs.duplicate_check_daily_cap( config, name )
        chs.purpose_jobs_per_hour( config, name )
        chs.duplicate_check_languages( config, name )
        chs.duplicate_check_same_language_only( config, name )
        chs.merge_gates( config, name )
        chs.repo_model_transport( config, name )
        chs.read_required_text( config, chs.repo_key( name, chs.OWNER_KIND ) )
        chs.read_required_text( config, chs.repo_key( name, chs.MANAGER_KIND ) )
    except chs.CodeHealthSettingError as e:
        raise OnboardRefused( str( e ) ) from e


def new_rows( registry, name, checkout, owner, manager ):
    """
    Copy the template repo's registry rows for a new repo.

    Requires:
        - registry is the dict job_registry.load_registry returns
        - checkout is the new repo's host checkout; owner and manager are persona names

    Ensures:
        - returns one row per template row: the template's checkout, roster variable, name and "mobile app" wording replaced
        - each row's owner is the owner in lower case, and its manager roster variable names the manager

    Raises:
        - OnboardRefused when the registry has no template row, or a copied row still names the template
    """
    template = [ job for job in registry[ "jobs" ] if chs.repo_of( job ) == TEMPLATE ]
    if not template: raise OnboardRefused( f"the registry has no {TEMPLATE} row to copy" )
    old_var, new_var = ( f"COSA_VOICE_MANAGERS__{repo.upper().replace( '-', '_' )}" for repo in ( TEMPLATE, name ) )
    text = json.dumps( template, ensure_ascii=False )
    for old, new in ( ( ledger_sync.host_checkout( registry, TEMPLATE ), checkout ), ( old_var, new_var ), ( "(mobile app)", f"({name})" ), ( "the mobile app", name ), ( TEMPLATE, name ) ):
        text = text.replace( old, new )
    if TEMPLATE in text or "mobile app" in text: raise OnboardRefused( f"a copied row still names {TEMPLATE}; the template rows changed, so read them before onboarding {name}" )
    rows = json.loads( text )
    for row in rows:
        row[ "owner" ] = owner.lower()
        row[ "run" ][ "env" ][ new_var ] = manager
    return rows


def busy_times( jobs ):
    """
    List the times of day at which the registry's cron lines fire.

    Requires:
        - jobs is a list of registry rows

    Ensures:
        - returns a set of ( hour, minute ) over every cron entry, hourly rows and switched-off rows among them
        - the day fields are ignored, so a weekly row holds its time on every day
        - a line that fires every minute is left out, because no start time could avoid it

    Raises:
        - ValueError for a cron line job_cron cannot parse
    """
    specs = [ job_cron.parse_cron( entry[ "cron" ] ) for job in jobs for entry in job.get( "schedule", [] ) if "cron" in entry ]
    return { ( hour, minute ) for spec in specs if len( spec[ "minutes" ] ) < 60 for hour in spec[ "hours" ] for minute in spec[ "minutes" ] }


def move_to_free_time( row, busy ):
    """
    Give a copied daily row a start time that no other row fires at.

    Requires:
        - row is a registry row whose one cron entry names one minute and one hour; busy is what busy_times returned

    Ensures:
        - the entry's minute and hour become the first time not in busy, trying the row's own and then every START_STEP minutes
        - when every such time is taken, each minute of WAKING_HOURS is tried in order
        - a tried time is inside WAKING_HOURS; one before them moves up to their first minute
        - the entry's day fields and the row's other entries are unchanged

    Raises:
        - OnboardRefused naming the row when it has no such entry, or no minute of WAKING_HOURS is free
    """
    crons = [ entry for entry in row[ "schedule" ] if "cron" in entry ]
    spec  = job_cron.parse_cron( crons[ 0 ][ "cron" ] ) if len( crons ) == 1 else None
    if spec is None or len( spec[ "minutes" ] ) != 1 or len( spec[ "hours" ] ) != 1: raise OnboardRefused( f"{row[ 'job' ]} needs one cron entry with one minute and one hour to be given a free start time" )
    first, last = ( hour * 60 for hour in WAKING_HOURS )
    stepped = range( max( spec[ "hours" ][ 0 ] * 60 + spec[ "minutes" ][ 0 ], first ), last, START_STEP )
    for start in ( *stepped, *range( first, last ) ):
        hour, minute = divmod( start, 60 )
        if ( hour, minute ) not in busy:
            crons[ 0 ][ "cron" ] = " ".join( [ str( minute ), str( hour ), *crons[ 0 ][ "cron" ].split()[ 2: ] ] )
            return
    raise OnboardRefused( f"{row[ 'job' ]}: every minute from {WAKING_HOURS[ 0 ]}:00 to {WAKING_HOURS[ 1 ]}:00 is taken in {job_registry.REGISTRY_FILE}; free one there, then run this again" )


def stale_set_title( name, read ):
    """
    Name the ticket the stale-vector check files for a repo.

    Requires:
        - read is a callable from a key to its text, "" for an absent key

    Ensures:
        - returns the repo's `filed title prefix`, or its name in capitals in brackets, then the stale-set subject
    """
    config = types.SimpleNamespace( get=lambda key, default="", silent=True: read( key ) )
    return vector_status.stale_title( chs.filed_title_prefix( config, name ) )


def read_title_list( ini ):
    """
    Read the self-closing title list, and say whether it runs past its first line.

    The writer replaces one line, so a list that continues would be merged into its neighbour.

    Requires:
        - ini names a readable INI file

    Ensures:
        - returns ( titles, continued ): the titles on the key's line, or None when the file lacks the key
        - continued is True when the next line that is not blank and not a comment starts with a space or tab

    Raises:
        - OnboardRefused when the key is defined more than once and no definition is the one read
    """
    try:
        at = ini_io.locate_key( ini, TITLES_KEY ).index
    except ini_io.KeyNotFound:
        return None, False
    except ini_io.KeyDefinedTwice as e:
        raise OnboardRefused( str( e ) ) from e
    with open( ini, encoding="utf-8" ) as handle: lines = handle.read().split( "\n" )
    after = next( ( line for line in lines[ at + 1: ] if line.strip() and not line.strip().startswith( ( "#", ";" ) ) ), "" )
    return split_csv( ini_io.read_value_from_disk( ini, TITLES_KEY ) ), after.startswith( ( " ", "\t" ) )


def compose_edit( text, name ):
    """
    Add a repo's data mounts and search root to both servers of the compose file.

    Requires:
        - text is the compose file; each of the two servers has one search-root line naming the template's reuse-review folder

    Ensures:
        - returns ( new text, the host folders the new mounts name )
        - in each service, every mount of a template data folder is copied for name and placed after the last of them
        - the copied root is appended to EXTRA_ROOTS, separated by a colon; every other line is unchanged

    Raises:
        - OnboardRefused when a service, its EXTRA_ROOTS line or its template mounts are not found exactly as expected
        - OnboardRefused when the service already mounts the repo's data folders
    """
    lines, folders = text.split( "\n" ), []
    for service in SERVICES:
        starts = [ i for i, line in enumerate( lines ) if line == f"  {service}:" ]
        if len( starts ) != 1: raise OnboardRefused( f"{COMPOSE_REL}: service {service} is defined {len( starts )} times, not once" )
        end   = next( ( i for i in range( starts[ 0 ] + 1, len( lines ) ) if re.match( r"^  \S", lines[ i ] ) ), len( lines ) )
        block = range( starts[ 0 ], end )
        roots = [ i for i in block if lines[ i ].strip().startswith( f"{EXTRA_ROOTS}:" ) ]
        mark  = [ r for i in roots for r in lines[ i ].split( ":", 1 )[ 1 ].strip().split( ":" ) if f"/{TEMPLATE}/" in r ]
        if len( roots ) != 1 or len( mark ) != 1: raise OnboardRefused( f"{COMPOSE_REL}: {service} needs one {EXTRA_ROOTS} line that names one {TEMPLATE} folder" )
        base   = mark[ 0 ].split( f"/{TEMPLATE}/" )[ 0 ]
        mounts = [ i for i in block if f"- {base}/{TEMPLATE}/" in lines[ i ] ]
        if not mounts or any( f"{base}/{name}/" in lines[ i ] for i in block ): raise OnboardRefused( f"{COMPOSE_REL}: {service} has no {TEMPLATE} data mount to copy, or already mounts {name}'s data" )
        copies = [ lines[ i ].replace( f"/{TEMPLATE}/", f"/{name}/" ) for i in mounts ]
        folders += [ line.split( "- ", 1 )[ 1 ].split( ":" )[ 0 ] for line in copies ]
        lines[ roots[ 0 ] ] = f"{lines[ roots[ 0 ] ]}:{mark[ 0 ].replace( f'/{TEMPLATE}/', f'/{name}/' )}"
        lines[ mounts[ -1 ] + 1: mounts[ -1 ] + 1 ] = copies
    return "\n".join( lines ), sorted( set( folders ) )


def write_atomically( path, text ):
    """
    Replace a file's whole text so a reader sees only the old or the new text.

    Requires:
        - the folder of path exists and is writable

    Ensures:
        - the file holds text; the temp file is in the same folder and is moved in with os.replace
        - the temp file is removed when the replacement fails

    Raises:
        - OSError when the write or the move fails
    """
    handle, temp = tempfile.mkstemp( dir=os.path.dirname( os.path.abspath( path ) ), prefix=".onboard-" )
    try:
        with os.fdopen( handle, "w", encoding="utf-8" ) as out: out.write( text )
        os.chmod( temp, 0o644 )
        os.replace( temp, path )
    except BaseException:
        os.unlink( temp )
        raise


def check_name( name ):
    """
    Refuse a repo name this command cannot onboard.

    Requires:
        - name is the positional argument

    Ensures:
        - returns name when it has the repo-name form and is neither the template nor lupin

    Raises:
        - OnboardRefused naming the name otherwise
    """
    if not NAME_FORM.fullmatch( name ) or name in ( TEMPLATE, chs.DEFAULT_REPO ): raise OnboardRefused( f"{name!r} is not a repo name this command can onboard" )
    return name


def settings_checkout( name, checkout ):
    """
    Check the checkout path the settings part writes into the registry rows.

    The settings part runs where Lupin is committed, which need not be the host where the checkout lives, so the path is checked as text.

    Requires:
        - checkout is the --checkout text, or None

    Ensures:
        - returns the normalised path when it is absolute and its folder is named name; it need not exist on this host

    Raises:
        - OnboardRefused when it is missing, relative or named otherwise
    """
    if not checkout or not os.path.isabs( checkout ): raise OnboardRefused( "--part settings needs an absolute --checkout: the checkout's path on the host that runs --part host" )
    checkout = os.path.normpath( checkout )
    if chs.name_mismatches( { name: checkout } ): raise OnboardRefused( f"{checkout} must be a folder named {name}" )
    return checkout


def voice_failure( result ):
    """
    Say which of the voice check's own checks failed.

    Requires:
        - result is the CompletedProcess of install-cosa-voice.sh --check-only

    Ensures:
        - returns the text of each line the script marked with a cross, colour codes removed, joined by "; "
        - with no marked line, returns the last three lines it printed, or "it printed nothing"
    """
    lines  = [ line.strip() for line in _strip_ansi( result.stdout + result.stderr ).split( "\n" ) if line.strip() ]
    failed = [ line[ 1: ].strip() for line in lines if line.startswith( "\u2717" ) ]
    return "; ".join( failed or lines[ -3: ] ) or "it printed nothing"


def missing_wiki( checkout, read ):
    """
    Name the wiki folder of a checkout when it holds no capability page.

    Requires:
        - checkout is the repo's checkout on this host; read is a callable from a key to its text, "" for an absent key

    Ensures:
        - returns None when <wiki>/capabilities holds a markdown page, which the librarian tick needs to run
        - else returns the wiki folder, from the repo's `wiki dir` key or the librarian's default
    """
    config = types.SimpleNamespace( get=lambda key, default="", silent=True: read( key ) )
    wiki   = sym_paths.wiki_root( checkout, config )
    return None if any( ( wiki / "capabilities" ).glob( "*.md" ) ) else wiki


def checkout_notes( name, checkout, read, librarian_on ):
    """
    List what a person should know about this checkout before its first scheduled run.

    Requires:
        - checkout is the repo's checkout on this host; read is a callable from a key to its text, "" for an absent key
        - librarian_on says whether the wiki-librarian job's switch is, or will be, true
        - check_values passed for the same values

    Ensures:
        - the first note names the folders the index reads and the folder module names start at, both relative to the checkout
        - a note follows when the index reads the whole tree and Python under src/ would take `src.` module names
        - a note follows when the wiki has no capability page, saying whether the librarian job is off or will fail
        - a note follows when the reuse gate is listed and its `since` key is blank
    """
    config = types.SimpleNamespace( get=lambda key, default="", silent=True: read( key ) )
    index  = sym_spec.override_spec( sym_spec.detected_spec( checkout ), chs.repo_settings( config, name ), name, on_disk=False )
    within = lambda path: os.path.relpath( path, index.root )
    roots  = sorted( { within( path ) for path in ( *index.py_roots, *index.js_roots, *index.dart_roots ) } )
    notes  = [ f"the index reads {', '.join( roots )}; module names start at {within( index.module_base )}" ]
    if index.module_base == index.root and index.root in index.py_roots and any( ( index.root / "src" ).rglob( "*.py" ) ):
        notes.append( f"Python under src/ is named src.<package>; to name it from src/, set `{chs.SOURCE_DIRS_KIND}` and `{chs.MODULE_BASE_KIND}=src`" )
    wiki = missing_wiki( checkout, read )
    if wiki is not None:
        then = "the wiki-librarian job fails every run until one exists or its switch is false" if librarian_on else "the wiki-librarian job is therefore written switched off; switch it on when a page exists"
        notes.append( f"no capability page under {wiki}: {then}" )
    since = chs.repo_key( name, chs.REUSE_SINCE_KIND )
    if "reuse" in chs.merge_gates( config, name ) and chs.reuse_merge_gate_since( config, name ) is None:
        notes.append( f"`{since}` is blank, so the first reuse gate run reports every definition added since the merge base; set it to the commit where gating starts" )
    return notes


def build_index_report( name, checkout, read ):
    """
    Count what the index would read in a checkout, with the settings the run writes.

    Requires:
        - checkout is the repo's path; read is a callable from a key to its text, "" for an absent key
        - check_values passed for the same values

    Ensures:
        - returns report lines: all and public definitions, the files that hold a public one, the most purpose-line calls,
          and how many of those files are named test_* with the public definitions they hold
        - a line follows for a missing extractor tool and for a file that does not parse, because either lowers the counts
        - a line names each configured source or test folder that is not a folder in the checkout
        - returns one line saying nothing was counted when the checkout is not on this host, or the index cannot be collected
        - nothing is written under the checkout or the data root; a Dart extractor is built in a temporary folder,
          whatever LUPIN_DART_SCRATCH_DIR says, though the Dart SDK's own caches may change

    Raises:
        - nothing for a failed count; the returned line says why
    """
    from cosa.repo.symindex import build as sym_build
    from cosa.repo.symindex.candidates.purpose_lines import BATCH_SIZE
    if not os.path.isdir( checkout ): return [ f"index: {checkout} is not on this host, so nothing was counted" ]
    config = types.SimpleNamespace( get=lambda key, default="", silent=True: read( key ) )
    held = os.environ.pop( "LUPIN_DART_SCRATCH_DIR", None )
    try:
        settings = chs.repo_settings( config, name )
        spec     = sym_spec.override_spec( sym_spec.detected_spec( checkout ), settings, name, on_disk=False )
        with tempfile.TemporaryDirectory() as scratch: found = sym_build.collect( spec, dart_data_root=scratch )
    except ( OSError, RuntimeError, ValueError, DependencyMissing, subprocess.TimeoutExpired ) as e:
        return [ f"index: nothing was counted: {type( e ).__name__}: {e}" ]
    finally:
        if held is not None: os.environ[ "LUPIN_DART_SCRATCH_DIR" ] = held
    public = [ symbol[ "file" ] for symbol in found[ "symbols" ] ]
    files  = set( public )
    tests  = { path for path in files if path.rsplit( "/", 1 )[ -1 ].startswith( "test_" ) }
    lines  = [ f"index: {len( found[ 'all_symbols' ] )} definitions, {len( public )} public in {len( files )} files, at most {-( -len( public ) // BATCH_SIZE )} purpose-line calls",
               f"index: {len( tests )} of those files are named test_*, holding {sum( path in tests for path in public )} public definitions" ]
    for kind, key in ( ( chs.SOURCE_DIRS_KIND, "index_source_dirs" ), ( chs.TEST_DIRS_KIND, "index_test_dirs" ) ):
        lines += [ f"index: `{kind}` names {entry!r}, which is not a folder in the checkout" for entry in settings[ key ] if not os.path.isdir( os.path.join( checkout, entry ) ) ]
    if found[ "missing" ]: lines.append( f"index: these tools are missing, so their files are not counted: {', '.join( found[ 'missing' ] )}" )
    if found[ "unparsed" ]: lines.append( f"index: {len( found[ 'unparsed' ] )} files do not parse and are not counted: {', '.join( found[ 'unparsed' ] )}" )
    return lines


def build_dry_run_report( p ):
    """
    List everything a real run of the plan would write.

    Requires:
        - p is what plan or plan_host returned

    Ensures:
        - part "host" lists each per-repo key and job switch as the committed INI holds it, since that part writes none
        - the other parts list each key with the value the INI will hold, marking a key already there as kept, then each
          job switch, each registry row and each mounted folder
        - then the vector refresh's cron line as the row holds it, and the stale-set title that mints queued
        - part "host" says first that its keys and switches are already committed and that it writes none of them
        - the other parts say which of their writes are not listed
        - the last lines say whether the hooks are installed, then build_index_report's counts
        - for part "host" the title line says whether the committed INI lists the title

    Raises:
        - nothing
    """
    lines = [ "already committed, not written by this part:" ] if p.part == "host" else []
    lines += [ f"key: {key} = {value}{'  (already there, kept)' if key in p.kept_keys else ''}" for key, value in p.values.items() ]
    lines += [ f"switch: {key} = {value}" for key, value in p.switches ]
    lines += [ f"registry row: {row[ 'job' ]}" for row in p.rows ]
    lines += [ f"start time: {row[ 'job' ]}: cron {entry[ 'cron' ]}" for row in p.rows if row[ "job" ].startswith( RETIMED_JOB ) for entry in row[ "schedule" ] if "cron" in entry ]
    lines.append( f"self-closing title: {p.title}" )
    lines += [ f"mounted folder: {folder}" for folder in p.folders ]
    if p.part == "all": lines.append( "not listed: the LUPIN_REUSE_REVIEW_EXTRA_ROOTS entry added to each server, and the content of the registry rows" )
    if p.part == "settings": lines.append( "not listed: the content of the registry rows" )
    if not p.wants_hooks: lines.append( "hooks: not installed; pass --hooks to install them" )
    elif p.part == "settings": lines.append( "hooks: the printed host command installs them" )
    else: lines.append( "hooks: installed" )
    return lines + build_index_report( p.name, p.checkout, p.read )


def host_checks( root, name, checkout, run ):
    """
    Run the checks of every part that touches this host.

    They cover the voice check, the Lupin tree, the chain scripts and the checkout.

    Requires:
        - root is the Lupin checkout; checkout is the --checkout text or None; run is main's runner

    Ensures:
        - returns the checkout's real path: --checkout, or <projects>/<name> beside root
        - the voice check has exited 0; root is a main checkout holding both chain scripts; the checkout is a main checkout named name

    Raises:
        - OnboardRefused naming the first check that fails
    """
    checkout = os.path.realpath( checkout or os.path.join( os.path.dirname( os.path.realpath( root ) ), name ) )
    chain    = os.path.join( root, CHAIN_DIR_REL )
    voice    = run( [ "bash", os.path.join( root, VOICE_CHECK_REL ), "--check-only" ] )
    if voice.returncode != 0: raise OnboardRefused( f"{VOICE_CHECK_REL} --check-only exited {voice.returncode}: {voice_failure( voice )}" )
    if os.path.realpath( main_checkout_of( root ) or "" ) != os.path.realpath( root ): raise OnboardRefused( f"{root} is not a main checkout; the hooks would link into a tree that is removed" )
    if not all( os.path.isfile( os.path.join( chain, script ) ) for script in CHAIN_SCRIPTS ): raise OnboardRefused( f"{chain} lacks {' or '.join( CHAIN_SCRIPTS )}; update the checkout first" )
    if os.path.realpath( main_checkout_of( checkout ) or "" ) != checkout or chs.name_mismatches( { name: checkout } ): raise OnboardRefused( f"{checkout} must be the main checkout of a git repo whose folder is named {name}" )
    return checkout


def plan_host( root, args, run ):
    """
    Check that the settings are in this Lupin tree, and plan the host writes.

    It writes nothing.

    Requires:
        - root is the Lupin tree that holds the committed settings; args are main's parsed arguments with args.part "host"

    Ensures:
        - returns a namespace for apply_host and final_check: the name, checkout, root, INI path, Jev limit, ledger, data root, hook command and notes
        - it also holds what build_dry_run_report lists: each per-repo key and job switch as the INI holds it, and the job rows
        - host_checks passed; every per-repo key reads back from the INI on disk through the real readers; the registry has rows for the
          repo, each with this checkout as its repo_root, and every registry repo name matches its checkout
        - the folder that holds the data root exists, so the run never creates a data base on the wrong disk

    Raises:
        - OnboardRefused naming the first thing that is wrong; CodeHealthSettingError, a ValueError, from the registry name check
    """
    name     = check_name( args.name )
    checkout = host_checks( root, name, args.checkout, run )
    ini      = os.path.join( root, INI_REL )
    read     = lambda key: ini_io.read_value_from_disk( ini, key ) or ""
    check_values( name, read, checkout )
    registry = job_registry.load_registry( root )
    rows     = [ job for job in registry[ "jobs" ] if chs.repo_of( job ) == name ]
    if not rows: raise OnboardRefused( f"{job_registry.REGISTRY_FILE} has no rows for {name}: run --part settings and deploy its commit first" )
    elsewhere = sorted( row[ "job" ] for row in rows if row.get( "repo_root" ) != checkout )
    if elsewhere: raise OnboardRefused( f"{', '.join( elsewhere )} name another repo_root than {checkout}" )
    chs.check_registry_names( registry, types.SimpleNamespace( get=lambda key, default="", silent=True: read( key ) ) )
    data_root = fleet_data_root( checkout )
    if not data_root.parent.is_dir(): raise OnboardRefused( f"{data_root.parent} does not exist, so the data root {data_root} would land on the wrong disk; set DEEPILY_DATA_DIR to the data folder of this host" )
    chain    = os.path.join( root, CHAIN_DIR_REL )
    title    = stale_set_title( name, read )
    titles, continued = read_title_list( ini )
    if title in ( titles or [] ): listed = "listed"
    elif continued:               listed = f"not checked: {TITLES_KEY!r} continues on a second line"
    else:                         listed = f"NOT listed in {TITLES_KEY!r}; add it in the committed INI"
    librarian_on = any( read( row[ "enabled_key" ] ) == "true" for row in rows if row[ "job" ].startswith( LIBRARIAN_JOB ) )
    keys     = [ chs.repo_key( name, word ) for word in ( chs.CHECKOUT_PATH_WORD, PREFIXES_WORD, *chs.PER_REPO_KINDS ) ]
    return types.SimpleNamespace(
        values={ key: read( key ) for key in keys }, kept_keys=set(), switches=[ ( row[ "enabled_key" ], read( row[ "enabled_key" ] ) ) for row in rows ], rows=rows, read=read,
        name=name, part="host", wants_hooks=args.wants_hooks, checkout=checkout, root=root, ini=ini, folders=[], data_root=str( data_root ),
        title=f"{title} ({listed})", compose_text=None, notes=checkout_notes( name, checkout, read, librarian_on ),
        jev_limit=int( read( chs.repo_key( name, chs.JEV_LIMIT_KIND ) ) ), ledger=str( rl.ledger_path( checkout ) ),
        hooks=[ "bash", os.path.join( root, HOOKS_REL ), "--target", checkout, "--chain-dir", chain ],
    )


def plan( root, args, run ):
    """
    Check every input and work out every write, writing nothing.

    Requires:
        - root is the Lupin checkout to write; args are main's parsed arguments, with args.part "all" or "settings";
          run takes an argv list and returns a CompletedProcess

    Ensures:
        - returns a namespace of everything apply writes: values, ini and splainer pairs, the registry text, the compose text, the folders,
          the ledger path, the hook command and the notes (empty for part "settings")
        - values holds each key with the value the INI will hold, `external repos` among them when the run changes it; kept_keys
          names the keys that are already there
        - the vector-refresh row starts at a time of day that no row of the planned registry fires at
        - title is the repo's stale-set ticket title, and titles_text the self-closing list with it, or None when it is listed
        - with part "all": the voice check has exited 0; root is a main checkout holding both chain scripts; the checkout is a main checkout named name
        - with part "settings": the checkout is an absolute path whose folder is named name, which need not exist on this host; no command
          is run, and the compose text is None and the folders empty, so the compose file is not edited
        - with args.switches "off" every new job's switch is false; otherwise the shadow-audit job's is, and with part "all" the
          wiki-librarian job's when the checkout has no capability page
        - with part "all", every compose folder lies under the data folder this host's jobs write
        - the repo has no per-repo key and no registry row yet, every planned value is one line and passes the real readers
        - the planned registry passes the registry loader and the cron generator
        - no anchor and no key to be written is defined twice where the writer would refuse it

    Raises:
        - OnboardRefused naming the first thing that is wrong; ValueError from the registry loader or the cron generator
    """
    name = check_name( args.name )
    ini, splainer, compose = ( os.path.join( root, rel ) for rel in ( INI_REL, SPLAINER_REL, COMPOSE_REL ) )
    if args.part == "settings":
        checkout = settings_checkout( name, args.checkout )
    else:
        checkout = host_checks( root, name, args.checkout, run )
    chain    = os.path.join( root, CHAIN_DIR_REL )
    template_path = ini_io.read_value_from_disk( ini, chs.repo_key( TEMPLATE, chs.CHECKOUT_PATH_WORD ) )
    if not template_path: raise OnboardRefused( f"{INI_REL} has no {chs.repo_key( TEMPLATE, chs.CHECKOUT_PATH_WORD )}, so the new path cannot be placed beside it" )
    values = planned_values( name, args, template_path, lambda kind: ini_io.read_value_from_disk( ini, chs.repo_key( TEMPLATE, kind ) ) or "" )
    broken = [ key for key, text in values.items() if "\n" in text or "\r" in text ]
    if broken: raise OnboardRefused( f"{broken[ 0 ]}: a value must be one line" )
    check_values( name, lambda key: values.get( key, "" ), checkout )
    taken = [ key for key in list( values )[ 2: ] if ini_io.read_value_from_disk( ini, key ) is not None ]
    registry = job_registry.load_registry( root )
    if taken or name in chs.registry_repo_names( registry ): raise OnboardRefused( f"{name} is already onboarded or half onboarded: {', '.join( taken ) or 'it has registry rows'}" )
    rows = new_rows( registry, name, checkout, args.owner, args.manager )
    with open( os.path.join( root, job_registry.REGISTRY_FILE ), encoding="utf-8" ) as handle: raw = json.load( handle )      # the file as written, not the checked shape
    busy = busy_times( raw[ "jobs" ] + [ row for row in rows if not row[ "job" ].startswith( RETIMED_JOB ) ] )
    for row in rows:
        if row[ "job" ].startswith( RETIMED_JOB ): move_to_free_time( row, busy )
    at   = max( i for i, job in enumerate( raw[ "jobs" ] ) if chs.repo_of( job ) == TEMPLATE ) + 1
    raw[ "jobs" ][ at:at ] = rows
    compose_text, folders = None, []
    if args.part == "all":
        with open( compose, encoding="utf-8" ) as handle: compose_text, folders = compose_edit( handle.read(), name )
        data_base = os.path.realpath( fleet_data_root( checkout ).parent )
        stray     = [ folder for folder in folders if os.path.realpath( os.path.dirname( os.path.dirname( folder ) ) ) != data_base ]
        if stray: raise OnboardRefused( f"{COMPOSE_REL} would mount {stray[ 0 ]}, but this host's jobs write under {data_base}, so the servers would read a folder no job writes. Set DEEPILY_DATA_DIR to the data folder the compose file mounts, or use --part settings and --part host" )
    planned  = lambda key: values.get( key, "" )
    off      = [ SHADOW_JOB ] + ( [ LIBRARIAN_JOB ] if args.part == "all" and missing_wiki( checkout, planned ) is not None else [ ] )
    keep     = lambda path: [ ( key, text ) for key, text in values.items() if ini_io.read_value_from_disk( path, key ) is None ]
    switches = [ ( f"cron job {row[ 'job' ]} enabled", "false" if args.switches == "off" or row[ "job" ].startswith( tuple( off ) ) else "true" ) for row in rows ]
    notes    = checkout_notes( name, checkout, planned, args.switches == "on" and LIBRARIAN_JOB not in off ) if args.part == "all" else [ ]
    anchors  = { "ini": last_key( ini, f"external repo {TEMPLATE} " ), "splainer": last_key( splainer, f"external repo {TEMPLATE} " ),
                 "ini_switch": last_key( ini, "cron job ", f"-{TEMPLATE} enabled" ), "splainer_switch": last_key( splainer, "cron job ", f"-{TEMPLATE} enabled" ) }
    registry_text = json.dumps( raw, indent=2, ensure_ascii=False ) + "\n"
    with tempfile.TemporaryDirectory() as scratch:                                          # the planned registry, through the readers that would refuse it
        planned_file = os.path.join( scratch, job_registry.REGISTRY_FILE )
        os.makedirs( os.path.dirname( planned_file ) )
        with open( planned_file, "w", encoding="utf-8" ) as handle: handle.write( registry_text )
        cron_generate.managed_jobs( job_registry.load_registry( scratch ) )
    splainer_pairs = [ ]
    for key, _ in keep( splainer ):
        kind   = key[ len( f"external repo {name} " ): ]
        copied = values[ key ] == ( ini_io.read_value_from_disk( ini, chs.repo_key( TEMPLATE, kind ) ) or "" )
        text   = SPLAINER_TEXT[ kind ].format( name=name, value=values[ key ], origin=f"Copied from {TEMPLATE}" if copied else "Set with --set" )
        splainer_pairs.append( ( key, text ) )
    repos      = [ r.strip() for r in ( ini_io.read_value_from_disk( ini, REPOS_KEY ) or "" ).split( "," ) if r.strip() ]
    repos_text = ", ".join( repos + [ name ] ) if name not in repos else None
    ini_pairs  = keep( ini )
    title      = stale_set_title( name, planned )
    if "," in title: raise OnboardRefused( f"{chs.repo_key( name, chs.TITLE_KIND )} holds a comma, so its stale-set title cannot be listed in {TITLES_KEY!r}" )
    titles, continued = read_title_list( ini )
    if titles is None: raise OnboardRefused( f"{INI_REL} has no key {TITLES_KEY!r}, so the stale-set title of {name} cannot be listed" )
    if continued: raise OnboardRefused( f"{INI_REL}: {TITLES_KEY!r} continues on a second line; put the whole list on one line, then run this again" )
    titles_text = None if title in titles else ", ".join( titles + [ title ] )
    ini_keys   = [ anchors[ "ini" ], anchors[ "ini_switch" ] ] + ( [ REPOS_KEY ] if repos_text is not None else [ ] ) + [ key for key, _ in ini_pairs + switches ]
    splainer_keys = [ anchors[ "splainer" ], anchors[ "splainer_switch" ] ] + [ key for key, _ in splainer_pairs + switches ]
    for path, key in [ ( ini, key ) for key in ini_keys ] + [ ( splainer, key ) for key in splainer_keys ]:
        try:
            ini_io.locate_key( path, key )      # the writer's own refusal, met before anything is written
        except ini_io.KeyNotFound:
            pass                                # a key the run adds
        except ini_io.KeyDefinedTwice as e:
            raise OnboardRefused( str( e ) ) from e
    written   = { key for key, _ in ini_pairs }
    kept_keys = { key for key in values if key not in written }
    held      = { key: ini_io.read_value_from_disk( ini, key ) for key in kept_keys }
    shown     = { REPOS_KEY: repos_text, **values } if repos_text is not None else dict( values )
    shown.update( held )
    return types.SimpleNamespace(
        kept_keys=kept_keys, switches=switches, read=planned,
        name=name, part=args.part, wants_hooks=args.wants_hooks, checkout=checkout, root=root, ini=ini, splainer=splainer, compose=compose, values=shown, rows=rows, folders=folders,
        notes=notes,
        title=title, titles_text=titles_text, repos_text=repos_text, ini_pairs=ini_pairs, splainer_pairs=splainer_pairs,
        ini_switches=switches, splainer_switches=[ ( key, SWITCH_TEXT.format( job=key.split()[ 2 ], value=value ) ) for key, value in switches ],
        anchors=anchors, registry_text=registry_text, compose_text=compose_text,
        jev_limit=int( values[ chs.repo_key( name, chs.JEV_LIMIT_KIND ) ] ), ledger=str( rl.ledger_path( checkout ) ), data_root=str( fleet_data_root( checkout ) ),
        hooks=[ "bash", os.path.join( root, HOOKS_REL ), "--target", checkout, "--chain-dir", chain ],
    )


def write_pairs( path, pairs, anchor ):
    """
    Add keys to a configuration file, each after the one before.

    Requires:
        - pairs is a list of ( key, text ) for keys the file lacks; anchor is a key the file defines once

    Ensures:
        - the first key lands after anchor's line and every later key after the key before it, aligned to its anchor's column
        - returns the key the last line holds, so a later call can continue after it

    Raises:
        - KeyNotFound or KeyDefinedTwice from the writer, before that key is written
    """
    for key, text in pairs:
        ini_io.write_text_to_disk( path, key, text, insert_after=anchor )
        anchor = key
    return anchor


def apply( p, run, out ):
    """
    Make every write the plan holds, in order, and say each one.

    Requires:
        - p is what plan or plan_host returned; run is plan's runner; out is a text stream

    Ensures:
        - part "all" makes the Lupin writes then the host writes; "settings" only the Lupin writes; "host" only the host writes
        - returns the hook line a person must add when the repo tracks its own hooks folder, else None
        - prints one line per step as it finishes

    Raises:
        - whatever a step raises; main names the steps done before it
    """
    if p.part != "host": apply_settings( p, out )
    if p.part == "settings": return None
    return apply_host( p, run, out )


def apply_settings( p, out ):
    """
    Write the Lupin files of the plan.

    They are the INI and splainer keys, the switches, the registry rows, and the compose file when the plan holds its text.

    Requires:
        - p is what plan returned; out is a text stream

    Ensures:
        - every key, switch and row is written, and the stale-set title is listed; the compose file is written only when p.compose_text is not None

    Raises:
        - whatever a write raises
    """
    if p.repos_text is not None: ini_io.write_text_to_disk( p.ini, REPOS_KEY, p.repos_text )
    if p.titles_text is not None: ini_io.write_text_to_disk( p.ini, TITLES_KEY, p.titles_text )
    write_pairs( p.ini, p.ini_pairs, p.anchors[ "ini" ] )
    write_pairs( p.splainer, p.splainer_pairs, p.anchors[ "splainer" ] )
    write_pairs( p.ini, p.ini_switches, p.anchors[ "ini_switch" ] )
    write_pairs( p.splainer, p.splainer_switches, p.anchors[ "splainer_switch" ] )
    out.write( f"done: keys in {INI_REL} and {SPLAINER_REL}\n" )
    out.write( f"done: job switches {', '.join( f'{key} = {value}' for key, value in p.ini_switches )}\n" )
    out.write( f"done: {p.title} is listed in {TITLES_KEY!r}\n" )
    write_atomically( os.path.join( p.root, job_registry.REGISTRY_FILE ), p.registry_text )
    out.write( f"done: {len( p.rows )} registry rows ({', '.join( row[ 'job' ] for row in p.rows )})\n" )
    if p.compose_text is not None:
        write_atomically( p.compose, p.compose_text )
        out.write( f"done: {COMPOSE_REL} mounts and {EXTRA_ROOTS} in {', '.join( SERVICES )}\n" )


def apply_host( p, run, out ):
    """
    Make the host writes of the plan: the data folders, the Jev ledger and the git hooks.

    Requires:
        - p is what plan or plan_host returned; run is main's runner; out is a text stream

    Ensures:
        - the data root and the plan's compose folders exist; the ledger holds the Jev limit and has no drift
        - without p.wants_hooks the hook installer is never run and its command is printed; otherwise it is run
        - returns the hook line a person must add when the repo tracks its own hooks folder, else None

    Raises:
        - RuntimeError when the hook installer cannot run; whatever a ledger step raises
    """
    for folder in [ p.data_root ] + p.folders: os.makedirs( folder, exist_ok=True )
    out.write( f"done: host folders {', '.join( [ p.data_root ] + p.folders )}\n" )
    tokens = p.jev_limit
    outcome = ledger_sync.sync( p.ledger, tokens, "code_health_onboard", f"onboarding {p.name}" )
    ledger_sync.check_drift( rl.AccountLedger( p.ledger ), tokens, chs.repo_key( p.name, chs.JEV_LIMIT_KIND ) )
    out.write( f"done: ledger {p.ledger} {outcome}, limit {tokens}, no drift\n" )
    if not p.wants_hooks:
        out.write( f"skipped: git hooks (--hooks was not given); to install them later run: {shlex.join( p.hooks )}\n" )
        return None
    hooks = run( p.hooks )
    out.write( hooks.stdout )
    if hooks.returncode == 2: raise RuntimeError( f"{HOOKS_REL} could not run: {hooks.stderr.strip()}" )
    if hooks.returncode == 0:
        out.write( "done: git hooks linked\n" )
        return None
    return f"the hooks of {p.name} are in the way (above); its own pre-commit should run {p.hooks[ -1 ]}/{CHAIN_SCRIPTS[ 0 ]}"


def final_check( p ):
    """
    Read the onboarded repo back from disk through the real readers.

    Requires:
        - apply finished for p

    Ensures:
        - returns None when every per-repo key reads back, every registry repo name matches its checkout and the ledger has no drift

    Raises:
        - OnboardRefused from check_values, CodeHealthSettingError from the name check, LedgerDrift from the drift check
    """
    read   = lambda key: ini_io.read_value_from_disk( p.ini, key ) or ""
    config = types.SimpleNamespace( get=lambda key, default="", silent=True: read( key ) )
    check_values( p.name, read, p.checkout )
    chs.check_registry_names( job_registry.load_registry( p.root ), config )
    ledger_sync.check_repo( config, p.name, p.ledger )


HOST_ENV = 'DEEPILY_DATA_DIR=<data-root> LUPIN_CC_VENV=<venv> PATH="$HOME/.local/bin:$PATH"'


def host_command( p ):
    """
    Write the host-part command the settings part prints for a person to run later.

    The placeholders stop a paste from running as printed, because the shell reads `<` as a redirect.

    Requires:
        - p is what plan returned for part "settings"

    Ensures:
        - returns the command line with the three variables a plain SSH shell lacks, as placeholders, then a line naming them
        - the command carries --hooks when the settings run was given it, and otherwise installs no hooks
    """
    hooks = " --hooks" if p.wants_hooks else ""
    return ( f"  {HOST_ENV} python -m lupin_mcp.code_health_onboard {p.name} --part host --checkout {shlex.quote( p.checkout )}{hooks}\n"
             "  replace <data-root> with that host's fleet data folder and <venv> with a venv that holds the reuse tools' packages\n" )


def main( argv=None, root=None, run=None, out=None ):
    """
    Onboard one repo from the command line.

    Requires:
        - root is the Lupin checkout, or None for the project root; run is None for subprocess.run with captured text

    Ensures:
        - returns EXIT_REFUSED, naming the cause, when a check fails before any write
        - with --dry-run, prints the plan and build_dry_run_report, and writes nothing
        - returns EXIT_PARTIAL, naming the failing step, when a write fails, and EXIT_OK when every step and the final check pass
        - always ends with the commands a person runs next when it wrote anything

    Raises:
        - SystemExit from argparse for a bad argument
    """
    import cosa.utils.util as cu
    out    = out if out is not None else sys.stdout
    run    = run or RUN
    root   = root or cu.get_project_root()
    parser = argparse.ArgumentParser( description="Onboard a repository to the code-health services." )
    parser.add_argument( "name" )
    parser.add_argument( "--owner", help="persona who owns the rows code health files (all and settings)" )
    parser.add_argument( "--manager", help="manager persona who chases them (all and settings)" )
    parser.add_argument( "--jev-token-limit", type=int, help="(all and settings)" )
    parser.add_argument( "--ceiling", type=int, help="most judge calls one duplicate-check run may make (all and settings)" )
    parser.add_argument( "--set", dest="sets", action="append", default=[], help="<kind>=<value> for any other per-repo kind" )
    parser.add_argument( "--checkout", default=None, help="the repo's host checkout; default is <projects>/<name>" )
    parser.add_argument( "--part", choices=( "all", "settings", "host" ), default="all", help="settings: the Lupin files only, to commit; host: the folders, ledger and hooks, after that commit is deployed" )
    hooks = parser.add_mutually_exclusive_group()
    hooks.add_argument( "--hooks", dest="wants_hooks", action="store_true", help="install the blocking git hooks; by default their command is only printed" )
    hooks.add_argument( "--no-hooks", dest="wants_hooks", action="store_false", help="the default: do not run the hook installer" )
    parser.add_argument( "--switches", choices=( "on", "off" ), default="off", help="on writes the new jobs' switches true; the default, off, writes them false" )
    parser.add_argument( "--dry-run", action="store_true", help="write nothing in the repo, Lupin or the data root; counting a Dart repo may change the Dart SDK's own caches" )
    parser.set_defaults( wants_hooks=False )
    args = parser.parse_args( argv )
    if args.part != "host":
        missing = [ f"--{flag.replace( '_', '-' )}" for flag in ( "owner", "manager", "jev_token_limit", "ceiling" ) if getattr( args, flag ) is None ]
        if missing: parser.error( f"--part {args.part} needs {', '.join( missing )}" )
    try:
        p = plan_host( root, args, run ) if args.part == "host" else plan( root, args, run )
    except ( OnboardRefused, ValueError, OSError ) as e:
        out.write( f"REFUSED, nothing was written: {e}\n" )
        return EXIT_REFUSED
    if args.dry_run and args.part == "host":
        out.write( f"dry run, host part for {p.name} at {p.checkout}: data root {p.data_root}, ledger {p.ledger}; nothing was written\n" )
        out.writelines( f"{line}\n" for line in build_dry_run_report( p ) )
        out.writelines( f"note: {note}\n" for note in p.notes )
        return EXIT_OK
    if args.dry_run:
        out.write( f"dry run for {p.name} at {p.checkout}: {len( p.ini_pairs )} INI keys, {len( p.rows )} registry rows, {len( p.folders )} mounts in each server, ledger {p.ledger}; nothing was written\n" )
        out.writelines( f"{line}\n" for line in build_dry_run_report( p ) )
        out.writelines( f"note: {note}\n" for note in p.notes )
        return EXIT_OK
    try:
        action = apply( p, run, out )
        if p.part != "settings": final_check( p )
    except Exception as e:
        out.write( f"STOPPED PARTWAY: {type( e ).__name__}: {e}. The lines above are the steps done; the step after them did not finish.\n" )
        return EXIT_PARTIAL
    if action is not None: out.write( f"ACTION for {p.name}'s own session: {action}\n" )
    if p.part == "settings":
        out.write( f"next: commit {INI_REL}, {SPLAINER_REL} and {job_registry.REGISTRY_FILE}, merge, deploy it to the host of {p.checkout}, and there run:\n" )
        out.write( host_command( p ) )
        return EXIT_OK
    import cosa.repo.symindex.librarian_tick as librarian_tick
    out.writelines( f"note: {note}\n" for note in p.notes )
    out.write( "next, by a person (a seat installs nothing in cron):\n" )
    if p.compose_text is not None: out.write( f"  commit: {INI_REL}, {SPLAINER_REL}, {job_registry.REGISTRY_FILE} and {COMPOSE_REL} in {p.root}\n" )
    out.write( f"  cron:   {librarian_tick.install_command( p.root )}\n" )
    if p.compose_text is None:
        out.write( f"  servers: this part edits no compose file; they read {p.data_root} only if compose already mounts it (src/docs/code-health-onboarding.md, Two hosts)\n" )
        return EXIT_OK
    out.write( "  :7999:  docker compose up -d --force-recreate lupin-rest-dev\n" )
    out.write( "  :8000:  docker compose up -d --force-recreate lupin-rest-test, once `python -m cosa.rest.venue_idle --port 8000` exits 0\n" )
    return EXIT_OK


if __name__ == "__main__":
    sys.exit( main() )
