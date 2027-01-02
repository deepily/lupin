"""
The two voices of a process explainer video: one buys speech once, one only keeps time.

Both have the generate_segment_audio coroutine of PodcastTTSClient, which is all that compose needs of a voice.
"""

import dataclasses
import hashlib
import json
import os
import uuid
from pathlib import Path

import cosa.utils.util as cu
from cosa.agents.demo_builder.explore import spoken_seconds
from cosa.agents.podcast_generator.state import VOICE_TYPE_BY_SPEAKER, strip_prosody_markers
from cosa.agents.podcast_generator.tts_client import TTSSegmentResult
from cosa.agents.process_explainer import CLIPS_DIR
from cosa.agents.process_explainer.scenes import LINE_SPEAKERS
from cosa.agents.shared.config_loader import required_non_negative_float, required_text
from lupin_mcp.demo_video.compose import SAMPLE_RATE

SPEAKER_KEY = "process explainer default speaker"
RATE_KEY    = "process explainer words per minute"   # each voice's rate is at rate_key( voice type )
BREATH_KEY  = "process explainer speaker change pause seconds"
PAUSE_KEY   = "process explainer default pause seconds"
READING_KEY = "process explainer key point words per minute"   # how fast a viewer reads a key point
ASKER_KEY       = "process explainer default asking speaker"
ASKER_SHARE_KEY = "process explainer asking speaker share"


def rate_key( voice_type ):
    """Name the INI key that holds the speaking rate of the female or the male voice."""
    return f"{RATE_KEY} {voice_type} voice"


def narrator_of( scenes, config_mgr=None ):
    """
    Say who narrates a scene file's video.

    Requires:
        - scenes is a scene file's data, as load_scenes returns it
        - config_mgr is a ConfigurationManager, or None to use the process's own

    Ensures:
        - returns the scene file's speaker when it names one
        - otherwise the name at the INI key SPEAKER_KEY, a podcast voice in any case

    Raises:
        - MissingConfigKeyError when the file names no speaker and the key is absent or blank
        - ValueError when the key's name is not a podcast voice
    """
    if "speaker" in scenes: return scenes[ "speaker" ]
    name = required_text( SPEAKER_KEY, config_mgr )
    if name.lower() not in VOICE_TYPE_BY_SPEAKER:
        raise ValueError( f"'{SPEAKER_KEY}' is '{name}', which is no podcast voice. Use one of {', '.join( VOICE_TYPE_BY_SPEAKER )}" )
    return name


def voice_name( speaker ):
    """
    Spell a speaker's name one way, so that two spellings of one voice read as one speaker.

    Requires:
        - speaker is a name

    Ensures:
        - returns the entry of LINE_SPEAKERS that differs from it only in case and full stops, or the name unchanged
    """
    plain = speaker.lower().replace( ".", "" )
    return next( ( known for known in LINE_SPEAKERS if known.lower().replace( ".", "" ) == plain ), speaker )


def speakers_of( scenes, config_mgr=None ):
    """
    Say who speaks each line of a scene file.

    Requires:
        - scenes is a scene file's data, as load_scenes returns it

    Ensures:
        - returns one name per line, over all scenes in order, as voice_name spells it
        - a line's own speaker wins; a line that names none has the one narrator_of names

    Raises:
        - as narrator_of raises it
    """
    narrator = narrator_of( scenes, config_mgr )
    return [ voice_name( line.get( "speaker", narrator ) ) for scene in scenes[ "scenes" ] for line in scene[ "lines" ] ]


def list_conversation( scenes, config_mgr=None ):
    """
    Give who says each line when two voices or more speak, else an empty list.

    Requires:
        - scenes is a scene file's data, as load_scenes returns it

    Ensures:
        - returns what speakers_of returns when it holds two names or more, and an empty list otherwise
        - reads no config when no line names a speaker

    Raises:
        - as speakers_of raises it, when some line names a speaker
    """
    if not any( "speaker" in line for scene in scenes[ "scenes" ] for line in scene[ "lines" ] ): return []
    speakers = speakers_of( scenes, config_mgr )
    return speakers if len( set( speakers ) ) > 1 else []


def silences_of( scenes, speakers, config_mgr=None ):
    """
    Give the silence after each sentence: a scene's pause, or a breath between speakers.

    Requires:
        - scenes is a scene file's data, as load_scenes returns it, and speakers is what speakers_of returned for it

    Ensures:
        - returns one number of seconds per sentence
        - a scene's last sentence has the scene's pause, or the INI value at PAUSE_KEY when it names none
        - a scene with a key point waits at least as long as its words take to read at the INI rate READING_KEY
        - where the next sentence is another speaker's, it has the INI value at BREATH_KEY; where both apply, the longer
        - every other sentence has 0.0, and a key is read only when a sentence needs it

    Raises:
        - MissingConfigKeyError when a needed key is absent or blank
        - ValueError when a needed key's value is not a number of 0 or more, or the reading rate is 0
    """
    changes  = [ one != other for one, other in zip( speakers, speakers[ 1: ] ) ]
    breath   = required_non_negative_float( BREATH_KEY, config_mgr ) if any( changes ) else 0.0
    silences = [ breath if change else 0.0 for change in changes ] + [ 0.0 ] * bool( speakers )
    unsaid   = any( "pause" not in scene for scene in scenes[ "scenes" ] )
    default  = required_non_negative_float( PAUSE_KEY, config_mgr ) if unsaid else 0.0
    last     = -1
    for scene in scenes[ "scenes" ]:
        last += len( scene[ "lines" ] )
        silences[ last ] = max( silences[ last ], float( scene.get( "pause", default ) ) )
        if "key_point" in scene:
            reading = required_non_negative_float( READING_KEY, config_mgr )
            if reading == 0: raise ValueError( f"'{READING_KEY}' must be a number above 0" )
            silences[ last ] = max( silences[ last ], spoken_seconds( scene[ "key_point" ], reading ) )
    return silences


def words_per_minute_of( speaker, config_mgr=None ):
    """
    Read how fast a speaker's voice talks.

    Requires:
        - speaker is a name; one that is no podcast voice gets the female voice, as the speech client gives it

    Ensures:
        - returns the number at rate_key of the speaker's voice type, above 0

    Raises:
        - MissingConfigKeyError when the key is absent or blank
        - ValueError when the rate is not a number above 0
    """
    key = rate_key( VOICE_TYPE_BY_SPEAKER.get( speaker.lower(), "female" ) )
    try:
        rate = required_non_negative_float( key, config_mgr )
    except ValueError:
        rate = 0   # that reader's own message speaks of seconds
    if rate == 0: raise ValueError( f"'{key}' must be a number above 0" )
    return rate


def count_pacing_samples( text, speaker, config_mgr=None ):
    """
    Say how many samples of silence stand for a sentence in a preview.

    Requires:
        - speaker is a name words_per_minute_of takes

    Ensures:
        - returns the samples at SAMPLE_RATE that spoken_seconds gives at the speaker's rate; 0 for a text with no word

    Raises:
        - as words_per_minute_of raises
    """
    rate = words_per_minute_of( speaker, config_mgr )
    return round( spoken_seconds( strip_prosody_markers( text ), rate ) * SAMPLE_RATE )


class SavedVoice:
    """
    A voice that buys each sentence once and keeps the sound.

    Every video shares the saved clips. A clip is found again by what the client's describe_request returns.
    So a changed word, voice or setting buys again. Another speaker name or place in the script does not.

    unconfirmed is the set of indexes, from 0, whose last speech the service never called complete. Such a speech
    may be cut off, so it is not saved on disk, and a new SavedVoice buys it again.

    Every sound is also kept in memory for as long as the object lives. The two passes of one video must use the
    same SavedVoice. Then the second gets the sounds the first was timed to, even if another run replaced or swept
    the files between them. The sounds of one video are a few megabytes, so the memory has no limit.
    """

    def __init__( self, client, folder=None ):
        """
        Wrap the paid client.

        Requires:
            - client has PodcastTTSClient's describe_request and generate_segment_audio
            - folder is where the clips are, or None for CLIPS_DIR in the project root
        """
        self.client      = client
        self.folder      = Path( folder or os.path.join( cu.get_project_root(), CLIPS_DIR ) )
        self.unconfirmed = set()
        self._kept       = {}   # the results with sound, by the clip each has or would have on disk

    def _clip_of( self, segment, language ):
        """The file a sentence's speech is saved in, named by everything the speech is made from."""
        request = json.dumps( self.client.describe_request( segment, language ), sort_keys=True )
        return self.folder / f"{hashlib.sha256( request.encode() ).hexdigest()}.pcm"

    def has_saved( self, segment, language="en" ):
        """
        Say whether a sentence's speech is saved, so that it would not be bought again.

        Requires:
            - segment and language are as PodcastTTSClient.generate_segment_audio takes them

        Ensures:
            - True only for a saved clip with sound; nothing is bought or changed
        """
        clip = self._clip_of( segment, language )
        return clip.is_file() and clip.stat().st_size > 0

    async def generate_segment_audio( self, segment, index, language="en" ):
        """
        Return a sentence's speech, from its saved clip or from the paid client.

        Requires:
            - segment, index and language are as PodcastTTSClient.generate_segment_audio takes them

        Ensures:
            - a sound this object has returned before comes back the same, whatever happened to the files
            - otherwise a saved clip is read, and counts as used now
            - either way nothing is bought: the result has this call's index and speaker and a character count of 0
            - without either, or with an empty clip, the client's own result is returned and its sound is saved
            - a failed or empty speech saves nothing, and neither does one the service never called complete
            - unconfirmed holds this index in that last case, and does not hold it otherwise
            - a result without sound is not kept in memory either, so the same object can buy the sentence again
            - a clip is written under another name and then renamed, so no reader meets half a clip

        Raises:
            - OSError before anything is bought, when the folder cannot be written
            - OSError after it, when the disk fails or fills up while the clip is saved
        """
        clip = self._clip_of( segment, language )
        self.unconfirmed.discard( index )
        kept = self._kept.get( clip )   # before the disk, where another run may have replaced or swept the clip
        if kept is None:
            try:
                os.utime( clip )   # first, so the sweep does not delete a clip that is about to be read
                saved = clip.read_bytes()
            except FileNotFoundError:
                saved = b""
            if saved: kept = TTSSegmentResult( segment_index=index, speaker=segment.speaker, role=segment.role, pcm_audio=saved, success=True, final_seen=True )

        if kept is not None:
            result = dataclasses.replace( kept, segment_index=index, speaker=segment.speaker, role=segment.role, character_count=0 )
        else:
            self.folder.mkdir( parents=True, exist_ok=True )
            partial = clip.with_suffix( f".{uuid.uuid4().hex}.part" )
            try:
                with open( partial, "wb" ) as sound:   # before buying, so a folder that cannot be written costs nothing
                    result = await self.client.generate_segment_audio( segment, index, language )
                    sound.write( result.pcm_audio )
                    sound.flush()
                    os.fsync( sound.fileno() )   # a power cut after the rename must not leave an empty clip
                if result.success and result.final_seen and result.pcm_audio: partial.replace( clip )
            finally:
                partial.unlink( missing_ok=True )

        if result.success and not result.final_seen: self.unconfirmed.add( index )
        if result.success and result.pcm_audio:      self._kept[ clip ] = result
        return result


class NoBuyClient:
    """
    Stands where the paid client does and buys nothing.

    A SavedVoice over it gives saved speech only. It names each clip as the paid client does.
    """

    def __init__( self, client ):
        """
        Wrap the paid client, for the names of its clips only.

        Requires:
            - client has PodcastTTSClient's describe_request
        """
        self.client = client

    def describe_request( self, segment, language="en" ):
        """Return what the paid client says the speech is made from."""
        return self.client.describe_request( segment, language )

    async def generate_segment_audio( self, segment, index, language="en" ):
        """
        Refuse to buy a sentence.

        Ensures:
            - returns a failed result that says why, and sends nothing
        """
        return TTSSegmentResult( segment_index=index, speaker=segment.speaker, role=segment.role, error_message="This speech is not saved, and a change of pause buys nothing" )


class PacingVoice:
    """
    A voice that returns silence as long as each sentence would take to say, and buys nothing.

    unconfirmed is always empty. It is there because SavedVoice has one, so a caller reads either voice the same way.
    """

    unconfirmed = frozenset()

    def __init__( self, config_mgr=None ):
        """
        Keep where the speaking rates are read from.

        Requires:
            - config_mgr is a ConfigurationManager, or None to use the process's own
        """
        self.config_mgr = config_mgr

    async def generate_segment_audio( self, segment, index, language="en" ):
        """
        Return silence for a sentence.

        Requires:
            - segment, index and language are as PodcastTTSClient.generate_segment_audio takes them

        Ensures:
            - the silence lasts as long as spoken_seconds says at the rate of the segment's speaker, to one sample
            - a text with no word in it is a failed result, as an empty text is for the paid client

        Raises:
            - as words_per_minute_of raises
        """
        samples = count_pacing_samples( segment.text, segment.speaker, self.config_mgr )
        if samples == 0: return TTSSegmentResult( segment_index=index, speaker=segment.speaker, role=segment.role, error_message="The text has no word to say" )
        return TTSSegmentResult( segment_index=index, speaker=segment.speaker, role=segment.role, pcm_audio=bytes( samples * 2 ), success=True )
