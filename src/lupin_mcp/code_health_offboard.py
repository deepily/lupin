"""
Take a repository off the code-health services: the undo of lupin_mcp.code_health_onboard.

    python -m lupin_mcp.code_health_offboard <name> [--part all|settings|host] [--checkout <path>] [--dry-run]

--part settings runs where Lupin is committed. It removes the repo's keys and job switches from both INI files, its
registry rows, and its mounts and search root in docker-compose.yml.
Its stale-set ticket title leaves the self-closing list unless another registered repo has the same title.
The doc-viewer entry (`external repos`, `path`, `allowed prefixes`) goes only when the splainer says the
onboarding wrote it.
--part host runs where the checkout lives. It removes the two git hook links and nothing else.
--part all, the default, does both. A half-onboarded repo is cleaned the same way.

It deletes no data. The fleet data folder holds the spend ledger and the call log, so it is named and left.
It installs and removes no cron line: the generator forgets a removed job, so the lines to delete are printed.
Compose files other than docker-compose.yml are edited by hand, and the lines that still name the repo are printed.

Exit codes: 0 done, 1 refused before any write, 2 stopped partway.
"""
import argparse
import json
import os
import re
import sys
import types

from cosa.repo import code_health_settings as chs
from cosa.rest import job_registry
from cosa.utils.csv_text import split_csv
from lupin_cli.claude_code.hooks.lib.heartbeat_hold import fleet_data_root
from lupin_mcp import code_health_onboard as ob
from lupin_mcp import cron_generate
from lupin_mcp import fleet_cap_ini_io as ini_io
from lupin_mcp import reuse_ledger_sync as ledger_sync

WRITTEN_BY  = "Written by the code-health onboarding."
HAND_EDITED = ( "docker-compose.cloud-gpu.yml", "docker-compose.vm-test-overlay.yml" )


def compose_remove( text, name ):
    """
    Take a repo's data mounts and search root out of both servers of the compose file.

    Requires:
        - text is the compose file

    Ensures:
        - a data base is a folder that holds the template repo's folder on an EXTRA_ROOTS line; with none, nothing changes
        - a line is removed when it mounts a folder `<data base>/<name>/...` in the short `- source:target` form
        - the repo's folders are taken out of each EXTRA_ROOTS line, which otherwise keeps its order
        - every other line is unchanged, and a text that names none of the repo's folders comes back as it was
    """
    lines = text.split( "\n" )
    roots = [ r for line in lines if line.strip().startswith( f"{ob.EXTRA_ROOTS}:" ) for r in line.split( ":", 1 )[ 1 ].strip().split( ":" ) ]
    mine  = tuple( f"{r.split( f'/{ob.TEMPLATE}/' )[ 0 ]}/{name}/" for r in roots if f"/{ob.TEMPLATE}/" in r )
    kept  = []
    for line in lines:
        if line.strip().startswith( "- " ) and line.strip()[ 2: ].startswith( mine ): continue
        if line.strip().startswith( f"{ob.EXTRA_ROOTS}:" ):
            head, value = line.split( ":", 1 )
            line = f"{head}: {':'.join( root for root in value.strip().split( ':' ) if not root.startswith( mine ) )}"
        kept.append( line )
    return "\n".join( kept )


def naming_lines( root, name ):
    """
    List the lines of the hand-edited compose files that still name the repo.

    Requires:
        - root is the Lupin checkout

    Ensures:
        - returns `<file>:<line number>` for each line holding the name as a whole path part, in file order
        - a repo whose name only starts with this one is not matched; a file that is absent adds nothing
    """
    whole = re.compile( rf"/{re.escape( name )}(?![A-Za-z0-9_.-])" )
    found = []
    for rel in HAND_EDITED:
        path = os.path.join( root, rel )
        if not os.path.isfile( path ): continue
        with open( path, encoding="utf-8" ) as handle:
            found += [ f"{rel}:{number}" for number, line in enumerate( handle.read().split( "\n" ), 1 ) if whole.search( line ) ]
    return found


def plan_settings( root, name ):
    """
    Work out every Lupin write the removal makes, writing nothing.

    Requires:
        - root is the Lupin tree; name passed ob.check_name

    Ensures:
        - returns a namespace: the INI and splainer keys present, the new `external repos` text or None, the registry text and
          removed rows or None, the compose text or None,
          the self-closing list without the repo's title or None, the cron tags of the removed rows, and whether the doc viewer entry stays
        - the switch keys are those of the repo's rows and of the rows an onboarding copies, so a half-removed repo is finished

    Raises:
        - ob.OnboardRefused when there is nothing of this repo to remove
        - ob.OnboardRefused when the self-closing list continues on a second line, or its key is defined twice
        - ValueError or OSError when a file cannot be read
    """
    ini, splainer, compose = ( os.path.join( root, rel ) for rel in ( ob.INI_REL, ob.SPLAINER_REL, ob.COMPOSE_REL ) )
    with open( os.path.join( root, job_registry.REGISTRY_FILE ), encoding="utf-8" ) as handle: raw = json.load( handle )
    rows  = [ job for job in raw[ "jobs" ] if chs.repo_of( job ) == name ]
    jobs  = { job[ "job" ] for job in rows } | { job[ "job" ].replace( ob.TEMPLATE, name ) for job in raw[ "jobs" ] if chs.repo_of( job ) == ob.TEMPLATE }
    pair  = [ chs.repo_key( name, chs.CHECKOUT_PATH_WORD ), chs.repo_key( name, ob.PREFIXES_WORD ) ]
    ours  = WRITTEN_BY in ( ini_io.read_value_from_disk( splainer, pair[ 0 ] ) or "" )
    keys  = [ chs.repo_key( name, kind ) for kind in chs.PER_REPO_KINDS ] + [ f"cron job {job} enabled" for job in sorted( jobs ) ] + ( pair if ours else [] )
    held  = lambda path: [ key for key in keys if ini_io.read_value_from_disk( path, key ) is not None ]
    repos = split_csv( ini_io.read_value_from_disk( ini, ob.REPOS_KEY ) or "" )
    read  = lambda key: ini_io.read_value_from_disk( ini, key ) or ""
    title = ob.stale_set_title( name, read )                                                      # read before the keys go
    shared = any( ob.stale_set_title( other, read ) == title for other in { chs.DEFAULT_REPO, *chs.registry_repo_names( raw ) } - { name } )
    titles, continued = ob.read_title_list( ini )
    if continued: raise ob.OnboardRefused( f"{ob.INI_REL}: {ob.TITLES_KEY!r} continues on a second line; put the whole list on one line, then run this again" )
    titles = titles or []
    registry_text = None
    if rows:
        raw[ "jobs" ] = [ job for job in raw[ "jobs" ] if chs.repo_of( job ) != name ]
        registry_text = json.dumps( raw, indent=2, ensure_ascii=False ) + "\n"
    with open( compose, encoding="utf-8" ) as handle: before = handle.read()
    after = compose_remove( before, name )
    p = types.SimpleNamespace(
        ini=ini, splainer=splainer, compose=compose, root=root, ini_keys=held( ini ), splainer_keys=held( splainer ),
        repos_text=", ".join( repo for repo in repos if repo != name ) if ours and name in repos else None,
        titles_text=", ".join( t for t in titles if t != title ) if title in titles and not shared else None,
        registry_text=registry_text, rows=[ job[ "job" ] for job in rows ], compose_text=after if after != before else None,
        tags=[ job[ "cron_tag" ] for job in rows if job.get( "cron_tag" ) ], viewer_stays=not ours and name in repos,
    )
    if not ( p.ini_keys or p.splainer_keys or p.rows or p.compose_text is not None or p.repos_text is not None or p.titles_text is not None ):
        raise ob.OnboardRefused( f"{name} has no code-health key, registry row or compose mount in {root}, so there is nothing to remove" )
    return p


def apply_settings( p, out ):
    """
    Make the Lupin writes of a removal plan, and say each one.

    Requires:
        - p is what plan_settings returned; out is a text stream

    Ensures:
        - the keys, switches, `external repos` entry, self-closing title, rows and compose lines of the plan are gone
        - a registry the cron generator refuses is put back as it was before the error is raised

    Raises:
        - whatever a write raises
    """
    if p.repos_text is not None: ini_io.write_text_to_disk( p.ini, ob.REPOS_KEY, p.repos_text )
    if p.titles_text is not None: ini_io.write_text_to_disk( p.ini, ob.TITLES_KEY, p.titles_text )
    for rel, path, keys in ( ( ob.INI_REL, p.ini, p.ini_keys ), ( ob.SPLAINER_REL, p.splainer, p.splainer_keys ) ):
        out.write( f"done: {ini_io.remove_keys_from_disk( path, keys )} lines removed from {rel}\n" )
    if p.registry_text is not None:
        registry_path = os.path.join( p.root, job_registry.REGISTRY_FILE )
        with open( registry_path, encoding="utf-8" ) as handle: original = handle.read()
        ob.write_atomically( registry_path, p.registry_text )
        try:
            cron_generate.managed_jobs( job_registry.load_registry( p.root ) )
        except ValueError:
            ob.write_atomically( registry_path, original )
            raise
        out.write( f"done: registry rows removed ({', '.join( p.rows )})\n" )
    if p.compose_text is not None:
        ob.write_atomically( p.compose, p.compose_text )
        out.write( f"done: mounts and {ob.EXTRA_ROOTS} entry removed from {ob.COMPOSE_REL}\n" )


def host_checkout_of( root, name, checkout ):
    """
    Find the checkout whose hooks a removal takes out.

    Requires:
        - root is the Lupin tree; checkout is the --checkout text or None

    Ensures:
        - returns the real path of --checkout, else of the registry rows' repo_root, else of <projects>/<name> beside root

    Raises:
        - CodeHealthSettingError when the rows name more than one checkout and no --checkout picks one
    """
    if checkout: return os.path.realpath( checkout )
    registry = job_registry.load_registry( root )
    if any( chs.repo_of( job ) == name and job.get( "repo_root" ) for job in registry[ "jobs" ] ): return os.path.realpath( ledger_sync.host_checkout( registry, name ) )
    return os.path.realpath( os.path.join( os.path.dirname( os.path.realpath( root ) ), name ) )


def remove_hooks( root, checkout, run, out ):
    """
    Take the two hook links out of the checkout, through the installer.

    Requires:
        - checkout is a folder; run is a runner like ob.RUN

    Ensures:
        - prints what the installer printed
        - returns True when it left something for a person to look at, else False

    Raises:
        - RuntimeError when the installer could not run
    """
    result = run( [ "bash", os.path.join( root, ob.HOOKS_REL ), "--remove", "--target", checkout, "--chain-dir", os.path.join( root, ob.CHAIN_DIR_REL ) ] )
    out.write( result.stdout )
    if result.returncode not in ( 0, 1 ): raise RuntimeError( f"{ob.HOOKS_REL} could not run: {result.stderr.strip()}" )
    return result.returncode == 1


def main( argv=None, root=None, run=None, out=None ):
    """
    Remove one repo from the command line.

    Requires:
        - root is the Lupin checkout, or None for the project root; run is None for subprocess.run with captured text

    Ensures:
        - returns ob.EXIT_REFUSED, naming the cause, when a check fails before any write
        - with --dry-run, prints the plan and writes nothing
        - hooks go first, then the Lupin files; --part all skips the hooks, saying so, when the checkout is not on this host
        - returns ob.EXIT_PARTIAL when a write fails, else ob.EXIT_OK, after printing what a person still does

    Raises:
        - SystemExit from argparse for a bad argument
    """
    import cosa.utils.util as cu
    out    = out if out is not None else sys.stdout
    run    = run or ob.RUN
    root   = root or cu.get_project_root()
    parser = argparse.ArgumentParser( description="Take a repository off the code-health services." )
    parser.add_argument( "name" )
    parser.add_argument( "--part", choices=( "all", "settings", "host" ), default="all", help="settings: the Lupin files only, to commit; host: the git hooks" )
    parser.add_argument( "--checkout", default=None, help="the repo's host checkout; default is its registry rows', else <projects>/<name>" )
    parser.add_argument( "--dry-run", action="store_true" )
    args = parser.parse_args( argv )
    try:
        name     = ob.check_name( args.name )
        checkout = host_checkout_of( root, name, args.checkout )
        here     = os.path.isdir( checkout )
        if args.part == "host" and not here: raise ob.OnboardRefused( f"{checkout} is not a folder on this host; give --checkout" )
        p        = plan_settings( root, name ) if args.part != "host" else None
    except ( ob.OnboardRefused, ValueError, OSError ) as e:
        out.write( f"REFUSED, nothing was written: {e}\n" )
        return ob.EXIT_REFUSED
    if args.dry_run:
        if p is not None: out.write( f"dry run for {name}: {len( p.ini_keys )} INI lines, {len( p.splainer_keys )} splainer lines, {len( p.rows )} registry rows, self-closing title {'removed' if p.titles_text is not None else 'unchanged'}, compose {'edited' if p.compose_text is not None else 'unchanged'}\n" )
        if args.part != "settings": out.write( f"dry run for {name}: hooks of {checkout} {'would be removed' if here else 'skipped, the checkout is not here'}\n" )
        out.write( "nothing was written\n" )
        return ob.EXIT_OK
    left = False
    try:
        if args.part != "settings":
            if here: left = remove_hooks( root, checkout, run, out )
            else:    out.write( f"skipped: git hooks, because {checkout} is not on this host; run --part host where it is\n" )
        if p is not None: apply_settings( p, out )
    except Exception as e:
        out.write( f"STOPPED PARTWAY: {type( e ).__name__}: {e}. The lines above are the steps done; the step after them did not finish.\n" )
        return ob.EXIT_PARTIAL
    if left: out.write( f"ACTION: look at the hooks of {name} named above\n" )
    if here: out.write( f"kept: {fleet_data_root( checkout )} holds the spend ledger and the call log; delete it by hand only if nothing else uses it\n" )
    if p is None: return ob.EXIT_OK
    if p.viewer_stays: out.write( f"kept: the doc viewer entry of {name}, which the onboarding did not write\n" )
    out.write( f"next: commit {ob.INI_REL}, {ob.SPLAINER_REL}, {job_registry.REGISTRY_FILE} and {ob.COMPOSE_REL} as changed, then recreate the servers\n" )
    if p.tags: out.write( f"next, by a person: delete the cron lines ending in {', '.join( f'# {tag}' for tag in p.tags )} (crontab -e); the generator no longer knows them\n" )
    for line in naming_lines( root, name ): out.write( f"next, by hand: {line} still names {name}\n" )
    return ob.EXIT_OK


if __name__ == "__main__":
    sys.exit( main() )
