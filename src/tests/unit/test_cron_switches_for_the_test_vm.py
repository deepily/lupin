"""
The test VM runs code-health jobs for unified-headless-wrapper-builder only.

Reads the shipped configuration file the way a job does, under the VM's block and under Development.
"""
import json
import pathlib

import pytest

import cosa.utils.util as cu
from lupin_mcp import fleet_cap_ini_io as ini_io

ROOT     = pathlib.Path( cu.get_project_root() )
INI      = str( ROOT / "src/conf/lupin-app.ini" )
JOBS     = [ entry for entry in json.loads( ( ROOT / "src/conf/job-registry.json" ).read_text( encoding="utf-8" ) )[ "jobs" ] if entry.get( "enabled_key" ) ]
FAMILIES = ( "duplicate-check-", "wiki-librarian-", "vector-refresh-", "shadow-audit-" )
OFF      = sorted( f"{family}{repo}" for family in FAMILIES for repo in ( "lupin", "lupin-mobile" ) )


def read( monkeypatch, block, key ):
    """Ensures: returns the key's value as a process on that configuration block reads it."""
    monkeypatch.setenv( "LUPIN_CONFIG_MGR_CLI_ARGS", f"config_path=/src/conf/lupin-app.ini splainer_path=/src/conf/lupin-app-splainer.ini config_block_id={block}" )
    return ini_io.read_value_from_disk( INI, key )


def test_every_job_reads_on_the_vm_as_on_development_except_the_eight( monkeypatch ):
    changed = sorted( entry[ "job" ] for entry in JOBS if read( monkeypatch, "Lupin:+Testing-GCS", entry[ "enabled_key" ] ) != read( monkeypatch, "Lupin:+Development", entry[ "enabled_key" ] ) )
    assert set( changed ) <= set( OFF )
    assert [ job for job in OFF if read( monkeypatch, "Lupin:+Testing-GCS", f"cron job {job} enabled" ) != "false" ] == []


@pytest.mark.parametrize( "family", FAMILIES )
def test_the_builders_jobs_have_no_vm_override( monkeypatch, family ):
    key = f"cron job {family}unified-headless-wrapper-builder enabled"
    assert read( monkeypatch, "Lupin:+Testing-GCS", key ) == read( monkeypatch, "Lupin:+Development", key )
