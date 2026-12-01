"""
Every per-repo code-health job in the job registry names the repo it works for.

A catalog code is per-repo once any of its rows carries a `repo` key. From then on every row of that
code, Lupin's own included, must name its repo in its title and description.

Venue: :7999-eligible. Reads one tracked file.
"""
import copy

import cosa.rest.job_registry as jr
import cosa.utils.util as cu
from cosa.repo import code_health_settings as chs

LABELS = { "lupin": "Lupin", "lupin-mobile": "mobile app" }      # a repo not listed here is named by its registry name

AWAITING_ITS_OWN_TICKET = { "vector-refresh" }                   # Rick, 30 Nov 2026: Lupin's vector refresh title has its own ticket


def per_repo_jobs( jobs ):
    """Ensures: returns every row whose catalog code has at least one row carrying a `repo` key."""
    codes = { j[ "catalog" ] for j in jobs if "repo" in j }
    return [ j for j in jobs if j[ "catalog" ] in codes ]


def unnamed( jobs, field ):
    """Ensures: returns the per-repo rows whose field lacks their repo name, waiting rows aside."""
    return [ j[ "job" ] for j in per_repo_jobs( jobs )
             if j[ "job" ] not in AWAITING_ITS_OWN_TICKET and LABELS.get( chs.repo_of( j ), chs.repo_of( j ) ) not in j[ field ] ]


def registry_jobs():
    """Ensures: returns the job rows of this tree's registry."""
    return jr.load_registry( cu.get_project_root() )[ "jobs" ]


def test_every_per_repo_job_names_its_repo_in_its_title_and_description():
    jobs  = registry_jobs()
    found = { j[ "job" ] for j in per_repo_jobs( jobs ) }
    assert { "duplicate-check", "duplicate-check-lupin-mobile", "wiki-librarian", "wiki-librarian-lupin-mobile" } <= found
    assert unnamed( jobs, "title" ) == []
    assert unnamed( jobs, "description" ) == []


def third_repo_row( jobs, **over ):
    """Ensures: returns a duplicate-check row of an unlisted repo, with the given fields."""
    return { **next( j for j in jobs if j[ "job" ] == "duplicate-check" ), "job": "duplicate-check-third", "repo": "third-repo", **over }


def test_every_removed_repo_name_is_reported():
    jobs = registry_jobs()
    jobs = [ *jobs, third_repo_row( jobs, title="Duplicate check (third-repo)", description="Checks third-repo." ) ]
    assert unnamed( jobs, "title" ) == [] and unnamed( jobs, "description" ) == []
    for job in [ j[ "job" ] for j in per_repo_jobs( jobs ) if j[ "job" ] not in AWAITING_ITS_OWN_TICKET ]:
        for field in ( "title", "description" ):
            broken = copy.deepcopy( jobs )
            row    = next( j for j in broken if j[ "job" ] == job )
            row[ field ] = row[ field ].replace( LABELS.get( chs.repo_of( row ), chs.repo_of( row ) ), "" )
            assert unnamed( broken, field ) == [ job ], ( job, field )


def test_every_third_repo_row_must_name_itself():
    jobs  = registry_jobs()
    assert unnamed( [ *jobs, third_repo_row( jobs ) ], "title" ) == [ "duplicate-check-third" ]


def test_every_waiting_job_still_needs_its_exception():
    jobs = registry_jobs()
    for job in AWAITING_ITS_OWN_TICKET:
        rows = [ j for j in per_repo_jobs( jobs ) if j[ "job" ] == job and LABELS.get( chs.repo_of( j ), chs.repo_of( j ) ) not in j[ "title" ] ]
        assert rows, f"{job} is renamed or names its repo now; take it out of AWAITING_ITS_OWN_TICKET"
