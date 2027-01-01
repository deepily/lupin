"""The process explainer's scene file: what its reader takes, and every fault it refuses."""

import copy
import json
import re
import subprocess

import pytest

import cosa.utils.util as cu
from cosa.agents.podcast_generator import tts_client
from cosa.agents.podcast_generator.state import VOICE_TYPE_BY_SPEAKER
from cosa.agents.process_explainer import scenes
from cosa.rest.routers._scope_registry import ScopeConfig, build_scope_registry
from lupin_mcp.demo_video import compose
from lupin_mcp.demo_video.cards import read_card
from lupin_mcp.demo_video.demo_script import ScriptError
from lupin_mcp.memento_repo_root import repo_root_owning

FIXTURE   = cu.get_project_root() + "/src/tests/unit/fixtures/process_explainer/cascaded-review.scenes.json"
WIKI_PAGE = cu.get_project_root() + "/src/docs/wiki/capabilities/process-explainer.md"
REPO      = "planning-is-prompting"
EXPLAINER = "docs/explainer/2026.12.14-how-a-cascaded-plan-review-works.md"
QUOTES    = (
    "each section can be read and judged on its own",
    "every cell waits for the one before it",
    "the lenses work on different sections at the same time",
    "Exactly one thing reached the human: the restart problem.",
    "Not a way to remove the human.",
)


class FakeConfig:
    """The two methods build_scope_registry calls, over a plain dict of keys."""

    def __init__( self, values ): self.values = values

    def get( self, key, default=None, **_ ): return self.values.get( key, default )

    def get_keys( self ): return list( self.values )


@pytest.fixture
def repo( tmp_path ):
    """A small git repo: an explainer that holds the five quotes, and the scene file beside it."""
    root = tmp_path / REPO
    page = root / EXPLAINER
    page.parent.mkdir( parents=True )
    page.write_text( "\n\n".join( QUOTES ), encoding="utf-8" )
    ( page.parent / "cascaded-review.scenes.json" ).write_bytes( open( FIXTURE, "rb" ).read() )
    subprocess.run( [ "git", "init", "-q", str( root ) ], check=True )
    return root


@pytest.fixture
def repos( repo ):
    return { REPO: ScopeConfig( name=REPO, root=str( repo ), allowed_prefixes=() ) }


def SETTING_SOURCE():
    """A source that carries a setting, which is what lets a place or an arrow have a status."""
    return { "setting": { "kernel gate reader": "strings" } }


def small( **over ):
    """A valid file with two states: a build, a trace and a morph over two boxes."""
    def at( column, row=1, **more ): return { "column": column, "row": row, "label": "A box", "kind": "cell", **more }
    def scene( name, motion, state, **more ):
        return { "name": name, "motion": motion, "state": state, "shows": [ "a", "b" ], "quote": "a quote", "lines": [ { "text": "One sentence." } ], **more }
    return {
        "title"         : "A title",
        "explainer"     : f"{REPO}/{EXPLAINER}",
        "target_seconds": 30,
        "grid"          : { "columns": 4, "rows": 2 },
        "misreadings"   : [],
        "states"        : [ "before", "after" ],
        "elements"      : { "a": { "before": at( 1 ), "after": at( 2 ) }, "b": { "before": at( 3, source=SETTING_SOURCE() ), "after": at( 4 ) }, "late": { "after": at( 1, 2 ) } },
        "arrows"        : { "before": [ { "name": "ab", "from": "a", "to": "b", "source": SETTING_SOURCE() } ], "after": [] },
        "scenes"        : [ scene( "first", "build", "before" ), scene( "second", "trace", "before", route=[ "a", "b", "a" ] ), scene( "third", "morph", "after" ) ],
        **over,
    }


def put( data, path, value ):
    """Set the value at a path of keys and indexes, or remove what is there."""
    for key in path[ :-1 ]: data = data[ key ]
    if value is DROP:
        del data[ path[ -1 ] ]
    else:
        data[ path[ -1 ] ] = value


DROP = object()


def small_with_one_state():
    """The same file with the second state, and the morph that ends in it, taken out."""
    data = small( states=[ "before" ], arrows={ "before": [] } )
    data[ "elements" ] = { name: { "before": data[ "elements" ][ name ][ "before" ] } for name in "ab" }
    data[ "scenes" ].pop()
    return data


def problems_of( data, repos ):
    with pytest.raises( ScriptError ) as caught: scenes.check_scenes( data, repos )
    return str( caught.value ).split( "\n" )


# ---- what loads

def test_the_cascaded_review_file_loads_with_a_host_callers_one_repo( repo ):
    path = repo / "docs/explainer/cascaded-review.scenes.json"
    root = repo_root_owning( str( path.parent ) )
    data = scenes.load_scenes( path, { root.name: ScopeConfig( name=root.name, root=str( root ), allowed_prefixes=() ) } )
    assert data == json.loads( path.read_text( encoding="utf-8" ) )
    assert [ scene[ "motion" ] for scene in data[ "scenes" ] ] == [ "build", "trace", "morph", "trace", "still" ]


def test_the_cascaded_review_file_loads_with_the_servers_repos( repo, tmp_path ):
    other = tmp_path / "other"
    other.mkdir()
    served = build_scope_registry( FakeConfig( {
        "external repos": [ "other", REPO ], "external repo other path": str( other ), f"external repo {REPO} path": str( repo ) } ) )
    assert sorted( served ) == [ "other", REPO ]
    assert scenes.load_scenes( FIXTURE, served )[ "title" ] == "How a cascaded plan review works"


def test_the_cascaded_review_file_holds_what_later_phases_draw_and_check():
    data  = json.loads( open( FIXTURE, encoding="utf-8" ).read() )
    kinds = { place[ "kind" ] for entry in data[ "elements" ].values() for place in entry.values() }
    assert kinds == set( scenes.PROCESS_KINDS ) - { "blackbox" }
    assert [ scene[ "quote" ] for scene in data[ "scenes" ] ] == list( QUOTES )
    assert len( data[ "scenes" ][ 1 ][ "route" ] ) == 12
    cells = [ data[ "elements" ][ name ][ "all-at-once" ][ "column" ] for name in data[ "scenes" ][ 1 ][ "route" ] ]
    assert max( cells ) - min( cells ) + 1 == 6


def test_a_checked_file_is_returned_unchanged( repos ):
    data   = small()
    before = copy.deepcopy( data )
    assert scenes.check_scenes( data, repos ) is data
    assert data == before


def test_a_one_state_file_loads( repos ):
    data = small_with_one_state()
    assert scenes.check_scenes( data, repos ) is data


def test_the_wiki_pages_own_example_loads( tmp_path ):
    example = json.loads( re.search( r"```json\n(.*?)```", open( WIKI_PAGE, encoding="utf-8" ).read(), re.DOTALL ).group( 1 ) )
    ( tmp_path / "docs" ).mkdir()
    ( tmp_path / "docs/snooze.md" ).write_text( example[ "scenes" ][ 0 ][ "quote" ], encoding="utf-8" )
    assert scenes.check_scenes( example, { "my-repo": ScopeConfig( name="my-repo", root=str( tmp_path ), allowed_prefixes=() ) } ) is example


def test_only_what_a_later_phase_imports_is_public():
    borrowed = { **vars( compose ), "VOICE_TYPE_BY_SPEAKER": None }
    assert { name for name in vars( scenes ) if name.isupper() and not name.startswith( "_" ) and name not in borrowed } == { "KINDS", "PROCESS_KINDS", "ARCHITECTURE_KINDS", "NO_DETAIL_KINDS", "STATUSES", "MOTIONS", "MAX_LINE_LENGTH", "MAX_KEY_POINT_LENGTH", "LINE_SPEAKERS" }


def test_the_wiki_page_names_every_field_kind_and_motion():
    page   = open( WIKI_PAGE, encoding="utf-8" ).read().split( "```json" )[ 0 ]
    tables = ( scenes._FILE_FIELDS, scenes._GRID_FIELDS, scenes._CARD_FIELDS, scenes._PLACE_FIELDS, scenes._ARROW_FIELDS, scenes._SCENE_FIELDS, scenes._LINE_FIELDS )
    names  = { name for required, optional in tables for name in ( *required, *optional ) }
    assert len( names ) > 25
    assert [ name for name in sorted( names | set( scenes.KINDS ) | set( scenes.MOTIONS ) ) if f"`{name}`" not in page ] == []


OPTIONAL = [
    ( ( "pins", ), {} ),
    ( ( "scenes", 0, "pause" ), 2.5 ),
    ( ( "scenes", 0, "key_point" ), "One thing to keep" ),
    ( ( "scenes", 0, "key_point_page" ), True ),
    ( ( "scenes", 0, "key_point_by" ), "someone" ),
    ( ( "scenes", 0, "lines", 0, "written_by" ), "someone" ),
    ( ( "speaker", ), "Maria" ),
    ( ( "title_card", ), { "heading": "A heading", "lines": [ "One", "Two" ] } ),
    ( ( "title_card", ), { "heading": "A heading" } ),
    ( ( "closing_card", ), { "heading": "The end", "lines": [] } ),
    ( ( "elements", "b", "before", "width" ), 2 ),
    ( ( "elements", "b", "before", "height" ), 2 ),
    ( ( "elements", "b", "before", "splits_from" ), "a" ),
    ( ( "elements", "b", "before", "detail" ), [ "runs first", "and last" ] ),
    ( ( "arrows", "before", 0, "label" ), "asks" ),
    ( ( "arrows", "before", 0, "two_way" ), True ),
    ( ( "grid", "canvas" ), { "width": 2400, "height": 1800 } ),
    ( ( "grid", "canvas" ), { "width": 2400, "height": 1800, "captions": False } ),
    ( ( "arrows", "before", 0, "status" ), "planned" ),
    ( ( "elements", "b", "before", "status" ), "built, switched off" ),
    ( ( "elements", "a", "before", "source" ), { "code": "a-repo:pkg.mod.Klass.method", "setting": { "key": "value" }, "quote": "words" } ),
    ( ( "scenes", 0, "scale_note" ), True ),
    ( ( "scenes", 0, "view" ), [ "a" ] ),
    ( ( "scenes", 1, "dot" ), True ),
    ( ( "scenes", 0, "dim" ), True ),
    ( ( "scenes", 0, "lines", 0, "on" ), [ "a" ] ),
]


@pytest.mark.parametrize( "path, value", OPTIONAL, ids=[ f"{path[ -1 ]}-{number}" for number, ( path, _ ) in enumerate( OPTIONAL ) ] )
def test_each_optional_field_may_be_set( repos, path, value ):
    data = small()
    put( data, path, value )
    assert scenes.check_scenes( data, repos ) is data


@pytest.mark.parametrize( "path, value", OPTIONAL, ids=[ f"{path[ -1 ]}-{number}" for number, ( path, _ ) in enumerate( OPTIONAL ) ] )
def test_each_optional_field_may_be_left_out( repos, path, value ):
    """Each is taken out of a file that sets all the others."""
    data = small()
    for other, other_value in OPTIONAL: put( data, other, copy.deepcopy( other_value ) )
    put( data, path, DROP )
    assert scenes.check_scenes( data, repos ) is data


def test_a_speaker_is_a_podcast_voice_and_asking_touches_nothing_that_buys( repos, monkeypatch ):
    def touched( *args, **kwargs ): raise AssertionError( "the paid client was touched" )
    monkeypatch.setattr( tts_client.PodcastTTSClient, "__init__", touched )
    monkeypatch.setattr( cu, "get_api_key", touched )
    for speaker in ( *VOICE_TYPE_BY_SPEAKER, "Maria", "Mr. Radio" ):
        data = small( speaker=speaker )
        assert scenes.check_scenes( data, repos ) is data
    for speaker in ( "Mariah", "Maria ", "", 7, [ "Maria" ] ):
        assert problems_of( small( speaker=speaker ), repos ) == [
            "the scene file: 'speaker' must be a podcast voice, one of maria, nora, alex, curious, mr radio, mr. radio, quentin, jordan, expert" ]


def test_the_optional_fields_tested_are_all_of_them():
    """The route has tests of its own, because a trace must have one and no other scene may."""
    tables = ( scenes._FILE_FIELDS, scenes._GRID_FIELDS, scenes._CARD_FIELDS, scenes._CANVAS_FIELDS, scenes._PLACE_FIELDS, scenes._ARROW_FIELDS, scenes._SCENE_FIELDS, scenes._LINE_FIELDS )
    tested = { path[ -1 ] for path, _ in OPTIONAL } | { "lines", "route", "captions" }   # captions is set in the canvas entry above
    assert { name for _, optional in tables for name in optional } == tested


@pytest.mark.parametrize( "card", [ { "heading": "A heading" }, { "heading": "A heading", "lines": [ "One", "Two" ] } ] )
def test_the_composer_reads_a_card_this_reader_takes( repos, card ):
    scenes.check_scenes( small( title_card=card ), repos )
    assert read_card( card, "title" ) == { "heading": "A heading", "lines": card.get( "lines", [] ) }


@pytest.mark.parametrize( "text", [ "Reuse what is there, e.g. the job queue.", "It takes 2.5 steps, i.e. fewer than three", "x" * 140 ] )
def test_a_line_that_is_one_sentence_loads( repos, text ):
    data = small()
    put( data, ( "scenes", 0, "lines", 0, "text" ), text )
    assert scenes.check_scenes( data, repos ) is data


def test_a_group_may_overlap_an_element_and_another_group( repos ):
    data = small()
    put( data, ( "elements", "a", "before" ), { "column": 1, "row": 1, "label": "Both", "kind": "group", "width": 4, "height": 2 } )
    assert scenes.check_scenes( data, repos ) is data
    put( data, ( "elements", "b", "before", "kind" ), "group" )
    assert scenes.check_scenes( data, repos ) is data


def test_two_elements_in_one_place_load_when_no_scene_shows_both( repos ):
    data = small()
    put( data, ( "elements", "late", "after" ), dict( data[ "elements" ][ "a" ][ "after" ] ) )
    assert scenes.check_scenes( data, repos ) is data


# ---- what is refused: one fault, one message

PLACE   = "element 'a' in state 'before'"
REFUSED = {
    "missing file field"    : ( ( "title", ), DROP, "the scene file is missing the field 'title'" ),
    "unknown file field"    : ( ( "start", ), 3, "the scene file has an unknown field 'start'" ),
    "blank title"           : ( ( "title", ), " ", "the scene file: 'title' must be text, and not blank" ),
    "no length"             : ( ( "target_seconds", ), 0, "the scene file: 'target_seconds' must be a number above 0" ),
    "length not a number"   : ( ( "target_seconds", ), float( "nan" ), "the scene file: 'target_seconds' must be a number above 0" ),
    "length without end"    : ( ( "target_seconds", ), float( "inf" ), "the scene file: 'target_seconds' must be a number above 0" ),
    "true as a length"      : ( ( "target_seconds", ), True, "the scene file: 'target_seconds' must be a number above 0" ),
    "blank misreading"      : ( ( "misreadings", ), [ "" ], "the scene file: 'misreadings' must be a list of text" ),
    "no scenes"             : ( ( "scenes", ), [], "the scene file: 'scenes' must be a list with at least one entry" ),
    "missing grid"          : ( ( "grid", ), DROP, "the scene file is missing the field 'grid'" ),
    "grid size"             : ( ( "grid", "rows" ), 1.5, "grid: 'rows' must be a whole number, 1 or more" ),
    "unknown grid field"    : ( ( "grid", "gap" ), 1, "grid has an unknown field 'gap'" ),
    "card without heading"  : ( ( "title_card", ), { "lines": [] }, "title_card is missing the field 'heading'" ),
    "card with more"        : ( ( "closing_card", ), { "heading": "End", "colour": "red" }, "closing_card has an unknown field 'colour'" ),
    "three states"          : ( ( "states", ), [ "before", "after", "after" ], "states must hold one name, or two different names" ),
    "no states"             : ( ( "states", ), [], "states must hold one name, or two different names" ),
    "missing states"        : ( ( "states", ), DROP, "the scene file is missing the field 'states'" ),
    "element without place" : ( ( "elements", "spare" ), {}, "element 'spare' must be an object with a place in at least one state" ),
    "element, blank name"   : ( ( "elements", " " ), { "before": { "column": 1, "row": 2, "label": "Spare", "kind": "card" } }, "an element has a blank name" ),
    "element state"         : ( ( "elements", "late", "never" ), { }, "element 'late' has a place in 'never', which is not in states" ),
    "place field"           : ( ( "elements", "a", "before", "label" ), DROP, f"{PLACE} is missing the field 'label'" ),
    "place with more"       : ( ( "elements", "a", "before", "colour" ), "red", f"{PLACE} has an unknown field 'colour'" ),
    "true as a column"      : ( ( "elements", "a", "before", "column" ), True, f"{PLACE}: 'column' must be a whole number, 1 or more" ),
    "place without a column": ( ( "elements", "a", "before", "column" ), 0, f"{PLACE}: 'column' must be a whole number, 1 or more" ),
    "kind"                  : ( ( "elements", "a", "before", "kind" ), "queue",
                                f"{PLACE}: 'kind' must be one of section, reviewer, cell, finding, card, person, group, blackbox, service, store, process, outside" ),
    "two_way not a flag"    : ( ( "arrows", "before", 0, "two_way" ), "yes", "arrow 1 in state 'before': 'two_way' must be true or false" ),
    "status unknown"        : ( ( "elements", "a", "before", "status" ), "soon", f"{PLACE}: 'status' must be \"built, switched off\" or \"planned\"" ),
    "arrow status unknown"  : ( ( "arrows", "before", 0, "status" ), "off", "arrow 1 in state 'before': 'status' must be \"built, switched off\" or \"planned\"" ),
    "source not an object"  : ( ( "elements", "a", "before", "source" ), "x", f"{PLACE}: 'source' must be an object" ),
    "source left empty"     : ( ( "elements", "a", "before", "source" ), {}, f"{PLACE}: 'source' holds none of code, setting or quote" ),
    "source with more"      : ( ( "elements", "a", "before", "source" ), { "quote": "q", "page": "p" }, f"{PLACE} source has an unknown field 'page'" ),
    "code without a repo"   : ( ( "elements", "a", "before", "source" ), { "code": "pkg.mod.fn" }, f"{PLACE} source: 'code' must be a repo, a colon and a dotted name, such as repo:package.module.function" ),
    "code with a space"     : ( ( "elements", "a", "before", "source" ), { "code": "repo:pkg.mod fn" }, f"{PLACE} source: 'code' must be a repo, a colon and a dotted name, such as repo:package.module.function" ),
    "code, a trailing dot"  : ( ( "elements", "a", "before", "source" ), { "code": "repo:pkg." }, f"{PLACE} source: 'code' must be a repo, a colon and a dotted name, such as repo:package.module.function" ),
    "code, not text"        : ( ( "elements", "a", "before", "source" ), { "code": 7 }, f"{PLACE} source: 'code' must be a repo, a colon and a dotted name, such as repo:package.module.function" ),
    "setting empty"         : ( ( "elements", "a", "before", "source" ), { "setting": {} }, f"{PLACE} source: 'setting' must be an object of at least one setting, each a key and its value as text" ),
    "setting not text"      : ( ( "elements", "a", "before", "source" ), { "setting": { "key": True } }, f"{PLACE} source: 'setting' must be an object of at least one setting, each a key and its value as text" ),
    "setting blank key"     : ( ( "elements", "a", "before", "source" ), { "setting": { " ": "v" } }, f"{PLACE} source: 'setting' must be an object of at least one setting, each a key and its value as text" ),
    "quote blank"           : ( ( "elements", "a", "before", "source" ), { "quote": " " }, f"{PLACE} source: 'quote' must be text, and not blank" ),
    "arrow source, a list"  : ( ( "arrows", "before", 0, "source" ), [], "arrow 1 in state 'before': 'source' must be an object" ),
    "arrow source, empty"   : ( ( "arrows", "before", 0, "source" ), {}, "arrow 1 in state 'before': 'source' holds none of code, setting or quote" ),
    "arrow source, more"    : ( ( "arrows", "before", 0, "source" ), { "quote": "q", "page": "p" }, "arrow 1 in state 'before' source has an unknown field 'page'" ),
    "status, no source"     : ( ( "elements", "a", "before", "status" ), "planned", f"{PLACE} has a status, so its source needs a setting" ),
    "canvas not an object"  : ( ( "grid", "canvas" ), 5, "grid: 'canvas' must be an object" ),
    "canvas without width"  : ( ( "grid", "canvas" ), { "height": 9 }, "canvas is missing the field 'width'" ),
    "canvas width"          : ( ( "grid", "canvas" ), { "width": 0, "height": 9 }, "canvas: 'width' must be a whole number, 1 or more" ),
    "canvas captions"       : ( ( "grid", "canvas" ), { "width": 9, "height": 9, "captions": "no" }, "canvas: 'captions' must be true or false" ),
    "canvas unknown field"  : ( ( "grid", "canvas" ), { "width": 9, "height": 9, "zoom": 2 }, "canvas has an unknown field 'zoom'" ),
    "detail not a list"     : ( ( "elements", "a", "before", "detail" ), "text", f"{PLACE}: 'detail' must be a list of text with at least one entry" ),
    "detail left empty"     : ( ( "elements", "a", "before", "detail" ), [], f"{PLACE}: 'detail' must be a list of text with at least one entry" ),
    "detail on a group"     : ( ( "elements", "a", "before" ), { "column": 1, "row": 1, "label": "A box", "kind": "group", "detail": [ "x" ] }, f"{PLACE}: a group holds no detail" ),
    "detail on a person"    : ( ( "elements", "a", "before" ), { "column": 1, "row": 1, "label": "A box", "kind": "person", "detail": [ "x" ] }, f"{PLACE}: a person holds no detail" ),
    "split from nothing"    : ( ( "elements", "a", "before", "splits_from" ), "ghost", f"{PLACE} splits from 'ghost', which is not another element" ),
    "split from itself"     : ( ( "elements", "a", "before", "splits_from" ), "a", f"{PLACE} splits from 'a', which is not another element" ),
    "outside, to the right" : ( ( "elements", "b", "before", "width" ), 3, "element 'b' in state 'before' reaches outside the grid" ),
    "outside, below"        : ( ( "elements", "late", "after", "height" ), 2, "element 'late' in state 'after' reaches outside the grid" ),
    "arrows of a state"     : ( ( "arrows", "after" ), DROP, "arrows is missing the field 'after'" ),
    "arrows of no state"    : ( ( "arrows", "never" ), [], "arrows has an unknown field 'never'" ),
    "arrow from nothing"    : ( ( "arrows", "before", 0, "from" ), "ghost", "arrow 1 in state 'before' goes from 'ghost', which is not an element of that state" ),
    "arrow to another state": ( ( "arrows", "before", 0, "to" ), "late", "arrow 1 in state 'before' goes to 'late', which is not an element of that state" ),
    "arrow to itself"       : ( ( "arrows", "before", 0, "to" ), "a", "arrow 1 in state 'before' goes from 'a' to itself" ),
    "arrow without a name"  : ( ( "arrows", "before", 0, "name" ), DROP, "arrow 1 in state 'before' is missing the field 'name'" ),
    "arrow name twice"      : ( ( "arrows", "after" ), [ { "name": "x", "from": "a", "to": "b" }, { "name": "x", "from": "b", "to": "a" } ],
                                "arrow 2 in state 'after' repeats the name 'x'" ),
    "scene name, a path"    : ( ( "scenes", 0, "name" ), "../../x", "scene 1: 'name' must hold only letters, digits, spaces, dashes and underscores, and not be blank" ),
    "scene name, dots"      : ( ( "scenes", 0, "name" ), "..", "scene 1: 'name' must hold only letters, digits, spaces, dashes and underscores, and not be blank" ),
    "scene name, two lines" : ( ( "scenes", 0, "name" ), "one\n", "scene 1: 'name' must hold only letters, digits, spaces, dashes and underscores, and not be blank" ),
    "scene name, blank"     : ( ( "scenes", 0, "name" ), " ", "scene 1: 'name' must hold only letters, digits, spaces, dashes and underscores, and not be blank" ),
    "scene name, a number"  : ( ( "scenes", 0, "name" ), 7, "scene 1: 'name' must hold only letters, digits, spaces, dashes and underscores, and not be blank" ),
    "scene not an object"   : ( ( "scenes", 0 ), "first", "scene 1 must be an object" ),
    "scene without a name"  : ( ( "scenes", 0, "name" ), DROP, "scene 1 is missing the field 'name'" ),
    "scene name twice"      : ( ( "scenes", 1, "name" ), "first", "scene 2 repeats the name 'first'" ),
    "scene with a time"     : ( ( "scenes", 0, "seconds" ), 4, "scene 'first' has an unknown field 'seconds'" ),
    "motion"                : ( ( "scenes", 0, "motion" ), "spin", "scene 'first': 'motion' must be one of build, trace, morph, still" ),
    "scale note"            : ( ( "scenes", 0, "scale_note" ), "yes", "scene 'first': 'scale_note' must be true or false" ),
    "scene state"           : ( ( "scenes", 1, "state" ), "never", "scene 'second' is in the state 'never', which is not in states" ),
    "shows nothing"         : ( ( "scenes", 0, "shows" ), [], "scene 'first': 'shows' must be a list of text with at least one entry" ),
    "shows nothing real"    : ( ( "scenes", 0, "shows" ), [ "a", "ghost" ], "scene 'first' shows 'ghost', which is not an element of the state 'before'" ),
    "shows a later element" : ( ( "scenes", 0, "shows" ), [ "a", "late" ], "scene 'first' shows 'late', which is not an element of the state 'before'" ),
    "no quote"              : ( ( "scenes", 0, "quote" ), DROP, "scene 'first' is missing the field 'quote'" ),
    "blank quote"           : ( ( "scenes", 0, "quote" ), "", "scene 'first': 'quote' must be text, and not blank" ),
    "no lines"              : ( ( "scenes", 0, "lines" ), DROP, "scene 'first' is missing the field 'lines'" ),
    "empty lines"           : ( ( "scenes", 0, "lines" ), [], "scene 'first': 'lines' must be a list with at least one entry" ),
    "line without text"     : ( ( "scenes", 0, "lines", 0 ), { "on": [] }, "scene 'first', line 1 is missing the field 'text'" ),
    "line with a time"      : ( ( "scenes", 0, "lines", 0, "start" ), 1, "scene 'first', line 1 has an unknown field 'start'" ),
    "line too long"         : ( ( "scenes", 0, "lines", 0, "text" ), "x" * 141, "scene 'first', line 1 is 141 characters long, and the most is 140" ),
    "two sentences"         : ( ( "scenes", 0, "lines", 0, "text" ), "One. Two.", "scene 'first', line 1 holds more than one sentence" ),
    "line with a mark"      : ( ( "scenes", 0, "lines", 0, "text" ), "[at Snooze] It waits.", "scene 'first', line 1 holds a mark such as [at ...], which would be read aloud" ),
    "a mark, misspelled"    : ( ( "scenes", 0, "lines", 0, "text" ), "It waits [AT snooze.", "scene 'first', line 1 holds a mark such as [at ...], which would be read aloud" ),
    "on outside shows"      : ( ( "scenes", 0, "lines", 0, "on" ), [ "late" ], "scene 'first', line 1 has 'late' in its on list but not in the scene's shows" ),
    "view outside shows"    : ( ( "scenes", 1, "view" ), [ "a", "late" ], "scene 'second' has 'late' in its view but not in its shows" ),
    "view empty"            : ( ( "scenes", 0, "view" ), [], "scene 'first': 'view' must be a list of text with at least one entry" ),
    "dot on a build"        : ( ( "scenes", 0, "dot" ), True, "scene 'first' has a dot, which only a trace may have" ),
    "dot not yes or no"     : ( ( "scenes", 1, "dot" ), "yes", "scene 'second': 'dot' must be true or false" ),
    "dim not yes or no"     : ( ( "scenes", 0, "dim" ), "yes", "scene 'first': 'dim' must be true or false" ),
    "route outside shows"   : ( ( "scenes", 1, "route" ), [ "a", "late" ], "scene 'second' has 'late' in its route but not in its shows" ),
    "route on a build"      : ( ( "scenes", 0, "route" ), [ "a" ], "scene 'first' has a route, which only a trace may have" ),
    "trace with no route"   : ( ( "scenes", 1, "route" ), DROP, "scene 'second' is a trace, so it needs a route" ),
    "trace, empty route"    : ( ( "scenes", 1, "route" ), [], "scene 'second' is a trace, so it needs a route" ),
    "morph comes first"     : ( ( "scenes", 0, "motion" ), "morph", "scene 'first' is a morph, so the scene before it must be in the other state" ),
    "morph, same state"     : ( ( "scenes", 2, "state" ), "before", "scene 'third' is a morph, so the scene before it must be in the other state" ),
    "unserved repo"         : ( ( "explainer", ), "elsewhere/docs/a.md", "explainer 'elsewhere/docs/a.md' is in the repo 'elsewhere', which Lupin does not serve here" ),
    "explainer not there"   : ( ( "explainer", ), f"{REPO}/docs/none.md", f"explainer '{REPO}/docs/none.md' does not exist" ),
    "explainer not markdown": ( ( "explainer", ), f"{REPO}/docs", f"explainer '{REPO}/docs' is not a .md file" ),
    "explainer is a secret" : ( ( "explainer", ), f"{REPO}/.env", f"explainer '{REPO}/.env' is a file the doc viewer refuses to show" ),
    "explainer in git's own": ( ( "explainer", ), f"{REPO}/.git/config", f"explainer '{REPO}/.git/config' is inside a .git folder" ),
    "explainer climbs out"  : ( ( "explainer", ), f"{REPO}/../secret.md", f"explainer '{REPO}/../secret.md' has a path that leaves the repo '{REPO}'" ),
}


@pytest.mark.parametrize( "path, value, message", REFUSED.values(), ids=REFUSED )
def test_one_fault_gives_one_message( repos, path, value, message ):
    data = small()
    put( data, path, value )
    assert problems_of( data, repos ) == [ message ]


@pytest.mark.parametrize( "name", [ "what-the-human_sees 2", "Après" ] )
def test_a_scene_name_may_hold_letters_digits_spaces_dashes_and_underscores( repos, name ):
    data = small()
    put( data, ( "scenes", 0, "name" ), name )
    assert scenes.check_scenes( data, repos ) is data


TEXT_FIELDS = {
    ( "title", )                             : "title",
    ( "explainer", )                         : "explainer",
    ( "speaker", )                           : "speaker",
    ( "title_card", )                        : "title_card > heading",
    ( "closing_card", )                      : "closing_card > lines > 2",
    ( "misreadings", )                       : "misreadings > 1",
    ( "states", 1 )                          : "states > 2",
    ( "elements", "a", "before", "label" )   : "elements > a > before > label",
    ( "arrows", "before", 0, "name" )        : "arrows > before > 1 > name",
    ( "arrows", "before", 0, "label" )       : "arrows > before > 1 > label",
    ( "scenes", 1, "name" )                  : "scenes > 2 > name",
    ( "scenes", 1, "quote" )                 : "scenes > 2 > quote",
    ( "scenes", 1, "route", 2 )              : "scenes > 2 > route > 3",
    ( "scenes", 0, "lines", 0, "text" )      : "scenes > 1 > lines > 1 > text",
}


@pytest.mark.parametrize( "path, where", TEXT_FIELDS.items(), ids=TEXT_FIELDS.values() )
def test_a_control_character_is_refused_in_every_text_field( repos, path, where ):
    wrap = { "title_card": lambda text: { "heading": text }, "closing_card": lambda text: { "heading": "End", "lines": [ "One", text ] }, "misreadings": lambda text: [ text ] }
    data = small()
    put( data, path, wrap.get( path[ 0 ], str )( "a\x00b" ) )
    assert problems_of( data, repos ) == [ f"{where} holds the character U+0000, which cannot be shown or spoken" ]


@pytest.mark.parametrize( "letter, code", [ ( "\x01", "U+0001" ), ( "\x1c", "U+001C" ), ( "\x7f", "U+007F" ), ( "\x85", "U+0085" ), ( "\ud83d", "U+D83D" ), ( "\ude00", "U+DE00" ), ( "\ufffe", "U+FFFE" ) ] )
def test_a_bad_character_is_named_by_its_code_wherever_it_stands( repos, letter, code ):
    """A name is also part of the place of everything below it. The other faults wait."""
    data = small()
    data[ "elements" ][ f"x{letter}" ] = { f"never{letter}": { "label": letter } }
    data[ "title" ] = 7
    told = problems_of( data, repos )
    assert told == [ f"elements > x[{code}]{more} holds the character {code}, which cannot be shown or spoken" for more in ( "", f" > never[{code}]", f" > never[{code}] > label" ) ]


def test_a_tab_a_line_break_and_a_whole_emoji_are_no_bad_characters( repos ):
    data = small( misreadings=[ "one\ttwo\nthree\r\n", "\U0001f600 \u65e5 \ufffd" ] )
    assert scenes.check_scenes( data, repos ) is data


def test_half_an_emoji_written_as_a_code_in_the_file_is_refused( repo, repos ):
    path = repo / "half.scenes.json"
    path.write_text( json.dumps( small( title="Half \ud83d" ) ), encoding="utf-8" )
    with pytest.raises( ScriptError, match=r"^title holds the character U\+D83D, which cannot be shown or spoken$" ): scenes.load_scenes( path, repos )


def test_a_file_nested_very_deep_gets_a_message_and_no_crash( repos ):
    deep = []
    for _ in range( 5000 ): deep = [ deep ]
    assert problems_of( small( deep=deep ), repos ) == [ "the scene file has an unknown field 'deep'" ]


def test_a_morph_in_a_one_state_file_is_refused( repos ):
    data = small_with_one_state()
    data[ "scenes" ][ 0 ][ "motion" ] = "morph"
    assert problems_of( data, repos ) == [ "scene 'first' is a morph, which needs two states, and the file has one" ]


def test_one_state_named_twice_is_refused( repos ):
    data = small_with_one_state()
    data[ "states" ] = [ "before", "before" ]
    assert problems_of( data, repos ) == [ "states must hold one name, or two different names" ]


def test_a_second_morph_into_the_same_state_is_refused( repos ):
    """The scene just before it counts, not an earlier one."""
    data = small()
    data[ "scenes" ].append( { **data[ "scenes" ][ 2 ], "name": "fourth" } )
    assert problems_of( data, repos ) == [ "scene 'fourth' is a morph, so the scene before it must be in the other state" ]


def test_a_build_in_another_state_than_the_scene_before_it_is_refused( repos ):
    data = small()
    data[ "scenes" ][ 1 ] = { **data[ "scenes" ][ 0 ], "name": "second", "state": "after" }
    data[ "scenes" ].pop()
    assert problems_of( data, repos ) == [ "scene 'second' is a build, so it must be in the same state as the scene before it" ]


@pytest.mark.parametrize( "motion", [ "trace", "still" ] )
def test_a_trace_or_a_still_may_be_in_another_state( repos, motion ):
    data = small()
    data[ "scenes" ][ 2 ][ "motion" ] = motion
    if motion == "trace": data[ "scenes" ][ 2 ][ "route" ] = [ "a" ]
    assert scenes.check_scenes( data, repos ) is data


def test_a_first_build_may_be_in_either_state( repos ):
    data = small()
    data[ "scenes" ] = [ { **data[ "scenes" ][ 0 ], "state": "after" } ]
    assert scenes.check_scenes( data, repos ) is data


@pytest.mark.parametrize( "state, fault", [
    ( DROP, "scene 'second' is missing the field 'state'" ),
    ( 7, "scene 'second': 'state' must be text, and not blank" ),
    ( "never", "scene 'second' is in the state 'never', which is not in states" ),
], ids=[ "missing", "wrong sort", "unknown" ] )
@pytest.mark.parametrize( "motion", [ "morph", "build" ] )
def test_a_scene_after_one_with_no_usable_state_is_not_blamed_for_it( repos, motion, state, fault ):
    data = small()
    put( data, ( "scenes", 1, "state" ), state )
    data[ "scenes" ][ 2 ][ "motion" ] = motion
    assert problems_of( data, repos ) == [ fault ]


def test_a_build_with_no_usable_state_gets_one_message( repos ):
    data = small()
    data[ "scenes" ][ 1 ] = { **data[ "scenes" ][ 0 ], "name": "second", "state": "never" }
    assert problems_of( data, repos ) == [ "scene 'second' is in the state 'never', which is not in states" ]


def test_a_morph_is_not_said_to_have_one_state_when_the_file_names_none( repos ):
    data = small( states=[], elements={} )
    assert [ problem for problem in problems_of( data, repos ) if "the file has one" in problem ] == []


def split( data, name, state, source ): data[ "elements" ][ name ][ state ][ "splits_from" ] = source


def test_a_build_splits_from_a_place_in_its_own_state( repos ):
    data = small()
    split( data, "b", "before", "late" )
    assert problems_of( data, repos ) == [ "scene 'first' brings in 'b', which splits from 'late', and 'late' has no place in the state 'before'" ]


def test_a_morph_splits_from_a_place_in_the_state_it_leaves( repos ):
    data = small()
    data[ "scenes" ][ 2 ][ "shows" ] = [ "a", "late" ]
    split( data, "late", "after", "b" )
    del data[ "elements" ][ "b" ][ "after" ]
    assert scenes.check_scenes( data, repos ) is data
    data[ "elements" ][ "new" ] = { "after": { "column": 4, "row": 2, "label": "New", "kind": "cell" } }
    split( data, "late", "after", "new" )
    assert problems_of( data, repos ) == [ "scene 'third' brings in 'late', which splits from 'new', and 'new' has no place in the state 'before'" ]


def test_only_what_a_scene_brings_in_needs_a_place_to_split_from( repos ):
    """The element is on show already, so a morph moves it and nothing splits."""
    data = small()
    data[ "scenes" ][ 2 ][ "shows" ] = [ "a", "b", "late" ]
    split( data, "b", "after", "late" )
    assert scenes.check_scenes( data, repos ) is data


@pytest.mark.parametrize( "motion", [ "trace", "still" ] )
def test_a_scene_that_moves_nothing_needs_no_place_to_split_from( repos, motion ):
    """The element is new to the scene, and the scene before it is known."""
    data = small()
    data[ "scenes" ].pop()
    data[ "scenes" ][ 0 ][ "shows" ] = [ "a" ]
    if motion == "still":
        data[ "scenes" ][ 1 ][ "motion" ] = motion
        del data[ "scenes" ][ 1 ][ "route" ]
    split( data, "b", "before", "late" )
    assert scenes.check_scenes( data, repos ) is data


def test_a_split_is_not_judged_when_what_came_before_is_not_known( repos ):
    """No usable shows before it, or a morph that stays in one state, is one fault."""
    data = small()
    data[ "scenes" ][ 2 ][ "shows" ] = [ "a", "late" ]
    data[ "elements" ][ "new" ] = { "after": { "column": 4, "row": 2, "label": "New", "kind": "cell" } }
    split( data, "late", "after", "new" )
    data[ "scenes" ][ 1 ] = { **data[ "scenes" ][ 0 ], "name": "second", "shows": [] }
    assert problems_of( data, repos ) == [ "scene 'second': 'shows' must be a list of text with at least one entry" ]
    data[ "scenes" ][ 1 ].update( motion="still", shows=[ "a" ], state="after" )
    data[ "elements" ][ "late" ][ "after" ][ "splits_from" ] = "only-before"
    data[ "elements" ][ "only-before" ] = { "before": { "column": 4, "row": 2, "label": "Old", "kind": "cell" } }
    assert problems_of( data, repos ) == [ "scene 'third' is a morph, so the scene before it must be in the other state" ]


def test_a_split_after_a_scene_with_no_usable_state_is_not_judged( repos ):
    data = small()
    data[ "scenes" ][ 2 ][ "shows" ] = [ "a", "late" ]
    split( data, "late", "after", "b" )
    put( data, ( "scenes", 1, "state" ), DROP )
    assert problems_of( data, repos ) == [ "scene 'second' is missing the field 'state'" ]


def test_two_states_may_each_have_an_arrow_of_one_name( repos ):
    data = small()
    data[ "arrows" ][ "after" ] = copy.deepcopy( data[ "arrows" ][ "before" ] )
    assert scenes.check_scenes( data, repos ) is data


@pytest.mark.parametrize( "kind", [ kind for kind in scenes.KINDS if kind != "group" ] )
def test_no_other_kind_may_overlap( repos, kind ):
    """The box is two cells wide and two high, and only its far corner reaches the other element."""
    data = small( scenes=small()[ "scenes" ][ :1 ] )
    data[ "elements" ][ "a" ][ "before" ].update( column=2, width=2, height=2, kind=kind )
    data[ "elements" ][ "b" ][ "before" ].update( row=2, kind=kind )
    for entry in data[ "elements" ].values():
        for place in entry.values(): place.setdefault( "source", { "quote": "a quote" } )          # an architecture kind makes the file one that wants a source on every box
    assert problems_of( data, repos ) == [ "scene 'first' shows 'a' and 'b' in the same place" ]


@pytest.mark.parametrize( "field, value", [ ( "kind", "queue" ), ( "row", 0 ) ] )
def test_an_unsound_place_is_reported_once_and_not_as_an_overlap( repos, field, value ):
    data = small( scenes=small()[ "scenes" ][ :1 ] )
    data[ "elements" ][ "b" ][ "before" ].update( column=1, **{ field: value } )
    problems = problems_of( data, repos )
    assert len( problems ) == 1 and f"element 'b' in state 'before': '{field}' must be" in problems[ 0 ]


@pytest.mark.parametrize( "shows", [ [ "a", "b" ], [ "b", "a" ], [ "a", "a", "b" ] ], ids=repr )
def test_neighbours_that_touch_do_not_overlap( repos, shows ):
    data = small( scenes=small()[ "scenes" ][ :1 ] )
    data[ "scenes" ][ 0 ][ "shows" ] = shows
    data[ "elements" ][ "a" ][ "before" ][ "width" ] = 2
    assert scenes.check_scenes( data, repos ) is data


def test_three_faults_are_all_reported( repos ):
    data = small( title="" )
    put( data, ( "scenes", 0, "quote" ), DROP )
    put( data, ( "scenes", 2, "lines", 0, "text" ), "One. Two." )
    assert problems_of( data, repos ) == [
        "the scene file: 'title' must be text, and not blank",
        "scene 'first' is missing the field 'quote'",
        "scene 'third', line 1 holds more than one sentence",
    ]


def test_faults_of_one_scene_are_all_reported( repos ):
    data = small()
    data[ "scenes" ][ 0 ].update( route=[ "ghost" ], lines=[ { "text": "One. " + "x" * 140 + ".", "on": [ "ghost" ] }, "oops" ] )
    assert problems_of( data, repos ) == [
        "scene 'first' has a route, which only a trace may have",
        "scene 'first' has 'ghost' in its route but not in its shows",
        "scene 'first', line 1 is 146 characters long, and the most is 140",
        "scene 'first', line 1 holds more than one sentence",
        "scene 'first', line 1 has 'ghost' in its on list but not in the scene's shows",
        "scene 'first', line 2 must be an object",
    ]


@pytest.mark.parametrize( "data", [ [], "text", None, 3 ] )
def test_a_file_that_is_not_an_object_is_refused( repos, data ):
    assert problems_of( data, repos ) == [ "the scene file must be an object" ]


def walk( value, path=() ):
    """Every path of keys and indexes in a file."""
    entries = value.items() if isinstance( value, dict ) else enumerate( value ) if isinstance( value, list ) else ()
    for key, inner in entries:
        yield ( *path, key )
        yield from walk( inner, ( *path, key ) )


@pytest.mark.parametrize( "wrong", [ None, 7, "", [], {}, [ {} ], { "x": [] } ], ids=repr )
def test_a_value_of_the_wrong_sort_anywhere_is_never_a_crash( repos, wrong ):
    paths = list( walk( small() ) )
    assert len( paths ) > 80
    refused = 0
    for path in paths:
        data = small()
        put( data, path, copy.deepcopy( wrong ) )
        try:
            scenes.check_scenes( data, repos )
        except ScriptError:
            refused += 1
    assert refused > 60


def test_a_link_that_leaves_the_repo_is_refused( repo, repos, tmp_path ):
    ( tmp_path / "secret.md" ).write_text( "secret", encoding="utf-8" )
    ( repo / "link.md" ).symlink_to( tmp_path / "secret.md" )
    with pytest.raises( ScriptError, match="has a path that leaves the repo" ): scenes.find_explainer( f"{REPO}/link.md", repos )


@pytest.mark.parametrize( "target, words", [
    ( ".env", "is a file the doc viewer refuses to show" ),
    ( ".git/config", "is inside a .git folder" ),
    ( "notes.txt", "is not a .md file" ),
] )
def test_a_link_named_md_is_judged_by_where_it_lands( repo, repos, target, words ):
    if not ( repo / target ).exists(): ( repo / target ).write_text( "KEY=1", encoding="utf-8" )
    ( repo / "x.md" ).symlink_to( repo / target )
    with pytest.raises( ScriptError, match=re.escape( f"explainer '{REPO}/x.md' {words}" ) ): scenes.find_explainer( f"{REPO}/x.md", repos )


def test_a_repos_own_list_of_private_files_is_kept( repo ):
    ( repo / "draft-plan.md" ).write_text( "a draft", encoding="utf-8" )
    private = ScopeConfig( name=REPO, root=str( repo ), allowed_prefixes=(), extra_blocklist_patterns=( re.compile( "^draft-" ), ) )
    with pytest.raises( ScriptError, match="is a file the doc viewer refuses to show" ): scenes.find_explainer( f"{REPO}/draft-plan.md", { REPO: private } )


@pytest.mark.parametrize( "name", [ ".claude-memento-maya.md", ".claude-session.md", "x.md" ] )
def test_a_file_outside_the_viewers_folders_is_refused( repo, name ):
    """The repo has its manifest, and docs/x.md is a link out of the served folders."""
    ( repo / ".docview.yml" ).write_text( "version: 1\nallowed_prefixes: [ docs/ ]\nallowed_root_files: [ README.md ]\n", encoding="utf-8" )
    served = build_scope_registry( FakeConfig( { "external repos": [ REPO ], f"external repo {REPO} path": str( repo ) } ) )
    ( repo / "notes.md" ).write_text( "private", encoding="utf-8" )
    ( repo / "docs/x.md" ).symlink_to( repo / "notes.md" )
    if name != "x.md": ( repo / name ).write_text( "private", encoding="utf-8" )
    asked = f"{REPO}/{'docs/' if name == 'x.md' else ''}{name}"
    with pytest.raises( ScriptError, match=re.escape( f"explainer '{asked}' is outside the folders the doc viewer serves" ) ): scenes.find_explainer( asked, served )
    assert scenes.find_explainer( f"{REPO}/{EXPLAINER}", served ) == str( ( repo / EXPLAINER ).resolve() )


@pytest.mark.parametrize( "inside", [ ".git/notes.md", "docs/vendored/.git/notes.md" ] )
def test_a_file_inside_git_is_refused_in_every_repo( repo, repos, inside ):
    ( repo / inside ).parent.mkdir( parents=True, exist_ok=True )
    ( repo / inside ).write_text( "a note", encoding="utf-8" )
    with pytest.raises( ScriptError, match=re.escape( f"explainer '{REPO}/{inside}' is inside a .git folder" ) ): scenes.find_explainer( f"{REPO}/{inside}", repos )


def test_a_folder_named_md_is_not_an_explainer( repo, repos ):
    ( repo / "folder.md" ).mkdir()
    with pytest.raises( ScriptError, match="does not exist" ): scenes.find_explainer( f"{REPO}/folder.md", repos )


def test_find_explainer_gives_the_files_real_path( repo, repos ):
    assert scenes.find_explainer( f"{REPO}/{EXPLAINER}", repos ) == str( ( repo / EXPLAINER ).resolve() )


@pytest.mark.parametrize( "content", [ None, b"{not json", b"\xff\xfe", b"[" * 20_000 + b"]" * 20_000 ], ids=[ "no file", "not json", "not text", "too deep" ] )
def test_a_file_that_cannot_be_read_is_named( tmp_path, repos, content ):
    path = tmp_path / "broken.scenes.json"
    if content is not None: path.write_bytes( content )
    with pytest.raises( ScriptError, match=f"cannot read the scene file {re.escape( str( path ) )}: " ): scenes.load_scenes( path, repos )


# ---- where a claim comes from


def architecture_file( **sources ):
    """The small file with one architecture-kind place and the sources given."""
    data = small()
    put( data, ( "elements", "a", "before", "kind" ), "service" )
    for name, source in sources.items():
        for place in data[ "elements" ][ name ].values(): place[ "source" ] = source
    return data


def test_a_source_of_each_sort_loads_on_an_element_and_on_an_arrow( repos ):
    for source in ( { "code": "unified-headless-wrapper:uhw_kernel.gate.decide" }, { "setting": { "key": "value" } }, { "quote": "words" },
                    { "code": "repo:fn", "setting": { "a": "1", "b": "2" }, "quote": "words" } ):
        data = small()
        put( data, ( "elements", "a", "before", "source" ), copy.deepcopy( source ) )
        put( data, ( "arrows", "before", 0, "source" ), copy.deepcopy( source ) )
        assert scenes.check_scenes( data, repos ) is data


def test_a_status_with_a_setting_loads_on_an_element_and_on_an_arrow( repos ):
    data = small()
    put( data, ( "elements", "a", "before" ), { **data[ "elements" ][ "a" ][ "before" ], "status": "planned", "source": { "code": "repo:fn", "setting": { "k": "v" } } } )
    put( data, ( "arrows", "before", 0, "status" ), "built, switched off" )
    assert scenes.check_scenes( data, repos ) is data


def test_an_arrow_with_a_status_and_no_setting_is_refused( repos ):
    for source in ( DROP, { "code": "repo:fn" }, { "quote": "words" } ):
        data = small()
        put( data, ( "arrows", "before", 0, "status" ), "planned" )
        put( data, ( "arrows", "before", 0, "source" ), source )
        assert problems_of( data, repos ) == [ "arrow 1 in state 'before' has a status, so its source needs a setting" ]


def test_an_element_with_a_status_and_a_source_with_no_setting_is_refused( repos ):
    for source in ( { "code": "repo:fn" }, { "quote": "words" } ):
        data = small()
        put( data, ( "elements", "b", "before", "status" ), "planned" )
        put( data, ( "elements", "b", "before", "source" ), source )
        assert problems_of( data, repos ) == [ "element 'b' in state 'before' has a status, so its source needs a setting" ]


def test_a_status_over_a_source_that_is_not_an_object_gets_one_message( repos ):
    data = small()
    put( data, ( "elements", "a", "before", "status" ), "planned" )
    put( data, ( "elements", "a", "before", "source" ), "text" )
    assert problems_of( data, repos ) == [ f"{PLACE}: 'source' must be an object" ]


def test_a_status_over_an_empty_source_gets_both_messages( repos ):
    data = small()
    put( data, ( "elements", "a", "before", "status" ), "planned" )
    put( data, ( "elements", "a", "before", "source" ), {} )
    assert problems_of( data, repos ) == [ f"{PLACE}: 'source' holds none of code, setting or quote", f"{PLACE} has a status, so its source needs a setting" ]


def test_a_file_with_no_architecture_kind_needs_no_source_on_any_box( repos ):
    data = small()
    assert not any( place.get( "source" ) for name in "a" for place in data[ "elements" ][ name ].values() )
    assert scenes.check_scenes( data, repos ) is data


def test_a_file_with_one_architecture_kind_refuses_every_box_without_a_source( repos ):
    message = "element '{}' in state '{}' has no source, and every box of an architecture file needs one"
    assert problems_of( architecture_file(), repos ) == [ message.format( *place ) for place in ( ( "a", "before" ), ( "a", "after" ), ( "b", "after" ), ( "late", "after" ) ) ]


def test_an_architecture_file_loads_when_every_box_has_a_source( repos ):
    data = architecture_file( a={ "code": "repo:fn" }, late={ "quote": "words" } )
    put( data, ( "elements", "b", "after", "source" ), { "quote": "words" } )
    assert scenes.check_scenes( data, repos ) is data


def test_an_architecture_file_needs_no_source_on_a_group_or_on_an_arrow( repos ):
    data = architecture_file( a={ "code": "repo:fn" }, late={ "quote": "words" } )
    put( data, ( "elements", "b", "after" ), { "column": 4, "row": 1, "label": "Frame", "kind": "group" } )
    assert data[ "arrows" ][ "before" ][ 0 ][ "source" ]
    del data[ "arrows" ][ "before" ][ 0 ][ "source" ]
    assert scenes.check_scenes( data, repos ) is data


def test_an_architecture_file_with_a_source_in_the_wrong_shape_is_not_also_called_sourceless( repos ):
    data = architecture_file( a={ "code": "repo:fn" }, late={ "quote": "words" } )
    put( data, ( "elements", "b", "after", "source" ), "text" )
    assert problems_of( data, repos ) == [ "element 'b' in state 'after': 'source' must be an object" ]


@pytest.mark.parametrize( "kind", scenes.ARCHITECTURE_KINDS )
def test_each_architecture_kind_makes_a_file_an_architecture_file( repos, kind ):
    data = small()
    put( data, ( "elements", "a", "after", "kind" ), kind )
    assert len( problems_of( data, repos ) ) == 4


def test_what_is_not_a_place_does_not_make_a_file_an_architecture_file():
    assert scenes._is_architecture( { "a": { "before": "service" }, "b": "service", "c": { "before": { "kind": [ "service" ] } }, "d": { "before": { "label": "x" } } } ) is False
    assert scenes._is_architecture( { "a": { "before": { "kind": "outside" } } } ) is True


def test_a_place_that_is_not_an_object_is_not_called_sourceless_in_an_architecture_file( repos ):
    data = architecture_file( a={ "code": "repo:fn" }, late={ "quote": "words" } )
    put( data, ( "elements", "b", "after" ), "text" )
    assert problems_of( data, repos ) == [ "element 'b' in state 'after' must be an object" ]


def test_the_wiki_page_says_what_a_source_is_and_when_a_status_needs_a_setting():
    page = open( WIKI_PAGE, encoding="utf-8" ).read().split( "```json" )[ 0 ]
    for words in ( "`source`", "`code`", "`setting`", "`quote`", "architecture file", "holds a `setting`", "needs a `source`" ):
        assert words in page, words


# ---- pins

CODE_A = "unified-headless-wrapper:uhw_kernel.gate.decide"
CODE_B = "unified-headless-wrapper:uhw_trust_gate.act_rules.match_acts"


def pinned( **pins ):
    """small() with a code source on an element and on an arrow, and the given pins."""
    data = small()
    put( data, ( "elements", "a", "before", "source" ), { "code": CODE_A } )
    put( data, ( "arrows", "before", 0, "source" ), { "code": CODE_B } )
    data[ "pins" ] = pins
    return data


def test_pins_for_names_that_sources_use_load( repos ):
    data = pinned( **{ CODE_A: "0123456789", CODE_B: "abcdef0123" } )
    assert scenes.check_scenes( data, repos ) is data


def test_a_file_without_pins_loads( repos ):
    data = pinned(); del data[ "pins" ]
    assert scenes.check_scenes( data, repos ) is data


def test_a_pin_for_a_name_no_source_uses_is_refused( repos ):
    problems = problems_of( pinned( **{ CODE_A: "0123456789", "repo:other.fn": "0123456789" } ), repos )
    assert problems == [ "pins names 'repo:other.fn', which no source uses" ]


def test_a_pin_must_be_ten_lowercase_hex_digits( repos ):
    for bad in ( "0123456789a", "012345678", "0123ABCDEF", "short", "", 7, None ):
        assert any( "pins" in line and "pin of 10 lowercase hex digits" in line for line in problems_of( pinned( **{ CODE_A: bad } ), repos ) )


def test_pins_must_be_an_object_of_code_names( repos ):
    data = pinned(); data[ "pins" ] = [ "x" ]
    assert any( "pins" in line and "must be an object" in line for line in problems_of( data, repos ) )
    assert any( "pins" in line and "code names" in line for line in problems_of( pinned( **{ "no repo": "0123456789" } ), repos ) )


def test_pins_with_no_sources_at_all_are_refused_by_name( repos ):
    data = small(); data[ "pins" ] = { CODE_A: "0123456789" }
    assert problems_of( data, repos ) == [ f"pins names '{CODE_A}', which no source uses" ]


def test_a_source_that_is_not_an_object_names_no_pin( repos ):
    data = pinned( **{ CODE_B: "0123456789" } )
    put( data, ( "arrows", "before", 0, "source" ), "text" )
    lines = problems_of( data, repos )
    assert f"pins names '{CODE_B}', which no source uses" in lines
    assert f"pins names '{CODE_A}', which no source uses" not in lines


def test_read_sources_lists_elements_then_arrows_and_skips_those_with_none():
    data = {
        "elements" : { "a": { "now": { "source": { "code": "r:x" } }, "then": {} } },
        "arrows"   : { "now": [ {}, { "source": { "quote": "q" } } ] }
    }
    assert scenes.read_sources( data ) == [ ( "element 'a' in state 'now'", { "code": "r:x" } ), ( "arrow 2 in state 'now'", { "quote": "q" } ) ]
    assert scenes.read_sources( {} ) == []


# ---- the pause, the key point, and who wrote the words

@pytest.mark.parametrize( "name, value", [
    ( "pause", 0 ), ( "pause", 2.5 ), ( "pause", 10 ), ( "key_point", "x" * 60 ), ( "key_point_page", True ), ( "key_point_by", "someone" ),
] )
def test_a_scene_takes_each_new_setting( repos, name, value ):
    data = small()
    put( data, ( "scenes", 0, name ), value )
    assert scenes.check_scenes( data, repos ) is data


def test_a_line_takes_the_name_of_who_wrote_it( repos ):
    data = small()
    put( data, ( "scenes", 0, "lines", 0, "written_by" ), "someone" )
    assert scenes.check_scenes( data, repos ) is data


@pytest.mark.parametrize( "name, value, wanted", [
    ( "pause", -0.1, "must be a number from 0 to 10" ),
    ( "pause", 10.1, "must be a number from 0 to 10" ),
    ( "pause", float( "nan" ), "must be a number from 0 to 10" ),
    ( "pause", True, "must be a number from 0 to 10" ),
    ( "pause", "1", "must be a number from 0 to 10" ),
    ( "key_point", "x" * 61, "must be one line of text, not blank, of at most 60 characters" ),
    ( "key_point", "  ", "must be one line of text, not blank, of at most 60 characters" ),
    ( "key_point", "one\ntwo", "must be one line of text, not blank, of at most 60 characters" ),
    ( "key_point", 7, "must be one line of text, not blank, of at most 60 characters" ),
    ( "key_point_page", "yes", "must be true or false" ),
    ( "key_point_by", "", "must be text, and not blank" ),
] )
def test_a_new_setting_of_the_wrong_sort_is_refused( repos, name, value, wanted ):
    data = small()
    put( data, ( "scenes", 0, name ), value )
    assert problems_of( data, repos ) == [ f"scene 'first': '{name}' {wanted}" ]


def test_a_blank_writer_of_a_line_is_refused( repos ):
    data = small()
    put( data, ( "scenes", 0, "lines", 0, "written_by" ), " " )
    assert problems_of( data, repos ) == [ "scene 'first', line 1: 'written_by' must be text, and not blank" ]


@pytest.mark.parametrize( "speaker, fine", [ ( "Maria", True ), ( "Mr. Radio", True ), ( "maria", False ), ( "Nora", False ), ( 3, False ) ] )
def test_a_line_names_one_of_the_two_voices_or_nobody( repos, speaker, fine ):
    data = small()
    data[ "scenes" ][ 0 ][ "lines" ][ 0 ][ "speaker" ] = speaker
    if fine:
        assert scenes.check_scenes( data, repos ) is data
        return
    with pytest.raises( ScriptError, match='\'speaker\' must be "Maria" or "Mr. Radio"' ):
        scenes.check_scenes( data, repos )
