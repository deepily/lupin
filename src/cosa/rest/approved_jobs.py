"""
The approved-job door's registry and card helpers.

A session proposes a job of a document, and the card's recipient answers it. Only a yes on the
recipient's own login, or a timed-out yes to a person's account, may start it. The registry names
each job kind's v2 command, the options it allows with their validators, and its card wording.
Podcast is the only kind.

These helpers sit beside the older podcast-proxy ones in `cosa.rest.podcast_proxy`, which keep
serving the session-started podcast door until it is removed. The card kind `approved_job` keeps
the two families of cards apart. Rulings and identity model: `src/docs/wiki/capabilities/approved-job-door.md`.
"""

from dataclasses import dataclass
from typing import Callable, Mapping

from cosa.agents.podcast_generator.script_types import DEFAULT_TYPE, REVIEW_ONE_SHOT, get_profile
from cosa.agents.prediction_engine.history_derive import attribution_tier
from cosa.rest import podcast_proxy as proxy
from cosa.rest.auth_middleware import has_role
from cosa.rest.v2.registry import resolve_agentic

APPROVED_CARD_KIND    = "approved_job"
APPROVED_PAYLOAD_KEYS = frozenset( { "kind", "job_kind", "command", "scope_path", "server_path", "name", "size", "sha256", "asked_by", "asked_by_session" } )
SERVICE_ACCOUNT_ROLE  = "service_account"
LOGIN_METHOD          = "jwt"
API_KEY_METHOD_NAME   = "api_key"
TIMEOUT_CLAUSE        = f", or as you after {proxy.ASK_TIMEOUT_SECONDS} seconds of silence"


@dataclass( frozen=True )
class JobKind:
    """
    One registered job kind: its v2 command, its allowed options and its card wording.

    Requires:
        - command is a registered agentic command whose contract binds exactly one file argument
        - options maps each allowed option name to a validator that returns the stored value or raises ValueError
        - describe( options ) returns ( noun, notes ): the words naming the job on the card, and extra abstract lines

    Ensures:
        - frozen: an entry is table data
    """

    name     : str
    command  : str
    options  : Mapping[ str, Callable ]
    title    : str
    describe : Callable

    def bound_argument( self ):
        """
        The name of the argument this kind's command binds the document to.

        Ensures:
            - returns the one key of the command's `arg_spec.file_args`, read from the v2 registry, never restated here

        Raises:
            - ValueError when the command is not a registered agentic command, or binds no file argument or more than one
        """
        spec = resolve_agentic( self.command )
        if spec is None or spec.arg_spec is None:
            raise ValueError( f"{self.command!r} is not a registered agentic command with an argument contract" )
        names = list( spec.arg_spec.file_args )
        if len( names ) != 1:
            raise ValueError( f"{self.command!r} binds {len( names )} file arguments; the approved-job door needs exactly one" )
        return names[ 0 ]


def _known_script_type( value ):
    """Return value when it names a script type; raise ValueError otherwise."""
    get_profile( value )
    return value


def _describe_podcast( options ):
    """
    The podcast card's words for the chosen options.

    Requires:
        - options is a dict the podcast validators accepted

    Ensures:
        - returns ( noun, notes ): noun names a status report or explainer podcast as such, else "a podcast"
        - notes holds one line saying whether a Script Review card follows, from the chosen or the type's own review mode
    """
    script_type = options.get( "script_type" )
    noun        = { "status_report": "a status report podcast", "explainer": "an explainer podcast" }.get( script_type, "a podcast" )
    one_shot    = ( options.get( "review" ) or get_profile( script_type ).review_default ) == REVIEW_ONE_SHOT
    flow        = ( "the script is written and goes straight to audio; no Script Review card follows, and audio is bought now" if one_shot
                    else "the script is written first and a Script Review card follows; audio is bought after that" )
    return noun, [ flow ]


REGISTRY = {
    "podcast" : JobKind(
        name     = "podcast",
        command  = proxy.COMMAND,
        options  = {
            "script_type" : _known_script_type,
            "languages"   : proxy.normalize_languages,
            "review"      : proxy.validate_review,
            "length"      : proxy.validate_length,
        },
        title    = "Make a podcast",
        describe = _describe_podcast,
    ),
}


def job_kind( name ):
    """
    The registry entry for a job kind.

    Requires:
        - name is any value the caller sent

    Ensures:
        - returns the JobKind registered under name

    Raises:
        - StartRefusal 400 unknown_kind when name is not a registered kind
    """
    if not isinstance( name, str ) or name not in REGISTRY:
        raise proxy.StartRefusal( 400, "unknown_kind", f"{name!r} is not a job kind this door knows; known kinds: {', '.join( sorted( REGISTRY ) )}." )
    return REGISTRY[ name ]


def validated_options( name, options ):
    """
    Check a session's options against its job kind and return what the card stores.

    Requires:
        - name is the job kind the session sent; options is a dict, or None for none

    Ensures:
        - returns { option: validated value } for every option given with a value that is not None
        - an option given as None is left out, so the job takes its own default

    Raises:
        - StartRefusal 400 unknown_kind for a kind not in the registry
        - StartRefusal 400 unknown_option for a name the kind does not allow, naming the allowed ones
        - StartRefusal 400 bad_option for a value its validator refuses, naming the option
    """
    kind    = job_kind( name )
    checked = { }
    for option, value in ( options or { } ).items():
        if option not in kind.options:
            raise proxy.StartRefusal( 400, "unknown_option", f"{option!r} is not an option of a {name} job; allowed: {', '.join( sorted( kind.options ) )}." )
        if value is None: continue
        try:
            checked[ option ] = kind.options[ option ]( value )
        except ( ValueError, TypeError ) as refusal:
            raise proxy.StartRefusal( 400, "bad_option", f"The {option} option was refused: {refusal}" )
    return { option: value for option, value in checked.items() if value is not None }


def approved_card_payload( facts, asker, session_id, kind, options ):
    """
    The payload an approved-job card carries, written by the server.

    Requires:
        - facts is the dict check_source returned; asker is the label asker_label made
        - session_id is the asking seat's binding id; kind is a JobKind; options is what validated_options returned

    Ensures:
        - returns { kind: "approved_job", job_kind, command, scope_path, server_path, name, size, sha256, asked_by, asked_by_session },
          plus each option under its own name
        - every value comes from the server: the file's measured facts, the registry's command and the label
    """
    payload = {
        "kind"             : APPROVED_CARD_KIND,
        "job_kind"         : kind.name,
        "command"          : kind.command,
        "scope_path"       : f"{facts[ 'scope' ]}/{facts[ 'rel' ]}",
        "server_path"      : facts[ "server_path" ],
        "name"             : facts[ "name" ],
        "size"             : facts[ "size" ],
        "sha256"           : facts[ "sha256" ],
        "asked_by"         : asker,
        "asked_by_session" : session_id,
    }
    payload.update( options )
    return payload


def approved_payload_shape_ok( payload ):
    """
    Whether a stored payload is one this door wrote.

    Requires:
        - payload is any value

    Ensures:
        - True only for a dict whose kind is "approved_job", whose job_kind names a registry kind,
          which holds every key of APPROVED_PAYLOAD_KEYS, and whose other keys are all options of that kind
    """
    if not isinstance( payload, dict ) or payload.get( "kind" ) != APPROVED_CARD_KIND: return False
    kind = REGISTRY.get( payload.get( "job_kind" ) )
    if kind is None: return False
    keys = set( payload )
    return APPROVED_PAYLOAD_KEYS <= keys <= ( APPROVED_PAYLOAD_KEYS | set( kind.options ) )


def approved_card_text( payload, recipient ):
    """
    The question and the card abstract the recipient reads, built from the stored payload.

    Requires:
        - payload passed approved_payload_shape_ok; recipient is the card's recipient as a user dict carrying "roles"

    Ensures:
        - returns a (question, abstract) pair; the question names the job, the file, its size and who asked, and holds no path or hash
        - the abstract says the job starts as the reader when they say yes
        - for a person's account it adds that 60 seconds of silence starts it as them too, and ends with that rule
        - for a service account both are left out, because a timeout starts nothing for it
    """
    kind          = REGISTRY[ payload[ "job_kind" ] ]
    options       = { name: payload[ name ] for name in kind.options if name in payload }
    noun, notes   = kind.describe( options )
    size          = proxy.human_size( payload[ "size" ] )
    person        = not has_role( recipient, SERVICE_ACCOUNT_ROLE )
    question      = f"{payload[ 'asked_by' ]} asks for {noun} of {payload[ 'name' ]}, {size}. Start it?"
    chosen        = ""
    for name, value in options.items():
        if name == "script_type" and value == DEFAULT_TYPE: continue
        chosen += f"- {name}: {', '.join( value ) if isinstance( value, list ) else value}\n"
    starts        = f"- asked by {payload[ 'asked_by' ]}; starts as you when you say yes{TIMEOUT_CLAUSE if person else ''}\n"
    abstract      = (
        f"**{kind.title}**\n\n"
        f"- file: `{payload[ 'scope_path' ]}`\n"
        f"- size: {size}, SHA-256 `{payload[ 'sha256' ][ :12 ]}`\n"
        f"{chosen}"
        f"{starts}"
        + "".join( f"- {note}\n" for note in notes )
    )
    if person: abstract += "\nIf you do not answer within a minute, the job starts as you: silence is a yes here."
    return question, abstract


def _login_yes_from_recipient( answered_by, recipient_id ):
    """
    Whether a stored answer was posted on the card recipient's own login.

    Requires:
        - answered_by is the server-stamped who-answered dict, or any other value; recipient_id is the card's recipient

    Ensures:
        - True only when the method is "jwt" and attribution_tier names the answering user the recipient
        - the source is not read, so a voice yes on the login counts the same as a click
    """
    if not isinstance( answered_by, dict ) or answered_by.get( "method" ) != LOGIN_METHOD: return False
    return attribution_tier( { "recipient_id": str( recipient_id ), "response_value": { "answered_by": answered_by } } ) == "recipient"


def approved_card_state( card, now ):
    """
    Where an approved-job card stands, as ( state, code ).

    Requires:
        - card is a Notification this door wrote; now is aware

    Ensures:
        - ( "waiting", None ) when the card's own default of yes stands: the server starts the job, not the asker
        - ( "waiting", None ) for an open question that has not expired
        - ( "expired", None ) for a card closed with no answer and no default of yes, such as one dismissed with the ✕,
          whether or not the sweep has stamped it
        - ( "expired", None ) for a timed-out default that is not yes
        - ( "declined", None ) for a no or a neither, a typed comment allowed
        - ( "refused", "api_key_yes" ) for a yes posted with an API key, which can never start a job
        - ( "refused", "not_recipient" ) for a yes not stamped as the recipient's own login
        - ( "waiting", None ) for a yes on the recipient's own login, until a job is recorded
        - never calls the operator-persona check: the recipient's own login is the test
    """
    if proxy.default_yes_due( card, now ): return "waiting", None
    answer = card.response_value if isinstance( card.response_value, dict ) else { }
    if card.responded_at is None or card.state != "responded":
        if card.state == "expired" or ( card.expires_at is not None and card.expires_at <= now ): return "expired", None
        return "waiting", None
    if answer.get( "source" ) == "timeout_default": return "expired", None
    if proxy.answer_word( answer.get( "value" ) ) != "yes": return "declined", None
    answered_by = answer.get( "answered_by" )
    if isinstance( answered_by, dict ) and answered_by.get( "method" ) == API_KEY_METHOD_NAME: return "refused", "api_key_yes"
    if not _login_yes_from_recipient( answered_by, card.recipient_id ): return "refused", "not_recipient"
    return "waiting", None
