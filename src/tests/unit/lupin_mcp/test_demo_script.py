"""The demo script: its shape checks and its action deny-list."""

import json

import pytest

from lupin_mcp.demo_video import demo_script


def script( *steps, **extra ):
    """Build a valid script around the given steps."""
    return { "title": "A demo", "steps": list( steps ), **extra }


GOTO  = { "name": "open", "action": "goto", "url": "/app/notifications" }
CLICK = { "name": "toggle", "action": "click", "selector": "#panel-toggle" }
FILL  = { "name": "type", "action": "fill", "selector": "#q", "value": "" }
WAIT  = { "name": "wait", "action": "wait_for", "selector": "#panel" }


def test_a_hand_written_three_step_script_is_accepted():
    data = script( GOTO, WAIT, CLICK, venue="8000" )
    assert demo_script.validate_script( data ) is data
    assert demo_script.denied_steps( data ) == []


def test_load_script_reads_a_file( tmp_path ):
    path = tmp_path / "s.json"
    path.write_text( json.dumps( script( GOTO ) ), encoding="utf-8" )
    assert demo_script.load_script( path )[ "steps" ] == [ GOTO ]


@pytest.mark.parametrize( "content", [ None, "{not json" ] )
def test_load_script_names_an_unreadable_file( tmp_path, content ):
    path = tmp_path / "s.json"
    if content is not None: path.write_text( content, encoding="utf-8" )
    with pytest.raises( demo_script.ScriptError, match="cannot read the script" ):
        demo_script.load_script( path )


def test_every_problem_is_listed_at_once():
    data = { "title": " ", "venue": "9000", "steps": [
        "oops",
        { "name": "", "action": "click", "selector": "#a" },
        { "name": "a", "action": "dance" },
        { "name": "a", "action": "goto", "url": "//evil.example/x", "color": "red" },
        { "name": "b", "action": "fill", "selector": "#q", "value": 5 },
        { "name": "c", "action": "goto", "url": 7 },
    ] }
    with pytest.raises( demo_script.ScriptError ) as caught:
        demo_script.validate_script( data )
    lines = str( caught.value ).splitlines()
    assert lines == [
        "title must be a non-empty string",
        "venue must be one of 7999, 8000",
        "step 1 must be an object",
        "step 2 needs a non-empty name",
        "step 3 action must be one of goto, click, fill, wait_for",
        "step 4 repeats the name 'a'",
        "step 4 has fields a goto does not use: color",
        "step 4 url must be a path on the venue, starting with one slash",
        "step 5 value must be a string",
        "step 6 url must be a non-empty string",
    ]


def test_a_repeated_name_is_named():
    with pytest.raises( demo_script.ScriptError, match="step 2 repeats the name 'open'" ):
        demo_script.validate_script( script( GOTO, dict( GOTO ) ) )


@pytest.mark.parametrize( "data, message", [
    ( [], "must be a JSON object" ),
    ( { "title": "t" }, "steps must be a non-empty list" ),
    ( { "title": "t", "steps": [] }, "steps must be a non-empty list" ),
] )
def test_a_script_of_the_wrong_shape_is_refused( data, message ):
    with pytest.raises( demo_script.ScriptError, match=message ):
        demo_script.validate_script( data )


@pytest.mark.parametrize( "selector", [ "#approve", "button.DELETE", "[type=submit]", "#send-btn", ".payment", "#Speak" ] )
def test_a_click_or_fill_on_a_denied_control_is_refused( selector ):
    for action, extra in ( ( "click", {} ), ( "fill", { "value": "x" } ) ):
        step = { "name": "n", "action": action, "selector": selector, **extra }
        assert demo_script.step_denial( step ).startswith( f"{action} {selector} names a control that may " )


@pytest.mark.parametrize( "word", demo_script.DENIED_WORDS )
def test_each_denied_word_is_named_in_its_refusal( word ):
    step = { "name": "n", "action": "click", "selector": f"#x-{word.upper()}-y" }
    assert demo_script.step_denial( step ).endswith( f"may {word}" )


def test_a_goto_into_the_api_is_refused_and_a_page_is_not():
    assert "reaches the API" in demo_script.step_denial( { "name": "n", "action": "goto", "url": "/api/queue" } )
    assert demo_script.step_denial( GOTO ) is None


def test_a_wait_for_is_never_refused_and_an_ordinary_click_is_not():
    assert demo_script.step_denial( { "name": "n", "action": "wait_for", "selector": "#approve" } ) is None
    assert demo_script.step_denial( CLICK ) is None


def test_denied_steps_lists_each_in_order():
    bad1  = { "name": "ok to go", "action": "click", "selector": "#approve-all" }
    bad2  = { "name": "gone", "action": "goto", "url": "/api/x" }
    found = demo_script.denied_steps( script( GOTO, bad1, CLICK, bad2 ) )
    assert [ name for name, _ in found ] == [ "ok to go", "gone" ]


def test_denied_word_ignores_missing_text():
    assert demo_script.denied_word( None, "", "calm" ) is None
    assert demo_script.denied_word( None, "Please Pay" ) == "pay"
