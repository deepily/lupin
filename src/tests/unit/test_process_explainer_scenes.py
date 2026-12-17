"""The process explainer's scene file: what its reader takes, and every fault it refuses."""

import copy
import json
import re
import subprocess

import pytest

import cosa.utils.util as cu
from cosa.agents.process_explainer import scenes
from cosa.rest.routers._scope_registry import ScopeConfig, build_scope_registry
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
        "elements"      : { "a": { "before": at( 1 ), "after": at( 2 ) }, "b": { "before": at( 3 ), "after": at( 4 ) }, "late": { "after": at( 1, 2 ) } },
        "arrows"        : { "before": [ { "name": "ab", "from": "a", "to": "b" } ], "after": [] },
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
    assert kinds == set( scenes.KINDS )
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


def test_the_wiki_page_names_every_field_kind_and_motion():
    page   = open( WIKI_PAGE, encoding="utf-8" ).read().split( "```json" )[ 0 ]
    tables = ( scenes.FILE_FIELDS, scenes.GRID_FIELDS, scenes.CARD_FIELDS, scenes.PLACE_FIELDS, scenes.ARROW_FIELDS, scenes.SCENE_FIELDS, scenes.LINE_FIELDS )
    names  = { name for required, optional in tables for name in ( *required, *optional ) }
    assert len( names ) > 25
    assert [ name for name in sorted( names | set( scenes.KINDS ) | set( scenes.MOTIONS ) ) if f"`{name}`" not in page ] == []


OPTIONAL = [
    ( ( "speaker", ), "Maria" ),
    ( ( "title_card", ), { "heading": "A heading", "lines": [ "One", "Two" ] } ),
    ( ( "title_card", ), { "heading": "A heading" } ),
    ( ( "closing_card", ), { "heading": "The end", "lines": [] } ),
    ( ( "elements", "b", "before", "width" ), 2 ),
    ( ( "elements", "b", "before", "height" ), 2 ),
    ( ( "elements", "b", "before", "splits_from" ), "a" ),
    ( ( "arrows", "before", 0, "label" ), "asks" ),
    ( ( "scenes", 0, "scale_note" ), True ),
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


def test_the_optional_fields_tested_are_all_of_them():
    """The route has tests of its own, because a trace must have one and no other scene may."""
    tables = ( scenes.FILE_FIELDS, scenes.CARD_FIELDS, scenes.PLACE_FIELDS, scenes.ARROW_FIELDS, scenes.SCENE_FIELDS, scenes.LINE_FIELDS )
    tested = { path[ -1 ] for path, _ in OPTIONAL } | { "lines", "route" }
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
    "element state"         : ( ( "elements", "late", "never" ), { }, "element 'late' has a place in 'never', which is not in states" ),
    "place field"           : ( ( "elements", "a", "before", "label" ), DROP, f"{PLACE} is missing the field 'label'" ),
    "place with more"       : ( ( "elements", "a", "before", "colour" ), "red", f"{PLACE} has an unknown field 'colour'" ),
    "place without a column": ( ( "elements", "a", "before", "column" ), 0, f"{PLACE}: 'column' must be a whole number, 1 or more" ),
    "kind"                  : ( ( "elements", "a", "before", "kind" ), "queue",
                                f"{PLACE}: 'kind' must be one of section, reviewer, cell, finding, card, person, group" ),
    "split from nothing"    : ( ( "elements", "a", "before", "splits_from" ), "ghost", f"{PLACE} splits from 'ghost', which is not another element" ),
    "split from itself"     : ( ( "elements", "a", "before", "splits_from" ), "a", f"{PLACE} splits from 'a', which is not another element" ),
    "outside, to the right" : ( ( "elements", "b", "before", "width" ), 3, "element 'b' in state 'before' reaches outside the grid" ),
    "outside, below"        : ( ( "elements", "late", "after", "height" ), 2, "element 'late' in state 'after' reaches outside the grid" ),
    "arrows of a state"     : ( ( "arrows", "after" ), DROP, "arrows is missing the field 'after'" ),
    "arrows of no state"    : ( ( "arrows", "never" ), [], "arrows has an unknown field 'never'" ),
    "arrow from nothing"    : ( ( "arrows", "before", 0, "from" ), "ghost", "arrow 1 in state 'before' goes from 'ghost', which is not an element of that state" ),
    "arrow to another state": ( ( "arrows", "before", 0, "to" ), "late", "arrow 1 in state 'before' goes to 'late', which is not an element of that state" ),
    "arrow without a name"  : ( ( "arrows", "before", 0, "name" ), DROP, "arrow 1 in state 'before' is missing the field 'name'" ),
    "arrow name twice"      : ( ( "arrows", "after" ), [ { "name": "x", "from": "a", "to": "b" }, { "name": "x", "from": "b", "to": "a" } ],
                                "arrow 2 in state 'after' repeats the name 'x'" ),
    "scene not an object"   : ( ( "scenes", 0 ), "first", "scene 1 must be an object" ),
    "scene without a name"  : ( ( "scenes", 0, "name" ), DROP, "scene 1 is missing the field 'name'" ),
    "scene name twice"      : ( ( "scenes", 1, "name" ), "first", "scene 2 repeats the name 'first'" ),
    "scene with a time"     : ( ( "scenes", 0, "seconds" ), 4, "scene 'first' has an unknown field 'seconds'" ),
    "motion"                : ( ( "scenes", 0, "motion" ), "spin", "scene 'first': 'motion' must be one of build, trace, morph, still" ),
    "scale note"            : ( ( "scenes", 0, "scale_note" ), "yes", "scene 'first': 'scale_note' must be true or false" ),
    "scene state"           : ( ( "scenes", 1, "state" ), "never", "scene 'second' is in the state 'never', which is not in states" ),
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
    "on outside shows"      : ( ( "scenes", 0, "lines", 0, "on" ), [ "late" ], "scene 'first', line 1 has 'late' in its on list but not in the scene's shows" ),
    "route outside shows"   : ( ( "scenes", 1, "route" ), [ "a", "late" ], "scene 'second' has 'late' in its route but not in its shows" ),
    "route on a build"      : ( ( "scenes", 0, "route" ), [ "a" ], "scene 'first' has a route, which only a trace may have" ),
    "trace with no route"   : ( ( "scenes", 1, "route" ), DROP, "scene 'second' is a trace, so it needs a route" ),
    "trace, empty route"    : ( ( "scenes", 1, "route" ), [], "scene 'second' is a trace, so it needs a route" ),
    "morph comes first"     : ( ( "scenes", 0, "motion" ), "morph", "scene 'first' is a morph, so the scene before it must be in the other state" ),
    "morph, same state"     : ( ( "scenes", 2, "state" ), "before", "scene 'third' is a morph, so the scene before it must be in the other state" ),
    "unserved repo"         : ( ( "explainer", ), "elsewhere/docs/a.md", "explainer 'elsewhere/docs/a.md' is in the repo 'elsewhere', which Lupin does not serve here" ),
    "explainer not there"   : ( ( "explainer", ), f"{REPO}/docs/none.md", f"explainer '{REPO}/docs/none.md' does not exist" ),
    "explainer is a folder" : ( ( "explainer", ), f"{REPO}/docs", f"explainer '{REPO}/docs' does not exist" ),
    "explainer climbs out"  : ( ( "explainer", ), f"{REPO}/../secret.md", f"explainer '{REPO}/../secret.md' has a path that leaves the repo '{REPO}'" ),
}


@pytest.mark.parametrize( "path, value, message", REFUSED.values(), ids=REFUSED )
def test_one_fault_gives_one_message( repos, path, value, message ):
    data = small()
    put( data, path, value )
    assert problems_of( data, repos ) == [ message ]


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


@pytest.mark.parametrize( "kind", [ kind for kind in scenes.KINDS if kind != "group" ] )
def test_no_other_kind_may_overlap( repos, kind ):
    """The box is two cells wide and two high, and only its far corner reaches the other element."""
    data = small( scenes=small()[ "scenes" ][ :1 ] )
    data[ "elements" ][ "a" ][ "before" ].update( column=2, width=2, height=2, kind=kind )
    data[ "elements" ][ "b" ][ "before" ].update( row=2, kind=kind )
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


def test_find_explainer_gives_the_files_real_path( repo, repos ):
    assert scenes.find_explainer( f"{REPO}/{EXPLAINER}", repos ) == str( ( repo / EXPLAINER ).resolve() )


@pytest.mark.parametrize( "content", [ None, b"{not json", b"\xff\xfe" ] )
def test_a_file_that_cannot_be_read_is_named( tmp_path, repos, content ):
    path = tmp_path / "broken.scenes.json"
    if content is not None: path.write_bytes( content )
    with pytest.raises( ScriptError, match=f"cannot read the scene file {re.escape( str( path ) )}: " ): scenes.load_scenes( path, repos )
