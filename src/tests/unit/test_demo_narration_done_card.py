"""
A finished narration's done card carries the link to the narrated video.

The job runs for real with speech and ffmpeg faked. Its artifacts then go through the two readers the
done card has: the queue's completion metadata and the done-queue listing. The report path is then
opened through the io file door, which is where the card's link lands.
"""

import asyncio
from unittest.mock import MagicMock, patch

import pytest

import cosa.rest.routers.io_files as io_files
import cosa.rest.routers.queues as queues_mod
import cosa.rest.running_fifo_queue as rfq
from cosa.agents.demo_narration import cosa_interface
from cosa.agents.demo_narration import job as mod
from cosa.agents.demo_narration import video_folder as folders
from cosa.rest.job_state import JobState

RELATIVE = "demo-videos/v1/9cb4f3d7/narrated.mp4"
ABSTRACT = "Narrated demo video: [Narrated video](/app/docs?path=lupin/io/demo-videos/v1/9cb4f3d7/narrated.mp4)"
ADMIN    = { "uid": "u1", "email": "rick@example.com", "roles": [ "admin" ] }


@pytest.fixture
def finished( tmp_path, monkeypatch ):
    """A real job that has narrated a folder under tmp_path/io, with speech and ffmpeg faked."""
    root = ( tmp_path / "io/demo-videos" ).resolve()
    monkeypatch.setattr( folders, "demo_root", lambda project_root=None: root )
    directory = root / "v1/9cb4f3d7"
    directory.mkdir( parents=True )
    ( directory / "video.webm" ).write_bytes( b"webm" )
    ( directory / "narration.txt" ).write_text( "Hello." )

    async def silent( message, **kwargs ): pass
    monkeypatch.setattr( cosa_interface, "notify_progress", silent )

    job = mod.DemoNarrationJob( folder="v1/9cb4f3d7", user_id="u1", user_email="rick@example.com", session_id="s1",
                                compose_fn=lambda video, narration, output, **options: output.write_bytes( b"mp4-bytes" ) )
    job.answer_conversational = job.do_all()
    return job


def test_the_completion_metadata_carries_the_abstract_and_the_report_link( finished ):
    with patch.object( rfq, "emit_job_state_transition" ) as emit:
        rfq.RunningFifoQueue._finish_into_done_queue( MagicMock(), finished, None, JobState.COMPLETED )
    metadata = emit.call_args.args[ 5 ]
    assert ( metadata[ "abstract" ], metadata[ "report_link" ] ) == ( ABSTRACT, RELATIVE )


def test_the_done_listing_carries_the_abstract_and_the_report_path( finished ):
    done = MagicMock()
    done.get_jobs_for_user.return_value = [ finished ]
    with patch.object( queues_mod, "_count_interactions_for_jobs", return_value={ } ):
        listing = asyncio.run( queues_mod.get_queue(
            queue_name="done", current_user=ADMIN, user_filter="u1",
            todo_queue=MagicMock(), running_queue=MagicMock(), done_queue=done, dead_queue=MagicMock() ) )
    card = listing[ "done_jobs_metadata" ][ 0 ]
    assert ( card[ "abstract" ], card[ "report_path" ] ) == ( ABSTRACT, RELATIVE )


@pytest.mark.parametrize( "name, media_type", [ ( "narrated.mp4", "video/mp4" ), ( "video.webm", "video/webm" ) ] )
def test_the_io_door_plays_the_video_inline( finished, tmp_path, monkeypatch, name, media_type ):
    monkeypatch.setattr( io_files.cu, "get_project_root", lambda: str( tmp_path ) )
    path     = RELATIVE.replace( "narrated.mp4", name )
    response = asyncio.run( io_files.get_io_file( path=path, download=False, current_user=ADMIN ) )
    try:
        assert response.media_type == media_type
        assert response.headers[ "content-disposition" ].startswith( "inline" )
    finally:
        asyncio.run( response.background() )
