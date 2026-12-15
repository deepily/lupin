"""
Smoke test: real ffmpeg joins a generated 3-second clip to silent narration.

Speech is replaced by a silent PCM file made with ffmpeg, so no paid service is
called. It writes only under pytest's temporary folder, so it is eligible for :7999.
"""

import json
import shutil
import subprocess

import pytest

from cosa.agents.podcast_generator.tts_client import TTSSegmentResult
from lupin_mcp.demo_video import compose as mod


class SilentTTS:
    """Return the same pre-made silent audio for every sentence."""

    def __init__( self, pcm ):
        self.pcm = pcm

    async def generate_segment_audio( self, segment, index ):
        return TTSSegmentResult(
            segment_index=index, speaker=segment.speaker, role=segment.role, pcm_audio=self.pcm, success=True
        )


def ffmpeg( *args ):
    subprocess.run( [ "ffmpeg", "-y", "-loglevel", "error", *args ], check=True )


def probe( path ):
    out = subprocess.run(
        [ "ffprobe", "-v", "error", "-print_format", "json", "-show_streams", str( path ) ],
        check=True, capture_output=True, text=True
    ).stdout
    return { stream[ "codec_type" ]: stream for stream in json.loads( out )[ "streams" ] }


@pytest.mark.skipif( shutil.which( "ffmpeg" ) is None or shutil.which( "ffprobe" ) is None, reason="ffmpeg not installed" )
@pytest.mark.parametrize( "seconds_per_sentence", [ 1.0, 2.5 ] )
def test_compose_with_real_ffmpeg( tmp_path, seconds_per_sentence ):
    """Narration of 2 s cuts the 3 s clip; narration of 5 s holds its last frame."""
    clip, silence = tmp_path / "clip.webm", tmp_path / "silence.pcm"
    ffmpeg( "-f", "lavfi", "-i", "testsrc=duration=3:size=321x241:rate=25", "-c:v", "libvpx", str( clip ) )
    ffmpeg( "-f", "lavfi", "-i", "anullsrc=r=24000:cl=mono", "-t", str( seconds_per_sentence ), "-f", "s16le", str( silence ) )
    script = tmp_path / "script.txt"
    script.write_text( "This is the first caption. This is the second one.", encoding="utf-8" )

    written = mod.compose(
        clip, script, "io/write-ups/smoke.mp4",
        tts_client=SilentTTS( silence.read_bytes() ), project_root=str( tmp_path )
    )

    streams = probe( written )
    expected = seconds_per_sentence * 2
    assert streams[ "video" ][ "codec_name" ] == "h264"
    assert streams[ "audio" ][ "codec_name" ] == "aac"
    assert ( streams[ "video" ][ "width" ], streams[ "video" ][ "height" ] ) == ( 320, 240 )
    assert float( streams[ "video" ][ "duration" ] ) == pytest.approx( expected, abs=0.15 )
    assert float( streams[ "audio" ][ "duration" ] ) == pytest.approx( expected, abs=0.15 )
