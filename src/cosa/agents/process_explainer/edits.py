"""
Words edited in the preview viewer, turned back into a scene file's lines.

The viewer shows one box per narration line. Redraw sends each scene's boxes in order, one for every line the page was
shown. A box keeps its line's `on` list. A box holding two sentences becomes two lines with that same list, and an
emptied box removes its line. Submit may also add, remove and move boxes, and then says which line each came from. Each sentence is checked by the scene file's own rule for a line, so a refusal can be
shown beside the box it is about.

Submit sends more: the scenes in a new order, the ones dropped, and each scene's pause and key point. Words a person
typed there are marked with that person's name.
"""

import copy
import re

from cosa.agents.process_explainer import scenes as scene_rules
from cosa.agents.process_explainer.voices import voice_name
from lupin_mcp.demo_video.compose import split_sentences
from lupin_mcp.demo_video.demo_script import ScriptError

EMPTY_SCENE  = ( "A scene needs at least one sentence, so this box cannot be left empty. To remove the whole scene, ask "
                 "Claude to change the scene file." )
EMPTY_SUBMIT = "A scene needs at least one sentence, so this box cannot be left empty. To remove the whole scene, drop it from its tab."
NOT_AS_SHOWN = "The words changed since this page was loaded, so nothing was saved. Reload the page and edit again."


class EditsRefused( ValueError ):
    """
    Raised when one or more edited boxes cannot be saved.

    Its refusals attribute lists { scene, box, message } entries. Scene is the scene's name and box is the box's number,
    counted from 1. Box is None for a refusal about a whole scene, and both for one about the whole file. Message is a plain sentence saying what is wrong.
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
          line, and, with box None, each other fault check_scenes finds in the result, with its scene when it has one
    """
    if [ ( edit[ "name" ], len( edit[ "boxes" ] ) ) for edit in edits ] != [ ( scene[ "name" ], len( scene[ "lines" ] ) ) for scene in data[ "scenes" ] ]:
        raise ValueError( NOT_AS_SHOWN )
    result   = copy.deepcopy( data )
    refusals = []
    for scene, edit in zip( result[ "scenes" ], edits ):
        _put_boxes( scene, list( zip( scene[ "lines" ], edit[ "boxes" ] ) ), None, EMPTY_SCENE, refusals )
    return _check_result( result, refusals, repos )


def apply_submission( data, shown, dropped, person, repos, narrator, title_card=None ):
    """
    Put one submit of the viewer into a copy of a scene file's data.

    Requires:
        - data is a scene file's data, as load_scenes returned it; repos is as check_scenes takes it
        - shown is a list of { name, boxes, pause, key_point, key_point_page } in the new order; pause is a number or None,
          and key_point is "" for none
        - an entry may hold speakers, one name per box, or None; narrator speaks a line that names nobody
        - an entry may hold sources, one per box, or None: the number of the line shown that the box came from, counted
          from 1, or None for a new sentence. With sources the boxes may be added, left out and reordered
        - dropped lists the names of the scenes to remove
        - person names the signed-in user who typed the words
        - title_card is None to keep the file's, or { heading, lines, topic } as the opening tab holds them, topic "" for none

    Ensures:
        - a given title card replaces the file's, blank lines and a blank topic left out
        - returns a new data, and data is left as it was
        - the scenes are the ones shown, in that order, and each scene's lines are in the order of its boxes
        - a line no source names is removed; a box keeps its source's `on` list, and a new box has none
        - an emptied box removes its source's line, and an emptied new box adds nothing
        - boxes become lines as apply_edits makes them, and each sentence that differs from its box's line gains written_by
        - a pause of None and a key_point of "" are left out; a changed key point gains key_point_by
        - a line gains a speaker only when its box's name is not who speaks it now, and a split box keeps it; that marks nobody
        - key_point_page is written only when it differs from what the scene said
        - a build or a morph that no longer fits the scene before it is switched to the other
        - the result passes check_scenes

    Raises:
        - ValueError( NOT_AS_SHOWN ) when shown and dropped together do not name every scene once; when a scene without
          sources has not one box for each line; when sources or speakers are not one for each box; or when a source
          is used twice or names no line
        - EditsRefused as apply_edits raises it; a fault of one scene names that scene, with box None
    """
    held  = { scene[ "name" ]: scene for scene in data[ "scenes" ] }
    names = [ edit[ "name" ] for edit in shown ]
    def fits( edit ):
        count, boxes = len( held[ edit[ "name" ] ][ "lines" ] ), len( edit[ "boxes" ] )
        if edit.get( "speakers" ) is not None and len( edit[ "speakers" ] ) != boxes: return False
        if edit.get( "sources" ) is None: return boxes == count
        used = [ source for source in edit[ "sources" ] if source is not None ]
        return len( edit[ "sources" ] ) == boxes and len( set( used ) ) == len( used ) and all( 1 <= source <= count for source in used )

    if sorted( names + list( dropped ) ) != sorted( held ) or not all( map( fits, shown ) ):
        raise ValueError( NOT_AS_SHOWN )
    result             = copy.deepcopy( data )
    result[ "scenes" ] = [ copy.deepcopy( held[ name ] ) for name in names ]
    refusals           = []
    for scene, edit in zip( result[ "scenes" ], shown ):
        lines = _lines_of_boxes( scene[ "lines" ], edit.get( "sources" ) )
        _put_speakers( lines, edit.get( "speakers" ), narrator )
        _put_boxes( scene, list( zip( lines, edit[ "boxes" ] ) ), person, EMPTY_SUBMIT, refusals )
        _put_settings( scene, edit, person )
    _fit_motions( result[ "scenes" ] )
    if title_card is not None:
        card = { "heading": title_card[ "heading" ].strip(), "lines": [ line.strip() for line in title_card[ "lines" ] if line.strip() ] }
        if title_card[ "topic" ].strip(): card[ "topic" ] = title_card[ "topic" ].strip()
        result[ "title_card" ] = card
    return _check_result( result, refusals, repos )


def apply_pauses( data, pauses, repos ):
    """
    Put changed pauses into a copy of a scene file's data, and nothing else.

    Requires:
        - data is a scene file's data, as load_scenes returned it; repos is as check_scenes takes it
        - pauses maps a scene's name to its new pause in seconds, or None for the default

    Ensures:
        - returns a new data, and data is left as it was; a pause of None is left out of the file

    Raises:
        - ValueError( NOT_AS_SHOWN ) for a name that is no scene
        - EditsRefused naming each scene whose pause check_scenes refuses
    """
    if set( pauses ) - { scene[ "name" ] for scene in data[ "scenes" ] }: raise ValueError( NOT_AS_SHOWN )
    result = copy.deepcopy( data )
    for scene in result[ "scenes" ]:
        if scene[ "name" ] not in pauses: continue
        if pauses[ scene[ "name" ] ] is None: scene.pop( "pause", None )
        else: scene[ "pause" ] = pauses[ scene[ "name" ] ]
    return _check_result( result, [], repos )


def list_typed( before, after, person ):
    """
    List what a submit typed: each sentence and key point newly under the person's name.

    Requires:
        - before is the scene file's data, and after is what apply_submission returned for it

    Ensures:
        - returns ( text, person ) pairs in file order
        - a text that already stood under that name in before is left out, so a name written into the file by hand is not listed
    """
    def under_name( data ):
        for scene in data[ "scenes" ]:
            if scene.get( "key_point_by" ) == person: yield scene[ "key_point" ]
            yield from ( line[ "text" ] for line in scene[ "lines" ] if line.get( "written_by" ) == person )

    held = set( under_name( before ) )
    return [ ( text, person ) for text in under_name( after ) if text not in held ]


def _lines_of_boxes( lines, sources ):
    """
    Give the line each box of a scene tab came from.

    Requires:
        - lines is the scene's list of lines
        - sources is None, or one line number from 1 or None per box, none used twice

    Ensures:
        - returns the lines themselves when sources is None
        - otherwise one dict per box, in box order: its source line, or an empty dict for a new sentence
    """
    if sources is None: return lines
    return [ {} if source is None else lines[ source - 1 ] for source in sources ]


def _put_boxes( scene, boxes, person, empty, refusals ):
    """
    Replace a scene's lines with the sentences of its boxes.

    Requires:
        - boxes is a list of ( line, text ): the line the box came from, an empty dict for a new one, and the box's words
        - person is who typed them, or None to mark nobody
        - empty is the message for a scene left with no line

    Ensures:
        - the scene's lines are replaced, and each broken rule is added to refusals as { scene, box, message }
        - a sentence that is its box's line, with its spacing made single, keeps that line exactly as it was
        - a changed sentence drops its line's written_by, and gains person's when there is one
        - a scene left with no line gets the empty message beside each emptied box, or once with box None when it has no box
    """
    lines = []
    for number, ( line, box ) in enumerate( boxes, start=1 ):
        before = " ".join( line[ "text" ].split() ) if "text" in line else None
        if " ".join( box.split() ) == before:
            lines.append( line )
            continue
        sentences = split_sentences( box )
        for count, sentence in enumerate( sentences, start=1 ):
            if " ".join( sentence.split() ) == before:
                lines.append( line )
                continue
            changed  = { key: value for key, value in line.items() if key != "written_by" }
            changed[ "text" ] = sentence
            if person is not None: changed[ "written_by" ] = person
            problems = []
            where    = "This sentence" if len( sentences ) == 1 else f"Sentence {count} in this box"
            scene_rules._check_line( changed, where, scene[ "shows" ], problems )
            refusals += [ { "scene": scene[ "name" ], "box": number, "message": f"{problem}." } for problem in problems ]
            lines.append( changed )
    if not lines:
        refusals += [ { "scene": scene[ "name" ], "box": number, "message": empty } for number, ( _, box ) in enumerate( boxes, start=1 ) if not box.strip() ]
        if not boxes: refusals.append( { "scene": scene[ "name" ], "box": None, "message": empty } )
    scene[ "lines" ] = lines


def _put_speakers( lines, speakers, narrator ):
    """
    Put the speaker switches of a scene tab into its lines, before the words go in.

    Requires:
        - lines is what _lines_of_boxes returned
        - speakers is None, or one name per line; narrator speaks a line that names nobody

    Ensures:
        - a line gains the name only when it is not the voice that speaks it now
    """
    for line, chosen in zip( lines, speakers or [] ):
        if chosen != voice_name( line.get( "speaker", narrator ) ): line[ "speaker" ] = chosen


def _put_settings( scene, edit, person ):
    """
    Put a scene tab's pause and key point into the scene.

    Requires:
        - edit is one entry of apply_submission's shown, and person is who sent it

    Ensures:
        - a setting the tab leaves as it was keeps its mark, and one left out is removed
    """
    if edit[ "pause" ] is None:
        scene.pop( "pause", None )
    elif edit[ "pause" ] != scene.get( "pause" ):
        scene[ "pause" ] = edit[ "pause" ]
    key_point = edit[ "key_point" ].strip()
    if not key_point:
        scene.pop( "key_point", None )
        scene.pop( "key_point_by", None )
    elif key_point != scene.get( "key_point", "" ).strip():
        scene[ "key_point" ]    = key_point
        scene[ "key_point_by" ] = person
    if edit[ "key_point_page" ] != scene.get( "key_point_page", False ): scene[ "key_point_page" ] = edit[ "key_point_page" ]


def _fit_motions( scenes ):
    """
    Switch each build and morph to the one that fits the scene before it.

    Requires:
        - scenes is a scene file's list of scenes, in the order they will play

    Ensures:
        - a build or a morph in the state of the scene before it is a build, and in the other state a morph
        - a first scene that was a morph is a build
        - a trace and a still are left as they are
    """
    before = None
    for scene in scenes:
        if scene[ "motion" ] in ( "build", "morph" ): scene[ "motion" ] = "build" if before in ( None, scene[ "state" ] ) else "morph"
        before = scene[ "state" ]


def _check_result( result, refusals, repos ):
    """
    Give back an edited file when its boxes and the whole of it pass.

    Requires:
        - refusals holds what _put_boxes found

    Ensures:
        - returns result

    Raises:
        - EditsRefused with refusals, or else with each fault check_scenes finds; a fault that starts with a scene's
          name carries that name
    """
    if refusals: raise EditsRefused( refusals )
    try:
        scene_rules.check_scenes( result, repos )
    except ScriptError as error:
        found = [ ( re.match( r"scene '([\w -]+)'", problem ), problem ) for problem in str( error ).splitlines() ]
        raise EditsRefused( [ { "scene": named[ 1 ] if named else None, "box": None, "message": problem } for named, problem in found ] ) from error
    return result
