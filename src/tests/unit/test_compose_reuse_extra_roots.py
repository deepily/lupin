"""
Both server services name the mobile reuse-review folder as the search's extra root.

Venue: :7999-eligible. Static: no docker and no network.
"""
import os

import pytest
import yaml

import cosa.utils.util as cu

MOBILE = "/mnt/DATA01/include/www.deepily.ai/projects-data/lupin-mobile/reuse-review"


@pytest.mark.parametrize( "service", [ "lupin-rest-dev", "lupin-rest-test" ] )
def test_the_search_reads_the_mobile_folder_that_the_service_mounts( service ):
    with open( os.path.join( cu.get_project_root(), "docker-compose.yml" ), encoding="utf-8" ) as handle: doc = yaml.safe_load( handle )
    config = doc[ "services" ][ service ]
    assert config[ "environment" ][ "LUPIN_REUSE_REVIEW_EXTRA_ROOTS" ] == MOBILE
    assert f"{MOBILE}:{MOBILE}:ro" in config[ "volumes" ]
