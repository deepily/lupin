"""Body embeddings for the candidate stage, cached by text sha."""
import hashlib
import json
import os
import pathlib
import time
import uuid

from cosa.repo.symindex.candidates import vector_build as vb
from cosa.repo.symindex.candidates import vector_store as vs
from cosa.repo.symindex.candidates.errors import CandidateError, EMBEDDING_SHAPE
from cosa.repo.symindex.model_server_power import ServerOff
from cosa.utils import secret_drift

CONTENT_TYPE = "code"
ROLE         = "document"
# Refused embed calls one pass may take before it stops. A batch within the character budget is rarely refused, and
# splitting one batch of 16 down to single texts refuses at most 15 calls, so 32 leaves room for two such batches.
# Past it the service is saturated: the run fails fast with the service named (row d4fce2bb, the no-GPU rule).
# Each counted refusal already cost 1+retries attempts with backoff inside EmbeddingProvider._post_with_retry, so the limit bounds wall time.
REFUSAL_LIMIT = 32


def body_text( d, limit ):
    """
    Return the text that is embedded for a definition and whether it was cut.

    Requires:
        - d is a definition record from extract; its text begins with its signature
        - limit is a positive int, the frozen body_chars

    Ensures:
        - returns ( text, truncated ): the definition's text cut at limit characters, and True when characters were dropped
        - a text of exactly limit characters is whole and not truncated

    Raises:
        - ValueError if limit is below 1
    """
    if limit < 1: raise ValueError( f"body_chars must be 1 or more, got {limit}" )
    text = d[ "text" ]
    return text[ :limit ], len( text ) > limit


def engine_tag( client ):
    """
    Name the code engine that will embed, so another engine's vectors are never reused.

    Requires:
        - client has info() answering a body with engines.code

    Ensures:
        - returns 16 hex digits of the sha256 of the code engine's block, key order ignored
    """
    block = client.info()[ "engines" ][ CONTENT_TYPE ]
    return hashlib.sha256( json.dumps( block, sort_keys=True ).encode( "utf-8" ) ).hexdigest()[ :16 ]


def _read( folder, sha ):
    """
    Read one cached vector, or None when it is missing or unusable.

    Requires:
        - folder is the cache folder of one engine

    Ensures:
        - returns the list of floats in the file
        - a file that is not valid JSON, is not a non-empty list of numbers, or cannot be read counts as missing, so the text is embedded again
    """
    path = folder / f"{sha}.json"
    if not path.is_file(): return None
    try:
        vector = json.loads( path.read_text( encoding="utf-8" ) )
    except ( ValueError, OSError ):
        return None
    usable = isinstance( vector, list ) and vector and all( isinstance( x, ( int, float ) ) and not isinstance( x, bool ) for x in vector )
    return [ float( x ) for x in vector ] if usable else None


def _write( folder, sha, vector ):
    """
    Write one vector so a reader never sees half of it, even beside another writer.

    Requires:
        - folder exists and vector is a list of floats

    Ensures:
        - the bytes go to a temporary name unique to this process and call, then replace the final name in one step
    """
    tmp = folder / f"{sha}.{os.getpid()}.{uuid.uuid4().hex}.tmp"
    tmp.write_text( json.dumps( vector ), encoding="utf-8" )
    os.replace( tmp, folder / f"{sha}.json" )


def _folder_holding( cache_dir, shas ):
    """
    Find an engine folder that already holds every vector, newest first.

    Ensures:
        - returns the folder, or None when no folder holds a usable vector for every sha
    """
    cache = pathlib.Path( cache_dir )
    if not cache.is_dir(): return None
    folders = sorted( ( f for f in cache.iterdir() if f.is_dir() ), key=lambda f: f.stat().st_mtime, reverse=True )
    return next( ( f for f in folders if all( _read( f, sha ) is not None for sha in shas ) ), None )


def _engine_folder( cache_dir, client, shas ):
    """
    Name the cache folder for this run.

    Ensures:
        - returns the folder of the engine that answers
        - with the model server switched off and every vector cached, returns the folder that holds them and switches
          nothing on, so those vectors' engine goes unchecked until a run has a text to embed
        - with the model server switched off and a vector missing, switches it on and asks
    """
    try:
        return pathlib.Path( cache_dir ) / engine_tag( client )
    except ServerOff:
        held = _folder_holding( cache_dir, shas )
        if held is not None: return held
        client.switch_on()
        return pathlib.Path( cache_dir ) / engine_tag( client )


def ensure_vectors( defs, client, cache_dir, body_chars, sleep=time.sleep ):
    """
    Embed the body text of every definition, reading from the cache what was embedded before.

    Requires:
        - defs are definition records; client has embed( texts, content_type, role ) and info()
        - cache_dir is the vectors folder under the run data; body_chars is the frozen cut

    Ensures:
        - returns { "vectors", "truncated", "embedded", "reused" }: a vector per definition id, the ids whose text was cut, and the
          counts of distinct texts embedded now and read from the cache
        - texts are embedded with the code engine and the document role, on both sides of a comparison
        - a text shared by several definitions is embedded once
        - each batch of new vectors is written to the cache as it returns, so a crash part way keeps the batches already done
        - a second call over the same texts and the same engine makes no embed call
        - vectors cached under another engine or revision are not used
        - every vector has the same length

    Raises:
        - ValueError if body_chars is below 1
        - CandidateError EMBEDDING_SHAPE if the vectors differ in length, cached ones included
        - CandidateError SERVICE_SATURATED once the embeddings service has refused more than REFUSAL_LIMIT calls; the batches already
          returned stay cached
    """
    texts, truncated, sha_of = {}, [], {}
    for d in defs:
        text, cut = body_text( d, body_chars )
        sha = secret_drift.sha256_of( text )
        texts[ sha ] = text
        sha_of[ d[ "id" ] ] = sha
        if cut: truncated.append( d[ "id" ] )
    folder  = _engine_folder( cache_dir, client, list( texts ) )
    folder.mkdir( parents=True, exist_ok=True )
    found   = { sha: _read( folder, sha ) for sha in texts }
    missing = sorted( sha for sha, vector in found.items() if vector is None )
    if missing:
        def keep( start, vectors ):
            """Ensures: writes the vectors of the batch that began at start to the cache."""
            for sha, vector in zip( missing[ start: ], vectors ):
                found[ sha ] = [ float( x ) for x in vector ]
                _write( folder, sha, found[ sha ] )
        vb.embed_all( client, [ texts[ sha ] for sha in missing ], CONTENT_TYPE, ROLE, vb.BATCH_SIZE, vb.PAUSE_SECONDS, sleep, on_batch=keep, refusal_limit=REFUSAL_LIMIT )
    if len( { len( v ) for v in found.values() } ) > 1: raise CandidateError( EMBEDDING_SHAPE, "the cached and new vectors differ in length" )
    return { "vectors": { i: found[ sha ] for i, sha in sha_of.items() }, "truncated": truncated, "embedded": len( missing ), "reused": len( texts ) - len( missing ) }
