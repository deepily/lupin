"""
Speech processing endpoints for speech-to-text and text-to-speech functionality.

Provides audio processing capabilities. These include Whisper-based STT for MP3 and
WAV files, and WebSocket-based TTS streaming with OpenAI and ElevenLabs integration.
They also include multimodal content processing with agent request detection.
"""

from fastapi import APIRouter, Request, Query, HTTPException, File, UploadFile, Depends, WebSocket
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import JSONResponse
from typing import Optional
import base64
import time
import asyncio
import os
import re
import json
import tempfile
from datetime import datetime
import gc
import aiohttp
import websockets
import torch

# Import dependencies
from openai import OpenAI
import cosa.utils.util as du
from cosa.utils.speech_text import strip_markdown_links_for_speech
from cosa.utils.testing_server import in_testing_server
from cosa.rest.websocket_manager import WebSocketManager
from cosa.memory.input_and_output_table import InputAndOutputTable
from cosa.memory.speech_to_text_provider import ModelServerHTTPError, SpeechToTextProvider
from cosa.rest import multimodal_munger as mmm
from cosa.rest.auth import get_current_user_id, get_optional_user

router = APIRouter(prefix="/api", tags=["speech"])


def _run_whisper_with_retry( whisper_pipeline, path, debug=False, **kwargs ):
    """
    Run Whisper inference with CUDA OOM retry (deprecated).

    Retained for one release cycle, for any external callers. Use
    `cosa.memory.speech_to_text_provider.SpeechToTextProvider` instead. Its local-mode
    `transcribe()` carries identical OOM-retry semantics and adds the model-server
    HTTP-proxy alternative.

    Design: src/docs/decisions/2026.05.16-model-server-carveout.md
    """
    try:
        return whisper_pipeline( path, **kwargs )
    except torch.cuda.OutOfMemoryError:
        if debug: print( "[WARN] CUDA OOM on Whisper inference, clearing cache and retrying..." )
        gc.collect()
        torch.cuda.empty_cache()
        return whisper_pipeline( path, **kwargs )


# ── Where a spoken question is written while it is transcribed (row 27bcdd79) ──
#
# Rick's ruling, 2026-09-11: one helper for both upload doors, a name carrying the
# user and the time plus a random part, in a tmpfs mount so a leftover is gone at the
# next container start. Before this the MP3 door wrote EVERY recording to one fixed
# file on the host disk (`io/recording.mp3`) and never deleted it, and the WAV door
# put the client's own filename into the path.
#
# The name is `<uid8>-<YYYYmmddTHHMMSS>-<random><suffix>`. Uniqueness comes from
# mkstemp's O_EXCL create, not from the odds of the random part colliding. The user
# part is the first 8 characters of the user id, never the email: in model-server
# mode the file's basename is sent to the model server as the upload's filename.
DEFAULT_STT_UPLOAD_DIR = "/tmp/lupin-stt"
STT_UPLOAD_DIR_KEY     = "speech upload temp dir"
_UNSAFE_NAME_CHARS     = re.compile( r"[^A-Za-z0-9_-]" )
_SAFE_AUDIO_SUFFIX     = re.compile( r"^\.[A-Za-z0-9]{1,5}$" )


def resolve_stt_upload_dir( config_mgr ) -> str:
    """
    The directory upload doors write audio into.

    Requires:
        - config_mgr answers `get( key, default=…, silent=… )`

    Ensures:
        - returns the INI value of `speech upload temp dir`, stripped
        - returns DEFAULT_STT_UPLOAD_DIR when the key is missing or blank — a
          declared default, so a deployment without the key still gets a
          dedicated directory rather than bare /tmp
    """
    value = config_mgr.get( STT_UPLOAD_DIR_KEY, default=DEFAULT_STT_UPLOAD_DIR, silent=True )
    value = str( value ).strip() if value is not None else ""
    return value if value else DEFAULT_STT_UPLOAD_DIR


def audio_suffix_from_filename( filename, fallback ) -> str:
    """
    The extension to keep from a client-supplied filename, or `fallback`.

    Ensures:
        - returns the filename's extension when it is a dot plus 1-5 letters/digits
        - returns `fallback` otherwise (no extension, a path, anything unusual) —
          the client's filename never reaches the path, only a vetted suffix does
    """
    suffix = os.path.splitext( filename or "" )[ 1 ]
    return suffix if _SAFE_AUDIO_SUFFIX.match( suffix ) else fallback


def save_audio_upload( content: bytes, user_id, suffix: str, upload_dir: str ) -> str:
    """
    Write uploaded audio to a new, uniquely named file and return its path.

    Requires:
        - content is the complete upload
        - suffix starts with "." (e.g. ".mp3")

    Ensures:
        - creates upload_dir if it does not exist
        - the file is created with O_EXCL (tempfile.mkstemp), so a name is never reused
        - its basename is `<uid8>-<YYYYmmddTHHMMSS>-<random><suffix>`, where uid8 is the
          first 8 characters of user_id after dropping anything outside [A-Za-z0-9_-],
          or "anon" when that leaves nothing (no user, or a hostile id)
        - if the write fails, the file is removed before the error propagates — no
          empty or partial file is left behind (María's review, fix 1)
        - the caller removes the returned path when done (remove_audio_upload)

    Raises:
        - OSError if the directory or file cannot be created or written
    """
    os.makedirs( upload_dir, exist_ok=True )
    uid8     = _UNSAFE_NAME_CHARS.sub( "", str( user_id ) if user_id is not None else "" )[ :8 ] or "anon"
    stamp    = datetime.now().strftime( "%Y%m%dT%H%M%S" )
    fd, path = tempfile.mkstemp( dir=upload_dir, prefix=f"{uid8}-{stamp}-", suffix=suffix )
    try:
        with os.fdopen( fd, "wb" ) as f:
            f.write( content )
    except Exception:
        os.unlink( path )
        raise
    return path


def remove_audio_upload( path ) -> None:
    """
    Remove a file save_audio_upload returned, if there is one.

    Ensures:
        - does nothing for None or a path that is already gone
        - never raises for a missing file; any other OS error is printed, not
          raised, so cleanup can never replace the request's own answer or error
    """
    if path is None: return
    try:
        os.remove( path )
    except FileNotFoundError:
        pass
    except OSError as e:
        print( f"[WARN] could not remove audio upload [{path}]: {e}" )


def insert_stt_io_row( input_type: str, input: str, output_raw: str, output_final: str, user: Optional[dict], debug=False, verbose=False ) -> None:
    """
    Record one speech-to-text request in the input/output table.

    Every speech door shares this helper: the MP3 door, the WAV door and /api/v2/ask-audio.
    Each used to build its own InputAndOutputTable per request, and a further copy would
    have been another build site in the tree.

    Requires:
        - input_type names the door, e.g. "stt_mp3", "stt_wav", "stt_wav_ask"
        - user is the signed-in user's dict with "uid", or None on a door that needs no token

    Ensures:
        - builds an InputAndOutputTable with the given debug/verbose flags and inserts
          exactly one row carrying the four values unchanged
        - the row's user_id is the user's uid, or None without a user

    Raises:
        - whatever InputAndOutputTable or insert_io_row raises; the caller decides
    """
    io_tbl = InputAndOutputTable( debug=debug, verbose=verbose )
    io_tbl.insert_io_row(
        input_type   = input_type,
        input        = input,
        output_raw   = output_raw,
        output_final = output_final,
        user_id      = user.get( "uid" ) if user is not None else None
    )


# Global dependencies (temporary access via main module)
UTTERANCE_ID_MAX_LENGTH = 255

def read_utterance_id( request_data ):
    """
    Read the optional client-supplied utterance id from a speech request body.

    Requires:
        - request_data is a dict

    Ensures:
        - returns None when the key is absent or null
        - returns the id unchanged when it is a string of 1 to 255 characters
        - a returned id can be encoded as UTF-8, so it can be echoed in JSON

    Raises:
        - HTTPException with 400 status for any other value
    """
    utterance_id = request_data.get( "utterance_id" )
    if utterance_id is None: return None

    detail = f"utterance_id must be a non-empty string of at most {UTTERANCE_ID_MAX_LENGTH} characters"
    if not isinstance( utterance_id, str ) or not utterance_id or len( utterance_id ) > UTTERANCE_ID_MAX_LENGTH:
        raise HTTPException( status_code=400, detail=detail )

    # A lone surrogate is a valid Python str that no JSON reply or frame can carry.
    try:
        utterance_id.encode( "utf-8" )
    except UnicodeEncodeError:
        raise HTTPException( status_code=400, detail=f"{detail}, encodable as UTF-8" )

    return utterance_id

def stream_frame( payload, utterance_id ):
    """
    Stamp one speech stream frame with the utterance it belongs to.

    Requires:
        - payload is a dict about to be sent on the audio socket
        - utterance_id is a string, or None when the request carried no id

    Ensures:
        - returns payload, with "utterance_id" set when an id was given
        - leaves payload without the key when utterance_id is None
    """
    if utterance_id is not None: payload[ "utterance_id" ] = utterance_id
    return payload

def get_whisper_pipeline():
    """
    Dependency to get the Whisper pipeline from the main module.

    Requires:
        - lupin_app.main module is available
        - main_module has whisper_pipeline attribute

    Ensures:
        - Returns the Whisper pipeline instance if loaded
        - Returns None when running in remote (model-server) mode. The provider's
          dispatch routes the call over HTTP and ignores the None pipeline. This
          dependency raises no 503 any more. The provider raises a 503 only when both
          the local load failed and remote mode is off.

    Raises:
        - ImportError if main module not available

    The in-process local-mode path needs the pipeline handle. The `SpeechToTextProvider`
    injected through `get_speech_provider()` accepts the pipeline as a kwarg and dispatches to
    it in local mode. In remote mode the pipeline arg is unused and may be None.
    """
    import lupin_app.main as main_module
    return getattr( main_module, "whisper_pipeline", None )


def get_speech_provider() -> SpeechToTextProvider:
    """
    Dependency returning the `SpeechToTextProvider` singleton.

    The provider's `transcribe()` method dispatches between in-process Whisper (local mode)
    and an HTTP proxy to lupin-model-server (remote mode). The provider defaults to local mode
    and delegates to the existing `whisper_pipeline` handle. That is identical to the
    behavior before the model-server carve-out. It stays that way until the lifespan switch
    lands and the compute container is bounced with `LUPIN_MODEL_SERVER_URL` injected.

    Design: src/docs/decisions/2026.05.16-model-server-carveout.md
    """
    import lupin_app.main as main_module
    return SpeechToTextProvider(
        debug   = getattr( main_module, "app_debug",   False ),
        verbose = getattr( main_module, "app_verbose", False )
    )

def get_websocket_manager():
    """
    Dependency to get WebSocket manager from main module.
    
    Requires:
        - lupin_app.main module is available
        - main_module has websocket_manager attribute
        
    Ensures:
        - Returns the WebSocket manager instance
        - Provides access to WebSocket communication
        
    Raises:
        - ImportError if main module not available
        - AttributeError if websocket_manager not found
    """
    import lupin_app.main as main_module
    return main_module.websocket_manager

def get_config_manager():
    """
    Dependency to get configuration manager from main module.
    
    Requires:
        - lupin_app.main module is available
        - main_module has config_mgr attribute
        
    Ensures:
        - Returns the configuration manager instance
        - Provides access to application configuration
        
    Raises:
        - ImportError if main module not available
        - AttributeError if config_mgr not found
    """
    import lupin_app.main as main_module
    return main_module.config_mgr

def get_active_tasks():
    """
    Dependency to get active tasks dictionary from main module.
    
    Requires:
        - lupin_app.main module is available
        - main_module has active_tasks attribute
        
    Ensures:
        - Returns the active tasks dictionary
        - Provides access to background task management
        
    Raises:
        - ImportError if main module not available
        - AttributeError if active_tasks not found
    """
    import lupin_app.main as main_module
    return main_module.active_tasks

# `get_todo_queue` LIVED HERE and is gone with door 8 (2026-08-21). This router had
# exactly one queue caller — the agent branch below — and it now hands its transcription
# to the v2 ask flow instead. A resolver left behind for nobody is an invitation to wire
# a second door onto the queue; the flow accessor beneath is the only way out of this
# module now. Every other router keeps its own copy, unaffected.
def get_ask_flow():
    """
    Dependency to get the v2 AskFlow from the main module.

    Ensures:
        - Returns the flow, or None before lifespan has finished. The agent branch
          fails loud on None rather than falling back to a direct queue push.

    There are two ways to ask. One is to post text to the ask endpoint. The other is to
    speak, which is transcribed and then passed to the ask endpoint. This route's agent
    branch hands the transcription to the same flow the typed door uses, in-process. The
    route is not a tombstone. Its other branch is dictation, snapshot search and
    insert-at-cursor, which have no text-endpoint replacement.

    The flow is read off the module the same way the other routers read the queue, and for the
    same reason: lifespan builds it and hangs it there.
    """
    import lupin_app.main as main_module
    return main_module.ask_flow


def raise_if_model_server_failed( e ):
    """
    Raise a 502 naming the upstream status and reason when the model server answered a 5xx.

    The model server failed, not the audio route. A CUDA fault on the Cloud Run
    instance once reached the browser as a bare 500 that read as Lupin's own failure.

    Requires:
        - e is the exception an audio route caught

    Ensures:
        - returns None, raising nothing, for anything but a ModelServerHTTPError with a 5xx status

    Raises:
        - HTTPException 502 whose detail names the upstream status and its reason
    """
    if isinstance( e, ModelServerHTTPError ) and 500 <= e.status_code < 600:
        raise HTTPException(
            status_code = 502,
            detail      = f"The speech model server failed: it answered {e.status_code} ({e.reason})."
        )


async def transcribe_upload( content: bytes, user_id, suffix: str, config_mgr, provider, whisper_pipeline,
                             on_stage=None, **transcribe_kwargs ) -> tuple:
    """
    Save one audio upload, transcribe it off the event loop, and remove the file.

    The one save-and-transcribe core behind the legacy WAV and MP3 doors and the v2
    audio doors.

    Requires:
        - content is the uploaded audio bytes
        - provider.transcribe( path, whisper_pipeline=..., **transcribe_kwargs ) returns text
        - on_stage is None or a callable taking the name of the stage about to start

    Ensures:
        - returns ( text, stt_ms ), the text exactly as the provider gave it
        - provider.transcribe runs in the threadpool, never on the event-loop thread
        - the saved file is removed on every path
        - on_stage( "transcription (SpeechToTextProvider)" ) is called after the save and before the transcription

    Raises:
        - whatever the save or the provider raises, unchanged
    """
    path = None
    try:
        path = save_audio_upload( content, user_id, suffix, resolve_stt_upload_dir( config_mgr ) )
        if on_stage is not None: on_stage( "transcription (SpeechToTextProvider)" )
        started = time.perf_counter()
        text    = await run_in_threadpool( lambda: provider.transcribe( path, whisper_pipeline=whisper_pipeline, **transcribe_kwargs ) )
        stt_ms  = round( ( time.perf_counter() - started ) * 1000, 1 )
    finally:
        remove_audio_upload( path )
    return text, stt_ms


async def save_and_transcribe( file: UploadFile, current_user: dict, user_id: str, provider,
                                whisper_pipeline, config_mgr, *, input_type: str,
                                log_label: str, failure_log: str, no_speech_detail: str,
                                failure_detail: str, empty_upload_detail: Optional[ str ]=None ) -> tuple:
    """
    Save one audio upload, transcribe it, log the io row and remove the file.

    Requires:
        - user_id is the signed-in user's id and current_user is that user's dict
        - input_type names the door in the io row
        - log_label and failure_log start this door's two server log lines
        - empty_upload_detail is None for a door that does not refuse an empty upload

    Ensures:
        - returns ( text, stt_ms, upload_bytes ), the text stripped and not empty
        - one io row is written on success and none otherwise
        - the uploaded audio is removed on every path

    Raises:
        - HTTPException 422 for no speech, or for an empty upload when a detail is given
        - HTTPException 503 with Retry-After on GPU OOM
        - HTTPException 502 naming the upstream status and reason when the model server answered a 5xx
        - HTTPException 500 with failure_detail for any other failure, never the exception text
    """
    try:
        # The read and the save are inside the try, as in both legacy audio doors: a full
        # disk or a bad upload dir must come back as the shaped 500 below, not a bare one.
        content = await file.read()
        # Checked before anything is written: an empty part is the client's mistake, not ours.
        if empty_upload_detail is not None and not content:
            raise HTTPException( status_code=422, detail=empty_upload_detail )
        suffix         = audio_suffix_from_filename( file.filename, fallback=".wav" )
        text, stt_ms   = await transcribe_upload( content, user_id, suffix, config_mgr, provider, whisper_pipeline )
        text           = text.strip()
        if not text: raise HTTPException( status_code=422, detail=no_speech_detail )
        # Inside the try too, as both legacy doors keep their io-row insert (J-A2): a database
        # failure here is the shaped 500, never a bare one.
        await run_in_threadpool( lambda: insert_stt_io_row(
            input_type=input_type, input=text, output_raw=text, output_final=text, user=current_user ) )
    except torch.cuda.OutOfMemoryError:
        # The same status, message and header both legacy audio doors send.
        print( f"[ERROR] {log_label} failed: CUDA out of memory (after retry)" )
        raise HTTPException( status_code=503, detail="Server GPU memory temporarily unavailable. Please retry in a few seconds.", headers={ "Retry-After": "5" } )
    except HTTPException:
        # A 422 raised above. HTTPException is an Exception, so without
        # this clause the generic handler below would turn it into a 500 — the MP3 door's precedent.
        raise
    except Exception as e:
        # One fixed message and no exception text, following the MP3 door's correction:
        # naming every failure "transcription failed" once sent a config fault to the model
        # server for debugging.
        print( f"[ERROR] {failure_log}: {e}" )
        # An upstream 5xx is the model server's failure, not this door's (row 2521aaeb).
        raise_if_model_server_failed( e )
        raise HTTPException( status_code=500, detail=failure_detail )

    return text, stt_ms, len( content )


@router.post(
    "/upload-and-transcribe-mp3",
    summary     = "Transcribe MP3 audio",
    description = "Accept base64-encoded MP3 and transcribe via Whisper. An agent request goes to the v2 ask flow (needs a signed-in user); plain dictation comes straight back."
)
async def upload_and_transcribe_mp3_file(
    request: Request,
    prefix: Optional[str] = Query(None),
    prompt_key: str = Query("generic"),
    prompt_verbose: str = Query("verbose"),
    websocket_id: Optional[str] = Query(None),
    whisper_pipeline = Depends(get_whisper_pipeline),
    provider: SpeechToTextProvider = Depends(get_speech_provider),
    config_mgr = Depends(get_config_manager),
    ask_flow = Depends(get_ask_flow),
    current_user: Optional[dict] = Depends(get_optional_user)
):
    """
    Upload and transcribe an MP3 audio file with Whisper and multimodal processing.

    Requires:
        - request.body() contains valid base64 encoded MP3 audio data
        - whisper_pipeline is initialized and functional
        - Write permissions exist for the `speech upload temp dir` directory
        - prompt_key exists in configuration manager settings
        - config_mgr is accessible and properly configured

    Ensures:
        - Audio is saved to a new uniquely named file (save_audio_upload) and that
          file is removed when the request ends, on success, OOM or any error
        - Whisper transcription is completed with chunked processing
        - MultiModalMunger processes transcription with agent detection
        - Agent requests go through the v2 ask flow and require a signed-in user
          (401 otherwise); the flow's result lands in munger.results
        - Non-agent requests (dictation, snapshot search, insert-at-cursor) are
          logged to InputAndOutputTable and still need no token at all
        - Response is saved to /io/last_response.json in JSON format
        - Returns JSONResponse with processed transcription results

    Raises:
        - HTTPException with 401 status if the transcription is an agent request and
          no signed-in user was supplied
        - HTTPException with 500 status if base64 decoding or file writing fails
        - HTTPException with 502 status naming the upstream status and reason, on a model server 5xx
        - HTTPException with 500 status if Whisper transcription fails any other way
        - HTTPException with 500 status if multimodal processing fails

    Args:
        request: FastAPI request containing base64 encoded MP3 audio
        prefix: Optional prefix for transcription processing context
        prompt_key: Configuration key for prompt selection (default: "generic")
        prompt_verbose: Verbosity level for processing (default: "verbose")
        websocket_id: Optional session id for routing the answer's events back to
            this client; derived from the user id when the caller does not send one

    Returns:
        JSONResponse: Processed transcription with munger JSON format
    """
    # Names the phase the request is in, so the except-handler below can report
    # WHAT failed instead of blaming transcription for everything downstream of
    # it. Initialised before the try so the handler can never reference it unbound.
    stage = "setup (config / decode / save upload)"
    try:
        # Get global debug settings
        import lupin_app.main as main_module
        app_debug = main_module.app_debug
        app_verbose = main_module.app_verbose
        
        if app_debug:
            print("upload_and_transcribe_mp3_file() called")
            print(f"    prefix: [{prefix}]")
            print(f"prompt_key: [{prompt_key}]")
        
        # Get the request body (base64 encoded audio)
        body = await request.body()
        decoded_audio = base64.b64decode(body)
        
        # One new file per request (row 27bcdd79). This used to be a single fixed
        # path, io/recording.mp3, so two concurrent uploads could transcribe each
        # other's audio, and the last spoken question stayed on disk forever.
        #
        # Phase 3.3 of carve-out: SpeechToTextProvider dispatches between
        # in-process Whisper (local mode, CUDA OOM retry intact) and HTTP
        # proxy to lupin-model-server. transcribe_upload runs it off the event
        # loop, as the v2 routes do (row 7925b6c9).
        def enter_stage( name ):
            nonlocal stage
            stage = name

        processed_text, _ = await transcribe_upload(
            decoded_audio,
            current_user.get( "uid" ) if current_user is not None else None,
            ".mp3",
            config_mgr,
            provider,
            whisper_pipeline,
            on_stage         = enter_stage,
            chunk_length_s   = 30,
            stride_length_s  = 5
        )
        processed_text = processed_text.strip()

        if app_debug:
            print(f"Processed text: [{processed_text}]")

        # Transcription is DONE. Everything past this point is post-processing,
        # and the handler below must stop crediting its failures to the ASR step:
        # on 2026-07-25 a missing contact-information.map printed "[ERROR] MP3
        # transcription failed" on the line AFTER "Processed text: [...]" had
        # already proven transcription succeeded, which sent debugging at the
        # model server instead of at the config file.
        stage = "post-processing (munger / IO table / response)"

        # Create multimodal munger instance for processing
        munger = mmm.MultiModalMunger(
            processed_text,
            prefix=prefix if prefix else "",
            prompt_key=prompt_key,
            debug=app_debug,
            verbose=app_verbose,
            config_mgr=config_mgr
        )
        
        # Check if this is an agent request using munger's method
        if munger.is_agent():
            # DOOR 8 — the spoken way in. The transcription is a BARE QUESTION, so it
            # goes to `ask`: nothing about it has been decided, and it still needs
            # routing and argument extraction. This used to be
            # `todo_queue.push_job( munger.transcription )`, which passed ONE argument
            # to a method that takes four (question, session_id, user_id, user_email) —
            # bug ef62749e. Routing it through the flow closes that by construction:
            # there is no four-argument call left to get wrong.
            stage = "agent request (v2 ask flow)"
            if app_debug:
                print(f"Munger: Handing [{munger.transcription}] to the v2 ask flow...")

            # NO USER ⇒ REFUSE BY NAME. The other branch stays unauthenticated because
            # dictation belongs to whoever is typing; an ASK creates work, and work
            # without an owner is the ownerless-row shape this refactor exists to stop
            # (step 2c, one layer up). Both browser callers already send the bearer
            # token when they hold one — audio-recorder.js and the multiplexer's
            # AudioRecorder.ts — this route simply never read it until now.
            if current_user is None:
                raise HTTPException(
                    status_code = 401,
                    detail      = "A spoken agent request needs a signed-in user: it creates work, "
                                  "and work has an owner. Send the bearer token you already hold. "
                                  "Plain dictation on this endpoint still needs no token."
                )
            user_id    = current_user.get( "uid" )
            user_email = current_user.get( "email" )
            if not user_id or not user_email:
                raise HTTPException(
                    status_code = 401,
                    detail      = "The authentication token carries no user id or email, so this "
                                  "spoken request has no owner."
                )

            if ask_flow is None:
                raise RuntimeError(
                    "no ask_flow — a spoken agent request cannot be answered. It is built in "
                    "lupin_app.main's lifespan; a None here means the app has not finished booting."
                )

            # Neither browser caller sends a websocket id today, so the answer's events
            # route to a derived session — the same `f"<prefix>-{user_id[:8]}"` shape
            # /api/v2/ask uses for the same reason. The query parameter is here so a
            # caller CAN name its session the moment it wants the events back on its own
            # channel; said plainly rather than left as a TODO nobody dates.
            session_id = websocket_id or f"mp3-{user_id[ :8 ]}"

            # interactive=True: there is a human at the microphone, which is the whole
            # reason this door survives. A missing argument is spoken back as a question
            # and the request parks, so `pending_id` comes back in the response body for
            # a caller that wants to resume through /api/v2/resume. Neither browser
            # caller does that yet — today the human just speaks again, which arrives as
            # a fresh ask.
            # Off the event loop, as /api/v2/ask runs it: a flow that asks a card waits for the
            # answer, and this loop is the one that receives it.
            munger.results = await run_in_threadpool( lambda: ask_flow.ask(
                question     = munger.transcription,
                user_id      = user_id,
                user_email   = user_email,
                session_id   = session_id,
                websocket_id = session_id,
            ) )
        else:
            # For non-agent requests, handle normally
            # Get the processed transcription
            processed_transcription = munger.transcription
            
            # If there are special results (e.g., contact info), use those instead
            if munger.results:
                processed_transcription = munger.results
            
            # Add to I/O table for non-agent requests
            insert_stt_io_row(
                input_type   = "stt_mp3",
                input        = processed_text,
                output_raw   = processed_text,
                output_final = str( processed_transcription ) if processed_transcription else "",
                user         = current_user,
                debug        = app_debug,
                verbose      = app_verbose
            )
        
        # Get the munger's JSON representation for browser compatibility
        response_json_str = munger.get_jsons()
        response_data = json.loads(response_json_str)
        
        # Save response to file (using the munger JSON format)
        last_response_path = "/io/last_response.json"
        du.write_string_to_file(du.get_project_root() + last_response_path, response_json_str)
        
        return JSONResponse(response_data)
        
    except torch.cuda.OutOfMemoryError:
        print( "[ERROR] MP3 transcription failed: CUDA out of memory (after retry)" )
        raise HTTPException( status_code=503, detail="Server GPU memory temporarily unavailable. Please retry in a few seconds.", headers={ "Retry-After": "5" } )

    except HTTPException:
        # A refusal this handler RAISED ON PURPOSE — today that is door 8's 401 for a
        # spoken agent request with no signed-in user. HTTPException is an Exception, so
        # without this line the generic handler below would catch that 401 and re-raise
        # it as a 500 saying transcription's post-processing failed: the caller would be
        # told the server broke when what actually happened is that it needs to send its
        # token. Re-raise unchanged.
        raise

    except Exception as e:
        # Name the STAGE. This handler spans setup, transcription and
        # post-processing; reporting every one of them as "transcription failed"
        # sent a 2026-07-25 config-file fault to the model server for debugging,
        # on the line right after the log had printed the successful transcript.
        print( f"[ERROR] MP3 upload failed during {stage}: {e}" )
        # An upstream 5xx is the model server's failure, not this route's (row 2521aaeb).
        raise_if_model_server_failed( e )
        if stage.startswith( "transcription" ):
            detail = "Audio transcription failed. Please try uploading the file again or check that it's a valid audio format."
        else:
            detail = f"Audio was transcribed, but the request failed during {stage}."
        raise HTTPException( status_code=500, detail=detail )


def validate_tts_request( session_id, msg, tag, check_params=None ):
    """
    Validate and clean the session id and text of a TTS request, shared by both TTS endpoints.

    Requires:
        - tag names the endpoint in the error log line, for example "TTS"
        - check_params is None or a callable that raises HTTPException on a bad extra parameter

    Ensures:
        - returns ( session_id, msg ) with msg stripped and each markdown link reduced to its label
        - runs check_params after the length checks and before the text is stripped

    Raises:
        - HTTPException 400 when a field is missing, not a string, too long, or the text is empty after trimming
    """
    if not session_id or not msg:
        print( f"[{tag}-ERROR] Missing session_id or text - session_id: {session_id}, text: {msg}" )
        raise HTTPException( status_code=400, detail="Please provide both a session ID and text message for audio generation" )

    if not isinstance( session_id, str ) or not isinstance( msg, str ):
        raise HTTPException( status_code=400, detail="Both session_id and text must be strings" )

    if len( session_id ) > 255:
        raise HTTPException( status_code=400, detail="Session ID too long (max 255 characters)" )

    if len( msg ) > 10000:  # 10KB limit for TTS text
        raise HTTPException( status_code=400, detail="Text message too long (max 10,000 characters)" )

    if check_params is not None: check_params()

    msg = msg.strip()
    if not msg:
        raise HTTPException( status_code=400, detail="Text message cannot be empty after trimming whitespace" )

    # Speech says a link's label and "URL omitted", never its address
    return session_id, strip_markdown_links_for_speech( msg ).strip()


# How long a speech request waits for a connected socket to sign in: three seconds in all
SIGN_IN_CHECKS        = 15
SIGN_IN_CHECK_SECONDS = 0.2


async def require_live_session( ws_manager, session_id, user_id, tag, debug=False ):
    """
    Require a live WebSocket session of the caller's own, for both TTS endpoints.

    Requires:
        - user_id is the signed-in caller's uid
        - tag names the endpoint in the log lines, for example "TTS"

    Ensures:
        - returns None when the session is connected and belongs to user_id
        - an open socket with no owner is given three seconds to sign in, when nobody else has the session
        - the wait also covers a page that replaces that socket, and it never blocks the event loop
        - naming a session with no owner never claims it, and a refused request registers nothing
        - every other refusal comes at once, with the same answer
        - so a slow refusal does reveal one thing: the id named an open socket not yet signed in

    Raises:
        - HTTPException 404 when the session is not connected, has no owner or belongs to another user
    """
    if ws_manager.is_connected( session_id ) or session_id in ws_manager.sockets_awaiting_sign_in.values():
        for _ in range( SIGN_IN_CHECKS ):
            if ws_manager.session_to_user.get( session_id ) is not None: break
            await asyncio.sleep( SIGN_IN_CHECK_SECONDS )

    is_connected = ws_manager.is_connected( session_id )
    is_own       = ws_manager.session_to_user.get( session_id ) == user_id
    if debug: print( f"[{tag}-DEBUG] Session check for {session_id}: connected={is_connected}, belongs to {user_id}={is_own}" )

    # One answer for every refusal, whatever its cause
    if not is_connected or not is_own:
        print( f"[{tag}-ERROR] No WebSocket connection of user {user_id} for session {session_id}" )
        if debug: print( f"[{tag}-DEBUG] Active connections: {list( ws_manager.active_connections.keys() )}" )
        raise HTTPException( status_code=404, detail="Audio connection lost. Please refresh the page and try again." )

    ws_manager.register_session_user( session_id, user_id )


@router.post(
    "/get-speech",
    summary     = "Synthesize speech (OpenAI)",
    description = "Generate TTS audio via OpenAI and stream to the caller's own WebSocket session. Any other session answers 404."
)
async def get_tts_audio(
    request: Request,
    ws_manager: WebSocketManager = Depends(get_websocket_manager),
    active_tasks = Depends(get_active_tasks),
    current_user_id: str = Depends(get_current_user_id)
):
    """
    WebSocket-based TTS endpoint that streams audio via WebSocket using hybrid streaming.
    
    Requires:
        - request JSON body contains session_id and text fields
        - WebSocket connection exists and is active for session_id
        - OpenAI API key is available via du.get_api_key("openai")
        - current_user_id is authenticated and valid
        - ws_manager and active_tasks are properly initialized
        
    Ensures:
        - Speaks only into a connected session of the caller's, waiting three seconds for its sign-in
        - TTS streaming task is created and managed in background
        - Returns immediate status response without blocking
        - Active task is tracked in active_tasks dictionary
        - Audio streaming occurs asynchronously via stream_tts_hybrid
        
    Raises:
        - HTTPException with 400 status if session_id or text missing
        - HTTPException with 403 status on the testing server, which starts no paid OpenAI speech
        - HTTPException with 404 status if the session is not connected or is not the caller's
        - HTTPException with 500 status if TTS generation setup fails

    Args:
        request: FastAPI request containing JSON with session_id and text
        ws_manager: WebSocket manager for connection handling
        active_tasks: Dictionary for background task management
        current_user_id: Authenticated user identifier

    Returns:
        JSONResponse: Immediate status confirmation with session details
    """
    try:
        # Get global debug settings
        import lupin_app.main as main_module
        app_debug = main_module.app_debug
        app_verbose = main_module.app_verbose

        # Enhanced debugging for TTS requests
        if app_debug and app_verbose:
            print(f"[TTS-DEBUG] POST /api/get-speech called from {request.client.host}")
            print(f"[TTS-DEBUG] Headers: {dict(request.headers)}")

        # Parse request body
        request_data = await request.json()
        if app_debug and app_verbose: print(f"[TTS-DEBUG] Request data: {request_data}")
        
        # Validate request structure
        if not isinstance(request_data, dict):
            raise HTTPException(status_code=400, detail="Request body must be a valid JSON object")
        
        session_id = request_data.get("session_id")
        msg = request_data.get("text")
        utterance_id = read_utterance_id( request_data )

        if app_debug and app_verbose: print(f"[TTS-DEBUG] Extracted - session_id: '{session_id}', text: '{msg}'")

        session_id, msg = validate_tts_request( session_id, msg, "TTS" )

        if in_testing_server():
            raise HTTPException( status_code=403, detail="OpenAI speech is switched off on the testing server." )

        await require_live_session( ws_manager, session_id, current_user_id, "TTS", app_debug and app_verbose )

        if app_debug and app_verbose: print(f"[TTS-SUCCESS] Starting TTS for session: {session_id}, msg: '{msg}'")
        
        # Start hybrid TTS streaming in background
        task = asyncio.create_task(stream_tts_hybrid(session_id, msg, ws_manager, utterance_id))
        active_tasks[session_id] = task

        # Return immediate status response
        return JSONResponse( stream_frame( {
            "status": "success",
            "message": "TTS generation started",
            "session_id": session_id
        }, utterance_id ) )
        
    except HTTPException:
        raise
    except Exception as e:
        print(f"[ERROR] TTS request failed: {e}")
        raise HTTPException(status_code=500, detail="Audio generation failed. Please try again, or check your connection and refresh the page.")

@router.post(
    "/get-speech-elevenlabs",
    summary     = "Synthesize speech (ElevenLabs)",
    description = "Generate low-latency TTS audio via ElevenLabs and stream to the caller's own WebSocket session. Any other session answers 404."
)
async def get_tts_audio_elevenlabs(
    request: Request,
    ws_manager: WebSocketManager = Depends(get_websocket_manager),
    active_tasks = Depends(get_active_tasks),
    config_mgr = Depends(get_config_manager),
    current_user_id: str = Depends(get_current_user_id)
):
    """
    ElevenLabs WebSocket-based TTS endpoint with low-latency streaming optimization.
    
    Requires:
        - request JSON body contains session_id and text fields
        - WebSocket connection exists and is active for session_id
        - ElevenLabs API key is available via du.get_api_key("eleven11")
        - current_user_id is authenticated and valid
        - ElevenLabs WebSocket streaming API is accessible
        - Optional voice_id, stability, and similarity_boost parameters are valid
        
    Ensures:
        - Speaks only into a connected session of the caller's, waiting three seconds for its sign-in
        - ElevenLabs TTS streaming task is created and managed in background
        - Returns immediate status response with provider and voice information
        - Active task is tracked in active_tasks dictionary
        - Audio streaming occurs asynchronously via stream_tts_elevenlabs
        - Voice settings are properly configured for optimal quality
        
    Raises:
        - HTTPException with 400 status if session_id or text missing
        - HTTPException with 404 status if the session is not connected or is not the caller's
        - HTTPException with 500 status if ElevenLabs TTS setup fails
        
    Args:
        request: FastAPI request containing JSON with session_id, text, and voice settings
        ws_manager: WebSocket manager for connection handling
        active_tasks: Dictionary for background task management
        current_user_id: Authenticated user identifier
        
    Returns:
        JSONResponse: Immediate status with ElevenLabs provider details
    """
    try:
        # Get global debug settings
        import lupin_app.main as main_module
        app_debug = main_module.app_debug
        app_verbose = main_module.app_verbose

        # Enhanced debugging for ElevenLabs TTS requests
        if app_debug and app_verbose:
            print(f"[TTS-ELEVENLABS-DEBUG] POST /api/get-speech-elevenlabs called from {request.client.host}")
            print(f"[TTS-ELEVENLABS-DEBUG] Headers: {dict(request.headers)}")

        # Parse request body
        request_data = await request.json()
        if app_debug and app_verbose: print(f"[TTS-ELEVENLABS-DEBUG] Request data: {request_data}")
        
        # Validate request structure
        if not isinstance(request_data, dict):
            raise HTTPException(status_code=400, detail="Request body must be a valid JSON object")
        
        session_id = request_data.get("session_id")
        msg = request_data.get("text")
        # voice_id absent → None sentinel (server-side fallback applies in stream_tts_elevenlabs).
        # Do NOT default to Rachel's voice_id (21m00Tcm4TlvDq8ikWAM) here — it's now an
        # allocatable per-session persona voice, and using it as a "missing" placeholder
        # caused the server to override Rachel sessions back to Sam (bug fixed 2026-04-29).
        voice_id = request_data.get("voice_id")
        model_id = request_data.get("model_id", "eleven_turbo_v2_5")
        stability = request_data.get("stability", 0.5)
        similarity_boost = request_data.get("similarity_boost", 0.8)
        style = request_data.get("style", 0.0)
        use_speaker_boost = request_data.get("use_speaker_boost", False)
        speed = request_data.get("speed", 1.0)
        quality_profile = request_data.get("quality_profile", "balanced")
        debug_simulate_error = request_data.get("debug_simulate_error", False)
        utterance_id = read_utterance_id( request_data )

        def check_voice_settings():
            # Validate numeric parameters
            if not isinstance(stability, (int, float)) or not (0.0 <= stability <= 1.0):
                raise HTTPException(status_code=400, detail="Stability must be a number between 0.0 and 1.0")
        
            if not isinstance(similarity_boost, (int, float)) or not (0.0 <= similarity_boost <= 1.0):
                raise HTTPException(status_code=400, detail="Similarity boost must be a number between 0.0 and 1.0")
        
            if not isinstance(speed, (int, float)) or not (0.1 <= speed <= 3.0):
                raise HTTPException(status_code=400, detail="Speed must be a number between 0.1 and 3.0")

        session_id, msg = validate_tts_request( session_id, msg, "TTS-ELEVENLABS", check_voice_settings )

        if app_debug and app_verbose:
            print(f"[TTS-ELEVENLABS-DEBUG] Extracted - session_id: '{session_id}', text: '{msg}', voice_id: '{voice_id}'")
            if debug_simulate_error:
                print(f"[TTS-ELEVENLABS-DEBUG] 🧪 Debug mode: Error simulation enabled for this request")

        await require_live_session( ws_manager, session_id, current_user_id, "TTS-ELEVENLABS", app_debug and app_verbose )

        if app_debug and app_verbose: print(f"[TTS-ELEVENLABS-SUCCESS] Starting ElevenLabs TTS for session: {session_id}, msg: '{msg}'")
        
        # Start ElevenLabs TTS streaming in background
        task = asyncio.create_task(stream_tts_elevenlabs(
            session_id, msg, ws_manager, voice_id, model_id, stability, 
            similarity_boost, style, use_speaker_boost, speed, quality_profile, config_mgr, debug_simulate_error,
            utterance_id
        ))
        active_tasks[session_id] = task

        # Return immediate status response
        return JSONResponse( stream_frame( {
            "status": "success",
            "message": "ElevenLabs TTS generation started",
            "session_id": session_id,
            "provider": "elevenlabs",
            "voice_id": voice_id
        }, utterance_id ) )
        
    except HTTPException:
        raise
    except Exception as e:
        print(f"[ERROR] ElevenLabs TTS request failed: {e}")
        raise HTTPException(status_code=500, detail="Audio generation failed. Please try again, or check your connection and refresh the page.")

@router.post(
    "/upload-and-transcribe-wav",
    summary     = "Transcribe WAV audio",
    description = "Accept a WAV file upload, transcribe via Whisper, and return transcription text."
)
async def upload_and_transcribe_wav_file(
    file: UploadFile = File(...),
    prefix: Optional[str] = Query(None),
    whisper_pipeline = Depends(get_whisper_pipeline),
    provider: SpeechToTextProvider = Depends(get_speech_provider),
    config_mgr = Depends(get_config_manager),
    current_user: Optional[dict] = Depends(get_optional_user)
):
    """
    Upload and transcribe WAV audio file using Whisper model with temporary file handling.

    Requires:
        - file is a valid UploadFile containing WAV audio data
        - whisper_pipeline is initialized and functional
        - Write permissions exist for the `speech upload temp dir` directory
        - Audio file is in valid WAV format readable by Whisper
        - lupin_app.main module is accessible for debug settings
        
    Ensures:
        - Uploaded file is saved to a new uniquely named file (save_audio_upload);
          the client's filename contributes only a vetted extension, never a path
        - Whisper transcription is completed on temporary file
        - Processed text is extracted and cleaned from transcription
        - Entry is logged to InputAndOutputTable with stt_wav type, the transcript as its input
        - Temporary file is always deleted after processing (success or failure)
        - Returns plain text string (different from MP3 JSON response)

    Raises:
        - HTTPException 422 if the transcript is empty
        - HTTPException 503 with Retry-After on GPU OOM
        - HTTPException 502 naming the upstream status and reason when the model server answered a 5xx
        - HTTPException 500 with a fixed detail, never the exception text, for any other failure
        
    Args:
        file: WAV audio file upload from client
        prefix: Optional prefix for transcription processing context
        whisper_pipeline: Whisper model pipeline for transcription
        
    Returns:
        str: Transcribed and processed text content
    """
    # The extension is kept because the basename travels to the model server, which may
    # use it; the rest of the client's filename does not (row 27bcdd79). The save, the
    # off-loop transcription, the io row and the removal are save_and_transcribe's.
    user_id = current_user.get( "uid" ) if current_user is not None else None
    text, _, _ = await save_and_transcribe(
        file, current_user, user_id, provider, whisper_pipeline, config_mgr,
        input_type       = "stt_wav",
        log_label        = "WAV transcription",
        failure_log      = "WAV transcription failed",
        no_speech_detail = "No speech was recognised in the WAV file.",
        failure_detail   = "WAV transcription failed. Please try again."
    )
    # Return plain text (different from MP3 endpoint)
    return text


async def stream_tts_hybrid(session_id: str, msg: str, ws_manager: WebSocketManager, utterance_id: str = None):
    """
    Hybrid TTS streaming with OpenAI: Forward chunks immediately for low-latency playback.
    
    Requires:
        - session_id exists in ws_manager.active_connections
        - msg is a non-empty string for TTS conversion
        - ws_manager is properly initialized with active WebSocket connections
        - OpenAI API key is available via du.get_api_key("openai")
        - WebSocket connection remains stable during streaming
        
    Ensures:
        - Creates OpenAI client with hardcoded base URL for real TTS API
        - Sends status updates to WebSocket during generation process
        - Streams MP3 audio chunks directly from OpenAI to WebSocket
        - Forwards each 8192-byte chunk immediately without buffering
        - Sends completion signal with timing and chunk count statistics
        - Handles connection loss gracefully with appropriate cleanup
        - Provides error messages via WebSocket on failures
        - Every JSON frame of this stream carries utterance_id when one was given

    Raises:
        - None (handles all exceptions gracefully with error reporting)

    Args:
        session_id: Session ID for active WebSocket connection
        msg: Text content to convert to speech
        ws_manager: WebSocket manager instance for connection handling
        utterance_id: The client's id for this utterance, or None
    """
    websocket = ws_manager.active_connections.get(session_id)
    if not websocket:
        print(f"[ERROR] No WebSocket connection for session {session_id}")
        return
    
    try:
        # Always use OpenAI with MP3 - simple and reliable
        api_key = du.get_api_key("openai")
        # TODO: We should be dynamically getting the proper base URL for this connection.
        # Override base URL for TTS - vLLM doesn't support TTS, need real OpenAI API
        client = OpenAI(api_key=api_key, base_url="https://api.openai.com/v1")
        
        print(f"[TTS-HYBRID] Starting generation for: '{msg}'")
        
        # Send status update
        await websocket.send_json( stream_frame( {
            "type": "audio_streaming_status",
            "text": "Generating and streaming audio...",
            "status": "loading"
        }, utterance_id ) )
        
        # Stream from OpenAI directly to WebSocket - no buffering, no format logic
        try:
            with client.audio.speech.with_streaming_response.create(
                model="tts-1",
                voice="alloy",
                speed=1.125,
                response_format="mp3",  # Always MP3 - simple and universal
                input=msg
            ) as response:
                
                chunk_count = 0
                start_time = time.time()
                
                # Forward each chunk immediately as received
                for chunk in response.iter_bytes(chunk_size=8192):
                    # Check connection
                    if not ws_manager.is_connected(session_id):
                        print(f"[TTS-HYBRID] Connection lost for {session_id}")
                        return
                    
                    # Send chunk via WebSocket as binary
                    await websocket.send_bytes(chunk)
                    chunk_count += 1
                
                # Send completion signal
                await websocket.send_json( stream_frame( {
                    "type": "audio_streaming_complete",
                    "text": f"Streaming complete ({chunk_count} chunks, {time.time() - start_time:.1f}s)",
                    "status": "success"
                }, utterance_id ) )
                
                print(f"[TTS-HYBRID] ✓ Complete - {chunk_count} chunks in {time.time() - start_time:.2f}s")
                
        except Exception as e:
            print(f"[TTS-HYBRID] OpenAI API error: {e}")
            await websocket.send_json( stream_frame( {
                "type": "error",
                "text": f"TTS generation failed: {str(e)}",
                "status": "error"
            }, utterance_id ) )
            
    except Exception as e:
        print(f"[TTS-HYBRID] General error: {e}")
        if websocket:  # pragma: no branch  # unreachable False arc: falsy websocket already returned at the top guard (L773-775)
            try:
                await websocket.send_json( stream_frame( {
                    "type": "error", 
                    "text": f"TTS error: {str(e)}",
                    "status": "error"
                }, utterance_id ) )
            except:
                pass  # Connection might be lost

async def stream_tts_elevenlabs(
    session_id: str,
    msg: str,
    ws_manager: WebSocketManager,
    voice_id: str = None,
    model_id: str = "eleven_turbo_v2_5",
    stability: float = 0.5,
    similarity_boost: float = 0.8,
    style: float = 0.0,
    use_speaker_boost: bool = False,
    speed: float = 1.0,
    quality_profile: str = "balanced",
    config_mgr = None,
    debug_simulate_error: bool = False,
    utterance_id: str = None
):
    """
    Stream TTS through the ElevenLabs WebSocket with a low-latency configuration.

    Requires:
        - session_id exists in ws_manager.active_connections
        - msg is a non-empty string for TTS conversion
        - ws_manager is properly initialized with active WebSocket connections
        - ElevenLabs API key is available via du.get_api_key("eleven11")
        - voice_id is a valid ElevenLabs voice identifier
        - stability and similarity_boost are floats between 0.0-1.0
        - ElevenLabs WebSocket streaming API is accessible

    Ensures:
        - Establishes WebSocket connection to ElevenLabs streaming endpoint
        - Configures optimized chunk length schedule for low latency (~150-250ms)
        - Sends voice settings and generation configuration to ElevenLabs
        - Streams text with try_trigger_generation for immediate processing
        - Forwards base64-decoded audio chunks to client WebSocket
        - Handles ElevenLabs protocol messages (audio, isFinal, error)
        - Sends completion signal with timing and chunk count statistics
        - Gracefully handles connection failures and API errors
        - Every JSON frame of this stream carries utterance_id when one was given

    Raises:
        - None (handles all exceptions gracefully with error reporting)

    Args:
        session_id: Session ID for active WebSocket connection
        msg: Text content to convert to speech
        ws_manager: WebSocket manager instance for connection handling
        voice_id: ElevenLabs voice ID (default: Rachel voice)
        stability: Voice stability setting for consistent output (0.0-1.0)
        similarity_boost: Voice similarity enhancement (0.0-1.0)
        utterance_id: The client's id for this utterance, or None
    """
    websocket = ws_manager.active_connections.get(session_id)
    if not websocket:
        print(f"[ERROR] No WebSocket connection for session {session_id}")
        return
    
    try:
        # Load configuration profile settings if provided
        if config_mgr and quality_profile and quality_profile != "custom":
            profile_prefix = f"elevenlabs tts profile {quality_profile}"
            
            # Load profile settings, using current values as defaults if profile keys don't exist
            model_id = config_mgr.get( f"{profile_prefix} model", default=model_id )
            stability = config_mgr.get( f"{profile_prefix} stability", default=stability, return_type="float" )
            similarity_boost = config_mgr.get( f"{profile_prefix} similarity boost", default=similarity_boost, return_type="float" )
            style = config_mgr.get( f"{profile_prefix} style", default=style, return_type="float" )
            use_speaker_boost = config_mgr.get( f"{profile_prefix} use speaker boost", default=use_speaker_boost, return_type="boolean" )
            speed = config_mgr.get( f"{profile_prefix} speed", default=speed, return_type="float" )
        
        # Fall back to configured default voice when caller didn't specify a voice_id.
        # Using None as the "absent" sentinel — previously this special-cased
        # voice_id == "21m00Tcm4TlvDq8ikWAM" which collided with the now-allocatable
        # Rachel persona voice and caused her sessions to play as Sam (fixed 2026-04-29).
        if config_mgr:
            if voice_id is None:
                voice_id = config_mgr.get( "elevenlabs tts default voice id", default="G7ILShrCNLfmS0A37SXS" )
            if model_id == "eleven_turbo_v2_5" and quality_profile == "balanced":  # Check if still default and no profile applied
                model_id = config_mgr.get( "elevenlabs tts default model", default=model_id )

        # Last-resort safety net: if voice_id is still None (no config_mgr or key missing),
        # fall back to ElevenLabs Sam so the WS URL stays valid.
        if voice_id is None:
            voice_id = "G7ILShrCNLfmS0A37SXS"
        
        # Get ElevenLabs API key using COSA utility
        api_key = du.get_api_key("eleven11")
        if not api_key:
            raise ValueError("ElevenLabs API key not available")
        
        print( f"[TTS-ELEVENLABS] Starting generation with voice {voice_id}" )
        print( f"[TTS-ELEVENLABS] Using model: {model_id}, profile: {quality_profile}" )
        print( f"[TTS-ELEVENLABS] >>>> FULL TTS TEXT ({len( msg )} chars):" )
        print( f"[TTS-ELEVENLABS] >>>>" )
        print( f"{msg}" )
        print( f"[TTS-ELEVENLABS] <<<<" )
        
        # Get app_debug / app_verbose from main module (same pattern as other dependencies)
        import lupin_app.main as main_module
        app_debug   = main_module.app_debug
        app_verbose = main_module.app_verbose
        
        if app_verbose:
            # Build vertically aligned banner text with colons aligned
            banner_text = f"""Voice Quality Settings:
Model ID         : {model_id}
Voice ID         : {voice_id}
Quality Profile  : {quality_profile}
Stability        : {stability:.2f}
Similarity Boost : {similarity_boost:.2f}
Style            : {style:.2f}
Speaker Boost    : {use_speaker_boost}
Speed            : {speed:.2f}"""
            du.print_banner( banner_text )
        else:
            print(f"[TTS-ELEVENLABS] Voice settings: stability={stability}, similarity_boost={similarity_boost}, style={style}, speaker_boost={use_speaker_boost}, speed={speed}")
        
        # 🧪 DEBUG: Check for error simulation before connecting to ElevenLabs
        if debug_simulate_error:
            if app_debug and app_verbose: print(f"[TTS-ELEVENLABS-DEBUG] 🧪 Simulating quota_exceeded error for testing")
            
            # Send initial status
            await websocket.send_json( stream_frame( {
                "type": "audio_streaming_status",
                "text": "Connecting to ElevenLabs...",
                "status": "loading",
                "provider": "elevenlabs"
            }, utterance_id ) )
            
            # Small delay to simulate connection attempt
            await asyncio.sleep(0.5)
            
            # Simulate the quota_exceeded error
            await websocket.send_json( stream_frame( {
                "type": "tts_error",
                "text": "TTS service temporarily unavailable",
                "status": "error",
                "provider": "elevenlabs",
                "details": "Please try again in a moment"
            }, utterance_id ) )
            return
        
        # Send status update
        await websocket.send_json( stream_frame( {
            "type": "audio_streaming_status",
            "text": "Connecting to ElevenLabs...",
            "status": "loading",
            "provider": "elevenlabs"
        }, utterance_id ) )
        
        # ElevenLabs WebSocket streaming endpoint with dynamic model and PCM 24000 format
        # PCM 24000 enables smooth Web Audio API playback without MP3 decoding gaps
        elevenlabs_ws_url = f"wss://api.elevenlabs.io/v1/text-to-speech/{voice_id}/stream-input?model_id={model_id}&output_format=pcm_24000"
        
        # Connect to ElevenLabs WebSocket with authentication header
        elevenlabs_ws = await websockets.connect(
            elevenlabs_ws_url,
            additional_headers={"xi-api-key": api_key}
        )
        
        async with elevenlabs_ws:
            
            print(f"[TTS-ELEVENLABS] Connected to ElevenLabs WebSocket")
            
            # Send configuration message to ElevenLabs
            config_message = {
                "text": " ",  # Initial space to start stream
                "voice_settings": {
                    "stability": stability,
                    "similarity_boost": similarity_boost,
                    "style": style,
                    "use_speaker_boost": use_speaker_boost,
                    "speed": speed
                },
                "generation_config": {
                    "chunk_length_schedule": [120, 160, 250, 290]  # Optimized for low latency
                }
            }
            
            await elevenlabs_ws.send(json.dumps(config_message))
            
            # Send the actual text
            text_message = {
                "text": msg,
                "try_trigger_generation": True
            }
            
            await elevenlabs_ws.send(json.dumps(text_message))
            
            # Send end-of-stream marker
            await elevenlabs_ws.send(json.dumps({"text": ""}))
            
            # Update status
            await websocket.send_json( stream_frame( {
                "type": "audio_streaming_status",
                "text": "Streaming audio from ElevenLabs...",
                "status": "streaming",
                "provider": "elevenlabs"
            }, utterance_id ) )
            
            chunk_count = 0
            start_time = time.time()
            
            # Stream audio chunks from ElevenLabs to client
            async for message in elevenlabs_ws:
                # Check if client WebSocket is still connected
                if not ws_manager.is_connected(session_id):
                    print(f"[TTS-ELEVENLABS] Client connection lost for {session_id}")
                    break

                try:
                    # Parse ElevenLabs message
                    data = json.loads(message)

                    # DEBUG: Log all non-audio messages from ElevenLabs
                    if not data.get("audio"):
                        print( f"[TTS-ELEVENLABS] <<<< RAW MESSAGE: {json.dumps( data, indent=2 )}" )

                    if data.get("audio"):
                        # Decode base64 audio chunk
                        audio_chunk = base64.b64decode(data["audio"])

                        # Forward audio chunk to client WebSocket
                        await websocket.send_bytes(audio_chunk)
                        chunk_count += 1
                        if chunk_count <= 3:
                            print( f"[TTS-ELEVENLABS] Audio chunk #{chunk_count}: {len(audio_chunk)} bytes" )

                    elif data.get("isFinal"):
                        # End of stream
                        print(f"[TTS-ELEVENLABS] Stream complete (isFinal=true)")
                        break

                    elif data.get( "error" ):
                        error_msg = data.get( "error", "Unknown ElevenLabs error" )

                        # Detailed logging for developers (shows real error for debugging)
                        print( f"[TTS-ELEVENLABS] !!!! ERROR DETECTED !!!!" )
                        print( f"[TTS-ELEVENLABS] Raw error field: {error_msg}" )
                        print( f"[TTS-ELEVENLABS] Full error data: {json.dumps( data, indent=2 )}" )

                        # Parse error type for user-friendly message
                        error_code   = "unknown"
                        user_message = "TTS service temporarily unavailable"

                        if "quota_exceeded" in error_msg.lower():
                            error_code   = "quota_exceeded"
                            user_message = "ElevenLabs quota exceeded. TTS unavailable until reset."
                        elif "rate_limit" in error_msg.lower():
                            error_code   = "rate_limit"
                            user_message = "Too many TTS requests. Please wait a moment."
                        elif "unauthorized" in error_msg.lower() or "invalid" in error_msg.lower():
                            error_code   = "auth_error"
                            user_message = "TTS authentication failed."

                        await websocket.send_json( stream_frame( {
                            "type"       : "tts_error",
                            "text"       : user_message,
                            "error_code" : error_code,
                            "status"     : "error",
                            "provider"   : "elevenlabs",
                            "details"    : error_msg
                        }, utterance_id ) )

                        # Break instead of raise to allow graceful completion
                        break
                        
                except json.JSONDecodeError:
                    # Handle binary data if any
                    print(f"[TTS-ELEVENLABS] Received non-JSON message (possibly binary)")
                    continue
                
            # Send completion signal
            await websocket.send_json( stream_frame( {
                "type": "audio_streaming_complete",
                "text": f"ElevenLabs streaming complete ({chunk_count} chunks, {time.time() - start_time:.1f}s)",
                "status": "success",
                "provider": "elevenlabs"
            }, utterance_id ) )
            
            print(f"[TTS-ELEVENLABS] ✓ Complete - {chunk_count} chunks in {time.time() - start_time:.2f}s")
            
    except websockets.exceptions.ConnectionClosed:
        print(f"[TTS-ELEVENLABS] ElevenLabs WebSocket connection closed")
        if websocket:  # pragma: no branch  # unreachable False arc: falsy websocket already returned at the top guard (L895-897)
            try:
                await websocket.send_json( stream_frame( {
                    "type": "error",
                    "text": "ElevenLabs connection closed",
                    "status": "error",
                    "provider": "elevenlabs"
                }, utterance_id ) )
            except:
                pass
                
    except Exception as e:
        print(f"[TTS-ELEVENLABS] Error: {e}")
        if websocket:  # pragma: no branch  # unreachable False arc: falsy websocket already returned at the top guard (L895-897)
            try:
                await websocket.send_json( stream_frame( {
                    "type": "error",
                    "text": f"ElevenLabs TTS error: {str(e)}",
                    "status": "error",
                    "provider": "elevenlabs"
                }, utterance_id ) )
            except:
                pass  # Connection might be lost


@router.websocket( "/ws/pcm-tts" )
async def websocket_pcm_tts_endpoint(
    websocket: WebSocket,
    model_id: Optional[str] = Query( default="eleven_turbo_v2_5" ),
    voice_id: Optional[str] = Query( default="G7ILShrCNLfmS0A37SXS" )
):
    """
    WebSocket endpoint for PCM 24000 streaming from ElevenLabs.

    Connects to ElevenLabs with output_format=pcm_24000 and forwards raw PCM chunks to
    the browser. The browser plays them through the Web Audio API with precise scheduling,
    similar to the Gemini Live approach.

    Requires:
        - ElevenLabs API key available via du.get_api_key("eleven11")
        - model_id is a valid ElevenLabs model identifier
        - voice_id is a valid ElevenLabs voice identifier

    Ensures:
        - Accepts WebSocket connection from client
        - Connects to ElevenLabs WebSocket with PCM 24000 format
        - Streams raw PCM chunks directly to browser (no base64 encoding)
        - Sends JSON status messages for connection state and errors
        - Sends completion message with chunk count and total bytes

    Args:
        websocket: FastAPI WebSocket connection
        model_id: ElevenLabs model ID (default: eleven_turbo_v2_5)
        voice_id: ElevenLabs voice ID (default: Sam)
    """
    await websocket.accept()

    # Get ElevenLabs API key using COSA utility
    api_key = du.get_api_key( "eleven11" )
    if not api_key:
        await websocket.send_json( {
            "type"    : "error",
            "message" : "ElevenLabs API key not available"
        } )
        await websocket.close()
        return

    print( f"[PCM-TTS] Using model_id: {model_id}, voice_id: {voice_id}" )

    # ElevenLabs WebSocket URL with PCM 24000 format
    elevenlabs_url = (
        f"wss://api.elevenlabs.io/v1/text-to-speech/{voice_id}/stream-input"
        f"?model_id={model_id}&output_format=pcm_24000"
    )

    try:
        print( f"[PCM-TTS] Connecting to ElevenLabs..." )
        elevenlabs_ws = await websockets.connect(
            elevenlabs_url,
            additional_headers={ "xi-api-key": api_key }
        )

        async with elevenlabs_ws:
            print( f"[PCM-TTS] Connected to ElevenLabs WebSocket" )

            # Send status to client
            await websocket.send_json( {
                "type"    : "status",
                "message" : "Connected to ElevenLabs, starting stream..."
            } )

            # Send configuration message
            config_message = {
                "text"              : " ",  # Initial space to start stream
                "voice_settings"    : {
                    "stability"         : 0.5,
                    "similarity_boost"  : 0.5,
                    "style"             : 0.0,
                    "use_speaker_boost" : False
                },
                "generation_config" : {
                    "chunk_length_schedule" : [120, 160, 250, 290]  # Low latency
                }
            }
            await elevenlabs_ws.send( json.dumps( config_message ) )

            # Send test text for demo
            test_text = (
                "Hello! This is a test of PCM streaming from ElevenLabs. "
                "The audio should sound smooth without any choppy stuttering. "
                "If you can hear this clearly without gaps or glitches, "
                "then the PCM 24000 format with Web Audio API scheduling is working correctly."
            )

            text_message = {
                "text"                   : test_text,
                "try_trigger_generation" : True
            }
            await elevenlabs_ws.send( json.dumps( text_message ) )

            # Send end-of-stream marker
            await elevenlabs_ws.send( json.dumps( { "text": "" } ) )

            print( f"[PCM-TTS] Sent text, streaming audio..." )

            # Stream audio chunks from ElevenLabs to client
            chunk_count = 0
            total_bytes = 0

            async for message in elevenlabs_ws:
                try:
                    data = json.loads( message )

                    if data.get( "audio" ):
                        # Decode base64 audio chunk from ElevenLabs
                        audio_chunk = base64.b64decode( data["audio"] )
                        chunk_count += 1
                        total_bytes += len( audio_chunk )

                        # Forward raw PCM bytes to client
                        await websocket.send_bytes( audio_chunk )

                        if chunk_count <= 5:
                            print( f"[PCM-TTS] Sent chunk {chunk_count}: {len( audio_chunk )} bytes" )

                    elif data.get( "isFinal" ):
                        print( f"[PCM-TTS] Stream complete (isFinal=true)" )
                        break

                    elif data.get( "error" ):
                        error_msg = data.get( "error", "Unknown error" )
                        print( f"[PCM-TTS] ElevenLabs error: {error_msg}" )
                        await websocket.send_json( {
                            "type"    : "error",
                            "message" : f"ElevenLabs error: {error_msg}"
                        } )
                        break

                except json.JSONDecodeError:
                    print( f"[PCM-TTS] Non-JSON message received" )

            # Send completion message
            await websocket.send_json( {
                "type"        : "complete",
                "chunks"      : chunk_count,
                "total_bytes" : total_bytes
            } )

            print( f"[PCM-TTS] Finished: {chunk_count} chunks, {total_bytes} bytes total" )

    except websockets.exceptions.WebSocketException as e:
        print( f"[PCM-TTS] WebSocket error: {e}" )
        try:
            await websocket.send_json( {
                "type"    : "error",
                "message" : f"WebSocket error: {str( e )}"
            } )
        except:
            pass

    except Exception as e:
        print( f"[PCM-TTS] Error: {e}" )
        try:
            await websocket.send_json( {
                "type"    : "error",
                "message" : f"Error: {str( e )}"
            } )
        except:
            pass