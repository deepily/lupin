"""
Two logins print no secret.

They are the Hugging Face login in the PEFT trainer and the WebSocket notification script.

The trainer printed the whole Hugging Face token. The script printed the first 50 characters of an access
token. When a login answer had no access token, it printed the whole answer, refresh token included.
"""

import pytest

import cosa.training.peft_trainer as peft_trainer
import scripts.test_websocket_notification as ws_script

# Each value is built only from characters nothing else in these runs prints. So any one of its characters in the
# output is a leak, whether the whole value, a prefix or a tail was printed.
SENTINEL_HF      = "".join( [ "ʘʬʭ", "ʮʯʰ" ] )
SENTINEL_JWT     = "".join( [ "ʱʲʳ", "ʴʵʶ" ] )
SENTINEL_REFRESH = "".join( [ "ʷʸʹ", "ʺʻʼ" ] )


def _leaked( text, *values ):
    """
    Name the characters of the given values that appear in text.

    Ensures:
        - returns the sorted characters common to text and any of the values; empty means nothing leaked
    """
    return sorted( set( "".join( values ) ) & set( text ) )


def test_the_hugging_face_login_prints_no_token( monkeypatch, capsys ):
    sent = []
    monkeypatch.setattr( peft_trainer.du, "get_api_key", lambda name, project_root=None: SENTINEL_HF )
    monkeypatch.setattr( peft_trainer, "login", lambda token: sent.append( token ) )
    peft_trainer.PeftTrainer.login_to_hf( None )
    out = capsys.readouterr().out
    assert sent == [ SENTINEL_HF ]                         # the token still reached the login call
    assert "Logging in to Hugging Face" in out and "Done!" in out
    assert _leaked( out, SENTINEL_HF ) == []


class _Answer:
    """
    A login answer from the server.

    Requires:
        - body is the JSON the server answers with
    """

    def __init__( self, body ):
        self.status_code = 200
        self.text        = "ok"
        self._body       = body

    def json( self ):
        return self._body


def test_the_notification_script_login_prints_no_part_of_the_token( monkeypatch, capsys ):
    body = { "tokens": { "access_token": SENTINEL_JWT, "refresh_token": SENTINEL_REFRESH }, "user": { "id": "user-1" } }
    monkeypatch.setattr( ws_script.requests, "post", lambda *a, **k: _Answer( body ) )
    token, user_id = ws_script.login_user( "tester@example.com", "".join( [ "fake", "-pass" ] ), "http://unused" )
    out = capsys.readouterr().out
    assert ( token, user_id ) == ( SENTINEL_JWT, "user-1" )
    assert "Login successful" in out
    assert _leaked( out, SENTINEL_JWT, SENTINEL_REFRESH ) == []


def test_a_login_answer_without_an_access_token_names_its_keys_not_its_values( monkeypatch, capsys ):
    body = { "tokens": { "refresh_token": SENTINEL_REFRESH } }
    monkeypatch.setattr( ws_script.requests, "post", lambda *a, **k: _Answer( body ) )
    with pytest.raises( Exception ) as raised:
        ws_script.login_user( "tester@example.com", "".join( [ "fake", "-pass" ] ), "http://unused" )
    out = capsys.readouterr().out
    assert "keys: ['tokens']" in str( raised.value )
    assert _leaked( str( raised.value ) + out, SENTINEL_REFRESH ) == []
