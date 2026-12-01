"""
The legacy WAV and MP3 transcribe routes must transcribe off the event-loop thread.

Both routes are async. Calling the provider directly there blocked every other request.
The v2 routes already use the threadpool, and a fake provider records its thread here.
"""

import base64
import threading
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from fastapi import HTTPException


class _ThreadRecordingProvider:
    """Fake STT provider that remembers which thread `transcribe` ran on."""

    def __init__( self ):
        self.thread_id = None

    def transcribe( self, path, **kwargs ):
        self.thread_id = threading.get_ident()
        return "  hello  "


def _config_mgr( upload_dir ):
    cfg     = MagicMock()
    cfg.get = MagicMock( return_value=str( upload_dir ) )
    return cfg


@pytest.mark.asyncio
async def test_wav_route_transcribes_off_the_event_loop_thread( tmp_path ):
    from cosa.rest.routers.speech import upload_and_transcribe_wav_file

    provider  = _ThreadRecordingProvider()
    loop_tid  = threading.get_ident()
    upload    = MagicMock()
    upload.read     = AsyncMock( return_value=b"fake-wav" )
    upload.filename = "a.wav"

    with patch( "cosa.rest.routers.speech.insert_stt_io_row" ):
        result = await upload_and_transcribe_wav_file(
            file             = upload,
            prefix           = None,
            whisper_pipeline = None,
            provider         = provider,
            config_mgr       = _config_mgr( tmp_path ),
            current_user     = { "uid": "u1", "email": "t@t.com" },
        )

    assert result == "hello"
    assert provider.thread_id is not None, "the fake provider must have been called"
    assert provider.thread_id != loop_tid, "transcribe ran on the event-loop thread"
    assert list( tmp_path.iterdir() ) == [], "the upload must still be removed"


@pytest.mark.asyncio
async def test_mp3_route_transcribes_off_the_event_loop_thread( tmp_path ):
    from cosa.rest.routers.speech import upload_and_transcribe_mp3_file

    provider = _ThreadRecordingProvider()
    loop_tid = threading.get_ident()
    request  = MagicMock()
    request.body = AsyncMock( return_value=base64.b64encode( b"fake-mp3" ) )

    # Stop right after transcription: the munger is post-processing, not under test.
    with patch( "cosa.rest.routers.speech.mmm.MultiModalMunger", side_effect=RuntimeError( "stop" ) ):
        with pytest.raises( HTTPException ):
            await upload_and_transcribe_mp3_file(
                request          = request,
                whisper_pipeline = None,
                provider         = provider,
                config_mgr       = _config_mgr( tmp_path ),
                ask_flow         = MagicMock(),
                current_user     = { "uid": "u1", "email": "t@t.com" },
            )

    assert provider.thread_id is not None, "the fake provider must have been called"
    assert provider.thread_id != loop_tid, "transcribe ran on the event-loop thread"
