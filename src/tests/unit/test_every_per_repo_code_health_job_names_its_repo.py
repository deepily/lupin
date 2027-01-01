"""
Every per-repo code-health job in the job registry names the repo it works for.

A catalog code is per-repo once any of its rows carries a `repo` key. From then on every row of that
code, Lupin's own included, must name its repo in its title and description. Its job id, cron tag and
switch key name it too. The later tests cover what renaming a job can break. That is the cron lines
installed under the old name, the switch, the run history and the backfill source.

Venue: :7999-eligible. Reads tracked files and writes only under tmp_path.
"""
import configparser
import copy
import pathlib

import pytest

import cosa.rest.job_registry as jr
import cosa.utils.util as cu
from cosa.repo import code_health_settings as chs
from cosa.repo.symindex import librarian_tick as lt
from lupin_mcp import cron_generate as cg
from lupin_mcp import duplicate_check_daily as dd
from lupin_mcp import duplicate_check_status as dcs
from lupin_mcp import job_backfill as jb
from lupin_mcp import job_run
from lupin_mcp import job_summary as js
from lupin_mcp import reuse_shadow as rs

LABELS = { "lupin": "Lupin", "lupin-mobile": "mobile app" }      # a repo not listed here is named by its registry name
LUPIN_ONLY = ()                                                  # was shadow-audit-lupin (row a3e490fd); since row ffe91497 the mobile app has its own, so the catalog rule covers it
# former job id -> ( the tag its lines were installed under, its summary path, which a rename keeps )
RENAMED = {
    "duplicate-check" : ( "duplicate-check-daily", "{code_health}/duplicate-check-daily/job-summary.json" ),
    "wiki-librarian"  : ( "wiki-librarian-tick",   "{data}/librarian/job-summary.json" ),
    "shadow-audit"    : ( "reuse-shadow-audit",    "{data}/shadow-audit/job-summary.json" ),
}
ENTRY = "/work/lupin/src/scripts/cron-job.sh"
# the shape of the lines installed on 1 Dec 2026, before the rename
OLD_LINES = [ line for job, ( tag, _ ) in RENAMED.items() for line in ( f"37 11 * * * {ENTRY} {job} cron >> /d/{job}.log 2>&1 # {tag}",
                                                                        f"@reboot sleep 300 && {ENTRY} {job} boot >> /d/{job}.log 2>&1 # {tag}" ) ]
OTHERS = [ f"30 10 * * * {ENTRY} duplicate-check-lupin-mobile cron --root /m >> /m/d.log 2>&1 # duplicate-check-daily-lupin-mobile",
           f"47 10 * * * {ENTRY} wiki-librarian-lupin-mobile cron --root /m >> /m/w.log 2>&1 # wiki-librarian-tick-lupin-mobile",
           "0 3 * * * somebody-elses-line" ]


def per_repo_jobs( jobs ):
    """Ensures: returns every row whose catalog code has at least one row carrying a `repo` key."""
    codes = { j[ "catalog" ] for j in jobs if "repo" in j }
    return [ j for j in jobs if j[ "catalog" ] in codes ]


def unnamed( jobs, field ):
    """Ensures: returns the per-repo rows whose field lacks their repo name."""
    return [ j[ "job" ] for j in per_repo_jobs( jobs ) if LABELS.get( chs.repo_of( j ), chs.repo_of( j ) ) not in j[ field ] ]


def misnamed( jobs ):
    """Ensures: returns the checked rows whose id, cron tag or switch key lacks the repo."""
    rows = per_repo_jobs( jobs ) + [ j for j in jobs if j[ "job" ] in LUPIN_ONLY ]
    return [ j[ "job" ] for j in rows if not ( j[ "job" ].endswith( f"-{chs.repo_of( j )}" ) and j[ "cron_tag" ].endswith( f"-{chs.repo_of( j )}" )
                                               and j[ "enabled_key" ] == f"cron job {j[ 'job' ]} enabled" ) ]


def registry_jobs():
    """Ensures: returns the job rows of this tree's registry."""
    return jr.load_registry( cu.get_project_root() )[ "jobs" ]


def test_every_per_repo_job_names_its_repo_in_its_title_and_description():
    jobs  = registry_jobs()
    found = { j[ "job" ] for j in per_repo_jobs( jobs ) }
    assert { "duplicate-check-lupin", "duplicate-check-lupin-mobile", "wiki-librarian-lupin", "wiki-librarian-lupin-mobile",
             "vector-refresh-lupin", "vector-refresh-lupin-mobile", "shadow-audit-lupin", "shadow-audit-lupin-mobile",
             "duplicate-check-unified-headless-wrapper-builder", "wiki-librarian-unified-headless-wrapper-builder",
             "vector-refresh-unified-headless-wrapper-builder", "shadow-audit-unified-headless-wrapper-builder" } <= found
    assert unnamed( jobs, "title" ) == []
    assert unnamed( jobs, "description" ) == []


def third_repo_row( jobs, **over ):
    """Ensures: returns a duplicate-check row of an unlisted repo, with the given fields."""
    return { **next( j for j in jobs if j[ "job" ] == "duplicate-check-lupin" ), "job": "duplicate-check-third", "repo": "third-repo", **over }


def test_every_removed_repo_name_is_reported():
    jobs = registry_jobs()
    jobs = [ *jobs, third_repo_row( jobs, title="Duplicate check (third-repo)", description="Checks third-repo." ) ]
    assert unnamed( jobs, "title" ) == [] and unnamed( jobs, "description" ) == []
    for job in [ j[ "job" ] for j in per_repo_jobs( jobs ) ]:
        for field in ( "title", "description" ):
            broken = copy.deepcopy( jobs )
            row    = next( j for j in broken if j[ "job" ] == job )
            row[ field ] = row[ field ].replace( LABELS.get( chs.repo_of( row ), chs.repo_of( row ) ), "" )
            assert unnamed( broken, field ) == [ job ], ( job, field )


def test_every_third_repo_row_must_name_itself():
    jobs  = registry_jobs()
    assert unnamed( [ *jobs, third_repo_row( jobs ) ], "title" ) == [ "duplicate-check-third" ]


def test_every_per_repo_job_id_cron_tag_and_switch_names_its_repo():
    jobs = registry_jobs()
    assert set( LUPIN_ONLY ) <= { j[ "job" ] for j in jobs } and misnamed( jobs ) == []
    assert "Lupin" in next( j for j in jobs if j[ "job" ] == "shadow-audit-lupin" )[ "title" ]
    for name, field in ( ( "wiki-librarian-lupin", "job" ), ( "wiki-librarian-lupin", "cron_tag" ), ( "wiki-librarian-lupin", "enabled_key" ),
                         ( "shadow-audit-lupin", "cron_tag" ), ( "shadow-audit-lupin", "enabled_key" ) ):
        broken = copy.deepcopy( jobs )
        row    = next( j for j in broken if j[ "job" ] == name )
        row[ field ] = row[ field ].replace( "-lupin", "" )
        assert misnamed( broken ) == [ row[ "job" ] ], ( name, field )


def test_the_code_names_the_same_jobs_and_tags_as_the_registry():
    jobs = { j[ "job" ]: j for j in registry_jobs() }
    assert ( dcs.JOB, lt.JOB_NAME ) == ( "duplicate-check-lupin", "wiki-librarian-lupin" )
    assert dd.CRON_TAG == f"# {jobs[ dcs.JOB ][ 'cron_tag' ]}" == f"# {dcs.CRON_JOB_TAG}"
    assert lt.CRON_TAG == f"# {jobs[ lt.JOB_NAME ][ 'cron_tag' ]}"
    shadow = [ j for j in jobs.values() if j[ "job" ].startswith( "shadow-audit-" ) ]
    assert { j[ "job" ] for j in shadow } == { "shadow-audit-lupin", "shadow-audit-lupin-mobile", "shadow-audit-lupin-workbench", "shadow-audit-unified-headless-wrapper-builder", "shadow-audit-unified-headless-wrapper-trust-gate-builder", "shadow-audit-planning-is-prompting" }
    assert all( rs.cron_tag( chs.repo_of( j ) ) == f"# {j[ 'cron_tag' ]}" for j in shadow ), "the drain's own --status and --uninstall must find the lines the registry writes"
    sources = set( jb.sources( cu.get_project_root(), pathlib.Path( "/d" ), "/h" ) )
    assert sources <= set( jobs ) and { lt.JOB_NAME, "shadow-audit-lupin" } <= sources


@pytest.mark.parametrize( "former", RENAMED )
def test_installing_one_renamed_job_replaces_its_old_lines_and_keeps_every_other_line( former ):
    lines, tags, legacy = cg.generate( cu.get_project_root(), {}, f"{former}-lupin" )
    after = lt.merge_lines( "\n".join( OLD_LINES + OTHERS ) + "\n", lines, tags, legacy ).splitlines()
    assert len( [ l for l in lines if "--catch-up-hours" not in l ] ) == 2 and all( f" {former}-lupin " in line and line.endswith( f"# {RENAMED[ former ][ 0 ]}-lupin" ) for line in lines )
    assert after == [ line for line in OLD_LINES if f" {former} " not in line ] + OTHERS + lines
    assert lt.merge_lines( "\n".join( after ) + "\n", lines, tags, legacy ).splitlines() == after


def test_installing_the_whole_block_leaves_no_old_line():
    lines, tags, legacy = cg.generate( cu.get_project_root(), {} )
    after = lt.merge_lines( "\n".join( OLD_LINES + OTHERS ) + "\n", lines, tags, legacy ).splitlines()
    assert not [ line for line in after for former in RENAMED if f" {former} " in line ]
    assert "0 3 * * * somebody-elses-line" in after
    assert [ sum( f" {former}-lupin " in line and "--catch-up-hours" not in line for line in after ) for former in RENAMED ] == [ 2, 2, 2 ]


class Switches:
    """A configuration that records which switch keys were read and answers `true`."""

    def __init__( self ):
        self.asked = []

    def get_required( self, key ):
        self.asked.append( key )
        return "true"


@pytest.mark.parametrize( "former", RENAMED )
def test_a_line_installed_before_the_rename_still_runs_the_job( former, monkeypatch, capsys ):
    seen = []
    def ran( path, job, command, mode, count_re, drained_re, environ, *rest, **more ):
        seen.append( ( job, environ[ js.JOB_NAME_ENV ] ) )
        return 0
    monkeypatch.setattr( job_run, "run_and_report", ran )
    config = Switches()
    code   = job_run.main( [ "--job", former, "--", "true" ], environ={ "LUPIN_ROOT": cu.get_project_root() }, config=config )
    assert code == 0 and seen == [ ( f"{former}-lupin", f"{former}-lupin" ) ] and config.asked == [ f"cron job {former}-lupin enabled" ]
    assert f"job {former} is now {former}-lupin" in capsys.readouterr().out


def test_a_name_no_job_ever_had_is_still_refused( capsys ):
    assert job_run.main( [ "--job", "never-a-job", "--", "true" ], environ={ "LUPIN_ROOT": cu.get_project_root() } ) == job_run.EXIT_NO_JOB
    assert "no job never-a-job" in capsys.readouterr().err


def test_no_former_name_is_a_current_name_or_claimed_twice():
    jobs   = registry_jobs()
    former = [ name for j in jobs for name in j.get( "former_names", [] ) ]
    assert set( RENAMED ) <= set( former ) and len( former ) == len( set( former ) )
    assert not set( former ) & { j[ "job" ] for j in jobs }


@pytest.mark.parametrize( "former", RENAMED )
def test_each_switch_stays_on_under_its_new_key( former ):
    parser = configparser.ConfigParser( interpolation=None, strict=False )
    parser.read( pathlib.Path( cu.get_project_root() ) / "src" / "conf" / "lupin-app.ini" )
    assert parser[ "Lupin: Baseline" ][ f"cron job {former}-lupin enabled" ] == "true"     # one server's own section may override it


@pytest.mark.parametrize( "former", RENAMED )
def test_history_written_under_the_old_name_is_still_read_under_the_new_one( former, tmp_path ):
    def attempt( day ):
        when = f"2026-11-{day}T10:47:00-05:00"
        return { "started_at": when, "finished_at": when, "trigger": "cron", "outcome": "clean", "stage": None, "failure": None, "evidence": None, "mode": None }
    jobs = { j[ "job" ]: j for j in registry_jobs() }
    assert jobs[ f"{former}-lupin" ][ "summary_path" ] == RENAMED[ former ][ 1 ]      # the same file, so the old record is the one read
    path = tmp_path / "job-summary.json"
    js.write_summary( path, former, attempt( 29 ) )
    doc = js.write_summary( path, f"{former}-lupin", attempt( 30 ) )
    assert doc[ "job" ] == f"{former}-lupin" and [ r[ "at" ][ :10 ] for r in doc[ "recent" ] ] == [ "2026-11-29", "2026-11-30" ]


if __name__ == "__main__":  # pragma: no cover - direct run
    pytest.main( [ __file__, "-q" ] )
