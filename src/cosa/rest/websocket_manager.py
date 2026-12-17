from fastapi import WebSocket
from collections import OrderedDict, deque
from datetime import datetime
from typing import Dict, Optional, List
import asyncio
import cosa.utils.util as du
from cosa.config.configuration_manager import ConfigurationManager
from cosa.rest.managed_bounce_broadcast import LISTENER_SID_PREFIX
from lupin_cli.claude_code.hooks.lib import session_bridge

# Row dc446601. The close code a displaced socket receives when a NEWER connection
# for the same ( user_id, device_id ) takes its slot.
#
# 4004, a NEW code, by Tiffany's ruling 2026-09-28 — after this shipped as 4001 and
# was then briefly cut to 4003. Both were wrong and for the same reason: they were
# already taken.
#
#   4001  auth failure. A supersede is not one, and the browser answers 4001 with a
#         token refresh that means nothing here.
#   4003  CLOSE_CODE_AUTH_SUBSCRIPTION_DENIED. Reserved server-side and never emitted
#         — but NOT unused: it is live on the client, in QueueTransport.ts's
#         PERMANENT_CLOSE_CODES {4001,4002,4003}, in multiplexer/shared/types.ts, and
#         in notifications.js, which renders it "Permission denied for one or more
#         notification streams." A reserved SERVER code can still be a spoken-for
#         CLIENT one.
#
# 4004 is free in both places. It carries the property the mobile client needs — this
# is permanent, do not reconnect — without borrowing a meaning that is already spoken
# for. The catalogue of all four lives in routers/websocket.py; the value is defined
# HERE because that is where it is emitted, and the router imports it (the router
# imports this module, so the reverse would be a cycle).
CLOSE_CODE_SUPERSEDED = 4004

# The single-session-per-user policy's displacement code (pre-existing behaviour,
# named here so the two displacement paths read alike and neither spells a literal).
CLOSE_CODE_AUTH_SESSION_CONFLICT = 4002

# The session id a socket asked for is connected under another user, so the socket is refused
# and the user who holds the id keeps theirs. The token is good: a client picks a new id, and
# must not refresh its token or sign its user out. Defined here beside the check that decides it.
CLOSE_CODE_SESSION_IN_USE = 4005


class SessionHeldByAnotherUser( Exception ):
    """
    A session id is connected under a different user than the one asking for it.

    A seat's listener id is held by the seat's own account even while nobody is connected on it.
    Its text is safe to send to the client: it names neither the id's owner nor their sockets.
    """


class WebSocketManager:
    """
    Manages WebSocket connections and provides Socket.IO-like emit functionality.
    
    This class acts as an adapter between the COSA queue system (which expects
    Socket.IO-like emit methods) and FastAPI's native WebSocket implementation.
    Supports user session management, event subscriptions, and thread-safe operations.
    
    Requires:
        - ConfigurationManager with LUPIN_CONFIG_MGR_CLI_ARGS environment variable
        - Configuration values for websocket behavior and available events
        - Main asyncio event loop reference for thread-safe operations
        
    Ensures:
        - Thread-safe WebSocket emission from background threads
        - User session management with optional single-session enforcement
        - Event subscription system with validation
        - Automatic cleanup of stale and dead connections
        - Socket.IO-compatible interface for COSA queue system
        
    Usage:
        manager = WebSocketManager()
        manager.set_event_loop(asyncio.get_event_loop())
        manager.connect(websocket, session_id, user_id, events)
        manager.emit("event_type", {"data": "value"})
    """
    
    def __init__( self ):
        """
        Initialize the WebSocket manager with empty connections and configuration.
        
        Requires:
            - ConfigurationManager environment variable LUPIN_CONFIG_MGR_CLI_ARGS is set
            - Configuration contains 'websocket available events' list
            
        Ensures:
            - Initializes all connection tracking dictionaries
            - Loads configuration for session management and events
            - Sets up event subscription system with validation
            - Configures single-session policy based on configuration
            
        Raises:
            - ValueError if websocket available events configuration is missing
            - ConfigException if configuration manager initialization fails
        """
        self.active_connections: Dict[str, WebSocket] = {}
        # Map session_id to user_id for routing
        self.session_to_user: Dict[str, str] = {}
        # Map user_id to list of their session_ids
        self.user_sessions: Dict[str, list] = {}
        # Cache user_id → email for debug logging (populated on connect, cleared on last disconnect)
        self.user_to_email: Dict[str, str] = {}
        # Track which sessions belong to admin users (for targeted admin broadcasts)
        self.session_is_admin: Dict[str, bool] = {}
        # Side map session_id → client type ("mobile" | "web") for the FCM wake
        # trigger (F-S6-1). user_sessions stores bare session-id strings, so the
        # platform marker lives here. Populated ONLY by the queue-WS auth path
        # (`client_type` in auth_request); absent marker ⇒ "web" — existing web
        # clients and the audio WS never send it, so they can never suppress a wake.
        self.session_client_types: Dict[str, str] = {}
        # Audio sockets that are open and have not signed in, each with the session id it asked for.
        # They are in no other map, so an unsigned socket can replace nobody's and receives nothing.
        # A speech request reads this to wait for the sign-in. Keyed by socket: the endpoint that
        # added one takes it out when it signs in or closes, so disconnect() has nothing to sweep.
        self.sockets_awaiting_sign_in: Dict[WebSocket, str] = {}
        # Listener sessions whose holder was the rightful owner when it signed in, so that a message
        # to one needs no second look at the bridge files. disconnect() takes an id out.
        self.confirmed_listeners: set = set()
        # CC transcript console watchers (row 27760534): cc_session_id (a SEAT's
        # stable_session_id) → the set of BROWSER session_ids watching it. Note the two
        # id spaces: the KEY is a Claude Code seat, the VALUES are browser sockets, and
        # they are never interchangeable.
        #
        # 🔴 THE WATCHER SET IS THE ONLY FILTER on console traffic. Append frames go out
        # by emit_to_session, which applies NO subscription check, so there is exactly
        # one place a frame can be dropped — deliberately, because the other place has
        # silently dropped everything before (see the comment in connect() about a
        # subscription list validating to []).
        #
        # 🔴 AND disconnect() MUST SWEEP IT. A closed tab or a dropped socket never sends
        # cc_transcript_unwatch, and if the entry survives, the tailer polls forever while
        # emit_to_session early-returns into a session already gone from
        # active_connections: a silent burn with no error anywhere.
        self.cc_transcript_watchers: Dict[str, set] = {}
        # Row dc446601: session_id → the ( user_id, device_key ) slot it holds. ONE
        # live /ws/queue socket per slot; a newer connection displaces the older with
        # CLOSE_CODE_SUPERSEDED. Only MOBILE queue-WS sessions get a slot at all
        # (Mr. Radio's ruling 2026-09-28) — which is what lets the multiplexer, the
        # legacy client and the console page sit side by side for one user without
        # any of them displacing another. That is a property of the key space, not a
        # rule anyone has to remember.
        #
        # 🔴 KEYED BY SESSION, AND THERE IS NO REVERSE INDEX — deliberately. A
        # slot→session map would be a second place the truth lives, and the failure
        # it invites is exact: the displaced socket's own late cleanup evicting its
        # SUCCESSOR, leaving a live socket holding no slot and a device that reads
        # as disconnected while it is not. Here a disconnect can pop only its own
        # entry, so that failure is unreachable rather than guarded. The holder
        # lookup scans one user's sessions, which is a handful.
        self.session_device_slots: Dict[str, tuple] = {}
        # Row dc446601 part 2 (María's F2): slot holders whose live frames are held —
        # stamped and buffered, not sent — until their replay has drained.
        self.resuming_sessions: set = set()
        # Row dc446601 part 2: the resume buffer. slot → deque of frames already
        # stamped with their seq, and slot → the last seq handed out.
        #
        # 🔴 KEYED ON THE SLOT, AND DELIBERATELY NOT SWEPT BY disconnect(). A
        # session id dies with its socket; the slot is what survives a reconnect,
        # so it is the only key a resume can be built on. It is also what keeps the
        # supersede case honest — the successor inherits the buffer and the seq
        # CONTINUES rather than restarting, so a reconnecting client is never handed
        # a second frame 1 carrying different contents while its last_seq quietly
        # means two things.
        #
        # 🔴 AND BECAUSE THEY OUTLIVE SESSIONS, THEY NEED THEIR OWN CEILING. Per-slot
        # capping alone bounds nothing: every device that ever connected would keep a
        # buffer forever. The OrderedDict is an LRU over slots — least recently
        # EMITTED-TO is evicted first, because the device most likely to come back is
        # the one whose backlog is worth keeping.
        #
        # 🔴 BUT NEVER A SLOT WITH A CONNECTED HOLDER. The LRU ranks by emit recency, and a
        # quiet phone that is still connected is exactly what ranks oldest. Evicting it
        # discards the seq and the backlog of a socket that is open right now, and its next
        # resume reads as a gap. Eviction takes the oldest slot with NO live holder; when
        # every slot is live the map is allowed past the ceiling, bounded by the number of
        # connections, and settles back at the next write once a holder disconnects.
        self.device_frame_buffers: "OrderedDict[tuple, deque]" = OrderedDict()
        self.device_seq: Dict[tuple, int] = {}
        # True while the slot map is held above its ceiling because every slot beyond it has a
        # live holder. It exists only so the overshoot warning fires once per CROSSING.
        self.device_buffers_over_cap: bool = False
        # Store reference to main event loop for thread-safe operations
        self.main_loop: Optional[asyncio.AbstractEventLoop] = None
        # Session management configuration
        self.config_mgr = ConfigurationManager( env_var_name="LUPIN_CONFIG_MGR_CLI_ARGS" )
        self.single_session_per_user = self.config_mgr.get( "websocket enforce single session per user", default=False, return_type="boolean" )
        self.agy_listener_email      = self.config_mgr.get( "websocket agy listener account email", default="" )
        self.device_buffer_size      = self.config_mgr.get( "websocket device frame buffer size", default=200, return_type="int" )
        self.device_buffer_max_slots = self.config_mgr.get( "websocket device frame buffer max slots", default=64, return_type="int" )
        self.session_timestamps: Dict[str, datetime] = {}  # Track when sessions connected
        self.debug = self.config_mgr.get( "app debug", default=False, return_type="boolean" )

        # Event subscription system
        self.session_subscriptions: Dict[str, List[str]] = {}  # Map session_id to list of subscribed events
        
        # Load available events from configuration
        event_list = self.config_mgr.get( "websocket available events", default=[], return_type="list-string" )
        if not event_list:
            raise ValueError( "websocket available events configuration is missing or empty! Please check lupin-app.ini" )
        
        self.available_events = set( event_list )
        print( f"[WS] Loaded {len(self.available_events)} available event types from configuration" )
        
        print( f"[WS] WebSocketManager initialized with single_session_per_user = {self.single_session_per_user}" )
    
    def set_event_loop( self, loop: asyncio.AbstractEventLoop ):
        """
        Store reference to the main event loop for thread-safe operations.
        
        This should be called during application startup to enable safe
        WebSocket emissions from background threads.
        
        Requires:
            - loop is a valid asyncio event loop
            
        Ensures:
            - Stores loop reference for thread-safe coroutine scheduling
            - Enables emit() method to work from any thread
            - Prints confirmation message
            
        Raises:
            - None
        """
        self.main_loop = loop
        print( "[WS] Event loop reference stored for thread-safe operations" )
    
    def connect( self, websocket: WebSocket, session_id: str, user_id: str = None, subscribed_events: List[str] = None, email: str = None, roles: list = None, client_type: str = None, device_id: str = None, enforce_single_session: bool = True ):
        """
        Add a new WebSocket connection with optional user association.

        Implements optional single-session policy: if enabled, closes old sessions
        when a user connects with a new session.

        Requires:
            - websocket is a valid FastAPI WebSocket instance
            - session_id is a unique string identifier
            - subscribed_events (if provided) contains valid event names or "*"
            - client_type (if provided) is the `client_type` value from the queue-WS
              auth_request (the mobile app sends "mobile"; web clients send nothing)
            - device_id (if provided) is the `device_id` value from the same
              auth_request — a stable per-install id. It is only consulted for a
              mobile session
            - enforce_single_session is False for an audio socket, which must not
              displace the queue socket of its own page

        Ensures:
            - Adds connection to active_connections dictionary, replacing the same
              user's socket on this session_id, dead or alive
            - Associates session with user if user_id provided
            - Closes old sessions if single-session policy enabled
            - Sets up event subscriptions (defaults to "*" for all events)
            - Records connection timestamp
            - Validates subscribed events against available_events
            - Claims the ( user_id, device_key ) slot for a mobile session, closing
              and fully deregistering whichever session held it, with
              CLOSE_CODE_SUPERSEDED. A web session claims no slot and
              so can neither displace nor be displaced
            - Records the session's client type in session_client_types — "mobile"
              iff client_type == "mobile", any other explicit value means "web"; an
              absent client_type writes "web" only for an unmapped session_id and
              never downgrades an established "mobile" entry (an audio socket may
              reuse the mobile app's queue session id without a marker)

        Raises:
            - SessionHeldByAnotherUser if session_id is another user's: see `owns_listener`, or
              they are connected on it. Check and registration are one step, so no race
            - Exception if closing old WebSocket connections fails (handled gracefully)
        """
        holder     = self.session_to_user.get( session_id )
        taken      = session_id in self.active_connections and holder is not None and holder != user_id
        owns       = None
        if session_id.startswith( LISTENER_SID_PREFIX ):
            owns = self.owns_listener( session_id, user_id, email )
            if owns is None: print( f"[WS] Listener session {session_id}: its owner is not known, so user {user_id} is not checked against one" )
        if owns is False or ( taken and not owns ):
            print( f"[WS] Refused session {session_id} to user {user_id}: it belongs to another user" )
            raise SessionHeldByAnotherUser( "session_id_in_use" )
        if taken:
            print( f"[WS] Closing user {holder} on session {session_id}: its owner {user_id} has signed in" )
            self.disconnect( session_id, close_code=CLOSE_CODE_SESSION_IN_USE, close_reason="session_id_in_use" )
        if owns: self.confirmed_listeners.add( session_id )

        # Check for single-session policy
        if enforce_single_session and user_id and self.single_session_per_user and user_id in self.user_sessions:
            existing_sessions = self.user_sessions[user_id][:]
            if len( existing_sessions ) > 0:
                print( f"[WS] User {user_id} already connected with {len(existing_sessions)} session(s), closing old ones" )
                for old_session_id in existing_sessions:
                    if old_session_id != session_id and old_session_id in self.active_connections:
                        # ONE close, carrying 4002, emitted by disconnect() itself.
                        #
                        # This used to close the socket here and THEN call disconnect(),
                        # which closed it a second time with the default 1000 — two
                        # closes racing, and the loser's code is the one the client
                        # reads. 4002 is what tells the displaced client this is
                        # PERMANENT (ws-channel.js PERMANENT_CLOSE_CODES) and not to
                        # auto-retry; 1000 winning would turn a deliberate displacement
                        # into a reconnect loop. Same race María caught in the row
                        # dc446601 supersede path, found here by looking for the second
                        # instance rather than waiting for it to be reported.
                        print( f"[WS] Closing old session {old_session_id} for user {user_id} (single-session policy)" )
                        self.disconnect( old_session_id, close_code=CLOSE_CODE_AUTH_SESSION_CONFLICT,
                                         close_reason="session_conflict_displaced" )
        
        # Add the new connection
        self.active_connections[session_id] = websocket
        self.session_timestamps[session_id] = datetime.now()
        
        if user_id:
            self.session_to_user[session_id] = user_id
            if user_id not in self.user_sessions:
                self.user_sessions[user_id] = []
            if session_id not in self.user_sessions[user_id]:
                self.user_sessions[user_id].append( session_id )
            if email:
                self.user_to_email[ user_id ] = email

        # Track admin status for targeted admin broadcasts
        self.session_is_admin[ session_id ] = bool( roles and "admin" in roles )

        # F-S6-1: pin the platform marker — exactly "mobile" marks a mobile
        # session; any other EXPLICIT value is web, so a desktop browser can
        # never suppress the phone's FCM wake. An ABSENT client_type must never
        # DOWNGRADE an established "mobile" entry (Rachel R1): the mobile app's
        # audio-WS connect reuses the queue-WS session id and passes no
        # client_type — overwriting here would silently kill wake suppression.
        if client_type is not None:
            self.session_client_types[ session_id ] = "mobile" if client_type == "mobile" else "web"
        elif session_id not in self.session_client_types:
            self.session_client_types[ session_id ] = "web"

        # Row dc446601: claim the device slot AFTER the marker above is pinned, and
        # read the slot off the marker rather than off the raw argument — the wake
        # trigger keys on that same marker, so slot and liveness cannot disagree
        # about what "mobile" means. Two pieces of code deciding one rule agree
        # until they do not.
        slot = self.resolve_device_slot( user_id, self.session_client_types.get( session_id ), device_id )
        if slot is not None:
            incumbent = self.slot_holder( user_id, slot )
            if incumbent is not None and incumbent != session_id:
                print( f"[WS] Session {session_id} supersedes {incumbent} for slot {slot}" )
                self.disconnect( incumbent, close_code=CLOSE_CODE_SUPERSEDED, close_reason="superseded" )
            self.session_device_slots[ session_id ] = slot

        # Store event subscriptions
        session_type = "listener" if session_id.startswith( "cc-listener-" ) else "browser"
        if subscribed_events:
            # Validate events
            valid_events = [e for e in subscribed_events if e == "*" or e in self.available_events]
            self.session_subscriptions[session_id] = valid_events
            print( f"[WS] Session {session_id} ({session_type}) subscribed to: {valid_events}" )

            # An ASKING client that validates to NOTHING is stored as [] — and the send
            # path's `.get( session_id, ["*"] )` permissive default never fires, because
            # the key EXISTS. So every frame is dropped while auth reports success.
            #
            # The asymmetry is real and deliberate-looking but nobody chose it: a client
            # asking for NOTHING gets ["*"] (everything, the else-branch below); a client
            # asking only for names the server does not publish gets [] (nothing). Asking
            # wrongly is punished harder than not asking.
            #
            # Storing [] is defensible — the client asked for nothing this server has.
            # Storing it SILENTLY is not: the line above prints an empty list that reads
            # like any other subscription line. Row 88347f65 spent five mechanisms and
            # four seats in the wrong layer because a drop path logged and a success path
            # did not. UNGATED, for the same reason as e73331c5 — the debug flag being off
            # is exactly the condition under which this goes unread.
            rejected = [ e for e in subscribed_events if e not in valid_events ]
            if rejected and not valid_events:
                print(
                    f"[WS] ⚠️ Session {session_id} ({session_type}) validated to ZERO events — "
                    f"EVERY frame to it will be dropped. Requested-but-unknown: {rejected}. "
                    f"Server publishes {len( self.available_events )} events "
                    f"(lupin-app.ini 'websocket available events')."
                )
            elif rejected:
                print(
                    f"[WS] ⚠️ Session {session_id} ({session_type}) requested "
                    f"{len( rejected )} unknown event(s), dropped from its subscription: {rejected}"
                )
        else:
            # Default: subscribe to all events
            self.session_subscriptions[session_id] = ["*"]
            print( f"[WS] Session {session_id} ({session_type}) subscribed to: all events (*)" )

        print( f"[WS] STATE after connect: {len( self.active_connections )} active, {len( self.user_sessions )} users: {list( self.user_sessions.keys() )[ :3 ]}" )

    def disconnect( self, session_id: str, close_code: int = 1000, close_reason: str = "Server disconnect" ):
        """
        Remove a WebSocket connection and clean up all associated data.

        Requires:
            - session_id is a string (may or may not exist in connections)
            - close_code / close_reason are the frame this socket should receive.
              The supersede path passes CLOSE_CODE_SUPERSEDED here
              rather than closing the socket itself and then calling in, so there
              is exactly one close and its code cannot lose a race to the default

        Ensures:
            - Removes connection from active_connections if present
            - Cleans up session timestamp tracking
            - Removes event subscription mappings
            - Cleans up user-to-session associations
            - Removes empty user session lists
            - Releases this session's device slot, and only this session's — a
              displaced socket's late cleanup must never evict its successor

        Raises:
            - None (handles missing keys gracefully)
        """
        # Log disconnect with session type and email
        session_type = "listener" if session_id.startswith( "cc-listener-" ) else "browser"
        user_id_tag  = self.session_to_user.get( session_id, "unknown" )
        email_tag    = self.user_to_email.get( user_id_tag, "" )
        email_suffix = f" ({email_tag})" if email_tag else ""
        print( f"[WS] Disconnecting {session_type} session {session_id} for user {user_id_tag}{email_suffix}" )

        if session_id in self.active_connections:
            # Explicitly close the WebSocket so the browser receives a close frame
            # and can trigger onclose → scheduleReconnect (prevents phantom connections)
            ws = self.active_connections[session_id]
            try:
                if self.main_loop and self.main_loop.is_running():
                    asyncio.run_coroutine_threadsafe(
                        ws.close( code=close_code, reason=close_reason ),
                        self.main_loop
                    )
            except Exception as e:
                print( f"[WS] Error closing WebSocket for {session_id}: {e}" )
            del self.active_connections[session_id]

        # Clean up session timestamp
        if session_id in self.session_timestamps:
            del self.session_timestamps[session_id]

        # Clean up event subscriptions
        if session_id in self.session_subscriptions:
            del self.session_subscriptions[session_id]

        # Clean up admin tracking
        self.session_is_admin.pop( session_id, None )
        self.confirmed_listeners.discard( session_id )

        # Clean up client-type marker (F-S6-1)
        self.session_client_types.pop( session_id, None )

        # Release the device slot (row dc446601). Popping by SESSION id is the whole
        # safety property: a displaced socket's endpoint coroutine wakes up long after
        # its successor took over and runs this for its own id, and it can reach
        # nothing but its own entry. Sweeping by SLOT would evict the successor.
        self.session_device_slots.pop( session_id, None )
        self.resuming_sessions.discard( session_id )

        # Clean up CC transcript console watches (row 27760534). THIS IS THE ONLY RELIABLE
        # END OF A WATCH: cc_transcript_unwatch is the polite path, and a closed tab or a
        # dropped socket never sends it. Sweeping here is what stops the tailer polling a
        # seat nobody is watching.
        self.drop_all_cc_transcript_watches( session_id )

        # Clean up user association
        if session_id in self.session_to_user:
            user_id = self.session_to_user[session_id]
            del self.session_to_user[session_id]

            if user_id in self.user_sessions:
                self.user_sessions[user_id].remove(session_id)
                if not self.user_sessions[user_id]:
                    del self.user_sessions[user_id]
                    self.user_to_email.pop( user_id, None )

        print( f"[WS] STATE after disconnect: {len( self.active_connections )} active, {len( self.user_sessions )} users: {list( self.user_sessions.keys() )[ :3 ]}" )

    # ── CC transcript console watcher registry (row 27760534) ──────────────────
    #
    # The registry owns the WATCHER COUNT, and therefore the tailer's lifecycle: a tailer
    # starts when a seat gains its FIRST watcher and stops when it loses its LAST. The
    # tailer itself has no concept of a watcher — it exposes start()/stop() and someone
    # must call them — so these two methods are where "starts on the first, stops after
    # the last" actually lives. (Rio caught the tailer's docstring claiming that lifecycle
    # while no code implemented it, 2026-09-27. A claim in a docstring is not a mechanism,
    # and it is worse than the gap, because an auditor reads the sentence and stops
    # looking.)

    def add_cc_transcript_watcher( self, cc_session_id: str, session_id: str ) -> bool:
        """
        Register one browser session as a watcher of one Claude Code seat.

        Requires:
            - cc_session_id is a seat's stable_session_id
            - session_id is a browser session id

        Ensures:
            - the watcher is recorded, idempotently — a re-watch from the same session does
              not double-count, so a reconnect cannot make a seat look busier than it is
            - returns True iff this was the seat's first watcher, which is the caller's
              signal to start the tailer
        """
        watchers = self.cc_transcript_watchers.setdefault( cc_session_id, set() )
        was_empty = not watchers
        watchers.add( session_id )
        return was_empty

    def remove_cc_transcript_watcher( self, cc_session_id: str, session_id: str ) -> bool:
        """
        Unregister one browser session from one seat.

        Requires:
            - cc_session_id and session_id are as above

        Ensures:
            - the watcher is removed if present; removing an absent one is a no-op, never
              an error, because an unwatch can race a disconnect that already swept it
            - an emptied seat's key is deleted, so the registry does not accumulate empty
              sets for every seat ever watched
            - returns True iff the seat now has no watchers, which is the caller's signal
              to stop the tailer
        """
        watchers = self.cc_transcript_watchers.get( cc_session_id )
        if watchers is None: return False

        watchers.discard( session_id )
        if watchers: return False

        del self.cc_transcript_watchers[ cc_session_id ]
        return True

    def drop_all_cc_transcript_watches( self, session_id: str ) -> List[str]:
        """
        Remove one browser session from every seat it was watching.

        This is the disconnect path, and the only reliable end of a watch — a closed tab
        never sends cc_transcript_unwatch.

        Requires:
            - session_id is a browser session id

        Ensures:
            - the session is removed from every seat's watcher set
            - seats left with no watchers have their keys deleted
            - returns the seats that are now unwatched, so the caller can stop their
              tailers; an empty list means this session was watching nothing
            - never raises, and is safe to call for a session that never watched anything
        """
        emptied = [ ]
        for cc_session_id in list( self.cc_transcript_watchers.keys() ):
            watchers = self.cc_transcript_watchers[ cc_session_id ]
            if session_id not in watchers: continue
            watchers.discard( session_id )
            if not watchers:
                del self.cc_transcript_watchers[ cc_session_id ]
                emptied.append( cc_session_id )
        return emptied

    def cc_transcript_watchers_of( self, cc_session_id: str ) -> set:
        """
        The browser sessions currently watching one seat.

        Ensures:
            - returns a copy, so a caller iterating it cannot be tripped by a concurrent
              watch or disconnect mutating the live set underneath
            - returns an empty set for a seat nobody is watching
        """
        return set( self.cc_transcript_watchers.get( cc_session_id, set() ) )

    def is_watching_cc_transcript( self, cc_session_id: str, session_id: str ) -> bool:
        """
        Whether one browser session is watching one seat.

        Ensures:
            - returns True iff the pair is registered
        """
        return session_id in self.cc_transcript_watchers.get( cc_session_id, set() )

    def register_session_user( self, session_id: str, user_id: str ):
        """
        Register a session-to-user association without a WebSocket connection.
        
        This is used when a TTS request comes in with authentication, allowing
        us to associate the session with a user before the audio WebSocket connects.
        
        Requires:
            - session_id is a non-empty string
            - user_id is a non-empty string
            
        Ensures:
            - Creates session-to-user mapping
            - Adds session to user's session list
            - Initializes user session list if needed
            - Avoids duplicate session entries
            - Prints confirmation message
            
        Raises:
            - None
        """
        # Store the association even if WebSocket hasn't connected yet
        self.session_to_user[session_id] = user_id
        
        # Track user sessions
        if user_id not in self.user_sessions:
            self.user_sessions[user_id] = []
        if session_id not in self.user_sessions[user_id]:
            self.user_sessions[user_id].append( session_id )
        
        print( f"[WS] Registered session {session_id} for user {user_id} (pre-WebSocket)" )

    # ── Device slots (row dc446601) ───────────────────────────────────────────

    @staticmethod
    def resolve_device_slot( user_id: str, client_type: str, device_id: str = None ):
        """
        The ( user_id, device_key ) slot a session claims, or None for no slot.

        A slot is the unit of supersession. A session only gets one when the server can tell its
        device apart from another: a mobile session that sent a real device_id.

        Requires:
            - client_type is the normalized marker from session_client_types
              ("mobile" | "web"), never the raw auth_request value — callers read the
              marker so the slot and the FCM wake trigger cannot disagree about what
              counts as mobile

        Ensures:
            - returns None unless user_id is truthy and client_type is exactly
              "mobile" and device_id is truthy
            - otherwise returns ( user_id, device_id )
            - a session holding no slot can neither displace nor be displaced
            - web clients get no slot: the multiplexer, the legacy client and the console page (a
              fresh session id per load) can all be open for one user, and a console tab must not
              kick the multiplexer off. A web session never enters the supersession path
            - a mobile client that sent no device_id gets no slot: two phones on one account would
              share one slot and displace each other, and the mobile app ignores close codes and
              reconnects after any close, so they would knock each other off forever. Holding no
              slot is strictly better than a wrong one, since the sockets then coexist like web tabs

        Raises:
            - None
        """
        if not user_id or client_type != "mobile" or not device_id:
            return None
        return ( user_id, device_id )

    def device_slot_of( self, session_id: str ):
        """
        The slot this session holds, or None if it holds none.

        Requires:
            - session_id is a string (may be unknown)

        Ensures:
            - returns the ( user_id, device_key ) tuple, or None

        Raises:
            - None
        """
        return self.session_device_slots.get( session_id )

    def slot_holder( self, user_id: str, slot ):
        """
        The session currently holding `slot`, or None.

        Requires:
            - slot is a value returned by resolve_device_slot

        Ensures:
            - returns a session_id whose recorded slot equals `slot`, else None
            - only sessions holding a live connection are considered — a
              register_session_user pre-registration holds no socket and so cannot
              be displaced or block a claim
            - it scans one user's sessions rather than consulting a slot→session index: a reverse
              index would be a second place the truth lives, and it invites a displaced socket's
              late cleanup to evict its successor. One user's socket list is a handful

        Raises:
            - None
        """
        for session_id in self.user_sessions.get( user_id, [] ):
            if session_id in self.active_connections and self.session_device_slots.get( session_id ) == slot:
                return session_id
        return None

    # ── Frame seq / resume buffer (row dc446601 part 2) ──────────────────────

    def buffer_frame_for_slot( self, slot, message: dict ) -> dict:
        """
        Assign this slot's next seq, retain a stamped copy, and return that copy.

        Requires:
            - slot is a value returned by resolve_device_slot (never None)
            - message is the frame about to go on the wire

        Ensures:
            - returns a new dict carrying "seq"; the caller's message is not mutated.
              emit_to_user builds one message and fans it out, so stamping in place
              would give every device the last writer's number — a bug invisible with
              one device connected
            - the retained frame is byte-identical to the returned one, so a replay
              cannot silently rewrite history
            - the slot's buffer holds at most device_buffer_size frames (oldest
              dropped) and at most device_buffer_max_slots buffers exist, the least
              recently emitted-to slot with no live holder being evicted
            - a slot with a connected holder is never evicted: when every slot beyond the
              ceiling is live, the map exceeds device_buffer_max_slots by at most the
              number of connected holders, one warning is printed per crossing, and the
              next write after enough holders disconnect evicts back down to the ceiling

        Raises:
            - None
        """
        buffers = self.device_frame_buffers
        if slot in buffers:
            buffers.move_to_end( slot )
        else:
            buffers[ slot ] = deque( maxlen=self.device_buffer_size )
            self._evict_unheld_slots( keep=slot )

        seq = self.device_seq.get( slot, 0 ) + 1
        self.device_seq[ slot ] = seq
        stamped = { **message, "seq": seq }
        buffers[ slot ].append( stamped )
        return stamped

    def _evict_unheld_slots( self, keep ) -> None:
        """
        Evict least-recently-emitted slots that have no live holder, down to the ceiling.

        Requires:
            - keep is the slot just inserted; it is never a candidate

        Ensures:
            - after the call len( device_frame_buffers ) <= device_buffer_max_slots, or every
              slot past the ceiling has a connected holder
            - a slot whose holder is connected is never removed
            - one warning per crossing into the over-ceiling state, and the state is cleared
              once the map is back at or under the ceiling

        Raises:
            - None
        """
        buffers = self.device_frame_buffers
        for candidate in list( buffers ):
            if len( buffers ) <= self.device_buffer_max_slots: break
            if candidate == keep or self.slot_holder( candidate[ 0 ], candidate ) is not None: continue
            del buffers[ candidate ]
            self.device_seq.pop( candidate, None )
        if len( buffers ) <= self.device_buffer_max_slots:
            self.device_buffers_over_cap = False
        elif not self.device_buffers_over_cap:
            self.device_buffers_over_cap = True
            print( f"[WS] device frame buffers: {len( buffers )} slots exceed the ceiling of {self.device_buffer_max_slots} because every slot beyond it has a connected holder; none are evicted" )

    def _stamp_for_session( self, session_id: str, message: dict ) -> dict:
        """
        Stamp and retain a frame if this session holds a device slot, else pass it through.

        Requires:
            - message is the frame about to be sent to session_id

        Ensures:
            - a session with no slot (every web client) gets the message unchanged and
              costs nothing: no copy, no buffer, no "seq" field that would mean nothing
            - a slot holder gets a stamped copy, retained for resume

        Raises:
            - None
        """
        slot = self.session_device_slots.get( session_id )
        if slot is None:
            return message
        return self.buffer_frame_for_slot( slot, message )

    def frames_since( self, slot, last_seq: int ):
        """
        The retained frames after `last_seq`, and whether continuity is proven.

        Requires:
            - last_seq is the client's highest received seq; 0 or absent means a
              fresh client with nothing to have missed

        Ensures:
            - returns ( frames_after_last_seq, gap ) with frames in seq order
            - gap is True exactly when the server cannot prove continuity from
              last_seq — frames were evicted by the cap, or nothing is held for a
              client claiming a non-zero last_seq (what a server restart looks like
              from the client's side)
            - gap is False for last_seq 0 against an unknown slot: a fresh client has
              missed nothing, and reporting a gap there would send every device's
              first-ever connection to a pointless full refetch
            - returns the gap flag, not just the frames: a partial replay that does not
              announce itself is worse than no replay, since the client believes it is
              current and stops asking

        Raises:
            - None
        """
        buffer = self.device_frame_buffers.get( slot )
        if buffer is None:
            return ( [], bool( last_seq ) )

        # María's F1: a client AHEAD of the server means the numbering restarted under
        # it (slot evicted by the LRU, or the process restarted and this slot has
        # emitted since). Every held frame is new to it, and continuity is unprovable.
        if last_seq > self.device_seq.get( slot, 0 ):
            return ( list( buffer ), True )

        if not buffer:
            # Trimmed empty by an ack. Trimming is not eviction: a client that acked
            # up to N and returns at N is fully current, and calling that a gap would
            # send it to refetch exactly what it just confirmed.
            return ( [], last_seq < self.device_seq.get( slot, 0 ) )

        frames = [ frame for frame in buffer if frame[ "seq" ] > last_seq ]
        gap    = buffer[ 0 ][ "seq" ] > last_seq + 1
        return ( frames, gap )

    def begin_resume( self, session_id: str ) -> bool:
        """
        Hold a slot holder's live frames until replay_and_resume drains them.

        A live frame sent before the replay finishes would overtake it. A client deduping on
        seq would then discard the replayed frames as already seen.

        Requires:
            - called right after connect(), with no await in between — that adjacency
              is what leaves no window for a frame to go out unheld

        Ensures:
            - a slot holder is added to resuming_sessions: its frames are still stamped
              and buffered, but not sent; returns True
            - a session holding no slot is untouched; returns False

        Raises:
            - None
        """
        if session_id not in self.session_device_slots:
            return False
        self.resuming_sessions.add( session_id )
        return True

    async def replay_and_resume( self, session_id: str, last_seq: int, send ) -> Optional[ dict ]:
        """
        Replay a slot holder's backlog after `last_seq`, then release the frames held.

        Everything goes out in seq order, and a resume_complete frame announces where the replay ends.

        Requires:
            - session_id was connected by connect() and held by begin_resume(); send
              is an async callable taking one frame
              (the socket's send_json)

        Ensures:
            - returns None, sending nothing, for a session holding no slot
            - otherwise sends: every retained frame after last_seq, then
              { type: resume_complete, replayed, gap, seq }, then every frame buffered
              meanwhile — and only then stops holding live frames. The final check for
              held frames and the release happen with no await between them, so no
              frame can be emitted into the gap
            - seq is the server's current seq for the slot, not the
              client's last_seq: after a restart the client must re-base on it, or it
              would discard every new frame as already seen
            - returns the resume_complete frame it sent (the first one, when a second follows)
            - a hole is announced, never papered over: the
              buffer is bounded, so frames emitted while the replay is on the wire can be
              evicted before they are sent. When the next frame's seq is not cursor + 1,
              seqs in between are gone, and the client must not believe it is current.
              Found during the replay proper, it turns `gap` True on the resume_complete
              that closes it. Found after resume_complete has already gone out with
              gap False, it is followed by a second resume_complete { gap: True } — sent
              before the frames that lie past the hole, so the client refetches rather
              than trusting them
            - a send failure propagates, and the session stays held; its disconnect()
              clears the hold

        Raises:
            - whatever send raises
        """
        slot = self.session_device_slots.get( session_id )
        if slot is None:
            self.resuming_sessions.discard( session_id )
            return None

        frames, gap = self.frames_since( slot, last_seq )
        cursor      = 0 if gap and last_seq > self.device_seq.get( slot, 0 ) else last_seq
        replayed    = 0
        # The FIRST batch's gap was already measured by frames_since against the client's own
        # last_seq; only a batch read AFTER frames were sent can reveal a fresh hole.
        while frames:
            for frame in frames:
                await send( frame )
                cursor    = frame[ "seq" ]
                replayed += 1
            frames = [ f for f in self.device_frame_buffers.get( slot, () ) if f[ "seq" ] > cursor ]
            if frames and frames[ 0 ][ "seq" ] > cursor + 1: gap = True

        complete = { "type": "resume_complete", "replayed": replayed, "gap": gap,
                     "seq": self.device_seq.get( slot, 0 ) }
        await send( complete )
        cursor = max( cursor, complete[ "seq" ] )

        # Frames emitted while resume_complete was on the wire: send them, then release.
        # A hole here is announced AFTER a resume_complete that said gap False, so it needs a
        # second one, and it must go out BEFORE the frames past the hole.
        hole_announced = gap
        pending        = [ f for f in self.device_frame_buffers.get( slot, () ) if f[ "seq" ] > cursor ]
        while pending:
            if not hole_announced and pending[ 0 ][ "seq" ] > cursor + 1:
                await send( { "type": "resume_complete", "replayed": replayed, "gap": True,
                              "seq": self.device_seq.get( slot, 0 ) } )
                hole_announced = True
            for frame in pending:
                await send( frame )
                cursor = frame[ "seq" ]
            pending = [ f for f in self.device_frame_buffers.get( slot, () ) if f[ "seq" ] > cursor ]
        self.resuming_sessions.discard( session_id )
        return complete

    def ack_frames( self, session_id: str, seq: int ) -> int:
        """
        Drop this session's slot buffer up to and including `seq`.

        Requires:
            - session_id is the acking session; seq is its highest processed frame

        Ensures:
            - returns the number of frames dropped
            - a session holding no slot is a silent no-op, so an ack cannot reach a
              buffer that is not its own device's
            - an ack beyond the newest frame simply empties the buffer

        Raises:
            - None
        """
        slot = self.session_device_slots.get( session_id )
        if slot is None:
            return 0
        buffer = self.device_frame_buffers.get( slot )
        if buffer is None:
            return 0

        dropped = 0
        while buffer and buffer[ 0 ][ "seq" ] <= seq:
            buffer.popleft()
            dropped += 1
        return dropped

    def has_live_mobile_session( self, user_id: str ) -> bool:
        """
        Report whether the user has a live WebSocket session marked `client_type: "mobile"`.

        This is the FCM wake-trigger input: the wake push fires only when the user has no live
        mobile session. A live web or desktop session must not suppress the phone's wake.

        Requires:
            - user_id is a string (may have no sessions)

        Ensures:
            - Returns True iff at least one of the user's sessions is both present
              in active_connections and marked "mobile" in session_client_types
            - Returns False for unknown users, connectionless pre-registrations,
              and users whose only live sessions are web/audio/listener
            - liveness keys on the queue WS: only the queue-WS auth path records "mobile" in
              session_client_types, and `register_session_user` pre-registrations without a socket
              don't count

        Raises:
            - None
        """
        for session_id in self.user_sessions.get( user_id, [] ):
            if session_id in self.active_connections and self.session_client_types.get( session_id ) == "mobile":
                return True
        return False

    async def async_emit( self, event: str, data: dict ):
        """
        Emit an event to all connected WebSocket clients asynchronously.
        
        Mimics Socket.IO's emit functionality for COSA queue compatibility.
        Sends messages only to clients subscribed to the event.
        
        Requires:
            - event is a non-empty string event name
            - data is a dictionary containing event data
            
        Ensures:
            - Creates timestamped message in expected format
            - Sends to all clients subscribed to the event or "*"
            - Automatically disconnects failed connections
            - Cleans up disconnected clients from tracking
            
        Raises:
            - None (WebSocket send failures handled gracefully)
        """
        # Build message in format expected by queue.js
        message = {
            "type": event,
            "timestamp": du.get_current_datetime_iso(),
            **data
        }
        
        # Send to all connected clients that are subscribed to this event
        disconnected = []
        for session_id, websocket in self.active_connections.items():
            # Check if this session is subscribed to this event
            subscriptions = self.session_subscriptions.get( session_id, ["*"] )
            
            if "*" in subscriptions or event in subscriptions:
                try:
                    await websocket.send_json( message )
                except:
                    # Mark for removal if send fails
                    disconnected.append( session_id )
        
        # Clean up disconnected clients
        for session_id in disconnected:
            self.disconnect( session_id )
    
    def get_connection_count( self ) -> int:
        """
        Return the number of active WebSocket connections.
        
        Requires:
            - None
            
        Ensures:
            - Returns count of active_connections dictionary
            
        Raises:
            - None
        """
        return len( self.active_connections )
    
    def is_connected( self, session_id: str ) -> bool:
        """
        Check if a specific session has an active WebSocket connection.
        
        Requires:
            - session_id is a string
            
        Ensures:
            - Returns True if session exists in active_connections
            - Returns False otherwise
            
        Raises:
            - None
        """
        return session_id in self.active_connections

    def owns_listener( self, session_id: str, user_id: Optional[str], email: Optional[str] ) -> Optional[bool]:
        """
        Say whether an account is the rightful owner of a listener's session id.

        A seat's bridge names the account its listener signs in with, in `user_id`.
        The AGY inbox has no bridge, so its account is the configuration's.

        Requires:
            - session_id starts with `LISTENER_SID_PREFIX`
            - user_id and email are the account's own, or None

        Ensures:
            - returns True or False when the owner is known, else None
            - the owner is unknown with no bridge, no `user_id` in it, an unreadable one or an empty key
            - a bridge counts whether or not its seat's process is alive, as this may run in a container
        """
        tag = session_id[ len( LISTENER_SID_PREFIX ): ]
        if tag.startswith( "agy-" ):
            if not self.agy_listener_email: return None
            return ( email or "" ).lower() == self.agy_listener_email.lower()
        try:
            bridge = session_bridge.find_session_by_id( tag, check_pid=False )
        except ( TypeError, AttributeError ) as problem:      # a bridge file whose ids are not strings
            print( f"[WS] Could not read the bridge files for {session_id}: {type( problem ).__name__}" )
            return None
        owner = bridge.get( "user_id" ) if bridge else None
        return owner == user_id if owner else None

    def reachable_listener( self, job_id: str ) -> Optional[str]:
        """
        Return a seat's or inbox's listener session id when a message to it reaches its owner.

        Requires:
            - job_id is a seat's 8-character hash or an inbox tag

        Ensures:
            - returns None when no listener is connected, or when another account holds its id
            - an owner nobody can name counts as reached, as `connect` let the holder in
        """
        session_id = f"{LISTENER_SID_PREFIX}{job_id}"
        if session_id not in self.active_connections: return None
        if session_id in self.confirmed_listeners: return session_id
        holder = self.session_to_user.get( session_id )
        if self.owns_listener( session_id, holder, self.user_to_email.get( holder ) ) is False:
            print( f"[WS-DISPATCH] Not delivered to {session_id}: user {holder} holds it and is not its owner" )
            return None
        return session_id

    async def emit_to_session( self, session_id: str, event: str, data: dict ):
        """
        Emit an event to a specific WebSocket session.
        
        Requires:
            - session_id is a non-empty string
            - event is a non-empty string event name
            - data is a dictionary containing event data
            
        Ensures:
            - Sends timestamped message to specified session if active
            - Disconnects session if send fails
            - Returns early if session not found
            
        Raises:
            - None (WebSocket send failures handled gracefully)
        """
        if session_id not in self.active_connections:
            return
            
        message = {
            "type": event,
            "timestamp": du.get_current_datetime_iso(),
            **data
        }
        
        # Row dc446601 part 2: stamp + retain for a slot holder; pass through otherwise.
        message = self._stamp_for_session( session_id, message )
        if session_id in self.resuming_sessions: return    # held: replay_and_resume sends it

        try:
            websocket = self.active_connections[session_id]
            await websocket.send_json( message )
        except:
            self.disconnect( session_id )
    
    def emit( self, event: str, data: dict ):
        """
        Thread-safe synchronous wrapper for emit functionality.
        
        This method is called by COSA queues which expect synchronous Socket.IO-style emit.
        Uses asyncio.run_coroutine_threadsafe to safely schedule the coroutine
        on the main event loop from any thread.
        
        Requires:
            - event is a non-empty string event name
            - data is a dictionary containing event data
            - self.main_loop is set and running
            
        Ensures:
            - Schedules async emission on main event loop
            - Does not block calling thread
            - Prints error messages if event loop unavailable
            - Provides debug output when enabled
            
        Raises:
            - None (errors logged but not raised)
        """
        if not self.main_loop:
            print( f"[ERROR] No event loop reference - cannot emit {event}" )
            return
        
        if not self.main_loop.is_running():
            print( f"[ERROR] Event loop not running - cannot emit {event}" )
            return
        
        try:
            # Schedule coroutine on main event loop from any thread
            future = asyncio.run_coroutine_threadsafe(
                self._async_emit( event, data ),
                self.main_loop
            )
            # Don't wait for result to avoid blocking
            if self.debug:
                print( f"[WS] Scheduled emission of {event}" )
        except Exception as e:
            print( f"[ERROR] Failed to schedule emission: {e}" )
    
    async def _async_emit( self, event: str, data: dict ):
        """
        Internal async method to emit events to all clients.
        
        This is the actual implementation that sends to WebSocket clients.
        Used by the thread-safe emit() wrapper method.
        
        Requires:
            - event is a non-empty string event name
            - data is a dictionary containing event data
            
        Ensures:
            - Delegates to async_emit for actual message sending
            
        Raises:
            - None (exceptions propagated from async_emit)
        """
        await self.async_emit( event, data )
    
    def emit_to_user_sync( self, user_id: str, event: str, data: dict ):
        """
        Thread-safe synchronous wrapper for emit_to_user.

        COSA queues call this because they expect a synchronous emit. It uses
        asyncio.run_coroutine_threadsafe to schedule the coroutine on the main event loop.

        Requires:
            - user_id is a non-empty string
            - event is a non-empty string event name
            - data is a dictionary containing event data
            - self.main_loop is set and running

        Ensures:
            - Schedules async emission to user on main event loop
            - Does not block calling thread
            - Prints error messages if event loop unavailable
            - Prints confirmation when successfully scheduled
            - delivers only to the named user's sessions, so it is the right primitive for events
              private to that user (notification queue updates, response payloads, anything another
              admin should not see)
            - queue or job state events that admins watching the system-wide view should also see
              (job_created, job_removed, job_paused, job_resumed, job_state_transition) go through
              `emit_to_user_and_admins_sync` instead: emitting `job_removed` only here reaches the
              owner's browser sessions and never tells the admin browser, which keeps stale job cards

        Raises:
            - None (errors logged but not raised)
        """
        if not self.main_loop:
            print( f"[ERROR] No event loop reference - cannot emit {event} to user {user_id}" )
            return
        
        if not self.main_loop.is_running():
            print( f"[ERROR] Event loop not running - cannot emit {event} to user {user_id}" )
            return
        
        try:
            # Schedule coroutine on main event loop from any thread
            future = asyncio.run_coroutine_threadsafe(
                self.emit_to_user( user_id, event, data ),
                self.main_loop
            )
            # Don't wait for result to avoid blocking the COSA thread
            email_tag    = self.user_to_email.get( user_id, "" )
            email_suffix = f" ({email_tag})" if email_tag else ""
            print( f"[WS] Scheduled emission of {event} to user {user_id}{email_suffix}" )
        except Exception as e:
            print( f"[ERROR] Failed to schedule emission to user {user_id}: {e}" )

    def emit_to_session_sync( self, session_id: str, event: str, data: dict ):
        """
        Thread-safe synchronous wrapper for emit_to_session.

        Used for cross-user delivery to CC listener sessions that authenticate
        as a service account (different user_id than the target human user).

        Requires:
            - session_id is a non-empty string
            - event is a non-empty string event name
            - data is a dictionary containing event data
            - self.main_loop is set and running

        Ensures:
            - Returns immediately if session not in active_connections (no-op)
            - Schedules async emission to session on main event loop
            - Does not block calling thread

        Raises:
            - None (errors logged but not raised)
        """
        if session_id not in self.active_connections:
            return

        if not self.main_loop:
            print( f"[ERROR] No event loop reference - cannot emit {event} to session {session_id}" )
            return

        if not self.main_loop.is_running():
            print( f"[ERROR] Event loop not running - cannot emit {event} to session {session_id}" )
            return

        try:
            asyncio.run_coroutine_threadsafe(
                self.emit_to_session( session_id, event, data ),
                self.main_loop
            )
            print( f"[WS] Scheduled emission of {event} to session {session_id}" )
        except Exception as e:
            print( f"[ERROR] Failed to schedule emission to session {session_id}: {e}" )

    def emit_to_admins_sync( self, event: str, data: dict, exclude_user_id: str = None ):
        """
        Emit event to all connected admin sessions, optionally excluding one user.

        Requires:
            - event is a non-empty string event name
            - data is a dictionary containing event data
            - self.main_loop is set and running

        Ensures:
            - Sends event to all sessions where session_is_admin is True
            - Skips sessions belonging to exclude_user_id (to avoid double delivery)
            - Thread-safe via asyncio.run_coroutine_threadsafe
            - Does not block calling thread

        Raises:
            - None (errors logged but not raised)
        """
        if not self.main_loop or not self.main_loop.is_running():
            return

        # Collect admin user_ids (deduplicated), excluding the specified user
        admin_user_ids = set()
        for session_id, is_admin in self.session_is_admin.items():
            if not is_admin:
                continue
            user_id = self.session_to_user.get( session_id )
            if user_id and user_id != exclude_user_id:
                admin_user_ids.add( user_id )

        for admin_uid in admin_user_ids:
            try:
                asyncio.run_coroutine_threadsafe(
                    self.emit_to_user( admin_uid, event, data ),
                    self.main_loop
                )
                email_tag    = self.user_to_email.get( admin_uid, "" )
                email_suffix = f" ({email_tag})" if email_tag else ""
                if self.debug: print( f"[WS] Admin broadcast: {event} → {admin_uid}{email_suffix}" )
            except Exception as e:
                print( f"[ERROR] Failed to schedule admin emission to {admin_uid}: {e}" )

    def emit_to_user_and_admins_sync( self, user_id: str, event: str, data: dict ):
        """
        Canonical dual-emit for queue and job state events.

        Delivers the event to the owning user and every admin session watching the global queue.
        The owner is deduplicated, so an owner who is also an admin gets the event once.

        Requires:
            - user_id is the owning user UUID (non-empty string)
            - event is a non-empty string event name
            - data is a JSON-serializable dict
            - self.main_loop is set and running (matches the underlying primitives)

        Ensures:
            - Owner receives the event via emit_to_user_sync
            - All admin sessions where session_is_admin is True receive the
              event, deduplicated, with the owner's user_id excluded to prevent
              double delivery when the owner is also an admin
            - Both underlying calls are thread-safe via run_coroutine_threadsafe
            - Errors in either call are logged but never raised
            - No-op if main_loop is missing or stopped (matches existing primitives)
            - this is the method for any event that signals a queue or job mutation admins should
              see (created, removed, paused, resumed, state transitions). Calling emit_to_user_sync
              and emit_to_admins_sync separately lets a caller forget the second call, which stranded
              cards in admin browsers
            - emit_to_user_sync alone is for events admins should not see (private notifications,
              response payloads), and emit() is only for system-wide events (sounds, time updates)

        Raises:
            - None (errors logged by underlying methods but not raised)
        """
        self.emit_to_user_sync( user_id, event, data )
        self.emit_to_admins_sync( event, data, exclude_user_id=user_id )

    def emit_to_user_or_listener_sync(
        self,
        user_id: Optional[str],
        job_id: Optional[str],
        event: str,
        data: dict
    ) -> dict:
        """
        Canonical dual-emit for notifications that may target a CC listener.

        Tries the primary user emit when the user has any active sessions. When `job_id` is given
        and `reachable_listener` finds the listener of that job, it also emits to that session.

        Requires:
            - user_id is None or a non-empty string (UUID for connected users)
            - job_id is None or a non-empty string
            - event is a non-empty event name string
            - data is a JSON-serializable dict
            - self.main_loop is set and running (matches sibling sync helpers)

        Ensures:
            - Returns dict {"user_delivered": bool, "listener_delivered": bool,
                            "any_delivered": bool}
            - user_delivered is True iff user_id had at least one active session
              and the underlying emit_to_user_sync did not fail
            - listener_delivered is True iff job_id was provided, its listener's
              rightful owner is connected (or the owner is unknown) and the
              underlying emit_to_session_sync did not fail
            - any_delivered is True iff at least one of the two delivered
            - Errors in either underlying call are caught, logged, and never
              re-raised (consistent with sibling sync helpers)
            - No-op (returns all-False) if main_loop is missing or stopped
            - the two emits are independent: both fire if both targets are reachable, and neither
              blocks the other. CC listeners authenticate as a service account and not as the
              human, so emit_to_user_sync alone will not reach them
            - use emit_to_user_sync directly only for events with no job_id concept (auth lifecycle,
              system events), and emit_to_user_and_admins_sync for queue/job state events

        Raises:
            - None (consistent with sibling sync helpers)
        """
        result = {
            "user_delivered"     : False,
            "listener_delivered" : False,
            "any_delivered"      : False,
        }

        listener_sid           = self.reachable_listener( job_id ) if job_id else None
        listener_in_user_fanout = False

        # Try primary user emit (only if user_id is provided and connected)
        if user_id and self.is_user_connected( user_id ):
            # Detect listener-already-covered BEFORE emitting so we can decide
            # whether the listener-targeted emit below would be a duplicate.
            # When the cc-listener authenticates with the same credentials as
            # the human user (the typical local-dev case), its session_id sits
            # in user_sessions[user_id] and emit_to_user_sync already reaches
            # it — a follow-on emit_to_session_sync is a duplicate dispatch
            # and produces the symptom: every voice message echoed back as
            # two "Received: ..." notifications + double tmux injection.
            if listener_sid and listener_sid in self.user_sessions.get( user_id, [] ):
                listener_in_user_fanout = True
            try:
                self.emit_to_user_sync( user_id, event, data )
                result[ "user_delivered" ] = True
                if listener_in_user_fanout:
                    # User fan-out reached the listener too — count it.
                    result[ "listener_delivered" ] = True
            except Exception as user_err:
                print( f"[WS-DISPATCH] emit_to_user_sync failed for user={user_id}: {user_err}" )

        # Listener-targeted fallback (independent of primary success), but ONLY
        # if the listener session was NOT already covered by the user fan-out.
        if listener_sid and not listener_in_user_fanout:
            try:
                self.emit_to_session_sync( listener_sid, event, data )
                result[ "listener_delivered" ] = True
            except Exception as listener_err:
                print( f"[WS-DISPATCH] emit_to_session_sync failed for {listener_sid}: {listener_err}" )

        result[ "any_delivered" ] = result[ "user_delivered" ] or result[ "listener_delivered" ]
        return result

    def is_user_connected( self, user_id: str ) -> bool:
        """
        Check if a specific user has any active WebSocket connections.
        
        Requires:
            - user_id is a non-empty string
            
        Ensures:
            - Returns True if user has at least one active session
            - Returns False if user has no sessions or all sessions inactive
            - Validates sessions against active_connections
            
        Raises:
            - None
        """
        if user_id not in self.user_sessions:
            return False
        
        # Check if any of the user's sessions are still active
        active_sessions = [
            session_id for session_id in self.user_sessions[user_id]
            if session_id in self.active_connections
        ]
        
        return len( active_sessions ) > 0
    
    def get_user_connection_count( self, user_id: str ) -> int:
        """
        Get the number of active connections for a specific user.
        
        Requires:
            - user_id is a string
            
        Ensures:
            - Returns count of active sessions for the user
            - Returns 0 if user has no sessions
            - Only counts sessions present in active_connections
            
        Raises:
            - None
        """
        if user_id not in self.user_sessions:
            return 0
        
        active_sessions = [
            session_id for session_id in self.user_sessions[user_id]
            if session_id in self.active_connections
        ]
        
        return len( active_sessions )
    
    async def emit_to_user( self, user_id: str, event: str, data: dict ) -> bool:
        """
        Emit an event to all sessions belonging to a specific user.
        
        Args:
            user_id: The user ID to send to
            event: The event type
            data: The data to send
            
        Returns:
            bool: True if message was sent to at least one connection, False if user not available
        """
        if user_id not in self.user_sessions:
            print( f"[WS] emit_to_user: user {user_id} not in user_sessions — delivery skipped" )
            return False

        message = {
            "type": event,
            "timestamp": du.get_current_datetime_iso(),
            **data
        }

        sent_count = 0
        disconnected = []
        orphaned     = []
        declined     = []

        sessions = list( self.user_sessions[ user_id ] )
        for session_id in sessions:
            if session_id in self.active_connections:
                # Check if this session is subscribed to this event
                subscriptions = self.session_subscriptions.get( session_id, ["*"] )

                if "*" in subscriptions or event in subscriptions:
                    try:
                        websocket = self.active_connections[ session_id ]
                        # PER SESSION, not once for the fan-out: each device's seq is
                        # its own, and `message` is shared by every session in this loop.
                        payload = self._stamp_for_session( session_id, message )
                        # Held while resuming (María's F2): buffered, and sent by
                        # replay_and_resume in seq order. Still counted as delivered —
                        # the socket is live, and a zero count here reads as "device
                        # offline" to the wake path.
                        if session_id not in self.resuming_sessions:
                            await websocket.send_json( payload )
                        sent_count += 1
                    except Exception as send_err:
                        print( f"[WS] emit_to_user: send_json failed for session {session_id}: {send_err}" )
                        disconnected.append( session_id )
                else:
                    declined.append( session_id )
                    if self.debug: print( f"[WS] emit_to_user: session {session_id} not subscribed to {event}" )
            else:
                print( f"[WS] emit_to_user: session {session_id} not in active_connections (orphaned, cleaning up)" )
                orphaned.append( session_id )

        # Clean up disconnected sessions
        for session_id in disconnected:
            self.disconnect( session_id )

        # Clean up orphaned sessions (in user_sessions but not in active_connections)
        for session_id in orphaned:
            self.disconnect( session_id )

        # A DECLINE IS ONLY LEGIBLE NEXT TO THE DELIVERIES IT SITS BESIDE.
        # Before 2026-09-01 this method logged the drop path and said NOTHING on
        # success, so a user whose two sockets split one-per-transport produced a
        # stream of loud "not subscribed" lines and total silence on the frames
        # that DID land. That reads as an outage. It cost three seats six hours on
        # row 88347f65, chasing a subscription bug in a path that was working:
        # every one of 749 declines was an AUDIO socket correctly refusing a QUEUE
        # event, while the queue socket beside it received them.
        #
        # So a decline now reports the delivery count in the same line. Emitted
        # only when something was BOTH delivered and declined — the case that
        # previously looked like failure. Ungated, because the debug flag being off
        # is exactly the condition under which the old silence was mistaken for
        # breakage.
        if declined and sent_count > 0:
            print( f"[WS] emit_to_user: {event} to user {user_id} — "
                   f"delivered={sent_count}, declined={len( declined )} "
                   f"({', '.join( declined )}) — declines are the subscription "
                   f"filter working, NOT a delivery failure" )

        if sent_count == 0:
            print( f"[WS] emit_to_user: {event} to user {user_id} — sent_count=0 (sessions={len( sessions )})" )

        return sent_count > 0
    
    async def emit_to_all( self, event: str, data: dict ):
        """
        Emit an event to all connected WebSocket clients.
        
        Alias for async_emit to match expected API naming conventions.
        
        Requires:
            - event is a non-empty string event name
            - data is a dictionary containing event data
            
        Ensures:
            - Delegates to async_emit for message broadcasting
            
        Raises:
            - None (exceptions propagated from async_emit)
        """
        await self.async_emit( event, data )
    
    def set_single_session_policy( self, enabled: bool ):
        """
        Enable or disable single-session-per-user policy.
        
        When enabled, new connections from a user will close their old sessions.
        
        Requires:
            - enabled is a boolean value
            
        Ensures:
            - Updates single_session_per_user flag
            - Prints confirmation message
            - Policy takes effect on subsequent connections
            
        Raises:
            - None
        """
        self.single_session_per_user = enabled
        print( f"[WS] Single-session policy {'enabled' if enabled else 'disabled'}" )
    
    def get_session_info( self, session_id: str ) -> Optional[dict]:
        """
        Get detailed information about a specific WebSocket session.
        
        Requires:
            - session_id is a string
            
        Ensures:
            - Returns dict with session details if session exists
            - Returns None if session not found in active_connections
            - Includes connection duration and timestamp information
            - Includes associated user_id if available
            
        Raises:
            - None
        """
        if session_id not in self.active_connections:
            return None
            
        info = {
            "session_id": session_id,
            "connected": True,
            "user_id": self.session_to_user.get( session_id ),
            "client_type": self.session_client_types.get( session_id, "web" ),
            "connected_at": self.session_timestamps.get( session_id ).isoformat() if session_id in self.session_timestamps else None
        }
        
        # Calculate connection duration
        if session_id in self.session_timestamps:
            duration = datetime.now() - self.session_timestamps[session_id]
            info["duration_seconds"] = duration.total_seconds()
        
        return info
    
    def get_all_sessions_info( self ) -> list:
        """
        Get detailed information about all active WebSocket sessions.
        
        Requires:
            - None
            
        Ensures:
            - Returns list of session info dictionaries
            - Each dict contains session details from get_session_info
            - Empty list if no active connections
            
        Raises:
            - None
        """
        sessions = []
        for session_id in self.active_connections:
            info = self.get_session_info( session_id )
            if info:
                sessions.append( info )
        return sessions
    
    def cleanup_stale_sessions( self, max_age_hours: int = 24 ) -> int:
        """
        Remove WebSocket sessions older than specified age.
        
        Requires:
            - max_age_hours is a positive integer
            
        Ensures:
            - Identifies sessions older than max_age_hours
            - Disconnects and cleans up stale sessions
            - Prints cleanup messages for removed sessions
            - Returns count of cleaned up sessions
            
        Raises:
            - None
        """
        now = datetime.now()
        stale_sessions = []
        
        for session_id, timestamp in self.session_timestamps.items():
            age = now - timestamp
            if age.total_seconds() > (max_age_hours * 3600):
                stale_sessions.append( session_id )
        
        for session_id in stale_sessions:
            print( f"[WS] Cleaning up stale session {session_id} (age > {max_age_hours} hours)" )
            self.disconnect( session_id )
        
        return len( stale_sessions )
    
    async def heartbeat_check( self ) -> int:
        """
        Send ping messages to all connections and remove dead ones.
        
        This method is called periodically by the heartbeat background task
        to proactively detect and clean up dead WebSocket connections.
        
        Requires:
            - Method is called from async context
            - Configuration may disable heartbeat checking
            
        Ensures:
            - Sends sys_ping message to all active connections
            - Identifies and removes connections that fail to receive ping
            - Prints summary of removed connections
            - Returns early if heartbeat disabled in configuration
            
        Raises:
            - None (WebSocket failures handled gracefully)
        """
        if not self.config_mgr.get( "websocket heartbeat enabled", default=True, return_type="boolean" ):
            return 0
        
        dead_sessions = []
        
        # Send ping to each connection
        for session_id, websocket in list( self.active_connections.items() ):
            try:
                # Attempt to send a ping message
                await websocket.send_json( {
                    "type": "sys_ping",
                    "timestamp": du.get_current_datetime_iso()
                } )
            except:
                # Connection is dead, mark for removal
                dead_sessions.append( session_id )
        
        # Clean up dead connections
        for session_id in dead_sessions:
            print( f"[WS-HEARTBEAT] Detected dead session: {session_id}" )
            self.disconnect( session_id )
        
        if dead_sessions:
            print( f"[WS-HEARTBEAT] Removed {len(dead_sessions)} dead connection(s)" )
        
        return len( dead_sessions )
    
    async def auto_cleanup( self ) -> int:
        """
        Run automatic cleanup of stale WebSocket sessions.
        
        This method is called periodically by the cleanup background task
        to remove sessions that have been connected for too long.
        
        Requires:
            - Method is called from async context
            - Configuration may disable auto cleanup
            
        Ensures:
            - Gets max age from configuration (default 24 hours)
            - Calls cleanup_stale_sessions with configured max age
            - Prints summary if sessions were cleaned
            - Returns early if cleanup disabled in configuration
            
        Raises:
            - None
        """
        if not self.config_mgr.get( "websocket cleanup enabled", default=True, return_type="boolean" ):
            return 0
        
        max_age_hours = self.config_mgr.get( "websocket session max age hours", default=24, return_type="int" )
        cleaned = self.cleanup_stale_sessions( max_age_hours )
        
        if cleaned > 0:
            print( f"[WS-CLEANUP] Cleaned {cleaned} stale session(s) older than {max_age_hours} hours" )
        
        return cleaned
    
    def update_subscriptions( self, session_id: str, events: List[str], action: str = "replace" ) -> bool:
        """
        Allow clients to update their event subscriptions after connection.
        
        Requires:
            - session_id exists in session_subscriptions
            - events is a list of strings (may include "*" for all events)
            - action is one of "replace", "add", or "remove"
            
        Ensures:
            - Validates events against available_events list
            - Updates subscriptions according to specified action
            - Prints confirmation of subscription changes
            - Returns True if successful, False if session not found
            - Handles duplicate prevention for "add" action
            
        Raises:
            - None
        """
        if session_id not in self.session_subscriptions:
            return False
        
        # Validate events
        valid_events = [e for e in events if e == "*" or e in self.available_events]
        
        if action == "replace":
            self.session_subscriptions[session_id] = valid_events
        elif action == "add":
            current = self.session_subscriptions[session_id]
            # Avoid duplicates
            self.session_subscriptions[session_id] = list( set( current + valid_events ) )
        elif action == "remove":
            current = self.session_subscriptions[session_id]
            self.session_subscriptions[session_id] = [e for e in current if e not in valid_events]
        
        print( f"[WS] Updated subscriptions for {session_id}: {self.session_subscriptions[session_id]}" )
        return True
    
    def get_subscription_stats( self ) -> dict:
        """
        Get comprehensive statistics about event subscriptions across all sessions.
        
        Requires:
            - None
            
        Ensures:
            - Returns dict with total connection count
            - Includes count of wildcard subscribers ("*")
            - Includes count of filtered (specific event) connections
            - Provides per-event subscription counts
            - Counts only reflect active sessions with subscriptions
            
        Raises:
            - None
        """
        stats = {
            "total_connections": len( self.active_connections ),
            "subscription_counts": {},
            "wildcard_subscribers": 0,
            "filtered_connections": 0
        }
        
        for session_id, events in self.session_subscriptions.items():
            if "*" in events:
                stats["wildcard_subscribers"] += 1
            else:
                stats["filtered_connections"] += 1
                for event in events:
                    stats["subscription_counts"][event] = stats["subscription_counts"].get( event, 0 ) + 1
        
        return stats


def quick_smoke_test():
    """
    Critical smoke test for WebSocketManager - validates core WebSocket functionality.
    
    This test is essential for v000 deprecation as WebSocketManager is critical
    for real-time communication and REST service functionality.
    """
    import cosa.utils.util as du
    
    du.print_banner( "WebSocketManager Smoke Test", prepend_nl=True )
    
    try:
        # Test 1: Basic instantiation
        print( "Testing basic instantiation..." )
        try:
            # This may fail if configuration is missing, but we'll test what we can
            manager = WebSocketManager()
            print( "✓ Basic instantiation successful" )
            instantiation_success = True
        except Exception as e:
            print( f"⚠ Basic instantiation failed: {e}" )
            print( "  This may be due to missing configuration - continuing with other tests..." )
            instantiation_success = False
        
        # Test 2: Core method presence
        print( "Testing core method presence..." )
        expected_methods = [
            "set_event_loop", "connect", "disconnect", "register_session_user",
            "async_emit", "get_connection_count", "is_connected", "emit_to_user",
            "emit_to_session", "emit", "emit_to_user_sync", "is_user_connected",
            "get_user_connection_count", "emit_to_all", "set_single_session_policy",
            "get_session_info", "get_all_sessions_info", "cleanup_stale_sessions",
            "heartbeat_check", "auto_cleanup", "update_subscriptions", "get_subscription_stats"
        ]
        
        methods_found = 0
        for method_name in expected_methods:
            if hasattr( WebSocketManager, method_name ):
                methods_found += 1
            else:
                print( f"⚠ Missing method: {method_name}" )
        
        if methods_found == len( expected_methods ):
            print( f"✓ All {len( expected_methods )} core methods present" )
        else:
            print( f"⚠ Only {methods_found}/{len( expected_methods )} core methods present" )
        
        # Test 3: Configuration integration
        print( "Testing configuration integration..." )
        try:
            from cosa.config.configuration_manager import ConfigurationManager
            config_mgr = ConfigurationManager( env_var_name="LUPIN_CONFIG_MGR_CLI_ARGS" )
            print( "✓ ConfigurationManager integration working" )
        except Exception as e:
            print( f"⚠ Configuration integration issues: {e}" )
        
        # Test 4: WebSocket dependency validation
        print( "Testing WebSocket dependencies..." )
        try:
            from fastapi import WebSocket
            print( "✓ FastAPI WebSocket import successful" )
        except ImportError as e:
            print( f"✗ FastAPI WebSocket import failed: {e}" )
        
        # Test 5: Async functionality validation (if instantiation worked)
        if instantiation_success:
            print( "Testing async functionality validation..." )
            try:
                # Test basic data structures are initialized
                if hasattr( manager, 'active_connections' ) and isinstance( manager.active_connections, dict ):
                    print( "✓ Connection tracking structures initialized" )
                else:
                    print( "✗ Connection tracking structures missing or wrong type" )
                
                # Test session mapping structures
                required_attrs = [
                    'session_to_user', 'user_sessions', 'session_timestamps', 
                    'session_subscriptions', 'available_events'
                ]
                
                attrs_present = 0
                for attr in required_attrs:
                    if hasattr( manager, attr ):
                        attrs_present += 1
                    else:
                        print( f"⚠ Missing attribute: {attr}" )
                
                if attrs_present == len( required_attrs ):
                    print( f"✓ All {len( required_attrs )} data structures present" )
                else:
                    print( f"⚠ Only {attrs_present}/{len( required_attrs )} data structures present" )
                
                # Test basic functionality without WebSocket connections
                initial_count = manager.get_connection_count()
                if initial_count == 0:
                    print( "✓ Connection count tracking working (initially 0)" )
                else:
                    print( f"⚠ Initial connection count not 0: {initial_count}" )
                
            except Exception as e:
                print( f"⚠ Async functionality validation issues: {e}" )
        
        # Test 6: Thread safety features
        print( "Testing thread safety features..." )
        try:
            import asyncio
            
            # Test that asyncio is properly imported and used
            if hasattr( WebSocketManager, 'set_event_loop' ):
                print( "✓ Event loop management available" )
            else:
                print( "✗ Event loop management missing" )
            
            # Test thread-safe methods exist
            thread_safe_methods = [ "emit", "emit_to_user_sync" ]
            ts_methods_found = 0
            for method in thread_safe_methods:
                if hasattr( WebSocketManager, method ):
                    ts_methods_found += 1
            
            if ts_methods_found == len( thread_safe_methods ):
                print( f"✓ All {len( thread_safe_methods )} thread-safe methods present" )
            else:
                print( f"⚠ Only {ts_methods_found}/{len( thread_safe_methods )} thread-safe methods present" )
                
        except ImportError as e:
            print( f"✗ asyncio import failed: {e}" )
        
        # Test 7: Critical v000 dependency scanning
        print( "\n🔍 Scanning for v000 dependencies..." )
        
        # Scan the file for v000 patterns
        import inspect
        source_file = inspect.getfile( WebSocketManager )
        
        v000_found = False
        v000_patterns = []
        
        with open( source_file, 'r' ) as f:
            content = f.read()
            
            # Split content and exclude smoke test function
            lines = content.split( '\n' )
            in_smoke_test = False
            
            for i, line in enumerate( lines ):
                stripped_line = line.strip()
                
                # Track if we're in the smoke test function
                if "def quick_smoke_test" in line:
                    in_smoke_test = True
                    continue
                elif in_smoke_test and line.startswith( "def " ):
                    in_smoke_test = False
                elif in_smoke_test:
                    continue
                
                # Skip comments and docstrings
                if ( stripped_line.startswith( '#' ) or 
                     stripped_line.startswith( '"""' ) or
                     stripped_line.startswith( "'" ) ):
                    continue
                
                # Look for actual v000 code references
                if "v000" in stripped_line and any( pattern in stripped_line for pattern in [
                    "import", "from", "cosa.agents.v000", ".v000."
                ] ):
                    v000_found = True
                    v000_patterns.append( f"Line {i+1}: {stripped_line}" )
        
        if v000_found:
            print( "🚨 CRITICAL: v000 dependencies detected!" )
            print( "   Found v000 references:" )
            for pattern in v000_patterns[ :3 ]:  # Show first 3
                print( f"     • {pattern}" )
            if len( v000_patterns ) > 3:
                print( f"     ... and {len( v000_patterns ) - 3} more v000 references" )
            print( "   ⚠️  These dependencies MUST be resolved before v000 deprecation!" )
        else:
            print( "✅ EXCELLENT: No v000 dependencies found!" )
        
        # Test 8: Code quality validation
        print( "\nTesting code quality issues..." )
        
        # Check for duplicate method definitions (common issue in this file)
        method_names = []
        duplicate_methods = []
        
        for line_num, line in enumerate( lines ):
            if line.strip().startswith( "def " ) and not in_smoke_test:
                method_match = line.strip().split( '(' )[ 0 ].replace( "def ", "" ).strip()
                if method_match in method_names:
                    duplicate_methods.append( f"{method_match} (around line {line_num+1})" )
                else:
                    method_names.append( method_match )
        
        if duplicate_methods:
            print( f"⚠ Found {len( duplicate_methods )} duplicate method definitions:" )
            for dup in duplicate_methods[ :3 ]:  # Show first 3
                print( f"     • {dup}" )
        else:
            print( "✓ No duplicate method definitions found" )
        
    except Exception as e:
        print( f"✗ Error during WebSocketManager testing: {e}" )
        import traceback
        traceback.print_exc()
    
    # Summary
    print( "\n" + "="*60 )
    if v000_found:
        print( "🚨 CRITICAL ISSUE: WebSocketManager has v000 dependencies!" )
        print( "   Status: NOT READY for v000 deprecation" )
        print( "   Priority: IMMEDIATE ACTION REQUIRED" )
        print( "   Risk Level: HIGH - WebSocket functionality will break" )
    else:
        print( "✅ WebSocketManager smoke test completed successfully!" )
        print( "   Status: Core WebSocket functionality ready for v000 deprecation" )
        print( "   Risk Level: LOW" )
    
    print( "✓ WebSocketManager smoke test completed" )


if __name__ == "__main__":
    quick_smoke_test()