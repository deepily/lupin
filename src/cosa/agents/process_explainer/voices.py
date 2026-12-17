"""
The two voices of a process explainer video: one buys speech once, one only keeps time.

Both have the generate_segment_audio coroutine of PodcastTTSClient, which is all that compose needs of a voice.
"""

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
from cosa.agents.shared.config_loader import required_positive_int
from lupin_mcp.demo_video.compose import SAMPLE_RATE

RATE_KEY = "process explainer words per minute"


class SavedVoice:
    """
    A voice that buys each sentence once and keeps the sound.

    Every video shares the saved clips. A clip is found again by what the client's describe_request returns.
    So a changed word, voice or setting buys again. Another speaker name or place in the script does not.
    """

    def __init__( self, client, folder=None ):
        """
        Wrap the paid client.

        Requires:
            - client has PodcastTTSClient's describe_request and generate_segment_audio
            - folder is where the clips are, or None for CLIPS_DIR in the project root
        """
        self.client = client
        self.folder = Path( folder or os.path.join( cu.get_project_root(), CLIPS_DIR ) )

    async def generate_segment_audio( self, segment, index, language="en" ):
        """
        Return a sentence's speech, from its saved clip or from the paid client.

        Requires:
            - segment, index and language are as PodcastTTSClient.generate_segment_audio takes them

        Ensures:
            - with a saved clip nothing is bought: the result has this call's index and speaker, the saved sound
              and a character count of 0, and the clip counts as used now
            - without one the client's own result is returned, and its sound is saved if the speech succeeded
            - a failed or empty speech saves nothing
            - a clip is written under another name and then renamed, so no reader meets half a clip

        Raises:
            - OSError when a bought clip cannot be saved
        """
        request = json.dumps( self.client.describe_request( segment, language ), sort_keys=True )
        clip    = self.folder / f"{hashlib.sha256( request.encode() ).hexdigest()}.pcm"
        try:
            os.utime( clip )   # first, so the sweep does not delete a clip that is about to be read
            saved = clip.read_bytes()
        except FileNotFoundError:
            saved = None
        if saved is not None: return TTSSegmentResult( segment_index=index, speaker=segment.speaker, role=segment.role, pcm_audio=saved, success=True )

        result = await self.client.generate_segment_audio( segment, index, language )
        if result.success and result.pcm_audio:
            self.folder.mkdir( parents=True, exist_ok=True )
            partial = clip.with_suffix( f".{uuid.uuid4().hex}.part" )
            try:
                with open( partial, "wb" ) as sound:
                    sound.write( result.pcm_audio )
                    sound.flush()
                    os.fsync( sound.fileno() )   # a power cut after the rename must not leave an empty clip
                partial.replace( clip )
            finally:
                partial.unlink( missing_ok=True )
        return result


class PacingVoice:
    """A voice that returns silence as long as each sentence would take to say, and buys nothing."""

    def __init__( self, config_mgr=None ):
        """
        Read the speaking rate.

        Requires:
            - config_mgr is a ConfigurationManager, or None to use the process's own

        Ensures:
            - words_per_minute holds the INI key RATE_KEY

        Raises:
            - MissingConfigKeyError when the key is absent or blank
            - ValueError when the rate is not a whole number of at least 1
        """
        self.words_per_minute = required_positive_int( RATE_KEY, config_mgr )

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
