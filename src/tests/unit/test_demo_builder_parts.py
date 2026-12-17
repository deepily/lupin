"""Unit tests for the demo builder parts, with model calls faked."""

import asyncio
import json
import uuid
from types import SimpleNamespace

import pytest

from cosa.agents.demo_builder import brief as brief_mod
from cosa.agents.demo_builder import card as card_mod
from cosa.agents.demo_builder import client as client_mod
from cosa.agents.demo_builder import config as config_mod
from cosa.agents.demo_builder import folder as folder_mod
from cosa.agents.demo_builder import scenes as scenes_mod
from cosa.agents.demo_narration import video_folder as folders


def _config( **over ):
    values = dict( model="m" )
    values.update( over )
    return config_mod.DemoBuilderConfig( **values )


def _understanding():
    return brief_mod.Understanding(
        summary = "Show the logout button.",
        facets  = [ brief_mod.Item( "Open menu", "The user menu opens." ), brief_mod.Item( "Click logout", "The session ends." ) ],
        extras  = [ brief_mod.Item( "Shortcut", "The keyboard shortcut." ) ],
    )


# ---- config ---------------------------------------------------------------------------------------------------

def test_the_ini_supplies_every_setting_and_the_model_is_a_real_id():
    config = config_mod.load_config()
    assert config.model.startswith( "claude-" )
    assert ( config.max_turns, config.max_facets, config.max_extras, config.max_card_rounds ) == ( 12, 8, 3, 2 )
    assert config.max_brief_characters == 4000 and config.card_timeout_seconds == 600
    assert config.length_list() == [ 60, 120, 180, 300 ]
    assert config.audience_list() == [ "engineers", "operators", "executives", "new users" ]


def test_every_key_the_config_reads_has_a_splainer_line():
    text = open( config_mod.__file__.replace( "src/cosa/agents/demo_builder/config.py", "src/conf/lupin-app-splainer.ini" ) ).read()
    for key in config_mod.KEY_MAP.values(): assert f"\n{key} " in text, key


@pytest.mark.parametrize( "bad", [ "", "0,60", "sixty" ] )
def test_a_length_list_without_positive_whole_numbers_is_refused( bad ):
    with pytest.raises( ValueError ): _config( length_targets_seconds=bad ).length_list()


# ---- client ---------------------------------------------------------------------------------------------------

class _Text:
    def __init__( self, text ): self.text = text


class _Assistant:
    def __init__( self, content ): self.content = content


class _Result:
    is_error = False
    usage = { "input_tokens": 1, "output_tokens": 2 }
    total_cost_usd = 0.1
    stop_reason = "end_turn"


class _Options:
    def __init__( self, **kw ): self.kw = kw


@pytest.fixture
def sdk( monkeypatch ):
    seen = []
    async def sdk_query( prompt, options ):
        seen.append( ( prompt, options.kw ) )
        yield _Assistant( [ _Text( 'Here: {"facets": [{"name": "a"}]}' ) ] )
        yield _Result()
    for name, value in ( ( "ClaudeAgentOptions", _Options ), ( "sdk_query", sdk_query ), ( "AssistantMessage", _Assistant ),
                         ( "TextBlock", _Text ), ( "ResultMessage", _Result ) ):
        monkeypatch.setattr( client_mod, name, value )
    return seen


def test_the_client_reads_with_read_only_tools_and_the_configured_turn_limit( sdk ):
    client = client_mod.DemoBuilderClient( _config( max_turns=5 ) )
    reply  = asyncio.run( client.call_with_json_output( "SYS", "USER" ) )
    assert reply == { "facets": [ { "name": "a" } ] }
    prompt, options = sdk[ 0 ]
    assert prompt == "USER" and options[ "tools" ] == [ "Read", "Grep", "Glob" ] and options[ "max_turns" ] == 5
    assert options[ "system_prompt" ] == "SYS" and options[ "model" ] == "m"
    assert client.cost_estimate.total_api_calls == 1


def test_a_reply_with_no_json_is_refused( sdk, monkeypatch ):
    async def chatter( prompt, options ):
        yield _Assistant( [ _Text( "no object here" ) ] )
        yield _Result()
    monkeypatch.setattr( client_mod, "sdk_query", chatter )
    with pytest.raises( ValueError ): asyncio.run( client_mod.DemoBuilderClient( _config() ).call_with_json_output( "S", "U" ) )


def test_the_client_needs_the_sdk( monkeypatch ):
    monkeypatch.setattr( client_mod, "SDK_AVAILABLE", False )
    with pytest.raises( ImportError ): client_mod.DemoBuilderClient( _config() )


# ---- brief ----------------------------------------------------------------------------------------------------

def test_the_system_prompt_carries_the_caps():
    prompt = brief_mod.build_system_prompt( _config( max_facets=6, max_extras=2 ) )
    assert "at most 6 facets" in prompt and "up to 2 extras" in prompt and '"facets"' in prompt


def test_the_first_message_is_the_brief_and_a_later_one_adds_what_happened():
    assert brief_mod.build_user_message( "Show logout" ) == "Brief: Show logout"
    later = brief_mod.build_user_message( "Show logout", _understanding(), [ "Open menu" ], "also the timeout" )
    assert "Facets offered last time: Open menu; Click logout" in later and "Extras offered last time: Shortcut" in later
    assert "Kept: Open menu" in later and "He added: also the timeout" in later
    bare = brief_mod.build_user_message( "x", brief_mod.Understanding( "s", [ brief_mod.Item( "a", "" ) ] ), [ ], "y" )
    assert "Extras offered last time: none" in bare and "Kept: nothing" in bare


def test_a_reply_is_read_within_the_caps_and_without_repeats():
    reply = { "summary": " S ", "facets": [ { "name": "A", "shows": "a" }, { "name": "a", "shows": "dup" }, { "name": "  " }, "junk", { "name": "B" }, { "name": "C" } ],
              "extras": [ { "name": "b", "shows": "repeats a facet" }, { "name": "X", "shows": "x" }, { "name": "Y" } ] }
    got = brief_mod.read_understanding( reply, _config( max_facets=2, max_extras=1 ) )
    assert got.summary == "S"
    assert [ ( i.name, i.shows ) for i in got.facets ] == [ ( "A", "a" ), ( "B", "" ) ]
    assert [ i.name for i in got.extras ] == [ "X" ]


def test_a_reply_without_extras_or_summary_is_still_usable():
    got = brief_mod.read_understanding( { "facets": [ { "name": "A" } ] }, _config() )
    assert got.extras == [] and got.summary == ""


@pytest.mark.parametrize( "reply", [ [ ], { "facets": [ ] }, { "facets": "no" }, { "facets": [ { "name": "A" } ], "extras": "no" }, { "facets": [ "x" ] } ] )
def test_a_reply_that_cannot_make_a_card_is_refused( reply ):
    with pytest.raises( ValueError ): brief_mod.read_understanding( reply, _config() )


def test_understand_asks_the_client_once():
    calls = []
    class Client:
        async def call_with_json_output( self, system_prompt, user_message ):
            calls.append( ( system_prompt, user_message ) )
            return { "summary": "s", "facets": [ { "name": "A", "shows": "a" } ] }
    got = asyncio.run( brief_mod.understand( Client(), "brief", _config() ) )
    assert len( calls ) == 1 and calls[ 0 ][ 1 ] == "Brief: brief" and got.facets[ 0 ].name == "A"


# ---- card -----------------------------------------------------------------------------------------------------

@pytest.mark.parametrize( "seconds, label", [ ( 30, "30 seconds" ), ( 60, "1 minute" ), ( 90, "90 seconds" ), ( 120, "2 minutes" ), ( 300, "5 minutes" ) ] )
def test_length_labels( seconds, label ):
    assert card_mod.length_label( seconds ) == label


def test_the_card_asks_the_five_things_in_order():
    questions, abstract = card_mod.build_card( _understanding(), _config(), 1 )
    assert [ q[ "header" ] for q in questions ] == [ "Keep", "Extras", "Audience", "Length", "Add" ]
    assert [ q[ "multiSelect" ] for q in questions ] == [ True, True, False, False, False ]
    assert questions[ 0 ][ "options" ] == [ { "label": "Open menu", "description": "The user menu opens." }, { "label": "Click logout", "description": "The session ends." } ]
    assert [ o[ "label" ] for o in questions[ 3 ][ "options" ] ] == [ "1 minute", "2 minutes", "3 minutes", "5 minutes" ]
    assert [ o[ "label" ] for o in questions[ 4 ][ "options" ] ] == [ "Nothing to add" ]
    assert abstract == "**Round 1.** Show the logout button."
    assert all( o[ "description" ] for q in questions for o in q[ "options" ] )


def test_a_card_with_no_extras_leaves_that_question_out():
    understanding = _understanding()
    understanding.extras = [ ]
    questions, _ = card_mod.build_card( understanding, _config(), 2 )
    assert [ q[ "header" ] for q in questions ] == [ "Keep", "Audience", "Length", "Add" ]


def test_a_card_with_no_audience_is_refused():
    with pytest.raises( ValueError ): card_mod.build_card( _understanding(), _config( audiences="" ), 1 )


def _answers( **over ):
    values = { "Keep": [ "Click logout", "Open menu", "Ghost" ], "Extras": [ ], "Audience": "operators", "Length": "2 minutes", "Add": "Nothing to add" }
    values.update( over )
    return values


def test_answers_are_read_in_card_order_and_ghosts_are_dropped():
    got = card_mod.read_answers( _answers( Extras=[ "Shortcut" ] ), _understanding(), _config() )
    assert got.kept_facets == [ "Open menu", "Click logout" ] and got.kept_extras == [ "Shortcut" ]
    assert ( got.audience, got.length_secs, got.added, got.added_something ) == ( "operators", 120, "", False )


def test_a_write_in_counts_as_something_added_and_a_blank_audience_takes_the_first():
    got = card_mod.read_answers( _answers( Add="  also the timeout ", Audience=" " ), _understanding(), _config() )
    assert got.added == "also the timeout" and got.added_something is True and got.audience == "engineers"


def test_missing_answers_are_read_as_nothing():
    got = card_mod.read_answers( { "Keep": [ "Open menu" ], "Extras": "oops", "Length": "1 minute" }, _understanding(), _config() )
    assert got.kept_extras == [ ] and got.added == "" and got.audience == "engineers"


def test_nothing_kept_is_refused():
    with pytest.raises( ValueError, match = "nothing was kept" ):
        card_mod.read_answers( _answers( Keep=[ "Ghost" ] ), _understanding(), _config() )


def test_an_unoffered_length_is_refused():
    with pytest.raises( ValueError, match = "not a length" ):
        card_mod.read_answers( _answers( Length="7 minutes" ), _understanding(), _config() )


# ---- scenes ---------------------------------------------------------------------------------------------------

def test_the_scene_list_numbers_facets_then_extras_and_is_saved_whole( tmp_path ):
    answers = card_mod.read_answers( _answers( Keep=[ "Open menu" ], Extras=[ "Shortcut" ], Add="note" ), _understanding(), _config() )
    scene_list = scenes_mod.build_scene_list( "demo-1", "the brief", _understanding(), answers, 2 )
    assert scene_list[ "scenes" ] == [ { "number": 1, "name": "Open menu", "shows": "The user menu opens.", "kind": "facet" },
                                      { "number": 2, "name": "Shortcut", "shows": "The keyboard shortcut.", "kind": "extra" } ]
    assert ( scene_list[ "demo_id" ], scene_list[ "brief" ], scene_list[ "audience" ], scene_list[ "length_seconds" ], scene_list[ "rounds" ], scene_list[ "notes" ] ) == ( "demo-1", "the brief", "operators", 120, 2, "note" )
    path = scenes_mod.write_scene_list( tmp_path, scene_list )
    assert path.name == "scenes.json" and json.loads( path.read_text() ) == scene_list
    assert [ p.name for p in tmp_path.iterdir() ] == [ "scenes.json" ]


# ---- folder ---------------------------------------------------------------------------------------------------

def test_a_new_demo_gets_its_own_folder_under_the_release( tmp_path, monkeypatch ):
    root = ( tmp_path / "io/demo-videos" ).resolve()
    monkeypatch.setattr( folders, "demo_root", lambda project_root=None: root )
    first, second = folder_mod.make_demo_folder( "v1" ), folder_mod.make_demo_folder( "v1" )
    assert first != second and first.parent == root / "v1" and folder_mod.DEMO_ID_RE.fullmatch( first.name )
    assert first.is_dir()


@pytest.mark.parametrize( "release", [ "", "../x", None, "a/b" ] )
def test_a_release_that_is_not_a_folder_name_is_refused( release ):
    with pytest.raises( ValueError ): folder_mod.make_demo_folder( release )


def test_the_release_comes_from_the_ini():
    assert folder_mod.configured_release() == "v0.2.6"
    assert folder_mod.configured_release( SimpleNamespace( get_required=lambda key, silent=False: "vX" ) ) == "vX"


def test_a_manager_passed_in_is_read_instead_of_the_process_one():
    class Manager:
        def get( self, key, default=None, return_type="string", silent=False ): return default
        def get_required( self, key, return_type="string", silent=False ): return "claude-test-1"
    config = config_mod.load_config( Manager() )
    assert config.model == "claude-test-1" and config.max_turns == 12


def test_required_text_reads_a_key_from_the_given_manager_or_the_ini():
    from cosa.agents.shared.config_loader import required_text
    asked = []
    class Manager:
        def get_required( self, key, silent=False ):
            asked.append( ( key, silent ) )
            return "text"
    assert required_text( "some key", Manager() ) == "text" and asked == [ ( "some key", True ) ]
    assert required_text( "demo video release" ) == "v0.2.6"


def test_the_sender_id_ends_with_the_suffix_it_is_given():
    from cosa.agents.demo_builder import cosa_interface
    assert cosa_interface._get_sender_id( "db-1" ).endswith( "#db-1" )
    assert cosa_interface._get_sender_id() == cosa_interface._dispatcher.build_sender_id()
