"""Unit tests for lupin_mcp.demo_video.compose, with speech, stitching and ffmpeg faked."""

import json
from pathlib import Path

import pytest

from cosa.agents.podcast_generator.audio_stitcher import StitchingResult
from cosa.agents.podcast_generator.tts_client import TTSSegmentResult
from lupin_mcp.demo_video import cards as card_kit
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
    gaps    = []

    def __init__( self, silence_between_speakers_ms=300 ): self.gaps.append( silence_between_speakers_ms )

    def stitch_segments( self, results, output_path ):
        return StitchingResult(
            output_path=output_path, total_duration_seconds=sum( result.duration_seconds for result in results ), segments_stitched=len( results ),
            file_size_bytes=1, success=self.success, error_message=None if self.success else "disk full"
        )


@pytest.fixture
def ffmpeg( monkeypatch ):
    """Fake ffmpeg: write the output file and keep the command and captions."""
    seen = { "returncode": 0, "probe": ( 0, "30.000000\n", "" ), "size": ( 0, "1281x721\n", "" ) }

    def fake_run( command, split, cwd=None ):
        if command[ 0 ] == "ffprobe": return seen[ "size" ] if "stream=width,height" in command else seen[ "probe" ]
        seen[ "command" ]  = command
        seen[ "captions" ] = ( Path( cwd ) / "captions.srt" ).read_text( encoding="utf-8" )
        for name in ( "chapters", "cards" ):
            seen[ name ] = ( Path( cwd ) / f"{name}.srt" ).read_text( encoding="utf-8" ) if ( Path( cwd ) / f"{name}.srt" ).is_file() else None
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
    assert seen == [ ( ( "v.webm", "n.txt", "o.mp4" ), { "speaker": "Mr. Radio", "timeline_path": None, "cards_path": None, "title_seconds": 0.0, "closing_seconds": 0.0 } ) ]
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


# --- title card, closing card and chapter captions -------------------------------------------------------------

CARDS = {
    "title"    : { "heading": "Fix: the link stays", "lines": [ "P1", "It vanished after a reload." ] },
    "closing"  : { "heading": "What changed", "lines": [ "Open the done card." ] },
    "chapters" : [ { "at": "start", "caption": "Open it" }, { "at": "btn", "caption": "Click {it}" } ],
}


def write_cards( root, cards=None ):
    path = root / "cards.json"
    path.write_text( json.dumps( CARDS if cards is None else cards ), encoding="utf-8" )
    return path


def full_cards_run( inputs, ffmpeg, cards=None, **kwargs ):
    ( inputs / "script.txt" ).write_text( "[at title] Welcome.\n\n[at start] Open it.\n\n[at btn] Click.\n\n[at closing] Done.", encoding="utf-8" )
    tts = FakeTTS()
    options = dict( timeline_path=write_actions( inputs, [ ( 0.0, "start" ), ( 2.0, "btn" ) ] ), cards_path=write_cards( inputs, cards ),
                    title_seconds=2.0, closing_seconds=1.5 )
    run_compose( inputs, tts, **{ **options, **kwargs } )
    return tts


def test_the_title_and_closing_cards_wrap_the_picture_and_move_the_voice( inputs, ffmpeg ):
    tts = full_cards_run( inputs, ffmpeg )
    assert [ text for _, _, text in tts.calls ] == [ "Welcome.", "Open it.", "Click.", "Done." ]
    # Welcome lasts 1 s and the title card 2 s; the picture lasts 8.5 s; the closing voice lasts 4 s, longer than 1.5 s.
    assert ffmpeg[ "captions" ] == mod.build_srt( [ "Welcome.", "Open it.", "Click.", "Done." ], [ 1.0, 2.0, 3.0, 4.0 ], [ 0.0, 2.0, 4.0, 10.5 ] )
    command = ffmpeg[ "command" ]
    graph   = command[ command.index( "-filter_complex" ) + 1 ]
    assert "color=c=0x0f172a:s=1280x720:r=25:d=2.000" in graph and "d=4.000,format" in graph
    assert "[t][m][c]concat=n=3:v=1:a=0[cat]" in graph
    assert "tpad=stop_mode=clone:stop_duration=8.500,trim=duration=8.500" in graph
    assert command[ command.index( "-map" ) + 1 ] == "[v]" and command[ command.index( "-t" ) + 1 ] == "14.500"
    assert "subtitles=cards.srt:force_style=" in graph and "subtitles=chapters.srt:force_style=" in graph
    assert ffmpeg[ "cards" ] == ( "1\n00:00:00,000 --> 00:00:02,000\nFix: the link stays\nP1\nIt vanished after a reload.\n\n"
                                 "2\n00:00:10,500 --> 00:00:14,500\nWhat changed\nOpen the done card.\n" )


def test_a_chapter_caption_runs_from_its_action_to_the_next_and_the_last_to_the_end_of_the_picture( inputs, ffmpeg ):
    full_cards_run( inputs, ffmpeg )
    assert ffmpeg[ "chapters" ] == "1\n00:00:02,000 --> 00:00:04,000\nOpen it\n\n2\n00:00:04,000 --> 00:00:10,500\nClick (it)\n"


def test_a_chapter_moves_with_the_frames_held_before_it( inputs, ffmpeg ):
    ( inputs / "script.txt" ).write_text( "First we open the page.\n\n[at btn] Then we click.", encoding="utf-8" )
    run_compose( inputs, FakeTTS(), timeline_path=write_actions( inputs, [ ( 0.0, "start" ), ( 0.4, "btn" ) ] ),
                 cards_path=write_cards( inputs, { "chapters": CARDS[ "chapters" ] } ) )
    # The voice before the click lasts 1 s, so the picture is held 0.6 s and the click moves from 0.4 s to 1.0 s.
    assert ffmpeg[ "chapters" ] == "1\n00:00:00,000 --> 00:00:01,000\nOpen it\n\n2\n00:00:01,000 --> 00:00:09,100\nClick (it)\n"


def test_chapters_alone_add_a_second_caption_layer_and_no_card( inputs, ffmpeg ):
    run_compose( inputs, FakeTTS(), timeline_path=write_actions( inputs, [ ( 0.0, "start" ), ( 2.0, "btn" ) ] ),
                 cards_path=write_cards( inputs, { "chapters": CARDS[ "chapters" ] } ), title_seconds=3.0 )
    command = ffmpeg[ "command" ]
    assert "-filter_complex" not in command and ffmpeg[ "cards" ] is None
    assert command[ command.index( "-vf" ) + 1 ].endswith( f"subtitles=chapters.srt:force_style='{mod.card_kit.CHAPTER_STYLE}'" )


def test_a_title_only_run_leaves_the_closing_card_out( inputs, ffmpeg ):
    run_compose( inputs, FakeTTS(), cards_path=write_cards( inputs, { "title": CARDS[ "title" ], "closing": CARDS[ "closing" ] } ),
                 title_seconds=2.0, closing_seconds=0 )
    graph = ffmpeg[ "command" ][ ffmpeg[ "command" ].index( "-filter_complex" ) + 1 ]
    assert "[t][m]concat=n=2" in graph and "[c]" not in graph


def test_two_chapters_at_one_moment_show_only_the_later_one( inputs, ffmpeg ):
    run_compose( inputs, FakeTTS(), timeline_path=write_actions( inputs, [ ( 1.0, "a" ), ( 1.0, "b" ) ] ),
                 cards_path=write_cards( inputs, { "chapters": [ { "at": "a", "caption": "First" }, { "at": "b", "caption": "Second" } ] } ) )
    assert "First" not in ffmpeg[ "chapters" ] and "Second" in ffmpeg[ "chapters" ]


def test_a_narration_that_is_only_cards_takes_the_whole_video_between_them( inputs, ffmpeg ):
    ( inputs / "script.txt" ).write_text( "[at title] Welcome.", encoding="utf-8" )
    run_compose( inputs, FakeTTS(), cards_path=write_cards( inputs, { "title": CARDS[ "title" ] } ), title_seconds=2.0 )
    command = ffmpeg[ "command" ]
    assert "stop_duration=30.000" in command[ command.index( "-filter_complex" ) + 1 ]
    assert command[ command.index( "-t" ) + 1 ] == "32.000"


@pytest.mark.parametrize( "script, kwargs, message", [
    ( "[at title] Hi.", { "title_seconds": 0 }, "no title card to voice it" ),
    ( "[at title] Hi.", { "cards": { "closing": CARDS[ "closing" ] } }, "no title card to voice it" ),
    ( "Hi.\n\n[at closing] Bye.", { "closing_seconds": 0 }, "no closing card to voice it" ),
    ( "Hi.\n\n[at title] Late.", { }, "must be the first paragraph" ),
    ( "[at closing] Bye.\n\n[at btn] More.", { }, "must be the last mark" ),
] )
def test_a_title_or_closing_mark_with_no_card_is_refused_before_any_speech( inputs, ffmpeg, script, kwargs, message ):
    ( inputs / "script.txt" ).write_text( script, encoding="utf-8" )
    options = { "title_seconds": 2.0, "closing_seconds": 2.0, "timeline_path": write_actions( inputs, [ ( 0.5, "btn" ) ] ) }
    cards   = kwargs.pop( "cards", CARDS )
    tts     = FakeTTS()
    with pytest.raises( mod.ComposeError, match=message ):
        run_compose( inputs, tts, cards_path=write_cards( inputs, cards ), **{ **options, **kwargs } )
    assert tts.calls == []


@pytest.mark.parametrize( "options, message", [
    ( { "title_seconds": -1 }, "title card length" ),
    ( { "closing_seconds": float( "nan" ) }, "closing card length" ),
    ( { "cards_path": "missing.json" }, "Cards file unusable" ),
] )
def test_a_bad_card_length_or_cards_file_is_refused_before_any_speech( inputs, ffmpeg, options, message ):
    tts = FakeTTS()
    if "cards_path" in options: options = { "cards_path": inputs / "missing.json" }
    with pytest.raises( mod.ComposeError, match=message ):
        run_compose( inputs, tts, **{ "cards_path": write_cards( inputs, { } ), **options } )
    assert tts.calls == []


def test_chapters_with_no_timeline_are_refused( inputs, ffmpeg ):
    with pytest.raises( mod.ComposeError, match="no timeline.json" ):
        run_compose( inputs, FakeTTS(), cards_path=write_cards( inputs ) )


def test_a_chapter_after_the_picture_ends_is_refused( inputs, ffmpeg ):
    with pytest.raises( mod.ComposeError, match="after the picture ends" ):
        run_compose( inputs, FakeTTS(), timeline_path=write_actions( inputs, [ ( 0.0, "start" ), ( 9.0, "btn" ) ] ), cards_path=write_cards( inputs ) )


@pytest.mark.parametrize( "size", [ ( 1, "", "no stream" ), ( 0, "N/A", "" ), ( 0, "0x0", "" ) ] )
def test_a_card_needs_the_video_size_and_it_is_checked_before_any_speech( inputs, ffmpeg, size ):
    ffmpeg[ "size" ] = size
    tts = FakeTTS()
    with pytest.raises( mod.ComposeError, match="Video size unreadable" ):
        run_compose( inputs, tts, cards_path=write_cards( inputs ), title_seconds=2.0, timeline_path=write_actions( inputs, [ ( 0.0, "start" ), ( 2.0, "btn" ) ] ) )
    assert tts.calls == []


def test_read_video_size_rounds_down_to_even_numbers( ffmpeg ):
    assert mod.read_video_size( "v.webm" ) == ( 1280, 720 )


def test_build_cue_srt_keeps_rows_and_drops_a_cue_with_nothing_to_show():
    assert mod.build_cue_srt( [ ( 0, 1, [ "A {b}", "", "C" ] ), ( 1, 2, [ " " ] ) ] ) == "1\n00:00:00,000 --> 00:00:01,000\nA (b)\nC\n"


def test_chain_starts_puts_each_sentence_where_the_one_before_ends():
    assert mod.chain_starts( [ 1.0, 2.0, 3.0 ], 10.0 ) == [ 10.0, 11.0, 13.0 ] and mod.chain_starts( [], 5.0 ) == []


def test_main_passes_the_card_options_through( monkeypatch, capsys ):
    seen = []
    monkeypatch.setattr( mod, "compose", lambda *args, **kwargs: seen.append( kwargs ) or "/x/out.mp4" )
    assert mod.main( [ "v", "n", "o", "--cards", "c.json", "--title-seconds", "3", "--closing-seconds", "2.5" ] ) == 0
    assert ( seen[ 0 ][ "cards_path" ], seen[ 0 ][ "title_seconds" ], seen[ 0 ][ "closing_seconds" ] ) == ( "c.json", 3.0, 2.5 )


def test_an_anchor_may_name_a_replay_step_in_full():
    actions = [ { "target": "#a", "t": 1.0, "step": "Scene 1: open" }, { "target": "#b", "t": 2.0, "step": "Scene 1: open the list" } ]
    assert mod.find_anchor_times( [ "scene 1: Open the list" ], actions ) == [ 2.0 ]
    with pytest.raises( mod.ComposeError, match="matches no action" ): mod.find_anchor_times( [ "Scene 1" ], actions )


def test_a_step_name_wins_over_an_earlier_target_that_holds_the_same_words():
    actions = [ { "target": "text=Release 0.1.3", "t": 1.0, "step": "1.2 look" }, { "target": "#b", "t": 2.0, "step": "1.3" } ]
    assert mod.find_anchor_times( [ "1.3" ], actions ) == [ 2.0 ]
    assert mod.find_anchor_times( [ "release" ], actions ) == [ 1.0 ]


def test_the_reader_keeps_each_actions_step( tmp_path ):
    path = tmp_path / "timeline.json"
    path.write_text( json.dumps( { "actions": [ { "target": "#a", "t": 1, "step": "1.1 open", "action": "Page.goto" }, { "target": "#b", "t": 2 } ] } ) )
    assert mod.read_actions( path ) == [ { "target": "#a", "t": 1.0, "step": "1.1 open", "action": "Page.goto" },
                                         { "target": "#b", "t": 2.0, "step": "", "action": "" } ]


# --- no click, tap or key press while a sentence is spoken -----------------------------------------------------

def test_a_change_waits_for_the_sentence_being_spoken():
    # The click at 1.0 s would fall inside the 3 s sentence, so its frame before is held 2 s.
    starts, holds = mod.place_sentences( [ 3.0, 1.0 ], [ None, None ], [ 1.0 ] )
    assert ( starts, holds ) == ( [ 0.0, 3.0 ], [ ( 24, 50 ) ] )


def test_each_following_sentence_lets_one_change_through():
    starts, holds = mod.place_sentences( [ 2.0, 2.0, 1.0 ], [ None, None, None ], [ 1.0, 1.5 ] )
    # The first change happens as sentence 2 starts, and the second one waits for its end.
    assert starts == [ 0.0, 2.0, 4.0 ]
    assert holds == [ ( 24, 25 ), ( 61, 38 ) ]
    assert card_kit.finished_time( 1.0, holds, mod.FRAME_RATE ) == 2.0
    assert card_kit.finished_time( 1.5, holds, mod.FRAME_RATE ) == pytest.approx( 4.02 )


def test_a_sentence_that_ends_before_the_next_change_holds_nothing():
    assert mod.place_sentences( [ 1.0, 1.0 ], [ None, None ], [ 2.0 ] ) == ( [ 0.0, 1.0 ], [] )


def test_a_change_a_sentence_starts_on_does_not_wait_for_it():
    assert mod.place_sentences( [ 3.0 ], [ 2.0 ], [ 2.0 ] ) == ( [ 2.0 ], [] )


def test_an_anchored_sentence_holds_the_next_change_after_its_action():
    starts, holds = mod.place_sentences( [ 4.0 ], [ 2.0 ], [ 2.0, 3.0 ] )
    assert ( starts, holds ) == ( [ 2.0 ], [ ( 74, 75 ) ] )


def test_a_change_past_the_next_marked_action_is_left_to_that_sentence():
    # The mark at 2.0 s is not itself a change. Holding before the 3.0 s click would let 2.0 s pass mid-sentence.
    starts, holds = mod.place_sentences( [ 4.0, 2.0 ], [ None, 2.0 ], [ 3.0 ] )
    assert holds == [ ( 49, 50 ), ( 124, 25 ) ]
    assert starts == [ 0.0, 4.0 ]


def test_a_sentence_between_marks_may_not_hold_past_the_later_mark():
    starts, holds = mod.place_sentences( [ 1.0, 3.0, 1.0 ], [ None, None, 2.0 ], [ 2.5 ] )
    assert starts == [ 0.0, 1.0, 4.0 ]
    # The later mark's own sentence then holds the click that follows it.
    assert holds == [ ( 49, 50 ), ( 111, 13 ) ]


def write_changes( root, actions, last=7.0, tail=1.5 ):
    path = root / "timeline.json"
    path.write_text( json.dumps( { "last_action_seconds": last, "tail_seconds": tail,
                                   "actions": [ { "t": t, "target": target, "action": action } for t, target, action in actions ] } ),
                     encoding="utf-8" )
    return path


def run_filters( inputs, ffmpeg, script, timeline, seconds=3 ):
    ( inputs / "script.txt" ).write_text( script, encoding="utf-8" )
    run_compose( inputs, FakeTTS( pcm=ONE_SECOND * seconds ), timeline_path=timeline )
    return ffmpeg[ "command" ][ ffmpeg[ "command" ].index( "-vf" ) + 1 ]


@pytest.mark.parametrize( "action", [ "Locator.click", "Page.dblclick", "Locator.tap", "Keyboard.press" ] )
def test_compose_holds_before_each_kind_of_change_in_a_marked_narration( inputs, ffmpeg, action ):
    timeline = write_changes( inputs, [ ( 0.0, "open", "Page.goto" ), ( 1.0, "btn", action ) ] )
    assert "loop=loop=50:size=1:start=24," in run_filters( inputs, ffmpeg, "[at open] Look here.", timeline )


@pytest.mark.parametrize( "script, actions", [
    ( "Look here.",           [ ( 0.2, "open", "Page.goto" ), ( 1.0, "btn", "Locator.click" ) ] ),     # no mark at all
    ( "[at title] Look here.", [ ( 0.2, "open", "Page.goto" ), ( 1.0, "btn", "Locator.click" ) ] ),    # a card mark is not an action mark
    ( "[at open] Look here.", [ ( 0.2, "open", "Page.goto" ), ( 1.0, "btn", "Locator.fill" ) ] ),      # typing is not a change
    ( "[at open] Look here.", [ ( 0.2, "open", "Page.goto" ), ( 1.0, "url", "Page.goto" ) ] ),        # a page load is never held
    ( "[at open] Look here.", [ ( 0.2, "open", "Page.goto" ), ( 1.0, "url", "Page.reload" ) ] ),
    ( "[at open] Look here.", [ ( 0.2, "open", "Page.goto" ), ( 1.0, "url", "Page.go_back" ) ] ),
] )
def test_compose_leaves_these_narrations_unpaused( inputs, ffmpeg, script, actions ):
    kwargs = { }
    if "title" in script:
        cards  = write_cards( inputs, { "title": CARDS[ "title" ], "closing": None, "chapters": [] } )
        kwargs = { "cards_path": cards, "title_seconds": 2.0 }
    ( inputs / "script.txt" ).write_text( script, encoding="utf-8" )
    run_compose( inputs, FakeTTS( pcm=ONE_SECOND * 3 ), timeline_path=write_changes( inputs, actions ), **kwargs )
    assert not any( "loop=" in part for part in ffmpeg[ "command" ] )


def test_a_change_after_the_cut_is_not_held( inputs, ffmpeg ):
    timeline = write_changes( inputs, [ ( 0.2, "open", "Page.goto" ), ( 5.0, "btn", "Locator.click" ) ], last=0.5, tail=0.5 )
    assert "loop=" not in run_filters( inputs, ffmpeg, "[at open] Look here.", timeline, seconds=8 )


def test_chapters_in_a_narration_with_no_action_mark_do_not_pause_it( inputs, ffmpeg ):
    # Chapters make compose read the actions, so only the mark condition keeps this narration unpaused.
    cards    = write_cards( inputs, { "title": None, "closing": None, "chapters": [ { "at": "open", "caption": "Open it" } ] } )
    timeline = write_changes( inputs, [ ( 0.0, "open", "Page.goto" ), ( 1.0, "btn", "Locator.click" ) ] )
    ( inputs / "script.txt" ).write_text( "Look here.", encoding="utf-8" )
    run_compose( inputs, FakeTTS( pcm=ONE_SECOND * 3 ), timeline_path=timeline, cards_path=cards )
    assert not any( "loop=" in part for part in ffmpeg[ "command" ] )


def test_compose_voices_each_sentence_with_its_speaker_names_them_in_captions_and_waits_the_silences( inputs, ffmpeg ):
    tts = FakeTTS()
    run_compose( inputs, tts, speaker=[ "Maria", "Mr. Radio" ], silences=[ 0.5, 0.0 ] )
    assert [ ( name, text ) for name, _, text in tts.calls ] == [ ( "Maria", "First we open the page." ), ( "Mr. Radio", "Then we click." ) ]
    assert "00:00:00,000 --> 00:00:01,000\nMaria: First we open the page." in ffmpeg[ "captions" ]
    assert "00:00:01,500 --> 00:00:03,500\nMr. Radio: Then we click." in ffmpeg[ "captions" ]
    assert ffmpeg[ "command" ][ ffmpeg[ "command" ].index( "-t" ) + 1 ] == "3.500"
    assert FakeStitcher.gaps[ -1 ] == 0


def test_compose_names_nobody_when_one_voice_has_every_sentence( inputs, ffmpeg ):
    run_compose( inputs, FakeTTS(), speaker=[ "Maria", "Maria" ] )
    assert "Maria:" not in ffmpeg[ "captions" ] and "First we open the page." in ffmpeg[ "captions" ]


def test_place_sentences_waits_the_silence_after_each_sentence():
    assert mod.place_sentences( [ 1.0, 2.0, 1.0 ], [ None ] * 3, silences=[ 0.5, 0.0, 9.0 ] ) == ( [ 0.0, 1.5, 3.5 ], [] )
