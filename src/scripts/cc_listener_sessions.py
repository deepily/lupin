#!/usr/bin/env python3
"""
Print the server's WebSocket sessions for check-cc-listener-status.sh.

The session list shows a plain account only its own sessions, and each project's listeners sign in
with that project's service account. So this signs in with every account in the credentials file and
prints the sessions of all of them. It prints section names, never an address or a password.

Usage: cc_listener_sessions.py <credentials file>
"""

import configparser
import sys

import requests

SERVER_URL      = "http://localhost:7999"
TIMEOUT_SECONDS = 5


def read_logins( credentials_file ):
    """
    Read the accounts the credentials file can sign in with.

    Requires:
        - credentials_file is the path of an INI file, which may be missing

    Ensures:
        - returns { section name: { "email", "password" } } for the sections that have both
        - an account that several sections name is returned once, under the first of them

    Raises:
        - SystemExit for a malformed file. It names the line numbers only, as a line can hold a password
    """
    config = configparser.ConfigParser( interpolation=None )
    try:
        config.read( credentials_file )
    except configparser.Error as problem:
        # Only a plain ParsingError lists several lines; the others carry one number
        numbers = [ number for number, _ in problem.errors ] if type( problem ) is configparser.ParsingError else [ problem.lineno ]
        raise SystemExit( f"The credentials file is malformed at line {', '.join( map( str, numbers ) )}." ) from None

    logins = { }
    for name in config.sections():
        login = { key: config[ name ].get( key ) for key in ( "email", "password" ) }
        if all( login.values() ) and login not in logins.values(): logins[ name ] = login
    return logins


def print_sessions( logins, http=requests, server_url=SERVER_URL ):
    """
    Print every session the given accounts may see, each once.

    Requires:
        - logins is what read_logins returns
        - http has requests' get and post

    Ensures:
        - signs in once with each account, so a stale password costs one failed attempt
        - an account that cannot sign in or read the list is named by its section, and the others still print
        - returns the sessions by id
    """
    sessions = { }
    for name, login in logins.items():
        try:
            reply = http.post( f"{server_url}/auth/login", json=login, timeout=TIMEOUT_SECONDS )
            reply.raise_for_status()
            token = reply.json()[ "tokens" ][ "access_token" ]
            reply = http.get( f"{server_url}/api/websocket-sessions", headers={ "Authorization": f"Bearer {token}" }, timeout=TIMEOUT_SECONDS )
            reply.raise_for_status()
            sessions.update( { session[ "session_id" ]: session for session in reply.json()[ "sessions" ] } )
        except Exception as problem:
            # The type alone: an error's text can quote the request
            print( f"  [{name}] could not read its sessions ({type( problem ).__name__}) — is the server running?" )

    for session_id, session in sorted( sessions.items() ):
        tag = " << LISTENER" if session_id.startswith( "cc-listener-" ) else ""
        print( f"  {session_id:28s}  connected={session[ 'connected' ]}{tag}" )
    users = { session[ "user_id" ] for session in sessions.values() }
    print( f"\n  Total: {len( sessions )} sessions, {len( users )} unique users, as seen by: {', '.join( logins )}" )
    return sessions


if __name__ == "__main__":  # pragma: no cover - the two calls below are each tested
    print_sessions( read_logins( sys.argv[ 1 ] ) )
