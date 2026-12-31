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


@pytest.mark.parametrize( "text, word", [
    ( "Remove it", "remove" ), ( "to trash", "trash" ), ( "Deactivate", "deactivate" ), ( "#confirm-yes", "confirm" ), ( "Publish now", "publish" ),
    ( "Purchase", "purchase" ), ( "checkout", "checkout" ), ( "Yes", "yes" ), ( "OK", "ok" ), ( "Post it", "post" ), ( "Reply", "reply" ), ( "Buy", "buy" ),
    ( "Accept", "accept" ), ( "Grant", "grant" ), ( "#reset", "reset" ), ( "runBtn", "run" ), ( "#startBtn", "start" ), ( "Kill 3", "kill" ),
    ( "cancel-job", "cancel" ), ( "▶ Play", "play" ), ( "Listen", "listen" ), ( "voice_on", "voice" ), ( "AUDIO", "audio" ), ( "hybrid-tts", "tts" ),
    ( "↻ Reload", "reload" ), ( "#reinit-config-btn", "reinit" ), ( "Restart", "restart" ), ( "Resume", "resume" ), ( "Archive", "archive" ),
    ( "Reject", "reject" ), ( "Stop", "stop" ), ( "Clear all", "clear" ), ( "TTSButton", "tts" ),
] )
def test_the_wider_word_list_is_refused( text, word ):
    assert demo_script.denied_word( text ) == word


@pytest.mark.parametrize( "text", [ "Display", "token", "trunk", "getting restarted", "skills", "postpone", "preset", "invoices" ] )
def test_a_short_word_inside_a_harmless_one_is_not_refused( text ):
    assert demo_script.denied_word( text ) is None


@pytest.mark.parametrize( "url", [ "/app/../api/queue", "/app/%2e%2e/api/x", "/app\\..\\api\\x", "/./api/x?y=1", "/api", "/api#x", "/a\tpi/x", "/ap\ni/x", "/app/%2E%2E%2Fapi/x" ] )
def test_a_goto_whose_path_resolves_into_the_api_is_refused( url ):
    assert "reaches the API" in demo_script.step_denial( { "name": "n", "action": "goto", "url": url } )


@pytest.mark.parametrize( "url", [ "/apiary", "/app/docs?path=/api/x", "/" ] )
def test_a_goto_that_only_mentions_the_api_is_allowed( url ):
    assert demo_script.step_denial( { "name": "n", "action": "goto", "url": url } ) is None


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


@pytest.mark.parametrize( "word", demo_script.DENIED_WORDS + demo_script.DENIED_WHOLE )
def test_a_seeded_account_is_refused_only_the_words_that_may_cost_money( word ):
    assert demo_script.denied_word( word ) == word
    assert demo_script.denied_word( word, seeded=True ) == ( word if word in demo_script.ALWAYS_DENIED else None )


def test_every_word_that_may_cost_money_is_on_the_full_list():
    assert set( demo_script.ALWAYS_DENIED ) <= set( demo_script.DENIED_WORDS + demo_script.DENIED_WHOLE )


def test_a_seeded_script_still_may_not_open_the_api():
    script = { "steps": [ { "name": "a", "action": "goto", "url": "/api/x" }, { "name": "b", "action": "click", "selector": "#delete" } ] }
    assert [ name for name, _ in demo_script.denied_steps( script, seeded=True ) ] == [ "a" ]
    assert [ name for name, _ in demo_script.denied_steps( script ) ] == [ "a", "b" ]
