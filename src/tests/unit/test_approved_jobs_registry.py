"""
The approved-job registry and its card helpers: options, payload, wording and state words.

Pure functions over plain values and Notification rows built in memory. Nothing reaches a database.
"""

import uuid
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

from cosa.agents.runtime_argument_expeditor.agent_registry import JOB_ARG_CONTRACTS
from cosa.rest import approved_jobs as aj
from cosa.rest import podcast_proxy as pp
from cosa.rest import task_promotion_gate as promotion_gate
from cosa.rest.postgres_models import Notification
from cosa.rest.v2.registry import resolve_agentic

NOW        = datetime( 2026, 12, 2, 20, 0, tzinfo=timezone.utc )
RECIPIENT  = uuid.UUID( "cccccccc-cccc-4ccc-8ccc-cccccccccccc" )
SOMEBODY   = uuid.UUID( "dddddddd-dddd-4ddd-8ddd-dddddddddddd" )
PERSON     = { "id": str( RECIPIENT ), "email": "person@example.com", "roles": [ "user" ], "is_active": True }
SERVICE    = { "id": str( RECIPIENT ), "roles": [ "service_account" ], "is_active": True }
FACTS      = { "scope": "demo", "rel": "io/tmp/a.md", "server_path": "/srv/demo/io/tmp/a.md", "name": "a.md", "size": 2048, "sha256": "f" * 64 }


def _payload( **options ):
    return aj.approved_card_payload( FACTS, "Maya (b9537836)", "b9537836", aj.REGISTRY[ "podcast" ], options )


# ---- the registry (AC 1-1, AC 1-1b) ----

def test_the_podcast_entry_allows_exactly_its_four_options():
    assert set( aj.REGISTRY ) == { "podcast", "process_explainer", "host_run" }
    assert set( aj.REGISTRY[ "podcast" ].options ) == { "script_type", "languages", "review", "length" }
    assert aj.REGISTRY[ "podcast" ].source_argument is None


def test_the_host_run_entry_takes_no_option_and_only_a_click_starts_it():
    kind = aj.REGISTRY[ "host_run" ]
    assert ( kind.options, kind.bound_argument(), kind.silence_starts, kind.card_default, kind.answer_seconds ) == ( { }, "order", False, "no", 600 )
    assert ( aj.REGISTRY[ "podcast" ].card_default, aj.REGISTRY[ "podcast" ].answer_seconds ) == ( "yes", 60 )


def test_the_process_explainer_entry_allows_only_the_run_it_answers():
    kind = aj.REGISTRY[ "process_explainer" ]
    assert ( set( kind.options ), kind.source_argument, kind.bound_argument() ) == ( { "answers" }, "source", "scene_file" )


def test_every_option_of_every_entry_is_known_to_its_commands_contract():
    names = [ ]
    for kind in aj.REGISTRY.values():
        contract = JOB_ARG_CONTRACTS[ kind.command ]
        known    = set( contract[ "arg_mapping" ] ) | set( contract[ "fallback_questions" ] )
        for option in kind.options:
            names.append( option )
            assert option in known, f"{kind.name}.{option} is not in {kind.command}'s arg_mapping or fallback_questions"
    assert len( names ) == 5


def test_the_bound_document_argument_comes_from_the_commands_file_args():
    kind = aj.REGISTRY[ "podcast" ]
    assert kind.bound_argument() == "research"
    assert kind.bound_argument() == list( resolve_agentic( kind.command ).arg_spec.file_args )[ 0 ]


def test_a_command_with_no_contract_cannot_name_its_bound_argument():
    kind = aj.JobKind( name="x", command="agent router go to nowhere", options={ }, title="X", describe=None )
    with pytest.raises( ValueError, match="not a registered agentic command" ):
        kind.bound_argument()


def test_a_command_binding_no_file_cannot_name_its_bound_argument( monkeypatch ):
    spec = SimpleNamespace( arg_spec=SimpleNamespace( file_args={ } ) )
    monkeypatch.setattr( aj, "resolve_agentic", lambda command: spec )
    with pytest.raises( ValueError, match="binds 0 file arguments" ):
        aj.REGISTRY[ "podcast" ].bound_argument()


@pytest.mark.parametrize( "kind", [ "presentation", "", None, 7 ] )
def test_an_unknown_kind_is_refused_by_name( kind ):
    with pytest.raises( pp.StartRefusal ) as refused:
        aj.validated_options( kind, { } )
    assert ( refused.value.status, refused.value.code ) == ( 400, "unknown_kind" )


def test_an_option_the_kind_does_not_allow_is_refused_by_name():
    with pytest.raises( pp.StartRefusal ) as refused:
        aj.validated_options( "podcast", { "voice": "deep" } )
    assert ( refused.value.status, refused.value.code ) == ( 400, "unknown_option" )
    assert "voice" in refused.value.message and "script_type" in refused.value.message


@pytest.mark.parametrize( "option,value", [ ( "script_type", "sonnet" ), ( "review", "maybe" ), ( "length", "epic" ),
                                           ( "languages", 7 ), ( "length", [ "short" ] ) ] )
def test_a_bad_option_value_is_refused_by_name( option, value ):
    with pytest.raises( pp.StartRefusal ) as refused:
        aj.validated_options( "podcast", { option: value } )
    assert ( refused.value.status, refused.value.code ) == ( 400, "bad_option" )
    assert option in refused.value.message


def test_good_options_come_back_normalized_and_empty_ones_are_left_out():
    checked = aj.validated_options( "podcast", { "script_type": "status_report", "languages": "en, es-MX", "review": None, "length": "short" } )
    assert checked == { "script_type": "status_report", "languages": [ "en", "es-MX" ], "length": "short" }
    assert aj.validated_options( "podcast", { "languages": "" } ) == { }
    assert aj.validated_options( "podcast", None ) == { }


# ---- the payload ----

def test_the_payload_carries_the_card_kind_and_the_job_kind_beside_the_file_facts():
    payload = _payload( script_type="status_report" )
    assert payload == {
        "kind": "approved_job", "job_kind": "podcast", "command": "agent router go to podcast generator",
        "scope_path": "demo/io/tmp/a.md", "server_path": "/srv/demo/io/tmp/a.md", "name": "a.md", "size": 2048,
        "sha256": "f" * 64, "asked_by": "Maya (b9537836)", "asked_by_session": "b9537836", "script_type": "status_report",
    }
    assert aj.APPROVED_CARD_KIND != "podcast_proxy_start"


def test_the_shape_check_takes_only_what_this_door_writes():
    assert aj.approved_payload_shape_ok( _payload() ) is True
    assert aj.approved_payload_shape_ok( _payload( length="long", languages=[ "en" ] ) ) is True
    assert aj.approved_payload_shape_ok( None ) is False
    assert aj.approved_payload_shape_ok( dict( _payload(), kind="podcast_proxy_start" ) ) is False
    assert aj.approved_payload_shape_ok( dict( _payload(), job_kind="presentation" ) ) is False
    assert aj.approved_payload_shape_ok( dict( _payload(), voice="deep" ) ) is False
    missing = _payload()
    del missing[ "sha256" ]
    assert aj.approved_payload_shape_ok( missing ) is False


# ---- the wording (AC 1-2e) ----

def test_a_persons_card_says_the_job_starts_as_them_on_a_yes_or_after_sixty_seconds():
    question, abstract = aj.approved_card_text( _payload(), PERSON )
    assert question == "Maya (b9537836) asks for a podcast of a.md, 2.0 KiB. Start it?"
    assert "starts as you when you say yes, or as you after 60 seconds of silence" in abstract
    assert "silence is a yes here" in abstract
    assert "will be started by" not in abstract and "/srv/" not in question


def test_a_service_accounts_card_drops_the_sixty_second_clause():
    question, abstract = aj.approved_card_text( _payload(), SERVICE )
    assert "starts as you when you say yes\n" in abstract
    assert "60 seconds" not in abstract and "silence" not in abstract


def test_the_card_names_the_options_chosen_and_the_review_flow():
    _, abstract = aj.approved_card_text( _payload( script_type="status_report", languages=[ "en", "es-MX" ], length="short" ), PERSON )
    question, _ = aj.approved_card_text( _payload( script_type="explainer" ), PERSON )
    assert "- script_type: status_report\n" in abstract and "- languages: en, es-MX\n" in abstract and "- length: short\n" in abstract
    assert "no Script Review card follows" in abstract
    assert "an explainer podcast" in question


def test_the_default_script_type_is_not_listed_and_review_ask_still_announces_no_review_card():
    # Row ae40d7a0: a job started from an approved card runs with interactive False, which
    # overrides review "ask", so the card must not promise a Script Review card that never comes.
    _, abstract = aj.approved_card_text( _payload( script_type=pp.DEFAULT_SCRIPT_TYPE, review="ask" ), PERSON )
    assert "script_type" not in abstract and "- review: ask\n" in abstract
    assert "no Script Review card follows" in abstract and "a Script Review card follows" not in abstract


# ---- the state words (AC 1-2b, the function) ----

def _card( state="delivered", responded=False, value=None, source="ui", answered_by=None, expires_in=60, default="yes" ):
    card = Notification( id=uuid.uuid4(), created_at=NOW - timedelta( seconds=10 ), state=state, recipient_id=RECIPIENT,
                         response_requested=True, response_default=default, expires_at=NOW + timedelta( seconds=expires_in ),
                         payload=_payload() )
    if responded:
        card.state, card.responded_at = "responded", NOW - timedelta( seconds=5 )
        card.response_value = { "value": value, "source": source, "answered_by": answered_by }
    return card


def _login( user_id=RECIPIENT ): return { "user_id": str( user_id ), "account_email": "person@example.com", "method": "jwt" }


def test_an_open_card_waits():
    assert aj.approved_card_state( _card(), NOW ) == ( "waiting", None )


def test_a_yes_on_the_recipients_own_login_waits_for_the_server_to_start_it():
    assert aj.approved_card_state( _card( responded=True, value="yes", answered_by=_login() ), NOW ) == ( "waiting", None )
    assert aj.approved_card_state( _card( responded=True, value="Yes [comment: go]", answered_by=_login() ), NOW ) == ( "waiting", None )


def test_a_due_default_of_yes_waits_for_the_server_to_start_it():
    assert aj.approved_card_state( _card( expires_in=-1 ), NOW, max_age=900, lookup=lambda user_id: PERSON ) == ( "waiting", None )
    assert aj.approved_card_state( _card( state="expired", expires_in=-400 ), NOW, max_age=900, lookup=lambda user_id: PERSON ) == ( "waiting", None )


@pytest.mark.parametrize( "value", [ "no", "neither", "No [comment: not now]" ] )
def test_a_no_or_a_neither_is_declined( value ):
    assert aj.approved_card_state( _card( responded=True, value=value, answered_by=_login() ), NOW ) == ( "declined", None )


def test_a_yes_posted_with_an_api_key_is_refused():
    by_key = { "user_id": str( RECIPIENT ), "account_email": None, "method": "api_key" }
    assert aj.approved_card_state( _card( responded=True, value="yes", answered_by=by_key ), NOW ) == ( "refused", "api_key_yes" )


@pytest.mark.parametrize( "answered_by", [ None, "rick", { "user_id": str( SOMEBODY ), "method": "jwt" } ] )
def test_a_yes_not_stamped_as_the_recipients_login_is_refused( answered_by ):
    assert aj.approved_card_state( _card( responded=True, value="yes", answered_by=answered_by ), NOW ) == ( "refused", "not_recipient" )


def test_a_card_with_no_answer_and_no_default_yes_expires_swept_or_not():
    swept   = _card( state="expired", expires_in=-400, default=None )
    unswept = _card( expires_in=-1, default=None )
    dismissed = _card( state="expired", expires_in=30 )
    dismissed.response_value = { "source": "dismissed", "answered_by": _login() }
    assert aj.approved_card_state( swept, NOW ) == ( "expired", None )
    assert aj.approved_card_state( unswept, NOW ) == ( "expired", None )
    assert aj.approved_card_state( dismissed, NOW ) == ( "expired", None )


def test_a_timed_out_default_that_is_not_yes_expires():
    card = _card( responded=True, value="no", source="timeout_default", default="no" )
    assert aj.approved_card_state( card, NOW ) == ( "expired", None )


def test_an_open_card_with_no_expiry_waits():
    card = _card()
    card.expires_at = None
    assert aj.approved_card_state( card, NOW ) == ( "waiting", None )


def test_the_state_never_asks_the_operator_persona_check( monkeypatch ):
    def forbidden( *_a, **_k ): raise AssertionError( "the operator persona check was called" )
    monkeypatch.setattr( promotion_gate, "answer_posted_by_the_operator", forbidden )
    assert aj.approved_card_state( _card( responded=True, value="yes", answered_by=_login() ), NOW ) == ( "waiting", None )
