"""Census guard: every job that reads a switch has its INI key, and no other job has one."""
import json
import re

import cosa.utils.util as cu
from lupin_mcp.cron_switch_read import parse_switch

REGISTRY = "/src/conf/job-registry.json"
INI      = "/src/conf/lupin-app.ini"
SPLAINER = "/src/conf/lupin-app-splainer.ini"
# The old keys of renamed jobs, and of a job taken out of the registry (judge-revalidation, 17 Dec 2026). No commit may remove a switch line, so each stays, read by nothing, until Rick removes it by hand.
RETIRED  = ( "cron job vector-refresh enabled", "cron job duplicate-check enabled", "cron job wiki-librarian enabled", "cron job shadow-audit enabled", "cron job judge-revalidation enabled" )


def read( path ):
    with open( cu.get_project_root() + path, encoding="utf-8" ) as handle: return handle.read()


def registry_jobs():
    return json.loads( read( REGISTRY ) )[ "jobs" ]


def switch_values( text ):
    """Ensures: returns { key: value text } for every switch line that is not retired."""
    return { m.group( 1 ): m.group( 2 ) for m in re.finditer( r"^(cron job \S+ enabled)\s*=\s*(\S*)\s*$", text, re.MULTILINE ) if m.group( 1 ) not in RETIRED }


def missing_switches( jobs, ini_text ):
    """
    Ensures: returns the jobs that read a switch but lack a true or false canonical key.

    A job reads a switch when it is cron-managed or names a switch_reader.
    """
    have = switch_values( ini_text )
    return [ j[ "job" ] for j in jobs if ( j.get( "cron_managed" ) or j.get( "switch_reader" ) ) and ( j.get( "enabled_key" ) != f"cron job {j[ 'job' ]} enabled" or have.get( j.get( "enabled_key" ) ) not in ( "true", "false" ) ) ]


def test_the_registry_holds_thirty_eight_cron_managed_jobs_and_each_has_a_switch_in_the_ini():
    jobs = registry_jobs()
    assert len( jobs ) == 52 and len( [ j for j in jobs if j.get( "cron_managed" ) ] ) == 38
    assert missing_switches( jobs, read( INI ) ) == []


def test_a_job_outside_cron_management_carries_a_key_only_when_it_names_the_loop_that_reads_it():
    unmanaged = [ j for j in registry_jobs() if not j.get( "cron_managed" ) ]
    assert len( unmanaged ) == 14
    assert [ j[ "job" ] for j in unmanaged if "enabled_key" in j and not j.get( "switch_reader" ) ] == []
    assert sorted( switch_values( read( INI ) ) ) == sorted( j[ "enabled_key" ] for j in registry_jobs() if "enabled_key" in j )


def test_every_switch_reads_as_on_or_off_and_no_test_pins_which():
    """
    Every switch reads on or off, and no value is pinned.

    Ensures: Rick flips values through the endpoint, so only the key set and a readable value are asserted.
    """
    have = switch_values( read( INI ) )
    keys = [ j[ "enabled_key" ] for j in registry_jobs() if "enabled_key" in j ]
    assert len( keys ) > 0
    assert sorted( have ) == sorted( keys )
    assert [ k for k in keys if parse_switch( have[ k ] ) is None ] == []


def test_every_switch_has_a_splainer_twin():
    twins = [ k for k in re.findall( r"^(cron job \S+ enabled)\s*=", read( SPLAINER ), re.MULTILINE ) if k not in RETIRED ]
    assert sorted( switch_values( read( INI ) ) ) == sorted( twins )


def test_the_guard_goes_red_when_one_switch_is_deleted_from_the_ini():
    cut = "\n".join( l for l in read( INI ).split( "\n" ) if not l.startswith( "cron job disk-report enabled" ) )
    assert cut != read( INI )
    assert missing_switches( registry_jobs(), cut ) == [ "disk-report" ]


def test_the_guard_goes_red_when_a_managed_job_has_no_enabled_key():
    jobs = [ dict( j ) for j in registry_jobs() ]
    first = next( j for j in jobs if j.get( "cron_managed" ) )
    first.pop( "enabled_key" )
    assert missing_switches( jobs, read( INI ) ) == [ first[ "job" ] ]
