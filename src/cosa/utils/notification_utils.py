#!/usr/bin/env python3
"""
Notification Utility Functions.

Shared formatting utilities for notification messages across COSA agents
and the MCP server. Handles TTS message formatting, API format conversion,
and qualifier extraction/formatting for yes/no responses.
"""

import json
import re


# ── Known Project Registry ───────────────────────────────────────────────────

KNOWN_PROJECTS = {
    "/cosa"                  : "cosa",
    "/planning-is-prompting" : "plan",
    "/lupin"                 : "lupin",
    "/lupin-mobile"          : "lupin-mobile",
    "/lupin-workbench"       : "lupin-workbench",
    "/lupin-plugin-firefox"  : "lupin-plugin-firefox",
    "/scratchpad"            : "scratchpad",
}


def is_known_project( project: str ) -> bool:
    """
    Check whether a project name is in the known project registry.

    Requires:
        - project is a string

    Ensures:
        - Returns True if project is a recognized project name
        - Returns False otherwise (including empty string)

    Args:
        project: Project name to check (e.g., "lupin", "cosa", "plan")

    Returns:
        bool: True if known, False otherwise
    """
    return project in KNOWN_PROJECTS.values()


def normalize_abstract( abstract ) -> str:
    """
    Convert literal \\n to actual newlines in abstract text.

    Requires:
        - abstract is None or a string

    Ensures:
        - Returns None if input is None
        - Returns string with literal \\\\n converted to newlines

    Args:
        abstract: Abstract text from MCP tool call (may contain escaped newlines)

    Returns:
        str or None: Normalized abstract text
    """
    if abstract is None:
        return None
    return abstract.replace( '\\n', '\n' )


def format_questions_for_tts( questions: list ) -> str:
    """
    Format questions for TTS playback.

    Returns only the question text. Options are displayed in the UI
    and are not included in the spoken TTS message.

    Requires:
        - questions is a list of question dicts
        - Each dict should have 'question' key
        - Optional 'multiSelect' key (camelCase, from Claude Code format)

    Ensures:
        - Returns TTS-friendly string with question text only
        - Multi-question: "Question N of X: ..."
        - Single question: Just the question text
        - Adds multi-select hint when multiSelect is True

    Args:
        questions: List of question objects (Claude Code format)

    Returns:
        str: TTS-friendly message (question text only, no options)
    """
    total = len( questions )
    parts = []

    for i, q in enumerate( questions, 1 ):
        question_text = q.get( "question", "Please select an option" )
        multi_select = q.get( "multiSelect", False )

        # Build question intro (question text ONLY)
        if total > 1:
            part = f"Question {i} of {total}: {question_text}"
        else:
            part = question_text

        # Add multi-select hint if needed
        if multi_select:
            part += " You can select multiple options."

        # NOTE: Options are displayed in UI, not spoken in TTS
        parts.append( part )

    return " ".join( parts )


def convert_questions_for_api( questions: list ) -> dict:
    """
    Convert Claude Code's camelCase multiSelect to the API's snake_case multi_select.

    The frontend renders checkboxes when multi_select is true and radio buttons
    when it is false.

    Requires:
        - questions is a list of question dicts

    Ensures:
        - Returns dict with 'questions' array
        - multiSelect converted to multi_select
        - Other fields preserved (question, header, options)

    Args:
        questions: List of question dicts in Claude Code format

    Returns:
        dict: API-compatible response_options structure
    """
    converted = []
    for q in questions:
        converted_q = {
            "question"     : q.get( 'question', '' ),
            "header"       : q.get( 'header', 'Selection' ),
            "multi_select" : q.get( 'multiSelect', False ),
            "options"      : q.get( 'options', [] )
        }
        converted.append( converted_q )
    return { "questions": converted }


def format_open_ended_batch_for_tts( questions: list ) -> str:
    """
    Format open-ended batch questions for TTS playback.

    A single question is spoken directly. Several questions get only a count
    preamble, because the UI batch form already shows them and reading them
    aloud is too verbose for voice.

    Requires:
        - questions is a non-empty list of question dicts
        - Each dict should have 'question' key

    Ensures:
        - Single question: just the question text (no preamble)
        - Multiple questions: count-only preamble ("I have N questions for you.")
        - An empty list returns an empty string

    Args:
        questions: List of question objects with 'question' and 'header' keys

    Returns:
        str: TTS-friendly message
    """
    total = len( questions )
    if total == 0:
        return ""
    if total == 1:
        return questions[ 0 ].get( "question", "Please provide a value" )
    return f"I have {total} questions for you."


def convert_open_ended_batch_for_api( questions: list ) -> dict:
    """
    Convert open-ended batch questions to API response_options format.

    Marks each question with input_type: "text" so the frontend knows
    to render text inputs instead of radio/checkbox options.

    Requires:
        - questions is a list of question dicts

    Ensures:
        - Returns dict with 'questions' array
        - Each question has input_type: "text"
        - Preserves question and header fields

    Args:
        questions: List of question dicts with 'question' and 'header' keys

    Returns:
        dict: API-compatible response_options structure
    """
    converted = []
    for q in questions:
        converted_q = {
            "question"   : q.get( "question", "" ),
            "header"     : q.get( "header", f"Question {len( converted ) + 1}" ),
            "input_type" : "text"
        }
        if "default_value" in q:
            converted_q[ "default_value" ] = q[ "default_value" ]
        converted.append( converted_q )
    return { "questions": converted }


STANCE_PATTERN = re.compile( r'^(yes|no|neither)\s*(?:\[comment:\s*(?:(.*)\]|([^\]]*)))?$', re.IGNORECASE | re.DOTALL )


def extract_qualifier_comment( response_value ):
    """
    Extract the stance and the qualifier comment from a yes/no/neither response value.

    This is the one parser every stance reader goes through. A string it does not
    recognise has no stance: it is never read as the stance its first letters spell.

    Requires:
        - response_value is a string or None

    Ensures:
        - Returns ( answer, qualifier ) tuple
        - answer is "yes", "no" or "neither" (lowercase), or None when the value is empty
          or not one of the recognised shapes
        - qualifier is the comment text, or None when there is no comment or it is blank
        - A comment may span lines, and an unterminated comment ("yes [comment: text")
          still gives its stance and the text after the marker
        - Text after a closing bracket, trailing punctuation and "yes, but later" are
          not recognised, so they give ( None, None )

    Examples:
        "yes [comment: fix the tests]"         -> ( "yes", "fix the tests" )
        "no [comment: not ready]"              -> ( "no", "not ready" )
        "neither [comment: re-frame please]"   -> ( "neither", "re-frame please" )
        "yes [comment: a\\nb]"                  -> ( "yes", "a\\nb" )
        "yes [comment: unterminated"           -> ( "yes", "unterminated" )
        "yes"                                  -> ( "yes", None )
        "Maybe later"                          -> ( None, None )
    """
    if not response_value:
        return ( None, None )

    match = STANCE_PATTERN.match( response_value.strip() )
    if match is None:
        return ( None, None )

    qualifier = ( match.group( 2 ) or match.group( 3 ) or "" ).strip()
    return ( match.group( 1 ).lower(), qualifier if qualifier else None )


def _decode_json_text( value ):
    """
    Decode a string as JSON, passing any other value through.

    Requires:
        - value is any value

    Ensures:
        - Returns the decoded JSON for a non-blank string that is JSON
        - Returns None for a blank string or text that is not JSON
        - Returns any non-string value unchanged
    """
    if not isinstance( value, str ):
        return value
    try:
        return json.loads( value ) if value.strip() else None
    except json.JSONDecodeError:
        return None


INPUT_ROUTES = ( "click", "typed", "comment", "voice" )

DISMISSED_SOURCE = "dismissed"   # the stored source of a card closed with the ✕: no answer and no default


def is_dismissed( stored_response_value ):
    """
    Say whether a stored response_value records a dismissal rather than an answer.

    Requires:
        - stored_response_value is any stored value, or None

    Ensures:
        - returns True only for a dict whose "source" is DISMISSED_SOURCE
    """
    return isinstance( stored_response_value, dict ) and stored_response_value.get( "source" ) == DISMISSED_SOURCE


def normalize_input_route( raw ):
    """
    Check the route a card reports for how an answer was given.

    Requires:
        - raw is any value taken from a request body

    Ensures:
        - returns a route string when raw is one of INPUT_ROUTES
        - returns { header: route } when raw is a non-empty dict whose every key is a string and every value is a route
        - returns None for anything else, so a malformed route is dropped and never stored

    Raises:
        - nothing
    """
    if isinstance( raw, str ): return raw if raw in INPUT_ROUTES else None
    if isinstance( raw, dict ) and raw and all( isinstance( k, str ) and v in INPUT_ROUTES for k, v in raw.items() ): return dict( raw )
    return None


def parse_field_selections( response_value ):
    """
    Read a multiple-choice or batch answer as one record per field.

    Each field is a question header. A single pick, a write-in and free text arrive as a
    string. A multi-select arrives as a list, and an empty list is a legal answer.

    Requires:
        - response_value is a JSON string, a dict or None

    Ensures:
        - Returns None when the value is not an answers map: empty, not JSON, a JSON value
          that is not an object, an object without "answers", or an answers value that is
          not an object. An empty answers map returns {}.
        - An object with no "answers" and a string "value" is read once more as the JSON
          that string holds, the form the router stores under "value"
        - Otherwise returns { header: { "mode", "selected", "text" } } in the order given
        - mode is "multi" for a list and "single" for a string; any other JSON value is
          kept as its text under "single"
        - selected is the list of picks, stripped. A single pick or write-in is a
          one-item list, and a blank string is an empty list.
        - text is the string as submitted, or None for a list
        - A string that is a recognised yes, no or neither stance also carries "stance"
          and "qualifier" from extract_qualifier_comment; any other string has neither key

    Raises:
        - nothing

    Examples:
        '{"answers": {"DB": "PostgreSQL"}}'      -> { "DB": { "mode": "single", "selected": [ "PostgreSQL" ], "text": "PostgreSQL" } }
        '{"answers": {"Tags": []}}'              -> { "Tags": { "mode": "multi", "selected": [], "text": None } }
    """
    response_value = _decode_json_text( response_value )
    if isinstance( response_value, dict ) and "answers" not in response_value and isinstance( response_value.get( "value" ), str ):
        response_value = _decode_json_text( response_value[ "value" ] )
    if not isinstance( response_value, dict ):
        return None

    answers = response_value.get( "answers" )
    if not isinstance( answers, dict ):
        return None

    fields = {}
    for header, value in answers.items():
        if isinstance( value, list ):
            fields[ header ] = {
                "mode"     : "multi",
                "selected" : [ v.strip() if isinstance( v, str ) else v for v in value ],
                "text"     : None
            }
            continue

        text   = value if isinstance( value, str ) else str( value )
        record = {
            "mode"     : "single",
            "selected" : [ text.strip() ] if text.strip() else [],
            "text"     : text
        }
        stance, qualifier = extract_qualifier_comment( text )
        if stance is not None:
            record[ "stance" ]    = stance
            record[ "qualifier" ] = qualifier
        fields[ header ] = record

    return fields


def format_qualified_response( answer, qualifier ):
    """
    Format a yes/no/neither answer and its qualifier into an enriched string for Claude.

    Requires:
        - answer is "yes", "no", or "neither"
        - qualifier is a non-empty string

    Ensures:
        - Returns a multi-line string with explicit instructions for Claude
        - "neither" answers get re-framed copy signaling the question needs revision
    """
    if answer == "neither":
        return (
            f"{answer}\n\n"
            f"IMPORTANT — The user signaled the question itself needs re-framing and attached a comment:\n"
            f'"{qualifier}"\n\n'
            "You MUST treat this as a direct instruction to re-frame the question, not as a soft yes or no. "
            "Read the comment, then ask a clearer follow-up that addresses what they actually want to decide."
        )

    return (
        f"{answer}\n\n"
        f"IMPORTANT — The user attached a comment to their {answer} response:\n"
        f'"{qualifier}"\n\n'
        "You MUST act on this comment. It is a direct instruction or question from the user. "
        "Do NOT ignore it. If it is a question, answer it. If it is an instruction, carry it out."
    )


def sender_session_suffix( sender_id ):
    """
    Name the session part of a sender id.

    Example: 'claude.code@lupin.deepily.ai#<hash>' gives '<hash>'.

    Requires:
        - sender_id is a string or None

    Ensures:
        - returns the stripped text after the first '#'
        - returns None when the id is empty, has no '#', or has nothing after it
    """
    if not sender_id or "#" not in sender_id: return None
    return sender_id.split( "#", 1 )[ 1 ].strip() or None


def quick_smoke_test():
    """Quick smoke test for notification_utils module."""
    import cosa.utils.util as cu

    cu.print_banner( "Notification Utils Smoke Test", prepend_nl=True )

    try:
        # Test 1: Single question, single select
        print( "Testing format_questions_for_tts (single question, single select)..." )
        questions = [ {
            "question"    : "Which database?",
            "multiSelect" : False,
            "options"     : [ { "label": "PostgreSQL" }, { "label": "MySQL" } ]
        } ]
        tts = format_questions_for_tts( questions )
        assert tts == "Which database?"
        assert "Option" not in tts  # Options NOT in TTS
        print( f"✓ Result: '{tts}'" )

        # Test 2: Single question, multi-select
        print( "Testing format_questions_for_tts (single question, multi-select)..." )
        questions = [ {
            "question"    : "Which features?",
            "multiSelect" : True,
            "options"     : [ { "label": "Auth" }, { "label": "Cache" } ]
        } ]
        tts = format_questions_for_tts( questions )
        assert "Which features?" in tts
        assert "You can select multiple options" in tts
        print( f"✓ Result: '{tts}'" )

        # Test 3: Multiple questions
        print( "Testing format_questions_for_tts (multiple questions)..." )
        questions = [
            { "question": "First?", "multiSelect": False },
            { "question": "Second?", "multiSelect": True }
        ]
        tts = format_questions_for_tts( questions )
        assert "Question 1 of 2" in tts
        assert "Question 2 of 2" in tts
        assert "You can select multiple options" in tts
        print( f"✓ Result: '{tts}'" )

        # Test 4: convert_questions_for_api
        print( "Testing convert_questions_for_api..." )
        questions = [ {
            "question"    : "Which auth?",
            "header"      : "Auth",
            "multiSelect" : True,
            "options"     : [ { "label": "OAuth" }, { "label": "JWT" } ]
        } ]
        converted = convert_questions_for_api( questions )
        assert "questions" in converted
        assert converted[ "questions" ][ 0 ][ "multi_select" ] is True
        assert "multiSelect" not in converted[ "questions" ][ 0 ]
        print( "✓ multiSelect -> multi_select conversion correct" )

        # Test 5: format_open_ended_batch_for_tts (single question)
        print( "Testing format_open_ended_batch_for_tts (single question)..." )
        questions = [ { "question": "What topic?", "header": "Topic" } ]
        tts = format_open_ended_batch_for_tts( questions )
        assert tts == "What topic?"
        assert "I have" not in tts
        print( f"✓ Result: '{tts}'" )

        # Test 6: format_open_ended_batch_for_tts (multiple questions — count-only preamble)
        print( "Testing format_open_ended_batch_for_tts (multiple questions)..." )
        questions = [
            { "question": "What topic?", "header": "Topic" },
            { "question": "What budget?", "header": "Budget" },
            { "question": "Who is the audience?", "header": "Audience" }
        ]
        tts = format_open_ended_batch_for_tts( questions )
        assert tts == "I have 3 questions for you."
        assert "Question 1 of 3" not in tts  # Individual questions NOT spoken
        print( f"✓ Result: '{tts}'" )

        # Test 7: convert_open_ended_batch_for_api
        print( "Testing convert_open_ended_batch_for_api..." )
        questions = [
            { "question": "What topic?", "header": "Topic" },
            { "question": "What budget?", "header": "Budget" }
        ]
        converted = convert_open_ended_batch_for_api( questions )
        assert "questions" in converted
        assert len( converted[ "questions" ] ) == 2
        assert converted[ "questions" ][ 0 ][ "input_type" ] == "text"
        assert converted[ "questions" ][ 0 ][ "header" ] == "Topic"
        assert converted[ "questions" ][ 1 ][ "header" ] == "Budget"
        print( "✓ Batch questions converted with input_type='text'" )

        # Test 8: convert_open_ended_batch_for_api with default_value
        print( "Testing convert_open_ended_batch_for_api (with default_value)..." )
        questions = [
            { "question": "What budget?", "header": "Budget", "default_value": "no limit" },
            { "question": "What audience?", "header": "Audience" }
        ]
        converted = convert_open_ended_batch_for_api( questions )
        assert converted[ "questions" ][ 0 ][ "default_value" ] == "no limit"
        assert "default_value" not in converted[ "questions" ][ 1 ]
        print( "✓ default_value passed through when present, omitted when absent" )

        # Test 9: extract_qualifier_comment
        print( "Testing extract_qualifier_comment..." )
        answer, qualifier = extract_qualifier_comment( "yes [comment: fix the tests]" )
        assert answer == "yes"
        assert qualifier == "fix the tests"
        answer, qualifier = extract_qualifier_comment( "no" )
        assert answer == "no"
        assert qualifier is None
        answer, qualifier = extract_qualifier_comment( None )
        assert answer is None
        assert qualifier is None
        # Neither parse cases
        answer, qualifier = extract_qualifier_comment( "neither" )
        assert answer == "neither"
        assert qualifier is None
        answer, qualifier = extract_qualifier_comment( "neither [comment: re-frame please]" )
        assert answer == "neither"
        assert qualifier == "re-frame please"
        answer, qualifier = extract_qualifier_comment( "NEITHER" )
        assert answer == "neither"
        assert qualifier is None
        print( "✓ extract_qualifier_comment works correctly" )

        # Test 10: format_qualified_response
        print( "Testing format_qualified_response..." )
        result = format_qualified_response( "yes", "fix the import" )
        assert result.startswith( "yes\n" )
        assert "MUST act" in result
        assert "fix the import" in result
        assert "Do NOT ignore" in result
        # Neither format case — uses re-framed copy
        result = format_qualified_response( "neither", "the question is malformed" )
        assert result.startswith( "neither\n" )
        assert "re-framing" in result
        assert "the question is malformed" in result
        assert "soft yes or no" in result
        print( "✓ format_qualified_response works correctly" )

        # Test 11: is_known_project (known projects)
        print( "Testing is_known_project (known)..." )
        assert is_known_project( "lupin" ) is True
        assert is_known_project( "cosa" ) is True
        assert is_known_project( "plan" ) is True
        assert is_known_project( "lupin-mobile" ) is True
        assert is_known_project( "lupin-plugin-firefox" ) is True
        print( "✓ Known projects return True" )

        # Test 12: is_known_project (unknown projects)
        print( "Testing is_known_project (unknown)..." )
        assert is_known_project( "newrepo" ) is False
        assert is_known_project( "unknown" ) is False
        assert is_known_project( "" ) is False
        print( "✓ Unknown projects return False" )

        # Test 13: KNOWN_PROJECTS dict structure
        print( "Testing KNOWN_PROJECTS structure..." )
        assert "/lupin" in KNOWN_PROJECTS
        assert KNOWN_PROJECTS[ "/lupin" ] == "lupin"
        assert KNOWN_PROJECTS[ "/cosa" ] == "cosa"
        assert KNOWN_PROJECTS[ "/planning-is-prompting" ] == "plan"
        assert KNOWN_PROJECTS[ "/lupin-mobile" ] == "lupin-mobile"
        assert KNOWN_PROJECTS[ "/lupin-plugin-firefox" ] == "lupin-plugin-firefox"
        assert KNOWN_PROJECTS[ "/scratchpad" ] == "scratchpad"
        print( "✓ KNOWN_PROJECTS has correct mappings" )

        print( "\n✓ Notification utils smoke test completed successfully" )

    except Exception as e:
        print( f"\n✗ Smoke test failed: {e}" )
        import traceback
        traceback.print_exc()


if __name__ == "__main__":
    quick_smoke_test()
