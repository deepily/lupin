"""
Lupin Model Server — FastAPI app hosting Whisper + 2 text encoders on `:7998`.

This container is frozen: its code does not evolve. The compute containers
(`lupin-rest-dev` + `lupin-rest-test`) call it over HTTP for transcription
and embedding work. See:
    src/rnd/v0.1.7/2026.05.16-model-server-carveout/01-design.md

Endpoints:
    GET  /health                       — 503 until all 3 models are loaded, then 200 with the VRAM count (no auth).
                                         503 again after a CUDA fault, which also ends the process.
    POST /transcribe                   — audio → text (X-API-Key ck_live_* required).
    POST /embeddings/generate          — text → vector (X-API-Key ck_live_* required).
    POST /embeddings/batch             — texts → vectors (X-API-Key ck_live_* required).
    GET  /embeddings/info              — model metadata (X-API-Key ck_live_* required).
    GET  /admin/metrics                — Prometheus text format (X-API-Key ck_live_* required).

Auth model:
    The model server reuses Lupin's existing `ck_live_*` API key namespace.
    There is no parallel `ck_internal_*` ecosystem. At lifespan boot it reads
    the plaintext key from `/var/lupin/src/conf/keys/<LUPIN_MODEL_SERVER_API_KEY_NAME>`.
    The host's `src/conf/keys/` directory is bind-mounted there. The server
    bcrypt-hashes the key once and stores the hash in `_state.api_key_hash`.
    Each incoming request is checked with `bcrypt.checkpw(incoming, _state.api_key_hash)`.
    The security posture matches the DB-backed validator in
    `cosa/rest/middleware/api_key_auth.py`. The difference is that it allows
    one known-good key instead of walking a DB row set. The plaintext is
    purged from process memory after the boot-time hash; only the hash is kept.

Configuration is env-var driven. There is no ConfigurationManager dependency,
which keeps the container self-contained and frozen:
    LUPIN_MODEL_SERVER_API_KEY_NAME — name of the key file in KEYS_DIR (default `notification-api-claude-code-dev`).
    LUPIN_MODEL_SERVER_KEYS_DIR     — default "/var/lupin/src/conf/keys".
    LUPIN_MODEL_SERVER_DEVICE       — default "cuda:0" (Lupin models always run on GPU 0).
    LUPIN_MODEL_SERVER_WHISPER_ID   — default "distil-whisper/distil-large-v3".
    LUPIN_MODEL_SERVER_CODE_EMBED   — default "nomic-ai/CodeRankEmbed".
    LUPIN_MODEL_SERVER_PROSE_EMBED  — default "nomic-ai/nomic-embed-text-v1.5".
    LUPIN_MODEL_SERVER_WARMUP_MP3   — optional warmup audio path.
    LUPIN_MODEL_SERVER_PORT         — default 7998.
"""

import asyncio
import gc
import hashlib
import os
import re
import secrets
import threading
import time
from contextlib import asynccontextmanager, contextmanager
from typing      import Annotated, List, Literal, Optional

import bcrypt
import torch
from fastapi          import FastAPI, Header, HTTPException, Request, UploadFile, File
from fastapi.responses import JSONResponse, PlainTextResponse, Response
from prometheus_client import (
    CONTENT_TYPE_LATEST, CollectorRegistry, Counter, Gauge, Histogram, generate_latest
)
from pydantic import BaseModel, Field


# ── Configuration (env-var-driven, no ConfigurationManager) ─────────────────

DEVICE          = os.environ.get( "LUPIN_MODEL_SERVER_DEVICE",      "cuda:0" )
WHISPER_MODEL   = os.environ.get( "LUPIN_MODEL_SERVER_WHISPER_ID",  "distil-whisper/distil-large-v3" )
CODE_EMBED      = os.environ.get( "LUPIN_MODEL_SERVER_CODE_EMBED",  "nomic-ai/CodeRankEmbed" )
PROSE_EMBED     = os.environ.get( "LUPIN_MODEL_SERVER_PROSE_EMBED", "nomic-ai/nomic-embed-text-v1.5" )
# Role prefixes and the prose Matryoshka width. They copy the INI keys `local embedding code query prefix`,
# `local embedding prose query prefix`, `... prose document prefix` and `... prose matryoshka dim`, which
# this container cannot read. A role request is only as good as these matching the INI values.
CODE_QUERY_PREFIX     = os.environ.get( "LUPIN_MODEL_SERVER_CODE_QUERY_PREFIX",     "Represent this query for searching relevant code:" )
PROSE_QUERY_PREFIX    = os.environ.get( "LUPIN_MODEL_SERVER_PROSE_QUERY_PREFIX",    "search_query:" )
PROSE_DOCUMENT_PREFIX = os.environ.get( "LUPIN_MODEL_SERVER_PROSE_DOCUMENT_PREFIX", "search_document:" )
PROSE_MATRYOSHKA_DIM  = int( os.environ.get( "LUPIN_MODEL_SERVER_PROSE_MATRYOSHKA_DIM", "768" ) )
WARMUP_MP3_PATH = os.environ.get( "LUPIN_MODEL_SERVER_WARMUP_MP3",  "" )
PORT            = int( os.environ.get( "LUPIN_MODEL_SERVER_PORT", "7998" ) )

# API key namespace — reuses the canonical Lupin `ck_live_*` namespace per
# María's brief (2026-05-16). The model-server reads the plaintext key file
# named here at boot, bcrypt-hashes it once, and validates incoming
# X-API-Key headers via bcrypt.checkpw against that in-memory hash.
# The key file path resolves to {KEYS_DIR}/{LUPIN_MODEL_SERVER_API_KEY_NAME}
# inside the container (compose bind-mounts the host's src/conf/keys/).
API_KEY_NAME    = os.environ.get( "LUPIN_MODEL_SERVER_API_KEY_NAME", "notification-api-claude-code-dev" )
KEYS_DIR        = os.environ.get( "LUPIN_MODEL_SERVER_KEYS_DIR",     "/var/lupin/src/conf/keys" )

# Existing Lupin api_key_auth.py regex — matches `ck_live_<64+ base64url>`.
_CK_LIVE_RE     = re.compile( r"^ck_live_[A-Za-z0-9_-]{64,}$" )


# ── Application state ────────────────────────────────────────────────────────

class _State:
    """Mutable singleton tracking model load progress + handles for inference."""

    def __init__( self ):
        self.started_at        : float            = time.time()
        self.whisper_pipeline                     = None
        self.code_engine                          = None
        self.prose_engine                         = None
        self.models_loaded     : List[ str ]      = []
        self.load_errors       : List[ str ]      = []
        # bcrypt hash of the expected API key; computed once at lifespan boot
        # from the plaintext key file (None until lifespan runs OR if the key
        # file is missing → all auth-protected endpoints 503).
        self.api_key_hash      : Optional[ bytes ] = None
        # bug 6cc52525 — WHICH key this instance is holding, as a truncated
        # sha256 of the plaintext. Never the key itself. Cloud Run mounts the
        # secret as `latest`, resolved PER INSTANCE at cold start, so two
        # instances of the SAME revision can hold different key versions with
        # nothing in the deploy history to say so. This is the field that makes
        # that answerable in one request instead of by log archaeology.
        self.api_key_fingerprint : Optional[ str ] = None
        # row 19a91f2d — the first 200 characters of the CUDA error that broke
        # this instance's GPU context, or None. Once set it never clears: the
        # process is on its way out (see _exit_on_cuda_fault).
        self.cuda_fault          : Optional[ str ] = None

    def is_ready( self ) -> bool:
        """All 3 models resident in VRAM, and the GPU context has not faulted."""
        return len( self.models_loaded ) == 3 and not self.load_errors and self.cuda_fault is None


_state = _State()


# How /transcribe decodes. `return_timestamps=True` is not about the timestamps —
# result["text"] stays a plain string and nothing reads the chunks. It is about
# where decoding STOPS: without it, distil-large-v3 ends the transcript at the
# first pause on noisy audio. Measured 2026-09-16 by Tiffany (row 05ddc8f0) on a
# 5.56 s recording with a ~-34 dB noise floor: "Testing, testing." without it,
# "Testing, testing. One, two, three." with it, and no slower (2.3 s vs 2.5 s).
# Her regression pass lost no word on any clean clip.
# ONE dict for both the first try and the OOM retry, so the two cannot drift.
TRANSCRIBE_PIPELINE_KWARGS = { "chunk_length_s": 30, "stride_length_s": 5, "return_timestamps": True }

# Row 19a91f2d. A CUDA error such as "unspecified launch failure" breaks the
# process's GPU context for good: every later kernel launch fails the same way.
# On 2 Dec 2026 one Cloud Run instance served 33 such failures over about two
# hours, because /health never touches the GPU and the service has only a
# startup probe, no liveness probe. So the process exits instead, and Cloud Run
# starts a fresh instance. The short delay lets the 503 reach the caller first.
CUDA_FAULT_EXIT_CODE          = 3
CUDA_FAULT_EXIT_DELAY_SECONDS = 1.0


@contextmanager
def _exit_on_cuda_fault():
    """
    Turn a CUDA error inside the block into a 503 and a scheduled process exit.

    Requires:
        - wraps GPU inference only; any OutOfMemoryError retry happens inside the block

    Ensures:
        - an exception whose message lacks "CUDA error", or names "out of memory", passes through unchanged
        - on a CUDA error, _state.cuda_fault holds its first 200 characters, so /health answers 503
        - the first CUDA error schedules os._exit( CUDA_FAULT_EXIT_CODE ) after
          CUDA_FAULT_EXIT_DELAY_SECONDS; a later one schedules nothing more

    Raises:
        - HTTPException 503 naming the fault, chained to the CUDA error
    """
    try:
        yield
    except RuntimeError as exc:
        # Out of memory is not a broken context: it can be one oversized request. The
        # allocator raises OutOfMemoryError ("CUDA out of memory"); other runtime calls,
        # such as a cuBLAS workspace allocation, raise "CUDA error: out of memory".
        message = str( exc )
        if "CUDA error" not in message or "out of memory" in message: raise
        first_fault = _state.cuda_fault is None
        if first_fault:
            _state.cuda_fault = message[ :200 ]
            print( f"[CUDA-FAULT] exiting in {CUDA_FAULT_EXIT_DELAY_SECONDS}s so the instance is replaced: {_state.cuda_fault}", flush=True )
            timer = threading.Timer( CUDA_FAULT_EXIT_DELAY_SECONDS, os._exit, args=( CUDA_FAULT_EXIT_CODE, ) )
            timer.daemon = True
            timer.start()
        raise HTTPException( status_code=503, detail=f"GPU fault, this instance is exiting: {_state.cuda_fault}" ) from exc


def _key_fingerprint( plaintext: str ) -> str:
    """
    Return a stable, non-reversible identifier for which key this instance holds.

    It is a truncated sha256 of the plaintext (12 hex chars, 48 bits) and only answers whether two instances hold the same key. The key is 64+ random chars (`_CK_LIVE_RE`), so it leaks nothing usable: a version tag, not a credential.
    It is served on the unauthenticated `/health`, not the auth-gated `/admin/metrics`. The failure it diagnoses is every request returning 401 from a stale key, when nobody has a working key.

    Requires:
        - plaintext is a non-empty str

    Ensures:
        - returns 12 lowercase hex chars
        - never returns, logs, or embeds any part of the plaintext
    """
    return hashlib.sha256( plaintext.encode( "utf-8" ) ).hexdigest()[ :12 ]


def _load_api_key_plaintext() -> Optional[ str ]:
    """
    Read the plaintext API key from `{KEYS_DIR}/{API_KEY_NAME}`.

    Mirrors `cosa.utils.util.get_api_key()` semantics (the canonical Lupin
    helper) but inlined here so the model-server stays self-contained — no
    cosa dependency, freeze property preserved.

    Ensures:
        - Returns the stripped key string when the file exists + is readable
        - Returns None on any failure (file missing, read error, empty)
        - Never raises
    """
    path = os.path.join( KEYS_DIR, API_KEY_NAME )
    try:
        with open( path, "r" ) as f:
            key = f.read().strip()
        return key if key else None
    except OSError:
        return None


# ── Prometheus metrics ───────────────────────────────────────────────────────

_registry = CollectorRegistry()

_REQUESTS_TOTAL = Counter(
    "model_server_requests_total",
    "Total requests received per endpoint",
    [ "endpoint" ],
    registry=_registry
)
_REQUEST_DURATION = Histogram(
    "model_server_request_duration_seconds",
    "Request duration in seconds per endpoint",
    [ "endpoint" ],
    registry=_registry
)
_VRAM_USED_MB = Gauge(
    "model_server_vram_used_mb",
    "Current VRAM usage in MB (per nvidia-smi)",
    registry=_registry
)
_MODELS_LOADED = Gauge(
    "model_server_models_loaded",
    "Number of models successfully loaded (0-3)",
    registry=_registry
)
_UPTIME = Gauge(
    "model_server_uptime_seconds",
    "Process uptime in seconds",
    registry=_registry
)


# ── Auth dependency (X-API-Key ck_live_*) ────────────────────────────────────

def require_api_key( x_api_key: Annotated[ Optional[ str ], Header() ] = None ) -> str:
    """
    Check that X-API-Key is the `ck_live_*` key hashed at lifespan boot.

    The hash comes from the `notification-api-claude-code-dev` plaintext key file. The FastAPI compute containers send that same plaintext key. The model server reuses the Lupin `ck_live_*` namespace and does not fork it.
    It runs `bcrypt.checkpw` on incoming keys against that hash. This matches the DB-backed `cosa/rest/middleware/api_key_auth.py` validator, but allows one known-good key instead of walking a DB row set.

    Requires:
        - x_api_key is non-empty + matches `^ck_live_[A-Za-z0-9_-]{64,}$`
        - `_state.api_key_hash` is populated (lifespan ran successfully)

    Ensures:
        - Returns the raw key string on success
        - Raises 401 on missing header
        - Raises 401 on wrong format (regex mismatch)
        - Raises 401 on hash mismatch
        - Raises 503 if the model-server never loaded the key file at boot
          (e.g., bind-mount missing, file unreadable)
    """
    if _state.api_key_hash is None:
        raise HTTPException(
            status_code=503,
            detail=f"Model server not configured: API key file {API_KEY_NAME!r} not loaded at boot"
        )
    if not x_api_key:
        raise HTTPException( status_code=401, detail="Missing X-API-Key header" )
    if not _CK_LIVE_RE.match( x_api_key ):
        raise HTTPException(
            status_code=401,
            detail="Invalid API key format. Expected ck_live_{64+ chars}."
        )
    if not bcrypt.checkpw( x_api_key.encode( "utf-8" ), _state.api_key_hash ):
        raise HTTPException( status_code=401, detail="Invalid X-API-Key" )
    return x_api_key


# ── Model loading helpers ────────────────────────────────────────────────────

def _load_whisper():
    """Eager-load distil-whisper pipeline to GPU 0."""
    from transformers import pipeline                              # pragma: no cover — exercised in live container
    torch_dtype = torch.float16 if torch.cuda.is_available() else torch.float32
    return pipeline(                                               # pragma: no cover
        "automatic-speech-recognition",
        model       = WHISPER_MODEL,
        torch_dtype = torch_dtype,
        device      = DEVICE
    )


def _load_code_engine():
    """Eager-load CodeRankEmbed via sentence-transformers."""
    from sentence_transformers import SentenceTransformer          # pragma: no cover
    return SentenceTransformer( CODE_EMBED, device=DEVICE, trust_remote_code=True )  # pragma: no cover


def _load_prose_engine():
    """Eager-load nomic-embed-text-v1.5 via sentence-transformers."""
    from sentence_transformers import SentenceTransformer          # pragma: no cover
    return SentenceTransformer( PROSE_EMBED, device=DEVICE, trust_remote_code=True )  # pragma: no cover


def _update_vram_gauge():
    """Snapshot current GPU memory usage into the Prometheus gauge."""
    if torch.cuda.is_available():
        _VRAM_USED_MB.set( torch.cuda.memory_allocated() / ( 1024 * 1024 ) )
    else:                                                          # pragma: no cover — CPU-only smoke path
        _VRAM_USED_MB.set( 0 )


def _install_api_key() -> None:
    """
    Read the mounted API key, validate it, and install its hash and fingerprint.

    Extracted from `lifespan` so the three branches can be unit tested. They have
    real consequences, and inside the asynccontextmanager that also loads three
    models onto a GPU they were unreachable by tests.

    Ensures:
        - key missing/unreadable  -> load_error, hash stays None (503)
        - key present but malformed -> a distinct load_error, hash stays None (503),
          and it is never hashed
        - key valid -> fingerprint + bcrypt hash installed, plaintext purged
        - the key value is never logged, in whole or in part, on any branch
    """
    # bug 6cc52525 — THE ASYMMETRY THIS BLOCK EXISTS TO CLOSE.
    # `require_api_key` validates every INCOMING key against `_CK_LIVE_RE` before
    # bcrypt. This site used to validate NOTHING about the key it HASHED — not the
    # prefix, not the length, not the charset — and then printed
    # "API key loaded + hashed" regardless. A truncated, rotated-stale, or
    # wrong-format secret payload produced that same cheerful line and then 401'd
    # every caller for the instance's entire life. The instrument checked its
    # counterparty rigorously and never itself.
    #
    # This matters MORE on Cloud Run than locally: the secret is mounted as
    # `latest`, resolved PER INSTANCE at cold start, so a rotation lands at an
    # unpredictable future moment with no deploy and no revision change. `574fd1dc`
    # measured 726 × 200 then 33 × 401 across 10 instances with ZERO mixed — the
    # status was a property of which secret version each instance happened to boot with.
    plaintext_key = _load_api_key_plaintext()
    if plaintext_key is None:
        _state.load_errors.append(
            f"api_key: file {API_KEY_NAME!r} missing or unreadable in {KEYS_DIR!r} — "
            f"all auth-protected endpoints will return 503"
        )
        print( f"[lupin-model-server] WARNING: API key file {API_KEY_NAME!r} not loaded" )
    elif not _CK_LIVE_RE.match( plaintext_key ):
        # Same predicate the request path applies to callers. Kept as a DISTINCT
        # branch from "missing" on purpose: "the file isn't there" and "the file is
        # there and holds the wrong bytes" are different operator actions, and
        # collapsing them into one None would throw away the diagnosis this row is about.
        # Length is reported because truncation is the likeliest cause and it is
        # decisive; the VALUE is never logged, in whole or in part.
        _state.load_errors.append(
            f"api_key: {API_KEY_NAME!r} in {KEYS_DIR!r} does not match the ck_live_ format "
            f"this server requires of every incoming key (got {len( plaintext_key )} chars) — "
            f"REFUSING to hash it; all auth-protected endpoints will return 503"
        )
        print(
            f"[lupin-model-server] ERROR: API key file {API_KEY_NAME!r} is MALFORMED "
            f"({len( plaintext_key )} chars, expected ck_live_ + 64+) — not hashed. "
            f"A rotated or truncated secret looks exactly like this; the server is "
            f"failing loud instead of 401-ing every caller silently (bug 6cc52525)."
        )
        del plaintext_key
    else:
        _state.api_key_fingerprint = _key_fingerprint( plaintext_key )
        _state.api_key_hash        = bcrypt.hashpw( plaintext_key.encode( "utf-8" ), bcrypt.gensalt() )
        del plaintext_key  # purge plaintext from memory; only hash + fingerprint retained
        print(
            f"[lupin-model-server] API key loaded + hashed from {API_KEY_NAME} "
            f"(fingerprint {_state.api_key_fingerprint})"
        )


# ── Lifespan: load 3 models eagerly ──────────────────────────────────────────

@asynccontextmanager
async def lifespan( app: FastAPI ):                                # pragma: no cover — exercised in live container
    """Eager-load Whisper + 2 encoders. /health returns 503 until all 3 are in VRAM."""
    print( f"[lupin-model-server] starting; device={DEVICE}" )

    # Boot-time API key load — read plaintext from the bind-mounted
    # `src/conf/keys/` dir + bcrypt-hash once, store hash in state.
    # Per María's 2026-05-16 brief: reuse the existing `ck_live_*` namespace
    # (default `notification-api-claude-code-dev`); the model-server's
    # validator allowlists ONE key (no DB walk needed). Hash-once-at-boot
    # keeps plaintext out of process memory for the lifetime of the worker.
    _install_api_key()




    try:
        _state.whisper_pipeline = _load_whisper()
        _state.models_loaded.append( "whisper" )
        if WARMUP_MP3_PATH and os.path.exists( WARMUP_MP3_PATH ):
            _state.whisper_pipeline( WARMUP_MP3_PATH, chunk_length_s=30, stride_length_s=5, return_timestamps=False )
    except Exception as e:
        _state.load_errors.append( f"whisper: {type( e ).__name__}: {e}" )
    try:
        _state.code_engine = _load_code_engine()
        _state.code_engine.encode( [ "def hello(): return 'world'" ] )
        _state.models_loaded.append( "code_rank_embed" )
    except Exception as e:
        _state.load_errors.append( f"code_engine: {type( e ).__name__}: {e}" )
    try:
        _state.prose_engine = _load_prose_engine()
        _state.prose_engine.encode( [ "What is the meaning of life?" ] )
        _state.models_loaded.append( "nomic_embed_text_v1_5" )
    except Exception as e:
        _state.load_errors.append( f"prose_engine: {type( e ).__name__}: {e}" )

    _MODELS_LOADED.set( len( _state.models_loaded ) )
    _update_vram_gauge()
    print( f"[lupin-model-server] ready; models_loaded={_state.models_loaded} errors={_state.load_errors}" )
    yield
    print( "[lupin-model-server] shutting down" )


app = FastAPI( title="Lupin Model Server", version="0.1.0", lifespan=lifespan )


# ── Pydantic request/response models ─────────────────────────────────────────

class EmbedRequest( BaseModel ):
    text         : str = Field( ..., min_length=1 )
    content_type : str = Field( "prose", pattern=r"^(code|prose)$" )
    role         : Optional[ Literal[ "query", "document" ] ] = None


class EmbedBatchRequest( BaseModel ):
    texts        : List[ str ]
    content_type : str = Field( "prose", pattern=r"^(code|prose)$" )
    role         : Optional[ Literal[ "query", "document" ] ] = None


# ── /health (no auth) ────────────────────────────────────────────────────────

@app.get( "/health" )
def health():
    """503 while loading or after a CUDA fault; 200 with VRAM + models_loaded once ready."""
    _REQUESTS_TOTAL.labels( endpoint="/health" ).inc()
    _UPTIME.set( time.time() - _state.started_at )
    _update_vram_gauge()
    body = {
        "status"         : "faulted" if _state.cuda_fault is not None else ( "ready" if _state.is_ready() else "loading" ),
        "models_loaded"  : list( _state.models_loaded ),
        "vram_used_mb"   : int( _VRAM_USED_MB._value.get() ) if hasattr( _VRAM_USED_MB, "_value" ) else None,
        "uptime_seconds" : int( time.time() - _state.started_at ),
        "load_errors"    : list( _state.load_errors ),
        # bug 6cc52525 — WHICH key version this instance holds. Truncated sha256,
        # never the key. null means no key was loaded (missing or malformed), in
        # which case load_errors above says which. Unauthenticated on purpose:
        # the outage it diagnoses is one where nobody has a working key.
        "api_key_fingerprint" : _state.api_key_fingerprint,
        # row 19a91f2d — the CUDA error that broke the GPU context, or null.
        "cuda_fault"          : _state.cuda_fault
    }
    status_code = 200 if _state.is_ready() else 503
    return JSONResponse( content=body, status_code=status_code )


# ── /transcribe (auth required) ──────────────────────────────────────────────

@app.post( "/transcribe" )
async def transcribe(                                              # pragma: no cover — needs live Whisper
    request : Request,
    audio   : UploadFile = File( ... ),
):
    """Receive audio bytes, return text. Wraps the existing Whisper retry logic."""
    require_api_key( request.headers.get( "x-api-key" ) )
    if not _state.is_ready():
        raise HTTPException( status_code=503, detail="Model server still loading" )

    with _REQUEST_DURATION.labels( endpoint="/transcribe" ).time():
        _REQUESTS_TOTAL.labels( endpoint="/transcribe" ).inc()
        audio_bytes = await audio.read()
        tmp_path = f"/tmp/transcribe-{secrets.token_hex( 8 )}.bin"
        with open( tmp_path, "wb" ) as f:
            f.write( audio_bytes )
        try:
            with _exit_on_cuda_fault():
                try:
                    result = _state.whisper_pipeline( tmp_path, **TRANSCRIBE_PIPELINE_KWARGS )
                except torch.cuda.OutOfMemoryError:
                    gc.collect()
                    torch.cuda.empty_cache()
                    result = _state.whisper_pipeline( tmp_path, **TRANSCRIBE_PIPELINE_KWARGS )
        finally:
            try:
                os.remove( tmp_path )
            except OSError:
                pass
    return JSONResponse( content={ "text": result.get( "text", "" ) } )


# ── /embeddings/* (auth required) ────────────────────────────────────────────

def _select_engine( content_type: str ):
    """Route content_type to the right encoder; 503 if not loaded."""
    if content_type == "code":
        engine = _state.code_engine
    else:
        engine = _state.prose_engine
    if engine is None:
        raise HTTPException( status_code=503, detail=f"{content_type} engine not loaded" )
    return engine


def _encode( content_type: str, texts: List[ str ], role: Optional[ str ] ):
    """
    Encode texts with the engine of content_type, as the local engines do for a role.

    Requires:
        - content_type is "code" or "prose"
        - role is None, "query" or "document"

    Ensures:
        - role None is the container's original path: engine.encode( texts ), no prefix and no post-step
        - code: a query gets the code query prefix, a document gets none; both are unit length
        - prose: the role's prefix, then layer norm, truncation to PROSE_MATRYOSHKA_DIM and unit length,
          the steps the local prose engine applies after pooling
        - returns a list of vectors

    Raises:
        - HTTPException 503 when the engine is not loaded, or on a CUDA error (the process then exits)
    """
    engine = _select_engine( content_type )
    with _exit_on_cuda_fault():
        if role is None:
            return engine.encode( texts ).tolist()
        if content_type == "code":
            if role == "query": texts = [ f"{CODE_QUERY_PREFIX} {t}" for t in texts ]
            return engine.encode( texts, normalize_embeddings=True ).tolist()
        prefix  = PROSE_QUERY_PREFIX if role == "query" else PROSE_DOCUMENT_PREFIX
        pooled  = engine.encode( [ f"{prefix} {t}" for t in texts ], convert_to_tensor=True, normalize_embeddings=False )
        normed  = torch.nn.functional.layer_norm( pooled, normalized_shape=( pooled.shape[ 1 ], ) )
        cut     = torch.nn.functional.normalize( normed[ :, :PROSE_MATRYOSHKA_DIM ], p=2, dim=1 )
        return cut.cpu().tolist()


@app.post( "/embeddings/generate" )
def embeddings_generate( body: EmbedRequest, request: Request ):
    require_api_key( request.headers.get( "x-api-key" ) )
    with _REQUEST_DURATION.labels( endpoint="/embeddings/generate" ).time():
        _REQUESTS_TOTAL.labels( endpoint="/embeddings/generate" ).inc()
        vector = _encode( body.content_type, [ body.text ], body.role )[ 0 ]
    return JSONResponse( content={ "embedding": vector, "dim": len( vector ), "role": body.role } )


@app.post( "/embeddings/batch" )
def embeddings_batch( body: EmbedBatchRequest, request: Request ):
    require_api_key( request.headers.get( "x-api-key" ) )
    if not body.texts:
        raise HTTPException( status_code=400, detail="texts must be non-empty" )
    with _REQUEST_DURATION.labels( endpoint="/embeddings/batch" ).time():
        _REQUESTS_TOTAL.labels( endpoint="/embeddings/batch" ).inc()
        vectors = _encode( body.content_type, body.texts, body.role )
    return JSONResponse( content={ "embeddings": vectors, "count": len( vectors ), "dim": len( vectors[ 0 ] ) if vectors else 0, "role": body.role } )


def _describe_engine( engine, model: str, query_prefix: str, document_prefix: str, dimensions: int ) -> dict:
    """
    Report one engine in the shape the app's /api/embeddings/info engines block uses.

    Ensures:
        - revision is the commit hash of the loaded model, None when the engine is not loaded
        - dtype and device come from the loaded model's parameters, None when it is not loaded
        - never loads a model
    """
    loaded   = engine is not None
    revision = engine[ 0 ].auto_model.config._commit_hash if loaded else None
    first    = next( engine.parameters() ) if loaded else None
    return {
        "model"           : model,
        "revision"        : revision,
        "dtype"           : str( first.dtype ).replace( "torch.", "" ) if loaded else None,
        "device"          : str( first.device ) if loaded else DEVICE,
        "query_prefix"    : query_prefix,
        "document_prefix" : document_prefix,
        "dimensions"      : dimensions,
        "loaded"          : loaded
    }


def _device_class( device: str ) -> str:
    """
    Name the kind of device the engines run on, as the app's device_class does.

    Ensures:
        - an available CUDA device returns "<card name>, sm_<major><minor>"
        - anything else returns the device string unchanged
    """
    if not device.startswith( "cuda" ) or not torch.cuda.is_available(): return device
    major, minor = torch.cuda.get_device_capability( device )
    return f"{torch.cuda.get_device_name( device )}, sm_{major}{minor}"


def _library_versions() -> dict:
    """Return the versions of four libraries that decide a vector, None when absent."""
    from importlib import metadata
    versions = {}
    for package in ( "torch", "transformers", "sentence-transformers", "numpy" ):
        try:
            versions[ package ] = metadata.version( package )
        except metadata.PackageNotFoundError:
            versions[ package ] = None
    return versions


@app.get( "/embeddings/info" )
def embeddings_info( request: Request ):
    require_api_key( request.headers.get( "x-api-key" ) )
    _REQUESTS_TOTAL.labels( endpoint="/embeddings/info" ).inc()
    return JSONResponse( content={
        "code_model"     : CODE_EMBED,
        "prose_model"    : PROSE_EMBED,
        "code_loaded"    : "code_rank_embed" in _state.models_loaded,
        "prose_loaded"   : "nomic_embed_text_v1_5" in _state.models_loaded,
        "engines"        : {
            "code"         : _describe_engine( _state.code_engine, CODE_EMBED, CODE_QUERY_PREFIX, "", 768 ),
            "prose"        : _describe_engine( _state.prose_engine, PROSE_EMBED, PROSE_QUERY_PREFIX, PROSE_DOCUMENT_PREFIX, PROSE_MATRYOSHKA_DIM ),
            "device_class" : _device_class( DEVICE ),
            "libraries"    : _library_versions()
        }
    } )


# ── /admin/metrics (auth required, Prometheus text format) ───────────────────

@app.get( "/admin/metrics" )
def admin_metrics( request: Request ):
    require_api_key( request.headers.get( "x-api-key" ) )
    _REQUESTS_TOTAL.labels( endpoint="/admin/metrics" ).inc()
    _UPTIME.set( time.time() - _state.started_at )
    _update_vram_gauge()
    return Response( content=generate_latest( _registry ), media_type=CONTENT_TYPE_LATEST )


if __name__ == "__main__":                                         # pragma: no cover — runtime entry
    import uvicorn
    uvicorn.run( app, host="0.0.0.0", port=PORT )
