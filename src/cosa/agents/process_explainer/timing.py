"""Turns the lengths of the spoken lines into the times an explainer's chart is drawn to."""

import itertools
import math

from lupin_mcp.demo_video.compose import chain_starts


def times_for( scenes, durations ):
    """
    Say when each scene, and each line of it, starts and ends.

    Requires:
        - scenes is what load_scenes returned
        - durations has the length in seconds of every line's speech, over all scenes in order

    Ensures:
        - returns the `times` that draw takes: one { "start", "end", "lines" } per scene, and in lines one
          { "start", "end" } per line
        - the first line starts at 0, and each later one where compose() starts its speech, with no gap
        - a scene starts with its first line and ends as the next scene starts, and the last ends with the last line
        - the times are those of the chart alone: a title card before it has no entry, and moves nothing here

    Raises:
        - ValueError when there is not one length per line
        - ValueError naming the line, counted from 1 over the whole video, whose length is not a finite number above 0
    """
    counts = [ len( scene[ "lines" ] ) for scene in scenes[ "scenes" ] ]
    if len( durations ) != sum( counts ): raise ValueError( f"The scenes have {sum( counts )} lines, but there are {len( durations )} lengths" )
    for number, seconds in enumerate( durations, start=1 ):
        if not ( math.isfinite( seconds ) and seconds > 0 ): raise ValueError( f"Line {number} must last a finite number of seconds above 0, got {seconds}" )
    starts = chain_starts( durations, 0.0 )
    spans  = iter( [ { "start": start, "end": end } for start, end in itertools.pairwise( [ *starts, starts[ -1 ] + durations[ -1 ] ] ) ] )
    lines  = [ list( itertools.islice( spans, count ) ) for count in counts ]
    return [ { "start": spoken[ 0 ][ "start" ], "end": spoken[ -1 ][ "end" ], "lines": spoken } for spoken in lines ]
