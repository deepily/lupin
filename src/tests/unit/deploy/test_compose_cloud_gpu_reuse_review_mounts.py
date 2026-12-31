"""
The VM's app server can read the reuse-review vectors the host jobs write.

The test builds the allowed roots of the router from the cloud compose file. It then asks the real search
whether a host vectors folder sits under one. Venue: :7999-eligible. Static: no docker and no network.
"""
import os

import pytest
import yaml

import cosa.utils.util as cu
from cosa.repo.symindex.candidates import errors as ce
from cosa.repo.symindex.candidates.resident import ResidentSearch
from cosa.rest.routers import reuse_candidates as router

DATA  = "/mnt/lupin-data/projects-data"
REPOS = ( "lupin", "lupin-workbench", "unified-headless-wrapper-builder", "unified-headless-wrapper-trust-gate-builder" )


def service():
    """Ensures: returns the cloud app service as the compose file states it."""
    with open( os.path.join( cu.get_project_root(), "docker-compose.cloud-gpu.yml" ), encoding="utf-8" ) as handle:
        return yaml.safe_load( handle )[ "services" ][ "lupin-rest" ]


@pytest.mark.parametrize( "repo", REPOS )
def test_the_folder_is_mounted_read_only_at_the_host_path_and_never_auto_created( repo ):
    folder = f"{DATA}/{repo}/reuse-review"
    mounts = [ v for v in service()[ "volumes" ] if isinstance( v, dict ) and v[ "target" ] == folder ]
    assert mounts == [ { "type": "bind", "source": folder, "target": folder, "read_only": True, "bind": { "create_host_path": False } } ]


def allowed_search():
    """Ensures: returns a search holding the roots the router derives from this service."""
    environ = service()[ "environment" ]
    return ResidentSearch( environ[ router.ROOT_VARIABLE ], extra_roots=router.extra_roots( environ ) )


@pytest.mark.parametrize( "repo", REPOS )
def test_a_vectors_folder_of_the_repo_is_under_an_allowed_root( repo ):
    folder = f"{DATA}/{repo}/reuse-review/vectors"
    assert allowed_search()._confined( folder ) == folder


def test_a_repo_that_is_not_mounted_is_still_refused():
    with pytest.raises( ce.CandidateError ) as refused:
        allowed_search()._confined( f"{DATA}/unified-headless-wrapper/reuse-review/vectors" )
    assert refused.value.code == ce.PATH_REFUSED
