"""
Both server services name both extra reuse-review folders the search reads.

Venue: :7999-eligible. Static: no docker and no network.
"""
import os

import pytest
import yaml

import cosa.utils.util as cu

DATA  = "/mnt/DATA01/include/www.deepily.ai/projects-data"
ROOTS = [ f"{DATA}/lupin-mobile/reuse-review", f"{DATA}/planning-is-prompting/reuse-review" ]


@pytest.mark.parametrize( "service", [ "lupin-rest-dev", "lupin-rest-test" ] )
def test_the_search_reads_the_extra_folders_that_the_service_mounts( service ):
    with open( os.path.join( cu.get_project_root(), "docker-compose.yml" ), encoding="utf-8" ) as handle: doc = yaml.safe_load( handle )
    config = doc[ "services" ][ service ]
    assert config[ "environment" ][ "LUPIN_REUSE_REVIEW_EXTRA_ROOTS" ] == ":".join( ROOTS )
    for root in ROOTS: assert f"{root}:{root}:ro" in config[ "volumes" ]
