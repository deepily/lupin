"""
Build the stored vector set through the embedding provider, in batches of text.

The build loads no model and makes no device choice: the GPU work runs in the server.
No function body is embedded. The text is the name, path, signature, docstring and purpose line.
"""
import pathlib
import time

from cosa.repo.symindex.candidates import vector_store as vs
from cosa.repo.symindex.model_server_power import ServerOff
from cosa.repo.symindex.candidates.errors import CandidateError, EMBEDDING_SHAPE, ENGINE_NOT_LOADED, SERVICE_SATURATED
from cosa.utils import secret_drift
from cosa.utils.batch_halving import embed_in_halves

# No-GPU rule (planning-is-prompting workflow/testing-baseline.md § "no test or job touches a GPU"): this module reaches the model only through the embeddings service. A service that stays
# crowded stops the pass at once with SERVICE_SATURATED (see embed_all's refusal_limit); nothing here asks for a GPU to be freed.
# 16, not 64: a code batch of 32 or 64 holding a text over about 2,000 characters made model server 0.1.2 answer
# 500. Its log shows CUDA out of memory on GPU 0, where vLLM holds about 17 GB and leaves the server about 7 GB
# at float32. The same rows in batches of 16 answered 200.
BATCH_SIZE    = 16
# Rows times the longest text of a batch may not pass this many characters. Measured against model server 0.1.2:
# 16 rows with a 3,857-character text (61,712) answered 500; 44,960 and 32,400 answered 200.
CHAR_BUDGET   = 32000
PAUSE_SECONDS = 0.5
WARM_TEXT     = "warm up"


class EndpointClient:
    """
    The FastAPI embeddings endpoints, reached through the provider's own HTTP path.

    Every call passes pin_fastapi, so no environment variable or INI value reroutes it
    to the model server, which has no role field.
    """

    def __init__( self, provider=None, get=None ):
        """
        Hold the provider and the HTTP getter.

        Requires:
            - provider is an EmbeddingProvider, or None for the process singleton
            - get stands in for requests.get, or is None
        """
        self._provider = provider
        self._get      = get

    def embed( self, texts, content_type, role ):
        """
        Embed texts with one engine and one role.

        Ensures:
            - returns one vector per text, in order
        """
        if self._provider is None:
            from cosa.memory.embedding_provider import get_embedding_provider
            self._provider = get_embedding_provider()
        return self._provider.generate_embeddings_batch( texts, content_type=content_type, role=role, pin_fastapi=True )

    def upstream( self ):
        """
        Read where the app server sends its embeds.

        Ensures:
            - returns the model server's address, or None when the app server embeds by itself

        Raises:
            - RuntimeError when the key is missing or the answer is not 200
        """
        from cosa.memory.embedding_provider import EmbeddingProvider
        return EmbeddingProvider.read_upstream( pin_fastapi=True, get=self._get )

    def info( self ):
        """
        Read the embeddings service's info body, through the provider.

        Ensures:
            - returns the parsed body, with its engines block

        Raises:
            - RuntimeError when the key is missing or the answer is not 200
        """
        from cosa.memory.embedding_provider import EmbeddingProvider
        return EmbeddingProvider.read_info( pin_fastapi=True, get=self._get )


def entry_texts( entry, purpose ):
    """
    Build the text each matrix embeds for one entry.

    Requires:
        - entry is an index record with file, name, sig and doc
        - purpose is the stored purpose line, or "" when none is stored

    Ensures:
        - holds no function body: only name, path, signature, docstring and purpose
        - code text is the path, name and signature
        - prose text is the name, purpose and docstring
        - concat text is the code text followed by the prose text
    """
    code  = f"{entry[ 'file' ]}::{entry[ 'name' ]}{entry[ 'sig' ]}"
    prose = " ".join( p for p in ( entry[ "name" ] + ".", purpose, entry[ "doc" ] ) if p )
    return { "code": code, "prose": prose, "concat": code + "\n" + prose }


def _embed_halving( client, batch, content_type, role, pause_seconds, sleep, refusals=None ):
    """
    Embed one batch, and when the server refuses it, embed its two halves instead.

    Requires:
        - refusals is None, or { "count", "limit" } shared by every batch of one embed_all pass

    Ensures:
        - returns one vector per text, in order
        - a refused batch of two or more texts is split in the middle and each half tried alone, down to one text
        - the pause is taken before each retry, so a crowded GPU is not hit again at once
        - without refusals, a refused single text raises what the client raised
        - with refusals, every refusal adds one to its count, and a refused single text is the end of the pass

    Raises:
        - CandidateError SERVICE_SATURATED when the count passes the limit or a single text is refused, chained to the client's error
    """
    def refused( error, refused_batch ):
        """Ensures: counts the refusal; ends the pass past the limit or on a single text."""
        if refusals is None: return
        refusals[ "count" ] += 1
        if refusals[ "count" ] > refusals[ "limit" ] or len( refused_batch ) < 2: raise CandidateError( SERVICE_SATURATED, saturated_message( refusals, error ) ) from error

    def refused_alone( error, _batch ):
        """Ensures: raises the error the client raised for the one text."""
        raise error

    # the server answers a crowded GPU with a 500 whatever the client wraps it in, so any exception is a refusal
    return embed_in_halves( lambda b: client.embed( b, content_type, role ), batch, refused_alone, before_half=lambda _depth: sleep( pause_seconds ), on_failure=refused )


def saturated_message( refusals, exc ):
    """
    Say why a pass stopped on a saturated embeddings service.

    Requires:
        - refusals is { "count", "limit" }; exc is the client's last error

    Ensures:
        - names the service, the refusal count, the limit and the type of the last error; the error's own text is left out, because a
          server's 500 body can speak of hardware, and it stays on the exception chain
        - says the run stops and may be run again once the service answers; it asks nobody to change the service or its hardware
    """
    return ( f"the embeddings service (the FastAPI embeddings route and the model server behind it) refused {refusals[ 'count' ]} calls "
             f"in this pass. The pass stops at a single refused text or past the limit of {refusals[ 'limit' ]}, instead of retrying smaller batches. "
             f"Run it again once the service answers. Last refusal: {type( exc ).__name__}." )


def embed_all( client, texts, content_type, role, batch_size, pause_seconds, sleep, on_batch=None, refusal_limit=None ):
    """
    Embed every text in batches, one batch at a time, with a pause between batches.

    Ensures:
        - returns one vector per text, in order
        - a batch holds at most batch_size texts, and at most CHAR_BUDGET characters counted as
          rows times the longest text, except a single text longer than the budget, sent alone
        - a batch the server refuses is retried in halves, down to one text, so a GPU shared with another process still gets every text
        - with on_batch, it is called as on_batch( start, vectors ) the moment each batch returns, start being the index of the batch's first text, so a caller can keep the work done if a later batch fails
        - every vector has the length of the first
        - with refusal_limit, the pass counts every refused call, halves included, and stops once the count passes the limit or a single text is refused;
          without it, the pass retries for as long as halving allows

    Raises:
        - CandidateError EMBEDDING_SHAPE when a batch returns the wrong count or a ragged row
        - CandidateError SERVICE_SATURATED when refusal_limit is given and the refused calls pass it, or a single text is refused
    """
    refusals = None if refusal_limit is None else { "count": 0, "limit": refusal_limit }
    vectors  = []
    i       = 0
    while i < len( texts ):
        end, longest = i, 0
        while end < len( texts ) and end - i < batch_size:
            longest = max( longest, len( texts[ end ] ) )
            if end > i and ( end - i + 1 ) * longest > CHAR_BUDGET: break
            end += 1
        batch = texts[ i:end ]
        out   = _embed_halving( client, batch, content_type, role, pause_seconds, sleep, refusals )
        if len( out ) != len( batch ):
            raise CandidateError( EMBEDDING_SHAPE, f"asked for {len( batch )} vectors and got {len( out )}" )
        vectors.extend( out )
        if on_batch is not None: on_batch( i, out )
        i = end
        if i < len( texts ): sleep( pause_seconds )
    if len( { len( v ) for v in vectors } ) > 1: raise CandidateError( EMBEDDING_SHAPE, "the vectors differ in length" )
    return vectors


_embed_all = embed_all    # the old private name, kept so existing callers and tests do not change


def reuse_mismatches( old_manifest, info ):
    """
    Name the clauses of the reuse guard that a live set fails.

    Requires:
        - old_manifest is the sealed manifest of the live set
        - info is the body of the service's info read, with its engines block

    Ensures:
        - returns [] only when the code engine, the prose engine, the device class, the libraries and the
          document roles in old_manifest equal the ones a build made now would record
        - otherwise returns the failing clause names: engines.code, engines.prose, device_class, libraries,
          document_roles
        - a manifest that lacks one of those fields, or holds one of the wrong shape, returns [ "manifest" ]
    """
    engines = info[ "engines" ]
    try:
        failed = [ f"engines.{kind}" for kind in ( "code", "prose" ) if old_manifest[ "engines" ][ kind ] != engines[ kind ] ]
        if old_manifest[ "device_class" ] != engines[ "device_class" ]: failed.append( "device_class" )
        if old_manifest[ "libraries" ] != engines[ "libraries" ]: failed.append( "libraries" )
        if { k: tuple( v ) for k, v in old_manifest[ "document_roles" ].items() } != vs.DOCUMENT_ROLES: failed.append( "document_roles" )
    except ( KeyError, TypeError, AttributeError ):
        return [ "manifest" ]
    return failed


def _matrix_rows( row_ids, texts, hashes, reusable, embed ):
    """
    Collect the rows of one matrix, embedding only the texts that are new.

    Requires:
        - row_ids, texts and hashes are in id order, one entry per row
        - reusable is { id: ( text hash, vector ) } from the live set, or an empty dict
        - embed takes a list of texts and returns one vector each, in order

    Ensures:
        - a row whose id and text hash both match the live set keeps the live vector
        - every other row is embedded, in one pass in id order
        - returns ( rows, embedded count )
    """
    rows, todo = [ None ] * len( texts ), []
    for n, ( row_id, h ) in enumerate( zip( row_ids, hashes ) ):
        old = reusable.get( row_id )
        if old is not None and old[ 0 ] == h: rows[ n ] = old[ 1 ]
        else: todo.append( n )
    if todo:
        for n, vector in zip( todo, embed( [ texts[ n ] for n in todo ] ) ): rows[ n ] = vector
    return rows, len( todo )


def _info_without_embedding( row_ids, hashes, client, reuse ):
    """
    Give the info body for a build that has no text to embed and a switched-off model server.

    Ensures:
        - returns the live set's own engines, device class and libraries when every row can be copied and the
          client raises ServerOff
        - returns None when a row is new or changed, or the server answers
    """
    if reuse is None or reuse.row_texts is None: return None
    for name in vs.MATRICES:
        old = dict( zip( reuse.ids, reuse.row_texts[ name ] ) )
        if any( old.get( i ) != h for i, h in zip( row_ids, hashes[ name ] ) ): return None
    try:
        client.info()
    except ServerOff:
        kept = reuse.manifest
        return { "engines": { **kept[ "engines" ], "device_class": kept[ "device_class" ], "libraries": kept[ "libraries" ] } }
    return None


def build_vectors( entries, purposes, client, out_dir, batch_size=BATCH_SIZE, pause_seconds=PAUSE_SECONDS, sleep=time.sleep, reuse=None, stats=None ):
    """
    Embed every entry three ways and write a sealed set into out_dir.

    Requires:
        - entries is a non-empty list of index records with id, file, name, sig, doc and pin
        - purposes is { pin: row } from load_lines
        - client has embed( texts, content_type, role ) and info()
        - out_dir is a new, empty folder beside the live set
        - reuse is the live VectorSet loaded with its row texts, or None to embed everything
        - stats is a dict that gains, per matrix, the counts of reused and embedded rows, or None

    Ensures:
        - rows are in id order, one per entry, as float32
        - with reuse, a row is copied from the live set only when the guard passes and the row's id and text hash
          match; any guard mismatch embeds every row
        - with every row reusable and the client raising ServerOff, nothing is embedded and the manifest keeps the
          live set's engines, which therefore go unchecked until a build has a text to embed
        - the sidecar row_texts.jsonl is written and sealed, so the next build can reuse these rows
        - the engines are warmed once, then read from info, so the manifest records loaded revisions
        - document roles are the ones in vector_store.DOCUMENT_ROLES, and the manifest records them
        - returns the sealed manifest

    Raises:
        - CandidateError ENGINE_NOT_LOADED when a revision is still null after the warm-up
        - CandidateError EMBEDDING_SHAPE for a wrong count or a ragged row
    """
    import numpy as np
    rows  = sorted( { e[ "id" ]: e for e in entries }.values(), key=lambda e: e[ "id" ] )
    texts = { name: [] for name in vs.MATRICES }
    used  = set()
    for e in rows:
        row = purposes.get( e[ "pin" ] )
        if row is not None: used.add( ( row[ "prompt_hash" ], row[ "writer_version" ] ) )
        for name, text in entry_texts( e, row[ "purpose" ] if row is not None else "" ).items(): texts[ name ].append( text )
    row_ids = [ e[ "id" ] for e in rows ]
    hashes  = { name: [ secret_drift.sha256_of( t ) for t in texts[ name ] ] for name in vs.MATRICES }
    info    = _info_without_embedding( row_ids, hashes, client, reuse )
    if info is None:
        client.embed( [ WARM_TEXT ], "code", "document" )
        client.embed( [ WARM_TEXT ], "prose", "document" )
        info = client.info()
    for kind in ( "code", "prose" ):
        if info[ "engines" ][ kind ][ "revision" ] is None:
            raise CandidateError( ENGINE_NOT_LOADED, f"the {kind} engine reports no revision after the warm-up" )
    out = pathlib.Path( out_dir )
    out.mkdir( parents=True, exist_ok=True )
    usable    = reuse is not None and reuse.row_texts is not None and not reuse_mismatches( reuse.manifest, info )
    dimension = None
    for name in vs.MATRICES:
        content_type, role = vs.DOCUMENT_ROLES[ name ]
        reusable = { i: ( reuse.row_texts[ name ][ k ], reuse.matrices[ name ][ k ] ) for k, i in enumerate( reuse.ids ) } if usable else {}
        embed    = lambda batch, ct=content_type, r=role: embed_all( client, batch, ct, r, batch_size, pause_seconds, sleep )
        vectors, embedded = _matrix_rows( row_ids, texts[ name ], hashes[ name ], reusable, embed )
        if len( { len( v ) for v in vectors } ) > 1: raise CandidateError( EMBEDDING_SHAPE, f"{name} mixes reused and new vectors of different lengths" )
        if stats is not None: stats[ name ] = { "reused": len( rows ) - embedded, "embedded": embedded }
        matrix  = np.asarray( vectors, dtype="<f4" )
        if dimension is None: dimension = matrix.shape[ 1 ]
        if matrix.shape[ 1 ] != dimension: raise CandidateError( EMBEDDING_SHAPE, f"{name} has {matrix.shape[ 1 ]} columns, expected {dimension}" )
        matrix.tofile( out / vs.MATRIX_FILES[ name ] )
    manifest = {
        "engines"        : { "code": info[ "engines" ][ "code" ], "prose": info[ "engines" ][ "prose" ] },
        "device_class"   : info[ "engines" ][ "device_class" ],
        "libraries"      : info[ "engines" ][ "libraries" ],
        "dimension"      : dimension,
        "rows"           : len( rows ),
        "document_roles" : { k: list( v ) for k, v in vs.DOCUMENT_ROLES.items() },
        "query_roles"    : { k: list( v ) for k, v in vs.QUERY_ROLES.items() },
        "purpose_writers": [ { "prompt_hash": p, "writer_version": w } for p, w in sorted( used ) ]
    }
    vs.write_row_texts( out, row_ids, hashes )
    return vs.seal( out, row_ids, manifest )
