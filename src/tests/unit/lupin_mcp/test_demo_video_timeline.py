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
    with mod.recording_actions( timeline, targets, hold=lambda *held: None ):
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


class AnyCheck:
    def __call__( self, url ): return True


def left_the_auth_pages( url ): return True


@pytest.mark.parametrize( "check, expected", [
    ( left_the_auth_pages, "function left_the_auth_pages" ),
    ( AnyCheck(), "function AnyCheck" ),
] )
def test_a_function_target_is_named_and_not_printed_as_an_address( check, expected ):
    assert mod.describe_target( "Page", "wait_for_url", None, ( check, ) ) == expected


class HeldPage:
    """A page whose waits and clicks are written to one log."""

    def __init__( self, log ): self.log = log

    def wait_for_timeout( self, milliseconds ): self.log.append( ( "wait", milliseconds ) )

    def click( self, selector ): self.log.append( ( "click", selector ) )

    def goto( self, url ): self.log.append( ( "goto", url ) )


def test_only_a_click_is_held_first_and_the_hold_is_not_noted():
    log, timeline = [], mod.ActionTimeline( clock=Clock() )
    targets       = [ ( HeldPage, name ) for name in ( "wait_for_timeout", "click", "goto" ) ]
    # The class is not named "Page", so tell the default hold which kind of instance it holds.
    hold          = lambda class_name, instance, seconds: mod.hold_before_click( "Page", instance, seconds )
    with mod.recording_actions( timeline, targets, hold=hold ):
        page = HeldPage( log )
        page.goto( "/a" )
        page.click( "#save" )
    assert log == [ ( "goto", "/a" ), ( "wait", 1000.0 ), ( "click", "#save" ) ]
    assert [ a[ "action" ] for a in timeline.actions ] == [ "HeldPage.goto", "HeldPage.click" ]
    assert timeline.holding is False


def test_a_locator_is_held_on_its_page_and_a_mouse_by_sleeping( monkeypatch ):
    log, slept = [], []
    monkeypatch.setattr( mod.time, "sleep", slept.append )
    mod.hold_before_click( "Locator", types.SimpleNamespace( page=HeldPage( log ) ), 0.5 )
    mod.hold_before_click( "Mouse", object(), 0.25 )
    assert log == [ ( "wait", 500.0 ) ] and slept == [ 0.25 ]


def test_a_hold_that_raises_leaves_the_timeline_noting():
    timeline = mod.ActionTimeline( clock=Clock() )

    def closed( *held ): raise RuntimeError( "page closed" )

    with mod.recording_actions( timeline, [ ( HeldPage, "click" ) ], hold=closed ):
        with pytest.raises( RuntimeError, match="page closed" ):
            HeldPage( [] ).click( "#save" )
    assert timeline.holding is False and timeline.actions == []


def test_a_click_is_held_for_the_pause_it_is_given_and_a_zero_pause_holds_nothing():
    for pause, expected in ( ( 2.5, [ ( "wait", 2500.0 ), ( "click", "#a" ) ] ), ( 0, [ ( "click", "#a" ) ] ) ):
        log  = []
        hold = lambda class_name, instance, seconds: mod.hold_before_click( "Page", instance, seconds )
        with mod.recording_actions( mod.ActionTimeline( clock=Clock() ), [ ( HeldPage, "click" ) ], hold=hold, pause=pause ):
            HeldPage( log ).click( "#a" )
        assert log == expected


@pytest.mark.parametrize( "environ, expected", [ ( { }, mod.CLICK_PAUSE_SECONDS ), ( { mod.CLICK_PAUSE_ENV: "0" }, 0.0 ), ( { mod.CLICK_PAUSE_ENV: "2.5" }, 2.5 ) ] )
def test_the_click_pause_comes_from_the_environment_and_defaults_to_one_second( environ, expected ):
    assert mod.read_click_pause( environ ) == expected


@pytest.mark.parametrize( "raw", [ "-1", "soon", "nan", "inf", "" ] )
def test_a_bad_click_pause_is_refused_and_not_ignored( raw ):
    with pytest.raises( ValueError, match="LUPIN_TEST_DEMO_CLICK_PAUSE" ):
        mod.read_click_pause( { mod.CLICK_PAUSE_ENV: raw } )


def test_a_recorded_test_reads_its_pause_before_it_opens_the_page( tmp_path ):
    request = fake_request( tmp_path / "out" )
    with pytest.raises( ValueError, match="CLICK_PAUSE" ):
        list( mod.record_demo_timeline( request, { mod.TIMELINE_ENV: "1", mod.CLICK_PAUSE_ENV: "x" } ) )
    assert request.asked == []
