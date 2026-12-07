"""
Two in-memory DM servers for the relay tests, each running the real DM route code.

`FakeServer.call` has the signature of `vm_dm_relay.call_api`. Sends go through `execute_dm_send` with the
real recipient resolver. Reads go through `execute_dm_get` and `execute_dm_list`. So the rows the relay
sees are built by the code that builds them on a live server.
"""
import uuid
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

from cosa.rest.routers import commons, dm

USER = "00000000-0000-0000-0000-000000000001"
TAG  = "dmrelay0"


class FakeServer:
    """One host: its seats, its stored DMs and the routes the relay calls."""

    def __init__( self, label, remote, seats ):
        self.label    = label
        self.settings = { "own_label": label, "remote_labels": { remote }, "relay_tag": TAG }
        self.seats    = dict( seats )          # persona -> full session id
        self.rows     = [ ]
        self.posts    = [ ]                    # ( path, payload ) of every POST received
        self.version  = 1
        self.fail     = { }                    # path -> ( status, body ) answered instead
        self.clock    = datetime( 2026, 12, 7, 15, 0, 0, tzinfo=timezone.utc )

    def _raw( self ):
        return [ ( name, sid, { "name": name } ) for name, sid in self.seats.items() ]

    def _sessions( self ):
        return commons.filter_and_project_sessions( self._raw(), USER, 600.0, 0.0, bridge_loader=lambda path: { },
                                                    mtime_fn=lambda path: 0.0 )[ 0 ]

    def _resolve( self, recipient_session_id, recipient_persona, authenticated_user_id, allow_guess ):
        return commons._resolve_dm_recipient(
            recipient_session_id             = recipient_session_id,
            recipient_persona                = recipient_persona,
            authenticated_user_id            = authenticated_user_id,
            allow_guess                      = allow_guess,
            raw_sessions_fn                  = self._raw,
            bridge_loader                    = lambda path: { },
            active_session_threshold_seconds = 600.0,
            now_epoch_fn                     = lambda: 0.0,
            mtime_fn                         = lambda path: 0.0,
        )

    def _persist( self, sender_id, recipient_user_id, message, direction, sender_persona, sender_icon,
                  reply_to, thread_id, job_id, payload=None ):
        self.clock += timedelta( seconds=1 )
        row = SimpleNamespace( id=uuid.uuid4(), sender_id=sender_id, recipient_id=recipient_user_id, message=message,
                               direction=direction, sender_persona=sender_persona, sender_icon=sender_icon,
                               reply_to=reply_to, thread_id=thread_id, job_id=job_id, payload=payload,
                               state="created", created_at=self.clock )
        self.rows.append( row )
        return str( row.id )

    def _inbox( self, recipient_id, since, limit, recipient_session, order, after_id ):
        rows = [ r for r in self.rows if recipient_session is None or r.job_id == recipient_session ]
        rows.sort( key=lambda r: ( r.created_at, str( r.id ) ) )
        if since is not None:
            edge = ( since, str( after_id ) if after_id else "~" )
            rows = [ r for r in rows if ( r.created_at, str( r.id ) ) > edge ]
        return rows[ :limit ]

    def send( self, payload, path="/api/dm/send" ):
        model = dm.DmRespondRequest if path.endswith( "respond" ) else dm.DmSendRequest
        return dm.execute_dm_send(
            authenticated_user_id = USER,
            body                  = model( **payload ),
            notification_queue    = SimpleNamespace( push_notification=lambda **kwargs: None ),
            resolve_recipient_fn  = dm.make_dm_recipient_resolver( resolve_fn=self._resolve, settings=self.settings ),
            build_sender_id       = lambda session, project=None: f"claude.code@{project or 'lupin'}.deepily.ai#{session}",
            persist_fn            = self._persist,
            defer_grade_fn        = lambda job: True,
            relay_tag             = TAG,
        )

    def seat_send( self, persona, to, text, reply_to=None, thread_id=None ):
        """A seat on this host sends a DM, as dm_send would; returns the send receipt."""
        payload = { "sender_session_id": self.seats[ persona ], "sender_persona": persona, "sender_project": "lupin",
                    "recipient_persona": to, "body": text, "reply_to": reply_to, "thread_id": thread_id }
        return self.send( payload )

    def inbox_of( self, persona ):
        """The DM rows addressed to one seat, in wire form, oldest first."""
        return [ dm._serialize_dm( r ) for r in self.rows if r.job_id == self.seats[ persona ][ :8 ] ]

    def call( self, method, path, params=None, payload=None ):
        if method == "POST": self.posts.append( ( path, payload ) )
        if path in self.fail: return self.fail[ path ]
        if path == "/api/dm/relay-capability": return 200, { "host_label": self.label, "rule_version": self.version }
        if path == "/api/commons/active-sessions": return 200, { "sessions": self._sessions() }
        if path == "/api/dm/get":
            result = dm.execute_dm_get( message_id=params[ "message_id" ], authenticated_user_id=USER,
                                        fetch_fn=lambda mid: next( ( r for r in self.rows if r.id == mid ), None ) )
        elif path == "/api/dm/list":
            result = dm.execute_dm_list( thread_id=None, since=params.get( "since" ), limit=params[ "limit" ],
                                         authenticated_user_id=USER, thread_fn=None, inbox_fn=self._inbox,
                                         session_id=params.get( "session_id" ), scope=params.get( "scope", "session" ),
                                         order=params[ "order" ], after_id=params.get( "after_id" ) )
        else:
            result = self.send( payload, path )
        status = result.pop( "http_status" )
        return status, result
