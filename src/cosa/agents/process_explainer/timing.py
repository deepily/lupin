"""Turns the lengths of the spoken lines into the times an explainer's chart is drawn to."""

import itertools
import math

from lupin_mcp.demo_video.compose import chain_starts


def times_for( scenes, durations, silences=None, start=0.0 ):
    """
    Say when each scene, and each line of it, starts and ends.

    Requires:
        - scenes is what load_scenes returned
        - durations has the length in seconds of every line's speech, over all scenes in order
        - silences is None, or the seconds of silence after each line, as voices.silences_of gives them

    Ensures:
        - returns the `times` that draw takes: one { "start", "end", "lines" } per scene, and in lines one
          { "start", "end" } per line
        - the first line starts at start, the seconds an opening takes before it, and each later one where compose() starts its speech: after the one before it and its silence
        - a line ends with its speech; a scene starts with its first line and ends as the next scene starts, and the last ends when the last line's silence
          has passed
        - the times are those of the chart alone: a title card before it has no entry, and moves nothing here

    Raises:
        - ValueError when there is not one length per line
        - ValueError naming the line, counted from 1 over the whole video, whose length is not a finite number above 0
    """
    counts = [ len( scene[ "lines" ] ) for scene in scenes[ "scenes" ] ]
    if len( durations ) != sum( counts ): raise ValueError( f"The scenes have {sum( counts )} lines, but there are {len( durations )} lengths" )
    for number, seconds in enumerate( durations, start=1 ):
        if not ( math.isfinite( seconds ) and seconds > 0 ): raise ValueError( f"Line {number} must last a finite number of seconds above 0, got {seconds}" )
    quiet  = [ 0.0 ] * len( durations ) if silences is None else list( silences )
    starts = chain_starts( [ seconds + silence for seconds, silence in zip( durations, quiet, strict=True ) ], start )
    bounds = [ *starts, starts[ -1 ] + durations[ -1 ] + quiet[ -1 ] ]
    spans  = iter( [ { "start": start, "end": after - silence } for ( start, after ), silence in zip( itertools.pairwise( bounds ), quiet, strict=True ) ] )
    lines  = [ list( itertools.islice( spans, count ) ) for count in counts ]
    firsts = list( itertools.accumulate( counts, initial=0 ) )
    return [ { "start": bounds[ first ], "end": bounds[ after ], "lines": spoken } for ( first, after ), spoken in zip( itertools.pairwise( firsts ), lines ) ]
