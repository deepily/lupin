"""
Note each browser action of an E2E test and when it happened, beside the run's video.

The test-suite job turns this on for a demo recording. The narration writer reads the
resulting timeline.json, and the composer trims the video just after its last action.
"""

import contextlib
import json
import math
import os
import time
import functools

# Set by the test-suite job for a recording run; nothing else turns the timeline on.
TIMELINE_ENV  = "LUPIN_TEST_DEMO_TIMELINE"
# Set by the test-suite job from `demo video click pause seconds`; the pause before each click, in seconds.
CLICK_PAUSE_ENV = "LUPIN_TEST_DEMO_CLICK_PAUSE"
TIMELINE_NAME = "timeline.json"

# Calls that act on the page or wait for it. Values typed into a page are never noted.
ACTION_METHODS = {
    "Page"     : ( "goto", "reload", "go_back", "click", "dblclick", "fill", "type", "press", "check", "uncheck",
                   "select_option", "hover", "tap", "set_input_files", "drag_and_drop", "wait_for_selector",
                   "wait_for_load_state", "wait_for_function", "wait_for_timeout", "wait_for_url" ),
    "Locator"  : ( "click", "dblclick", "fill", "type", "press", "press_sequentially", "check", "uncheck",
                   "set_checked", "select_option", "hover", "tap", "set_input_files", "drag_to", "focus",
                   "clear", "wait_for", "scroll_into_view_if_needed" ),
    "Keyboard" : ( "press", "type", "insert_text" ),
    "Mouse"    : ( "click", "dblclick", "wheel" ),
}
ASSERTION_CLASSES  = ( "LocatorAssertions", "PageAssertions" )
# While recording, the picture is held before each of these so a viewer sees what is about to be clicked.
CLICK_METHODS       = ( "click", "dblclick", "tap" )
CLICK_PAUSE_SECONDS = 1.0
# Methods whose first argument is a selector or an address, never typed text.
PAGE_TARGET_METHODS = ( "goto", "click", "dblclick", "fill", "type", "press", "check", "uncheck", "select_option",
                        "hover", "tap", "set_input_files", "drag_and_drop", "wait_for_selector", "wait_for_url" )


class ActionTimeline:
    """The actions of one test, timed in seconds from the moment the page opened."""

    def __init__( self, clock=time.monotonic ):
        """
        Start the timeline.

        Requires:
            - clock returns seconds and never goes backwards

        Ensures:
            - times are counted from this call
        """
        self.clock   = clock
        self.started = clock()
        self.actions = []
        self.holding = False

    def record( self, action, target, began ):
        """
        Note one finished action.

        Requires:
            - began is a reading of the same clock, taken before the action ran

        Ensures:
            - appends t (start), end, action and target, with times rounded to the millisecond
        """
        self.actions.append( {
            "t"      : round( began - self.started, 3 ),
            "end"    : round( self.clock() - self.started, 3 ),
            "action" : action,
            "target" : target,
        } )

    @property
    def last_action_seconds( self ):
        """
        Say when the last action finished.

        Ensures:
            - returns the latest end time, or 0 when nothing was noted
        """
        return max( ( entry[ "end" ] for entry in self.actions ), default=0 )


def describe_target( class_name, method_name, instance, args ):
    """
    Say what an action was aimed at, without repeating anything typed.

    Requires:
        - instance is the object the method was called on and args its positional arguments

    Ensures:
        - a locator is named by its selector
        - a page call is named by its selector or address, with any query and fragment removed from an address
        - a page call given a function, such as a wait_for_url check, is named "function <its name>"
        - every other call is named by an empty string
    """
    if class_name == "Locator":
        text = str( instance )
        return text.partition( "selector=" )[ 2 ].rstrip( ">" ).strip( "'\"" )
    if class_name == "Page" and method_name in PAGE_TARGET_METHODS and args:
        if callable( args[ 0 ] ):
            # A functools.partial or a callable object has no __name__ of its own.
            return f"function {args[ 0 ].__name__ if hasattr( args[ 0 ], '__name__' ) else type( args[ 0 ] ).__name__}"
        target = str( args[ 0 ] )
        if method_name in ( "goto", "wait_for_url" ):
            target = target.partition( "#" )[ 0 ].partition( "?" )[ 0 ]
        return target
    return ""


def action_targets( api=None ):
    """
    List the Playwright methods the timeline watches.

    Requires:
        - api is None for Playwright's own classes, or holds those named in ACTION_METHODS and ASSERTION_CLASSES

    Ensures:
        - returns ( class, method name ) pairs, the assertion classes' every to_ and not_to_ check included
    """
    if api is None:
        # Imported here: the job imports this module, and must not load Playwright to read a switch.
        from playwright.sync_api import _generated as api
    pairs = [ ( getattr( api, class_name ), name ) for class_name, names in ACTION_METHODS.items() for name in names ]
    for class_name in ASSERTION_CLASSES:
        cls = getattr( api, class_name )
        pairs += [ ( cls, name ) for name in vars( cls ) if name.startswith( ( "to_", "not_to_" ) ) ]
    return pairs


def read_click_pause( environ ):
    """
    Read the pause before each click.

    Requires:
        - environ maps names to strings

    Ensures:
        - returns CLICK_PAUSE_SECONDS when CLICK_PAUSE_ENV is not set
        - otherwise returns that value as a float, 0 meaning no pause

    Raises:
        - ValueError when the value is not a finite number of at least 0, so a bad setting is never ignored
    """
    raw = environ.get( CLICK_PAUSE_ENV )
    if raw is None: return CLICK_PAUSE_SECONDS
    try:
        seconds = float( raw )
    except ValueError:
        seconds = math.nan
    if not math.isfinite( seconds ) or seconds < 0:
        raise ValueError( f"{CLICK_PAUSE_ENV} must be a number of seconds of at least 0, got {raw!r}" )
    return seconds


def hold_before_click( class_name, instance, seconds ):
    """
    Keep the picture still before a click.

    Requires:
        - instance is a Page, a Locator or a Mouse, named by class_name

    Ensures:
        - waits on the instance's page, so routes the test answers itself are still served
        - a mouse has no page, so the wait is a plain sleep
    """
    if class_name == "Mouse":
        time.sleep( seconds )
        return
    page = instance if class_name == "Page" else instance.page
    page.wait_for_timeout( seconds * 1000 )


def _watched( timeline, class_name, name, original, hold, pause ):
    """
    Wrap one method so that each call is noted.

    Ensures:
        - the call's arguments, result and exception pass through unchanged
        - the action is noted whether the call returns or raises
        - a click is held for pause seconds first, and its start time is read after the hold; a pause of 0 holds nothing
        - calls the hold itself makes are passed through and not noted
    """
    @functools.wraps( original )
    def wrapper( self, *args, **kwargs ):
        if timeline.holding:
            return original( self, *args, **kwargs )
        if name in CLICK_METHODS and pause > 0:
            timeline.holding = True
            try:
                hold( class_name, self, pause )
            finally:
                timeline.holding = False
        began = timeline.clock()
        try:
            return original( self, *args, **kwargs )
        finally:
            timeline.record( f"{class_name}.{name}", describe_target( class_name, name, self, args ), began )
    return wrapper


@contextlib.contextmanager
def recording_actions( timeline, targets=None, hold=hold_before_click, pause=CLICK_PAUSE_SECONDS ):
    """
    Watch the Playwright methods for the length of a with block.

    Requires:
        - targets is a list of ( class, method name ) pairs, or None for action_targets()
        - pause is the seconds each click is held first, at least 0

    Ensures:
        - every listed method notes its calls on timeline
        - every click, double click and tap is held first by hold( class_name, instance, seconds )
        - the original methods are back on exit, also after an exception

    Raises:
        - AttributeError if a listed method does not exist, so a Playwright upgrade cannot drop one silently
    """
    replaced = []
    try:
        for cls, name in ( action_targets() if targets is None else targets ):
            original = getattr( cls, name )
            replaced.append( ( cls, name, original ) )
            setattr( cls, name, _watched( timeline, cls.__name__, name, original, hold, pause ) )
        yield timeline
    finally:
        for cls, name, original in reversed( replaced ):
            setattr( cls, name, original )


def record_demo_timeline( request, environ=os.environ ):
    """
    Run one test with its browser actions timed, when a demo recording asked for it.

    Requires:
        - request is the pytest request of a function-scoped fixture that yields from this generator
        - pytest-playwright supplies the page and output_path fixtures

    Ensures:
        - does nothing unless TIMELINE_ENV is "1" and the test uses a page
        - each click is held for read_click_pause( environ ) seconds
        - otherwise writes timeline.json into the test's output folder, beside its video
    """
    if environ.get( TIMELINE_ENV ) != "1" or "page" not in request.fixturenames:
        yield
        return
    pause    = read_click_pause( environ )
    request.getfixturevalue( "page" )
    folder   = request.getfixturevalue( "output_path" )
    timeline = ActionTimeline()
    with recording_actions( timeline, pause=pause ):
        yield
    os.makedirs( folder, exist_ok=True )
    with open( os.path.join( folder, TIMELINE_NAME ), "w", encoding="utf-8" ) as handle:
        json.dump( {
            "test"                : request.node.nodeid,
            "last_action_seconds" : timeline.last_action_seconds,
            "actions"             : timeline.actions,
        }, handle, indent=2 )
