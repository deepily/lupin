"""
The listener status script still shows every project's listeners.

The session list shows a plain account only its own sessions. The script signed in with the lupin
account alone, so the listeners of the other projects would have vanished from it. It now signs in
with each account in the credentials file.

The list comes from the assembled app; only the sign-in is replaced, so no test reaches a database.

Venue: :7999 (in-process TestClient, a private manager, no server and no database).
"""

import os
import subprocess
import sys
from pathlib import Path
from unittest.mock import MagicMock
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from cosa.rest import auth
from lupin_app import main
from scripts.cc_listener_sessions import print_sessions, read_logins
from tests.unit.test_websocket_session_claims_and_admin_routes import ALICE, BOB, world  # noqa: F401 (world is a fixture)

SCRIPT  = Path( __file__ ).resolve().parents[ 2 ] / "scripts" / "check-cc-listener-status.sh"
PEOPLE  = { "lupin@example.com": ALICE, "mobile@example.com": BOB }
# Drawn per run, so no credential-shaped text is in the file. The percent sign is one a config reader may trip on.
FIRST, SECOND = f"100%{uuid4().hex}", uuid4().hex
CONFIG  = f"""
[environments]
default = development
[lupin]
email = lupin@example.com
password = {FIRST}
[lupin-mobile]
email = mobile@example.com
password = {SECOND}
[same-account-again]
email = lupin@example.com
password = {FIRST}
[development]
api_key_file = somewhere
[no-password]
email = nobody@example.com
"""


class Http:
    """requests' two calls: the sign-in is answered here, and the list by the assembled app."""

    def __init__( self ): self.signed_in = [ ]

    def post( self, url, json, timeout ):
        self.signed_in.append( json[ "email" ] )
        reply = MagicMock()
        if json[ "email" ] not in PEOPLE: reply.raise_for_status.side_effect = RuntimeError( f"401 for {json}" )
        reply.json.return_value = { "tokens": { "access_token": json[ "email" ] } }
        return reply

    def get( self, url, headers, timeout ):
        return TestClient( main.app ).get( url.removeprefix( "http://server" ), headers=headers )


@pytest.fixture
def listeners( world, monkeypatch ):  # noqa: F811
    async def verify( token ): return PEOPLE[ token ]

    monkeypatch.setattr( auth, "verify_token", verify )
    world.manager.connect( MagicMock(), "cc-listener-aaaa1111", ALICE[ "uid" ] )
    world.manager.connect( MagicMock(), "cc-listener-bbbb2222", BOB[ "uid" ] )


@pytest.fixture
def logins( tmp_path ):
    ( tmp_path / "config" ).write_text( CONFIG )
    return read_logins( tmp_path / "config" )


def test_each_account_is_read_once_and_a_section_without_a_login_is_skipped( logins, tmp_path ):
    assert list( logins ) == [ "lupin", "lupin-mobile" ]
    assert logins[ "lupin" ] == { "email": "lupin@example.com", "password": FIRST }
    assert read_logins( tmp_path / "missing" ) == { }


def test_the_listeners_of_every_project_are_shown( listeners, logins, capsys ):
    http  = Http()
    shown = print_sessions( logins, http, "http://server" )

    assert { "cc-listener-aaaa1111", "cc-listener-bbbb2222" } <= set( shown )
    assert http.signed_in == [ "lupin@example.com", "mobile@example.com" ], "one attempt each"
    said = capsys.readouterr().out
    assert said.count( "<< LISTENER" ) == 2
    assert f"Total: {len( shown )} sessions, 2 unique users, as seen by: lupin, lupin-mobile" in said


def test_an_account_that_cannot_sign_in_is_named_by_its_section_and_the_others_still_show( listeners, logins, capsys ):
    stale = { "stale": { "email": "gone@example.com", "password": SECOND } }
    shown = print_sessions( { **stale, **logins }, Http(), "http://server" )

    assert "cc-listener-bbbb2222" in shown
    said = capsys.readouterr().out
    assert "[stale] could not read its sessions (RuntimeError)" in said
    for secret in ( "gone@example.com", FIRST, SECOND, "lupin@example.com" ): assert secret not in said


@pytest.mark.parametrize( "text, lines", [
    ( f"[lupin]\nemail = lupin@example.com\n{FIRST}\n{SECOND}\n", "3, 4" ),
    ( f"{FIRST}\n[lupin]\n", "1" ),
    ( f"[lupin]\npassword = {FIRST}\npassword = {SECOND}\n", "3" ),
    ( f"[{FIRST}]\n[{FIRST}]\n", "2" ),
], ids=[ "no equals sign", "no section", "option twice", "section twice" ] )
def test_a_malformed_line_is_named_by_its_number_only( tmp_path, text, lines ):
    ( tmp_path / "config" ).write_text( text )
    ran = subprocess.run( [ sys.executable, str( SCRIPT.with_name( "cc_listener_sessions.py" ) ), str( tmp_path / "config" ) ],
                          capture_output=True, text=True, timeout=60 )

    said = ran.stdout + ran.stderr
    assert ran.returncode == 1
    assert said.strip() == f"The credentials file is malformed at line {lines}."
    assert FIRST not in said and SECOND not in said


def test_the_shell_script_runs_the_module_with_the_credentials_file( tmp_path ):
    """With no server call: an empty credentials file leaves the module nobody to sign in as."""
    ( tmp_path / ".lupin" ).mkdir()
    ( tmp_path / ".lupin" / "config" ).write_text( "" )
    path = f"{Path( sys.executable ).parent}:{os.environ[ 'PATH' ]}"      # so the script finds requests where the tests do
    ran  = subprocess.run( [ "bash", str( SCRIPT ) ], env={ "HOME": str( tmp_path ), "PATH": path }, capture_output=True, text=True, timeout=60 )

    assert ran.returncode == 0, ran.stderr
    assert "Total: 0 sessions, 0 unique users" in ran.stdout


def test_read_logins_names_the_line_without_its_text( tmp_path ):
    ( tmp_path / "config" ).write_text( f"[lupin]\npassword = {FIRST}\npassword = {SECOND}\n" )
    with pytest.raises( SystemExit ) as stopped:
        read_logins( tmp_path / "config" )

    assert str( stopped.value ) == "The credentials file is malformed at line 3."
