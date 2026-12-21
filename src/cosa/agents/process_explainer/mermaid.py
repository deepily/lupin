"""
Writes a process explainer's charts as Mermaid flowcharts, for whoever reads text.

The text says what is on the chart and what it is joined to. Mermaid decides itself where things stand, so the
place each element has in the drawn chart is given in a comment.
"""

import re

CODED_RE = re.compile( r"[^\w ,.?!'()-]|_|^-|^[0-9](?=[0-9]*[.)])" )   # what is written as a character code; a first "1." or "-" would start a list
INDENT   = "    "


def write_mermaid( scenes ):
    """
    Write what each scene shows when it ends as a Mermaid flowchart.

    Requires:
        - scenes is what load_scenes returned

    Ensures:
        - returns one text per scene, in order; the same scenes always give the same texts
        - a comment above each element and arrow gives its name; an element's also gives its kind, its place in the
          grid and its size in cells
        - an element has the same short id in every scene
        - a group is a box around the elements that lie wholly inside it; one with nothing inside is drawn as they are
        - an arrow is listed when both its ends are on show, as in the drawn chart
    """
    ids   = { name: f"e{number}" for number, name in enumerate( scenes[ "elements" ], start=1 ) }
    texts = []
    for scene in scenes[ "scenes" ]:
        places  = { name: scenes[ "elements" ][ name ][ scene[ "state" ] ] for name in dict.fromkeys( scene[ "shows" ] ) }
        parents = _find_parents( places )
        arrows  = [ arrow for arrow in scenes[ "arrows" ][ scene[ "state" ] ] if arrow[ "from" ] in places and arrow[ "to" ] in places ]
        lines   = [ "flowchart LR", f"{INDENT}%% scene {_escape( scene[ 'name' ] )}", *_write_elements( None, places, parents, ids, INDENT ) ]
        for arrow in arrows:
            label  = f'|"{_escape( arrow[ "label" ] )}"|' if "label" in arrow else ""
            lines += [ f"{INDENT}%% arrow {_escape( arrow[ 'name' ] )}{' (' + arrow[ 'status' ] + ')' if 'status' in arrow else ''}", f"{INDENT}{ids[ arrow[ 'from' ] ]} {'<-->' if arrow.get( 'two_way', False ) else '-->'}{label} {ids[ arrow[ 'to' ] ]}" ]
        texts.append( "\n".join( lines ) + "\n" )
    return texts


def _escape( text ):
    """
    Make a name or label safe between Mermaid's quote marks.

    Ensures:
        - every mark that could end the label, start a tag or style it is written as a character code
        - spaces and line breaks become single spaces
    """
    return CODED_RE.sub( lambda found: f"#{ord( found[ 0 ] )};", " ".join( text.split() ) )


def _find_parents( places ):
    """
    Say which group each element lies in.

    Requires:
        - places maps each element on show to its place in the scene's state

    Ensures:
        - returns { element: group or None }: the smallest group that holds all of the element's cells
        - of two groups on the same cells, the first is the outer one, so no group is inside itself
    """
    cells  = { name: { ( column, row ) for column in range( place[ "column" ], place[ "column" ] + place.get( "width", 1 ) )
                                       for row in range( place[ "row" ], place[ "row" ] + place.get( "height", 1 ) ) } for name, place in places.items() }
    groups = sorted( ( name for name in places if places[ name ][ "kind" ] == "group" ), key=lambda name: -len( cells[ name ] ) )
    outer  = { name: groups[ :groups.index( name ) ] if name in groups else groups for name in places }
    return { name: next( ( group for group in reversed( outer[ name ] ) if cells[ name ] <= cells[ group ] ), None ) for name in places }


def _write_elements( parent, places, parents, ids, margin ):
    """
    Write the elements that lie directly in one group, each with what lies in it.

    Requires:
        - parent is a group's name, or None for what is in no group
        - parents is what _find_parents returned, and margin the spaces before each line
    """
    lines = []
    for name, place in places.items():
        if parents[ name ] != parent: continue
        box = f'{ids[ name ]}["{"<br/>".join( _escape( text ) for text in [ place[ "label" ], *place.get( "detail", [] ) ] )}"]'
        lines.append( f"{margin}%% {ids[ name ]} = {_escape( name )} ({place[ 'kind' ]}, column {place[ 'column' ]}, row {place[ 'row' ]}, {place.get( 'width', 1 )} x {place.get( 'height', 1 )}{', ' + place[ 'status' ] if 'status' in place else ''})" )
        if name in parents.values(): lines += [ f"{margin}subgraph {box}", *_write_elements( name, places, parents, ids, margin + INDENT ), f"{margin}end" ]
        else: lines.append( margin + box )
    return lines
