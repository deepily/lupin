"""Unit tests for lupin_mcp.demo_video.compose, with speech, stitching and ffmpeg faked."""

import json
from pathlib import Path

import pytest

from cosa.agents.podcast_generator.audio_stitcher import StitchingResult
from cosa.agents.podcast_generator.tts_client import TTSSegmentResult
from lupin_mcp.demo_video import compose as mod

ONE_SECOND = b"\x00\x00" * 24000


class FakeTTS:
    """Return canned speech that grows with each sentence, and record what was asked."""

    def __init__( self, pcm=ONE_SECOND, success=True ):
        self.pcm, self.success, self.calls = pcm, success, []

    async def generate_segment_audio( self, segment, index ):
        self.calls.append( ( segment.speaker, index, segment.text ) )
        return TTSSegmentResult(
            segment_index=index, speaker=segment.speaker, role=segment.role,
            pcm_audio=self.pcm * ( index + 1 ), success=self.success, error_message=None if self.success else "quota"
        )


class FakeStitcher:
    """Stand in for the stitcher and add up the speech lengths."""

    success = True

    def stitch_segments( self, results, output_path ):
        return StitchingResult(
            output_path=output_path, total_duration_seconds=sum( result.duration_seconds for result in results ), segments_stitched=len( results ),
            file_size_bytes=1, success=self.success, error_message=None if self.success else "disk full"
        )


@pytest.fixture
def ffmpeg( monkeypatch ):
    """Fake ffmpeg: write the output file and keep the command and captions."""
    seen = { "returncode": 0, "probe": ( 0, "30.000000\n", "" ) }

    def fake_run( command, split, cwd=None ):
        if command[ 0 ] == "ffprobe": return seen[ "probe" ]
        seen[ "command" ]  = command
        seen[ "captions" ] = ( Path( cwd ) / "captions.srt" ).read_text( encoding="utf-8" )
        ( Path( cwd ) / command[ -1 ] ).write_bytes( b"mp4" )
        return seen[ "returncode" ], "", "bad filter\n"

    monkeypatch.setattr( mod, "run_command", fake_run )
    monkeypatch.setattr( mod, "PodcastAudioStitcher", FakeStitcher )
    return seen


@pytest.fixture
def inputs( tmp_path ):
    """A project root with a video file and a two-sentence narration."""
    ( tmp_path / "video.webm" ).write_bytes( b"webm" )
    ( tmp_path / "script.txt" ).write_text( "First we open the page.\n\nThen we click.", encoding="utf-8" )
    return tmp_path


def run_compose( root, tts, output="io/write-ups/demo.mp4", video="video.webm", script="script.txt", **kwargs ):
    return mod.compose( root / video, root / script, output, tts_client=tts, project_root=str( root ), **kwargs )


@pytest.mark.parametrize( "text, expected", [
    ( "", [] ),
    ( "  \n\n  ", [] ),
    ( "One. Two! Three? 4 more.", [ "One.", "Two!", "Three?", "4 more." ] ),
    ( 'He said "go." Then left.', [ 'He said "go."', "Then left." ] ),
    ( "Use e.g. this one,\nDr. Ruiz said 3.5 times.", [ "Use e.g. this one, Dr. Ruiz said 3.5 times." ] ),
    ( "A heading\n\nA   body", [ "A heading", "A body" ] ),
] )
def test_split_sentences( text, expected ):
    assert mod.split_sentences( text ) == expected


def test_caption_text_removes_markup_and_braces():
    assert mod.caption_text( 'Wait *[pause]* here <break time="1.0s"/> {now}.' ) == "Wait here (now)."


def test_caption_text_keeps_typed_brackets_and_backslashes_visible():
    typed = "The <b>tag</b> and a <Yes> button, path C:\\New\\next, a -> c."
    shown = "The \u2039b\u203atag\u2039/b\u203a and a \u2039Yes\u203a button, path C:\u2216New\u2216next, a -\u203a c."
    assert mod.caption_text( typed ) == shown


@pytest.mark.parametrize( "seconds, expected", [
    ( 0, "00:00:00,000" ), ( 1.2345, "00:00:01,234" ), ( 59.9996, "00:01:00,000" ), ( 3661.5, "01:01:01,500" ),
] )
def test_format_timestamp( seconds, expected ):
    assert mod.format_timestamp( seconds ) == expected


def test_build_srt_chains_cues_and_skips_silent_text():
    srt = mod.build_srt( [ "One.", '<break time="1s"/>', "Two." ], [ 1.0, 0.5, 2.0 ] )
    assert srt == "1\n00:00:00,000 --> 00:00:01,000\nOne.\n\n2\n00:00:01,500 --> 00:00:03,500\nTwo.\n"


def test_build_srt_refuses_mismatched_lengths():
    with pytest.raises( ValueError ):
        mod.build_srt( [ "One." ], [] )


@pytest.mark.parametrize( "output", [ "io/write-ups/a.mp4", "io/write-ups/sub/A.MP4" ] )
def test_resolve_output_path_accepts( tmp_path, output ):
    assert mod.resolve_output_path( output, str( tmp_path ) ) == tmp_path.resolve() / output


@pytest.mark.parametrize( "output, message", [
    ( "io/a.mp4", "under" ),
    ( "io/write-ups/../a.mp4", "under" ),
    ( "/tmp/a.mp4", "under" ),
    ( "io/write-ups-other/a.mp4", "under" ),
    ( "io/write-ups/a.webm", ".mp4" ),
] )
def test_resolve_output_path_refuses( tmp_path, output, message ):
    with pytest.raises( mod.ComposeError, match=message ):
        mod.resolve_output_path( output, str( tmp_path ) )


def test_build_ffmpeg_command_pads_and_cuts_at_the_narration_length():
    command = mod.build_ffmpeg_command( "/v.webm", "n.mp3", "c.srt", 12.5, "out.mp4" )
    filters = command[ command.index( "-vf" ) + 1 ]
    assert filters == "fps=25,tpad=stop_mode=clone:stop_duration=12.500,scale=trunc(iw/2)*2:trunc(ih/2)*2,subtitles=c.srt"
    assert command[ command.index( "-t" ) + 1 ] == "12.500"
    assert command[ command.index( "-c:v" ) + 1 ] == "libx264"
    assert command[ command.index( "-c:a" ) + 1 ] == "aac"
    assert command[ command.index( "-i" ) + 1 ] == "/v.webm"
    assert command[ -1 ] == "out.mp4"


def test_compose_writes_the_mp4_and_voices_each_sentence( inputs, ffmpeg ):
    tts     = FakeTTS()
    written = run_compose( inputs, tts )
    assert written == inputs.resolve() / "io/write-ups/demo.mp4"
    assert written.read_bytes() == b"mp4"
    assert tts.calls == [ ( "Maria", 0, "First we open the page." ), ( "Maria", 1, "Then we click." ) ]
    assert "00:00:00,000 --> 00:00:01,000\nFirst we open the page." in ffmpeg[ "captions" ]
    assert "00:00:01,000 --> 00:00:03,000\nThen we click." in ffmpeg[ "captions" ]
    assert ffmpeg[ "command" ][ ffmpeg[ "command" ].index( "-t" ) + 1 ] == "3.000"
    assert list( written.parent.iterdir() ) == [ written ]


@pytest.mark.parametrize( "video, script, message", [
    ( "none.webm", "script.txt", "Video not found" ),
    ( "video.webm", "none.txt", "Narration file not found" ),
    ( "video.webm", "blank.txt", "empty" ),
] )
def test_compose_checks_inputs_before_any_speech( inputs, ffmpeg, video, script, message ):
    ( inputs / "blank.txt" ).write_text( "  \n", encoding="utf-8" )
    tts = FakeTTS()
    with pytest.raises( mod.ComposeError, match=message ):
        run_compose( inputs, tts, video=video, script=script )
    assert tts.calls == []


@pytest.mark.parametrize( "tts", [ FakeTTS( success=False ), FakeTTS( pcm=b"" ) ] )
def test_compose_stops_at_the_first_failed_sentence( inputs, ffmpeg, tts ):
    with pytest.raises( mod.ComposeError, match="sentence 1" ):
        run_compose( inputs, tts )
    assert len( tts.calls ) == 1
    assert "command" not in ffmpeg


def test_compose_reports_a_stitch_failure( inputs, ffmpeg, monkeypatch ):
    monkeypatch.setattr( FakeStitcher, "success", False )
    with pytest.raises( mod.ComposeError, match="disk full" ):
        run_compose( inputs, FakeTTS() )
    assert "command" not in ffmpeg


def test_compose_keeps_the_old_file_when_ffmpeg_fails( inputs, ffmpeg ):
    old = inputs / "io/write-ups/demo.mp4"
    old.parent.mkdir( parents=True )
    old.write_bytes( b"old" )
    ffmpeg[ "returncode" ] = 1
    with pytest.raises( mod.ComposeError, match="ffmpeg exited 1: bad filter" ):
        run_compose( inputs, FakeTTS() )
    assert old.read_bytes() == b"old"
    assert list( old.parent.iterdir() ) == [ old ]


def test_compose_defaults_to_the_project_root_and_podcast_voice( inputs, ffmpeg, monkeypatch ):
    tts = FakeTTS()
    monkeypatch.setattr( mod.cu, "get_project_root", lambda: str( inputs ) )
    monkeypatch.setattr( mod, "PodcastTTSClient", lambda: tts )
    written = mod.compose( inputs / "video.webm", inputs / "script.txt", "io/write-ups/d.mp4" )
    assert written.is_file()
    assert len( tts.calls ) == 2


def test_compose_voices_with_the_speaker_it_was_given( inputs, ffmpeg ):
    tts = FakeTTS()
    run_compose( inputs, tts, speaker="Mr. Radio" )
    assert [ speaker for speaker, _, _ in tts.calls ] == [ "Mr. Radio", "Mr. Radio" ]


def test_main_prints_the_path( monkeypatch, capsys ):
    seen = []
    monkeypatch.setattr( mod, "compose", lambda *args, **kwargs: seen.append( ( args, kwargs ) ) or "/x/out.mp4" )
    assert mod.main( [ "v.webm", "n.txt", "o.mp4", "--speaker", "Mr. Radio" ] ) == 0
    assert seen == [ ( ( "v.webm", "n.txt", "o.mp4" ), { "speaker": "Mr. Radio", "timeline_path": None } ) ]
    assert capsys.readouterr().out == "/x/out.mp4\n"


def test_main_reports_an_error( monkeypatch, capsys ):
    def refuse( *args, **kwargs ):
        raise mod.ComposeError( "no video" )

    monkeypatch.setattr( mod, "compose", refuse )
    assert mod.main( [ "v", "n", "o" ] ) == 1
    assert capsys.readouterr().err == "compose: no video\n"


def write_timeline( root, last, tail=1.5 ):
    path = root / "timeline.json"
    path.write_text( json.dumps( { "last_action_seconds": last, "tail_seconds": tail } ), encoding="utf-8" )
    return path


@pytest.mark.parametrize( "duration, trim, length", [ ( 12.5, 8.6, "12.500" ), ( 3.0, 8.6, "8.600" ) ] )
def test_build_ffmpeg_command_cuts_the_picture_before_it_pads( duration, trim, length ):
    command = mod.build_ffmpeg_command( "/v.webm", "n.mp3", "c.srt", duration, "out.mp4", trim_seconds=trim )
    filters = command[ command.index( "-vf" ) + 1 ]
    assert filters.startswith( "trim=duration=8.600,fps=25,tpad=" )
    assert command[ command.index( "-t" ) + 1 ] == length


@pytest.mark.parametrize( "last, expected", [ ( 7.1, 8.6 ), ( 0, None ) ] )
def test_read_trim_seconds( tmp_path, last, expected ):
    assert mod.read_trim_seconds( write_timeline( tmp_path, last ) ) == expected


@pytest.mark.parametrize( "text", [ None, "not json", '{"last_action_seconds": 1}', '{"last_action_seconds": null, "tail_seconds": 1}' ] )
def test_read_trim_seconds_refuses_a_bad_timeline( tmp_path, text ):
    path = tmp_path / "timeline.json"
    if text is not None: path.write_text( text, encoding="utf-8" )
    with pytest.raises( mod.ComposeError, match="Timeline unreadable" ):
        mod.read_trim_seconds( path )


def test_compose_with_a_timeline_keeps_the_picture_to_the_last_action_plus_the_tail( inputs, ffmpeg ):
    written = run_compose( inputs, FakeTTS(), output="io/demo-videos/v1/abcd1234/narrated.mp4",
                           timeline_path=write_timeline( inputs, 5.0 ) )
    command = ffmpeg[ "command" ]
    assert written.is_file()
    assert command[ command.index( "-vf" ) + 1 ].startswith( "trim=duration=6.500," )
    assert command[ command.index( "-t" ) + 1 ] == "6.500"


@pytest.mark.parametrize( "last, tail", [
    ( 5.0, float( "inf" ) ), ( float( "inf" ), 1.5 ), ( 5.0, float( "nan" ) ), ( float( "nan" ), 1.5 ), ( 5.0, -1.0 ), ( -5.0, 1.5 ),
] )
def test_compose_refuses_a_timeline_number_that_is_negative_or_not_finite_before_any_speech( inputs, ffmpeg, last, tail ):
    tts = FakeTTS()
    with pytest.raises( mod.ComposeError, match="must be finite and at least 0" ):
        run_compose( inputs, tts, timeline_path=write_timeline( inputs, last, tail ) )
    assert tts.calls == []


def test_compose_never_cuts_past_the_end_of_the_video( inputs, ffmpeg ):
    ffmpeg[ "probe" ] = ( 0, "4.200000\n", "" )
    run_compose( inputs, FakeTTS(), timeline_path=write_timeline( inputs, 5.0, 3600.0 ) )
    command = ffmpeg[ "command" ]
    assert command[ command.index( "-vf" ) + 1 ].startswith( "trim=duration=4.200," )
    assert command[ command.index( "-t" ) + 1 ] == "4.200"


@pytest.mark.parametrize( "probe", [ ( 1, "", "moov atom not found" ), ( 0, "N/A\n", "" ), ( 0, "0\n", "" ), ( 0, "inf\n", "" ) ] )
def test_compose_refuses_a_video_of_unknown_length_before_any_speech( inputs, ffmpeg, probe ):
    ffmpeg[ "probe" ] = probe
    tts = FakeTTS()
    with pytest.raises( mod.ComposeError, match="Video length unreadable" ):
        run_compose( inputs, tts, timeline_path=write_timeline( inputs, 5.0 ) )
    assert tts.calls == []


def test_compose_reads_the_timeline_before_any_speech( inputs, ffmpeg ):
    tts = FakeTTS()
    with pytest.raises( mod.ComposeError, match="Timeline unreadable" ):
        run_compose( inputs, tts, timeline_path=inputs / "none.json" )
    assert tts.calls == []
