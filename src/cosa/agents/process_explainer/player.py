"""One scene of an explainer as drawings and captions, for the page to play without a video."""

import math

from cosa.agents.process_explainer.draw import draw, split_font
from cosa.agents.process_explainer.layout import HEIGHT, WIDTH
from cosa.agents.process_explainer.video import place_words, plan_words
from cosa.agents.process_explainer.voices import count_pacing_samples
from lupin_mcp.demo_video.compose import FRAME_RATE, SAMPLE_RATE, caption_text


def show_scene( scenes, name, config_mgr=None ):
    """
    Give what the page needs to play one scene, timed as a silent preview times it.

    Requires:
        - scenes is a scene file that passed scenes.check_scenes, and name is one of its scenes'

    Ensures:
        - returns { fps, width, height, start, end, font, frames, captions }, times in seconds from the scene's start
        - frames holds { at, svg } for each frame of the preview's video in this scene that differs from the one before,
          the first at 0; each svg is drawn without the font, which `font` holds once as a style element
        - captions holds { start, end, text, speaker } for each of the scene's sentences, text as the video's captions show it
        - buys no speech and writes nothing

    Raises:
        - ScriptError for a chart that cannot be drawn
        - MissingConfigKeyError or ValueError as plan_words raises them
    """
    words  = plan_words( scenes )
    spoken = [ count_pacing_samples( text, speaker, config_mgr ) / SAMPLE_RATE for text, speaker in zip( words[ "sentences" ], words[ "speakers" ], strict=True ) ]
    screens, times, _ = place_words( scenes, words, spoken )
    number = [ scene[ "name" ] for scene in scenes[ "scenes" ] ].index( name )
    scene, time = scenes[ "scenes" ][ number ], times[ number ]
    first  = words[ "said" ] + sum( len( before[ "lines" ] ) for before in scenes[ "scenes" ][ :number ] )
    begin, stop = ( math.ceil( round( time[ edge ] * FRAME_RATE, 6 ) ) for edge in ( "start", "end" ) )
    frames, font, shown = [], None, None
    for frame in range( begin, stop ):
        font, bare = split_font( draw( scenes, times, frame / FRAME_RATE, screens ) )
        if bare == shown: continue
        frames.append( { "at": round( ( frame - begin ) / FRAME_RATE, 3 ), "svg": bare } )
        shown = bare
    captions = [ { "start": round( line[ "start" ] - time[ "start" ], 3 ), "end": round( line[ "end" ] - time[ "start" ], 3 ), "text": caption_text( said[ "text" ] ), "speaker": speaker }
                 for line, said, speaker in zip( time[ "lines" ], scene[ "lines" ], words[ "speakers" ][ first: ] ) ]
    return { "fps": FRAME_RATE, "width": WIDTH, "height": HEIGHT, "start": 0, "end": round( time[ "end" ] - time[ "start" ], 3 ), "font": font, "frames": frames, "captions": captions }
