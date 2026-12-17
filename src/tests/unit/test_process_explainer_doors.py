"""The ways in to an explainer preview: the factory by name, and the approved request card."""

import os

import pytest

from cosa.agents.process_explainer import run_folder as runs
from cosa.rest import agentic_job_factory as factory
from cosa.rest import approved_jobs as aj
from cosa.rest import user_service
from cosa.rest.routers import docs_files
from tests.unit.test_process_explainer_checks import REPO, Site

COMMAND = "agent router go to process explainer"
ADMIN   = { "uid": "u1", "email": "rick@example.com", "roles": [ "admin" ] }


@pytest.fixture
def site( tmp_path, monkeypatch ):
    """A served repo with a scene file, the card's folder of copies, and an admin submitter."""
    found = Site( tmp_path )
    monkeypatch.setattr( docs_files, "_get_scope_registry", lambda: found.repos )
    monkeypatch.setattr( runs, "served_repos", lambda: found.repos )
    monkeypatch.setattr( user_service, "get_user_by_email", lambda email: ADMIN )
    copies = tmp_path / "io/podcast-proxy"
    monkeypatch.setattr( aj, "copy_directory", lambda: str( copies ) )
    found.copy = copies / "card-1" / "snooze.scenes.json"
    found.copy.parent.mkdir( parents=True )
    found.copy.write_bytes( found.scene.read_bytes() )
    return found


def build( args ):
    return factory.create_agentic_job( COMMAND, args, "u1", "rick@example.com", "s1" )


def test_a_repo_path_builds_the_job( site ):
    job = build( { "scene_file": f"{REPO}/docs/snooze.scenes.json", "dry_run": "yes" } )
    assert ( job.scene_path, job.source, job.dry_run, job.answers, job.routing_command ) == (
        os.path.realpath( site.scene ), f"{REPO}/docs/snooze.scenes.json", True, None, COMMAND )


def test_the_cards_copy_builds_the_job_with_its_source( site, monkeypatch ):
    monkeypatch.setattr( runs, "find_run_folder", lambda run_id, repos: None )
    job = build( { "scene_file": str( site.copy ), "source": f"{REPO}/docs/snooze.scenes.json", "answers": "demo-20261217T000000Z-abcd" } )
    assert ( job.scene_path, job.source, job.dry_run, job.answers ) == (
        os.path.realpath( site.copy ), f"{REPO}/docs/snooze.scenes.json", False, "demo-20261217T000000Z-abcd" )


@pytest.mark.parametrize( "user", [ None, { "roles": [ "user" ] }, { "roles": [ "admin", "service_account" ] } ] )
def test_the_factory_refuses_everyone_but_an_admin_person( site, monkeypatch, user ):
    monkeypatch.setattr( user_service, "get_user_by_email", lambda email: user )
    with pytest.raises( factory.SubmitRefused, match="^a process explainer preview leads to bought speech, so only a signed-in admin" ):
        build( { "scene_file": f"{REPO}/docs/snooze.scenes.json" } )


def test_the_narration_refusal_keeps_its_own_words( monkeypatch ):
    monkeypatch.setattr( user_service, "get_user_by_email", lambda email: None )
    with pytest.raises( ValueError, match="^demo narration buys speech" ):
        factory._require_admin_person( "x@example.com" )


BAD = {
    "no scene file"                  : ( { }, "needs scene_file" ),
    "a blank scene file"             : ( { "scene_file": "  " }, "needs scene_file" ),
    "a repo path that does not exist": ( { "scene_file": f"{REPO}/docs/gone.scenes.json" }, "gone.scenes.json" ),
    "a file that is not a scene file": ( { "scene_file": f"{REPO}/docs/notes.json" }, "is not a scene file" ),
    "a copy outside the copies"      : ( { "scene_file": "/etc/passwd", "source": f"{REPO}/docs/passwd" }, "is not a copy that the request card made" ),
    "a copy that does not exist"     : ( { "scene_file": "COPIES/card-2/snooze.scenes.json", "source": f"{REPO}/docs/snooze.scenes.json" }, "is not a copy" ),
    "a copy with no source"          : ( { "scene_file": "COPY" }, "needs source" ),
    "a copy with an unscoped source" : ( { "scene_file": "COPY", "source": "snooze.scenes.json" }, "needs source" ),
    "a copy with another name"       : ( { "scene_file": "COPY", "source": f"{REPO}/docs/other.scenes.json" }, "needs source" ),
    "a copy whose source leaves its repo" : ( { "scene_file": "COPY", "source": f"{REPO}/../../../etc/snooze.scenes.json" }, "the original it names is refused" ),
    "a copy whose source names no repo"   : ( { "scene_file": "COPY", "source": "nosuchrepo/x/snooze.scenes.json" }, "the original it names is refused" ),
    "a copy whose source is not there"    : ( { "scene_file": "COPY", "source": f"{REPO}/docs/gone/snooze.scenes.json" }, "the original it names is refused" ),
}


@pytest.mark.parametrize( "args, message", BAD.values(), ids=BAD.keys() )
def test_a_bad_scene_file_is_refused_at_the_door( site, args, message ):
    ( site.root / "docs/notes.json" ).write_text( "{}" )
    filled = { key: value.replace( "COPIES", os.path.dirname( os.path.dirname( site.copy ) ) ).replace( "COPY", str( site.copy ) ) for key, value in args.items() }
    with pytest.raises( factory.SubmitRefused, match=message ):
        build( filled )


@pytest.mark.parametrize( "said, read", [ ( None, False ), ( "", False ), ( False, False ), ( True, True ), ( "no", False ), ( "false", False ), ( "0", False ), ( " Yes ", True ), ( "true", True ) ] )
def test_dry_run_reads_a_plain_yes_or_no( site, said, read ):
    assert build( { "scene_file": f"{REPO}/docs/snooze.scenes.json", "dry_run": said } ).dry_run is read


@pytest.mark.parametrize( "said", [ "maybe", "dry", 2, [] ] )
def test_dry_run_refuses_anything_but_a_yes_or_a_no( site, said ):
    with pytest.raises( factory.SubmitRefused, match="dry_run must be yes or no" ):
        build( { "scene_file": f"{REPO}/docs/snooze.scenes.json", "dry_run": said } )


def test_an_answer_to_a_run_that_does_not_exist_is_refused( site ):
    with pytest.raises( factory.SubmitRefused, match=runs.NOT_A_RUN ):
        build( { "scene_file": f"{REPO}/docs/snooze.scenes.json", "answers": "demo-20261217T000000Z-9999" } )


# ---- the approved request card

def test_the_card_names_the_scene_file_and_checks_its_one_option( site, monkeypatch ):
    kind = aj.REGISTRY[ "process_explainer" ]
    monkeypatch.setattr( runs, "find_run_folder", lambda run_id, repos: None )
    assert aj.validated_options( "process_explainer", { "answers": "demo-20261217T000000Z-abcd" } ) == { "answers": "demo-20261217T000000Z-abcd" }
    noun, notes = kind.describe( { "answers": "demo-20261217T000000Z-abcd" } )
    assert ( noun, notes ) == ( "a process explainer preview", [ aj.EXPLAINER_FLOW, "it answers the notes on run demo-20261217T000000Z-abcd" ] )
    assert kind.describe( { } ) == ( "a process explainer preview", [ aj.EXPLAINER_FLOW ] )


def test_the_card_refuses_an_answer_to_no_run( site ):
    with pytest.raises( Exception, match=runs.NOT_A_RUN ):
        aj.validated_options( "process_explainer", { "answers": "demo-20261217T000000Z-9999" } )


def test_the_queued_job_gets_the_copy_and_the_original( site, tmp_path, monkeypatch ):
    monkeypatch.setattr( aj.proxy, "dry_run_enabled", lambda: False )
    class Flow:
        def submit( self, **request ):
            self.request = request
            return { "status": "waiting", "job_id": "px-1" }
    flow  = Flow()
    facts = { "scope": REPO, "rel": "docs/snooze.scenes.json", "name": "snooze.scenes.json", "content": site.scene.read_bytes() }
    class Session:
        def __enter__( self ): return self
        def __exit__( self, *args ): return False
        def get( self, *args ): return None
    outcome, failure = aj.queue_claimed_job( flow, facts, "claim-1", "copy-1", "r1", "rick@example.com", aj.REGISTRY[ "process_explainer" ], { },
                                             str( tmp_path / "copies" ), open_db=Session, interactive=False )
    args = flow.request[ "args" ]
    assert failure is None and ( args[ "source" ], os.path.basename( args[ "scene_file" ] ), args[ "interactive" ] ) == (
        f"{REPO}/docs/snooze.scenes.json", "snooze.scenes.json", False )
