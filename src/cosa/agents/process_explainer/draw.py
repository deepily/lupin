"""
Draws one moment of a process explainer's chart as SVG.

It reads no clock and no random number, so one moment always gives the same text.
The layout module says where things stand when a scene has settled. This one says what is on show in between.

In a scene that changes the chart, what is gone fades first. Then what stays moves to its new place, and only there
takes on a new label or kind. What is new arrives last, each element when its line of narration names it.
"""

import functools
import itertools
import json
import re
import math
from xml.sax.saxutils import escape, quoteattr

import cosa.utils.util as cu
from cosa.agents.process_explainer.layout import HEIGHT, ICON_ROOM, WIDTH, CAPTION_HEIGHT, meets, surround, find_area, find_frame, find_middle, lay_out, note_middle
from cosa.agents.process_explainer.style import STYLE_FILE, capital_height, embed_font, measure_text, wrap_label

NOTE = "Durations are not to scale"

CYLINDER_RIM = 0.14                                                     # the height of the ellipse at each end of a database, as part of its box
TAG_PARTS    = ( 0.5, 0.25, 0.75, 0.35, 0.65, 0.15, 0.85 )                            # where along its longest run a tag may sit, in the order tried
CLOUD_SIZE   = ( 100, 60 )                                              # the cloud's outline is drawn in this space and stretched to the box
CLOUD        = "M24,58 C8,58 1,47 5,35 C7,25 16,21 25,23 C27,11 40,3 52,8 C60,2 76,3 81,15 C93,13 99,26 96,37 C99,49 93,58 80,57 Z"


def draw( scenes, times, t, opening=None ):
    """
    Draw the chart at one moment.

    Requires:
        - scenes is what load_scenes returned
        - times has one entry per scene, in order: its `start` and `end` in seconds, and `lines`, the `start` and
          `end` of each of its lines of narration
        - t is a moment in seconds; before the first scene the chart is as it starts, and after the last as it ends
        - opening is None, or the screens before the first scene in order, each { end, heading, lines }

    Ensures:
        - returns an SVG of 1920 by 1080 pixels that holds its own font, with the bottom 216 clear for the captions
        - the moment one scene ends and the next starts belongs to the next one
        - before an opening screen's end the picture is that screen and no chart
        - from the end of a scene's last line, its key point fades in: over the dimmed chart, or on a page of its own
        - a still and a trace show their own elements throughout; a build and a morph start from what was on show
        - an element lights up while a line that names it is spoken, and a trace lights its route one by one
        - each element is a group with its name in `data-element`, each arrow one with its name in `data-arrow`

    Raises:
        - ScriptError as lay_out raises it, for a fault in any scene, whatever the moment
    """
    style   = cu.get_file_as_json( cu.get_project_root() + STYLE_FILE )
    for screen in opening or []:
        if t < screen[ "end" ]: return _draw_screen( scenes, screen, style )
    laid    = _lay_out_once( json.dumps( scenes ), json.dumps( style ) )
    number  = max( ( number for number, time in enumerate( times ) if time[ "start" ] <= t ), default=0 )
    scene   = scenes[ "scenes" ][ number ]
    time    = times[ number ]
    now     = laid[ number ]
    nothing = { "elements": {}, "arrows": [] }
    changes = scene[ "motion" ] in ( "build", "morph" )
    before  = now if not changes else laid[ number - 1 ] if number else nothing
    view    = _find_view( scenes, laid, number, time, t, style )
    steps   = _time_steps( scene, before, now, time, style )
    parts   = _move_elements( before, now, steps, t )
    lit     = _light_up( scene, time, t, { name: arrival[ "line" ] for name, arrival in steps[ "elements" ].items() }, style )

    # Groups lie at the back, the largest first, then the arrows, a lit one on top. What is still arriving passes
    # under what was there before it, so it hides no label.
    groups = sorted( ( part for part in parts if part[ 1 ][ "kind" ] == "group" ), key=lambda part: -find_area( part[ 2 ] ) )
    others = sorted( ( part for part in parts if part[ 1 ][ "kind" ] != "group" ), key=lambda part: part[ 0 ] not in steps[ "elements" ] or part[ 3 ] == 1 )
    fading = _find_fading( scene, lit, style )
    write  = lambda layer: [ _draw_element( part[ 0 ], part[ 1 ], part[ 2 ], part[ 3 ] * ( 1 if part[ 1 ][ "kind" ] == "group" else fading( part[ 0 ] ) ), part[ 4 ], lit[ "elements" ].get( part[ 0 ], 0 ), style )
                             for part in layer if part[ 3 ] > 0 ]
    levels = [ ( arrow, opacity * fading( None, arrow[ "data" ] ), lit[ "arrow" ][ 1 ] if _is_followed( arrow[ "data" ], lit[ "arrow" ][ 0 ] ) else 0,
                 lit[ "travel" ] if _is_followed( arrow[ "data" ], lit[ "arrow" ][ 0 ] ) else None, lit[ "arrow" ][ 0 ] is not None and lit[ "arrow" ][ 0 ] != ( arrow[ "data" ][ "from" ], arrow[ "data" ][ "to" ] ) )
               for arrow, opacity in _move_arrows( before, now, steps, t ) if opacity > 0 ]
    boxes  = [ element[ "box" ] for element in now[ "elements" ].values() if element[ "kind" ] != "group" ]
    arrows = [ _draw_arrow( *level[ :3 ], style, boxes, level[ 3 :] ) for level in sorted( levels, key=lambda level: level[ 2 ] ) ]
    note   = scene[ "motion" ] == "trace" or scene.get( "scale_note", False )
    return "\n".join( [
        *_open_svg( scenes, style, view ),
        *write( groups ),
        *arrows,
        *write( others ),
        *( [ _write( [ NOTE ], ( find_frame( scenes[ "grid" ] )[ "width" ] / 2, note_middle( style, find_frame( scenes[ "grid" ] ) ) ), style[ "note" ], style ) ] if note else [] ),
        *_draw_key_point( scene, time, view, t, style ),
        "</svg>",
    ] )


@functools.lru_cache( maxsize=4 )
def _lay_out_once( scenes, style ):
    """
    Lay a scene file out the first time it is drawn.

    Requires:
        - scenes and style are JSON text
        - no caller changes the answer, because every later call gets the same one
    """
    return lay_out( json.loads( scenes ), json.loads( style ) )


def _progress( t, start, length ):
    """
    Say how far a change is at t, from 0 to 1, with a soft start and end.

    Ensures:
        - a change with no length is over as it starts
    """
    if t < start or length <= 0: return float( t >= start )
    part = min( ( t - start ) / length, 1 )
    return part * part * ( 3 - 2 * part )


def _between( one, other, part ):
    """Find the point or box that lies part of the way from one to another."""
    return tuple( a + ( b - a ) * part for a, b in zip( one, other, strict=True ) )


def _time_steps( scene, before, now, time, style ):
    """
    Say when each step of a scene's change happens.

    Requires:
        - before and now are what lay_out gives for the chart as the scene starts and as it ends

    Ensures:
        - returns { "gone", "moved", "settled": ( start, length ), "elements": { name: arrival } }
        - an arrival has `arrives` and `landed`, each ( start, length ), and `line`, the number of its line, or None;
          an arrow to a new element shows as it has landed, which for one that slides out of another is afterwards
        - what is gone takes at most a quarter of the scene's first line, and the move at most half of it, so there
          is always time left for what is new; a step with nothing to do takes no time
        - a new element arrives in the first line that names it, and the ones one line names share that line in
          order; one that no line names arrives in the first line
    """
    seconds = style[ "seconds" ]
    start   = time[ "start" ]
    first   = time[ "lines" ][ 0 ][ "end" ]
    stays   = [ name for name in now[ "elements" ] if name in before[ "elements" ] ]
    pairs   = _pair_arrows( before, now )
    leaves  = ( len( stays ) < len( before[ "elements" ] ) or any( old not in [ pair[ 0 ] for pair in pairs ] for old in before[ "arrows" ] )
                or not all( _keeps_label( before[ "elements" ][ name ], now[ "elements" ][ name ] ) for name in stays ) )
    moves   = ( any( before[ "elements" ][ name ][ "box" ] != now[ "elements" ][ name ][ "box" ] for name in stays )
                or any( old[ "points" ] != new[ "points" ] for old, new in pairs if old is not None ) )
    fade    = min( seconds[ "fade" ], ( first - start ) / 4 )
    move    = min( seconds[ "move" ], ( first - start ) / 2 ) if moves else 0
    moving  = start + ( fade if leaves else 0 )
    ready   = moving + move

    def arrive( name, start, room, line ):
        """Share the room an element has between its arrival and what waits for that."""
        if now[ "elements" ][ name ][ "origin" ] is None:
            step = ( start, min( seconds[ "fade" ], room ) )
            return { "arrives": step, "landed": step, "line": line }
        length = min( seconds[ "move" ], room * 3 / 4 )
        return { "arrives": ( start, length ), "landed": ( start + length, min( seconds[ "fade" ], room - length ) ), "line": line }

    new, elements = [ name for name in now[ "elements" ] if name not in before[ "elements" ] ], {}
    for number, line in enumerate( scene[ "lines" ] ):
        named = [ name for name in dict.fromkeys( line.get( "on", [] ) ) if name in new and name not in elements ]
        begin = max( time[ "lines" ][ number ][ "start" ], ready )
        for place, name in enumerate( named ):
            turn = ( time[ "lines" ][ number ][ "end" ] - begin ) / len( named )
            elements[ name ] = arrive( name, begin + place * turn, turn, number )
    unnamed = { name: arrive( name, ready, first - ready, None ) for name in new if name not in elements }
    return { "gone": ( start, fade ), "moved": ( moving, move ), "settled": ( ready, fade ), "elements": elements | unnamed }


def _reads_differently( one, other ):
    """Say whether an element's label is drawn in another way in another place."""
    return ( one[ "kind" ], one[ "lines" ] ) != ( other[ "kind" ], other[ "lines" ] )


def _keeps_label( old, new ):
    """Say whether an old label may stay until its box has moved: it must fit there too."""
    left, top, right, bottom = old[ "label_box" ]
    return not _reads_differently( old, new ) or ( right - left <= new[ "room" ][ 0 ] and bottom - top <= new[ "room" ][ 1 ] )


def _find_fading( scene, lit, style ):
    """
    Say how much opacity each element and arrow keeps while a scene dims what its step omits.

    Requires:
        - lit is what _light_up returned for the moment

    Ensures:
        - returns a function of an element's name, or of None and an arrow's data, giving a number from the style's dim opacity to 1
        - a scene without dim true gives 1 to everything
        - a thing the step does not name is dimmed as far as something is lit, so nothing is dimmed as a scene starts or ends
        - the two ends of a lit step and the arrow itself keep their full opacity
    """
    if not scene.get( "dim", False ): return lambda name, data=None: 1
    step, level = lit[ "arrow" ]
    spoken      = max( lit[ "elements" ].values(), default=0 )   # a lit step lights its far end as brightly as its arrow
    floor       = style[ "dim" ][ "opacity" ]
    def fading( name, data=None ):
        own = level if step is not None and ( name in step if data is None else _is_followed( data, step ) ) else 0
        own = max( own, lit[ "elements" ].get( name, 0 ) ) if data is None else own
        return 1 - ( 1 - floor ) * spoken * ( 1 - own )
    return fading


def _is_followed( data, step ):
    """Say whether a trace's step, as ( from, to ), runs along an arrow."""
    ends = ( data[ "from" ], data[ "to" ] )
    return ends == step or ( data.get( "two_way", False ) and ends[ ::-1 ] == step )


def _pair_arrows( before, now ):
    """
    List every arrow of now with the same arrow in before, or with None.

    Ensures:
        - two arrows are the same when the scene file says the same of both
    """
    return [ ( next( ( old for old in before[ "arrows" ] if old[ "data" ] == new[ "data" ] ), None ), new ) for new in now[ "arrows" ] ]


def _move_elements( before, now, steps, t ):
    """
    Say where each element is at t, and how clearly it shows.

    Requires:
        - before and now are as _time_steps takes them, and steps is what it returned

    Ensures:
        - returns ( name, element, box, opacity, shown ), where shown is the opacity of the label within the element;
          what is gone comes first
        - an element whose label or kind changes moves as it was, and turns into what it will be in its new place: the
          old label goes before the new one comes, and in between a new kind is listed over the old one
        - an old label that does not fit the new place goes before the move
    """
    gone    = 1 - _progress( t, *steps[ "gone" ] )
    moved   = _progress( t, *steps[ "moved" ] )
    settled = _progress( t, *steps[ "settled" ] )
    parts   = [ ( name, element, element[ "box" ], gone, 1 ) for name, element in before[ "elements" ].items() if name not in now[ "elements" ] ]
    for name, element in now[ "elements" ].items():
        old = before[ "elements" ].get( name )
        if old is None:
            here  = _progress( t, *steps[ "elements" ][ name ][ "arrives" ] )
            rest  = find_middle( element[ "box" ] )
            shift = [ ( 1 - here ) * ( start - end ) for start, end in zip( element[ "origin" ] or rest, rest, strict=True ) ]
            parts.append( ( name, element, tuple( edge + move for edge, move in zip( element[ "box" ], shift * 2, strict=True ) ), here, 1 ) )
            continue
        box = _between( old[ "box" ], element[ "box" ], moved )
        if _reads_differently( old, element ):
            # Two boxes of one kind look the same, so they change over at once, while neither label shows.
            turned = settled if old[ "kind" ] != element[ "kind" ] else float( settled >= 0.5 )
            parts.append( ( name, old, box, 1 - turned, max( 0, 1 - 2 * settled ) if _keeps_label( old, element ) else gone ) )
            parts.append( ( name, element, box, turned, max( 0, 2 * settled - 1 ) ) )
        else:
            parts.append( ( name, element, box, 1, 1 ) )
    return parts


def _move_arrows( before, now, steps, t ):
    """
    Say where each arrow is at t, and how clearly it shows.

    Requires:
        - as _move_elements

    Ensures:
        - returns ( arrow, opacity ); an arrow in both charts moves with its boxes, one that is gone fades first, and
          one that is new arrives when both its ends have landed
    """
    moved = _progress( t, *steps[ "moved" ] )
    pairs = _pair_arrows( before, now )
    kept  = [ old for old, _ in pairs ]
    moves = [ ( old, 1 - _progress( t, *steps[ "gone" ] ) ) for old in before[ "arrows" ] if old not in kept ]
    for old, new in pairs:
        if old is None:
            ends = [ steps[ "elements" ][ new[ "data" ][ end ] ][ "landed" ] for end in ( "from", "to" ) if new[ "data" ][ end ] in steps[ "elements" ] ]
            moves.append( ( new, min( _progress( t, *step ) for step in ( steps[ "settled" ], *ends ) ) ) )
            continue
        count  = max( len( old[ "points" ] ), len( new[ "points" ] ) )
        # The shorter way gets its first point again until both have as many, so the heads travel together.
        ways   = [ arrow[ "points" ][ :1 ] * ( count - len( arrow[ "points" ] ) ) + arrow[ "points" ] for arrow in ( old, new ) ]
        middle = new[ "middle" ] and _between( old[ "middle" ], new[ "middle" ], moved )
        moves.append( ( { "data": new[ "data" ], "points": [ _between( *pair, moved ) for pair in zip( *ways, strict=True ) ], "middle": middle }, 1 ) )
    return moves


def _light_up( scene, time, t, arriving, style ):
    """
    Say what is lit at t, and how strongly.

    Requires:
        - arriving maps each new element to the number of the line it arrives in

    Ensures:
        - returns { "elements": { name: level }, "arrow": ( ( from, to ), level ), "travel": how far along the arrow its step has gone,
          from 0 to 1, or None when no step is lit or the scene has no dot }, levels from 0 to 1
        - an element is lit while a line that names it is spoken, except the line it arrives in; lines that follow
          each other share one light
        - in a trace, the elements of the route are lit by the route alone, one at a time, with the arrow that leads
          from the last one to this one
        - nothing is lit as a scene starts or ends, so no light jumps from one scene to the next
    """
    def level( start, end ):
        """Go up at the start and down at the end."""
        ramp = min( style[ "seconds" ][ "light" ], ( end - start ) / 2 )
        return min( _progress( t, start, ramp ), 1 - _progress( t, end - ramp, ramp ) )

    route = scene.get( "route", [] )
    spans = time[ "lines" ]
    lit   = {}
    for name in scene[ "shows" ]:
        if name in route: continue
        levels, start = [ 0 ], None
        for number, ( line, span ) in enumerate( zip( scene[ "lines" ], spans, strict=True ) ):
            if name not in line.get( "on", [] ) or arriving.get( name ) == number: start = None
            else:
                start = span[ "start" ] if start is None else start
                levels.append( level( start, span[ "end" ] ) )
        lit[ name ] = max( levels )
    arrow  = ( None, 0 )
    travel = None
    if route:
        starts = _time_route( tuple( route ), tuple( frozenset( line.get( "on", [] ) ) for line in scene[ "lines" ] ), tuple( ( span[ "start" ], span[ "end" ] ) for span in spans ) )
        stops  = ( *starts, spans[ -1 ][ "end" ] )   # where the speech ends; the scene's pause holds the picture
        turns  = [ level( *turn ) for turn in itertools.pairwise( stops ) ]
        here   = max( range( len( route ) ), key=lambda number: turns[ number ] )
        lit[ route[ here ] ] = turns[ here ]
        arrow  = ( ( route[ here - 1 ], route[ here ] ) if here else None, turns[ here ] )
        travel = min( max( ( t - stops[ here ] ) / ( stops[ here + 1 ] - stops[ here ] ), 0 ), 1 ) if here and scene.get( "dot", False ) else None
    return { "elements": lit, "arrow": arrow, "travel": travel }


@functools.lru_cache( maxsize=32 )
def _time_route( route, named, spans ):
    """
    Say when each step of a trace's route lights up.

    Requires:
        - route is a tuple of elements, named holds the set of elements each line names, and spans each line's
          ( start, end )

    Ensures:
        - returns the start of every step, in order; the steps of one line share it equally
        - as many elements as the order allows light up during a line that names them
        - where that leaves a choice, a line that names elements of the route opens on one of them, and then each line
          gets steps in proportion to its length
    """
    total = sum( end - start for start, end in spans ) or 1

    @functools.cache
    def share( line, first ):
        """
        Share the steps from first on over the lines from line on.

        Ensures:
            - returns ( elements named by their line, lines with a wrong start, evenness, steps per line ) for the best
              way to share them, the last but two and the last but one as numbers below zero
        """
        fair    = len( route ) * ( spans[ line ][ 1 ] - spans[ line ][ 0 ] ) / total
        choices = []
        for last in range( first, len( route ) + 1 ) if line + 1 < len( spans ) else [ len( route ) ]:
            matches, starts, evenness, counts = share( line + 1, last ) if line + 1 < len( spans ) else ( 0, 0, 0, () )
            is_off = last > first and route[ first ] not in named[ line ] and not named[ line ].isdisjoint( route )
            choices.append( ( matches + len( named[ line ] & set( route[ first:last ] ) ), starts - is_off, evenness - ( last - first - fair ) ** 2, ( last - first, *counts ) ) )
        return max( choices )

    return [ start + place * ( end - start ) / count for ( start, end ), count in zip( spans, share( 0, 0 )[ 3 ], strict=True ) for place in range( count ) ]


def _number( value ):
    """Write a number with at most two decimals, and no minus before a zero."""
    return f"{round( value, 2 ) + 0:g}"


def _find_view( scenes, laid, number, time, t, style ):
    """
    Find the part of the drawing the picture shows at the moment t.

    Requires:
        - laid holds lay_out's answer for each scene, number is the scene now playing, and time is its start and end

    Ensures:
        - returns ( left, top, width, height ) in the drawing's own units, in the shape of the frame
        - a scene with no view shows the whole drawing, and the first scene shows its own view from the start
        - the picture glides from the scene before's view to this one's in style camera glide seconds, starting with the scene, so one t always gives one view
    """
    aim    = lambda index: _aim_camera( scenes[ "scenes" ][ index ], laid[ index ], find_frame( scenes[ "grid" ] ), style )
    target = aim( number )
    if number == 0: return target
    before = aim( number - 1 )
    done   = ( t - time[ "start" ] ) / style[ "camera" ][ "glide" ]
    if before == target or done >= 1: return target
    ease   = 3 * max( done, 0 ) ** 2 - 2 * max( done, 0 ) ** 3
    return tuple( one + ( two - one ) * ease for one, two in zip( before, target, strict=True ) )


def _aim_camera( scene, laid, frame, style ):
    """
    Say where the camera looks for a scene: the whole drawing, or its view and a margin.

    Ensures:
        - returns ( left, top, width, height ), 16 by 9 like the frame
        - the elements of the view and the margin fit in the frame above the captions, or in all of it when the drawing has none
        - the view lies inside the whole drawing, and is the whole drawing when it would be larger
    """
    if "view" not in scene: return frame[ "view" ]
    boxes  = [ laid[ "elements" ][ name ][ "box" ] for name in scene[ "view" ] ]
    margin = style[ "camera" ][ "margin" ]
    left, top, right, bottom = min( box[ 0 ] for box in boxes ) - margin, min( box[ 1 ] for box in boxes ) - margin, max( box[ 2 ] for box in boxes ) + margin, max( box[ 3 ] for box in boxes ) + margin
    room   = HEIGHT - ( CAPTION_HEIGHT if frame[ "captions" ] else 0 )
    scale  = min( WIDTH / ( right - left ), room / ( bottom - top ) )
    left, top, width, height = ( left + right ) / 2 - WIDTH / scale / 2, ( top + bottom ) / 2 - room / scale / 2, WIDTH / scale, HEIGHT / scale
    whole = frame[ "view" ]
    if width >= whole[ 2 ] or height >= whole[ 3 ]: return whole
    return ( min( max( left, whole[ 0 ] ), whole[ 0 ] + whole[ 2 ] - width ), min( max( top, whole[ 1 ] ), whole[ 1 ] + whole[ 3 ] - height ), width, height )


def _open_svg( scenes, style, view, extra=() ):
    """
    Write the start of the SVG: its size, its font and its background.

    Requires:
        - view is the part of the drawing the picture shows now, as ( left, top, width, height )
        - extra holds further texts the picture draws

    Ensures:
        - the font holds every character the scene file can draw, so every moment of one video carries the same one
        - kerning and ligatures are off, so a line is as wide as measure_text says
    """
    labels = [ place[ "label" ] for states in scenes[ "elements" ].values() for place in states.values() ]
    labels += [ text for states in scenes[ "elements" ].values() for place in states.values() for text in place.get( "detail", [] ) ]
    labels += [ thing[ "status" ] for things in ( *( states.values() for states in scenes[ "elements" ].values() ), *scenes[ "arrows" ].values() ) for thing in things if "status" in thing ]
    labels += [ arrow[ "label" ] for arrows in scenes[ "arrows" ].values() for arrow in arrows if "label" in arrow ]
    font   = style[ "font" ]
    points  = [ scene[ "key_point" ] for scene in scenes[ "scenes" ] if "key_point" in scene ]
    for point in points: measure_text( point, style[ "key_point" ][ "size" ], font[ "file" ] )   # a letter the font lacks stops the first frame
    labels += [ *points, *extra ]
    corner = f' x="{_number( view[ 0 ] )}" y="{_number( view[ 1 ] )}"' if view[ :2 ] != ( 0, 0 ) else ""
    data   = embed_font( "".join( sorted( set( "".join( labels ) + NOTE ) ) ), font[ "file" ] )
    return [
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="{' '.join( map( _number, view ) )}" width="{WIDTH}" height="{HEIGHT}" '
        f'style="font-family:\'{font[ "family" ]}\';font-kerning:none;font-variant-ligatures:none;text-rendering:geometricPrecision">',
        f"<style>@font-face{{font-family:'{font[ 'family' ]}';src:url({data}) format('truetype')}}</style>",
        f'<rect{corner} width="{_number( view[ 2 ] )}" height="{_number( view[ 3 ] )}" fill="{style[ "background" ]}"/>',
    ]


def split_font( svg ):
    """
    Take the embedded font out of a drawing, so that many drawings can share one copy.

    Requires:
        - svg is what draw returned

    Ensures:
        - returns ( font, bare ): the whole style element that holds the font, and the drawing without it
    """
    font = re.search( r"<style>@font-face.*?</style>", svg )[ 0 ]
    return font, svg.replace( font + "\n", "", 1 )


def _fit_text( text, size, width, style ):
    """
    Wrap a text in as few lines as fit a width, at a smaller size when one word is wider.

    Requires:
        - text holds at least one word

    Ensures:
        - returns ( size, lines )

    Raises:
        - ScriptError for a letter the charts' font does not have
    """
    font  = style[ "font" ][ "file" ]
    lines = wrap_label( text, size, width, font )
    if lines is None:
        size  = size * 0.99 * width / max( measure_text( word, size, font ) for word in text.split() )
        lines = wrap_label( text, size, width, font )
    return size, lines


def _draw_screen( scenes, screen, style ):
    """
    Draw an opening screen: a heading and its lines, centred above the captions' space.

    Requires:
        - screen has a heading and lines of text

    Ensures:
        - returns a whole SVG of the frame

    Raises:
        - ScriptError for a letter the charts' font does not have
    """
    look   = style[ "opening" ]
    blocks = [ _fit_text( screen[ "heading" ], look[ "heading_size" ], look[ "width" ], style ) ]
    blocks += [ _fit_text( line, look[ "line_size" ], look[ "width" ], style ) for line in screen[ "lines" ] ]
    tall   = [ len( lines ) * size * style[ "font" ][ "line_height" ] for size, lines in blocks ]
    top    = ( HEIGHT - CAPTION_HEIGHT - sum( tall ) - look[ "gap" ] * ( len( blocks ) - 1 ) ) / 2
    parts  = []
    for ( size, lines ), height in zip( blocks, tall ):
        parts.append( _write( lines, ( WIDTH / 2, top + height / 2 ), { "size": size, "text": look[ "text" ] }, style ) )
        top += height + look[ "gap" ]
    return "\n".join( [ *_open_svg( scenes, style, ( 0, 0, WIDTH, HEIGHT ), [ screen[ "heading" ], *screen[ "lines" ] ] ), *parts, "</svg>" ] )


def _draw_key_point( scene, time, view, t, style ):
    """
    Draw a scene's key point over the picture, once its speech has ended.

    Requires:
        - time is the scene's entry of draw's times, and view is what the picture shows now

    Ensures:
        - returns nothing before the last line ends, or for a scene with no key point
        - the words are centred above the space left for captions, in as few lines as fit; a word too wide for the
          line makes the text smaller
        - the chart shows through dimmed, unless the scene asks for a full page
    """
    end = time[ "lines" ][ -1 ][ "end" ]
    if "key_point" not in scene or t <= end: return []
    look        = style[ "key_point" ]
    size, lines = _fit_text( scene[ "key_point" ], look[ "size" ], look[ "width" ], style )
    cover = 1 if scene.get( "key_point_page", False ) else look[ "dim" ]
    return [ f'<g data-key-point="" opacity="{_number( _progress( t, end, style[ "seconds" ][ "fade" ] ) )}" transform="translate({_number( view[ 0 ] )} {_number( view[ 1 ] )}) scale({_number( view[ 2 ] / WIDTH )})">'
             f'<rect width="{WIDTH}" height="{HEIGHT}" fill="{style[ "background" ]}" opacity="{_number( cover )}"/>'
             f'{_write( lines, ( WIDTH / 2, ( HEIGHT - CAPTION_HEIGHT ) / 2 ), { "size": size, "text": look[ "text" ] }, style )}</g>' ]


def _write( lines, middle, look, style ):
    """Write the lines of a text, centred on a point, in the colour and size of look."""
    size = look[ "size" ]
    step = size * style[ "font" ][ "line_height" ]
    top  = middle[ 1 ] - ( len( lines ) - 1 ) * step / 2 + capital_height( size, style[ "font" ][ "file" ] ) / 2
    return "".join( f'<text x="{_number( middle[ 0 ] )}" y="{_number( top + number * step )}" font-size="{_number( size )}" fill="{look[ "text" ]}" text-anchor="middle">{escape( line )}</text>'
                    for number, line in enumerate( lines ) )


def _draw_element( name, element, box, opacity, shown, lit, style ):
    """
    Draw one element.

    Requires:
        - element is as lay_out describes it, and box is where it is now
        - opacity is the whole element's, shown its label's and lit how brightly it is lit, each from 0 to 1

    Ensures:
        - returns a group with the element's box and label, and over them, when it is lit, the same in the lit colours
    """
    look = style[ "kinds" ][ element[ "kind" ] ]
    if "status" in element: look = { **look, "dash": style[ "status" ][ "dash" ] }
    # A group's label keeps its distance from the top, and any other stays in the middle.
    anchor = lambda edges: ( find_middle( edges )[ 0 ], edges[ 1 ] ) if element[ "kind" ] == "group" else find_middle( edges )
    middle = [ rest + here - there for rest, here, there in zip( find_middle( element[ "label_box" ] ), anchor( box ), anchor( element[ "box" ] ), strict=True ) ]
    body   = _draw_body( element, box, middle, shown, look, style )
    if lit > 0: body += f'<g data-lit="{_number( lit )}" opacity="{_number( lit )}">{_draw_body( element, box, middle, shown, { **look, **style[ "lit" ], **look.get( "lit", {} ) }, style )}</g>'
    if "status" in element: body += _draw_tag( element[ "status" ], ( find_middle( box )[ 0 ], box[ 1 ] ), style )
    return f'<g data-element={quoteattr( name )} opacity="{_number( opacity )}">{body}</g>'


def _draw_body( element, box, middle, shown, look, style ):
    """Draw an element's box and label, with a person's figure, in the colours of look."""
    left, top, right, bottom = box
    dash  = f' stroke-dasharray="{look[ "dash" ]}"' if "dash" in look else ""
    body  = _draw_shape( look.get( "shape", "box" ), box, look, dash )
    # A database's lid takes the top of the box, so its words sit lower, in the barrel.
    if look.get( "shape" ) == "cylinder": middle = ( middle[ 0 ], middle[ 1 ] + min( ( bottom - top ) * CYLINDER_RIM, ( right - left ) / 4 ) )
    label = ""
    icon  = look.get( "icon", 0 )
    if icon:
        x, y   = middle[ 0 ] - ( element[ "label_box" ][ 2 ] - element[ "label_box" ][ 0 ] ) / 2 + icon / 2, middle[ 1 ]
        label  = ( f'<circle cx="{_number( x )}" cy="{_number( y - icon * 0.27 )}" r="{_number( icon * 0.23 )}" fill="{look[ "text" ]}"/>'
                   f'<path d="M{_number( x - icon * 0.42 )},{_number( y + icon * 0.5 )} a{_number( icon * 0.42 )},{_number( icon * 0.44 )} 0 0 1 {_number( icon * 0.84 )},0 z" fill="{look[ "text" ]}"/>' )
        middle = ( middle[ 0 ] + icon * ICON_ROOM / 2, middle[ 1 ] )
    under = element.get( "detail" )
    if under is None:
        label += _write( element[ "lines" ], middle, look, style )
    else:
        label += _write( element[ "lines" ], ( middle[ 0 ], middle[ 1 ] + under[ "label_dy" ] ), look, style )
        label += _write( under[ "lines" ], ( middle[ 0 ], middle[ 1 ] + under[ "dy" ] ), { "size": style[ "detail" ][ "size" ], "text": look[ "text" ] }, style )
    return body + ( f'<g opacity="{_number( shown )}">{label}</g>' if shown > 0 else "" )


def _draw_shape( shape, box, look, dash ):
    """Draw an element's outline in the colours of look: a box, a cylinder or a cloud."""
    left, top, right, bottom = box
    width, height = right - left, bottom - top
    paint = f'fill="{look[ "fill" ]}" stroke="{look[ "stroke" ]}" stroke-width="{_number( look[ "stroke_width" ] )}"{dash}'
    if shape == "box":
        return f'<rect x="{_number( left )}" y="{_number( top )}" width="{_number( width )}" height="{_number( height )}" rx="{_number( look[ "radius" ] )}" {paint}/>'
    if shape == "cylinder":
        rim  = min( height * CYLINDER_RIM, width / 4 )
        ends = f"{_number( width / 2 )},{_number( rim )} 0 0"
        return ( f'<path d="M{_number( left )},{_number( top + rim )} A{ends} 1 {_number( right )},{_number( top + rim )} '
                 f'L{_number( right )},{_number( bottom - rim )} A{ends} 1 {_number( left )},{_number( bottom - rim )} z" {paint}/>'
                 f'<path d="M{_number( left )},{_number( top + rim )} A{ends} 0 {_number( right )},{_number( top + rim )}" fill="none" '
                 f'stroke="{look[ "stroke" ]}" stroke-width="{_number( look[ "stroke_width" ] )}"/>' )
    if shape != "cloud": raise ValueError( f"The style file gives the shape '{shape}', which is not box, cylinder or cloud" )
    return ( f'<path d="{CLOUD}" transform="translate({_number( left )},{_number( top )}) scale({_number( width / CLOUD_SIZE[ 0 ] )},{_number( height / CLOUD_SIZE[ 1 ] )})" '
             f'vector-effect="non-scaling-stroke" {paint}/>' )


def _draw_arrow( arrow, opacity, lit, style, boxes=(), dot=() ):
    """
    Draw one arrow, its head and its label.

    Requires:
        - arrow is as lay_out describes it, and opacity and lit are from 0 to 1
        - boxes are the boxes a status tag must keep clear of, besides the arrow's own label
        - dot is empty, or ( how far along the arrow the lit step has gone, from 0 to 1, and whether it runs against the arrow ), or ( None, False )

    Ensures:
        - returns a group with the arrow, and over it, when it is lit, the same in the lit colours
    """
    look = style[ "arrow" ]
    body = _draw_line( arrow, look, style )
    if lit > 0: body += f'<g data-lit="{_number( lit )}" opacity="{_number( lit )}">{_draw_line( arrow, { **look, **look[ "lit" ] }, style )}</g>'
    if lit > 0 and dot and dot[ 0 ] is not None: body += _draw_dot( arrow[ "points" ], dot[ 0 ], dot[ 1 ], lit, style )
    if "status" in arrow[ "data" ]:
        tag    = style[ "status" ]
        size   = ( measure_text( arrow[ "data" ][ "status" ], tag[ "size" ], style[ "font" ][ "file" ] ) + 2 * tag[ "pad" ], tag[ "height" ] )
        words  = None if arrow[ "middle" ] is None else surround( arrow[ "middle" ], measure_text( arrow[ "data" ][ "label" ], look[ "size" ], style[ "font" ][ "file" ] ), look[ "size" ] )
        body  += _draw_tag( arrow[ "data" ][ "status" ], _find_tag_spot( arrow[ "points" ], size, [ *boxes, *( [] if words is None else [ words ] ) ] ), style )
    return f'<g data-arrow={quoteattr( arrow[ "data" ][ "name" ] )} opacity="{_number( opacity )}">{body}</g>'


def _find_dot( points, progress, backwards ):
    """
    Find where the dot is when it has gone a part of the way along a line.

    Requires:
        - progress is from 0 to 1, and backwards says the dot runs from the last point to the first

    Ensures:
        - returns the point that far along the line's length, so the dot goes at one speed round every corner
    """
    way    = [ here for here, _ in itertools.groupby( points ) ]
    if backwards: way.reverse()
    legs   = [ math.dist( one, other ) for one, other in itertools.pairwise( way ) ]
    gone   = progress * sum( legs )
    for ( one, other ), leg in zip( itertools.pairwise( way ), legs, strict=True ):
        if gone <= leg: return _between( one, other, gone / leg )
        gone -= leg
    return way[ -1 ]


def _draw_dot( points, progress, backwards, lit, style ):
    """Draw the travelling dot on a lit arrow, as bright as the arrow is lit."""
    look  = style[ "dot" ]
    where = _find_dot( points, progress, backwards )
    return ( f'<circle data-dot="{_number( progress )}" cx="{_number( where[ 0 ] )}" cy="{_number( where[ 1 ] )}" r="{_number( look[ "radius" ] )}" '
             f'fill="{look[ "fill" ]}" stroke="{look[ "stroke" ]}" stroke-width="3" opacity="{_number( lit )}"/>' )


def _draw_line( arrow, look, style ):
    """
    Draw an arrow's line with round corners, its label and its head.

    Ensures:
        - the head is on the last point, and a two-way arrow has one on the first point as well
    """
    points = [ here for here, _ in itertools.groupby( arrow[ "points" ] ) ]
    if len( points ) == 1: return ""   # two boxes that change places meet halfway, and their arrow has no length there
    tip                        = points[ -1 ]
    neck, head, last, leng     = _draw_head( tip, points[ -2 ], look )
    two                        = arrow[ "data" ].get( "two_way", False )
    root, tail, first, tailing = _draw_head( points[ 0 ], points[ 1 ], look ) if two else ( points[ 0 ], "", math.inf, 0 )
    path   = [ f"M{_number( root[ 0 ] )},{_number( root[ 1 ] )}" ]
    for before, corner, after in zip( points, points[ 1: ], points[ 2: ] ):
        room = last - leng if after is tip else math.dist( corner, after ) / 2
        bend = min( look[ "radius" ], math.dist( before, corner ) / 2, room, first - tailing if before is points[ 0 ] else math.inf )
        cuts = [ _between( corner, other, bend / math.dist( corner, other ) ) for other in ( before, after ) ]
        path.append( f"L{_number( cuts[ 0 ][ 0 ] )},{_number( cuts[ 0 ][ 1 ] )} Q{_number( corner[ 0 ] )},{_number( corner[ 1 ] )} {_number( cuts[ 1 ][ 0 ] )},{_number( cuts[ 1 ][ 1 ] )}" )
    path.append( f"L{_number( neck[ 0 ] )},{_number( neck[ 1 ] )}" )
    text   = "" if arrow[ "middle" ] is None else _write( [ arrow[ "data" ][ "label" ] ], arrow[ "middle" ], look, style )
    dash   = f' stroke-dasharray="{style[ "status" ][ "dash" ]}"' if "status" in arrow[ "data" ] else ""
    return f'<path d="{" ".join( path )}" fill="none" stroke="{look[ "stroke" ]}" stroke-width="{_number( look[ "stroke_width" ] )}"{dash}/>{head}{tail}{text}'


def _find_tag_spot( points, size, avoid ):
    """
    Find where an arrow's status tag sits, on its longest run and clear of its label.

    Requires:
        - size is the ( width, height ) of the tag, and avoid is the list of boxes it must not touch

    Ensures:
        - returns the middle of the run, or the first of its quarters and tenths where the tag touches no label
        - returns the middle of the run when no place is clear
    """
    runs = list( itertools.pairwise( [ here for here, _ in itertools.groupby( points ) ] ) )
    one, other = max( runs, key=lambda run: math.dist( *run ) )
    spots = [ tuple( start + ( end - start ) * part for start, end in zip( one, other, strict=True ) ) for part in TAG_PARTS ]
    clear = [ spot for spot in spots if not any( meets( surround( spot, *size ), box ) for box in avoid ) ]
    return clear[ 0 ] if clear else spots[ 0 ]


def _draw_tag( status, middle, style ):
    """Draw a small tag, saying what an element or arrow is, on a point."""
    look  = style[ "status" ]
    tag   = look[ "tags" ][ status ]
    width = measure_text( status, look[ "size" ], style[ "font" ][ "file" ] ) + 2 * look[ "pad" ]
    box   = ( middle[ 0 ] - width / 2, middle[ 1 ] - look[ "height" ] / 2, middle[ 0 ] + width / 2, middle[ 1 ] + look[ "height" ] / 2 )
    return ( f'<rect x="{_number( box[ 0 ] )}" y="{_number( box[ 1 ] )}" width="{_number( width )}" height="{_number( look[ "height" ] )}" rx="{_number( look[ "height" ] / 2 )}" '
             f'fill="{tag[ "fill" ]}" stroke="{tag[ "stroke" ]}" stroke-width="2"/>' + _write( [ status ], middle, { "size": look[ "size" ], "text": tag[ "text" ] }, style ) )


def _draw_head( tip, other, look ):
    """
    Draw an arrow head on a tip, for a line that comes in from the point other.

    Ensures:
        - returns the neck, where the line ends, the head as SVG, the length of the last step, and the head's length
    """
    last  = math.dist( other, tip )
    along = [ ( tip[ axis ] - other[ axis ] ) / last for axis in ( 0, 1 ) ]
    head  = min( look[ "head" ], last * 0.75 )
    neck  = ( tip[ 0 ] - along[ 0 ] * head, tip[ 1 ] - along[ 1 ] * head )
    wing  = ( -along[ 1 ] * head * 0.65, along[ 0 ] * head * 0.65 )
    wings = " ".join( f"L{_number( neck[ 0 ] + turn * wing[ 0 ] )},{_number( neck[ 1 ] + turn * wing[ 1 ] )}" for turn in ( 1, -1 ) )
    return neck, f'<path d="M{_number( tip[ 0 ] )},{_number( tip[ 1 ] )} {wings} z" fill="{look[ "stroke" ]}"/>', last, head
