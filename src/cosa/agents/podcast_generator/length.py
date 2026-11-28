#!/usr/bin/env python3
"""
Length tiers for the podcast generator.

A podcast is short, medium or long. Each tier is a band of counted spoken words and a cap on
dialogue turns. Our code counts the words; the model's own estimate is never read.
"""

import re
from dataclasses import dataclass
from typing import Optional

WORDS_PER_MINUTE = 150
# A long podcast aims for one script word per this many source words, kept inside its band.
SOURCE_WORDS_PER_SCRIPT_WORD = 4

SHORT          = "short"
MEDIUM         = "medium"
LONG           = "long"
DEFAULT_LENGTH = MEDIUM

# Pause tags are instructions to the voice, not words.
_TAG_PATTERN  = re.compile( r"<[^<>]*>" )
_WORD_PATTERN = re.compile( r"\w" )


@dataclass( frozen=True )
class LengthTier:
    """
    One length: its word band and its range of dialogue turns.

    scales_with_source means the target inside the band follows the size of the source document.
    """

    name               : str
    min_words          : int
    max_words          : int
    min_turns          : int
    max_turns          : int
    scales_with_source : bool = False

    def target_words( self, source_words: int ) -> int:
        """
        Return the word count a script of this length should aim for.

        Requires:
            - source_words is zero or more

        Ensures:
            - a tier that scales returns source_words / 4, clamped to the band
            - any other tier returns the middle of its band
        """
        if not self.scales_with_source: return ( self.min_words + self.max_words ) // 2
        return min( self.max_words, max( self.min_words, source_words // SOURCE_WORDS_PER_SCRIPT_WORD ) )

    def is_over( self, words: int, turns: int ) -> bool:
        """Return True when a script has more words or more turns than this length allows."""
        return words > self.max_words or turns > self.max_turns

    def describe( self ) -> str:
        """Return the band as one line of plain text for a card or an error."""
        low, high = self.min_words // WORDS_PER_MINUTE, self.max_words // WORDS_PER_MINUTE
        return f"{self.name} ({low} to {high} min, {self.min_words:,} to {self.max_words:,} words, at most {self.max_turns} turns)"


TIERS = {
    SHORT  : LengthTier( SHORT,  600,  900,  6,  16 ),
    MEDIUM : LengthTier( MEDIUM, 1350, 1650, 14, 30 ),
    LONG   : LengthTier( LONG,   2250, 4500, 24, 70, scales_with_source=True ),
}


def get_tier( length: Optional[ str ] ) -> LengthTier:
    """
    Look up a tier by name, refusing an unknown name.

    Requires:
        - length is a tier name, or None for the default

    Raises:
        - ValueError naming the unknown length and the valid ones
    """
    name = DEFAULT_LENGTH if length is None else length
    if name not in TIERS:
        raise ValueError( f"Unknown length {length!r}; valid lengths: {', '.join( TIERS )}" )
    return TIERS[ name ]


def validate_length( length: Optional[ str ] ) -> Optional[ str ]:
    """
    Return length unchanged when it is None or a known tier.

    Raises:
        - ValueError naming the unknown length and the valid ones
    """
    if length is not None: get_tier( length )
    return length


def count_spoken_words( text: str ) -> int:
    """
    Count the words a voice would say in one line of dialogue.

    Requires:
        - text is a string with its *[annotation]* markers already stripped (state.strip_prosody_markers)

    Ensures:
        - pause tags count nothing
        - a token with no letter or digit, such as a dash or an ellipsis, counts nothing
    """
    return sum( 1 for token in _TAG_PATTERN.sub( " ", text ).split() if _WORD_PATTERN.search( token ) )


def length_prompt_block( tier: LengthTier, target: int ) -> str:
    """
    Build the paragraph that tells the model how long the script may be.

    Requires:
        - target is inside the tier's band
    """
    return (
        f"\n\nLENGTH LIMIT (this beats any other instruction about length):\n"
        f"- Write about {target:,} spoken words, never more than {tier.max_words:,}\n"
        f"- Use at most {tier.max_turns} dialogue turns\n"
        f"- When the material does not fit, keep the key points and leave the rest out"
    )


def length_cut_feedback( tier: LengthTier, target: int, words: int, turns: int ) -> str:
    """Build the revision request for a script that is over its length."""
    return (
        f"The script is {words:,} spoken words in {turns} dialogue turns, which is too long. "
        f"Cut it to about {target:,} words, never more than {tier.max_words:,}, in at most {tier.max_turns} turns. "
        f"Keep the key points. Drop detail and merge turns; add nothing new."
    )


def length_card_line( tier: LengthTier, words: int, turns: int, audio_seconds: float ) -> str:
    """
    Build the completion card's line: the band beside what was actually made.

    Requires:
        - words and turns were counted from the spoken script
        - audio_seconds is the measured length of the stitched audio

    Ensures:
        - a script under the word floor is marked as under the band
    """
    under = " (under the band)" if words < tier.min_words else ""
    return f"**Length**: {tier.describe()}; script {words:,} words, {turns} turns{under}; measured audio {audio_seconds / 60.0:.1f} min"
