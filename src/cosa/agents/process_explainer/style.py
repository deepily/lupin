"""
The text of a process explainer's charts: its font, and how wide a label is in it.

The style file, src/conf/process-explainer-style.json, names the font file and sets every colour, size and
length of time. The server image has no font of ours, so each chart carries the letters it uses.
"""

import base64
import functools
import io

from fontTools import subset
from fontTools.ttLib import TTFont

import cosa.utils.util as cu
from lupin_mcp.demo_video.demo_script import ScriptError

STYLE_FILE = "/src/conf/process-explainer-style.json"


@functools.lru_cache( maxsize=4 )
def _read_font( font_file ):
    """
    Read what measuring needs from a font file.

    Requires:
        - font_file is a .ttf or .otf file, as a path that starts at the project root

    Ensures:
        - returns ( advances, capital ): how far each character code moves the pen, and the height of a capital
          letter, both for text one pixel high
    """
    with TTFont( cu.get_project_root() + font_file ) as font:
        units   = font[ "head" ].unitsPerEm
        metrics = font[ "hmtx" ].metrics
        return { code: metrics[ glyph ][ 0 ] / units for code, glyph in font.getBestCmap().items() }, font[ "OS/2" ].sCapHeight / units


def capital_height( size, font_file ):
    """Say how tall a capital letter is, in pixels, so a label can be centred on it."""
    return _read_font( font_file )[ 1 ] * size


def measure_text( text, size, font_file ):
    """
    Measure how wide a line of text is drawn.

    Requires:
        - size is the text's size in pixels, and font_file is as _read_font takes it

    Ensures:
        - returns the sum of the letters' widths in pixels, which is what Chromium draws when kerning and
          ligatures are off

    Raises:
        - ScriptError naming the characters the font does not have; a browser would draw them in another font
    """
    advances = _read_font( font_file )[ 0 ]
    missing  = sorted( { letter for letter in text if ord( letter ) not in advances } )
    if missing: raise ScriptError( f"'{text}' has {', '.join( map( repr, missing ) )}, which the charts' font does not have" )
    return sum( advances[ ord( letter ) ] for letter in text ) * size


def wrap_label( text, size, width, font_file ):
    """
    Break a label into the fewest lines that fit a width.

    Requires:
        - text holds at least one word, and size and font_file are as measure_text takes them

    Ensures:
        - breaks only at spaces, and makes the longest line as short as that number of lines allows
        - returns the lines, or None when a single word is wider than width

    Raises:
        - ScriptError as measure_text does
    """
    words  = text.split()
    spans  = { ( first, last ): measure_text( " ".join( words[ first:last ] ), size, font_file )
               for first in range( len( words ) ) for last in range( first + 1, len( words ) + 1 ) }

    def fill( limit ):
        """Put as many words on each line as limit allows."""
        lines, first = [], 0
        for last in range( 1, len( words ) + 1 ):
            if spans[ first, last ] > limit:
                lines.append( " ".join( words[ first:last - 1 ] ) )
                first = last - 1
        return [ *lines, " ".join( words[ first: ] ) ]

    widest_word = max( spans[ number, number + 1 ] for number in range( len( words ) ) )
    if widest_word > width: return None
    count = len( fill( width ) )
    return next( lines for limit in sorted( spans.values() ) if limit >= widest_word and len( lines := fill( limit ) ) == count )


@functools.lru_cache( maxsize=4 )
def embed_font( characters, font_file ):
    """
    Cut the font down to some characters, as a data address an SVG can hold.

    Requires:
        - characters is a string, every one of them in the font, and font_file is as _read_font takes it

    Ensures:
        - returns the same address for the same characters: the font's own date is kept
        - leaves out the font's layout tables, so it cannot kern or join letters
    """
    options = subset.Options( hinting=False, drop_tables=[ "GSUB", "GPOS", "GDEF" ] )
    cutter  = subset.Subsetter( options )
    cutter.populate( text=characters )
    with TTFont( cu.get_project_root() + font_file, recalcTimestamp=False ) as font:
        cutter.subset( font )
        packed = io.BytesIO()
        font.save( packed )
    return "data:font/ttf;base64," + base64.b64encode( packed.getvalue() ).decode( "ascii" )
