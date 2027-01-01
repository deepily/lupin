"""
The demo replay runner: venues, logins, the folder, step names and the run-time deny-list.

Real headless chromium replays scripts against two made-up origins, one per venue, served by route stubs.
No server and no network are needed. The branches a real browser cannot reach cheaply
(a login that never finishes, a browser that crashes) use small fakes.

Venue: :7999 (unit tier).
"""

import contextlib
import datetime
import json
import re
import secrets

import pytest
from playwright.sync_api import sync_playwright

from cosa.config.configuration_manager import MissingConfigKeyError
from lupin_mcp.demo_video import demo_replay, demo_script
from lupin_mcp.demo_video.compose import read_actions, read_trim_seconds

DEV_ORIGIN  = "http://dev-venue.test"
TEST_ORIGIN = "http://test-venue.test"
TOKEN       = "tok-" + secrets.token_hex( 8 )   # made fresh each run, so no secret-looking literal is committed
PASSWORD    = "pw-" + secrets.token_hex( 8 )
EMAIL       = "demo-account@example.com"

HOME = """<html><body>
<button id="open" onclick="document.getElementById('panel').hidden=false">Open panel</button>
<div id="panel" hidden>The panel</div>
<input id="q" aria-label="search">
<button id="ping" onclick="fetch('/api/ping',{method:'POST'}).catch(()=>{})">Ping</button>
<button id="danger">Send it all</button>
<button id="after">After</button>
<button id="admin-write" onclick="fetch('/admin/users/7/status',{method:'PUT'}).catch(()=>{})">Switch</button>
<button id="late">Open</button>
<button id="slow" disabled>Open</button>
<button id="parent" title="Delete the row"><svg id="icon" width="20" height="20"><rect width="20" height="20"/></svg></button>
<button id="sockets" onclick="for ( const path of [ '/ws/queue/a', '/api/ws/pcm-tts?voice_id=x' ] ) { const s = new WebSocket( location.origin.replace( 'http', 'ws' ) + path ); }">Sockets</button>
<button id="init" onclick="fetch('/api/init').catch(()=>{})">Settings</button>
<button id="worker" onclick="fetch('/api/seen-'+typeof Worker+'-'+typeof SharedWorker,{method:'POST'}).catch(()=>{})">Work</button>
<button id="remove" onclick="if ( confirm('Sure?') ) fetch('/api/job/1',{method:'DELETE'}).catch(()=>{})">Delete</button>
<button id="away" onclick="fetch('http://dev-venue.test/api/x',{method:'DELETE'}).catch(()=>{})">Away</button>
<button id="card" onclick="fetch('/api/get-speech-elevenlabs',{method:'POST'}).catch(()=>{});fetch('/api/v2/ask',{method:'POST'}).catch(()=>{});fetch('/api/notify/response',{method:'POST'}).catch(()=>{})">Open card</button>
<button id="tidy" onclick="if ( confirm('Sure?') ) fetch('/api/confirmed')">Tidy</button>
<button id="s1" onclick="fetch('/api/x',{method:'POST'})">Speak</button>
<iframe id="frame" style="width:106px;height:56px" srcdoc="<body style='margin:8px'><button aria-label='Delete' style='width:90px;height:40px' onclick=&quot;fetch('/api/pressed')&quot;></button></body>"></iframe>
<iframe id="toggle" style="width:106px;height:56px" srcdoc="<body style='margin:8px'><button style='width:90px;height:40px' onclick=&quot;fetch('/api/toggled')&quot;>Panel</button></body>"></iframe>
<a id="leave" href="http://outside.test/api/page">Elsewhere</a>
<a id="leave-tab" href="http://outside.test/api/page" target="_blank">Elsewhere in a tab</a>
<button id="hover" onmouseover="this.textContent='Delete user'">Open</button>
<script>
setTimeout( () => { document.getElementById( 'late' ).textContent = 'Delete user'; }, 300 );
setTimeout( () => { const slow = document.getElementById( 'slow' ); slow.textContent = 'Delete user'; slow.disabled = false; }, 600 );
</script>
</body></html>"""
LOGIN = """<html><body>
<input data-testid="login-email-input"><input data-testid="login-password-input" type="password">
<button data-testid="login-submit-btn" onclick="location.href='/app/home'">Log in</button>
</body></html>"""


ARRIVED = []   # every API request that reached a venue, newest last


def stub_pages( route ):
    """Answer a venue's pages from memory."""
    path = route.request.url.partition( "?" )[ 0 ].split( ".test", 1 )[ 1 ]
    if path == "/app/auth/login": route.fulfill( status=200, content_type="text/html", body=LOGIN )
    elif path == "/app/home":     route.fulfill( status=200, content_type="text/html", body=HOME )
    elif path == "/app/spin":     route.fulfill( status=200, content_type="text/html", body="<script>setTimeout( () => { for ( ;; ); }, 50 )</script>" )
    elif path == "/app/gone":     route.abort()
    elif path.startswith( "/api/" ):
        ARRIVED.append( f"{route.request.method} {route.request.url}" )
        route.fulfill( status=200, content_type="application/json", body="{}" )
    else: route.fulfill( status=404, body="" )


class Stubbed:
    """Wrap a Playwright object, giving every browser context the page stubs."""

    def __init__( self, inner, wrap=None ):
        self.inner = inner
        self.wrap  = wrap

    def __getattr__( self, name ):
        value = getattr( self.inner, name )
        if name == "chromium": return Stubbed( value, "launcher" )
        if self.wrap == "launcher" and name == "launch": return lambda: Stubbed( value(), "browser" )
        if self.wrap == "browser" and name == "new_context": return self.new_context
        return value

    def new_context( self, **kwargs ):
        context = self.inner.new_context( **kwargs )
        context.route( "**/*", stub_pages )
        return context


@contextlib.contextmanager
def stubbed_playwright():
    """Stand in for sync_playwright() with stubbed venues."""
    with sync_playwright() as playwright:
        yield Stubbed( playwright )


class Config:
    """A configuration holding the runner's keys."""

    def __init__( self, **overrides ):
        self.values = {
            "demo video release"        : "v9.9.9",
            "demo script default venue" : "7999",
            "demo script venue 7999 url": DEV_ORIGIN,
            "demo script venue 8000 url": TEST_ORIGIN,
            demo_replay.PAUSE_KEY       : 0.75,
            **overrides,
        }

    def get_required( self, key, silent=False, return_type="string" ):
        if self.values.get( key ) is None: raise MissingConfigKeyError( key, "test", None )
        return self.values[ key ]


def write_script( tmp_path, steps, **extra ):
    path = tmp_path / "script.json"
    path.write_text( json.dumps( { "title": "Panel demo", "steps": steps, **extra } ), encoding="utf-8" )
    return str( path )


OPEN_STEPS = [
    { "name": "open the app",   "action": "goto",     "url": "/app/home" },
    { "name": "open the panel", "action": "click",    "selector": "#open" },
    { "name": "see the panel",  "action": "wait_for", "selector": "#panel" },
    { "name": "type a query",   "action": "fill",     "selector": "#q", "value": "hello-typed-value" },
    { "name": "ping the api",   "action": "click",    "selector": "#ping" },
]


def replay( tmp_path, steps, *flags, environ=None, config=None, factory=stubbed_playwright, **extra ):
    argv = [ write_script( tmp_path, steps, **extra ), "--pause", "0", *flags ]
    return demo_replay.main( argv, config=config or Config(), root=tmp_path / "root", environ=environ if environ is not None else {},
                             playwright_factory=factory )


def only_folder( tmp_path ):
    folders = list( ( tmp_path / "root/io/demo-videos/v9.9.9" ).iterdir() )
    assert len( folders ) == 1
    return folders[ 0 ]


def every_byte( folder ):
    return b"".join( path.read_bytes() for path in sorted( folder.rglob( "*" ) ) if path.is_file() )


def test_a_three_step_script_records_on_7999_with_a_token( tmp_path, capsys ):
    steps = OPEN_STEPS[ :3 ]
    code  = replay( tmp_path, steps, "--demo-id", "demo-one", environ={ demo_replay.TOKEN_ENV: TOKEN } )
    folder = tmp_path / "root/io/demo-videos/v9.9.9/demo-one"
    assert ( code, capsys.readouterr().out.strip() ) == ( 0, str( folder ) )
    assert ( folder / "video.webm" ).stat().st_size > 0
    timeline = json.loads( ( folder / "timeline.json" ).read_text( encoding="utf-8" ) )
    assert ( timeline[ "demo_id" ], timeline[ "venue" ], timeline[ "title" ], timeline[ "version" ] ) == ( "demo-one", "7999", "Panel demo", 1 )
    assert [ ( a[ "action" ], a[ "target" ], a[ "step" ] ) for a in timeline[ "actions" ] ] == [
        ( "Page.goto", "http://dev-venue.test/app/home", "open the app" ),
        ( "Locator.click", "#open", "open the panel" ),
        ( "Locator.wait_for", "#panel", "see the panel" ),
    ]
    assert timeline[ "last_action_seconds" ] == max( a[ "end" ] for a in timeline[ "actions" ] ) > 0
    # The narration step's own readers must take the file, or a replayed demo could never be narrated.
    assert read_trim_seconds( folder / "timeline.json" ) == pytest.approx( timeline[ "last_action_seconds" ] + 0.5 )
    assert read_actions( folder / "timeline.json" ) == [ { key: a[ key ] for key in ( "target", "t", "step", "action" ) } for a in timeline[ "actions" ] ]
    report = json.loads( ( folder / "report.json" ).read_text( encoding="utf-8" ) )
    assert ( report[ "status" ], report[ "venue" ], report[ "denied" ], report[ "blocked_requests" ] ) == ( "recorded", "7999", [], [] )


def test_the_token_never_reaches_a_file_the_log_or_the_output( tmp_path, capsys ):
    replay( tmp_path, OPEN_STEPS, environ={ demo_replay.TOKEN_ENV: TOKEN } )
    seen = capsys.readouterr()
    assert TOKEN.encode() not in every_byte( only_folder( tmp_path ) )
    assert TOKEN not in seen.out + seen.err
    assert b"hello-typed-value" not in every_byte( only_folder( tmp_path ) )


def test_a_post_to_the_api_is_turned_away_and_reported( tmp_path ):
    replay( tmp_path, OPEN_STEPS, environ={ demo_replay.TOKEN_ENV: TOKEN } )
    report = json.loads( ( only_folder( tmp_path ) / "report.json" ).read_text( encoding="utf-8" ) )
    assert report[ "blocked_requests" ] == [ f"POST {DEV_ORIGIN}/api/ping" ]


def blocked_by( tmp_path, selector ):
    """Click one control after opening the page, and return the report."""
    steps = [ OPEN_STEPS[ 0 ], { "name": "press", "action": "click", "selector": selector } ]
    replay( tmp_path, steps, environ={ demo_replay.TOKEN_ENV: TOKEN } )
    return json.loads( ( only_folder( tmp_path ) / "report.json" ).read_text( encoding="utf-8" ) )


def test_an_admin_write_outside_the_api_is_turned_away_and_reported( tmp_path ):
    report = blocked_by( tmp_path, "#admin-write" )
    assert ( report[ "status" ], report[ "blocked_requests" ] ) == ( "recorded", [ f"PUT {DEV_ORIGIN}/admin/users/7/status" ] )


def test_a_speech_socket_is_never_opened_and_the_pages_own_socket_is( tmp_path ):
    report = blocked_by( tmp_path, "#sockets" )
    assert report[ "blocked_requests" ] == [ "SOCKET ws://dev-venue.test/api/ws/pcm-tts" ]


def test_an_icon_inside_a_delete_button_is_refused( tmp_path ):
    report = blocked_by( tmp_path, "#icon" )
    assert report[ "denied" ] == [ { "step": "press", "reason": "click #icon reaches a control that may delete" } ]


def test_a_label_that_changes_while_the_click_is_held_is_refused( tmp_path ):
    steps = [ OPEN_STEPS[ 0 ], { "name": "press", "action": "click", "selector": "#late" } ]
    assert demo_replay.main( [ write_script( tmp_path, steps ), "--pause", "1" ], config=Config(), root=tmp_path / "root",
                             environ={ demo_replay.TOKEN_ENV: TOKEN }, playwright_factory=stubbed_playwright ) == 3


def test_a_label_that_changes_before_the_button_is_enabled_is_refused( tmp_path ):
    assert blocked_by( tmp_path, "#slow" )[ "status" ] == "denied"


def test_a_label_that_changes_on_hover_is_refused( tmp_path ):
    assert blocked_by( tmp_path, "#hover" )[ "status" ] == "denied"


def press_in_frame( tmp_path, selector ):
    """Click one frame of the page, and return the exit code and the requests that arrived."""
    ARRIVED.clear()
    steps = [ OPEN_STEPS[ 0 ], { "name": "press", "action": "click", "selector": selector } ]
    code  = replay( tmp_path, steps, environ={ demo_replay.TOKEN_ENV: TOKEN } )
    return code, [ entry for entry in ARRIVED if "ed" in entry.rpartition( "/" )[ 2 ] ]


def test_a_refused_control_inside_a_frame_is_never_pressed( tmp_path ):
    assert press_in_frame( tmp_path, "#frame" ) == ( 3, [] )


def test_a_harmless_control_inside_a_frame_is_pressed_once( tmp_path ):
    assert press_in_frame( tmp_path, "#toggle" ) == ( 0, [ f"GET {DEV_ORIGIN}/api/toggled" ] )


@pytest.mark.timeout( 30, method="thread" )   # a hung browser call ignores the signal method
def test_a_page_that_never_draws_fails_instead_of_hanging( monkeypatch, tmp_path, capsys ):
    monkeypatch.setattr( demo_replay, "DRAW_LIMIT_MS", 1000 )
    assert replay( tmp_path, [ { "name": "open", "action": "goto", "url": "/app/spin" } ], environ={ demo_replay.TOKEN_ENV: TOKEN } ) == 1
    assert "demo replay failed" in capsys.readouterr().err


def explore( tmp_path, steps ):
    """Replay into the test's own folder; return the code, folder, report and outline."""
    folder = tmp_path / "look"
    code   = replay( tmp_path, steps, "--explore", str( folder ), environ={ demo_replay.TOKEN_ENV: TOKEN } )
    assert not ( tmp_path / "root" ).exists()
    return code, folder, *( json.loads( ( folder / name ).read_text( encoding="utf-8" ) ) for name in ( "report.json", "outline.json" ) )


def test_exploring_keeps_a_still_per_step_and_lists_the_controls_on_show( tmp_path ):
    code, folder, report, outline = explore( tmp_path, OPEN_STEPS[ :4 ] )
    assert ( code, report[ "status" ] ) == ( 0, "recorded" )
    assert sorted( path.name for path in folder.glob( "*.png" ) ) == [ "still-1.png", "still-2.png", "still-3.png", "still-4.png" ]
    assert ( folder / "still-1.png" ).read_bytes() != ( folder / "still-2.png" ).read_bytes()
    assert ( outline[ "address" ], outline[ "left_out" ] ) == ( "/app/home", 0 )
    assert { "tag": "button", "id": "open", "testid": "", "label": "", "text": "Open panel" } in outline[ "controls" ]
    assert { "tag": "button", "id": "parent", "testid": "", "label": "Delete the row", "text": "" } in outline[ "controls" ]
    assert "hello-typed-value" not in json.dumps( outline )
    assert [ a[ "step" ] for a in json.loads( ( folder / "timeline.json" ).read_text( encoding="utf-8" ) )[ "actions" ] ] == [ s[ "name" ] for s in OPEN_STEPS[ :4 ] ]


def test_exploring_names_the_step_that_failed_and_what_the_page_showed( tmp_path ):
    steps = [ OPEN_STEPS[ 0 ], { "name": "two of them", "action": "click", "selector": "button" } ]
    code, folder, report, outline = explore( tmp_path, steps )
    assert ( code, report[ "status" ], report[ "failed_step" ] ) == ( 1, "failed", "two of them" )
    assert outline[ "title" ] == "" and any( control[ "id" ] == "open" for control in outline[ "controls" ] )
    assert [ path.name for path in folder.glob( "*.png" ) ] == [ "still-1.png" ]


def test_exploring_lists_the_controls_after_a_refused_step( tmp_path ):
    code, _, report, outline = explore( tmp_path, [ OPEN_STEPS[ 0 ], { "name": "press", "action": "click", "selector": "#danger" } ] )
    assert ( code, report[ "denied" ][ 0 ][ "step" ] ) == ( 3, "press" ) and outline[ "controls" ]


@pytest.mark.parametrize( "selector", [ "#leave", "#leave-tab" ] )
def test_a_link_to_another_server_is_not_followed( tmp_path, selector ):
    ARRIVED.clear()
    code, _, report, outline = explore( tmp_path, [ OPEN_STEPS[ 0 ], { "name": "go", "action": "click", "selector": selector }, OPEN_STEPS[ 2 ] | { "selector": "#open" } ] )
    assert ( code, report[ "status" ], outline[ "address" ] ) == ( 0, "recorded", "/app/home" ), "the page stays, so the scene goes on"
    assert report[ "blocked_requests" ] == [ "GET http://outside.test/api/page" ] and not any( "outside" in line for line in ARRIVED )


def test_the_outline_lists_what_is_on_show_cut_to_size( monkeypatch, tmp_path ):
    monkeypatch.setattr( demo_replay, "OUTLINE_LIMIT", 3 )
    body = ( '<button data-testid="first">' + "long " * 20 + '</button><button style="display:none">gone</button><button style="visibility:hidden">unseen</button>'
             '<p>plain words</p><a href="/x" title="A link">go</a><h2>Head</h2><button>fourth</button><button>fifth</button>' )
    with stubbed_playwright() as playwright:
        browser = playwright.chromium.launch()
        page    = browser.new_context().new_page()
        page.set_content( body )
        demo_replay.save_outline( page, tmp_path )
        browser.close()
    outline = json.loads( ( tmp_path / "outline.json" ).read_text( encoding="utf-8" ) )
    assert [ ( line[ "tag" ], line[ "testid" ], line[ "label" ], line[ "text" ] ) for line in outline[ "controls" ] ] == [
        ( "button", "first", "", ( "long " * 12 ).strip() + " " ), ( "a", "", "A link", "go" ), ( "h2", "", "", "Head" ) ]
    assert outline[ "left_out" ] == 2


def test_a_page_that_cannot_answer_costs_only_its_outline( monkeypatch, tmp_path ):
    monkeypatch.setattr( demo_replay, "DRAW_LIMIT_MS", 400 )
    with stubbed_playwright() as playwright:
        browser = playwright.chromium.launch()
        page    = browser.new_context().new_page()
        page.goto( DEV_ORIGIN + "/app/spin" )
        page.wait_for_timeout( 300 )
        demo_replay.save_outline( page, tmp_path )
        browser.close()
    assert list( tmp_path.iterdir() ) == [ ]


def test_whatever_the_browser_raises_the_outline_is_only_skipped( tmp_path ):
    # A stand-in page: coverage loses its trace when the real browser call above raises.
    class Page:
        def locator( self, selector ): return self
        def evaluate( self, script, limit, timeout ): raise RuntimeError( f"gone after {timeout}" )
    demo_replay.save_outline( Page(), tmp_path )
    assert list( tmp_path.iterdir() ) == [ ]


def test_a_page_that_cannot_be_reached_keeps_its_own_error( tmp_path ):
    folder = tmp_path / "look"
    code   = replay( tmp_path, [ { "name": "go", "action": "goto", "url": "/app/gone" } ], "--explore", str( folder ), environ={ demo_replay.TOKEN_ENV: TOKEN } )
    report = json.loads( ( folder / "report.json" ).read_text( encoding="utf-8" ) )
    assert ( code, report[ "failed_step" ] ) == ( 1, "go" ) and "ERR_FAILED" in report[ "error" ]


def test_a_plain_replay_takes_no_stills_and_no_outline( tmp_path ):
    replay( tmp_path, OPEN_STEPS[ :2 ], environ={ demo_replay.TOKEN_ENV: TOKEN } )
    assert sorted( path.name for path in only_folder( tmp_path ).iterdir() ) == [ "report.json", "timeline.json", "video.webm" ]


def test_a_read_that_resets_the_server_is_turned_away_and_reported( tmp_path ):
    assert blocked_by( tmp_path, "#init" )[ "blocked_requests" ] == [ f"GET {DEV_ORIGIN}/api/init" ]


def test_a_page_cannot_start_a_worker( tmp_path ):
    assert blocked_by( tmp_path, "#worker" )[ "blocked_requests" ] == [ f"POST {DEV_ORIGIN}/api/seen-undefined-undefined" ]


def test_the_same_script_records_on_8000_through_the_login_form( tmp_path, capsys ):
    environ = { demo_replay.EMAIL_ENV: EMAIL, demo_replay.PASSWORD_ENV: PASSWORD }
    code    = replay( tmp_path, OPEN_STEPS[ :3 ], "--venue", "8000", environ=environ )
    assert code == 0
    folder   = only_folder( tmp_path )
    timeline = json.loads( ( folder / "timeline.json" ).read_text( encoding="utf-8" ) )
    assert ( timeline[ "venue" ], timeline[ "actions" ][ 0 ][ "target" ] ) == ( "8000", "http://test-venue.test/app/home" )
    shown = every_byte( folder ) + capsys.readouterr().out.encode()
    assert PASSWORD.encode() not in shown
    assert EMAIL.encode() not in shown


def test_the_login_is_not_in_the_timeline( tmp_path ):
    replay( tmp_path, OPEN_STEPS[ :1 ], "--venue", "8000", environ={ demo_replay.EMAIL_ENV: EMAIL, demo_replay.PASSWORD_ENV: PASSWORD } )
    timeline = json.loads( ( only_folder( tmp_path ) / "timeline.json" ).read_text( encoding="utf-8" ) )
    assert [ a[ "target" ] for a in timeline[ "actions" ] ] == [ f"{TEST_ORIGIN}/app/home" ]


def test_a_control_whose_own_words_are_denied_is_refused_at_run_time( tmp_path, capsys ):
    steps = [ OPEN_STEPS[ 0 ], { "name": "innocent selector", "action": "click", "selector": "#danger" },
              { "name": "never reached", "action": "click", "selector": "#after" } ]
    code  = replay( tmp_path, steps, environ={ demo_replay.TOKEN_ENV: TOKEN } )
    assert code == 3
    assert "demo replay refused step 'innocent selector': click #danger reaches a control that may send" in capsys.readouterr().err
    folder = only_folder( tmp_path )
    report = json.loads( ( folder / "report.json" ).read_text( encoding="utf-8" ) )
    assert ( report[ "status" ], [ item[ "step" ] for item in report[ "denied" ] ] ) == ( "denied", [ "innocent selector" ] )
    names = [ a[ "step" ] for a in json.loads( ( folder / "timeline.json" ).read_text( encoding="utf-8" ) )[ "actions" ] ]
    assert names == [ "open the app" ]
    assert ( folder / "video.webm" ).exists()


def test_a_fill_into_a_denied_field_is_refused_at_run_time( tmp_path ):
    steps = [ OPEN_STEPS[ 0 ], { "name": "type", "action": "fill", "selector": "#danger", "value": "x" } ]
    assert replay( tmp_path, steps, environ={ demo_replay.TOKEN_ENV: TOKEN } ) == 3


def test_a_statically_denied_step_stops_before_any_browser_or_folder( tmp_path, capsys ):
    steps = [ OPEN_STEPS[ 0 ], { "name": "approve it", "action": "click", "selector": "#approve" } ]

    def never():
        raise AssertionError( "a browser was opened" )

    assert replay( tmp_path, steps, environ={ demo_replay.TOKEN_ENV: TOKEN }, factory=never ) == 3
    assert "demo replay refused step 'approve it': click #approve names a control that may approve" in capsys.readouterr().err
    assert not ( tmp_path / "root" ).exists()


def test_a_crashing_browser_is_reported_as_failed_with_a_one_line_error( tmp_path, capsys ):
    class Boom:
        def __enter__( self ): raise RuntimeError( "the browser fell over\nsecond line" )
        def __exit__( self, *args ): return False

    code = replay( tmp_path, OPEN_STEPS[ :1 ], environ={ demo_replay.TOKEN_ENV: TOKEN }, factory=Boom )
    assert code == 1
    assert "demo replay failed: RuntimeError: the browser fell over" in capsys.readouterr().err
    folder = only_folder( tmp_path )
    assert json.loads( ( folder / "report.json" ).read_text( encoding="utf-8" ) )[ "status" ] == "failed"
    assert not ( folder / "video.webm" ).exists()


def test_an_error_with_no_message_is_still_reported( tmp_path, capsys ):
    class Boom:
        def __enter__( self ): raise RuntimeError()
        def __exit__( self, *args ): return False

    assert replay( tmp_path, OPEN_STEPS[ :1 ], environ={ demo_replay.TOKEN_ENV: TOKEN }, factory=Boom ) == 1
    assert "demo replay failed: RuntimeError: \n" in capsys.readouterr().err


class FakeLoginPage:
    """A login page whose form never leaves the login pages."""

    def goto( self, url ): pass
    def get_by_test_id( self, test_id ): return self
    def fill( self, value ): pass
    def click( self ): pass
    def wait_for_url( self, check, timeout ): raise TimeoutError( "never left" )


class FakeContext:
    def __init__( self ): self.closed = False
    def new_page( self ): return FakeLoginPage()
    def close( self ): self.closed = True


class FakeBrowser:
    def __init__( self ): self.context = FakeContext()
    def new_context( self, **kwargs ): return self.context
    def close( self ): pass


class FakeFactory:
    def __init__( self ): self.browser = FakeBrowser()
    def __call__( self ): return self
    def __enter__( self ): return self
    def __exit__( self, *args ): return False
    @property
    def chromium( self ): return self
    def launch( self ): return self.browser


def test_a_login_that_never_finishes_removes_the_folder_and_says_so( tmp_path, capsys ):
    factory = FakeFactory()
    environ = { demo_replay.EMAIL_ENV: EMAIL, demo_replay.PASSWORD_ENV: PASSWORD }
    assert replay( tmp_path, OPEN_STEPS[ :1 ], "--venue", "8000", environ=environ, factory=lambda: factory ) == 1
    err = capsys.readouterr().err
    assert f"the demo account did not log in on {TEST_ORIGIN}: TimeoutError" in err
    assert ( EMAIL not in err, PASSWORD not in err ) == ( True, True )
    assert list( ( tmp_path / "root/io/demo-videos/v9.9.9" ).iterdir() ) == []
    assert factory.browser.context.closed


def test_7999_refuses_to_start_without_a_token( tmp_path, capsys ):
    assert replay( tmp_path, OPEN_STEPS[ :1 ], environ={} ) == 1
    assert f"needs a short-lived access token in {demo_replay.TOKEN_ENV}; none was given" in capsys.readouterr().err
    assert not ( tmp_path / "root" ).exists()


def test_8000_refuses_to_start_without_the_demo_account( tmp_path, capsys ):
    assert replay( tmp_path, OPEN_STEPS[ :1 ], "--venue", "8000", environ={ demo_replay.EMAIL_ENV: EMAIL } ) == 1
    assert f"the demo account in {demo_replay.EMAIL_ENV} and {demo_replay.PASSWORD_ENV}" in capsys.readouterr().err


def test_the_venue_comes_from_the_flag_then_the_script_then_the_ini():
    assert demo_replay.choose_venue( "8000", { "venue": "7999" }, "7999" ) == "8000"
    assert demo_replay.choose_venue( None, { "venue": "8000" }, "7999" ) == "8000"
    assert demo_replay.choose_venue( None, {}, "7999" ) == "7999"


def test_a_script_naming_8000_runs_there_without_a_flag( tmp_path ):
    environ = { demo_replay.EMAIL_ENV: EMAIL, demo_replay.PASSWORD_ENV: PASSWORD }
    assert replay( tmp_path, OPEN_STEPS[ :1 ], environ=environ, venue="8000" ) == 0
    timeline = json.loads( ( only_folder( tmp_path ) / "timeline.json" ).read_text( encoding="utf-8" ) )
    assert timeline[ "venue" ] == "8000"


def test_the_ini_default_venue_is_used_when_nothing_else_names_one( tmp_path ):
    environ = { demo_replay.EMAIL_ENV: EMAIL, demo_replay.PASSWORD_ENV: PASSWORD }
    assert replay( tmp_path, OPEN_STEPS[ :1 ], environ=environ, config=Config( **{ "demo script default venue": "8000" } ) ) == 0


def test_an_unknown_ini_venue_is_refused( tmp_path, capsys ):
    assert replay( tmp_path, OPEN_STEPS[ :1 ], config=Config( **{ "demo script default venue": "9000" } ) ) == 1
    assert "the venue '9000' is not one of 7999, 8000" in capsys.readouterr().err


def test_a_missing_ini_key_is_named( tmp_path, capsys ):
    assert replay( tmp_path, OPEN_STEPS[ :1 ], config=Config( **{ "demo script venue 8000 url": None } ) ) == 1
    assert "demo script venue 8000 url" in capsys.readouterr().err


def test_a_bad_script_file_is_refused( tmp_path, capsys ):
    code = demo_replay.main( [ str( tmp_path / "missing.json" ) ], config=Config(), root=tmp_path, environ={} )
    assert code == 1
    assert "cannot read the script" in capsys.readouterr().err


@pytest.mark.parametrize( "demo_id", [ "../x", "a/b", "", "has space" ] )
def test_a_demo_id_cannot_name_another_folder( tmp_path, demo_id ):
    with pytest.raises( demo_replay.ReplayError, match="a demo id may hold only" ):
        demo_replay.demo_folder( tmp_path, "v1", demo_id )


def test_an_existing_demo_folder_is_never_overwritten( tmp_path, capsys ):
    folder = tmp_path / "root/io/demo-videos/v9.9.9/taken"
    folder.mkdir( parents=True )
    assert replay( tmp_path, OPEN_STEPS[ :1 ], "--demo-id", "taken", environ={ demo_replay.TOKEN_ENV: TOKEN } ) == 1
    assert "already exists" in capsys.readouterr().err


def test_the_demo_id_is_made_from_the_time_and_four_hex_digits():
    now = datetime.datetime( 2026, 12, 16, 22, 30, 5, tzinfo=datetime.timezone.utc )
    assert demo_replay.make_demo_id( now, "ab12" ) == "demo-20261216T223005Z-ab12"
    assert re.fullmatch( r"demo-\d{8}T\d{6}Z-[0-9a-f]{4}", demo_replay.make_demo_id() )


def test_a_folder_made_by_another_run_is_not_written_into( tmp_path ):
    folder = tmp_path / "taken"
    folder.mkdir()
    with pytest.raises( demo_replay.ReplayError, match="already exists" ):
        demo_replay.record( {}, "7999", DEV_ORIGIN, {}, folder, 0, playwright_factory=lambda: None )
    assert list( folder.iterdir() ) == []


@pytest.mark.parametrize( "pause", [ "-1", "nan", "inf" ] )
def test_a_pause_that_is_no_length_of_time_is_refused( tmp_path, capsys, pause ):
    argv = [ write_script( tmp_path, OPEN_STEPS[ :1 ] ), f"--pause={pause}" ]
    assert demo_replay.main( argv, config=Config(), root=tmp_path / "root", environ={ demo_replay.TOKEN_ENV: TOKEN } ) == 1
    assert "the pause before a click must be a finite number" in capsys.readouterr().err
    assert not ( tmp_path / "root" ).exists()


def test_the_login_is_taken_out_of_the_environment_before_a_browser_starts( monkeypatch, tmp_path ):
    environ = { demo_replay.TOKEN_ENV: TOKEN, demo_replay.EMAIL_ENV: EMAIL, demo_replay.PASSWORD_ENV: PASSWORD, "KEPT": "1" }
    seen    = {}
    monkeypatch.setattr( demo_replay, "record", lambda *args, **kwargs: seen.update( environ ) or { "status": "recorded", "denied": [] } )
    assert demo_replay.main( [ write_script( tmp_path, OPEN_STEPS[ :1 ] ) ], config=Config(), root=tmp_path, environ=environ ) == 0
    assert seen == { "KEPT": "1" }


def test_the_default_pause_is_the_ini_setting( monkeypatch, tmp_path ):
    seen = {}

    def fake_record( script, venue, base_url, login, folder, pause, **kwargs ):
        seen[ "pause" ] = pause
        return { "status": "recorded", "denied": [] }

    monkeypatch.setattr( demo_replay, "record", fake_record )
    argv = [ write_script( tmp_path, OPEN_STEPS[ :1 ] ) ]
    assert demo_replay.main( argv, config=Config(), root=tmp_path, environ={ demo_replay.TOKEN_ENV: TOKEN } ) == 0
    assert seen[ "pause" ] == 0.75


def test_the_venue_url_key_names_the_ini_key():
    assert demo_replay.venue_url_key( "8000" ) == "demo script venue 8000 url"
    assert set( demo_script.VENUES ) == { "7999", "8000" }


# ---- The same replay against fakes. Playwright's sync API runs user code inside a greenlet, which the gate's
# ---- coverage does not follow, so these are what put the runner's own lines in the measured denominator.

class World:
    """A fake Playwright that logs its calls and also plays launcher, browser and context."""

    def __init__( self, words=None, video_file=None, login_ok=True ):
        self.log, self.words, self.video_file, self.login_ok = [], words or {}, video_file, login_ok
        self.handlers = []
        self.sockets  = []
        self.contexts = []

    def __call__( self ): return self
    def __enter__( self ): return self
    def __exit__( self, *args ): return False
    @property
    def chromium( self ): return self
    def launch( self ): return self
    def close( self ): self.log.append( "browser closed" )

    def new_context( self, **kwargs ):
        context = Ctx( self, kwargs )
        self.contexts.append( context )
        return context


class Ctx:
    def __init__( self, world, kwargs ): self.world, self.kwargs, self.closed = world, kwargs, False
    def add_init_script( self, script ): pass
    def route( self, pattern, handler ): self.world.handlers.append( ( pattern, handler ) )
    def route_web_socket( self, pattern, handler ): self.world.sockets.append( ( pattern, handler ) )
    def new_page( self ): return Page( self.world, self )
    def storage_state( self ): return { "cookies": [], "origins": [], "from": "form" }

    def close( self ):
        self.closed = True
        if self.world.video_file is not None: self.world.video_file.write_bytes( b"webm" )


class Video:
    def __init__( self, world ): self.world = world
    def path( self ): self.world.log.append( "path" ); return str( self.world.video_file )


class Page:
    def __init__( self, world, context ):
        self.world, self.context, self.video = world, context, Video( world )

    def goto( self, url ): self.world.log.append( ( "goto", url ) )
    def locator( self, selector ): return Locator( self.world, selector, self )
    def wait_for_timeout( self, ms ): self.world.log.append( ( "wait", ms ) )

    def screenshot( self, timeout, path=None ):
        self.world.log.append( ( "drawn", timeout ) )
        if path is not None: path.write_bytes( b"png" )

    def get_by_test_id( self, test_id ): return Locator( self.world, test_id, self )

    def wait_for_url( self, check, timeout ):
        assert check( "http://x/app/home" ) and not check( "http://x/app/auth/login" )
        if not self.world.login_ok: raise TimeoutError( "never left" )


class Locator:
    def __init__( self, world, selector, page ): self.world, self.selector, self.page = world, selector, page
    def __str__( self ): return f"<Locator frame=<Frame> selector='{self.selector}'>"
    @property
    def first( self ): return self
    def wait_for( self ): self.world.log.append( ( "wait_for", self.selector ) )
    def evaluate( self, script, limit, timeout ): return { "controls": [ ], "limit": limit, "timeout": timeout }
    def element_handle( self ): self.world.log.append( ( "found", self.selector ) ); return Element( self.world, self.selector )
    def click( self ): self.world.log.append( ( "click", self.selector ) )
    def fill( self, value ): self.world.log.append( ( "fill", self.selector, value ) )


class Element:
    """The one element a locator found, which is what a step reads and then acts on."""

    def __init__( self, world, selector ): self.world, self.selector = world, selector
    def wait_for_element_state( self, state ): self.world.log.append( ( state, self.selector ) )
    def evaluate( self, script ): self.world.log.append( ( "read", self.selector ) ); return self.world.words.get( self.selector, "" )
    def hover( self ): self.world.log.append( ( "hovered", self.selector ) )

    def click( self ):
        if self.selector == "#broken": raise TimeoutError( "no answer" )
        self.world.log.append( ( "click", self.selector ) )

    def fill( self, value ): self.world.log.append( ( "fill", self.selector, value ) )


TARGETS = [ ( Page, "goto" ), ( Page, "wait_for_timeout" ), ( Locator, "click" ), ( Locator, "fill" ), ( Locator, "wait_for" ) ]
ALL_STEPS = [
    { "name": "go",    "action": "goto",     "url": "/app/home" },
    { "name": "look",  "action": "wait_for", "selector": "#panel" },
    { "name": "type",  "action": "fill",     "selector": "#q", "value": "secret-typed" },
    { "name": "press", "action": "click",    "selector": "#open" },
]


def fake_replay( tmp_path, world, steps=None, *flags, environ=None ):
    argv = [ write_script( tmp_path, steps or ALL_STEPS ), "--pause", "0.25", *flags ]
    return demo_replay.main( argv, config=Config(), root=tmp_path / "root", environ=environ or { demo_replay.TOKEN_ENV: TOKEN },
                             playwright_factory=world, targets=TARGETS )


def test_every_action_kind_is_noted_under_its_step_and_the_video_is_saved( tmp_path ):
    world = World( video_file=tmp_path / "scratch.webm" )
    assert fake_replay( tmp_path, world ) == 0
    folder   = only_folder( tmp_path )
    timeline = json.loads( ( folder / "timeline.json" ).read_text( encoding="utf-8" ) )
    assert [ ( a[ "action" ], a[ "target" ], a[ "step" ] ) for a in timeline[ "actions" ] ] == [
        ( "Page.goto", f"{DEV_ORIGIN}/app/home", "go" ),
        ( "Locator.wait_for", "#panel", "look" ),
        ( "Locator.fill", "#q", "type" ),
        ( "Locator.click", "#open", "press" ),
    ]
    assert ( folder / "video.webm" ).read_bytes() == b"webm"
    assert b"secret-typed" not in every_byte( folder )
    assert ( "fill", "#q", "secret-typed" ) in world.log
    assert world.log[ -1 ] == "browser closed" and world.contexts[ -1 ].closed


def test_the_click_is_held_for_the_pause_and_the_hold_is_not_an_action( tmp_path ):
    world = World( video_file=tmp_path / "scratch.webm" )
    fake_replay( tmp_path, world )
    assert ( "wait", 250.0 ) in world.log
    held = world.log.index( ( "wait", 250.0 ) )
    assert world.log[ held:held + 6 ] == [ ( "wait", 250.0 ), ( "found", "#open" ), ( "enabled", "#open" ), ( "hovered", "#open" ), ( "read", "#open" ),
                                          ( "click", "#open" ) ]
    assert world.contexts[ 0 ].kwargs[ "service_workers" ] == "block"
    timeline = json.loads( ( only_folder( tmp_path ) / "timeline.json" ).read_text( encoding="utf-8" ) )
    assert len( timeline[ "actions" ] ) == 4
    assert world.log[ -4: ] == [ ( "wait", demo_replay.END_HOLD_MS ), ( "drawn", demo_replay.DRAW_LIMIT_MS ), "path", "browser closed" ]


def test_a_token_login_builds_the_state_in_memory_and_opens_no_page( tmp_path ):
    world = World( video_file=tmp_path / "scratch.webm" )
    fake_replay( tmp_path, world, ALL_STEPS[ :1 ] )
    assert len( world.contexts ) == 1
    state = world.contexts[ 0 ].kwargs[ "storage_state" ]
    assert state[ "origins" ] == [ { "origin": DEV_ORIGIN, "localStorage": [ { "name": "lupin_access_token", "value": TOKEN } ] } ]
    assert ( "goto", f"{DEV_ORIGIN}/app/auth/login" ) not in world.log


def test_a_form_login_runs_in_its_own_context_and_hands_its_state_to_the_recording( tmp_path ):
    world   = World( video_file=tmp_path / "scratch.webm" )
    environ = { demo_replay.EMAIL_ENV: EMAIL, demo_replay.PASSWORD_ENV: PASSWORD }
    assert fake_replay( tmp_path, world, ALL_STEPS[ :1 ], "--venue", "8000", environ=environ ) == 0
    login, recording = world.contexts
    assert ( login.closed, "record_video_dir" in login.kwargs ) == ( True, False )
    assert recording.kwargs[ "storage_state" ] == { "cookies": [], "origins": [], "from": "form" }
    assert ( "goto", f"{TEST_ORIGIN}/app/auth/login" ) in world.log


def test_a_denied_word_on_the_element_ends_the_replay_and_still_saves_what_was_recorded( tmp_path, capsys ):
    world = World( words={ "#open": "Approve everything" }, video_file=tmp_path / "scratch.webm" )
    assert fake_replay( tmp_path, world ) == 3
    assert "reaches a control that may approve" in capsys.readouterr().err
    assert ( "click", "#open" ) not in world.log
    folder = only_folder( tmp_path )
    steps  = [ a[ "step" ] for a in json.loads( ( folder / "timeline.json" ).read_text( encoding="utf-8" ) )[ "actions" ] ]
    assert steps == [ "go", "look", "type" ]
    assert ( folder / "video.webm" ).exists()


def test_a_missing_video_file_is_a_failure_not_a_pass( tmp_path, capsys ):
    world = World( video_file=None )
    assert fake_replay( tmp_path, world ) == 1
    assert "demo replay failed" in capsys.readouterr().err


def test_the_write_guard_passes_reads_on_and_aborts_everything_else():
    class Route:
        def __init__( self, method, url, opens=False ):
            self.request = type( "Request", (), { "method": method, "url": url, "is_navigation_request": lambda self: opens } )()
            self.done    = None
        def fallback( self ): self.done = "fallback"
        def abort( self, code ): self.done, self.code = "abort", code

    world, blocked = World(), []
    context = world.new_context()
    demo_replay.guard_writes( context, blocked, "http://v" )
    pattern, handler = world.handlers[ 0 ]
    assert pattern == "**/*"
    outcomes = []
    for method in ( "GET", "HEAD", "OPTIONS", "POST", "PUT", "DELETE", "PATCH" ):
        route = Route( method, "http://v/admin/x?token=abc" )
        handler( route )
        outcomes.append( ( method, route.done ) )
    assert outcomes == [ ( "GET", "fallback" ), ( "HEAD", "fallback" ), ( "OPTIONS", "fallback" ), ( "POST", "abort" ),
                         ( "PUT", "abort" ), ( "DELETE", "abort" ), ( "PATCH", "abort" ) ]
    assert blocked == [ f"{method} http://v/admin/x" for method in ( "POST", "PUT", "DELETE", "PATCH" ) ]
    blocked.clear()
    for path in ( "/api/init", "/api/init/", "/api/%69nit", "/admin/snapshots/search?q=x", "/api/initial" ): handler( Route( "GET", f"http://v{path}" ) )
    assert blocked == [ "GET http://v/api/init", "GET http://v/api/init/", "GET http://v/api/%69nit", "GET http://v/admin/snapshots/search" ]
    blocked.clear()
    for url, opens in ( ( "http://v/app", True ), ( "http://cdn/font.css", False ), ( "http://w/page?q=x", True ) ): handler( Route( "GET", url, opens ) )
    assert blocked == [ "GET http://w/page" ], "only opening a page of another server is turned away"


def test_only_the_pages_own_sockets_are_connected():
    class Socket:
        def __init__( self, url ): self.url, self.done = url, None
        def connect_to_server( self ): self.done = "connected"

    world, blocked = World(), []
    demo_replay.guard_writes( world.new_context(), blocked, "http://v" )
    pattern, handler = world.sockets[ 0 ]
    outcomes = {}
    for path in ( "/ws/queue/a", "/ws/audio/a", "/api/ws/pcm-tts?voice_id=x", "/other/ws/queue/a" ):
        socket = Socket( f"ws://v{path}" )
        assert pattern.search( socket.url )
        handler( socket )
        outcomes[ path ] = socket.done
    assert list( outcomes.values() ) == [ "connected", "connected", None, None ]
    assert blocked == [ "SOCKET ws://v/api/ws/pcm-tts", "SOCKET ws://v/other/ws/queue/a" ]
    elsewhere = Socket( "ws://other/ws/queue/a" )
    handler( elsewhere )
    assert ( elsewhere.done, blocked[ -1 ] ) == ( None, "SOCKET ws://other/ws/queue/a" )


def test_the_element_words_come_from_the_element_and_the_control_around_it():
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        page    = browser.new_page()
        page.set_content( "<a href='/app/tasks/approve'><i id='in' aria-label='tick'></i></a><button id='plain' formaction='/go'>Words</button><p><b id='lone'>x</b></p>" )
        words = { name: demo_replay.element_words( page.locator( f"#{name}" ).element_handle() ) for name in ( "in", "plain", "lone" ) }
        browser.close()
    assert words == { "in": "tick in /app/tasks/approve", "plain": "Words plain /go", "lone": "x lone" }


DELETE_BUTTON = "<button aria-label='Delete' style='width:90px;height:40px'></button>"


@pytest.mark.parametrize( "html", [
    "<input id='x' type='button' value='Delete'>",
    "<div role='menuitem' title='Delete'><svg id='x' width='9' height='9'></svg></div>",
    "<label title='Delete'><b id='x'>go</b></label>",
    "<summary title='Delete'><b id='x'>go</b></summary>",
    "<button id='x' style='padding-left:200px'><img alt='Delete' width='9' height='9'></button>",
    "<button id='x'><svg width='9' height='9'><title>Delete</title></svg></button>",
    "<i id='says'>Delete</i><button id='x' aria-labelledby='gone says'>go</button>",
    "<label for='x'>Delete</label><input id='x' type='checkbox'>",
    "<form id='x' title='Delete'><input name='labels'></form>",
    f"<div id='x' style='width:90px'>{DELETE_BUTTON}</div>",
    f"<div id='x' style='width:90px'><template shadowrootmode='open'>{DELETE_BUTTON}</template></div>",
    "<div><template shadowrootmode='open'><button title='Delete'><slot></slot></button></template><b id='x'>go</b></div>",
    "<button title='Delete'><span><template shadowrootmode='open'><b id='x'>go</b></template></span></button>",
    f"<iframe id='x' style='width:106px;height:56px' srcdoc=\"<body style='margin:8px'>{DELETE_BUTTON}</body>\"></iframe>",
], ids=( "value", "menu-item", "label", "summary", "image", "svg-title", "labelled-by", "label-for", "form", "wrapper", "shadow", "slotted", "shadow-icon", "frame" ) )
def test_every_way_a_control_can_say_delete_is_read( html ):
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        page    = browser.new_page()
        page.route( "**/*", lambda route: route.fulfill( status=200, content_type="text/html", body=f"<!DOCTYPE html><body>{html}</body>" ) )
        page.goto( "http://words.test/" )
        words = demo_replay.element_words( page.locator( "#x" ).element_handle() )
        browser.close()
    assert demo_script.denied_word( words ) == "delete"


def test_words_beside_the_element_are_not_read():
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        page    = browser.new_page()
        page.set_content( "<p>Delete</p><i id='empty'></i><button id='covered' style='width:90px'>Open</button>"
                          "<div style='position:fixed;inset:0' title='Delete'></div>" )
        words = [ demo_replay.element_words( page.locator( f"#{name}" ).element_handle() ) for name in ( "empty", "covered" ) ]
        browser.close()
    assert words == [ "empty", "Open covered" ]


SEEDED = { demo_replay.EMAIL_ENV: "demo-abc-1@test.com", demo_replay.PASSWORD_ENV: PASSWORD }


def seeded_press( tmp_path, selector, *flags ):
    """Click one control as a seeded account, and return the code and the report."""
    tmp_path.mkdir( exist_ok=True )
    steps = [ OPEN_STEPS[ 0 ], { "name": "press", "action": "click", "selector": selector } ]
    code  = replay( tmp_path, steps, "--venue", "8000", "--seeded", *flags, environ=dict( SEEDED ) )
    return code, json.loads( ( only_folder( tmp_path ) / "report.json" ).read_text( encoding="utf-8" ) )


def test_a_seeded_account_may_delete_and_the_write_is_listed( tmp_path ):
    code, report = seeded_press( tmp_path, "#remove" )
    assert ( code, report[ "allowed_writes" ], report[ "blocked_requests" ] ) == ( 0, [ f"DELETE {TEST_ORIGIN}/api/job/1" ], [] )
    assert ARRIVED[ -1 ] == f"DELETE {TEST_ORIGIN}/api/job/1"


def test_a_seeded_account_writes_to_no_other_server_and_resets_nothing( tmp_path ):
    ARRIVED.clear()
    assert seeded_press( tmp_path / "a", "#away" )[ 1 ][ "blocked_requests" ] == [ f"DELETE {DEV_ORIGIN}/api/x" ]
    report = seeded_press( tmp_path / "b", "#init" )[ 1 ]
    assert ( report[ "blocked_requests" ], report[ "allowed_writes" ] ) == ( [ f"GET {TEST_ORIGIN}/api/init" ], [] )
    assert ARRIVED == []


def test_a_seeded_page_cannot_buy_speech_or_start_a_job_whatever_the_label( tmp_path ):
    ARRIVED.clear()
    report = seeded_press( tmp_path, "#card" )[ 1 ]
    assert sorted( report[ "blocked_requests" ] ) == [ f"POST {TEST_ORIGIN}/api/get-speech-elevenlabs", f"POST {TEST_ORIGIN}/api/v2/ask" ]
    assert report[ "allowed_writes" ] == [ f"POST {TEST_ORIGIN}/api/notify/response" ] and ARRIVED == report[ "allowed_writes" ]


def test_a_browser_question_is_answered_yes_for_a_seeded_account_only( tmp_path ):
    ARRIVED.clear()
    steps = [ OPEN_STEPS[ 0 ], { "name": "press", "action": "click", "selector": "#tidy" } ]
    ( tmp_path / "a" ).mkdir()
    assert replay( tmp_path / "a", steps, environ={ demo_replay.TOKEN_ENV: TOKEN } ) == 0 and ARRIVED == []
    seeded_press( tmp_path / "b", "#tidy" )
    assert ARRIVED == [ f"GET {TEST_ORIGIN}/api/confirmed" ]


def test_a_seeded_account_still_may_not_buy_speech( tmp_path ):
    steps = [ OPEN_STEPS[ 0 ], { "name": "press", "action": "click", "selector": "#s1" } ]
    assert replay( tmp_path, steps, "--venue", "8000", "--seeded", environ=dict( SEEDED ) ) == 3


def test_the_seeded_run_opens_the_address_it_is_given( tmp_path ):
    code, report = seeded_press( tmp_path, "#remove", "--base-url", DEV_ORIGIN + "/" )
    assert ( code, report[ "allowed_writes" ] ) == ( 0, [ f"DELETE {DEV_ORIGIN}/api/job/1" ] )


@pytest.mark.parametrize( "flags, environ, message", [
    ( ( "--venue", "7999", "--seeded" ), { demo_replay.TOKEN_ENV: TOKEN }, "--seeded runs only on 8000, not 7999" ),
    ( ( "--venue", "8000", "--seeded" ), { demo_replay.EMAIL_ENV: EMAIL, demo_replay.PASSWORD_ENV: PASSWORD }, "needs the account a demo seed made" ),
    ( ( "--venue", "8000", "--seeded" ), { demo_replay.EMAIL_ENV: "x-demo-a@test.com", demo_replay.PASSWORD_ENV: PASSWORD }, "needs the account a demo seed made" ),
    ( ( "--venue", "7999", "--base-url", "http://elsewhere" ), { demo_replay.TOKEN_ENV: TOKEN }, "--base-url goes only with --seeded" ),
] )
def test_seeded_rights_are_refused_to_everyone_else( tmp_path, capsys, flags, environ, message ):
    assert replay( tmp_path, OPEN_STEPS[ :1 ], *flags, environ=environ, factory=None ) == 1
    assert message in capsys.readouterr().err and not ( tmp_path / "root" ).exists()


def test_main_builds_its_own_configuration_when_none_is_given( tmp_path, monkeypatch ):
    monkeypatch.setattr( demo_replay, "ConfigurationManager", lambda **kwargs: Config() )
    world = World( video_file=tmp_path / "scratch.webm" )
    argv  = [ write_script( tmp_path, ALL_STEPS[ :1 ] ) ]
    assert demo_replay.main( argv, root=tmp_path / "root", environ={ demo_replay.TOKEN_ENV: TOKEN }, playwright_factory=world, targets=TARGETS ) == 0


BROKEN = { "name": "stuck", "action": "click", "selector": "#broken" }


@pytest.mark.parametrize( "last, flags, code, failed_step, written", [
    ( ALL_STEPS[ 1 ], True, 0, None, [ "outline.json", "report.json", "still-1.png", "still-2.png", "timeline.json", "video.webm" ] ),
    ( BROKEN, True, 1, "stuck", [ "outline.json", "report.json", "still-1.png", "timeline.json" ] ),
    ( BROKEN, False, 1, "stuck", [ "report.json", "timeline.json" ] ),
] )
def test_exploring_writes_its_extra_files_and_a_failure_names_its_step( tmp_path, last, flags, code, failed_step, written ):
    look = tmp_path / "look"
    assert fake_replay( tmp_path, World( video_file=tmp_path / "scratch.webm" ), [ ALL_STEPS[ 0 ], last ], *( [ "--explore", str( look ) ] if flags else [ ] ) ) == code
    folder = look if flags else only_folder( tmp_path )
    assert sorted( path.name for path in folder.iterdir() ) == written
    report = json.loads( ( folder / "report.json" ).read_text( encoding="utf-8" ) )
    assert report.get( "failed_step" ) == failed_step
    if flags: assert json.loads( ( folder / "outline.json" ).read_text( encoding="utf-8" ) ) == { "controls": [ ], "limit": demo_replay.OUTLINE_LIMIT, "timeout": demo_replay.DRAW_LIMIT_MS }
