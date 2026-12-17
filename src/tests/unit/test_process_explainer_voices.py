"""The two voices of a process explainer video: speech is bought once, a preview buys none."""

import asyncio
import os
import time
from pathlib import Path

import pytest

import cosa.utils.util as cu
from cosa.agents.podcast_generator import tts_client
from cosa.agents.podcast_generator.state import ScriptSegment
from cosa.agents.process_explainer import CLIPS_DIR, voices
from cosa.config.configuration_manager import MissingConfigKeyError
from lupin_mcp.demo_video import compose, retention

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

    def get_required( self, key, return_type="string" ):
        if key not in self.values: raise MissingConfigKeyError( key, "test", None )
        return { "int": int }[ return_type ]( self.values[ key ] )


class CountingClient( tts_client.PodcastTTSClient ):
    """The paid client with its one call to the service replaced by one that counts."""

    def __init__( self, failing=(), **settings ):
        super().__init__( config_mgr=Settings( { **VOICE, **settings } ), api_key="not-a-key", max_retries=1 )
        self.failing = failing
        self.bought  = []

    async def _generate_via_websocket( self, text, voice_config ):
        if text in self.failing: raise RuntimeError( "the service said no" )
        self.bought.append( text )
        return text.encode().ljust( 200, b"\0" )


@pytest.fixture( autouse=True )
def no_service( monkeypatch ):
    """Nothing here may reach the speech service."""
    def touched( *args, **kwargs ): raise AssertionError( "the speech service was called" )
    monkeypatch.setattr( tts_client.websockets, "connect", touched )


def speak( client, folder, sentences=SENTENCES, speaker="Maria" ):
    return asyncio.run( compose.voice_sentences( sentences, speaker, voices.SavedVoice( client, folder ) ) )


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


CHANGES = {
    "voice_id"         : { "podcast voice female id": "voice-two" },
    "stability"        : { "podcast voice female stability": 0.61 },
    "similarity_boost" : { "podcast voice female similarity boost": 0.71 },
    "style"            : { "podcast voice female style": 0.41 },
    "language"         : {},
    "model"            : {},
    "sound_format"     : {},
}


@pytest.mark.parametrize( "field", CHANGES )
def test_changing_one_thing_that_is_sent_buys_again( tmp_path, monkeypatch, field ):
    segment = ScriptSegment( speaker="Maria", role="expert", text="One sentence." )
    before  = CountingClient()
    say( voices.SavedVoice( before, tmp_path ), segment.text, language="es" )
    described = before.describe_request( segment, "es" )

    client   = CountingClient( **CHANGES[ field ] )
    language = "es-MX" if field == "language" else "es"
    if field == "model":        monkeypatch.setattr( client, "_get_model_for_language", lambda code: "another-model" )
    if field == "sound_format": monkeypatch.setattr( client, "SOUND_FORMAT", "pcm_44100" )
    changed = client.describe_request( segment, language )
    assert { name for name in changed if changed[ name ] != described[ name ] } == { field }

    say( voices.SavedVoice( client, tmp_path ), segment.text, language=language )
    say( voices.SavedVoice( client, tmp_path ), segment.text, language=language )
    assert client.bought == [ "One sentence." ]


def test_every_value_that_is_sent_has_its_own_case():
    described = CountingClient().describe_request( ScriptSegment( speaker="Maria", role="expert", text="One." ) )
    assert set( described ) == set( CHANGES ) | { "text" }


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
    async def silent( text, voice_config ): return b""
    monkeypatch.setattr( client, "_generate_via_websocket", silent )
    assert say( voices.SavedVoice( client, tmp_path / "clips" ), "One." ).pcm_audio == b""
    assert not ( tmp_path / "clips" ).exists()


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

def pacing( rate ): return voices.PacingVoice( Settings( { "process explainer words per minute": rate } ) )


@pytest.mark.parametrize( "rate, seconds", [ ( 204, 10 * 60 / 204 ), ( 102, 10 * 60 / 102 ), ( 200, 3 ) ] )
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


@pytest.mark.parametrize( "rate", [ 0, -204 ] )
def test_a_rate_that_is_not_above_0_is_refused_by_name( rate ):
    with pytest.raises( ValueError, match="process explainer words per minute" ): pacing( rate )


def test_a_missing_rate_is_refused_by_name():
    with pytest.raises( MissingConfigKeyError, match="process explainer words per minute" ): voices.PacingVoice( Settings( {} ) )


def test_the_shipped_configuration_and_its_splainer_hold_the_rate():
    conf = Path( cu.get_project_root() ) / "src/conf"
    assert "\nprocess explainer words per minute               = 204\n" in ( conf / "lupin-app.ini" ).read_text()
    assert "\nprocess explainer words per minute " in ( conf / "lupin-app-splainer.ini" ).read_text()
