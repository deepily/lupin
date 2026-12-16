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


def write_actions( root, actions, last=7.0, tail=1.5 ):
    path = root / "timeline.json"
    path.write_text( json.dumps( { "last_action_seconds": last, "tail_seconds": tail,
                                   "actions": [ { "t": t, "target": target } for t, target in actions ] } ), encoding="utf-8" )
    return path


def test_split_anchored_takes_the_mark_off_and_pins_it_to_the_first_sentence():
    text = "Plain one.\n\n  [at doc-refresh-btn] Press it. Then wait.\n\n\n\n[at a.md]\nSee it."
    assert mod.split_anchored( text ) == ( [ "Plain one.", "Press it.", "Then wait.", "See it." ],
                                           [ None, "doc-refresh-btn", None, "a.md" ] )


@pytest.mark.parametrize( "text, message", [
    ( "[at  ] Words.", "needs text" ),
    ( "[at login]", "needs text" ),
    ( "Words then [at login] more.", "must start its paragraph" ),
    ( "[at a] [at b] Words.", "must start its paragraph" ),
    ( "[At login] Words.", "must start its paragraph" ),
    ( "[AT login] Words.", "must start its paragraph" ),
    ( "[at:login] Words.", "must start its paragraph" ),
    ( "[at login Words.", "must start its paragraph" ),
    ( "[at] Words.", "must start its paragraph" ),
    ( "[at\tlogin] Words.", "must start its paragraph" ),
    ( "[at login]] Words.", "must start its paragraph" ),
    ( "[at login]Words.", "must start its paragraph" ),
    ( "Words [At login].", "must start its paragraph" ),
] )
def test_split_anchored_refuses_a_bad_mark( text, message ):
    with pytest.raises( mod.ComposeError, match=message ):
        mod.split_anchored( text )


ACTIONS = [ { "t": 1.0, "target": "/login" }, { "t": 3.0, "target": "login-btn" }, { "t": 5.0, "target": "/docs" } ]


def test_an_anchor_matches_the_first_action_after_the_previous_anchor():
    assert mod.find_anchor_times( [ None, "login", "login", None ], ACTIONS ) == [ None, 1.0, 3.0, None ]


def test_a_matched_action_that_starts_before_the_previous_one_is_refused():
    actions = [ { "t": 4.0, "target": "first" }, { "t": 2.0, "target": "second" } ]
    with pytest.raises( mod.ComposeError, match="starts before the previous" ):
        mod.find_anchor_times( [ "first", "second" ], actions )


def test_two_actions_at_one_time_are_both_taken():
    actions = [ { "t": 4.0, "target": "first" }, { "t": 4.0, "target": "second" } ]
    assert mod.find_anchor_times( [ "first", "second" ], actions ) == [ 4.0, 4.0 ]


@pytest.mark.parametrize( "anchor", [ "login", "LOGIN" ] )
def test_an_anchor_matches_whatever_the_case( anchor ):
    actions = [ { "t": 1.0, "target": "#Login-Btn" }, { "t": 2.0, "target": "login form" } ]
    assert mod.find_anchor_times( [ anchor ], actions ) == [ 1.0 ]


def test_a_hold_is_never_before_the_previous_actions_frame():
    starts, holds = mod.place_sentences( [ 2.0, 1.0 ], [ 1.003, 1.010 ] )
    # Both actions fall in frame 25; holding frame 24 would put the first sentence ahead of its action.
    assert holds == [ ( 25, 50 ) ]
    assert starts == pytest.approx( [ 1.003, 3.010 ] )


def test_compose_gives_the_stitcher_the_padded_audio( inputs, ffmpeg, monkeypatch ):
    heard = []

    class Listening( FakeStitcher ):
        def stitch_segments( self, results, output_path ):
            heard.extend( result.pcm_audio for result in results )
            return super().stitch_segments( results, output_path )

    monkeypatch.setattr( mod, "PodcastAudioStitcher", Listening )
    ( inputs / "script.txt" ).write_text( "First we open the page.\n\n[at btn] Then we click.", encoding="utf-8" )
    run_compose( inputs, FakeTTS( pcm=b"\x01\x02" * 24000 ), timeline_path=write_actions( inputs, [ ( 3.0, "btn" ) ], last=4.0 ) )
    # One second of speech, two seconds of silence up to the action, then the second sentence.
    assert heard[ 0 ] == b"\x01\x02" * 24000
    assert heard[ 1 ] == bytes( 48000 * 2 ) + b"\x01\x02" * 48000


@pytest.mark.parametrize( "anchors", [ [ "nowhere" ], [ "docs", "login" ] ] )
def test_an_anchor_with_no_later_action_is_refused( anchors ):
    with pytest.raises( mod.ComposeError, match="matches no action after" ):
        mod.find_anchor_times( anchors, ACTIONS )


def test_an_early_voice_waits_for_its_action_without_holding_the_picture():
    assert mod.place_sentences( [ 2.0, 1.0, 1.0 ], [ None, 6.0, None ] ) == ( [ 0.0, 6.0, 7.0 ], [] )


def test_a_late_voice_holds_the_frame_before_the_action_and_later_actions_move_with_it():
    starts, holds = mod.place_sentences( [ 3.0, 2.0, 1.0 ], [ None, 2.0, 5.0 ] )
    # One second late at 2.0 s; the 5.0 s action is then at 6.0 s, where the voice ends.
    assert starts == [ 0.0, 3.0, 6.0 ]
    assert holds == [ ( 49, 25 ) ]
    starts, holds = mod.place_sentences( [ 3.0, 4.0, 1.0 ], [ None, 2.0, 5.0 ] )
    assert starts == [ 0.0, 3.0, 7.0 ]
    assert holds == [ ( 49, 25 ), ( 149, 25 ) ]


def test_a_late_voice_at_the_first_frame_holds_frame_zero():
    assert mod.place_sentences( [ 1.0, 1.0 ], [ None, 0.0 ] ) == ( [ 0.0, 1.0 ], [ ( 0, 25 ) ] )


def test_pad_speech_puts_each_sentence_at_its_start():
    results = [ TTSSegmentResult( segment_index=n, speaker="M", role="expert", pcm_audio=ONE_SECOND, success=True ) for n in range( 2 ) ]
    padded  = mod.pad_speech( results, [ 0.0, 2.5 ] )
    assert [ result.duration_seconds for result in padded ] == [ 1.0, 2.5 ]
    assert padded[ 1 ].pcm_audio == bytes( 36000 * 2 ) + ONE_SECOND


def test_build_srt_uses_the_given_starts():
    assert mod.build_srt( [ "One.", "Two." ], [ 1.0, 1.0 ], [ 0.0, 4.0 ] ).split( "\n" )[ 5 ] == "00:00:04,000 --> 00:00:05,000"


def test_build_ffmpeg_command_holds_frames_after_the_cut_and_before_the_captions():
    command = mod.build_ffmpeg_command( "/v.webm", "n.mp3", "c.srt", 4.0, "out.mp4", trim_seconds=8.0, holds=[ ( 49, 25 ), ( 149, 50 ) ] )
    assert command[ command.index( "-vf" ) + 1 ].startswith(
        "trim=duration=8.000,fps=25,loop=loop=25:size=1:start=49,loop=loop=50:size=1:start=149,setpts=N/25/TB,tpad=" )
    assert command[ command.index( "-t" ) + 1 ] == "11.000"


def test_compose_anchors_voice_captions_and_picture_to_the_actions( inputs, ffmpeg ):
    ( inputs / "script.txt" ).write_text( "First we open the page.\n\n[at btn] Then we click.", encoding="utf-8" )
    tts = FakeTTS()
    run_compose( inputs, tts, timeline_path=write_actions( inputs, [ ( 0.4, "btn" ) ], last=2.0 ) )
    assert [ text for _, _, text in tts.calls ] == [ "First we open the page.", "Then we click." ]
    # The first sentence lasts 1 s and the action is at 0.4 s, so the picture is held 0.6 s.
    assert "00:00:01,000 --> 00:00:03,000\nThen we click." in ffmpeg[ "captions" ]
    filters = ffmpeg[ "command" ][ ffmpeg[ "command" ].index( "-vf" ) + 1 ]
    assert "loop=loop=15:size=1:start=9," in filters
    assert ffmpeg[ "command" ][ ffmpeg[ "command" ].index( "-t" ) + 1 ] == "4.100"


@pytest.mark.parametrize( "timeline, message", [
    ( None, "no timeline.json" ),
    ( '{"last_action_seconds": 2, "tail_seconds": 1}', "Timeline unreadable" ),
    ( '{"last_action_seconds": 2, "tail_seconds": 1, "actions": [{"t": "soon", "target": "btn"}]}', "Timeline unreadable" ),
    ( '{"last_action_seconds": 2, "tail_seconds": 1, "actions": [{"t": -1, "target": "btn"}]}', "finite and at least 0" ),
    ( '{"last_action_seconds": 2, "tail_seconds": 1, "actions": [{"t": NaN, "target": "btn"}]}', "finite and at least 0" ),
    ( '{"last_action_seconds": 2, "tail_seconds": 1, "actions": []}', "matches no action" ),
    ( '{"last_action_seconds": 2, "tail_seconds": 1, "actions": [{"t": 3, "target": "btn"}]}', "after the picture ends" ),
    ( '{"last_action_seconds": 0, "tail_seconds": 1, "actions": [{"t": 40, "target": "btn"}]}', "after the picture ends" ),
] )
def test_compose_refuses_an_unusable_anchor_before_any_speech( inputs, ffmpeg, timeline, message ):
    ( inputs / "script.txt" ).write_text( "[at btn] Then we click.", encoding="utf-8" )
    path = None
    if timeline is not None:
        path = inputs / "timeline.json"
        path.write_text( timeline, encoding="utf-8" )
    tts = FakeTTS()
    with pytest.raises( mod.ComposeError, match=message ):
        run_compose( inputs, tts, timeline_path=path )
    assert tts.calls == []
