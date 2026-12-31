"""
Where everything in a process explainer's chart stands when nothing moves.

lay_out turns the cells of a scene file into pixels, breaks each label into lines and finds a way for each arrow.
Every box stops short of the edges of its cells, so the lines between the cells are always clear.
An arrow runs along those lines and the middles of the boxes.
"""

import heapq
import itertools

from cosa.agents.process_explainer.style import measure_text, wrap_label
from lupin_mcp.demo_video.demo_script import ScriptError

WIDTH, HEIGHT  = 1920, 1080
CAPTION_HEIGHT = 216                                             # kept clear: compose() draws the captions there
SIDES          = ( ( 1, 0 ), ( -1, 0 ), ( 0, 1 ), ( 0, -1 ) )
ARRIVED        = ( 0, 0 )                                        # the heading of a way that has reached its door
LABEL_MARGIN   = 8                                               # between a label and the top and bottom of its box
LABEL_EDGE     = 16                                              # between the label of an arrow and the edge of the picture
ICON_ROOM      = 1.3                                             # a person's figure and the space after it, for a figure one wide
TURN_COST      = 200                                             # one bend is worth this many pixels of detour
CROSS_COST     = 150                                             # for meeting an arrow with other ends at a point
LAST_TURN_COST = 300                                             # the same for a bend just before the door, which leaves a small head
SHARED_COST    = 4000                                            # for running along an arrow with other ends
SHORT_STEP     = 10                                              # an arrow head does not fit in a last step shorter than this


def lay_out( scenes, style ):
    """
    Place the elements, labels and arrows of every scene.

    Requires:
        - scenes is what load_scenes returned, and style is the style file's data

    Ensures:
        - returns one { "elements": { name: element }, "arrows": [ arrow ] } per scene, for the scene's own shows
        - an element has its `kind`, `box` ( left, top, right, bottom ), the `lines` of its label, the label's own
          `label_box`, `room`, the width and height a label may take, and `origin`; elements are in drawing order
        - `origin` is the middle of the place an element splits from, or None; that is where its source stands in the
          scene, or stood in the scene before when it is no longer on show
        - an arrow has its `data` from the file, the `points` it runs through, and `middle`, its label's middle, or None
        - no arrow runs through a box it does not join, unless that box is a group, and nothing reaches the bottom
          CAPTION_HEIGHT pixels

    Raises:
        - ScriptError listing every label that does not fit its box or is under another box, every character the
          font does not have, and every arrow's label with no clear place
    """
    grid     = _measure_grid( scenes[ "grid" ], style )
    problems = []
    laid     = []
    for number, scene in enumerate( scenes[ "scenes" ] ):
        state    = scene[ "state" ]
        left     = scenes[ "scenes" ][ number - 1 ][ "state" ] if number else state
        elements = {}
        faults   = len( problems )
        for name in dict.fromkeys( scene[ "shows" ] ):
            place  = scenes[ "elements" ][ name ][ state ]
            parent = place.get( "splits_from" )
            source = scenes[ "elements" ].get( parent, {} ).get( state if parent in scene[ "shows" ] else left )
            try:
                elements[ name ] = { **_place_element( place, grid, style ), "origin": source and find_middle( _place_box( source, grid, style ) ) }
            except ScriptError as error:
                problems.append( f"element '{name}' in state '{state}': {error}" )
        # Groups lie at the back, the largest first.
        elements = dict( sorted( elements.items(), key=lambda item: ( item[ 1 ][ "kind" ] != "group", -find_area( item[ 1 ][ "box" ] ) ) ) )
        for ( below, one ), ( above, other ) in itertools.combinations( elements.items(), 2 ):
            if meets( one[ "label_box" ], other[ "box" ] ): problems.append( f"scene '{scene[ 'name' ]}': the label of '{below}' is under '{above}'" )
        arrows = [ arrow for arrow in scenes[ "arrows" ][ state ] if arrow[ "from" ] in elements and arrow[ "to" ] in elements ]
        # A label that does not fit may block every way, so the arrows wait until the labels are right.
        if len( problems ) == faults: arrows = _draw_arrows( arrows, elements, grid, style, f"scene '{scene[ 'name' ]}'", problems )
        laid.append( { "elements": elements, "arrows": arrows } )
    if problems: raise ScriptError( "\n".join( dict.fromkeys( problems ) ) )
    return laid


def _measure_grid( grid, style ):
    """
    Fit the grid's cells in the part of the picture above the captions.

    Ensures:
        - returns { left, top, column, row, columns, rows }, where column and row are a cell's width and height, all
          whole numbers, so two sums for one place agree exactly
        - the grid is in the middle of the space, and its cells are no larger than the style allows
        - the line at the bottom of the space is left for the note
    """
    spacing = style[ "spacing" ]
    frame   = find_frame( grid )
    width   = frame[ "width" ] - 2 * spacing[ "margin" ]
    height  = note_middle( style, frame ) - style[ "note" ][ "size" ] - spacing[ "top" ]
    column  = min( width // grid[ "columns" ], spacing[ "max_column" ] )
    row     = min( height // grid[ "rows" ], spacing[ "max_row" ] )
    return { **grid, "column": column, "row": row, "left": ( frame[ "width" ] - column * grid[ "columns" ] ) // 2,
             "top": spacing[ "top" ] + ( height - row * grid[ "rows" ] ) // 2 }


def find_frame( grid ):
    """
    Say how big the drawing is, and which part of it the video shows.

    Requires:
        - grid is the scene file's grid, with or without a `canvas` of `width` and `height` and optional `captions`

    Ensures:
        - returns { width, height, reserve, captions, view }: the drawing's size, the height kept clear at its bottom, whether
          captions are drawn over the bottom of the picture, and the
          view ( left, top, width, height ) that fills the 1920 by 1080 frame
        - without a canvas the drawing is the frame, with CAPTION_HEIGHT kept clear for the captions
        - with a canvas the whole drawing fits above the captions, or in the whole frame when `captions` is false, and nothing is kept clear inside it
    """
    canvas = grid.get( "canvas" )
    if canvas is None: return { "width": WIDTH, "height": HEIGHT, "reserve": CAPTION_HEIGHT, "captions": True, "view": ( 0, 0, WIDTH, HEIGHT ) }
    room  = HEIGHT - ( CAPTION_HEIGHT if canvas.get( "captions", True ) else 0 )
    scale = min( WIDTH / canvas[ "width" ], room / canvas[ "height" ] )
    view  = ( ( canvas[ "width" ] - WIDTH / scale ) / 2, 0, WIDTH / scale, HEIGHT / scale )
    return { "width": canvas[ "width" ], "height": canvas[ "height" ], "reserve": 0, "captions": canvas.get( "captions", True ), "view": view }


def note_middle( style, frame=None ):
    """Say at what height the note under the chart has its middle."""
    frame = frame or find_frame( {} )
    return frame[ "height" ] - frame[ "reserve" ] - style[ "note" ][ "size" ]


def _place_box( place, grid, style ):
    """Turn an element's cells into its box in pixels, a little smaller than the cells."""
    inset = _read_inset( place[ "kind" ], style )
    left  = grid[ "left" ] + ( place[ "column" ] - 1 ) * grid[ "column" ]
    top   = grid[ "top" ] + ( place[ "row" ] - 1 ) * grid[ "row" ]
    return ( left + inset, top + inset, left + place.get( "width", 1 ) * grid[ "column" ] - inset, top + place.get( "height", 1 ) * grid[ "row" ] - inset )


def _read_inset( kind, style ):
    """Say how far a box stops short of its cells: less for a group, so it frames the others."""
    return style[ "spacing" ][ "group_gap" if kind == "group" else "gap" ] / 2


def _place_element( place, grid, style ):
    """
    Place one element and its label.

    Requires:
        - place is the element's entry for one state in the scene file

    Ensures:
        - returns its kind, box, lines, label_box and room, as lay_out describes them
        - a group's label is in the group's first row of cells, and any other is in the middle of its box
        - a person's label leaves room for the figure, and label_box covers both

    Raises:
        - ScriptError when the label is too wide or too high, or has a character the font does not have
    """
    look   = style[ "kinds" ][ place[ "kind" ] ]
    font   = style[ "font" ]
    box    = _place_box( place, grid, style )
    figure = look.get( "icon", 0 ) * ICON_ROOM
    left, top, right, bottom = box
    if place[ "kind" ] == "group": bottom = min( bottom, top + grid[ "row" ] - style[ "spacing" ][ "group_gap" ] )
    room   = ( right - left - 2 * style[ "spacing" ][ "padding" ], bottom - top - 2 * LABEL_MARGIN )
    lines  = wrap_label( place[ "label" ], look[ "size" ], room[ 0 ] - figure, font[ "file" ] )
    if lines is None: raise ScriptError( f"the label '{place[ 'label' ]}' does not fit its box: a word of it is too wide" )
    height = len( lines ) * look[ "size" ] * font[ "line_height" ]
    if height > room[ 1 ]: raise ScriptError( f"the label '{place[ 'label' ]}' does not fit its box: its {len( lines )} {'line is' if len( lines ) == 1 else 'lines are'} too high" )
    width  = max( measure_text( line, look[ "size" ], font[ "file" ] ) for line in lines ) + figure
    shown  = _place_detail( place, height, room, look, style )
    width  = max( [ width, *shown.get( "widths", [] ) ] )
    height = max( shown.get( "block", height ), look.get( "icon", 0 ) )
    middle = find_middle( ( left, top, right, bottom ) )
    return { "kind": place[ "kind" ], "box": box, "lines": lines, "label_box": surround( middle, width, height ), "room": room, **( { "detail": shown[ "detail" ] } if shown else {} ), **( { "status": place[ "status" ] } if "status" in place else {} ) }


def _place_detail( place, label_height, room, look, style ):
    """
    Place the detail lines under a label.

    Requires:
        - label_height is the height of the label's lines, and room the width and height a label may take

    Ensures:
        - returns {} when the element has no detail
        - otherwise returns `block`, the height of label and detail together, `widths` of the detail lines, and `detail`:
          the `lines`, and the distances `label_dy` and `dy` from the middle of the block to the label's middle and to the detail's

    Raises:
        - ScriptError when a detail line is too wide, or the label and detail together are too high
    """
    if "detail" not in place: return {}
    small  = style[ "detail" ]
    font   = style[ "font" ]
    step   = small[ "size" ] * font[ "line_height" ]
    widths = [ measure_text( line, small[ "size" ], font[ "file" ] ) for line in place[ "detail" ] ]
    for line, width in zip( place[ "detail" ], widths ):
        if width > room[ 0 ]: raise ScriptError( f"the detail line '{line}' of '{place[ 'label' ]}' does not fit its box: it is too wide" )
    detail = len( place[ "detail" ] ) * step
    block  = label_height + small[ "gap" ] + detail
    if block > room[ 1 ]: raise ScriptError( f"the label '{place[ 'label' ]}' and its detail do not fit its box: together they are too high" )
    return { "block": block, "widths": widths, "detail": { "lines": place[ "detail" ], "label_dy": ( label_height - block ) / 2, "dy": ( block - detail ) / 2 } }


def find_middle( box ):
    """Find the middle of a box."""
    return ( box[ 0 ] + box[ 2 ] ) / 2, ( box[ 1 ] + box[ 3 ] ) / 2


def surround( middle, width, height ):
    """Make the box of a size around a point."""
    return ( middle[ 0 ] - width / 2, middle[ 1 ] - height / 2, middle[ 0 ] + width / 2, middle[ 1 ] + height / 2 )


def find_area( box ):
    """Find the area of a box."""
    left, top, right, bottom = box
    return ( right - left ) * ( bottom - top )


def meets( one, other, space=0 ):
    """Say whether two boxes overlap, or come closer than space."""
    return one[ 0 ] < other[ 2 ] + space and other[ 0 ] - space < one[ 2 ] and one[ 1 ] < other[ 3 ] + space and other[ 1 ] - space < one[ 3 ]


def _draw_arrows( arrows, elements, grid, style, where, problems ):
    """
    Find a way and a place for the label of each arrow of a scene.

    Requires:
        - arrows are the file's, all with both ends in elements
        - no label in elements is larger than its box

    Ensures:
        - returns the arrows as lay_out describes them
        - two arrows run together when they leave one element or reach one element; any others do so only where each
          way round is very much longer
        - a label touches no box, arrow or other label, and does not lie across the border of a group
        - adds a message to problems for a label with no clear place, or with a character the font does not have
    """
    gap     = style[ "spacing" ][ "gap" ] / 2
    solid   = [ element[ "box" ] for element in elements.values() if element[ "kind" ] != "group" ]
    labels  = [ element[ "label_box" ] for element in elements.values() if element[ "kind" ] == "group" ]
    middles = [ find_middle( element[ "box" ] ) for element in elements.values() ]
    # The lines an arrow may follow: the edges of the cells, and the middles of the boxes.
    lanes   = [ sorted( { grid[ start ] + number * grid[ size ] for number in range( grid[ count ] + 1 ) } | { middle[ axis ] for middle in middles } )
                for axis, ( start, size, count ) in enumerate( ( ( "left", "column", "columns" ), ( "top", "row", "rows" ) ) ) ]
    is_clear = lambda one, other: not any( meets( _span( one, other ), box, space ) for boxes, space in ( ( solid, gap - 1 ), ( labels, LABEL_MARGIN - 1 ) ) for box in boxes )
    taken, drawn = {}, []
    for arrow in arrows:
        ends   = [ _find_doors( elements[ arrow[ end ] ], style ) for end in ( "from", "to" ) ]
        # Arrows that meet at one end may run together; two that join the same pair, or pass by, may not.
        shared = { step for other, steps in taken.items() if ( other[ 0 ] == arrow[ "from" ] ) == ( other[ 1 ] == arrow[ "to" ] ) for step in steps }
        points = _find_way( *ends, lanes, is_clear, shared )
        taken.setdefault( ( arrow[ "from" ], arrow[ "to" ] ), set() ).update( points, map( frozenset, itertools.pairwise( points ) ) )
        drawn.append( { "data": arrow, "points": _drop_midpoints( points ), "middle": None } )

    frame   = find_frame( grid )
    floor   = note_middle( style, frame ) - style[ "note" ][ "size" ] / 2
    frames  = [ element[ "box" ] for element in elements.values() if element[ "kind" ] == "group" ]
    borders = [ side for left, top, right, bottom in frames for side in ( ( left, top, right, top ), ( left, bottom, right, bottom ), ( left, top, left, bottom ), ( right, top, right, bottom ) ) ]
    blocked = solid + labels + borders + [ _span( *step ) for arrow in drawn for step in itertools.pairwise( arrow[ "points" ] ) ]
    look    = style[ "arrow" ]
    for arrow in drawn:
        if "label" not in arrow[ "data" ]: continue
        try:
            width = measure_text( arrow[ "data" ][ "label" ], look[ "size" ], style[ "font" ][ "file" ] )
        except ScriptError as error:
            problems.append( f"{where}: {error}" )
            continue
        box = _find_label_place( arrow[ "points" ], width, look[ "size" ], ( frame[ "width" ], floor ), blocked )
        if box is None:
            problems.append( f"{where}: there is no clear place for the label '{arrow[ 'data' ][ 'label' ]}' of the arrow '{arrow[ 'data' ][ 'name' ]}'" )
            continue
        arrow[ "middle" ] = find_middle( box )
        blocked.append( box )
    return drawn


def _span( one, other ):
    """Make the box two points are the corners of."""
    return ( min( one[ 0 ], other[ 0 ] ), min( one[ 1 ], other[ 1 ] ), max( one[ 0 ], other[ 0 ] ), max( one[ 1 ], other[ 1 ] ) )


def _find_doors( element, style ):
    """
    List the four ways into an element's box.

    Ensures:
        - returns ( door, lane, side ) for each side: the middle of that side of the box, the point straight out from
          it on the edge of the cells, and the side as a direction that leads out
    """
    left, top, right, bottom = element[ "box" ]
    inset, middle            = _read_inset( element[ "kind" ], style ), find_middle( element[ "box" ] )
    doors = []
    for across, down in SIDES:
        door = ( middle[ 0 ] + across * ( right - left ) / 2, middle[ 1 ] + down * ( bottom - top ) / 2 )
        doors.append( ( door, ( door[ 0 ] + across * inset, door[ 1 ] + down * inset ), ( across, down ) ) )
    return doors


def _find_way( starts, ends, lanes, is_clear, shared ):
    """
    Find the best way from one box to another along the lanes.

    Requires:
        - starts and ends are as _find_doors returns them, and lanes is the x of every upright lane, then the y of
          every level one; the edges of the cells are among them, and no box or label is on those
        - is_clear( one, other ) says whether a step between two points keeps clear of every box and label
        - shared holds the points other arrows run through, and their steps, each a frozenset of its two points

    Ensures:
        - returns every point on the way, from door to door
        - a way is better when it is shorter, has fewer bends and shares fewer points and steps; two equally good ones are
          told apart by their points, so the answer never varies
    """
    places = [ { lane: number for number, lane in enumerate( line ) } for line in lanes ]
    goals  = { lane: ( door, side ) for door, lane, side in ends }
    price  = lambda one, other: ( abs( one[ 0 ] - other[ 0 ] ) + abs( one[ 1 ] - other[ 1 ] )
                                  + CROSS_COST * ( other in shared ) + SHARED_COST * ( frozenset( ( one, other ) ) in shared ) )
    queue  = [ ( price( door, lane ), lane, side, ( door, lane ) ) for door, lane, side in starts ]
    seen   = set()
    heapq.heapify( queue )
    while True:
        cost, point, heading, way = heapq.heappop( queue )
        if heading == ARRIVED: return way
        if ( point, heading ) in seen: continue
        seen.add( ( point, heading ) )
        if point in goals:
            door, side = goals[ point ]
            room       = abs( point[ 0 ] - door[ 0 ] ) + abs( point[ 1 ] - door[ 1 ] )
            bends      = 1 + heading[ 0 ] * side[ 0 ] + heading[ 1 ] * side[ 1 ]   # 0 straight in, 1 round a corner, 2 back on itself
            heapq.heappush( queue, ( cost + price( point, door ) + bends * ( LAST_TURN_COST if room >= SHORT_STEP else SHARED_COST ), door, ARRIVED, ( *way, door ) ) )
        for across, down in SIDES:
            spot = ( places[ 0 ][ point[ 0 ] ] + across, places[ 1 ][ point[ 1 ] ] + down )
            if not ( 0 <= spot[ 0 ] < len( lanes[ 0 ] ) and 0 <= spot[ 1 ] < len( lanes[ 1 ] ) ): continue
            after = ( lanes[ 0 ][ spot[ 0 ] ], lanes[ 1 ][ spot[ 1 ] ] )
            if is_clear( point, after ):
                bends = 1 - heading[ 0 ] * across - heading[ 1 ] * down
                heapq.heappush( queue, ( cost + price( point, after ) + bends * TURN_COST, after, ( across, down ), ( *way, after ) ) )


def _drop_midpoints( points ):
    """Keep the two ends of a way and its corners."""
    corners = [ here for before, here, after in zip( points, points[ 1: ], points[ 2: ] )
                if not ( before[ 0 ] == here[ 0 ] == after[ 0 ] or before[ 1 ] == here[ 1 ] == after[ 1 ] ) ]
    return [ points[ 0 ], *corners, points[ -1 ] ]


def _find_label_place( points, width, size, limits, blocked ):
    """
    Find a clear place for an arrow's label beside one of its stretches.

    Requires:
        - width and size are those of the text, limits is the picture's width and the lowest a label may reach, and
          blocked is every box a label may not touch

    Ensures:
        - returns the label's box, or None when no stretch has room; it keeps LABEL_EDGE from the picture's edge
        - tries the longest stretch first, and its middle before its quarters: above and below a level one, right and
          left of an upright one
    """
    picture, floor = limits
    for one, other in sorted( itertools.pairwise( points ), key=lambda step: -abs( step[ 0 ][ 0 ] - step[ 1 ][ 0 ] ) - abs( step[ 0 ][ 1 ] - step[ 1 ][ 1 ] ) ):
        away = size * 0.8
        for part, side in itertools.product( ( 0.5, 0.25, 0.75 ), ( -1, 1 ) ):
            x, y = ( start + ( end - start ) * part for start, end in zip( one, other, strict=True ) )
            spot = ( x, y + side * away ) if one[ 1 ] == other[ 1 ] else ( x - side * ( away + width / 2 ), y )
            box  = surround( spot, width, size )
            if min( box[ 0 ], box[ 1 ], picture - box[ 2 ] ) >= LABEL_EDGE and box[ 3 ] <= floor and not any( meets( box, other_box, 4 ) for other_box in blocked ): return box
    return None
