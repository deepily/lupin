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
from cosa.agents.podcast_generator.state import strip_prosody_markers
from cosa.agents.podcast_generator.tts_client import TTSSegmentResult
from cosa.agents.process_explainer import CLIPS_DIR
from cosa.agents.shared.config_loader import required_non_negative_float
from lupin_mcp.demo_video.compose import SAMPLE_RATE

RATE_KEY = "process explainer words per minute"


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
        request = json.dumps( self.client.describe_request( segment, language ), sort_keys=True )
        clip    = self.folder / f"{hashlib.sha256( request.encode() ).hexdigest()}.pcm"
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


class PacingVoice:
    """
    A voice that returns silence as long as each sentence would take to say, and buys nothing.

    unconfirmed is always empty. It is there because SavedVoice has one, so a caller reads either voice the same way.
    """

    unconfirmed = frozenset()

    def __init__( self, config_mgr=None ):
        """
        Read the speaking rate.

        Requires:
            - config_mgr is a ConfigurationManager, or None to use the process's own

        Ensures:
            - words_per_minute holds the INI key RATE_KEY

        Raises:
            - MissingConfigKeyError when the key is absent or blank
            - ValueError when the rate is not a number above 0
        """
        try:
            self.words_per_minute = required_non_negative_float( RATE_KEY, config_mgr )
        except ValueError:
            self.words_per_minute = 0   # that reader's own message speaks of seconds
        if self.words_per_minute == 0: raise ValueError( f"'{RATE_KEY}' must be a number above 0" )

    async def generate_segment_audio( self, segment, index, language="en" ):
        """
        Return silence for a sentence.

        Requires:
            - segment, index and language are as PodcastTTSClient.generate_segment_audio takes them

        Ensures:
            - the silence lasts as long as spoken_seconds says at words_per_minute, to one sample
            - a text with no word in it is a failed result, as an empty text is for the paid client
        """
        samples = round( spoken_seconds( strip_prosody_markers( segment.text ), self.words_per_minute ) * SAMPLE_RATE )
        if samples == 0: return TTSSegmentResult( segment_index=index, speaker=segment.speaker, role=segment.role, error_message="The text has no word to say" )
        return TTSSegmentResult( segment_index=index, speaker=segment.speaker, role=segment.role, pcm_audio=bytes( samples * 2 ), success=True )
