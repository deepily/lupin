"""
Two logins print no secret.

They are the Hugging Face login in the PEFT trainer and the WebSocket notification script.

The trainer printed the whole Hugging Face token. The script printed the first 50 characters of an access
token. When a login answer had no access token, it printed the whole answer, refresh token included.
"""

import pytest

import cosa.training.peft_trainer as peft_trainer
import scripts.test_websocket_notification as ws_script

SENTINEL_HF = "".join( [ "hf_", "sentinel", "Q7xZ" ] )
SENTINEL_JWT = "".join( [ "eyJ", "sentinel", "-access-", "K2wP" ] )
SENTINEL_REFRESH = "".join( [ "sentinel", "-refresh-", "M4vB" ] )


def test_the_hugging_face_login_prints_no_token( monkeypatch, capsys ):
    sent = []
    monkeypatch.setattr( peft_trainer.du, "get_api_key", lambda name, project_root=None: SENTINEL_HF )
    monkeypatch.setattr( peft_trainer, "login", lambda token: sent.append( token ) )
    peft_trainer.PeftTrainer.login_to_hf( None )
    out = capsys.readouterr().out
    assert sent == [ SENTINEL_HF ]                         # the token still reached the login call
    assert "Logging in to Hugging Face" in out and "Done!" in out
    assert SENTINEL_HF not in out and "sentinel" not in out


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
    assert "sentinel" not in out and "eyJ" not in out


def test_a_login_answer_without_an_access_token_names_its_keys_not_its_values( monkeypatch, capsys ):
    body = { "tokens": { "refresh_token": SENTINEL_REFRESH } }
    monkeypatch.setattr( ws_script.requests, "post", lambda *a, **k: _Answer( body ) )
    with pytest.raises( Exception ) as raised:
        ws_script.login_user( "tester@example.com", "".join( [ "fake", "-pass" ] ), "http://unused" )
    out = capsys.readouterr().out
    assert "keys: ['tokens']" in str( raised.value )
    assert "sentinel" not in str( raised.value ) and "sentinel" not in out
