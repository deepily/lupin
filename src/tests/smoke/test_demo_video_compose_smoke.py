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


def frame_colour( path, seconds ):
    """The red, green and blue of one pixel of the frame shown at a time."""
    out = subprocess.run(
        [ "ffmpeg", "-loglevel", "error", "-ss", str( seconds ), "-i", str( path ), "-frames:v", "1",
          "-vf", "crop=2:2:0:0", "-f", "rawvideo", "-pix_fmt", "rgb24", "-" ], check=True, capture_output=True
    ).stdout
    return tuple( out[ :3 ] )


@pytest.mark.skipif( shutil.which( "ffmpeg" ) is None or shutil.which( "ffprobe" ) is None, reason="ffmpeg not installed" )
def test_a_late_voice_holds_the_picture_until_the_anchored_action( tmp_path ):
    """A red clip turns blue at 1 s; a 2 s first sentence must hold the red until 2 s."""
    clip, silence = tmp_path / "clip.webm", tmp_path / "silence.pcm"
    ffmpeg( "-f", "lavfi", "-i", "color=red:size=320x240:rate=25:duration=1", "-f", "lavfi", "-i", "color=blue:size=320x240:rate=25:duration=1",
            "-filter_complex", "concat=n=2:v=1:a=0", "-c:v", "libvpx", str( clip ) )
    ffmpeg( "-f", "lavfi", "-i", "anullsrc=r=24000:cl=mono", "-t", "2", "-f", "s16le", str( silence ) )
    script, timeline = tmp_path / "script.txt", tmp_path / "timeline.json"
    script.write_text( "The first caption.\n\n[at go] The second one.", encoding="utf-8" )
    timeline.write_text( json.dumps( { "last_action_seconds": 1.0, "tail_seconds": 1.0, "actions": [ { "t": 1.0, "target": "go" } ] } ) )

    written = mod.compose( clip, script, "io/write-ups/held.mp4", tts_client=SilentTTS( silence.read_bytes() ),
                           project_root=str( tmp_path ), timeline_path=timeline )

    assert float( probe( written )[ "video" ][ "duration" ] ) == pytest.approx( 4.0, abs=0.15 )
    before, after = frame_colour( written, 1.8 ), frame_colour( written, 2.2 )
    assert before[ 0 ] > 200 and before[ 2 ] < 60, before
    assert after[ 2 ] > 200 and after[ 0 ] < 60, after
