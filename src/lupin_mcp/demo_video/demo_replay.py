"""
Replay a demo script into a silent video and a step-named timeline.

This is a runner of its own, not a pytest run. It reads a script (see demo_script) and logs in without the
login appearing in the picture. It then clicks through the steps and writes a demo's folder.

The folder is io/demo-videos/<release>/<demo id>/. It holds three files.

- video.webm is the recording.
- timeline.json holds the actions, each carrying the name of its step.
- report.json holds the outcome (recorded, denied or failed), any denied step and any write or socket turned away.

With --explore the files go to a folder of the caller's instead, with a still after each step and outline.json. The
outline lists the controls the page shows at the end, so whoever writes the script can correct a step that failed.

A demo has its own id, so it needs no row. Passwords, tokens and typed values are never written to the folder.

Venues: 7999 is the dev server, where the demo runs as the submitting user. 8000 is the test server, where it
runs as a seeded demo account. Their addresses and the default venue are INI keys.

Logins:
- 7999: the demo job puts a short-lived access token for the submitting user in LUPIN_DEMO_TOKEN. The runner
  refuses to start without it.
- 8000: LUPIN_DEMO_EMAIL and LUPIN_DEMO_PASSWORD name the seeded account, and the runner fills the login form.
Either way the login happens in a throwaway browser context with no video. Only the saved browser state, held in
memory, goes into the recording context.

Usage:
    python -m lupin_mcp.demo_video.demo_replay <script.json> [--venue 7999|8000] [--demo-id <id>] [--pause <seconds>]
        [--explore <new folder>]
"""

import argparse
import contextlib
import datetime
import io
import os
import re
import secrets
import shutil
import sys
import tempfile
import urllib.parse
from pathlib import Path

import cosa.utils.util as cu
from cosa.agents.demo_narration.video_folder import TIMELINE, VIDEO_NAME, demo_root
from cosa.utils.atomic_json import write_json_atomic
from cosa.utils.utc_stamp import utc_compact_stamp
from cosa.config.configuration_manager import ConfigurationManager, MissingConfigKeyError
from lupin_mcp.demo_video import demo_script
from lupin_mcp.demo_video.cards import non_negative_seconds
from lupin_mcp.demo_video.timeline import ActionTimeline, describe_target, hold_before_click, recording_actions

# The localStorage key the web page reads its access token from; the same name the E2E cached login saves.
ACCESS_TOKEN_KEY  = "lupin_access_token"
TOKEN_ENV         = "LUPIN_DEMO_TOKEN"
EMAIL_ENV         = "LUPIN_DEMO_EMAIL"
PASSWORD_ENV      = "LUPIN_DEMO_PASSWORD"
REPORT_NAME       = "report.json"
OUTLINE_NAME      = "outline.json"
DEFAULT_VENUE_KEY = "demo script default venue"
RELEASE_KEY       = "demo video release"
PAUSE_KEY         = "demo video click pause seconds"
TIMELINE_VERSION  = 1
VIEWPORT          = { "width": 1280, "height": 720 }
END_HOLD_MS       = 500
DRAW_LIMIT_MS     = 5000   # how long a page may take to draw before the recording counts as failed
SAFE_METHODS      = ( "GET", "HEAD", "OPTIONS" )
# The live page reads its updates from these. Any other socket may buy speech, so it is never opened.
SAFE_SOCKETS      = ( "/ws/queue/", "/ws/audio/" )
# Reads that change something on the server: one reloads the live configuration, the other deletes orphaned rows.
ACTING_READS      = ( "/api/init", "/admin/snapshots/search" )
# A worker's requests and sockets pass the guard unseen, so a page may not start one.
NO_WORKERS        = "delete window.Worker; delete window.SharedWorker;"
WORDS_SCRIPT      = """el => {
    const CONTROLS = 'button, a, label, input, select, summary, [role=button], [role=link], [role=menuitem], [role=menuitemcheckbox], '
                   + '[role=menuitemradio], [role=option], [role=tab], [role=switch], [role=checkbox], [role=radio]';
    const NAMES    = [ 'aria-label', 'title', 'id', 'name', 'type', 'data-testid', 'href', 'formaction', 'alt' ];
    const up       = node => node.assignedSlot || node.parentElement || node.getRootNode().host || null;
    const around   = node => { let at = node && up( node ); while ( at && !at.matches( CONTROLS ) ) at = up( at ); return at; };
    const under    = () => {
        const box = el.getBoundingClientRect();
        let x = box.x + box.width / 2, y = box.y + box.height / 2, hit = el.getRootNode().elementFromPoint( x, y );
        if ( !hit || !el.contains( hit ) ) return null;
        for ( let depth = 0; depth < 20; depth++ ) {
            let inner = null;
            if ( hit.shadowRoot ) inner = hit.shadowRoot.elementFromPoint( x, y );
            else if ( hit.contentDocument ) {
                const frame = hit.getBoundingClientRect();
                x -= frame.x + hit.clientLeft; y -= frame.y + hit.clientTop;
                inner = hit.contentDocument.elementFromPoint( x, y );
            }
            if ( !inner || inner === hit ) break;
            hit = inner;
        }
        return hit;
    };
    const said = node => [
        node.innerText, node.value, ...NAMES.map( name => node.getAttribute( name ) ),
        ...( node.getAttribute( 'aria-labelledby' ) || '' ).split( ' ' ).filter( Boolean )
            .map( id => node.getRootNode().getElementById( id ) ).map( one => one && one.textContent ),
        ...Array.from( node.labels || [] ).map( one => one.textContent ),
        ...[ ...node.querySelectorAll( '[alt], [aria-label], [title], title' ) ]
            .flatMap( one => [ one.getAttribute( 'alt' ), one.getAttribute( 'aria-label' ), one.getAttribute( 'title' ), one.localName === 'title' && one.textContent ] ),
    ];
    const hit = under();
    return [ ...new Set( [ el, around( el ), hit, around( hit ) ].filter( Boolean ).flatMap( said ).filter( Boolean ) ) ].join( ' ' );
}"""
SEEDED_VENUE      = "8000"
# The writes a seeded account may make, besides DELETE. Pages also post by themselves, for speech or a new job, so this
# names what is allowed. Add a path only when it is free and demo_seed removes what it leaves behind. An answer is free
# while `prediction learner enqueue extractor on answer` and `prediction learner answer meaning on store enabled` are false.
SEEDED_WRITES     = ( "/api/notify/response", )
# The address cosa.agents.test_suite.demo_seed gives the account it makes. No real user has one.
SEEDED_EMAIL_RE   = re.compile( r"demo-[A-Za-z0-9-]{1,40}@test\.com" )
# What a script writer needs to pick a selector: each control on show, with its names and first words. Typed values are left out.
OUTLINE_SCRIPT    = """( page, limit ) => {
    const WANTED = 'button, a, input, select, textarea, summary, [role=button], [role=tab], [role=menuitem], [data-testid], h1, h2, h3';
    const shown  = node => { const box = node.getBoundingClientRect(); return box.width > 0 && box.height > 0 && getComputedStyle( node ).visibility !== 'hidden'; };
    const found  = [ ...document.querySelectorAll( WANTED ) ].filter( shown );
    const line   = node => ( {
        tag: node.localName, id: node.id, testid: node.getAttribute( 'data-testid' ) || '', label: node.getAttribute( 'aria-label' ) || node.title || '',
        text: ( node.innerText || '' ).replace( /\\s+/g, ' ' ).trim().slice( 0, 60 ),
    } );
    return { address: location.pathname, title: document.title, controls: found.slice( 0, limit ).map( line ), left_out: Math.max( 0, found.length - limit ) };
}"""
OUTLINE_LIMIT     = 150
EXIT_OK, EXIT_FAILED, EXIT_DENIED = 0, 1, 3


class ReplayError( Exception ):
    """A replay that cannot start or cannot finish, with the reason in plain words."""


class DeniedStep( Exception ):
    """A step the browser met and refused: its element names a denied word."""


def venue_url_key( venue ):
    """
    Name the INI key that holds a venue's address.

    Ensures:
        - returns "demo script venue <venue> url"
    """
    return f"demo script venue {venue} url"


def make_demo_id( now=None, suffix=None ):
    """
    Make a demo's id from the UTC time and four random hex digits.

    Requires:
        - now is a UTC datetime, or None for the current time
        - suffix is four hex digits, or None for random ones

    Ensures:
        - returns "demo-YYYYMMDDTHHMMSSZ-xxxx"
    """
    suffix = suffix or secrets.token_hex( 2 )
    return f"demo-{utc_compact_stamp( now )}-{suffix}"


def demo_folder( project_root, release, demo_id ):
    """
    Say where a demo's files go.

    Requires:
        - demo_id holds only letters, digits and dashes, so it cannot name a folder elsewhere

    Ensures:
        - returns <project_root>/io/demo-videos/<release>/<demo_id> as a resolved Path

    Raises:
        - ReplayError when demo_id holds anything else
    """
    if not demo_id or not all( char.isalnum() or char == "-" for char in demo_id ):
        raise ReplayError( f"a demo id may hold only letters, digits and dashes, not '{demo_id}'" )
    return demo_root( project_root ) / release / demo_id


def choose_venue( flag, script, default ):
    """
    Pick the venue: the runner's flag, else the script's own, else the INI default.

    Requires:
        - each argument is a venue name or None, except default, which is a venue name

    Ensures:
        - returns the first one given
    """
    return flag or script.get( "venue" ) or default


def make_login( venue, environ=os.environ ):
    """
    Read the venue's login from the environment, without printing it.

    Requires:
        - venue is in demo_script.VENUES

    Ensures:
        - 7999 returns { "kind": "token", "token": ... } from LUPIN_DEMO_TOKEN
        - 8000 returns { "kind": "form", "email": ..., "password": ... } from LUPIN_DEMO_EMAIL and LUPIN_DEMO_PASSWORD

    Raises:
        - ReplayError naming the missing variables, never their values
    """
    if venue == "7999":
        token = environ.get( TOKEN_ENV )
        if not token: raise ReplayError( f"on 7999 the replay needs a short-lived access token in {TOKEN_ENV}; none was given" )
        return { "kind": "token", "token": token }
    email, password = environ.get( EMAIL_ENV ), environ.get( PASSWORD_ENV )
    if not email or not password:
        raise ReplayError( f"on {venue} the replay needs the demo account in {EMAIL_ENV} and {PASSWORD_ENV}" )
    return { "kind": "form", "email": email, "password": password }


def sign_in( browser, login, base_url ):
    """
    Log in, outside the recording, and return the browser state to record with.

    Requires:
        - browser is a launched Playwright browser
        - login came from make_login

    Ensures:
        - a token login builds the state in memory and opens no page
        - a form login fills the login form in a throwaway context with no video, then returns that context's state
        - nothing is written to disk

    Raises:
        - ReplayError when the form login does not leave the login pages
    """
    if login[ "kind" ] == "token":
        return { "cookies": [], "origins": [ { "origin": base_url, "localStorage": [ { "name": ACCESS_TOKEN_KEY, "value": login[ "token" ] } ] } ] }
    context = browser.new_context( viewport=VIEWPORT )
    try:
        page = context.new_page()
        page.goto( f"{base_url}/app/auth/login" )
        page.get_by_test_id( "login-email-input" ).fill( login[ "email" ] )
        page.get_by_test_id( "login-password-input" ).fill( login[ "password" ] )
        page.get_by_test_id( "login-submit-btn" ).click()
        try:
            page.wait_for_url( lambda url: "/auth/" not in url, timeout=15000 )
        except Exception as error:
            raise ReplayError( f"the demo account did not log in on {base_url}: {type( error ).__name__}" ) from error
        return context.storage_state()
    finally:
        context.close()


def element_words( element ):
    """
    Read the words an element shows or carries, for the deny-list check.

    Requires:
        - element is a Playwright element handle

    Ensures:
        - returns its text, value, labels, title, id, name, type, test id and addresses, joined by spaces, each once
        - reads the same from the control around it, so an icon inside a button speaks for the button
        - reads the same from what lies under its centre, where a click lands, also inside a shadow root or a frame of this site
    """
    return element.evaluate( WORDS_SCRIPT )


def run_step( page, step, base_url, timeline, pause, seeded=False ):
    """
    Do one step on the page.

    Requires:
        - step passed the static deny-list check
        - timeline is the recording's ActionTimeline, and pause the seconds to hold the picture before a click
        - seeded says the demo runs as a seeded account, whose steps may write

    Ensures:
        - a click is held first; the element is then found, waited on until enabled, read, and that same element is clicked
        - the mouse is moved onto the element before the read, so a label that changes while the button is covered, moving or
          hovered over is read after it changed; nothing is pressed until the words have passed
        - a click or fill is refused when the element, or the control around it, names a denied word
        - a click or fill is noted on timeline as the Locator action it stands for, and its hold is not
        - goto joins the venue's address and the step's path

    Raises:
        - Playwright's error when the selector matches no element or more than one
        - DeniedStep when the element about to be clicked or filled names a denied word
    """
    action = step[ "action" ]
    if action == "goto":
        page.goto( base_url + step[ "url" ] )
        return
    locator = page.locator( step[ "selector" ] )
    if action == "wait_for":
        locator.wait_for()
        return
    if action == "click" and pause > 0:
        timeline.holding = True
        try:
            hold_before_click( "Page", page, pause )
        finally:
            timeline.holding = False
    element = locator.element_handle()
    element.wait_for_element_state( "enabled" )
    # Not click( trial=True ): that really presses when the point lies inside a frame.
    if action == "click": element.hover()
    word = demo_script.denied_word( element_words( element ), seeded=seeded )
    if word is not None: raise DeniedStep( f"{action} {step[ 'selector' ]} reaches a control that may {word}" )
    began = timeline.clock()
    try:
        if action == "click": element.click()
        else: element.fill( step[ "value" ] )
    finally:
        timeline.record( f"Locator.{action}", describe_target( "Locator", action, locator, () ), began )


def still_name( number ):
    """
    Name the still taken after a step.

    Ensures:
        - returns "still-<number>.png", numbering the script's steps from 1
    """
    return f"still-{number}.png"


def guard_writes( context, blocked, base_url, allowed=None ):
    """
    Turn away every request that is not a read, and every socket but the page's own.

    Requires:
        - context is a Playwright browser context
        - blocked is a list the turned-away requests are added to, as "METHOD path"
        - base_url is the venue's address
        - allowed is None, or for a seeded account a list its own writes are noted in

    Ensures:
        - reads (get, head, options) are passed on to whatever handles them next, or the network, except ACTING_READS
        - opening a page of any other server, in this tab, a new one or a frame, is turned away like a write, and the page stays as it was
        - with allowed given, a DELETE or a path in SEEDED_WRITES, sent to the venue itself, also goes on and is noted there
        - a redirect of a request that went on is followed by the browser and not seen here
        - any other request, to any address, is aborted and noted without its query or body
        - a page cannot start a worker, whose requests this guard would not see
        - a socket under SAFE_SOCKETS on the venue itself is connected; any other never reaches the server and is noted as "SOCKET address"
    """
    def handler( route ):
        request = route.request
        address = request.url.partition( "?" )[ 0 ]
        path    = urllib.parse.unquote( urllib.parse.urlsplit( address ).path ).rstrip( "/" )
        reads   = request.method in SAFE_METHODS
        venue   = urllib.parse.urlsplit( address ).netloc == urllib.parse.urlsplit( base_url ).netloc
        own     = allowed is not None and venue and ( request.method == "DELETE" or path in SEEDED_WRITES )
        leaves  = request.is_navigation_request() and not venue
        if own or ( reads and path not in ACTING_READS and not leaves ):
            if not reads: allowed.append( f"{request.method} {address}" )
            route.fallback()
            return
        blocked.append( f"{request.method} {address}" )
        route.abort( "aborted" if leaves else "failed" )   # any other code replaces the page with an empty error page

    def on_socket( socket ):
        address = socket.url.partition( "?" )[ 0 ]
        parts   = urllib.parse.urlsplit( address )
        if parts.netloc == urllib.parse.urlsplit( base_url ).netloc and parts.path.startswith( SAFE_SOCKETS ):
            socket.connect_to_server()
            return
        # Left unconnected: the page sees a silent socket. Calling close() here would hang Playwright's sync API.
        blocked.append( f"SOCKET {address}" )

    context.add_init_script( NO_WORKERS )
    context.route( "**/*", handler )
    context.route_web_socket( re.compile( "" ), on_socket )


def save_outline( page, folder ):
    """
    Write outline.json, the controls the page shows now, when the page can still say.

    Ensures:
        - waits at most DRAW_LIMIT_MS, so a frozen page cannot hold the replay
        - a page that is frozen or moving on writes nothing and raises nothing, so the replay's own result stands
    """
    try:
        outline = page.locator( "html" ).evaluate( OUTLINE_SCRIPT, OUTLINE_LIMIT, timeout=DRAW_LIMIT_MS )
    except Exception:   # whatever the browser says here, the outline is only a help to the script's writer
        return
    write_json_atomic( folder / OUTLINE_NAME, outline, indent=2 )


def record( script, venue, base_url, login, folder, pause, playwright_factory=None, targets=None, seeded=False, explore=False ):
    """
    Record a script into a folder.

    Requires:
        - script passed validate_script and no step is denied
        - playwright_factory returns Playwright's sync context manager, or None to use the real one
        - targets is the list of classes and methods the timeline watches, or None for Playwright's own
        - seeded is True only for an account demo_seed made on the test server

    Ensures:
        - writes video.webm, timeline.json and report.json into folder
        - with explore, also writes a still after each step that worked, and outline.json for the page as the replay left it
        - every timeline action carries the name of the step that made it
        - the timeline names no typed value and no credential
        - returns the report dict, whose status is "recorded", "denied" or "failed"

    Raises:
        - ReplayError when folder already exists, or the login fails
    """
    if playwright_factory is None:  # pragma: no cover  # the real browser; a test drives it through a local page
        from playwright.sync_api import sync_playwright as playwright_factory
    try:
        folder.mkdir( parents=True )
    except FileExistsError as error:
        raise ReplayError( f"the demo folder {folder} already exists" ) from error
    report   = { "status": "recorded", "demo_id": folder.name, "venue": venue, "denied": [], "blocked_requests": [], "allowed_writes": [] }
    timeline = ActionTimeline()
    scratch  = tempfile.mkdtemp( prefix="demo-video-" )
    try:
        with playwright_factory() as playwright:
            record_in( playwright, script, base_url, login, folder, pause, report, timeline, scratch, targets, seeded, explore )
    except ReplayError:
        shutil.rmtree( folder )
        raise
    except Exception as error:
        report[ "status" ] = "failed"
        report[ "error" ]  = f"{type( error ).__name__}: {str( error ).splitlines()[ 0 ] if str( error ) else ''}"
    finally:
        shutil.rmtree( scratch, ignore_errors=True )
    write_timeline( folder, script, venue, timeline )
    write_json_atomic( folder / REPORT_NAME, report, indent=2 )
    return report


def record_in( playwright, script, base_url, login, folder, pause, report, timeline, scratch, targets, seeded=False, explore=False ):
    """
    Open the browser, sign in, replay every step and save the video.

    Requires:
        - playwright is Playwright's started sync object
        - report is the dict record builds, and timeline an ActionTimeline
        - scratch is a folder for the recorder's own file

    Ensures:
        - the browser is closed on every path
        - the timeline's clock starts when the recording page opens, so login time is never in it
        - for a seeded account the writes guard_writes allows go through, and a browser question is answered yes
        - a denied step sets report status to "denied", is listed in report["denied"], and ends the replay
        - the video is moved to folder/video.webm after the page closes
        - with explore, outline.json is written also when a step is denied or fails, if the page can still be read

    Raises:
        - Playwright's error when a step fails, or when the page does not draw within DRAW_LIMIT_MS
    """
    browser = playwright.chromium.launch()
    try:
        state   = sign_in( browser, login, base_url )
        # A service worker's requests would pass the guard unseen, so none may start.
        context = browser.new_context( storage_state=state, viewport=VIEWPORT, record_video_dir=scratch, record_video_size=VIEWPORT,
                                       service_workers="block" )
        guard_writes( context, report[ "blocked_requests" ], base_url, report[ "allowed_writes" ] if seeded else None )
        page    = context.new_page()
        if seeded: page.on( "dialog", lambda dialog: dialog.accept() )
        timeline.started = timeline.clock()
        with recording_actions( timeline, targets=targets, pause=0 ):   # run_step holds its own clicks
            for number, step in enumerate( script[ "steps" ], start=1 ):
                before = len( timeline.actions )
                try:
                    run_step( page, step, base_url, timeline, pause, seeded )
                    if explore: page.screenshot( path=folder / still_name( number ), timeout=DRAW_LIMIT_MS )
                except DeniedStep as error:
                    report[ "status" ] = "denied"
                    report[ "denied" ].append( { "step": step[ "name" ], "reason": str( error ) } )
                    break
                except Exception:
                    report[ "failed_step" ] = step[ "name" ]
                    if explore: save_outline( page, folder )
                    raise
                finally:
                    for entry in timeline.actions[ before: ]: entry[ "step" ] = step[ "name" ]
        if explore: save_outline( page, folder )
        page.wait_for_timeout( END_HOLD_MS )
        # Asked for while the page is open, the path waits for the first frame. A page closed before it leaves no file.
        # That wait has no limit of its own, so a page that never draws must fail at the screenshot first.
        page.screenshot( timeout=DRAW_LIMIT_MS )
        recorded = page.video.path()
        context.close()
        shutil.move( recorded, folder / VIDEO_NAME )
    finally:
        browser.close()


def write_timeline( folder, script, venue, timeline ):
    """
    Write timeline.json in the shape the narration step reads.

    Ensures:
        - holds version, demo_id, venue, title, recorded_at, video, last_action_seconds, tail_seconds and actions
        - tail_seconds is how long the page was filmed after the last action, which the narration step needs
        - each action has t, end, action, target and step, and never a typed value
    """
    data = {
        "version"             : TIMELINE_VERSION,
        "demo_id"             : folder.name,
        "venue"               : venue,
        "title"               : script[ "title" ],
        "recorded_at"         : datetime.datetime.now( datetime.timezone.utc ).isoformat( timespec="seconds" ),
        "video"               : VIDEO_NAME,
        "last_action_seconds" : timeline.last_action_seconds,
        "tail_seconds"        : END_HOLD_MS / 1000,
        "actions"             : timeline.actions,
    }
    write_json_atomic( folder / TIMELINE, data, indent=2 )


def read_settings( config ):
    """
    Read the INI settings the runner needs.

    Requires:
        - config is a ConfigurationManager

    Ensures:
        - returns ( release, default venue, { venue: address }, seconds to hold before a click )

    Raises:
        - ReplayError naming a missing key
        - ValueError when the pause is not a number
    """
    try:
        release = config.get_required( RELEASE_KEY, silent=True )
        default = config.get_required( DEFAULT_VENUE_KEY, silent=True )
        urls    = { venue: config.get_required( venue_url_key( venue ), silent=True ) for venue in demo_script.VENUES }
        pause   = config.get_required( PAUSE_KEY, silent=True, return_type="float" )
    except MissingConfigKeyError as error:
        raise ReplayError( f"a demo script setting is missing from the INI: {error}" ) from error
    return release, str( default ), urls, pause


def main( argv=None, config=None, root=None, environ=os.environ, playwright_factory=None, targets=None ):
    """
    Replay one script from the command line.

    Requires:
        - config is a ConfigurationManager, or None to build one from LUPIN_CONFIG_MGR_CLI_ARGS
        - root is the Lupin root, or None for the running checkout

    Ensures:
        - prints the demo's folder when the run recorded, else one line saying why not, to stderr
        - returns 0 recorded, 1 could not run or failed, 3 a step was denied
        - a step the static deny-list refuses stops the run before any browser opens, and no folder is made
        - never prints a token, password or typed value
        - --seeded lets the steps delete and answer, only on 8000 and only for an account with a demo seed's address; that
          account exists in the test database alone, so any other server refuses its login
        - --explore names the folder to write, which must not exist, in place of the demo's own
        - --base-url is refused without --seeded, so a person's login never goes to an address from the command line
        - the login's variables are removed from environ once read, so the browser process does not inherit them
    """
    parser = argparse.ArgumentParser( prog="python -m lupin_mcp.demo_video.demo_replay", description="Replay a demo script into a silent video." )
    parser.add_argument( "script", help="the demo script, a JSON file" )
    parser.add_argument( "--venue", choices=demo_script.VENUES, help="the server to run on; overrides the script and the INI default" )
    parser.add_argument( "--demo-id", help="the demo's id, which names its folder; default is made from the time" )
    parser.add_argument( "--pause", type=float, help=f"seconds to hold the picture before each click; default is the INI key '{PAUSE_KEY}'" )
    parser.add_argument( "--explore", help="write to this new folder instead, with a still after each step and the page's controls" )
    parser.add_argument( "--seeded", action="store_true", help="the login is a seeded demo account on 8000, so steps may write there" )
    parser.add_argument( "--base-url", help="with --seeded, the test server's address as seen from here" )
    args = parser.parse_args( argv )
    try:
        script = demo_script.load_script( args.script )
        denied = demo_script.denied_steps( script, seeded=args.seeded )
        if denied:
            for name, reason in denied: print( f"demo replay refused step '{name}': {reason}", file=sys.stderr )
            return EXIT_DENIED
        if config is None:
            with contextlib.redirect_stdout( io.StringIO() ):   # the manager prints a startup banner
                config = ConfigurationManager( env_var_name="LUPIN_CONFIG_MGR_CLI_ARGS", silent=True, mute_splainer=True )
        release, default, urls, pause = read_settings( config )
        pause  = non_negative_seconds( pause if args.pause is None else args.pause, "the pause before a click" )
        venue  = choose_venue( args.venue, script, default )
        if venue not in urls: raise ReplayError( f"the venue '{venue}' is not one of {', '.join( urls )}" )
        if args.base_url and not args.seeded: raise ReplayError( "--base-url goes only with --seeded" )
        if args.seeded and venue != SEEDED_VENUE: raise ReplayError( f"--seeded runs only on {SEEDED_VENUE}, not {venue}" )
        login  = make_login( venue, environ )
        for name in ( TOKEN_ENV, EMAIL_ENV, PASSWORD_ENV ): environ.pop( name, None )
        if args.seeded and not SEEDED_EMAIL_RE.fullmatch( login[ "email" ] ): raise ReplayError( "--seeded needs the account a demo seed made" )
        folder = demo_folder( root or cu.get_project_root(), release, args.demo_id or make_demo_id() )
        if args.explore: folder = Path( args.explore )
        report = record( script, venue, ( args.base_url or urls[ venue ] ).rstrip( "/" ), login, folder, pause,
                         playwright_factory=playwright_factory, targets=targets, seeded=args.seeded, explore=bool( args.explore ) )
    except ( demo_script.ScriptError, ReplayError, ValueError ) as error:
        print( f"demo replay: {error}", file=sys.stderr )
        return EXIT_FAILED
    for item in report[ "denied" ]: print( f"demo replay refused step '{item[ 'step' ]}': {item[ 'reason' ]}", file=sys.stderr )
    if report[ "status" ] == "failed": print( f"demo replay failed: {report[ 'error' ]}", file=sys.stderr )
    else: print( folder )
    return { "recorded": EXIT_OK, "denied": EXIT_DENIED, "failed": EXIT_FAILED }[ report[ "status" ] ]


if __name__ == "__main__":  # pragma: no cover -- script entry, main() is tested directly
    sys.exit( main() )
