"""
Words edited in the preview viewer, turned back into a scene file's lines.

The viewer shows one box per narration line. Redraw sends each scene's boxes in order, one for every line the page was
shown. A box keeps its line's `on` list. A box holding two sentences becomes two lines with that same list, and an
emptied box removes its line. Each sentence is checked by the scene file's own rule for a line, so a refusal can be
shown beside the box it is about.
"""

import copy

from cosa.agents.process_explainer import scenes as scene_rules
from lupin_mcp.demo_video.compose import split_sentences
from lupin_mcp.demo_video.demo_script import ScriptError

EMPTY_SCENE  = ( "A scene needs at least one sentence, so this box cannot be left empty. To remove the whole scene, ask "
                 "Claude to change the scene file." )
NOT_AS_SHOWN = "The words changed since this page was loaded, so nothing was saved. Reload the page and edit again."


class EditsRefused( ValueError ):
    """
    Raised when one or more edited boxes cannot be saved.

    Its refusals attribute lists { scene, box, message } entries. Scene is the scene's name and box is the box's number,
    counted from 1. Both are None for a refusal about the whole file. Message is a plain sentence saying what is wrong.
    """

    def __init__( self, refusals ):
        """Keep the refusals; the message joins them, one per line."""
        super().__init__( "\n".join( refusal[ "message" ] for refusal in refusals ) )
        self.refusals = refusals


def apply_edits( data, edits, repos ):
    """
    Put the words of the viewer's boxes into a copy of a scene file's data.

    Requires:
        - data is a scene file's data, as load_scenes returned it; repos is as check_scenes takes it
        - edits is a list of { name, boxes }: one entry per scene, and boxes is a list of strings, one per line shown

    Ensures:
        - returns a new data, and data is left as it was
        - a box whose words, with their spacing made single, are its line's words keeps that line exactly as it was
        - any other box becomes one line per sentence, as split_sentences finds them, each a copy of the box's line with
          new text, so all of them keep its `on` list; an empty box gives no line
        - the result passes check_scenes

    Raises:
        - ValueError( NOT_AS_SHOWN ) when edits does not name the scenes in their order, with one box for each line
        - EditsRefused naming each box whose sentence breaks a line rule, each box emptied in a scene left with no
          line, and, with box None, each other fault check_scenes finds in the result
    """
    if [ ( edit[ "name" ], len( edit[ "boxes" ] ) ) for edit in edits ] != [ ( scene[ "name" ], len( scene[ "lines" ] ) ) for scene in data[ "scenes" ] ]:
        raise ValueError( NOT_AS_SHOWN )
    result   = copy.deepcopy( data )
    refusals = []
    for scene, edit in zip( result[ "scenes" ], edits ):
        lines = []
        for number, ( line, box ) in enumerate( zip( scene[ "lines" ], edit[ "boxes" ] ), start=1 ):
            if " ".join( box.split() ) == " ".join( line[ "text" ].split() ):
                lines.append( line )
                continue
            sentences = split_sentences( box )
            for count, sentence in enumerate( sentences, start=1 ):
                problems = []
                where    = "This sentence" if len( sentences ) == 1 else f"Sentence {count} in this box"
                scene_rules._check_line( { **line, "text": sentence }, where, scene[ "shows" ], problems )
                refusals += [ { "scene": scene[ "name" ], "box": number, "message": f"{problem}." } for problem in problems ]
                lines.append( { **line, "text": sentence } )
        if not lines:
            refusals += [ { "scene": scene[ "name" ], "box": number, "message": EMPTY_SCENE } for number, box in enumerate( edit[ "boxes" ], start=1 ) if not box.strip() ]
        scene[ "lines" ] = lines
    if refusals: raise EditsRefused( refusals )
    try:
        scene_rules.check_scenes( result, repos )
    except ScriptError as error:
        raise EditsRefused( [ { "scene": None, "box": None, "message": problem } for problem in str( error ).splitlines() ] ) from error
    return result
