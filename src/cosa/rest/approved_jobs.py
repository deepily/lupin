"""
The approved-job door's registry and card helpers.

A session proposes a job of a document, and the card's recipient answers it. Only a yes on the
recipient's own login, or a timed-out yes to a person's account, may start it. The registry names
each job kind's v2 command, the options it allows with their validators, and its card wording.
The kinds are podcast and process_explainer.

These helpers sit beside the older podcast-proxy ones in `cosa.rest.podcast_proxy`, which keep
serving the session-started podcast door until it is removed. The card kind `approved_job` keeps
the two families of cards apart. Rulings and identity model: `src/docs/wiki/capabilities/approved-job-door.md`.
"""

import os
import threading
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Callable, Mapping

from fastapi import HTTPException
from sqlalchemy import not_, or_

from cosa.agents.podcast_generator.script_types import DEFAULT_TYPE, get_profile
from cosa.agents.prediction_engine.history_derive import attribution_tier
from cosa.rest import podcast_proxy as proxy
from cosa.rest import user_service
from cosa.rest.auth_middleware import has_role
from cosa.rest.db.database import get_db
from cosa.rest.db.repositories.notification_repository import NotificationRepository
from cosa.rest.db.repositories.podcast_proxy_spent_repository import PodcastProxySpentRepository
from cosa.rest.job_persistence import get_job_by_id_hash
from cosa.rest.job_state import FOLLOW_BUSY_REFUSAL, JobState
from cosa.rest.postgres_models import Notification, PodcastProxySpentCard, User
from cosa.rest.v2.registry import resolve_agentic
import cosa.utils.util as cu

APPROVED_CARD_KIND    = "approved_job"
APPROVED_PAYLOAD_KEYS = frozenset( { "kind", "job_kind", "command", "scope_path", "server_path", "name", "size", "sha256", "asked_by", "asked_by_session" } )
SERVICE_ACCOUNT_ROLE  = "service_account"
LOGIN_METHOD          = "jwt"
API_KEY_METHOD_NAME   = "api_key"
TIMEOUT_CLAUSE        = f", or as you after {proxy.ASK_TIMEOUT_SECONDS} seconds of silence"
REFUSED_JOB_ID_PREFIX = "refused:"
# Codes the judge returns that a later pass may cure: the recipient lookup can fail for a moment.
PASSING_CODES         = frozenset( { "no_recipient" } )
# The card's code for a job the queue accepted and the follow lane then turned away.
FOLLOWER_BUSY_CODE    = "follower_busy"


@dataclass( frozen=True )
class JobKind:
    """
    One registered job kind: its v2 command, its allowed options and its card wording.

    Requires:
        - command is a registered agentic command whose contract binds exactly one file argument
        - options maps each allowed option name to a validator that returns the stored value or raises ValueError
        - describe( options ) returns ( noun, notes ): the words naming the job on the card, and extra abstract lines
        - source_argument is None, or the argument that is given the original file's `<scope>/<path>` beside its copy
        - silence_starts is False for a kind that only a person's own yes may start
        - answer_seconds is how long the card stays open

    Ensures:
        - frozen: an entry is table data
    """

    name            : str
    command         : str
    options         : Mapping[ str, Callable ]
    title           : str
    describe        : Callable
    source_argument : str | None = None
    silence_starts  : bool       = True
    answer_seconds  : int        = proxy.ASK_TIMEOUT_SECONDS

    @property
    def card_default( self ):
        """The answer a card of this kind takes when nobody answers it."""
        return proxy.RESPONSE_DEFAULT if self.silence_starts else "no"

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


# What a podcast started from an approved card does. Such a job runs with interactive False
#, so it never stops for a Script Review card, whatever review mode was asked for.
NON_INTERACTIVE_FLOW = "the script is written and goes straight to audio; no Script Review card follows, and audio is bought now"


def _describe_podcast( options ):
    """
    The podcast card's words for the chosen options.

    Requires:
        - options is a dict the podcast validators accepted

    Ensures:
        - returns ( noun, notes ): noun names a status report or explainer podcast as such, else "a podcast"
        - notes holds one line saying the script goes straight to audio with no Script Review card: a job started
          from an approved card runs with interactive False, which overrides any review mode
    """
    script_type = options.get( "script_type" )
    noun        = { "status_report": "a status report podcast", "explainer": "an explainer podcast" }.get( script_type, "a podcast" )
    return noun, [ NON_INTERACTIVE_FLOW ]


def _known_explainer_run( value ):
    """Return value when it names a process explainer run; raise ValueError otherwise."""
    from cosa.agents.process_explainer import run_folder
    run_folder.find_run_folder( value, run_folder.served_repos() )
    return value


# What a process explainer preview started from an approved card does.
EXPLAINER_FLOW = "the narration is checked and judged, then a silent preview is drawn; no speech is bought"


def _describe_explainer( options ):
    """
    The process explainer card's words for the chosen options.

    Ensures:
        - returns ( noun, notes ): noun is "a process explainer preview"; notes says what the run does and buys
        - with answers, a second note names the run whose notes this one answers
    """
    notes = [ EXPLAINER_FLOW ]
    if options.get( "answers" ): notes.append( f"it answers the notes on run {options[ 'answers' ]}" )
    return "a process explainer preview", notes


# What a run started from an approved card does.
HOST_RUN_FLOW = "the host starts one run, which spends hours of the Max plan; the queue card follows it and can cancel it"
# A run card starts only on a click, so it stays open longer than a card that silence answers.
HOST_RUN_ANSWER_SECONDS = 600


def _describe_host_run( options ):
    """
    The run card's words.

    Ensures:
        - returns ( noun, notes ): noun is "a run on the VM host"; notes says what the run spends and how to stop it
    """
    return "a run on the VM host", [ HOST_RUN_FLOW ]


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
    "process_explainer" : JobKind(
        name            = "process_explainer",
        command         = "agent router go to process explainer",
        options         = { "answers": _known_explainer_run },
        title           = "Preview a process explainer",
        describe        = _describe_explainer,
        source_argument = "source",
    ),
    "host_run" : JobKind(
        name           = "host_run",
        command        = "agent router go to host run follower",
        options        = { },
        title          = "Start a run on the VM host",
        describe       = _describe_host_run,
        silence_starts = False,
        answer_seconds = HOST_RUN_ANSWER_SECONDS,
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
        - for a kind that silence does not start, both are left out and the abstract says only a yes starts it
    """
    kind          = REGISTRY[ payload[ "job_kind" ] ]
    options       = { name: payload[ name ] for name in kind.options if name in payload }
    noun, notes   = kind.describe( options )
    size          = proxy.human_size( payload[ "size" ] )
    person        = kind.silence_starts and not has_role( recipient, SERVICE_ACCOUNT_ROLE )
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
    if not kind.silence_starts: abstract += "\nOnly your yes starts it. If you do not answer, nothing starts."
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




@dataclass( frozen=True )
class StartAs:
    """
    The account a card's job is started as, and the spent row's `started_by` that names how.

    Ensures:
        - frozen: the judge's answer is table data
    """

    user_id    : str
    email      : str
    started_by : str


def _age( then, now ):
    """Seconds from then to now; a missing time reads as older than any limit."""
    return float( "inf" ) if then is None else ( now - then ).total_seconds()


def approved_start_refusal( card, now, max_age, lookup=None ):
    """
    Judge whether an approved-job card may start its job now, and as whom.

    Requires:
        - card is the Notification row read by id, or None; now is aware; max_age is the INI age in seconds
        - lookup( user_id ) returns a user dict or None; None means `get_user_by_id`

    Ensures:
        - returns ( None, StartAs ) when the card starts, else ( StartRefusal, None ) naming the first failed condition
        - no_card, then bad_card for a payload this door did not write or a card that asked nothing
        - a due default of yes starts as the card's recipient, and only for a person's account:
          no_recipient when the lookup gives None, which fails closed; timeout_needs_person for a service account;
          recipient_inactive for an account whose is_active is not True, which also fails closed
        - otherwise not_answered for no answer or a timed-out default that is not yes, declined for a no or a neither,
          api_key_yes for a yes on an API key, and not_recipient for a yes not on the recipient's own login
        - a kind that silence does not start is carded with a default of no, so no timeout can start it
        - a yes on the recipient's own login starts as that login, a voice yes the same as a click
        - too_old last, so a more specific code always wins over the card's age
        - the card's message and abstract are never read
    """
    if card is None:
        return proxy.StartRefusal( 404, "no_card", "No card with that id exists, so the job is not started." ), None
    payload = card.payload if isinstance( card.payload, dict ) else { }
    if not approved_payload_shape_ok( payload ) or payload[ "command" ] != REGISTRY[ payload[ "job_kind" ] ].command or card.response_requested is not True:
        return proxy.StartRefusal( 403, "bad_card", "That card was not written by the approved-job door, so the job is not started." ), None
    return _answer_verdict( card, now, max_age, lookup )


def _answer_verdict( card, now, max_age, lookup ):
    """
    The judge's answer for a card known to be this door's: every check after the shape.

    Requires:
        - card is an approved-job card; now, max_age and lookup as `approved_start_refusal` takes them

    Ensures:
        - returns what `approved_start_refusal` returns for that card, from its answer, its recipient and its age
    """
    lookup       = lookup or user_service.get_user_by_id
    recipient_id = str( card.recipient_id )
    # The kind is asked as well as the stored default, so a card carrying a default of yes still needs a click.
    if REGISTRY[ card.payload[ "job_kind" ] ].silence_starts and proxy.default_yes_due( card, now ):
        recipient = lookup( recipient_id )
        if recipient is None:
            return proxy.StartRefusal( 404, "no_recipient", "The card's recipient could not be read, so the timed-out yes starts nothing yet." ), None
        if has_role( recipient, SERVICE_ACCOUNT_ROLE ):
            return proxy.StartRefusal( 403, "timeout_needs_person", "The card went to a service account, and silence starts nothing for it." ), None
        if recipient.get( "is_active" ) is not True:
            return proxy.StartRefusal( 403, "recipient_inactive", "The card's recipient is deactivated, and silence starts nothing for them." ), None
        start_as = StartAs( recipient_id, recipient[ "email" ], f"{proxy.TIMEOUT_STARTED_BY}{recipient_id}" )
    else:
        answer = card.response_value if isinstance( card.response_value, dict ) else { }
        if card.responded_at is None or card.state != "responded" or answer.get( "source" ) == "timeout_default":
            return proxy.StartRefusal( 403, "not_answered", "That card has no yes yet, so the job is not started." ), None
        if proxy.answer_word( answer.get( "value" ) ) != "yes":
            return proxy.StartRefusal( 403, "declined", "The answer on that card was not yes, so the job is not started." ), None
        answered_by = answer.get( "answered_by" )
        if isinstance( answered_by, dict ) and answered_by.get( "method" ) == API_KEY_METHOD_NAME:
            return proxy.StartRefusal( 403, "api_key_yes", "A yes posted with an API key never starts a job." ), None
        if not _login_yes_from_recipient( answered_by, card.recipient_id ) or not answered_by.get( "account_email" ):
            return proxy.StartRefusal( 403, "not_recipient", "That yes was not posted on the recipient's own login, so the job is not started." ), None
        start_as = StartAs( answered_by[ "user_id" ], answered_by[ "account_email" ], f"{proxy.ANSWER_STARTED_BY}{answered_by[ 'user_id' ]}" )
    if _age( card.created_at, now ) > max_age:
        return proxy.StartRefusal( 403, "too_old", f"That card is older than {max_age} seconds, so its yes has lapsed. Ask again." ), None
    return None, start_as


def follow_refusal_reason( job_id, job_lookup=None ):
    """
    Why the follow lane turned a queued job away, or None.

    Requires:
        - job_id is the id a spent row recorded
        - job_lookup( job_id ) returns the job's record as a dict or None, None for the job table

    Ensures:
        - returns the job's error text when the job failed with the follow lane's refusal
        - None for every other job, and when there is no record to read
    """
    job = ( job_lookup or get_job_by_id_hash )( job_id )
    if job is None or job[ "status" ] != JobState.FAILED.value: return None
    return job[ "error" ] if FOLLOW_BUSY_REFUSAL in ( job[ "error" ] or "" ) else None


def approved_card_state( card, now, spent=None, max_age=None, lookup=None, job_lookup=None ):
    """
    Where an approved-job card stands, as ( state, code ).

    Requires:
        - card is a Notification this door wrote; now is aware
        - spent is the card's spent row or None; max_age is the INI age in seconds, None to read it
        - lookup is the recipient lookup `approved_start_refusal` takes
        - job_lookup is the job record lookup `follow_refusal_reason` takes

    Ensures:
        - a spent row always wins over the card's age and over a late answer:
          ( "started", None ) for a recorded job, ( "refused", <code> ) for a recorded `refused:<code>`,
          and for no job yet ( "waiting", None ) until max_age past spent_at, then ( "refused", "start_lost" )
        - a recorded job the follow lane then turned away reads ( "refused", "follower_busy" ), not started
        - with no spent row the judge decides, after the card door's own shape check: a card it would start is ( "waiting", None ), because the server starts it
        - ( "declined", None ) for a no or a neither
        - ( "expired", None ) for no answer once the card has expired, or a timed-out default that is not yes;
          ( "waiting", None ) for an open question
        - a failed recipient lookup reads ( "waiting", None ) until max_age past the card's creation, then ( "refused", "no_recipient" ),
          so a passing fault never reports a no and then starts the job
        - every other refusal is ( "refused", <code> ): api_key_yes, not_recipient, timeout_needs_person, recipient_inactive, too_old
    """
    max_age = proxy.max_age_seconds() if max_age is None else max_age
    if spent is not None:
        if spent.job_id is None:
            return ( "waiting", None ) if _age( spent.spent_at, now ) <= max_age else ( "refused", "start_lost" )
        if spent.job_id.startswith( REFUSED_JOB_ID_PREFIX ): return "refused", spent.job_id[ len( REFUSED_JOB_ID_PREFIX ): ]
        if follow_refusal_reason( spent.job_id, job_lookup ) is not None: return "refused", FOLLOWER_BUSY_CODE
        return "started", None
    refusal, _ = _answer_verdict( card, now, max_age, lookup )
    if refusal is None: return "waiting", None
    if refusal.code == "declined": return "declined", None
    if refusal.code in PASSING_CODES:
        return ( "waiting", None ) if _age( card.created_at, now ) <= max_age else ( "refused", refusal.code )
    if refusal.code == "not_answered":
        answer  = card.response_value if isinstance( card.response_value, dict ) else { }
        expired = answer.get( "source" ) == "timeout_default" or card.state == "expired" or ( card.expires_at is not None and card.expires_at <= now )
        return ( "expired", None ) if expired else ( "waiting", None )
    return "refused", refusal.code


def copy_directory():
    """The folder of job copies: io/podcast-proxy under the server's project root."""
    return os.path.join( cu.get_project_root(), "io", "podcast-proxy" )


def queue_claimed_job( flow, facts, claim_id, copy_id, recipient_id, user_email, kind, options, directory, open_db=None, interactive=True ):
    """
    Queue the job for a claim the caller already won, and record its job id.

    Requires:
        - the spent row for claim_id is held by the caller and committed
        - facts is the dict check_source returned with keep_content=True; kind is a JobKind; options holds no None value
        - directory is the folder of copies; open_db is a session context manager, None for get_db
        - interactive is False for a job a seat starts from an approved card, True (the default) for Rick's own click

    Ensures:
        - returns ( outcome, None ) with outcome { job_id, status, name, queue_position } once the job id is recorded
        - a kind with a source_argument also passes the original's `<scope>/<rel>` under that name
        - with interactive False the submit carries `interactive: False`, so the job asks Rick nothing more;
          with interactive True the args carry no such key and the job keeps its default, which is to ask
        - with INI `podcast proxy dry run` on, nothing is copied or queued and the spent row takes a "dry-run-" job id
        - returns ( None, failure ) when the copy or the queue fails, after removing only this attempt's copy
        - never raises, never prints, and never touches the claim on failure: each caller decides release or record
    """
    open_db = open_db or get_db
    if proxy.dry_run_enabled():
        fake_job = f"dry-run-{str( claim_id )[ :8 ]}"
        with open_db() as session:
            PodcastProxySpentRepository( session ).record_job( claim_id, fake_job )
        return { "job_id": fake_job, "status": proxy.DRY_RUN_STATUS, "name": facts[ "name" ], "queue_position": None }, None
    try:
        path   = proxy.write_copy( directory, copy_id, facts[ "name" ], facts[ "content" ] )
        result = flow.submit(
            command      = kind.command,
            args         = { kind.bound_argument(): path, **options, **( { } if interactive else { "interactive": False } ),
                             **( { kind.source_argument: f"{facts[ 'scope' ]}/{facts[ 'rel' ]}" } if kind.source_argument else { } ) },
            user_id      = recipient_id,
            user_email   = user_email,
            session_id   = f"podcast-proxy-{str( copy_id )[ :8 ]}",
            websocket_id = f"podcast-proxy-{str( copy_id )[ :8 ]}",
            speak        = False,
        )
        if result.get( "status" ) != "waiting" or not result.get( "job_id" ):
            raise RuntimeError( f"the queue answered status {result.get( 'status' )!r}: {result.get( 'error' ) or result.get( 'route_reason' )}" )
    except Exception as failure:
        proxy.remove_copy( directory, copy_id )
        return None, failure
    with open_db() as session:
        PodcastProxySpentRepository( session ).record_job( claim_id, result[ "job_id" ] )
    return { "job_id": result[ "job_id" ], "status": result[ "status" ], "name": facts[ "name" ], "queue_position": result.get( "queue_position" ) }, None


def _start_outcome( card_id, started, code=None, job_id=None ):
    """The start function's answer: { card_id, started, code, job_id }."""
    return { "card_id": str( card_id ), "started": started, "code": code, "job_id": job_id }


def _record_refusal( card_id, code, cause ):
    """Keep the claim, record `refused:<code>` as its job id, and print one line naming the card."""
    with get_db() as session:
        PodcastProxySpentRepository( session ).record_job( card_id, f"{REFUSED_JOB_ID_PREFIX}{code}" )
    print( f"[approved-jobs] card {card_id} refused at start, code {code}: {cause}" )
    return _start_outcome( card_id, False, code, f"{REFUSED_JOB_ID_PREFIX}{code}" )


def start_approved_card( card_id, now=None, lookup=None, flow_getter=None ):
    """
    Start the job an approved-job card was answered for, off any request, at most once.

    Requires:
        - card_id is a notification id, as a UUID or its text; now is aware, None for the clock
        - lookup is the recipient lookup the judge takes; flow_getter() returns the AskFlow or raises HTTPException, None for get_ask_flow

    Ensures:
        - returns { card_id, started, code, job_id } and never raises for a refusal
        - a card_id that is not a UUID starts nothing and answers "no_card"
        - a card that already has a spent row starts nothing and answers code "spent" with the row's job id
        - a refusal from `approved_start_refusal` writes nothing, so a later pass may judge the card again
        - otherwise claims the card first; only the winner goes on, a loser answers "spent"
        - a final refusal keeps the claim and records `refused:<code>`: the file's DoorRefusal code on the re-read,
          hash_mismatch when its bytes changed, queue_failed when the flow is off or the queue refuses
        - the job is built as the StartAs account from a copy of the bytes the card names, with the card's options
        - the claim is never released: a release racing a slow queue call could start two jobs
    """
    try:
        card_id = uuid.UUID( str( card_id ) )
    except ValueError:
        return _start_outcome( card_id, False, "no_card" )
    now     = now or datetime.now( timezone.utc )
    max_age = proxy.max_age_seconds()
    with get_db() as session:
        card  = NotificationRepository( session ).get_by_id( card_id )
        spent = PodcastProxySpentRepository( session ).get( card_id )
        job   = spent.job_id if spent is not None else None
        refusal, start_as = approved_start_refusal( card, now, max_age, lookup ) if spent is None else ( None, None )
        stored = dict( card.payload ) if spent is None and refusal is None else { }
    if spent is not None: return _start_outcome( card_id, False, "spent", job )
    if refusal is not None: return _start_outcome( card_id, False, refusal.code )

    with get_db() as session:
        won = PodcastProxySpentRepository( session ).claim( card_id, start_as.started_by, stored[ "scope_path" ], stored[ "sha256" ] )
    if not won: return _start_outcome( card_id, False, "spent" )

    try:
        facts   = proxy.check_source( stored[ "scope_path" ], keep_content=True )
        changed = proxy.file_changed_refusal( stored, facts )
    except proxy.DoorRefusal as refused:
        return _record_refusal( card_id, refused.code, refused )
    if changed is not None: return _record_refusal( card_id, changed.code, changed.message )

    kind    = REGISTRY[ stored[ "job_kind" ] ]
    options = { name: stored[ name ] for name in kind.options if name in stored }
    try:
        from cosa.rest.routers.v2_ask import get_ask_flow
        flow = ( flow_getter or get_ask_flow )()
    except HTTPException as off:
        return _record_refusal( card_id, "queue_failed", off.detail )
    outcome, failure = queue_claimed_job( flow, facts, card_id, card_id, start_as.user_id, start_as.email, kind, options, copy_directory(),
                                          interactive=False )
    if failure is not None: return _record_refusal( card_id, "queue_failed", repr( failure ) )
    return _start_outcome( card_id, True, None, outcome[ "job_id" ] )


def _start_and_report( card_id, start ):
    """
    Run one start off the request and print its outcome.

    Ensures:
        - a start that raises prints one line naming the card, and nothing is raised
    """
    try:
        outcome = start( card_id )
        print( f"[approved-jobs] card {card_id} after its answer: started={outcome[ 'started' ]} code={outcome[ 'code' ]} job={outcome[ 'job_id' ]}" )
    except Exception as failure:
        print( f"[approved-jobs] card {card_id} start failed after its answer: {failure!r}" )


API_KEY_YES_REFUSED = "api_key_yes_refused"


def answer_door_refusal( card_kind, response_value, answered_by ):
    """
    The answer door's refusal for an approved-job card, or None to store the answer.

    A yes posted with an API key is refused and nothing is stored, so the card stays open and the recipient
    still decides. Stored, it would mark the card answered, lock out the recipient's later no, and let the
    default of yes start the job (Mr. Radio's ruling of 2 December 2026, on Rachel's review).

    Requires:
        - card_kind is the stored payload's "kind", or None
        - response_value is the posted answer, a string or a dict carrying "value"
        - answered_by is the answer door's { user_id, account_email, method } stamp, or None

    Ensures:
        - returns { "code": API_KEY_YES_REFUSED, "message": ... } only for a yes posted with an API key on an
          approved_job card, a typed comment after the word included
        - returns None for any other card kind, any answer posted on a login or with no stamp, and any no or neither on a key
    """
    if card_kind != APPROVED_CARD_KIND or not isinstance( answered_by, dict ): return None
    if answered_by.get( "method" ) != API_KEY_METHOD_NAME: return None
    word = proxy.answer_word( response_value.get( "value" ) if isinstance( response_value, dict ) else response_value )
    if word != "yes": return None
    return proxy.refusal_detail( API_KEY_YES_REFUSED, "A yes posted with an API key does not count on an approved-job card. The recipient decides on their own login." )


def start_after_answer( card_id, card_kind, start=None ):
    """
    Start an answered approved-job card's job on its own thread.

    The answer never waits on the start.

    Requires:
        - card_id names a card whose answer is already committed; card_kind is the stored payload's "kind", or None
        - start is the start function, None for start_approved_card; tests inject one

    Ensures:
        - returns { "queued": False, "reason": "not_approved_job" } and starts nothing for a card of any other kind
        - otherwise starts one daemon thread that calls start( card_id ) once, and returns { "queued": True, "reason": "queued" }
        - a start that raises is printed with the card id on that thread, never returned to the person who answered
        - every answer word is passed on: the start function judges it, so a no costs one read and starts nothing
    """
    if card_kind != APPROVED_CARD_KIND: return { "queued": False, "reason": "not_approved_job" }
    thread = threading.Thread( target=_start_and_report, args=( card_id, start or start_approved_card ), daemon=True )
    thread.start()
    return { "queued": True, "reason": "queued" }


PASS_BATCH_LIMIT = 100


def startable_cards( session, now, max_age, limit=PASS_BATCH_LIMIT ):
    """
    The approved-job cards the timed start pass judges on one tick, oldest first.

    The query narrows; the judge decides. It filters on `created_at` first, because that column is indexed
    and the payload's kind is not. The recipient's roles are read through the index on users.roles.

    Requires:
        - session is an open database session; now is aware; max_age is the INI age in seconds; limit is positive

    Ensures:
        - returns at most limit Notification rows whose payload kind is approved_job, created after now - max_age
        - leaves out a card with a spent row, whatever its job id says
        - leaves out a card whose recipient's roles hold service_account. Silence starts nothing for one,
          and a service account cannot sign in to answer yes, so the pass never re-reads such a card
        - keeps a card whose recipient's roles are NULL: the column is nullable and `user_service` reads NULL as
          ["user"], so the judge treats that account as a person, and `NOT (NULL @> ...)` alone would drop it
        - leaves out a card that is neither answered nor expired, so a card still inside its 60 seconds costs nothing
        - reads only; a declined or API-key-answered card is still returned and the judge refuses it
    """
    return (
        session.query( Notification )
        .join( User, User.id == Notification.recipient_id )
        .outerjoin( PodcastProxySpentCard, PodcastProxySpentCard.card_id == Notification.id )
        .filter(
            Notification.created_at > now - timedelta( seconds=max_age ),
            Notification.payload[ "kind" ].astext == APPROVED_CARD_KIND,
            PodcastProxySpentCard.card_id.is_( None ),
            or_( User.roles.is_( None ), not_( User.roles.contains( [ SERVICE_ACCOUNT_ROLE ] ) ) ),
            or_( Notification.state.in_( ( "responded", "expired" ) ), Notification.expires_at <= now ),
        )
        .order_by( Notification.created_at )
        .limit( limit )
        .all()
    )


def run_start_pass( now=None, lookup=None, start=None, find=None, open_db=None ):
    """
    One tick of the timed start pass: start each approved-job card whose yes stands.

    It is the second trigger. It starts a card whose default of yes fell due after a minute of silence.
    It also starts a login yes that landed just before a bounce, whose answer-door thread never ran.
    The spent-card claim makes it safe beside the answer door's trigger on the same card.

    Requires:
        - now is aware, None for the clock; lookup is the judge's recipient lookup, None for get_user_by_id
        - start( card_id, now=, lookup= ) is the start function, None for start_approved_card
        - find( session, now, max_age ) returns candidate cards, None for startable_cards; open_db is a session context manager, None for get_db

    Ensures:
        - returns { scanned, ready, started, outcomes }: the cards found, the cards the judge would start,
          how many started, and each start's outcome in order
        - a card the judge refuses is not passed to the start, so a waiting, declined, API-key or too-old card costs no write
        - a start that raises is printed with its card id and the pass goes on to the next card
        - never releases a claim and never writes for a refused card
    """
    now     = now or datetime.now( timezone.utc )
    max_age = proxy.max_age_seconds()
    start   = start or start_approved_card
    find    = find or startable_cards
    with ( open_db or get_db )() as session:
        cards = find( session, now, max_age )
        ready = [ card.id for card in cards if approved_start_refusal( card, now, max_age, lookup )[ 0 ] is None ]
        found = len( cards )
    outcomes = [ ]
    for card_id in ready:
        try:
            outcomes.append( start( card_id, now=now, lookup=lookup ) )
        except Exception as failure:
            print( f"[approved-jobs] card {card_id} start failed in the timed pass: {failure!r}" )
            outcomes.append( _start_outcome( card_id, False, "start_raised" ) )
    return { "scanned": found, "ready": len( ready ), "started": sum( 1 for outcome in outcomes if outcome[ "started" ] ), "outcomes": outcomes }
