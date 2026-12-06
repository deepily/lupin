"""
Both server services mount the mobile data folders read-only at the host paths.

Venue: :7999-eligible. Static: no docker and no network.
"""
import os

import pytest
import yaml

import cosa.utils.util as cu

BASE = "/mnt/DATA01/include/www.deepily.ai/projects-data/lupin-mobile"


@pytest.mark.parametrize( "service", [ "lupin-rest-dev", "lupin-rest-test" ] )
@pytest.mark.parametrize( "folder", [ "code-health", "reuse-review" ] )
def test_the_mobile_folder_is_mounted_read_only_at_the_same_path( service, folder ):
    with open( os.path.join( cu.get_project_root(), "docker-compose.yml" ), encoding="utf-8" ) as handle: doc = yaml.safe_load( handle )
    volumes = [ v for v in doc[ "services" ][ service ][ "volumes" ] if isinstance( v, str ) ]
    assert f"{BASE}/{folder}:{BASE}/{folder}:ro" in volumes
