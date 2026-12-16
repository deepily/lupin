"""
One ask, as the guard and the judge see it: built from an ask tool's arguments.

Design: src/rnd/v0.2.4/2026.11.28-frozen-answer-sheet-design.md
"""

YES_NO          = "yes_no"
MULTIPLE_CHOICE = "multiple_choice"
OPEN_ENDED      = "open_ended"


def _question( text, header="", options=(), multi=False ):
    """Return one question in the shape every ask type is reduced to."""
    return { "question": text, "header": header, "multi_select": multi,
             "options": [ { "label": label, "description": description } for label, description in options ] }


def build_ask( tool, arguments ):
    """
    Reduce one ask tool call to the fields a match is made on.

    Requires:
        - tool is ask_yes_no, converse, ask_multiple_choice or ask_open_ended_batch
        - arguments maps the tool's parameter names to the values of this call

    Ensures:
        - returns { answer_type, title, abstract, human_only, questions }
        - a yes/no question offers yes and no; an open-ended one offers nothing
        - a batch question also carries default, its default_value or ""

    Raises:
        - KeyError or TypeError for a question list of the wrong shape
        - ValueError for an unknown tool
    """
    shared = { "title": arguments.get( "title" ) or "", "abstract": arguments.get( "abstract" ) or "",
               "human_only": bool( arguments.get( "human_only", False ) ) }
    yes_no = ( ( "yes", "" ), ( "no", "" ) )
    if tool == "ask_yes_no":
        return { **shared, "answer_type": YES_NO, "questions": [ _question( arguments[ "question" ], options=yes_no ) ] }
    if tool == "converse":
        if arguments.get( "response_type" ) == YES_NO:
            return { **shared, "answer_type": YES_NO, "questions": [ _question( arguments[ "message" ], options=yes_no ) ] }
        return { **shared, "answer_type": OPEN_ENDED, "questions": [ _question( arguments[ "message" ] ) ] }
    if tool == "ask_multiple_choice":
        questions = [ _question( item[ "question" ], item[ "header" ],
                                 [ ( option[ "label" ], option.get( "description" ) or "" ) for option in item[ "options" ] ],
                                 bool( item.get( "multiSelect", item.get( "multi_select", False ) ) ) )
                      for item in arguments[ "questions" ] ]
        if not questions: raise ValueError( "an ask with no questions" )
        return { **shared, "answer_type": MULTIPLE_CHOICE, "questions": questions }
    if tool == "ask_open_ended_batch":
        questions = [ { **_question( item[ "question" ], item[ "header" ] ), "default": str( item.get( "default_value" ) or "" ) }
                      for item in arguments[ "questions" ] ]
        if not questions: raise ValueError( "an ask with no questions" )
        return { **shared, "answer_type": OPEN_ENDED, "questions": questions }
    raise ValueError( f"unknown ask tool {tool!r}" )


def one_question( ask, index ):
    """Return the ask narrowed to one of its questions, keeping the title and abstract."""
    return { **ask, "questions": [ ask[ "questions" ][ index ] ] }
