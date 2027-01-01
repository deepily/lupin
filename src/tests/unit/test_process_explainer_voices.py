"""The two voices of a process explainer video: speech is bought once, a preview buys none."""

import asyncio
import base64
import json
import os
import time
from pathlib import Path
from types import SimpleNamespace
from urllib.parse import parse_qsl, urlsplit

import pytest
from websockets.asyncio.server import serve

import cosa.utils.util as cu
from cosa.agents.podcast_generator import tts_client
from cosa.agents.podcast_generator.state import ScriptSegment
from cosa.agents.process_explainer import CLIPS_DIR, voices
from cosa.config.configuration_manager import MissingConfigKeyError
from lupin_mcp.demo_video import compose, retention

CONNECT   = tts_client.websockets.connect
SENTENCES = [ "The plan splits into sections.", "Three reviewers arrive.", "One problem reaches the human." ]
VOICE     = {
    "podcast voice female id"               : "voice-one",
    "podcast voice female name"             : "Maria",
    "podcast voice female stability"        : 0.6,
    "podcast voice female similarity boost" : 0.7,
    "podcast voice female style"            : 0.4,
}


class Settings:
    """A configuration over a plain dict."""

    def __init__( self, values ): self.values = values

    def get( self, key, return_type=None ): return self.values[ key ]

    def get_required( self, key, return_type="string", silent=False ):
        if key not in self.values: raise MissingConfigKeyError( key, "test", None )
        return { "float": float, "string": str }[ return_type ]( self.values[ key ] )


class CountingClient( tts_client.PodcastTTSClient ):
    """The paid client with its one call to the service replaced by one that counts."""

    def __init__( self, failing=(), cut_off=(), **settings ):
        super().__init__( config_mgr=Settings( { **VOICE, **settings } ), api_key="not-a-key", max_retries=1 )
        self.failing   = failing
        self.cut_off   = cut_off
        self.bought    = []
        self.languages = []

    async def _generate_via_websocket( self, text, voice_config ):
        if text in self.failing: raise RuntimeError( "the service said no" )
        self.bought.append( text )
        self.languages.append( voice_config.language_code )
        return text.encode().ljust( 200, b"\0" ), text not in self.cut_off


@pytest.fixture( autouse=True )
def no_service( monkeypatch ):
    """Nothing here may reach the speech service."""
    def touched( *args, **kwargs ): raise AssertionError( "the speech service was called" )
    monkeypatch.setattr( tts_client.websockets, "connect", touched )


def speak( client, folder, sentences=None, speaker="Maria" ):
    return asyncio.run( compose.voice_sentences( SENTENCES if sentences is None else sentences, speaker, voices.SavedVoice( client, folder ) ) )


def say( voice, text, index=0, speaker="Maria", **more ):
    return asyncio.run( voice.generate_segment_audio( ScriptSegment( speaker=speaker, role="expert", text=text ), index, **more ) )


# ---- SavedVoice ----

def test_a_second_run_buys_nothing_and_returns_the_same_sound( tmp_path ):
    first  = speak( CountingClient(), tmp_path / "clips" )
    client = CountingClient()
    second = speak( client, tmp_path / "clips" )
    assert client.bought == []
    assert [ result.pcm_audio for result in second ] == [ result.pcm_audio for result in first ]
    assert [ result.pcm_audio[ :9 ] for result in second ] == [ b"The plan ", b"Three rev", b"One probl" ]
    assert [ result.duration_seconds for result in second ] == [ 100 / 24000 ] * 3
    assert [ result.character_count for result in first ] == [ len( text ) for text in SENTENCES ]
    assert [ result.character_count for result in second ] == [ 0, 0, 0 ]


def test_rewording_one_sentence_buys_one_clip( tmp_path ):
    speak( CountingClient(), tmp_path )
    client = CountingClient()
    speak( client, tmp_path, [ SENTENCES[ 0 ], "Three reviewers read it.", SENTENCES[ 2 ] ] )
    assert client.bought == [ "Three reviewers read it." ]


def values_in( described ):
    """List every single value of a described request by where it stands in it."""
    url   = urlsplit( described[ "address" ] )
    found = { "path": url.path, **dict( parse_qsl( url.query ) ) }
    def walk( name, value ):
        if isinstance( value, dict ):
            for key in value: walk( f"{name}.{key}", value[ key ] )
        else: found[ name ] = value
    for number, message in enumerate( described[ "messages" ] ): walk( str( number ), message )
    return found


# What changes, the one place it changes in the request, and the setting that changes it.
CHANGES = {
    "voice"        : ( "path", { "podcast voice female id": "voice-two" } ),
    "stability"    : ( "0.voice_settings.stability", { "podcast voice female stability": 0.61 } ),
    "similarity"   : ( "0.voice_settings.similarity_boost", { "podcast voice female similarity boost": 0.71 } ),
    "style"        : ( "0.voice_settings.style", { "podcast voice female style": 0.41 } ),
    "language"     : ( "0.language_code", {} ),
    "model"        : ( "model_id", {} ),
    "sound format" : ( "output_format", {} ),
}


@pytest.mark.parametrize( "field", CHANGES )
def test_changing_one_thing_that_is_sent_buys_again( tmp_path, monkeypatch, field ):
    place, settings = CHANGES[ field ]
    segment = ScriptSegment( speaker="Maria", role="expert", text="One sentence." )
    before  = CountingClient()
    say( voices.SavedVoice( before, tmp_path ), segment.text, language="es" )
    described = values_in( before.describe_request( segment, "es" ) )

    client   = CountingClient( **settings )
    language = "es-MX" if field == "language" else "es"
    if field == "model":        monkeypatch.setattr( client, "_get_model_for_language", lambda code: "another-model" )
    if field == "sound format": monkeypatch.setattr( client, "SOUND_FORMAT", "pcm_44100" )
    changed = values_in( client.describe_request( segment, language ) )
    assert { name for name in changed if changed[ name ] != described[ name ] } == { place }

    say( voices.SavedVoice( client, tmp_path ), segment.text, language=language )
    say( voices.SavedVoice( client, tmp_path ), segment.text, language=language )
    assert client.bought == [ "One sentence." ]


def test_a_changed_fixed_setting_of_the_client_buys_again( tmp_path, monkeypatch ):
    speak( CountingClient(), tmp_path )
    monkeypatch.setattr( tts_client.PodcastTTSClient, "WS_URL_TEMPLATE", tts_client.PodcastTTSClient.WS_URL_TEMPLATE.replace( "ssml_parsing=true", "ssml_parsing=false" ) )
    client = CountingClient()
    speak( client, tmp_path )
    assert client.bought == SENTENCES


@pytest.mark.parametrize( "more, language", [ ( {}, "en" ), ( { "language": "es-MX" }, "es-MX" ) ] )
def test_a_sentence_is_bought_in_the_language_asked_for( tmp_path, more, language ):
    client = CountingClient()
    say( voices.SavedVoice( client, tmp_path ), "One.", **more )
    assert client.languages == [ language ]


def test_another_speaker_name_for_the_same_voice_buys_nothing( tmp_path ):
    speak( CountingClient(), tmp_path, speaker="Maria" )
    client  = CountingClient()
    results = speak( client, tmp_path, speaker="Nora" )
    assert client.bought == []
    assert { result.speaker for result in results } == { "Nora" }


def test_a_sentence_in_another_place_buys_nothing_and_has_its_new_number( tmp_path ):
    speak( CountingClient(), tmp_path )
    client  = CountingClient()
    results = speak( client, tmp_path, SENTENCES[ ::-1 ] )
    assert client.bought == []
    assert [ result.segment_index for result in results ] == [ 0, 1, 2 ]
    assert results[ 0 ].pcm_audio.startswith( b"One problem" )


def test_a_failed_sentence_saves_nothing_and_the_next_run_buys_only_the_rest( tmp_path ):
    client = CountingClient( failing=( SENTENCES[ 1 ], ) )
    with pytest.raises( compose.ComposeError, match="sentence 2.*the service said no" ):
        speak( client, tmp_path )
    assert client.bought == SENTENCES[ :1 ]
    assert len( list( tmp_path.iterdir() ) ) == 1
    client = CountingClient()
    speak( client, tmp_path )
    assert client.bought == SENTENCES[ 1: ]


def test_a_successful_answer_with_no_sound_in_it_is_not_saved( tmp_path, monkeypatch ):
    client = CountingClient()
    async def silent( text, voice_config ): return b"", True
    monkeypatch.setattr( client, "_generate_via_websocket", silent )
    assert say( voices.SavedVoice( client, tmp_path ), "One." ).pcm_audio == b""
    assert list( tmp_path.iterdir() ) == []


def test_an_empty_clip_counts_as_missing_and_is_replaced( tmp_path ):
    speak( CountingClient(), tmp_path, SENTENCES[ :1 ] )
    clip, = tmp_path.iterdir()
    clip.write_bytes( b"" )
    client = CountingClient()
    assert speak( client, tmp_path, SENTENCES[ :1 ] )[ 0 ].pcm_audio.startswith( b"The plan" )
    assert client.bought == SENTENCES[ :1 ]
    assert list( tmp_path.iterdir() ) == [ clip ] and len( clip.read_bytes() ) == 200


def test_a_clips_folder_that_cannot_be_made_costs_nothing( tmp_path ):
    ( tmp_path / "file" ).write_text( "not a folder" )
    client = CountingClient()
    with pytest.raises( OSError ): say( voices.SavedVoice( client, tmp_path / "file" / "clips" ), "One." )
    assert client.bought == []


def test_a_clip_that_cannot_be_created_costs_nothing( tmp_path, monkeypatch ):
    monkeypatch.setattr( voices.uuid, "uuid4", lambda: SimpleNamespace( hex="x" * 300 ) )   # longer than a file name may be
    client = CountingClient()
    with pytest.raises( OSError ): say( voices.SavedVoice( client, tmp_path ), "One." )
    assert client.bought == []


# ---- a speech the service never called complete ----

def say_over_a_socket( monkeypatch, voice, answers ):
    """Voice a sentence with the real client and a local server that closes normally."""
    async def serve_one( socket ):
        for _ in range( 3 ): await socket.recv()   # the settings, the text and the end
        for answer in answers: await socket.send( json.dumps( answer ) )

    async def run():
        async with serve( serve_one, "127.0.0.1", 0 ) as server:
            port = server.sockets[ 0 ].getsockname()[ 1 ]
            monkeypatch.setattr( tts_client.websockets, "connect", CONNECT )
            monkeypatch.setattr( tts_client.PodcastTTSClient, "WS_URL_TEMPLATE", f"ws://127.0.0.1:{port}/{{voice_id}}?{{model_id}}&{{sound_format}}" )
            return await voice.generate_segment_audio( ScriptSegment( speaker="Maria", role="expert", text="One sentence." ), 3 )

    return asyncio.run( asyncio.wait_for( run(), 20 ) )


SOUND = { "audio": base64.b64encode( b"\1\2" * 2400 ).decode() }


@pytest.mark.parametrize( "answers, final_seen, saved", [
    ( [ SOUND ], False, 0 ),
    ( [ SOUND, { "audio": None, "isFinal": False } ], False, 0 ),
    ( [ SOUND, { "audio": None, "isFinal": True } ], True, 1 ),
    ( [ { **SOUND, "isFinal": True } ], True, 1 ),
] )
def test_a_speech_is_saved_only_when_the_service_called_it_complete( tmp_path, monkeypatch, answers, final_seen, saved ):
    voice  = voices.SavedVoice( tts_client.PodcastTTSClient( api_key="not-a-key", max_retries=1 ), tmp_path )
    result = say_over_a_socket( monkeypatch, voice, answers )
    assert result.success and result.duration_seconds == 0.1 and result.final_seen is final_seen
    assert len( list( tmp_path.iterdir() ) ) == saved
    assert voice.unconfirmed == ( set() if saved else { 3 } )


def voice_all( voice, sentences=None ): return asyncio.run( compose.voice_sentences( SENTENCES if sentences is None else sentences, "Maria", voice ) )


def test_two_passes_over_one_voice_buy_an_unconfirmed_sentence_once( tmp_path ):
    client = CountingClient( cut_off=SENTENCES )
    voice  = voices.SavedVoice( client, tmp_path )
    first  = voice_all( voice )
    assert voice.unconfirmed == { 0, 1, 2 }
    client.cut_off = ()   # were a sentence bought again it would now be confirmed
    second = voice_all( voice )
    assert client.bought == SENTENCES
    assert [ result.pcm_audio for result in second ] == [ result.pcm_audio for result in first ]
    assert [ result.character_count for result in second ] == [ 0, 0, 0 ]
    assert not any( result.final_seen for result in second )
    assert voice.unconfirmed == { 0, 1, 2 } and list( tmp_path.iterdir() ) == []


def save_other_clips( folder, monkeypatch ):
    """Replace every clip with a longer one, as a second run at the same time can."""
    for clip in folder.iterdir(): clip.unlink()
    other = CountingClient()
    async def longer( text, voice_config ): return b"\1" * 400, True
    monkeypatch.setattr( other, "_generate_via_websocket", longer )
    voice_all( voices.SavedVoice( other, folder ) )
    assert [ len( clip.read_bytes() ) for clip in folder.iterdir() ] == [ 400 ] * 3


def sweep_the_clips( folder, monkeypatch ):
    for clip in folder.iterdir(): os.utime( clip, ( 0, 0 ) )
    retention.sweep_clips( folder, True, time.time() )
    assert list( folder.iterdir() ) == []


@pytest.mark.parametrize( "happens", [ save_other_clips, sweep_the_clips ] )
@pytest.mark.parametrize( "cut_off, saved_before", [ ( (), False ), ( (), True ), ( SENTENCES, False ) ] )
def test_the_second_pass_gets_the_sounds_of_the_first_whatever_happens_to_the_files( tmp_path, monkeypatch, happens, cut_off, saved_before ):
    if saved_before: speak( CountingClient(), tmp_path )
    client = CountingClient( cut_off=cut_off )
    voice  = voices.SavedVoice( client, tmp_path )
    first  = voice_all( voice )
    assert client.bought == ( [] if saved_before else SENTENCES )
    happens( tmp_path, monkeypatch )
    client.bought = []
    second = voice_all( voice )
    assert client.bought == []
    assert [ result.pcm_audio for result in second ] == [ result.pcm_audio for result in first ]
    assert [ result.character_count for result in second ] == [ 0, 0, 0 ]
    assert voice.unconfirmed == ( { 0, 1, 2 } if cut_off else set() )


@pytest.mark.parametrize( "final_seen", [ True, False ] )
def test_a_result_without_sound_is_not_kept_so_the_same_voice_can_try_again( tmp_path, monkeypatch, final_seen ):
    client = CountingClient()
    voice  = voices.SavedVoice( client, tmp_path )
    with monkeypatch.context() as patch:
        async def silent( text, voice_config ): return b"", final_seen
        patch.setattr( client, "_generate_via_websocket", silent )
        assert say( voice, "One." ).pcm_audio == b""
    assert voice.unconfirmed == ( set() if final_seen else { 0 } )
    assert list( tmp_path.iterdir() ) == []
    assert say( voice, "One." ).pcm_audio.startswith( b"One." )
    assert client.bought == [ "One." ] and voice.unconfirmed == set()


def test_a_new_run_buys_only_the_unconfirmed_sentence( tmp_path ):
    voice_all( voices.SavedVoice( CountingClient( cut_off=SENTENCES[ 1:2 ] ), tmp_path ) )
    client = CountingClient()
    voice  = voices.SavedVoice( client, tmp_path )
    voice_all( voice )
    assert client.bought == SENTENCES[ 1:2 ]
    assert voice.unconfirmed == set()


def test_the_same_words_at_two_places_cost_one_purchase_and_list_both( tmp_path ):
    client  = CountingClient( cut_off=SENTENCES[ :1 ] )
    voice   = voices.SavedVoice( client, tmp_path )
    results = voice_all( voice, [ SENTENCES[ 0 ], SENTENCES[ 1 ], SENTENCES[ 0 ] ] )
    assert client.bought == SENTENCES[ :2 ]
    assert voice.unconfirmed == { 0, 2 }
    assert [ result.segment_index for result in results ] == [ 0, 1, 2 ]
    assert results[ 0 ].pcm_audio == results[ 2 ].pcm_audio


def test_a_place_that_now_holds_a_confirmed_sentence_is_no_longer_listed( tmp_path ):
    voice = voices.SavedVoice( CountingClient( cut_off=SENTENCES[ :1 ] ), tmp_path )
    say( voice, SENTENCES[ 0 ] )
    assert voice.unconfirmed == { 0 }
    say( voice, SENTENCES[ 1 ] )
    assert voice.unconfirmed == set()


def test_a_failed_speech_is_not_kept( tmp_path ):
    client = CountingClient( failing=( "One.", ) )
    voice  = voices.SavedVoice( client, tmp_path )
    assert not say( voice, "One." ).success
    client.failing = ()
    assert say( voice, "One." ).success
    assert client.bought == [ "One." ]


def test_a_failed_speech_is_not_listed_as_cut_off( tmp_path ):
    voice = voices.SavedVoice( CountingClient( failing=( "One.", ) ), tmp_path )
    assert not say( voice, "One." ).success
    assert voice.unconfirmed == set()


def test_a_write_stopped_before_its_rename_leaves_no_clip( tmp_path, monkeypatch ):
    def stopped( self, target ): raise KeyboardInterrupt
    with monkeypatch.context() as patch:
        patch.setattr( Path, "replace", stopped )
        with pytest.raises( KeyboardInterrupt ): say( voices.SavedVoice( CountingClient(), tmp_path ), "One." )
    assert list( tmp_path.iterdir() ) == []


def test_a_clip_is_on_disk_before_it_gets_its_name( tmp_path, monkeypatch ):
    steps         = []
    fsync, rename = os.fsync, Path.replace
    monkeypatch.setattr( voices.os, "fsync", lambda number: steps.append( os.fstat( number ).st_size ) or fsync( number ) )
    monkeypatch.setattr( Path, "replace", lambda self, target: steps.append( target.suffix ) or rename( self, target ) )
    say( voices.SavedVoice( CountingClient(), tmp_path ), "One." )
    assert steps == [ 200, ".pcm" ]


def test_a_file_a_killed_run_left_behind_is_not_taken_for_a_clip( tmp_path, monkeypatch ):
    """A killed process cannot tidy up, so its half-written file stays."""
    def stopped( self, *args, **kwargs ): raise KeyboardInterrupt
    with monkeypatch.context() as patch:
        patch.setattr( Path, "replace", stopped )
        patch.setattr( Path, "unlink", lambda self, missing_ok: None )
        with pytest.raises( KeyboardInterrupt ): say( voices.SavedVoice( CountingClient(), tmp_path ), "One." )
    assert [ path.suffix for path in tmp_path.iterdir() ] == [ ".part" ]
    client = CountingClient()
    say( voices.SavedVoice( client, tmp_path ), "One." )
    assert client.bought == [ "One." ]


def test_using_a_clip_keeps_it_from_the_sweep( tmp_path ):
    """The sweep reads the age that the voice sets when it uses a clip."""
    folder = tmp_path / CLIPS_DIR
    speak( CountingClient(), folder, SENTENCES[ :2 ] )
    for clip in folder.iterdir(): os.utime( clip, ( time.time() - 91 * retention.SECONDS_A_DAY, ) * 2 )
    speak( CountingClient(), folder, SENTENCES[ :1 ] )
    kept, removed, failed = retention.sweep_clips( folder, True, time.time() )
    assert ( kept, len( removed ), failed ) == ( 1, 1, [] )
    client = CountingClient()
    speak( client, folder, SENTENCES[ :2 ] )
    assert client.bought == SENTENCES[ 1:2 ]


def test_the_clips_are_kept_in_the_project_unless_a_folder_is_given( monkeypatch, tmp_path ):
    monkeypatch.setattr( voices.cu, "get_project_root", lambda: str( tmp_path ) )
    assert voices.SavedVoice( None ).folder == tmp_path / "io/process-explainer/clips"


# ---- PacingVoice ----

FEMALE, MALE = voices.rate_key( "female" ), voices.rate_key( "male" )


def pacing( rate ): return voices.PacingVoice( Settings( { FEMALE: rate, MALE: rate } ) )


@pytest.mark.parametrize( "rate, seconds", [ ( 204, 10 * 60 / 204 ), ( 102, 10 * 60 / 102 ), ( 187.5, 3.2 ) ] )
def test_the_silence_lasts_as_long_as_the_configured_rate_says( rate, seconds ):
    result = say( pacing( rate ), "One two three four five *[excited]* six seven eight nine ten.", index=4 )
    assert result.success and result.segment_index == 4 and result.speaker == "Maria"
    assert result.duration_seconds == pytest.approx( seconds, abs=1 / 24000 )
    assert set( result.pcm_audio ) == { 0 }


def test_a_preview_never_makes_the_paid_client( monkeypatch ):
    def touched( *args, **kwargs ): raise AssertionError( "the paid client was made" )
    monkeypatch.setattr( tts_client.PodcastTTSClient, "__init__", touched )
    results = asyncio.run( compose.voice_sentences( SENTENCES, "Maria", pacing( 204 ) ) )
    assert [ round( result.duration_seconds, 3 ) for result in results ] == [ round( words * 60 / 204, 3 ) for words in ( 5, 3, 5 ) ]


def test_a_line_with_no_word_is_refused_by_its_number():
    with pytest.raises( compose.ComposeError, match="sentence 2: The text has no word to say" ):
        asyncio.run( compose.voice_sentences( [ "One.", "..." ], "Maria", pacing( 204 ) ) )


@pytest.mark.parametrize( "rate", [ 0, -204, "nan", "fast" ] )
def test_a_rate_that_is_not_above_0_is_refused_by_name( rate ):
    with pytest.raises( ValueError, match=f"'{FEMALE}' must be a number above 0" ): say( pacing( rate ), "One." )


def test_a_missing_rate_is_refused_by_name():
    with pytest.raises( MissingConfigKeyError, match=FEMALE ): say( voices.PacingVoice( Settings( {} ) ), "One." )


@pytest.mark.parametrize( "speaker, rate", [ ( "Maria", 100 ), ( "NORA", 100 ), ( "Mr. Radio", 200 ), ( "mr radio", 200 ), ( "Quinn", 100 ) ] )
def test_each_voice_is_timed_at_its_own_rate( speaker, rate ):
    voice = voices.PacingVoice( Settings( { FEMALE: 100, MALE: 200 } ) )
    assert voices.words_per_minute_of( speaker, voice.config_mgr ) == rate
    assert say( voice, "One two three four five.", speaker=speaker ).duration_seconds == pytest.approx( 5 * 60 / rate, abs=1 / 24000 )


# ---- the narrator

def test_a_scene_file_that_names_a_speaker_gets_that_speaker_whatever_the_key_says():
    assert voices.narrator_of( { "speaker": "Maria" }, Settings( {} ) ) == "Maria"


@pytest.mark.parametrize( "name", [ "Mr. Radio", "MARIA" ] )
def test_a_scene_file_with_no_speaker_gets_the_configured_narrator( name ):
    assert voices.narrator_of( {}, Settings( { voices.SPEAKER_KEY: name } ) ) == name


def test_a_narrator_that_is_no_podcast_voice_is_refused_by_name_with_the_voices_to_use():
    with pytest.raises( ValueError, match="'process explainer default speaker' is 'Morgan', which is no podcast voice. Use one of maria, " ):
        voices.narrator_of( {}, Settings( { voices.SPEAKER_KEY: "Morgan" } ) )


def test_a_missing_narrator_is_refused_by_name():
    with pytest.raises( MissingConfigKeyError, match=voices.SPEAKER_KEY ): voices.narrator_of( {}, Settings( {} ) )


def test_the_shipped_configuration_and_its_splainer_hold_the_narrator_and_both_rates():
    conf = Path( cu.get_project_root() ) / "src/conf"
    for key, value in { voices.SPEAKER_KEY: "Mr. Radio", FEMALE: "182.9", MALE: "203.9" }.items():
        assert f"\n{key:<48} = {value}\n" in ( conf / "lupin-app.ini" ).read_text()
        assert f"\n{key:<48} = " in ( conf / "lupin-app-splainer.ini" ).read_text()


def test_ordinary_demo_videos_keep_maria():
    assert compose.DEFAULT_SPEAKER == "Maria"


def test_a_lines_speaker_wins_and_a_line_without_one_has_the_narrator():
    scenes = { "speaker": "maria", "scenes": [ { "lines": [ { "text": "a" }, { "text": "b", "speaker": "Mr. Radio" } ] }, { "lines": [ { "text": "c" } ] } ] }
    assert voices.speakers_of( scenes ) == [ "Maria", "Mr. Radio", "Maria" ]
    assert voices.voice_name( "mr radio" ) == "Mr. Radio" and voices.voice_name( "Quinn" ) == "Quinn"


def in_scenes( *counts, pauses=() ):
    """As much of a scene file as silences_of reads."""
    scenes = [ { "lines": [ {} ] * count } for count in counts ]
    for scene, pause in zip( scenes, pauses ):
        if pause is not None: scene[ "pause" ] = pause
    return { "scenes": scenes }


def test_a_scene_ends_in_its_pause_and_a_change_of_voice_takes_a_breath_the_longer_of_the_two_where_both():
    config = Settings( { voices.BREATH_KEY: "0.3", voices.PAUSE_KEY: "1.0" } )
    heard  = voices.silences_of( in_scenes( 2, 2, 1, pauses=( None, 0.1, 2 ) ), [ "Maria", "Mr. Radio", "Mr. Radio", "Maria", "Maria" ], config )
    assert heard == [ 0.3, 1.0, 0.3, 0.1, 2.0 ]


def test_a_setting_is_read_only_when_a_sentence_needs_it():
    assert voices.silences_of( in_scenes( 2, pauses=( 0, ) ), [ "Maria", "Maria" ], Settings( {} ) ) == [ 0.0, 0.0 ]


def test_a_key_point_holds_its_scene_long_enough_to_read():
    data = in_scenes( 1, 1, 1, pauses=( 1, 5, None ) )
    for scene in data[ "scenes" ]: scene[ "key_point" ] = "one two three four five six"
    config = Settings( { voices.PAUSE_KEY: "0", voices.READING_KEY: "120" } )
    assert voices.silences_of( data, [ "Maria" ] * 3, config ) == pytest.approx( [ 3.0, 5.0, 3.0 ] )
    with pytest.raises( ValueError, match="above 0" ):
        voices.silences_of( data, [ "Maria" ] * 3, Settings( { voices.PAUSE_KEY: "0", voices.READING_KEY: "0" } ) )


def test_where_a_scene_ends_and_the_speaker_changes_the_longer_silence_wins():
    config = Settings( { voices.BREATH_KEY: "0.3" } )
    assert voices.silences_of( in_scenes( 1, 1, pauses=( 1.0, 0 ) ), [ "Maria", "Mr. Radio" ], config ) == [ 1.0, 0.0 ]
    assert voices.silences_of( in_scenes( 1, 1, pauses=( 0.1, 0 ) ), [ "Maria", "Mr. Radio" ], config ) == [ 0.3, 0.0 ]
