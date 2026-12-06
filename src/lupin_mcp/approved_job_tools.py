"""
The seat side of the approved-job door: propose a job of a document, then read its card.

The server owns every decision. It checks the file and the options, writes the yes/no card to the recipient
and starts the job on a yes. This module only turns a host path into the form the server accepts, names the
session's own recipient, and calls the doors once. It never waits on the card and never starts anything.
"""
import os
from urllib.parse import quote

from lupin_cli.notifications.notification_models import resolve_target_user
from lupin_mcp.memento_repo_root import _default_run, _git_answer, repo_root_owning
from lupin_mcp.task_store_tools import task_store_request

ASK_PATH        = "/api/approved-jobs/ask"
CARD_PATH       = "/api/approved-jobs/card/{card_id}"
WORKTREE_ADVICE = "write it to the main checkout's io/tmp"


def _refusal( reason, detail, **extra ):
    """
    Build the error dict every refusal in this module returns.

    Requires:
        - reason is a short machine word; detail is a sentence for the seat

    Ensures:
        - returns { status: "error", reason, detail } plus any extra keys
    """
    return { "status": "error", "reason": reason, "detail": detail, **extra }


def _code_of( refused ):
    """
    Read the machine-readable code from a refusal the server sent.

    Ensures:
        - returns detail.code when the refusal body is { detail: { code, message } }
        - returns None for any other shape, so a caller never parses prose
    """
    detail = refused.get( "detail" )
    return detail.get( "code" ) if isinstance( detail, dict ) else None


def translate_host_path( host_path, run_fn=_default_run ):
    """
    Turn a seat's absolute host path into the "scope/relative" form the server accepts.

    Requires:
        - host_path is the string the seat supplied
        - run_fn( argv, cwd ) returns git's stdout, or None when git cannot answer

    Ensures:
        - returns { status: "ok", path: "<scope>/<relative>" } for a file inside a main checkout
        - the scope is the main checkout's directory name; the server's table decides whether it is registered
        - refuses a relative path, a missing file, a file under no git repository, and a file inside a linked worktree
        - a worktree file is refused because the server mounts only the main checkout, so its relative path would name a different file
        - never raises
    """
    if not isinstance( host_path, str ) or not os.path.isabs( host_path ):
        return _refusal( "path_not_absolute", f"The path must be absolute, got {host_path!r}." )
    real = os.path.realpath( host_path )
    if not os.path.isfile( real ):
        return _refusal( "file_not_found", f"No file exists at {real}." )

    folder   = os.path.dirname( real )
    toplevel = _git_answer( folder, "--show-toplevel", run_fn )
    main     = repo_root_owning( folder, run_fn=run_fn, warn_fn=lambda message: None )
    if toplevel is None or main is None:
        return _refusal( "outside_any_repo", f"{real} is not inside a git repository, so no registered project owns it." )
    if toplevel != main:
        return _refusal( "inside_a_worktree", f"{real} is inside a linked worktree, which the server cannot see; {WORKTREE_ADVICE}." )

    return { "status": "ok", "path": f"{main.name}/{os.path.relpath( real, str( main ) )}" }


def request_job_impl(
    api_base_url,
    api_key,
    actor,
    kind,
    host_path,
    options      = None,
    request_fn   = task_store_request,
    run_fn       = _default_run,
    recipient_fn = resolve_target_user,
):
    """
    Propose one job of one file to the session's own recipient, and return the card at once.

    Requires:
        - actor is the bridge-stamped identity, set by the caller and never a tool parameter
        - kind names a job kind in the server's registry; host_path is an absolute path to a file in a main checkout
        - options is None or a dict of the kind's choices; the server checks it against the registry
        - recipient_fn() returns the address this session's notifications go to, or raises ValueError when none is set

    Ensures:
        - returns { status: "asked", card_id, expires_at } from one POST to the ask door
        - the body carries kind, the translated path, the recipient and the actor, and options only when given
        - a refused path returns the path refusal, and no request is made
        - an unset recipient returns reason no_recipient, and no request is made
        - a refused ask returns the server's answer with stage "ask" and reason = its detail.code when it sent one
        - a 409 waiting_card names the waiting card_id beside the code, so the session can read that card instead
        - an answer without a card_id and an expires_at is refused as ask_answer_malformed
        - never polls, never sleeps, never starts the job, and never raises
    """
    translated = translate_host_path( host_path, run_fn )
    if translated[ "status" ] != "ok": return translated
    try:
        recipient = recipient_fn()
    except ValueError as error:
        return _refusal( "no_recipient", f"This session has no notification recipient, so no card can be sent: {error}" )

    body = { "kind": kind, "path": translated[ "path" ], "recipient": recipient, "actor": actor }
    if options: body[ "options" ] = options
    asked = request_fn( "POST", ASK_PATH, api_base_url, api_key, json_body=body )
    if asked.get( "status" ) == "error":
        refused = { **asked, "stage": "ask" }
        code    = _code_of( asked )
        if code is not None: refused[ "reason" ] = code
        waiting = asked[ "detail" ].get( "card_id" ) if isinstance( asked.get( "detail" ), dict ) else None
        if waiting: refused[ "card_id" ] = waiting
        return refused

    card_id, expires_at = asked.get( "card_id" ), asked.get( "expires_at" )
    if not card_id or not expires_at:
        return _refusal( "ask_answer_malformed", "The server answered without a card_id and an expires_at.", stage="ask", answer=asked )
    return { "status": "asked", "card_id": card_id, "expires_at": expires_at }


def job_request_status_impl( api_base_url, api_key, card_id, request_fn=task_store_request ):
    """
    Read where one approved-job card stands, with one GET returned as the server sent it.

    Requires:
        - card_id is the id request_job returned

    Ensures:
        - returns the card door's body unchanged: state is waiting, started, declined, expired or refused, with code
        - the state words are decided on the server, so nothing here reads or reshapes them
        - the id is sent as one path segment, so it cannot name another route
        - a refusal comes back as the transport shaped it, a 404 no_card included
    """
    return request_fn( "GET", CARD_PATH.format( card_id=quote( str( card_id ), safe="" ) ), api_base_url, api_key )
