"""A new preview run that answers a run's notes writes its own id into them."""

import pytest  # noqa: F401

from cosa.agents.process_explainer import notes
from cosa.agents.process_explainer import run_folder as runs
from tests.unit import test_process_explainer_job as jobs
from tests.unit.test_process_explainer_job import SOURCE, cards, make_job, site  # noqa: F401 -- cards and site are fixtures

SCENES = [ "a-tap", "a-restart" ]


def test_a_new_preview_run_writes_its_id_into_the_notes_it_answers( site, cards, monkeypatch ):
    older = site.videos / "v1" / "demo-20261217T000000Z-abcd"
    older.mkdir( parents=True )
    runs.start_run( older, "px-0", SOURCE, site.scene.read_bytes(), None, False )
    notes.save_notes( older, SCENES, { "a-tap": "wrong arrow" } )
    make_job( site, answers=older.name ).do_all()
    new_id = next( path.name for path in ( site.videos / "v1" ).iterdir() if path.name != older.name )
    assert notes.read_notes( older )[ "answered_by" ] == new_id


def test_a_run_that_answers_nothing_or_a_run_that_is_gone_writes_no_notes( site, cards ):
    make_job( site ).do_all()
    make_job( site, answers="demo-20261217T000000Z-9999" ).do_all()
    assert list( site.videos.glob( "**/notes.json" ) ) == []
