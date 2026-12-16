"""Unit tests for lupin_mcp.demo_video.timeline, with a fake clock and Playwright fakes."""

import json
import types

import pytest
from playwright.sync_api import _generated as playwright_api

from lupin_mcp.demo_video import timeline as mod


class Clock:
    """Advance one second on every reading."""

    def __init__( self ):
        self.now = 100.0

    def __call__( self ):
        self.now += 1.0
        return self.now


class Page:
    def goto( self, url ): return f"went {url}"

    def click( self, selector ): raise RuntimeError( selector )


class Locator:
    def __str__( self ): return "<Locator frame=<Frame> selector='#save'>"

    def fill( self, value ): return None


def test_a_timeline_times_actions_from_its_start():
    timeline = mod.ActionTimeline( clock=Clock() )
    assert timeline.last_action_seconds == 0
    timeline.record( "Page.goto", "/x", 102.0 )
    assert timeline.actions == [ { "t": 1.0, "end": 1.0, "action": "Page.goto", "target": "/x" } ]
    assert timeline.last_action_seconds == 1.0


@pytest.mark.parametrize( "class_name, method, instance, args, expected", [
    ( "Locator", "fill", Locator(), ( "secret",), "#save" ),
    ( "Page", "goto", None, ( "http://h/app/x?q=abc#frag", ), "http://h/app/x" ),
    ( "Page", "wait_for_url", None, ( "**/done?x=1", ), "**/done" ),
    ( "Page", "click", None, ( "text=Save?", ), "text=Save?" ),
    ( "Page", "click", None, (), "" ),
    ( "Page", "wait_for_timeout", None, ( 500, ), "" ),
    ( "Keyboard", "type", None, ( "secret", ), "" ),
] )
def test_describe_target_never_repeats_typed_text( class_name, method, instance, args, expected ):
    assert mod.describe_target( class_name, method, instance, args ) == expected


def test_every_listed_method_exists_on_the_installed_playwright():
    pairs = mod.action_targets()
    assert all( callable( getattr( cls, name ) ) for cls, name in pairs )
    named = { ( cls.__name__, name ) for cls, name in pairs }
    assert { ( "Page", "goto" ), ( "Locator", "click" ), ( "LocatorAssertions", "to_be_visible" ),
             ( "PageAssertions", "not_to_have_url" ) } <= named


def test_recording_notes_calls_that_return_or_raise_and_restores_the_methods():
    timeline        = mod.ActionTimeline( clock=Clock() )
    goto, fill      = Page.goto, Locator.fill
    targets         = [ ( Page, "goto" ), ( Page, "click" ), ( Locator, "fill" ) ]
    with mod.recording_actions( timeline, targets ):
        assert Page().goto( "/a" ) == "went /a"
        with pytest.raises( RuntimeError, match="#gone" ):
            Page().click( "#gone" )
        Locator().fill( "secret" )
    assert [ ( a[ "action" ], a[ "target" ] ) for a in timeline.actions ] == [
        ( "Page.goto", "/a" ), ( "Page.click", "#gone" ), ( "Locator.fill", "#save" ) ]
    assert ( Page.goto, Locator.fill ) == ( goto, fill )


def test_recording_refuses_a_missing_method_and_restores_the_others():
    goto = Page.goto
    with pytest.raises( AttributeError ):
        with mod.recording_actions( mod.ActionTimeline(), [ ( Page, "goto" ), ( Page, "vanished" ) ] ):
            pass  # pragma: no cover -- entering raises
    assert Page.goto is goto


def test_recording_defaults_to_the_playwright_methods():
    original = playwright_api.Page.goto
    with mod.recording_actions( mod.ActionTimeline() ):
        assert playwright_api.Page.goto is not original
    assert playwright_api.Page.goto is original


def fake_request( folder, names=( "page", ) ):
    asked = []

    def getfixturevalue( name ):
        asked.append( name )
        return str( folder ) if name == "output_path" else object()

    return types.SimpleNamespace( fixturenames=list( names ), getfixturevalue=getfixturevalue,
                                  node=types.SimpleNamespace( nodeid="t.py::test_x" ), asked=asked )


@pytest.mark.parametrize( "environ, names", [ ( {}, ( "page", ) ), ( { mod.TIMELINE_ENV: "1" }, () ) ] )
def test_an_ordinary_test_is_left_alone( tmp_path, environ, names ):
    request = fake_request( tmp_path / "out", names )
    assert len( list( mod.record_demo_timeline( request, environ ) ) ) == 1
    assert request.asked == []
    assert not ( tmp_path / "out" ).exists()


def test_a_recorded_test_writes_its_timeline_beside_the_video( tmp_path ):
    request = fake_request( tmp_path / "out" )
    assert len( list( mod.record_demo_timeline( request, { mod.TIMELINE_ENV: "1" } ) ) ) == 1
    data = json.loads( ( tmp_path / "out" / "timeline.json" ).read_text() )
    assert data == { "test": "t.py::test_x", "last_action_seconds": 0, "actions": [] }
    assert request.asked == [ "page", "output_path" ]


def test_action_targets_lists_the_methods_of_the_classes_it_is_given():
    api = types.SimpleNamespace()
    for class_name, names in mod.ACTION_METHODS.items():
        setattr( api, class_name, type( class_name, (), { name: None for name in names } ) )
    for class_name in mod.ASSERTION_CLASSES:
        setattr( api, class_name, type( class_name, (), { "to_be": None, "not_to_be": None, "other": None } ) )
    pairs = mod.action_targets( api )
    assert ( api.Page, "goto" ) in pairs
    assert [ name for cls, name in pairs if cls.__name__ in mod.ASSERTION_CLASSES ] == [ "to_be", "not_to_be" ] * len( mod.ASSERTION_CLASSES )
